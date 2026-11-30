"""The clock's part in mlem: reminders written when their time comes and sent to the phone, the morning summary (once
a day, in its morning window, only with something to say), and agents woken when a task they waited for reaches its
day."""

import json
from datetime import date, timedelta
from datetime import time as TimeOfDay
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from todo.notify import Alert, Alerter
from todo.reminders import Reminders, compose_summary
from todo.store import Due, TodoStore
from todo.testing import FakeClock

PACIFIC = ZoneInfo("America/Los_Angeles")
ORIGIN = "https://mlem.example"


@pytest.fixture
def pacific(tmp_path: Path, clock: FakeClock) -> TodoStore:
    # The clock starts at 12:00 UTC on Sunday Nov 8, 2026: 4:00 AM in the owner's zone.
    return TodoStore(tmp_path / "pacific" / "todo.sqlite3", clock=clock, zone=PACIFIC)


def _add(store: TodoStore, title: str, due: Due) -> int:
    return store.create_task(title=title, notes="", for_agents=False, source="typed", added_by="You", due=due).id


def _alerts_on(tmp_path: Path) -> Path:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "ntfy.json").write_text(json.dumps({"topic": "mlem"}))
    return data_dir


def test_the_morning_summary_goes_once_in_its_window_with_today_timed_first_and_what_is_overdue(
    tmp_path: Path, clock: FakeClock, pacific: TodoStore
) -> None:
    sent: list[Alert] = []
    reminders = Reminders(pacific, _alerts_on(tmp_path), lambda: ORIGIN, send=lambda server, alert: sent.append(alert))
    _add(pacific, "Pay rent", Due(due_date=date(2026, 11, 8), kind="by"))
    _add(pacific, "Call mom", Due(due_date=date(2026, 11, 8), due_time=TimeOfDay(17, 0), remind_before=0))
    _add(pacific, "Renew passport", Due(due_date=date(2026, 11, 5)))

    reminders.tick()
    assert sent == []
    clock.advance(timedelta(hours=4, minutes=1))
    reminders.tick()
    reminders.tick()
    (summary,) = sent
    assert (summary.title, summary.message, summary.click) == (
        "Today: 2 things, 1 overdue",
        "5:00 PM · Call mom\ndue · Pay rent\nOverdue · Renew passport (Thu, Nov 5)",
        f"{ORIGIN}/",
    )
    # A new day's summary waits for its morning; a morning with nothing for the day sends nothing.
    clock.advance(timedelta(hours=10))
    reminders.tick()
    assert len(sent) == 1


def test_a_morning_with_nothing_due_and_a_list_with_alerts_off_send_no_summary(
    tmp_path: Path, clock: FakeClock, pacific: TodoStore
) -> None:
    sent: list[Alert] = []
    data_dir = _alerts_on(tmp_path)
    reminders = Reminders(pacific, data_dir, lambda: ORIGIN, send=lambda server, alert: sent.append(alert))
    clock.advance(timedelta(hours=5))
    assert not reminders.send_summary_if_due()
    (data_dir / "ntfy.json").unlink()
    _add(pacific, "Pay rent", Due(due_date=date(2026, 11, 9)))
    clock.advance(timedelta(days=1))
    assert not reminders.send_summary_if_due()
    assert sent == []


def test_a_reminder_reaches_the_phone_through_the_alerter_with_a_link_to_its_task(
    tmp_path: Path, clock: FakeClock, pacific: TodoStore
) -> None:
    sent: list[Alert] = []
    data_dir = _alerts_on(tmp_path)
    alerter = Alerter(pacific, data_dir, lambda: ORIGIN, send=lambda server, alert: sent.append(alert))
    reminders = Reminders(pacific, data_dir, lambda: ORIGIN, send=lambda server, alert: sent.append(alert))
    alerter.send_once()
    oven = _add(pacific, "Check the oven", Due(due_date=date(2026, 11, 8), due_time=TimeOfDay(5, 0), remind_before=0))
    reminders.tick()
    assert reminders.seconds_to_sleep() == 60
    clock.advance(timedelta(hours=1))
    reminders.tick()
    alerter.send_once()
    (alert,) = sent
    assert (alert.title, alert.message, alert.priority, alert.click) == (
        "Reminder: Check the oven", "Sun, Nov 8 at 5:00 AM", 4, f"{ORIGIN}/open/task/{oven}"
    )


def test_the_clock_wakes_agents_when_a_task_they_waited_for_reaches_its_day(
    tmp_path: Path, clock: FakeClock, pacific: TodoStore
) -> None:
    reminders = Reminders(pacific, tmp_path, lambda: ORIGIN, send=lambda server, alert: None)
    pacific.create_task(
        title="Call the restaurant", notes="", for_agents=True, source="typed", added_by="You",
        due=Due(due_date=date(2026, 11, 8), due_time=TimeOfDay(4, 1)),
    )
    reminders.tick()
    assert reminders.awaited is not None and reminders.awaited.isoformat() == "2026-11-08T12:01:00+00:00"
    version = pacific.version
    clock.advance(timedelta(seconds=61))
    reminders.tick()
    assert pacific.version != version
    assert reminders.awaited is None


def test_the_summary_names_eight_and_says_how_many_more(pacific: TodoStore) -> None:
    for number in range(10):
        _add(pacific, f"Errand {number}", Due(due_date=date(2026, 11, 8)))
    today, overdue = pacific.due_summary(date(2026, 11, 8))
    summary = compose_summary(today, overdue, date(2026, 11, 8), "mlem", None)
    assert summary is not None
    assert summary.title == "Today: 10 things"
    assert summary.message.splitlines()[-2:] == ["Errand 7", "and 2 more"]
    assert summary.click is None
    assert compose_summary([], [], date(2026, 11, 8), "mlem", None) is None
