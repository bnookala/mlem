"""The clock's part in mlem: reminders sent when their time comes, a summary of the day each morning, and agents told
when a task they waited for reaches its day.

A thread runs for the life of the app, as the phone alerter does. When a task's reminder falls due it writes a
'reminder' entry on the task's thread, which the alerter sends to the owner's phone as it sends an agent's question.
It sleeps until the next moment the clock matters (a reminder, a task's day, the morning summary) or the list changes,
and never longer than a minute, so a missed wake costs at most that.

The morning summary goes at 8:00 in the owner's time zone, or as soon after as the app is up, until noon: what is for
today, timed first, and what is overdue. A day with neither sends nothing. The day it last went is kept in
``summary_sent.json`` beside the phone alert settings, so a restart does not send it twice.
"""

import json
import sqlite3
import threading
from collections.abc import Callable
from datetime import date, datetime, timedelta
from datetime import time as TimeOfDay
from pathlib import Path
from typing import Final

from loguru import logger

from todo.models import Task
from todo.notify import (
    LONGEST_MESSAGE,
    Alert,
    AlertError,
    Sender,
    read_config,
    send_to_ntfy,
)
from todo.store import TodoStore
from todo.when import clock_words, day_words

SUMMARY_FILENAME: Final[str] = "summary_sent.json"
# When the morning summary goes, and the latest it still goes on a day the app was down at that time.
SUMMARY_TIME: Final[TimeOfDay] = TimeOfDay(8, 0)
SUMMARY_LATEST: Final[TimeOfDay] = TimeOfDay(12, 0)
LONGEST_SLEEP_SECONDS: Final[float] = 60.0
# How many tasks the summary names before it says how many more there are.
SUMMARY_NAMED: Final[int] = 8


def _task_words(task: Task) -> str:
    return f"{task.title} ({task.list_title})" if task.list_title else task.title


def compose_summary(today: list[Task], overdue: list[Task], day: date, topic: str, origin: str | None) -> Alert | None:
    """The morning's alert: what is for ``day`` (with its time, or "due" for a deadline) and what is overdue; None
    when there is neither."""
    if not today and not overdue:
        return None
    lines = []
    for task in today[:SUMMARY_NAMED]:
        if task.due_time:
            lead = ("by " if task.due_kind == "by" else "") + clock_words(TimeOfDay.fromisoformat(task.due_time))
        else:
            lead = "due" if task.due_kind == "by" else ""
        lines.append(f"{lead} · {_task_words(task)}" if lead else _task_words(task))
    if len(today) > SUMMARY_NAMED:
        lines.append(f"and {len(today) - SUMMARY_NAMED} more")
    for task in overdue[:SUMMARY_NAMED]:
        assert task.due_date is not None
        lines.append(f"Overdue · {_task_words(task)} ({day_words(date.fromisoformat(task.due_date), day)})")
    if len(overdue) > SUMMARY_NAMED:
        lines.append(f"and {len(overdue) - SUMMARY_NAMED} more overdue")
    if today:
        title = f"Today: {len(today)} {'thing' if len(today) == 1 else 'things'}"
        if overdue:
            title += f", {len(overdue)} overdue"
    else:
        title = f"Overdue: {len(overdue)} {'thing' if len(overdue) == 1 else 'things'}"
    message = "\n".join(lines)
    return Alert(
        topic=topic,
        title=title,
        message=message if len(message) <= LONGEST_MESSAGE else message[: LONGEST_MESSAGE - 1] + "…",
        priority=3,
        tags=["spiral_calendar"],
        click=f"{origin}/" if origin else None,
    )


class Reminders:
    """Writes each reminder when its time comes, sends the morning summary, and wakes agents when a task they waited
    for reaches its day."""

    def __init__(
        self,
        store: TodoStore,
        data_dir: Path,
        origin: Callable[[], str | None],
        send: Sender = send_to_ntfy,
    ) -> None:
        self.store = store
        self.data_dir = data_dir
        self.origin = origin
        self.send = send
        self.stopping = threading.Event()
        # The moment the clock was next due to matter, as last looked: once past, agents waiting are told.
        self.awaited: datetime | None = None

    def _summary_sent_on(self) -> str | None:
        try:
            saved = json.loads((self.data_dir / SUMMARY_FILENAME).read_text())
        except (OSError, json.JSONDecodeError):
            return None
        day = saved.get("day") if isinstance(saved, dict) else None
        return day if isinstance(day, str) else None

    def _keep_summary_sent(self, day: date) -> None:
        path = self.data_dir / SUMMARY_FILENAME
        staging = path.with_suffix(".tmp")
        staging.write_text(json.dumps({"day": day.isoformat()}))
        staging.replace(path)

    def send_summary_if_due(self) -> bool:
        """Send the morning summary when it is time and has not gone today; whether one went. Raises ``AlertError``
        when the send fails (it is tried again on the next look)."""
        now = self.store.local_now()
        if not SUMMARY_TIME <= now.time() < SUMMARY_LATEST or self._summary_sent_on() == now.date().isoformat():
            return False
        config = read_config(self.data_dir)
        if config is None:
            return False
        today, overdue = self.store.due_summary(now.date())
        alert = compose_summary(today, overdue, now.date(), config.topic.strip(), self.origin())
        if alert is not None:
            self.send(config.server, alert)
            logger.info("Sent the morning summary: {} for today, {} overdue", len(today), len(overdue))
        self._keep_summary_sent(now.date())
        return alert is not None

    def tick(self) -> None:
        """One look at the clock: due reminders written, agents told of a task that reached its day, and the morning
        summary sent when it is time."""
        self.store.fire_due_reminders()
        if self.awaited is not None and self.store.local_now() >= self.awaited:
            self.store.touch()
        self.awaited = self.store.next_moment()
        try:
            self.send_summary_if_due()
        except AlertError as error:
            logger.warning("Could not send the morning summary; trying again shortly: {}", error)

    def seconds_to_sleep(self) -> float:
        """Until the next moment the clock matters (a reminder, a task's day, the morning summary), at most a minute."""
        now = self.store.local_now()
        moments = [moment for moment in (self.awaited,) if moment is not None]
        summary_at = datetime.combine(now.date(), SUMMARY_TIME, now.tzinfo)
        moments.append(summary_at if summary_at > now else summary_at + timedelta(days=1))
        soonest = min((moment - now).total_seconds() for moment in moments)
        return max(0.5, min(LONGEST_SLEEP_SECONDS, soonest))

    def run_forever(self) -> None:
        while not self.stopping.is_set():
            try:
                self.tick()
            except (sqlite3.Error, OSError) as error:
                logger.warning("The reminder clock could not look at the list; looking again in a minute: {}", error)
                self.stopping.wait(LONGEST_SLEEP_SECONDS)
                continue
            self.store.wait_for_change(self.store.version, self.seconds_to_sleep())

    def start(self) -> threading.Thread:
        thread = threading.Thread(target=self.run_forever, name="reminders", daemon=True)
        thread.start()
        return thread
