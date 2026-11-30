"""Shortening a sticky note with Claude, when the owner asks: a note too long to read on the board gets a shorter
wording that fits, and the note keeps what it said before (``original_text``), so the owner can put it back."""

import json
from typing import Final

from loguru import logger
from pydantic import BaseModel, ValidationError

from todo.claude_p import ClaudeCLIError, claude_p_completion
from todo.voice import json_body

SHORTEN_MODEL: Final[str] = "claude-haiku-5-5"

# About what fits on a note on the board at the size it is drawn.
SHORT_NOTE_LENGTH: Final[int] = 140

SHORTEN_SYSTEM_PROMPT: Final[str] = f"""You shorten a sticky note on someone's board so it fits on a small square note.
Answer with JSON only, no prose and no code fence, in exactly this shape:
{{"text": "..."}}
- At most {SHORT_NOTE_LENGTH} characters. Use short lines or "; " between points, never a heading.
- Keep every name, number, date, time, place, code, and amount exactly as written; drop backstory, filler, and repetition.
- Use the writer's own words where you can, and never add anything they did not write.
- If it already fits, answer it as it is."""


class ShortenError(Exception):
    """Claude could not be asked, or its answer was not usable."""


class _ShortenAnswer(BaseModel):
    text: str


def parse_shorten_answer(answer: str) -> str:
    """Claude's shorter wording; raises ``ShortenError`` when the answer is not the asked-for JSON or is empty."""
    try:
        parsed = _ShortenAnswer.model_validate(json.loads(json_body(answer)))
    except (json.JSONDecodeError, ValidationError) as error:
        raise ShortenError(f"Claude's answer was not the expected JSON: {error}") from error
    text = parsed.text.strip()
    if not text:
        raise ShortenError("Claude's answer was empty.")
    return text


def shorten_note(text: str) -> str:
    """A shorter wording of a sticky note; raises ``ShortenError``."""
    try:
        result = claude_p_completion("The note:\n\n" + text, system=SHORTEN_SYSTEM_PROMPT, model=SHORTEN_MODEL)
    except (ClaudeCLIError, OSError) as error:
        raise ShortenError(f"Claude could not be reached: {error}") from error
    logger.info(
        "Shortened a sticky note of {} characters (cost ${})",
        len(text),
        result.cost_usd,
    )
    return parse_shorten_answer(result.text)
