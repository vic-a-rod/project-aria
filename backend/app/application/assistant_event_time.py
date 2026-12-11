import re
from datetime import UTC, date, datetime, time
from zoneinfo import ZoneInfo

_PERIOD = r"[ap]\.?m\.?"
_TIME = rf"(?:[01]?\d|2[0-3])(?::[0-5]\d)?(?:\s*{_PERIOD})?"
_RANGE = re.compile(
    rf"(?<![\w/:-])(?P<from>from\s+)?(?P<start>{_TIME})\s*(?:[-–—]|to|until)\s*"
    rf"(?P<end>{_TIME})(?![\w/:-])",
    re.IGNORECASE,
)
_CLOCK = re.compile(
    rf"\b(?:\d{{1,2}}:[0-5]\d|\d{{1,2}}\s*{_PERIOD}|noon|midnight)\b"
    r"|\bat\s+\d{1,2}\b(?![/-])",
    re.I,
)


def _clock_range(match: re.Match[str]) -> bool:
    return bool(match["from"] or _CLOCK.search(match[0]))


def has_event_time(text: str) -> bool:
    return bool(_CLOCK.search(text) or any(_clock_range(match) for match in _RANGE.finditer(text)))


def without_event_time_ranges(text: str) -> str:
    return _RANGE.sub(lambda match: " " if _clock_range(match) else match[0], text)


def parse_event_time_range(text: str) -> tuple[time, time] | None:
    matches = [match for match in _RANGE.finditer(text) if _clock_range(match)]
    if len(matches) != 1:
        return None
    parts = [
        re.fullmatch(rf"(\d{{1,2}})(?::(\d{{2}}))?\s*({_PERIOD})?", matches[0][key].lower())
        for key in ("start", "end")
    ]
    start, end = parts
    assert start is not None and end is not None

    def clock(part: re.Match[str], other: re.Match[str]) -> time | None:
        hour, minute, period = part.groups()
        if not period and other[3] and (minute is None or int(hour) <= 12):
            period = other[3]
        hours = int(hour)
        if period:
            if not 1 <= hours <= 12:
                return None
            hours = hours % 12 + (12 if period.startswith("p") else 0)
        elif minute is None:
            return None
        return time(hours, int(minute or 0))

    first, last = clock(start, end), clock(end, start)
    if first is None or last is None or first >= last:
        return None
    return first, last


def local_event_instant(day: date, clock: time, zone: ZoneInfo) -> datetime | None:
    wall_time = datetime.combine(day, clock)
    instants = {
        wall_time.replace(tzinfo=zone, fold=fold).astimezone(UTC) for fold in (0, 1)
    }
    valid = [
        instant for instant in instants
        if instant.astimezone(zone).replace(tzinfo=None) == wall_time
    ]
    return valid[0].astimezone(zone) if len(valid) == 1 else None
