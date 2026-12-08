import json
from dataclasses import dataclass
from datetime import UTC, date, datetime
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.application.language_models import LanguageModelResponse, LanguageModelUnavailableError
from app.config import Settings
from app.factory import create_app
from app.infrastructure.database import create_database_engine, create_session_factory


@dataclass(frozen=True)
class FixedClock:
    instant: datetime

    def now(self) -> datetime:
        return self.instant

    def today(self) -> date:
        return self.instant.date()


def test_default_settings_are_local_only() -> None:
    settings = Settings.model_construct()

    assert settings.api_host == "127.0.0.1"
    assert settings.allowed_origins == ["http://localhost:5173"]
    assert settings.database_url == "sqlite:///./aria.db"
    assert settings.local_model == ""


def test_optional_model_lists_only_the_active_profile_and_cannot_mutate(tmp_path) -> None:
    app = create_app(Settings(
        database_url=f"sqlite:///{tmp_path / 'model.db'}",
        local_model="fictional-model",
        _env_file=None,
    ))
    assert app.state.language_model.descriptor.model == "fictional-model"

    with TestClient(app) as client:
        assert client.post(
            "/api/tasks", json={"title": "Fictional default task"}
        ).status_code == 201
        profile = client.post("/api/profiles", json={"display_name": "Fictional demo"}).json()
        headers = {"X-Aria-Profile-ID": profile["id"]}
        assert client.post(
            "/api/tasks", headers=headers, json={"title": "Fictional demo task"}
        ).status_code == 201
        endpoint = "/api/assistant/messages"

        def answer(request):
            assert request.allowed_command_names == (
                "tasks.create", "events.create", "tasks.list", "events.list"
            )
            assert request.context == ()
            return LanguageModelResponse(
                request.correlation_id,
                '{"type":"list_tasks"}',
            )

        with patch("app.infrastructure.language_model.LlamaCppLanguageModelAdapter.generate",
                   side_effect=answer) as generate:
            result = client.post(endpoint, headers=headers, json={
                "text": "Could you pull up everything on my to-do list?",
            })
            assert result.status_code == 200
            assert [task["title"] for task in result.json()["data"]["tasks"]] == [
                "Fictional demo task"
            ]
            generate.side_effect = lambda request: LanguageModelResponse(
                request.correlation_id,
                '{"kind":"proposed_mutation","name":"tasks.create","target":null,'
                '"arguments":{"title":"Fictional unwanted task"},"reason":"Test"}',
            )
            assert client.post(
                endpoint, headers=headers, json={"text": "Please make a new to-do."}
            ).status_code == 422
            generate.side_effect = LanguageModelUnavailableError("offline")
            unavailable = client.post(
                endpoint, headers=headers, json={"text": "Could you pull up my to-do list?"}
            )
            assert unavailable.status_code == 422
            assert "local model is unavailable" in unavailable.json()["detail"]
            assert client.post(
                endpoint, headers=headers, json={"text": "show my tasks"}
            ).status_code == 200
            assert generate.call_count == 3

        assert len(client.get("/api/tasks", headers=headers).json()) == 1


def test_app_instances_use_isolated_database_configuration(tmp_path) -> None:
    clock = FixedClock(datetime(2026, 11, 9, 17, 0, tzinfo=UTC))
    first_settings = Settings(
        database_url=f"sqlite:///{(tmp_path / 'first.db').as_posix()}",
        _env_file=None,
    )
    first_engine = create_database_engine(first_settings.database_url)
    first_sessions = create_session_factory(first_engine)
    first = create_app(
        first_settings,
        engine=first_engine,
        session_factory=first_sessions,
        clock=clock,
    )

    second_settings = Settings(
        database_url=f"sqlite:///{(tmp_path / 'second.db').as_posix()}",
        _env_file=None,
    )
    second_engine = create_database_engine(second_settings.database_url)
    second_sessions = create_session_factory(second_engine)
    second = create_app(
        second_settings,
        engine=second_engine,
        session_factory=second_sessions,
        clock=clock,
    )

    assert first.state.settings is first_settings
    assert first.state.engine is first_engine
    assert first.state.session_factory is first_sessions
    assert first.state.clock is clock

    with TestClient(first) as first_client:
        response = first_client.post("/api/tasks", json={"title": "Fictional first task"})
        assert response.status_code == 201

    with TestClient(second) as second_client:
        response = second_client.get("/api/tasks")
        assert response.status_code == 200
        assert response.json() == []


@pytest.mark.parametrize(
    ("text", "draft", "collection", "expected"),
    [
        (
            "add an event for 12/21 called fictional winter workshop "
            "and have it block the entire day",
            {
                "type": "event", "title": "Fictional Winter Workshop", "date": "12/21",
                "all_day": True, "blocks_time": True,
            },
            "events",
            {"title": "Fictional Winter Workshop", "start_date": "2026-12-21",
             "end_date": "2026-12-22", "all_day": True, "blocks_time": True},
        ),
        (
            "I'd like a fictional check-in at Oak Studio tomorrow from 2 to 3 PM.",
            {
                "type": "event", "title": "Fictional check-in", "date": "tomorrow",
                "start_time": "14:00", "end_time": "15:00", "location": "Oak Studio",
                "event_kind": "appointment",
            },
            "events",
            {"title": "Fictional check-in", "start_at": "2026-11-10T21:00:00Z",
             "end_at": "2026-11-10T22:00:00Z", "location": "Oak Studio", "kind": "appointment"},
        ),
        (
            "On my to-do list: Review the fictional brief by tomorrow, 45 minutes.",
            {"type": "task", "title": "Review the fictional brief", "due_date": "tomorrow",
             "estimated_minutes": 45},
            "tasks",
            {"title": "Review the fictional brief", "due_date": "2026-11-10",
             "estimated_minutes": 45},
        ),
        (
            "Schedule a task to finish the fictional coursework this weekend on Sunday. "
            "It should take about three hours.",
            {"type": "task", "title": "Finish the fictional coursework",
             "category": "Personal", "estimated_minutes": 180},
            "tasks",
            {"title": "Finish the fictional coursework", "due_date": "2026-11-15",
             "category": "Education", "estimated_minutes": 180},
        ),
        (
            "Make a task to review fictional homework for this Sunday, category Volunteer.",
            {"type": "task", "title": "Review fictional homework",
             "category": "Volunteer", "due_date": "this sunday"},
            "tasks",
            {"title": "Review fictional homework", "due_date": "2026-11-15",
             "category": "Volunteer"},
        ),
    ],
)
def test_model_creation_fields_are_previewed_and_persist_only_after_confirmation(
    tmp_path, text, draft, collection, expected
) -> None:
    app = create_app(
        Settings(database_url=f"sqlite:///{tmp_path / 'model.db'}", local_model="fictional-model"),
        clock=FixedClock(datetime(2026, 11, 9, 17, 0, tzinfo=UTC)),
    )
    endpoint = "/api/assistant/messages"
    payload = {"text": text, "time_zone": "America/Phoenix"}

    def answer(request):
        assert request.user_text == text
        assert request.context == ()
        assert request.allowed_command_names == (
            "tasks.create", "events.create", "tasks.list", "events.list"
        )
        assert request.response_schema is not None
        return LanguageModelResponse(request.correlation_id, json.dumps(draft))

    with TestClient(app) as client, patch(
        "app.infrastructure.language_model.LlamaCppLanguageModelAdapter.generate",
        side_effect=answer,
    ) as generate:
        response = client.post(endpoint, json=payload)
        assert response.status_code == 200
        preview = response.json()
        assert preview["status"] == "requires_confirmation"
        assert client.get(f"/api/{collection}").json() == []

        confirmation = preview["confirmation"]
        response = client.post(
            "/api/assistant/confirmations",
            json={key: confirmation[key] for key in ("proposal_id", "confirmation_id", "token")},
        )
        assert response.status_code == 200
        records = client.get(f"/api/{collection}").json()
        assert len(records) == 1
        assert {key: records[0][key] for key in expected} == expected
        assert generate.call_count == 1

        generate.side_effect = lambda request: LanguageModelResponse(
            request.correlation_id, json.dumps({**draft, "profile_id": "other-profile"})
        )
        assert client.post(endpoint, json=payload).status_code == 422
        assert client.get(f"/api/{collection}").json() == records


def test_model_invented_end_time_cannot_complete_event_preview(tmp_path) -> None:
    app = create_app(Settings(
        database_url=f"sqlite:///{tmp_path / 'model.db'}",
        local_model="fictional-model",
    ))

    def answer(request):
        return LanguageModelResponse(
            request.correlation_id,
            '{"type":"event","title":"Fictional Coffee","date":"5/6",'
            '"start_time":"10:00","end_time":"11:00","location":"Somewhere"}',
        )

    with TestClient(app) as client, patch(
        "app.infrastructure.language_model.LlamaCppLanguageModelAdapter.generate",
        side_effect=answer,
    ):
        result = client.post("/api/assistant/messages", json={
            "text": "Calendar entry: Fictional Coffee, 5/6 at 10 AM.",
        })
        assert result.status_code == 200
        assert result.json()["status"] == "needs_clarification"
        assert result.json()["clarification"]["field"] == "end_time"
        assert result.json()["proposals"] == []
        assert client.get("/api/events").json() == []


def test_model_rechecks_stated_task_details_missing_from_first_draft(tmp_path) -> None:
    app = create_app(
        Settings(database_url=f"sqlite:///{tmp_path / 'model.db'}", local_model="fictional-model"),
        clock=FixedClock(datetime(2026, 11, 9, 17, 0, tzinfo=UTC)),
    )
    text = "I'd like to review the fictional brief by tomorrow. Budget 45 minutes."

    def answer(request):
        assert request.user_text == text
        if request.allowed_command_names == ("tasks.create",):
            assert request.response_schema["required"] == ["due_date", "estimated_minutes"]
            content = '{"due_date":"tomorrow","estimated_minutes":45}'
        else:
            content = '{"type":"task","title":"Review the fictional brief"}'
        return LanguageModelResponse(request.correlation_id, content)

    with TestClient(app) as client, patch(
        "app.infrastructure.language_model.LlamaCppLanguageModelAdapter.generate",
        side_effect=answer,
    ) as generate:
        result = client.post("/api/assistant/messages", json={"text": text})
        assert result.status_code == 200
        preview = result.json()
        assert preview["status"] == "requires_confirmation"
        assert preview["proposals"][0]["arguments"]["due_date"] == "2026-11-10"
        assert preview["proposals"][0]["arguments"]["estimated_minutes"] == 45
        assert generate.call_count == 2
        assert client.get("/api/tasks").json() == []

