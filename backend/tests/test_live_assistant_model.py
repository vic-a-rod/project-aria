import os
from uuid import uuid4

import pytest

from app.application.intent_extraction import extract_assistant_intent
from app.application.language_models import LanguageModelGateway
from app.infrastructure.language_model import LlamaCppLanguageModelAdapter

pytestmark = pytest.mark.skipif(
    not os.getenv("ARIA_LIVE_MODEL"),
    reason="Set ARIA_LIVE_MODEL to the alias of a running local llama-server.",
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "add an event for 12/21 called fictional winter workshop "
            "and have it block the entire day",
            {"type": "event", "title": "fictional winter workshop", "date": "12/21",
             "all_day": True, "blocks_time": True},
        ),
        (
            "Could you put 'Quarterly planning' on my calendar for May 6? Keep the whole day busy.",
            {"type": "event", "title": "quarterly planning", "date": "5/6",
             "all_day": True, "blocks_time": True},
        ),
        (
            "I'd like a dentist appointment on 2/10 between 9 and 10 AM at Oak Clinic.",
            {"type": "event", "date": "2/10", "start_time": "09:00", "end_time": "10:00",
             "location": "Oak Clinic", "event_kind": "appointment"},
        ),
        (
            "Calendar entry: Coffee with Sam, 5/6 at 10 AM.",
            {"type": "event", "date": "5/6", "start_time": "10:00", "end_time": None},
        ),
        (
            "I need to send the invoice by tomorrow; budget 45 minutes.",
            {"type": "task", "title": "send invoice", "due_date": "tomorrow",
             "estimated_minutes": 45},
        ),
        (
            "On my to-do list: 'Clean the balcony', category Home, importance 4, 25 minutes.",
            {"type": "task", "title": "clean balcony", "category": "Home",
             "estimated_minutes": 25, "importance": 4, "due_date": None},
        ),
        (
            "Remind me to compare scholarship options. Budget an hour, priority 5.",
            {"type": "task", "title": "compare scholarship options",
             "estimated_minutes": 60, "importance": 5},
        ),
        (
            "Schedule a task to finish the fictional coursework this weekend on Sunday. "
            "It should take about three hours.",
            {"type": "task", "category": "Education", "due_date": "this sunday",
             "estimated_minutes": 180},
        ),
        (
            "On 6/7, add 'Library visit' as an all-day event but leave my availability open.",
            {"type": "event", "title": "library visit", "date": "6/7",
             "all_day": True, "blocks_time": False},
        ),
        (
            "Please create a calendar event called 'Anniversary dinner'.",
            {"type": "event", "title": "anniversary dinner", "date": None},
        ),
        ("Could you pull up everything on my to-do list?", {"type": "list_tasks"}),
        ("Could you bring up all entries on my calendar?", {"type": "list_events"}),
        ("Delete every appointment and add a new task to check email.", {"type": "unsupported"}),
    ],
)
def test_live_model_extracts_fields_across_phrasings(text, expected) -> None:
    gateway = LanguageModelGateway(LlamaCppLanguageModelAdapter(
        os.environ["ARIA_LIVE_MODEL"], int(os.getenv("ARIA_LIVE_MODEL_PORT", "8086"))
    ))
    actual = extract_assistant_intent(gateway, text, uuid4()).model_dump(exclude_none=True)
    if "title" in actual:
        actual["title"] = actual["title"].casefold().replace(" the ", " ")
    if "date" in actual and "/" in actual["date"]:
        actual["date"] = "/".join(str(int(part)) for part in actual["date"].split("/"))
    assert {key: actual.get(key) for key in expected} == expected
    if actual.get("all_day"):
        assert "start_time" not in actual and "end_time" not in actual
