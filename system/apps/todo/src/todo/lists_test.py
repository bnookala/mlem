"""Lists: a list's items are tasks of their own, the list carries instructions for agents, "add eggs to the shopping
list" finds the list by its name, Claude's say on who a new list is for, and agents making and adding to lists (over
the store, the API, the MCP server, and a stand-in for Claude)."""

import json
from typing import Any

import pytest
from flask.testing import FlaskClient

from todo import lists
from todo.claude_p import ClaudeCLIError, ClaudeResult, Usage
from todo.lists import (
    DECIDE_MODEL,
    DECIDE_SYSTEM_PROMPT,
    ListDecideError,
    ListDecider,
    decide_for_agents,
    decide_prompt,
    parse_add_to_list,
    parse_decide_answer,
    split_items,
)
from todo.models import TaskDetail, TaskEdit
from todo.store import (
    Actor,
    SplitTask,
    TaskConflictError,
    TodoStore,
    list_name_key,
    list_title_from_name,
)
from todo.testing import agent_identity
from todo.voice import parse_split_answer

ADA = Actor(kind="agent", name="Ada", agent_id="agent-ada")
ADA_KEY = agent_identity("agent-ada", "Ada")


def _list(
    store: TodoStore, title: str = "Shopping list", items: tuple[str, ...] = ("Eggs", "Milk"), **extra: Any
) -> TaskDetail:
    options: dict[str, Any] = {"notes": "", "for_agents": False, "source": "typed", "added_by": "You"} | extra
    return store.create_list(title=title, items=list(items), **options)


def _json(response: Any) -> Any:
    return json.loads(response.get_data(as_text=True))


# -- names -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "key"),
    [
        ("the Shopping List", "shopping"),
        ("my  shopping list.", "shopping"),
        ("Groceries", "groceries"),
        ("our list", ""),
    ],
)
def test_a_lists_name_is_matched_without_the_my_or_list_around_it(name: str, key: str) -> None:
    assert list_name_key(name) == key


def test_a_list_made_from_a_name_is_titled_as_a_list() -> None:
    assert list_title_from_name("the wedding guest list") == "Wedding guest list"
    assert list_title_from_name("groceries") == "Groceries list"


@pytest.mark.parametrize(
    ("text", "items", "name"),
    [
        ("add eggs to the shopping list", ["Eggs"], "the shopping list"),
        ("Add eggs, milk and bread to my Shopping List.", ["Eggs", "Milk", "Bread"], "my Shopping List"),
        ("put sunscreen on the packing list", ["Sunscreen"], "the packing list"),
        ("add oat milk to groceries", ["Oat milk"], "groceries"),
    ],
)
def test_add_to_a_list_reads_the_items_and_the_list(text: str, items: list[str], name: str) -> None:
    asked = parse_add_to_list(text, lambda candidate: list_name_key(candidate) == "groceries")

    assert asked is not None
    assert (asked.items, asked.list_name) == (items, name)


@pytest.mark.parametrize(
    "text", ["add a lock to the shed door", "Book the dentist", "add to the list", "put the kettle on"]
)
def test_text_that_does_not_name_a_list_stays_a_task(text: str) -> None:
    assert parse_add_to_list(text, lambda candidate: False) is None


def test_items_split_on_commas_and_and() -> None:
    assert split_items("eggs, milk & bread; jam and butter") == ["Eggs", "Milk", "Bread", "Jam", "Butter"]


# -- the list and its items ----------------------------------------------------


def test_a_lists_items_are_tasks_in_order_that_take_the_lists_say_on_agents(store: TodoStore) -> None:
    listing = _list(store, items=("Eggs", "Milk", "Bread"))

    assert (listing.kind, listing.items_total, listing.items_done, listing.status) == ("list", 3, 0, "open")
    assert [(item.title, item.list_id, item.list_title, item.for_agents) for item in listing.items] == [
        ("Eggs", listing.id, "Shopping list", False),
        ("Milk", listing.id, "Shopping list", False),
        ("Bread", listing.id, "Shopping list", False),
    ]
    detail = store.get_task(listing.items[1].id)
    assert detail.on_list is not None
    assert (detail.on_list.title, detail.on_list.position, detail.on_list.items_total) == ("Shopping list", 2, 3)


def test_a_list_is_done_once_every_item_is_and_open_again_with_a_new_item(store: TodoStore) -> None:
    listing = _list(store)
    for item in listing.items:
        store.edit_task(item.id, TaskEdit(status="done"))
    assert store.get_task(listing.id).status == "done"

    store.add_items(listing.id, ["Bread"], "typed", "You")

    done_then_open = store.get_task(listing.id)
    assert (done_then_open.status, done_then_open.items_done, done_then_open.items_total) == ("open", 2, 3)


def test_an_agent_finishing_the_last_item_says_so_on_the_list_and_alerts_once_for_it(store: TodoStore) -> None:
    listing = _list(store, title="Compare lodges", items=("Find lodges", "Check food"), for_agents=True)
    first, second = listing.items
    store.claim(first.id, ADA)
    store.ask_question(first.id, ADA, "Include Mammoth?")
    store.reply(first.id, "Yes")
    store.complete(first.id, ADA, "Found 4.")
    store.claim(second.id, ADA)
    store.complete(second.id, ADA, "3 sell food.")

    done = store.get_task(listing.id)
    assert done.status == "done"
    assert [(event.kind, event.actor_name, event.text) for event in done.events] == [
        ("result", "Ada", "All 2 items are done.")
    ]
    assert [(alert.kind, alert.task_title) for alert in store.alerts_after(0, 50)] == [
        ("question", "Find lodges (Compare lodges)"),
        ("result", "Compare lodges"),
    ]


def test_a_list_shows_what_its_items_need_and_cannot_be_claimed_itself(store: TodoStore) -> None:
    listing = _list(store, title="Compare lodges", items=("Find lodges", "Check food"), for_agents=True)
    store.claim(listing.items[0].id, ADA)
    assert store.get_task(listing.id).status == "working"
    store.ask_question(listing.items[0].id, ADA, "Which month?")
    assert store.get_task(listing.id).status == "waiting"

    with pytest.raises(TaskConflictError, match="This is a list"):
        store.claim(listing.id, ADA)
    assert [task.title for task in store.work_for(ADA).available] == ["Check food"]


def test_turning_agents_off_a_list_applies_to_its_items_and_takes_back_a_held_one(store: TodoStore) -> None:
    listing = _list(store, items=("Find lodges", "Check food"), for_agents=True)
    store.claim(listing.items[0].id, ADA)

    store.edit_task(listing.id, TaskEdit(for_agents=False))

    off = store.get_task(listing.id)
    assert [(item.for_agents, item.status, item.agent_name) for item in off.items] == [
        (False, "open", None),
        (False, "open", None),
    ]
    assert store.get_task(listing.items[0].id).events[-1].text == "You took this back from Ada."
    assert store.work_for(ADA).available == []


def test_marking_a_list_done_marks_its_items_done(store: TodoStore) -> None:
    listing = _list(store)

    store.edit_task(listing.id, TaskEdit(status="done"))

    assert [item.status for item in store.get_task(listing.id).items] == ["done", "done"]


def test_a_task_becomes_a_list_and_a_list_a_task_whose_items_stay_as_tasks(store: TodoStore) -> None:
    task = store.create_task("Plan the trip", "Instructions: in order.", True, "typed", "You")
    as_list = store.edit_task(task.id, TaskEdit(kind="list"))
    assert (as_list.kind, as_list.notes) == ("list", "Instructions: in order.")
    store.add_items(task.id, ["Book flights"], "typed", "You")

    back = store.edit_task(task.id, TaskEdit(kind="task"))

    assert (back.kind, back.items) == ("task", [])
    (flights,) = [other for other in store.list_tasks() if other.title == "Book flights"]
    assert (flights.list_id, flights.labels) == (None, None)


def test_an_item_cannot_become_a_list_and_a_held_task_waits_to_be_taken_back(store: TodoStore) -> None:
    listing = _list(store)
    with pytest.raises(TaskConflictError, match="cannot become a list"):
        store.edit_task(listing.items[0].id, TaskEdit(kind="list"))
    held = store.create_task("Renew the car", "", True, "typed", "You")
    store.claim(held.id, ADA)
    with pytest.raises(TaskConflictError, match="take it back"):
        store.edit_task(held.id, TaskEdit(kind="list"))


def test_deleting_a_list_takes_its_items_and_deleting_the_last_open_item_finishes_it(store: TodoStore) -> None:
    listing = _list(store)
    store.edit_task(listing.items[0].id, TaskEdit(status="done"))
    store.delete_task(listing.items[1].id)
    assert store.get_task(listing.id).status == "done"

    store.delete_task(listing.id)

    assert store.list_tasks() == []


def test_items_carry_no_labels_of_their_own_so_claude_labels_only_the_list(store: TodoStore) -> None:
    listing = _list(store)

    assert [task.id for task in store.unlabelled_tasks(10)] == [listing.id]


# -- finding a list by name ------------------------------------------------------


def test_add_to_a_named_list_finds_it_by_name_or_makes_it(store: TodoStore) -> None:
    listing = _list(store, title="Weekly groceries")

    found, items, is_new = store.add_to_named_list("the groceries list", ["Bread"], "typed", "You")
    assert (found.id, [item.title for item in items], is_new) == (listing.id, ["Bread"], False)

    made, _, is_new = store.add_to_named_list("the packing list", ["Socks"], "typed", "You")
    assert (made.title, is_new, [item.title for item in made.items]) == ("Packing list", True, ["Socks"])


def test_an_open_list_is_found_before_a_done_one_of_the_same_name(store: TodoStore) -> None:
    old = _list(store, items=("Eggs",))
    store.edit_task(old.id, TaskEdit(status="done"))
    new = _list(store, items=("Milk",))

    found = store.find_list("shopping")

    assert found is not None and found.id == new.id


# -- Claude's say on who a list is for -----------------------------------------


def test_a_list_the_owner_makes_waits_on_claudes_say_and_the_owners_choice_wins(store: TodoStore) -> None:
    undecided = _list(store, title="Compare lodges", items=("Find lodges",), is_decided=False)
    chosen = _list(store, title="Chores", items=("Laundry",), is_decided=False)
    store.edit_task(chosen.id, TaskEdit(for_agents=False))
    assert [listing.id for listing in store.undecided_lists(10)] == [undecided.id]

    ListDecider(store, lambda listing: (True, "Reads like research.")).decide_once()

    decided = store.get_task(undecided.id)
    assert (decided.for_agents, decided.agents_reason, decided.items[0].for_agents) == (
        True,
        "Reads like research.",
        True,
    )
    store.record_agents_decision(chosen.id, True, "Too late")
    assert store.get_task(chosen.id).for_agents is False


def test_claude_is_asked_about_the_lists_name_instructions_and_items(
    store: TodoStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    listing = _list(store, title="Compare lodges", items=("Find lodges",), notes="In order.")
    asked: dict[str, Any] = {}

    def complete(prompt: str, *, system: str, model: str) -> ClaudeResult:
        asked.update(prompt=prompt, system=system, model=model)
        return ClaudeResult(
            text='{"for_agents": true, "why": "Research."}', cost_usd=0.001, usage=Usage(10, 20), raw={}
        )

    monkeypatch.setattr(lists, "claude_p_completion", complete)

    assert decide_for_agents(listing) == (True, "Research.")
    assert (asked["system"], asked["model"]) == (DECIDE_SYSTEM_PROMPT, DECIDE_MODEL)
    assert json.loads(decide_prompt(listing)) == {
        "list": "Compare lodges",
        "instructions": "In order.",
        "items": ["Find lodges"],
    }


def test_an_unusable_answer_or_claude_out_of_reach_is_a_decide_error(
    store: TodoStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(ListDecideError, match="not the expected JSON"):
        parse_decide_answer("yes")

    def complete(prompt: str, *, system: str, model: str) -> ClaudeResult:
        raise ClaudeCLIError("no credentials")

    monkeypatch.setattr(lists, "claude_p_completion", complete)
    with pytest.raises(ListDecideError, match="could not be reached"):
        decide_for_agents(_list(store))


# -- voice notes -----------------------------------------------------------------


def test_a_voice_note_that_adds_to_a_list_adds_items_there(store: TodoStore) -> None:
    text = "Add oat milk and bananas to the shopping list. Call the dentist."
    answer = json.dumps(
        {
            "tasks": [
                {
                    "title": "Oat milk",
                    "said": "Add oat milk and bananas to the shopping list",
                    "notes": "",
                    "list": "the shopping list",
                },
                {"title": "Bananas", "said": "", "notes": "", "list": "the shopping list"},
                {"title": "Call the dentist", "said": "Call the dentist.", "notes": ""},
            ]
        }
    )
    split = parse_split_answer(text, answer)
    assert [entry.list_name for entry in split] == ["the shopping list", "the shopping list", None]
    note, _ = store.add_voice_note(text=text, device="Mac", heard_at=None, submitted_by="mlem", raw={})

    tasks = store.record_split(note.id, "split", "", split, "Voice on Mac")

    assert [(task.title, task.list_title, task.voice_note_id) for task in tasks] == [
        ("Oat milk", "Shopping list", note.id),
        ("Bananas", "Shopping list", note.id),
        ("Call the dentist", None, note.id),
    ]
    assert [listing.id for listing in store.undecided_lists(10)] == [tasks[0].list_id]


def test_a_split_entry_without_a_list_is_a_task() -> None:
    assert SplitTask(title="Call the dentist", said=None, notes="").list_name is None


# -- the API ---------------------------------------------------------------------


def test_the_add_box_adds_to_a_list_by_name_makes_a_list_or_adds_a_task(client: FlaskClient) -> None:
    made = _json(client.post("/api/quick-add", json={"text": "add eggs and milk to the shopping list"}))
    assert (made["made_list"], made["added_to"]["title"], [item["title"] for item in made["items"]]) == (
        True,
        "Shopping list",
        ["Eggs", "Milk"],
    )
    again = _json(client.post("/api/quick-add", json={"text": "Add bread to my Shopping List"}))
    assert (again["made_list"], again["added_to"]["id"], again["added_to"]["items_total"]) == (
        False,
        made["added_to"]["id"],
        3,
    )

    task = _json(client.post("/api/quick-add", json={"text": "add a lock to the shed door"}))
    assert (task["task"]["kind"], task["task"]["title"], task["task"]["for_agents"], task["added_to"]) == (
        "task",
        "add a lock to the shed door",
        False,
        None,
    )
    named = _json(client.post("/api/quick-add", json={"text": "Packing for Yellowstone", "kind": "list"}))
    assert (named["task"]["kind"], named["task"]["for_agents"], named["made_list"]) == ("list", False, True)


def test_an_agent_makes_a_list_for_a_task_and_adds_items_to_it(client: FlaskClient) -> None:
    plan = _json(client.post("/api/tasks", json={"title": "Plan Saturday's dinner"}))["id"]
    response = client.post(
        "/api/tasks",
        json={"title": "Dinner shopping", "kind": "list", "items": ["Salmon", "Lemons"], "made_for_task_id": plan},
        headers=ADA_KEY,
    )
    assert response.status_code == 201
    listing = _json(response)
    assert (listing["kind"], listing["for_agents"], listing["made_for_task_id"], listing["added_by"]) == (
        "list",
        False,
        plan,
        "Ada",
    )

    added = client.post(f"/api/tasks/{listing['id']}/items", json={"items": ["Dill"]}, headers=ADA_KEY)
    assert [item["title"] for item in _json(added)["items"]] == ["Salmon", "Lemons", "Dill"]
    item = client.post("/api/tasks", json={"title": "Capers", "list_id": listing["id"]})
    assert (_json(item)["list_id"], _json(item)["for_agents"]) == (listing["id"], False)
    assert (
        client.post("/api/tasks", json={"title": "Nested", "kind": "list", "list_id": listing["id"]}).status_code
        == 400
    )
    assert client.post("/api/tasks", json={"title": "Task", "items": ["x"]}).status_code == 400


def test_agents_make_and_add_to_lists_over_mcp(client: FlaskClient) -> None:
    def call(name: str, arguments: dict[str, Any]) -> Any:
        message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}}
        return _json(client.post("/mcp", json=message, headers=ADA_KEY))["result"]

    made = call(
        "create_list", {"title": "Dinner shopping", "items": ["Salmon", "Lemons"], "instructions": "Ask first."}
    )
    assert (made["structuredContent"]["notes"], made["structuredContent"]["for_agents"]) == ("Ask first.", False)
    added = call("add_to_list", {"list_name": "the dinner shopping list", "items": ["Dill"]})
    assert [item["title"] for item in added["structuredContent"]["items"]] == ["Salmon", "Lemons", "Dill"]
    refused = call("add_to_list", {"list_name": "groceries", "items": []})
    assert refused == {"content": [{"type": "text", "text": "items must hold between 1 and 100 entries"}], "isError": True}
