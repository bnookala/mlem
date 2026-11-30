"""Labelling tasks with Claude: short labels for what kind of thing each task is, reusing the list's own.

A labeller thread runs for the life of the app. Whenever the list changes it looks for tasks with no labels yet (a task
just typed, spoken, or added by an agent, a task whose voice note the owner corrected, and every task on a list made
before labels existed) and asks Claude for theirs, a batch at a time. Adding a task never waits on it: the labels
land a few seconds later, and the page shows them as the list updates.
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

LABEL_MODEL: Final[str] = "claude-haiku-5-5"

LABEL_SYSTEM_PROMPT: Final[str] = """You sort the entries on someone's to-do list under short labels, so they can see at a glance what kind of thing each one is and filter by it.
Answer with JSON only, no prose and no code fence, in exactly this shape:
{"labels": {"<entry id>": ["Label"]}}
- Give every entry one label, or two when it plainly belongs to two areas. Never more than two.
- Reuse a label from the labels already in use whenever one fits, spelled exactly as given. Make a new one only when none fits.
- A new label is one or two words in Title Case naming a broad area of life or kind of job, such as Home, Errands, Shopping, Money, Health, Work, Travel, Events, Family, Admin, Car.
- Never a label that fits only one entry: tickets for a concert are Events, not "Concert Tickets"."""

# Tasks sent to Claude in one go.
BATCH_SIZE: Final[int] = 25
# How much of a task's notes Claude sees; the title carries most of it.
NOTES_EXCERPT_LENGTH: Final[int] = 300
# How long to wait after Claude fails before asking again: the first wait, and the longest.
FIRST_RETRY_SECONDS: Final[float] = 60.0
LONGEST_RETRY_SECONDS: Final[float] = 3600.0
# The labeller looks again at least this often, though nothing changed.
IDLE_LOOK_SECONDS: Final[float] = 300.0


class LabelError(Exception):
    """Claude could not be asked, or its answer was not usable."""


class _LabelAnswer(BaseModel):
    labels: dict[str, list[str]]


def label_prompt(tasks: list[Task], known: list[str]) -> str:
    """What Claude is asked: the labels in use, then each task's id, title, and the start of its notes."""
    entries = [
        {"id": task.id, "title": task.title, "notes": task.notes[:NOTES_EXCERPT_LENGTH]}
        | ({"said": task.said_corrected} if task.said_corrected else {})
        for task in tasks
    ]
    in_use = ", ".join(known) if known else "none yet"
    lines = "\n".join(json.dumps(entry, ensure_ascii=False) for entry in entries)
    return f"Labels already in use: {in_use}\n\nEntries:\n{lines}"


def parse_label_answer(answer: str, task_ids: list[int]) -> dict[int, list[str]]:
    """Claude's labels for each of ``task_ids``; a task it left out gets none, so it is not asked about again."""
    try:
        parsed = _LabelAnswer.model_validate(json.loads(json_body(answer)))
    except (json.JSONDecodeError, ValidationError) as error:
        raise LabelError(f"Claude's answer was not the expected JSON: {error}") from error
    return {task_id: parsed.labels.get(str(task_id), [])[:2] for task_id in task_ids}


def choose_labels(tasks: list[Task], known: list[str]) -> dict[int, list[str]]:
    """Labels for each task, reusing ``known`` where they fit; raises ``LabelError``."""
    try:
        result = claude_p_completion(label_prompt(tasks, known), system=LABEL_SYSTEM_PROMPT, model=LABEL_MODEL)
    except (ClaudeCLIError, OSError) as error:
        raise LabelError(f"Claude could not be reached: {error}") from error
    logger.info("Labelled {} task(s) (cost ${})", len(tasks), result.cost_usd)
    return parse_label_answer(result.text, [task.id for task in tasks])


Chooser = Callable[[list[Task], list[str]], dict[int, list[str]]]


class Labeller:
    """Labels every task that has none, as the list changes."""

    def __init__(self, store: TodoStore, choose: Chooser = choose_labels) -> None:
        self.store = store
        self.choose = choose
        self.stopping = threading.Event()
        self.retry_seconds = FIRST_RETRY_SECONDS

    def label_once(self) -> bool:
        """Label one batch of unlabelled tasks; whether there was any. Raises ``LabelError`` when Claude fails."""
        pending = self.store.unlabelled_tasks(BATCH_SIZE)
        if not pending:
            return False
        self.store.record_labels(self.choose(pending, self.store.known_labels()))
        return True

    def run_forever(self) -> None:
        while not self.stopping.is_set():
            version = self.store.version
            try:
                if self.label_once():
                    self.retry_seconds = FIRST_RETRY_SECONDS
                    continue
            except LabelError as error:
                logger.warning("Could not label tasks; trying again in {:.0f}s: {}", self.retry_seconds, error)
                self.stopping.wait(self.retry_seconds)
                self.retry_seconds = min(self.retry_seconds * 2, LONGEST_RETRY_SECONDS)
                continue
            self.store.wait_for_change(version, IDLE_LOOK_SECONDS)

    def start(self) -> threading.Thread:
        thread = threading.Thread(target=self.run_forever, name="labeller", daemon=True)
        thread.start()
        return thread
