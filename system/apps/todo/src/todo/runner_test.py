"""The app's HTTP API: who the caller is, what each caller may do, the task lifecycle over HTTP, waiting for changes,
voice notes, and agent keys (over a stand-in for the workspace's agent-access program)."""

import json
import threading
import time
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from app_schema.testing import assert_api_schema_describes_app
from flask.testing import FlaskClient

from todo import runner, whiteboard
from todo.board import GAP, NOTE_HEIGHT, NOTE_WIDTH
from todo.models import VoiceHelperReport
from todo.note_shortener import ShortenError
from todo.runner import app
from todo.store import SplitTask, TodoStore
from todo.testing import (
    OWNER_IDENTITY,
    VISITOR_IDENTITY,
    FakeAgentAccess,
    FakeClock,
    agent_identity,
    listed_grant,
)
from todo.titles import Titler
from todo.voice import VoiceSplitError

ADA = agent_identity("agent-ada", "Ada")
BOB = agent_identity("agent-bob", "Bob")


def _json(response: Any) -> Any:
    return json.loads(response.get_data(as_text=True))


def _add(client: FlaskClient, title: str = "Book the dentist", **extra: Any) -> int:
    """A task the owner handed to agents, unless ``extra`` says otherwise."""
    response = client.post("/api/tasks", json={"title": title, "for_agents": True, **extra})
    assert response.status_code == 201, response.get_data(as_text=True)
    return _json(response)["id"]


def test_the_app_describes_its_api_the_way_its_manifest_says() -> None:
    assert_api_schema_describes_app(app.test_client(), Path(__file__).resolve().parents[2] / "app.toml")


# -- the page and its files ----------------------------------------------------


def test_the_page_carries_the_shell_script_under_its_security_policy(client: FlaskClient) -> None:
    response = client.get("/")

    assert response.status_code == 200
    page = response.get_data(as_text=True)
    assert '<script src="/static/app.js"></script>' in page
    assert page.count(runner.SHELL_PAGE_SCRIPT) == 1
    assert page.index(runner.SHELL_PAGE_SCRIPT) < page.index("</body>")
    assert response.headers["Content-Security-Policy"] == runner.CONTENT_SECURITY_POLICY


def test_the_page_serves_its_own_stylesheet_and_script_and_nothing_else(client: FlaskClient) -> None:
    css = client.get("/static/app.css")
    script = client.get("/static/app.js")

    assert (css.status_code, css.mimetype) == (200, "text/css")
    assert (script.status_code, script.mimetype) == (200, "text/javascript")
    assert "liveLoop" in script.get_data(as_text=True)
    assert client.get("/static/index.html").status_code == 404
    assert client.get("/static/..%2Frunner.py").status_code == 404
    assert client.get("/_static/runner.py").status_code == 404


def test_the_page_serves_the_sticky_notes_handwriting_and_no_other_file_beside_it(client: FlaskClient) -> None:
    font = client.get("/static/fonts/Shantell_Sans-Informal_Bold.woff2")

    assert (font.status_code, font.mimetype) == (200, "font/woff2")
    assert font.get_data()[:4] == b"wOF2"
    assert client.get("/static/fonts/Shantell_Sans-OFL.txt").status_code == 404
    assert client.get("/static/fonts/..%2Frunner.py").status_code == 404


def test_the_page_loads_the_workspace_theme_script_after_its_own_stylesheet(client: FlaskClient) -> None:
    head = client.get("/").get_data(as_text=True).split("</head>")[0]
    script = client.get("/_static/workspace_theme.js")

    assert head.index('href="/static/app.css"') < head.index('<script src="/_static/workspace_theme.js"></script>')
    assert (script.status_code, script.mimetype) == (200, "text/javascript")
    assert "shell:theme" in script.get_data(as_text=True)


def test_health(client: FlaskClient) -> None:
    assert _json(client.get("/health")) == {"status": "ok"}


# -- who is calling ------------------------------------------------------------


def test_a_request_from_inside_the_workspace_is_the_owner(client: FlaskClient) -> None:
    task = _json(client.post("/api/tasks", json={"title": "Typed"}))

    assert (task["source"], task["added_by"]) == ("typed", "You")


def test_a_named_request_from_inside_the_workspace_is_a_local_agent(client: FlaskClient) -> None:
    task_id = _add(client)

    claimed = _json(client.post(f"/api/tasks/{task_id}/claim", headers={"X-Agent-Name": "  Script  "}))

    assert (claimed["agent_id"], claimed["agent_name"]) == ("local:Script", "Script")
    assert client.patch(f"/api/tasks/{task_id}", json={"title": "x"}, headers={"X-Agent-Name": "Script"}).status_code == 403


def test_an_agent_through_the_gateway_is_known_by_its_key(client: FlaskClient) -> None:
    task = _json(client.post("/api/tasks", json={"title": "A follow-up", "for_agents": True}, headers=ADA))

    assert (task["source"], task["added_by"]) == ("agent", "Ada")
    claimed = _json(client.post(f"/api/tasks/{task['id']}/claim", headers=ADA))
    assert (claimed["agent_id"], claimed["agent_name"]) == ("agent-ada", "Ada")


def test_the_owner_through_the_gateway_is_the_owner(client: FlaskClient) -> None:
    task = _json(client.post("/api/tasks", json={"title": "From my phone"}, headers=OWNER_IDENTITY))

    assert (task["source"], task["added_by"]) == ("typed", "You")


def test_an_identity_that_is_not_json_is_a_visitor_not_the_owner(
    client: FlaskClient, agent_access: FakeAgentAccess
) -> None:
    garbled = {"X-Imbue-Identity": "not json"}

    task = _json(client.post("/api/tasks", json={"title": "?"}, headers=garbled))

    assert task["added_by"] == "A visitor"
    assert client.get("/api/agent-access", headers=garbled).status_code == 403
    assert agent_access.calls == []


def test_the_owner_working_a_task_acts_as_the_agent_in_the_workspace(client: FlaskClient) -> None:
    task_id = _add(client)

    claimed = _json(client.post(f"/api/tasks/{task_id}/claim"))

    assert (claimed["agent_id"], claimed["agent_name"]) == ("local:workspace", "Agent in your workspace")


@pytest.mark.parametrize(
    "method, path, body",
    [
        ("PATCH", "/api/tasks/{id}", {"status": "done"}),
        ("DELETE", "/api/tasks/{id}", None),
        ("POST", "/api/tasks/{id}/replies", {"text": "hi"}),
        ("POST", "/api/tasks/{id}/blockers", {"blocker_id": 1}),
        ("DELETE", "/api/tasks/{id}/blockers/1", None),
    ],
)
def test_agents_may_not_do_what_only_the_owner_does(
    client: FlaskClient, store: TodoStore, method: str, path: str, body: dict[str, Any] | None
) -> None:
    task_id = _add(client)

    response = client.open(path.format(id=task_id), method=method, json=body, headers=ADA)

    assert response.status_code == 403
    assert "Only the list's owner" in _json(response)["detail"]
    task = store.get_task(task_id)
    assert (task.status, task.events) == ("open", [])


@pytest.mark.parametrize(
    "method, path, body",
    [
        ("GET", "/api/agent-access", None),
        ("POST", "/api/agent-access/invites", {"name_hint": "Mallory"}),
        ("DELETE", "/api/agent-access/agents/agent-ada", None),
    ],
)
@pytest.mark.parametrize("identity", [ADA, VISITOR_IDENTITY, {"X-Agent-Name": "Script"}], ids=["agent", "visitor", "local-agent"])
def test_only_the_owner_manages_agent_keys(
    client: FlaskClient,
    agent_access: FakeAgentAccess,
    method: str,
    path: str,
    body: dict[str, Any] | None,
    identity: dict[str, str],
) -> None:
    agent_access.answer("list", {"agents": [listed_grant("agent-ada", "Ada", ["todo"])]})

    response = client.open(path, method=method, json=body, headers=identity)

    assert response.status_code == 403
    assert _json(response)["detail"] == "Only the workspace's owner can manage agent keys."
    assert agent_access.calls == []


# -- the lifecycle over HTTP ---------------------------------------------------


def test_an_agent_works_a_task_to_done_asking_the_owner_on_the_way(client: FlaskClient) -> None:
    task_id = _add(client, notes="Dr. Lee, any weekday")

    assert client.post(f"/api/tasks/{task_id}/claim", headers=ADA).status_code == 200
    refused = client.post(f"/api/tasks/{task_id}/claim", headers=BOB)
    assert refused.status_code == 409
    assert _json(refused)["detail"] == "Ada already has this task."
    assert client.post(f"/api/tasks/{task_id}/claim", headers=ADA).status_code == 200

    asked = _json(client.post(f"/api/tasks/{task_id}/questions", json={"text": "Morning or afternoon?"}, headers=ADA))
    assert (asked["status"], asked["open_question"]) == ("waiting", "Morning or afternoon?")
    assert [task["id"] for task in _json(client.get("/api/tasks?status=waiting"))["tasks"]] == [task_id]

    replied = _json(client.post(f"/api/tasks/{task_id}/replies", json={"text": "Morning."}))
    assert (replied["status"], replied["has_new_reply"]) == ("working", True)

    work = _json(client.get("/api/work", headers=ADA))
    assert [task["id"] for task in work["answered"]] == [task_id]
    assert _json(client.get("/api/work", headers=BOB))["in_progress"] == []

    client.post(f"/api/tasks/{task_id}/updates", json={"text": "Calling now."}, headers=ADA)
    assert _json(client.get("/api/work", headers=ADA))["answered"] == []

    done = _json(client.post(f"/api/tasks/{task_id}/complete", json={"result": "Booked Tue 9:00."}, headers=ADA))
    assert (done["status"], done["result"], done["agent_name"]) == ("done", "Booked Tue 9:00.", "Ada")
    detail = _json(client.get(f"/api/tasks/{task_id}"))
    assert [(event["actor"], event["kind"]) for event in detail["events"]] == [
        ("agent", "claimed"), ("agent", "question"), ("you", "reply"), ("agent", "update"), ("agent", "result"),
    ]


def test_an_agent_releases_a_task_and_another_takes_it(client: FlaskClient) -> None:
    task_id = _add(client)
    client.post(f"/api/tasks/{task_id}/claim", headers=ADA)

    released = _json(client.post(f"/api/tasks/{task_id}/release", json={"reason": "No calendar access."}, headers=ADA))

    assert (released["status"], released["agent_name"]) == ("open", None)
    assert released["events"][-1]["text"] == "No calendar access."
    assert _json(client.post(f"/api/tasks/{task_id}/claim", headers=BOB))["agent_name"] == "Bob"


def test_agents_leave_a_new_task_alone_until_the_owner_hands_it_over(client: FlaskClient) -> None:
    typed = _json(client.post("/api/tasks", json={"title": "Renew the car insurance"}))["id"]
    boxed = _json(client.post("/api/quick-add", json={"text": "Find a plumber"}))["task"]["id"]
    from_agent = _json(client.post("/api/tasks", json={"title": "A follow-up"}, headers=ADA))["id"]

    assert [_json(client.get(f"/api/tasks/{task_id}"))["for_agents"] for task_id in (typed, boxed, from_agent)] == [False] * 3
    assert _json(client.get("/api/work", headers=ADA))["available"] == []
    assert client.post(f"/api/tasks/{boxed}/claim", headers=ADA).status_code == 409

    client.patch(f"/api/tasks/{boxed}", json={"for_agents": True})
    assert [task["id"] for task in _json(client.get("/api/work", headers=ADA))["available"]] == [boxed]
    assert _json(client.post(f"/api/tasks/{boxed}/claim", headers=ADA))["agent_name"] == "Ada"


def test_agents_cannot_claim_what_the_owner_keeps_and_turning_agents_off_takes_it_back(client: FlaskClient) -> None:
    kept = _add(client, "Call mum", for_agents=False)
    refused = client.post(f"/api/tasks/{kept}/claim", headers=ADA)
    assert refused.status_code == 409
    assert "keeping this task for themself" in _json(refused)["detail"]

    held = _add(client)
    client.post(f"/api/tasks/{held}/claim", headers=ADA)
    taken = _json(client.patch(f"/api/tasks/{held}", json={"for_agents": False}))
    assert (taken["status"], taken["for_agents"], taken["agent_name"]) == ("open", False, None)
    assert taken["events"][-1]["text"] == "You took this back from Ada."
    assert _json(client.get("/api/work", headers=ADA))["available"] == []


def test_the_owner_marks_done_reopens_and_takes_back(client: FlaskClient) -> None:
    task_id = _add(client)
    client.post(f"/api/tasks/{task_id}/claim", headers=ADA)

    taken = _json(client.patch(f"/api/tasks/{task_id}", json={"status": "open"}))
    assert (taken["status"], taken["events"][-1]["kind"]) == ("open", "released")
    done = _json(client.patch(f"/api/tasks/{task_id}", json={"status": "done"}))
    assert (done["status"], done["events"][-1]["kind"]) == ("done", "done")
    reopened = _json(client.patch(f"/api/tasks/{task_id}", json={"status": "open"}))
    assert (reopened["status"], reopened["events"][-1]["kind"]) == ("open", "reopened")
    edited = _json(client.patch(f"/api/tasks/{task_id}", json={"title": " Call the dentist ", "notes": "Dr. Lee"}))
    assert (edited["title"], edited["notes"]) == ("Call the dentist", "Dr. Lee")


def test_a_task_waits_for_its_labels_and_the_owner_sets_them_but_an_agent_may_not(client: FlaskClient) -> None:
    task_id = _add(client)
    assert _json(client.get(f"/api/tasks/{task_id}"))["labels"] is None

    labelled = _json(client.patch(f"/api/tasks/{task_id}", json={"labels": [" health ", "Money"]}))
    assert labelled["labels"] == ["Health", "Money"]
    assert [task["labels"] for task in _json(client.get("/api/tasks"))["tasks"]] == [["Health", "Money"]]
    refused = client.patch(f"/api/tasks/{task_id}", json={"labels": []}, headers=ADA)
    assert refused.status_code == 403
    assert client.patch(f"/api/tasks/{task_id}", json={"labels": ["x"] * 11}).status_code == 400


def test_a_shortened_title_comes_with_what_was_typed_and_the_owner_retitling_it_keeps_that(
    client: FlaskClient, store: TodoStore
) -> None:
    typed = "Find a contact at Xanterra for the Mammoth Hot Springs Hotel, my partner loved the bison they sold there"
    task_id = _add(client, typed, for_agents=True)
    assert _json(client.get(f"/api/tasks/{task_id}"))["title_as_given"] is None

    Titler(store, lambda tasks: {task.id: "Find Xanterra contact for bison" for task in tasks}).title_once()

    as_agent = _json(client.get(f"/api/tasks/{task_id}", headers=ADA))
    assert (as_agent["title"], as_agent["title_as_given"]) == ("Find Xanterra contact for bison", typed)
    (listed,) = _json(client.get("/api/tasks"))["tasks"]
    assert (listed["title"], listed["title_as_given"]) == ("Find Xanterra contact for bison", typed)
    (available,) = _json(client.get("/api/work", headers=ADA))["available"]
    assert available["title_as_given"] == typed

    retitled = _json(client.patch(f"/api/tasks/{task_id}", json={"title": "Bison for my partner"}))
    assert (retitled["title"], retitled["title_as_given"]) == ("Bison for my partner", typed)


def test_deleting_a_task(client: FlaskClient) -> None:
    task_id = _add(client)

    assert _json(client.delete(f"/api/tasks/{task_id}")) == {"deleted": task_id}
    assert client.get(f"/api/tasks/{task_id}").status_code == 404
    assert client.delete(f"/api/tasks/{task_id}").status_code == 404


def test_an_agent_must_hold_a_task_to_work_it(client: FlaskClient) -> None:
    task_id = _add(client)

    response = client.post(f"/api/tasks/{task_id}/updates", json={"text": "progress"}, headers=ADA)
    assert response.status_code == 409
    assert _json(response)["detail"] == "Claim this task before working on it."

    client.post(f"/api/tasks/{task_id}/claim", headers=ADA)
    response = client.post(f"/api/tasks/{task_id}/complete", json={"result": "done"}, headers=BOB)
    assert response.status_code == 409
    assert _json(response)["detail"] == "Ada has this task, not you."


@pytest.mark.parametrize(
    "path, body",
    [
        ("/api/tasks", {"title": ""}),
        ("/api/tasks", {"title": "x" * 501}),
        ("/api/tasks", {"title": "ok", "priority": "high"}),
        ("/api/tasks/{id}/questions", {"text": ""}),
        ("/api/tasks/{id}/complete", {}),
        ("/api/tasks/{id}/release", {"reason": ""}),
    ],
)
def test_bodies_the_api_cannot_use_are_refused_with_the_reason(
    client: FlaskClient, path: str, body: dict[str, Any]
) -> None:
    task_id = _add(client)
    client.post(f"/api/tasks/{task_id}/claim", headers=ADA)

    response = client.post(path.format(id=task_id), json=body, headers=ADA)

    assert response.status_code == 400
    assert _json(response)["detail"]


def test_a_body_that_is_not_a_json_object_is_refused(client: FlaskClient) -> None:
    response = client.post("/api/tasks", data="[1, 2]", content_type="application/json")

    assert response.status_code == 400
    assert _json(response)["detail"] == "the request body must be a JSON object"


def test_unknown_tasks_are_404s(client: FlaskClient) -> None:
    for response in (
        client.get("/api/tasks/41"),
        client.post("/api/tasks/41/claim", headers=ADA),
        client.post("/api/tasks/41/replies", json={"text": "hi"}),
    ):
        assert response.status_code == 404
        assert _json(response)["detail"] == "There is no task 41."


def test_the_list_narrows_by_status_and_refuses_an_unknown_one(client: FlaskClient) -> None:
    first, second = _add(client, "one"), _add(client, "two")
    client.patch(f"/api/tasks/{second}", json={"status": "done"})

    assert [task["id"] for task in _json(client.get("/api/tasks"))["tasks"]] == [first, second]
    assert [task["id"] for task in _json(client.get("/api/tasks?status=active"))["tasks"]] == [first]
    assert [task["id"] for task in _json(client.get("/api/tasks?status=done"))["tasks"]] == [second]
    assert client.get("/api/tasks?status=later").status_code == 400


# -- waiting for changes -----------------------------------------------------


def test_the_list_answers_at_once_when_it_changed_since_the_callers_version(client: FlaskClient) -> None:
    version = _json(client.get("/api/tasks"))["version"]
    _add(client)

    started = time.monotonic()
    listed = _json(client.get(f"/api/tasks?after={version}&wait=20"))

    assert time.monotonic() - started < 2
    assert listed["version"] > version
    assert len(listed["tasks"]) == 1


def test_the_list_holds_its_answer_until_something_changes(client: FlaskClient, store: TodoStore) -> None:
    version = _json(client.get("/api/tasks"))["version"]
    threading.Timer(0.3, lambda: store.create_task("Arrived", "", True, "typed", "You")).start()

    started = time.monotonic()
    listed = _json(client.get(f"/api/tasks?after={version}&wait=20"))

    assert 0.2 < time.monotonic() - started < 5
    assert [task["title"] for task in listed["tasks"]] == ["Arrived"]


def test_the_list_gives_up_waiting_after_the_wait(client: FlaskClient) -> None:
    version = _json(client.get("/api/tasks"))["version"]

    started = time.monotonic()
    listed = _json(client.get(f"/api/tasks?after={version}&wait=0.4"))

    assert time.monotonic() - started >= 0.4
    assert listed["version"] == version


def test_a_wait_past_the_longest_allowed_is_cut_to_it() -> None:
    assert runner._wait_seconds("500") == runner.MAX_WAIT_SECONDS
    assert runner._wait_seconds("-3") == 0
    assert runner._wait_seconds("soon") == 0
    assert runner._wait_seconds(None) == 0


def test_an_agent_waiting_for_work_gets_the_task_the_moment_it_is_added(client: FlaskClient, store: TodoStore) -> None:
    threading.Timer(0.3, lambda: store.create_task("New one", "", True, "typed", "You")).start()

    started = time.monotonic()
    work = _json(client.get("/api/work?wait=20", headers=ADA))

    assert time.monotonic() - started < 5
    assert [task["title"] for task in work["available"]] == ["New one"]
    assert work["agent_name"] == "Ada"


# -- voice notes ---------------------------------------------------------------


@pytest.fixture
def split_calls(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Stands in for Claude: each voice note splits into one task per sentence, its ``said`` the sentence."""
    calls: list[str] = []

    def split(text: str, projects: list[str] | None = None) -> list[SplitTask]:
        calls.append(text)
        sentences = [sentence.strip() for sentence in text.split(".") if sentence.strip()]
        return [SplitTask(title=sentence, said=sentence, notes="") for sentence in sentences]

    monkeypatch.setattr(runner, "split_voice_note", split)
    return calls


def test_a_voice_note_is_kept_as_sent_and_split_into_tasks(client: FlaskClient, split_calls: list[str]) -> None:
    sent = {
        "text": "  Email Sarah the deck. Book the dentist.  ",
        "device": " MacBook Pro ",
        "heard_at": "2026-11-08T11:58:00+00:00",
        "duration_seconds": 6,
        "speech_model": "whisper-large-v3-turbo",
    }

    response = client.post("/api/voice-notes", json=sent, headers=agent_identity("agent-voice", "Voice helper"))

    assert response.status_code == 201
    added = _json(response)
    note = added["voice_note"]
    assert note["raw"] == sent
    assert (note["text"], note["device"], note["heard_at"]) == ("Email Sarah the deck. Book the dentist.", "MacBook Pro", sent["heard_at"])
    assert (note["split_status"], note["split_detail"], note["submitted_by"]) == ("split", "", "Voice helper")
    assert split_calls == ["Email Sarah the deck. Book the dentist."]
    assert [(task["title"], task["said"], task["source"], task["added_by"]) for task in added["tasks"]] == [
        ("Email Sarah the deck", "Email Sarah the deck", "voice", "Voice on MacBook Pro"),
        ("Book the dentist", "Book the dentist", "voice", "Voice on MacBook Pro"),
    ]
    assert note["task_ids"] == [task["id"] for task in added["tasks"]]
    detail = _json(client.get(f"/api/tasks/{added['tasks'][0]['id']}"))
    assert detail["voice_note"]["raw"] == sent
    assert _json(client.get(f"/api/voice-notes/{note['id']}")) == note


def test_a_voice_note_with_nothing_to_do_becomes_no_tasks(client: FlaskClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runner, "split_voice_note", lambda text, projects=None: [])

    added = _json(client.post("/api/voice-notes", json={"text": "Testing, one two three."}))

    assert (added["voice_note"]["split_status"], added["tasks"]) == ("empty", [])
    assert added["voice_note"]["submitted_by"] == "You"
    assert _json(client.get("/api/tasks"))["tasks"] == []


def test_a_voice_note_claude_cannot_split_is_kept_whole_as_one_task(client: FlaskClient, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(text: str, projects: list[str] | None = None) -> list[SplitTask]:
        raise VoiceSplitError("Claude could not be reached: no credentials")

    monkeypatch.setattr(runner, "split_voice_note", fail)

    added = _json(client.post("/api/voice-notes", json={"text": "Email   Sarah\nand book the dentist", "device": "Mac"}))

    note = added["voice_note"]
    assert (note["split_status"], note["split_detail"]) == ("failed", "Claude could not be reached: no credentials")
    assert [(task["title"], task["said"], task["source"]) for task in added["tasks"]] == [
        ("Email Sarah and book the dentist", None, "voice")
    ]
    assert note["task_ids"] == [added["tasks"][0]["id"]]


def test_a_voice_note_needs_its_text(client: FlaskClient, split_calls: list[str]) -> None:
    assert client.post("/api/voice-notes", json={"device": "Mac"}).status_code == 400
    assert client.post("/api/voice-notes", json={"text": "", "device": "Mac"}).status_code == 400
    assert client.post("/api/voice-notes", json={"text": "Hi.", "volume": 3}).status_code == 400
    assert split_calls == []
    assert _json(client.get("/api/voice-notes"))["voice_notes"] == []


def test_voice_notes_list_newest_first_with_a_limit(client: FlaskClient, split_calls: list[str]) -> None:
    ids = [_json(client.post("/api/voice-notes", json={"text": f"Note {n}."}))["voice_note"]["id"] for n in range(3)]

    listed = [note["id"] for note in _json(client.get("/api/voice-notes"))["voice_notes"]]
    assert listed == ids[::-1]
    assert [note["id"] for note in _json(client.get("/api/voice-notes?limit=1"))["voice_notes"]] == ids[-1:]
    assert len(_json(client.get("/api/voice-notes?limit=lots"))["voice_notes"]) == 3
    assert client.get("/api/voice-notes/vn_missing").status_code == 404


def test_a_voice_note_sent_again_answers_what_the_first_became(client: FlaskClient, split_calls: list[str]) -> None:
    sent = {"text": "Water the plants. Call the bank.", "client_ref": "rec-7", "language": "en",
            "recording": "/Users/kim/Library/Application Support/mlem/recordings/rec-7.wav"}
    mlem = agent_identity("va-mlem", "mlem on Kim's Mac")

    first = client.post("/api/voice-notes", json=sent, headers=mlem)
    again = client.post("/api/voice-notes", json=sent, headers=mlem)

    assert (first.status_code, again.status_code) == (201, 201)
    assert _json(again) == _json(first)
    assert _json(first)["voice_note"]["raw"] == sent
    assert split_calls == ["Water the plants. Call the bank."]
    assert len(_json(client.get("/api/tasks"))["tasks"]) == 2


def test_a_voice_note_sent_again_while_the_first_is_still_splitting_waits_for_it(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    splitting = threading.Event()
    release = threading.Event()

    def slow_split(text: str, projects: list[str] | None = None) -> list[SplitTask]:
        splitting.set()
        release.wait(5)
        return [SplitTask(title="Water the plants", said=None, notes="")]

    monkeypatch.setattr(runner, "split_voice_note", slow_split)
    sent = {"text": "Water the plants.", "client_ref": "rec-8"}
    answers: list[Any] = []
    first = threading.Thread(target=lambda: answers.append(_json(app.test_client().post("/api/voice-notes", json=sent))))
    first.start()
    assert splitting.wait(5)
    threading.Timer(0.3, release.set).start()

    again = _json(client.post("/api/voice-notes", json=sent))
    first.join(5)

    assert [task["title"] for task in again["tasks"]] == ["Water the plants"]
    assert again["voice_note"]["split_status"] == "split"
    assert again == answers[0]


def test_a_voice_note_reference_too_long_is_refused(client: FlaskClient, split_calls: list[str]) -> None:
    response = client.post("/api/voice-notes", json={"text": "Hi.", "client_ref": "r" * 201})

    assert response.status_code == 400
    assert split_calls == []


def test_a_voice_helper_reports_what_it_is_doing_and_the_page_lists_it(client: FlaskClient) -> None:
    mlem = agent_identity("va-mlem", "mlem on Kim's Mac")
    report = {"device": "Kim's MacBook Pro", "state": "ready", "detail": "", "hotkey": "Control-Option-Space",
              "speech_model": "whisper-large-v3-turbo", "helper_version": "1"}

    answered = _json(client.post("/api/voice-helpers/report", json=report, headers=mlem))
    client.post("/api/voice-helpers/report", json={"device": "Workspace", "state": "stopped"})

    assert (answered["agent_id"], answered["name"], answered["state"]) == ("va-mlem", "mlem on Kim's Mac", "ready")
    helpers = _json(client.get("/api/voice-helpers"))["helpers"]
    assert sorted((helper["agent_id"], helper["name"], helper["state"]) for helper in helpers) == [
        ("local:workspace", "You", "stopped"), ("va-mlem", "mlem on Kim's Mac", "ready"),
    ]


@pytest.mark.parametrize("report", [{"device": "Mac", "state": "dancing"}, {"device": "", "state": "ready"}, {"state": "ready"}])
def test_a_voice_helper_report_the_app_cannot_use_is_refused(client: FlaskClient, report: dict[str, Any]) -> None:
    assert client.post("/api/voice-helpers/report", json=report).status_code == 400
    assert _json(client.get("/api/voice-helpers")) == {"helpers": []}


# -- agent keys ----------------------------------------------------------------


def test_the_owner_sees_where_agents_connect_and_only_the_agents_holding_this_list(
    client: FlaskClient, agent_access: FakeAgentAccess
) -> None:
    agent_access.share("ws-123.imbue.dev", "a1b2")
    agent_access.answer("list", {"agents": [
        listed_grant("agent-copilot", "Copilot", ["todo"], last_seen_at="2026-11-08T11:45:00+00:00"),
        listed_grant("agent-wide", "Whole workspace", "workspace"),
        listed_grant("agent-other", "Photo agent", ["photobook"]),
        listed_grant("agent-both", "Both", ["photobook", "todo"]),
    ]})

    access = _json(client.get("/api/agent-access", headers=OWNER_IDENTITY))

    assert access == {
        "is_published": True,
        "public_origin": "https://a1b2.ws-123.imbue.dev",
        "mcp_url": "https://a1b2.ws-123.imbue.dev/mcp",
        "api_schema_url": "https://a1b2.ws-123.imbue.dev/api/schema",
        "agents": [
            {"agent_id": "agent-copilot", "name": "Copilot", "created_at": "2026-11-08T01:00:00+00:00",
             "expires_at": None, "last_seen_at": "2026-11-08T11:45:00+00:00"},
            {"agent_id": "agent-both", "name": "Both", "created_at": "2026-11-08T01:00:00+00:00",
             "expires_at": None, "last_seen_at": None},
        ],
    }
    assert agent_access.calls == [["list", "--json"]]


def test_an_unshared_workspace_has_no_address_for_agents(client: FlaskClient, agent_access: FakeAgentAccess) -> None:
    agent_access.answer("list", {"agents": []})

    access = _json(client.get("/api/agent-access"))

    assert access == {"is_published": False, "public_origin": None, "mcp_url": None, "api_schema_url": None, "agents": []}


def test_a_new_key_is_scoped_to_this_list_and_comes_with_how_to_connect(
    client: FlaskClient, agent_access: FakeAgentAccess
) -> None:
    agent_access.share("ws-123.imbue.dev", "a1b2")
    agent_access.answer("invite", {
        "code": "JOIN-1234", "expires_at": "2026-11-08T12:15:00+00:00", "scope": ["todo"],
        "instructions": "1. Install the helper.\n2. Join with JOIN-1234.\n3. Check it worked.\n",
    })

    response = client.post(
        "/api/agent-access/invites", json={"name_hint": "  Claude Code on my MacBook ", "expires_in_days": 30},
        headers=OWNER_IDENTITY,
    )

    assert response.status_code == 201
    invite = _json(response)
    assert (invite["code"], invite["expires_at"]) == ("JOIN-1234", "2026-11-08T12:15:00+00:00")
    assert invite["instructions"].startswith("1. Install the helper.\n2. Join with JOIN-1234.\n3. Check it worked.\n")
    assert "claude mcp add --transport http todo https://a1b2.ws-123.imbue.dev/mcp" in invite["instructions"]
    assert "~/.config/imbue-workspace/ws-123.imbue.dev/config.json" in invite["instructions"]
    assert agent_access.calls == [[
        "invite", "--granter", "user:u-owner", "--scope", "todo", "--name-hint", "Claude Code on my MacBook",
        "--expires-in-days", "30", "--json",
    ]]


def test_a_key_minted_before_the_workspace_is_shared_has_only_the_programs_instructions(
    client: FlaskClient, agent_access: FakeAgentAccess
) -> None:
    agent_access.answer("invite", {"code": "C", "expires_at": "2026-11-08T12:15:00+00:00", "instructions": "Join with C.\n"})

    invite = _json(client.post("/api/agent-access/invites", json={}))

    assert invite["instructions"] == "Join with C."
    assert agent_access.calls == [["invite", "--granter", "user:owner", "--scope", "todo", "--json"]]


@pytest.mark.parametrize("expires_in_days", [0, 3651])
def test_a_key_lifetime_out_of_range_is_refused_before_anything_is_minted(
    client: FlaskClient, agent_access: FakeAgentAccess, expires_in_days: int
) -> None:
    response = client.post("/api/agent-access/invites", json={"expires_in_days": expires_in_days})

    assert response.status_code == 400
    assert agent_access.calls == []


def test_revoking_a_key_to_this_list(client: FlaskClient, agent_access: FakeAgentAccess) -> None:
    agent_access.answer("list", {"agents": [listed_grant("agent-copilot", "Copilot", ["todo"])]})
    agent_access.answer("revoke", {"revoked": "agent-copilot", "name": "Copilot"})

    response = client.delete("/api/agent-access/agents/agent-copilot", headers=OWNER_IDENTITY)

    assert _json(response) == {"agent_id": "agent-copilot", "name": "Copilot"}
    assert agent_access.calls == [
        ["list", "--json"],
        ["revoke", "agent-copilot", "--revoker", "user:u-owner", "--owner", "--json"],
    ]


@pytest.mark.parametrize("agent_id", ["agent-wide", "agent-other", "agent-nobody"])
def test_a_key_that_does_not_open_this_list_is_not_revoked_from_here(
    client: FlaskClient, agent_access: FakeAgentAccess, agent_id: str
) -> None:
    agent_access.answer("list", {"agents": [
        listed_grant("agent-wide", "Whole workspace", "workspace"),
        listed_grant("agent-other", "Photo agent", ["photobook"]),
    ]})
    agent_access.answer("revoke", {"revoked": agent_id, "name": "?"})

    response = client.delete(f"/api/agent-access/agents/{agent_id}")

    assert response.status_code == 409
    assert _json(response)["detail"] == "No agent with that id holds a key to this list."
    assert [call[0] for call in agent_access.calls] == ["list"]


def test_a_refusal_from_agent_access_reaches_the_owner_in_its_words(client: FlaskClient, agent_access: FakeAgentAccess) -> None:
    agent_access.refuse("invite", "the workspace has no app named todo")
    agent_access.fail_without_json("list", "Traceback: something broke\n", code=1)

    invite = client.post("/api/agent-access/invites", json={})
    access = client.get("/api/agent-access")

    assert (invite.status_code, _json(invite)["detail"]) == (502, "the workspace has no app named todo")
    assert (access.status_code, _json(access)["detail"]) == (502, "Traceback: something broke")


def test_agent_access_that_cannot_be_run_is_a_502_not_a_crash(client: FlaskClient) -> None:
    response = client.get("/api/agent-access")

    assert response.status_code == 502
    assert _json(response)["detail"].startswith("The workspace's agent access could not be reached")


# -- following up ----------------------------------------------------------------------------------------------


def _voice_task(store: TodoStore) -> int:
    said = "Sell my tickets to all of our articles."
    note, _ = store.add_voice_note(text=said, device="Mac", heard_at=None, submitted_by="mlem", raw={"text": said})
    (task,) = store.record_split(note.id, "split", "", [SplitTask(title="Sell my tickets", said=said, notes="")], "Voice on Mac")
    return task.id


def test_the_owner_edits_a_reply_and_an_agent_may_not(client: FlaskClient) -> None:
    task_id = _add(client)
    reply_id = _json(client.post(f"/api/tasks/{task_id}/replies", json={"text": "Budget $50"}))["events"][-1]["id"]

    refused = client.patch(f"/api/tasks/{task_id}/events/{reply_id}", json={"text": "Budget $500"}, headers=ADA)
    edited = client.patch(f"/api/tasks/{task_id}/events/{reply_id}", json={"text": "Budget $80"})

    assert refused.status_code == 403
    assert edited.status_code == 200
    events = _json(edited)["events"]
    assert [(event["kind"], event["text"], event["previous_texts"]) for event in events] == [
        ("reply", "Budget $80", ["Budget $50"]), ("edited", "Budget $80", [])
    ]
    assert client.patch(f"/api/tasks/{task_id}/events/999", json={"text": "x"}).status_code == 404
    assert client.patch(f"/api/tasks/{task_id}/events/{events[-1]['id']}", json={"text": "x"}).status_code == 409


def test_correcting_what_you_said_redoes_the_task_with_claude(
    client: FlaskClient, store: TodoStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[tuple[str, str, str, str]] = []

    def rewrite(heard: str, said: str, title: str, notes: str) -> SplitTask:
        asked.append((heard, said, title, notes))
        return SplitTask(title="Sell my Olafur Arnalds tickets", said=None, notes="Thursday")

    monkeypatch.setattr(runner, "rewrite_from_correction", rewrite)
    task_id = _voice_task(store)

    refused = client.post(f"/api/tasks/{task_id}/said", json={"text": "Sell my tickets to Olafur Arnalds."}, headers=ADA)
    corrected = client.post(f"/api/tasks/{task_id}/said", json={"text": "Sell my tickets to Olafur Arnalds."})

    assert refused.status_code == 403
    assert corrected.status_code == 200
    task = _json(corrected)
    assert (task["title"], task["notes"], task["said_corrected"]) == (
        "Sell my Olafur Arnalds tickets", "Thursday", "Sell my tickets to Olafur Arnalds."
    )
    assert asked == [("Sell my tickets to all of our articles.", "Sell my tickets to Olafur Arnalds.", "Sell my tickets", "")]
    assert client.post(f"/api/tasks/{_add(client)}/said", json={"text": "x"}).status_code == 409
    assert len(asked) == 1


def test_a_correction_claude_cannot_redo_is_still_kept(
    client: FlaskClient, store: TodoStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    def rewrite(heard: str, said: str, title: str, notes: str) -> SplitTask:
        raise VoiceSplitError("Claude could not be reached: offline")

    monkeypatch.setattr(runner, "rewrite_from_correction", rewrite)
    task_id = _voice_task(store)

    task = _json(client.post(f"/api/tasks/{task_id}/said", json={"text": "Sell my Olafur Arnalds tickets."}))

    assert (task["title"], task["said_corrected"]) == ("Sell my tickets", "Sell my Olafur Arnalds tickets.")
    assert task["events"][-1]["text"].endswith("(The title and notes were left as they were: Claude could not redo them just now.)")


def test_an_agent_comments_and_tags_the_owner_until_they_look(client: FlaskClient) -> None:
    task_id = _add(client)

    commented = client.post(f"/api/tasks/{task_id}/comments", json={"text": "Found it for $85.", "tag_owner": True}, headers=ADA)

    assert commented.status_code == 200
    assert (_json(commented)["events"][-1]["actor_name"], _json(commented)["mentions_you"]) == ("Ada", True)
    assert [task["mentions_you"] for task in _json(client.get("/api/tasks"))["tasks"]] == [True]
    assert client.post(f"/api/tasks/{task_id}/seen", headers=ADA).status_code == 403
    assert _json(client.post(f"/api/tasks/{task_id}/seen"))["mentions_you"] is False

    client.post(f"/api/tasks/{task_id}/claim", headers=ADA)
    updated = _json(client.post(f"/api/tasks/{task_id}/updates", json={"text": "Booked?", "tag_owner": True}, headers=ADA))
    assert (updated["events"][-1]["kind"], updated["mentions_you"]) == ("update", True)


# -- sticky notes --------------------------------------------------------------


def test_the_owner_puts_notes_on_the_board_moves_one_onto_another_and_it_lands_clear(client: FlaskClient) -> None:
    first = _json(client.post("/api/notes", json={"text": "Gate code 4412"}))
    second = _json(client.post("/api/notes", json={"text": "Call Sam", "x": 600, "y": 40}))

    moved = client.patch(f"/api/notes/{second['id']}", json={"x": first["x"] + 20, "y": first["y"]})

    assert moved.status_code == 200
    assert (_json(moved)["x"], _json(moved)["y"]) == (first["x"] + NOTE_WIDTH + GAP, first["y"])
    board = _json(client.get("/api/notes"))
    assert (board["note_width"], board["note_height"], board["gap"]) == (NOTE_WIDTH, NOTE_HEIGHT, GAP)
    assert [(note["text"], note["source"], note["added_by"]) for note in board["notes"]] == [
        ("Gate code 4412", "typed", "You"),
        ("Call Sam", "typed", "You"),
    ]
    assert client.delete(f"/api/notes/{first['id']}").get_json() == {"deleted": first["id"]}
    assert client.delete(f"/api/notes/{first['id']}").status_code == 404


def test_the_owner_picks_a_notes_colour_when_adding_it_and_changes_it_later(client: FlaskClient) -> None:
    plain = _json(client.post("/api/notes", json={"text": "Gate code 4412"}))
    pink = _json(client.post("/api/notes", json={"text": "Call mum", "color": "pink"}))

    recoloured = client.patch(f"/api/notes/{plain['id']}", json={"color": "purple"})

    assert (plain["color"], pink["color"], _json(recoloured)["color"]) == ("yellow", "pink", "purple")
    assert [note["color"] for note in _json(client.get("/api/notes"))["notes"]] == ["purple", "pink"]
    assert client.patch(f"/api/notes/{plain['id']}", json={"color": "teal"}).status_code == 400


def test_a_note_typed_in_the_macs_menu_bar_says_so_and_one_an_agent_adds_is_the_agents(client: FlaskClient) -> None:
    from_mac = _json(client.post("/api/notes", json={"text": "Gate code", "device": " Test  Mac "}, headers=agent_identity("va-mlem", "mlem on Test Mac")))
    from_agent = _json(client.post("/api/notes", json={"text": "Found the receipt"}, headers=ADA))

    assert (from_mac["source"], from_mac["added_by"]) == ("typed", "Menu bar on Test Mac")
    assert (from_agent["source"], from_agent["added_by"]) == ("agent", "Ada")


@pytest.mark.parametrize(
    "method, path, body",
    [
        ("GET", "/api/notes", None),
        ("PATCH", "/api/notes/{id}", {"x": 900, "y": 900}),
        ("DELETE", "/api/notes/{id}", None),
        ("POST", "/api/notes/{id}/shorten", None),
    ],
)
def test_agents_may_add_notes_but_not_read_change_or_shorten_the_board(
    client: FlaskClient, store: TodoStore, method: str, path: str, body: dict[str, Any] | None
) -> None:
    note = store.add_note("Gate code 4412", "typed", "You")

    response = client.open(path.format(id=note.id), method=method, json=body, headers=ADA)

    assert response.status_code == 403
    assert store.list_notes() == [note]


@pytest.mark.parametrize(
    "body", [{"text": "Gate", "x": 10}, {"text": ""}, {"text": "Gate", "colour": "pink"}, {"text": "Gate", "color": "teal"}]
)
def test_a_note_the_board_cannot_use_is_refused(client: FlaskClient, body: dict[str, Any]) -> None:
    assert client.post("/api/notes", json=body).status_code == 400
    note_id = _json(client.post("/api/notes", json={"text": "Gate code"}))["id"]
    assert client.patch(f"/api/notes/{note_id}", json={"y": 10}).status_code == 400


def test_shortening_a_note_keeps_what_it_said_and_putting_that_back(client: FlaskClient, monkeypatch: pytest.MonkeyPatch) -> None:
    long_text = "Idea: a weekly review every Sunday evening with the calendar open " * 4
    note_id = _json(client.post("/api/notes", json={"text": long_text}))["id"]
    monkeypatch.setattr(runner, "shorten_note", lambda text: "Sunday review, calendar open")

    shortened = _json(client.post(f"/api/notes/{note_id}/shorten"))
    restored = _json(client.patch(f"/api/notes/{note_id}", json={"restore_original": True}))

    assert (shortened["text"], shortened["original_text"]) == ("Sunday review, calendar open", long_text.strip())
    assert (restored["text"], restored["original_text"]) == (long_text.strip(), None)


def test_a_note_claude_cannot_shorten_is_left_as_it_is_with_the_reason(client: FlaskClient, monkeypatch: pytest.MonkeyPatch) -> None:
    note_id = _json(client.post("/api/notes", json={"text": "A long note"}))["id"]

    def fail(text: str) -> str:
        raise ShortenError("Claude could not be reached: busy")

    monkeypatch.setattr(runner, "shorten_note", fail)

    response = client.post(f"/api/notes/{note_id}/shorten")

    assert response.status_code == 502
    assert "busy" in _json(response)["detail"]
    assert _json(client.get("/api/notes"))["notes"][0]["text"] == "A long note"


def test_the_board_is_mlems_own_until_a_tldraw_licence_key_is_saved(
    client: FlaskClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    build = tmp_path / "board"
    build.mkdir()
    (build / "board.js").write_text("// tldraw's board")
    monkeypatch.setattr(runner, "DATA_DIR", tmp_path)
    monkeypatch.setattr(runner, "TLDRAW_BUILD_DIR", build)

    before = _json(client.get("/api/board/setup"))
    (tmp_path / "tldraw_license_key").write_text("a made-up licence\n")
    after = _json(client.get("/api/board/setup"))

    assert before == {"kind": "notes", "script": None, "stylesheet": None, "license_key": ""}
    assert after == {
        "kind": "tldraw",
        "script": "/static/board/board.js",
        "stylesheet": "/static/board/board.css",
        "license_key": "a made-up licence",
    }
    assert client.get("/static/board/board.js").get_data(as_text=True) == "// tldraw's board"
    assert client.get("/static/board/..%2F..%2Frunner.py").status_code == 404


def test_the_development_build_is_served_only_when_the_app_is_started_with_it_and_a_saved_key_wins(
    client: FlaskClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for folder, script in (("board", "// production build"), ("board-dev", "// development build")):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "board.js").write_text(script)
    monkeypatch.setattr(runner, "DATA_DIR", tmp_path)
    monkeypatch.setattr(runner, "TLDRAW_BUILD_DIR", tmp_path / "board")
    monkeypatch.setattr(runner, "TLDRAW_DEV_BUILD_DIR", tmp_path / "board-dev")

    plain_setup = _json(client.get("/api/board/setup"))
    plain_file = client.get("/static/board-dev/board.js")
    monkeypatch.setattr(runner, "IS_TLDRAW_DEV", True)
    development_setup = _json(client.get("/api/board/setup"))
    development_file = client.get("/static/board-dev/board.js")
    (tmp_path / "tldraw_license_key").write_text("a made-up licence")
    keyed_setup = _json(client.get("/api/board/setup"))

    assert (plain_setup["kind"], plain_file.status_code) == ("notes", 404)
    assert development_setup == {
        "kind": "tldraw",
        "script": "/static/board-dev/board.js",
        "stylesheet": "/static/board-dev/board.css",
        "license_key": "",
    }
    assert development_file.get_data(as_text=True) == "// development build"
    assert (keyed_setup["script"], keyed_setup["license_key"]) == ("/static/board/board.js", "a made-up licence")


def test_the_embedded_whiteboard_is_one_projects_board_alone_on_the_build_the_app_draws(
    client: FlaskClient, store: TodoStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for folder in ("board", "board-dev"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "board.js").write_text("// tldraw's board")
    monkeypatch.setattr(runner, "DATA_DIR", tmp_path)
    monkeypatch.setattr(runner, "TLDRAW_BUILD_DIR", tmp_path / "board")
    monkeypatch.setattr(runner, "TLDRAW_DEV_BUILD_DIR", tmp_path / "board-dev")
    recipes = store.create_project("Recipes <app>")

    plain = client.get(f"/embed/whiteboard?project={recipes.id}")
    monkeypatch.setattr(runner, "IS_TLDRAW_DEV", True)
    development = client.get(f"/embed/whiteboard?project={recipes.id}")
    default = client.get("/embed/whiteboard")
    (tmp_path / "tldraw_license_key").write_text('key-"1"')
    keyed = client.get(f"/embed/whiteboard?project={recipes.id}")
    script = client.get("/embed/whiteboard.js")

    # With no tldraw build the page says so and starts nothing.
    assert plain.status_code == 200
    assert "<script" not in plain.get_data(as_text=True).replace('<script src="/_static/workspace_theme.js">', "")
    page = development.get_data(as_text=True)
    assert f'data-project-id="{recipes.id}"' in page and 'data-license-key=""' in page
    assert "<title>Recipes &lt;app&gt; · mlem whiteboard</title>" in page
    assert page.index('src="/static/board-dev/board.js"') < page.index('src="/embed/whiteboard.js"')
    assert '<link rel="stylesheet" href="/static/board-dev/board.css">' in page
    assert '<script src="/_static/workspace_theme.js"></script>' in page
    # Not the shell's page script: the page framing it is another app's.
    assert runner.SHELL_PAGE_SCRIPT not in page
    assert development.headers["Content-Security-Policy"] == runner.CONTENT_SECURITY_POLICY
    assert f'data-project-id="{store.default_project_id}"' in default.get_data(as_text=True)
    keyed_page = keyed.get_data(as_text=True)
    assert 'src="/static/board/board.js"' in keyed_page and 'data-license-key="key-&quot;1&quot;"' in keyed_page
    assert script.status_code == 200 and "window.mlemTldrawBoard.embed(" in script.get_data(as_text=True)


def test_the_embedded_whiteboard_is_refused_to_agents_and_unknown_projects(client: FlaskClient) -> None:
    assert client.get("/embed/whiteboard", headers={"X-Agent-Name": "Script"}).status_code == 403
    assert client.get("/embed/whiteboard?project=999").status_code == 404


def test_the_tldraw_board_keeps_its_drawing_and_lets_go_of_what_it_removes(client: FlaskClient) -> None:
    arrow = {"id": "shape:arrow", "typeName": "shape", "type": "arrow", "x": 4}
    tie = {"id": "binding:end", "typeName": "binding", "type": "arrow", "fromId": "shape:arrow", "toId": "shape:note-1"}

    saved = _json(client.post("/api/board/drawing", json={"put": [arrow, tie], "tldraw_schema": {"schemaVersion": 2}}))
    removed = _json(client.post("/api/board/drawing", json={"remove": ["binding:end"]}))
    read = _json(client.get("/api/board/drawing"))

    assert (saved["ids"], saved["tldraw_schema"]) == (["binding:end", "shape:arrow"], {"schemaVersion": 2})
    assert removed["ids"] == ["shape:arrow"]
    owners = {"key": "owner", "name": "the owner", "kind": "owner"}
    assert (read["records"], read["ids"]) == ([arrow | {"meta": {"drawnBy": owners, "changedBy": owners}}], ["shape:arrow"])


def test_each_shape_keeps_who_drew_it_and_who_last_changed_it_from_who_saved_it(
    client: FlaskClient, store: TodoStore
) -> None:
    box = {"id": "shape:box", "typeName": "shape", "type": "geo", "x": 0, "meta": {}}
    forged = {"drawnBy": {"key": "agent:x", "name": "Someone else", "kind": "agent"}}

    def kept(shape_id: str) -> dict[str, Any]:
        return next(record for record in store.board_drawing().records if record["id"] == shape_id)

    def names(shape_id: str) -> tuple[str, str]:
        summary = next(shape for shape in whiteboard.summarize(store.board_drawing().records) if shape["id"] == shape_id)
        return summary["drawn_by"], summary["changed_by"]

    client.post("/api/board/drawing", json={"put": [box]}, headers=OWNER_IDENTITY)
    assert kept("shape:box")["meta"] == {
        "drawnBy": {"key": "owner", "name": "the owner", "kind": "owner"},
        "changedBy": {"key": "owner", "name": "the owner", "kind": "owner"},
    }
    # A visitor moves it, sending names of their own: it stays the owner's drawing, last changed by the visitor.
    client.post("/api/board/drawing", json={"put": [box | {"x": 50, "meta": forged}]}, headers=VISITOR_IDENTITY)
    assert names("shape:box") == ("the owner", "friend@example.com")
    assert kept("shape:box")["meta"]["changedBy"] == {"key": "user:u-visitor", "name": "friend@example.com", "kind": "person"}
    # The owner's page saving it again unchanged changes nobody's name on it.
    client.post("/api/board/drawing", json={"put": [box | {"x": 50}]})
    assert names("shape:box") == ("the owner", "friend@example.com")
    # A copy the visitor pastes is theirs, whatever names it carried.
    client.post("/api/board/drawing", json={"put": [kept("shape:box") | {"id": "shape:copy"}]}, headers=VISITOR_IDENTITY)
    assert names("shape:copy") == ("friend@example.com", "friend@example.com")
    # A shape from before mlem kept names reads as the owner's, or as the agent's that drew it.
    store._db.execute(
        "UPDATE board_records SET record = ? WHERE id = 'shape:box'",
        (json.dumps(box | {"meta": {"addedBy": "Ada"}}),),
    )
    assert names("shape:box") == ("Ada", "Ada")


@pytest.mark.parametrize(
    "record",
    [
        {"id": "shape:note-1", "typeName": "shape", "type": "mlem-note"},
        {"id": "page:page", "typeName": "page"},
        {"id": "shape:arrow", "typeName": "binding"},
        {"typeName": "shape", "type": "geo"},
        {"id": "asset:picture", "typeName": "asset", "src": "x" * 5_000_001},
    ],
)
def test_the_tldraw_board_cannot_keep_notes_or_records_that_are_not_its_drawing(
    client: FlaskClient, record: dict[str, Any]
) -> None:
    response = client.post("/api/board/drawing", json={"put": [record]})

    assert response.status_code == 400
    assert _json(client.get("/api/board/drawing"))["ids"] == []


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [("GET", "/api/board/setup", None), ("GET", "/api/board/drawing", None), ("POST", "/api/board/drawing", {"remove": []})],
)
def test_agents_may_not_read_or_change_the_board_or_its_drawing(
    client: FlaskClient, method: str, path: str, body: dict[str, Any] | None
) -> None:
    assert client.open(path, method=method, json=body, headers=ADA).status_code == 403


def test_a_voice_note_asking_for_a_sticky_note_answers_the_note_on_the_board(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def split(text: str, projects: list[str] | None = None) -> list[SplitTask]:
        return [
            SplitTask(title="Call the plumber", said="call the plumber", notes=""),
            SplitTask(title="The gate code is 4412", said="Sticky note: the gate code is 4412", notes="", is_sticky_note=True),
        ]

    monkeypatch.setattr(runner, "split_voice_note", split)

    added = _json(client.post("/api/voice-notes", json={"text": "Sticky note: the gate code is 4412. And call the plumber.", "device": "Mac"}))

    assert added["voice_note"]["split_status"] == "split"
    assert [task["title"] for task in added["tasks"]] == ["Call the plumber"]
    assert [(note["text"], note["source"], note["added_by"]) for note in added["sticky_notes"]] == [
        ("The gate code is 4412", "voice", "Voice on Mac")
    ]
    assert added["voice_note"]["sticky_note_ids"] == [added["sticky_notes"][0]["id"]]


def test_a_voice_note_from_the_mac_apps_mic_goes_in_the_project_picked_unless_it_names_another(
    client: FlaskClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def split(text: str, projects: list[str] | None = None) -> list[SplitTask]:
        return [
            SplitTask(title="Buy a JR pass", said="buy a JR pass", notes=""),
            SplitTask(title="Call mum", said="call mum for the home project", notes="", project="home"),
            SplitTask(title="Onsen", said="sticky note: onsen", notes="", is_sticky_note=True),
        ]

    monkeypatch.setattr(runner, "split_voice_note", split)
    japan = _json(client.post("/api/projects", json={"name": "Japan"}))

    added = _json(client.post("/api/voice-notes", json={"text": "...", "device": "Mac", "project_id": japan["id"]}))

    assert [(task["title"], task["project_id"]) for task in added["tasks"]] == [("Buy a JR pass", japan["id"]), ("Call mum", 1)]
    assert [note["project_id"] for note in added["sticky_notes"]] == [japan["id"]]
    # A project that is gone by the time the note arrives: the default, as before.
    gone = _json(client.post("/api/voice-notes", json={"text": "Again", "device": "Mac", "project_id": 999}))
    assert [task["project_id"] for task in gone["tasks"]] == [1, 1]


# -- a task's own board, pinning, the add box's asks, and settings --------------------------------------------------


def test_a_task_has_a_board_of_its_own_for_its_notes_and_drawing(client: FlaskClient) -> None:
    task_id = _add(client, "Plan the garden", board="both")
    client.post("/api/notes", json={"text": "Shared"})

    added = _json(client.post("/api/notes", json={"text": "Tomatoes", "task_id": task_id}))
    client.post(f"/api/board/drawing?task={task_id}", json={"put": [{"id": "shape:bed", "typeName": "shape", "type": "geo"}]})

    assert added["task_id"] == task_id
    assert [note["text"] for note in _json(client.get(f"/api/notes?task={task_id}"))["notes"]] == ["Tomatoes"]
    assert [note["text"] for note in _json(client.get("/api/notes"))["notes"]] == ["Shared"]
    assert _json(client.get(f"/api/board/drawing?task={task_id}"))["ids"] == ["shape:bed"]
    assert _json(client.get("/api/board/drawing"))["ids"] == []
    assert client.get("/api/notes?task=999").status_code == 404
    edited = _json(client.patch(f"/api/tasks/{task_id}", json={"board": "none", "pinned": True}))
    assert (edited["board"], edited["pinned_at"] is not None) == ("none", True)


@pytest.mark.parametrize(
    ("text", "title", "for_agents", "board"),
    [
        ("Plan the garden, add a whiteboard and stickies", "Plan the garden", False, "both"),
        ("Have an agent compare flights to Lisbon", "Compare flights to Lisbon", True, "none"),
        ("Call mum", "Call mum", False, "none"),
    ],
)
def test_the_add_box_hears_an_ask_for_an_agent_or_a_board(
    client: FlaskClient, text: str, title: str, for_agents: bool, board: str
) -> None:
    added = _json(client.post("/api/quick-add", json={"text": text}))["task"]

    assert (added["title"], added["for_agents"], added["board"]) == (title, for_agents, board)


def test_a_list_named_in_the_add_box_can_ask_for_a_board(client: FlaskClient) -> None:
    made = _json(client.post("/api/quick-add", json={"text": "Packing for Yellowstone, add stickies", "kind": "list"}))

    assert (made["task"]["title"], made["task"]["kind"], made["task"]["board"]) == ("Packing for Yellowstone", "list", "stickies")


def test_the_owner_keeps_the_shared_whiteboard_to_what_is_drawn_and_agents_cannot_change_it(client: FlaskClient) -> None:
    every_on = {"notes_on_whiteboard": True, "agents_on_whiteboard": True, "agents_on_stickies": True}
    assert _json(client.get("/api/settings")) == every_on

    assert _json(client.patch("/api/settings", json={"notes_on_whiteboard": False})) == every_on | {"notes_on_whiteboard": False}
    assert client.patch("/api/settings", json={"notes_on_whiteboard": True}, headers=ADA).status_code == 403
    assert _json(client.get("/api/settings"))["notes_on_whiteboard"] is False


def test_removing_a_tasks_stickies_or_board_is_for_good(client: FlaskClient) -> None:
    task_id = _add(client, "Plan the garden", board="both")
    client.post("/api/notes", json={"text": "Tomatoes", "task_id": task_id})
    client.post(f"/api/board/drawing?task={task_id}", json={"put": [{"id": "shape:bed", "typeName": "shape", "type": "geo"}]})

    assert client.delete(f"/api/tasks/{task_id}/board/stickies", headers=ADA).status_code == 403
    left = _json(client.delete(f"/api/tasks/{task_id}/board/stickies"))
    assert (left["board"], _json(client.get(f"/api/notes?task={task_id}"))["notes"]) == ("whiteboard", [])
    assert _json(client.get(f"/api/board/drawing?task={task_id}"))["ids"] == ["shape:bed"]
    assert client.delete(f"/api/tasks/{task_id}/board/stickies").status_code == 409
    assert client.delete(f"/api/tasks/{task_id}/board/everything").status_code == 404
    assert _json(client.delete(f"/api/tasks/{task_id}/board/whiteboard"))["board"] == "none"
    assert _json(client.get(f"/api/board/drawing?task={task_id}"))["ids"] == []


def test_agents_add_notes_only_where_the_owner_lets_them_but_the_owners_mac_always_may(
    client: FlaskClient, store: TodoStore
) -> None:
    task_id = _add(client, "Plan the garden", board="stickies")
    client.patch("/api/settings", json={"agents_on_stickies": False})
    client.patch(f"/api/tasks/{task_id}", json={"agents_on_stickies": False})
    store.record_voice_helper("agent-ada", "mlem on Ada's Mac", VoiceHelperReport(
        device="Mac", state="ready", detail="", hotkey="", speech_model="", helper_version="6",
    ))

    refused = client.post("/api/notes", json={"text": "From an agent"}, headers=BOB)
    on_task = client.post("/api/notes", json={"text": "From an agent", "task_id": task_id}, headers=BOB)
    from_the_mac = client.post("/api/notes", json={"text": "Typed in the menu bar", "device": "Mac"}, headers=ADA)

    assert (refused.status_code, on_task.status_code, from_the_mac.status_code) == (403, 403, 201)
    assert "has not let agents" in _json(refused)["detail"]
    client.patch(f"/api/tasks/{task_id}", json={"agents_on_stickies": True})
    assert client.post("/api/notes", json={"text": "Now it may", "task_id": task_id}, headers=BOB).status_code == 201


# -- projects --------------------------------------------------------------------


def test_projects_are_made_dressed_renamed_and_deleted_over_the_api_but_never_the_default(client: FlaskClient) -> None:
    (home,) = _json(client.get("/api/projects"))["projects"]
    assert (home["name"], home["is_default"], home["tasks_total"]) == ("home", True, 0)

    made = client.post("/api/projects", json={"name": "Japan", "color": "red", "icon": "plane", "labels": ["travel"]})
    assert made.status_code == 201, made.get_data(as_text=True)
    japan = _json(made)
    assert (japan["name"], japan["color"], japan["icon"], japan["labels"], japan["is_default"]) == ("Japan", "red", "plane", ["travel"], False)
    assert client.post("/api/projects", json={"name": "Nope"}, headers=ADA).status_code == 403
    assert client.post("/api/projects", json={"name": "Odd", "icon": "dragon"}).status_code == 409
    assert client.post("/api/projects", json={"name": "Odd", "color": "beige"}).status_code == 400

    # What is added with the project's id lands in it, and only there.
    task = _json(client.post("/api/tasks", json={"title": "Buy a JR pass", "project_id": japan["id"]}))
    quick = _json(client.post("/api/quick-add", json={"text": "add socks to the packing list", "project_id": japan["id"]}))
    note = _json(client.post("/api/notes", json={"text": "Onsen", "project_id": japan["id"]}))
    assert (task["project_id"], task["project_name"], quick["added_to"]["project_id"], note["project_id"]) == (japan["id"], "Japan", japan["id"], japan["id"])
    assert [entry["title"] for entry in _json(client.get(f"/api/tasks?project={japan['id']}"))["tasks"]] == ["Buy a JR pass", "Packing list", "Socks"]
    assert _json(client.get("/api/tasks?project=1"))["tasks"] == []
    assert len(_json(client.get("/api/tasks"))["tasks"]) == 3
    assert [entry["text"] for entry in _json(client.get(f"/api/notes?project={japan['id']}"))["notes"]] == ["Onsen"]
    assert _json(client.get("/api/notes"))["notes"] == []
    # A list named in the add box is looked for in that project: the same name elsewhere makes another list.
    other = _json(client.post("/api/quick-add", json={"text": "add milk to the packing list"}))
    assert (other["made_list"], other["added_to"]["project_id"]) == (True, home["id"])
    client.post(f"/api/board/drawing?project={japan['id']}", json={"put": [{"id": "shape:a", "typeName": "shape", "type": "geo"}]})
    assert (_json(client.get("/api/board/drawing"))["ids"], _json(client.get(f"/api/board/drawing?project={japan['id']}"))["ids"]) == ([], ["shape:a"])

    changed = _json(client.patch(f"/api/projects/{japan['id']}", json={"name": "Japan 2026", "labels": ["travel", "japan"], "agents_on_tasks": False}))
    assert (changed["name"], changed["labels"], changed["agents_on_tasks"], changed["tasks_open"], changed["notes_total"], changed["drawn_total"]) == ("Japan 2026", ["travel", "japan"], False, 2, 1, 1)
    assert _json(client.get(f"/api/projects/{japan['id']}"))["name"] == "Japan 2026"
    assert client.get("/api/projects/999").status_code == 404
    assert client.patch(f"/api/projects/{japan['id']}", json={"name": "Nope"}, headers=ADA).status_code == 403
    # A project's board settings answer at /api/settings too, by project.
    assert _json(client.patch(f"/api/settings?project={japan['id']}", json={"notes_on_whiteboard": False}))["notes_on_whiteboard"] is False
    assert (_json(client.get("/api/settings"))["notes_on_whiteboard"], _json(client.get(f"/api/projects/{japan['id']}"))["notes_on_whiteboard"]) == (True, False)

    refused = client.delete(f"/api/projects/{home['id']}")
    assert (refused.status_code, "default project cannot be deleted" in _json(refused)["detail"]) == (409, True)
    purged = _json(client.post(f"/api/projects/{japan['id']}/purge"))
    assert (purged["name"], purged["tasks_total"], purged["notes_total"], purged["drawn_total"]) == ("Japan 2026", 0, 0, 0)
    assert client.delete(f"/api/projects/{japan['id']}", headers=ADA).status_code == 403
    assert _json(client.delete(f"/api/projects/{japan['id']}")) == {"deleted": japan["id"]}
    assert [project["name"] for project in _json(client.get("/api/projects"))["projects"]] == ["home"]
    # The page may still be waiting on the deleted project's list: it answers empty rather than failing.
    assert _json(client.get(f"/api/tasks?project={japan['id']}"))["tasks"] == []
    assert client.get(f"/api/notes?project={japan['id']}").status_code == 404


def test_search_answers_what_matches_with_what_each_thing_is(client: FlaskClient) -> None:
    japan = _json(client.post("/api/projects", json={"name": "Japan", "labels": ["travel"]}))
    task = _json(client.post("/api/tasks", json={"title": "Book the ryokan", "project_id": japan["id"]}))
    client.post("/api/notes", json={"text": "Ryokan near Kyoto"})

    found = _json(client.get("/api/search?q=ryokan"))
    assert found["query"] == "ryokan"
    assert [(hit["kind"], hit["title"], hit["project_name"]) for hit in found["hits"]] == [("task", "Book the ryokan", "Japan"), ("note", "Ryokan near Kyoto", "home")]
    assert (found["hits"][0]["id"], found["hits"][0]["status"]) == (task["id"], "open")
    assert [hit["kind"] for hit in _json(client.get("/api/search?q=trav"))["hits"]] == ["project"]
    assert _json(client.get("/api/search?q="))["hits"] == []
    assert client.get("/api/search?q=ryokan", headers=ADA).status_code == 403


def test_agents_see_only_the_projects_the_owner_lets_them_into(client: FlaskClient, store: TodoStore) -> None:
    japan = _json(client.post("/api/projects", json={"name": "Japan"}))
    secret = _add(client, "Book the ryokan", project_id=japan["id"])
    plain = _add(client, "Book the dentist")
    client.patch(f"/api/projects/{japan['id']}", json={"agents_may_connect": False})

    assert [project["name"] for project in _json(client.get("/api/projects", headers=ADA))["projects"]] == ["home"]
    assert client.get(f"/api/projects/{japan['id']}", headers=ADA).status_code == 403
    assert [task["id"] for task in _json(client.get("/api/tasks", headers=ADA))["tasks"]] == [plain]
    assert [task["id"] for task in _json(client.get("/api/tasks"))["tasks"]] == [secret, plain]
    assert [task["id"] for task in _json(client.get("/api/work", headers=ADA))["available"]] == [plain]
    hidden = client.get(f"/api/tasks/{secret}", headers=ADA)
    assert (hidden.status_code, _json(hidden)["detail"]) == (403, "The owner has not let agents into the project “Japan”.")
    assert client.get(f"/api/tasks/{secret}").status_code == 200
    assert client.post(f"/api/tasks/{secret}/claim", headers=ADA).status_code == 409
    assert client.post("/api/notes", json={"text": "Hi", "project_id": japan["id"]}, headers=ADA).status_code == 403
    assert client.post(f"/api/tasks/{plain}/claim", headers=ADA).status_code == 200


# -- dates -------------------------------------------------------------------------
# The test store keeps the owner's zone as UTC; the clock starts at noon on Sunday Nov 8, 2026.


def test_the_add_box_takes_the_day_and_time_off_the_title_and_keeps_what_was_typed(client: FlaskClient) -> None:
    typed = "Remind me to call mom tomorrow at 5"
    added = _json(client.post("/api/quick-add", json={"text": typed}))["task"]
    assert (added["title"], added["title_as_given"], added["due_date"], added["due_time"], added["due_kind"]) == (
        "Call mom", typed, "2026-11-09", "17:00", "on"
    )
    assert (added["due_at"], added["remind_at"], added["remind_minutes_before"]) == (
        "2026-11-09T17:00:00+00:00", "2026-11-09T17:00:00+00:00", 0
    )
    kept = _json(client.post("/api/quick-add", json={"text": "Call bob at 5", "keep_words": True}))["task"]
    assert (kept["title"], kept["title_as_given"], kept["due_date"]) == ("Call bob at 5", None, None)
    listing = _json(client.post("/api/quick-add", json={"text": "Packing list by Friday", "kind": "list"}))["task"]
    assert (listing["title"], listing["kind"], listing["due_date"], listing["due_kind"]) == ("Packing list", "list", "2026-11-13", "by")
    assert _json(client.get("/api/tasks"))["time_zone"] == "UTC"


def test_the_add_box_shows_what_it_would_read_before_anything_is_added(client: FlaskClient) -> None:
    read = _json(client.get("/api/when", query_string={"text": "have an agent pay rent by Friday"}))
    assert read == {
        "title": "Pay rent", "due_date": "2026-11-13", "due_time": None, "due_kind": "by", "words": "by Friday",
        "asked_reminder": False, "described": "by Fri, Nov 13",
    }
    nothing = _json(client.get("/api/when", query_string={"text": "Buy 2 apples"}))
    assert (nothing["title"], nothing["due_date"], nothing["described"]) == ("Buy 2 apples", None, "")
    assert _json(client.get("/api/tasks"))["tasks"] == []


def test_a_new_task_is_given_its_time_in_words_or_outright_and_unreadable_words_are_refused(client: FlaskClient) -> None:
    soon = _json(client.post("/api/tasks", json={"title": "Check the oven", "when": "in 2 hours"}))
    assert (soon["due_date"], soon["due_time"], soon["remind_minutes_before"]) == ("2026-11-08", "14:00", 0)
    outright = _json(client.post("/api/tasks", json={
        "title": "Dentist", "due_date": "2026-11-20", "due_time": "15:00", "remind_minutes_before": 60,
    }))
    assert (outright["due_date"], outright["remind_at"]) == ("2026-11-20", "2026-11-20T14:00:00+00:00")
    whole_day = _json(client.post("/api/tasks", json={"title": "Pay rent", "due_date": "2026-12-01", "due_kind": "by"}))
    assert (whole_day["due_kind"], whole_day["remind_at"]) == ("by", None)

    refused = client.post("/api/tasks", json={"title": "Paint the fence", "when": "someday"})
    assert refused.status_code == 400
    assert "could not read a day or time in “someday”" in _json(refused)["detail"]
    assert client.post("/api/tasks", json={"title": "Paint the fence", "due_date": "2026-02-30"}).status_code == 400

    task_id = _add(client, "Water the plants")
    edited = _json(client.patch(f"/api/tasks/{task_id}", json={"due_date": "2026-11-10", "due_time": "08:30"}))
    assert (edited["due_date"], edited["due_time"], edited["remind_minutes_before"]) == ("2026-11-10", "08:30", 0)
    assert _json(client.patch(f"/api/tasks/{task_id}", json={"due_date": ""}))["due_date"] is None


# -- links ---------------------------------------------------------------------------


LINK_ORIGIN = "https://todo-q7.ws-9.imbue.dev"


@pytest.fixture
def linked_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TodoStore:
    """The app's store once the workspace is shared: everything in it carries its link."""
    store = TodoStore(tmp_path / "linked" / "todo.sqlite3", link_origin=lambda: LINK_ORIGIN)
    monkeypatch.setattr(runner, "_store", lambda: store)
    return store


@pytest.mark.usefixtures("linked_store")
def test_whatever_is_added_answers_with_its_link(client: FlaskClient) -> None:
    task = _json(client.post("/api/tasks", json={"title": "Book the dentist"}))
    listing = _json(client.post("/api/tasks", json={"title": "Groceries", "kind": "list", "items": ["Eggs"]}))
    quick = _json(client.post("/api/quick-add", json={"text": "Call mum", "kind": "task"}))
    note = _json(client.post("/api/notes", json={"text": "Gate code 4412"}))
    project = _json(client.post("/api/projects", json={"name": "Japan"}))

    assert task["link"] == f"{LINK_ORIGIN}/open/task/{task['id']}"
    assert listing["link"] == f"{LINK_ORIGIN}/open/list/{listing['id']}"
    assert quick["task"]["link"] == f"{LINK_ORIGIN}/open/task/{quick['task']['id']}"
    assert note["link"] == f"{LINK_ORIGIN}/open/note/{note['id']}"
    assert project["link"] == f"{LINK_ORIGIN}/open/project/{project['id']}"
    assert project["graph_link"] == f"{LINK_ORIGIN}/open/graph/{project['id']}"
    # Read back, everything still carries it: a list's items, a note, every project.
    (item,) = _json(client.get(f"/api/tasks/{listing['id']}"))["items"]
    assert item["link"] == f"{LINK_ORIGIN}/open/task/{item['id']}"
    assert _json(client.get(f"/api/notes/{note['id']}"))["link"] == note["link"]
    assert [p["link"] for p in _json(client.get("/api/projects"))["projects"]] == [
        f"{LINK_ORIGIN}/open/project/{p['id']}" for p in _json(client.get("/api/projects"))["projects"]
    ]


def test_never_shared_nothing_carries_a_link(client: FlaskClient) -> None:
    task = _json(client.post("/api/tasks", json={"title": "Book the dentist"}))

    assert task["link"] is None


def test_a_link_opens_the_page(client: FlaskClient) -> None:
    for kind in ("task", "list", "note", "project", "graph"):
        page = client.get(f"/open/{kind}/3")
        assert (page.status_code, page.mimetype) == (200, "text/html")
        assert '<script src="/static/app.js"></script>' in page.get_data(as_text=True)
    assert client.get("/open/drawing/3").status_code == 404


def test_a_sticky_note_is_read_by_the_owner_alone(client: FlaskClient) -> None:
    note = _json(client.post("/api/notes", json={"text": "Gate code 4412"}))

    assert _json(client.get(f"/api/notes/{note['id']}"))["text"] == "Gate code 4412"
    assert client.get(f"/api/notes/{note['id']}", headers=ADA).status_code == 403
    assert client.get("/api/notes/999").status_code == 404


def test_showing_in_studio_is_for_the_owner_and_their_voice_helper(client: FlaskClient, monkeypatch: pytest.MonkeyPatch) -> None:
    shown: list[str] = []
    monkeypatch.setattr(runner.links, "show_in_studio", shown.append)
    task_id = _add(client)
    note = _json(client.post("/api/notes", json={"text": "Gate code 4412"}))

    assert _json(client.post("/api/show", json={"kind": "task", "id": task_id})) == {
        "shown": True, "detail": "", "path": f"/?task={task_id}"
    }
    assert _json(client.post("/api/show", json={"kind": "note", "id": note["id"]}, headers=OWNER_IDENTITY))["shown"]
    # An agent may not change what is on the owner's screen; their voice helper may, once it has reported.
    assert client.post("/api/show", json={"kind": "task", "id": task_id}, headers=ADA).status_code == 403
    assert client.post("/api/show", json={"kind": "task", "id": task_id}, headers=VISITOR_IDENTITY).status_code == 403
    client.post("/api/voice-helpers/report", json={"device": "Mac", "state": "ready"}, headers=ADA)
    assert _json(client.post("/api/show", json={"kind": "project", "id": 1}, headers=ADA))["path"] == "/?project=1"
    assert shown == [f"/?task={task_id}", f"/?note={note['id']}", "/?project=1"]
    # Something that is not there is not shown.
    assert client.post("/api/show", json={"kind": "list", "id": 999}).status_code == 404


def test_showing_says_why_when_no_studio_window_shows_the_workspace(client: FlaskClient, monkeypatch: pytest.MonkeyPatch) -> None:
    task_id = _add(client)

    answer = _json(client.post("/api/show", json={"kind": "task", "id": task_id}))

    # The window-arranging program is out of reach in a test, as it is when nothing can be shown.
    assert (answer["shown"], answer["path"]) == (False, f"/?task={task_id}")
    assert "could not be reached" in answer["detail"]


def test_a_copy_of_mlem_never_changes_the_owners_screen(client: FlaskClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    shown: list[str] = []
    monkeypatch.setattr(runner.links, "show_in_studio", shown.append)
    monkeypatch.setattr(runner, "DATA_DIR", tmp_path / "copy")
    task_id = _add(client)

    answer = _json(client.post("/api/show", json={"kind": "task", "id": task_id}))

    assert answer == {"shown": False, "detail": "This copy of mlem does not open things in Imbue Studio.", "path": f"/?task={task_id}"}
    assert shown == []


# -- mlem's Mac app -------------------------------------------------------------

# The voice helper's key on the owner's Mac, which mlem's Mac app also reaches the list with.
MAC_KEY = agent_identity("agent-mac", "mlem on Kim's MacBook")
MAC_APP = {**MAC_KEY, "X-Mlem-Mac-App": "1"}


def _connect_mac(client: FlaskClient) -> dict[str, Any]:
    code = _json(client.post("/api/mac/codes", headers=OWNER_IDENTITY))["code"]
    return _json(client.post("/api/mac/connect", json={"code": code, "device": "Kim's MacBook"}, headers=MAC_APP))


def test_a_mac_app_acts_as_the_owner_once_the_owner_gives_it_a_code(client: FlaskClient) -> None:
    task_id = _add(client, "Water the plants")
    note = _json(client.post("/api/notes", json={"text": "Gate code 4412"}))
    # Before: the key reaches the list as the agent it is, and reads nothing of the owner's.
    assert _json(client.get("/api/mac/status", headers=MAC_APP)) == {"is_connected": False, "device": ""}
    assert client.get(f"/api/notes/{note['id']}", headers=MAC_APP).status_code == 403

    assert _connect_mac(client) == {"is_connected": True, "device": "Kim's MacBook"}

    assert _json(client.get("/api/mac/status", headers=MAC_APP)) == {"is_connected": True, "device": "Kim's MacBook"}
    assert _json(client.get(f"/api/notes/{note['id']}", headers=MAC_APP))["text"] == "Gate code 4412"
    assert _json(client.patch(f"/api/tasks/{task_id}", json={"title": "Water the ferns"}, headers=MAC_APP))["title"] == (
        "Water the ferns"
    )
    # What it does is the owner's doing.
    added = _json(client.post("/api/tasks", json={"title": "Call mum"}, headers=MAC_APP))
    assert (added["source"], added["added_by"]) == ("typed", "You")


def test_the_voice_helper_on_the_same_mac_stays_an_agent(client: FlaskClient) -> None:
    _connect_mac(client)
    note = _json(client.post("/api/notes", json={"text": "Gate code 4412"}))

    # Same key, without the Mac app's header: what the helper sends still comes from the helper.
    assert client.get(f"/api/notes/{note['id']}", headers=MAC_KEY).status_code == 403
    assert _json(client.get("/api/mac/status", headers=MAC_KEY))["is_connected"] is False


def test_a_code_works_once_and_only_for_a_while(client: FlaskClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    clock = FakeClock()
    store = TodoStore(tmp_path / "clocked" / "todo.sqlite3", clock=clock)
    monkeypatch.setattr(runner, "_store", lambda: store)
    code = _json(client.post("/api/mac/codes", headers=OWNER_IDENTITY))["code"]
    late = _json(client.post("/api/mac/codes", headers=OWNER_IDENTITY))["code"]
    assert len(code) == 9 and code[4] == "-"

    # Typed the way people type codes: small letters, no dash.
    assert client.post("/api/mac/connect", json={"code": code.lower().replace("-", "")}, headers=MAC_APP).status_code == 200
    used = client.post("/api/mac/connect", json={"code": code}, headers=agent_identity("agent-other", "Other"))
    assert used.status_code == 409
    assert "get a new one in mlem's Settings" in _json(used)["detail"]
    clock.advance(timedelta(minutes=16))
    assert client.post("/api/mac/connect", json={"code": late}, headers=MAC_APP).status_code == 409
    assert client.post("/api/mac/connect", json={"code": "ABCD-EFGH"}, headers=MAC_APP).status_code == 409


def test_only_the_owner_gets_a_code_and_only_a_key_connects(client: FlaskClient) -> None:
    assert client.post("/api/mac/codes", headers=MAC_KEY).status_code == 403
    assert client.post("/api/mac/codes", headers=VISITOR_IDENTITY).status_code == 403
    code = _json(client.post("/api/mac/codes", headers=OWNER_IDENTITY))["code"]
    # Someone signed in has no key to connect.
    assert client.post("/api/mac/connect", json={"code": code}, headers=OWNER_IDENTITY).status_code == 403


def test_the_owner_sees_their_mac_apps_and_can_disconnect_one(client: FlaskClient) -> None:
    _connect_mac(client)
    client.get("/api/mac/status", headers=MAC_APP)

    macs = _json(client.get("/api/macs", headers=OWNER_IDENTITY))["macs"]
    assert [(mac["agent_id"], mac["name"], mac["device"], mac["is_open"]) for mac in macs] == [
        ("agent-mac", "mlem on Kim's MacBook", "Kim's MacBook", True)
    ]
    assert client.get("/api/macs", headers=MAC_KEY).status_code == 403

    assert _json(client.delete("/api/macs/agent-mac", headers=OWNER_IDENTITY)) == {
        "agent_id": "agent-mac", "device": "Kim's MacBook"
    }
    assert _json(client.get("/api/mac/status", headers=MAC_APP))["is_connected"] is False
    assert client.delete("/api/macs/agent-mac", headers=OWNER_IDENTITY).status_code == 409


def test_a_mac_app_that_stopped_reaching_the_list_is_not_open(client: FlaskClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    clock = FakeClock()
    store = TodoStore(tmp_path / "clocked" / "todo.sqlite3", clock=clock)
    monkeypatch.setattr(runner, "_store", lambda: store)
    _connect_mac(client)

    clock.advance(timedelta(minutes=3))

    assert [mac["is_open"] for mac in _json(client.get("/api/macs", headers=OWNER_IDENTITY))["macs"]] == [False]


# -- dependencies: what blocks what ----------------------------------------------------------------


def test_the_owner_makes_a_task_wait_on_another_and_takes_it_back(client: FlaskClient) -> None:
    first = _add(client, "Get quotes from movers")
    then = _add(client, "Book the movers")

    added = client.post(f"/api/tasks/{then}/blockers", json={"blocker_id": first})

    assert added.status_code == 201
    task = _json(added)
    assert [blocker["id"] for blocker in task["blocked_by"]] == [first]
    assert (task["waiting_on"], task["is_blocked"], task["in_circle"]) == (1, True, False)
    assert [blocked["id"] for blocked in _json(client.get(f"/api/tasks/{first}"))["blocking"]] == [then]
    removed = _json(client.delete(f"/api/tasks/{then}/blockers/{first}"))
    assert (removed["blocked_by"], removed["is_blocked"]) == ([], False)


def test_waiting_on_itself_or_twice_on_the_same_thing_is_refused_but_a_circle_is_kept(client: FlaskClient) -> None:
    first = _add(client, "Pack books")
    then = _add(client, "Label boxes")

    assert client.post(f"/api/tasks/{first}/blockers", json={"blocker_id": first}).status_code == 409
    assert client.post(f"/api/tasks/{then}/blockers", json={"blocker_id": first}).status_code == 201
    assert client.post(f"/api/tasks/{then}/blockers", json={"blocker_id": first}).status_code == 409
    circle = client.post(f"/api/tasks/{first}/blockers", json={"blocker_id": then})
    assert circle.status_code == 201
    assert _json(circle)["in_circle"] is True
    assert _json(client.get(f"/api/tasks/{then}"))["in_circle"] is True


def test_agents_are_not_offered_a_blocked_task_and_cannot_claim_it(client: FlaskClient) -> None:
    first = _add(client, "Sign the new lease")
    then = _add(client, "Forward the mail")
    client.post(f"/api/tasks/{then}/blockers", json={"blocker_id": first})

    offered = [task["id"] for task in _json(client.get("/api/work", headers=ADA))["available"]]
    refused = client.post(f"/api/tasks/{then}/claim", headers=ADA)

    assert offered == [first]
    assert refused.status_code == 409
    assert "Sign the new lease" in _json(refused)["detail"]
    client.patch(f"/api/tasks/{first}", json={"status": "done"})
    assert [task["id"] for task in _json(client.get("/api/work", headers=ADA))["available"]] == [then]


def test_each_task_has_a_code_and_a_colour_that_follows_its_project_until_picked(client: FlaskClient) -> None:
    project = _json(client.post("/api/projects", json={"name": "Move house", "color": "green"}))
    first = _add(client, "Buy boxes", project_id=project["id"])

    task = _json(client.get(f"/api/tasks/{first}"))
    assert (task["code"], task["color"], task["shown_color"]) == ("MOHO-1", None, "green")
    picked = _json(client.patch(f"/api/tasks/{first}", json={"color": "red"}))
    assert (picked["color"], picked["shown_color"]) == ("red", "red")
    back = _json(client.patch(f"/api/tasks/{first}", json={"color": ""}))
    assert (back["color"], back["shown_color"]) == (None, "green")


def test_a_project_keeps_how_its_graph_is_drawn(client: FlaskClient) -> None:
    project = _json(client.post("/api/projects", json={"name": "Move house"}))
    assert (project["graph_direction"], project["graph_hide_unlinked"], project["graph_open_lists"]) == ("down", True, [])

    edited = _json(
        client.patch(
            f"/api/projects/{project['id']}",
            json={"graph_direction": "right", "graph_hide_unlinked": False, "graph_open_lists": [7, 3, 7]},
        )
    )

    assert (edited["graph_direction"], edited["graph_hide_unlinked"], edited["graph_open_lists"]) == ("right", False, [3, 7])
    assert client.patch(f"/api/projects/{project['id']}", json={"graph_direction": "up"}).status_code == 400
