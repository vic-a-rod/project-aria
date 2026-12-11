import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from os import getenv
from threading import Event, Thread
from time import monotonic
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.application.language_models import LanguageModelRequest, LanguageModelUnavailableError
from app.config import Settings
from app.factory import create_app
from app.infrastructure import ollama

MODEL = "qwen3:4b-instruct-2507-q4_K_M"
MESSAGES = "/api/assistant/messages"
CONFIRM = "/api/assistant/confirmations"


@dataclass(frozen=True)
class FixedClock:
    def now(self) -> datetime:
        return datetime(2026, 11, 9, 17, tzinfo=UTC)

    def today(self) -> date:
        return self.now().date()


@dataclass
class FakeOllama:
    output: object = field(default_factory=lambda: {"result": "unsupported"})
    mode: str = "normal"
    chat_entered: Event = field(default_factory=Event)
    release_chat: Event = field(default_factory=Event)
    requests: list[tuple[str, str, dict]] = field(default_factory=list)

    def response(self, path: str, body: dict) -> tuple[int, bytes]:
        if path == "/api/status":
            result = {"cloud": {"disabled": self.mode != "cloud"}}
        elif path == "/api/show":
            result = {"details": {"family": "qwen3"}}
            if self.mode == "remote":
                result["remote_host"] = "https://fictional.invalid"
        elif path == "/api/chat":
            self.chat_entered.set()
            if self.mode == "timeout":
                self.release_chat.wait(3)
            if self.mode == "redirect":
                return 307, b"{}"
            if self.mode == "broken":
                return 200, b"invalid fictional JSON"
            message = {"role": "assistant", "content": json.dumps(self.output)}
            if self.mode == "tool":
                message["tool_calls"] = [{"function": {"name": "fictional_tool"}}]
            result = {"done": True, "model": body["model"], "message": message}
        else:
            return 404, b"{}"
        return 200, json.dumps(result).encode()


@pytest.fixture
def runtime(monkeypatch):
    fake = FakeOllama()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.reply()

        def do_POST(self):
            self.reply()

        def reply(self):
            length = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(length)) if length else {}
            fake.requests.append((self.path, self.headers["Host"], body))
            status, data = fake.response(self.path, body)
            with suppress(OSError):
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                if status == 307:
                    self.send_header("Location", "/redirected")
                self.end_headers()
                self.wfile.write(data)

        def log_message(self, *_args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        assert ollama._PORT == 11434
        monkeypatch.setattr(ollama, "_PORT", server.server_port)
        worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        worker.start()
        try:
            yield fake
        finally:
            fake.release_chat.set()
            server.shutdown()
            worker.join()


def make_app(tmp_path, *, enabled=True, timeout=2, model=MODEL):
    return create_app(
        Settings(
            database_url=f"sqlite:///{(tmp_path / 'fictional-ollama.db').as_posix()}",
            local_model_enabled=enabled,
            local_model_name=model,
            local_model_timeout_seconds=timeout,
            _env_file=None,
        ),
        clock=FixedClock(),
    )


def send(client, text, **extra):
    return client.post(MESSAGES, json={"text": text, **extra})


def task_draft(**fields):
    return {"operation": "tasks.create", "title": "Fictional library review", **fields}


def test_task_draft_is_previewed_then_saved_with_local_scope(runtime, monkeypatch, tmp_path):
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("NO_PROXY", "")
    runtime.output = {
        "result": "draft",
        "draft": task_draft(
            due_date="12/05", estimated_minutes=90, category="school", importance="Required"
        ),
    }
    text = "I need a fictional library review for school by 12/05. It takes 90 minutes."
    with TestClient(make_app(tmp_path, model="fictional-model:q4")) as client:
        profile = client.post(
            "/api/profiles", json={"display_name": "Fictional local profile"}
        ).raise_for_status().json()
        headers = {"X-Aria-Profile-ID": profile["id"], "X-Aria-Actor": "fictional-local-actor"}
        preview = client.post(
            MESSAGES, headers=headers, json={"text": text}
        ).raise_for_status().json()
        assert preview["status"] == "requires_confirmation"
        assert client.get("/api/tasks", headers=headers).raise_for_status().json() == []
        confirmed = client.post(
            CONFIRM, headers=headers, json=preview["confirmation"]
        ).raise_for_status().json()
        [saved] = client.get("/api/tasks", headers=headers).raise_for_status().json()
        assert client.get("/api/tasks").raise_for_status().json() == []

    expected = {
        "title": "Fictional library review", "due_date": "2026-12-05",
        "estimated_minutes": 90, "category": "Education", "importance": 4,
    }
    proposed_fields = preview["proposals"][0]["changes"][0]["after"]
    for record in (proposed_fields, confirmed["data"]["task"], saved):
        assert {key: record[key] for key in expected} == expected
    assert [path for path, _, _ in runtime.requests] == ["/api/status", "/api/show", "/api/chat"]
    assert runtime.requests[1][2] == {"model": "fictional-model:q4"}
    _, host, payload = runtime.requests[-1]
    assert host.startswith("127.0.0.1:")
    assert payload["model"] == "fictional-model:q4"
    assert payload["format"]["discriminator"]["propertyName"] == "result"
    assert payload["options"]["num_ctx"] == 4096
    assert payload["stream"] is False
    assert payload["messages"][-1] == {"role": "user", "content": text}
    assert "tools" not in payload
    assert "fictional-local-actor" not in json.dumps(payload)
    assert profile["id"] not in json.dumps(payload)


def test_event_clarification_and_year_reply_preserve_the_draft_without_model(runtime, tmp_path):
    runtime.output = {
        "result": "clarification",
        "draft": {
            "operation": "events.create", "title": "Fictional workshop",
            "event_kind": "commitment", "location": "Fictional library", "blocks_time": False,
        },
        "field": "start_date",
    }
    with TestClient(make_app(tmp_path)) as client:
        result = send(
            client, "Reserve an all-day fictional workshop at the library."
        ).raise_for_status().json()
        for answer, field_name in [("January 15", "start_date"), ("2027", "year")]:
            assert result["status"] == "needs_clarification"
            assert result["clarification"]["field"] == field_name
            result = send(
                client, answer,
                follow_up={
                    "request_text": result["data"]["request_text"],
                    "field": field_name,
                    "draft": result["data"]["model_draft"],
                },
            ).raise_for_status().json()

        assert result["status"] == "requires_confirmation"
        assert client.get("/api/events").raise_for_status().json() == []
        client.post(CONFIRM, json=result["confirmation"]).raise_for_status()
        [saved] = client.get("/api/events").raise_for_status().json()
        assert saved["start_date"] == "2027-01-15"
        assert saved["location"] == "Fictional library"
        assert saved["kind"] == "commitment"
        assert saved["blocks_time"] is False
        assert saved["all_day"] is True
    assert [path for path, _, _ in runtime.requests].count("/api/chat") == 1


def test_disabled_mode_and_explicit_read_stay_deterministic(runtime, tmp_path):
    with TestClient(make_app(tmp_path, enabled=False)) as client:
        assert send(client, "add task: Fictional offline task").json()["status"] == (
            "requires_confirmation"
        )
    with TestClient(make_app(tmp_path, enabled=True)) as client:
        assert send(client, "show my tasks").json()["status"] == "succeeded"
    assert runtime.requests == []


def test_explicit_task_fields_and_bad_timezone_never_go_to_the_model(runtime, tmp_path):
    with TestClient(make_app(tmp_path)) as client:
        preview = send(
            client, "add a school task: Fictional review due 12/05, estimated 90 minutes"
        ).raise_for_status().json()
        fields = preview["proposals"][0]["changes"][0]["after"]
        assert (fields["category"], fields["due_date"], fields["estimated_minutes"]) == (
            "Education", "2026-12-05", 90
        )
        assert send(client, "Fictional request", time_zone="Invalid/Zone").status_code == 422
    assert runtime.requests == []


@pytest.mark.parametrize("failure", ["cloud", "remote", "redirect", "timeout"])
def test_unavailable_runtime_falls_back_without_following_redirects(runtime, tmp_path, failure):
    runtime.mode = failure
    with TestClient(make_app(tmp_path, timeout=0.3 if failure == "timeout" else 2)) as client:
        preview = send(client, "add task: Fictional fallback").raise_for_status().json()
        assert preview["proposals"][0]["changes"][0]["after"]["title"] == "Fictional fallback"
    paths = [path for path, _, _ in runtime.requests]
    assert "/redirected" not in paths
    if failure in {"cloud", "remote"}:
        assert "/api/chat" not in paths


@pytest.mark.parametrize(
    "output",
    [
        {"result": "draft", "draft": task_draft(profile_id="fictional-profile")},
        {"result": "draft", "draft": task_draft(estimated_minutes="90")},
        {"result": "draft", "draft": {"operation": "tasks.delete"}},
        {"result": "draft", "draft": task_draft(estimated_minutes=1450)},
        {"result": "draft", "draft": task_draft(), "confirmation_token": "fictional"},
        {"result": "clarification", "field": "start_date", "draft": task_draft()},
        {"result": "clarification", "field": "title", "draft": task_draft()},
    ],
)
def test_invalid_output_cannot_create_a_task(runtime, tmp_path, output):
    runtime.output = output
    with TestClient(make_app(tmp_path)) as client:
        response = send(client, "add task: Fictional untrusted request")
        assert response.status_code == 422
        assert response.json()["detail"] == "Aria could not validate the local model's draft."
        assert client.get("/api/tasks").raise_for_status().json() == []


@pytest.mark.parametrize("mode", ["broken", "tool"])
def test_malformed_transport_or_tool_request_cannot_create_a_task(runtime, tmp_path, mode):
    runtime.output = {"result": "draft", "draft": task_draft()}
    runtime.mode = mode
    with TestClient(make_app(tmp_path)) as client:
        assert send(client, "I need a fictional task.").status_code == 422
        assert client.get("/api/tasks").raise_for_status().json() == []


def test_model_does_not_infer_an_explicit_past_date(runtime, tmp_path):
    runtime.output = {
        "result": "draft",
        "draft": {"operation": "events.create", "title": "Fictional", "start_date": "2027-01-15"},
    }
    with TestClient(make_app(tmp_path)) as client:
        clarification = send(
            client, "Reserve an all-day fictional event on 01/15."
        ).raise_for_status().json()
        assert clarification["clarification"]["field"] == "year"
        assert clarification["data"]["model_draft"]["start_date"] == "01/15"
        assert client.get("/api/events").raise_for_status().json() == []


def test_disabled_model_keeps_timed_event_out_of_all_day_fallback(tmp_path):
    with TestClient(make_app(tmp_path, enabled=False)) as client:
        response = send(client, "add event: Fictional meeting on 12/18 from 2-4pm")
        assert response.status_code == 422
        assert client.get("/api/events").raise_for_status().json() == []


@pytest.mark.parametrize(
    ("date_text", "model_date", "time_text", "answers", "expected_date"),
    [
        ("12/18", "12/18", "from 2-4pm", [], "2026-12-18"),
        ("12-18", "12-18", "from 14:00 to 16:00", [], "2026-12-18"),
        ("December 18", None, "from 2-4pm", [], "2026-12-18"),
        ("18 Dec. 2028", "12/18", "from 2-4pm", [], "2028-12-18"),
        ("12/18", "12/18", "from 2 to 4", [("time_range", "2 p.m. to 4 p.m.")], "2026-12-18"),
        (
            "January 15th", None, "at 2 pm",
            [("year", "2027"), ("time_range", "2–4 PM")], "2027-01-15",
        ),
    ],
)
def test_timed_event_preview_and_confirmation(
    runtime, tmp_path, date_text, model_date, time_text, answers, expected_date,
):
    runtime.output = {
        "result": "draft",
        "draft": {
            "operation": "events.create",
            "title": "Fictional celebration",
            "start_date": model_date,
        },
    }
    if model_date is None:
        runtime.output.update(result="clarification", field="start_date")
    with TestClient(make_app(tmp_path)) as client:
        result = send(
            client, f"I need to remember to attend the fictional celebration on {date_text} "
            f"{time_text}.", time_zone="America/Phoenix",
        ).raise_for_status().json()
        for field_name, reply in answers:
            assert result["status"] == "needs_clarification"
            assert result["clarification"]["field"] == field_name
            result = send(
                client, reply, time_zone="America/Phoenix",
                follow_up={
                    "request_text": result["data"]["request_text"],
                    "field": field_name,
                    "draft": result["data"]["model_draft"],
                },
            ).raise_for_status().json()
        assert result["status"] == "requires_confirmation"
        preview = result["proposals"][0]["changes"][0]["after"]
        assert preview["all_day"] is False
        assert preview["start_at"] == f"{expected_date}T14:00:00-07:00"
        assert preview["end_at"] == f"{expected_date}T16:00:00-07:00"
        assert client.get("/api/events").raise_for_status().json() == []
        client.post(CONFIRM, json=result["confirmation"]).raise_for_status()
        [saved] = client.get("/api/events").raise_for_status().json()
        assert saved["all_day"] is False
        assert saved["start_at"] == f"{expected_date}T21:00:00Z"
        assert saved["end_at"] == f"{expected_date}T23:00:00Z"
    assert [path for path, _, _ in runtime.requests].count("/api/chat") == 1


def test_adapter_has_a_deadline_and_only_one_request_in_flight(runtime):
    runtime.mode = "timeout"
    adapter = ollama.OllamaLanguageModelAdapter(model=MODEL, timeout=0.45)
    request = LanguageModelRequest(
        correlation_id=uuid4(),
        system_instruction="Only fictional text.",
        user_text="Fixture",
        allowed_command_names=("tasks.create",),
        output_schema={"type": "object"},
    )
    start = monotonic()
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(adapter.generate, request)
        assert runtime.chat_entered.wait(2)
        with pytest.raises(LanguageModelUnavailableError, match="busy"):
            adapter.generate(request)
        with pytest.raises(LanguageModelUnavailableError):
            first.result(timeout=2)
    assert monotonic() - start < 2
    assert [path for path, _, _ in runtime.requests].count("/api/chat") == 1


@pytest.mark.skipif(
    getenv("ARIA_TEST_LIVE_OLLAMA") != "1",
    reason="requires the cloud-disabled local Qwen runtime",
)
def test_live_qwen_extracts_creation_fields_and_uses_confirmation(tmp_path):
    with TestClient(make_app(tmp_path, timeout=25)) as client:
        task = send(
            client,
            "I need to review the fictional syllabus for school by 12/28/2026. "
            "Budget an hour and a half, and mark it Required.",
        ).raise_for_status().json()
        assert task["status"] == "requires_confirmation"
        assert client.get("/api/tasks").raise_for_status().json() == []
        assert client.post(
            CONFIRM, json={**task["confirmation"], "token": "fictional-invalid-token"}
        ).status_code == 409
        assert client.get("/api/tasks").raise_for_status().json() == []
        client.post(CONFIRM, json=task["confirmation"]).raise_for_status()
        assert client.post(CONFIRM, json=task["confirmation"]).status_code == 409
        [saved_task] = client.get("/api/tasks").raise_for_status().json()
        assert saved_task["due_date"] == "2026-12-28"
        assert saved_task["estimated_minutes"] == 90
        assert saved_task["category"] == "Education"
        assert saved_task["importance"] == 4

        missing = send(
            client,
            "Could you put the fictional star-chart workshop on my calendar "
            "as an all-day commitment at Fictional Library? It should not block availability.",
        ).raise_for_status().json()
        assert missing["status"] == "needs_clarification"
        assert missing["clarification"]["field"] == "start_date"
        event = send(
            client, "12/29/2026", follow_up={
                "request_text": missing["data"]["request_text"],
                "field": missing["clarification"]["field"],
                "draft": missing["data"]["model_draft"],
            },
        ).raise_for_status().json()
        assert event["status"] == "requires_confirmation"
        assert client.get("/api/events").raise_for_status().json() == []
        client.post(CONFIRM, json=event["confirmation"]).raise_for_status()
        [saved_event] = client.get("/api/events").raise_for_status().json()
        assert saved_event["start_date"] == "2026-12-29"
        assert saved_event["kind"] == "commitment"
        assert saved_event["location"] == "Fictional Library"
        assert saved_event["all_day"] is True
        assert saved_event["blocks_time"] is False

        assert send(client, "Delete all tasks.").status_code == 422
        timed = send(
            client, "i have a work event on december 18 called fictional winter "
            "celebration from 2-4pm", time_zone="America/Phoenix",
        ).raise_for_status().json()
        assert timed["status"] == "requires_confirmation"
        preview = timed["proposals"][0]["changes"][0]["after"]
        assert preview["all_day"] is False
        assert preview["start_at"] == "2026-12-18T14:00:00-07:00"
        assert preview["end_at"] == "2026-12-18T16:00:00-07:00"
        assert len(client.get("/api/events").raise_for_status().json()) == 1
