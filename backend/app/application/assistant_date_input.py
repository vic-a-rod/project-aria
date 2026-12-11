import re

CALENDAR_DATE_PATTERN = (
    r"(?:[0-9]{4}-[0-9]{2}-[0-9]{2}|"
    r"[0-9]{1,2}-[0-9]{1,2}(?:-[0-9]{4})?|"
    r"[0-9]{1,2}/[0-9]{1,2}(?:/[0-9]{4})?)"
)
_MONTH_NAMES = (
    "january", "february", "march", "april", "may", "june", "july", "august",
    "september", "october", "november", "december",
)
_MONTHS = {
    spelling: number
    for number, month in enumerate(_MONTH_NAMES, start=1)
    for spelling in {month, month[:3]}
}
_MONTHS["sept"] = 9
_MONTH = rf"(?:{'|'.join(sorted(_MONTHS, key=lambda name: (-len(name), name)))})\.?"
_DAY = r"[0-9]{1,2}(?:st|nd|rd|th)?"
# Four-digit clock values followed by AM/PM are not years.
_YEAR = r"(?:(?:,\s*|\s+)([0-9]{4})\b(?!\s*[ap]\.?m\b))?"
_WRITTEN_DATE = re.compile(
    rf"(?<![\w/-])(?:({_MONTH})\s+({_DAY})|({_DAY})\s+({_MONTH})){_YEAR}(?![\w/:-])",
    re.IGNORECASE,
)
CALENDAR_INPUT_PATTERN = rf"(?:{CALENDAR_DATE_PATTERN}|{_WRITTEN_DATE.pattern})"
_NUMERIC_DATE = re.compile(rf"(?<![\w/-]){CALENDAR_DATE_PATTERN}(?![\w/-])")


def normalize_written_dates(text: str) -> str:
    def numeric(match: re.Match[str]) -> str:
        first_month, first_day, last_day, last_month, year = match.groups()
        month = _MONTHS[(first_month or last_month).lower().rstrip(".")]
        day = int(re.sub(r"[^0-9]", "", first_day or last_day))
        return f"{year}-{month:02d}-{day:02d}" if year else f"{month:02d}/{day:02d}"

    return _WRITTEN_DATE.sub(numeric, text)


def calendar_dates_in_text(text: str) -> set[str]:
    return set(_NUMERIC_DATE.findall(normalize_written_dates(text)))
