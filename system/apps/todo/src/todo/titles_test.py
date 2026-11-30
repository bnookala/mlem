"""Short titles with Claude: what Claude is asked, reading its answer, and the titler that keeps up with the list (over
a stand-in for Claude, and once against the real one)."""

import json
import threading
from datetime import timedelta
from typing import Any

import pytest
from imbue.mngr.utils.polling import wait_for

from todo import titles
from todo.claude_p import ClaudeCLIError, ClaudeResult, Usage
from todo.models import Task, TaskEdit
from todo.store import SplitTask, TodoStore
from todo.testing import FakeClock
from todo.titles import (
    BATCH_SIZE,
    LONGEST_SHORT_TITLE,
    SHORT_ENOUGH_LENGTH,
    TITLE_MODEL,
    TITLE_SYSTEM_PROMPT,
    TitleError,
    Titler,
    parse_title_answer,
    shorten_titles,
    title_prompt,
)

LONG_TITLE = (
    "Need to find a contact/manager from xanterra for Mammoth Hot Springs Hotel & Cabins. We stayed there earlier "
    "this year, and my partner really liked the bison they sold."
)


def _add(store: TodoStore, title: str, source: str = "typed") -> Task:
    return store.create_task(title=title, notes="", for_agents=True, source=source, added_by="You")


# -- what Claude is asked ------------------------------------------------------


def test_claude_is_asked_for_each_entry_by_id_with_the_text_typed_as_its_title(store: TodoStore) -> None:
    long, other = _add(store, LONG_TITLE), _add(store, "x" * 70)

    prompt = title_prompt([long, other])

    assert prompt.splitlines()[0] == "Entries:"
    assert [json.loads(line) for line in prompt.splitlines()[1:]] == [
        {"id": long.id, "text": LONG_TITLE},
        {"id": other.id, "text": "x" * 70},
    ]


# -- reading the answer --------------------------------------------------------


def test_claudes_titles_are_tidied_cut_to_length_and_missing_or_empty_ones_are_left_out() -> None:
    answer = json.dumps({"titles": {"1": "  Get Mammoth   Hotel bison.  ", "2": "y" * 200, "3": "   "}})

    assert parse_title_answer(f"```json\n{answer}\n```", [1, 2, 3, 4]) == {
        1: "Get Mammoth Hotel bison",
        2: "y" * LONGEST_SHORT_TITLE,
    }


@pytest.mark.parametrize("answer", ["Get the bison.", '{"tasks": []}', '{"titles": ["Get the bison"]}'])
def test_an_answer_that_is_not_the_asked_for_json_is_an_error(answer: str) -> None:
    with pytest.raises(TitleError, match="not the expected JSON"):
        parse_title_answer(answer, [1])


def test_titles_are_asked_of_haiku_with_the_title_instructions(
    store: TodoStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    task = _add(store, LONG_TITLE)
    asked: dict[str, Any] = {}

    def complete(prompt: str, *, system: str, model: str) -> ClaudeResult:
        asked.update(prompt=prompt, system=system, model=model)
        answer = json.dumps({"titles": {str(task.id): "Find Xanterra contact for bison"}})
        return ClaudeResult(text=answer, cost_usd=0.001, usage=Usage(10, 20), raw={})

    monkeypatch.setattr(titles, "claude_p_completion", complete)

    assert shorten_titles([task]) == {task.id: "Find Xanterra contact for bison"}
    assert (asked["system"], asked["model"]) == (TITLE_SYSTEM_PROMPT, TITLE_MODEL)
    assert TITLE_MODEL.startswith("claude-haiku-")
    assert LONG_TITLE in asked["prompt"]


def test_claude_out_of_reach_is_a_title_error(store: TodoStore, monkeypatch: pytest.MonkeyPatch) -> None:
    def complete(prompt: str, *, system: str, model: str) -> ClaudeResult:
        raise ClaudeCLIError("no credentials")

    monkeypatch.setattr(titles, "claude_p_completion", complete)

    with pytest.raises(TitleError, match="Claude could not be reached"):
        shorten_titles([_add(store, LONG_TITLE)])


# -- the titler ----------------------------------------------------------------


class StandInClaude:
    """Titles every task "Short <id>", or fails while ``failures_left`` lasts; remembers what it was asked."""

    def __init__(self, failures_left: int = 0) -> None:
        self.failures_left = failures_left
        self.asked: list[list[str]] = []

    def __call__(self, tasks: list[Task]) -> dict[int, str]:
        self.asked.append([task.title for task in tasks])
        if self.failures_left:
            self.failures_left -= 1
            raise TitleError("Claude could not be reached: busy")
        return {task.id: f"Short {task.id}" for task in tasks}


def test_a_long_title_gets_a_short_one_with_the_typed_text_kept_and_a_short_title_is_left_alone(
    store: TodoStore,
) -> None:
    long = _add(store, LONG_TITLE)
    short = _add(store, "y" * SHORT_ENOUGH_LENGTH)
    claude = StandInClaude()
    titler = Titler(store, claude)

    assert titler.title_once() is True
    assert titler.title_once() is False

    assert claude.asked == [[LONG_TITLE]]
    shortened, kept = store.get_task(long.id), store.get_task(short.id)
    assert (shortened.title, shortened.title_as_given) == (f"Short {long.id}", LONG_TITLE)
    assert (kept.title, kept.title_as_given) == ("y" * SHORT_ENOUGH_LENGTH, None)


def test_a_list_of_short_titles_never_asks_claude(store: TodoStore) -> None:
    _add(store, "Water the plants")
    _add(store, "Pay the electricity bill", source="voice")
    claude = StandInClaude()

    assert Titler(store, claude).title_once() is True

    assert claude.asked == []


def test_a_shorter_title_is_not_news_for_an_agent(store: TodoStore, clock: FakeClock) -> None:
    task = _add(store, LONG_TITLE)
    clock.advance(timedelta(minutes=5))

    Titler(store, StandInClaude()).title_once()

    assert store.get_task(task.id).updated_at == task.updated_at


def test_a_title_the_owner_wrote_is_never_shortened(store: TodoStore) -> None:
    edited = _add(store, "Short for now")
    store.edit_task(edited.id, TaskEdit(title=LONG_TITLE))
    claude = StandInClaude()

    Titler(store, claude).title_once()

    assert claude.asked == []
    assert (store.get_task(edited.id).title, store.get_task(edited.id).title_as_given) == (LONG_TITLE, None)


def test_an_owner_retitling_while_claude_works_keeps_the_owners_title(store: TodoStore) -> None:
    task = _add(store, LONG_TITLE)

    def owner_edits_meanwhile(tasks: list[Task]) -> dict[int, str]:
        store.edit_task(task.id, TaskEdit(title="The owner's title"))
        return {task.id: "Claude's title"}

    Titler(store, owner_edits_meanwhile).title_once()

    assert (store.get_task(task.id).title, store.get_task(task.id).title_as_given) == ("The owner's title", None)


def _voice_task(store: TodoStore, title: str) -> Task:
    said = "Okay so I need to sell my tickets to all of our articles on Thursday at the Castro, it is sold out."
    note, _ = store.add_voice_note(text=said, device="Mac", heard_at=None, submitted_by="mlem", raw={"text": said})
    (task,) = store.record_split(note.id, "split", "", [SplitTask(title=title, said=said, notes="")], "Voice on Mac")
    return task


def test_a_voice_correction_while_claude_works_keeps_the_corrected_title_and_looks_at_it_afresh(
    store: TodoStore,
) -> None:
    task = _voice_task(store, LONG_TITLE)
    corrected = "Sell my Olafur Arnalds tickets"

    def owner_corrects_meanwhile(tasks: list[Task]) -> dict[int, str]:
        store.correct_said(task.id, "Sell my Olafur Arnalds tickets.", SplitTask(title=corrected, said=None, notes=""), "")
        return {task.id: "Claude's title for the old words"}

    titler = Titler(store, owner_corrects_meanwhile)
    titler.title_once()
    assert (store.get_task(task.id).title, store.get_task(task.id).title_as_given) == (corrected, None)

    # The corrected title is looked at on the next round (short enough, so Claude is not asked) and then left alone.
    assert titler.title_once() is True
    assert titler.title_once() is False
    assert store.get_task(task.id).title == corrected


def test_a_correction_that_redoes_a_shortened_title_drops_the_old_as_typed_text_and_shortens_the_new_one(
    store: TodoStore,
) -> None:
    task = _voice_task(store, LONG_TITLE)
    claude = StandInClaude()
    titler = Titler(store, claude)
    titler.title_once()
    assert store.get_task(task.id).title_as_given == LONG_TITLE

    redone = "Sell the Olafur Arnalds tickets for Thursday at the Castro Theatre, the show is sold out"
    store.correct_said(task.id, "Sell my Olafur Arnalds tickets.", SplitTask(title=redone, said=None, notes=""), "")
    assert (store.get_task(task.id).title, store.get_task(task.id).title_as_given) == (redone, None)
    titler.title_once()

    assert claude.asked == [[LONG_TITLE], [redone]]
    assert (store.get_task(task.id).title, store.get_task(task.id).title_as_given) == (f"Short {task.id}", redone)


def test_a_correction_that_keeps_the_title_keeps_its_as_typed_text(store: TodoStore) -> None:
    task = _voice_task(store, LONG_TITLE)
    titler = Titler(store, StandInClaude())
    titler.title_once()

    store.correct_said(task.id, "Sell my Olafur Arnalds tickets.", None, "Claude could not redo them just now.")

    assert (store.get_task(task.id).title, store.get_task(task.id).title_as_given) == (f"Short {task.id}", LONG_TITLE)
    assert titler.title_once() is False


def test_a_title_claude_could_not_make_shorter_is_left_as_typed_and_not_asked_about_again(store: TodoStore) -> None:
    task = _add(store, LONG_TITLE)
    asked: list[list[str]] = []

    def no_shorter(tasks: list[Task]) -> dict[int, str]:
        asked.append([each.title for each in tasks])
        return {each.id: each.title + " today" for each in tasks}

    titler = Titler(store, no_shorter)

    assert titler.title_once() is True
    assert titler.title_once() is False
    assert asked == [[LONG_TITLE]]
    assert (store.get_task(task.id).title, store.get_task(task.id).title_as_given) == (LONG_TITLE, None)


def test_a_list_longer_than_a_batch_is_titled_a_batch_at_a_time_until_every_title_is_looked_at(
    store: TodoStore,
) -> None:
    tasks = [_add(store, f"{index:02d} {LONG_TITLE}") for index in range(BATCH_SIZE + 5)]
    claude = StandInClaude()
    titler = Titler(store, claude)

    while titler.title_once():
        pass

    assert [len(batch) for batch in claude.asked] == [BATCH_SIZE, 5]
    assert [store.get_task(task.id).title for task in tasks] == [f"Short {task.id}" for task in tasks]
    assert store.untitled_tasks(BATCH_SIZE) == []


def test_the_running_titler_shortens_a_task_soon_after_it_is_added_and_tries_again_after_claude_fails(
    store: TodoStore,
) -> None:
    claude = StandInClaude(failures_left=1)
    titler = Titler(store, claude)
    titler.retry_seconds = 0.05
    thread = threading.Thread(target=titler.run_forever, daemon=True)
    thread.start()
    try:
        task = _add(store, LONG_TITLE)

        wait_for(
            lambda: store.get_task(task.id).title == f"Short {task.id}",
            timeout=5,
            error_message="the task's title was never shortened",
        )
        assert len(claude.asked) == 2
    finally:
        titler.stopping.set()
        _add(store, "Wake the titler so it sees it should stop")
        thread.join(timeout=5)
    assert not thread.is_alive()


@pytest.mark.real_claude
@pytest.mark.timeout(180)
def test_real_haiku_shortens_a_paragraph_to_a_short_line_keeping_what_makes_it_recognisable(store: TodoStore) -> None:
    task = _add(store, LONG_TITLE)

    chosen = shorten_titles([task])

    assert set(chosen) == {task.id}
    assert len(chosen[task.id]) <= LONGEST_SHORT_TITLE
    assert len(chosen[task.id].split()) <= 10
    assert any(word in chosen[task.id].lower() for word in ("bison", "xanterra", "mammoth"))
