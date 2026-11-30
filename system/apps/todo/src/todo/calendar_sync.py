"""Tasks with a time of day on a Google Calendar of their own, "mlem", which the owner sees beside theirs: one event per
task, kept in step as tasks change (added, moved, retitled, done, deleted). One way: mlem writes the calendar, and a
change made to an event in Google Calendar is not read back (the next change to its task writes over it).

The calendar is reached through the workspace's connection gateway (``LATCHKEY_GATEWAY`` and its password, which
every program here is given), which signs each request with the owner's connected Google account: no Google
credential is in the workspace. Whether syncing is on, and the calendar's id, are kept in ``calendar.json`` in the
data folder, with the data folder it was turned on for: a copy of the data elsewhere (a preview, a test) syncs
nothing, so it never puts its tasks on the owner's calendar. The store keeps which event stands for which task and
what it last said (``calendar_events``), so a restart writes only what changed, and the event of a task since deleted
is taken off.

A thread runs for the life of the app: after each change to the list, and every five minutes, it brings the calendar
in step. A failed request is tried again after 30 seconds, doubling to half an hour.

An event: the task's title ("Due: ..." for a deadline, "Done: ..." once done; an item's names its list), at its time
for half an hour, in the owner's time zone, showing as free (a task is not a meeting), with its project, its notes and
a link back to the task, and no reminder of the calendar's own (mlem sends the reminder, to the phone).
"""

import hashlib
import json
import os
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from datetime import date, datetime, timedelta, tzinfo
from datetime import time as TimeOfDay
from pathlib import Path
from typing import Any, Final

from imbue.imbue_common.frozen_model import FrozenModel
from loguru import logger
from pydantic import ValidationError

from todo.links import task_link
from todo.models import Task
from todo.store import TodoStore, to_iso

CONFIG_FILENAME: Final[str] = "calendar.json"
CALENDAR_NAME: Final[str] = "mlem"
CALENDAR_DESCRIPTION: Final[str] = "Tasks with a time, from mlem. mlem keeps this calendar in step with your list."
API: Final[str] = "https://www.googleapis.com/calendar/v3"
EVENT_LENGTH: Final[timedelta] = timedelta(minutes=30)
# An event's description is cut to this, its notes included.
LONGEST_DESCRIPTION: Final[int] = 4000
REQUEST_TIMEOUT_SECONDS: Final[float] = 20.0
FIRST_RETRY_SECONDS: Final[float] = 30.0
LONGEST_RETRY_SECONDS: Final[float] = 1800.0
IDLE_LOOK_SECONDS: Final[float] = 300.0
_PASSWORD_HEADER: Final[str] = "X-Latchkey-Gateway-Password"
_OVERRIDE_HEADER: Final[str] = "X-Latchkey-Gateway-Permissions-Override"
# What Google answers for an event or a calendar that is no longer there.
_GONE: Final[frozenset[int]] = frozenset({404, 410})


class CalendarError(Exception):
    """A request to Google Calendar failed; ``status`` is Google's answer (0 when it could not be reached)."""

    def __init__(self, status: int, problem: str) -> None:
        super().__init__(problem)
        self.status = status


class CalendarConfig(FrozenModel):
    """Whether tasks with a time go on the calendar, which calendar, and the data folder that was turned on for."""

    enabled: bool = False
    calendar_id: str = ""
    calendar_name: str = CALENDAR_NAME
    data_dir: str = ""


# One request to Google Calendar: method, URL, JSON body (or None); answers the parsed JSON (None for no body).
Sender = Callable[[str, str, dict[str, Any] | None], dict[str, Any] | None]


def read_config(data_dir: Path) -> CalendarConfig:
    try:
        return CalendarConfig.model_validate(json.loads((data_dir / CONFIG_FILENAME).read_text()))
    except FileNotFoundError:
        return CalendarConfig()
    except (OSError, json.JSONDecodeError, ValidationError) as error:
        logger.warning("Calendar sync is off: {} could not be read: {}", data_dir / CONFIG_FILENAME, error)
        return CalendarConfig()


def write_config(data_dir: Path, config: CalendarConfig) -> None:
    path = data_dir / CONFIG_FILENAME
    staging = path.with_suffix(".tmp")
    staging.write_text(json.dumps(config.model_dump(), indent=2))
    staging.replace(path)


def is_this_data(config: CalendarConfig, data_dir: Path) -> bool:
    """Whether ``config`` was turned on for this data folder (a copy of it elsewhere syncs nothing)."""
    return bool(config.data_dir) and Path(config.data_dir) == data_dir.resolve()


def gateway_sender(environ: Mapping[str, str] = os.environ) -> Sender | None:
    """A sender through the workspace's connection gateway, or None when this process has no gateway to use."""
    base = environ.get("LATCHKEY_GATEWAY", "").rstrip("/")
    password = environ.get("LATCHKEY_GATEWAY_PASSWORD", "")
    if not base or not password:
        return None
    headers = {_PASSWORD_HEADER: password, "Content-Type": "application/json"}
    override = environ.get("LATCHKEY_GATEWAY_PERMISSIONS_OVERRIDE", "")
    if override:
        headers[_OVERRIDE_HEADER] = override

    def send(method: str, url: str, body: dict[str, Any] | None) -> dict[str, Any] | None:
        request = urllib.request.Request(
            f"{base}/gateway/{url}",
            data=None if body is None else json.dumps(body).encode(),
            method=method,
            headers=headers,
        )
        try:
            with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
                text = response.read().decode()
        except urllib.error.HTTPError as error:
            raise CalendarError(error.code, f"Google Calendar answered {error.code}: {error.read().decode(errors='replace')[:300]}") from error
        except (urllib.error.URLError, OSError) as error:
            raise CalendarError(0, f"Google Calendar could not be reached: {error}") from error
        return json.loads(text) if text.strip() else None

    return send


def event_body(task: Task, zone_name: str, zone: tzinfo, origin: str | None) -> dict[str, Any]:
    """The event that stands for ``task``, which has a day and a time of day."""
    assert task.due_date is not None and task.due_time is not None
    start = datetime.combine(date.fromisoformat(task.due_date), TimeOfDay.fromisoformat(task.due_time), zone)
    title = f"{task.title} ({task.list_title})" if task.list_title else task.title
    if task.status == "done":
        summary = f"Done: {title}"
    elif task.due_kind == "by":
        summary = f"Due: {title}"
    else:
        summary = title
    link = task_link(origin, task.id, task.kind)
    lines = [f"From mlem, in the project “{task.project_name}”." if task.project_name else "From mlem."]
    if task.notes.strip():
        lines += ["", task.notes.strip()]
    if link:
        lines += ["", f"Open it in mlem: {link}"]
    description = "\n".join(lines)
    body: dict[str, Any] = {
        "summary": summary,
        "description": description if len(description) <= LONGEST_DESCRIPTION else description[: LONGEST_DESCRIPTION - 1] + "…",
        "start": {"dateTime": start.isoformat(), "timeZone": zone_name},
        "end": {"dateTime": (start + EVENT_LENGTH).isoformat(), "timeZone": zone_name},
        "transparency": "transparent",
        "reminders": {"useDefault": False, "overrides": []},
        "extendedProperties": {"private": {"mlemTaskId": str(task.id)}},
    }
    if link:
        body["source"] = {"title": "mlem", "url": link}
    return body


def fingerprint(body: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


class CalendarStatus(FrozenModel):
    """How syncing went, as last looked."""

    synced_at: str | None = None
    problem: str = ""


class CalendarSync:
    """Keeps the "mlem" calendar in step with the tasks that have a time of day."""

    def __init__(
        self,
        store: TodoStore,
        data_dir: Path,
        origin: Callable[[], str | None],
        send: Sender | None,
    ) -> None:
        self.store = store
        self.data_dir = data_dir
        self.origin = origin
        self.send = send
        self.status = CalendarStatus()
        self.stopping = threading.Event()
        self.retry_seconds = FIRST_RETRY_SECONDS
        # Held while the calendar is written, so a sync and turning syncing on or off never cross.
        self.lock = threading.Lock()

    def _calendars_url(self, calendar_id: str, *rest: str) -> str:
        return "/".join([API, "calendars", urllib.parse.quote(calendar_id, safe=""), *rest])

    def _ensure_calendar(self, config: CalendarConfig) -> CalendarConfig:
        """The config with its calendar: the one already named, else the owner's calendar by that name (made by mlem
        before), else a new one."""
        assert self.send is not None
        if config.calendar_id:
            return config
        listed = self.send("GET", f"{API}/users/me/calendarList?minAccessRole=owner&fields=items(id,summary)", None) or {}
        found = next((item["id"] for item in listed.get("items", []) if item.get("summary") == config.calendar_name), None)
        if found is None:
            zone_name = str(getattr(self.store.zone, "key", "UTC"))
            made = self.send("POST", f"{API}/calendars", {"summary": config.calendar_name, "description": CALENDAR_DESCRIPTION, "timeZone": zone_name})
            assert made is not None
            found = str(made["id"])
            logger.info("Made the calendar “{}” for mlem's tasks", config.calendar_name)
        config = config.model_copy(update={"calendar_id": found})
        write_config(self.data_dir, config)
        return config

    def sync_once(self) -> int:
        """Bring the calendar in step with the list; how many events were added, changed or taken off. Raises
        ``CalendarError`` when a request fails (what was done before it is kept)."""
        with self.lock:
            config = read_config(self.data_dir)
            if not config.enabled or not is_this_data(config, self.data_dir) or self.send is None:
                return 0
            config = self._ensure_calendar(config)
            zone_name = str(getattr(self.store.zone, "key", "UTC"))
            origin = self.origin()
            wanted = {task.id: event_body(task, zone_name, self.store.zone, origin) for task in self.store.timed_tasks()}
            kept = self.store.calendar_events()
            changed = 0
            for task_id, body in wanted.items():
                mark = fingerprint(body)
                record = kept.get(task_id)
                if record is not None and record.fingerprint == mark:
                    continue
                event = self._write_event(config, record.event_id if record is not None else None, body)
                self.store.keep_calendar_event(task_id, str(event["id"]), mark, str(event.get("htmlLink", "")))
                changed += 1
            for task_id, record in kept.items():
                if task_id in wanted:
                    continue
                try:
                    self.send("DELETE", self._calendars_url(config.calendar_id, "events", record.event_id), None)
                except CalendarError as error:
                    if error.status not in _GONE:
                        raise
                self.store.forget_calendar_event(task_id)
                changed += 1
            self.status = CalendarStatus(synced_at=to_iso(self.store.local_now()), problem="")
            return changed

    def _write_event(self, config: CalendarConfig, event_id: str | None, body: dict[str, Any]) -> dict[str, Any]:
        """The event written: put over the one kept, or added when there is none (or it was deleted in Google
        Calendar). The calendar itself deleted there is made again on the next look."""
        assert self.send is not None
        try:
            if event_id is not None:
                try:
                    written = self.send("PUT", self._calendars_url(config.calendar_id, "events", event_id), body)
                except CalendarError as error:
                    if error.status not in _GONE:
                        raise
                    written = self.send("POST", self._calendars_url(config.calendar_id, "events"), body)
            else:
                written = self.send("POST", self._calendars_url(config.calendar_id, "events"), body)
        except CalendarError as error:
            if error.status in _GONE:
                # The calendar is gone: the next look makes it again and writes every event afresh.
                write_config(self.data_dir, config.model_copy(update={"calendar_id": ""}))
                self.store.forget_calendar_events()
            raise
        assert written is not None
        return written

    def turn(self, is_on: bool) -> CalendarConfig:
        """Turn syncing on (for this data folder) or off. Off leaves the calendar and its events as they are."""
        with self.lock:
            config = read_config(self.data_dir)
            config = config.model_copy(update={"enabled": is_on, "data_dir": str(self.data_dir.resolve()) if is_on else config.data_dir})
            write_config(self.data_dir, config)
            self.status = CalendarStatus()
            return config

    def run_forever(self) -> None:
        while not self.stopping.is_set():
            version = self.store.version
            try:
                changed = self.sync_once()
            except CalendarError as error:
                self.status = CalendarStatus(synced_at=self.status.synced_at, problem=str(error))
                logger.warning("Could not bring the calendar in step; trying again in {:.0f}s: {}", self.retry_seconds, error)
                self.stopping.wait(self.retry_seconds)
                self.retry_seconds = min(self.retry_seconds * 2, LONGEST_RETRY_SECONDS)
                continue
            self.retry_seconds = FIRST_RETRY_SECONDS
            if changed:
                logger.info("Brought the calendar in step: {} event(s) written or taken off", changed)
            self.store.wait_for_change(version, IDLE_LOOK_SECONDS)

    def start(self) -> threading.Thread:
        thread = threading.Thread(target=self.run_forever, name="calendar", daemon=True)
        thread.start()
        return thread
