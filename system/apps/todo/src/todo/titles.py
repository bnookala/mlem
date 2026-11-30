"""Short titles with Claude: a task typed or added as a long paragraph gets a short title, its full text kept.

A titler thread runs for the life of the app. Whenever the list changes it looks at the titles it has not looked at
yet (a task just typed, or added by an agent, and every task on a list made before short titles existed). A title
short enough is left as it is; a longer one goes to Claude, a batch at a time, for a short line in the writer's own
words, and the text as typed stays on the task as ``title_as_given``. A title the owner wrote or edited is never
touched. Adding a task never waits on it: the short title lands a few seconds later.
"""

import json
import threading
from collections.abc import Callable
from typing import Final

from loguru import logger
from pydantic import BaseModel, ValidationError

from todo.claude_p import ClaudeCLIError, claude_p_completion
from todo.models import Task
from todo.store import TodoStore
from todo.voice import json_body

TITLE_MODEL: Final[str] = "claude-haiku-5-5"

# A title this long or shorter is kept as it is.
SHORT_ENOUGH_LENGTH: Final[int] = 60
# Claude's title is cut to this, should it run long.
LONGEST_SHORT_TITLE: Final[int] = 80

TITLE_SYSTEM_PROMPT: Final[
    str
] = """You write short titles for entries on someone's to-do list. Each entry is what they typed as the task, often a whole paragraph with backstory.
Answer with JSON only, no prose and no code fence, in exactly this shape:
{"titles": {"<entry id>": "..."}}
- A short imperative line of at most 8 words saying what needs doing ("Get Mammoth Hotel bison for partner").
- Keep the one name, place, date, or amount that makes it recognisable; drop the backstory, feelings, and filler. The full text stays with the entry.
- Use the writer's own words where you can, and never add anything they did not say.
- No full stop at the end."""

# Tasks sent to Claude in one go.
BATCH_SIZE: Final[int] = 20
# How long to wait after Claude fails before asking again: the first wait, and the longest.
FIRST_RETRY_SECONDS: Final[float] = 60.0
LONGEST_RETRY_SECONDS: Final[float] = 3600.0
# The titler looks again at least this often, though nothing changed.
IDLE_LOOK_SECONDS: Final[float] = 300.0


class TitleError(Exception):
    """Claude could not be asked, or its answer was not usable."""


class _TitleAnswer(BaseModel):
    titles: dict[str, str]


def needs_short_title(task: Task) -> bool:
    return len(task.title) > SHORT_ENOUGH_LENGTH


def title_prompt(tasks: list[Task]) -> str:
    """What Claude is asked: each entry's id and the text typed as its title."""
    return "Entries:\n" + "\n".join(
        json.dumps({"id": task.id, "text": task.title}, ensure_ascii=False) for task in tasks
    )


def parse_title_answer(answer: str, task_ids: list[int]) -> dict[int, str]:
    """Claude's short title for each of ``task_ids`` it answered for, tidied; one it left out or left empty gets
    none, so its title stays as typed and it is not asked about again."""
    try:
        parsed = _TitleAnswer.model_validate(json.loads(json_body(answer)))
    except (json.JSONDecodeError, ValidationError) as error:
        raise TitleError(f"Claude's answer was not the expected JSON: {error}") from error
    titles = {}
    for task_id in task_ids:
        short = " ".join(parsed.titles.get(str(task_id), "").split()).rstrip(".")[:LONGEST_SHORT_TITLE].strip()
        if short:
            titles[task_id] = short
    return titles


def shorten_titles(tasks: list[Task]) -> dict[int, str]:
    """A short title for each task; raises ``TitleError``."""
    try:
        result = claude_p_completion(title_prompt(tasks), system=TITLE_SYSTEM_PROMPT, model=TITLE_MODEL)
    except (ClaudeCLIError, OSError) as error:
        raise TitleError(f"Claude could not be reached: {error}") from error
    logger.info("Shortened {} title(s) (cost ${})", len(tasks), result.cost_usd)
    return parse_title_answer(result.text, [task.id for task in tasks])


Shortener = Callable[[list[Task]], dict[int, str]]


class Titler:
    """Gives every long title a short one, as the list changes."""

    def __init__(self, store: TodoStore, shorten: Shortener = shorten_titles) -> None:
        self.store = store
        self.shorten = shorten
        self.stopping = threading.Event()
        self.retry_seconds = FIRST_RETRY_SECONDS

    def title_once(self) -> bool:
        """Look at one batch of titles; whether there was any. Raises ``TitleError`` when Claude fails."""
        pending = self.store.untitled_tasks(BATCH_SIZE)
        if not pending:
            return False
        too_long = [task for task in pending if needs_short_title(task)]
        answered = self.shorten(too_long) if too_long else {}
        # A "short" title no shorter than what was typed is no help: the task keeps its title.
        shortened = {
            task.id: answered[task.id]
            for task in too_long
            if task.id in answered and len(answered[task.id]) < len(task.title)
        }
        self.store.record_titles(pending, shortened)
        return True

    def run_forever(self) -> None:
        while not self.stopping.is_set():
            version = self.store.version
            try:
                if self.title_once():
                    self.retry_seconds = FIRST_RETRY_SECONDS
                    continue
            except TitleError as error:
                logger.warning(
                    "Could not shorten titles; trying again in {:.0f}s: {}",
                    self.retry_seconds,
                    error,
                )
                self.stopping.wait(self.retry_seconds)
                self.retry_seconds = min(self.retry_seconds * 2, LONGEST_RETRY_SECONDS)
                continue
            self.store.wait_for_change(version, IDLE_LOOK_SECONDS)

    def start(self) -> threading.Thread:
        thread = threading.Thread(target=self.run_forever, name="titler", daemon=True)
        thread.start()
        return thread
