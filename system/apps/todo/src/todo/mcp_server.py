"""The list's MCP server: the agent's side of the list as tools, over MCP's streamable HTTP transport.

Stateless and JSON-only: every POST carries one JSON-RPC message (or a batch) and gets its answer as one JSON body,
with no session and no event stream, which the transport allows. Only the methods a tools-only server needs are
implemented: initialize, ping, tools/list, tools/call; notifications are accepted and ignored.
"""

import json
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, ValidationError

from todo import whiteboard
from todo.board import GAP, NOTE_HEIGHT, NOTE_WIDTH
from todo.models import NOTE_COLORS, CanvasRef, NoteColor, NoteEdit, ShapeAuthor, TaskBoard, TaskOrigin
from todo.store import (
    Actor,
    Due,
    NoteNotFoundError,
    ProjectNotFoundError,
    TaskConflictError,
    TaskNotFoundError,
    TodoStore,
    due_from_when,
)
from todo.when import read_when_words

SUPPORTED_PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")
SERVER_INFO = {"name": "todo", "title": "mlem", "version": "1.0.0"}
MAX_WAIT_SECONDS = 50

INSTRUCTIONS = """This is mlem, the owner's personal to-do list. Agents work through it on the owner's behalf.
1. Call get_work: it answers the owner's follow-ups (replies, edited replies, and corrections of what they said) on
   tasks you hold or finished, the tasks you hold, and open tasks you may claim.
2. claim_task before you start, so no other agent works on the same task.
3. post_update as you go. When only the owner can decide something, ask_question: the task waits on them, and their
   reply comes back to you through get_work (pass wait_seconds to wait for it). Ask as many rounds as it takes.
4. Finish with complete_task (say what you did: links, confirmation numbers), or release_task with the reason if you
   cannot do it. A task you hold with no word from you for an hour goes back to open.
5. When the owner follows up on a task you finished, claim_task it again to do more, or comment_on_task to answer.
   comment_on_task works on any task; set tag_owner when the owner should look (it is flagged for them).
6. Lists: a list's items are tasks of their own, which you claim and finish one at a time; the list itself cannot be
   claimed. get_task on an item gives its list (on_list) with the owner's instructions for working through it:
   follow them. When a request would be served by a list for the owner (things to buy, steps they take), make one
   with create_list (kept for the owner unless you say for_agents), naming the task it is for, and add to an
   existing list with add_to_list.
7. The owner's boards: sticky notes, and around them a whiteboard of shapes, text, frames and arrows. The owner calls
   a frame a piece (one part of what is drawn: a screen, a diagram, anything; it has an edge and keeps the size it is
   drawn at) and a named group a concept (a name for some shapes in one piece, shown by its name alone). get_board
   reads one (every note is the same size, its x and y its top-left corner; no two notes overlap, so a note put
   somewhere lands on the free spot nearest there). add_sticky_note,
   edit_sticky_note (its words, colour or place) and delete_sticky_note change the notes; draw_on_whiteboard adds
   shapes, text, frames (pieces) and arrows tied to notes, change_on_whiteboard changes drawn things in place (colour,
   outline, words, size, place), group_on_whiteboard names a concept (a group of shapes) the owner can refer to, and
   erase_from_whiteboard takes drawn things away. To redraw shapes and keep them in their concept, draw the new ones
   with replaces. The owner sees every change at once.
   A task or list can also have a board of its own (its board is not "none"): give these tools its task_id to work
   on that board instead. The owner may keep agents off a board's sticky notes or its whiteboard; a tool says so
   when they have.
8. Projects: every task, list and board is in a project (list_projects names them; the default project is where
   things go unless a project_id says otherwise). Each task carries its project_id and project_name. The owner may
   keep agents out of a project altogether, or off its tasks, its lists, its sticky notes or its whiteboard: such
   tasks and boards are left out of what you get, and a tool says so when it refuses. Give list_tasks, add_task,
   create_list, add_to_list and the board tools a project_id to work in one project; the board tools without a
   task_id or a project_id work on the default project's board.
9. Dates: a task may be for a day (due_date, in the owner's time zone) and a time (due_time), or due by one
   (due_kind "by"). One for a day ("on") is not offered to agents until that day (or time) comes: do it then, not
   before. One due "by" a day may be started at once. add_task takes when, in words ("tomorrow at 5", "by Friday");
   the owner is reminded of a time of day on their phone.
10. Links: every task, list, sticky note and project carries its link (link), which opens it for the owner in mlem
   (in Imbue Studio, else their browser). When you add something, or tell the owner about something, give them its
   link. Each also has a code (code, such as MOHO-8: its project's short code and its number there).
11. Blockers: a task may wait on other tasks, lists or list items (blocked_by; what it blocks is blocking). One still
   waiting on something not done (is_blocked) is not offered to you and cannot be claimed until that is done.
Never act on tasks you have not claimed. The owner reads everything you write, so keep it short and plain."""

_NOTE_ID = {"type": "integer", "description": "The sticky note's id"}
_BOARD_TASK = {
    "type": "integer",
    "description": "A task's or list's id, for its own board (when its board is not none); left out, a project's board",
}
_PROJECT_ID = {"type": "integer", "description": "A project's id (list_projects names them); left out, the default project"}
_BOARD_PROJECT = _PROJECT_ID | {
    "description": "The project whose board to work on (list_projects names them); left out, with no task_id, the default project's"
}
_COLOR = {"type": "string", "enum": list(whiteboard.COLORS), "default": "black"}
_NOTE_COLOR = {"type": "string", "enum": list(NOTE_COLORS), "description": "The note's colour (yellow at first)"}
_ARROW_END = {
    "type": "object",
    "description": "What the arrow's end is tied to: a sticky note ({note_id}), a drawn shape ({shape_id}), a shape "
    "drawn earlier in this call ({item}: its place in items, 0 for the first), or a point on the board ({x, y})",
    "properties": {
        "note_id": _NOTE_ID,
        "shape_id": {"type": "string", "description": "A drawn shape's id, as get_board gives it"},
        "item": {"type": "integer", "minimum": 0, "description": "An earlier item of this call, by its place in items"},
        "x": {"type": "number"},
        "y": {"type": "number"},
    },
}

_TASK_ID = {"type": "integer", "description": "The task's id"}
_ORIGIN = {
    "type": ["object", "null"],
    "description": "Where it came from outside mlem, e.g. a message in etch: label (\"etch · Home screen · your message "
    "at 3:12 PM\"), link (an http(s) address that opens it there), quote (the message's words)",
    "properties": {
        "app": {"type": "string", "default": "etch"},
        "label": {"type": "string"},
        "link": {"type": "string"},
        "quote": {"type": ["string", "null"]},
    },
    "required": ["label", "link"],
}
_CANVAS_REF = {
    "type": ["object", "null"],
    "description": "The parts of the project's whiteboard it was made from: tldraw shape ids, and the frame they are in",
    "properties": {
        "shape_ids": {"type": "array", "items": {"type": "string"}},
        "frame_id": {"type": ["string", "null"]},
        "frame_name": {"type": ["string", "null"]},
        "board_task_id": {"type": ["integer", "null"], "description": "The task whose own board they are on; null: the project's"},
    },
}
_TAG_OWNER = {"type": "boolean", "description": "Flag this for the owner's attention (tag them)", "default": False}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "get_work",
        "title": "Get work",
        "description": "What to do next: tasks you hold or finished where the owner has followed up since you last "
        "acted (answered: a reply, an edited reply, or a correction of what they said), every task you hold "
        "(in_progress), and open tasks you may claim (available, oldest first). With wait_seconds, waits up to that "
        "long for a follow-up or a new task when there is none yet.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "wait_seconds": {
                    "type": "integer",
                    "minimum": 0,
                    "maximum": MAX_WAIT_SECONDS,
                    "description": f"Wait up to this long (at most {MAX_WAIT_SECONDS}) for something to do",
                }
            },
        },
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "list_projects",
        "title": "List projects",
        "description": "The owner's projects (the default one first): each with its id, name, colour, icon, labels, "
        "what it lets agents do, and how much it holds. Only the projects the owner lets agents into.",
        "inputSchema": {"type": "object", "properties": {}},
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "list_tasks",
        "title": "List tasks",
        "description": "Tasks on the list, in every project the owner lets agents into, or with project_id in one. "
        "status: active (everything not done, the default), open, working, waiting (on the owner), done, or all.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "status": {"type": "string", "enum": ["active", "open", "working", "waiting", "done", "all"]},
                "project_id": _PROJECT_ID | {"description": "Only this project's tasks (list_projects names them)"},
            },
        },
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "get_task",
        "title": "Get a task",
        "description": "One task in full: its notes, its whole thread (questions, replies, updates), and the voice "
        "note it was heard in.",
        "inputSchema": {"type": "object", "properties": {"task_id": _TASK_ID}, "required": ["task_id"]},
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "claim_task",
        "title": "Claim a task",
        "description": "Take an open task so you can work on it. Fails if another agent has it, it is done, or the "
        "owner is keeping it for themself. A task you finished can be claimed again once the owner follows up on it.",
        "inputSchema": {"type": "object", "properties": {"task_id": _TASK_ID}, "required": ["task_id"]},
        "annotations": {"idempotentHint": True, "destructiveHint": False},
    },
    {
        "name": "post_update",
        "title": "Post an update",
        "description": "Tell the owner how a task you hold is going.",
        "inputSchema": {
            "type": "object",
            "properties": {"task_id": _TASK_ID, "text": {"type": "string", "description": "The update"}, "tag_owner": _TAG_OWNER},
            "required": ["task_id", "text"],
        },
        "annotations": {"destructiveHint": False},
    },
    {
        "name": "comment_on_task",
        "title": "Comment on a task",
        "description": "Comment on any task, held by you or not: answer the owner's comment, or say something worth "
        "saying about it. Set tag_owner to flag it for the owner's attention.",
        "inputSchema": {
            "type": "object",
            "properties": {"task_id": _TASK_ID, "text": {"type": "string", "description": "The comment"}, "tag_owner": _TAG_OWNER},
            "required": ["task_id", "text"],
        },
        "annotations": {"destructiveHint": False},
    },
    {
        "name": "ask_question",
        "title": "Ask the owner",
        "description": "Ask the owner something only they can decide about a task you hold. The task waits on them; "
        "their reply comes back through get_work.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": _TASK_ID,
                "question": {"type": "string", "description": "The question, with the options if there are any"},
            },
            "required": ["task_id", "question"],
        },
        "annotations": {"destructiveHint": False},
    },
    {
        "name": "complete_task",
        "title": "Complete a task",
        "description": "Mark a task you hold done, saying what you did.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": _TASK_ID,
                "result": {"type": "string", "description": "What you did, with links or confirmation numbers"},
            },
            "required": ["task_id", "result"],
        },
        "annotations": {"destructiveHint": False},
    },
    {
        "name": "release_task",
        "title": "Give a task back",
        "description": "Give a task you hold back to the list, saying why (for example, you cannot do it).",
        "inputSchema": {
            "type": "object",
            "properties": {"task_id": _TASK_ID, "reason": {"type": "string", "description": "Why"}},
            "required": ["task_id", "reason"],
        },
        "annotations": {"destructiveHint": False},
    },
    {
        "name": "create_list",
        "title": "Make a list",
        "description": "Make a list on the owner's to-do list, with its first items; each item is a task of its own. "
        "Lists are for the owner first: it is kept for them unless for_agents is true. Name the task you are making it "
        "for in made_for_task_id.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "The list's name"},
                "items": {"type": "array", "items": {"type": "string"}, "description": "Its items, in order"},
                "instructions": {
                    "type": "string",
                    "description": "How agents should work through it (for a list agents may work on)",
                },
                "for_agents": {"type": "boolean", "description": "Whether agents may work through it", "default": False},
                "made_for_task_id": _TASK_ID | {"description": "The task you are making this list for"},
                "project_id": _PROJECT_ID | {
                    "description": "The project to make it in; left out, the project of the task it is made for, else the default"
                },
                "origin": _ORIGIN,
                "canvas_ref": _CANVAS_REF,
            },
            "required": ["title", "items"],
        },
        "annotations": {"destructiveHint": False},
    },
    {
        "name": "add_to_list",
        "title": "Add to a list",
        "description": "Add items to the end of a list, by its id or its name (\"the shopping list\" finds \"Shopping "
        "list\", in project_id when given, else in any project); a name that matches no list makes one, kept for the "
        "owner, in project_id (or the default project).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "list_id": _TASK_ID | {"description": "The list's id"},
                "list_name": {"type": "string", "description": "The list's name, when you do not have its id"},
                "items": {"type": "array", "items": {"type": "string"}, "description": "What to add, one per item"},
                "project_id": _PROJECT_ID | {"description": "The project to look for the list in, and to make it in"},
                "origin": _ORIGIN,
                "canvas_ref": _CANVAS_REF,
            },
            "required": ["items"],
        },
        "annotations": {"destructiveHint": False},
    },
    {
        "name": "add_task",
        "title": "Add a task",
        "description": "Add a task to the list, for example a follow-up the owner should know about. It is kept for "
        "the owner unless you say for_agents, which only the owner's say-so warrants.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "What needs doing"},
                "notes": {"type": "string", "description": "Extra detail"},
                "for_agents": {
                    "type": "boolean",
                    "description": "Whether agents may work on it: only when the owner asked for an agent to",
                    "default": False,
                },
                "board": {
                    "type": "string",
                    "enum": ["none", "whiteboard", "stickies", "both"],
                    "description": "A board of its own: a whiteboard, sticky notes, or both",
                    "default": "none",
                },
                "project_id": _PROJECT_ID | {"description": "The project to add it to; left out, the default project"},
                "when": {
                    "type": "string",
                    "description": "When it is for, in words, read in the owner's time zone: \"tomorrow at 5\", "
                    "\"on Friday\", \"by the 20th\" (a deadline), \"in 2 hours\", \"Nov 20\". A time of day is "
                    "reminded of on the owner's phone. Left out, no date",
                },
                "origin": _ORIGIN,
                "canvas_ref": _CANVAS_REF,
            },
            "required": ["title"],
        },
        "annotations": {"destructiveHint": False},
    },
    {
        "name": "get_board",
        "title": "Read the board",
        "description": "A board of the owner's: every sticky note (its id, words, colour, where it is, who added it), the size "
        "every note takes up, and everything drawn on the whiteboard around them (shapes, text, frames, arrows and "
        "what they run between, drawings, pictures), each with its id, kind, place, size and words, and who drew it and "
        "who last changed it (drawn_by, changed_by: \"the owner\", a person's email, or an agent's name); a frame is what the "
        "owner calls a piece, and a group the owner named (a concept, in their words) carries group_name, group_note "
        "and the members in it, and the owner refers to it by that name. A point on the "
        "board is x to the right and y down; a note's x and y are its top-left corner. With project_id, that project's "
        "board (the default project's with neither); with task_id, that task's (or list's) own board. `shown` says "
        "which the owner lets agents see: its sticky notes, its whiteboard, or both.",
        "inputSchema": {"type": "object", "properties": {"task_id": _BOARD_TASK, "project_id": _BOARD_PROJECT}},
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "add_sticky_note",
        "title": "Add a sticky note",
        "description": "Put a sticky note on the owner's board. With x and y it lands on the free spot nearest there "
        "(its top-left corner); without, in the first free spot reading the board left to right, top to bottom. It "
        "never overlaps another note.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "What the note says (short: a note shows a few lines)"},
                "x": {"type": "integer", "description": "Where to put its left edge"},
                "y": {"type": "integer", "description": "Where to put its top edge"},
                "color": _NOTE_COLOR,
                "task_id": _BOARD_TASK,
                "project_id": _BOARD_PROJECT,
            },
            "required": ["text"],
        },
        "annotations": {"destructiveHint": False},
    },
    {
        "name": "edit_sticky_note",
        "title": "Change a sticky note",
        "description": "Change what a sticky note says or its colour, or move it (give x and y: it lands on the free "
        "spot nearest there). Leave out what stays the same.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "note_id": _NOTE_ID,
                "text": {"type": "string", "description": "What the note says now"},
                "x": {"type": "integer", "description": "Where to move its left edge (with y)"},
                "y": {"type": "integer", "description": "Where to move its top edge (with x)"},
                "color": _NOTE_COLOR,
            },
            "required": ["note_id"],
        },
        "annotations": {"destructiveHint": False, "idempotentHint": True},
    },
    {
        "name": "delete_sticky_note",
        "title": "Delete a sticky note",
        "description": "Take a sticky note off the owner's board, with the arrows tied to it.",
        "inputSchema": {"type": "object", "properties": {"note_id": _NOTE_ID}, "required": ["note_id"]},
        "annotations": {"destructiveHint": True},
    },
    {
        "name": "draw_on_whiteboard",
        "title": "Draw on the whiteboard",
        "description": "Draw on the whiteboard around the sticky notes, under them: shapes (rectangle, ellipse, "
        "cloud, star and more) with words in them, text, frames (a named area: a piece, in the owner's words, one part "
        "of what is drawn, like a screen or a diagram, with an edge; it keeps the size it is drawn at), "
        "and arrows tied to notes or shapes, which follow them when they move. A shape or text drawn inside a frame "
        "(one already there or one drawn in the same call) goes in that frame (it moves with it, and a picture of the "
        "frame shows it). To redraw shapes, give their ids as replaces: they are erased in the same change and the new "
        "shapes take their place in their group (and their name, when a replaced shape carried one); when as many shapes "
        "are drawn as replaced, arrows tied to each old shape are tied to its new one. To change only colour, outline, "
        "words, size or place, use change_on_whiteboard instead: nothing is redrawn. group puts what is drawn (arrows "
        "aside) in the group of that name in the same frame (a concept), making it there when there is none. Answers the new shapes' ids, in the order drawn, and "
        "the group they went in. Everything in one call is drawn, or nothing is.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "items": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": whiteboard.MAX_ITEMS,
                    "description": "What to draw. A shape or a frame takes x, y (its top-left corner), w and h; text "
                    "takes x, y and text; an arrow takes from and to.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "kind": {"type": "string", "enum": list(whiteboard.DRAW_KINDS)},
                            "x": {"type": "number"},
                            "y": {"type": "number"},
                            "w": {"type": "number", "exclusiveMinimum": 0},
                            "h": {"type": "number", "exclusiveMinimum": 0},
                            "text": {
                                "type": "string",
                                "description": "The words: in a shape, of a text, a frame's name, or along an arrow",
                            },
                            "color": _COLOR,
                            "fill": {"type": "string", "enum": list(whiteboard.FILLS), "default": "none"},
                            "size": {"type": "string", "enum": list(whiteboard.SIZES), "default": "m"},
                            "from": _ARROW_END,
                            "to": _ARROW_END,
                        },
                        "required": ["kind"],
                    },
                },
                "replaces": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Ids of drawn shapes the new ones replace: erased in the same change, their group kept",
                },
                "group": {
                    "type": "string",
                    "description": "A group's name: what is drawn goes in it (made when there is no group of that name)",
                },
                "group_note": {"type": "string", "description": "The group's note (with group): what it is for"},
                "task_id": _BOARD_TASK,
                "project_id": _BOARD_PROJECT,
            },
            "required": ["items"],
        },
        "annotations": {"destructiveHint": False},
    },
    {
        "name": "change_on_whiteboard",
        "title": "Change drawn things in place",
        "description": "Change drawn shapes, text, frames and arrows without redrawing them, so each keeps its id, its "
        "group, its frame and the arrows tied to it: a shape's outline (kind: ellipse to triangle...), its colour, fill, "
        "size (s to xl), words, width and height, or its place (x and y, its new top-left corner on the board). A "
        "group's id (get_board gives each group's id with group_name and members) passes kind, colour, fill and size on "
        "to every shape in it, and x and y move the whole group. Answers the changed shapes. Every change in one call is "
        "made, or none is.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "items": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": whiteboard.MAX_ITEMS,
                    "description": "One change per shape: its shape_id and what changes; leave out what stays",
                    "items": {
                        "type": "object",
                        "properties": {
                            "shape_id": {"type": "string", "description": "A drawn shape's or a group's id"},
                            "kind": {
                                "type": "string",
                                "enum": list(whiteboard.GEO_KINDS),
                                "description": "A shape's new outline",
                            },
                            "color": {"type": "string", "enum": list(whiteboard.COLORS)},
                            "fill": {"type": "string", "enum": list(whiteboard.FILLS)},
                            "size": {"type": "string", "enum": list(whiteboard.SIZES)},
                            "text": {
                                "type": "string",
                                "description": "New words: in a shape, of a text, a frame's name",
                            },
                            "x": {"type": "number", "description": "New left edge on the board (with y)"},
                            "y": {"type": "number", "description": "New top edge on the board (with x)"},
                            "w": {"type": "number", "exclusiveMinimum": 0},
                            "h": {"type": "number", "exclusiveMinimum": 0},
                        },
                        "required": ["shape_id"],
                    },
                },
                "task_id": _BOARD_TASK,
                "project_id": _BOARD_PROJECT,
            },
            "required": ["items"],
        },
        "annotations": {"destructiveHint": False, "idempotentHint": True},
    },
    {
        "name": "group_on_whiteboard",
        "title": "Name a concept on the whiteboard",
        "description": "Put drawn shapes together under a name and a short note (a concept, in the owner's words), which "
        'the whiteboard shows by its name alone (no outline), and the owner refers to in chat ("Concept A"). A name '
        "stands for a group within one frame, so each screen can have its own Header. With a name not in the shapes' "
        "frame, shape_ids become that group (several are grouped so they move together; one carries the name itself). "
        "With a group's name, shape_ids join it, note replaces its note and rename_to renames it. Sticky notes cannot go in a group.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": 'The concept\'s name, plain and short ("Header", "Concept A")'},
                "shape_ids": {"type": "array", "items": {"type": "string"}, "description": "Drawn shapes to put in it"},
                "note": {"type": "string", "description": "What the group is for, in a sentence"},
                "rename_to": {"type": "string", "description": "A new name for the group"},
                "task_id": _BOARD_TASK,
                "project_id": _BOARD_PROJECT,
            },
            "required": ["name"],
        },
        "annotations": {"destructiveHint": False},
    },
    {
        "name": "erase_from_whiteboard",
        "title": "Erase from the whiteboard",
        "description": "Take drawn things off the whiteboard by their ids (from get_board or draw_on_whiteboard): a "
        "frame or a group takes what is inside it with it. A named group left with one shape gives that shape its "
        "name; one left with none ends (the answer names it). To redraw a group's shapes and keep the group, draw the "
        "new ones with draw_on_whiteboard's replaces instead. Sticky notes are deleted with delete_sticky_note.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "shape_ids": {"type": "array", "items": {"type": "string"}, "minItems": 1},
                "task_id": _BOARD_TASK,
                "project_id": _BOARD_PROJECT,
            },
            "required": ["shape_ids"],
        },
        "annotations": {"destructiveHint": True},
    },
]


class _ToolArgumentError(Exception):
    """A tool was called with arguments it cannot use."""


def _require_int(arguments: dict[str, Any], name: str, what: str = "a task id") -> int:
    value = arguments.get(name)
    if isinstance(value, bool) or not isinstance(value, (int, str)) or not str(value).strip().isdigit():
        raise _ToolArgumentError(f"{name} must be {what} (a whole number)")
    return int(value)


def _board_task(arguments: dict[str, Any]) -> int | None:
    """The task whose own board a board tool is about, or None for a project's board."""
    if arguments.get("task_id") is None:
        return None
    return _require_int(arguments, "task_id", "a task's or list's id")


def _project(arguments: dict[str, Any]) -> int | None:
    """The project a tool is about, or None for the default one (or, for list_tasks, every one)."""
    if arguments.get("project_id") is None:
        return None
    return _require_int(arguments, "project_id", "a project's id")


def _board_of(arguments: dict[str, Any]) -> tuple[int | None, int | None]:
    """Which board a board tool is about: a task's own, or a project's (the default's with neither)."""
    return _board_task(arguments), _project(arguments)


def _require_access(store: TodoStore, task_id: int | None, part: str, project_id: int | None = None) -> None:
    """Refuse a tool on the sticky notes or the whiteboard of a board the owner keeps agents off (or that a task does
    not have), or in a project the owner keeps agents out of."""
    may_use_notes, may_use_whiteboard = store.agent_board_access(task_id, project_id)
    if (part == "stickies" and may_use_notes) or (part == "whiteboard" and may_use_whiteboard):
        return
    if task_id is not None:
        gate = store.agent_task_gate(task_id)
        if gate is not None and not store.agent_may_see(task_id):
            raise _ToolArgumentError(gate)
        task = store.get_task(task_id)
        has_part = task.board != "none" if part == "stickies" else task.board in ("whiteboard", "both")
        if not has_part:
            what = "board" if task.board == "none" else "whiteboard"
            raise _ToolArgumentError(f"Task {task_id} has no {what} of its own.")
        where = f"task {task_id}'s board"
    else:
        project = store.get_project(project_id if project_id is not None else store.default_project_id)
        if not project.agents_may_connect:
            raise _ToolArgumentError(f"The owner has not let agents into the project “{project.name}”.")
        where = f"the board of the project “{project.name}”"
    what = "sticky notes" if part == "stickies" else "whiteboard"
    raise _ToolArgumentError(f"The owner has not let agents use the {what} on {where}.")


def _require_visible(store: TodoStore, task_id: int) -> int:
    """A task's id, once its project is one the owner lets agents into; else the reason it is not."""
    if not store.agent_may_see(task_id):
        raise _ToolArgumentError(store.agent_task_gate(task_id) or "The owner has not let agents into this project.")
    return task_id


def _require_flag(arguments: dict[str, Any], name: str) -> bool:
    """A true-or-false argument, false when left out."""
    value = arguments.get(name, False)
    if not isinstance(value, bool):
        raise _ToolArgumentError(f"{name} must be true or false")
    return value


def _require_task_board(arguments: dict[str, Any]) -> TaskBoard:
    value = arguments.get("board", "none")
    if value not in ("none", "whiteboard", "stickies", "both"):
        raise _ToolArgumentError("board must be one of none, whiteboard, stickies, both")
    return value


def _due(arguments: dict[str, Any], store: TodoStore) -> Due | None:
    """When a task an agent adds is for, read from its ``when`` words; None when it gave none."""
    words = arguments.get("when")
    if words is None or (isinstance(words, str) and not words.strip()):
        return None
    if not isinstance(words, str):
        raise _ToolArgumentError("when must be text, like \"tomorrow at 5\" or \"by Friday\"")
    when = read_when_words(words, store.local_now())
    if when is None:
        raise _ToolArgumentError(f"mlem could not read a day or time in \"{words.strip()}\": try \"tomorrow at 5\", \"by Friday\" or a date")
    return due_from_when(when)


def _provenance(arguments: dict[str, Any]) -> tuple[TaskOrigin | None, CanvasRef | None]:
    """Where what an agent adds came from (``origin``) and what on the whiteboard it was made from (``canvas_ref``)."""
    try:
        origin = TaskOrigin.model_validate(arguments["origin"]) if arguments.get("origin") is not None else None
        canvas_ref = CanvasRef.model_validate(arguments["canvas_ref"]) if arguments.get("canvas_ref") is not None else None
    except ValidationError as error:
        problems = "; ".join(f"{'.'.join(str(part) for part in problem['loc'])}: {problem['msg']}" for problem in error.errors())
        raise _ToolArgumentError(f"origin or canvas_ref is not right: {problems}") from error
    return origin, canvas_ref


def _require_text(arguments: dict[str, Any], name: str) -> str:
    value = arguments.get(name)
    if not isinstance(value, str) or not value.strip():
        raise _ToolArgumentError(f"{name} must be non-empty text")
    return value


def _require_items(arguments: dict[str, Any]) -> list[str]:
    value = arguments.get("items")
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise _ToolArgumentError("items must be a list of text")
    items = [" ".join(item.split()) for item in value if item.strip()]
    if not items or len(items) > 100:
        raise _ToolArgumentError("items must hold between 1 and 100 entries")
    return items


def _note_text(arguments: dict[str, Any], is_required: bool) -> str | None:
    value = arguments.get("text")
    if value is None and not is_required:
        return None
    if not isinstance(value, str) or not value.strip() or len(value) > 5000:
        raise _ToolArgumentError("text must be non-empty text of at most 5000 characters")
    return value.strip()


def _note_color(arguments: dict[str, Any]) -> NoteColor | None:
    value = arguments.get("color")
    if value is None:
        return None
    for color in NOTE_COLORS:
        if value == color:
            return color
    raise _ToolArgumentError(f"color must be one of {', '.join(NOTE_COLORS)}")


def _note_spot(arguments: dict[str, Any]) -> tuple[int, int] | None:
    x, y = arguments.get("x"), arguments.get("y")
    if x is None and y is None:
        return None
    if any(isinstance(value, bool) or not isinstance(value, int) or abs(value) > 1_000_000 for value in (x, y)):
        raise _ToolArgumentError("Give both x and y, as whole numbers, or neither")
    assert isinstance(x, int) and isinstance(y, int)
    return x, y


def _board(store: TodoStore, task_id: int | None, project_id: int | None) -> dict[str, Any]:
    """The notes and what is drawn on one board, as far as the owner lets agents see it."""
    may_use_notes, may_use_whiteboard = store.agent_board_access(task_id, project_id)
    if not may_use_notes and not may_use_whiteboard:
        _require_access(store, task_id, "stickies", project_id)
    notes = [
        {
            "id": note.id,
            "text": note.text,
            "color": note.color,
            "x": note.x,
            "y": note.y,
            "added_by": note.added_by,
            "created_at": note.created_at,
            "updated_at": note.updated_at,
        }
        for note in (store.list_notes(task_id, project_id) if may_use_notes else [])
    ]
    drawing = store.board_drawing(task_id=task_id, project_id=project_id)
    in_project = project_id if task_id is None else store.get_task(task_id).project_id
    return {
        "note_size": {"width": NOTE_WIDTH, "height": NOTE_HEIGHT, "gap": GAP},
        "project_id": in_project if in_project is not None else store.default_project_id,
        "notes": notes,
        "drawn": whiteboard.summarize(drawing.records) if may_use_whiteboard else [],
        "shown": [
            part for part, is_shown in (("sticky notes", may_use_notes), ("whiteboard", may_use_whiteboard)) if is_shown
        ],
    }


def _summaries(store: TodoStore, task_id: int | None, project_id: int | None) -> dict[str, dict[str, Any]]:
    records = store.board_drawing(task_id=task_id, project_id=project_id).records
    return {summary["id"]: summary for summary in whiteboard.summarize(records)}


def _author(agent: Actor) -> ShapeAuthor:
    """The agent as the whiteboard keeps who drew or changed a shape."""
    return ShapeAuthor(key=f"agent:{agent.agent_id or agent.name}", name=agent.name, kind="agent")


def _draw(arguments: dict[str, Any], agent: Actor, store: TodoStore) -> dict[str, Any]:
    task_id, project_id = _board_of(arguments)
    _require_access(store, task_id, "whiteboard", project_id)
    spots = {note.id: (note.x, note.y) for note in store.list_notes(task_id, project_id)}
    drawn_before = store.board_drawing(task_id=task_id, project_id=project_id).records
    records, ids = whiteboard.draw(arguments.get("items"), agent.name, spots.get, drawn_before)
    replaces, group = arguments.get("replaces"), arguments.get("group")
    gone: list[str] = []
    placed: dict[str, Any] = {}
    if replaces is not None or group is not None:
        records, gone, placed = whiteboard.place(
            records, ids, replaces, group, arguments.get("group_note"), agent.name, drawn_before
        )
    elif arguments.get("group_note") is not None:
        raise _ToolArgumentError("group_note goes with group: name the group the note is for")
    store.save_board_drawing(records, gone, None, task_id, project_id, by=_author(agent))
    drawn = _summaries(store, task_id, project_id)
    answer: dict[str, Any] = {"drawn": [drawn[shape_id] for shape_id in ids if shape_id in drawn]}
    if gone:
        answer["erased"] = [
            record_id for record_id in gone if record_id.startswith("shape:") and record_id not in drawn
        ]
    if placed.get("group"):
        holder = drawn.get(placed["group"]["id"])
        answer["group"] = holder if holder is not None else placed["group"]
    if placed.get("ended"):
        answer["groups_ended"] = placed["ended"]
    return answer


def _change(arguments: dict[str, Any], agent: Actor, store: TodoStore) -> dict[str, Any]:
    task_id, project_id = _board_of(arguments)
    _require_access(store, task_id, "whiteboard", project_id)
    records = whiteboard.change(
        arguments.get("items"), store.board_drawing(task_id=task_id, project_id=project_id).records
    )
    store.save_board_drawing(records, [], None, task_id, project_id, by=_author(agent))
    drawn = _summaries(store, task_id, project_id)
    return {"changed": [drawn[record["id"]] for record in records if record["id"] in drawn]}


def _group(arguments: dict[str, Any], agent: Actor, store: TodoStore) -> dict[str, Any]:
    task_id, project_id = _board_of(arguments)
    _require_access(store, task_id, "whiteboard", project_id)
    drawn_before = store.board_drawing(task_id=task_id, project_id=project_id).records
    records, holder_id = whiteboard.name_group(
        arguments.get("shape_ids"),
        arguments.get("name"),
        arguments.get("note"),
        arguments.get("rename_to"),
        agent.name,
        drawn_before,
    )
    # Shapes taken out of another group may leave it with one shape or none, which the board would undo.
    settled, released, _ = whiteboard.settle_groups([], records, drawn_before)
    store.save_board_drawing(whiteboard.merge(records, settled), released, None, task_id, project_id, by=_author(agent))
    return {"group": _summaries(store, task_id, project_id)[holder_id]}


def _erase(arguments: dict[str, Any], agent: Actor, store: TodoStore) -> dict[str, Any]:
    task_id, project_id = _board_of(arguments)
    _require_access(store, task_id, "whiteboard", project_id)
    drawn_before = store.board_drawing(task_id=task_id, project_id=project_id).records
    gone = whiteboard.erase(arguments.get("shape_ids"), drawn_before)
    settled, released, ended = whiteboard.settle_groups(gone, [], drawn_before)
    store.save_board_drawing(settled, [*gone, *released], None, task_id, project_id, by=_author(agent))
    answer: dict[str, Any] = {"erased": [record_id for record_id in gone if record_id.startswith("shape:")]}
    if ended:
        answer["groups_ended"] = ended
    return answer


def _tag_owner(arguments: dict[str, Any]) -> bool:
    value = arguments.get("tag_owner", False)
    if not isinstance(value, bool):
        raise _ToolArgumentError("tag_owner must be true or false")
    return value


def _dump(model: BaseModel) -> dict[str, Any]:
    return model.model_dump(mode="json")


def _call_tool(name: str, arguments: dict[str, Any], agent: Actor, store: TodoStore) -> dict[str, Any]:
    if name == "get_work":
        wait = arguments.get("wait_seconds", 0)
        wait_seconds = max(0, min(MAX_WAIT_SECONDS, int(wait))) if isinstance(wait, (int, float)) else 0
        return _dump(store.wait_for_work(agent, wait_seconds))
    if name == "list_projects":
        return {"projects": [_dump(project) for project in store.list_projects() if project.agents_may_connect]}
    if name == "list_tasks":
        status = arguments.get("status") or "active"
        if status not in ("active", "open", "working", "waiting", "done", "all"):
            raise _ToolArgumentError("status must be one of active, open, working, waiting, done, all")
        project_id = _project(arguments)
        if project_id is not None and not store.get_project(project_id).agents_may_connect:
            raise _ToolArgumentError(f"The owner has not let agents into project {project_id}.")
        return {"tasks": [_dump(task) for task in store.list_tasks(status, project_id, is_for_agent=True)]}
    if name == "get_task":
        return _dump(store.get_task(_require_visible(store, _require_int(arguments, "task_id"))))
    if name == "claim_task":
        return _dump(store.claim(_require_int(arguments, "task_id"), agent))
    if name == "post_update":
        task_id, text = _require_int(arguments, "task_id"), _require_text(arguments, "text")
        return _dump(store.post_update(task_id, agent, text, _tag_owner(arguments)))
    if name == "comment_on_task":
        task_id, text = _require_int(arguments, "task_id"), _require_text(arguments, "text")
        return _dump(store.comment(task_id, agent, text, _tag_owner(arguments)))
    if name == "ask_question":
        return _dump(store.ask_question(_require_int(arguments, "task_id"), agent, _require_text(arguments, "question")))
    if name == "complete_task":
        return _dump(store.complete(_require_int(arguments, "task_id"), agent, _require_text(arguments, "result")))
    if name == "release_task":
        return _dump(store.release(_require_int(arguments, "task_id"), agent, _require_text(arguments, "reason")))
    if name == "create_list":
        instructions = arguments.get("instructions", "")
        for_agents = _require_flag(arguments, "for_agents")
        made_for = _require_int(arguments, "made_for_task_id") if arguments.get("made_for_task_id") is not None else None
        project_id = _project(arguments)
        if project_id is None and made_for is not None:
            project_id = store.get_task(made_for).project_id
        origin, canvas_ref = _provenance(arguments)
        return _dump(
            store.create_list(
                title=_require_text(arguments, "title"),
                notes=instructions if isinstance(instructions, str) else "",
                items=_require_items(arguments),
                for_agents=for_agents,
                source="agent",
                added_by=agent.name,
                made_for_task_id=made_for,
                project_id=project_id,
                origin=origin,
                canvas_ref=canvas_ref,
            )
        )
    if name == "add_to_list":
        items = _require_items(arguments)
        origin, canvas_ref = _provenance(arguments)
        if arguments.get("list_id") is not None:
            list_id = _require_visible(store, _require_int(arguments, "list_id"))
            store.add_items(list_id, items, "agent", agent.name, origin, canvas_ref)
            return _dump(store.get_task(list_id))
        listing, _, _ = store.add_to_named_list(
            _require_text(arguments, "list_name"), items, "agent", agent.name, _project(arguments), origin, canvas_ref
        )
        return _dump(listing)
    if name == "add_task":
        notes = arguments.get("notes", "")
        origin, canvas_ref = _provenance(arguments)
        task = store.create_task(
            title=_require_text(arguments, "title"),
            notes=notes if isinstance(notes, str) else "",
            for_agents=_require_flag(arguments, "for_agents"),
            source="agent",
            added_by=agent.name,
            board=_require_task_board(arguments),
            project_id=_project(arguments),
            due=_due(arguments, store),
            origin=origin,
            canvas_ref=canvas_ref,
        )
        return _dump(task)
    if name == "get_board":
        return _board(store, *_board_of(arguments))
    if name == "add_sticky_note":
        text = _note_text(arguments, is_required=True)
        assert text is not None
        task_id, project_id = _board_of(arguments)
        _require_access(store, task_id, "stickies", project_id)
        color = _note_color(arguments) or "yellow"
        return _dump(store.add_note(text, "agent", agent.name, _note_spot(arguments), task_id, color, project_id))
    if name == "edit_sticky_note":
        note_id = _require_int(arguments, "note_id", "a sticky note's id")
        note = store.get_note(note_id)
        _require_access(store, note.task_id, "stickies", note.project_id)
        spot = _note_spot(arguments)
        edit = NoteEdit(
            text=_note_text(arguments, is_required=False),
            x=spot[0] if spot else None,
            y=spot[1] if spot else None,
            color=_note_color(arguments),
        )
        return _dump(store.edit_note(note_id, edit))
    if name == "delete_sticky_note":
        note_id = _require_int(arguments, "note_id", "a sticky note's id")
        note = store.get_note(note_id)
        _require_access(store, note.task_id, "stickies", note.project_id)
        store.delete_note(note_id)
        return {"deleted": note_id}
    if name == "draw_on_whiteboard":
        return _draw(arguments, agent, store)
    if name == "change_on_whiteboard":
        return _change(arguments, agent, store)
    if name == "group_on_whiteboard":
        return _group(arguments, agent, store)
    if name == "erase_from_whiteboard":
        return _erase(arguments, agent, store)
    raise _ToolArgumentError(f"There is no tool named {name}.")


def _tool_result(payload: dict[str, Any]) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": json.dumps(payload, indent=1)}], "structuredContent": payload}


def _tool_error(message: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": message}], "isError": True}


def _error(message_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": message_id, "error": {"code": code, "message": message}}


def handle_message(message: Any, agent: Actor, store: TodoStore) -> dict[str, Any] | None:
    """The answer to one JSON-RPC message, or None for a notification or a response (which get no answer)."""
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return _error(None, -32600, "Not a JSON-RPC 2.0 message")
    method = message.get("method")
    is_response = method is None and ("result" in message or "error" in message)
    if "id" not in message or is_response:
        return None
    message_id = message["id"]
    if not isinstance(method, str):
        return _error(message_id, -32600, "A request needs a method")
    params = message.get("params") or {}
    if not isinstance(params, dict):
        return _error(message_id, -32602, "params must be an object")
    handler = _METHODS.get(method)
    if handler is None:
        return _error(message_id, -32601, f"Method not found: {method}")
    try:
        result = handler(params, agent, store)
    except _ToolArgumentError as error:
        return _error(message_id, -32602, str(error))
    return {"jsonrpc": "2.0", "id": message_id, "result": result}


def _initialize(params: dict[str, Any], agent: Actor, store: TodoStore) -> dict[str, Any]:
    requested = params.get("protocolVersion")
    version = requested if requested in SUPPORTED_PROTOCOL_VERSIONS else SUPPORTED_PROTOCOL_VERSIONS[0]
    return {
        "protocolVersion": version,
        "capabilities": {"tools": {"listChanged": False}},
        "serverInfo": SERVER_INFO,
        "instructions": INSTRUCTIONS,
    }


def _ping(params: dict[str, Any], agent: Actor, store: TodoStore) -> dict[str, Any]:
    return {}


def _tools_list(params: dict[str, Any], agent: Actor, store: TodoStore) -> dict[str, Any]:
    return {"tools": TOOLS}


def _tools_call(params: dict[str, Any], agent: Actor, store: TodoStore) -> dict[str, Any]:
    name = params.get("name")
    arguments = params.get("arguments") or {}
    if not isinstance(name, str) or not isinstance(arguments, dict):
        raise _ToolArgumentError("tools/call needs a tool name and an arguments object")
    if name not in {tool["name"] for tool in TOOLS}:
        raise _ToolArgumentError(f"There is no tool named {name}.")
    try:
        return _tool_result(_call_tool(name, arguments, agent, store))
    except (
        _ToolArgumentError,
        TaskConflictError,
        TaskNotFoundError,
        NoteNotFoundError,
        ProjectNotFoundError,
        whiteboard.DrawingError,
    ) as error:
        return _tool_error(str(error))


_METHODS: dict[str, Callable[[dict[str, Any], Actor, TodoStore], dict[str, Any]]] = {
    "initialize": _initialize,
    "ping": _ping,
    "tools/list": _tools_list,
    "tools/call": _tools_call,
}
