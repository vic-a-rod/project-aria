from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

import pytest

from app.application.actions import ActionService, ActionStateError
from app.application.assistant import (
    AssistantConfirmation,
    AssistantRequest,
    AssistantRequestError,
    LocalAssistantService,
)
from app.application.contracts import ResultStatus
from app.application.events import EventService
from app.application.profiles import ProfileService
from app.application.tasks import TaskService
from app.domain.events import EventKind, EventSource, NewEvent
from app.domain.profiles import NewProfile
from app.domain.tasks import NewTask
from app.infrastructure.action_repository import SqlAlchemyActionRepository
from app.infrastructure.database import create_database_engine, create_session_factory
from app.infrastructure.event_repository import SqlAlchemyEventRepository
from app.infrastructure.migrations_runner import upgrade_database
from app.infrastructure.profile_repository import SqlAlchemyProfileRepository
from app.infrastructure.task_repository import SqlAlchemyTaskRepository

NOW = datetime(2026, 11, 24, 9, 0, tzinfo=UTC)


@dataclass(frozen=True)
class FixedClock:
    instant: datetime = NOW

    def now(self) -> datetime:
        return self.instant

    def today(self) -> date:
        return self.instant.date()


def task(title: str) -> NewTask:
    return NewTask(
        title=title,
        description="",
        category="Personal",
        project=None,
        tags=(),
        start_date=None,
        due_date=None,
        estimated_minutes=30,
        importance=3,
        is_completed=False,
        is_fixed=False,
        recurrence=None,
        recurrence_time_zone=None,
        notes="",
    )


def service_for(session) -> LocalAssistantService:
    clock = FixedClock()
    return LocalAssistantService(
        TaskService(SqlAlchemyTaskRepository(session, "local-default"), clock),
        EventService(SqlAlchemyEventRepository(session, "local-default"), clock),
        ActionService(SqlAlchemyActionRepository(session), clock),
        clock,
    )


def test_lists_profile_tasks_with_evidence_and_reasoning(tmp_path) -> None:
    engine = create_database_engine(
        f"sqlite:///{(tmp_path / 'assistant-read.db').as_posix()}"
    )
    upgrade_database(engine)
    sessions = create_session_factory(engine)
    try:
        with sessions() as session:
            repository = SqlAlchemyTaskRepository(session, "local-default")
            repository.create(task("Review fictional launch notes"), timestamp=NOW)

            result = service_for(session).submit(
                AssistantRequest(text="show my tasks", profile_id="local-default")
            )

            assert result.status == ResultStatus.SUCCEEDED
            assert result.data["tasks"][0]["title"] == "Review fictional launch notes"
            assert result.evidence[0].source_type.value == "local_task"
            assert result.reasoning[0].code == "deterministic_priority_sort"
    finally:
        engine.dispose()


def test_create_requires_title_then_returns_non_mutating_preview(tmp_path) -> None:
    engine = create_database_engine(
        f"sqlite:///{(tmp_path / 'assistant-preview.db').as_posix()}"
    )
    upgrade_database(engine)
    sessions = create_session_factory(engine)
    try:
        with sessions() as session:
            service = service_for(session)
            clarification = service.submit(
                AssistantRequest(text="add a task", profile_id="local-default")
            )
            assert clarification.status == ResultStatus.NEEDS_CLARIFICATION
            assert clarification.clarification is not None
            assert clarification.clarification.field == "title"

            preview = service.submit(
                AssistantRequest(
                    text="add task: Draft fictional demo script",
                    profile_id="local-default",
                )
            )
            assert preview.status == ResultStatus.REQUIRES_CONFIRMATION
            assert preview.confirmation is not None
            assert preview.proposals[0].changes[0].after["title"] == (
                "Draft fictional demo script"
            )
            assert SqlAlchemyTaskRepository(session, "local-default").list() == []
    finally:
        engine.dispose()


def test_confirmation_rechecks_state_and_creates_task_once(tmp_path) -> None:
    engine = create_database_engine(
        f"sqlite:///{(tmp_path / 'assistant-confirm.db').as_posix()}"
    )
    upgrade_database(engine)
    sessions = create_session_factory(engine)
    try:
        with sessions() as session:
            service = service_for(session)
            preview = service.submit(
                AssistantRequest(
                    text="create a task Prepare fictional dashboard tour",
                    profile_id="local-default",
                )
            )
            assert preview.confirmation is not None
            proposal = preview.proposals[0]
            confirmation = preview.confirmation

            result = service.confirm(
                AssistantConfirmation(
                    proposal_id=proposal.proposal_id,
                    confirmation_id=confirmation.confirmation_id,
                    token=confirmation.token,
                    profile_id="local-default",
                )
            )

            assert result.status == ResultStatus.SUCCEEDED
            assert result.data["task"]["title"] == "Prepare fictional dashboard tour"
            assert [item.title for item in SqlAlchemyTaskRepository(
                session, "local-default"
            ).list()] == ["Prepare fictional dashboard tour"]

            with pytest.raises(ActionStateError, match="already been used"):
                service.confirm(
                    AssistantConfirmation(
                        proposal_id=proposal.proposal_id,
                        confirmation_id=confirmation.confirmation_id,
                        token=confirmation.token,
                        profile_id="local-default",
                    )
                )
    finally:
        engine.dispose()


def test_unknown_request_fails_with_supported_examples(tmp_path) -> None:
    engine = create_database_engine(
        f"sqlite:///{(tmp_path / 'assistant-unknown.db').as_posix()}"
    )
    upgrade_database(engine)
    sessions = create_session_factory(engine)
    try:
        with sessions() as session:
            with pytest.raises(AssistantRequestError, match="show my tasks"):
                service_for(session).submit(
                    AssistantRequest(
                        text="do something unspecified",
                        profile_id="local-default",
                    )
                )
    finally:
        engine.dispose()


def test_lists_profile_events_with_provenance(tmp_path) -> None:
    engine = create_database_engine(
        f"sqlite:///{(tmp_path / 'assistant-events-read.db').as_posix()}"
    )
    upgrade_database(engine)
    sessions = create_session_factory(engine)
    try:
        with sessions() as session:
            repository = SqlAlchemyEventRepository(session, "local-default")
            repository.create(
                NewEvent(
                    title="Fictional portfolio review",
                    description="",
                    kind=EventKind.EVENT,
                    all_day=True,
                    start_at=None,
                    end_at=None,
                    start_date=date(2026, 12, 5),
                    end_date=date(2026, 12, 6),
                    time_zone="America/Phoenix",
                    is_fixed=True,
                    blocks_time=True,
                    recurrence_rule=None,
                    recurrence_time_zone=None,
                    location="",
                    calendar_name="Personal",
                    source_type=EventSource.LOCAL,
                    source_reference=None,
                ),
                timestamp=NOW,
            )
            other_profile = ProfileService(
                SqlAlchemyProfileRepository(session), FixedClock()
            ).create(NewProfile(display_name="Fictional Second Tester"))
            SqlAlchemyEventRepository(session, other_profile.id).create(
                NewEvent(
                    title="Other profile event",
                    description="",
                    kind=EventKind.EVENT,
                    all_day=True,
                    start_at=None,
                    end_at=None,
                    start_date=date(2026, 12, 7),
                    end_date=date(2026, 12, 8),
                    time_zone="America/Phoenix",
                    is_fixed=True,
                    blocks_time=True,
                    recurrence_rule=None,
                    recurrence_time_zone=None,
                    location="",
                    calendar_name="Personal",
                    source_type=EventSource.LOCAL,
                    source_reference=None,
                ),
                timestamp=NOW,
            )

            result = service_for(session).submit(
                AssistantRequest(text="show my events", profile_id="local-default")
            )

            assert result.status == ResultStatus.SUCCEEDED
            assert result.data["events"][0]["title"] == "Fictional portfolio review"
            assert len(result.data["events"]) == 1
            assert result.data["events"][0]["source_type"] == "local"
            assert result.evidence[0].source_type.value == "local_event"
    finally:
        engine.dispose()


def test_event_preview_clarifies_date_and_does_not_mutate(tmp_path) -> None:
    engine = create_database_engine(
        f"sqlite:///{(tmp_path / 'assistant-events-preview.db').as_posix()}"
    )
    upgrade_database(engine)
    sessions = create_session_factory(engine)
    try:
        with sessions() as session:
            service = service_for(session)
            clarification = service.submit(
                AssistantRequest(
                    text="add event: Fictional planning session",
                    profile_id="local-default",
                )
            )
            assert clarification.status == ResultStatus.NEEDS_CLARIFICATION
            assert clarification.clarification is not None
            assert clarification.clarification.field == "start_date"

            preview = service.submit(
                AssistantRequest(
                    text="add event: Fictional planning session on 2026-12-05",
                    profile_id="local-default",
                    time_zone="America/Phoenix",
                )
            )
            assert preview.status == ResultStatus.REQUIRES_CONFIRMATION
            assert preview.proposals[0].arguments["start_date"] == "2026-12-05"
            assert SqlAlchemyEventRepository(session, "local-default").list() == []
    finally:
        engine.dispose()


def test_event_confirmation_creates_once_in_active_profile(tmp_path) -> None:
    engine = create_database_engine(
        f"sqlite:///{(tmp_path / 'assistant-events-confirm.db').as_posix()}"
    )
    upgrade_database(engine)
    sessions = create_session_factory(engine)
    try:
        with sessions() as session:
            service = service_for(session)
            preview = service.submit(
                AssistantRequest(
                    text="create an event Fictional demo on 2026-12-06",
                    profile_id="local-default",
                    time_zone="America/Phoenix",
                )
            )
            assert preview.confirmation is not None
            confirmation = preview.confirmation
            proposal = preview.proposals[0]

            result = service.confirm(
                AssistantConfirmation(
                    proposal_id=proposal.proposal_id,
                    confirmation_id=confirmation.confirmation_id,
                    token=confirmation.token,
                    profile_id="local-default",
                )
            )

            assert result.status == ResultStatus.SUCCEEDED
            assert result.data["event"]["title"] == "Fictional demo"
            saved = SqlAlchemyEventRepository(session, "local-default").list()
            assert [event.title for event in saved] == ["Fictional demo"]
            assert saved[0].start_date == date(2026, 12, 6)

            with pytest.raises(ActionStateError, match="already been used"):
                service.confirm(
                    AssistantConfirmation(
                        proposal_id=proposal.proposal_id,
                        confirmation_id=confirmation.confirmation_id,
                        token=confirmation.token,
                        profile_id="local-default",
                    )
                )
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    ("text", "title", "start", "end"),
    [
        (
            "add an event for 12/21 called fictional winter workshop "
            "and have it block the entire day",
            "fictional winter workshop",
            "2026-12-21",
            "2026-12-22",
        ),
        ("add event: Fictional review on 1/2", "Fictional review", "2027-01-02", "2027-01-03"),
        ("add event for 2/29 called Leap day", "Leap day", "2028-02-29", "2028-03-01"),
    ],
)
def test_event_preview_parses_short_dates_and_whole_day_requests(
    tmp_path, text: str, title: str, start: str, end: str
) -> None:
    engine = create_database_engine(f"sqlite:///{tmp_path / 'event-dates.db'}")
    upgrade_database(engine)
    sessions = create_session_factory(engine)
    try:
        with sessions() as session:
            result = service_for(session).submit(AssistantRequest(text, "local-default"))
            assert result.status == ResultStatus.REQUIRES_CONFIRMATION
            arguments = result.proposals[0].arguments
            assert arguments["title"] == title
            assert arguments["start_date"] == start
            assert arguments["end_date"] == end
            assert arguments["all_day"] is True
            assert arguments["blocks_time"] is True
            assert SqlAlchemyEventRepository(session, "local-default").list() == []
    finally:
        engine.dispose()


def test_task_completion_preview_requires_one_exact_profile_match(tmp_path) -> None:
    engine = create_database_engine(
        f"sqlite:///{(tmp_path / 'assistant-complete-preview.db').as_posix()}"
    )
    upgrade_database(engine)
    sessions = create_session_factory(engine)
    try:
        with sessions() as session:
            repository = SqlAlchemyTaskRepository(session, "local-default")
            first = repository.create(task("Review fictional brief"), timestamp=NOW)
            repository.create(task("Review fictional brief"), timestamp=NOW)
            service = service_for(session)

            ambiguous = service.submit(
                AssistantRequest(
                    text="complete task: Review fictional brief",
                    profile_id="local-default",
                )
            )
            assert ambiguous.status == ResultStatus.NEEDS_CLARIFICATION
            assert ambiguous.clarification is not None
            assert ambiguous.clarification.field == "task_id"
            assert len(ambiguous.clarification.options) == 2

            preview = service.submit(
                AssistantRequest(
                    text=f"complete task #{first.id}",
                    profile_id="local-default",
                )
            )
            assert preview.status == ResultStatus.REQUIRES_CONFIRMATION
            assert preview.proposals[0].target is not None
            assert preview.proposals[0].target.resource_id == str(first.id)
            assert repository.list(completed=True) == []
    finally:
        engine.dispose()


def test_task_completion_confirmation_revalidates_and_completes_once(tmp_path) -> None:
    engine = create_database_engine(
        f"sqlite:///{(tmp_path / 'assistant-complete-confirm.db').as_posix()}"
    )
    upgrade_database(engine)
    sessions = create_session_factory(engine)
    try:
        with sessions() as session:
            repository = SqlAlchemyTaskRepository(session, "local-default")
            created = repository.create(task("Finish fictional walkthrough"), timestamp=NOW)
            service = service_for(session)
            preview = service.submit(
                AssistantRequest(
                    text="finish task: Finish fictional walkthrough",
                    profile_id="local-default",
                )
            )
            assert preview.confirmation is not None
            confirmation = preview.confirmation
            proposal = preview.proposals[0]

            result = service.confirm(
                AssistantConfirmation(
                    proposal_id=proposal.proposal_id,
                    confirmation_id=confirmation.confirmation_id,
                    token=confirmation.token,
                    profile_id="local-default",
                )
            )

            assert result.status == ResultStatus.SUCCEEDED
            assert result.command_name == "tasks.complete"
            assert result.data["task"]["is_completed"] is True
            completed = repository.list(completed=True)
            assert [item.id for item in completed] == [created.id]

            with pytest.raises(ActionStateError, match="already been used"):
                service.confirm(
                    AssistantConfirmation(
                        proposal_id=proposal.proposal_id,
                        confirmation_id=confirmation.confirmation_id,
                        token=confirmation.token,
                        profile_id="local-default",
                    )
                )
    finally:
        engine.dispose()


def test_task_completion_cannot_discover_another_profiles_task(tmp_path) -> None:
    engine = create_database_engine(
        f"sqlite:///{(tmp_path / 'assistant-complete-profile.db').as_posix()}"
    )
    upgrade_database(engine)
    sessions = create_session_factory(engine)
    try:
        with sessions() as session:
            other_profile = ProfileService(
                SqlAlchemyProfileRepository(session), FixedClock()
            ).create(NewProfile(display_name="Fictional Separate Profile"))
            SqlAlchemyTaskRepository(session, other_profile.id).create(
                task("Other profile private task"), timestamp=NOW
            )

            result = service_for(session).submit(
                AssistantRequest(
                    text="complete task: Other profile private task",
                    profile_id="local-default",
                )
            )

            assert result.status == ResultStatus.NEEDS_CLARIFICATION
            assert result.clarification is not None
            assert "could not find" in result.clarification.question.lower()
            assert result.proposals == ()
    finally:
        engine.dispose()


def test_task_completion_rejects_confirmation_after_state_changes(tmp_path) -> None:
    engine = create_database_engine(
        f"sqlite:///{(tmp_path / 'assistant-complete-stale.db').as_posix()}"
    )
    upgrade_database(engine)
    sessions = create_session_factory(engine)
    try:
        with sessions() as session:
            repository = SqlAlchemyTaskRepository(session, "local-default")
            created = repository.create(task("Review fictional changes"), timestamp=NOW)
            service = service_for(session)
            preview = service.submit(
                AssistantRequest(
                    text="complete task: Review fictional changes",
                    profile_id="local-default",
                )
            )
            assert preview.confirmation is not None
            repository.update(
                created.id,
                {"notes": "Fictional intervening edit"},
                timestamp=NOW + timedelta(minutes=1),
            )

            with pytest.raises(ActionStateError, match="target state has changed"):
                service.confirm(
                    AssistantConfirmation(
                        proposal_id=preview.proposals[0].proposal_id,
                        confirmation_id=preview.confirmation.confirmation_id,
                        token=preview.confirmation.token,
                        profile_id="local-default",
                    )
                )

            assert repository.list(completed=True) == []
    finally:
        engine.dispose()
