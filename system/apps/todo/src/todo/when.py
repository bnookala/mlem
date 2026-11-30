"""When a task is for, read from the words that say so: "call mom tomorrow at 5", "pay rent by the 1st", "remind me to
take the bins out tonight", "dentist on Friday at 3pm", "in 2 hours", "Nov 20".

What is read comes off the title ("Call mom"), and ``title_as_given`` keeps the words as typed. A day with no time is a
day ("on Friday"); a time with no day is the next time it comes round (today if still ahead, else tomorrow). "by" (or
"before", "due") makes it a deadline rather than the day it is for, which matters to agents: one for a day waits for it,
one with a deadline can start at once.

Only words that plainly say a time are read, so "buy 2 apples" or "watch the Friday game" keep their numbers and days:
a bare number needs "at", a colon or am/pm; a short day name needs "on", "by", "this" or "next" before it; a date written
with slashes needs one of those or a year. The add box shows what was read before it is kept, with a way to keep the
words as they are.
"""

import re
from datetime import date, datetime, time, timedelta
from typing import Final, Literal

from imbue.imbue_common.frozen_model import FrozenModel

DueKind = Literal["on", "by"]

# The time a part of the day stands for, when it is said without a clock time ("tomorrow morning", "tonight").
PART_OF_DAY: Final[dict[str, time]] = {
    "morning": time(9, 0),
    "afternoon": time(14, 0),
    "evening": time(18, 0),
    "tonight": time(20, 0),
    "night": time(20, 0),
}
WEEKDAYS: Final[dict[str, int]] = {
    "monday": 0, "mon": 0,
    "tuesday": 1, "tues": 1, "tue": 1,
    "wednesday": 2, "wed": 2,
    "thursday": 3, "thurs": 3, "thur": 3, "thu": 3,
    "friday": 4, "fri": 4,
    "saturday": 5, "sat": 5,
    "sunday": 6, "sun": 6,
}
_FULL_WEEKDAYS: Final = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
MONTHS: Final[dict[str, int]] = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3, "apr": 4, "april": 4, "may": 5,
    "jun": 6, "june": 6, "jul": 7, "july": 7, "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}
_NUMBER_WORDS: Final[dict[str, int]] = {
    "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30, "forty-five": 45,
}

_LEAD = r"(?P<lead>(?:on|by|before|due(?:\s+(?:on|by))?)\s+)?"
_ORDINAL = r"(?:st|nd|rd|th)?"
_MONTH_NAMES = "|".join(sorted(MONTHS, key=len, reverse=True))
_WEEKDAY_NAMES = "|".join(sorted(WEEKDAYS, key=len, reverse=True))
_PARTS = r"(?:morning|afternoon|evening|night)"

# One pattern per way of saying a day, each with an optional lead ("on", "by"...) in front.
_DATE_PATTERNS: Final[list[tuple[str, re.Pattern[str]]]] = [
    ("relative_day", re.compile(
        _LEAD + r"\b(?P<day>(?:the\s+)?day\s+after\s+tomorrow|today|tonight|tomorrow|tmrw|tmr)"
        r"(?:\s+(?P<part>" + _PARTS + r"))?\b", re.IGNORECASE)),
    ("this_part", re.compile(r"\bthis\s+(?P<part>morning|afternoon|evening)\b", re.IGNORECASE)),
    ("weekday", re.compile(
        _LEAD + r"\b(?P<which>this\s+|next\s+|coming\s+|upcoming\s+|this\s+coming\s+|this\s+upcoming\s+)?(?P<weekday>" + _WEEKDAY_NAMES + r")\b\.?"
        r"(?:\s+(?P<part>" + _PARTS + r"))?", re.IGNORECASE)),
    ("span", re.compile(_LEAD + r"\b(?P<span>next\s+week|this\s+weekend|next\s+weekend|next\s+month)\b", re.IGNORECASE)),
    ("month_day", re.compile(
        _LEAD + r"\b(?P<month>" + _MONTH_NAMES + r")\.?\s+(?P<day>\d{1,2})" + _ORDINAL + r"\b(?:,?\s+(?P<year>\d{4})\b)?",
        re.IGNORECASE)),
    ("day_month", re.compile(
        _LEAD + r"\b(?:the\s+)?(?P<day>\d{1,2})" + _ORDINAL + r"\s+(?:of\s+)?(?P<month>" + _MONTH_NAMES + r")\b\.?"
        r"(?:,?\s+(?P<year>\d{4})\b)?", re.IGNORECASE)),
    ("day_of_month", re.compile(_LEAD + r"\bthe\s+(?P<day>\d{1,2})(?:st|nd|rd|th)\b", re.IGNORECASE)),
    ("iso", re.compile(_LEAD + r"\b(?P<year>\d{4})-(?P<month>\d{2})-(?P<day>\d{2})\b")),
    ("slashed", re.compile(_LEAD + r"\b(?P<month>\d{1,2})/(?P<day>\d{1,2})(?:/(?P<year>\d{2}|\d{4}))?\b")),
    ("in", re.compile(
        r"\bin\s+(?P<count>\d+|" + "|".join(_NUMBER_WORDS) + r"|half\s+an?)\s+(?P<unit>minutes?|mins?|hours?|hrs?|days?|weeks?|months?)\b",
        re.IGNORECASE)),
]

# A clock time: after "at" (or "@", "around"), any number; on its own, only with a colon or am/pm.
_AMPM = r"(?P<ampm>a\.?m\.?|p\.?m\.?|am|pm)"
_TIME_PATTERNS: Final[list[re.Pattern[str]]] = [
    re.compile(r"(?P<lead>\b(?:at|around|by)\s+|@\s*)(?P<named>noon|midday|midnight)\b", re.IGNORECASE),
    re.compile(r"\b(?P<named>noon|midday|midnight)\b", re.IGNORECASE),
    re.compile(
        r"(?P<lead>\b(?:at|around|by)\s+|@\s*)(?P<hour>\d{1,2})(?::(?P<minute>\d{2}))?(?:\s*" + _AMPM + r")?(?![\w/:])",
        re.IGNORECASE),
    re.compile(r"\b(?P<hour>\d{1,2})(?::(?P<minute>\d{2}))?\s*" + _AMPM + r"(?!\w)", re.IGNORECASE),
    re.compile(r"\b(?P<hour>\d{1,2}):(?P<minute>\d{2})\b(?!\s*/)"),
    re.compile(r"\bin\s+the\s+(?P<part>morning|afternoon|evening)\b", re.IGNORECASE),
]

# "remind me to ...", at the start of what was typed (after any day or time that came first).
_REMIND: Final = re.compile(r"^\s*(?:please\s+)?remind\s+me\s+(?:to\s+|that\s+|about\s+|of\s+)?", re.IGNORECASE)
# What a phrase leaves hanging once it comes off: connecting words and punctuation at either end.
_LOOSE_ENDS: Final = re.compile(r"^(?:[\s,;:.\-]|\b(?:on|at|by|and)\b)+|(?:[\s,;:\-]|\b(?:on|at|by|and)\b)+$", re.IGNORECASE)
# What may follow a date written with slashes and no "on" or "by": nothing, or a time.
_BEFORE_TIME_OR_END: Final = re.compile(r"^\s*(?:$|,?\s*(?:at|@|by|around)\b|,?\s*\d{1,2}(?::\d{2})?\s*(?:am|pm)\b)", re.IGNORECASE)
# "every Monday" asks for a repeat, which is not read (yet): its day is left in the words.
_EVERY: Final = re.compile(r"\bevery\s+$", re.IGNORECASE)


class When(FrozenModel):
    """The day (and time, if one was said) a task is for, and whether that is a deadline."""

    due_date: date
    due_time: time | None = None
    kind: DueKind = "on"
    words: str = ""


class ReadText(FrozenModel):
    """What was typed (or said), with the words saying when taken off the title."""

    title: str
    when: When | None = None
    asked_reminder: bool = False


class _Found(FrozenModel):
    start: int
    end: int
    words: str


class _FoundDate(_Found):
    day: date
    part_time: time | None = None
    clock: time | None = None
    is_by: bool = False


class _FoundTime(_Found):
    hour: int
    minute: int
    ampm: str | None = None
    is_by: bool = False
    is_named: bool = False


def _year_for(month: int, day: int, today: date, year: int | None) -> date | None:
    """The date ``month``/``day``: in ``year`` when given, else this year unless it has passed, then next year's."""
    try:
        if year is not None:
            return date(year if year >= 100 else 2000 + year, month, day)
        this_year = date(today.year, month, day)
    except ValueError:
        return None
    if this_year >= today:
        return this_year
    try:
        return date(today.year + 1, month, day)
    except ValueError:
        return None


def _day_of_month(day: int, today: date) -> date | None:
    """The next ``day`` of a month on or after today (skipping months too short to have it)."""
    if not 1 <= day <= 31:
        return None
    year, month = today.year, today.month
    for _ in range(13):
        try:
            candidate = date(year, month, day)
        except ValueError:
            candidate = None
        if candidate is not None and candidate >= today:
            return candidate
        month += 1
        if month > 12:
            year, month = year + 1, 1
    return None


def _weekday(weekday: int, which: str, today: date) -> date:
    """The day for "Friday" (the next one after today), "this Friday" (this week's, today counting, or the next
    one once it has passed), or "next Friday" (the one in the coming week)."""
    ahead = (weekday - today.weekday()) % 7
    which = " ".join(which.lower().split())
    if which in ("this", "this coming", "coming", "upcoming", "this upcoming"):
        return today + timedelta(days=ahead)
    ahead = ahead or 7
    if which == "next" and today.weekday() + ahead <= 6:
        # Still in this week: "next Friday" means the one after it.
        ahead += 7
    return today + timedelta(days=ahead)


def _months_later(day: date, months: int) -> date:
    month_index = day.month - 1 + months
    year, month = day.year + month_index // 12, month_index % 12 + 1
    for last in (day.day, 30, 29, 28):
        try:
            return date(year, month, min(day.day, last))
        except ValueError:
            continue
    return date(year, month, 28)


def _count(words: str) -> float:
    words = " ".join(words.lower().split())
    if words.startswith("half"):
        return 0.5
    return float(words) if words.isdigit() else float(_NUMBER_WORDS.get(words, 0))


def _find_dates(text: str, now: datetime) -> list[_FoundDate]:
    today = now.date()
    found: list[_FoundDate] = []
    for name, pattern in _DATE_PATTERNS:
        for match in pattern.finditer(text):
            groups = {key: value for key, value in match.groupdict().items() if value is not None}
            lead = groups.get("lead", "").strip().lower()
            is_by = lead.split()[0] in ("by", "before", "due") if lead else False
            if _EVERY.search(text[: match.start()]):
                continue
            part = groups.get("part", "").lower()
            day: date | None = None
            clock: time | None = None
            if name == "relative_day":
                said = " ".join(groups["day"].lower().split())
                if said.endswith("day after tomorrow"):
                    day = today + timedelta(days=2)
                elif said in ("tomorrow", "tmrw", "tmr"):
                    day = today + timedelta(days=1)
                else:
                    day = today
                    if said == "tonight":
                        part = part or "tonight"
            elif name == "this_part":
                day = today
            elif name == "weekday":
                weekday_word = groups["weekday"].lower()
                which = groups.get("which", "")
                # A short day name ("sat", "sun", "wed") is read only where it plainly names a day; a whole one on
                # its own too, or at the end of the words or before a time ("the Friday game" is no day to do it).
                if not (lead or which):
                    if weekday_word not in _FULL_WEEKDAYS:
                        continue
                    if not ("part" in groups or _BEFORE_TIME_OR_END.match(text[match.end() :])):
                        continue
                day = _weekday(WEEKDAYS[weekday_word], which, today)
            elif name == "span":
                span = " ".join(groups["span"].lower().split())
                if span == "next week":
                    day = today + timedelta(days=7 - today.weekday())
                elif span == "this weekend":
                    day = today if today.weekday() >= 5 else today + timedelta(days=5 - today.weekday())
                elif span == "next weekend":
                    day = today + timedelta(days=(5 - today.weekday()) % 7 + 7) if today.weekday() < 5 else today + timedelta(days=12 - today.weekday())
                else:
                    day = _months_later(today.replace(day=1), 1)
            elif name in ("month_day", "day_month"):
                day = _year_for(MONTHS[groups["month"].lower()], int(groups["day"]), today, int(groups["year"]) if "year" in groups else None)
            elif name == "day_of_month":
                # "the 2nd floor" is no date: "on the 2nd" is.
                if not lead:
                    continue
                day = _day_of_month(int(groups["day"]), today)
            elif name == "iso":
                try:
                    day = date(int(groups["year"]), int(groups["month"]), int(groups["day"]))
                except ValueError:
                    day = None
            elif name == "slashed":
                # "1/2 a cup" is no date: one needs "on" or "by", a year, or to end the words or come before a time.
                if not (lead or "year" in groups or _BEFORE_TIME_OR_END.match(text[match.end() :])):
                    continue
                day = _year_for(int(groups["month"]), int(groups["day"]), today, int(groups["year"]) if "year" in groups else None)
            elif name == "in":
                amount = _count(groups["count"])
                unit = groups["unit"].lower()
                if amount <= 0:
                    continue
                if unit.startswith(("min", "hour", "hr")):
                    minutes = amount * (60 if unit.startswith(("hour", "hr")) else 1)
                    moment = (now + timedelta(minutes=minutes)).replace(second=0, microsecond=0)
                    day, clock = moment.date(), moment.time()
                elif unit.startswith("day"):
                    day = today + timedelta(days=round(amount))
                elif unit.startswith("week"):
                    day = today + timedelta(weeks=round(amount))
                else:
                    day = _months_later(today, max(1, round(amount)))
            if day is None:
                continue
            found.append(_FoundDate(
                start=match.start(), end=match.end(), words=match.group(0).strip(), day=day,
                part_time=PART_OF_DAY.get(part), clock=clock, is_by=is_by,
            ))
    return found


def _find_times(text: str) -> list[_FoundTime]:
    found: list[_FoundTime] = []
    for pattern in _TIME_PATTERNS:
        for match in pattern.finditer(text):
            groups = {key: value for key, value in match.groupdict().items() if value is not None}
            lead = groups.get("lead", "").strip().lower()
            if "part" in groups:
                part = PART_OF_DAY[groups["part"].lower()]
                found.append(_FoundTime(start=match.start(), end=match.end(), words=match.group(0).strip(),
                                        hour=part.hour, minute=part.minute, ampm="24", is_named=True))
                continue
            if "named" in groups:
                named = groups["named"].lower()
                found.append(_FoundTime(start=match.start(), end=match.end(), words=match.group(0).strip(),
                                        hour=0 if named == "midnight" else 12, minute=0, ampm="24", is_by=lead == "by",
                                        is_named=True))
                continue
            hour, minute = int(groups["hour"]), int(groups.get("minute", "0"))
            ampm = groups.get("ampm", "").lower().replace(".", "") or None
            if minute > 59 or hour > 23 or (ampm and not 1 <= hour <= 12):
                continue
            found.append(_FoundTime(start=match.start(), end=match.end(), words=match.group(0).strip(),
                                    hour=hour, minute=minute, ampm=ampm, is_by=lead == "by"))
    return found


def _clock(found: _FoundTime, part: time | None) -> time:
    """The time of day a found time stands for. Without am/pm, a part of the day said with it decides ("Friday
    evening at 7"); else 1 to 7 are taken as afternoon or evening ("at 5" is 5 PM) and 8 to 11 as morning."""
    hour = found.hour
    if found.ampm == "24" or hour > 12 or hour == 0:
        return time(hour, found.minute)
    if found.ampm in ("am", "a"):
        return time(0 if hour == 12 else hour, found.minute)
    if found.ampm in ("pm", "p"):
        return time(12 if hour == 12 else hour + 12, found.minute)
    if part is not None:
        is_later = part.hour >= 12
        if is_later and hour < 12:
            return time(hour + 12, found.minute)
        return time(hour, found.minute)
    if 1 <= hour <= 7:
        return time(hour + 12, found.minute)
    return time(hour, found.minute)


def _overlaps(one: _Found, other: _Found) -> bool:
    return one.start < other.end and other.start < one.end


def _pick(found: list[_FoundDate]) -> _FoundDate | None:
    """The day phrase to read: the longest, and of those the last (a day said at the end is the usual place)."""
    if not found:
        return None
    return max(found, key=lambda one: (one.end - one.start, one.start))


def _pick_time(found: list[_FoundTime], date_found: _FoundDate | None) -> _FoundTime | None:
    usable = [one for one in found if date_found is None or not _overlaps(one, date_found)]
    if not usable:
        return None
    return max(usable, key=lambda one: (one.end - one.start, one.start))


def _without(text: str, spans: list[_Found]) -> str:
    kept = text
    for span in sorted(spans, key=lambda one: one.start, reverse=True):
        kept = kept[: span.start] + " " + kept[span.end :]
    kept = " ".join(kept.split())
    # A phrase taken from the middle leaves its neighbours' joining words: "pick up the cake on for Sam" never
    # happens, as the lead goes with the phrase; tidy only the ends.
    previous = None
    while previous != kept:
        previous = kept
        kept = _LOOSE_ENDS.sub("", kept).strip()
    return kept


def read_text(text: str, now: datetime) -> ReadText:
    """``text`` with the words saying when taken off: the title left, the day and time read (relative to ``now``, an
    aware time in the owner's zone), and whether it asked to be reminded ("remind me to ...")."""
    words = " ".join(text.split())
    dates = _find_dates(words, now)
    date_found = _pick(dates)
    time_found = _pick_time(_find_times(words), date_found)
    spans: list[_Found] = [one for one in (date_found, time_found) if one is not None]
    when: When | None = None
    if date_found is not None or time_found is not None:
        day = date_found.day if date_found is not None else now.date()
        clock = date_found.clock if date_found is not None else None
        part = date_found.part_time if date_found is not None else None
        if time_found is not None:
            clock = _clock(time_found, part)
        elif clock is None:
            clock = part
        if date_found is None and clock is not None and datetime.combine(day, clock, now.tzinfo) <= now:
            # A time on its own is the next time it comes round.
            day += timedelta(days=1)
        is_by = bool((date_found is not None and date_found.is_by) or (time_found is not None and time_found.is_by))
        said = " ".join(one.words for one in sorted(spans, key=lambda one: one.start))
        when = When(due_date=day, due_time=clock, kind="by" if is_by else "on", words=said)
    title = _without(words, spans) if spans else words
    reminded = _REMIND.match(title)
    if reminded is not None:
        title = title[reminded.end() :].strip()
    if reminded is not None or spans:
        title = title[:1].upper() + title[1:]
    if not title:
        # Nothing but a time was typed: the words stay the title.
        return ReadText(title=words, when=None, asked_reminder=False)
    return ReadText(title=title, when=when, asked_reminder=reminded is not None)


def read_when_words(words: str, now: datetime) -> When | None:
    """The day and time in ``words`` that only say when ("tomorrow at 5", "by Friday"), as Claude copies them out of a
    voice note; None when they say no time this reads."""
    words = " ".join(words.split())
    if not words:
        return None
    dates = _find_dates(words, now)
    date_found = _pick(dates)
    time_found = _pick_time(_find_times(words), date_found)
    if date_found is None and time_found is None:
        return None
    # Read as a title of its own, so a day and a time land the same way they do in typing.
    read = read_text("x " + words, now)
    return read.when


def clock_words(clock: time) -> str:
    """A time of day as the owner reads it: "5:00 PM"."""
    return f"{clock.hour % 12 or 12}:{clock.minute:02d} {'AM' if clock.hour < 12 else 'PM'}"


def day_words(day: date, today: date, is_dated: bool = False) -> str:
    """A day as the owner reads it: "today", "tomorrow", "Fri, Nov 20" (with the year when it is not this one).
    ``is_dated`` always names the date, for words read later than they are written."""
    if not is_dated:
        if day == today:
            return "today"
        if day == today + timedelta(days=1):
            return "tomorrow"
        if day == today - timedelta(days=1):
            return "yesterday"
    words = f"{day.strftime('%a')}, {day.strftime('%b')} {day.day}"
    return words if day.year == today.year else f"{words}, {day.year}"


def describe_due(due_date: date, due_time: time | None, kind: DueKind, today: date, is_dated: bool = False) -> str:
    """When a task is for, in words: "today at 5:00 PM", "by Fri, Nov 20" (``is_dated``: always the date)."""
    words = day_words(due_date, today, is_dated) + (f" at {clock_words(due_time)}" if due_time is not None else "")
    return f"by {words}" if kind == "by" else words
