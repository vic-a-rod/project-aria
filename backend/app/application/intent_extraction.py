import json
import re
from calendar import day_name, month_abbr, month_name
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from app.application.language_models import (
    LanguageModelContractError,
    LanguageModelGateway,
    LanguageModelRequest,
    LanguageModelUnavailableError,
)

Title = Annotated[str, Field(min_length=1, max_length=200)]
WEEKDAYS = tuple(day.lower() for day in day_name)
_WEEKDAY = "|".join(WEEKDAYS)
_STATED_WEEKDAY = re.compile(
    rf"\b(?:(?:on|by|for|due)\s+(?:(this|next)\s+)?|(this|next)\s+)({_WEEKDAY})\b"
)
_TASK_CATEGORIES = {
    "Personal": "",
    "Education": r"\b(?:homework|coursework|syllabus|class assignment|school assignment)\b",
    "Career": r"\b(?:job application|job interview|resume|cover letter|recruiter)\b",
    "Software projects": r"\b(?:pull request|code review|software project|bug fix)\b",
    "Appointments": r"\b(?:appointment|dentist|checkup)\b",
}
DateText = Annotated[str, Field(min_length=1, max_length=32)]
WallTime = Annotated[str, Field(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")]


class CreationDraft(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)

    title: Title | None = None
    description: str | None = None
    is_fixed: bool | None = None


class TaskDraft(CreationDraft):
    type: Literal["task"]
    category: Annotated[str, Field(min_length=1, max_length=80)] | None = None
    due_date: DateText | None = None
    estimated_minutes: Annotated[int, Field(ge=5, le=1440)] | None = None
    importance: Annotated[int, Field(ge=1, le=5)] | None = None


class EventDraft(CreationDraft):
    type: Literal["event"]
    date: DateText | None = None
    end_date: DateText | None = None
    start_time: WallTime | None = None
    end_time: WallTime | None = None
    all_day: bool | None = None
    blocks_time: bool | None = None
    location: Annotated[str, Field(max_length=300)] | None = None
    event_kind: Literal["event", "appointment", "commitment"] | None = None


class UnsupportedDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["unsupported"]


class ListDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["list_tasks", "list_events"]


_DRAFT = TypeAdapter(
    Annotated[TaskDraft | EventDraft | ListDraft | UnsupportedDraft, Field(discriminator="type")]
)
_SCHEMA = _DRAFT.json_schema()

for _definition in _SCHEMA["$defs"].values():
    # llama.cpp follows property order when building its JSON grammar.
    _properties = _definition["properties"]
    _definition["properties"] = {"type": _properties.pop("type"), **_properties}

_INSTRUCTION = (
    "Classify the user's request and extract only its stated fields. "
    "Return a single flat JSON object with type first. Use task for one to-do, event "
    "for one calendar entry, list_tasks or list_events for unfiltered lists, and "
    "unsupported for other actions, filtered lists, or multiple actions. "
    "An event can be all-day or timed. A task can have a due date or effort estimate. "
    "Copy the title without trailing "
    "instructions and remove due dates from task titles. Include only information stated "
    "in the request. Omit missing fields, including missing end times, dates and locations. "
    "Never invent a duration, a due date or a placeholder such as N/A. "
    "Shared fields: title, description, is_fixed (boolean). Task fields: category, "
    "due_date, estimated_minutes (integer), importance (integer 1–5). Preserve categories "
    "named by the user. For clear context you may infer Personal, Education, Career, "
    "Software projects, or Appointments. Homework and coursework belong to Education. "
    "Event fields: date, end_date (for timed events only), start_time, end_time, "
    "all_day (boolean), blocks_time (boolean), location, event_kind (event, appointment, "
    "or commitment). Dates: use MM/DD when no year is given, YYYY-MM-DD when a year "
    "is given, or today/tomorrow. Copy a named weekday including this/next if present. "
    "Never invent a year. Times: use 24-hour HH:MM. "
    "If a request blocks the whole day, set all_day and blocks_time to true. "
    "For all-day events never include start_time or end_time. "
    "If the user says to leave availability open, set blocks_time to false. "
    'Example: "Put a team retreat on 5/6 and block the whole day" '
    '-> {"type":"event","title":"Team retreat","date":"5/6","all_day":true,"blocks_time":true}. '
    'Example: "Book an appointment called Eye exam for 4/8, 2 to 3 PM at Oak Clinic" '
    '-> {"type":"event","title":"Eye exam","date":"4/8","start_time":"14:00",'
    '"end_time":"15:00","location":"Oak Clinic","event_kind":"appointment"}. '
    'Example: "Add a task to review the draft by tomorrow, about 45 minutes" '
    '-> {"type":"task","title":"Review the draft","due_date":"tomorrow",'
    '"estimated_minutes":45}.'
    ' Example: "A task to wash the car, priority 4, 20 minutes" -> '
    '{"type":"task","title":"Wash the car","estimated_minutes":20,"importance":4}.'
    ' Example: "What is on my to-do list?" -> {"type":"list_tasks"}.'
    ' Example: "Clear my calendar and create a task to call Jo" -> {"type":"unsupported"}.'
)

_CLOCK_TIME = r"(?:[01]?[0-9]|2[0-3])(?::[0-5][0-9])?"
_MERIDIEM = r"[ap]\.?m\.?"
_CLOCK_RANGE = re.compile(
    rf"\b({_CLOCK_TIME})\s*(?:to|and|[-–])\s*({_CLOCK_TIME})\s*({_MERIDIEM})\b",
    re.IGNORECASE,
)
_CLOCK_WITH_MERIDIEM = re.compile(rf"\b({_CLOCK_TIME})\s*({_MERIDIEM})\b", re.IGNORECASE)
_TWENTY_FOUR_HOUR_CLOCK = re.compile(
    rf"\b([01]?[0-9]|2[0-3]):([0-5][0-9])\b(?!\s*{_MERIDIEM}\b)"
)
_TASK_FIELD_CUES = {
    "category": r"\b(?:category|categorize)\b",
    "due_date": r"\b(?:due|deadline|by|tomorrow|today)\b",
    "estimated_minutes": r"\b(?:hours?|hrs?|minutes?|mins?|[0-9]+[hm])\b",
    "importance": r"\b(?:priority|importance|important)\b",
}


def _recover_task_fields(
    model: LanguageModelGateway, text: str, correlation_id: UUID, draft: TaskDraft
) -> TaskDraft:
    if draft.title is None:
        return draft
    fields = [
        field for field, cue in _TASK_FIELD_CUES.items()
        if getattr(draft, field) is None and re.search(cue, text, re.IGNORECASE)
    ]
    if not fields:
        return draft

    properties = _SCHEMA["$defs"]["TaskDraft"]["properties"]
    request = LanguageModelRequest(
        correlation_id=correlation_id,
        system_instruction=(
            "Read the task request. Extract only the following fields if stated, "
            f"and use null for each missing value: {', '.join(fields)}. "
            "A due_date uses MM/DD for a date without a year, YYYY-MM-DD for a date "
            "with a year, today/tomorrow, or the weekday with its this/next qualifier. "
            "Convert task duration to integer "
            "estimated_minutes. Importance is an integer from 1 to 5. Return JSON only."
        ),
        user_text=text,
        allowed_command_names=("tasks.create",),
        response_schema={
            "type": "object",
            "properties": {field: properties[field] for field in fields},
            "required": fields,
            "additionalProperties": False,
        },
    )
    try:
        response = model.generate(request)
    except LanguageModelUnavailableError as error:
        raise LanguageModelContractError("the local model could not recheck details") from error
    details = json.loads(response.content)
    if not isinstance(details, dict) or details.keys() != set(fields):
        raise ValueError("task detail response did not match the requested fields")
    return TaskDraft.model_validate({**draft.model_dump(), **details})


def _dates_include(value: str | None, text: str) -> bool:
    if not value:
        return False
    value = value.casefold()
    if value in {"today", "tomorrow"}:
        return bool(re.search(rf"\b{value}\b", text))
    if re.fullmatch(rf"(?:(?:this|next) )?(?:{_WEEKDAY})", value):
        return bool(re.search(rf"\b{value}\b", text))
    match = re.fullmatch(r"(?:(\d{4})-)?(\d{1,2})[-/](\d{1,2})", value)
    if not match:
        return False
    year, raw_month, raw_day = match.groups()
    month, day = int(raw_month), int(raw_day)
    if not 1 <= month <= 12 or not 1 <= day <= 31:
        return False
    if year and not re.search(rf"\b{year}\b", text):
        return False
    names = f"{month_name[month].lower()}|{month_abbr[month].lower()}"
    return bool(re.search(
        rf"\b0?{month}[-/]0?{day}\b|\b(?:{names})\.?\s+0?{day}(?:st|nd|rd|th)?\b",
        text,
    ))


def _time_options(text: str) -> set[str]:
    without_shared_meridiem = _CLOCK_RANGE.sub("", text)
    options = {
        f"{int(hour):02d}:{minute}"
        for hour, minute in _TWENTY_FOUR_HOUR_CLOCK.findall(without_shared_meridiem)
    }
    meridiem_times = _CLOCK_WITH_MERIDIEM.findall(text)
    for start, end, meridiem in _CLOCK_RANGE.findall(text):
        meridiem_times.extend(((start, meridiem), (end, meridiem)))
    for value, meridiem in meridiem_times:
        hour, _, minute = value.partition(":")
        if 1 <= int(hour) <= 12:
            offset = 12 if meridiem.startswith("p") else 0
            options.add(f"{int(hour) % 12 + offset:02d}:{minute or '00'}")
    if re.search(r"\bnoon\b", text):
        options.add("12:00")
    if re.search(r"\bmidnight\b", text):
        options.add("00:00")
    return options


def _ground_task_fields(draft: TaskDraft, source: str) -> None:
    if not _dates_include(draft.due_date, source):
        draft.due_date = None
    if draft.due_date is None:
        days = {
            f"{first or second or 'this'} {weekday}"
            for first, second, weekday in _STATED_WEEKDAY.findall(source)
        }
        if len(days) == 1:
            draft.due_date = days.pop()
    elif draft.due_date.casefold() in WEEKDAYS:
        weekday = draft.due_date.casefold()
        qualified = re.search(rf"\b(?:this|next) {weekday}\b", source)
        draft.due_date = qualified.group() if qualified else f"this {weekday}"
    category = (draft.category or "").casefold()
    if re.search(_TASK_FIELD_CUES["category"], source):
        if category and not re.search(rf"(?<!\w){re.escape(category)}(?!\w)", source):
            draft.category = None
    else:
        inferred = [
            name for name, cue in _TASK_CATEGORIES.items() if cue and re.search(cue, source)
        ]
        draft.category = inferred[0] if len(inferred) == 1 else next(
            (name for name in _TASK_CATEGORIES if name.casefold() == category), None
        )
    if not re.search(_TASK_FIELD_CUES["estimated_minutes"], source):
        draft.estimated_minutes = None
    if not re.search(_TASK_FIELD_CUES["importance"], source):
        draft.importance = None


def extract_assistant_intent(
    model: LanguageModelGateway, text: str, correlation_id: UUID
) -> TaskDraft | EventDraft | ListDraft | UnsupportedDraft:
    response = model.generate(
        LanguageModelRequest(
            correlation_id=correlation_id,
            system_instruction=_INSTRUCTION,
            user_text=text,
            allowed_command_names=("tasks.create", "events.create", "tasks.list", "events.list"),
            response_schema=_SCHEMA,
        )
    )
    draft = _DRAFT.validate_json(response.content)
    source = text.casefold()
    if isinstance(draft, TaskDraft):
        _ground_task_fields(draft, source)
        draft = _recover_task_fields(model, text, correlation_id, draft)
        _ground_task_fields(draft, source)
    elif isinstance(draft, EventDraft):
        times = _time_options(source)
        if draft.all_day is None and (times or draft.start_time or draft.end_time):
            draft.all_day = False
        if not _dates_include(draft.date, source):
            draft.date = None
        if not _dates_include(draft.end_date, source):
            draft.end_date = None
        if draft.start_time not in times:
            draft.start_time = None
        if draft.end_time not in times:
            draft.end_time = None
        if draft.location is not None and draft.location.casefold() not in source:
            draft.location = None
    return draft
