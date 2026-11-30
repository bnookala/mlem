"""A project as a whole, for etch's history: what a snapshot keeps, putting a project back to one, and copying one into
a new project, against a real SQLite file."""

import json

from todo.board import note_shape_id
from todo.models import OWNER_AUTHOR, TaskEdit
from todo.snapshots import renamed, unique_code
from todo.store import TodoStore


def _project_with_work(store: TodoStore) -> tuple[int, dict[str, int]]:
    """A project with a list and its item, a loose task blocked by the list, a note on its board, and a piece holding
    a box with an arrow from the box to the note."""
    project = store.create_project("Egg ratings").id
    listing = store.create_list("Groceries", "", ["Eggs"], for_agents=False, source="typed", added_by="You", project_id=project)
    item = listing.items[0].id
    loose = store.create_task("Decide who rates", "", False, "typed", "You", project_id=project).id
    store.add_blocker(loose, listing.id)
    note = store.add_note("Stars come from buyers", "typed", "You", project_id=project)
    frame = {"id": "shape:piece", "typeName": "shape", "type": "frame", "parentId": "page:page", "x": 0, "y": 0, "props": {"name": "Home"}}
    box = {"id": "shape:box", "typeName": "shape", "type": "geo", "parentId": "shape:piece", "x": 10, "y": 20, "meta": {"addedBy": "Claude"}}
    arrow = {"id": "shape:arrow", "typeName": "shape", "type": "arrow", "parentId": "page:page", "x": 0, "y": 0}
    ties = [
        {"id": "binding:start", "typeName": "binding", "type": "arrow", "fromId": "shape:arrow", "toId": "shape:box"},
        {"id": "binding:end", "typeName": "binding", "type": "arrow", "fromId": "shape:arrow", "toId": note_shape_id(note.id)},
    ]
    store.save_board_drawing([frame, box, arrow, *ties], [], {"schemaVersion": 2}, project_id=project, by=OWNER_AUTHOR)
    return project, {"list": listing.id, "item": item, "loose": loose, "note": note.id}


def test_a_snapshot_reads_the_same_until_something_in_the_project_changes(store: TodoStore) -> None:
    project, ids = _project_with_work(store)
    first = store.project_snapshot(project)

    store.mark_seen(ids["loose"])
    unchanged = store.project_snapshot(project)
    store.edit_task(ids["loose"], TaskEdit(title="Decide who rates the eggs"))
    changed = store.project_snapshot(project)

    assert unchanged == first
    assert changed != first
    assert [task["code"] for task in first["tasks"]] == ["EGRA-1", "EGRA-2", "EGRA-3"]
    assert {entry["id"] for entry in first["board"]["records"]} == {"shape:piece", "shape:box", "shape:arrow", "binding:start", "binding:end"}
    assert first["board"]["tldraw_schema"] == {"schemaVersion": 2}
    assert [edge["blocker_id"] for edge in next(t for t in first["tasks"] if t["id"] == ids["loose"])["blocked_by"]] == [ids["list"]]


def test_restoring_puts_tasks_notes_and_drawing_back_and_archives_what_was_made_since(store: TodoStore) -> None:
    project, ids = _project_with_work(store)
    snapshot = json.loads(json.dumps(store.project_snapshot(project)))
    newer = store.create_task("Made after the version", "", False, "typed", "You", project_id=project).id
    store.edit_task(ids["loose"], TaskEdit(status="done"))
    store.delete_task(ids["item"])
    store.save_board_drawing([], ["shape:box"], None, project_id=project, by=OWNER_AUTHOR)
    store.delete_note(ids["note"])

    result = store.restore_project(project, snapshot, "Nov 23, 3:20 PM")
    after = store.project_snapshot(project)

    def kept(found: dict) -> list:
        return [{k: v for k, v in task.items() if k not in ("events", "project_id")} for task in found["tasks"]]

    assert kept(after) == kept(snapshot)
    assert after["notes"] == snapshot["notes"]
    assert after["board"]["records"] == snapshot["board"]["records"]
    archived = store.get_task(newer)
    assert archived.project_id == result["archive_project_id"]
    assert result["archived"] == [{"id": newer, "title": "Made after the version", "was": "EGRA-4"}]
    assert "It was EGRA-4" in archived.events[-1].text
    # The item deleted since is made again with its number.
    assert store.get_task(ids["item"]).code == "EGRA-2"


def test_a_fork_is_a_new_project_with_its_own_code_ids_and_references(store: TodoStore) -> None:
    project, ids = _project_with_work(store)
    snapshot = store.project_snapshot(project)

    forked = store.fork_project("Egg ratings (fork)", snapshot, "Nov 23, 3:20 PM")
    copy = store.project_snapshot(forked["project"].id)

    assert forked["project"].code not in {"EGRA"}
    # Each task keeps its number (lists and loose tasks are made before the items on lists).
    assert sorted(task["code"].split("-")[1] for task in copy["tasks"]) == ["1", "2", "3"]
    assert {forked["task_ids"][task["id"]]: task["number"] for task in snapshot["tasks"]} == {
        task["id"]: task["number"] for task in copy["tasks"]
    }
    assert not {task["id"] for task in copy["tasks"]} & {task["id"] for task in snapshot["tasks"]}
    records = {entry["id"]: entry["record"] for entry in copy["board"]["records"]}
    assert not set(records) & {entry["id"] for entry in snapshot["board"]["records"]}
    box = records[forked["shape_ids"]["shape:box"]]
    assert box["parentId"] == forked["shape_ids"]["shape:piece"]
    end = records[forked["shape_ids"]["binding:end"]]
    assert end["toId"] == note_shape_id(forked["note_ids"][ids["note"]])
    item = next(task for task in copy["tasks"] if task["kind"] == "task" and task["list_id"] is not None)
    assert item["list_id"] == forked["task_ids"][ids["list"]]
    loose = next(task for task in copy["tasks"] if task["id"] == forked["task_ids"][ids["loose"]])
    assert [edge["blocker_id"] for edge in loose["blocked_by"]] == [forked["task_ids"][ids["list"]]]
    # Claude does not shorten the copies' titles again.
    assert not {task.id for task in store.untitled_tasks(50)} & set(forked["task_ids"].values())
    # The original is untouched.
    assert store.project_snapshot(project) == snapshot


def test_renamed_replaces_ids_wherever_a_record_names_them() -> None:
    record = {"id": "shape:a", "parentId": "shape:f", "props": {"assetId": "asset:p", "text": "shape:a is fine"}, "list": ["shape:f"]}
    ids = {"shape:a": "shape:A", "shape:f": "shape:F", "asset:p": "asset:P"}
    assert renamed(record, ids) == {
        "id": "shape:A",
        "parentId": "shape:F",
        "props": {"assetId": "asset:P", "text": "shape:a is fine"},
        "list": ["shape:F"],
    }


def test_unique_code_keeps_a_free_code_and_numbers_a_taken_one() -> None:
    assert unique_code("EGFO", {"EGG"}) == "EGFO"
    assert unique_code("EGG", {"EGG"}) == "EGG2"
    assert unique_code("EGFO", {"EGFO", "EGF2"}) == "EGF3"
