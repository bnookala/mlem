"""A project as it is, for etch's project history: which of a task's, a note's and a drawn record's columns a saved
version keeps, and how a copy of a project's whiteboard gets ids of its own.

A saved version keeps everything that says what a thing is, and leaves out what only says when it was last touched or
looked at (``updated_at``, the owner's last-seen mark, the check that its title was shortened): looking at a task is
not a change to the project. A copy (a fork) gives every task, note and drawn record a new id, so nothing in it is
the original's, and every place a record names another one (a shape's parent, an arrow's ends, a picture's asset, a
concept's members) names the copy's.
"""

import re
import secrets
from typing import Any, Final

# A task's columns a version keeps (its id aside), in the order they are written back.
TASK_COLUMNS: Final[tuple[str, ...]] = (
    "title",
    "notes",
    "status",
    "for_agents",
    "source",
    "added_by",
    "voice_note_id",
    "said",
    "said_corrected",
    "labels",
    "labels_by_owner",
    "title_as_given",
    "kind",
    "list_id",
    "position",
    "made_for_task_id",
    "agents_reason",
    "agents_decided",
    "agent_id",
    "agent_name",
    "created_at",
    "done_at",
    "result",
    "pinned_at",
    "board",
    "notes_on_whiteboard",
    "agents_on_whiteboard",
    "agents_on_stickies",
    "project_id",
    "due_date",
    "due_time",
    "due_kind",
    "remind_before",
    "remind_at",
    "reminded_at",
    "starts_at",
    "color",
    "number",
    "origin",
    "canvas_ref",
)
EVENT_COLUMNS: Final[tuple[str, ...]] = (
    "id",
    "at",
    "actor",
    "actor_name",
    "agent_id",
    "kind",
    "text",
    "mentions_you",
    "edited_at",
    "ref_event_id",
)
NOTE_COLUMNS: Final[tuple[str, ...]] = (
    "text",
    "original_text",
    "x",
    "y",
    "source",
    "added_by",
    "voice_note_id",
    "said",
    "created_at",
    "task_id",
    "color",
    "project_id",
)
# What a project carries over to a copy of it: its look, and what it lets agents do.
PROJECT_COLUMNS: Final[tuple[str, ...]] = (
    "color",
    "icon",
    "labels",
    "agents_may_connect",
    "agents_on_tasks",
    "agents_on_lists",
    "agents_on_whiteboard",
    "agents_on_stickies",
    "notes_on_whiteboard",
    "graph_direction",
    "graph_hide_unlinked",
)

# An id tldraw gives a record: its kind, a colon, and the rest.
_RECORD_ID: Final[re.Pattern[str]] = re.compile(r"^(shape|binding|asset):[^\s]+$")
_ID_LETTERS: Final[str] = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"


def fresh_record_id(record_id: str) -> str:
    """A new id of the same kind as a drawn record's (``shape:``, ``binding:``, ``asset:``)."""
    kind = record_id.split(":", 1)[0] if _RECORD_ID.match(record_id) else "shape"
    return f"{kind}:" + "".join(secrets.choice(_ID_LETTERS) for _ in range(21))


def renamed(value: Any, ids: dict[str, str]) -> Any:
    """``value`` (a record, or any part of one) with every string that is one of ``ids``' keys replaced by its new id:
    a shape's parent, an arrow's two ends, a picture's asset, and anything else in it that names a record."""
    if isinstance(value, str):
        return ids.get(value, value)
    if isinstance(value, list):
        return [renamed(item, ids) for item in value]
    if isinstance(value, dict):
        return {key: renamed(item, ids) for key, item in value.items()}
    return value


def unique_code(wanted: str, taken: set[str], length: int = 4) -> str:
    """A project code no other project uses: ``wanted`` when it is free, else it with a digit or two in place of its
    last letters (EGFO, then EGF2, EGF3, ... EG10, ...)."""
    wanted = wanted.upper()[:length] or "P"
    if wanted not in taken:
        return wanted
    for number in range(2, 1000):
        digits = str(number)
        candidate = (wanted[: max(length - len(digits), 1)] + digits)[: max(length, len(digits) + 1)]
        if candidate not in taken:
            return candidate
    raise AssertionError("unreachable: fewer than a thousand projects share a code")
