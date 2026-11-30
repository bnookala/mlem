"""Shortening a sticky note with Claude: what Claude is asked, reading its answer, and (once) the real Claude."""

from typing import Any

import pytest

from todo import note_shortener
from todo.claude_p import ClaudeCLIError, ClaudeResult, Usage
from todo.note_shortener import (
    SHORT_NOTE_LENGTH,
    SHORTEN_MODEL,
    SHORTEN_SYSTEM_PROMPT,
    ShortenError,
    parse_shorten_answer,
    shorten_note,
)

LONG_NOTE = (
    "Idea: a weekly review every Sunday evening, with the calendar open, going through every open loop, writing down "
    "what got done and what slipped, and then choosing the three things that matter most for the coming week so "
    "Monday starts with a plan rather than a scramble through email and messages."
)


def test_claudes_shorter_wording_is_read_from_its_json_fenced_or_not() -> None:
    assert parse_shorten_answer('{"text": " Sunday review: pick 3 priorities "}') == "Sunday review: pick 3 priorities"
    assert parse_shorten_answer('```json\n{"text": "Gate 4412"}\n```') == "Gate 4412"


@pytest.mark.parametrize("answer", ["Sunday review.", '{"short": "x"}', '{"text": "  "}'])
def test_an_answer_that_is_not_a_wording_is_an_error(answer: str) -> None:
    with pytest.raises(ShortenError):
        parse_shorten_answer(answer)


def test_the_note_is_asked_of_the_chosen_model_with_the_shortening_instructions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: dict[str, Any] = {}

    def complete(prompt: str, *, system: str, model: str) -> ClaudeResult:
        asked.update(prompt=prompt, system=system, model=model)
        return ClaudeResult(text='{"text": "Sunday review"}', cost_usd=0.001, usage=Usage(10, 5), raw={})

    monkeypatch.setattr(note_shortener, "claude_p_completion", complete)

    assert shorten_note(LONG_NOTE) == "Sunday review"
    assert (asked["system"], asked["model"]) == (SHORTEN_SYSTEM_PROMPT, SHORTEN_MODEL)
    assert asked["prompt"].endswith(LONG_NOTE)


def test_claude_out_of_reach_is_a_shorten_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def complete(prompt: str, *, system: str, model: str) -> ClaudeResult:
        raise ClaudeCLIError("no credentials")

    monkeypatch.setattr(note_shortener, "claude_p_completion", complete)

    with pytest.raises(ShortenError, match="Claude could not be reached"):
        shorten_note(LONG_NOTE)


@pytest.mark.real_claude
@pytest.mark.timeout(180)
def test_real_claude_shortens_a_long_note_keeping_its_numbers() -> None:
    short = shorten_note(LONG_NOTE + " Budget 45 minutes, starting at 7:30.")

    assert len(short) <= SHORT_NOTE_LENGTH + 20
    assert "7:30" in short
