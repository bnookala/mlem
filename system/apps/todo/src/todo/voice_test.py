"""Turning a voice note into tasks: reading Claude's answer (from real answers saved as fixtures), the call to
Claude, and keeping a note whole when it cannot be split."""

import json
from pathlib import Path
from typing import Any

import pytest

from todo import voice
from todo.claude_p import ClaudeCLIError, ClaudeResult, Usage
from todo.store import SplitTask
from todo.voice import (
    REWRITE_SYSTEM_PROMPT,
    SPLIT_MODEL,
    SPLIT_SYSTEM_PROMPT,
    WHOLE_NOTE_TITLE_LENGTH,
    VoiceSplitError,
    parse_rewrite_answer,
    parse_split_answer,
    rewrite_from_correction,
    split_voice_note,
    whole_note_as_task,
)

# Claude's real answers to the split prompt for a few voice notes (and one fenced the way models sometimes reply).
ANSWERS: dict[str, Any] = json.loads((Path(__file__).parent / "testdata" / "claude_split_answers.json").read_text())


def _parsed(name: str) -> list[SplitTask]:
    return parse_split_answer(ANSWERS[name]["note"], ANSWERS[name]["answer"])


# -- reading Claude's answer ---------------------------------------------------


def test_a_note_with_several_jobs_becomes_one_task_each_with_the_words_it_came_from() -> None:
    assert _parsed("three_tasks") == [
        SplitTask(
            title="Email Sarah the Q4 deck before Friday", said="I need to email Sarah the Q4 deck before Friday", notes=""
        ),
        SplitTask(title="Book a dentist appointment for next week", said="book a dentist appointment for next week", notes=""),
        SplitTask(
            title="Pick up the dry cleaning on Wednesday", said="pick up the dry cleaning on Tuesday, no wait, Wednesday", notes=""
        ),
    ]


def test_every_said_span_is_a_literal_piece_of_the_note() -> None:
    for name in ("three_tasks", "one_job", "fenced"):
        note = ANSWERS[name]["note"]
        for task in _parsed(name):
            assert task.said is None or task.said in note, (name, task)


def test_a_note_with_nothing_to_do_becomes_no_tasks() -> None:
    assert _parsed("nothing_to_do") == []


def test_notes_claude_adds_are_kept() -> None:
    assert [task.notes for task in _parsed("one_job")] == [
        "", "", "Budget covers the whole offsite, including venue and catering.",
    ]


def test_a_fenced_answer_is_read_and_said_spans_are_matched_to_the_notes_own_words() -> None:
    assert _parsed("fenced") == [
        # Claude changed the case: the span is the note's own "Water the plants".
        SplitTask(title="Water the plants", said="Water the plants", notes=""),
        SplitTask(title="Call the bank about the card", said="Call the bank about the card", notes=""),
        # Words that are not in the note leave no span, rather than a made-up one.
        SplitTask(title="Pay rent", said=None, notes=""),
    ]


def test_a_said_span_is_found_across_spacing_and_line_breaks() -> None:
    note = "First,   call\nthe plumber. Then relax."

    (task,) = parse_split_answer(note, json.dumps({"tasks": [{"title": "Call the plumber", "said": "call the plumber"}]}))

    assert task.said == "call\nthe plumber"


def test_entries_with_no_title_are_dropped_and_missing_fields_default() -> None:
    answer = json.dumps({"tasks": [{"title": "  "}, {"title": " Feed the cat ", "notes": " twice "}]})

    assert parse_split_answer("feed the cat", answer) == [SplitTask(title="Feed the cat", said=None, notes="twice")]


@pytest.mark.parametrize(
    "answer",
    [
        "Sure! Here are your tasks: buy milk.",
        '{"items": []}',
        '{"tasks": [{"said": "no title"}]}',
        '{"tasks": "buy milk"}',
        "",
    ],
)
def test_an_answer_that_is_not_the_expected_json_is_a_split_error(answer: str) -> None:
    with pytest.raises(VoiceSplitError, match="not the expected JSON"):
        parse_split_answer("buy milk", answer)


# -- calling Claude ------------------------------------------------------------


def test_splitting_asks_claude_with_the_split_prompt_and_reads_its_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[tuple[str, str, str]] = []

    def complete(prompt: str, *, system: str, model: str) -> ClaudeResult:
        asked.append((prompt, system, model))
        return ClaudeResult(text=ANSWERS["three_tasks"]["answer"], cost_usd=0.001, usage=Usage(10, 20), raw={})

    monkeypatch.setattr(voice, "claude_p_completion", complete)

    tasks = split_voice_note(ANSWERS["three_tasks"]["note"], ["home (the default)", "Japan (travel)"])

    assert [task.title for task in tasks] == [
        "Email Sarah the Q4 deck before Friday", "Book a dentist appointment for next week",
        "Pick up the dry cleaning on Wednesday",
    ]
    assert asked == [(
        "The speaker's projects: home (the default); Japan (travel)\n\nThe voice note:\n\n" + ANSWERS["three_tasks"]["note"],
        SPLIT_SYSTEM_PROMPT,
        SPLIT_MODEL,
    )]


@pytest.mark.parametrize("error", [ClaudeCLIError("claude -p exited 1: not logged in"), FileNotFoundError("claude")])
def test_claude_failing_is_a_split_error(monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    def complete(prompt: str, *, system: str, model: str) -> ClaudeResult:
        raise error

    monkeypatch.setattr(voice, "claude_p_completion", complete)

    with pytest.raises(VoiceSplitError, match="Claude could not be reached"):
        split_voice_note("buy milk")


def test_a_note_asking_for_a_sticky_note_puts_it_after_its_tasks_in_the_words_it_should_say() -> None:
    assert _parsed("sticky_note_and_task") == [
        SplitTask(
            title="Call the plumber tomorrow about the leak",
            said="remind me to call the plumber tomorrow about the leak",
            notes="Tomorrow is 2026-11-12.",
        ),
        SplitTask(title="The gate code is 4412", said="Sticky note: the gate code is 4412", notes="", is_sticky_note=True),
    ]
    assert _parsed("note_to_self") == [
        SplitTask(
            title="The wifi password at the cabin is pinecone88",
            said="Note to self, the wifi password at the cabin is pinecone88",
            notes="",
            is_sticky_note=True,
        )
    ]


def test_a_sticky_note_said_in_a_colour_is_that_colour_and_any_other_is_yellow() -> None:
    note = "A pink sticky note saying call mum. Purple note: dentist at 3. Note to self, buy the red paint. Teal note: bins."
    answer = json.dumps({"tasks": [], "sticky_notes": [
        {"text": "Call mum", "said": "A pink sticky note saying call mum", "color": "pink"},
        {"text": "Dentist at 3", "said": "Purple note: dentist at 3", "color": "Violet"},
        {"text": "Buy the red paint", "said": "Note to self, buy the red paint", "color": ""},
        {"text": "Bins", "said": "Teal note: bins", "color": "teal"},
        {"text": "Odd", "said": "", "color": "chartreuse"},
    ]})

    entries = parse_split_answer(note, answer)

    assert [(entry.title, entry.color) for entry in entries] == [
        ("Call mum", "pink"),
        ("Dentist at 3", "purple"),
        ("Buy the red paint", "yellow"),
        ("Bins", "blue"),
        ("Odd", "yellow"),
    ]


def test_an_answer_with_no_sticky_notes_part_has_none() -> None:
    assert all(not task.is_sticky_note for task in _parsed("three_tasks"))


@pytest.mark.real_claude
@pytest.mark.timeout(180)
def test_real_claude_splits_a_note_into_its_jobs() -> None:
    note = "Remind me to email Priya the contract tonight, and also book a table for four at Nopa on Saturday."

    tasks = split_voice_note(note)

    assert len(tasks) == 2
    assert all(task.title for task in tasks)
    assert all(task.said is not None and task.said in note for task in tasks)
    assert not any(task.is_sticky_note for task in tasks)


@pytest.mark.real_claude
@pytest.mark.timeout(180)
def test_real_claude_makes_a_sticky_note_only_when_asked_for_one() -> None:
    note = "Make a sticky note that Sam's flight lands at 6:40 on Friday. And remind me to pick him up."

    entries = split_voice_note(note)

    (sticky,) = [entry for entry in entries if entry.is_sticky_note]
    assert "6:40" in sticky.title
    assert [entry.title for entry in entries if not entry.is_sticky_note]


@pytest.mark.real_claude
@pytest.mark.timeout(180)
def test_real_claude_hears_the_colour_a_sticky_note_should_be() -> None:
    note = "Make a blue sticky note that the wifi password is pinecone88. And a sticky note: buy the red paint."

    entries = split_voice_note(note)

    assert [(entry.is_sticky_note, entry.color) for entry in entries] == [(True, "blue"), (True, "yellow")]
    assert "blue" not in entries[0].title.lower() and "pinecone88" in entries[0].title
    assert "red paint" in entries[1].title.lower()


def test_a_task_asked_of_an_agent_is_handed_to_agents_and_one_asked_a_board_gets_one() -> None:
    note = "Have an agent compare flights to Lisbon. Plan the garden, add a whiteboard and stickies. Call mum."
    answer = json.dumps({"tasks": [
        {"title": "Compare flights to Lisbon", "said": "Have an agent compare flights to Lisbon", "agent": True},
        {"title": "Plan the garden", "said": "Plan the garden, add a whiteboard and stickies", "board": "both"},
        {"title": "Call mum", "said": "Call mum", "board": "a big one"},
    ]})

    entries = parse_split_answer(note, answer)

    assert [(entry.title, entry.for_agents, entry.board) for entry in entries] == [
        ("Compare flights to Lisbon", True, "none"),
        ("Plan the garden", False, "both"),
        ("Call mum", False, "none"),
    ]


@pytest.mark.real_claude
@pytest.mark.timeout(180)
def test_real_claude_hears_an_ask_for_an_agent_and_for_a_board() -> None:
    note = "Have an agent compare flights to Lisbon for March. Also plan the garden, add a whiteboard and stickies."

    entries = split_voice_note(note)

    assert [(entry.for_agents, entry.board) for entry in entries] == [(True, "none"), (False, "both")]
    assert "agent" not in entries[0].title.lower() and "whiteboard" not in entries[1].title.lower()


# -- keeping a note whole --------------------------------------------------------


def test_a_note_kept_whole_is_one_task_titled_with_the_note() -> None:
    task = whole_note_as_task("Email   Sarah\n and book\tthe dentist ")

    assert task == SplitTask(
        title="Email Sarah and book the dentist", said=None,
        notes="This voice note could not be split into separate tasks automatically.",
    )


def test_a_long_note_kept_whole_has_its_title_cut_to_fit() -> None:
    note = "word " * 100

    title = whole_note_as_task(note).title

    assert len(title) <= WHOLE_NOTE_TITLE_LENGTH
    assert title == note[: WHOLE_NOTE_TITLE_LENGTH - 3].rstrip() + "..."
    assert whole_note_as_task("x" * WHOLE_NOTE_TITLE_LENGTH).title == "x" * WHOLE_NOTE_TITLE_LENGTH


# -- redoing a task from what the owner actually said ---------------------------------------------------------


@pytest.mark.parametrize(
    "answer",
    [
        '{"title": " Sell my Olafur Arnalds tickets ", "notes": " Thursday "}',
        '```json\n{"title": "Sell my Olafur Arnalds tickets", "notes": "Thursday"}\n```',
    ],
    ids=["plain", "fenced"],
)
def test_a_redone_title_and_notes_are_read_from_claudes_answer(answer: str) -> None:
    assert parse_rewrite_answer(answer) == SplitTask(title="Sell my Olafur Arnalds tickets", said=None, notes="Thursday")


@pytest.mark.parametrize("answer", ['{"title": "  ", "notes": "x"}', '{"notes": "x"}', "Sure! Here it is."])
def test_an_answer_with_no_usable_title_is_an_error(answer: str) -> None:
    with pytest.raises(VoiceSplitError):
        parse_rewrite_answer(answer)


def test_redoing_a_task_asks_claude_with_what_was_heard_what_was_said_and_the_task(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[tuple[str, str, str]] = []

    def complete(prompt: str, *, system: str, model: str) -> ClaudeResult:
        asked.append((prompt, system, model))
        return ClaudeResult(text='{"title": "Sell my Olafur Arnalds tickets", "notes": ""}', cost_usd=0.001, usage=Usage(10, 20), raw={})

    monkeypatch.setattr(voice, "claude_p_completion", complete)

    redone = rewrite_from_correction("sell my tickets to all of our articles", "sell my Olafur Arnalds tickets", "Sell my tickets", "")

    assert redone == SplitTask(title="Sell my Olafur Arnalds tickets", said=None, notes="")
    assert asked == [
        (
            "What the speech model heard:\nsell my tickets to all of our articles\n\nWhat they actually said:\n"
            "sell my Olafur Arnalds tickets\n\nThe entry as it stands:\nTitle: Sell my tickets\nNotes: (none)",
            REWRITE_SYSTEM_PROMPT,
            SPLIT_MODEL,
        )
    ]


def test_claude_failing_to_redo_a_task_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def complete(prompt: str, *, system: str, model: str) -> ClaudeResult:
        raise ClaudeCLIError("claude -p exited 1: not logged in")

    monkeypatch.setattr(voice, "claude_p_completion", complete)

    with pytest.raises(VoiceSplitError, match="Claude could not be reached"):
        rewrite_from_correction("a", "b", "c", "")


@pytest.mark.real_claude
@pytest.mark.timeout(180)
def test_real_claude_redoes_a_misheard_task() -> None:
    redone = rewrite_from_correction(
        "I need to sell my tickets to all of our articles on Thursday.",
        "I need to sell my tickets to Olafur Arnalds on Thursday.",
        "Sell my tickets to all of our articles on Thursday",
        "",
    )

    assert "Olafur Arnalds" in redone.title
    assert "articles" not in redone.title


def test_the_words_saying_when_an_entry_is_for_come_back_apart_from_its_title() -> None:
    answer = json.dumps({"tasks": [
        {"title": "Call mum", "said": "remind me to call mum at 6", "when": "at 6"},
        {"title": "Feed the cat", "said": "feed the cat"},
    ]})
    timed, untimed = parse_split_answer("remind me to call mum at 6 and feed the cat", answer)
    assert (timed.title, timed.when) == ("Call mum", "at 6")
    assert (untimed.title, untimed.when) == ("Feed the cat", None)


def test_the_project_an_entry_is_said_to_be_for_comes_back_with_it() -> None:
    answer = json.dumps({
        "tasks": [{"title": "Book the ryokan", "said": "Japan: book the ryokan", "project": "Japan"}, {"title": "Feed the cat"}],
        "sticky_notes": [{"text": "Onsen towel", "project": "Japan"}],
    })
    booked, fed, towel = parse_split_answer("Japan: book the ryokan, feed the cat, and a note: onsen towel", answer)
    assert (booked.title, booked.project) == ("Book the ryokan", "Japan")
    assert fed.project is None
    assert (towel.title, towel.is_sticky_note, towel.project) == ("Onsen towel", True, "Japan")


def test_a_list_item_is_the_thing_not_the_asking() -> None:
    answer = json.dumps({"tasks": [
        {"title": "Add socks", "list": "the packing list"},
        {"title": "Add a dentist appointment", "list": ""},
    ]})
    socks, dentist = parse_split_answer("add socks to the packing list and add a dentist appointment", answer)
    assert (socks.title, dentist.title) == ("Socks", "Add a dentist appointment")
