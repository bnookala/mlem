"""The list's MCP server over its HTTP route, the way an MCP client (Claude Code, Copilot) talks to it: the
handshake, the tool list, an agent working a task through tools, and the protocol's error shapes."""

import json
import threading
from typing import Any

import pytest
from flask.testing import FlaskClient

from todo.mcp_server import SUPPORTED_PROTOCOL_VERSIONS, TOOLS
from todo.models import OWNER_AUTHOR, ProjectEdit, SettingsEdit, TaskEdit
from todo.store import Actor, TodoStore
from todo.testing import agent_identity
from todo.titles import Titler

ADA = agent_identity("agent-ada", "Ada")
BOB = agent_identity("agent-bob", "Bob")
# Ada as the store knows her, for setting up a task the way her calls would have left it.
ADA_ACTOR = Actor(kind="agent", name="Ada", agent_id="agent-ada")
# What a streamable-HTTP MCP client sends on every POST.
MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def _post(client: FlaskClient, message: Any, headers: dict[str, str] | None = None) -> Any:
    return client.post("/mcp", data=json.dumps(message), headers={**MCP_HEADERS, **(headers or {})})


def _rpc(client: FlaskClient, method: str, params: dict[str, Any] | None = None, headers: dict[str, str] | None = None) -> Any:
    message: dict[str, Any] = {"jsonrpc": "2.0", "id": 7, "method": method}
    if params is not None:
        message["params"] = params
    response = _post(client, message, headers)
    assert response.status_code == 200, response.get_data(as_text=True)
    answer = json.loads(response.get_data(as_text=True))
    assert (answer["jsonrpc"], answer["id"]) == ("2.0", 7)
    return answer


def _call(client: FlaskClient, tool: str, arguments: dict[str, Any], headers: dict[str, str] | None = ADA) -> dict[str, Any]:
    result = _rpc(client, "tools/call", {"name": tool, "arguments": arguments}, headers)["result"]
    assert result["content"][0]["type"] == "text"
    return result


def _tool_error(client: FlaskClient, tool: str, arguments: dict[str, Any]) -> str:
    """The reason a tool refused, as the agent reads it."""
    result = _call(client, tool, arguments)
    assert result.get("isError") is True, result
    return result["content"][0]["text"]


def _structured(client: FlaskClient, tool: str, arguments: dict[str, Any], headers: dict[str, str] | None = ADA) -> Any:
    result = _call(client, tool, arguments, headers)
    assert "isError" not in result, result
    # The text block carries the same answer, for clients that read only text.
    assert json.loads(result["content"][0]["text"]) == result["structuredContent"]
    return result["structuredContent"]


def _add(store: TodoStore, title: str, for_agents: bool = True) -> int:
    return store.create_task(title=title, notes="", for_agents=for_agents, source="typed", added_by="You").id


# -- the handshake -------------------------------------------------------------


@pytest.mark.parametrize("version", SUPPORTED_PROTOCOL_VERSIONS)
def test_initialize_agrees_on_a_supported_protocol_version(client: FlaskClient, version: str) -> None:
    result = _rpc(client, "initialize", {
        "protocolVersion": version, "capabilities": {}, "clientInfo": {"name": "copilot", "version": "1"},
    })["result"]

    assert result["protocolVersion"] == version
    assert result["capabilities"] == {"tools": {"listChanged": False}}
    assert result["serverInfo"]["name"] == "todo"
    assert "claim_task before you start" in result["instructions"]


def test_initialize_offers_the_newest_version_for_one_it_does_not_know(client: FlaskClient) -> None:
    result = _rpc(client, "initialize", {"protocolVersion": "2024-11-05"})["result"]

    assert result["protocolVersion"] == "2025-11-25" == SUPPORTED_PROTOCOL_VERSIONS[0]


def test_notifications_and_responses_are_accepted_with_no_body(client: FlaskClient) -> None:
    for message in (
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 3}},
        {"jsonrpc": "2.0", "id": 4, "result": {}},
        {"jsonrpc": "2.0", "id": 5, "error": {"code": -1, "message": "declined"}},
    ):
        response = _post(client, message)
        assert (response.status_code, response.get_data()) == (202, b""), message


def test_ping(client: FlaskClient) -> None:
    assert _rpc(client, "ping")["result"] == {}


def test_a_batch_answers_its_requests_and_skips_its_notifications(client: FlaskClient) -> None:
    response = _post(client, [
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 1, "method": "ping"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    ])

    answers = json.loads(response.get_data(as_text=True))
    assert [answer["id"] for answer in answers] == [1, 2]
    assert _post(client, [{"jsonrpc": "2.0", "method": "notifications/initialized"}]).status_code == 202


@pytest.mark.parametrize("method", ["GET", "DELETE"])
def test_there_is_no_event_stream_and_no_session_to_end(client: FlaskClient, method: str) -> None:
    response = client.open("/mcp", method=method, headers=MCP_HEADERS)

    assert response.status_code == 405
    assert response.headers["Allow"] == "POST"


def test_a_browser_page_on_another_origin_is_refused(client: FlaskClient) -> None:
    ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}

    assert _post(client, ping, {"Origin": "https://evil.example"}).status_code == 403
    assert _post(client, ping, {"Origin": "http://localhost"}).status_code == 200


def test_protocol_errors(client: FlaskClient) -> None:
    unparseable = client.post("/mcp", data="{not json", headers=MCP_HEADERS)
    assert unparseable.status_code == 400
    assert json.loads(unparseable.get_data(as_text=True))["error"]["code"] == -32700

    def code_for(message: Any) -> int:
        return json.loads(_post(client, message).get_data(as_text=True))["error"]["code"]

    assert code_for({"jsonrpc": "1.0", "id": 1, "method": "ping"}) == -32600
    assert code_for("ping") == -32600
    assert code_for({"jsonrpc": "2.0", "id": 1}) == -32600
    assert code_for({"jsonrpc": "2.0", "id": 1, "method": "resources/list"}) == -32601
    assert code_for({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": [1]}) == -32602
    assert code_for({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "rm_rf", "arguments": {}}}) == -32602
    assert code_for({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "get_work", "arguments": "all"}}) == -32602


# -- the tools -----------------------------------------------------------------


def test_the_tools_on_offer(client: FlaskClient) -> None:
    tools = _rpc(client, "tools/list")["result"]["tools"]

    assert [tool["name"] for tool in tools] == [
        "get_work", "list_projects", "list_tasks", "get_task", "claim_task", "post_update", "comment_on_task",
        "ask_question", "complete_task", "release_task", "create_list", "add_to_list", "add_task", "get_board",
        "add_sticky_note", "edit_sticky_note", "delete_sticky_note", "draw_on_whiteboard", "change_on_whiteboard",
        "group_on_whiteboard", "erase_from_whiteboard",
    ]
    assert tools == TOOLS
    for tool in tools:
        assert tool["description"]
        assert tool["inputSchema"]["type"] == "object"
        assert set(tool["inputSchema"].get("required", [])) <= set(tool["inputSchema"]["properties"])


def test_an_agent_works_a_task_through_tools_with_a_round_of_questions(client: FlaskClient, store: TodoStore) -> None:
    task_id = _add(store, "Book the dentist")

    work = _structured(client, "get_work", {})
    assert (work["agent_name"], [task["id"] for task in work["available"]]) == ("Ada", [task_id])

    claimed = _structured(client, "claim_task", {"task_id": task_id})
    assert (claimed["status"], claimed["agent_name"]) == ("working", "Ada")
    _structured(client, "post_update", {"task_id": task_id, "text": "Looking at the calendar."})
    asked = _structured(client, "ask_question", {"task_id": task_id, "question": "Morning or afternoon?"})
    assert asked["status"] == "waiting"

    threading.Timer(0.2, lambda: store.reply(task_id, "Morning.")).start()
    work = _structured(client, "get_work", {"wait_seconds": 5})
    assert [task["id"] for task in work["answered"]] == [task_id]
    detail = _structured(client, "get_task", {"task_id": task_id})
    assert detail["events"][-1]["text"] == "Morning."

    done = _structured(client, "complete_task", {"task_id": task_id, "result": "Booked Tue 9:00."})
    assert (done["status"], done["result"]) == ("done", "Booked Tue 9:00.")
    assert [task["id"] for task in _structured(client, "list_tasks", {"status": "done"})["tasks"]] == [task_id]


def test_an_agent_gives_a_task_back_and_adds_a_follow_up(client: FlaskClient, store: TodoStore) -> None:
    task_id = _add(store, "Renew the passport")
    _structured(client, "claim_task", {"task_id": str(task_id)})

    released = _structured(client, "release_task", {"task_id": task_id, "reason": "Needs you in person."})
    follow_up = _structured(client, "add_task", {"title": "Book a passport photo", "notes": "Any pharmacy"})

    assert (released["status"], released["agent_name"]) == ("open", None)
    assert (follow_up["source"], follow_up["added_by"], follow_up["notes"], follow_up["for_agents"]) == (
        "agent", "Ada", "Any pharmacy", False,
    )
    # Kept for the owner, so no agent takes it up; an agent may hand one on when the owner asked for that.
    assert follow_up["id"] not in [task["id"] for task in _structured(client, "get_work", {})["available"]]
    handed_on = _structured(client, "add_task", {"title": "Compare passport photo prices", "for_agents": True})
    assert [task["id"] for task in _structured(client, "get_work", {})["available"]] == [task_id, handed_on["id"]]


def test_an_agent_reads_the_text_typed_as_a_shortened_title(client: FlaskClient, store: TodoStore) -> None:
    typed = "Find a contact at Xanterra for the Mammoth Hot Springs Hotel, my partner loved the bison they sold there"
    task_id = _add(store, typed)
    Titler(store, lambda tasks: {task.id: "Find Xanterra contact for bison" for task in tasks}).title_once()

    detail = _structured(client, "get_task", {"task_id": task_id})
    (available,) = _structured(client, "get_work", {})["available"]

    assert (detail["title"], detail["title_as_given"]) == ("Find Xanterra contact for bison", typed)
    assert available["title_as_given"] == typed


def test_list_tasks_defaults_to_everything_not_done(client: FlaskClient, store: TodoStore) -> None:
    open_id = _add(store, "open")
    done_id = _add(store, "done")
    store.claim(done_id, ADA_ACTOR)
    store.complete(done_id, ADA_ACTOR, "ok")

    assert [task["id"] for task in _structured(client, "list_tasks", {})["tasks"]] == [open_id]
    assert [task["id"] for task in _structured(client, "list_tasks", {"status": "all"})["tasks"]] == [open_id, done_id]


@pytest.mark.parametrize(
    "tool, arguments, message",
    [
        ("claim_task", {"task_id": 99}, "There is no task 99."),
        ("claim_task", {"task_id": "nine"}, "task_id must be a task id (a whole number)"),
        ("claim_task", {"task_id": True}, "task_id must be a task id (a whole number)"),
        ("claim_task", {}, "task_id must be a task id (a whole number)"),
        ("post_update", {"task_id": 1, "text": "   "}, "text must be non-empty text"),
        ("ask_question", {"task_id": 1}, "question must be non-empty text"),
        ("complete_task", {"task_id": 1, "result": 5}, "result must be non-empty text"),
        ("add_task", {"title": ""}, "title must be non-empty text"),
        ("list_tasks", {"status": "later"}, "status must be one of active, open, working, waiting, done, all"),
        ("add_task", {"title": "x", "for_agents": "yes"}, "for_agents must be true or false"),
        ("add_task", {"title": "x", "board": "chalkboard"}, "board must be one of none, whiteboard, stickies, both"),
        ("get_board", {"task_id": "garden"}, "task_id must be a task's or list's id (a whole number)"),
        ("get_board", {"task_id": 99}, "There is no task 99."),
        ("edit_sticky_note", {"note_id": 99, "text": "x"}, "There is no sticky note 99."),
        ("edit_sticky_note", {"note_id": "one"}, "note_id must be a sticky note's id (a whole number)"),
        ("add_sticky_note", {"text": "x", "x": 5}, "Give both x and y, as whole numbers, or neither"),
        ("add_sticky_note", {"text": " "}, "text must be non-empty text of at most 5000 characters"),
        ("delete_sticky_note", {"note_id": 99}, "There is no sticky note 99."),
        ("draw_on_whiteboard", {"items": [{"kind": "arrow", "from": {"note_id": 99}, "to": {"x": 0, "y": 0}}]},
         "items[0] (arrow): from: there is no sticky note 99"),
        ("erase_from_whiteboard", {"shape_ids": ["shape:gone"]}, "There is no drawn shape shape:gone"),
    ],
)
def test_a_tool_that_cannot_do_what_was_asked_answers_an_error_result(
    client: FlaskClient, store: TodoStore, tool: str, arguments: dict[str, Any], message: str
) -> None:
    _add(store, "Book the dentist")

    result = _call(client, tool, arguments)

    assert result["isError"] is True
    assert result["content"][0]["text"] == message
    assert "structuredContent" not in result


def test_an_agent_is_told_when_another_holds_the_task_or_the_owner_keeps_it(client: FlaskClient, store: TodoStore) -> None:
    held = _add(store, "held")
    kept = _add(store, "kept", for_agents=False)
    _structured(client, "claim_task", {"task_id": held}, headers=BOB)

    taken = _call(client, "claim_task", {"task_id": held})
    refused = _call(client, "claim_task", {"task_id": kept})
    meddling = _call(client, "complete_task", {"task_id": held, "result": "mine now"})

    assert (taken["isError"], taken["content"][0]["text"]) == (True, "Bob already has this task.")
    assert refused["isError"] is True
    assert "keeping this task for themself" in refused["content"][0]["text"]
    assert (meddling["isError"], meddling["content"][0]["text"]) == (True, "Bob has this task, not you.")
    assert store.get_task(held).status == "working"


def test_each_agent_sees_only_its_own_work(client: FlaskClient, store: TodoStore) -> None:
    adas = _add(store, "Ada's")
    bobs = _add(store, "Bob's")
    _structured(client, "claim_task", {"task_id": adas}, headers=ADA)
    _structured(client, "claim_task", {"task_id": bobs}, headers=BOB)

    assert [task["id"] for task in _structured(client, "get_work", {}, headers=ADA)["in_progress"]] == [adas]
    assert [task["id"] for task in _structured(client, "get_work", {}, headers=BOB)["in_progress"]] == [bobs]


def test_a_local_agent_names_itself(client: FlaskClient, store: TodoStore) -> None:
    task_id = _add(store, "Tidy the inbox")

    claimed = _structured(client, "claim_task", {"task_id": task_id}, headers={"X-Agent-Name": "SDK test agent"})

    assert (claimed["agent_id"], claimed["agent_name"]) == ("local:SDK test agent", "SDK test agent")


def test_an_agent_comments_on_any_task_and_may_tag_the_owner(client: FlaskClient, store: TodoStore) -> None:
    task_id = _add(store, "Sell the tickets")

    commented = _structured(client, "comment_on_task", {"task_id": task_id, "text": "Listings start at $85.", "tag_owner": True})
    quiet = _structured(client, "comment_on_task", {"task_id": task_id, "text": "Prices are rising."})

    assert (commented["events"][-1]["kind"], commented["events"][-1]["mentions_you"], commented["mentions_you"]) == ("comment", True, True)
    assert quiet["events"][-1]["mentions_you"] is False
    refused = _call(client, "comment_on_task", {"task_id": task_id, "text": "x", "tag_owner": "yes"})
    assert (refused["isError"], refused["content"][0]["text"]) == (True, "tag_owner must be true or false")

    _structured(client, "claim_task", {"task_id": task_id})
    updated = _structured(client, "post_update", {"task_id": task_id, "text": "Listed.", "tag_owner": True})
    assert (updated["events"][-1]["kind"], updated["events"][-1]["mentions_you"]) == ("update", True)


def test_an_agent_hears_of_a_follow_up_on_a_task_it_finished_and_takes_it_up_again(client: FlaskClient, store: TodoStore) -> None:
    task_id = _add(store, "Sell the tickets")
    _structured(client, "claim_task", {"task_id": task_id})
    _structured(client, "complete_task", {"task_id": task_id, "result": "Listed at $95."})
    store.reply(task_id, "Drop it to $90, please.")

    work = _structured(client, "get_work", {})
    again = _structured(client, "claim_task", {"task_id": task_id})

    assert [(task["id"], task["status"]) for task in work["answered"]] == [(task_id, "done")]
    assert (again["status"], again["agent_name"]) == ("working", "Ada")


def test_an_agent_reads_the_board_and_changes_its_notes_and_what_is_drawn_around_them(
    client: FlaskClient, store: TodoStore
) -> None:
    gate = store.add_note("Gate code 4412", "typed", "You")
    store.save_board_drawing(
        [{"id": "shape:owners", "typeName": "shape", "type": "geo", "x": 500, "y": 0, "parentId": "page:page",
          "props": {"geo": "star", "w": 50, "h": 50, "color": "red", "richText": {"type": "doc", "content": []}}}],
        [],
        {"schemaVersion": 2, "sequences": {}},
        by=OWNER_AUTHOR,
    )

    board = _structured(client, "get_board", {})
    assert board["note_size"] == {"width": 200, "height": 200, "gap": 24}
    assert [(note["id"], note["text"], note["x"], note["y"]) for note in board["notes"]] == [(gate.id, "Gate code 4412", 0, 0)]
    assert board["drawn"] == [
        {"id": "shape:owners", "kind": "star", "x": 500, "y": 0, "w": 50, "h": 50, "color": "red", "drawn_by": "the owner", "changed_by": "the owner"}
    ]

    # A note asked for on top of the gate code lands clear of it, as Ada's; then she rewords it and moves it.
    added = _structured(client, "add_sticky_note", {"text": "Plumber Tuesday", "x": 10, "y": 10})
    assert (added["source"], added["added_by"]) == ("agent", "Ada")
    assert (added["x"], added["y"]) != (10, 10)
    edited = _structured(client, "edit_sticky_note", {"note_id": added["id"], "text": "Plumber Wednesday", "x": 0, "y": 600})
    assert (edited["text"], edited["x"], edited["y"]) == ("Plumber Wednesday", 0, 600)

    # A frame around both notes, a label, and an arrow from the gate code to the plumber, kept for the board's page.
    drawn = _structured(client, "draw_on_whiteboard", {"items": [
        {"kind": "frame", "x": -40, "y": -60, "w": 300, "h": 900, "text": "This week"},
        {"kind": "text", "x": -40, "y": 860, "text": "By Ada", "color": "violet"},
        {"kind": "arrow", "from": {"note_id": gate.id}, "to": {"note_id": added["id"]}, "text": "then"},
    ]})["drawn"]
    assert [(shape["kind"], shape.get("text"), shape["added_by"]) for shape in drawn] == [
        ("frame", "This week", "Ada"), ("text", "By Ada", "Ada"), ("arrow", "then", "Ada"),
    ]
    assert (drawn[2]["from"], drawn[2]["to"]) == ({"note_id": gate.id}, {"note_id": added["id"]})
    kept = store.board_drawing()
    assert {record["id"] for record in kept.records} >= {shape["id"] for shape in drawn}
    assert kept.tldraw_schema == {"schemaVersion": 2, "sequences": {}}
    assert [shape["id"] for shape in _structured(client, "get_board", {})["drawn"]].count(drawn[2]["id"]) == 1

    # Erasing the frame leaves the notes and the rest; deleting the plumber unties the arrow.
    assert _structured(client, "erase_from_whiteboard", {"shape_ids": [drawn[0]["id"]]}) == {"erased": [drawn[0]["id"]]}
    assert _structured(client, "delete_sticky_note", {"note_id": added["id"]}) == {"deleted": added["id"]}
    board = _structured(client, "get_board", {})
    assert [note["id"] for note in board["notes"]] == [gate.id]
    arrow = next(shape for shape in board["drawn"] if shape["id"] == drawn[2]["id"])
    assert arrow["from"] == {"note_id": gate.id} and "note_id" not in arrow["to"]
    assert {shape["id"] for shape in board["drawn"]} == {"shape:owners", drawn[1]["id"], drawn[2]["id"]}


def test_an_agent_reads_and_picks_the_colours_of_notes(client: FlaskClient, store: TodoStore) -> None:
    store.add_note("Gate code 4412", "typed", "You", color="green")

    added = _structured(client, "add_sticky_note", {"text": "Plumber Tuesday", "color": "orange"})
    plain = _structured(client, "add_sticky_note", {"text": "Bins out"})
    recoloured = _structured(client, "edit_sticky_note", {"note_id": plain["id"], "color": "blue"})

    assert (added["color"], plain["color"], recoloured["color"], recoloured["text"]) == ("orange", "yellow", "blue", "Bins out")
    assert [(note["text"], note["color"]) for note in _structured(client, "get_board", {})["notes"]] == [
        ("Gate code 4412", "green"),
        ("Plumber Tuesday", "orange"),
        ("Bins out", "blue"),
    ]
    assert "color must be one of yellow, orange" in _tool_error(client, "add_sticky_note", {"text": "Hi", "color": "teal"})
    assert "color must be one of" in _tool_error(client, "edit_sticky_note", {"note_id": plain["id"], "color": 3})


def test_an_agent_works_on_a_tasks_own_board_apart_from_the_shared_one(client: FlaskClient, store: TodoStore) -> None:
    task = _structured(client, "add_task", {"title": "Plan the garden", "board": "both"})
    store.add_note("Gate code 4412", "typed", "You")

    note = _structured(client, "add_sticky_note", {"text": "Tomatoes", "task_id": task["id"]})
    drawn = _structured(client, "draw_on_whiteboard", {"task_id": task["id"], "items": [
        {"kind": "frame", "x": -20, "y": -40, "w": 300, "h": 300, "text": "Bed one"},
        {"kind": "arrow", "from": {"note_id": note["id"]}, "to": {"x": 600, "y": 0}},
    ]})["drawn"]

    board = _structured(client, "get_board", {"task_id": task["id"]})
    assert (task["board"], [n["text"] for n in board["notes"]]) == ("both", ["Tomatoes"])
    assert {shape["id"] for shape in board["drawn"]} == {shape["id"] for shape in drawn}
    shared = _structured(client, "get_board", {})
    assert ([n["text"] for n in shared["notes"]], shared["drawn"]) == (["Gate code 4412"], [])
    # A shared note cannot be tied to on the task's board.
    refused = _call(client, "draw_on_whiteboard", {"task_id": task["id"], "items": [
        {"kind": "arrow", "from": {"note_id": shared["notes"][0]["id"]}, "to": {"x": 0, "y": 0}},
    ]})
    assert refused["isError"] is True
    assert _structured(client, "erase_from_whiteboard", {"task_id": task["id"], "shape_ids": [drawn[0]["id"]]}) == {"erased": [drawn[0]["id"]]}


def test_agents_use_only_the_parts_of_a_board_the_owner_lets_them(client: FlaskClient, store: TodoStore) -> None:
    note = store.add_note("Gate code 4412", "typed", "You")
    stickies_only = store.create_task("Packing", "", False, "typed", "You", board="stickies")
    store.edit_settings(SettingsEdit(agents_on_stickies=False))

    # The shared board shows its whiteboard but not its notes, which are closed to agents.
    board = _structured(client, "get_board", {})
    assert (board["notes"], board["shown"]) == ([], ["whiteboard"])
    for tool, arguments in [
        ("add_sticky_note", {"text": "Hi"}),
        ("edit_sticky_note", {"note_id": note.id, "text": "Changed"}),
        ("delete_sticky_note", {"note_id": note.id}),
    ]:
        assert _tool_error(client, tool, arguments) == "The owner has not let agents use the sticky notes on the board of the project “home”."
    store.edit_settings(SettingsEdit(agents_on_whiteboard=False))
    assert _tool_error(client, "get_board", {}) == "The owner has not let agents use the sticky notes on the board of the project “home”."
    assert _tool_error(client, "draw_on_whiteboard", {"items": [{"kind": "text", "x": 0, "y": 0, "text": "x"}]}) == (
        "The owner has not let agents use the whiteboard on the board of the project “home”."
    )

    # A task's own board has only the parts it was given, each closed to agents as the task says.
    assert _tool_error(client, "draw_on_whiteboard", {"task_id": stickies_only.id, "items": [{"kind": "text", "x": 0, "y": 0, "text": "x"}]}) == (
        f"Task {stickies_only.id} has no whiteboard of its own."
    )
    assert _structured(client, "add_sticky_note", {"text": "Socks", "task_id": stickies_only.id})["task_id"] == stickies_only.id
    store.edit_task(stickies_only.id, TaskEdit(agents_on_stickies=False))
    assert _tool_error(client, "get_board", {"task_id": stickies_only.id}) == (
        f"The owner has not let agents use the sticky notes on task {stickies_only.id}'s board."
    )
    assert store.get_note(note.id).text == "Gate code 4412"


def test_an_agent_lists_projects_and_works_within_one(client: FlaskClient, store: TodoStore) -> None:
    japan = store.create_project("Japan", "red", "plane", ["travel"])
    home_task = _add(store, "Book the dentist")

    projects = _structured(client, "list_projects", {})["projects"]
    assert [(project["name"], project["is_default"], project["labels"]) for project in projects] == [("home", True, []), ("Japan", False, ["travel"])]

    added = _structured(client, "add_task", {"title": "Book the ryokan", "project_id": japan.id})
    assert (added["project_id"], added["project_name"]) == (japan.id, "Japan")
    listing = _structured(client, "create_list", {"title": "Packing", "items": ["Socks"], "made_for_task_id": added["id"]})
    assert listing["project_id"] == japan.id
    assert [task["id"] for task in _structured(client, "list_tasks", {"project_id": japan.id})["tasks"]] == [added["id"], listing["id"], listing["items"][0]["id"]]
    assert [task["id"] for task in _structured(client, "list_tasks", {"project_id": store.default_project_id})["tasks"]] == [home_task]
    by_name = _structured(client, "add_to_list", {"list_name": "the packing list", "items": ["Charger"], "project_id": japan.id})
    assert (by_name["id"], [item["title"] for item in by_name["items"]]) == (listing["id"], ["Socks", "Charger"])

    note = _structured(client, "add_sticky_note", {"text": "Onsen", "project_id": japan.id})
    board = _structured(client, "get_board", {"project_id": japan.id})
    assert (board["project_id"], [entry["id"] for entry in board["notes"]]) == (japan.id, [note["id"]])
    assert _structured(client, "get_board", {})["notes"] == []
    drawn = _structured(client, "draw_on_whiteboard", {"project_id": japan.id, "items": [{"kind": "text", "x": 0, "y": 0, "text": "Kyoto"}]})["drawn"]
    assert [entry["id"] for entry in _structured(client, "get_board", {"project_id": japan.id})["drawn"]] == [drawn[0]["id"]]
    assert _structured(client, "get_board", {})["drawn"] == []

    # A project closed to agents is left out of everything, and every tool on it says so.
    store.edit_project(japan.id, ProjectEdit(agents_may_connect=False))
    assert [project["name"] for project in _structured(client, "list_projects", {})["projects"]] == ["home"]
    assert [task["id"] for task in _structured(client, "list_tasks", {"status": "all"})["tasks"]] == [home_task]
    assert [task["id"] for task in _structured(client, "get_work", {})["available"]] == [home_task]
    kept_out = "The owner has not let agents into the project “Japan”."
    assert _tool_error(client, "get_task", {"task_id": added["id"]}) == kept_out
    assert _tool_error(client, "claim_task", {"task_id": added["id"]}) == kept_out
    assert _tool_error(client, "get_board", {"project_id": japan.id}) == kept_out
    assert _tool_error(client, "add_sticky_note", {"text": "Hi", "project_id": japan.id}) == kept_out
    assert _tool_error(client, "edit_sticky_note", {"note_id": note["id"], "text": "Hi"}) == kept_out
    assert _tool_error(client, "list_tasks", {"project_id": japan.id}) == f"The owner has not let agents into project {japan.id}."
    assert _tool_error(client, "list_tasks", {"project_id": 999}) == "There is no project 999."


def test_an_agent_adds_a_task_for_a_time_in_words_and_is_told_when_it_cannot_read_them(client: FlaskClient, store: TodoStore) -> None:
    added = _structured(client, "add_task", {"title": "Call the restaurant", "when": "tomorrow at 5"})
    assert (added["due_date"], added["due_time"], added["due_kind"], added["remind_minutes_before"]) == ("2026-11-09", "17:00", "on", 0)
    assert "could not read a day or time in \"someday\"" in _tool_error(client, "add_task", {"title": "Paint", "when": "someday"})
    # One for a day still ahead is not offered to agents until then.
    store.edit_task(added["id"], TaskEdit(for_agents=True))
    assert _structured(client, "get_work", {})["available"] == []


def test_an_agent_changes_a_named_group_in_place_redraws_part_of_it_and_names_groups_of_its_own(
    client: FlaskClient, store: TodoStore
) -> None:
    # The owner's "stories" group: three circles in a group on the Feed screen, and an arrow tied to the first.
    def circle(n: int) -> dict[str, Any]:
        return {"id": f"shape:c{n}", "typeName": "shape", "type": "geo", "x": n * 60, "y": 0, "parentId": "shape:stories",
                "index": f"a{n + 1}", "meta": {}, "props": {"geo": "ellipse", "w": 50, "h": 50, "color": "violet",
                "labelColor": "violet", "fill": "none", "size": "m", "richText": {"type": "doc", "content": []}}}
    feed = {"id": "shape:feed", "typeName": "shape", "type": "frame", "x": 1000, "y": 0, "parentId": "page:page", "index": "a1",
            "meta": {}, "props": {"w": 400, "h": 800, "name": "Feed", "color": "black"}}
    stories = {"id": "shape:stories", "typeName": "shape", "type": "group", "x": 20, "y": 40, "parentId": "shape:feed",
               "index": "a2", "props": {}, "meta": {"mlemGroup": {"name": "stories", "note": "", "made": True}}}
    arrow = {"id": "shape:pointer", "typeName": "shape", "type": "arrow", "x": 0, "y": 900, "parentId": "page:page",
             "index": "a7", "meta": {}, "props": {"color": "black", "start": {"x": 0, "y": 0}, "end": {"x": 1, "y": 1}}}
    tie = {"id": "binding:tie", "typeName": "binding", "type": "arrow", "fromId": "shape:pointer", "toId": "shape:c0",
           "props": {"terminal": "end"}, "meta": {}}
    store.save_board_drawing([feed, stories, circle(0), circle(1), circle(2), arrow, tie], [], {"schemaVersion": 2, "sequences": {}}, by=OWNER_AUTHOR)

    def group_on_board() -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
        drawn = {shape["id"]: shape for shape in _structured(client, "get_board", {})["drawn"]}
        holder = next(shape for shape in drawn.values() if shape.get("group_name") == "stories")
        return holder, drawn

    # "Make the circles in the stories group red triangles": changed in place through the group, ids and group kept.
    changed = _structured(client, "change_on_whiteboard", {"items": [{"shape_id": "shape:stories", "kind": "triangle", "color": "red"}]})
    assert sorted((shape["id"], shape["kind"], shape["color"]) for shape in changed["changed"]) == [
        ("shape:c0", "triangle", "red"), ("shape:c1", "triangle", "red"), ("shape:c2", "triangle", "red"),
    ]
    holder, drawn = group_on_board()
    assert (holder["id"], holder["members"]) == ("shape:stories", ["shape:c0", "shape:c1", "shape:c2"])
    assert drawn["shape:c0"]["x"] == 1020

    # A shape's words, size and place change too; what it has no part for is refused, and nothing changes.
    moved = _structured(client, "change_on_whiteboard", {"items": [{"shape_id": "shape:c2", "x": 1200, "y": 300, "w": 80}]})["changed"]
    assert (moved[0]["x"], moved[0]["y"], moved[0]["w"]) == (1200, 300, 80)
    assert "has no fill" in _tool_error(client, "change_on_whiteboard", {"items": [{"shape_id": "shape:feed", "fill": "solid"}]})
    assert "change it with edit_sticky_note" in _tool_error(client, "change_on_whiteboard", {"items": [{"shape_id": "shape:note-1", "color": "red"}]})

    # Two triangles redrawn as stars in their place: the stars join the group, and the arrow moves to the first star.
    stars = _structured(client, "draw_on_whiteboard", {"replaces": ["shape:c0", "shape:c1"], "items": [
        {"kind": "star", "x": 1020, "y": 40, "w": 50, "h": 50}, {"kind": "star", "x": 1080, "y": 40, "w": 50, "h": 50},
    ]})
    star_ids = [shape["id"] for shape in stars["drawn"]]
    assert sorted(stars["erased"]) == ["shape:c0", "shape:c1"]
    assert (stars["group"]["group_name"], sorted(stars["group"]["members"])) == ("stories", sorted([*star_ids, "shape:c2"]))
    holder, drawn = group_on_board()
    assert drawn["shape:pointer"]["to"] == {"shape_id": star_ids[0]}
    assert "shape:c0" not in drawn

    # Erasing all but one: the last shape carries the group's name; erasing it too ends the group, and the answer says so.
    erased = _structured(client, "erase_from_whiteboard", {"shape_ids": star_ids})
    assert "groups_ended" not in erased
    holder, drawn = group_on_board()
    assert (holder["id"], "members" not in holder, "shape:stories" in drawn) == ("shape:c2", True, False)
    assert _structured(client, "erase_from_whiteboard", {"shape_ids": ["shape:c2"]})["groups_ended"] == ["stories"]

    # The agent groups as it draws, then adds to the group, renames it and rewrites its note.
    made = _structured(client, "draw_on_whiteboard", {"group": "Like row", "group_note": "Hearts to like", "items": [
        {"kind": "heart", "x": 1020, "y": 600, "w": 40, "h": 40}, {"kind": "heart", "x": 1080, "y": 600, "w": 40, "h": 40},
        {"kind": "arrow", "from": {"item": 0}, "to": {"x": 0, "y": 0}},
    ]})
    hearts = [shape["id"] for shape in made["drawn"][:2]]
    assert (made["group"]["group_name"], made["group"]["group_note"], sorted(made["group"]["members"])) == ("Like row", "Hearts to like", sorted(hearts))
    assert made["drawn"][0]["x"] == 1020
    extra = _structured(client, "draw_on_whiteboard", {"items": [{"kind": "rectangle", "x": 1140, "y": 600, "w": 40, "h": 40}]})["drawn"][0]
    renamed = _structured(client, "group_on_whiteboard", {"name": "like row", "shape_ids": [extra["id"]], "rename_to": "Actions", "note": "Like and save"})["group"]
    assert (renamed["group_name"], renamed["group_note"], sorted(renamed["members"])) == ("Actions", "Like and save", sorted([*hearts, extra["id"]]))
    assert 'There is no group named "Nope"' in _tool_error(client, "group_on_whiteboard", {"name": "Nope"})
    assert "sticky notes cannot go in a group" in _tool_error(client, "group_on_whiteboard", {"name": "N", "shape_ids": ["shape:note-1"]})
