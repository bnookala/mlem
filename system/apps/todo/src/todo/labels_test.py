"""Labelling tasks with Claude: what Claude is asked, reading its answer, and the labeller that keeps up with the list
(over a stand-in for Claude, and once against the real one)."""

import json
import threading
from typing import Any

import pytest
from imbue.mngr.utils.polling import wait_for

from todo import labels
from todo.claude_p import ClaudeCLIError, ClaudeResult, Usage
from todo.labels import (
    LABEL_MODEL,
    LABEL_SYSTEM_PROMPT,
    NOTES_EXCERPT_LENGTH,
    LabelError,
    Labeller,
    choose_labels,
    label_prompt,
    parse_label_answer,
)
from todo.models import Task
from todo.store import SplitTask, TodoStore


def _add(store: TodoStore, title: str, notes: str = "") -> Task:
    return store.create_task(title=title, notes=notes, for_agents=True, source="typed", added_by="You")


# -- what Claude is asked ------------------------------------------------------


def test_claude_is_told_the_labels_in_use_and_each_task_with_the_start_of_its_notes(store: TodoStore) -> None:
    water = _add(store, "Water the plants", notes="x" * 1000)
    dentist = _add(store, "Book the dentist")

    prompt = label_prompt([water, dentist], ["Home", "Health"])

    head, entries = prompt.split("\n\nEntries:\n")
    assert head == "Labels already in use: Home, Health"
    assert [json.loads(line) for line in entries.splitlines()] == [
        {"id": water.id, "title": "Water the plants", "notes": "x" * NOTES_EXCERPT_LENGTH},
        {"id": dentist.id, "title": "Book the dentist", "notes": ""},
    ]


def test_a_first_list_has_no_labels_in_use_and_a_corrected_voice_task_brings_what_was_said(store: TodoStore) -> None:
    note, _ = store.add_voice_note(text="Sell my tickets.", device="Mac", heard_at=None, submitted_by="mlem", raw={})
    (task,) = store.record_split(note.id, "split", "", [SplitTask(title="Sell my tickets", said=None, notes="")], "Voice")
    store.correct_said(task.id, "Sell my Olafur Arnalds tickets.", None, "")

    prompt = label_prompt([store.get_task(task.id)], [])

    assert prompt.startswith("Labels already in use: none yet\n")
    assert json.loads(prompt.splitlines()[-1])["said"] == "Sell my Olafur Arnalds tickets."


# -- reading the answer --------------------------------------------------------


def test_claudes_labels_are_read_for_each_task_with_at_most_two_and_none_for_a_task_it_left_out() -> None:
    answer = '```json\n{"labels": {"1": ["Home"], "2": ["Money", "Home", "Admin"]}}\n```'

    assert parse_label_answer(answer, [1, 2, 3]) == {1: ["Home"], 2: ["Money", "Home"], 3: []}


@pytest.mark.parametrize("answer", ["Home for the first one.", '{"tasks": []}', '{"labels": ["Home"]}'])
def test_an_answer_that_is_not_the_asked_for_json_is_an_error(answer: str) -> None:
    with pytest.raises(LabelError, match="not the expected JSON"):
        parse_label_answer(answer, [1])


def test_labels_are_asked_of_the_chosen_model_with_the_label_instructions(
    store: TodoStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    task = _add(store, "Water the plants")
    asked: dict[str, Any] = {}

    def complete(prompt: str, *, system: str, model: str) -> ClaudeResult:
        asked.update(prompt=prompt, system=system, model=model)
        return ClaudeResult(text=json.dumps({"labels": {str(task.id): ["Home"]}}), cost_usd=0.001, usage=Usage(10, 20), raw={})

    monkeypatch.setattr(labels, "claude_p_completion", complete)

    assert choose_labels([task], ["Home"]) == {task.id: ["Home"]}
    assert (asked["system"], asked["model"]) == (LABEL_SYSTEM_PROMPT, LABEL_MODEL)
    assert "Water the plants" in asked["prompt"]


def test_claude_out_of_reach_is_a_label_error(store: TodoStore, monkeypatch: pytest.MonkeyPatch) -> None:
    def complete(prompt: str, *, system: str, model: str) -> ClaudeResult:
        raise ClaudeCLIError("no credentials")

    monkeypatch.setattr(labels, "claude_p_completion", complete)

    with pytest.raises(LabelError, match="Claude could not be reached"):
        choose_labels([_add(store, "Water the plants")], [])


# -- the labeller --------------------------------------------------------------


class StandInClaude:
    """Labels every task "Home", or fails while ``failures_left`` lasts; remembers what it was asked."""

    def __init__(self, failures_left: int = 0) -> None:
        self.failures_left = failures_left
        self.asked: list[tuple[list[str], list[str]]] = []

    def __call__(self, tasks: list[Task], known: list[str]) -> dict[int, list[str]]:
        self.asked.append(([task.title for task in tasks], known))
        if self.failures_left:
            self.failures_left -= 1
            raise LabelError("Claude could not be reached: busy")
        return {task.id: ["Home"] for task in tasks}


def test_the_labeller_labels_every_unlabelled_task_in_one_ask_with_the_lists_labels(store: TodoStore) -> None:
    labelled = _add(store, "Water the plants")
    store.record_labels({labelled.id: ["Garden"]})
    first, second = _add(store, "Fix the gate"), _add(store, "Clean the gutters")
    claude = StandInClaude()
    labeller = Labeller(store, claude)

    assert labeller.label_once() is True
    assert labeller.label_once() is False

    assert claude.asked == [(["Fix the gate", "Clean the gutters"], ["Garden"])]
    assert [store.get_task(task.id).labels for task in (first, second)] == [["Home"], ["Home"]]


def test_the_running_labeller_labels_a_task_soon_after_it_is_added_and_tries_again_after_claude_fails(
    store: TodoStore,
) -> None:
    claude = StandInClaude(failures_left=1)
    labeller = Labeller(store, claude)
    labeller.retry_seconds = 0.05
    thread = threading.Thread(target=labeller.run_forever, daemon=True)
    thread.start()
    try:
        task = _add(store, "Water the plants")

        wait_for(lambda: store.get_task(task.id).labels == ["Home"], timeout=5, error_message="the task was never labelled")
        assert len(claude.asked) == 2
    finally:
        labeller.stopping.set()
        _add(store, "Wake the labeller so it sees it should stop")
        thread.join(timeout=5)
    assert not thread.is_alive()


@pytest.mark.real_claude
@pytest.mark.timeout(180)
def test_real_claude_labels_tasks_reusing_the_lists_labels(store: TodoStore) -> None:
    tasks = [_add(store, title) for title in ("Water the plants on Sunday", "Pay the electricity bill", "Book a dentist appointment")]

    chosen = choose_labels(tasks, ["Home", "Health"])

    assert set(chosen) == {task.id for task in tasks}
    assert all(1 <= len(picked) <= 2 for picked in chosen.values())
    assert "Home" in chosen[tasks[0].id]
    assert "Health" in chosen[tasks[2].id]
