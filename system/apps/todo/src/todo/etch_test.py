"""What mlem does for etch, the design-chat app whose projects are mlem's projects: where a task came from (a message
in etch) and what on the whiteboard it was made from, over the API and MCP."""

import base64
import io
import json
import threading
import wave
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from flask.testing import FlaskClient
from PIL import Image

from todo import runner, whiteboard
from todo.screens import ProjectScreens
from todo.store import TodoStore
from todo.testing import VISITOR_IDENTITY, FakeAgentAccess, FakeClock, agent_identity
from todo.transcriptions import Transcriptions

ADA = agent_identity("agent-ada", "Ada")
MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}

ORIGIN = {
    "app": "etch",
    "label": "etch · Home screen · your message at 3:12 PM",
    "link": "https://etch-7rftd06e.example.com/?project=1&conversation=4",
    "quote": "  Can we have little filter buttons\n under search?  ",
}
CANVAS_REF = {"shape_ids": ["shape:filters", "shape:search"], "frame_id": "shape:home", "frame_name": "Home screen v2", "board_task_id": None}


def _json(response: Any) -> Any:
    return json.loads(response.get_data(as_text=True))


def _mcp(client: FlaskClient, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
    message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": arguments}}
    response = client.post("/mcp", data=json.dumps(message), headers={**MCP_HEADERS, **ADA})
    assert response.status_code == 200
    return _json(response)["result"]


# -- where a task came from --------------------------------------------------------


def test_a_task_from_etch_keeps_its_origin_and_canvas_parts_with_the_quote_trimmed(client: FlaskClient) -> None:
    response = client.post("/api/tasks", json={"title": "Add filters", "origin": ORIGIN, "canvas_ref": CANVAS_REF})

    assert response.status_code == 201, response.get_data(as_text=True)
    task = _json(response)
    assert task["origin"] == {**ORIGIN, "quote": "Can we have little filter buttons under search?"}
    assert task["canvas_ref"] == CANVAS_REF
    detail = _json(client.get(f"/api/tasks/{task['id']}"))
    assert (detail["origin"], detail["canvas_ref"]) == (task["origin"], task["canvas_ref"])
    listed = [one for one in _json(client.get("/api/tasks"))["tasks"] if one["id"] == task["id"]]
    assert listed[0]["origin"]["label"] == ORIGIN["label"]


def test_a_task_made_in_mlem_has_no_origin(client: FlaskClient) -> None:
    task = _json(client.post("/api/tasks", json={"title": "Water the plants"}))

    assert (task["origin"], task["canvas_ref"]) == (None, None)


def test_an_origin_link_must_be_a_web_address(client: FlaskClient) -> None:
    response = client.post("/api/tasks", json={"title": "x", "origin": {**ORIGIN, "link": "javascript:alert(1)"}})

    assert response.status_code == 400


def test_a_list_from_etch_and_its_items_carry_the_origin(client: FlaskClient) -> None:
    listing = _json(client.post("/api/tasks", json={
        "title": "Build Home screen v2", "kind": "list", "items": ["Search", "Filters"], "origin": ORIGIN, "canvas_ref": CANVAS_REF,
    }))
    detail = _json(client.get(f"/api/tasks/{listing['id']}"))

    assert detail["origin"]["link"] == ORIGIN["link"]
    assert [item["canvas_ref"]["frame_name"] for item in detail["items"]] == ["Home screen v2", "Home screen v2"]

    added = _json(client.post(f"/api/tasks/{listing['id']}/items", json={"items": ["Photos"], "origin": {**ORIGIN, "quote": None}}))
    photos = added["items"][-1]
    assert photos["title"] == "Photos"
    assert (photos["origin"]["quote"], photos["canvas_ref"]) == (None, None)

    item = _json(client.post("/api/tasks", json={"title": "Empty state", "list_id": listing["id"], "canvas_ref": CANVAS_REF}))
    assert item["canvas_ref"] == CANVAS_REF


def test_the_owner_changes_or_takes_away_the_origin_and_canvas_parts(client: FlaskClient) -> None:
    task = _json(client.post("/api/tasks", json={"title": "Add filters", "origin": ORIGIN, "canvas_ref": CANVAS_REF}))

    moved = _json(client.patch(f"/api/tasks/{task['id']}", json={"canvas_ref": {"shape_ids": ["shape:other"]}}))
    assert moved["canvas_ref"] == {"shape_ids": ["shape:other"], "frame_id": None, "frame_name": None, "board_task_id": None}
    assert moved["origin"]["label"] == ORIGIN["label"]

    untouched = _json(client.patch(f"/api/tasks/{task['id']}", json={"title": "Add filter buttons"}))
    assert untouched["origin"] is not None and untouched["canvas_ref"] is not None

    cleared = _json(client.patch(f"/api/tasks/{task['id']}", json={"origin": None, "canvas_ref": None}))
    assert (cleared["origin"], cleared["canvas_ref"]) == (None, None)


def test_an_agent_adds_tasks_and_lists_from_etch_over_mcp(client: FlaskClient, store: TodoStore) -> None:
    task = _mcp(client, "add_task", {"title": "Add filters", "origin": ORIGIN, "canvas_ref": CANVAS_REF})["structuredContent"]
    assert task["origin"]["quote"] == "Can we have little filter buttons under search?"
    assert task["canvas_ref"]["shape_ids"] == CANVAS_REF["shape_ids"]

    listing = _mcp(client, "create_list", {"title": "Steps", "items": ["One"], "origin": ORIGIN})["structuredContent"]
    assert listing["origin"]["app"] == "etch"
    assert listing["items"][0]["origin"]["app"] == "etch"

    more = _mcp(client, "add_to_list", {"list_id": listing["id"], "items": ["Two"], "canvas_ref": CANVAS_REF})["structuredContent"]
    assert more["items"][-1]["canvas_ref"]["frame_id"] == "shape:home"
    assert more["items"][0]["canvas_ref"] is None

    named = _mcp(client, "add_to_list", {"list_name": "Fresh ideas", "items": ["Dark mode"], "origin": ORIGIN})["structuredContent"]
    assert named["origin"]["app"] == "etch" and named["items"][0]["origin"]["app"] == "etch"

    refused = _mcp(client, "add_task", {"title": "x", "origin": {"label": "etch", "link": "ftp://nope"}})
    assert refused["isError"] is True
    assert "origin or canvas_ref is not right" in refused["content"][0]["text"]


# -- Open in etch --------------------------------------------------------------------

ETCH_REGISTRY = (
    '[[apps]]\nname = "todo"\nlabel = "todo-q7c2k9"\nurl = "http://localhost:8086"\n\n'
    '[[apps]]\nname = "etch"\nlabel = "etch-7rftd06e"\nurl = "http://localhost:8088"\n'
)


def test_every_project_links_to_etch_beside_mlems_own_address(client: FlaskClient, agent_access: FakeAgentAccess) -> None:
    agent_access.apps_registry.write_text(ETCH_REGISTRY)
    japan = _json(client.post("/api/projects", json={"name": "Japan"}))

    shared = {"Host": "todo-q7c2k9.ws-abc.example.com", "X-Forwarded-Proto": "https"}
    projects = _json(client.get("/api/projects", headers=shared))["projects"]
    links = {project["name"]: project["etch_link"] for project in projects}
    assert links["Japan"] == f"https://etch-7rftd06e.ws-abc.example.com/?project={japan['id']}"
    assert _json(client.get(f"/api/projects/{japan['id']}", headers=shared))["etch_link"] == links["Japan"]

    local = _json(client.get(f"/api/projects/{japan['id']}", headers={"Host": "127.0.0.1:8086"}))
    assert local["etch_link"] == f"http://localhost:8088/?project={japan['id']}"

    place = _json(client.get("/api/etch"))
    assert place == {"label": "etch-7rftd06e", "local_url": "http://localhost:8088"}


def test_no_etch_in_the_workspace_means_no_etch_link(client: FlaskClient, agent_access: FakeAgentAccess) -> None:
    agent_access.apps_registry.write_text('[[apps]]\nname = "todo"\nlabel = "todo-q7c2k9"\n')

    projects = _json(client.get("/api/projects", headers={"Host": "todo-q7c2k9.example.com"}))["projects"]

    assert [project["etch_link"] for project in projects] == [None]
    assert _json(client.get("/api/etch")) == {"label": None, "local_url": None}


def test_a_task_made_on_a_tasks_own_board_names_that_board(client: FlaskClient) -> None:
    planning = _json(client.post("/api/tasks", json={"title": "Plan the garden", "board": "whiteboard"}))
    made = _json(client.post("/api/tasks", json={
        "title": "Buy seeds", "canvas_ref": {"shape_ids": ["shape:seeds"], "board_task_id": planning["id"]},
    }))

    assert made["canvas_ref"]["board_task_id"] == planning["id"]


# -- speech to text through the owner's Mac -----------------------------------------------

MAC_HELPER = agent_identity("agent-mac", "mlem on Kim's Mac")


def _wav(seconds: float = 0.5, rate: int = 16000, channels: int = 1) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as file:
        file.setnchannels(channels)
        file.setsampwidth(2)
        file.setframerate(rate)
        file.writeframes(b"\x00\x00" * int(seconds * rate) * channels)
    return buffer.getvalue()


def _report_as_helper(client: FlaskClient) -> None:
    report = {"device": "Kim's Mac", "state": "ready", "helper_version": "16"}
    assert client.post("/api/voice-helpers/report", json=report, headers=MAC_HELPER).status_code == 200


@pytest.fixture
def jobs(tmp_path: Path, clock: FakeClock, monkeypatch: pytest.MonkeyPatch) -> Transcriptions:
    held = Transcriptions(tmp_path / ".nobackup" / "transcriptions", clock)
    monkeypatch.setattr(runner, "_transcriptions", lambda: held)
    return held


def test_a_recording_goes_to_the_mac_and_its_words_come_back(client: FlaskClient, jobs: Transcriptions) -> None:
    _report_as_helper(client)
    started = client.post("/api/transcriptions?prompt=mlem%20etch", data=_wav(), content_type="audio/wav")
    assert started.status_code == 201, started.get_data(as_text=True)
    job_id = _json(started)["id"]
    assert _json(started)["helper_live"] is True
    assert _json(client.get(f"/api/transcriptions/{job_id}"))["status"] == "waiting"

    heard: dict[str, Any] = {}

    def mac() -> None:
        work = client.get("/api/voice-helpers/transcriptions/next?wait=5", headers=MAC_HELPER)
        heard["work"] = _json(work)
        audio = client.get(heard["work"]["audio_url"], headers=MAC_HELPER)
        heard["audio"] = (audio.status_code, audio.mimetype, audio.get_data())
        client.post(f"/api/voice-helpers/transcriptions/{job_id}", headers=MAC_HELPER,
                    json={"text": " Add a filter row. ", "language": "en", "duration_seconds": 0.5})

    helper = threading.Thread(target=mac)
    helper.start()
    done = _json(client.get(f"/api/transcriptions/{job_id}?wait=10"))
    helper.join(timeout=10)

    assert heard["work"]["prompt"] == "mlem etch"
    assert heard["audio"] == (200, "audio/wav", _wav())
    assert done == {"id": job_id, "status": "done", "text": "Add a filter row.", "detail": "", "language": "en", "duration_seconds": 0.5}
    assert (jobs.recording_path(job_id)).is_file()


def test_the_mac_says_when_it_could_not_write_it_down(client: FlaskClient, jobs: Transcriptions) -> None:
    _report_as_helper(client)
    job_id = _json(client.post("/api/transcriptions", data=_wav(), content_type="audio/wav"))["id"]
    assert _json(client.get("/api/voice-helpers/transcriptions/next", headers=MAC_HELPER))["id"] == job_id
    assert _json(client.get(f"/api/transcriptions/{job_id}"))["status"] == "working"
    assert client.get("/api/voice-helpers/transcriptions/next", headers=MAC_HELPER).status_code == 204

    client.post(f"/api/voice-helpers/transcriptions/{job_id}", headers=MAC_HELPER, json={"error": "The speech model is not loaded"})

    failed = _json(client.get(f"/api/transcriptions/{job_id}"))
    assert (failed["status"], failed["detail"]) == ("failed", "The speech model is not loaded")


def test_a_recording_no_mac_takes_fails_after_two_minutes(client: FlaskClient, jobs: Transcriptions, clock: FakeClock) -> None:
    started = _json(client.post("/api/transcriptions", data=_wav(), content_type="audio/wav"))
    assert started["helper_live"] is False

    clock.advance(timedelta(minutes=2, seconds=1))

    failed = _json(client.get(f"/api/transcriptions/{started['id']}"))
    assert failed["status"] == "failed"
    assert failed["detail"].startswith("Your Mac didn't pick this up")


def test_only_a_proper_wav_is_taken(client: FlaskClient, jobs: Transcriptions) -> None:
    assert client.post("/api/transcriptions", data=b"not audio", content_type="audio/wav").status_code == 400
    wrong_rate = client.post("/api/transcriptions", data=_wav(rate=44100), content_type="audio/wav")
    assert wrong_rate.status_code == 400
    assert "16 kHz mono 16-bit" in wrong_rate.get_data(as_text=True)
    assert client.post("/api/transcriptions", data=_wav(channels=2), content_type="audio/wav").status_code == 400


def test_only_the_voice_helper_takes_recordings_and_only_the_owner_sends_them(client: FlaskClient, jobs: Transcriptions) -> None:
    job_id = _json(client.post("/api/transcriptions", data=_wav(), content_type="audio/wav"))["id"]

    assert client.get("/api/voice-helpers/transcriptions/next", headers=ADA).status_code == 403
    assert client.get(f"/api/voice-helpers/transcriptions/{job_id}/audio", headers=ADA).status_code == 403
    assert client.post("/api/transcriptions", data=_wav(), content_type="audio/wav", headers=ADA).status_code == 403
    assert client.get(f"/api/transcriptions/{job_id}", headers=ADA).status_code == 403
    assert client.get("/api/transcriptions/nope").status_code == 404


# -- what a project's designs look like now ----------------------------------------------


def _png(width: int = 40, height: int = 80, color: tuple[int, int, int] = (200, 30, 30)) -> str:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode()


@pytest.fixture
def project_screens(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ProjectScreens:
    held = ProjectScreens(tmp_path / "screens")
    monkeypatch.setattr(runner, "_screens", lambda: held)
    return held


def test_a_designs_screenshots_go_on_the_projects_page_and_are_replaced(client: FlaskClient, project_screens: ProjectScreens, tmp_path: Path) -> None:
    project = _json(client.post("/api/projects", json={"name": "Recipe app"}))
    body = {
        "design_name": "Home screen", "stage": "mock", "link": "https://etch-x.example.com/?project=2",
        "screenshots": [{"png_base64": _png(), "caption": "Home"}, {"png_base64": "data:image/png;base64," + _png(30, 30), "caption": "Tap a recipe"}],
    }

    put = client.put(f"/api/projects/{project['id']}/screens/shape:home", json=body)
    assert put.status_code == 200, put.get_data(as_text=True)
    design = _json(put)
    assert (design["design_key"], design["design_name"], design["stage"]) == ("shape:home", "Home screen", "mock")
    assert [(shot["caption"], shot["width"], shot["height"]) for shot in design["screenshots"]] == [("Home", 40, 80), ("Tap a recipe", 30, 30)]
    picture = client.get(design["screenshots"][0]["url"])
    assert (picture.status_code, picture.mimetype) == (200, "image/png")
    assert Image.open(io.BytesIO(picture.get_data())).size == (40, 80)
    assert not list((tmp_path / "store").glob("*.png")), "screenshots are files under their own folder, not in the store"

    client.put(f"/api/projects/{project['id']}/screens/shopping", json={"design_name": "Shopping list", "stage": "app", "screenshots": []})
    again = client.put(f"/api/projects/{project['id']}/screens/shape:home", json={**body, "stage": "app", "screenshots": body["screenshots"][:1]})
    assert client.get(design["screenshots"][1]["url"]).status_code == 404

    listed = _json(client.get(f"/api/projects/{project['id']}/screens"))
    assert [(one["design_name"], one["stage"], len(one["screenshots"])) for one in listed["designs"]] == [("Home screen", "app", 1), ("Shopping list", "app", 0)]
    assert _json(again)["screenshots"][0]["url"] == listed["designs"][0]["screenshots"][0]["url"]

    assert _json(client.delete(f"/api/projects/{project['id']}/screens/shopping")) == {"deleted": "shopping"}
    assert [one["design_key"] for one in _json(client.get(f"/api/projects/{project['id']}/screens"))["designs"]] == ["shape:home"]
    assert client.delete(f"/api/projects/{project['id']}/screens/shopping").status_code == 404


def test_big_screenshots_are_made_smaller_and_bad_ones_refused(client: FlaskClient, project_screens: ProjectScreens) -> None:
    project = _json(client.post("/api/projects", json={"name": "Recipe app"}))

    big = _json(client.put(f"/api/projects/{project['id']}/screens/home", json={"design_name": "Home", "stage": "app", "screenshots": [{"png_base64": _png(3000, 1500)}]}))
    assert (big["screenshots"][0]["width"], big["screenshots"][0]["height"]) == (2000, 1000)

    bad = client.put(f"/api/projects/{project['id']}/screens/home", json={"design_name": "Home", "stage": "app", "screenshots": [{"png_base64": base64.b64encode(b"GIF89a").decode()}]})
    assert bad.status_code == 400
    assert "not a PNG" in bad.get_data(as_text=True)
    assert client.put(f"/api/projects/{project['id']}/screens/home", json={"design_name": "Home", "stage": "final"}).status_code == 400
    assert client.get("/api/projects/999/screens").status_code == 404


def test_deleting_a_project_takes_its_screenshots(client: FlaskClient, project_screens: ProjectScreens) -> None:
    project = _json(client.post("/api/projects", json={"name": "Old app"}))
    client.put(f"/api/projects/{project['id']}/screens/home", json={"design_name": "Home", "stage": "sketch", "screenshots": [{"png_base64": _png()}]})

    client.delete(f"/api/projects/{project['id']}")

    assert project_screens.designs(project["id"]) == []


# -- pictures on the whiteboard -------------------------------------------------------------


def test_pictures_go_on_the_projects_whiteboard_in_a_frame_of_their_own(client: FlaskClient, store: TodoStore) -> None:
    project = _json(client.post("/api/projects", json={"name": "Recipe app"}))
    drawn = _mcp(client, "draw_on_whiteboard", {"project_id": project["id"], "items": [{"kind": "frame", "x": 0, "y": 0, "w": 400, "h": 800, "text": "Home v2"}]})
    home_id = drawn["structuredContent"]["drawn"][0]["id"]
    body = {"project_id": project["id"], "near_frame_id": home_id, "title": "Home v2 mock",
            "pictures": [{"png_base64": _png(390, 780), "caption": "Home"}, {"png_base64": _png(3000, 600), "caption": "Wide"}]}

    placed = client.post("/api/board/pictures", json=body)
    assert placed.status_code == 201, placed.get_data(as_text=True)
    frame_id = _json(placed)["frame_id"]
    records = store.board_drawing(project_id=project["id"]).records
    frame = next(record for record in records if record["id"] == frame_id)
    assert (frame["props"]["name"], frame["x"], frame["y"]) == ("Home v2 mock", 0, 800 + 120)
    assets = [record for record in records if record["typeName"] == "asset"]
    assert sorted((asset["props"]["w"], asset["props"]["h"]) for asset in assets) == [(390, 780), (2000, 400)]
    assert all(asset["props"]["src"].startswith("data:image/png;base64,") for asset in assets)
    assert store.board_drawing(project_id=store.default_project_id).records == []

    again = _json(client.post("/api/board/pictures", json={**body, "pictures": body["pictures"][:1]}))
    records = store.board_drawing(project_id=project["id"]).records
    assert [record["id"] for record in records if record.get("type") == "frame" and record["props"]["name"] == "Home v2 mock"] == [again["frame_id"]]
    assert len([record for record in records if record["typeName"] == "asset"]) == 1


def test_pictures_are_whoever_placed_them_or_the_agent_a_program_in_the_workspace_names(
    client: FlaskClient, store: TodoStore
) -> None:
    project = _json(client.post("/api/projects", json={"name": "Recipe app"}))
    body = {"project_id": project["id"], "title": "Mock", "pictures": [{"png_base64": _png(), "caption": "Home"}]}
    agent = {"key": "agent:chat-1", "name": "the agent in “Recipes”", "kind": "agent"}

    def drawn_by() -> dict[str, str]:
        summaries = whiteboard.summarize(store.board_drawing(project_id=project["id"]).records)
        return {summary["id"]: summary["drawn_by"] for summary in summaries}

    assert client.post("/api/board/pictures", json={**body, "placed_for": agent}).status_code == 201
    agents = drawn_by()
    assert set(agents.values()) == {"the agent in “Recipes”"} and len(agents) == 3  # the frame, the picture, its caption
    records = store.board_drawing(project_id=project["id"]).records
    assert all(record["meta"]["drawnBy"] == agent for record in records if record["typeName"] == "shape")
    # Someone through the sharing link may not say whom pictures are for; their own are theirs.
    assert client.post("/api/board/pictures", json={**body, "placed_for": agent}, headers=VISITOR_IDENTITY).status_code == 403
    assert client.post("/api/board/pictures", json={**body, "title": "Theirs"}, headers=VISITOR_IDENTITY).status_code == 201
    theirs = {shape_id: name for shape_id, name in drawn_by().items() if shape_id not in agents}
    assert set(theirs.values()) == {"friend@example.com"} and len(theirs) == 3


def test_pictures_are_refused_when_not_pngs_or_kept_off_by_the_owner(client: FlaskClient, store: TodoStore) -> None:
    project = _json(client.post("/api/projects", json={"name": "Recipe app"}))
    body = {"project_id": project["id"], "title": "Mock", "pictures": [{"png_base64": _png(), "caption": ""}]}

    assert client.post("/api/board/pictures", json={**body, "pictures": [{"png_base64": "aGVsbG8="}]}).status_code == 400
    client.patch(f"/api/projects/{project['id']}", json={"agents_on_whiteboard": False})
    assert client.post("/api/board/pictures", json=body, headers=ADA).status_code == 403
    assert client.post("/api/board/pictures", json=body).status_code == 201
    assert client.post("/api/board/pictures", json={**body, "project_id": 999}).status_code == 404
