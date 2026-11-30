"""Reading when a task is for out of what was typed or said: the day and time read, the words taken off the title, and
the words that are left alone because they say no time."""

from datetime import date, datetime, time
from zoneinfo import ZoneInfo

import pytest

from todo.when import describe_due, read_text, read_when_words

# A Sunday afternoon in the owner's zone.
NOW = datetime(2026, 11, 15, 15, 20, tzinfo=ZoneInfo("America/Los_Angeles"))


@pytest.mark.parametrize(
    ("typed", "title", "due_date", "due_time", "kind"),
    [
        ("Remind me to call mom tomorrow at 5", "Call mom", date(2026, 11, 16), time(17, 0), "on"),
        ("remind me tomorrow to call bob", "Call bob", date(2026, 11, 16), None, "on"),
        ("Pay rent on the 1st", "Pay rent", date(2026, 12, 1), None, "on"),
        ("Submit report by Friday", "Submit report", date(2026, 11, 20), None, "by"),
        ("Email Sarah before Friday 5pm", "Email Sarah", date(2026, 11, 20), time(17, 0), "by"),
        ("Dentist on Friday at 3pm", "Dentist", date(2026, 11, 20), time(15, 0), "on"),
        ("Call mom Friday", "Call mom", date(2026, 11, 20), None, "on"),
        # A time on its own is the next time it comes round: 5 PM is still ahead, 2 PM has passed.
        ("Call mom at 5", "Call mom", date(2026, 11, 15), time(17, 0), "on"),
        ("Call mom at 2", "Call mom", date(2026, 11, 16), time(14, 0), "on"),
        ("meeting at 9:30", "Meeting", date(2026, 11, 16), time(9, 30), "on"),
        ("take the bins out tonight", "Take the bins out", date(2026, 11, 15), time(20, 0), "on"),
        ("Call the restaurant friday evening at 7", "Call the restaurant", date(2026, 11, 20), time(19, 0), "on"),
        ("Call grandma the day after tomorrow morning", "Call grandma", date(2026, 11, 17), time(9, 0), "on"),
        ("remind me in 2 hours to check the oven", "Check the oven", date(2026, 11, 15), time(17, 20), "on"),
        ("Send invoice in a week", "Send invoice", date(2026, 11, 22), None, "on"),
        ("Concert Nov 20", "Concert", date(2026, 11, 20), None, "on"),
        ("Taxes due April 15", "Taxes", date(2027, 4, 15), None, "by"),
        ("Doctor 11/20 at 3pm", "Doctor", date(2026, 11, 20), time(15, 0), "on"),
        ("Renew passport by 2026-12-01", "Renew passport", date(2026, 12, 1), None, "by"),
        ("Lunch with Sam next tuesday at noon", "Lunch with Sam", date(2026, 11, 17), time(12, 0), "on"),
        ("Water plants on sat", "Water plants", date(2026, 11, 21), None, "on"),
        ("Pick up the cake on Saturday for Sam's party", "Pick up the cake for Sam's party", date(2026, 11, 21), None, "on"),
    ],
)
def test_the_day_and_time_come_off_the_title(
    typed: str, title: str, due_date: date, due_time: time | None, kind: str
) -> None:
    read = read_text(typed, NOW)
    assert read.when is not None
    assert (read.title, read.when.due_date, read.when.due_time, read.when.kind) == (title, due_date, due_time, kind)


@pytest.mark.parametrize(
    "typed",
    [
        "Buy 2 apples",
        "Buy 1/2 gallon milk",
        "Fix the 2nd floor light",
        "Watch the Friday game",
        "Friday dinner with Sam",
        "Sat on the couch",
        "Gym every monday",
        # Nothing but a time leaves no title: the words stay as they are.
        "tomorrow",
    ],
)
def test_words_that_say_no_time_are_left_alone(typed: str) -> None:
    read = read_text(typed, NOW)
    assert (read.title, read.when) == (typed, None)


def test_remind_me_is_noticed_with_or_without_a_time() -> None:
    assert read_text("Remind me to call mom at 5", NOW).asked_reminder
    timeless = read_text("remind me to stretch", NOW)
    assert (timeless.title, timeless.when, timeless.asked_reminder) == ("Stretch", None, True)
    assert not read_text("Call mom at 5", NOW).asked_reminder


def test_the_words_a_voice_note_gives_for_when_are_read_alone() -> None:
    upcoming = read_when_words("this upcoming Thursday", NOW)
    assert upcoming is not None and (upcoming.due_date, upcoming.due_time) == (date(2026, 11, 19), None)
    deadline = read_when_words("by the 20th", NOW)
    assert deadline is not None and (deadline.due_date, deadline.kind) == (date(2026, 11, 20), "by")
    soon = read_when_words("in two hours", NOW)
    assert soon is not None and (soon.due_date, soon.due_time) == (date(2026, 11, 15), time(17, 20))
    assert read_when_words("sometime soon", NOW) is None
    assert read_when_words("", NOW) is None


def test_when_reads_as_the_owner_would_say_it() -> None:
    today = date(2026, 11, 15)
    assert describe_due(today, time(17, 0), "on", today) == "today at 5:00 PM"
    assert describe_due(date(2026, 11, 16), None, "on", today) == "tomorrow"
    assert describe_due(date(2026, 11, 20), None, "by", today) == "by Fri, Nov 20"
    assert describe_due(date(2027, 1, 3), time(0, 30), "on", today) == "Sun, Jan 3, 2027 at 12:30 AM"
    assert describe_due(today, time(17, 0), "on", today, is_dated=True) == "Sun, Nov 15 at 5:00 PM"
