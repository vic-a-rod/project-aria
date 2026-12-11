from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.factory import create_app


@dataclass
class Clock:
    instant: datetime = datetime(2026, 11, 9, 17, tzinfo=UTC)

    def now(self) -> datetime:
        return self.instant

    def today(self) -> date:
        return self.instant.date()


@pytest.fixture
def assistant(tmp_path):
    clock = Clock()
    settings = Settings(
        database_url=f"sqlite:///{(tmp_path / 'confirmations.db').as_posix()}",
        _env_file=None,
    )
    with TestClient(create_app(settings, clock=clock)) as client:
        yield client, clock


def preview(client, *, headers=None):
    result = client.post(
        "/api/assistant/messages", headers=headers, json={"text": "add task: Fictional review"}
    ).raise_for_status().json()
    assert result["status"] == "requires_confirmation"
    return result["confirmation"]


def confirm(client, payload, *, headers=None):
    return client.post("/api/assistant/confirmations", headers=headers, json=payload)


def test_mismatched_proposal_never_claims_the_confirmation(assistant):
    client, _ = assistant
    first = preview(client)
    second = preview(client)
    assert confirm(client, {**first, "proposal_id": second["proposal_id"]}).status_code == 409
    assert client.get("/api/tasks").raise_for_status().json() == []
    assert confirm(client, first).raise_for_status().json()["status"] == "succeeded"
    assert len(client.get("/api/tasks").raise_for_status().json()) == 1


def test_cross_profile_confirmation_preserves_both_profiles(assistant):
    client, _ = assistant
    profile = client.post(
        "/api/profiles", json={"display_name": "Fictional second profile"}
    ).raise_for_status().json()
    other = {"X-Aria-Profile-ID": profile["id"]}
    first = preview(client)
    second = preview(client, headers=other)

    assert confirm(client, first, headers=other).status_code == 409
    mismatch = confirm(client, {**first, "proposal_id": second["proposal_id"]}, headers=other)
    assert mismatch.status_code == 409
    assert client.get("/api/tasks").raise_for_status().json() == []
    assert client.get("/api/tasks", headers=other).raise_for_status().json() == []
    assert confirm(client, second, headers=other).status_code == 200


def test_two_requests_can_save_a_confirmed_preview_only_once(assistant):
    client, _ = assistant
    payload = preview(client)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(confirm, client, payload)
        second = pool.submit(confirm, client, payload)
        assert sorted([first.result().status_code, second.result().status_code]) == [200, 409]
    assert len(client.get("/api/tasks").raise_for_status().json()) == 1


def test_stale_expired_invalid_and_replayed_confirmations_do_not_write(assistant):
    client, clock = assistant
    initial = preview(client)
    assert confirm(client, {**initial, "token": "invalid-fictional-token"}).status_code == 409
    assert client.get("/api/tasks").raise_for_status().json() == []

    clock.instant += timedelta(minutes=11)
    assert confirm(client, initial).status_code == 409
    assert client.get("/api/tasks").raise_for_status().json() == []

    stale = preview(client)
    client.post("/api/tasks", json={"title": "Fictional concurrent task"}).raise_for_status()
    assert confirm(client, stale).status_code == 409
    assert len(client.get("/api/tasks").raise_for_status().json()) == 1

    current = preview(client)
    assert confirm(client, current).status_code == 200
    assert confirm(client, current).status_code == 409
    assert len(client.get("/api/tasks").raise_for_status().json()) == 2
