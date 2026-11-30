"""Lists: reading "add eggs to the shopping list" out of what was typed, and Claude's say on who a new list is for.

Agents leave the owner's tasks alone unless the owner asks for one, and a list's items are tasks. A list the owner
makes (typed, or spoken) starts kept for them, and a decider thread, running for the life of the app, asks Claude
(Haiku) whether its wording asks for an agent to work through it, in which case agents may take its items, with
Claude's reason kept on the list for the page to show. The owner's own choice always wins: once they flip the switch,
Claude no longer decides. A list an agent makes says itself.
"""

import json
import re
import threading
from collections.abc import Callable
from typing import Final

from loguru import logger
from pydantic import BaseModel, ValidationError

from todo.claude_p import ClaudeCLIError, claude_p_completion
from todo.models import TaskDetail
from todo.store import TodoStore, list_name_key
from todo.voice import json_body

DECIDE_MODEL: Final[str] = "claude-haiku-5-5"

DECIDE_SYSTEM_PROMPT: Final[
    str
] = """You decide who works through a list on someone's to-do list: the person themself, or an AI agent that can browse the web, research, compare, write, and fill in forms for them.
Answer with JSON only, no prose and no code fence, in exactly this shape:
{"for_agents": true, "why": "..."}
- Agents leave the person's lists alone unless the person asks for one. Say true only when the list's name, instructions or items ask for an agent (or AI, an assistant, Claude) to do the work, as in "have an agent compare these" or "for the agent: find prices".
- Say false for every other list, even one that reads like work an agent could do (research, comparing options, drafting): the person hands that over themself when they want to. Groceries, packing, chores, errands and the like are always false.
- why: one short sentence for the person, saying what about the list decided it ("Asks for an agent to compare the options." or "Nothing in it asks for an agent.")."""

# How much of a list Claude sees: its first items and the start of its instructions.
ITEMS_SHOWN: Final[int] = 20
INSTRUCTIONS_EXCERPT: Final[int] = 500
BATCH_SIZE: Final[int] = 5
FIRST_RETRY_SECONDS: Final[float] = 60.0
LONGEST_RETRY_SECONDS: Final[float] = 3600.0
IDLE_LOOK_SECONDS: Final[float] = 300.0

# "add eggs to the shopping list", "put milk and bread on my groceries list", "add Sarah to the wedding guest list".
_ADD_TO_LIST = re.compile(
    r"^\s*(?:please\s+)?(?:add|put)\s+(?P<items>.+?)\s+(?:to|on|onto|in|into)\s+(?P<list>(?:the\s+|my\s+|our\s+)?.+?)\s*[.!]?\s*$",
    re.IGNORECASE,
)
_ITEM_SEPARATORS = re.compile(r"\s*(?:,|;|\band\b|&)\s*", re.IGNORECASE)


class ListDecideError(Exception):
    """Claude could not be asked, or its answer was not usable."""


class AddToList(BaseModel):
    """What "add ... to ... list" asked for: the items, and the list's name as it was said."""

    items: list[str]
    list_name: str


def split_items(text: str) -> list[str]:
    """The items in "eggs, milk and bread": each tidied and starting with a capital."""
    items = [" ".join(part.split()) for part in _ITEM_SEPARATORS.split(text)]
    return [item[:1].upper() + item[1:] for item in items if item]


def parse_add_to_list(text: str, is_known_list: Callable[[str], bool]) -> AddToList | None:
    """The items and list in "add eggs to the shopping list", or None when the text is not that. The list's name must
    end in "list", or be the name of a list there already, so "add a lock to the shed door" stays a task."""
    match = _ADD_TO_LIST.match(text)
    if match is None:
        return None
    list_name = match.group("list").strip()
    is_named_list = bool(re.search(r"\blist$", list_name, re.IGNORECASE))
    if not list_name_key(list_name) or not (is_named_list or is_known_list(list_name)):
        return None
    items = split_items(match.group("items"))
    return AddToList(items=items, list_name=list_name) if items else None


class _DecideAnswer(BaseModel):
    for_agents: bool
    why: str = ""


def decide_prompt(listing: TaskDetail) -> str:
    """What Claude is asked: the list's name, the start of its instructions, and its first items."""
    entry = {
        "list": listing.title,
        "instructions": listing.notes[:INSTRUCTIONS_EXCERPT],
        "items": [item.title for item in listing.items[:ITEMS_SHOWN]],
    }
    return json.dumps(entry, ensure_ascii=False)


def parse_decide_answer(answer: str) -> tuple[bool, str]:
    try:
        parsed = _DecideAnswer.model_validate(json.loads(json_body(answer)))
    except (json.JSONDecodeError, ValidationError) as error:
        raise ListDecideError(f"Claude's answer was not the expected JSON: {error}") from error
    return parsed.for_agents, " ".join(parsed.why.split())


def decide_for_agents(listing: TaskDetail) -> tuple[bool, str]:
    """Whether agents may work through the list, and why, in a sentence for the owner; raises ``ListDecideError``."""
    try:
        result = claude_p_completion(decide_prompt(listing), system=DECIDE_SYSTEM_PROMPT, model=DECIDE_MODEL)
    except (ClaudeCLIError, OSError) as error:
        raise ListDecideError(f"Claude could not be reached: {error}") from error
    logger.info("Decided who list {} is for (cost ${})", listing.id, result.cost_usd)
    return parse_decide_answer(result.text)


Decider = Callable[[TaskDetail], tuple[bool, str]]


class ListDecider:
    """Gives Claude's say on agents for every list the owner made, as the list changes."""

    def __init__(self, store: TodoStore, decide: Decider = decide_for_agents) -> None:
        self.store = store
        self.decide = decide
        self.stopping = threading.Event()
        self.retry_seconds = FIRST_RETRY_SECONDS

    def decide_once(self) -> bool:
        """Decide one batch of lists; whether there was any. Raises ``ListDecideError`` when Claude fails."""
        pending = self.store.undecided_lists(BATCH_SIZE)
        for listing in pending:
            for_agents, why = self.decide(listing)
            self.store.record_agents_decision(listing.id, for_agents, why)
        return bool(pending)

    def run_forever(self) -> None:
        while not self.stopping.is_set():
            version = self.store.version
            try:
                if self.decide_once():
                    self.retry_seconds = FIRST_RETRY_SECONDS
                    continue
            except ListDecideError as error:
                logger.warning(
                    "Could not decide who a list is for; trying again in {:.0f}s: {}", self.retry_seconds, error
                )
                self.stopping.wait(self.retry_seconds)
                self.retry_seconds = min(self.retry_seconds * 2, LONGEST_RETRY_SECONDS)
                continue
            self.store.wait_for_change(version, IDLE_LOOK_SECONDS)

    def start(self) -> threading.Thread:
        thread = threading.Thread(target=self.run_forever, name="list-decider", daemon=True)
        thread.start()
        return thread
