import json
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from hashlib import sha256
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import ValidationError

from app.application.actions import ActionService
from app.application.assistant_date_input import (
    CALENDAR_DATE_PATTERN,
    CALENDAR_INPUT_PATTERN,
    normalize_written_dates,
)
from app.application.assistant_event_time import (
    has_event_time,
    local_event_instant,
    parse_event_time_range,
)
from app.application.assistant_task_input import (
    TaskRequestDraft,
    parse_estimated_minutes,
    parse_task_details,
    parse_task_request,
)
from app.application.authorization import AuthorizationContext
from app.application.clock import Clock
from app.application.command_results import (
    CommandResultPresenter,
    MutationPreview,
    ProposalEvidenceInput,
)
from app.application.contracts import (
    ActorContext,
    ClarificationOption,
    ClarificationRequest,
    CommandEnvelope,
    CommandResult,
    EvidenceReference,
    EvidenceSourceType,
    IntentKind,
    ProposedChange,
    ProposedMutationIntent,
    ReadIntent,
    ReasoningDetail,
    ResourceReference,
    ResultStatus,
    SourceChannel,
)
from app.application.dispatcher import CommandDispatcher
from app.application.events import EventService
from app.application.language_models import (
    LanguageModelContractError,
    LanguageModelUnavailableError,
)
from app.application.local_creation import (
    CreationDraft,
    EventCreationDraft,
    LocalCreationInterpreter,
    TaskCreationDraft,
)
from app.application.tasks import TaskNotFoundError, TaskService, TaskView
from app.domain.actions import ExecutionStatus
from app.domain.events import Event, EventKind, EventSource, NewEvent
from app.domain.priority import Importance
from app.domain.tasks import NewTask


class AssistantRequestError(ValueError):
    pass


class UnsupportedAssistantRequest(AssistantRequestError):
    pass


class AssistantConfirmationError(ValueError):
    pass


@dataclass(frozen=True)
class AssistantFollowUp:
    request_text: str
    field: str
    draft: CreationDraft | None = None


@dataclass(frozen=True)
class AssistantRequest:
    text: str
    profile_id: str
    actor_id: str = "local-user"
    locale: str = "en-US"
    time_zone: str = "UTC"
    follow_up: AssistantFollowUp | None = None


@dataclass(frozen=True)
class AssistantConfirmation:
    proposal_id: UUID
    confirmation_id: UUID
    token: str
    profile_id: str
    actor_id: str = "local-user"


class LocalAssistantService:
    """Small offline command surface for the active local demo milestone."""

    _LIST_PATTERN = re.compile(
        r"^(?:show|list|view)(?:\s+me)?(?:\s+all)?\s+(?:my\s+)?tasks[.!?\s]*$",
        re.IGNORECASE,
    )
    _COMPLETE_TASK_ID_PATTERN = re.compile(
        r"^(?:complete|finish)(?:\s+the)?\s+task\s+#?(\d+)[.!?\s]*$",
        re.IGNORECASE,
    )
    _COMPLETE_TASK_PATTERN = re.compile(
        r"^(?:complete|finish)(?:\s+the)?\s+task(?:\s*:\s*|\s+)(.*)$",
        re.IGNORECASE,
    )
    _INCOMPLETE_COMPLETE_TASK_PATTERN = re.compile(
        r"^(?:complete|finish)(?:\s+the)?\s+task[.!?\s]*$",
        re.IGNORECASE,
    )
    _LIST_EVENTS_PATTERN = re.compile(
        r"^(?:show|list|view)(?:\s+me)?(?:\s+all)?\s+(?:my\s+)?events[.!?\s]*$",
        re.IGNORECASE,
    )
    _MONTH_FIRST_DATE = re.compile(
        r"(?P<month>[0-9]{1,2})(?P<separator>[-/])(?P<day>[0-9]{1,2})"
        r"(?:(?P=separator)(?P<year>[0-9]{4}))?"
    )
    _CREATE_EVENT_PATTERN = re.compile(
        r"^(?:add|create)(?:\s+me)?\s+(?:an?\s+)?event(?:\s*:\s*|\s+)"
        rf"(.+?)\s+on\s+(?P<event_date>{CALENDAR_INPUT_PATTERN})[.!?\s]*$",
        re.IGNORECASE,
    )
    _INCOMPLETE_CREATE_EVENT_PATTERN = re.compile(
        r"^(?:add|create)(?:\s+me)?\s+(?:an?\s+)?event(?:\s*:\s*|\s+)?(.*)$",
        re.IGNORECASE,
    )

    def __init__(
        self,
        tasks: TaskService,
        events: EventService,
        actions: ActionService,
        clock: Clock,
        *,
        model: LocalCreationInterpreter | None = None,
    ) -> None:
        self._model = model
        self._tasks = tasks
        self._events = events
        self._actions = actions
        self._clock = clock
        self._presenter = CommandResultPresenter(actions)

    def submit(self, request: AssistantRequest) -> CommandResult:
        text = " ".join(request.text.strip().split())
        if not text:
            raise AssistantRequestError("assistant request must not be blank")
        command, text, draft = self._prepare_message(text, request)
        dispatcher = CommandDispatcher()
        dispatcher.register("tasks.list", IntentKind.READ, self._list_tasks)
        dispatcher.register("tasks.create", IntentKind.PROPOSED_MUTATION, self._create_task)
        dispatcher.register("tasks.complete", IntentKind.PROPOSED_MUTATION, self._complete_task)
        dispatcher.register("events.list", IntentKind.READ, self._list_events)
        dispatcher.register("events.create", IntentKind.PROPOSED_MUTATION, self._create_event)
        result = dispatcher.dispatch(
            command,
            AuthorizationContext.local(
                actor_id=request.actor_id,
                profile_id=request.profile_id,
            ),
        )
        if result.status == ResultStatus.NEEDS_CLARIFICATION:
            data = {**result.data, "request_text": text}
            if draft is not None:
                data["model_draft"] = draft.model_dump(mode="json")
            return result.model_copy(update={"data": data})
        return result

    def _prepare_message(
        self, text: str, request: AssistantRequest
    ) -> tuple[CommandEnvelope, str, CreationDraft | None]:
        if follow_up := request.follow_up:
            if follow_up.draft is not None:
                if self._model is None:
                    raise AssistantRequestError("Local model follow-ups require local model mode.")
                draft = self._answer_model_question(follow_up.draft, follow_up.field, text)
                command = self._model_command(draft, None, request, follow_up.request_text)
                return command, follow_up.request_text, draft
            text = self._continue_request(text, follow_up, request)
            return self._interpret(text, request), text, None

        fallback = None
        try:
            fallback = self._interpret(text, request)
        except UnsupportedAssistantRequest:
            if self._model is None:
                raise
        structured_task = (
            parse_task_request(text)
            if fallback and fallback.command_name == "tasks.create"
            else None
        )
        timed_event = (
            fallback is not None and fallback.command_name == "events.create"
            and has_event_time(text)
        )
        if timed_event and self._model is None:
            raise AssistantRequestError("Enable the local model to request a timed event here.")
        if self._model is None or (
            fallback and (
                fallback.command_name not in {"tasks.create", "events.create"}
                or (structured_task and structured_task.fields)
            )
        ):
            assert fallback is not None
            return fallback, text, None

        try:
            extracted = self._model.interpret(text)
        except LanguageModelUnavailableError:
            if fallback is not None and not timed_event:
                return fallback, text, None
            raise AssistantRequestError(
                "The local model is unavailable. Try an explicit add task or add event command."
            ) from None
        except LanguageModelContractError:
            raise AssistantRequestError(
                "Aria could not validate the local model's draft."
            ) from None

        if extracted is None:
            raise AssistantRequestError("Try asking for one local task or event.")
        draft, field = extracted
        if fallback is not None and fallback.command_name != draft.operation:
            raise AssistantRequestError("The extracted draft does not match the requested action.")
        return self._model_command(draft, field, request, text), text, draft

    def _model_command(
        self, draft: CreationDraft, field: str | None, request: AssistantRequest, text: str
    ) -> CommandEnvelope:
        if isinstance(draft, TaskCreationDraft):
            fields = draft.model_dump(exclude={"operation", "title"}, exclude_none=True)
            task = TaskRequestDraft(
                draft.title or "", {key: str(value) for key, value in fields.items()}
            )
            arguments = self._resolve_task_draft(task, request.time_zone)
        else:
            arguments = {"title": draft.title or ""}
            if draft.start_date:
                start = self._calendar_date(draft.start_date, request.time_zone)
                if isinstance(start, str):
                    arguments["short_date"] = start
                elif start == date.max:
                    raise AssistantRequestError("The event date must allow an end date.")
                else:
                    bounds = self._timed_event_bounds(draft.time_range or text, start, request)
                    if bounds is None and (draft.time_range is not None or has_event_time(text)):
                        field = field or "time_range"
                    arguments = self._event_arguments(
                        draft.title or "", start, request.time_zone, bounds=bounds
                    )
                    if draft.event_kind is not None:
                        arguments["kind"] = draft.event_kind
                    if draft.location is not None:
                        arguments["location"] = draft.location
                    if draft.blocks_time is not None:
                        arguments["blocks_time"] = draft.blocks_time
        if field is not None:
            arguments["missing_field"] = field
        return CommandEnvelope(
            intent=ProposedMutationIntent(
                name=draft.operation,
                arguments=arguments,
                reason="The user requested a local creation preview.",
            ),
            actor=ActorContext(actor_id=request.actor_id, profile_id=request.profile_id),
            source_channel=SourceChannel.TEXT,
            correlation_id=uuid4(),
            idempotency_key=str(uuid4()),
            locale=request.locale,
            time_zone=request.time_zone,
        )

    def _answer_model_question(
        self, draft: CreationDraft, field: str, answer: str
    ) -> CreationDraft:
        value: str | int | bool | None = answer
        if field == "year":
            date_field = "due_date" if isinstance(draft, TaskCreationDraft) else "start_date"
            month_day = self._MONTH_FIRST_DATE.fullmatch(getattr(draft, date_field) or "")
            if month_day is None or month_day["year"] is not None:
                raise AssistantRequestError("This answer does not match the pending year.")
            field = date_field
            value = self._with_year(month_day, answer)
        elif field == "time_range" and isinstance(draft, EventCreationDraft):
            bounds = parse_event_time_range(answer)
            if bounds is None:
                raise AssistantRequestError("Use a time range such as 2:00 PM to 4:00 PM.")
            value = f"{bounds[0]:%H:%M}-{bounds[1]:%H:%M}"
        elif field not in type(draft).model_fields or field == "operation":
            raise AssistantRequestError("This answer does not match the pending clarification.")
        elif field in {"start_date", "due_date"}:
            answer_date = re.sub(r"^(?:on|by|due(?: on)?) ", "", answer, flags=re.IGNORECASE)
            value = normalize_written_dates(answer_date).rstrip(".!?")
        elif field == "estimated_minutes":
            value = parse_estimated_minutes(answer)
        elif field == "importance":
            value = next(
                (item.value for item in Importance if answer.casefold()
                 in {item.name.casefold(), str(item.value)}),
                None,
            )
        elif field == "blocks_time":
            value = {"yes": True, "no": False, "true": True, "false": False}.get(answer.casefold())
        elif field == "event_kind":
            value = answer.casefold()

        if value is None:
            raise AssistantRequestError("Use the format requested in Aria's question.")
        try:
            return type(draft).model_validate({**draft.model_dump(), field: value})
        except ValidationError:
            raise AssistantRequestError("Use the format requested in Aria's question.") from None

    def _continue_request(
        self, answer: str, follow_up: AssistantFollowUp, request: AssistantRequest
    ) -> str:
        request_text = " ".join(follow_up.request_text.split())
        field = follow_up.field
        task_draft = parse_task_request(request_text)
        if task_draft is not None:
            return self._continue_task_request(task_draft, field, answer)

        if field == "year":
            event = self._CREATE_EVENT_PATTERN.fullmatch(request_text)
            month_day = (
                self._MONTH_FIRST_DATE.fullmatch(normalize_written_dates(event["event_date"]))
                if event else None
            )
            if event and month_day and month_day["year"] is None:
                resolved = self._with_year(month_day, answer)
                return f"add event: {event[1]} on {resolved}"

        original = self._interpret(request_text, request).intent
        if not isinstance(original, ProposedMutationIntent):
            raise AssistantRequestError("This answer does not match the pending clarification.")

        if original.name == "events.create":
            title = original.arguments.get("title")
            if field == "title" and not title:
                return f"add event: {answer}"
            if field == "start_date" and title and not original.arguments.get("start_date"):
                answer_date = normalize_written_dates(answer.lower().removeprefix("on "))
                answer_date = answer_date.rstrip(".!?")
                if not re.fullmatch(CALENDAR_DATE_PATTERN, answer_date):
                    raise AssistantRequestError("Use a date in YYYY-MM-DD or MM/DD format.")
                return f"add event: {title} on {answer_date}"
        if original.name == "tasks.complete" and field in {"task", "task_id"}:
            if self._COMPLETE_TASK_PATTERN.fullmatch(answer):
                return answer
            if re.fullmatch(r"#?\d+", answer):
                return f"complete task #{answer.lstrip('#')}"
            return f"complete task: {answer}"
        raise AssistantRequestError("This answer does not match the pending clarification.")

    def _continue_task_request(self, draft: TaskRequestDraft, field: str, answer: str) -> str:
        if field == "title" and not draft.title:
            details = parse_task_details(answer)
            return TaskRequestDraft(details.title, draft.fields | details.fields).as_request()
        if field == "year" and "due_date" in draft.fields:
            month_day = self._MONTH_FIRST_DATE.fullmatch(draft.fields["due_date"])
            if month_day and month_day["year"] is None:
                resolved = self._with_year(month_day, answer)
                return TaskRequestDraft(
                    draft.title, draft.fields | {"due_date": resolved}
                ).as_request()
        if field in draft.fields:
            details = parse_task_details(answer)
            value = details.fields.get(field, answer)
            return TaskRequestDraft(draft.title, draft.fields | {field: value}).as_request()
        raise AssistantRequestError("This answer does not match the pending clarification.")

    @staticmethod
    def _with_year(month_day: re.Match[str], answer: str) -> str:
        year = answer.lower().removeprefix("in ")
        if not re.fullmatch(r"[0-9]{4}", year):
            raise AssistantRequestError("Please enter the year with four digits.")
        month, day = int(month_day["month"]), int(month_day["day"])
        return f"{year}-{month:02d}-{day:02d}"

    def confirm(self, request: AssistantConfirmation) -> CommandResult:
        proposal = self._actions.get_proposal(str(request.proposal_id), expire_if_due=False)
        if proposal.profile_id != request.profile_id:
            raise AssistantConfirmationError("proposal does not belong to the active profile")
        if proposal.action_type not in {"tasks.create", "tasks.complete", "events.create"}:
            raise AssistantConfirmationError("unsupported assistant proposal")

        arguments = proposal.payload.get("arguments")
        if not isinstance(arguments, dict):
            raise AssistantConfirmationError("proposal arguments are invalid")
        state_hash = self._state_hash(proposal.action_type, arguments)
        self._actions.confirm(
            str(request.confirmation_id),
            token=request.token,
            current_state_hash=state_hash,
            actor_id=request.actor_id,
            expected_proposal_id=proposal.id,
            expected_profile_id=request.profile_id,
        )

        try:
            if proposal.action_type == "tasks.create":
                created_task = self._tasks.create(self._new_task(arguments))
                result_data = {"task": self._task_data(created_task)}
                reference = EvidenceReference(
                    source_type=EvidenceSourceType.LOCAL_TASK,
                    reference_id=str(created_task.task.id),
                    summary=f'Created local task "{created_task.task.title}".',
                    observed_at=self._clock.now(),
                )
                execution_summary = f'Task "{created_task.task.title}" was created locally.'
                display_summary = f'Created “{created_task.task.title}” in your local task list.'
                speakable_text = f'Created {created_task.task.title}.'
            elif proposal.action_type == "tasks.complete":
                completed_task = self._tasks.update(
                    int(arguments["task_id"]), {"is_completed": True}
                )
                result_data = {"task": self._task_data(completed_task)}
                reference = EvidenceReference(
                    source_type=EvidenceSourceType.LOCAL_TASK,
                    reference_id=str(completed_task.task.id),
                    summary=f'Completed local task "{completed_task.task.title}".',
                    observed_at=self._clock.now(),
                )
                execution_summary = (
                    f'Task "{completed_task.task.title}" was completed locally.'
                )
                display_summary = f'Completed “{completed_task.task.title}”.'
                speakable_text = f'Completed {completed_task.task.title}.'
            else:
                created_event = self._events.create(self._new_event(arguments))
                result_data = {"event": self._event_data(created_event)}
                reference = EvidenceReference(
                    source_type=EvidenceSourceType.LOCAL_EVENT,
                    reference_id=str(created_event.id),
                    summary=f'Created local event "{created_event.title}".',
                    observed_at=self._clock.now(),
                )
                execution_summary = f'Event "{created_event.title}" was created locally.'
                display_summary = f'Created “{created_event.title}”.'
                speakable_text = f'Created {created_event.title}.'
        except (TaskNotFoundError, TypeError, ValueError) as error:
            self._actions.record_execution(
                proposal.id,
                str(request.confirmation_id),
                status=ExecutionStatus.FAILED,
                summary="The confirmed change could not be created.",
                error_code="invalid_assistant_arguments",
                actor_id=request.actor_id,
            )
            raise AssistantConfirmationError("confirmed assistant data is invalid") from error

        self._actions.record_execution(
            proposal.id,
            str(request.confirmation_id),
            status=ExecutionStatus.SUCCEEDED,
            summary=execution_summary,
            error_code=None,
            actor_id=request.actor_id,
        )
        return CommandResult(
            command_name=proposal.action_type,
            correlation_id=uuid4(),
            status=ResultStatus.SUCCEEDED,
            data=result_data,
            evidence=(reference,),
            reasoning=(
                ReasoningDetail(
                    code="confirmed_user_action",
                    summary="The saved record matches the explicitly confirmed preview.",
                ),
            ),
            display_summary=display_summary,
            speakable_text=speakable_text,
        )

    def _interpret(self, text: str, request: AssistantRequest) -> CommandEnvelope:
        actor = ActorContext(actor_id=request.actor_id, profile_id=request.profile_id)
        common = {
            "source_channel": SourceChannel.TEXT,
            "actor": actor,
            "correlation_id": uuid4(),
            "locale": request.locale,
            "time_zone": request.time_zone,
        }
        if self._LIST_PATTERN.fullmatch(text):
            return CommandEnvelope(
                intent=ReadIntent(name="tasks.list"),
                **common,
            )

        if self._LIST_EVENTS_PATTERN.fullmatch(text):
            return CommandEnvelope(intent=ReadIntent(name="events.list"), **common)

        complete_id_match = self._COMPLETE_TASK_ID_PATTERN.fullmatch(text)
        if complete_id_match:
            return CommandEnvelope(
                intent=ProposedMutationIntent(
                    name="tasks.complete",
                    arguments={"task_id": int(complete_id_match.group(1))},
                    reason="The user asked Aria to complete a local task.",
                ),
                idempotency_key=str(uuid4()),
                **common,
            )

        complete_match = self._COMPLETE_TASK_PATTERN.fullmatch(text)
        if complete_match:
            return CommandEnvelope(
                intent=ProposedMutationIntent(
                    name="tasks.complete",
                    arguments={"title": complete_match.group(1).strip(" .")},
                    reason="The user asked Aria to complete a local task.",
                ),
                idempotency_key=str(uuid4()),
                **common,
            )

        if self._INCOMPLETE_COMPLETE_TASK_PATTERN.fullmatch(text):
            return CommandEnvelope(
                intent=ProposedMutationIntent(
                    name="tasks.complete",
                    arguments={},
                    reason="The user asked to complete a task without identifying it.",
                ),
                idempotency_key=str(uuid4()),
                **common,
            )

        event_match = self._CREATE_EVENT_PATTERN.fullmatch(text)
        if event_match:
            title = event_match.group(1).strip(" .")
            if len(title) > 200:
                raise AssistantRequestError("event titles cannot exceed 200 characters")
            event_date = self._calendar_date(event_match["event_date"], request.time_zone)
            if isinstance(event_date, date):
                if event_date == date.max:
                    raise AssistantRequestError("The event date must allow an end date.")
                arguments = self._event_arguments(title, event_date, request.time_zone)
            else:
                arguments = {"title": title, "short_date": event_date}
            return CommandEnvelope(
                intent=ProposedMutationIntent(
                    name="events.create",
                    arguments=arguments,
                    reason="The user asked Aria to create a local all-day event.",
                ),
                idempotency_key=str(uuid4()),
                **common,
            )

        incomplete_event_match = self._INCOMPLETE_CREATE_EVENT_PATTERN.fullmatch(text)
        if incomplete_event_match:
            return CommandEnvelope(
                intent=ProposedMutationIntent(
                    name="events.create",
                    arguments={"title": incomplete_event_match.group(1).strip(" .")},
                    reason="The user asked to create an event without all required details.",
                ),
                idempotency_key=str(uuid4()),
                **common,
            )

        task_draft = parse_task_request(text)
        if task_draft is not None:
            return CommandEnvelope(
                intent=ProposedMutationIntent(
                    name="tasks.create",
                    arguments=self._resolve_task_draft(task_draft, request.time_zone),
                    reason="The user asked Aria to create a local task.",
                ),
                idempotency_key=str(uuid4()),
                **common,
            )

        raise UnsupportedAssistantRequest(
            'Try “show my tasks”, “show my events”, “add task: Review the fictional brief”, '
            '“complete task: Review the fictional brief”, or '
            '“add event: Fictional planning session on 2026-12-05”.'
        )

    def _resolve_task_draft(self, draft: TaskRequestDraft, time_zone: str) -> dict:
        if len(draft.title) > 200:
            raise AssistantRequestError("task titles cannot exceed 200 characters")
        if not draft.title:
            return {"missing_field": "title"}

        arguments = self._task_arguments(draft.title)
        if "due_date" in draft.fields:
            value = draft.fields["due_date"]
            if not re.fullmatch(CALENDAR_DATE_PATTERN, value):
                return {"missing_field": "due_date"}
            due_date = self._calendar_date(value, time_zone)
            if isinstance(due_date, str):
                return {"missing_field": "year", "short_date": due_date}
            arguments["due_date"] = due_date.isoformat()

        if "estimated_minutes" in draft.fields:
            minutes = parse_estimated_minutes(draft.fields["estimated_minutes"])
            if minutes is None:
                return {"missing_field": "estimated_minutes"}
            arguments["estimated_minutes"] = minutes

        if "importance" in draft.fields:
            label = draft.fields["importance"].casefold()
            level = next(
                (
                    level for level in Importance
                    if label in {level.name.casefold(), str(level.value)}
                ),
                None,
            )
            if level is None:
                return {"missing_field": "importance"}
            arguments["importance"] = level.value

        if "category" in draft.fields:
            category = draft.fields["category"]
            if not 1 <= len(category) <= 80:
                return {"missing_field": "category"}
            labels = {
                "school": "Education",
                "education": "Education",
                "personal": "Personal",
                "career": "Career",
                "software projects": "Software projects",
                "appointments": "Appointments",
            }
            arguments["category"] = labels.get(category.casefold(), category)
        return arguments

    def _calendar_date(self, value: str, time_zone: str) -> date | str:
        value = normalize_written_dates(value)
        month_first = self._MONTH_FIRST_DATE.fullmatch(value)
        try:
            if month_first is None:
                return date.fromisoformat(value)
            month, day = int(month_first["month"]), int(month_first["day"])
            if month_first["year"] is not None:
                return date(int(month_first["year"]), month, day)
            # A leap year validates the month and day without assuming a year.
            date(2000, month, day)
        except ValueError as error:
            raise AssistantRequestError(
                "Enter a valid date in YYYY-MM-DD or MM/DD format."
            ) from error

        try:
            today = self._clock.now().astimezone(ZoneInfo(time_zone)).date()
        except (ValueError, ZoneInfoNotFoundError) as error:
            raise AssistantRequestError("Select a valid time zone for this date.") from error

        short_date = f"{month:02d}/{day:02d}"
        try:
            candidate = date(today.year, month, day)
        except ValueError:
            return short_date
        return candidate if candidate > today else short_date

    def _list_tasks(self, command: CommandEnvelope) -> CommandResult:
        views = self._tasks.list()
        evidence = tuple(
            EvidenceReference(
                source_type=EvidenceSourceType.LOCAL_TASK,
                reference_id=str(view.task.id),
                summary=f'Local task "{view.task.title}" has priority {view.priority.score:g}.',
                observed_at=self._clock.now(),
            )
            for view in views
        )
        count = len(views)
        summary = (
            "You do not have any tasks in this profile."
            if count == 0
            else f"Found {count} task{'s' if count != 1 else ''} in priority order."
        )
        return self._presenter.successful_read(
            command,
            data={"tasks": [self._task_data(view) for view in views]},
            evidence=evidence,
            reasoning=(
                ReasoningDetail(
                    code="deterministic_priority_sort",
                    summary="Tasks are ordered by Aria's deterministic priority score.",
                    details={"task_count": count},
                ),
            ),
            display_summary=summary,
            speakable_text=summary,
        )

    def _create_task(self, command: CommandEnvelope) -> CommandResult:
        arguments = dict(command.intent.arguments)
        title = str(arguments.get("title", "")).strip()
        if field := arguments.get("missing_field"):
            questions = {
                "title": "What should the task be called?",
                "due_date": "When is the task due? Use MM/DD or YYYY-MM-DD.",
                "year": f"What year should I use for {arguments.get('short_date')}?",
                "estimated_minutes": (
                    "How long will the task take? Use a duration such as 90 minutes."
                ),
                "importance": (
                    "How important is it? Choose Optional, Suggested, Needed, Required, or Highest."
                ),
                "category": "What category should the task use?",
            }
            return self._presenter.clarification(
                command,
                ClarificationRequest(
                    field=field,
                    question=questions[field],
                    reason="Aria needs this task detail to prepare the preview.",
                ),
                reasoning=(
                    ReasoningDetail(
                        code="missing_required_field",
                        summary="The task needs one more detail.",
                    ),
                ),
                display_summary="I need one more task detail before I can prepare that change.",
                speakable_text=questions[field],
            )

        now = self._clock.now()
        return self._presenter.proposed_mutation(
            command,
            MutationPreview(
                summary=f'Create a local task named "{title}".',
                changes=(ProposedChange(field="task", before=None, after=arguments),),
                evidence=(
                    ProposalEvidenceInput(
                        EvidenceReference(
                            source_type=EvidenceSourceType.USER_INPUT,
                            reference_id=str(command.correlation_id),
                            summary=f'The typed request asked to create "{title}".',
                            observed_at=now,
                        )
                    ),
                ),
                reasoning=(
                    ReasoningDetail(
                        code="explicit_task_creation_request",
                        summary="Aria mapped the explicit request to a task creation preview.",
                    ),
                ),
                warnings=(),
                state_hash=self._state_hash("tasks.create", arguments),
                proposal_expires_at=now + timedelta(minutes=15),
                confirmation_reason="Creating the task changes saved local data.",
                display_summary=f'Ready to create “{title}”.',
                speakable_text=f'Ready to create {title}. Please confirm.',
            ),
        )

    def _complete_task(self, command: CommandEnvelope) -> CommandResult:
        arguments = dict(command.intent.arguments)
        task_id = arguments.get("task_id")
        requested_title = str(arguments.get("title", "")).strip()
        views = self._all_task_views()
        if task_id is not None:
            matches = [view for view in views if view.task.id == int(task_id)]
        elif requested_title:
            normalized = requested_title.casefold()
            matches = [view for view in views if view.task.title.casefold() == normalized]
        else:
            matches = []

        if not task_id and not requested_title:
            return self._task_completion_clarification(
                command,
                field="task",
                question="Which task should I complete?",
                reason="A task title or ID is required before Aria can prepare a preview.",
            )
        if not matches:
            return self._task_completion_clarification(
                command,
                field="task",
                question="I could not find that task. Which task should I complete?",
                reason="Task completion only targets an exact title or task ID in this profile.",
            )
        if len(matches) > 1:
            return self._task_completion_clarification(
                command,
                field="task_id",
                question="More than one task has that title. Which task ID should I complete?",
                reason="Aria will not guess between duplicate task titles.",
                options=tuple(
                    ClarificationOption(
                        value=str(view.task.id),
                        label=f"{view.task.title} (task #{view.task.id})",
                    )
                    for view in matches
                ),
            )

        view = matches[0]
        task = view.task
        if task.is_completed:
            return CommandResult(
                command_name=command.command_name,
                correlation_id=command.correlation_id,
                status=ResultStatus.SUCCEEDED,
                data={"task": self._task_data(view)},
                evidence=(
                    EvidenceReference(
                        source_type=EvidenceSourceType.LOCAL_TASK,
                        reference_id=str(task.id),
                        summary=f'Local task "{task.title}" is already complete.',
                        observed_at=self._clock.now(),
                    ),
                ),
                reasoning=(
                    ReasoningDetail(
                        code="task_already_completed",
                        summary="No saved change is needed for an already-completed task.",
                    ),
                ),
                display_summary=f'“{task.title}” is already complete.',
                speakable_text=f'{task.title} is already complete.',
            )

        resolved_arguments = {
            "task_id": task.id,
            "title": task.title,
            "updated_at": task.updated_at.isoformat(),
        }
        resolved_command = command.model_copy(
            update={
                "intent": ProposedMutationIntent(
                    name="tasks.complete",
                    target=ResourceReference(
                        resource_type="task", resource_id=str(task.id)
                    ),
                    arguments=resolved_arguments,
                    reason=command.intent.reason,
                )
            }
        )
        now = self._clock.now()
        return self._presenter.proposed_mutation(
            resolved_command,
            MutationPreview(
                summary=f'Mark local task "{task.title}" complete.',
                changes=(
                    ProposedChange(field="is_completed", before=False, after=True),
                ),
                evidence=(
                    ProposalEvidenceInput(
                        EvidenceReference(
                            source_type=EvidenceSourceType.LOCAL_TASK,
                            reference_id=str(task.id),
                            summary=f'Local task "{task.title}" is currently open.',
                            observed_at=now,
                        )
                    ),
                ),
                reasoning=(
                    ReasoningDetail(
                        code="exact_task_match",
                        summary="Aria matched the exact title or ID in the active profile.",
                    ),
                ),
                warnings=(),
                state_hash=self._state_hash("tasks.complete", resolved_arguments),
                proposal_expires_at=now + timedelta(minutes=15),
                confirmation_reason="Completing the task changes saved local data.",
                display_summary=f'Ready to mark “{task.title}” complete.',
                speakable_text=f'Ready to complete {task.title}. Please confirm.',
            ),
        )

    def _task_completion_clarification(
        self,
        command: CommandEnvelope,
        *,
        field: str,
        question: str,
        reason: str,
        options: tuple[ClarificationOption, ...] = (),
    ) -> CommandResult:
        return self._presenter.clarification(
            command,
            ClarificationRequest(
                field=field,
                question=question,
                reason=reason,
                options=options,
            ),
            reasoning=(
                ReasoningDetail(
                    code="task_match_required",
                    summary="Aria needs one exact profile-scoped task before proposing completion.",
                ),
            ),
            display_summary="I need one exact task before I can prepare that change.",
            speakable_text=question,
        )

    def _list_events(self, command: CommandEnvelope) -> CommandResult:
        events = self._events.list()
        count = len(events)
        summary = (
            "You do not have any events in this profile."
            if count == 0
            else f"Found {count} event{'s' if count != 1 else ''} in chronological order."
        )
        return self._presenter.successful_read(
            command,
            data={"events": [self._event_data(event) for event in events]},
            evidence=tuple(
                EvidenceReference(
                    source_type=EvidenceSourceType.LOCAL_EVENT,
                    reference_id=str(event.id),
                    summary=(
                        f'Local {event.kind.value} "{event.title}" '
                        f"from {event.source_type.value}."
                    ),
                    observed_at=self._clock.now(),
                )
                for event in events
            ),
            reasoning=(
                ReasoningDetail(
                    code="chronological_event_sort",
                    summary="Events are returned in the repository's stable chronological order.",
                    details={"event_count": count},
                ),
            ),
            display_summary=summary,
            speakable_text=summary,
        )

    def _create_event(self, command: CommandEnvelope) -> CommandResult:
        arguments = dict(command.intent.arguments)
        title = str(arguments.get("title", "")).strip()
        if field := arguments.get("missing_field"):
            questions = {
                "title": "What should the event be called?",
                "start_date": "What date is the event? Try December 18, MM/DD, or YYYY-MM-DD.",
                "event_kind": "Is this an event, an appointment, or a commitment?",
                "location": "Where will the event take place?",
                "blocks_time": "Should the event block availability? Reply yes or no.",
                "time_range": "What are the start and end times? Use a range like 2–4 PM.",
            }
            clarification = ClarificationRequest(
                field=field,
                question=questions[field],
                reason="Aria needs this event detail to prepare the preview.",
            )
        elif not title:
            clarification = ClarificationRequest(
                field="title",
                question="What should the event be called?",
                reason="An event title is required before Aria can prepare a preview.",
            )
        elif short_date := arguments.get("short_date"):
            clarification = ClarificationRequest(
                field="year",
                question=f"What year should I use for {short_date}?",
                reason="The date needs a year before Aria can prepare a preview.",
            )
        elif not arguments.get("start_date") and not arguments.get("start_at"):
            clarification = ClarificationRequest(
                field="start_date",
                question="What date is the event? Try December 18, MM/DD, or YYYY-MM-DD.",
                reason="A date is required before Aria can prepare an event preview.",
            )
        else:
            clarification = None
        if clarification is not None:
            return self._presenter.clarification(
                command,
                clarification,
                reasoning=(
                    ReasoningDetail(
                        code="missing_required_field",
                        summary=f"The event request is missing {clarification.field}.",
                    ),
                ),
                display_summary="I need one more event detail before I can prepare that change.",
                speakable_text=clarification.question,
            )

        all_day = arguments["all_day"]
        if all_day:
            when = f'on {date.fromisoformat(arguments["start_date"]):%m/%d}'
        else:
            start = datetime.fromisoformat(arguments["start_at"])
            end = datetime.fromisoformat(arguments["end_at"])
            when = f"on {start:%m/%d} from {start:%H:%M} to {end:%H:%M}"
        now = self._clock.now()
        return self._presenter.proposed_mutation(
            command,
            MutationPreview(
                summary=f'Create a local event named "{title}" {when}.',
                changes=(ProposedChange(field="event", before=None, after=arguments),),
                evidence=(
                    ProposalEvidenceInput(
                        EvidenceReference(
                            source_type=EvidenceSourceType.USER_INPUT,
                            reference_id=str(command.correlation_id),
                            summary=f'The typed request asked to create "{title}".',
                            observed_at=now,
                        )
                    ),
                ),
                reasoning=(
                    ReasoningDetail(
                        code="explicit_event_creation_request",
                        summary="Aria mapped the request to a local event preview.",
                    ),
                ),
                warnings=(),
                state_hash=self._state_hash("events.create", arguments),
                proposal_expires_at=now + timedelta(minutes=15),
                confirmation_reason="Creating the event changes saved local data.",
                display_summary=f'Ready to create “{title}”.',
                speakable_text=f'Ready to create {title}. Please confirm.',
            ),
        )

    def _state_hash(self, action_type: str, arguments: dict) -> str:
        if action_type.startswith("tasks."):
            records = [
                {"id": view.task.id, "updated_at": view.task.updated_at.isoformat()}
                for view in self._all_task_views()
            ]
        else:
            records = [
                {"id": event.id, "updated_at": event.updated_at.isoformat()}
                for event in self._events.list()
            ]
        encoded = json.dumps(
            {"action_type": action_type, "arguments": arguments, "records": records},
            sort_keys=True,
            separators=(",", ":"),
        )
        return sha256(encoded.encode()).hexdigest()

    def _all_task_views(self) -> list[TaskView]:
        views: list[TaskView] = []
        offset = 0
        while True:
            page = self._tasks.list(offset=offset, limit=100)
            views.extend(page)
            if len(page) < 100:
                return views
            offset += len(page)

    @staticmethod
    def _timed_event_bounds(
        text: str, day: date, request: AssistantRequest
    ) -> tuple[datetime, datetime] | None:
        bounds = parse_event_time_range(text)
        if bounds is None:
            return None
        zone = ZoneInfo(request.time_zone)
        start, end = (local_event_instant(day, clock, zone) for clock in bounds)
        if start is None or end is None:
            return None
        return start, end

    @staticmethod
    def _event_arguments(
        title: str, start_date: date, time_zone: str, *,
        bounds: tuple[datetime, datetime] | None = None,
    ) -> dict:
        return {
            "title": title,
            "description": "",
            "kind": EventKind.EVENT.value,
            "all_day": bounds is None,
            "start_at": bounds[0].isoformat() if bounds else None,
            "end_at": bounds[1].isoformat() if bounds else None,
            "start_date": None if bounds else start_date.isoformat(),
            "end_date": None if bounds else (start_date + timedelta(days=1)).isoformat(),
            "time_zone": time_zone,
            "is_fixed": True,
            "blocks_time": True,
            "recurrence_rule": None,
            "recurrence_time_zone": None,
            "location": "",
            "calendar_name": "Personal",
            "source_type": EventSource.LOCAL.value,
            "source_reference": None,
        }

    @staticmethod
    def _new_event(arguments: dict) -> NewEvent:
        start_at, end_at = arguments.get("start_at"), arguments.get("end_at")
        start_date, end_date = arguments.get("start_date"), arguments.get("end_date")
        return NewEvent(
            title=str(arguments["title"]),
            description=str(arguments.get("description", "")),
            kind=EventKind(str(arguments.get("kind", EventKind.EVENT.value))),
            all_day=bool(arguments.get("all_day", True)),
            start_at=datetime.fromisoformat(start_at) if start_at else None,
            end_at=datetime.fromisoformat(end_at) if end_at else None,
            start_date=date.fromisoformat(start_date) if start_date else None,
            end_date=date.fromisoformat(end_date) if end_date else None,
            time_zone=str(arguments["time_zone"]),
            is_fixed=bool(arguments.get("is_fixed", True)),
            blocks_time=bool(arguments.get("blocks_time", True)),
            recurrence_rule=arguments.get("recurrence_rule"),
            recurrence_time_zone=arguments.get("recurrence_time_zone"),
            location=str(arguments.get("location", "")),
            calendar_name=str(arguments.get("calendar_name", "Personal")),
            source_type=EventSource(str(arguments.get("source_type", EventSource.LOCAL.value))),
            source_reference=arguments.get("source_reference"),
        )

    @staticmethod
    def _task_arguments(title: str) -> dict:
        return {
            "title": title,
            "description": "",
            "category": "Personal",
            "project": None,
            "tags": [],
            "start_date": None,
            "due_date": None,
            "estimated_minutes": 30,
            "importance": 3,
            "is_completed": False,
            "is_fixed": False,
            "recurrence": None,
            "recurrence_time_zone": None,
            "notes": "",
        }

    @staticmethod
    def _new_task(arguments: dict) -> NewTask:
        start_date = arguments.get("start_date")
        due_date = arguments.get("due_date")
        return NewTask(
            title=str(arguments["title"]),
            description=str(arguments.get("description", "")),
            category=str(arguments.get("category", "Personal")),
            project=arguments.get("project"),
            tags=tuple(arguments.get("tags", ())),
            start_date=date.fromisoformat(start_date) if start_date is not None else None,
            due_date=date.fromisoformat(due_date) if due_date is not None else None,
            estimated_minutes=int(arguments.get("estimated_minutes", 30)),
            importance=int(arguments.get("importance", 3)),
            is_completed=bool(arguments.get("is_completed", False)),
            is_fixed=bool(arguments.get("is_fixed", False)),
            recurrence=arguments.get("recurrence"),
            recurrence_time_zone=arguments.get("recurrence_time_zone"),
            notes=str(arguments.get("notes", "")),
        )

    @staticmethod
    def _task_data(view: TaskView) -> dict:
        task = view.task
        return {
            "id": task.id,
            "title": task.title,
            "category": task.category,
            "estimated_minutes": task.estimated_minutes,
            "importance": task.importance,
            "is_completed": task.is_completed,
            "due_date": task.due_date.isoformat() if task.due_date else None,
            "priority_score": view.priority.score,
            "priority_reasons": list(view.priority.reasons),
        }

    @staticmethod
    def _event_data(event: Event) -> dict:
        return {
            "id": event.id,
            "title": event.title,
            "kind": event.kind.value,
            "all_day": event.all_day,
            "start_at": event.start_at.isoformat() if event.start_at else None,
            "end_at": event.end_at.isoformat() if event.end_at else None,
            "start_date": event.start_date.isoformat() if event.start_date else None,
            "end_date": event.end_date.isoformat() if event.end_date else None,
            "time_zone": event.time_zone,
            "calendar_name": event.calendar_name,
            "source_type": event.source_type.value,
            "location": event.location,
            "blocks_time": event.blocks_time,
        }
