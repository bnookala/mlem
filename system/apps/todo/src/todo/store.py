"""The to-do list's saved state: tasks, their activity threads, and the voice notes they came from.

One SQLite file under the app's data directory, reached through one connection held under one lock. The list is one
person's, so traffic is light, and the lock is what makes a claim atomic: two agents asking for the same task at
once get one yes and one no. A version number moves on every write, and ``wait_for_change`` blocks a caller until it
does, which is how the page updates live and how an agent waits for its next task.
"""

import json
import re
import secrets
import sqlite3
import threading
import time
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone, tzinfo
from datetime import time as TimeOfDay
from pathlib import Path
from typing import Any, Literal, TypeVar

from imbue.imbue_common.frozen_model import FrozenModel

from todo.board import Spot, first_free_slot, nearest_free_spot, note_shape_id
from todo.links import link, task_link
from todo.models import (
    DEFAULT_PROJECT_NAME,
    MAX_PROJECT_LABELS,
    NOTE_COLORS,
    PROJECT_ICONS,
    BoardDrawing,
    BoardPart,
    CanvasRef,
    DependencyRef,
    ListContext,
    MacApp,
    MacCode,
    MacDisconnected,
    NoteColor,
    NoteEdit,
    Project,
    ProjectEdit,
    SearchHit,
    Settings,
    SettingsEdit,
    ShapeAuthor,
    StickyNote,
    Task,
    TaskBoard,
    TaskDetail,
    TaskEdit,
    TaskEvent,
    TaskOrigin,
    VoiceHelper,
    VoiceHelperReport,
    VoiceNote,
    Work,
)
from todo.snapshots import (
    EVENT_COLUMNS,
    NOTE_COLUMNS,
    PROJECT_COLUMNS,
    TASK_COLUMNS,
    fresh_record_id,
    renamed,
    unique_code,
)
from todo.when import DueKind, When, describe_due, read_when_words
from todo.whiteboard import with_authors

# An agent holding a task that goes this long without a word (and with no question pending) loses it: the task goes
# back to open so another agent can pick it up, its thread intact.
CLAIM_TIMEOUT = timedelta(hours=1)

# A voice note no task points at (nothing to do was heard in it, or the owner deleted every task it became) is kept
# this long and then let go when the next note arrives: the owner has no other way to clear it. A note still waiting
# to be split is kept whatever its age.
ORPHANED_VOICE_NOTE_RETENTION = timedelta(days=90)

# A code that connects mlem's Mac app: its letters (none that read as another), how many, and how long it works.
MAC_CODE_LETTERS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
MAC_CODE_LENGTH = 8
MAC_CODE_LIFETIME = timedelta(minutes=15)
# A connected Mac app reaches the list at least every minute while it runs; seen within this, it is open now.
MAC_OPEN_WITHIN = timedelta(seconds=150)
# How often a Mac app's last sighting is written down (it reaches the list many times a minute).
MAC_SEEN_EVERY_SECONDS = 30.0

_SCHEMA = """
CREATE TABLE IF NOT EXISTS voice_notes (
    id TEXT PRIMARY KEY,
    text TEXT NOT NULL,
    device TEXT NOT NULL,
    heard_at TEXT NOT NULL,
    received_at TEXT NOT NULL,
    submitted_by TEXT NOT NULL,
    split_status TEXT NOT NULL,
    split_detail TEXT NOT NULL DEFAULT '',
    raw_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,
    for_agents INTEGER NOT NULL DEFAULT 1,
    source TEXT NOT NULL,
    added_by TEXT NOT NULL,
    voice_note_id TEXT REFERENCES voice_notes(id),
    said TEXT,
    said_corrected TEXT,
    owner_seen_event_id INTEGER NOT NULL DEFAULT 0,
    labels TEXT,
    labels_by_owner INTEGER NOT NULL DEFAULT 0,
    title_as_given TEXT,
    title_checked INTEGER NOT NULL DEFAULT 0,
    kind TEXT NOT NULL DEFAULT 'task',
    list_id INTEGER REFERENCES tasks(id) ON DELETE CASCADE,
    position INTEGER NOT NULL DEFAULT 0,
    made_for_task_id INTEGER REFERENCES tasks(id) ON DELETE SET NULL,
    agents_reason TEXT,
    agents_decided INTEGER NOT NULL DEFAULT 1,
    agent_id TEXT,
    agent_name TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    activity_at TEXT,
    done_at TEXT,
    result TEXT,
    pinned_at TEXT,
    board TEXT NOT NULL DEFAULT 'none',
    notes_on_whiteboard INTEGER NOT NULL DEFAULT 1,
    agents_on_whiteboard INTEGER NOT NULL DEFAULT 1,
    agents_on_stickies INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    at TEXT NOT NULL,
    actor TEXT NOT NULL,
    actor_name TEXT NOT NULL,
    agent_id TEXT,
    kind TEXT NOT NULL,
    text TEXT NOT NULL DEFAULT '',
    mentions_you INTEGER NOT NULL DEFAULT 0,
    edited_at TEXT,
    ref_event_id INTEGER
);
CREATE INDEX IF NOT EXISTS events_by_task ON events(task_id, id);
CREATE TABLE IF NOT EXISTS event_edits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
    at TEXT NOT NULL,
    previous_text TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS tasks_by_voice_note ON tasks(voice_note_id);
CREATE TABLE IF NOT EXISTS sticky_notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    text TEXT NOT NULL,
    original_text TEXT,
    x INTEGER NOT NULL,
    y INTEGER NOT NULL,
    source TEXT NOT NULL,
    added_by TEXT NOT NULL,
    voice_note_id TEXT REFERENCES voice_notes(id),
    said TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    task_id INTEGER REFERENCES tasks(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS board_records (
    id TEXT PRIMARY KEY,
    record TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    task_id INTEGER REFERENCES tasks(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS board_settings (
    name TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS voice_helpers (
    agent_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    device TEXT NOT NULL,
    state TEXT NOT NULL,
    detail TEXT NOT NULL,
    hotkey TEXT NOT NULL,
    speech_model TEXT NOT NULL,
    helper_version TEXT NOT NULL,
    reported_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS mac_apps (
    agent_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    device TEXT NOT NULL,
    connected_at TEXT NOT NULL,
    seen_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS mac_codes (
    code TEXT PRIMARY KEY,
    expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS calendar_events (
    task_id INTEGER PRIMARY KEY,
    event_id TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    html_link TEXT NOT NULL DEFAULT '',
    synced_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS dependencies (
    blocker_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    blocked_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    added_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (blocker_id, blocked_id)
);
CREATE INDEX IF NOT EXISTS dependencies_by_blocked ON dependencies(blocked_id);
CREATE TABLE IF NOT EXISTS projects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    color TEXT NOT NULL DEFAULT 'blue',
    icon TEXT NOT NULL DEFAULT '',
    labels TEXT NOT NULL DEFAULT '[]',
    is_default INTEGER NOT NULL DEFAULT 0,
    agents_may_connect INTEGER NOT NULL DEFAULT 1,
    agents_on_tasks INTEGER NOT NULL DEFAULT 1,
    agents_on_lists INTEGER NOT NULL DEFAULT 1,
    agents_on_whiteboard INTEGER NOT NULL DEFAULT 1,
    agents_on_stickies INTEGER NOT NULL DEFAULT 1,
    notes_on_whiteboard INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""

# Columns added after the first lists were made; a list made before them gets them when it is next opened.
_LATER_COLUMNS = {
    "tasks": [
        ("said_corrected", "TEXT"),
        ("owner_seen_event_id", "INTEGER NOT NULL DEFAULT 0"),
        ("labels", "TEXT"),
        ("labels_by_owner", "INTEGER NOT NULL DEFAULT 0"),
        ("title_as_given", "TEXT"),
        ("title_checked", "INTEGER NOT NULL DEFAULT 0"),
        ("kind", "TEXT NOT NULL DEFAULT 'task'"),
        ("list_id", "INTEGER REFERENCES tasks(id) ON DELETE CASCADE"),
        ("position", "INTEGER NOT NULL DEFAULT 0"),
        ("made_for_task_id", "INTEGER REFERENCES tasks(id) ON DELETE SET NULL"),
        ("agents_reason", "TEXT"),
        ("agents_decided", "INTEGER NOT NULL DEFAULT 1"),
        ("pinned_at", "TEXT"),
        ("board", "TEXT NOT NULL DEFAULT 'none'"),
        ("notes_on_whiteboard", "INTEGER NOT NULL DEFAULT 1"),
        ("agents_on_whiteboard", "INTEGER NOT NULL DEFAULT 1"),
        ("agents_on_stickies", "INTEGER NOT NULL DEFAULT 1"),
        # Every task is in a project; one from before projects is put in the default project when the list opens.
        ("project_id", "INTEGER REFERENCES projects(id) ON DELETE CASCADE"),
        # When it is for: its day and time in the owner's zone, whether that is a deadline, and the reminder. starts_at
        # is the day's start (or the time) as a moment, remind_at when the reminder goes, and reminded_at the remind_at
        # it last went for (so moving the time sends it again).
        ("due_date", "TEXT"),
        ("due_time", "TEXT"),
        ("due_kind", "TEXT NOT NULL DEFAULT 'on'"),
        ("remind_before", "INTEGER"),
        ("remind_at", "TEXT"),
        ("reminded_at", "TEXT"),
        ("starts_at", "TEXT"),
        # The colour the owner picked for it (null: its project's), and its number in its project (MOHO-8's 8).
        ("color", "TEXT"),
        ("number", "INTEGER"),
        # Where it came from outside mlem (etch: the conversation and message, with a link back) and the parts of its
        # project's whiteboard it was made from, each as JSON (null: none).
        ("origin", "TEXT"),
        ("canvas_ref", "TEXT"),
    ],
    "events": [("mentions_you", "INTEGER NOT NULL DEFAULT 0"), ("edited_at", "TEXT"), ("ref_event_id", "INTEGER")],
    # A task's own board: its notes and what is drawn on it, which go with the task. Both are in a project too (the
    # task's, or the project whose own board they are on).
    "sticky_notes": [
        ("task_id", "INTEGER REFERENCES tasks(id) ON DELETE CASCADE"),
        ("color", "TEXT NOT NULL DEFAULT 'yellow'"),
        ("project_id", "INTEGER REFERENCES projects(id) ON DELETE CASCADE"),
    ],
    "board_records": [
        ("task_id", "INTEGER REFERENCES tasks(id) ON DELETE CASCADE"),
        ("project_id", "INTEGER REFERENCES projects(id) ON DELETE CASCADE"),
    ],
    # The short code the owner chose for a project (empty: made from its name); the last number a task in it was given
    # (numbers are never handed out twice); and how its dependency graph is drawn.
    "projects": [
        ("code", "TEXT NOT NULL DEFAULT ''"),
        ("last_number", "INTEGER NOT NULL DEFAULT 0"),
        ("graph_direction", "TEXT NOT NULL DEFAULT 'down'"),
        ("graph_hide_unlinked", "INTEGER NOT NULL DEFAULT 1"),
        ("graph_open_lists", "TEXT NOT NULL DEFAULT '[]'"),
    ],
}

# A project's board settings, which the page first kept as named values (before projects) and that a list from
# then carries over into its default project the first time it opens with projects.
_SETTING_DEFAULTS: dict[str, Any] = {"notes_on_whiteboard": True, "agents_on_whiteboard": True, "agents_on_stickies": True}
# What a project says about agents, each on until the owner turns it off.
_PROJECT_SWITCHES = (
    "agents_may_connect",
    "agents_on_tasks",
    "agents_on_lists",
    "agents_on_whiteboard",
    "agents_on_stickies",
    "notes_on_whiteboard",
)
# A colour as kept (text), as one of the palette's.
_COLOR_BY_NAME: dict[str, NoteColor] = {color: color for color in NOTE_COLORS}
# How many hits a search answers at most.
SEARCH_LIMIT = 30

# What a task's board keeps once one part of it is removed.
_BOARD_WITHOUT: dict[tuple[str, str], str] = {
    ("both", "whiteboard"): "stickies",
    ("both", "stickies"): "whiteboard",
    ("whiteboard", "whiteboard"): "none",
    ("stickies", "stickies"): "none",
}

# What the owner does on a task that the agent working it (or that finished it) should hear about.
_OWNER_FOLLOW_UPS = ("reply", "edited", "corrected")

# A project's say on agents, for a query over tasks joined to projects: whether agents may see the project at all,
# and whether they may work on a task in it (an item on a list goes by the project's say on lists).
_AGENT_MAY_SEE = "projects.agents_may_connect = 1"
_AGENT_MAY_WORK = (
    "projects.agents_may_connect = 1 AND "
    "(CASE WHEN tasks.list_id IS NULL THEN projects.agents_on_tasks ELSE projects.agents_on_lists END) = 1"
)
# Where search looks, and in what order the kinds of thing found come back.
_SEARCH_ORDER = {"project": 0, "label": 1, "list": 2, "task": 3, "note": 4}

_T = TypeVar("_T")

# A task carries at most this many labels, each at most this long.
MAX_LABELS = 3
# The words a task from etch was made from are kept up to this long.
MAX_ORIGIN_QUOTE = 1000
MAX_LABEL_LENGTH = 30


class TaskNotFoundError(Exception):
    """No task has that id."""


class VoiceNoteNotFoundError(Exception):
    """No voice note has that id."""


class NoteNotFoundError(Exception):
    """No sticky note has that id."""


class ProjectNotFoundError(Exception):
    """No project has that id."""


class TaskConflictError(Exception):
    """The task is not in a state that allows this; the message says why, in words for the caller."""


class Actor(FrozenModel):
    """Who is acting on the list: the owner, or an agent known by its id."""

    kind: Literal["you", "agent"]
    name: str
    agent_id: str | None = None


YOU = Actor(kind="you", name="You")


class SplitTask(FrozenModel):
    """One task a voice note was split into, or (with ``list_name``) one item to add to the list of that name, or
    (with ``is_sticky_note``) a sticky note saying ``title``, in ``color``. A task the speaker asked an agent to do is
    ``for_agents``, and one they asked a board for has ``board``."""

    title: str
    said: str | None
    notes: str
    list_name: str | None = None
    is_sticky_note: bool = False
    for_agents: bool = False
    board: TaskBoard = "none"
    color: NoteColor = "yellow"
    when: str | None = None
    project: str | None = None


class Due(FrozenModel):
    """When a task is for: its day, its time of day (if any), whether that is a deadline, and how many minutes before
    its time the owner is reminded (None: not at all; a day with no time is in the morning summary instead)."""

    due_date: date
    due_time: TimeOfDay | None = None
    kind: DueKind = "on"
    remind_before: int | None = None


def due_from_when(when: When) -> Due:
    """A day and time read from words, as kept: a time of day is reminded of at that time."""
    return Due(due_date=when.due_date, due_time=when.due_time, kind=when.kind, remind_before=0 if when.due_time else None)


class CalendarEventRecord(FrozenModel):
    """The calendar event that stands for a task, and what it said when last written."""

    event_id: str
    fingerprint: str
    html_link: str


class AlertEvent(FrozenModel):
    """Something an agent did on a task that the owner hears of on their phone."""

    event_id: int
    kind: str
    actor_name: str
    text: str
    mentions_you: bool
    task_id: int
    task_title: str


# What an agent does that the owner hears of at once: it asks them something, finishes, or gives a task back.
_ALERT_KINDS = ("question", "result", "released")
# A task that waits on something not done yet (or whose list does): agents are not offered it until then.
_BLOCKED = (
    "EXISTS (SELECT 1 FROM dependencies JOIN tasks AS blocker ON blocker.id = dependencies.blocker_id "
    "WHERE (dependencies.blocked_id = tasks.id OR dependencies.blocked_id = tasks.list_id) AND blocker.status != 'done')"
)
# A task that is for a day agents wait for: its own start (or its list's) is still ahead. Takes the time now twice.
_NOT_STARTED = (
    "((tasks.due_kind = 'on' AND tasks.starts_at IS NOT NULL AND tasks.starts_at > ?) OR EXISTS (SELECT 1 FROM tasks "
    "AS parent WHERE parent.id = tasks.list_id AND parent.due_kind = 'on' AND parent.starts_at IS NOT NULL "
    "AND parent.starts_at > ?))"
)


def normalize_labels(labels: list[str], known: list[str]) -> list[str]:
    """Labels tidied for keeping: spacing collapsed, cut to length, a label already in use kept in its spelling
    (case aside), repeats dropped, at most ``MAX_LABELS``."""
    by_lower = {label.lower(): label for label in known}
    tidy: list[str] = []
    for label in labels:
        words = " ".join(str(label).split())[:MAX_LABEL_LENGTH].strip()
        if not words:
            continue
        words = by_lower.get(words.lower(), words[0].upper() + words[1:])
        if words.lower() not in (kept.lower() for kept in tidy):
            tidy.append(words)
    return tidy[:MAX_LABELS]


def normalize_project_labels(labels: list[str]) -> list[str]:
    """A project's labels tidied for keeping: spacing collapsed, cut to length, repeats (case aside) dropped, at most
    ``MAX_PROJECT_LABELS``."""
    tidy: list[str] = []
    for label in labels:
        words = " ".join(str(label).split())[:MAX_LABEL_LENGTH].strip()
        if words and words.lower() not in (kept.lower() for kept in tidy):
            tidy.append(words)
    return tidy[:MAX_PROJECT_LABELS]


def _project_name(name: str) -> str:
    words = " ".join(name.split())[:80]
    if not words:
        raise TaskConflictError("A project needs a name.")
    return words


# How long a project's short code is at most, the one a narrow screen shows in place of its name.
PROJECT_CODE_LENGTH = 4
_CODE_WORD = re.compile(r"[^\W_]+")


def project_code(name: str) -> str:
    """The short code made from a project's name: up to four letters or digits, upper case, one from each of its first
    words and then more from each word in turn ("home" is HOME, "Work stuff" WOST, "Trip to Japan" TRTJ)."""
    words = _CODE_WORD.findall(name)[:PROJECT_CODE_LENGTH]
    if not words:
        return name.strip()[:1].upper() or "?"
    taken = [1] * len(words)
    while sum(taken) < PROJECT_CODE_LENGTH and any(count < len(word) for count, word in zip(taken, words)):
        for index, word in enumerate(words):
            if sum(taken) < PROJECT_CODE_LENGTH and taken[index] < len(word):
                taken[index] += 1
    return "".join(word[:count] for count, word in zip(taken, words)).upper()


def _project_code(code: str) -> str:
    """A short code the owner chose, kept as its first four letters or digits in upper case; empty when it has none."""
    return "".join(_CODE_WORD.findall(code)).upper()[:PROJECT_CODE_LENGTH]


def _project_icon(icon: str) -> str:
    if icon and icon not in PROJECT_ICONS:
        raise TaskConflictError(f"The icon must be one of {', '.join(PROJECT_ICONS)}, or none.")
    return icon


_LIST_NAME_LEAD = re.compile(r"^(?:the|my|our)\s+", re.IGNORECASE)
_LIST_NAME_TAIL = re.compile(r"\s+list$", re.IGNORECASE)


def list_name_key(name: str) -> str:
    """A list's name as it is matched: lower case, spacing collapsed, without a leading "the", "my" or "our" or a
    trailing "list" ("the Shopping List" and "shopping" are the same list)."""
    words = " ".join(name.split()).strip(" .!?\"'“”")
    words = _LIST_NAME_LEAD.sub("", words)
    words = _LIST_NAME_TAIL.sub("", words)
    # "the list" on its own names no list in particular.
    return "" if words.lower() == "list" else words.lower()


def list_title_from_name(name: str) -> str:
    """The title for a list made from the name it was asked for by ("the wedding guest list" -> "Wedding guest list")."""
    words = _LIST_NAME_LEAD.sub("", " ".join(name.split()).strip(" .!?\"'“”"))
    if not _LIST_NAME_TAIL.search(words) and words.lower() != "list":
        words += " list"
    return words[:1].upper() + words[1:]


def kept_origin(origin: TaskOrigin | None) -> str | None:
    """A task's origin as kept: its quote trimmed (spaces run together, cut at MAX_ORIGIN_QUOTE), as JSON."""
    if origin is None:
        return None
    quote = " ".join((origin.quote or "").split())
    if len(quote) > MAX_ORIGIN_QUOTE:
        quote = quote[: MAX_ORIGIN_QUOTE - 1].rstrip() + "…"
    return origin.model_copy(update={"label": " ".join(origin.label.split()), "quote": quote or None}).model_dump_json()


def kept_canvas_ref(canvas_ref: CanvasRef | None) -> str | None:
    return canvas_ref.model_dump_json() if canvas_ref is not None else None


def _origin_of(raw: str | None) -> TaskOrigin | None:
    if not raw:
        return None
    try:
        return TaskOrigin.model_validate_json(raw)
    except ValueError:
        return None


def _canvas_ref_of(raw: str | None) -> CanvasRef | None:
    if not raw:
        return None
    try:
        return CanvasRef.model_validate_json(raw)
    except ValueError:
        return None


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def to_iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds")


class DependencyLinks:
    """Every "this blocks that" on the list, read at once: what blocks each task, what it blocks, and which tasks are
    in a circle (each waiting, through the others, on itself). An item leads into its list, which is done once its
    items are, so a circle can run through that too."""

    def __init__(self, edges: list[tuple[int, int]], rows: dict[int, sqlite3.Row]) -> None:
        self.rows = rows
        self.blockers: dict[int, list[int]] = {}
        self.blocking: dict[int, list[int]] = {}
        for blocker, blocked in edges:
            self.blockers.setdefault(blocked, []).append(blocker)
            self.blocking.setdefault(blocker, []).append(blocked)
        after: dict[int, list[int]] = {}
        for blocker, blocked in edges:
            after.setdefault(blocker, []).append(blocked)
        for task_id, row in rows.items():
            if row["list_id"] is not None and row["list_id"] in rows:
                after.setdefault(task_id, []).append(int(row["list_id"]))
        self.in_circle = _in_circles(after)

    def waiting_on(self, task_id: int) -> int:
        return sum(1 for blocker in self.blockers.get(task_id, []) if self.rows[blocker]["status"] != "done")

    def is_blocked(self, task_id: int, list_id: int | None) -> bool:
        return self.waiting_on(task_id) > 0 or (list_id is not None and self.waiting_on(list_id) > 0)


def _in_circles(after: dict[int, list[int]]) -> set[int]:
    """The ids on a circle of ``after`` (each id's successors): those in a strongly connected part of more than one."""
    order: list[int] = []
    seen: set[int] = set()
    for start in after:
        if start in seen:
            continue
        seen.add(start)
        stack = [(start, iter(after.get(start, [])))]
        while stack:
            node, successors = stack[-1]
            for successor in successors:
                if successor not in seen:
                    seen.add(successor)
                    stack.append((successor, iter(after.get(successor, []))))
                    break
            else:
                stack.pop()
                order.append(node)
    before: dict[int, list[int]] = {}
    for node, successors in after.items():
        for successor in successors:
            before.setdefault(successor, []).append(node)
    placed: set[int] = set()
    circles: set[int] = set()
    for start in reversed(order):
        if start in placed:
            continue
        part = [start]
        placed.add(start)
        pending = [start]
        while pending:
            node = pending.pop()
            for previous in before.get(node, []):
                if previous not in placed:
                    placed.add(previous)
                    part.append(previous)
                    pending.append(previous)
        if len(part) > 1:
            circles.update(part)
    return circles


class TodoStore:
    """Every read and write of the list."""

    def __init__(
        self,
        path: Path,
        clock: Callable[[], datetime] = utc_now,
        zone: tzinfo = timezone.utc,
        link_origin: Callable[[], str | None] = lambda: None,
    ) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._clock = clock
        # The app's address that links to its tasks, notes and projects start with (None: no links).
        self._link_origin = link_origin
        # When each connected Mac app's sighting was last written down (time.monotonic()).
        self._mac_seen: dict[str, float] = {}
        # The owner's time zone: what a day and a time of day mean.
        self._zone = zone
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA foreign_keys=ON")
        self._db.executescript(_SCHEMA)
        for table, columns in _LATER_COLUMNS.items():
            present = {column["name"] for column in self._db.execute(f"PRAGMA table_info({table})")}
            for name, declaration in columns:
                if name not in present:
                    self._db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {declaration}")
        self._db.execute("CREATE INDEX IF NOT EXISTS tasks_by_list ON tasks(list_id, position)")
        self._db.execute("CREATE INDEX IF NOT EXISTS notes_by_task ON sticky_notes(task_id)")
        self._db.execute("CREATE INDEX IF NOT EXISTS board_records_by_task ON board_records(task_id)")
        self._db.execute("CREATE INDEX IF NOT EXISTS tasks_by_project ON tasks(project_id)")
        self._db.execute("CREATE INDEX IF NOT EXISTS notes_by_project ON sticky_notes(project_id)")
        self._db.execute("CREATE INDEX IF NOT EXISTS board_records_by_project ON board_records(project_id)")
        self._db.execute("CREATE INDEX IF NOT EXISTS tasks_by_remind_at ON tasks(remind_at)")
        # Every task, list and item takes the next number in its project when it is made or moved there.
        for trigger, event in (("number_new_task", "AFTER INSERT ON tasks"), ("number_moved_task", "AFTER UPDATE OF project_id ON tasks")):
            condition = "NEW.project_id IS NOT NULL" + ("" if event.startswith("AFTER INSERT") else " AND NEW.project_id IS NOT OLD.project_id")
            self._db.execute(
                f"CREATE TRIGGER IF NOT EXISTS {trigger} {event} WHEN {condition} BEGIN "
                "UPDATE projects SET last_number = last_number + 1 WHERE id = NEW.project_id; "
                "UPDATE tasks SET number = (SELECT last_number FROM projects WHERE id = NEW.project_id) WHERE id = NEW.id; "
                "END"
            )
        self._lock = threading.RLock()
        self._changed = threading.Condition()
        # Starts from the clock, so a caller holding a version from before a restart sees a change at once.
        self._version = int(time.time() * 1000)
        self._default_project_id = self._ensure_default_project()
        self._number_unnumbered()

    def _number_unnumbered(self) -> None:
        """Number every task that has no number yet (made before numbers), in the order made, after its project's
        last number."""
        for row in self._db.execute("SELECT id, project_id FROM tasks WHERE number IS NULL AND project_id IS NOT NULL ORDER BY id").fetchall():
            self._db.execute(
                "UPDATE projects SET last_number = MAX(last_number, (SELECT COALESCE(MAX(number), 0) FROM tasks WHERE project_id = ?)) + 1 "
                "WHERE id = ?",
                (row["project_id"], row["project_id"]),
            )
            self._db.execute(
                "UPDATE tasks SET number = (SELECT last_number FROM projects WHERE id = ?) WHERE id = ?", (row["project_id"], row["id"])
            )

    def _ensure_default_project(self) -> int:
        """The default project's id, making it when there is none (the first time a list opens with projects), and
        putting every task, note and drawing from before projects into it, with the board settings the owner kept."""
        row = self._db.execute("SELECT id FROM projects WHERE is_default = 1 ORDER BY id LIMIT 1").fetchone()
        if row is not None:
            default_id = int(row["id"])
        else:
            kept = {
                setting["name"]: json.loads(setting["value"])
                for setting in self._db.execute(
                    f"SELECT name, value FROM board_settings WHERE name IN ({','.join('?' for _ in _SETTING_DEFAULTS)})",
                    list(_SETTING_DEFAULTS),
                )
            }
            settings = _SETTING_DEFAULTS | kept
            now = self._now()
            cursor = self._db.execute(
                "INSERT INTO projects (name, color, icon, is_default, notes_on_whiteboard, agents_on_whiteboard, "
                "agents_on_stickies, created_at, updated_at) VALUES (?, 'yellow', 'home', 1, ?, ?, ?, ?, ?)",
                (
                    DEFAULT_PROJECT_NAME,
                    int(settings["notes_on_whiteboard"]),
                    int(settings["agents_on_whiteboard"]),
                    int(settings["agents_on_stickies"]),
                    now,
                    now,
                ),
            )
            assert cursor.lastrowid is not None
            default_id = cursor.lastrowid
            self._db.execute(
                f"DELETE FROM board_settings WHERE name IN ({','.join('?' for _ in _SETTING_DEFAULTS)})", list(_SETTING_DEFAULTS)
            )
        # Whatever has no project yet (from before projects, or an item inserted by an older copy) is the default's.
        self._db.execute("UPDATE tasks SET project_id = ? WHERE project_id IS NULL", (default_id,))
        self._db.execute(
            "UPDATE sticky_notes SET project_id = COALESCE((SELECT project_id FROM tasks WHERE tasks.id = sticky_notes.task_id), ?) "
            "WHERE project_id IS NULL",
            (default_id,),
        )
        self._db.execute(
            "UPDATE board_records SET project_id = COALESCE((SELECT project_id FROM tasks WHERE tasks.id = board_records.task_id), ?) "
            "WHERE project_id IS NULL",
            (default_id,),
        )
        return default_id

    # -- plumbing ------------------------------------------------------------

    @property
    def version(self) -> int:
        with self._changed:
            return self._version

    def _bump(self) -> None:
        with self._changed:
            self._version += 1
            self._changed.notify_all()

    def wait_for_change(self, after: int, timeout_seconds: float) -> int:
        """Block until the list's version differs from ``after`` or the timeout passes; answer the version."""
        deadline = time.monotonic() + timeout_seconds
        with self._changed:
            while self._version == after:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._changed.wait(remaining)
            return self._version

    def _write(self, operation: Callable[[], _T]) -> _T:
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                result = operation()
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._db.execute("COMMIT")
        self._bump()
        return result

    def _now(self) -> str:
        return to_iso(self._clock())

    def _write_quietly(self, operation: Callable[[], _T]) -> _T:
        """A write that changes nothing the list shows (what the calendar was last told), so the version stays."""
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                result = operation()
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._db.execute("COMMIT")
        return result

    @property
    def zone(self) -> tzinfo:
        """The owner's time zone, in which a task's day and time of day are kept."""
        return self._zone

    def local_now(self) -> datetime:
        """The time now in the owner's zone."""
        return self._clock().astimezone(self._zone)

    def _due_columns(self, due: Due | None) -> dict[str, Any]:
        """The columns that keep ``due`` (or clear a task's date, for None). A reminder whose moment has already
        passed counts as sent: setting a time in the past sends nothing."""
        if due is None:
            return {
                "due_date": None, "due_time": None, "due_kind": "on", "remind_before": None, "remind_at": None,
                "reminded_at": None, "starts_at": None,
            }
        start = datetime.combine(due.due_date, due.due_time or TimeOfDay(0, 0), self._zone)
        remind_before = due.remind_before if due.due_time is not None else None
        remind_at = to_iso(start - timedelta(minutes=remind_before)) if remind_before is not None else None
        return {
            "due_date": due.due_date.isoformat(),
            "due_time": due.due_time.strftime("%H:%M") if due.due_time is not None else None,
            "due_kind": due.kind,
            "remind_before": remind_before,
            "remind_at": remind_at,
            "reminded_at": remind_at if remind_at is not None and remind_at <= self._now() else None,
            "starts_at": to_iso(start),
        }

    @staticmethod
    def _row_due(row: sqlite3.Row) -> Due | None:
        if row["due_date"] is None:
            return None
        return Due(
            due_date=date.fromisoformat(row["due_date"]),
            due_time=TimeOfDay.fromisoformat(row["due_time"]) if row["due_time"] else None,
            kind=row["due_kind"],
            remind_before=row["remind_before"],
        )

    def _due_words(self, row: sqlite3.Row, is_dated: bool = False) -> str:
        due = self._row_due(row)
        if due is None:
            return ""
        return describe_due(due.due_date, due.due_time, due.kind, self.local_now().date(), is_dated)

    def _task_row(self, task_id: int) -> sqlite3.Row:
        row = self._db.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            raise TaskNotFoundError(f"There is no task {task_id}.")
        return row

    def _project_row(self, project_id: int) -> sqlite3.Row:
        row = self._db.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        if row is None:
            raise ProjectNotFoundError(f"There is no project {project_id}.")
        return row

    def _project_id_or_default(self, project_id: int | None) -> int:
        """``project_id`` once it is known to exist, or the default project's when none is given."""
        if project_id is None:
            return self._default_project_id
        return int(self._project_row(project_id)["id"])

    @property
    def default_project_id(self) -> int:
        return self._default_project_id

    def _agent_task_gate(self, row: sqlite3.Row) -> str | None:
        """Why an agent may not act on a task, by its project's say; None when the project lets it."""
        project = self._project_row(row["project_id"])
        name = project["name"]
        if not project["agents_may_connect"]:
            return f"The owner has not let agents into the project “{name}”."
        if row["list_id"] is not None or row["kind"] == "list":
            if not project["agents_on_lists"]:
                return f"The owner has not let agents work through the lists in the project “{name}”."
        elif not project["agents_on_tasks"]:
            return f"The owner has not let agents work on the tasks in the project “{name}”."
        return None

    def agent_task_gate(self, task_id: int) -> str | None:
        """Why an agent may not act on this task by its project's say (agents kept out of the project, or off its tasks
        or lists), in words for the agent; None when the project lets agents at it."""
        with self._lock:
            return self._agent_task_gate(self._task_row(task_id))

    def agent_may_see(self, task_id: int) -> bool:
        """Whether agents may see this task at all: its project lets agents connect."""
        with self._lock:
            return bool(self._project_row(self._task_row(task_id)["project_id"])["agents_may_connect"])

    def _add_event(
        self,
        task_id: int,
        actor: Actor | None,
        kind: str,
        text: str = "",
        mentions_you: bool = False,
        ref_event_id: int | None = None,
    ) -> int:
        if actor is None:
            actor_kind, actor_name, agent_id = "system", "mlem", None
        else:
            actor_kind, actor_name, agent_id = actor.kind, actor.name, actor.agent_id
        cursor = self._db.execute(
            "INSERT INTO events (task_id, at, actor, actor_name, agent_id, kind, text, mentions_you, ref_event_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (task_id, self._now(), actor_kind, actor_name, agent_id, kind, text, int(mentions_you), ref_event_id),
        )
        assert cursor.lastrowid is not None
        if actor is not None and actor.kind == "you":
            # The owner has seen everything on the task up to what they just did.
            self._db.execute("UPDATE tasks SET owner_seen_event_id = ? WHERE id = ?", (cursor.lastrowid, task_id))
        return cursor.lastrowid

    def _set(self, task_id: int, **columns: Any) -> None:
        columns["updated_at"] = self._now()
        assignments = ", ".join(f"{name} = ?" for name in columns)
        self._db.execute(f"UPDATE tasks SET {assignments} WHERE id = ?", (*columns.values(), task_id))

    def _set_provenance(self, task_ids: list[int], origin: TaskOrigin | None, canvas_ref: CanvasRef | None) -> None:
        """Say where these tasks came from (etch) and what on the whiteboard they were made from; nothing given,
        nothing changes."""
        if origin is None and canvas_ref is None:
            return
        for task_id in task_ids:
            if origin is not None:
                self._db.execute("UPDATE tasks SET origin = ? WHERE id = ?", (kept_origin(origin), task_id))
            if canvas_ref is not None:
                self._db.execute("UPDATE tasks SET canvas_ref = ? WHERE id = ?", (kept_canvas_ref(canvas_ref), task_id))

    def _tasks_from_rows(self, rows: list[sqlite3.Row]) -> list[Task]:
        if not rows:
            return []
        ids = [row["id"] for row in rows]
        marks = ",".join("?" for _ in ids)
        origin = self._link_origin()
        follow_ups = ",".join(f"'{kind}'" for kind in _OWNER_FOLLOW_UPS)
        owner_last = {
            event["task_id"]: event["last"]
            for event in self._db.execute(
                f"SELECT task_id, MAX(id) AS last FROM events WHERE actor = 'you' AND kind IN ({follow_ups}) "
                f"AND task_id IN ({marks}) GROUP BY task_id",
                ids,
            )
        }
        agent_last = {
            (event["task_id"], event["agent_id"]): event["last"]
            for event in self._db.execute(
                f"SELECT task_id, agent_id, MAX(id) AS last FROM events WHERE agent_id IS NOT NULL "
                f"AND task_id IN ({marks}) GROUP BY task_id, agent_id",
                ids,
            )
        }
        mentioning = {
            event["task_id"]
            for event in self._db.execute(
                f"SELECT DISTINCT events.task_id FROM events JOIN tasks ON tasks.id = events.task_id "
                f"WHERE events.mentions_you = 1 AND events.id > tasks.owner_seen_event_id AND events.task_id IN ({marks})",
                ids,
            )
        }
        last_question = {
            event["task_id"]: event["text"]
            for event in self._db.execute(
                f"SELECT * FROM events WHERE id IN (SELECT MAX(id) FROM events WHERE kind = 'question' "
                f"AND task_id IN ({marks}) GROUP BY task_id)",
                ids,
            )
        }
        # A list's items, counted by status; an item's list, by title.
        item_counts = {
            count["list_id"]: count
            for count in self._db.execute(
                f"SELECT list_id, COUNT(*) AS total, SUM(status = 'done') AS done, SUM(status = 'working') AS working, "
                f"SUM(status = 'waiting') AS waiting FROM tasks WHERE list_id IN ({marks}) GROUP BY list_id",
                ids,
            )
        }
        list_ids = sorted({row["list_id"] for row in rows if row["list_id"] is not None})
        list_titles = {
            parent["id"]: parent["title"]
            for parent in self._db.execute(
                f"SELECT id, title FROM tasks WHERE id IN ({','.join('?' for _ in list_ids)})", list_ids
            )
        }
        projects = {project["id"]: project for project in self._db.execute("SELECT id, name, color, code FROM projects")}
        project_names = {project_id: project["name"] for project_id, project in projects.items()}
        links = self._dependency_links()

        def color_of(task_row: Any) -> NoteColor:
            project = projects.get(task_row["project_id"])
            name = task_row["color"] or (project["color"] if project is not None else "blue")
            return _COLOR_BY_NAME.get(name, "blue")

        def code_of(task_row: Any) -> str:
            project = projects.get(task_row["project_id"])
            short = (project["code"] or project_code(project["name"])) if project is not None else "?"
            return f"{short}-{task_row['number']}" if task_row["number"] else short

        def ref(task_id: int) -> DependencyRef:
            other = links.rows[task_id]
            kind = "list" if other["kind"] == "list" else "item" if other["list_id"] is not None else "task"
            return DependencyRef(
                id=other["id"], code=code_of(other), title=other["title"], kind=kind, status=other["status"],
                project_id=other["project_id"], list_id=other["list_id"], color=color_of(other),
            )

        calendar_links = {
            event["task_id"]: event["html_link"]
            for event in self._db.execute(f"SELECT task_id, html_link FROM calendar_events WHERE task_id IN ({marks})", ids)
            if event["html_link"]
        }
        tasks = []
        for row in rows:
            # The owner followed up since the agent that has (or finished) the task last did anything on it.
            has_new_reply = (
                row["agent_id"] is not None
                and row["status"] in ("working", "waiting", "done")
                and owner_last.get(row["id"], 0) > agent_last.get((row["id"], row["agent_id"]), 0)
            )
            counts = item_counts.get(row["id"])
            status = row["status"]
            if row["kind"] == "list" and status != "done" and counts is not None:
                # A list shows what its items need: the owner first, then an agent at work.
                status = "waiting" if counts["waiting"] else "working" if counts["working"] else "open"
            tasks.append(
                Task(
                    id=row["id"],
                    title=row["title"],
                    notes=row["notes"],
                    kind=row["kind"],
                    status=status,
                    for_agents=bool(row["for_agents"]),
                    source=row["source"],
                    added_by=row["added_by"],
                    voice_note_id=row["voice_note_id"],
                    said=row["said"],
                    said_corrected=row["said_corrected"],
                    agent_id=row["agent_id"],
                    agent_name=row["agent_name"],
                    created_at=row["created_at"],
                    updated_at=row["updated_at"],
                    done_at=row["done_at"],
                    result=row["result"],
                    open_question=last_question.get(row["id"]) if row["status"] == "waiting" else None,
                    has_new_reply=has_new_reply,
                    mentions_you=row["id"] in mentioning,
                    labels=json.loads(row["labels"]) if row["labels"] is not None else None,
                    title_as_given=row["title_as_given"],
                    list_id=row["list_id"],
                    list_title=list_titles.get(row["list_id"]) if row["list_id"] is not None else None,
                    items_total=int(counts["total"]) if counts is not None else 0,
                    items_done=int(counts["done"] or 0) if counts is not None else 0,
                    made_for_task_id=row["made_for_task_id"],
                    agents_reason=row["agents_reason"],
                    pinned_at=row["pinned_at"],
                    board=row["board"],
                    notes_on_whiteboard=bool(row["notes_on_whiteboard"]),
                    agents_on_whiteboard=bool(row["agents_on_whiteboard"]),
                    agents_on_stickies=bool(row["agents_on_stickies"]),
                    project_id=row["project_id"],
                    project_name=project_names.get(row["project_id"], ""),
                    due_date=row["due_date"],
                    due_time=row["due_time"],
                    due_kind=row["due_kind"],
                    due_at=row["starts_at"] if row["due_time"] else None,
                    remind_minutes_before=row["remind_before"],
                    remind_at=row["remind_at"],
                    calendar_link=calendar_links.get(row["id"]),
                    link=task_link(origin, row["id"], row["kind"]),
                    number=row["number"] or 0,
                    code=code_of(row),
                    color=row["color"],
                    shown_color=color_of(row),
                    blocked_by=[ref(other) for other in links.blockers.get(row["id"], [])],
                    blocking=[ref(other) for other in links.blocking.get(row["id"], [])],
                    waiting_on=links.waiting_on(row["id"]),
                    is_blocked=links.is_blocked(row["id"], row["list_id"]),
                    in_circle=row["id"] in links.in_circle,
                    origin=_origin_of(row["origin"]),
                    canvas_ref=_canvas_ref_of(row["canvas_ref"]),
                )
            )
        return tasks

    def _dependency_links(self) -> "DependencyLinks":
        """Every dependency, with what is needed about the tasks at either end, and which of them are in a circle."""
        edges = [(int(edge["blocker_id"]), int(edge["blocked_id"])) for edge in self._db.execute(
            "SELECT blocker_id, blocked_id FROM dependencies ORDER BY created_at, blocker_id"
        )]
        rows: dict[int, sqlite3.Row] = {}
        if edges:
            rows = {
                int(row["id"]): row
                for row in self._db.execute(
                    "SELECT id, title, kind, status, project_id, list_id, number, color FROM tasks WHERE id IN "
                    "(SELECT blocker_id FROM dependencies UNION SELECT blocked_id FROM dependencies UNION "
                    "SELECT list_id FROM tasks WHERE list_id IS NOT NULL AND id IN (SELECT blocked_id FROM dependencies "
                    "UNION SELECT blocker_id FROM dependencies))"
                )
            }
        return DependencyLinks(edges, rows)

    def _detail(self, task_id: int) -> TaskDetail:
        (task,) = self._tasks_from_rows([self._task_row(task_id)])
        previous_texts: dict[int, list[str]] = {}
        for edit in self._db.execute(
            "SELECT event_id, previous_text FROM event_edits WHERE event_id IN (SELECT id FROM events WHERE task_id = ?) "
            "ORDER BY id",
            (task_id,),
        ):
            previous_texts.setdefault(edit["event_id"], []).append(edit["previous_text"])
        events = [
            TaskEvent(
                id=event["id"],
                at=event["at"],
                actor=event["actor"],
                actor_name=event["actor_name"],
                kind=event["kind"],
                text=event["text"],
                mentions_you=bool(event["mentions_you"]),
                edited_at=event["edited_at"],
                previous_texts=previous_texts.get(event["id"], []),
                ref_event_id=event["ref_event_id"],
            )
            for event in self._db.execute("SELECT * FROM events WHERE task_id = ? ORDER BY id", (task_id,))
        ]
        voice_note = self._voice_note(task.voice_note_id) if task.voice_note_id else None
        items = self._tasks_from_rows(self._item_rows(task_id)) if task.kind == "list" else []
        on_list = None
        if task.list_id is not None:
            parent = self._task_row(task.list_id)
            siblings = [item["id"] for item in self._item_rows(task.list_id)]
            on_list = ListContext(
                id=parent["id"],
                title=parent["title"],
                instructions=parent["notes"],
                position=siblings.index(task_id) + 1,
                items_total=len(siblings),
            )
        return TaskDetail(**task.model_dump(), events=events, voice_note=voice_note, items=items, on_list=on_list)

    def _item_rows(self, list_id: int) -> list[sqlite3.Row]:
        return self._db.execute("SELECT * FROM tasks WHERE list_id = ? ORDER BY position, id", (list_id,)).fetchall()

    def _list_row(self, list_id: int) -> sqlite3.Row:
        row = self._task_row(list_id)
        if row["kind"] != "list":
            raise TaskConflictError(f"Task {list_id} is not a list.")
        return row

    def _sync_list(self, list_id: int, finisher: Actor | None) -> None:
        """Mark a list done once every item is, and open again once one is not. When an agent's finishing of the last
        item is what completes it, the list's thread says so in that agent's name (which is what alerts the owner
        once for the whole list, rather than once per item)."""
        row = self._list_row(list_id)
        items = self._item_rows(list_id)
        is_complete = bool(items) and all(item["status"] == "done" for item in items)
        if is_complete and row["status"] != "done":
            self._set(list_id, status="done", done_at=self._now())
            if finisher is not None and finisher.kind == "agent":
                self._add_event(list_id, finisher, "result", f"All {len(items)} items are done.")
        elif not is_complete and row["status"] == "done":
            self._set(list_id, status="open", done_at=None)

    def _insert_items(
        self,
        list_id: int,
        titles: list[str],
        source: str,
        added_by: str,
        voice_note_id: str | None = None,
        said: str | None = None,
    ) -> list[int]:
        parent = self._list_row(list_id)
        last = self._db.execute("SELECT COALESCE(MAX(position), 0) AS last FROM tasks WHERE list_id = ?", (list_id,)).fetchone()
        position = int(last["last"])
        now = self._now()
        created = []
        for title in titles:
            title = " ".join(title.split())
            if not title:
                continue
            position += 1
            cursor = self._db.execute(
                "INSERT INTO tasks (title, notes, status, for_agents, source, added_by, voice_note_id, said, list_id, "
                "position, labels, project_id, created_at, updated_at) VALUES (?, '', 'open', ?, ?, ?, ?, ?, ?, ?, '[]', ?, ?, ?)",
                (
                    title[:500], parent["for_agents"], source, added_by, voice_note_id, said, list_id, position,
                    parent["project_id"], now, now,
                ),
            )
            assert cursor.lastrowid is not None
            created.append(cursor.lastrowid)
        if created:
            self._set(list_id)
            self._sync_list(list_id, None)
        return created

    def _expire_stale_claims(self) -> None:
        """Give back every task whose agent went quiet for longer than ``CLAIM_TIMEOUT``."""
        cutoff = to_iso(self._clock() - CLAIM_TIMEOUT)
        with self._lock:
            stale = self._db.execute(
                "SELECT id, agent_name FROM tasks WHERE status = 'working' AND activity_at < ?", (cutoff,)
            ).fetchall()
        if not stale:
            return

        def expire() -> None:
            for row in stale:
                current = self._task_row(row["id"])
                if current["status"] != "working" or current["activity_at"] >= cutoff:
                    continue
                self._set(row["id"], status="open", agent_id=None, agent_name=None, activity_at=None)
                self._add_event(
                    row["id"], None, "expired", f"{row['agent_name']} went quiet for an hour, so this went back to open."
                )

        self._write(expire)

    # -- reading -------------------------------------------------------------

    def list_tasks(
        self, status: str | None = None, project_id: int | None = None, is_for_agent: bool = False
    ) -> list[Task]:
        """Every task, oldest first; ``status`` narrows to one status, or 'active' to everything not done;
        ``project_id`` to one project. For an agent, the projects the owner keeps agents out of are left out."""
        self._expire_stale_claims()
        with self._lock:
            conditions, values = [], []
            if status == "active":
                conditions.append("tasks.status != 'done'")
            elif status not in (None, "all"):
                conditions.append("tasks.status = ?")
                values.append(status)
            if project_id is not None:
                self._project_row(project_id)
                conditions.append("tasks.project_id = ?")
                values.append(project_id)
            if is_for_agent:
                conditions.append(_AGENT_MAY_SEE)
            where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
            rows = self._db.execute(
                f"SELECT tasks.* FROM tasks JOIN projects ON projects.id = tasks.project_id {where} ORDER BY tasks.id",
                values,
            ).fetchall()
            return self._tasks_from_rows(rows)

    def list_tasks_by_id(self, task_ids: list[int]) -> list[Task]:
        """The tasks with these ids that still exist, in the order given."""
        with self._lock:
            rows = [self._db.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone() for task_id in task_ids]
            return self._tasks_from_rows([row for row in rows if row is not None])

    def get_task(self, task_id: int) -> TaskDetail:
        self._expire_stale_claims()
        with self._lock:
            return self._detail(task_id)

    def work_for(self, agent: Actor) -> Work:
        """What ``agent`` should look at next: replies waiting for it, what it holds, and what it could claim."""
        self._expire_stale_claims()
        with self._lock:
            version = self.version
            held = self._tasks_from_rows(
                self._db.execute(
                    "SELECT * FROM tasks WHERE agent_id = ? AND status IN ('working', 'waiting') ORDER BY id",
                    (agent.agent_id,),
                ).fetchall()
            )
            # Open to agents: handed over by the owner, in a project whose tasks (or lists, for an item) are too, not
            # for a day still ahead, and not waiting on anything unfinished.
            now = self._now()
            available = self._tasks_from_rows(
                self._db.execute(
                    f"SELECT tasks.* FROM tasks JOIN projects ON projects.id = tasks.project_id "
                    f"WHERE tasks.status = 'open' AND tasks.for_agents = 1 AND tasks.kind = 'task' AND {_AGENT_MAY_WORK} "
                    f"AND NOT {_NOT_STARTED} AND NOT {_BLOCKED} ORDER BY tasks.id",
                    (now, now),
                ).fetchall()
            )
            finished = self._tasks_from_rows(
                self._db.execute(
                    "SELECT * FROM tasks WHERE agent_id = ? AND status = 'done' ORDER BY id", (agent.agent_id,)
                ).fetchall()
            )
        return Work(
            agent_name=agent.name,
            answered=[task for task in held + finished if task.has_new_reply],
            in_progress=held,
            available=available,
            version=version,
        )

    def wait_for_work(self, agent: Actor, wait_seconds: float) -> Work:
        """``work_for``, but block up to ``wait_seconds`` until there is a reply to read or a task to claim."""
        deadline = time.monotonic() + wait_seconds
        work = self.work_for(agent)
        while not (work.answered or work.available) and time.monotonic() < deadline:
            self.wait_for_change(work.version, deadline - time.monotonic())
            work = self.work_for(agent)
        return work

    # -- the owner's changes -------------------------------------------------

    def create_task(
        self,
        title: str,
        notes: str,
        for_agents: bool,
        source: str,
        added_by: str,
        voice_note_id: str | None = None,
        said: str | None = None,
        board: TaskBoard = "none",
        project_id: int | None = None,
        due: Due | None = None,
        title_as_given: str | None = None,
        origin: TaskOrigin | None = None,
        canvas_ref: CanvasRef | None = None,
    ) -> Task:
        """A task in ``project_id`` (the default project when none is given), for the day and time in ``due``.
        ``title_as_given`` keeps what was typed when the title is what was left once a time came off it."""

        def create() -> Task:
            now = self._now()
            cursor = self._db.execute(
                "INSERT INTO tasks (title, notes, status, for_agents, source, added_by, voice_note_id, said, board, "
                "project_id, title_as_given, created_at, updated_at) VALUES (?, ?, 'open', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    title.strip(), notes, int(for_agents), source, added_by, voice_note_id, said, board,
                    self._project_id_or_default(project_id), title_as_given, now, now,
                ),
            )
            assert cursor.lastrowid is not None
            if due is not None:
                self._set(cursor.lastrowid, **self._due_columns(due))
            self._set_provenance([cursor.lastrowid], origin, canvas_ref)
            (task,) = self._tasks_from_rows([self._task_row(cursor.lastrowid)])
            return task

        return self._write(create)

    def set_due(self, task_id: int, due: Due | None) -> TaskDetail:
        """Give a task (or a list) the day and time in ``due``, or take its date away (None)."""

        def apply() -> TaskDetail:
            self._task_row(task_id)
            self._set(task_id, **self._due_columns(due))
            return self._detail(task_id)

        return self._write(apply)

    # -- dependencies --------------------------------------------------------

    def add_blocker(self, task_id: int, blocker_id: int, added_by: str = "You") -> TaskDetail:
        """Make ``task_id`` wait on ``blocker_id``: it is blocked until that is done. Any task, list or item may block
        any other, in any project; one that closes a circle is kept too (``in_circle`` then says so). Only waiting on
        itself, and the same dependency twice, are refused."""

        def apply() -> TaskDetail:
            self._task_row(task_id)
            blocker = self._task_row(blocker_id)
            if blocker_id == task_id:
                raise TaskConflictError("Something cannot wait on itself.")
            known = self._db.execute(
                "SELECT 1 FROM dependencies WHERE blocker_id = ? AND blocked_id = ?", (blocker_id, task_id)
            ).fetchone()
            if known is not None:
                raise TaskConflictError(f"This already waits on “{blocker['title']}”.")
            self._db.execute(
                "INSERT INTO dependencies (blocker_id, blocked_id, added_by, created_at) VALUES (?, ?, ?, ?)",
                (blocker_id, task_id, added_by, self._now()),
            )
            self._set(task_id)
            return self._detail(task_id)

        return self._write(apply)

    def remove_blocker(self, task_id: int, blocker_id: int) -> TaskDetail:
        """Stop ``task_id`` waiting on ``blocker_id``."""

        def apply() -> TaskDetail:
            self._task_row(task_id)
            removed = self._db.execute(
                "DELETE FROM dependencies WHERE blocker_id = ? AND blocked_id = ?", (blocker_id, task_id)
            ).rowcount
            if not removed:
                raise TaskConflictError("It does not wait on that.")
            self._set(task_id)
            return self._detail(task_id)

        return self._write(apply)

    # -- lists ---------------------------------------------------------------

    def _insert_list(
        self,
        title: str,
        notes: str,
        for_agents: bool,
        source: str,
        added_by: str,
        made_for_task_id: int | None,
        is_decided: bool,
        project_id: int | None = None,
    ) -> int:
        if made_for_task_id is not None:
            self._task_row(made_for_task_id)
        now = self._now()
        cursor = self._db.execute(
            "INSERT INTO tasks (title, notes, status, for_agents, source, added_by, kind, made_for_task_id, "
            "agents_decided, project_id, created_at, updated_at) VALUES (?, ?, 'open', ?, ?, ?, 'list', ?, ?, ?, ?, ?)",
            (
                title.strip(), notes, int(for_agents), source, added_by, made_for_task_id, int(is_decided),
                self._project_id_or_default(project_id), now, now,
            ),
        )
        assert cursor.lastrowid is not None
        return cursor.lastrowid

    def create_list(
        self,
        title: str,
        notes: str,
        items: list[str],
        for_agents: bool,
        source: str,
        added_by: str,
        made_for_task_id: int | None = None,
        is_decided: bool = True,
        project_id: int | None = None,
        due: Due | None = None,
        title_as_given: str | None = None,
        origin: TaskOrigin | None = None,
        canvas_ref: CanvasRef | None = None,
    ) -> TaskDetail:
        """Make a list with its first items, in ``project_id`` (the default project when none is given), for the day
        in ``due``. One the owner makes starts kept for them, with ``is_decided`` false so Claude decides from its
        wording whether agents may work on it; an agent's says so itself."""

        def create() -> TaskDetail:
            list_id = self._insert_list(title, notes, for_agents, source, added_by, made_for_task_id, is_decided, project_id)
            if due is not None or title_as_given is not None:
                self._set(list_id, title_as_given=title_as_given, **self._due_columns(due))
            item_ids = self._insert_items(list_id, items, source, added_by)
            self._set_provenance([list_id, *item_ids], origin, canvas_ref)
            return self._detail(list_id)

        return self._write(create)

    def add_items(
        self,
        list_id: int,
        titles: list[str],
        source: str,
        added_by: str,
        origin: TaskOrigin | None = None,
        canvas_ref: CanvasRef | None = None,
    ) -> list[Task]:
        """Add items to the end of a list, each a task that takes the list's say on whether agents may work on it.
        A list that was done is open again. ``origin`` and ``canvas_ref`` say where the items came from."""

        def add() -> list[Task]:
            created = self._insert_items(list_id, titles, source, added_by)
            self._set_provenance(created, origin, canvas_ref)
            return self._tasks_from_rows([self._task_row(item_id) for item_id in created])

        return self._write(add)

    def _find_list_row(self, name: str, project_id: int | None = None) -> sqlite3.Row | None:
        wanted = list_name_key(name)
        if not wanted:
            return None
        if project_id is None:
            lists = self._db.execute("SELECT * FROM tasks WHERE kind = 'list' ORDER BY status = 'done', id DESC").fetchall()
        else:
            lists = self._db.execute(
                "SELECT * FROM tasks WHERE kind = 'list' AND project_id = ? ORDER BY status = 'done', id DESC", (project_id,)
            ).fetchall()
        exact = [row for row in lists if list_name_key(row["title"]) == wanted]
        if exact:
            return exact[0]
        # "groceries" finds "Weekly groceries"; "weekly groceries" finds "Groceries".
        near = [
            row
            for row in lists
            if re.search(rf"\b{re.escape(wanted)}\b", list_name_key(row["title"]))
            or re.search(rf"\b{re.escape(list_name_key(row['title']))}\b", wanted)
        ]
        return near[0] if near else None

    def find_list(self, name: str, project_id: int | None = None) -> Task | None:
        """The list ``name`` means: the one whose name matches it ("the shopping list" is "Shopping list"), else one
        whose name contains it or is contained in it; an open list before a done one, the newest first. With
        ``project_id``, only a list in that project."""
        with self._lock:
            row = self._find_list_row(name, project_id)
            return self._tasks_from_rows([row])[0] if row is not None else None

    def add_to_named_list(
        self,
        name: str,
        titles: list[str],
        source: str,
        added_by: str,
        project_id: int | None = None,
        origin: TaskOrigin | None = None,
        canvas_ref: CanvasRef | None = None,
    ) -> tuple[TaskDetail, list[Task], bool]:
        """Add items to the list ``name`` means (in ``project_id``, when given), making it when there is none (in
        that project, or the default one); answers the list, the items added, and whether the list was made just now."""

        def add() -> tuple[TaskDetail, list[Task], bool]:
            row = self._find_list_row(name, project_id)
            is_new = row is None
            list_id = (
                self._insert_list(
                    list_title_from_name(name), "", False, source, added_by, None, source == "agent", project_id
                )
                if row is None
                else row["id"]
            )
            created = self._insert_items(list_id, titles, source, added_by)
            self._set_provenance([list_id, *created] if is_new else created, origin, canvas_ref)
            items = self._tasks_from_rows([self._task_row(item_id) for item_id in created])
            return self._detail(list_id), items, is_new

        return self._write(add)

    def undecided_lists(self, limit: int) -> list[TaskDetail]:
        """Lists the owner made whose say on agents Claude has yet to give, oldest first."""
        with self._lock:
            rows = self._db.execute(
                "SELECT id FROM tasks WHERE kind = 'list' AND agents_decided = 0 ORDER BY id LIMIT ?", (limit,)
            ).fetchall()
            return [self._detail(row["id"]) for row in rows]

    def record_agents_decision(self, list_id: int, for_agents: bool, reason: str) -> None:
        """Keep Claude's say on whether agents may work on a list, unless the owner chose meanwhile; it applies to
        every item. Like labels, this leaves the list's updated_at as it was."""

        def apply() -> None:
            row = self._db.execute("SELECT * FROM tasks WHERE id = ? AND kind = 'list'", (list_id,)).fetchone()
            if row is None or row["agents_decided"]:
                return
            self._db.execute(
                "UPDATE tasks SET for_agents = ?, agents_reason = ?, agents_decided = 1 WHERE id = ?",
                (int(for_agents), reason.strip()[:300] or None, list_id),
            )
            self._db.execute(
                "UPDATE tasks SET for_agents = ? WHERE list_id = ? AND status = 'open'", (int(for_agents), list_id)
            )

        self._write(apply)

    def edit_task(self, task_id: int, edit: TaskEdit) -> TaskDetail:
        def apply() -> TaskDetail:
            row = self._task_row(task_id)
            if edit.project_id is not None and edit.project_id != row["project_id"]:
                self._move_to_project(row, edit.project_id)
                row = self._task_row(task_id)
            if edit.kind is not None and edit.kind != row["kind"]:
                self._change_kind(row, edit.kind)
                row = self._task_row(task_id)
            self._arrange(row, edit)
            self._edit_due(row, edit)
            self._edit_provenance(task_id, edit)
            if edit.color is not None:
                self._set(task_id, color=edit.color or None)
            if row["kind"] == "list":
                self._edit_list(row, edit)
                return self._detail(task_id)
            changes: dict[str, Any] = {}
            if edit.title is not None:
                changes["title"] = edit.title.strip()
                # The owner's own wording stays as they wrote it: Claude never shortens it.
                changes["title_checked"] = 1
            if edit.notes is not None:
                changes["notes"] = edit.notes
            if edit.for_agents is not None:
                changes["for_agents"] = int(edit.for_agents)
            if changes:
                self._set(task_id, **changes)
            if edit.labels is not None:
                # Labels are sorting, not news for an agent, so they leave the task's updated_at as it was.
                labels = normalize_labels(edit.labels, self._known_labels())
                self._db.execute(
                    "UPDATE tasks SET labels = ?, labels_by_owner = 1 WHERE id = ?", (json.dumps(labels), task_id)
                )
            is_held = row["status"] in ("working", "waiting")
            if edit.status == "done" and row["status"] != "done":
                self._set(task_id, status="done", done_at=self._now(), activity_at=None)
                self._add_event(task_id, YOU, "done")
            elif edit.status == "open" and row["status"] == "done":
                self._set(task_id, status="open", done_at=None, result=None, agent_id=None, agent_name=None)
                self._add_event(task_id, YOU, "reopened")
            elif is_held and (edit.status == "open" or edit.for_agents is False):
                self._set(task_id, status="open", agent_id=None, agent_name=None, activity_at=None)
                self._add_event(task_id, YOU, "released", f"You took this back from {row['agent_name']}.")
            if row["list_id"] is not None and edit.status is not None:
                self._sync_list(row["list_id"], None)
            return self._detail(task_id)

        return self._write(apply)

    def _edit_provenance(self, task_id: int, edit: TaskEdit) -> None:
        """Change where a task came from and what on the whiteboard it was made from; null given outright takes it
        away, left out leaves it."""
        if "origin" in edit.model_fields_set:
            self._db.execute("UPDATE tasks SET origin = ? WHERE id = ?", (kept_origin(edit.origin), task_id))
        if "canvas_ref" in edit.model_fields_set:
            self._db.execute("UPDATE tasks SET canvas_ref = ? WHERE id = ?", (kept_canvas_ref(edit.canvas_ref), task_id))

    def _move_to_project(self, row: sqlite3.Row, project_id: int) -> None:
        """Move a task, or a list with its items, to another project, with its own board's notes and drawing. What an
        agent holds there that the new project keeps agents off is taken back."""
        if row["list_id"] is not None:
            raise TaskConflictError("An item moves with its list: move the list instead.")
        before = self._project_row(row["project_id"])["name"]
        after = self._project_row(project_id)["name"]
        moving = [row["id"], *(item["id"] for item in self._item_rows(row["id"]))]
        for task_id in moving:
            self._db.execute("UPDATE tasks SET project_id = ? WHERE id = ?", (project_id, task_id))
            self._db.execute("UPDATE sticky_notes SET project_id = ? WHERE task_id = ?", (project_id, task_id))
            self._db.execute("UPDATE board_records SET project_id = ? WHERE task_id = ?", (project_id, task_id))
        self._set(row["id"])
        self._add_event(row["id"], YOU, "moved", f"You moved this from “{before}” to “{after}”.")
        for task_id in moving:
            moved = self._task_row(task_id)
            if moved["status"] in ("working", "waiting") and self._agent_task_gate(moved) is not None:
                self._set(task_id, status="open", agent_id=None, agent_name=None, activity_at=None)
                self._add_event(
                    task_id, YOU, "released", f"You took this back from {moved['agent_name']}: “{after}” keeps agents off it."
                )

    def _edit_due(self, row: sqlite3.Row, edit: TaskEdit) -> None:
        """The owner's change to when a task (or list) is for: its day, its time of day, whether that is a deadline,
        and its reminder. A time given to a task that had none is reminded of at that time, unless the edit says."""
        if edit.when is not None:
            when = read_when_words(edit.when, self.local_now())
            if when is None:
                raise TaskConflictError(
                    f"mlem could not read a day or time in “{edit.when.strip()}”: try “tomorrow at 5”, “by Friday” or a date."
                )
            self._set(row["id"], **self._due_columns(due_from_when(when)))
            return
        if edit.due_date is None and edit.due_time is None and edit.due_kind is None and edit.remind_minutes_before is None:
            return
        if edit.due_date == "":
            self._set(row["id"], **self._due_columns(None))
            return
        current = self._row_due(row)
        try:
            day = date.fromisoformat(edit.due_date) if edit.due_date else current.due_date if current else None
            clock = (
                None if edit.due_time == "" else TimeOfDay.fromisoformat(edit.due_time) if edit.due_time
                else current.due_time if current else None
            )
        except ValueError as error:
            raise TaskConflictError(f"That is not a day and time there is: {error}.") from error
        if day is None:
            raise TaskConflictError("Give it a day first: a time or a reminder goes with one.")
        if edit.remind_minutes_before is not None:
            remind = None if edit.remind_minutes_before < 0 else edit.remind_minutes_before
        elif current is not None and current.due_time is not None:
            remind = current.remind_before
        else:
            remind = 0
        kind = edit.due_kind or (current.kind if current is not None else "on")
        self._set(row["id"], **self._due_columns(Due(due_date=day, due_time=clock, kind=kind, remind_before=remind)))

    def _arrange(self, row: sqlite3.Row, edit: TaskEdit) -> None:
        """Pin a task or list to the top of the list (or unpin it), and give it a board of its own (or put that away,
        keeping what is on it). How the owner arranges things is no news for an agent: its updated_at stays."""
        if edit.pinned is not None:
            if edit.pinned and row["list_id"] is not None:
                raise TaskConflictError("An item shows under its list: pin the list instead.")
            pinned_at = (row["pinned_at"] or self._now()) if edit.pinned else None
            self._db.execute("UPDATE tasks SET pinned_at = ? WHERE id = ?", (pinned_at, row["id"]))
        if edit.board is not None:
            self._db.execute("UPDATE tasks SET board = ? WHERE id = ?", (edit.board, row["id"]))
        for name in ("notes_on_whiteboard", "agents_on_whiteboard", "agents_on_stickies"):
            value = getattr(edit, name)
            if value is not None:
                self._db.execute(f"UPDATE tasks SET {name} = ? WHERE id = ?", (int(value), row["id"]))

    def remove_board_part(self, task_id: int, part: BoardPart) -> TaskDetail:
        """Remove one part of a task's own board, and what is on it, for good: its sticky notes (off its whiteboard
        too, with the arrows tied to them), or its whiteboard's drawing. Removing the last part takes everything."""

        def apply() -> TaskDetail:
            row = self._task_row(task_id)
            kept = _BOARD_WITHOUT.get((row["board"], part))
            if kept is None:
                raise TaskConflictError(f"“{row['title']}” has no {'board' if part == 'whiteboard' else 'stickies'}.")
            if part == "stickies" or kept == "none":
                note_ids = [
                    note_shape_id(note["id"])
                    for note in self._db.execute("SELECT id FROM sticky_notes WHERE task_id = ?", (task_id,))
                ]
                self._db.execute("DELETE FROM sticky_notes WHERE task_id = ?", (task_id,))
                for shape_id in note_ids:
                    self._db.execute(
                        "DELETE FROM board_records WHERE task_id = ? AND json_extract(record, '$.typeName') = 'binding' "
                        "AND ? IN (json_extract(record, '$.fromId'), json_extract(record, '$.toId'))",
                        (task_id, shape_id),
                    )
            if part == "whiteboard":
                self._db.execute("DELETE FROM board_records WHERE task_id = ?", (task_id,))
            self._db.execute("UPDATE tasks SET board = ? WHERE id = ?", (kept, task_id))
            return self._detail(task_id)

        return self._write(apply)

    def agent_board_access(self, task_id: int | None, project_id: int | None = None) -> tuple[bool, bool]:
        """Whether agents may use the sticky notes, and the whiteboard, of a board: a project's own by the project's
        settings (the default project's when neither a task nor a project is named), a task's own by its own settings
        and only the parts it has (its notes show on either part), and either only while its project lets agents in."""
        with self._lock:
            if task_id is None:
                project = self._project_row(self._project_id_or_default(project_id))
                may_connect = bool(project["agents_may_connect"])
                return may_connect and bool(project["agents_on_stickies"]), may_connect and bool(project["agents_on_whiteboard"])
            row = self._task_row(task_id)
            may_connect = bool(self._project_row(row["project_id"])["agents_may_connect"])
        has_whiteboard = row["board"] in ("whiteboard", "both")
        return (
            may_connect and row["board"] != "none" and bool(row["agents_on_stickies"]),
            may_connect and has_whiteboard and bool(row["agents_on_whiteboard"]),
        )

    def _edit_list(self, row: sqlite3.Row, edit: TaskEdit) -> None:
        """The owner's change to a list. Whether agents may work on it applies to every item (taking back any an
        agent holds when turned off), and Claude no longer decides it. Marking the list done marks every item done."""
        list_id = row["id"]
        changes: dict[str, Any] = {}
        if edit.title is not None:
            changes["title"] = edit.title.strip()
            changes["title_checked"] = 1
        if edit.notes is not None:
            changes["notes"] = edit.notes
        if edit.for_agents is not None:
            changes["for_agents"] = int(edit.for_agents)
            changes["agents_decided"] = 1
            changes["agents_reason"] = None
        if changes:
            self._set(list_id, **changes)
        if edit.labels is not None:
            labels = normalize_labels(edit.labels, self._known_labels())
            self._db.execute(
                "UPDATE tasks SET labels = ?, labels_by_owner = 1 WHERE id = ?", (json.dumps(labels), list_id)
            )
        if edit.for_agents is not None:
            for item in self._item_rows(list_id):
                if item["status"] in ("working", "waiting") and not edit.for_agents:
                    self._set(item["id"], status="open", agent_id=None, agent_name=None, activity_at=None, for_agents=0)
                    self._add_event(item["id"], YOU, "released", f"You took this back from {item['agent_name']}.")
                elif bool(item["for_agents"]) != edit.for_agents:
                    self._set(item["id"], for_agents=int(edit.for_agents))
        if edit.status == "done" and row["status"] != "done":
            for item in self._item_rows(list_id):
                if item["status"] != "done":
                    self._set(item["id"], status="done", done_at=self._now(), activity_at=None)
                    self._add_event(item["id"], YOU, "done")
            self._set(list_id, status="done", done_at=self._now())
            self._add_event(list_id, YOU, "done")
        elif edit.status == "open" and row["status"] == "done":
            self._set(list_id, status="open", done_at=None)
            self._add_event(list_id, YOU, "reopened")

    def _change_kind(self, row: sqlite3.Row, kind: str) -> None:
        """Turn a task nobody holds into a list (its notes become the list's instructions, its thread stays), or a
        list into a task, its items staying on as tasks of their own."""
        task_id = row["id"]
        if kind == "list":
            if row["list_id"] is not None:
                raise TaskConflictError("An item on a list cannot become a list itself.")
            if row["status"] in ("working", "waiting"):
                raise TaskConflictError(f"{row['agent_name']} has this task; take it back before making it a list.")
            self._set(task_id, kind="list", agents_decided=1)
            return
        for item in self._item_rows(task_id):
            # An item leaving the list gets labels of its own, unless the owner chose some.
            self._db.execute(
                "UPDATE tasks SET list_id = NULL, position = 0, labels = CASE WHEN labels_by_owner THEN labels ELSE NULL "
                "END WHERE id = ?",
                (item["id"],),
            )
        self._set(task_id, kind="task", agents_reason=None)
    def delete_task(self, task_id: int) -> None:
        """Delete a task and its thread; a list goes with its items."""

        def delete() -> None:
            row = self._task_row(task_id)
            self._db.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
            if row["list_id"] is not None:
                self._sync_list(row["list_id"], None)

        self._write(delete)

    def reply(self, task_id: int, text: str) -> TaskDetail:
        """The owner's message on a task; it answers the agent's question when one is pending.

        Either way the agent holding the task gets a fresh hour from the reply, to read it and act.
        """

        def apply() -> TaskDetail:
            row = self._task_row(task_id)
            self._add_event(task_id, YOU, "reply", text.strip())
            if row["status"] in ("waiting", "working"):
                self._set(task_id, status="working", activity_at=self._now())
            else:
                self._set(task_id)
            return self._detail(task_id)

        return self._write(apply)

    def edit_reply(self, task_id: int, event_id: int, text: str) -> TaskDetail:
        """Change one of the owner's replies. What it said before is kept, and the thread notes the edit, so the
        agent working the task (or that finished it) hears of it the way it hears of a new reply."""

        def apply() -> TaskDetail:
            row = self._task_row(task_id)
            event = self._db.execute("SELECT * FROM events WHERE id = ? AND task_id = ?", (event_id, task_id)).fetchone()
            if event is None:
                raise TaskNotFoundError(f"Task {task_id} has no reply {event_id}.")
            if event["actor"] != "you" or event["kind"] != "reply":
                raise TaskConflictError("Only your own replies can be edited.")
            new_text = text.strip()
            if new_text == event["text"]:
                return self._detail(task_id)
            now = self._now()
            self._db.execute(
                "INSERT INTO event_edits (event_id, at, previous_text) VALUES (?, ?, ?)", (event_id, now, event["text"])
            )
            self._db.execute("UPDATE events SET text = ?, edited_at = ? WHERE id = ?", (new_text, now, event_id))
            self._add_event(task_id, YOU, "edited", new_text, ref_event_id=event_id)
            self._set(task_id, **({"activity_at": now} if row["status"] in ("working", "waiting") else {}))
            return self._detail(task_id)

        return self._write(apply)

    def correct_said(self, task_id: int, text: str, rewrite: SplitTask | None, rewrite_problem: str) -> TaskDetail:
        """Keep what the owner says they actually said in the voice note a task came from, and (when Claude could
        redo them) the title and notes it gives. The thread records the correction, with the title and notes as they
        were, so the agent working the task (or that finished it) hears of it as a follow-up."""

        def apply() -> TaskDetail:
            row = self._task_row(task_id)
            if row["voice_note_id"] is None:
                raise TaskConflictError("Only a task from a voice note has what you said to correct.")
            corrected = text.strip()
            lines = [f"What I said: “{corrected}”"]
            changes: dict[str, Any] = {"said_corrected": corrected}
            if rewrite is not None:
                if rewrite.title.strip() and rewrite.title.strip() != row["title"]:
                    changes["title"] = rewrite.title.strip()
                    lines.append(f"Title, was: “{row['title']}”")
                if rewrite.notes.strip() != row["notes"].strip():
                    changes["notes"] = rewrite.notes.strip()
                    lines.append(f"Notes, were: “{row['notes']}”" if row["notes"].strip() else "Notes: there were none")
            elif rewrite_problem:
                lines.append(f"(The title and notes were left as they were: {rewrite_problem})")
            if row["status"] in ("working", "waiting"):
                changes["activity_at"] = self._now()
            if "title" in changes:
                # The redone title is looked at for length afresh, and the text it was shortened from no longer applies.
                changes["title_as_given"] = None
                changes["title_checked"] = 0
            if "title" in changes and not row["labels_by_owner"]:
                # Claude picks them again for what the task now says.
                changes["labels"] = None
            self._set(task_id, **changes)
            self._add_event(task_id, YOU, "corrected", "\n".join(lines))
            return self._detail(task_id)

        return self._write(apply)

    def mark_seen(self, task_id: int) -> TaskDetail:
        """The owner has looked at everything on the task, so an agent's tag on it no longer needs their attention."""

        def apply() -> TaskDetail:
            self._task_row(task_id)
            self._db.execute(
                "UPDATE tasks SET owner_seen_event_id = (SELECT COALESCE(MAX(id), 0) FROM events WHERE task_id = ?) "
                "WHERE id = ?",
                (task_id, task_id),
            )
            return self._detail(task_id)

        return self._write(apply)

    # -- an agent's changes --------------------------------------------------

    def _start_ahead(self, row: sqlite3.Row) -> sqlite3.Row | None:
        """The task (or the list it is on) whose day agents wait for, while that day is still ahead; else None."""
        now = self._now()
        parent = self._task_row(row["list_id"]) if row["list_id"] is not None else None
        for candidate in (row, parent):
            if candidate is not None and candidate["due_kind"] == "on" and candidate["starts_at"] and candidate["starts_at"] > now:
                return candidate
        return None

    def _unfinished_blockers(self, row: sqlite3.Row) -> list[str]:
        """The titles of what this task (or its list) waits on that is not done yet."""
        return [
            blocker["title"]
            for blocker in self._db.execute(
                "SELECT blocker.title FROM dependencies JOIN tasks AS blocker ON blocker.id = dependencies.blocker_id "
                "WHERE dependencies.blocked_id IN (?, ?) AND blocker.status != 'done' ORDER BY blocker.id",
                (row["id"], row["list_id"] if row["list_id"] is not None else row["id"]),
            )
        ]

    def _require_holder(self, row: sqlite3.Row, agent: Actor) -> None:
        if row["status"] == "done":
            raise TaskConflictError("This task is already done.")
        if row["status"] == "open":
            raise TaskConflictError("Claim this task before working on it.")
        if row["agent_id"] != agent.agent_id:
            raise TaskConflictError(f"{row['agent_name']} has this task, not you.")

    def claim(self, task_id: int, agent: Actor) -> TaskDetail:
        def apply() -> TaskDetail:
            row = self._task_row(task_id)
            if row["kind"] == "list":
                raise TaskConflictError("This is a list: claim its items, one at a time, following its instructions.")
            gate = self._agent_task_gate(row)
            if gate is not None:
                raise TaskConflictError(gate)
            ahead = self._start_ahead(row) if row["status"] == "open" else None
            if ahead is not None:
                raise TaskConflictError(f"The owner wants this done {self._due_words(ahead)}: it opens to agents then.")
            waiting = self._unfinished_blockers(row) if row["status"] == "open" else []
            if waiting:
                named = ", ".join(f"“{title}”" for title in waiting)
                raise TaskConflictError(f"This waits on {named}, not done yet: it opens to agents once that is done.")
            if row["status"] == "done":
                (task,) = self._tasks_from_rows([row])
                # The agent that finished it may take it up again once the owner has followed up on it.
                if row["agent_id"] != agent.agent_id or not task.has_new_reply:
                    raise TaskConflictError("This task is already done.")
            if not row["for_agents"]:
                raise TaskConflictError("The owner is keeping this task for themself; agents may not take it.")
            if row["status"] == "done":
                self._set(task_id, status="working", done_at=None, activity_at=self._now())
                self._add_event(task_id, agent, "claimed", "Picked this up again after your follow-up.")
                if row["list_id"] is not None:
                    self._sync_list(row["list_id"], None)
                return self._detail(task_id)
            if row["status"] in ("working", "waiting"):
                if row["agent_id"] == agent.agent_id:
                    return self._detail(task_id)
                raise TaskConflictError(f"{row['agent_name']} already has this task.")
            self._set(task_id, status="working", agent_id=agent.agent_id, agent_name=agent.name, activity_at=self._now())
            self._add_event(task_id, agent, "claimed")
            return self._detail(task_id)

        return self._write(apply)

    def post_update(self, task_id: int, agent: Actor, text: str, tag_owner: bool = False) -> TaskDetail:
        def apply() -> TaskDetail:
            self._require_holder(self._task_row(task_id), agent)
            self._set(task_id, activity_at=self._now())
            self._add_event(task_id, agent, "update", text.strip(), mentions_you=tag_owner)
            return self._detail(task_id)

        return self._write(apply)

    def comment(self, task_id: int, agent: Actor, text: str, tag_owner: bool = False) -> TaskDetail:
        """An agent's comment on any task, held by it or not: an answer to the owner, or anything worth saying.

        On a task the agent holds it counts as activity, giving it a fresh hour like an update.
        """

        def apply() -> TaskDetail:
            row = self._task_row(task_id)
            if not self._project_row(row["project_id"])["agents_may_connect"]:
                raise TaskConflictError(self._agent_task_gate(row) or "")
            if row["status"] in ("working", "waiting") and row["agent_id"] == agent.agent_id:
                self._set(task_id, activity_at=self._now())
            else:
                self._set(task_id)
            self._add_event(task_id, agent, "comment", text.strip(), mentions_you=tag_owner)
            return self._detail(task_id)

        return self._write(apply)

    def ask_question(self, task_id: int, agent: Actor, question: str) -> TaskDetail:
        def apply() -> TaskDetail:
            self._require_holder(self._task_row(task_id), agent)
            self._set(task_id, status="waiting", activity_at=self._now())
            self._add_event(task_id, agent, "question", question.strip())
            return self._detail(task_id)

        return self._write(apply)

    def complete(self, task_id: int, agent: Actor, result: str) -> TaskDetail:
        def apply() -> TaskDetail:
            self._require_holder(self._task_row(task_id), agent)
            self._set(task_id, status="done", result=result.strip(), done_at=self._now(), activity_at=None)
            self._add_event(task_id, agent, "result", result.strip())
            list_id = self._task_row(task_id)["list_id"]
            if list_id is not None:
                self._sync_list(list_id, agent)
            return self._detail(task_id)

        return self._write(apply)

    def release(self, task_id: int, agent: Actor, reason: str) -> TaskDetail:
        def apply() -> TaskDetail:
            self._require_holder(self._task_row(task_id), agent)
            self._set(task_id, status="open", agent_id=None, agent_name=None, activity_at=None)
            self._add_event(task_id, agent, "released", reason.strip())
            return self._detail(task_id)

        return self._write(apply)

    # -- voice notes ---------------------------------------------------------

    def _voice_note(self, note_id: str) -> VoiceNote:
        row = self._db.execute("SELECT * FROM voice_notes WHERE id = ?", (note_id,)).fetchone()
        if row is None:
            raise VoiceNoteNotFoundError(f"There is no voice note {note_id}.")
        task_ids = [task["id"] for task in self._db.execute("SELECT id FROM tasks WHERE voice_note_id = ? ORDER BY id", (note_id,))]
        sticky_note_ids = [
            note["id"] for note in self._db.execute("SELECT id FROM sticky_notes WHERE voice_note_id = ? ORDER BY id", (note_id,))
        ]
        return VoiceNote(
            id=row["id"],
            text=row["text"],
            device=row["device"],
            heard_at=row["heard_at"],
            received_at=row["received_at"],
            submitted_by=row["submitted_by"],
            split_status=row["split_status"],
            split_detail=row["split_detail"],
            task_ids=task_ids,
            sticky_note_ids=sticky_note_ids,
            raw=json.loads(row["raw_json"]),
        )

    def get_voice_note(self, note_id: str) -> VoiceNote:
        with self._lock:
            return self._voice_note(note_id)

    def list_voice_notes(self, limit: int) -> list[VoiceNote]:
        with self._lock:
            ids = [row["id"] for row in self._db.execute("SELECT id FROM voice_notes ORDER BY received_at DESC, rowid DESC LIMIT ?", (limit,))]
            return [self._voice_note(note_id) for note_id in ids]

    def add_voice_note(
        self, text: str, device: str, heard_at: str | None, submitted_by: str, raw: dict[str, Any]
    ) -> tuple[VoiceNote, bool]:
        """Keep a voice note whole, before anything is made of it; answers the note and whether it is new.

        A note whose ``client_ref`` matches one already kept is the voice helper sending it again (its first answer
        was lost on the way back), so the kept one comes back instead of a copy. A new note lets go of old notes no
        task points at.
        """

        def add() -> tuple[VoiceNote, bool]:
            client_ref = raw.get("client_ref")
            if client_ref:
                existing = self._db.execute(
                    "SELECT id FROM voice_notes WHERE json_extract(raw_json, '$.client_ref') = ? AND submitted_by = ?",
                    (client_ref, submitted_by),
                ).fetchone()
                if existing is not None:
                    return self._voice_note(existing["id"]), False
            self._db.execute(
                "DELETE FROM voice_notes WHERE received_at < ? AND split_status != 'pending' "
                "AND NOT EXISTS (SELECT 1 FROM tasks WHERE tasks.voice_note_id = voice_notes.id) "
                "AND NOT EXISTS (SELECT 1 FROM sticky_notes WHERE sticky_notes.voice_note_id = voice_notes.id)",
                (to_iso(self._clock() - ORPHANED_VOICE_NOTE_RETENTION),),
            )
            note_id = "vn_" + secrets.token_hex(6)
            now = self._now()
            self._db.execute(
                "INSERT INTO voice_notes (id, text, device, heard_at, received_at, submitted_by, split_status, raw_json) "
                "VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)",
                (note_id, text, device, heard_at or now, now, submitted_by, json.dumps(raw)),
            )
            return self._voice_note(note_id), True

        return self._write(add)

    def wait_for_split(self, note_id: str, timeout_seconds: float) -> VoiceNote:
        """The voice note once it is no longer waiting to be split, or as it is when the time runs out."""
        deadline = time.monotonic() + timeout_seconds
        version = self.version
        note = self.get_voice_note(note_id)
        while note.split_status == "pending" and time.monotonic() < deadline:
            version = self.wait_for_change(version, deadline - time.monotonic())
            note = self.get_voice_note(note_id)
        return note

    def record_split(
        self, note_id: str, status: str, detail: str, split: list[SplitTask], added_by: str, project_id: int | None = None
    ) -> list[Task]:
        """Turn a kept voice note into its tasks, and record how that went. An entry naming a list is added to that
        list as an item (the list made when there is none by that name); a sticky note goes on the board. What names no
        project goes in ``project_id`` (the project picked where it was said), else the default project. Answers the
        tasks; ``get_voice_note`` names the sticky notes too."""

        def apply() -> list[Task]:
            heard = self._voice_note(note_id)
            picked = project_id is not None and self._db.execute("SELECT 1 FROM projects WHERE id = ?", (project_id,)).fetchone()
            unnamed_project_id = project_id if picked and project_id is not None else self._default_project_id
            heard_at = datetime.fromisoformat(heard.heard_at).astimezone(self._zone)
            now = self._now()
            created_ids = []
            for item in split:
                # The project said for it, else the one picked (else the default); a list named without one is looked
                # for in every project.
                named = self._project_named(item.project) if item.project else None
                item_project_id = named if named is not None else unnamed_project_id
                if item.is_sticky_note:
                    self._insert_note(item.title, "voice", added_by, None, None, note_id, item.said, item.color, item_project_id)
                    continue
                if item.list_name:
                    row = self._find_list_row(item.list_name, named)
                    list_id = (
                        self._insert_list(
                            list_title_from_name(item.list_name), "", False, "voice", added_by, None, False, item_project_id
                        )
                        if row is None
                        else row["id"]
                    )
                    created_ids += self._insert_items(list_id, [item.title], "voice", added_by, note_id, item.said)
                    continue
                # When it is for, from the words said, read as of when they were said; words that say no time mlem
                # reads stay in the notes, so nothing said is lost.
                when = read_when_words(item.when, heard_at) if item.when else None
                notes = item.notes
                if item.when and when is None:
                    notes = f"{notes}\nWhen: {item.when}".strip()
                if item.project and named is None:
                    notes = f"{notes}\nSaid for the project “{item.project}”, which there is none of.".strip()
                cursor = self._db.execute(
                    "INSERT INTO tasks (title, notes, status, for_agents, source, added_by, voice_note_id, said, board, "
                    "project_id, created_at, updated_at) VALUES (?, ?, 'open', ?, 'voice', ?, ?, ?, ?, ?, ?, ?)",
                    (
                        item.title, notes, int(item.for_agents), added_by, note_id, item.said, item.board,
                        item_project_id, now, now,
                    ),
                )
                assert cursor.lastrowid is not None
                if when is not None:
                    self._set(cursor.lastrowid, **self._due_columns(due_from_when(when)))
                created_ids.append(cursor.lastrowid)
            self._db.execute(
                "UPDATE voice_notes SET split_status = ?, split_detail = ? WHERE id = ?", (status, detail, note_id)
            )
            return self._tasks_from_rows([self._task_row(task_id) for task_id in created_ids])

        return self._write(apply)

    # -- labels --------------------------------------------------------------

    def _project_named(self, name: str) -> int | None:
        """The project a name said aloud stands for: its name, short code or a label, case aside; else one whose name
        holds it, or that it holds ("the Japan trip" is "Japan"). None when no project matches."""
        wanted = " ".join(name.lower().split()).removeprefix("the ").removesuffix(" project").strip()
        if not wanted:
            return None
        projects = self._db.execute("SELECT id, name, code, labels FROM projects ORDER BY is_default DESC, id").fetchall()
        for project in projects:
            words = [project["name"].lower(), (project["code"] or project_code(project["name"])).lower()]
            if wanted in words or wanted in (label.lower() for label in json.loads(project["labels"])):
                return int(project["id"])
        for project in projects:
            if re.search(rf"\b{re.escape(wanted)}\b", project["name"].lower()) or re.search(
                rf"\b{re.escape(project['name'].lower())}\b", wanted
            ):
                return int(project["id"])
        return None

    def project_words(self) -> list[str]:
        """Each project as a voice note's split is told of it: its name, with its labels as other words for it."""
        with self._lock:
            words = []
            for project in self._db.execute("SELECT name, labels, is_default FROM projects ORDER BY is_default DESC, id"):
                labels = json.loads(project["labels"])
                extra = [*labels, "the default"] if project["is_default"] else labels
                words.append(f"{project['name']} ({', '.join(extra)})" if extra else project["name"])
            return words

    def _known_labels(self) -> list[str]:
        counts: dict[str, int] = {}
        for row in self._db.execute("SELECT labels FROM tasks WHERE labels IS NOT NULL"):
            for label in json.loads(row["labels"]):
                counts[label] = counts.get(label, 0) + 1
        return sorted(counts, key=lambda label: (-counts[label], label.lower()))

    def known_labels(self) -> list[str]:
        """Every label on the list, the most used first."""
        with self._lock:
            return self._known_labels()

    def unlabelled_tasks(self, limit: int) -> list[Task]:
        """Tasks Claude has yet to pick labels for, oldest first."""
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM tasks WHERE labels IS NULL AND list_id IS NULL ORDER BY id LIMIT ?", (limit,)
            ).fetchall()
            return self._tasks_from_rows(rows)

    def record_labels(self, chosen: dict[int, list[str]]) -> None:
        """Keep the labels Claude picked, on tasks that still have none (the owner may have picked some meanwhile).

        Like the owner's label edits, this leaves each task's updated_at as it was.
        """

        def apply() -> None:
            known = self._known_labels()
            for task_id, labels in chosen.items():
                tidy = normalize_labels(labels, known)
                self._db.execute(
                    "UPDATE tasks SET labels = ? WHERE id = ? AND labels IS NULL", (json.dumps(tidy), task_id)
                )
                known += [label for label in tidy if label not in known]

        self._write(apply)

    # -- phone alerts --------------------------------------------------------

    def latest_event_id(self) -> int:
        """The newest thread entry's id on the whole list; 0 when there is none."""
        with self._lock:
            row = self._db.execute("SELECT MAX(id) AS last FROM events").fetchone()
            return int(row["last"] or 0)

    def alerts_after(self, event_id: int, limit: int) -> list[AlertEvent]:
        """Thread entries after ``event_id`` that the owner hears of at once, oldest first: an agent's question,
        result, a task given back, and any update or comment that tags them; and mlem's reminders. An item finished on
        a list is not one on its own: the list's own result, once every item is done, is. An item's title names its
        list."""
        kinds = ",".join(f"'{kind}'" for kind in _ALERT_KINDS)
        with self._lock:
            rows = self._db.execute(
                f"SELECT events.*, CASE WHEN parent.id IS NULL THEN tasks.title "
                f"ELSE tasks.title || ' (' || parent.title || ')' END AS task_title "
                f"FROM events JOIN tasks ON tasks.id = events.task_id LEFT JOIN tasks AS parent ON parent.id = tasks.list_id "
                f"WHERE events.id > ? AND ((events.actor = 'agent' AND (events.kind IN ({kinds}) OR events.mentions_you = 1) "
                f"AND NOT (events.kind = 'result' AND tasks.list_id IS NOT NULL AND events.mentions_you = 0)) "
                f"OR (events.actor = 'system' AND events.kind = 'reminder')) "
                f"ORDER BY events.id LIMIT ?",
                (event_id, limit),
            ).fetchall()
        return [
            AlertEvent(
                event_id=row["id"],
                kind=row["kind"],
                actor_name=row["actor_name"],
                text=row["text"],
                mentions_you=bool(row["mentions_you"]),
                task_id=row["task_id"],
                task_title=row["task_title"],
            )
            for row in rows
        ]

    # -- reminders -----------------------------------------------------------

    def fire_due_reminders(self) -> list[int]:
        """Remind the owner of every task whose reminder time has come, with a 'reminder' entry on its thread (which
        the phone alerts send). A task done meanwhile is let go quietly. Answers the ids of the tasks reminded."""
        with self._lock:
            due = self._db.execute(
                "SELECT id FROM tasks WHERE remind_at IS NOT NULL AND remind_at <= ? "
                "AND (reminded_at IS NULL OR reminded_at != remind_at)",
                (self._now(),),
            ).fetchall()
        if not due:
            return []

        def apply() -> list[int]:
            reminded = []
            for found in due:
                row = self._db.execute("SELECT * FROM tasks WHERE id = ?", (found["id"],)).fetchone()
                if row is None or row["remind_at"] is None or row["reminded_at"] == row["remind_at"]:
                    continue
                if row["status"] != "done":
                    # Dated, as the thread is read later than it is written: "Sun, Nov 15 at 5:00 PM".
                    words = self._due_words(row, is_dated=True)
                    self._add_event(row["id"], None, "reminder", words[:1].upper() + words[1:])
                    reminded.append(row["id"])
                self._db.execute("UPDATE tasks SET reminded_at = remind_at WHERE id = ?", (row["id"],))
            return reminded

        return self._write(apply)

    def next_moment(self) -> datetime | None:
        """The next moment the time alone changes something: a reminder falls due, or a task agents wait for reaches
        its day. None when nothing is waiting on the clock."""
        now = self._now()
        with self._lock:
            row = self._db.execute(
                "SELECT MIN(moment) AS next FROM ("
                "SELECT remind_at AS moment FROM tasks WHERE remind_at > ? AND status != 'done' "
                "AND (reminded_at IS NULL OR reminded_at != remind_at) "
                "UNION ALL SELECT starts_at FROM tasks WHERE due_kind = 'on' AND starts_at > ? AND status = 'open' "
                "AND for_agents = 1)",
                (now, now),
            ).fetchone()
        return datetime.fromisoformat(row["next"]) if row["next"] else None

    def touch(self) -> None:
        """Move the version on, though nothing was written: a task agents waited for has reached its day, and an
        agent waiting for work looks again."""
        self._bump()

    def due_summary(self, day: date) -> tuple[list[Task], list[Task]]:
        """What is not done and is for ``day`` (timed first, by time), and what is overdue: for a day before it."""
        with self._lock:
            today = self._db.execute(
                "SELECT * FROM tasks WHERE due_date = ? AND status != 'done' ORDER BY due_time IS NULL, due_time, id",
                (day.isoformat(),),
            ).fetchall()
            overdue = self._db.execute(
                "SELECT * FROM tasks WHERE due_date < ? AND status != 'done' ORDER BY due_date, due_time, id",
                (day.isoformat(),),
            ).fetchall()
            return self._tasks_from_rows(today), self._tasks_from_rows(overdue)

    # -- the calendar --------------------------------------------------------

    def timed_tasks(self) -> list[Task]:
        """Every task and list with a time of day, done or not: what the calendar shows."""
        with self._lock:
            return self._tasks_from_rows(
                self._db.execute("SELECT * FROM tasks WHERE due_date IS NOT NULL AND due_time IS NOT NULL ORDER BY id").fetchall()
            )

    def calendar_events(self) -> dict[int, CalendarEventRecord]:
        """The calendar event kept for each task (a task since deleted keeps its record until its event is taken off)."""
        with self._lock:
            return {
                row["task_id"]: CalendarEventRecord(event_id=row["event_id"], fingerprint=row["fingerprint"], html_link=row["html_link"])
                for row in self._db.execute("SELECT * FROM calendar_events")
            }

    def keep_calendar_event(self, task_id: int, event_id: str, fingerprint: str, html_link: str) -> None:
        def keep() -> None:
            self._db.execute(
                "INSERT INTO calendar_events (task_id, event_id, fingerprint, html_link, synced_at) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(task_id) DO UPDATE SET event_id = excluded.event_id, fingerprint = excluded.fingerprint, "
                "html_link = excluded.html_link, synced_at = excluded.synced_at",
                (task_id, event_id, fingerprint, html_link, self._now()),
            )

        self._write_quietly(keep)

    def forget_calendar_event(self, task_id: int) -> None:
        self._write_quietly(lambda: self._db.execute("DELETE FROM calendar_events WHERE task_id = ?", (task_id,)))

    def forget_calendar_events(self) -> None:
        """Forget every event kept, as when the calendar they were on is gone."""
        self._write_quietly(lambda: self._db.execute("DELETE FROM calendar_events"))

    # -- short titles --------------------------------------------------------

    def untitled_tasks(self, limit: int) -> list[Task]:
        """Tasks whose title has yet to be looked at for length, oldest first."""
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM tasks WHERE title_checked = 0 ORDER BY id LIMIT ?", (limit,)
            ).fetchall()
            return self._tasks_from_rows(rows)

    def record_titles(self, looked_at: list[Task], shortened: dict[int, str]) -> None:
        """Mark the ``looked_at`` tasks' titles as looked at, and give those in ``shortened`` Claude's short title,
        keeping what was typed in ``title_as_given``. Only a title still as it was looked at changes: one the owner
        retitled meanwhile keeps the owner's title, and one a voice correction redid is looked at again.

        Like labels, this leaves each task's updated_at as it was: a shorter title is not news for an agent.
        """

        def apply() -> None:
            for task in looked_at:
                short = shortened.get(task.id, "").strip()
                if short and short != task.title:
                    self._db.execute(
                        "UPDATE tasks SET title_as_given = COALESCE(title_as_given, title), title = ?, title_checked = 1 "
                        "WHERE id = ? AND title_checked = 0 AND title = ?",
                        (short, task.id, task.title),
                    )
                self._db.execute("UPDATE tasks SET title_checked = 1 WHERE id = ? AND title = ?", (task.id, task.title))

        self._write(apply)

    # -- sticky notes --------------------------------------------------------

    def _note_row(self, note_id: int) -> sqlite3.Row:
        row = self._db.execute("SELECT * FROM sticky_notes WHERE id = ?", (note_id,)).fetchone()
        if row is None:
            raise NoteNotFoundError(f"There is no sticky note {note_id}.")
        return row

    def _board_where(self, task_id: int | None, project_id: int | None) -> tuple[str, tuple[int, ...]]:
        """The condition naming one board's rows (notes or drawn records): a task's own board, or a project's own
        (the default project's when neither is named), and the project it is in."""
        if task_id is not None:
            self._task_row(task_id)
            return "task_id = ?", (task_id,)
        return "task_id IS NULL AND project_id = ?", (self._project_id_or_default(project_id),)

    def _note_spots(self, task_id: int | None, project_id: int | None, leaving_out: int | None = None) -> list[Spot]:
        """Where the notes on one board are: a project's own board (``task_id`` None), or a task's own."""
        where, values = self._board_where(task_id, project_id)
        rows = self._db.execute(f"SELECT id, x, y FROM sticky_notes WHERE {where}", values).fetchall()
        return [(row["x"], row["y"]) for row in rows if row["id"] != leaving_out]

    def _insert_note(
        self,
        text: str,
        source: str,
        added_by: str,
        wanted: Spot | None,
        task_id: int | None = None,
        voice_note_id: str | None = None,
        said: str | None = None,
        color: NoteColor = "yellow",
        project_id: int | None = None,
    ) -> int:
        in_project = self._task_row(task_id)["project_id"] if task_id is not None else self._project_id_or_default(project_id)
        others = self._note_spots(task_id, in_project)
        x, y = first_free_slot(others) if wanted is None else nearest_free_spot(wanted, others)
        now = self._now()
        cursor = self._db.execute(
            "INSERT INTO sticky_notes (text, x, y, source, added_by, voice_note_id, said, task_id, color, project_id, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (text.strip(), x, y, source, added_by, voice_note_id, said, task_id, color, in_project, now, now),
        )
        assert cursor.lastrowid is not None
        return cursor.lastrowid

    def list_notes(self, task_id: int | None = None, project_id: int | None = None) -> list[StickyNote]:
        """Every sticky note on one board, oldest first: a project's own (the default project's when none is named),
        or with ``task_id``, that task's own."""
        with self._lock:
            where, values = self._board_where(task_id, project_id)
            rows = self._db.execute(f"SELECT * FROM sticky_notes WHERE {where} ORDER BY id", values).fetchall()
        origin = self._link_origin()
        return [self._note(row, origin) for row in rows]

    @staticmethod
    def _note(row: sqlite3.Row, origin: str | None) -> StickyNote:
        return StickyNote(**dict(row), link=link(origin, "note", row["id"]))

    def get_note(self, note_id: int) -> StickyNote:
        with self._lock:
            return self._note(self._note_row(note_id), self._link_origin())

    def add_note(
        self,
        text: str,
        source: str,
        added_by: str,
        wanted: Spot | None = None,
        task_id: int | None = None,
        color: NoteColor = "yellow",
        project_id: int | None = None,
    ) -> StickyNote:
        """Put a note on a project's board (the default project's when none is named), or with ``task_id`` on that
        task's own: on the free spot nearest ``wanted``, or with none, in the first free slot."""

        def add() -> StickyNote:
            note_id = self._insert_note(text, source, added_by, wanted, task_id, color=color, project_id=project_id)
            return self._note(self._note_row(note_id), self._link_origin())

        return self._write(add)

    def edit_note(self, note_id: int, edit: NoteEdit) -> StickyNote:
        """Change what a note says or its colour, put back what it said before Claude shortened it, or move it: to the
        spot asked for when that overlaps no other note, else to the free spot nearest it."""

        def apply() -> StickyNote:
            row = self._note_row(note_id)
            columns: dict[str, Any] = {}
            if edit.restore_original and row["original_text"] is not None:
                columns |= {"text": row["original_text"], "original_text": None}
            if edit.text is not None:
                columns["text"] = edit.text.strip()
            if edit.color is not None and edit.color != row["color"]:
                columns["color"] = edit.color
            if edit.x is not None and edit.y is not None:
                columns["x"], columns["y"] = nearest_free_spot(
                    (edit.x, edit.y), self._note_spots(row["task_id"], row["project_id"], leaving_out=note_id)
                )
            if columns:
                columns["updated_at"] = self._now()
                assignments = ", ".join(f"{name} = ?" for name in columns)
                self._db.execute(f"UPDATE sticky_notes SET {assignments} WHERE id = ?", (*columns.values(), note_id))
            return self._note(self._note_row(note_id), self._link_origin())

        return self._write(apply)

    def delete_note(self, note_id: int) -> None:
        """Take a note off the board, and untie any arrow drawn on the tldraw board that was tied to it."""

        def delete() -> None:
            self._note_row(note_id)
            self._db.execute("DELETE FROM sticky_notes WHERE id = ?", (note_id,))
            self._db.execute(
                "DELETE FROM board_records WHERE json_extract(record, '$.typeName') = 'binding' "
                "AND ? IN (json_extract(record, '$.fromId'), json_extract(record, '$.toId'))",
                (note_shape_id(note_id),),
            )

        self._write(delete)

    def record_shortened(self, note_id: int, was: str, short: str) -> StickyNote:
        """Give a note Claude's shorter wording, keeping what it said in ``original_text`` (the first wording, when it
        was shortened before). Refused when the note no longer says ``was``: the owner changed it meanwhile."""

        def apply() -> StickyNote:
            row = self._note_row(note_id)
            if row["text"] != was:
                raise TaskConflictError("The note changed while Claude was shortening it, so it was left as it is.")
            self._db.execute(
                "UPDATE sticky_notes SET original_text = COALESCE(original_text, text), text = ?, updated_at = ? "
                "WHERE id = ?",
                (short, self._now(), note_id),
            )
            return self._note(self._note_row(note_id), self._link_origin())

        return self._write(apply)

    # -- what else is on the tldraw board -------------------------------------

    def board_drawing(
        self, since: str | None = None, task_id: int | None = None, project_id: int | None = None
    ) -> BoardDrawing:
        """Everything on the tldraw board besides the notes (tldraw's own records), or with ``since`` the records saved
        at or after it, and the tldraw schema they were saved under, so a later tldraw can bring them up to date. A
        project's own board's (the default project's when none is named), or with ``task_id``, that task's own."""
        with self._lock:
            version = self.version
            where, values = self._board_where(task_id, project_id)
            ids = [row["id"] for row in self._db.execute(f"SELECT id FROM board_records WHERE {where} ORDER BY id", values)]
            rows = self._db.execute(
                f"SELECT record FROM board_records WHERE {where} AND updated_at >= ? ORDER BY id",
                (*values, since or ""),
            ).fetchall()
            saved_at = self._db.execute(
                f"SELECT MAX(updated_at) AS saved_at FROM board_records WHERE {where}", values
            ).fetchone()["saved_at"]
            schema = self._db.execute("SELECT value FROM board_settings WHERE name = 'tldraw_schema'").fetchone()
        return BoardDrawing(
            records=[json.loads(row["record"]) for row in rows],
            ids=ids,
            saved_at=saved_at,
            tldraw_schema=json.loads(schema["value"]) if schema else None,
            version=version,
        )

    def save_board_drawing(
        self,
        put: list[dict[str, Any]],
        remove: list[str],
        tldraw_schema: dict[str, Any] | None,
        task_id: int | None = None,
        project_id: int | None = None,
        *,
        by: ShapeAuthor,
    ) -> None:
        """Keep the records the tldraw board added or changed, and let go of the ones it removed: on a project's own
        board (the default project's when none is named), or with ``task_id``, that task's own. A record is one
        board's: another board's of the same id is left be. Each shape keeps who drew it and who last changed it,
        ``by`` being who saved this (whiteboard.with_authors)."""

        def save() -> None:
            in_project = (
                self._task_row(task_id)["project_id"] if task_id is not None else self._project_id_or_default(project_id)
            )
            where, values = self._board_where(task_id, project_id)
            now = self._now()
            author = by.model_dump()
            for sent in put:
                kept = self._db.execute(
                    f"SELECT record FROM board_records WHERE id = ? AND {where}", (sent["id"], *values)
                ).fetchone()
                record = with_authors(sent, json.loads(kept["record"]) if kept else None, author)
                self._db.execute(
                    "INSERT INTO board_records (id, record, updated_at, task_id, project_id) VALUES (?, ?, ?, ?, ?) "
                    "ON CONFLICT(id) DO UPDATE SET record = excluded.record, updated_at = excluded.updated_at "
                    "WHERE board_records.task_id IS excluded.task_id AND board_records.project_id = excluded.project_id",
                    (record["id"], json.dumps(record), now, task_id, in_project),
                )
            for record_id in remove:
                self._db.execute(f"DELETE FROM board_records WHERE id = ? AND {where}", (record_id, *values))
            if tldraw_schema is not None:
                self._db.execute(
                    "INSERT OR REPLACE INTO board_settings (name, value) VALUES ('tldraw_schema', ?)",
                    (json.dumps(tldraw_schema),),
                )

        self._write(save)

    # -- settings ------------------------------------------------------------

    def settings(self, project_id: int | None = None) -> Settings:
        """A project's board settings (the default project's when none is named), as the page first kept them."""
        with self._lock:
            row = self._project_row(self._project_id_or_default(project_id))
        return Settings(
            notes_on_whiteboard=bool(row["notes_on_whiteboard"]),
            agents_on_whiteboard=bool(row["agents_on_whiteboard"]),
            agents_on_stickies=bool(row["agents_on_stickies"]),
        )

    def edit_settings(self, edit: SettingsEdit, project_id: int | None = None) -> Settings:
        """Change the board settings named in ``edit`` on a project (the default one when none is named); the rest stay."""
        in_project = self._project_id_or_default(project_id)
        self.edit_project(in_project, ProjectEdit(**edit.model_dump(exclude_none=True)))
        return self.settings(in_project)

    # -- projects ------------------------------------------------------------

    def _projects_from_rows(self, rows: list[sqlite3.Row]) -> list[Project]:
        origin = self._link_origin()
        counts = {
            count["project_id"]: count
            for count in self._db.execute(
                "SELECT project_id, COUNT(*) AS total, "
                "SUM(kind = 'task' AND status != 'done') AS tasks_open, SUM(kind = 'list' AND status != 'done') AS lists_open "
                "FROM tasks GROUP BY project_id"
            )
        }
        notes = {
            count["project_id"]: int(count["total"])
            for count in self._db.execute("SELECT project_id, COUNT(*) AS total FROM sticky_notes GROUP BY project_id")
        }
        drawn = {
            count["project_id"]: int(count["total"])
            for count in self._db.execute(
                "SELECT project_id, COUNT(*) AS total FROM board_records WHERE id LIKE 'shape:%' GROUP BY project_id"
            )
        }
        projects = []
        for row in rows:
            count = counts.get(row["id"])
            projects.append(
                Project(
                    id=row["id"],
                    name=row["name"],
                    color=row["color"],
                    icon=row["icon"],
                    code=row["code"] or project_code(row["name"]),
                    code_by_owner=bool(row["code"]),
                    labels=json.loads(row["labels"]),
                    is_default=bool(row["is_default"]),
                    agents_may_connect=bool(row["agents_may_connect"]),
                    agents_on_tasks=bool(row["agents_on_tasks"]),
                    agents_on_lists=bool(row["agents_on_lists"]),
                    agents_on_whiteboard=bool(row["agents_on_whiteboard"]),
                    agents_on_stickies=bool(row["agents_on_stickies"]),
                    notes_on_whiteboard=bool(row["notes_on_whiteboard"]),
                    graph_direction=row["graph_direction"] if row["graph_direction"] in ("down", "right") else "down",
                    graph_hide_unlinked=bool(row["graph_hide_unlinked"]),
                    graph_open_lists=json.loads(row["graph_open_lists"] or "[]"),
                    created_at=row["created_at"],
                    updated_at=row["updated_at"],
                    tasks_open=int(count["tasks_open"] or 0) if count else 0,
                    lists_open=int(count["lists_open"] or 0) if count else 0,
                    tasks_total=int(count["total"]) if count else 0,
                    notes_total=notes.get(row["id"], 0),
                    drawn_total=drawn.get(row["id"], 0),
                    link=link(origin, "project", row["id"]),
                    graph_link=link(origin, "graph", row["id"]),
                )
            )
        return projects

    def list_projects(self) -> list[Project]:
        """Every project, the default first, then in the order made."""
        with self._lock:
            rows = self._db.execute("SELECT * FROM projects ORDER BY is_default DESC, id").fetchall()
            return self._projects_from_rows(rows)

    def get_project(self, project_id: int) -> Project:
        with self._lock:
            return self._projects_from_rows([self._project_row(project_id)])[0]

    def create_project(self, name: str, color: str = "blue", icon: str = "", labels: list[str] | None = None) -> Project:
        """A new project, in its own colour and icon, with labels for finding it."""

        def create() -> Project:
            now = self._now()
            cursor = self._db.execute(
                "INSERT INTO projects (name, color, icon, labels, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                (_project_name(name), color, _project_icon(icon), json.dumps(normalize_project_labels(labels or [])), now, now),
            )
            assert cursor.lastrowid is not None
            return self._projects_from_rows([self._project_row(cursor.lastrowid)])[0]

        return self._write(create)

    def edit_project(self, project_id: int, edit: ProjectEdit) -> Project:
        """Change a project's name, colour, icon or labels, or what it lets agents do. Turning agents off its tasks (or
        its lists, or the whole project) takes back every task there an agent holds."""

        def apply() -> Project:
            row = self._project_row(project_id)
            columns: dict[str, Any] = {}
            if edit.name is not None:
                columns["name"] = _project_name(edit.name)
            if edit.color is not None:
                columns["color"] = edit.color
            if edit.icon is not None:
                columns["icon"] = _project_icon(edit.icon)
            if edit.code is not None:
                columns["code"] = _project_code(edit.code)
            if edit.labels is not None:
                columns["labels"] = json.dumps(normalize_project_labels(edit.labels))
            for name in _PROJECT_SWITCHES:
                value = getattr(edit, name)
                if value is not None:
                    columns[name] = int(value)
            if edit.graph_direction is not None:
                columns["graph_direction"] = edit.graph_direction
            if edit.graph_hide_unlinked is not None:
                columns["graph_hide_unlinked"] = int(edit.graph_hide_unlinked)
            if edit.graph_open_lists is not None:
                columns["graph_open_lists"] = json.dumps(sorted({int(list_id) for list_id in edit.graph_open_lists}))
            if columns:
                columns["updated_at"] = self._now()
                assignments = ", ".join(f"{name} = ?" for name in columns)
                self._db.execute(f"UPDATE projects SET {assignments} WHERE id = ?", (*columns.values(), project_id))
            self._take_back_held(project_id, row)
            return self._projects_from_rows([self._project_row(project_id)])[0]

        return self._write(apply)

    def _take_back_held(self, project_id: int, before: sqlite3.Row) -> None:
        """Take back every task an agent holds in a project that no longer lets agents at it (at all, at its tasks, or
        at its lists), the way the owner's own switch does."""
        after = self._project_row(project_id)
        gone_closed = bool(before["agents_may_connect"]) and not after["agents_may_connect"]
        tasks_off = bool(before["agents_on_tasks"]) and not after["agents_on_tasks"]
        lists_off = bool(before["agents_on_lists"]) and not after["agents_on_lists"]
        if not (gone_closed or tasks_off or lists_off):
            return
        held = self._db.execute(
            "SELECT * FROM tasks WHERE project_id = ? AND status IN ('working', 'waiting') ORDER BY id", (project_id,)
        ).fetchall()
        for task in held:
            is_item = task["list_id"] is not None
            if gone_closed or (is_item and lists_off) or (not is_item and tasks_off):
                self._set(task["id"], status="open", agent_id=None, agent_name=None, activity_at=None)
                self._add_event(task["id"], YOU, "released", f"You took this back from {task['agent_name']}.")
                if is_item:
                    self._sync_list(task["list_id"], None)

    def _empty_project(self, project_id: int) -> None:
        """Take everything out of a project: its tasks and lists (with their threads and their own boards), the notes
        on its board, and what is drawn on its whiteboard."""
        self._db.execute("DELETE FROM tasks WHERE project_id = ?", (project_id,))
        self._db.execute("DELETE FROM sticky_notes WHERE project_id = ?", (project_id,))
        self._db.execute("DELETE FROM board_records WHERE project_id = ?", (project_id,))

    def delete_project(self, project_id: int) -> None:
        """Delete a project with everything in it. The default project is never deleted."""

        def delete() -> None:
            row = self._project_row(project_id)
            if row["is_default"]:
                raise TaskConflictError("The default project cannot be deleted. Purge it instead to empty it.")
            self._empty_project(project_id)
            self._db.execute("DELETE FROM projects WHERE id = ?", (project_id,))

        self._write(delete)

    def purge_project(self, project_id: int) -> Project:
        """Empty a project for good: every task and list, every sticky note and everything drawn in it are deleted;
        the project itself, its look and its settings stay."""

        def purge() -> Project:
            self._project_row(project_id)
            self._empty_project(project_id)
            return self._projects_from_rows([self._project_row(project_id)])[0]

        return self._write(purge)

    # -- a project as a whole: kept as a version, put back to one, or copied (etch's project history) ---------------

    def project_snapshot(self, project_id: int) -> dict[str, Any]:
        """Everything in a project as it is now, as kept rows: the project, its tasks and lists (each with its thread
        and what it waits on), the sticky notes on its boards (its own and its tasks'), and what is drawn on them with
        the tldraw schema it was drawn under. What only says when a thing was last touched or looked at is left out
        (``snapshots.TASK_COLUMNS`` and its neighbours name what is kept), so a project nobody changed reads the same."""
        with self._lock:
            project = self._project_row(project_id)
            tasks = self._db.execute("SELECT * FROM tasks WHERE project_id = ? ORDER BY id", (project_id,)).fetchall()
            events = self._db.execute(
                "SELECT events.* FROM events JOIN tasks ON tasks.id = events.task_id WHERE tasks.project_id = ? "
                "ORDER BY events.id",
                (project_id,),
            ).fetchall()
            blockers = self._db.execute(
                "SELECT dependencies.* FROM dependencies JOIN tasks ON tasks.id = dependencies.blocked_id "
                "WHERE tasks.project_id = ? ORDER BY dependencies.blocked_id, dependencies.blocker_id",
                (project_id,),
            ).fetchall()
            notes = self._db.execute("SELECT * FROM sticky_notes WHERE project_id = ? ORDER BY id", (project_id,)).fetchall()
            records = self._db.execute(
                "SELECT id, record, task_id FROM board_records WHERE project_id = ? ORDER BY id", (project_id,)
            ).fetchall()
            schema = self._db.execute("SELECT value FROM board_settings WHERE name = 'tldraw_schema'").fetchone()
        code = project["code"] or project_code(project["name"])
        events_of: dict[int, list[dict[str, Any]]] = {}
        for event in events:
            events_of.setdefault(event["task_id"], []).append({name: event[name] for name in EVENT_COLUMNS})
        blocked_by: dict[int, list[dict[str, Any]]] = {}
        for edge in blockers:
            blocked_by.setdefault(edge["blocked_id"], []).append(
                {"blocker_id": edge["blocker_id"], "added_by": edge["added_by"], "created_at": edge["created_at"]}
            )
        return {
            "project": {
                "id": project_id,
                "name": project["name"],
                "code": code,
                "last_number": project["last_number"],
                **{name: project[name] for name in PROJECT_COLUMNS},
            },
            "tasks": [
                {
                    "id": row["id"],
                    "code": f"{code}-{row['number']}",
                    **{name: row[name] for name in TASK_COLUMNS},
                    "events": events_of.get(row["id"], []),
                    "blocked_by": blocked_by.get(row["id"], []),
                }
                for row in tasks
            ],
            "notes": [{"id": row["id"], **{name: row[name] for name in NOTE_COLUMNS}} for row in notes],
            "board": {
                "records": [{"id": row["id"], "task_id": row["task_id"], "record": json.loads(row["record"])} for row in records],
                "tldraw_schema": json.loads(schema["value"]) if schema else None,
            },
        }

    def _row_exists(self, table: str, row_id: Any) -> bool:
        return row_id is not None and self._db.execute(f"SELECT 1 FROM {table} WHERE id = ?", (row_id,)).fetchone() is not None

    def _archive_project(self, project: sqlite3.Row) -> int:
        """The project a project's archived tasks go to (``<name> (archived)``), made with agents kept out the first
        time it is needed."""
        name = _project_name(f"{project['name']} (archived)")
        found = self._db.execute("SELECT id FROM projects WHERE name = ? AND is_default = 0 ORDER BY id LIMIT 1", (name,)).fetchone()
        if found is not None:
            return int(found["id"])
        now = self._now()
        cursor = self._db.execute(
            "INSERT INTO projects (name, color, icon, labels, agents_may_connect, created_at, updated_at) "
            "VALUES (?, 'grey', '', '[]', 0, ?, ?)",
            (name, now, now),
        )
        assert cursor.lastrowid is not None
        return cursor.lastrowid

    def _insert_events(self, task_id: int, events: list[dict[str, Any]], new_ids: dict[int, int] | None = None) -> None:
        """Put a task's thread back: each event with its own id, or with ``new_ids`` given, a new id (kept in it) and
        what it answers named by the new id."""
        for event in events:
            columns = {name: event.get(name) for name in EVENT_COLUMNS}
            if new_ids is None:
                if self._row_exists("events", columns["id"]):
                    continue
            else:
                old_id = columns.pop("id")
                ref = columns.get("ref_event_id")
                columns["ref_event_id"] = new_ids.get(ref) if ref is not None else None
            names = ["task_id", *columns]
            cursor = self._db.execute(
                f"INSERT INTO events ({', '.join(names)}) VALUES ({', '.join('?' for _ in names)})", (task_id, *columns.values())
            )
            if new_ids is not None:
                assert cursor.lastrowid is not None
                new_ids[int(old_id)] = cursor.lastrowid

    def restore_project(self, project_id: int, snapshot: dict[str, Any], when: str) -> dict[str, Any]:
        """Put a project's tasks and lists, sticky notes and drawing back to how ``snapshot`` (a ``project_snapshot``)
        has them, in one write. Nothing on the list is deleted: a task or list made since is archived (moved to the
        project's archive, made the first time, with a line in its thread saying what it was); a task the snapshot
        has that has since been deleted is made again with its thread. A task an agent held then is put back open,
        since no agent holds it now. Notes and drawn records the snapshot lacks are taken off the board (the version
        saved before a restore keeps them). ``when`` names the version, for the lines in the threads."""

        def apply() -> dict[str, Any]:
            project = self._project_row(project_id)
            code = project["code"] or project_code(project["name"])
            now = self._now()
            wanted = {int(task["id"]): task for task in snapshot.get("tasks", [])}
            current = self._db.execute("SELECT * FROM tasks WHERE project_id = ? ORDER BY id", (project_id,)).fetchall()
            leaving = [row for row in current if row["id"] not in wanted]
            leaving_ids = {row["id"] for row in leaving}
            archived: list[dict[str, Any]] = []
            archive_id = self._archive_project(project) if leaving else None
            for row in leaving:
                columns: dict[str, Any] = {"project_id": archive_id}
                if row["list_id"] is not None and row["list_id"] not in leaving_ids:
                    # An item added since to a list that stays: it leaves the list.
                    columns["list_id"] = None
                if row["status"] in ("working", "waiting"):
                    columns.update(status="open", agent_id=None, agent_name=None, activity_at=None)
                self._set(row["id"], **columns)
                self._db.execute("UPDATE sticky_notes SET project_id = ? WHERE task_id = ?", (archive_id, row["id"]))
                self._db.execute("UPDATE board_records SET project_id = ? WHERE task_id = ?", (archive_id, row["id"]))
                was = f"{code}-{row['number']}"
                self._add_event(
                    row["id"], YOU, "moved",
                    f"Archived when “{project['name']}” was put back to how it was at {when}: it was made after that. It was {was}.",
                )
                archived.append({"id": row["id"], "title": row["title"], "was": was})
            changed = 0
            remade = 0
            # Lists and loose tasks before the items on lists, so an item's list is there first.
            for task in sorted(wanted.values(), key=lambda t: (t.get("list_id") is not None, int(t["id"]))):
                task_id = int(task["id"])
                columns = {name: task.get(name) for name in TASK_COLUMNS if name not in ("made_for_task_id", "number")}
                columns["project_id"] = project_id
                if not self._row_exists("tasks", columns["list_id"]):
                    columns["list_id"] = None
                if not self._row_exists("voice_notes", columns["voice_note_id"]):
                    columns["voice_note_id"] = None
                if columns["status"] in ("working", "waiting"):
                    columns.update(status="open", agent_id=None, agent_name=None)
                existing = self._db.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
                differs = existing is None or any(existing[name] != value for name, value in columns.items())
                if existing is None:
                    # Its title was looked at already (Claude does not shorten it again).
                    names = ["id", *columns, "title_checked", "updated_at"]
                    self._db.execute(
                        f"INSERT INTO tasks ({', '.join(names)}) VALUES ({', '.join('?' for _ in names)})",
                        (task_id, *columns.values(), 1, now),
                    )
                    remade += 1
                elif differs:
                    self._set(task_id, **columns)
                    changed += 1
                # Its number as it was (moving or making it again gave it a new one).
                self._db.execute("UPDATE tasks SET number = ? WHERE id = ?", (task.get("number"), task_id))
                self._insert_events(task_id, task.get("events", []))
                if differs:
                    self._add_event(task_id, YOU, "moved", f"Put back to how it was at {when}.")
            numbers = [int(task["number"]) for task in wanted.values() if task.get("number") is not None]
            if numbers:
                self._db.execute(
                    "UPDATE projects SET last_number = MAX(last_number, ?) WHERE id = ?", (max(numbers), project_id)
                )
            for task in wanted.values():
                made_for = task.get("made_for_task_id")
                self._db.execute(
                    "UPDATE tasks SET made_for_task_id = ? WHERE id = ?",
                    (made_for if self._row_exists("tasks", made_for) else None, task["id"]),
                )
                self._db.execute("DELETE FROM dependencies WHERE blocked_id = ?", (task["id"],))
                for edge in task.get("blocked_by", []):
                    if self._row_exists("tasks", edge.get("blocker_id")):
                        self._db.execute(
                            "INSERT OR IGNORE INTO dependencies (blocker_id, blocked_id, added_by, created_at) VALUES (?, ?, ?, ?)",
                            (edge["blocker_id"], task["id"], edge.get("added_by") or "You", edge.get("created_at") or now),
                        )
            wanted_notes = {int(note["id"]): note for note in snapshot.get("notes", [])}
            for row in self._db.execute("SELECT id FROM sticky_notes WHERE project_id = ?", (project_id,)).fetchall():
                if row["id"] not in wanted_notes:
                    self._db.execute("DELETE FROM sticky_notes WHERE id = ?", (row["id"],))
            for note_id, note in wanted_notes.items():
                columns = {name: note.get(name) for name in NOTE_COLUMNS}
                columns["project_id"] = project_id
                if columns["task_id"] is not None and not self._row_exists("tasks", columns["task_id"]):
                    continue
                if not self._row_exists("voice_notes", columns["voice_note_id"]):
                    columns["voice_note_id"] = None
                if self._row_exists("sticky_notes", note_id):
                    assignments = ", ".join(f"{name} = ?" for name in columns)
                    self._db.execute(
                        f"UPDATE sticky_notes SET {assignments}, updated_at = ? WHERE id = ?", (*columns.values(), now, note_id)
                    )
                else:
                    names = ["id", *columns, "updated_at"]
                    self._db.execute(
                        f"INSERT INTO sticky_notes ({', '.join(names)}) VALUES ({', '.join('?' for _ in names)})",
                        (note_id, *columns.values(), now),
                    )
            board = snapshot.get("board") or {}
            wanted_records = {str(entry["id"]): entry for entry in board.get("records", [])}
            for row in self._db.execute("SELECT id FROM board_records WHERE project_id = ?", (project_id,)).fetchall():
                if row["id"] not in wanted_records:
                    self._db.execute("DELETE FROM board_records WHERE id = ?", (row["id"],))
            for record_id, entry in wanted_records.items():
                task_id = entry.get("task_id")
                if task_id is not None and not self._row_exists("tasks", task_id):
                    continue
                self._db.execute(
                    "INSERT INTO board_records (id, record, updated_at, task_id, project_id) VALUES (?, ?, ?, ?, ?) "
                    "ON CONFLICT(id) DO UPDATE SET record = excluded.record, updated_at = excluded.updated_at, "
                    "task_id = excluded.task_id, project_id = excluded.project_id",
                    (record_id, json.dumps(entry["record"]), now, task_id, project_id),
                )
            archive = self._project_row(archive_id)["name"] if archive_id is not None else None
            return {
                "archived": archived,
                "archive_project_id": archive_id,
                "archive_project_name": archive,
                "tasks_changed": changed,
                "tasks_made_again": remade,
                "notes": len(wanted_notes),
                "records": len(wanted_records),
            }

        return self._write(apply)

    def fork_project(self, name: str, snapshot: dict[str, Any], when: str) -> dict[str, Any]:
        """A new project named ``name`` holding a copy of ``snapshot`` (a ``project_snapshot``): the original's look
        and agent switches, a code of its own (so task codes never collide), every task and list with its number and
        thread, what each waits on, the sticky notes, and everything drawn, all with ids of their own and every
        reference between them (a shape's parent, an arrow's ends, a picture's asset, a task's whiteboard parts)
        pointing at the copies. Nothing an agent held is held in the copy, and the copy sends no reminders. Answers
        the new project and the ids each original became."""

        def apply() -> dict[str, Any]:
            source = snapshot.get("project") or {}
            taken = {row["code"] or project_code(row["name"]) for row in self._db.execute("SELECT code, name FROM projects")}
            code = unique_code(project_code(name), taken)
            now = self._now()
            kept = {column: source[column] for column in PROJECT_COLUMNS if source.get(column) is not None}
            names = ["name", "code", *kept, "created_at", "updated_at"]
            cursor = self._db.execute(
                f"INSERT INTO projects ({', '.join(names)}) VALUES ({', '.join('?' for _ in names)})",
                (_project_name(name), code, *kept.values(), now, now),
            )
            assert cursor.lastrowid is not None
            new_project = cursor.lastrowid
            tasks = list(snapshot.get("tasks", []))
            task_ids: dict[int, int] = {}
            for task in sorted(tasks, key=lambda t: (t.get("list_id") is not None, t.get("number") or 0, int(t["id"]))):
                columns = {column: task.get(column) for column in TASK_COLUMNS if column not in ("made_for_task_id", "number")}
                columns["project_id"] = new_project
                columns["list_id"] = task_ids.get(int(columns["list_id"])) if columns["list_id"] is not None else None
                columns["canvas_ref"] = None
                if not self._row_exists("voice_notes", columns["voice_note_id"]):
                    columns["voice_note_id"] = None
                if columns["status"] in ("working", "waiting"):
                    columns.update(status="open", agent_id=None, agent_name=None)
                columns.update(remind_before=None, remind_at=None, reminded_at=None)
                # Its title was looked at in the original (Claude does not shorten the copy's).
                names = [*columns, "title_checked", "updated_at"]
                inserted = self._db.execute(
                    f"INSERT INTO tasks ({', '.join(names)}) VALUES ({', '.join('?' for _ in names)})", (*columns.values(), 1, now)
                )
                assert inserted.lastrowid is not None
                task_ids[int(task["id"])] = inserted.lastrowid
                self._db.execute("UPDATE tasks SET number = ? WHERE id = ?", (task.get("number"), inserted.lastrowid))
            numbers = [int(task["number"]) for task in tasks if task.get("number") is not None]
            self._db.execute(
                "UPDATE projects SET last_number = ? WHERE id = ?",
                (max([int(source.get("last_number") or 0), *numbers]), new_project),
            )
            note_ids: dict[int, int] = {}
            for note in snapshot.get("notes", []):
                columns = {column: note.get(column) for column in NOTE_COLUMNS}
                columns["project_id"] = new_project
                if columns["task_id"] is not None:
                    if int(columns["task_id"]) not in task_ids:
                        continue
                    columns["task_id"] = task_ids[int(columns["task_id"])]
                if not self._row_exists("voice_notes", columns["voice_note_id"]):
                    columns["voice_note_id"] = None
                names = [*columns, "updated_at"]
                inserted = self._db.execute(
                    f"INSERT INTO sticky_notes ({', '.join(names)}) VALUES ({', '.join('?' for _ in names)})",
                    (*columns.values(), now),
                )
                assert inserted.lastrowid is not None
                note_ids[int(note["id"])] = inserted.lastrowid
            board = snapshot.get("board") or {}
            records = [entry for entry in board.get("records", []) if entry.get("task_id") is None or int(entry["task_id"]) in task_ids]
            shape_ids = {str(entry["id"]): fresh_record_id(str(entry["id"])) for entry in records}
            shape_ids.update({note_shape_id(old): note_shape_id(new) for old, new in note_ids.items()})
            for entry in records:
                record = renamed(entry["record"], shape_ids)
                task_id = task_ids[int(entry["task_id"])] if entry.get("task_id") is not None else None
                self._db.execute(
                    "INSERT INTO board_records (id, record, updated_at, task_id, project_id) VALUES (?, ?, ?, ?, ?)",
                    (record["id"], json.dumps(record), now, task_id, new_project),
                )
            event_ids: dict[int, int] = {}
            for task in sorted(tasks, key=lambda t: int(t["id"])):
                new_id = task_ids[int(task["id"])]
                made_for = task.get("made_for_task_id")
                ref = _canvas_ref_of(task.get("canvas_ref"))
                if ref is not None:
                    ref = ref.model_copy(
                        update={
                            "shape_ids": [shape_ids.get(shape, shape) for shape in ref.shape_ids],
                            "frame_id": shape_ids.get(ref.frame_id, ref.frame_id) if ref.frame_id else None,
                            "board_task_id": task_ids.get(ref.board_task_id) if ref.board_task_id is not None else None,
                        }
                    )
                self._db.execute(
                    "UPDATE tasks SET made_for_task_id = ?, canvas_ref = ? WHERE id = ?",
                    (task_ids.get(int(made_for)) if made_for is not None else None, kept_canvas_ref(ref), new_id),
                )
                for edge in task.get("blocked_by", []):
                    blocker = edge.get("blocker_id")
                    blocker = task_ids.get(int(blocker), blocker) if blocker is not None else None
                    if self._row_exists("tasks", blocker):
                        self._db.execute(
                            "INSERT OR IGNORE INTO dependencies (blocker_id, blocked_id, added_by, created_at) VALUES (?, ?, ?, ?)",
                            (blocker, new_id, edge.get("added_by") or "You", edge.get("created_at") or now),
                        )
                self._insert_events(new_id, task.get("events", []), event_ids)
                self._add_event(
                    new_id, YOU, "moved", f"Copied from {task.get('code') or 'a task'} in “{source.get('name', '')}” as it was at {when}."
                )
            project = self._projects_from_rows([self._project_row(new_project)])[0]
            return {"project": project, "task_ids": task_ids, "note_ids": note_ids, "shape_ids": shape_ids}

        return self._write(apply)

    # -- search --------------------------------------------------------------

    def search(self, query: str) -> list[SearchHit]:
        """Everything whose words hold ``query`` (case aside): projects (by name or label), lists and tasks (by title,
        the title as typed, or notes), the labels on tasks, and sticky notes (by what they say, or said before being
        shortened). Projects first, then labels, lists, tasks and notes; within a kind, a match at the start of the
        words before one inside them, then the newest first. At most ``SEARCH_LIMIT``."""
        wanted = " ".join(query.split()).lower()
        if not wanted:
            return []
        pattern = "%" + wanted.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        hits: list[tuple[tuple[int, int, int], SearchHit]] = []

        def rank(kind: str, words: str, recency: int) -> tuple[int, int, int]:
            at = words.lower().find(wanted)
            return (_SEARCH_ORDER[kind], 0 if at == 0 else 1 if at > 0 else 2, -recency)

        with self._lock:
            project_names = {row["id"]: row["name"] for row in self._db.execute("SELECT id, name FROM projects")}
            for row in self._db.execute(
                "SELECT * FROM projects WHERE LOWER(name) LIKE ? ESCAPE '\\' OR LOWER(labels) LIKE ? ESCAPE '\\' ORDER BY id",
                (pattern, pattern),
            ):
                labels = json.loads(row["labels"])
                hits.append((
                    rank("project", row["name"] + " " + " ".join(labels), row["id"]),
                    SearchHit(kind="project", id=row["id"], title=row["name"], detail=", ".join(labels) or "Project",
                              project_id=row["id"], project_name=row["name"]),
                ))
            for row in self._db.execute(
                "SELECT tasks.*, parent.title AS parent_title FROM tasks LEFT JOIN tasks AS parent ON parent.id = tasks.list_id "
                "WHERE LOWER(tasks.title) LIKE ? ESCAPE '\\' OR LOWER(COALESCE(tasks.title_as_given, '')) LIKE ? ESCAPE '\\' "
                "OR LOWER(tasks.notes) LIKE ? ESCAPE '\\' ORDER BY tasks.id",
                (pattern, pattern, pattern),
            ):
                kind = "list" if row["kind"] == "list" else "task"
                where = project_names.get(row["project_id"], "")
                if row["parent_title"]:
                    where += f" · on “{row['parent_title']}”"
                hits.append((
                    rank(kind, row["title"], row["id"]),
                    SearchHit(kind=kind, id=row["id"], title=row["title"], detail=where, project_id=row["project_id"],
                              project_name=project_names.get(row["project_id"], ""), status=row["status"]),
                ))
            by_label: dict[str, dict[int, int]] = {}
            for row in self._db.execute("SELECT project_id, labels FROM tasks WHERE labels IS NOT NULL"):
                for label in json.loads(row["labels"]):
                    if wanted in label.lower():
                        in_projects = by_label.setdefault(label, {})
                        in_projects[row["project_id"]] = in_projects.get(row["project_id"], 0) + 1
            for label, in_projects in by_label.items():
                ordered = sorted(in_projects, key=lambda project: (-in_projects[project], project))
                total = sum(in_projects.values())
                hits.append((
                    rank("label", label, total),
                    SearchHit(kind="label", id=None, title=label, detail=f"{total} task{'s' if total != 1 else ''}",
                              project_id=ordered[0], project_name=project_names.get(ordered[0], ""), project_ids=ordered),
                ))
            for row in self._db.execute(
                "SELECT sticky_notes.*, tasks.title AS task_title FROM sticky_notes LEFT JOIN tasks ON tasks.id = sticky_notes.task_id "
                "WHERE LOWER(sticky_notes.text) LIKE ? ESCAPE '\\' OR LOWER(COALESCE(sticky_notes.original_text, '')) LIKE ? ESCAPE '\\' "
                "ORDER BY sticky_notes.id",
                (pattern, pattern),
            ):
                where = project_names.get(row["project_id"], "")
                if row["task_title"]:
                    where += f" · on the board of “{row['task_title']}”"
                hits.append((
                    rank("note", row["text"], row["id"]),
                    SearchHit(kind="note", id=row["id"], title=row["text"], detail=where, project_id=row["project_id"],
                              project_name=project_names.get(row["project_id"], ""), task_id=row["task_id"]),
                ))
        hits.sort(key=lambda hit: hit[0])
        return [hit for _, hit in hits[:SEARCH_LIMIT]]

    # -- voice helpers -------------------------------------------------------

    def record_voice_helper(self, agent_id: str, name: str, report: VoiceHelperReport) -> VoiceHelper:
        """Keep what a voice helper says it is doing, replacing what it said before."""

        def record() -> VoiceHelper:
            self._db.execute(
                "INSERT OR REPLACE INTO voice_helpers (agent_id, name, device, state, detail, hotkey, speech_model, "
                "helper_version, reported_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    agent_id,
                    name,
                    report.device,
                    report.state,
                    report.detail,
                    report.hotkey,
                    report.speech_model,
                    report.helper_version,
                    self._now(),
                ),
            )
            row = self._db.execute("SELECT * FROM voice_helpers WHERE agent_id = ?", (agent_id,)).fetchone()
            return VoiceHelper(**dict(row))

        return self._write(record)

    def list_voice_helpers(self) -> list[VoiceHelper]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM voice_helpers ORDER BY reported_at DESC").fetchall()
        return [VoiceHelper(**dict(row)) for row in rows]

    # -- mlem's Mac app ------------------------------------------------------

    def create_mac_code(self) -> MacCode:
        """A new one-time code that connects mlem's Mac app; it works once, for MAC_CODE_LIFETIME."""

        def create() -> MacCode:
            now = self._clock()
            self._db.execute("DELETE FROM mac_codes WHERE expires_at <= ?", (to_iso(now),))
            code = "".join(secrets.choice(MAC_CODE_LETTERS) for _ in range(MAC_CODE_LENGTH))
            expires_at = to_iso(now + MAC_CODE_LIFETIME)
            self._db.execute("INSERT INTO mac_codes (code, expires_at) VALUES (?, ?)", (code, expires_at))
            return MacCode(code=f"{code[:4]}-{code[4:]}", expires_at=expires_at)

        return self._write_quietly(create)

    def connect_mac(self, code: str, agent_id: str, name: str, device: str) -> MacApp:
        """Let the key ``agent_id`` act as the owner from mlem's Mac app, for a code the owner was given; the code is
        then used up. Raises TaskConflictError for a code that is unknown, used, or expired."""
        wanted = "".join(letter for letter in code.upper() if letter.isalnum())

        def connect() -> MacApp:
            now = to_iso(self._clock())
            row = self._db.execute("SELECT expires_at FROM mac_codes WHERE code = ?", (wanted,)).fetchone()
            if row is None or row["expires_at"] <= now:
                raise TaskConflictError(
                    "That code is not one mlem gave, or it was used or has expired: get a new one in mlem's Settings, "
                    "under mlem for Mac."
                )
            self._db.execute("DELETE FROM mac_codes WHERE code = ?", (wanted,))
            self._db.execute(
                "INSERT OR REPLACE INTO mac_apps (agent_id, name, device, connected_at, seen_at) VALUES (?, ?, ?, ?, ?)",
                (agent_id, name, " ".join(device.split())[:120] or "a Mac", now, now),
            )
            self._mac_seen[agent_id] = time.monotonic()
            return self._mac_app(self._db.execute("SELECT * FROM mac_apps WHERE agent_id = ?", (agent_id,)).fetchone())

        return self._write_quietly(connect)

    def mac_app(self, agent_id: str) -> MacApp | None:
        """The Mac app reaching the list with this key, when the owner connected one; its last sighting is now."""
        with self._lock:
            row = self._db.execute("SELECT * FROM mac_apps WHERE agent_id = ?", (agent_id,)).fetchone()
        if row is None:
            return None
        if time.monotonic() - self._mac_seen.get(agent_id, float("-inf")) >= MAC_SEEN_EVERY_SECONDS:
            self._mac_seen[agent_id] = time.monotonic()
            now = to_iso(self._clock())
            self._write_quietly(
                lambda: self._db.execute("UPDATE mac_apps SET seen_at = ? WHERE agent_id = ?", (now, agent_id))
            )
            row = {**dict(row), "seen_at": now}
        return self._mac_app(row)

    def list_mac_apps(self) -> list[MacApp]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM mac_apps ORDER BY seen_at DESC").fetchall()
        return [self._mac_app(row) for row in rows]

    def disconnect_mac(self, agent_id: str) -> MacDisconnected:
        """Stop the Mac app with this key acting as the owner. Raises TaskConflictError when none is connected."""

        def disconnect() -> MacDisconnected:
            row = self._db.execute("SELECT device FROM mac_apps WHERE agent_id = ?", (agent_id,)).fetchone()
            if row is None:
                raise TaskConflictError("No Mac app is connected with that key.")
            self._db.execute("DELETE FROM mac_apps WHERE agent_id = ?", (agent_id,))
            self._mac_seen.pop(agent_id, None)
            return MacDisconnected(agent_id=agent_id, device=row["device"])

        return self._write_quietly(disconnect)

    def _mac_app(self, row: Any) -> MacApp:
        values = dict(row)
        seen = datetime.fromisoformat(values["seen_at"])
        return MacApp(**values, is_open=self._clock() - seen < MAC_OPEN_WITHIN)
