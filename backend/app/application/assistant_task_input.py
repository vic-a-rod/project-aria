import re
from dataclasses import dataclass
from decimal import Decimal

CALENDAR_DATE_PATTERN = (
    r"(?:[0-9]{4}-[0-9]{2}-[0-9]{2}|"
    r"[0-9]{1,2}-[0-9]{1,2}(?:-[0-9]{4})?|"
    r"[0-9]{1,2}/[0-9]{1,2}(?:/[0-9]{4})?)"
)
_CREATE_TASK = re.compile(
    r"^(?:add|create)(?:\s+me)?(?:\s+a)?\s+(?:(?P<category>school|education)\s+)?task"
    r"(?:(?:\s*:\s*|\s+)(?P<body>.*)|[.!?]*)$",
    re.IGNORECASE,
)
_HOURS = r"(?:hours?|hrs?|h)"
_MINUTES = r"(?:minutes?|mins?|m)"
_DURATION = (
    rf"(?:[0-9]+(?:\.[0-9]+)?\s*{_HOURS}(?:\s*(?:and\s+)?[0-9]+\s*{_MINUTES})?"
    rf"|[0-9]+\s*{_MINUTES})"
)


def _suffix(pattern: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![\w./-])(?:{pattern})$", re.IGNORECASE)


_FIELDS = {
    "due_date": (
        "due",
        _suffix(
            r"(?:(?:with\s+(?:a\s+)?)?due(?:\s+date)?(?:\s+(?:on|by|of))?"
            rf"|(?:finish\s+)?by(?=\s+{CALENDAR_DATE_PATTERN}\b))"
            rf"(?:(?:\s*:\s*|\s+)(?P<value>{CALENDAR_DATE_PATTERN}|"
            r"[0-9][0-9/-]*|today|tomorrow|next\s+\w+)?)?"
            r"|due(?:\s+date)?\s*:\s*(?P<invalid>[^:;,]*)"
        ),
    ),
    "estimated_minutes": (
        "estimated time",
        _suffix(
            r"(?:(?:estimated(?:\s+(?:time|duration|minutes))?|estimate|duration|"
            r"(?:it\s+)?(?:(?:will|should)\s+)?takes?|taking)"
            r"(?:\s+of)?(?:\s*[:=]\s*|\s+)|"
            rf"(?:for|about)\s+(?={_DURATION}$)|(?<=[,;])\s*)"
            rf"(?P<value>{_DURATION}|[0-9]+)?"
            r"|(?:estimated(?:\s+(?:time|duration|minutes))?|estimate|duration)"
            r"\s*:\s*(?P<invalid>[^:;,]*)"
        ),
    ),
    "importance": (
        "importance",
        _suffix(
            r"(?:importance|priority)(?:\s+(?:is|of))?(?:\s*[:=]\s*|\s+)"
            r"(?P<value>[^:;,]*)|(?:with\s+)?"
            r"(?P<alias>optional|suggested|needed|required|highest|[1-5])\s+(?:importance|priority)"
        ),
    ),
    "category": (
        "category",
        _suffix(
            r"(?:(?:category|categorized\s+as)(?:\s+(?:is|of))?(?:\s*[:=]\s*|\s+)"
            r"(?P<value>[^:;,]*)|(?:for|in|under)\s+(?:the\s+)?(?P<alias>school|education)"
            r"(?:\s+category)?)"
        ),
    ),
}


@dataclass(frozen=True)
class TaskRequestDraft:
    title: str
    fields: dict[str, str]

    def as_request(self) -> str:
        details = [f"{_FIELDS[field][0]}: {value}" for field, value in self.fields.items()]
        return "add task: " + "; ".join([self.title, *details])


def parse_task_request(text: str) -> TaskRequestDraft | None:
    match = _CREATE_TASK.fullmatch(text)
    if not match:
        return None
    draft = parse_task_details(match["body"] or "")
    fields = {"category": match["category"]} if match["category"] else {}
    return TaskRequestDraft(draft.title, {**fields, **draft.fields})


def parse_task_details(text: str) -> TaskRequestDraft:
    fields: dict[str, str] = {}
    remaining = text
    while candidate := remaining.rstrip(" .!?;,"):
        matches = (
            (match.start(), field, match)
            for field, (_, pattern) in _FIELDS.items()
            if (match := pattern.search(candidate))
        )
        rightmost = max(matches, default=None, key=lambda item: item[0])
        if rightmost is None:
            break
        start, field, match = rightmost
        groups = match.groupdict()
        value = groups.get("value") or groups.get("alias") or groups.get("invalid") or ""
        fields.setdefault(field, value.strip())
        remaining = candidate[:start].rstrip(" ,;")
    return TaskRequestDraft(remaining.strip(" ."), fields)


def parse_estimated_minutes(value: str) -> int | None:
    match = re.fullmatch(
        rf"(?:(?P<hours>[0-9]+(?:\.[0-9]+)?)\s*{_HOURS}"
        r"(?:\s*(?:and\s+)?)?)?"
        rf"(?:(?P<minutes>[0-9]+)(?:\s*{_MINUTES})?)?",
        value.strip(),
        re.IGNORECASE,
    )
    if not match or not (match["hours"] or match["minutes"]):
        return None
    total = Decimal(match["hours"] or 0) * 60 + Decimal(match["minutes"] or 0)
    return int(total) if 5 <= total <= 1440 and total == total.to_integral_value() else None
