"""The list's saved state: the task lifecycle, who may do what, the claim timeout, waiting for changes, and voice
notes, against a real SQLite file and a clock the test moves."""

import sqlite3
import threading
import time
from datetime import date, timedelta
from datetime import time as TimeOfDay
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from todo.board import (
    GAP,
    NOTE_HEIGHT,
    NOTE_WIDTH,
    SLOTS_PER_ROW,
    note_shape_id,
    overlaps,
)
from todo.models import (
    OWNER_AUTHOR,
    NoteEdit,
    ProjectEdit,
    SettingsEdit,
    TaskEdit,
    VoiceHelperReport,
    VoiceHelperState,
)
from todo.store import (
    CLAIM_TIMEOUT,
    ORPHANED_VOICE_NOTE_RETENTION,
    Actor,
    Due,
    NoteNotFoundError,
    ProjectNotFoundError,
    SplitTask,
    TaskConflictError,
    TaskNotFoundError,
    TodoStore,
    VoiceNoteNotFoundError,
    project_code,
)
from todo.testing import CLOCK_START, FakeClock

ADA = Actor(kind="agent", name="Ada", agent_id="agent-ada")
BOB = Actor(kind="agent", name="Bob", agent_id="agent-bob")


def _add(store: TodoStore, title: str = "Book the dentist", for_agents: bool = True) -> int:
    return store.create_task(title=title, notes="", for_agents=for_agents, source="typed", added_by="You").id


def _kinds(store: TodoStore, task_id: int) -> list[str]:
    return [event.kind for event in store.get_task(task_id).events]


# -- the lifecycle -------------------------------------------------------------


def test_a_new_task_is_open_for_agents_with_an_empty_thread(store: TodoStore) -> None:
    task = store.create_task(title="  Book the dentist  ", notes="Dr. Lee", for_agents=True, source="typed", added_by="You")

    detail = store.get_task(task.id)
    assert (detail.title, detail.notes, detail.status, detail.for_agents) == ("Book the dentist", "Dr. Lee", "open", True)
    assert (detail.source, detail.added_by, detail.agent_name, detail.result) == ("typed", "You", None, None)
    assert detail.events == []
    assert detail.created_at == detail.updated_at == CLOCK_START.isoformat(timespec="seconds")


def test_a_task_goes_from_claim_through_a_question_and_reply_to_done(store: TodoStore) -> None:
    task_id = _add(store)

    claimed = store.claim(task_id, ADA)
    assert (claimed.status, claimed.agent_id, claimed.agent_name) == ("working", "agent-ada", "Ada")

    asked = store.ask_question(task_id, ADA, "  Morning or afternoon?  ")
    assert asked.status == "waiting"
    assert asked.open_question == "Morning or afternoon?"
    assert asked.has_new_reply is False

    replied = store.reply(task_id, "Morning, before 10.")
    assert replied.status == "working"
    assert replied.open_question is None
    assert replied.has_new_reply is True

    updated = store.post_update(task_id, ADA, "Calling the office now.")
    assert updated.has_new_reply is False

    finished = store.complete(task_id, ADA, "Booked for Tuesday 9:00, confirmation 7781.")
    assert finished.status == "done"
    assert finished.result == "Booked for Tuesday 9:00, confirmation 7781."
    assert finished.done_at is not None
    # The agent stays named on a done task: the one that last had it.
    assert finished.agent_name == "Ada"
    assert [(event.actor, event.actor_name, event.kind, event.text) for event in finished.events] == [
        ("agent", "Ada", "claimed", ""),
        ("agent", "Ada", "question", "Morning or afternoon?"),
        ("you", "You", "reply", "Morning, before 10."),
        ("agent", "Ada", "update", "Calling the office now."),
        ("agent", "Ada", "result", "Booked for Tuesday 9:00, confirmation 7781."),
    ]


def test_asking_again_before_a_reply_keeps_the_task_waiting_on_the_newest_question(store: TodoStore) -> None:
    task_id = _add(store)
    store.claim(task_id, ADA)
    store.ask_question(task_id, ADA, "Which dentist?")

    again = store.ask_question(task_id, ADA, "Which dentist, Dr. Lee or Dr. Park?")

    assert again.status == "waiting"
    assert again.open_question == "Which dentist, Dr. Lee or Dr. Park?"


def test_claiming_again_is_a_no_op_for_the_holder_and_refused_for_anyone_else(store: TodoStore) -> None:
    task_id = _add(store)
    store.claim(task_id, ADA)

    again = store.claim(task_id, ADA)
    assert again.status == "working"
    assert _kinds(store, task_id) == ["claimed"]

    with pytest.raises(TaskConflictError, match="Ada already has this task"):
        store.claim(task_id, BOB)

    store.ask_question(task_id, ADA, "Which one?")
    assert store.claim(task_id, ADA).status == "waiting"
    with pytest.raises(TaskConflictError, match="Ada already has this task"):
        store.claim(task_id, BOB)


def test_a_task_kept_for_the_owner_or_done_cannot_be_claimed(store: TodoStore) -> None:
    kept = _add(store, "Call mum", for_agents=False)
    with pytest.raises(TaskConflictError, match="keeping this task for themself"):
        store.claim(kept, ADA)

    done = _add(store)
    store.edit_task(done, TaskEdit(status="done"))
    with pytest.raises(TaskConflictError, match="already done"):
        store.claim(done, ADA)


@pytest.mark.parametrize("action", ["update", "question", "complete", "release"])
def test_only_the_holder_may_work_a_task(store: TodoStore, action: str) -> None:
    def act(task_id: int, agent: Actor) -> None:
        if action == "update":
            store.post_update(task_id, agent, "progress")
        elif action == "question":
            store.ask_question(task_id, agent, "which?")
        elif action == "complete":
            store.complete(task_id, agent, "did it")
        else:
            store.release(task_id, agent, "cannot")

    unclaimed = _add(store)
    with pytest.raises(TaskConflictError, match="Claim this task before working on it"):
        act(unclaimed, ADA)

    held = _add(store)
    store.claim(held, ADA)
    with pytest.raises(TaskConflictError, match="Ada has this task, not you"):
        act(held, BOB)

    done = _add(store)
    store.claim(done, ADA)
    store.complete(done, ADA, "finished")
    with pytest.raises(TaskConflictError, match="already done"):
        act(done, ADA)


def test_releasing_puts_the_task_back_for_any_agent_with_the_reason_on_its_thread(store: TodoStore) -> None:
    task_id = _add(store)
    store.claim(task_id, ADA)

    released = store.release(task_id, ADA, "I have no access to the calendar.")

    assert (released.status, released.agent_id, released.agent_name) == ("open", None, None)
    assert released.events[-1].kind == "released"
    assert released.events[-1].text == "I have no access to the calendar."
    assert store.claim(task_id, BOB).agent_name == "Bob"


def test_unknown_tasks_are_not_found(store: TodoStore) -> None:
    for attempt in (
        lambda: store.get_task(999),
        lambda: store.claim(999, ADA),
        lambda: store.reply(999, "hi"),
        lambda: store.edit_task(999, TaskEdit(title="x")),
        lambda: store.delete_task(999),
    ):
        with pytest.raises(TaskNotFoundError, match="There is no task 999"):
            attempt()


# -- the owner's changes -----------------------------------------------------


def test_the_owner_marks_done_and_reopens_a_task(store: TodoStore) -> None:
    task_id = _add(store)
    store.claim(task_id, ADA)
    store.complete(task_id, ADA, "Booked.")

    reopened = store.edit_task(task_id, TaskEdit(status="open"))
    assert (reopened.status, reopened.result, reopened.done_at, reopened.agent_name) == ("open", None, None, None)
    assert reopened.events[-1].kind == "reopened"

    marked = store.edit_task(task_id, TaskEdit(status="done"))
    assert marked.status == "done"
    assert marked.done_at is not None
    assert (marked.events[-1].actor, marked.events[-1].kind) == ("you", "done")

    # Marking a done task done again changes nothing.
    assert _kinds(store, task_id).count("done") == 1
    store.edit_task(task_id, TaskEdit(status="done"))
    assert _kinds(store, task_id).count("done") == 1


def test_the_owner_marking_a_held_task_done_keeps_the_agent_named(store: TodoStore) -> None:
    task_id = _add(store)
    store.claim(task_id, ADA)

    marked = store.edit_task(task_id, TaskEdit(status="done"))

    assert (marked.status, marked.agent_name) == ("done", "Ada")
    with pytest.raises(TaskConflictError, match="already done"):
        store.post_update(task_id, ADA, "still going")


@pytest.mark.parametrize("edit", [TaskEdit(status="open"), TaskEdit(for_agents=False)], ids=["take-back", "agents-off"])
def test_the_owner_takes_a_held_task_back(store: TodoStore, edit: TaskEdit) -> None:
    task_id = _add(store)
    store.claim(task_id, ADA)
    store.ask_question(task_id, ADA, "Which one?")

    taken = store.edit_task(task_id, edit)

    assert (taken.status, taken.agent_id, taken.agent_name, taken.open_question) == ("open", None, None, None)
    assert (taken.events[-1].actor, taken.events[-1].kind) == ("you", "released")
    assert taken.events[-1].text == "You took this back from Ada."
    with pytest.raises(TaskConflictError, match="Claim this task before working on it"):
        store.post_update(task_id, ADA, "still going")


def test_turning_agents_off_an_open_task_leaves_its_thread_alone(store: TodoStore) -> None:
    task_id = _add(store)

    edited = store.edit_task(task_id, TaskEdit(title="  Call the dentist ", notes="Ask for Dr. Lee", for_agents=False))

    assert (edited.title, edited.notes, edited.for_agents, edited.status) == ("Call the dentist", "Ask for Dr. Lee", False, "open")
    assert edited.events == []
    assert store.work_for(ADA).available == []


def test_a_reply_on_a_task_nobody_holds_is_a_note_on_its_thread(store: TodoStore) -> None:
    task_id = _add(store)

    noted = store.reply(task_id, "  The office opens at 8.  ")

    assert noted.status == "open"
    assert noted.has_new_reply is False
    assert [(event.kind, event.text) for event in noted.events] == [("reply", "The office opens at 8.")]


def test_deleting_a_task_takes_its_thread_with_it(store: TodoStore, tmp_path: Path) -> None:
    task_id = _add(store)
    store.claim(task_id, ADA)
    store.post_update(task_id, ADA, "on it")

    store.delete_task(task_id)

    with pytest.raises(TaskNotFoundError):
        store.get_task(task_id)
    with sqlite3.connect(tmp_path / "store" / "todo.sqlite3") as db:
        assert db.execute("SELECT COUNT(*) FROM events WHERE task_id = ?", (task_id,)).fetchone() == (0,)


# -- the claim timeout -------------------------------------------------------


def test_a_quiet_holder_loses_the_task_after_an_hour(store: TodoStore, clock: FakeClock) -> None:
    task_id = _add(store)
    store.claim(task_id, ADA)

    clock.advance(CLAIM_TIMEOUT)
    assert store.get_task(task_id).status == "working"

    clock.advance(timedelta(seconds=1))
    expired = store.get_task(task_id)
    assert (expired.status, expired.agent_id, expired.agent_name) == ("open", None, None)
    assert (expired.events[-1].actor, expired.events[-1].kind) == ("system", "expired")
    assert expired.events[-1].text == "Ada went quiet for an hour, so this went back to open."
    assert store.claim(task_id, BOB).agent_name == "Bob"


def test_every_word_from_the_holder_restarts_the_hour(store: TodoStore, clock: FakeClock) -> None:
    task_id = _add(store)
    store.claim(task_id, ADA)
    clock.advance(timedelta(minutes=50))
    store.post_update(task_id, ADA, "still on it")

    clock.advance(timedelta(minutes=50))
    assert store.get_task(task_id).status == "working"

    clock.advance(timedelta(minutes=11))
    assert store.get_task(task_id).status == "open"


def test_a_task_waiting_on_the_owner_never_times_out(store: TodoStore, clock: FakeClock) -> None:
    task_id = _add(store)
    store.claim(task_id, ADA)
    store.ask_question(task_id, ADA, "Which one?")

    clock.advance(timedelta(days=3))

    waiting = store.get_task(task_id)
    assert (waiting.status, waiting.agent_name) == ("waiting", "Ada")
    assert "expired" not in _kinds(store, task_id)


def test_the_owners_reply_gives_the_holder_a_fresh_hour(store: TodoStore, clock: FakeClock) -> None:
    task_id = _add(store)
    store.claim(task_id, ADA)
    store.ask_question(task_id, ADA, "Which one?")
    clock.advance(timedelta(hours=5))
    store.reply(task_id, "Dr. Lee.")

    clock.advance(timedelta(minutes=59))
    assert store.get_task(task_id).status == "working"

    clock.advance(timedelta(minutes=2))
    assert store.get_task(task_id).status == "open"


def test_a_reply_to_a_working_task_also_restarts_the_hour(store: TodoStore, clock: FakeClock) -> None:
    task_id = _add(store)
    store.claim(task_id, ADA)
    clock.advance(timedelta(minutes=55))
    store.reply(task_id, "Also ask about a cleaning.")

    clock.advance(timedelta(minutes=55))

    task = store.get_task(task_id)
    assert (task.status, task.has_new_reply) == ("working", True)


def test_expiry_happens_on_every_kind_of_read(store: TodoStore, clock: FakeClock) -> None:
    first, second, third = _add(store, "one"), _add(store, "two"), _add(store, "three")
    for task_id in (first, second, third):
        store.claim(task_id, ADA)
    clock.advance(timedelta(hours=2))

    assert [task.status for task in store.list_tasks()] == ["open", "open", "open"]

    for task_id in (first, second, third):
        store.claim(task_id, ADA)
    clock.advance(timedelta(hours=2))
    work = store.work_for(ADA)
    assert work.in_progress == []
    assert [task.id for task in work.available] == [first, second, third]


# -- what an agent sees --------------------------------------------------------


def test_work_lists_replies_first_then_what_the_agent_holds_then_what_it_could_claim(store: TodoStore) -> None:
    answered = _add(store, "answered")
    waiting = _add(store, "waiting")
    working = _add(store, "working")
    bobs = _add(store, "bob's")
    _add(store, "kept", for_agents=False)
    free = _add(store, "free")
    finished = _add(store, "finished")
    for task_id in (answered, waiting, working):
        store.claim(task_id, ADA)
    store.claim(bobs, BOB)
    store.ask_question(answered, ADA, "Which?")
    store.reply(answered, "That one.")
    store.ask_question(waiting, ADA, "When?")
    store.edit_task(finished, TaskEdit(status="done"))

    work = store.work_for(ADA)

    assert work.agent_name == "Ada"
    assert [task.id for task in work.answered] == [answered]
    assert [task.id for task in work.in_progress] == [answered, waiting, working]
    assert [task.id for task in work.available] == [free]
    assert work.version == store.version
    assert [task.id for task in store.work_for(BOB).in_progress] == [bobs]


def test_list_tasks_narrows_by_status(store: TodoStore) -> None:
    open_id, working_id, waiting_id, done_id = (_add(store, name) for name in ("o", "w", "q", "d"))
    store.claim(working_id, ADA)
    store.claim(waiting_id, ADA)
    store.ask_question(waiting_id, ADA, "?")
    store.edit_task(done_id, TaskEdit(status="done"))

    def ids(status: str | None) -> list[int]:
        return [task.id for task in store.list_tasks(status)]

    assert ids(None) == ids("all") == [open_id, working_id, waiting_id, done_id]
    assert ids("active") == [open_id, working_id, waiting_id]
    assert ids("open") == [open_id]
    assert ids("working") == [working_id]
    assert ids("waiting") == [waiting_id]
    assert ids("done") == [done_id]


# -- waiting for changes -----------------------------------------------------


def test_the_version_moves_on_every_write_and_not_on_reads(store: TodoStore) -> None:
    seen = [store.version]
    task_id = _add(store)
    seen.append(store.version)
    store.claim(task_id, ADA)
    seen.append(store.version)
    store.get_task(task_id)
    store.list_tasks()
    store.work_for(ADA)
    seen.append(store.version)

    assert seen[0] < seen[1] < seen[2] == seen[3]


def test_a_failed_write_changes_nothing(store: TodoStore) -> None:
    before = store.version

    with pytest.raises(VoiceNoteNotFoundError):
        store.record_split("vn_missing", "split", "", [SplitTask(title="Lost", said=None, notes="")], "Voice note")

    assert store.version == before
    assert store.list_tasks() == []


def test_waiting_for_a_change_answers_at_once_for_an_old_version(store: TodoStore) -> None:
    old = store.version
    _add(store)

    started = time.monotonic()
    assert store.wait_for_change(old, timeout_seconds=5) == store.version
    assert time.monotonic() - started < 1


def test_waiting_for_a_change_gives_up_after_the_timeout(store: TodoStore) -> None:
    current = store.version

    started = time.monotonic()
    assert store.wait_for_change(current, timeout_seconds=0.3) == current
    assert time.monotonic() - started >= 0.3


def test_waiting_for_a_change_wakes_on_a_write(store: TodoStore) -> None:
    current = store.version
    threading.Timer(0.2, lambda: _add(store)).start()

    started = time.monotonic()
    assert store.wait_for_change(current, timeout_seconds=5) > current
    assert time.monotonic() - started < 3


def test_waiting_for_work_wakes_when_a_task_is_added(store: TodoStore) -> None:
    threading.Timer(0.2, lambda: _add(store, "new")).start()

    started = time.monotonic()
    work = store.wait_for_work(ADA, wait_seconds=5)

    assert [task.title for task in work.available] == ["new"]
    assert time.monotonic() - started < 3


def test_waiting_for_work_wakes_on_the_owners_reply(store: TodoStore) -> None:
    task_id = _add(store)
    store.claim(task_id, ADA)
    store.ask_question(task_id, ADA, "Which one?")
    threading.Timer(0.2, lambda: store.reply(task_id, "Dr. Lee.")).start()

    work = store.wait_for_work(ADA, wait_seconds=5)

    assert [task.id for task in work.answered] == [task_id]


def test_waiting_for_work_ignores_changes_that_bring_nothing_to_do(store: TodoStore) -> None:
    kept = _add(store, "kept", for_agents=False)
    threading.Timer(0.1, lambda: store.edit_task(kept, TaskEdit(notes="still mine"))).start()

    started = time.monotonic()
    work = store.wait_for_work(ADA, wait_seconds=0.6)

    assert (work.answered, work.available) == ([], [])
    assert time.monotonic() - started >= 0.6


def test_only_one_of_many_agents_claiming_at_once_gets_the_task(store: TodoStore) -> None:
    task_id = _add(store)
    agents = [Actor(kind="agent", name=f"Agent {n}", agent_id=f"agent-{n}") for n in range(8)]
    start = threading.Barrier(len(agents))
    winners: list[str] = []
    refused: list[str] = []

    def race(agent: Actor) -> None:
        start.wait()
        try:
            store.claim(task_id, agent)
        except TaskConflictError:
            refused.append(agent.name)
        else:
            winners.append(agent.name)

    threads = [threading.Thread(target=race, args=(agent,)) for agent in agents]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(winners) == 1
    assert len(refused) == len(agents) - 1
    assert store.get_task(task_id).agent_name == winners[0]
    assert _kinds(store, task_id) == ["claimed"]


# -- voice notes and keeping things ------------------------------------------------


def test_a_voice_note_is_kept_whole_and_becomes_its_tasks(store: TodoStore) -> None:
    raw = {"text": "Email Sarah. Book the dentist.", "device": "MacBook Pro", "duration_seconds": 4}
    note, is_new = store.add_voice_note(
        text="Email Sarah. Book the dentist.", device="MacBook Pro", heard_at="2026-11-08T11:59:00+00:00",
        submitted_by="Voice helper", raw=raw,
    )
    assert (note.split_status, note.task_ids, note.raw, is_new) == ("pending", [], raw, True)
    assert note.id.startswith("vn_")

    tasks = store.record_split(
        note.id, "split", "",
        [SplitTask(title="Email Sarah", said="Email Sarah.", notes=""), SplitTask(title="Book the dentist", said=None, notes="Dr. Lee")],
        "Voice on MacBook Pro",
    )

    assert [(task.title, task.source, task.for_agents, task.added_by, task.said, task.notes) for task in tasks] == [
        ("Email Sarah", "voice", False, "Voice on MacBook Pro", "Email Sarah.", ""),
        ("Book the dentist", "voice", False, "Voice on MacBook Pro", None, "Dr. Lee"),
    ]
    kept = store.get_voice_note(note.id)
    assert (kept.split_status, kept.task_ids, kept.heard_at, kept.submitted_by) == (
        "split", [task.id for task in tasks], "2026-11-08T11:59:00+00:00", "Voice helper",
    )
    detail = store.get_task(tasks[0].id)
    assert detail.voice_note is not None
    assert (detail.voice_note.id, detail.voice_note.text) == (note.id, "Email Sarah. Book the dentist.")


def test_a_voice_note_heard_at_defaults_to_when_it_arrived(store: TodoStore) -> None:
    note, _ = store.add_voice_note(text="hi", device="", heard_at=None, submitted_by="You", raw={"text": "hi"})

    assert note.heard_at == note.received_at == CLOCK_START.isoformat(timespec="seconds")


def test_deleting_a_task_from_a_voice_note_keeps_the_note(store: TodoStore) -> None:
    note, _ = store.add_voice_note(text="a b", device="", heard_at=None, submitted_by="You", raw={"text": "a b"})
    first, second = store.record_split(
        note.id, "split", "", [SplitTask(title="a", said=None, notes=""), SplitTask(title="b", said=None, notes="")], "Voice note"
    )

    store.delete_task(first.id)

    assert store.get_voice_note(note.id).task_ids == [second.id]


def test_voice_notes_list_newest_first_up_to_the_limit(store: TodoStore, clock: FakeClock) -> None:
    ids = []
    for n in range(4):
        ids.append(store.add_voice_note(text=f"note {n}", device="", heard_at=None, submitted_by="You", raw={})[0].id)
        clock.advance(timedelta(minutes=1))

    assert [note.id for note in store.list_voice_notes(10)] == ids[::-1]
    assert [note.id for note in store.list_voice_notes(2)] == ids[:1:-1]
    with pytest.raises(VoiceNoteNotFoundError, match="There is no voice note vn_nope"):
        store.get_voice_note("vn_nope")


def test_old_voice_notes_no_task_points_at_are_let_go_when_a_new_one_arrives(store: TodoStore, clock: FakeClock) -> None:
    def note(text: str) -> str:
        return store.add_voice_note(text=text, device="", heard_at=None, submitted_by="You", raw={"text": text})[0].id

    empty = note("Testing, one two.")
    store.record_split(empty, "empty", "", [], "Voice note")
    deleted = note("Buy milk.")
    (milk,) = store.record_split(deleted, "split", "", [SplitTask(title="Buy milk", said=None, notes="")], "Voice note")
    store.delete_task(milk.id)
    kept = note("Call the bank.")
    store.record_split(kept, "split", "", [SplitTask(title="Call the bank", said=None, notes="")], "Voice note")
    pending = note("Never split.")

    clock.advance(ORPHANED_VOICE_NOTE_RETENTION)
    note("Within the window.")
    assert {empty, deleted, kept, pending} <= {voice_note.id for voice_note in store.list_voice_notes(50)}

    clock.advance(timedelta(seconds=1))
    newest = note("Past the window.")

    remaining = {voice_note.id for voice_note in store.list_voice_notes(50)}
    assert empty not in remaining
    assert deleted not in remaining
    assert {kept, pending, newest} <= remaining
    assert store.get_voice_note(kept).task_ids != []


def test_a_voice_note_sent_again_by_the_same_helper_is_kept_once(store: TodoStore) -> None:
    raw = {"text": "Buy milk.", "client_ref": "rec-1"}

    first, first_is_new = store.add_voice_note(text="Buy milk.", device="Mac", heard_at=None, submitted_by="mlem", raw=raw)
    again, again_is_new = store.add_voice_note(text="Buy milk.", device="Mac", heard_at=None, submitted_by="mlem", raw=raw)
    other, other_is_new = store.add_voice_note(text="Buy milk.", device="Mac", heard_at=None, submitted_by="Other helper", raw=raw)

    assert (first_is_new, again_is_new, other_is_new) == (True, False, True)
    assert again == first
    assert other.id != first.id
    assert len(store.list_voice_notes(10)) == 2


def test_voice_notes_without_a_reference_are_each_kept(store: TodoStore) -> None:
    for _ in range(2):
        _, is_new = store.add_voice_note(text="Buy milk.", device="", heard_at=None, submitted_by="mlem", raw={"text": "Buy milk."})
        assert is_new

    assert len(store.list_voice_notes(10)) == 2


def test_waiting_for_a_split_answers_once_the_note_has_its_tasks(store: TodoStore) -> None:
    note, _ = store.add_voice_note(text="Buy milk.", device="", heard_at=None, submitted_by="mlem", raw={})
    threading.Timer(
        0.2, lambda: store.record_split(note.id, "split", "", [SplitTask(title="Buy milk", said=None, notes="")], "Voice note")
    ).start()

    started = time.monotonic()
    split = store.wait_for_split(note.id, timeout_seconds=5)

    assert time.monotonic() - started < 3
    assert (split.split_status, len(split.task_ids)) == ("split", 1)
    assert store.wait_for_split(note.id, timeout_seconds=5) == split


def test_waiting_for_a_split_that_never_comes_gives_up(store: TodoStore) -> None:
    note, _ = store.add_voice_note(text="Buy milk.", device="", heard_at=None, submitted_by="mlem", raw={})
    threading.Timer(0.1, lambda: _add(store, "unrelated")).start()

    started = time.monotonic()
    still = store.wait_for_split(note.id, timeout_seconds=0.5)

    assert time.monotonic() - started >= 0.5
    assert still.split_status == "pending"


def test_tasks_by_id_come_back_in_the_order_asked_without_the_deleted(store: TodoStore) -> None:
    first, second, third = _add(store, "one"), _add(store, "two"), _add(store, "three")
    store.delete_task(second)

    assert [task.id for task in store.list_tasks_by_id([third, second, first])] == [third, first]
    assert store.list_tasks_by_id([]) == []


def test_each_voice_helper_keeps_only_its_latest_report(store: TodoStore, clock: FakeClock) -> None:
    def report(agent_id: str, state: VoiceHelperState, device: str = "Kim's MacBook Pro") -> None:
        store.record_voice_helper(agent_id, f"mlem on {device}", VoiceHelperReport(device=device, state=state, hotkey="Control-Option-Space"))
        clock.advance(timedelta(minutes=1))

    before = store.version
    report("va-1", "starting")
    report("va-2", "ready", device="Studio")
    report("va-1", "listening")

    helpers = store.list_voice_helpers()
    assert [(helper.agent_id, helper.state, helper.device) for helper in helpers] == [
        ("va-1", "listening", "Kim's MacBook Pro"), ("va-2", "ready", "Studio"),
    ]
    assert helpers[0].reported_at == (CLOCK_START + timedelta(minutes=2)).isoformat(timespec="seconds")
    assert (helpers[0].hotkey, helpers[0].detail, helpers[0].speech_model) == ("Control-Option-Space", "", "")
    assert store.version > before


def test_the_list_survives_a_restart(tmp_path: Path, clock: FakeClock) -> None:
    path = tmp_path / "again" / "todo.sqlite3"
    first = TodoStore(path, clock=clock)
    task_id = first.create_task(title="Keep me", notes="", for_agents=True, source="typed", added_by="You").id
    first.claim(task_id, ADA)
    first.ask_question(task_id, ADA, "Still there?")
    old_version = first.version
    # A restart takes far longer than the few writes the first store made; let a little real time pass.
    threading.Event().wait(0.05)

    reopened = TodoStore(path, clock=clock)

    task = reopened.get_task(task_id)
    assert (task.title, task.status, task.open_question) == ("Keep me", "waiting", "Still there?")
    assert [event.kind for event in task.events] == ["claimed", "question"]
    # A caller holding a version from before the restart sees a change at once.
    assert reopened.wait_for_change(old_version, timeout_seconds=5) != old_version


# -- following up: edited replies, agents' comments and tags, corrected words ----------------------------------


def _voice_task(store: TodoStore) -> int:
    said = "I need to sell my tickets to all of our articles on Thursday."
    note, _ = store.add_voice_note(text=f"Okay. {said}", device="Mac", heard_at=None, submitted_by="mlem", raw={"text": said})
    (task,) = store.record_split(
        note.id, "split", "", [SplitTask(title="Sell my tickets to all of our articles", said=said, notes="On Thursday")], "Voice on Mac"
    )
    # Handed to agents, as the owner does: a spoken task starts kept for them.
    store.edit_task(task.id, TaskEdit(for_agents=True))
    return task.id


def test_the_owner_edits_a_reply_and_the_agent_working_the_task_hears_of_it(store: TodoStore) -> None:
    task_id = _add(store)
    store.claim(task_id, ADA)
    reply_id = store.reply(task_id, "Budget is $50.").events[-1].id
    assert store.post_update(task_id, ADA, "Looking now.").has_new_reply is False

    edited = store.edit_reply(task_id, reply_id, "  Budget is $80.  ")

    reply = next(event for event in edited.events if event.id == reply_id)
    assert (reply.text, reply.previous_texts, reply.edited_at) == ("Budget is $80.", ["Budget is $50."], edited.updated_at)
    assert [(event.kind, event.text, event.ref_event_id) for event in edited.events[-1:]] == [("edited", "Budget is $80.", reply_id)]
    assert edited.has_new_reply is True
    assert [task.id for task in store.work_for(ADA).answered] == [task_id]

    again = store.edit_reply(task_id, reply_id, "Budget is $90.")
    assert next(event for event in again.events if event.id == reply_id).previous_texts == ["Budget is $50.", "Budget is $80."]


def test_an_edit_that_changes_nothing_adds_nothing(store: TodoStore) -> None:
    task_id = _add(store)
    reply_id = store.reply(task_id, "Budget is $50.").events[-1].id

    store.edit_reply(task_id, reply_id, "Budget is $50. ")

    assert _kinds(store, task_id) == ["reply"]


def test_only_the_owners_own_replies_can_be_edited(store: TodoStore) -> None:
    task_id = _add(store)
    other = _add(store, "Another")
    update_id = store.claim(task_id, ADA).events[-1].id
    reply_id = store.reply(other, "A reply elsewhere").events[-1].id

    with pytest.raises(TaskConflictError, match="Only your own replies"):
        store.edit_reply(task_id, update_id, "rewritten")
    with pytest.raises(TaskNotFoundError, match="no reply"):
        store.edit_reply(task_id, reply_id, "rewritten")
    with pytest.raises(TaskNotFoundError):
        store.edit_reply(999, reply_id, "rewritten")


def test_any_agent_comments_on_any_task_and_a_tag_waits_until_the_owner_looks(store: TodoStore) -> None:
    task_id = _add(store)

    commented = store.comment(task_id, BOB, "  Resale listings start at $85.  ", tag_owner=True)

    assert (commented.status, commented.mentions_you) == ("open", True)
    assert [(event.actor_name, event.kind, event.text, event.mentions_you) for event in commented.events] == [
        ("Bob", "comment", "Resale listings start at $85.", True)
    ]
    assert [task.mentions_you for task in store.list_tasks()] == [True]
    assert store.mark_seen(task_id).mentions_you is False

    assert store.comment(task_id, BOB, "No rush on this one.").mentions_you is False
    assert store.comment(task_id, ADA, "Shall I list yours at $95?", tag_owner=True).mentions_you is True
    # Replying is looking.
    assert store.reply(task_id, "Yes, $95.").mentions_you is False


def test_a_tagged_update_from_the_holder_asks_for_the_owner_too(store: TodoStore) -> None:
    task_id = _add(store)
    store.claim(task_id, ADA)

    updated = store.post_update(task_id, ADA, "Found two options.", tag_owner=True)

    assert (updated.events[-1].kind, updated.events[-1].mentions_you, updated.mentions_you) == ("update", True, True)


def test_a_comment_from_the_agent_holding_a_task_keeps_it_from_timing_out(store: TodoStore, clock: FakeClock) -> None:
    task_id = _add(store)
    store.claim(task_id, ADA)
    clock.advance(CLAIM_TIMEOUT - timedelta(minutes=5))
    store.comment(task_id, ADA, "Still on it.")
    clock.advance(timedelta(minutes=30))

    assert store.get_task(task_id).status == "working"


def test_a_corrected_voice_task_takes_the_redone_title_and_notes_and_says_what_they_were(store: TodoStore) -> None:
    task_id = _voice_task(store)

    corrected = store.correct_said(
        task_id,
        "  I need to sell my tickets to Olafur Arnalds on Thursday.  ",
        SplitTask(title="Sell my tickets to Olafur Arnalds", said=None, notes="On Thursday, at the Castro Theatre"),
        "",
    )

    assert corrected.said == "I need to sell my tickets to all of our articles on Thursday."
    assert corrected.said_corrected == "I need to sell my tickets to Olafur Arnalds on Thursday."
    assert (corrected.title, corrected.notes) == ("Sell my tickets to Olafur Arnalds", "On Thursday, at the Castro Theatre")
    assert [(event.actor, event.kind, event.text) for event in corrected.events] == [
        (
            "you",
            "corrected",
            "What I said: “I need to sell my tickets to Olafur Arnalds on Thursday.”\n"
            "Title, was: “Sell my tickets to all of our articles”\n"
            "Notes, were: “On Thursday”",
        )
    ]


def test_a_correction_claude_could_not_redo_keeps_the_title_and_notes_and_says_why(store: TodoStore) -> None:
    task_id = _voice_task(store)

    corrected = store.correct_said(task_id, "Sell my Olafur Arnalds tickets.", None, "Claude could not redo them just now.")

    assert (corrected.said_corrected, corrected.title, corrected.notes) == (
        "Sell my Olafur Arnalds tickets.", "Sell my tickets to all of our articles", "On Thursday"
    )
    assert corrected.events[-1].text == (
        "What I said: “Sell my Olafur Arnalds tickets.”\n(The title and notes were left as they were: Claude could not "
        "redo them just now.)"
    )


def test_only_a_task_from_a_voice_note_has_words_to_correct(store: TodoStore) -> None:
    with pytest.raises(TaskConflictError, match="Only a task from a voice note"):
        store.correct_said(_add(store), "anything", None, "")


def test_the_agent_that_finished_a_task_hears_of_a_follow_up_and_may_take_it_up_again(store: TodoStore) -> None:
    task_id = _voice_task(store)
    store.claim(task_id, ADA)
    store.complete(task_id, ADA, "Listed at $95.")
    assert store.work_for(ADA).answered == []
    with pytest.raises(TaskConflictError, match="already done"):
        store.claim(task_id, ADA)

    store.correct_said(task_id, "Sell my Olafur Arnalds tickets.", None, "")

    assert [(task.id, task.status, task.has_new_reply) for task in store.work_for(ADA).answered] == [(task_id, "done", True)]
    assert store.work_for(BOB).answered == []
    with pytest.raises(TaskConflictError, match="already done"):
        store.claim(task_id, BOB)
    again = store.claim(task_id, ADA)
    assert (again.status, again.agent_name, again.done_at, again.has_new_reply) == ("working", "Ada", None, False)
    assert (again.events[-1].kind, again.events[-1].text) == ("claimed", "Picked this up again after your follow-up.")


def test_a_list_made_before_follow_ups_existed_gets_what_they_need(tmp_path: Path) -> None:
    path = tmp_path / "old.sqlite3"
    old = sqlite3.connect(path)
    old.executescript(
        """
        CREATE TABLE tasks (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, notes TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL, for_agents INTEGER NOT NULL DEFAULT 1, source TEXT NOT NULL, added_by TEXT NOT NULL,
            voice_note_id TEXT, said TEXT, agent_id TEXT, agent_name TEXT, created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL, activity_at TEXT, done_at TEXT, result TEXT);
        CREATE TABLE events (id INTEGER PRIMARY KEY AUTOINCREMENT, task_id INTEGER NOT NULL, at TEXT NOT NULL,
            actor TEXT NOT NULL, actor_name TEXT NOT NULL, agent_id TEXT, kind TEXT NOT NULL, text TEXT NOT NULL DEFAULT '');
        INSERT INTO tasks (title, status, source, added_by, created_at, updated_at)
            VALUES ('Book the dentist', 'open', 'typed', 'You', '2026-11-01T00:00:00+00:00', '2026-11-01T00:00:00+00:00');
        INSERT INTO events (task_id, at, actor, actor_name, kind, text)
            VALUES (1, '2026-11-01T00:00:00+00:00', 'you', 'You', 'reply', 'Dr. Lee');
        """
    )
    old.close()

    store = TodoStore(path)

    task = store.get_task(1)
    assert (task.said_corrected, task.mentions_you, task.events[0].mentions_you, task.events[0].edited_at) == (None, False, False, None)
    assert store.edit_reply(1, 1, "Dr. Lee, Tuesday").events[0].previous_texts == ["Dr. Lee"]
    # Labels arrived later too: the task waits for Claude's, and the owner can set them.
    assert (task.labels, store.unlabelled_tasks(10)[0].id) == (None, 1)
    assert store.edit_task(1, TaskEdit(labels=["Health"])).labels == ["Health"]


# -- labels --------------------------------------------------------------------


def test_a_new_task_waits_for_labels_and_claudes_pick_lands_tidied_without_moving_updated_at(
    store: TodoStore, clock: FakeClock
) -> None:
    task_id = _add(store, "Pick up the dry cleaning")
    assert store.get_task(task_id).labels is None
    assert [task.id for task in store.unlabelled_tasks(10)] == [task_id]
    before = store.version
    clock.advance(timedelta(minutes=1))

    store.record_labels({task_id: ["  errands ", "Errands", "Home", "Money", "One too many"]})

    task = store.get_task(task_id)
    assert task.labels == ["Errands", "Home", "Money"]
    assert task.updated_at == task.created_at
    assert store.version > before
    assert store.unlabelled_tasks(10) == []


def test_claudes_labels_take_the_spelling_already_on_the_list_and_never_replace_the_owners(store: TodoStore) -> None:
    first, second, third = _add(store, "Water the plants"), _add(store, "Fix the gate"), _add(store, "Call Mom")
    store.record_labels({first: ["Home"]})
    store.edit_task(third, TaskEdit(labels=["Family"]))

    store.record_labels({second: ["HOME", "repairs"], third: ["Calls"]})

    assert store.get_task(second).labels == ["Home", "Repairs"]
    assert store.get_task(third).labels == ["Family"]


def test_the_owners_labels_replace_the_tasks_without_moving_updated_at_and_an_empty_list_clears_them(
    store: TodoStore, clock: FakeClock
) -> None:
    task_id = _add(store)
    store.record_labels({task_id: ["Health"]})
    clock.advance(timedelta(minutes=1))

    edited = store.edit_task(task_id, TaskEdit(labels=["health", "  Money  "]))
    assert edited.labels == ["Health", "Money"]
    assert edited.updated_at == edited.created_at

    cleared = store.edit_task(task_id, TaskEdit(labels=[]))
    assert cleared.labels == []
    assert store.unlabelled_tasks(10) == []


def test_the_lists_labels_come_most_used_first(store: TodoStore) -> None:
    ids = [_add(store, title) for title in ("Water the plants", "Pay the gas bill", "Fix the gate", "Book the dentist")]
    store.record_labels({ids[0]: ["Home"], ids[1]: ["Money", "Home"], ids[2]: ["Home"], ids[3]: ["Health"]})

    assert store.known_labels() == ["Home", "Health", "Money"]


def test_a_corrected_voice_task_gets_fresh_labels_unless_the_owner_chose_them(store: TodoStore) -> None:
    redo = SplitTask(title="Sell my tickets to Olafur Arnalds", said=None, notes="On Thursday")
    picked_by_claude, picked_by_owner = _voice_task(store), _voice_task(store)
    store.record_labels({picked_by_claude: ["Work"], picked_by_owner: ["Work"]})
    store.edit_task(picked_by_owner, TaskEdit(labels=["Events"]))

    store.correct_said(picked_by_claude, "Sell my tickets to Olafur Arnalds on Thursday.", redo, "")
    store.correct_said(picked_by_owner, "Sell my tickets to Olafur Arnalds on Thursday.", redo, "")

    assert store.get_task(picked_by_claude).labels is None
    assert store.get_task(picked_by_owner).labels == ["Events"]


# -- sticky notes ----------------------------------------------------------------


def test_sticky_notes_without_a_place_fill_the_board_in_reading_order(store: TodoStore) -> None:
    notes = [store.add_note(f"Note {number}", "typed", "You") for number in range(SLOTS_PER_ROW + 1)]

    assert [(note.x, note.y) for note in notes][-2:] == [((SLOTS_PER_ROW - 1) * (NOTE_WIDTH + GAP), 0), (0, NOTE_HEIGHT + GAP)]
    assert [note.text for note in store.list_notes()] == [f"Note {number}" for number in range(SLOTS_PER_ROW + 1)]
    assert (notes[0].source, notes[0].added_by, notes[0].original_text) == ("typed", "You", None)


def test_a_note_put_or_moved_onto_another_lands_beside_it_and_none_overlap(store: TodoStore) -> None:
    first = store.add_note("Gate code 4412", "typed", "You")
    second = store.add_note("Call Sam", "typed", "You", wanted=(first.x + 30, first.y + 10))
    third = store.add_note("Wifi pinecone88", "typed", "You", wanted=(900, 900))

    assert (second.x, second.y) == (first.x + NOTE_WIDTH + GAP, first.y + 10)
    assert (third.x, third.y) == (900, 900)
    moved = store.edit_note(third.id, NoteEdit(x=second.x + 5, y=second.y + 5))
    spots = [(note.x, note.y) for note in store.list_notes()]
    assert not any(overlaps(a, b) for index, a in enumerate(spots) for b in spots[index + 1 :])
    assert (moved.x, moved.y) != (900, 900)
    # Moving a note onto its own spot is no move at all.
    assert store.edit_note(first.id, NoteEdit(x=first.x, y=first.y)).x == first.x


def test_a_shortened_note_keeps_its_first_wording_and_can_have_it_back(store: TodoStore) -> None:
    note = store.add_note("A long note about the Sunday review " * 8, "typed", "You")

    once = store.record_shortened(note.id, note.text, "Sunday review")
    twice = store.record_shortened(note.id, once.text, "Review")

    assert (twice.text, twice.original_text) == ("Review", note.text)
    restored = store.edit_note(note.id, NoteEdit(restore_original=True))
    assert (restored.text, restored.original_text) == (note.text, None)
    edited = store.edit_note(note.id, NoteEdit(text="  Sunday review at 7:30 "))
    assert edited.text == "Sunday review at 7:30"


def test_claudes_wording_is_not_kept_when_the_owner_changed_the_note_meanwhile(store: TodoStore) -> None:
    note = store.add_note("Call the plumber about the leak under the sink", "typed", "You")
    store.edit_note(note.id, NoteEdit(text="Plumber booked for Tuesday"))

    with pytest.raises(TaskConflictError, match="changed while Claude was shortening"):
        store.record_shortened(note.id, note.text, "Call plumber")
    assert store.get_note(note.id).text == "Plumber booked for Tuesday"


def test_deleting_a_note_and_unknown_notes(store: TodoStore) -> None:
    note = store.add_note("Gate code 4412", "typed", "You")
    version = store.version

    store.delete_note(note.id)

    assert store.list_notes() == []
    assert store.version != version
    with pytest.raises(NoteNotFoundError):
        store.delete_note(note.id)
    with pytest.raises(NoteNotFoundError):
        store.edit_note(note.id, NoteEdit(text="x"))


def _tie(tie_id: str, arrow_id: str, to: str) -> dict[str, object]:
    return {"id": tie_id, "typeName": "binding", "type": "arrow", "fromId": arrow_id, "toId": to}


def _by_the_owner(shape: dict[str, Any]) -> dict[str, Any]:
    """A shape as the store keeps it once the owner saved it: drawn and last changed by them."""
    return shape | {"meta": {"drawnBy": OWNER_AUTHOR.model_dump(), "changedBy": OWNER_AUTHOR.model_dump()}}


def test_the_drawing_on_the_board_is_kept_and_a_reader_catches_up_on_what_changed(
    store: TodoStore, clock: FakeClock
) -> None:
    box = {"id": "shape:box", "typeName": "shape", "type": "geo", "x": 10, "y": 20}
    store.save_board_drawing([box], [], {"schemaVersion": 2}, by=OWNER_AUTHOR)
    first = store.board_drawing()
    clock.advance(timedelta(minutes=1))
    arrow = {"id": "shape:arrow", "typeName": "shape", "type": "arrow"}
    version = store.version

    store.save_board_drawing([arrow], ["shape:box"], None, by=OWNER_AUTHOR)
    caught_up = store.board_drawing(first.saved_at)
    later = store.board_drawing(caught_up.saved_at)

    box, arrow = _by_the_owner(box), _by_the_owner(arrow)
    assert (first.records, first.ids, first.tldraw_schema) == ([box], ["shape:box"], {"schemaVersion": 2})
    assert (caught_up.records, caught_up.ids, caught_up.tldraw_schema) == ([arrow], ["shape:arrow"], {"schemaVersion": 2})
    assert later.records == [arrow]
    assert store.version != version


def test_deleting_a_note_unties_the_arrows_drawn_to_it(store: TodoStore) -> None:
    gate = store.add_note("Gate code 4412", "typed", "You")
    plumber = store.add_note("Plumber on Tuesday", "typed", "You")
    arrow = {"id": "shape:arrow", "typeName": "shape", "type": "arrow"}
    store.save_board_drawing(
        [
            arrow,
            _tie("binding:start", "shape:arrow", note_shape_id(gate.id)),
            _tie("binding:end", "shape:arrow", note_shape_id(plumber.id)),
        ],
        [],
        None,
        by=OWNER_AUTHOR,
    )

    store.delete_note(gate.id)

    assert [record["id"] for record in store.board_drawing().records] == ["binding:end", "shape:arrow"]


def test_a_voice_note_asking_for_a_sticky_note_puts_it_on_the_board_and_is_kept_while_it_is_there(
    store: TodoStore, clock: FakeClock
) -> None:
    voice, _ = store.add_voice_note(text="Sticky note: the gate code is 4412.", device="Mac", heard_at=None, submitted_by="mlem", raw={})

    tasks = store.record_split(
        voice.id,
        "split",
        "",
        [SplitTask(title="The gate code is 4412", said="Sticky note: the gate code is 4412", notes="", is_sticky_note=True)],
        "Voice on Mac",
    )

    assert tasks == []
    (note,) = store.list_notes()
    assert (note.text, note.source, note.voice_note_id, note.said) == (
        "The gate code is 4412",
        "voice",
        voice.id,
        "Sticky note: the gate code is 4412",
    )
    assert store.get_voice_note(voice.id).sticky_note_ids == [note.id]
    clock.advance(ORPHANED_VOICE_NOTE_RETENTION + timedelta(days=1))
    store.add_voice_note(text="Later.", device="Mac", heard_at=None, submitted_by="mlem", raw={})
    assert store.get_voice_note(voice.id).text == "Sticky note: the gate code is 4412."


def test_a_note_is_yellow_unless_given_a_colour_and_takes_a_new_one(store: TodoStore, clock: FakeClock) -> None:
    plain = store.add_note("Gate code 4412", "typed", "You")
    pink = store.add_note("Call mum", "typed", "You", color="pink")
    assert (plain.color, pink.color) == ("yellow", "pink")

    clock.advance(timedelta(minutes=1))
    blue = store.edit_note(plain.id, NoteEdit(color="blue"))
    assert (blue.color, blue.text, blue.updated_at > plain.updated_at) == ("blue", "Gate code 4412", True)
    # The colour it has already is no change.
    clock.advance(timedelta(minutes=1))
    assert store.edit_note(plain.id, NoteEdit(color="blue")).updated_at == blue.updated_at
    assert [note.color for note in store.list_notes()] == ["blue", "pink"]


def test_a_voice_note_asking_for_a_coloured_sticky_note_makes_it_that_colour(store: TodoStore) -> None:
    voice, _ = store.add_voice_note(text="A green sticky note: water the plants.", device="Mac", heard_at=None, submitted_by="mlem", raw={})

    store.record_split(
        voice.id,
        "split",
        "",
        [SplitTask(title="Water the plants", said=None, notes="", is_sticky_note=True, color="green")],
        "Voice on Mac",
    )

    assert [(note.text, note.color) for note in store.list_notes()] == [("Water the plants", "green")]


# -- a task's own board, pinning, and the owner's settings ----------------------------------------------------------


def test_a_task_given_a_board_keeps_its_own_notes_and_drawing_apart_from_the_shared_board(store: TodoStore) -> None:
    garden = store.create_task("Plan the garden", "", False, "typed", "You", board="both")
    shared = store.add_note("Gate code 4412", "typed", "You")

    # A task's notes are placed among its own: the first one takes the first slot, as the shared board's did.
    tomatoes = store.add_note("Tomatoes by the fence", "typed", "You", task_id=garden.id)
    beans = store.add_note("Beans", "typed", "You", (0, 0), task_id=garden.id)
    store.save_board_drawing([{"id": "shape:bed", "typeName": "shape", "type": "geo"}], [], None, garden.id, by=OWNER_AUTHOR)
    store.save_board_drawing([{"id": "shape:path", "typeName": "shape", "type": "draw"}], [], None, by=OWNER_AUTHOR)

    assert (garden.board, tomatoes.task_id, (tomatoes.x, tomatoes.y)) == ("both", garden.id, (shared.x, shared.y))
    assert (beans.x, beans.y) != (tomatoes.x, tomatoes.y)
    assert [note.text for note in store.list_notes()] == ["Gate code 4412"]
    assert [note.text for note in store.list_notes(garden.id)] == ["Tomatoes by the fence", "Beans"]
    assert store.board_drawing(task_id=garden.id).ids == ["shape:bed"]
    assert store.board_drawing().ids == ["shape:path"]
    # A move lands clear of the task's own notes only.
    moved = store.edit_note(beans.id, NoteEdit(x=tomatoes.x, y=tomatoes.y))
    assert (moved.x, moved.y) != (tomatoes.x, tomatoes.y)
    # One board's record is not another's to change or remove.
    store.save_board_drawing([{"id": "shape:bed", "typeName": "shape", "type": "star"}], ["shape:path"], None, None, by=OWNER_AUTHOR)
    assert store.board_drawing(task_id=garden.id).records == [_by_the_owner({"id": "shape:bed", "typeName": "shape", "type": "geo"})]

    # Putting the board away keeps what is on it; deleting the task takes it all.
    assert store.edit_task(garden.id, TaskEdit(board="none")).board == "none"
    assert len(store.list_notes(garden.id)) == 2
    store.delete_task(garden.id)
    with pytest.raises(TaskNotFoundError):
        store.list_notes(garden.id)
    assert [note.text for note in store.list_notes()] == ["Gate code 4412"]
    with pytest.raises(TaskNotFoundError):
        store.add_note("Lost", "typed", "You", task_id=garden.id)


def test_pinning_keeps_when_a_task_was_pinned_and_an_item_is_pinned_with_its_list(store: TodoStore, clock: FakeClock) -> None:
    task_id = _add(store, "Call the bank")
    version = store.version
    updated_at = store.get_task(task_id).updated_at
    clock.advance(timedelta(minutes=1))

    pinned = store.edit_task(task_id, TaskEdit(pinned=True))
    clock.advance(timedelta(minutes=1))
    again = store.edit_task(task_id, TaskEdit(pinned=True))

    assert pinned.pinned_at is not None and again.pinned_at == pinned.pinned_at
    # How the owner arranges the list is no news for an agent.
    assert (pinned.updated_at, store.version != version) == (updated_at, True)
    assert store.edit_task(task_id, TaskEdit(pinned=False)).pinned_at is None
    listing = store.create_list("Groceries", "", ["Eggs"], False, "typed", "You")
    with pytest.raises(TaskConflictError, match="pin the list instead"):
        store.edit_task(listing.items[0].id, TaskEdit(pinned=True))
    assert store.edit_task(listing.id, TaskEdit(pinned=True)).pinned_at is not None


def test_a_voice_note_hands_a_task_to_agents_and_gives_one_a_board_when_the_speaker_asked(store: TodoStore) -> None:
    note, _ = store.add_voice_note(text="Have an agent compare flights. Plan the garden, add a whiteboard.", device="Mac", heard_at=None, submitted_by="mlem", raw={})

    tasks = store.record_split(note.id, "split", "", [
        SplitTask(title="Compare flights", said=None, notes="", for_agents=True),
        SplitTask(title="Plan the garden", said=None, notes="", board="whiteboard"),
    ], "Voice on Mac")

    assert [(task.title, task.for_agents, task.board) for task in tasks] == [
        ("Compare flights", True, "none"), ("Plan the garden", False, "whiteboard"),
    ]


def test_settings_start_as_they_are_and_keep_what_the_owner_changes(store: TodoStore, tmp_path: Path) -> None:
    assert store.settings().notes_on_whiteboard is True

    assert store.edit_settings(SettingsEdit(notes_on_whiteboard=False)).notes_on_whiteboard is False
    assert store.edit_settings(SettingsEdit()).notes_on_whiteboard is False
    assert TodoStore(tmp_path / "todo.sqlite3").settings().notes_on_whiteboard is True


def test_removing_a_part_of_a_tasks_board_takes_what_is_on_it_and_the_last_part_takes_everything(store: TodoStore) -> None:
    garden = store.create_task("Plan the garden", "", False, "typed", "You", board="both")
    tomatoes = store.add_note("Tomatoes", "typed", "You", task_id=garden.id)
    store.save_board_drawing(
        [{"id": "shape:bed", "typeName": "shape", "type": "geo"}, _tie("binding:to-note", "shape:arrow", note_shape_id(tomatoes.id))],
        [],
        None,
        garden.id,
        by=OWNER_AUTHOR,
    )

    assert store.remove_board_part(garden.id, "stickies").board == "whiteboard"
    assert (store.list_notes(garden.id), store.board_drawing(task_id=garden.id).ids) == ([], ["shape:bed"])
    with pytest.raises(TaskConflictError, match="has no stickies"):
        store.remove_board_part(garden.id, "stickies")

    plan = store.create_task("Plan the trip", "", False, "typed", "You", board="whiteboard")
    store.add_note("Lisbon", "typed", "You", task_id=plan.id)
    assert store.remove_board_part(plan.id, "whiteboard").board == "none"
    assert store.list_notes(plan.id) == []


def test_agents_use_a_boards_notes_and_whiteboard_as_the_owner_lets_them(store: TodoStore) -> None:
    garden = store.create_task("Plan the garden", "", False, "typed", "You", board="stickies")
    plain = store.create_task("Call mum", "", False, "typed", "You")

    assert store.agent_board_access(None) == (True, True)
    assert store.agent_board_access(garden.id) == (True, False)
    assert store.agent_board_access(plain.id) == (False, False)
    store.edit_settings(SettingsEdit(agents_on_whiteboard=False))
    edited = store.edit_task(garden.id, TaskEdit(board="both", agents_on_stickies=False, notes_on_whiteboard=False))
    assert (edited.agents_on_stickies, edited.agents_on_whiteboard, edited.notes_on_whiteboard) == (False, True, False)
    assert (store.agent_board_access(None), store.agent_board_access(garden.id)) == ((True, False), (False, True))


# -- projects ------------------------------------------------------------------


def _project_names(store: TodoStore) -> list[str]:
    return [project.name for project in store.list_projects()]


def test_every_list_has_a_default_project_that_takes_what_was_there_before_projects(tmp_path: Path) -> None:
    # A list from before projects: tasks, a note and the board settings the owner kept as named values.
    path = tmp_path / "old.sqlite3"
    old = sqlite3.connect(path)
    old.executescript(
        "CREATE TABLE board_settings (name TEXT PRIMARY KEY, value TEXT NOT NULL);"
        "INSERT INTO board_settings VALUES ('notes_on_whiteboard', 'false');"
        "CREATE TABLE tasks (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, notes TEXT NOT NULL DEFAULT '', "
        "status TEXT NOT NULL, for_agents INTEGER NOT NULL DEFAULT 1, source TEXT NOT NULL, added_by TEXT NOT NULL, "
        "voice_note_id TEXT, said TEXT, agent_id TEXT, agent_name TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, "
        "activity_at TEXT, done_at TEXT, result TEXT);"
        "INSERT INTO tasks (title, status, source, added_by, created_at, updated_at) VALUES ('Old task', 'open', 'typed', 'You', 'x', 'x');"
        "CREATE TABLE sticky_notes (id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT NOT NULL, original_text TEXT, x INTEGER NOT NULL, "
        "y INTEGER NOT NULL, source TEXT NOT NULL, added_by TEXT NOT NULL, voice_note_id TEXT, said TEXT, created_at TEXT NOT NULL, "
        "updated_at TEXT NOT NULL);"
        "INSERT INTO sticky_notes (text, x, y, source, added_by, created_at, updated_at) VALUES ('Old note', 0, 0, 'typed', 'You', 'x', 'x');"
    )
    old.commit()
    old.close()

    store = TodoStore(path)

    (home,) = store.list_projects()
    assert (home.name, home.is_default, home.color, home.icon, home.notes_on_whiteboard) == ("home", True, "yellow", "home", False)
    (task,) = store.list_tasks()
    assert (task.project_id, task.project_name) == (home.id, "home")
    assert [note.project_id for note in store.list_notes()] == [home.id]
    assert store.settings().notes_on_whiteboard is False
    # Opening the list again keeps that one default project.
    assert _project_names(TodoStore(path)) == ["home"]


def test_a_project_keeps_its_look_and_labels_and_counts_what_it_holds(store: TodoStore) -> None:
    japan = store.create_project("  Japan  trip ", "red", "plane", ["travel", "Travel", " japan ", ""])
    assert (japan.name, japan.color, japan.icon, japan.labels, japan.is_default) == ("Japan trip", "red", "plane", ["travel", "japan"], False)
    assert all(getattr(japan, switch) for switch in ("agents_may_connect", "agents_on_tasks", "agents_on_lists", "agents_on_whiteboard", "agents_on_stickies", "notes_on_whiteboard"))

    store.create_task(title="Buy a JR pass", notes="", for_agents=False, source="typed", added_by="You", project_id=japan.id)
    listing = store.create_list("Packing", "", ["Socks", "Charger"], False, "typed", "You", project_id=japan.id)
    store.edit_task(listing.items[0].id, TaskEdit(status="done"))
    store.add_note("Onsen", "typed", "You", project_id=japan.id)
    store.add_note("On the packing board", "typed", "You", task_id=listing.id)
    store.save_board_drawing([{"id": "shape:a", "typeName": "shape", "type": "geo"}], [], None, project_id=japan.id, by=OWNER_AUTHOR)

    japan = store.get_project(japan.id)
    assert (japan.tasks_open, japan.lists_open, japan.tasks_total, japan.notes_total, japan.drawn_total) == (2, 1, 4, 2, 1)
    assert [task.project_name for task in store.list_tasks(project_id=japan.id)] == ["Japan trip"] * 4
    assert [task.title for task in store.list_tasks(project_id=store.default_project_id)] == []

    renamed = store.edit_project(japan.id, ProjectEdit(name="Japan", color="blue", icon="", labels=["holiday"]))
    assert (renamed.name, renamed.color, renamed.icon, renamed.labels) == ("Japan", "blue", "", ["holiday"])
    with pytest.raises(TaskConflictError, match="icon must be one of"):
        store.edit_project(japan.id, ProjectEdit(icon="dragon"))
    with pytest.raises(TaskConflictError, match="needs a name"):
        store.create_project("   ")
    with pytest.raises(ProjectNotFoundError):
        store.get_project(999)
    with pytest.raises(ProjectNotFoundError):
        store.create_task(title="Nowhere", notes="", for_agents=False, source="typed", added_by="You", project_id=999)


@pytest.mark.parametrize(
    ("name", "code"),
    [
        ("home", "HOME"),
        ("Work stuff", "WOST"),
        ("Trip to Japan", "TRTJ"),
        ("Shopping list for party night", "SLFP"),
        ("x-ray 2026", "XRA2"),
        ("AI", "AI"),
        ("Café", "CAFÉ"),
        ("!!!", "!"),
    ],
)
def test_a_projects_short_code_is_made_from_the_words_of_its_name(name: str, code: str) -> None:
    assert project_code(name) == code


def test_a_project_keeps_the_short_code_the_owner_chose_until_it_is_cleared(store: TodoStore) -> None:
    japan = store.create_project("Trip to Japan")
    assert (japan.code, japan.code_by_owner) == ("TRTJ", False)
    # The owner's code keeps its first four letters or digits, in upper case.
    chosen = store.edit_project(japan.id, ProjectEdit(code=" jp-26 trip"))
    assert (chosen.code, chosen.code_by_owner) == ("JP26", True)
    # A rename leaves a chosen code alone, and moves a code made from the name with it.
    assert store.edit_project(japan.id, ProjectEdit(name="Kyoto")).code == "JP26"
    cleared = store.edit_project(japan.id, ProjectEdit(code=""))
    assert (cleared.code, cleared.code_by_owner) == ("KYOT", False)
    assert store.edit_project(japan.id, ProjectEdit(code="--")).code_by_owner is False


def test_a_projects_say_on_agents_keeps_them_off_its_tasks_and_lists_and_takes_back_what_they_hold(store: TodoStore) -> None:
    japan = store.create_project("Japan")
    task_id = store.create_task(title="Book the ryokan", notes="", for_agents=True, source="typed", added_by="You", project_id=japan.id).id
    listing = store.create_list("Packing", "", ["Socks"], True, "typed", "You", project_id=japan.id)
    item_id = listing.items[0].id
    home_id = _add(store, "Book the dentist")

    assert [task.id for task in store.work_for(ADA).available] == [task_id, item_id, home_id]

    store.edit_project(japan.id, ProjectEdit(agents_on_tasks=False))
    assert [task.id for task in store.work_for(ADA).available] == [item_id, home_id]
    with pytest.raises(TaskConflictError, match="not let agents work on the tasks in the project “Japan”"):
        store.claim(task_id, ADA)
    assert store.agent_task_gate(task_id) == "The owner has not let agents work on the tasks in the project “Japan”."
    assert store.agent_task_gate(item_id) is None

    # Agents at work in the project are taken back when it closes to them, the way the owner's own switch does it.
    store.edit_project(japan.id, ProjectEdit(agents_on_tasks=True))
    store.claim(task_id, ADA)
    store.claim(item_id, BOB)
    store.edit_project(japan.id, ProjectEdit(agents_on_lists=False))
    assert (store.get_task(task_id).status, store.get_task(item_id).status) == ("working", "open")
    assert _kinds(store, item_id) == ["claimed", "released"]
    store.edit_project(japan.id, ProjectEdit(agents_may_connect=False))
    assert (store.get_task(task_id).status, store.get_task(task_id).agent_id) == ("open", None)
    assert _kinds(store, task_id) == ["claimed", "released"]
    assert store.get_task(task_id).events[-1].text == "You took this back from Ada."
    assert [task.id for task in store.work_for(ADA).available] == [home_id]
    assert [task.id for task in store.list_tasks(is_for_agent=True)] == [home_id]
    assert store.agent_may_see(task_id) is False and store.agent_may_see(home_id) is True
    with pytest.raises(TaskConflictError, match="not let agents into the project “Japan”"):
        store.comment(task_id, ADA, "Hello?")
    assert store.agent_board_access(None, japan.id) == (False, False)
    assert store.agent_board_access(None) == (True, True)


def test_the_default_project_is_never_deleted_and_deleting_or_purging_takes_everything_in_the_project(store: TodoStore) -> None:
    japan = store.create_project("Japan")
    task_id = store.create_task(title="Book the ryokan", notes="", for_agents=False, source="typed", added_by="You", project_id=japan.id, board="both").id
    store.reply(task_id, "Near Kyoto.")
    note = store.add_note("Onsen", "typed", "You", project_id=japan.id)
    on_task = store.add_note("Towel", "typed", "You", task_id=task_id)
    store.save_board_drawing([{"id": "shape:a", "typeName": "shape", "type": "geo"}], [], None, project_id=japan.id, by=OWNER_AUTHOR)
    store.save_board_drawing([{"id": "shape:b", "typeName": "shape", "type": "geo"}], [], None, task_id=task_id, by=OWNER_AUTHOR)
    home_task = _add(store, "Book the dentist")
    home_note = store.add_note("Gate code", "typed", "You")

    with pytest.raises(TaskConflictError, match="default project cannot be deleted"):
        store.delete_project(store.default_project_id)

    purged = store.purge_project(japan.id)
    assert (purged.name, purged.tasks_total, purged.notes_total, purged.drawn_total) == ("Japan", 0, 0, 0)
    assert _project_names(store) == ["home", "Japan"]
    with pytest.raises(TaskNotFoundError):
        store.get_task(task_id)
    for gone in (note.id, on_task.id):
        with pytest.raises(NoteNotFoundError):
            store.get_note(gone)
    assert store.board_drawing(project_id=japan.id).ids == []
    # The rest of mlem is untouched.
    assert (store.get_task(home_task).title, store.get_note(home_note.id).text) == ("Book the dentist", "Gate code")

    store.create_task(title="Again", notes="", for_agents=False, source="typed", added_by="You", project_id=japan.id)
    store.delete_project(japan.id)
    assert _project_names(store) == ["home"]
    with pytest.raises(ProjectNotFoundError):
        store.list_tasks(project_id=japan.id)
    assert [task.title for task in store.list_tasks()] == ["Book the dentist"]


def test_each_projects_board_keeps_its_own_notes_drawing_and_settings(store: TodoStore) -> None:
    japan = store.create_project("Japan")
    home_note = store.add_note("Gate code", "typed", "You")
    japan_note = store.add_note("Onsen", "typed", "You", project_id=japan.id)

    # Two boards: a note on each may sit on the same spot, since they never meet.
    assert (home_note.x, home_note.y) == (japan_note.x, japan_note.y) == (0, 0)
    assert (home_note.project_id, japan_note.project_id, japan_note.task_id) == (store.default_project_id, japan.id, None)
    assert [note.text for note in store.list_notes()] == ["Gate code"]
    assert [note.text for note in store.list_notes(project_id=japan.id)] == ["Onsen"]
    moved = store.edit_note(japan_note.id, NoteEdit(x=0, y=0))
    assert (moved.x, moved.y) == (0, 0)

    store.save_board_drawing([{"id": "shape:a", "typeName": "shape", "type": "geo"}], [], None, project_id=japan.id, by=OWNER_AUTHOR)
    assert (store.board_drawing().ids, store.board_drawing(project_id=japan.id).ids) == ([], ["shape:a"])
    # A record is one board's: removing it from another board leaves it be.
    store.save_board_drawing([], ["shape:a"], None, by=OWNER_AUTHOR)
    assert store.board_drawing(project_id=japan.id).ids == ["shape:a"]

    assert store.edit_settings(SettingsEdit(notes_on_whiteboard=False), japan.id).notes_on_whiteboard is False
    assert (store.settings().notes_on_whiteboard, store.get_project(japan.id).notes_on_whiteboard) == (True, False)


def test_search_finds_projects_tasks_lists_labels_and_notes_by_their_words(store: TodoStore) -> None:
    japan = store.create_project("Japan", labels=["travel", "asia"])
    cooking = store.create_project("Cooking")
    ramen = store.create_task(title="Find a ramen place", notes="Near the hotel", for_agents=False, source="typed", added_by="You", project_id=japan.id)
    store.record_labels({ramen.id: ["Travel"]})
    packing = store.create_list("Packing list", "", ["Travel adapter"], False, "typed", "You", project_id=japan.id)
    store.create_task(title="Try the ramen recipe", notes="", for_agents=False, source="typed", added_by="You", project_id=cooking.id)
    note = store.add_note("Ramen at Ichiran", "typed", "You", project_id=japan.id)
    on_board = store.add_note("Adapter for Japan", "typed", "You", task_id=packing.id)

    # Tasks before notes; the newest first among tasks matching alike.
    found = store.search("  RAMEN ")
    assert [(hit.kind, hit.title, hit.project_name) for hit in found] == [
        ("task", "Try the ramen recipe", "Cooking"),
        ("task", "Find a ramen place", "Japan"),
        ("note", "Ramen at Ichiran", "Japan"),
    ]
    assert (found[1].id, found[1].status, found[2].id, found[2].task_id) == (ramen.id, "open", note.id, None)

    by_label = store.search("trav")
    assert [(hit.kind, hit.title) for hit in by_label] == [("project", "Japan"), ("label", "Travel"), ("task", "Travel adapter")]
    assert (by_label[0].detail, by_label[1].project_ids, by_label[1].detail, by_label[2].detail) == ("travel, asia", [japan.id], "1 task", "Japan · on “Packing list”")

    (listing,) = store.search("packing")
    assert (listing.kind, listing.id, listing.project_id) == ("list", packing.id, japan.id)
    (adapter_note,) = [hit for hit in store.search("adapter for") if hit.kind == "note"]
    assert (adapter_note.id, adapter_note.task_id, adapter_note.detail) == (on_board.id, packing.id, "Japan · on the board of “Packing list”")
    assert store.search("hotel")[0].title == "Find a ramen place"
    assert store.search("   ") == []
    assert store.search("100% _ \\") == []


# -- dates and reminders ---------------------------------------------------------

PACIFIC = ZoneInfo("America/Los_Angeles")


def _pacific_store(tmp_path: Path, clock: FakeClock) -> TodoStore:
    # The clock starts at 12:00 UTC on Sunday Nov 8, 2026: 4:00 AM in the owner's zone.
    return TodoStore(tmp_path / "pacific" / "todo.sqlite3", clock=clock, zone=PACIFIC)


def test_a_task_keeps_its_day_and_time_in_the_owners_zone_and_its_reminder_moves_with_it(
    tmp_path: Path, clock: FakeClock
) -> None:
    store = _pacific_store(tmp_path, clock)
    task = store.create_task(
        title="Call mom", notes="", for_agents=False, source="typed", added_by="You",
        due=Due(due_date=date(2026, 11, 8), due_time=TimeOfDay(17, 0), remind_before=0),
        title_as_given="Remind me to call mom at 5",
    )
    assert (task.due_date, task.due_time, task.due_kind, task.title_as_given) == (
        "2026-11-08", "17:00", "on", "Remind me to call mom at 5"
    )
    # 5 PM Pacific is 1 AM UTC the next day.
    assert (task.due_at, task.remind_at, task.remind_minutes_before) == ("2026-11-09T01:00:00+00:00", "2026-11-09T01:00:00+00:00", 0)

    moved = store.edit_task(task.id, TaskEdit(due_time="18:30", remind_minutes_before=15))
    assert (moved.due_time, moved.remind_at) == ("18:30", "2026-11-09T02:15:00+00:00")
    deadline = store.edit_task(task.id, TaskEdit(due_kind="by", due_date="2026-11-10"))
    assert (deadline.due_date, deadline.due_time, deadline.due_kind, deadline.remind_at) == (
        "2026-11-10", "18:30", "by", "2026-11-11T02:15:00+00:00"
    )
    whole_day = store.edit_task(task.id, TaskEdit(due_time=""))
    assert (whole_day.due_time, whole_day.due_at, whole_day.remind_at, whole_day.remind_minutes_before) == (None, None, None, None)
    # A time given to a day with none is reminded of at that time.
    timed = store.edit_task(task.id, TaskEdit(due_time="09:00"))
    assert (timed.remind_minutes_before, timed.remind_at) == (0, "2026-11-10T17:00:00+00:00")
    assert store.edit_task(task.id, TaskEdit(remind_minutes_before=-1)).remind_at is None
    cleared = store.edit_task(task.id, TaskEdit(due_date=""))
    assert (cleared.due_date, cleared.due_time, cleared.remind_at) == (None, None, None)

    worded = store.edit_task(task.id, TaskEdit(when="tomorrow at 6pm"))
    assert (worded.due_date, worded.due_time, worded.remind_minutes_before) == ("2026-11-09", "18:00", 0)
    with pytest.raises(TaskConflictError, match="could not read a day or time in “someday”"):
        store.edit_task(task.id, TaskEdit(when="someday"))
    store.edit_task(task.id, TaskEdit(due_date=""))

    with pytest.raises(TaskConflictError, match="Give it a day first"):
        store.edit_task(task.id, TaskEdit(due_time="10:00"))
    with pytest.raises(TaskConflictError, match="not a day and time"):
        store.edit_task(task.id, TaskEdit(due_date="2026-02-30"))


def test_a_reminder_goes_once_when_its_time_comes_and_again_only_when_the_time_moves(
    tmp_path: Path, clock: FakeClock
) -> None:
    store = _pacific_store(tmp_path, clock)
    oven = store.create_task(
        title="Check the oven", notes="", for_agents=False, source="typed", added_by="You",
        due=Due(due_date=date(2026, 11, 8), due_time=TimeOfDay(5, 0), remind_before=0),
    )
    finished = store.create_task(
        title="Water the plants", notes="", for_agents=False, source="typed", added_by="You",
        due=Due(due_date=date(2026, 11, 8), due_time=TimeOfDay(5, 0), remind_before=0),
    )
    store.edit_task(finished.id, TaskEdit(status="done"))
    assert store.fire_due_reminders() == []
    next_moment = store.next_moment()
    assert next_moment is not None and next_moment.isoformat() == "2026-11-08T13:00:00+00:00"

    clock.advance(timedelta(hours=1))
    assert store.fire_due_reminders() == [oven.id]
    assert store.fire_due_reminders() == []
    (event,) = store.get_task(oven.id).events
    assert (event.kind, event.actor, event.actor_name, event.text) == ("reminder", "system", "mlem", "Sun, Nov 8 at 5:00 AM")
    assert [(alert.kind, alert.task_title, alert.text) for alert in store.alerts_after(0, 10)] == [
        ("reminder", "Check the oven", "Sun, Nov 8 at 5:00 AM")
    ]
    # A task done before its reminder is let go quietly.
    assert _kinds(store, finished.id) == ["done"]

    # Moved to later, it is reminded of again then; moved into the past, nothing is sent late.
    store.edit_task(oven.id, TaskEdit(due_time="06:00"))
    clock.advance(timedelta(hours=1))
    assert store.fire_due_reminders() == [oven.id]
    store.edit_task(oven.id, TaskEdit(due_time="05:30"))
    assert store.fire_due_reminders() == []
    assert store.next_moment() is None


def test_agents_wait_for_the_day_a_task_is_for_but_may_start_on_a_deadline_at_once(tmp_path: Path, clock: FakeClock) -> None:
    store = _pacific_store(tmp_path, clock)
    friday = store.create_task(
        title="Call the restaurant", notes="", for_agents=True, source="typed", added_by="You",
        due=Due(due_date=date(2026, 11, 13)),
    )
    deadline = store.create_task(
        title="Book flights", notes="", for_agents=True, source="typed", added_by="You",
        due=Due(due_date=date(2026, 11, 13), kind="by"),
    )
    undated = _add(store, "Find a plumber")
    listing = store.create_list("Compare lodges", "", ["Find lodges"], True, "typed", "You")
    store.set_due(listing.id, Due(due_date=date(2026, 11, 10)))
    assert [task.title for task in store.work_for(ADA).available] == ["Book flights", "Find a plumber"]
    with pytest.raises(TaskConflictError, match="The owner wants this done Fri, Nov 13: it opens to agents then"):
        store.claim(friday.id, ADA)
    with pytest.raises(TaskConflictError, match="Tue, Nov 10"):
        store.claim(listing.items[0].id, ADA)
    store.claim(deadline.id, ADA)
    store.complete(deadline.id, ADA, "Booked.")
    store.claim(undated, ADA)
    store.complete(undated, ADA, "Found one.")

    # Midnight Pacific on Tuesday opens the list's items; Friday's opens the task.
    clock.advance(timedelta(days=1, hours=20))
    assert [task.title for task in store.work_for(ADA).available] == ["Find lodges"]
    clock.advance(timedelta(days=3))
    assert [task.title for task in store.work_for(ADA).available] == ["Call the restaurant", "Find lodges"]


def test_the_morning_summary_names_what_is_for_today_timed_first_and_what_is_overdue(tmp_path: Path, clock: FakeClock) -> None:
    store = _pacific_store(tmp_path, clock)

    def add(title: str, due: Due) -> None:
        store.create_task(title=title, notes="", for_agents=False, source="typed", added_by="You", due=due)

    add("Pay rent", Due(due_date=date(2026, 11, 8), kind="by"))
    add("Call mom", Due(due_date=date(2026, 11, 8), due_time=TimeOfDay(17, 0)))
    add("Renew passport", Due(due_date=date(2026, 11, 5)))
    add("Book flights", Due(due_date=date(2026, 11, 12)))
    today, overdue = store.due_summary(date(2026, 11, 8))
    assert [task.title for task in today] == ["Call mom", "Pay rent"]
    assert [task.title for task in overdue] == ["Renew passport"]


def test_a_voice_notes_words_for_when_set_the_day_as_of_when_it_was_said(tmp_path: Path, clock: FakeClock) -> None:
    store = _pacific_store(tmp_path, clock)
    note, _ = store.add_voice_note(
        text="Call mom tomorrow at 5 and pay rent sometime soon", device="Mac", heard_at="2026-11-08T04:00:00+00:00",
        submitted_by="mlem", raw={},
    )
    # Said at 8 PM Saturday Pacific: "tomorrow" is Sunday.
    called, paid = store.record_split(
        note.id, "split", "",
        [
            SplitTask(title="Call mom", said=None, notes="", when="tomorrow at 5"),
            SplitTask(title="Pay rent", said=None, notes="", when="sometime soon"),
        ],
        "Voice on Mac",
    )
    assert (called.due_date, called.due_time, called.remind_minutes_before) == ("2026-11-08", "17:00", 0)
    # Words that say no time mlem reads stay in the notes.
    assert (paid.due_date, paid.notes) == (None, "When: sometime soon")


def test_a_task_or_a_list_moves_to_another_project_with_its_board_and_items(store: TodoStore) -> None:
    japan = store.create_project("Japan")
    store.edit_project(japan.id, ProjectEdit(agents_on_lists=False))
    listing = store.create_list("Packing", "", ["Socks", "Passport"], True, "typed", "You")
    store.edit_task(listing.id, TaskEdit(board="stickies"))
    note = store.add_note("Check the weather", "typed", "You", task_id=listing.id)
    socks = listing.items[0].id
    store.claim(socks, ADA)

    with pytest.raises(TaskConflictError, match="An item moves with its list"):
        store.edit_task(socks, TaskEdit(project_id=japan.id))
    with pytest.raises(ProjectNotFoundError):
        store.edit_task(listing.id, TaskEdit(project_id=9999))

    moved = store.edit_task(listing.id, TaskEdit(project_id=japan.id))
    assert (moved.project_id, moved.project_name) == (japan.id, "Japan")
    assert [item.project_id for item in moved.items] == [japan.id, japan.id]
    assert store.get_note(note.id).project_id == japan.id
    assert [(event.kind, event.text) for event in moved.events][-1] == ("moved", "You moved this from “home” to “Japan”.")
    # Japan keeps agents off its lists, so Ada's item is taken back.
    taken = store.get_task(socks)
    assert (taken.status, taken.agent_name) == ("open", None)
    assert taken.events[-1].text == "You took this back from Ada: “Japan” keeps agents off it."
    assert [task.title for task in store.list_tasks(project_id=store.default_project_id)] == []



def test_a_voice_note_puts_each_thing_in_the_project_said_for_it(store: TodoStore) -> None:
    japan = store.create_project("Japan", labels=["travel"])
    store.create_list("Packing", "", [], False, "typed", "You", project_id=japan.id)
    note, _ = store.add_voice_note(text="...", device="Mac", heard_at=None, submitted_by="mlem", raw={})
    ryokan, socks, cat, paris = store.record_split(
        note.id, "split", "",
        [
            SplitTask(title="Book the ryokan", said=None, notes="", project="japan"),
            SplitTask(title="Socks", said=None, notes="", list_name="the packing list", project="the travel project"),
            SplitTask(title="Feed the cat", said=None, notes=""),
            SplitTask(title="Find a hotel", said=None, notes="", project="Paris"),
            SplitTask(title="Onsen towel", said=None, notes="", is_sticky_note=True, project="Japan"),
        ],
        "Voice on Mac",
    )
    assert (ryokan.project_id, socks.project_id, cat.project_id) == (japan.id, japan.id, store.default_project_id)
    assert socks.list_title == "Packing"
    # A project mlem has none of: the default project, and the notes say what was said.
    assert (paris.project_id, paris.notes) == (store.default_project_id, "Said for the project “Paris”, which there is none of.")
    assert [(sticky.text, sticky.project_id) for sticky in store.list_notes(project_id=japan.id)] == [("Onsen towel", japan.id)]
    assert store.project_words() == ["home (the default)", "Japan (travel)"]


# -- dependencies, numbers and colours ------------------------------------------------------------


def test_numbers_go_up_in_each_project_are_never_reused_and_a_move_takes_the_next_one(store: TodoStore) -> None:
    other = store.create_project("Move house")
    first = _add(store, "Book the dentist")
    second = _add(store, "Call mum")
    store.delete_task(second)
    third = _add(store, "Water the plants")
    moved = store.edit_task(first, TaskEdit(project_id=other.id))

    assert store.get_task(third).number == 3
    assert (moved.number, moved.code) == (1, "MOHO-1")
    assert _add(store, "Pay rent") == store.list_tasks(project_id=store.default_project_id)[-1].id
    assert store.list_tasks(project_id=store.default_project_id)[-1].number == 4


def test_a_list_and_its_items_are_numbered_and_move_together(store: TodoStore) -> None:
    other = store.create_project("Trip")
    listing = store.create_list("Packing", "", ["Socks", "Charger"], False, "typed", "You")

    moved = store.edit_task(listing.id, TaskEdit(project_id=other.id))

    assert [item.code for item in moved.items] == ["TRIP-2", "TRIP-3"]
    assert moved.code == "TRIP-1"


def test_tasks_made_before_numbers_are_numbered_in_the_order_made(tmp_path: Path) -> None:
    path = tmp_path / "old.sqlite3"
    store = TodoStore(path)
    ids = [_add(store, title) for title in ("One", "Two", "Three")]
    store._db.execute("UPDATE tasks SET number = NULL")
    store._db.execute("UPDATE projects SET last_number = 0")
    store._db.close()

    reopened = TodoStore(path)

    assert [reopened.get_task(task_id).number for task_id in ids] == [1, 2, 3]
    assert reopened.get_task(_add(reopened, "Four")).number == 4


def test_a_blocker_counts_until_done_and_an_item_waits_while_its_list_does(store: TodoStore) -> None:
    lease = _add(store, "Sign the lease")
    listing = store.create_list("Packing", "", ["Books"], True, "typed", "You")
    (item,) = listing.items
    store.add_blocker(listing.id, lease)

    blocked_list = store.get_task(listing.id)
    blocked_item = store.get_task(item.id)
    assert (blocked_list.waiting_on, blocked_list.is_blocked) == (1, True)
    assert (blocked_item.waiting_on, blocked_item.is_blocked) == (0, True)
    assert item.id not in [task.id for task in store.work_for(ADA).available]
    store.edit_task(lease, TaskEdit(status="done"))
    assert store.get_task(item.id).is_blocked is False
    assert item.id in [task.id for task in store.work_for(ADA).available]


def test_a_circle_through_a_list_and_its_item_is_found(store: TodoStore) -> None:
    listing = store.create_list("Packing", "", ["Books"], False, "typed", "You")
    (item,) = listing.items
    moving = _add(store, "Moving day")
    store.add_blocker(moving, listing.id)
    assert store.get_task(moving).in_circle is False

    # The item waits on moving day, which waits on the list, which is done once the item is: a circle.
    store.add_blocker(item.id, moving)

    assert [store.get_task(task_id).in_circle for task_id in (moving, listing.id, item.id)] == [True, True, True]


def test_deleting_a_task_takes_its_dependencies_with_it(store: TodoStore) -> None:
    first = _add(store, "First")
    then = _add(store, "Then")
    store.add_blocker(then, first)

    store.delete_task(first)

    assert store.get_task(then).blocked_by == []


def test_a_blocker_in_another_project_is_named_with_its_own_code_and_colour(store: TodoStore) -> None:
    other = store.create_project("Move house", color="green")
    elsewhere = store.create_task("Buy boxes", "", False, "typed", "You", project_id=other.id)
    here = _add(store, "Book the movers")

    (blocker,) = store.add_blocker(here, elsewhere.id).blocked_by

    assert (blocker.code, blocker.color, blocker.kind, blocker.project_id) == ("MOHO-1", "green", "task", other.id)
