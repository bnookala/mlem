"""What the owner typed in the add box besides the task itself: an ask for an agent to do it ("have an agent compare
flights to Lisbon") and an ask for a board of its own ("plan the garden, add a whiteboard and stickies"). Both are
taken off the title, as a voice note's are."""

import re
from typing import Final

from imbue.imbue_common.frozen_model import FrozenModel

from todo.models import TaskBoard

# "have an agent compare flights", "get the AI to find a plumber", "ask Claude to draft the invite".
_AGENT_ASK: Final = re.compile(
    r"^\s*(?:please\s+)?(?:have|get|ask|let)\s+(?:an?\s+|the\s+|my\s+)?(?:agent|ai|assistant|claude)\s+(?:to\s+)?(?P<rest>\S.*)$",
    re.IGNORECASE,
)
# "add a task to plan the garden": the add box adds a task anyway.
_TASK_ASK: Final = re.compile(r"^\s*(?:please\s+)?(?:add|make|create)\s+(?:a\s+|an\s+)?task\s+(?:to\s+)?(?P<rest>\S.*)$", re.IGNORECASE)
_BOARD_WORD: Final = r"(?:a\s+|an\s+|some\s+)?(?P<{name}>whiteboard|white\s+board|stickies|sticky\s+notes)"
# ", add a whiteboard", "and add stickies", ", add whiteboard and stickies", at the end of what was typed. Only an
# "add" (or "give it") asks: "buy pens and sticky notes" is shopping.
_BOARD_ASK: Final = re.compile(
    r"[\s,;:.-]*(?:\band\s+)?\b(?:add|give\s+it)\s+"
    + _BOARD_WORD.format(name="first")
    + r"(?:\s*(?:and|&|\+|,)\s*"
    + _BOARD_WORD.format(name="second")
    + r")?\s*[.!]?\s*$",
    re.IGNORECASE,
)


class TypedTask(FrozenModel):
    """A task as typed, with the asks around it taken off its title."""

    title: str
    for_agents: bool = False
    board: TaskBoard = "none"


def _board_of(words: list[str]) -> TaskBoard:
    kinds = {"whiteboard" if "white" in word.lower() else "stickies" for word in words}
    if kinds == {"whiteboard", "stickies"}:
        return "both"
    return "whiteboard" if "whiteboard" in kinds else "stickies"


def read_typed_task(text: str) -> TypedTask:
    """The task in ``text``: handed to agents when it asks for an agent, with a board when it asks for one."""
    title = " ".join(text.split())
    board: TaskBoard = "none"
    asked_board = _BOARD_ASK.search(title)
    if asked_board is not None and asked_board.start() > 0:
        board = _board_of([word for word in asked_board.group("first", "second") if word])
        title = title[: asked_board.start()].rstrip(" ,;:.-")
    asked_task = _TASK_ASK.match(title)
    if asked_task is not None:
        title = asked_task.group("rest")
    asked_agent = _AGENT_ASK.match(title)
    if asked_agent is not None:
        title = asked_agent.group("rest")
    title = title.strip()
    title = title[:1].upper() + title[1:] if asked_agent is not None or asked_task is not None else title
    return TypedTask(title=title or " ".join(text.split()), for_agents=asked_agent is not None, board=board)
