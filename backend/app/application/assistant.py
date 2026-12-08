import json
import re
from calendar import isleap
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from hashlib import sha256
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.application.actions import ActionService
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
from app.application.intent_extraction import (
    WEEKDAYS,
    EventDraft,
    ListDraft,
    TaskDraft,
    UnsupportedDraft,
    extract_assistant_intent,
)
from app.application.language_models import (
    LanguageModelError,
    LanguageModelGateway,
    LanguageModelProviderKind,
    LanguageModelUnavailableError,
)
from app.application.tasks import TaskNotFoundError, TaskService, TaskView
from app.domain.actions import ExecutionStatus
from app.domain.events import Event, EventKind, EventSource, NewEvent, validate_event
from app.domain.tasks import NewTask


class AssistantRequestError(ValueError):
    pass


class AssistantConfirmationError(ValueError):
    pass


@dataclass(frozen=True)
class AssistantRequest:
    text: str
    profile_id: str
    actor_id: str = "local-user"
    locale: str = "en-US"
    time_zone: str = "UTC"


@dataclass(frozen=True)
class AssistantConfirmation:
    proposal_id: UUID
    confirmation_id: UUID
    token: str
    profile_id: str
    actor_id: str = "local-user"


class LocalAssistantService:
    """Local demo commands with optional model-assisted interpretation."""

    _LIST_PATTERN = re.compile(
        r"^(?:show|list|view)(?:\s+me)?(?:\s+all)?\s+(?:my\s+)?tasks[.!?\s]*$",
        re.IGNORECASE,
    )
    _CREATE_PATTERN = re.compile(
        r"^(?:add|create)(?:\s+me)?\s+(?:a\s+)?task(?:\s*:\s*|\s+)(.*)$",
        re.IGNORECASE,
    )
    _INCOMPLETE_CREATE_PATTERN = re.compile(
        r"^(?:add|create)(?:\s+me)?\s+(?:a\s+)?task[.!?\s]*$",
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
    _EVENT_PREFIX = r"^(?:add|create)(?:\s+me)?\s+(?:an?\s+)?event(?:\s*:\s*|\s+)"
    _EVENT_DATE = r"(?P<date>\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2})"
    _EVENT_SUFFIX = r"(?:\s+and\s+(?:have it\s+)?block\s+(?:the\s+)?(?:entire|whole) day)?[.!?\s]*$"
    _CREATE_EVENT_PATTERN = re.compile(
        _EVENT_PREFIX + r"(?P<title>.+?)\s+on\s+" + _EVENT_DATE + _EVENT_SUFFIX,
        re.IGNORECASE,
    )
    _DATE_FIRST_EVENT_PATTERN = re.compile(
        _EVENT_PREFIX + r"(?:on|for)\s+" + _EVENT_DATE + r"\s+called\s+(?P<title>.+?)"
        + _EVENT_SUFFIX,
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
        model: LanguageModelGateway | None = None,
    ) -> None:
        self._tasks = tasks
        self._events = events
        self._actions = actions
        self._clock = clock
        self._presenter = CommandResultPresenter(actions)
        self._local_model = (
            model
            if model is not None and model.descriptor.kind == LanguageModelProviderKind.LOCAL
            else None
        )

    def submit(self, request: AssistantRequest) -> CommandResult:
        text = " ".join(request.text.strip().split())
        if not text:
            raise AssistantRequestError("assistant request must not be blank")
        command = self._interpret(text, request)
        dispatcher = CommandDispatcher()
        dispatcher.register("tasks.list", IntentKind.READ, self._list_tasks)
        dispatcher.register("tasks.create", IntentKind.PROPOSED_MUTATION, self._create_task)
        dispatcher.register("tasks.complete", IntentKind.PROPOSED_MUTATION, self._complete_task)
        dispatcher.register("events.list", IntentKind.READ, self._list_events)
        dispatcher.register("events.create", IntentKind.PROPOSED_MUTATION, self._create_event)
        return dispatcher.dispatch(
            command,
            AuthorizationContext.local(
                actor_id=request.actor_id,
                profile_id=request.profile_id,
            ),
        )

    def confirm(self, request: AssistantConfirmation) -> CommandResult:
        proposal = self._actions.get_proposal(str(request.proposal_id))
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
                start = arguments["start_date"] or arguments["start_at"]
                display_summary = f'Created “{created_event.title}” on {start}.'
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

        if self._local_model is not None:
            try:
                draft = extract_assistant_intent(self._local_model, text, common["correlation_id"])
            except LanguageModelUnavailableError:
                # Keep the documented offline commands usable when the model service stops.
                draft = None
            except (LanguageModelError, ValueError) as error:
                raise AssistantRequestError(
                    "The local model could not extract valid task or event fields. "
                    "Try one request with the title and any dates or times stated explicitly."
                ) from error
            if isinstance(draft, UnsupportedDraft):
                raise AssistantRequestError(
                    "Ask Aria to create one task or event, or to list all tasks or events."
                )
            if isinstance(draft, ListDraft):
                name = "tasks.list" if draft.type == "list_tasks" else "events.list"
                return CommandEnvelope(intent=ReadIntent(name=name), **common)
            if isinstance(draft, (TaskDraft, EventDraft)):
                name = "tasks.create" if isinstance(draft, TaskDraft) else "events.create"
                return CommandEnvelope(
                    intent=ProposedMutationIntent(
                        name=name,
                        arguments=self._creation_arguments(draft, request.time_zone),
                        reason="The user asked Aria to create a local record.",
                    ),
                    idempotency_key=str(uuid4()),
                    **common,
                )

        event_match = (
            self._DATE_FIRST_EVENT_PATTERN.fullmatch(text)
            or self._CREATE_EVENT_PATTERN.fullmatch(text)
        )
        if event_match:
            title = event_match.group("title").strip(" .")
            if len(title) > 200:
                raise AssistantRequestError("event titles cannot exceed 200 characters")
            try:
                event_date = self._parse_event_date(event_match.group("date"), request.time_zone)
                arguments = self._event_arguments(title, event_date, request.time_zone)
            except (ValueError, OverflowError) as error:
                raise AssistantRequestError(
                    "Use a valid event date in MM/DD or YYYY-MM-DD."
                ) from error
            except ZoneInfoNotFoundError as error:
                raise AssistantRequestError("Use a valid IANA time zone for the event.") from error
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

        match = self._CREATE_PATTERN.fullmatch(text)
        if match:
            title = match.group(1).strip(" .")
            if len(title) > 200:
                raise AssistantRequestError("task titles cannot exceed 200 characters")
            return CommandEnvelope(
                intent=ProposedMutationIntent(
                    name="tasks.create",
                    arguments=self._task_arguments(title),
                    reason="The user asked Aria to create a local task.",
                ),
                idempotency_key=str(uuid4()),
                **common,
            )

        if self._INCOMPLETE_CREATE_PATTERN.fullmatch(text):
            return CommandEnvelope(
                intent=ProposedMutationIntent(
                    name="tasks.create",
                    arguments={},
                    reason="The user asked to create a task but did not provide a title.",
                ),
                idempotency_key=str(uuid4()),
                **common,
            )

        examples = (
            'Try “show my tasks”, “show my events”, “add task: Review the fictional brief”, '
            '“complete task: Review the fictional brief”, or '
            '“add event: Fictional planning session on 2026-12-05”.'
        )
        if self._local_model is not None:
            raise AssistantRequestError(f"The local model is unavailable. {examples}")
        raise AssistantRequestError(examples)

    def _creation_arguments(self, draft: TaskDraft | EventDraft, time_zone: str) -> dict:
        if draft.title is None:
            return {}
        try:
            if isinstance(draft, TaskDraft):
                arguments = self._task_arguments(draft.title)
                arguments.update(draft.model_dump(exclude={"type", "due_date"}, exclude_none=True))
                if draft.due_date:
                    arguments["due_date"] = self._parse_event_date(
                        draft.due_date, time_zone
                    ).isoformat()
                return arguments

            if not draft.date:
                return {"title": draft.title}
            day = self._parse_event_date(draft.date, time_zone)
            arguments = self._event_arguments(draft.title, day, time_zone)
            if draft.all_day is True and (draft.start_time or draft.end_time):
                raise ValueError("An all-day event cannot have start or end times.")
            if draft.all_day is False or draft.start_time or draft.end_time:
                if not draft.start_time or not draft.end_time:
                    missing = "start_time" if not draft.start_time else "end_time"
                    return {"title": draft.title, "start_date": day.isoformat(), "missing": missing}
                end_day = (
                    self._parse_event_date(draft.end_date, time_zone) if draft.end_date else day
                )
                zone = ZoneInfo(time_zone)
                arguments.update(
                    all_day=False,
                    start_date=None,
                    end_date=None,
                    start_at=self._event_timestamp(day, draft.start_time, zone),
                    end_at=self._event_timestamp(end_day, draft.end_time, zone),
                )
            elif draft.end_date:
                raise ValueError("Please specify one date for an all-day event.")

            arguments.update(draft.model_dump(
                include={"description", "location", "is_fixed", "blocks_time"}, exclude_none=True
            ))
            if draft.event_kind:
                arguments["kind"] = draft.event_kind
            validate_event(self._new_event(arguments))
            return arguments
        except (ValueError, OverflowError, ZoneInfoNotFoundError) as error:
            raise AssistantRequestError(
                "Aria could not validate the date or time. Use MM/DD or YYYY-MM-DD "
                "and give an end time after the start time for timed events."
            ) from error

    @staticmethod
    def _event_timestamp(day: date, value: str, zone: ZoneInfo) -> str:
        start = datetime.combine(day, time.fromisoformat(value), tzinfo=zone)
        if start.utcoffset() != start.replace(fold=1).utcoffset():
            raise ValueError("The event time is ambiguous or does not exist in this time zone.")
        return start.isoformat()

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
        if not title:
            return self._presenter.clarification(
                command,
                ClarificationRequest(
                    field="title",
                    question="What should the task be called?",
                    reason="A task title is required before Aria can prepare a preview.",
                ),
                reasoning=(
                    ReasoningDetail(
                        code="missing_required_field",
                        summary="No task title was included in the request.",
                    ),
                ),
                display_summary="I need a task title before I can prepare that change.",
                speakable_text="What should the task be called?",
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
        if not title:
            clarification = ClarificationRequest(
                field="title",
                question="What should the event be called?",
                reason="An event title is required before Aria can prepare a preview.",
            )
        elif arguments.get("missing") in {"start_time", "end_time"}:
            field = arguments["missing"]
            clarification = ClarificationRequest(
                field=field,
                question=f"What is the event's {field.replace('_', ' ')}?",
                reason="A timed event requires both a start and an end time.",
            )
        elif not arguments.get("start_date") and not arguments.get("start_at"):
            clarification = ClarificationRequest(
                field="start_date",
                question="What date is the event? Use MM/DD or YYYY-MM-DD.",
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
                display_summary="I need the event title and date before I can prepare that change.",
                speakable_text=clarification.question,
            )

        now = self._clock.now()
        start = arguments["start_date"] or arguments["start_at"]
        event_type = "an all-day" if arguments["all_day"] else "a timed"
        return self._presenter.proposed_mutation(
            command,
            MutationPreview(
                summary=(
                    f'Create {event_type} local event named "{title}" on {start}.'
                ),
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
                        summary="Aria validated the event details for this preview.",
                    ),
                ),
                warnings=(),
                state_hash=self._state_hash("events.create", arguments),
                proposal_expires_at=now + timedelta(minutes=15),
                confirmation_reason="Creating the event changes saved local data.",
                display_summary=f'Ready to create “{title}” on {start}.',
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

    def _parse_event_date(self, value: str, time_zone: str) -> date:
        value = value.casefold()
        weekday = value.removeprefix("this ").removeprefix("next ")
        if "/" not in value and value not in {"today", "tomorrow"} and weekday not in WEEKDAYS:
            return date.fromisoformat(value)

        today = self._clock.now().astimezone(ZoneInfo(time_zone)).date()
        if value in {"today", "tomorrow"}:
            return today + timedelta(days=value == "tomorrow")
        if weekday in WEEKDAYS:
            offset = (WEEKDAYS.index(weekday) - today.weekday()) % 7
            return today + timedelta(days=offset or (7 if value.startswith("next ") else 0))
        month, day = map(int, value.split("/"))
        # Validate month and day using a leap year so February 29 is accepted.
        date(2000, month, day)
        year = today.year + ((month, day) < (today.month, today.day))
        if (month, day) == (2, 29):
            while not isleap(year):
                year += 1
        return date(year, month, day)

    @staticmethod
    def _event_arguments(title: str, start_date: date, time_zone: str) -> dict:
        return {
            "title": title,
            "description": "",
            "kind": EventKind.EVENT.value,
            "all_day": True,
            "start_at": None,
            "end_at": None,
            "start_date": start_date.isoformat(),
            "end_date": (start_date + timedelta(days=1)).isoformat(),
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
        due_date = arguments.get("due_date")
        return NewTask(
            title=str(arguments["title"]),
            description=str(arguments.get("description", "")),
            category=str(arguments.get("category", "Personal")),
            project=arguments.get("project"),
            tags=tuple(arguments.get("tags", ())),
            start_date=None,
            due_date=date.fromisoformat(due_date) if due_date else None,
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
        }
