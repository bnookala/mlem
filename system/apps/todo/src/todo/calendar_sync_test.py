"""Tasks with a time on the owner's Google Calendar, against a stand-in for Google: the "mlem" calendar made (or found)
once, an event per timed task written, rewritten and taken off as the tasks change, nothing written twice, and nothing
at all from a copy of the data or with syncing off."""

import itertools
import json
from datetime import date
from datetime import time as TimeOfDay
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

import pytest
from flask.testing import FlaskClient

from todo import runner
from todo.calendar_sync import (
    CONFIG_FILENAME,
    CalendarError,
    CalendarSync,
    read_config,
    write_config,
)
from todo.models import TaskEdit
from todo.store import Due, TodoStore
from todo.testing import agent_identity

ORIGIN = "https://mlem.example"
API = "https://www.googleapis.com/calendar/v3"


class FakeGoogle:
    """Google Calendar as far as mlem uses it: the calendar list, calendars, and their events."""

    def __init__(self) -> None:
        self.calendars: dict[str, dict[str, Any]] = {"me@example.com": {"summary": "Personal", "events": {}}}
        self.requests: list[tuple[str, str]] = []
        self.ids = itertools.count(1)

    def send(self, method: str, url: str, body: dict[str, Any] | None) -> dict[str, Any] | None:
        parsed = urlparse(url)
        assert url.startswith(API), url
        path = [unquote(part) for part in parsed.path.removeprefix("/calendar/v3/").split("/")]
        self.requests.append((method, "/".join(path)))
        if path == ["users", "me", "calendarList"]:
            return {"items": [{"id": key, "summary": value["summary"]} for key, value in self.calendars.items()]}
        if path == ["calendars"] and method == "POST":
            assert body is not None
            calendar_id = f"made-{next(self.ids)}@group.calendar.google.com"
            self.calendars[calendar_id] = {"summary": body["summary"], "events": {}}
            return {"id": calendar_id, "summary": body["summary"]}
        assert path[0] == "calendars" and path[2] == "events"
        calendar = self.calendars.get(path[1])
        if calendar is None:
            raise CalendarError(404, "Not Found")
        events = calendar["events"]
        if method == "POST":
            assert body is not None
            event_id = f"event{next(self.ids)}"
            events[event_id] = body
            return {"id": event_id, "htmlLink": f"https://calendar.example/{event_id}"}
        event_id = path[3]
        if event_id not in events:
            raise CalendarError(410, "Gone")
        if method == "PUT":
            assert body is not None
            events[event_id] = body
            return {"id": event_id, "htmlLink": f"https://calendar.example/{event_id}"}
        assert method == "DELETE"
        del events[event_id]
        return None

    def mlem_events(self) -> list[dict[str, Any]]:
        (calendar,) = [value for value in self.calendars.values() if value["summary"] == "mlem"]
        return list(calendar["events"].values())


@pytest.fixture
def google() -> FakeGoogle:
    return FakeGoogle()


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    path = tmp_path / "data"
    path.mkdir()
    return path


@pytest.fixture
def sync(store: TodoStore, data_dir: Path, google: FakeGoogle) -> CalendarSync:
    return CalendarSync(store, data_dir, lambda: ORIGIN, google.send)


def _timed(store: TodoStore, title: str, hour: int, kind: str = "on", notes: str = "") -> int:
    due = Due(due_date=date(2026, 11, 10), due_time=TimeOfDay(hour, 0), kind="by" if kind == "by" else "on", remind_before=0)
    return store.create_task(title=title, notes=notes, for_agents=False, source="typed", added_by="You", due=due).id


def test_turned_on_it_makes_the_mlem_calendar_and_puts_each_timed_task_on_it(
    store: TodoStore, sync: CalendarSync, google: FakeGoogle, data_dir: Path
) -> None:
    call = _timed(store, "Call mom", 17, notes="Ask about Thanksgiving.")
    _timed(store, "Submit the report", 9, kind="by")
    store.create_task(
        title="Pay rent", notes="", for_agents=False, source="typed", added_by="You", due=Due(due_date=date(2026, 11, 10))
    )
    assert sync.sync_once() == 0
    assert google.requests == []

    sync.turn(True)
    assert sync.sync_once() == 2
    assert read_config(data_dir).calendar_id.startswith("made-")
    first, second = google.mlem_events()
    assert first == {
        "summary": "Call mom",
        "description": f"From mlem, in the project “home”.\n\nAsk about Thanksgiving.\n\nOpen it in mlem: {ORIGIN}/open/task/{call}",
        "start": {"dateTime": "2026-11-10T17:00:00+00:00", "timeZone": "UTC"},
        "end": {"dateTime": "2026-11-10T17:30:00+00:00", "timeZone": "UTC"},
        "transparency": "transparent",
        "reminders": {"useDefault": False, "overrides": []},
        "extendedProperties": {"private": {"mlemTaskId": str(call)}},
        "source": {"title": "mlem", "url": f"{ORIGIN}/open/task/{call}"},
    }
    assert second["summary"] == "Due: Submit the report"
    assert store.get_task(call).calendar_link == "https://calendar.example/event2"

    # Nothing changed, nothing is written.
    google.requests.clear()
    assert sync.sync_once() == 0
    assert google.requests == []


def test_events_follow_their_tasks_and_go_when_the_time_or_the_task_does(
    store: TodoStore, sync: CalendarSync, google: FakeGoogle
) -> None:
    call = _timed(store, "Call mom", 17)
    oven = _timed(store, "Check the oven", 12)
    sync.turn(True)
    sync.sync_once()

    store.edit_task(call, TaskEdit(title="Call mom and dad", due_time="18:00"))
    store.edit_task(oven, TaskEdit(status="done"))
    assert sync.sync_once() == 2
    assert sorted(event["summary"] for event in google.mlem_events()) == ["Call mom and dad", "Done: Check the oven"]
    assert [event["start"]["dateTime"] for event in google.mlem_events() if event["summary"] == "Call mom and dad"] == [
        "2026-11-10T18:00:00+00:00"
    ]

    store.edit_task(call, TaskEdit(due_time=""))
    store.delete_task(oven)
    assert sync.sync_once() == 2
    assert google.mlem_events() == []
    assert store.calendar_events() == {}


def test_an_event_or_the_calendar_deleted_in_google_is_written_again(
    store: TodoStore, sync: CalendarSync, google: FakeGoogle, data_dir: Path
) -> None:
    call = _timed(store, "Call mom", 17)
    sync.turn(True)
    sync.sync_once()
    (calendar_id,) = [key for key, value in google.calendars.items() if value["summary"] == "mlem"]
    google.calendars[calendar_id]["events"].clear()
    store.edit_task(call, TaskEdit(title="Call mom back"))
    assert sync.sync_once() == 1
    assert [event["summary"] for event in google.mlem_events()] == ["Call mom back"]

    del google.calendars[calendar_id]
    store.edit_task(call, TaskEdit(title="Call mom tonight"))
    with pytest.raises(CalendarError):
        sync.sync_once()
    assert read_config(data_dir).calendar_id == ""
    assert sync.sync_once() == 1
    assert [event["summary"] for event in google.mlem_events()] == ["Call mom tonight"]


def test_a_calendar_already_named_mlem_is_used_and_a_copy_of_the_data_syncs_nothing(
    store: TodoStore, sync: CalendarSync, google: FakeGoogle, data_dir: Path, tmp_path: Path
) -> None:
    google.calendars["mine@group.calendar.google.com"] = {"summary": "mlem", "events": {}}
    _timed(store, "Call mom", 17)
    sync.turn(True)
    sync.sync_once()
    assert read_config(data_dir).calendar_id == "mine@group.calendar.google.com"
    assert ("POST", "calendars") not in google.requests

    copy = tmp_path / "copy"
    copy.mkdir()
    (copy / CONFIG_FILENAME).write_text((data_dir / CONFIG_FILENAME).read_text())
    google.requests.clear()
    _timed(store, "Check the oven", 12)
    assert CalendarSync(store, copy, lambda: ORIGIN, google.send).sync_once() == 0
    assert google.requests == []

    sync.turn(False)
    assert sync.sync_once() == 0
    assert google.requests == []


def test_the_owner_turns_the_calendar_on_and_off_over_the_api_and_agents_may_not(
    client: FlaskClient, store: TodoStore, google: FakeGoogle, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calendar = CalendarSync(store, data_dir, lambda: ORIGIN, google.send)
    monkeypatch.setattr(runner, "DATA_DIR", data_dir)
    monkeypatch.setattr(runner, "_calendar", lambda: calendar)
    off = json.loads(client.get("/api/calendar").get_data(as_text=True))
    assert off == {
        "enabled": False, "is_this_data": True, "can_reach": True, "calendar_name": "mlem", "events": 0,
        "synced_at": None, "problem": "",
    }
    assert client.patch("/api/calendar", json={"enabled": True}, headers=agent_identity("agent-ada", "Ada")).status_code == 403
    on = json.loads(client.patch("/api/calendar", json={"enabled": True}).get_data(as_text=True))
    assert on["enabled"] is True
    assert read_config(data_dir).data_dir == str(data_dir.resolve())
    _timed(store, "Call mom", 17)
    calendar.sync_once()
    state = json.loads(client.get("/api/calendar").get_data(as_text=True))
    assert (state["events"], state["problem"]) == (1, "")
    assert state["synced_at"] is not None

    write_config(data_dir, read_config(data_dir).model_copy(update={"data_dir": "/somewhere/else"}))
    assert json.loads(client.get("/api/calendar").get_data(as_text=True))["is_this_data"] is False
