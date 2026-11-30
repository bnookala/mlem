"""What the to-do app's API exchanges: tasks, their activity threads, voice notes, and agent keys."""

from typing import Any, Literal

from imbue.imbue_common.frozen_model import FrozenModel
from pydantic import Field

from todo.when import DueKind

# A sticky note's colour, the same on Stickies and the whiteboard; yellow until someone picks another. Projects, tasks,
# lists and list items take their colours from the same palette.
NoteColor = Literal["yellow", "orange", "red", "pink", "purple", "blue", "green", "grey"]
NOTE_COLORS: tuple[NoteColor, ...] = ("yellow", "orange", "red", "pink", "purple", "blue", "green", "grey")

TaskStatus = Literal["open", "working", "waiting", "done"]
TaskKind = Literal["task", "list"]
TaskSource = Literal["typed", "voice", "agent"]
EventActor = Literal["you", "agent", "system"]
EventKind = Literal[
    "claimed",
    "update",
    "comment",
    "question",
    "reply",
    "edited",
    "corrected",
    "result",
    "released",
    "expired",
    "done",
    "reopened",
    "reminder",
    "moved",
]


class TaskEvent(FrozenModel):
    """One entry in a task's activity thread."""

    id: int = Field(description="The event's id; later events have larger ids")
    at: str = Field(description="When it happened (ISO 8601, UTC)")
    actor: EventActor = Field(description="Who did it: the list's owner ('you'), an agent, or the app itself")
    actor_name: str = Field(description="The name shown for whoever did it")
    kind: EventKind = Field(
        description="What happened: claimed, update (agent progress), comment (an agent's comment, on any task), "
        "question (agent asks the owner), reply (the owner's message), edited (the owner edited one of their replies; "
        "its text is the reply as it now reads), corrected (the owner corrected what they said in the voice note the "
        "task came from), result (agent finished), released (given back), expired (the agent holding it went quiet), "
        "done (the owner marked it done), reopened, reminder (mlem reminded the owner of it, on their phone), moved (the "
        "owner moved it to another project)"
    )
    text: str = Field(description="What was said, if anything (for a reply the owner edited, as it now reads)")
    mentions_you: bool = Field(default=False, description="True when an agent tagged the owner in it, for their attention")
    edited_at: str | None = Field(default=None, description="When the owner last edited it (ISO 8601, UTC), if ever")
    previous_texts: list[str] = Field(default=[], description="What it said before each edit, oldest first")
    ref_event_id: int | None = Field(default=None, description="For an edited event: the id of the reply that was edited")


# Which views a task's (or a list's) own board offers: none, its whiteboard, its sticky notes, or both. The board is
# the task's own, apart from the board everyone shares.
TaskBoard = Literal["none", "whiteboard", "stickies", "both"]
# One part of a task's own board: its whiteboard, or its sticky notes.
BoardPart = Literal["whiteboard", "stickies"]


class TaskOrigin(FrozenModel):
    """Where a task came from outside mlem: for a task made in etch, the conversation and message it was made from."""

    app: str = Field(default="etch", description="The app it came from (etch)", min_length=1, max_length=40)
    label: str = Field(
        description="What to show for it, e.g. \"etch · Home screen · your message at 3:12 PM\"", min_length=1, max_length=300
    )
    link: str = Field(
        description="Where it opens in that app (an http or https address)", min_length=1, max_length=2000, pattern=r"^https?://"
    )
    quote: str | None = Field(default=None, description="The words it was made from (kept trimmed)", max_length=20000)


class CanvasRef(FrozenModel):
    """The parts of the task's project whiteboard a task was made from."""

    shape_ids: list[str] = Field(default=[], description="tldraw shape ids (\"shape:abc\")", max_length=500)
    frame_id: str | None = Field(default=None, description="The frame (one screen of a design) they are in", max_length=200)
    frame_name: str | None = Field(default=None, description="That frame's name", max_length=300)
    board_task_id: int | None = Field(
        default=None, description="The task or list whose own board they are on; null for the project's whiteboard"
    )


# What a task is on the dependency graph: a task, a list, or an item on a list (a task of its own, in its list).
NodeKind = Literal["task", "list", "item"]


class DependencyRef(FrozenModel):
    """A task, list or list item at the other end of a dependency: what blocks a task, or what it blocks."""

    id: int = Field(description="Its id")
    code: str = Field(description="Its code: its project's short code and its number there (MOHO-8)")
    title: str = Field(description="Its title")
    kind: NodeKind = Field(description="task, list, or item (a task on a list)")
    status: TaskStatus = Field(description="open, working, waiting or done; it stops blocking once done")
    project_id: int = Field(description="The project it is in")
    list_id: int | None = Field(default=None, description="For an item: its list's id")
    color: NoteColor = Field(description="Its colour: its own, or its project's")


class Task(FrozenModel):
    """One task on the list."""

    id: int = Field(description="The task's id")
    title: str = Field(description="What needs doing")
    notes: str = Field(description="Extra detail from the owner for whoever works on it")
    kind: TaskKind = Field(
        default="task",
        description="task, or list: a list's items are tasks of their own (each with list_id set to the list), and its "
        "notes are the owner's instructions for how agents work through them",
    )
    status: TaskStatus = Field(
        description="open (nobody has it), working (an agent has it), waiting (the agent asked the owner a question "
        "and waits for the reply), done. For a list: done once every item is, waiting while an item waits on the "
        "owner, working while an agent has an item, else open"
    )
    for_agents: bool = Field(description="Whether agents may work on it; false means the owner keeps it for themself")
    source: TaskSource = Field(description="How it got on the list: typed, spoken in a voice note, or added by an agent")
    added_by: str = Field(description="Who added it")
    voice_note_id: str | None = Field(description="The voice note it was heard in, if it came from one")
    said: str | None = Field(description="The words of the voice note this task came from, as the speech model heard them")
    said_corrected: str | None = Field(
        default=None, description="What the owner says they actually said, when they corrected what the speech model heard"
    )
    agent_id: str | None = Field(description="The id of the agent that has it (or last had it, once done)")
    agent_name: str | None = Field(description="The name of the agent that has it (or last had it, once done)")
    created_at: str = Field(description="When it was added (ISO 8601, UTC)")
    updated_at: str = Field(description="When anything about it last changed, its labels aside (ISO 8601, UTC)")
    done_at: str | None = Field(description="When it was marked done (ISO 8601, UTC)")
    result: str | None = Field(description="What the agent reported when it finished")
    open_question: str | None = Field(description="The agent's question the owner has not replied to yet")
    has_new_reply: bool = Field(
        description="True when the owner replied, edited a reply, or corrected what they said since the agent that has "
        "it (or finished it) last did anything on it"
    )
    mentions_you: bool = Field(
        default=False, description="True when an agent tagged the owner on it and the owner has not looked since"
    )
    labels: list[str] | None = Field(
        default=None,
        description="Short labels for what kind of thing it is (Home, Errands, Work...): Claude picks them when the task "
        "is added, reusing the list's labels, and the owner can change them. null while Claude has yet to pick them",
    )
    title_as_given: str | None = Field(
        default=None,
        description="What was typed as the title, when Claude shortened a long one to the title above (the full "
        "request: read it with the notes); null when the title is as it was given",
    )
    list_id: int | None = Field(default=None, description="For an item on a list: the list's id")
    list_title: str | None = Field(default=None, description="For an item on a list: the list's title")
    items_total: int = Field(default=0, description="For a list: how many items it has")
    items_done: int = Field(default=0, description="For a list: how many of its items are done")
    made_for_task_id: int | None = Field(
        default=None, description="For a list an agent made: the task it was made for, when the agent said"
    )
    agents_reason: str | None = Field(
        default=None,
        description="For a list: why Claude let agents work on it (or kept it for the owner), when Claude decided",
    )
    pinned_at: str | None = Field(
        default=None, description="When the owner pinned it to the top of their list (ISO 8601, UTC); null when not pinned"
    )
    board: TaskBoard = Field(
        default="none",
        description="Its own board, apart from the shared one: none, whiteboard, stickies (sticky notes), or both",
    )
    notes_on_whiteboard: bool = Field(default=True, description="Whether its own whiteboard shows its sticky notes")
    agents_on_whiteboard: bool = Field(
        default=True, description="Whether agents may read and draw on its own whiteboard"
    )
    agents_on_stickies: bool = Field(
        default=True, description="Whether agents may read and change the sticky notes on its own board"
    )
    project_id: int = Field(default=0, description="The project it is in (every task and list is in one)")
    project_name: str = Field(default="", description="The name of the project it is in")
    due_date: str | None = Field(
        default=None, description="The day it is for, or due by (YYYY-MM-DD, in the owner's time zone); null when it has none"
    )
    due_time: str | None = Field(
        default=None, description="The time of day it is for (HH:MM, 24-hour, in the owner's time zone); null for a whole day"
    )
    due_kind: DueKind = Field(
        default="on",
        description="on: it is for that day (and time), so agents wait until then to start it; by: a deadline, which "
        "agents may start on at once",
    )
    due_at: str | None = Field(default=None, description="When it is for as a moment (ISO 8601, UTC), when it has a time")
    remind_minutes_before: int | None = Field(
        default=None,
        description="How long before its time the owner is reminded on their phone (0: at the time); null for no "
        "reminder. A day with no time is in the owner's morning summary instead",
    )
    remind_at: str | None = Field(default=None, description="When the owner is reminded (ISO 8601, UTC); null for no reminder")
    calendar_link: str | None = Field(
        default=None, description="Its event on the owner's Google Calendar (the \"mlem\" calendar), when it has one"
    )
    link: str | None = Field(
        default=None,
        description="Its link: opens it for the owner in mlem (in Imbue Studio when Studio shows the workspace, "
        "else in the browser). Give it to the owner when you tell them about it. null while the workspace has never "
        "been shared, as no address reaches it then",
    )
    number: int = Field(default=0, description="Its number in its project (it gets the next one when it moves to another)")
    code: str = Field(default="", description="Its code: its project's short code and its number there (MOHO-8)")
    color: NoteColor | None = Field(default=None, description="The colour the owner picked for it; null for its project's")
    shown_color: NoteColor = Field(default="blue", description="The colour it is shown in: its own, or its project's")
    blocked_by: list[DependencyRef] = Field(
        default=[], description="What has to be done before it can be (what blocks it); it waits until each is done"
    )
    blocking: list[DependencyRef] = Field(default=[], description="What waits on it (what it blocks)")
    waiting_on: int = Field(default=0, description="How many of the things blocking it are not done yet")
    is_blocked: bool = Field(
        default=False,
        description="Whether it still waits on something not done (or, for an item, its list does): agents are not "
        "offered it, and cannot claim it, until then",
    )
    in_circle: bool = Field(
        default=False,
        description="Whether it ends up waiting on itself through what blocks it (a circle): it cannot start until "
        "one of the links is removed",
    )
    origin: TaskOrigin | None = Field(
        default=None, description="Where it came from outside mlem (a message in etch), with a link back there; null when made in mlem"
    )
    canvas_ref: CanvasRef | None = Field(
        default=None, description="The parts of its project's whiteboard it was made from; null when none"
    )


class VoiceNote(FrozenModel):
    """A voice note as it arrived from the voice helper, kept whole."""

    id: str = Field(description="The voice note's id")
    text: str = Field(description="Everything that was said, as transcribed")
    device: str = Field(description="The computer it was recorded on")
    heard_at: str = Field(description="When it was spoken (ISO 8601, UTC)")
    received_at: str = Field(description="When the app received it (ISO 8601, UTC)")
    submitted_by: str = Field(description="Who sent it in (the voice helper's agent name)")
    split_status: Literal["pending", "split", "empty", "failed"] = Field(
        description="pending: not yet turned into tasks; split: it became one or more tasks or sticky notes; empty: "
        "nothing to do was heard; failed: it could not be split, so it was kept whole as one task"
    )
    split_detail: str = Field(description="Why splitting failed, when it did")
    task_ids: list[int] = Field(description="The tasks it became")
    sticky_note_ids: list[int] = Field(default=[], description="The sticky notes it became")
    raw: dict[str, Any] = Field(description="The request exactly as the voice helper sent it")


class ListContext(FrozenModel):
    """The list an item is on, as an agent working the item needs it."""

    id: int = Field(description="The list's id")
    title: str = Field(description="The list's title")
    instructions: str = Field(description="The owner's instructions for how agents work through the list (its notes)")
    position: int = Field(description="Where the item is on the list, counting from 1")
    items_total: int = Field(description="How many items the list has")


class TaskDetail(Task):
    """A task with its whole activity thread and the voice note it came from; a list with its items; an item with
    the list it is on."""

    events: list[TaskEvent] = Field(description="The activity thread, oldest first")
    voice_note: VoiceNote | None = Field(description="The voice note it was heard in, if any")
    items: list[Task] = Field(default=[], description="For a list: its items, in order")
    on_list: ListContext | None = Field(
        default=None, description="For an item on a list: the list, with the owner's instructions for working it"
    )


class TaskList(FrozenModel):
    """Tasks on the list."""

    tasks: list[Task] = Field(description="The tasks, oldest first")
    version: int = Field(description="Changes whenever anything on the list changes; pass it back as `after` to wait")
    time_zone: str = Field(
        default="UTC", description="The owner's time zone (an IANA name), in which tasks' days and times of day are kept"
    )


class NewTask(FrozenModel):
    """A task or a list to add, or an item to add to a list."""

    title: str = Field(description="What needs doing; for a list, its name", min_length=1, max_length=500)
    notes: str = Field(
        default="",
        description="Extra detail for whoever works on it; for a list, instructions for how agents work through it",
        max_length=20000,
    )
    for_agents: bool | None = Field(
        default=None,
        description="Whether agents may work on it. Left out: no, the owner keeps it (for a list the owner adds, "
        "Claude reads whether its wording asks for an agent); an item takes its list's",
    )
    kind: TaskKind = Field(default="task", description="task, or list")
    board: TaskBoard = Field(
        default="none", description="A board of its own: whiteboard, stickies (sticky notes), both, or none"
    )
    items: list[str] = Field(default=[], description="For a list: its first items, in order", max_length=100)
    list_id: int | None = Field(default=None, description="Add this as an item on that list (kind must be task)")
    made_for_task_id: int | None = Field(
        default=None, description="For a list an agent makes: the task it is making it for"
    )
    project_id: int | None = Field(
        default=None, description="The project to add it to; left out, the default project (an item takes its list's)"
    )
    when: str | None = Field(
        default=None,
        description="When it is for, in words (\"tomorrow at 5\", \"by Friday\", \"in 2 hours\", \"Nov 20\"), read "
        "in the owner's time zone; a time of day is reminded of at that time. Words mlem cannot read are refused. "
        "Or give due_date (and due_time) instead",
        max_length=200,
    )
    due_date: str | None = Field(default=None, description="The day it is for (YYYY-MM-DD, owner's time zone)", pattern=r"^\d{4}-\d{2}-\d{2}$")
    due_time: str | None = Field(default=None, description="The time of day it is for (HH:MM, 24-hour), with due_date", pattern=r"^\d{2}:\d{2}$")
    due_kind: DueKind = Field(default="on", description="on: for that day; by: a deadline")
    remind_minutes_before: int | None = Field(
        default=None, description="With a due_time: remind the owner this long before (0: at the time; left out: at the time)", ge=0, le=10080
    )
    origin: TaskOrigin | None = Field(default=None, description="Where it came from outside mlem (etch), with a link back")
    canvas_ref: CanvasRef | None = Field(default=None, description="The parts of its project's whiteboard it was made from")


class NewItems(FrozenModel):
    """Items to add to a list."""

    items: list[str] = Field(description="What to add, one entry per item", min_length=1, max_length=100)
    origin: TaskOrigin | None = Field(default=None, description="Where they came from outside mlem (etch), with a link back")
    canvas_ref: CanvasRef | None = Field(default=None, description="The parts of the list project's whiteboard they were made from")


class QuickAdd(FrozenModel):
    """What the owner typed in the add box."""

    text: str = Field(description="What was typed", min_length=1, max_length=500)
    kind: TaskKind = Field(
        default="task",
        description="task: add a task, unless the text asks to add things to a list (\"add eggs to the shopping "
        "list\"), which adds them to that list (made when there is none); list: add a list named by the text",
    )
    project_id: int | None = Field(
        default=None, description="The project to add to (a named list is looked for there); left out, the default project"
    )
    keep_words: bool = Field(
        default=False,
        description="Keep the words as typed: do not read a day or time out of them (\"tomorrow at 5\" stays in the title)",
    )


class WhenRead(FrozenModel):
    """What the add box would read out of what is typed so far: the title left, and the day and time it is for."""

    title: str = Field(description="The title once the words saying when come off")
    due_date: str | None = Field(description="The day read (YYYY-MM-DD), or null when no time was read")
    due_time: str | None = Field(description="The time of day read (HH:MM), or null for a whole day or none")
    due_kind: DueKind = Field(description="on: for that day; by: a deadline")
    words: str = Field(description="The words that said when, as typed")
    asked_reminder: bool = Field(description="Whether it began \"remind me\"")
    described: str = Field(description="When it is for, in words (\"tomorrow at 5:00 PM\", \"by Fri, Nov 20\")")


class QuickAdded(FrozenModel):
    """What the add box made of what was typed."""

    task: Task | None = Field(description="The task or list added, when one was")
    added_to: Task | None = Field(description="The list items were added to, when the text asked for that")
    items: list[Task] = Field(description="The items added to that list")
    made_list: bool = Field(description="Whether the list was made just now, there being none by that name")


class TaskEdit(FrozenModel):
    """Changes the owner makes to a task or a list; leave out what stays the same."""

    title: str | None = Field(default=None, description="A new title", min_length=1, max_length=500)
    notes: str | None = Field(default=None, description="New notes for whoever works on it", max_length=20000)
    for_agents: bool | None = Field(default=None, description="Whether agents may work on it")
    status: Literal["open", "done"] | None = Field(
        default=None,
        description="done marks it done; open reopens a done task, or takes it back from the agent holding it",
    )
    labels: list[str] | None = Field(
        default=None,
        description="The task's labels, replacing the ones it has (an empty list clears them); Claude leaves them alone "
        "from then on",
        max_length=10,
    )
    kind: TaskKind | None = Field(
        default=None,
        description="list turns a task nobody holds into a list (its notes become the list's instructions); task turns "
        "a list into a task, its items staying on as tasks of their own",
    )
    pinned: bool | None = Field(
        default=None, description="Pin it to the top of the list, or unpin it (an item on a list cannot be pinned)"
    )
    board: TaskBoard | None = Field(
        default=None,
        description="Give it a board of its own (whiteboard, stickies, or both), or none to put the board away (what "
        "is on it is kept, and back when the board is given again)",
    )
    notes_on_whiteboard: bool | None = Field(default=None, description="Show its sticky notes on its own whiteboard")
    agents_on_whiteboard: bool | None = Field(default=None, description="Let agents read and draw on its own whiteboard")
    agents_on_stickies: bool | None = Field(
        default=None, description="Let agents read and change the sticky notes on its own board"
    )
    due_date: str | None = Field(
        default=None, description="The day it is for (YYYY-MM-DD, owner's time zone); empty to take its date away", pattern=r"^(\d{4}-\d{2}-\d{2})?$"
    )
    due_time: str | None = Field(
        default=None, description="The time of day it is for (HH:MM, 24-hour); empty for the whole day", pattern=r"^(\d{2}:\d{2})?$"
    )
    due_kind: DueKind | None = Field(default=None, description="on: for that day; by: a deadline")
    remind_minutes_before: int | None = Field(
        default=None,
        description="Remind the owner this long before its time (0: at the time); -1 for no reminder. A time given to "
        "a task with none is reminded of at that time unless this says otherwise",
        ge=-1,
        le=10080,
    )
    project_id: int | None = Field(
        default=None,
        description="Move it to this project, with its board, and a list with its items (an item moves with its list)",
    )
    when: str | None = Field(
        default=None,
        description="When it is for, in words (\"tomorrow at 5\", \"by Friday\"), read in the owner's time zone, in place "
        "of due_date and due_time; words mlem cannot read are refused (409)",
        max_length=200,
    )
    color: NoteColor | Literal[""] | None = Field(
        default=None, description="Its own colour (one of the sticky note colours), or empty for its project's"
    )
    origin: TaskOrigin | None = Field(
        default=None, description="Where it came from outside mlem; null (given outright) takes it away"
    )
    canvas_ref: CanvasRef | None = Field(
        default=None, description="The parts of its project's whiteboard it was made from; null (given outright) takes it away"
    )


class NewDependency(FrozenModel):
    """Something the task waits on: it is blocked until that is done."""

    blocker_id: int = Field(description="The id of the task, list or list item that has to be done first", ge=1)


class TextBody(FrozenModel):
    """A message on a task's thread."""

    text: str = Field(description="What to say", min_length=1, max_length=20000)


class UpdateBody(FrozenModel):
    """An agent's progress update on a task it holds."""

    text: str = Field(description="The update", min_length=1, max_length=20000)
    tag_owner: bool = Field(default=False, description="Flag it for the owner's attention")


class CommentBody(FrozenModel):
    """An agent's comment on a task: an answer to the owner's comment, or anything worth saying about it."""

    text: str = Field(description="The comment", min_length=1, max_length=20000)
    tag_owner: bool = Field(default=False, description="Flag it for the owner's attention")


class SaidCorrection(FrozenModel):
    """What the owner actually said, where the speech model heard it wrong."""

    text: str = Field(description="The words as the owner said them", min_length=1, max_length=20000)


class CompleteBody(FrozenModel):
    """What an agent reports when it finishes a task."""

    result: str = Field(description="What was done, with anything the owner needs (links, confirmation numbers)", min_length=1, max_length=20000)


class ReleaseBody(FrozenModel):
    """Why an agent gives a task back."""

    reason: str = Field(description="Why the agent is giving it back", min_length=1, max_length=20000)


class Deleted(FrozenModel):
    """A task that was deleted."""

    deleted: int = Field(description="The id of the deleted task")


class Work(FrozenModel):
    """What the calling agent should look at next."""

    agent_name: str = Field(description="The name this agent is known by on the list")
    answered: list[Task] = Field(
        description="Tasks this agent holds or finished where the owner has replied, edited a reply, or corrected what "
        "they said since it last acted: read the thread and carry on (claim a finished one again to do more, or "
        "comment to answer)"
    )
    in_progress: list[Task] = Field(description="Every task this agent holds (working or waiting on the owner)")
    available: list[Task] = Field(description="Open tasks agents may claim, oldest first")
    version: int = Field(description="The list's version when this was read")


class NewVoiceNote(FrozenModel):
    """A voice note from the voice helper, to be turned into tasks."""

    text: str = Field(description="Everything that was said, as transcribed", min_length=1, max_length=50000)
    device: str = Field(default="", description="The computer it was recorded on", max_length=200)
    heard_at: str | None = Field(default=None, description="When it was spoken (ISO 8601); defaults to now")
    duration_seconds: float | None = Field(default=None, description="How long the recording was")
    speech_model: str | None = Field(default=None, description="The speech-recognition model that transcribed it")
    language: str | None = Field(default=None, description="The language the speech model heard", max_length=40)
    recording: str | None = Field(
        default=None, description="Where the recording is kept on the computer it was made on", max_length=1000
    )
    client_ref: str | None = Field(
        default=None,
        description="The voice helper's own id for this recording; a note sent again with the same id is added only once",
        max_length=200,
    )
    project_id: int | None = Field(
        default=None,
        description="The project for what is said without naming one (the one picked where it was said); else the default project",
    )


NoteSource = Literal["typed", "voice", "agent"]


class StickyNote(FrozenModel):
    """A sticky note on the owner's board."""

    id: int = Field(description="The note's id")
    text: str = Field(description="What the note says")
    original_text: str | None = Field(
        description="What the note said before Claude shortened it, kept whole; null when it was never shortened"
    )
    x: int = Field(description="Where the note's left edge is on the board")
    y: int = Field(description="Where the note's top edge is on the board")
    source: NoteSource = Field(description="How it got on the board: typed (on the page or the Mac's menu bar), spoken, or added by an agent")
    added_by: str = Field(description="Who added it")
    voice_note_id: str | None = Field(description="The voice note it was heard in, if it came from one")
    said: str | None = Field(description="The words of the voice note this note came from, as the speech model heard them")
    created_at: str = Field(description="When it was added (ISO 8601, UTC)")
    updated_at: str = Field(description="When it last changed (ISO 8601, UTC)")
    task_id: int | None = Field(
        default=None, description="The task or list whose own board it is on; null on its project's own board"
    )
    color: NoteColor = Field(default="yellow", description="The note's colour")
    project_id: int = Field(default=0, description="The project whose board (or whose task's board) it is on")
    link: str | None = Field(
        default=None,
        description="Its link, which opens its board with the note picked out: opens it for the owner in mlem (in Imbue Studio when Studio shows the workspace, "
        "else in the browser). Give it to the owner when you tell them about it. null while the workspace has never "
        "been shared, as no address reaches it then",
    )


class NoteBoard(FrozenModel):
    """Every sticky note on the board, and the size every note takes up on it."""

    notes: list[StickyNote] = Field(description="The notes, oldest first")
    note_width: int = Field(description="How wide every note is on the board")
    note_height: int = Field(description="How tall every note is on the board")
    gap: int = Field(description="The least space kept between two notes; no two notes ever overlap")
    version: int = Field(description="Changes whenever anything in mlem changes; pass it back as `after` to wait")


class NewNote(FrozenModel):
    """A sticky note to add."""

    text: str = Field(description="What the note says", min_length=1, max_length=5000)
    x: int | None = Field(default=None, description="Where to put it: the left edge it should have on the board")
    y: int | None = Field(
        default=None,
        description="Where to put it: the top edge it should have. With x and y left out, it goes in the first free "
        "spot, reading the board left to right and top to bottom; either way it lands where it overlaps no note",
    )
    device: str = Field(default="", description="The computer it was typed on, when typed outside the page", max_length=200)
    task_id: int | None = Field(
        default=None, description="Put it on this task's (or list's) own board; left out, on a project's board"
    )
    color: NoteColor = Field(default="yellow", description="The note's colour")
    project_id: int | None = Field(
        default=None, description="The project whose board to put it on; left out (and no task_id), the default project's"
    )


class NoteEdit(FrozenModel):
    """A change to a sticky note; leave out what stays the same."""

    text: str | None = Field(default=None, description="What the note says now", min_length=1, max_length=5000)
    x: int | None = Field(default=None, description="Where to move it: its left edge (with y)")
    y: int | None = Field(
        default=None,
        description="Where to move it: its top edge (with x). Where that would overlap another note, it lands on the "
        "nearest spot that overlaps none",
    )
    restore_original: bool = Field(default=False, description="Put back what the note said before Claude shortened it")
    color: NoteColor | None = Field(default=None, description="The note's colour now")


class DeletedNote(FrozenModel):
    """A sticky note that was deleted."""

    deleted: int = Field(description="The id of the deleted note")


BoardKind = Literal["notes", "tldraw"]


class BoardSetup(FrozenModel):
    """Which board the page draws the sticky notes on: mlem's own, or tldraw's whiteboard (which also draws, links
    notes with arrows, and holds shapes and pictures), with where tldraw's script is and the key it runs under."""

    kind: BoardKind = Field(description="'notes': mlem's own board. 'tldraw': tldraw's whiteboard")
    script: str | None = Field(default=None, description="Where tldraw's script is, for the 'tldraw' board")
    stylesheet: str | None = Field(default=None, description="Where tldraw's stylesheet is, for the 'tldraw' board")
    license_key: str = Field(default="", description="The tldraw licence key, empty in a development copy")


class BoardDrawing(FrozenModel):
    """Everything on the tldraw board besides the sticky notes: shapes, drawings, text, arrows (and what they are
    tied to), and pictures, as tldraw's own records. The notes themselves are at /api/notes."""

    records: list[dict[str, Any]] = Field(
        description="tldraw records (shapes, bindings, assets): every one, or with `since`, those saved at or after it"
    )
    ids: list[str] = Field(description="The id of every record kept, so a reader can let go of the ones removed")
    saved_at: str | None = Field(description="When a record was last saved; pass it back as `since`")
    tldraw_schema: dict[str, Any] | None = Field(description="The tldraw schema the records were saved under")
    version: int = Field(description="Changes whenever anything in mlem changes")


class BoardDrawingChange(FrozenModel):
    """Records the tldraw board added, changed, or removed besides the sticky notes."""

    put: list[dict[str, Any]] = Field(default=[], description="Records to add or replace, each with its own id")
    remove: list[str] = Field(default=[], description="Ids of records to remove")
    tldraw_schema: dict[str, Any] | None = Field(default=None, description="The tldraw schema the records are in")


class Settings(FrozenModel):
    """A project's board settings (the default project's unless another is named), as the page first kept them."""

    notes_on_whiteboard: bool = Field(
        description="Whether the project's whiteboard shows the sticky notes (Stickies always does); off, it shows "
        "only what is drawn"
    )
    agents_on_whiteboard: bool = Field(description="Whether agents may read and draw on the project's whiteboard")
    agents_on_stickies: bool = Field(description="Whether agents may read and change the project's sticky notes")


class SettingsEdit(FrozenModel):
    """Changes to a project's board settings; leave out what stays the same."""

    notes_on_whiteboard: bool | None = Field(default=None, description="Show the sticky notes on the project's whiteboard")
    agents_on_whiteboard: bool | None = Field(default=None, description="Let agents read and draw on the project's whiteboard")
    agents_on_stickies: bool | None = Field(default=None, description="Let agents read and change the project's sticky notes")


# -- projects ------------------------------------------------------------------

# The icons a project can carry, drawn by the page (PROJECT_ICONS in app.js draws each); a project with none shows
# the first letter of its name.
PROJECT_ICONS: tuple[str, ...] = (
    "home", "briefcase", "plane", "book", "cart", "heart", "star", "music",
    "camera", "utensils", "leaf", "globe", "gift", "wrench", "flag", "paw",
)
# A project's colour is one of the sticky note colours, so the page already has every one.
ProjectColor = NoteColor
# Which way a project's dependency graph runs: down (what comes first at the top) or right (first on the left).
GraphDirection = Literal["down", "right"]
DEFAULT_PROJECT_NAME = "home"
MAX_PROJECT_LABELS = 10


class Project(FrozenModel):
    """A project: a collection of tasks and lists, with a sticky notes board and a whiteboard of its own, and its own
    say on what agents may do in it. There is always one default project, which cannot be deleted."""

    id: int = Field(description="The project's id")
    name: str = Field(description="The project's name")
    color: ProjectColor = Field(description="Its colour, one of the sticky note colours")
    icon: str = Field(description="Its icon, one of PROJECT_ICONS, or empty for the first letter of its name")
    code: str = Field(description="Its short code, up to 4 letters or digits, shown in place of its name where room is short")
    code_by_owner: bool = Field(description="Whether the owner chose the short code; otherwise it is made from the name")
    labels: list[str] = Field(description="Short labels on the project (travel, japan, cooking...), for finding it")
    is_default: bool = Field(description="Whether it is the default project, which cannot be deleted")
    agents_may_connect: bool = Field(description="Whether agents may connect to the project at all; off, they see none of it")
    agents_on_tasks: bool = Field(description="Whether agents may work on the project's tasks (each task still has its own switch)")
    agents_on_lists: bool = Field(description="Whether agents may work through the project's lists (each list still has its own switch)")
    agents_on_whiteboard: bool = Field(description="Whether agents may read and draw on the project's whiteboard")
    agents_on_stickies: bool = Field(description="Whether agents may read and change the project's sticky notes")
    notes_on_whiteboard: bool = Field(description="Whether the project's whiteboard shows its sticky notes")
    graph_direction: GraphDirection = Field(
        default="down", description="Which way its dependency graph runs: down (what comes first at the top) or right"
    )
    graph_hide_unlinked: bool = Field(
        default=True, description="Whether its graph leaves out what blocks nothing and waits on nothing"
    )
    graph_open_lists: list[int] = Field(default=[], description="The lists whose items its graph shows")
    created_at: str = Field(description="When it was made (ISO 8601, UTC)")
    updated_at: str = Field(description="When it last changed (ISO 8601, UTC)")
    tasks_open: int = Field(description="How many of its tasks (items on its lists included) are not done")
    lists_open: int = Field(description="How many of its lists are not done")
    tasks_total: int = Field(description="How many tasks and lists it holds in all")
    notes_total: int = Field(description="How many sticky notes it holds, on its own board and its tasks' boards")
    drawn_total: int = Field(description="How many things are drawn on its whiteboard and its tasks' whiteboards")
    link: str | None = Field(
        default=None,
        description="Its link: opens it for the owner in mlem (in Imbue Studio when Studio shows the workspace, "
        "else in the browser). Give it to the owner when you tell them about it. null while the workspace has never "
        "been shared, as no address reaches it then",
    )
    graph_link: str | None = Field(
        default=None, description="The link to its dependency graph (what blocks what); null like link"
    )
    etch_link: str | None = Field(
        default=None,
        description="etch's page for the project (etch, the design-chat app, shares mlem's projects); null when the "
        "workspace has no etch",
    )


DesignStage = Literal["sketch", "mock", "app"]


class ScreenshotIn(FrozenModel):
    """One screenshot of a design, as sent: a PNG."""

    png_base64: str = Field(description="The PNG, base64 (a data:image/png;base64, prefix is fine)", min_length=1)
    caption: str = Field(default="", description="What it shows (\"Home\", \"Tap a recipe\")", max_length=200)


class NewScreens(FrozenModel):
    """A design's screenshots for the project's page, replacing any it had."""

    design_name: str = Field(description="The design's name (\"Home screen\")", min_length=1, max_length=200)
    stage: DesignStage = Field(description="sketch (on the whiteboard), mock (a clickable mock), or app (the working app)")
    link: str | None = Field(
        default=None, description="Where the design opens (etch's page for it)", max_length=2000, pattern=r"^https?://"
    )
    screenshots: list[ScreenshotIn] = Field(default=[], description="Its screenshots, in order", max_length=12)


class Screenshot(FrozenModel):
    """One screenshot of a design, as mlem serves it."""

    url: str = Field(description="Where mlem serves the PNG (under mlem's address)")
    caption: str = Field(description="What it shows")
    width: int = Field(description="Its width in pixels")
    height: int = Field(description="Its height in pixels")


class Design(FrozenModel):
    """What one design of a project looks like now."""

    design_key: str = Field(description="etch's key for the design")
    design_name: str = Field(description="The design's name")
    stage: DesignStage = Field(description="sketch, mock, or app")
    link: str | None = Field(description="Where the design opens, if anywhere")
    updated_at: str = Field(description="When its screenshots were last put (ISO 8601, UTC)")
    screenshots: list[Screenshot] = Field(description="Its screenshots, in order")


class ProjectScreensList(FrozenModel):
    """What a project's designs look like now, in the order first put."""

    project_id: int = Field(description="The project")
    designs: list[Design] = Field(description="Its designs")


class DeletedDesign(FrozenModel):
    """A design taken off the project's page."""

    deleted: str = Field(description="The design's key")


class ShapeAuthor(FrozenModel):
    """Who drew or changed something on a whiteboard, as each shape keeps them (in its meta, as drawnBy and changedBy):
    the owner, a person let in through the workspace's sharing link, or an agent."""

    key: str = Field(
        description="Who they are: 'owner', 'user:<id>' for a person, 'agent:<id>' for an agent", min_length=1, max_length=200
    )
    name: str = Field(description="What to call them (a person's email, an agent's name)", max_length=200)
    kind: Literal["owner", "person", "agent"] = Field(description="The owner, another person, or an agent")


# The owner as each shape keeps them: also whoever works from inside the workspace with no gateway identity.
OWNER_AUTHOR = ShapeAuthor(key="owner", name="the owner", kind="owner")


class BoardPictures(FrozenModel):
    """Pictures to put on a project's whiteboard, in a frame of their own (screenshots of a clickable mock)."""

    project_id: int = Field(description="The project whose whiteboard they go on")
    near_frame_id: str | None = Field(
        default=None, description="The frame to put them near (below it, or beside it when below is taken)", max_length=200
    )
    title: str = Field(description="The new frame's name; an earlier frame of the same name is replaced", min_length=1, max_length=200)
    pictures: list[ScreenshotIn] = Field(description="The pictures, in order (PNG)", min_length=1, max_length=12)
    placed_for: ShapeAuthor | None = Field(
        default=None,
        description=(
            "Whom the pictures are placed for (an agent whose screenshots a program in the workspace puts up), kept on"
            " them as who drew them; only a program in the workspace may say. Left out: whoever sends the request"
        ),
    )


class BoardPicturesPlaced(FrozenModel):
    """Where the pictures went."""

    frame_id: str = Field(description="The tldraw id of the frame holding them")


class EtchPlace(FrozenModel):
    """Where etch (the design-chat app that shares mlem's projects) is, for the page to link to it."""

    label: str | None = Field(description="etch's label among the workspace's apps; null when there is no etch")
    local_url: str | None = Field(description="etch's address inside the workspace, for a page reached by a bare host")


class ProjectList(FrozenModel):
    """Every project, the default first, then in the order made."""

    projects: list[Project] = Field(description="The projects")


class NewProject(FrozenModel):
    """A project to make."""

    name: str = Field(description="Its name", min_length=1, max_length=80)
    color: ProjectColor = Field(default="blue", description="Its colour")
    icon: str = Field(default="", description="Its icon (one of PROJECT_ICONS), or empty for the first letter of its name", max_length=20)
    labels: list[str] = Field(default=[], description="Labels for finding it", max_length=MAX_PROJECT_LABELS)


class ProjectEdit(FrozenModel):
    """Changes to a project; leave out what stays the same."""

    name: str | None = Field(default=None, description="A new name", min_length=1, max_length=80)
    color: ProjectColor | None = Field(default=None, description="A new colour")
    icon: str | None = Field(default=None, description="A new icon (one of PROJECT_ICONS), or empty for the first letter of its name", max_length=20)
    code: str | None = Field(
        default=None,
        description="A new short code (its first 4 letters or digits are kept), or empty to make one from the name again",
        max_length=20,
    )
    labels: list[str] | None = Field(default=None, description="Its labels, replacing the ones it has", max_length=MAX_PROJECT_LABELS)
    agents_may_connect: bool | None = Field(default=None, description="Let agents connect to the project at all")
    agents_on_tasks: bool | None = Field(default=None, description="Let agents work on its tasks (off takes back any an agent holds)")
    agents_on_lists: bool | None = Field(default=None, description="Let agents work through its lists (off takes back any item an agent holds)")
    agents_on_whiteboard: bool | None = Field(default=None, description="Let agents read and draw on its whiteboard")
    agents_on_stickies: bool | None = Field(default=None, description="Let agents read and change its sticky notes")
    notes_on_whiteboard: bool | None = Field(default=None, description="Show its sticky notes on its whiteboard")
    graph_direction: GraphDirection | None = Field(default=None, description="Which way its dependency graph runs")
    graph_hide_unlinked: bool | None = Field(
        default=None, description="Leave out of its graph what blocks nothing and waits on nothing"
    )
    graph_open_lists: list[int] | None = Field(
        default=None, description="The lists whose items its graph shows, replacing those it shows", max_length=500
    )


class DeletedProject(FrozenModel):
    """A project that was deleted, with everything in it."""

    deleted: int = Field(description="The id of the deleted project")


# -- a project as a whole, for etch's project history --------------------------------------------------------------


class ProjectSnapshot(FrozenModel):
    """Everything in a project as kept rows (what only says when a thing was last touched is left out): the project,
    its tasks and lists (each with its thread, ``events``, and what it waits on, ``blocked_by``), the sticky notes on
    its boards, and what is drawn on them (``board``: ``records``, each ``{id, task_id, record}``, and the
    ``tldraw_schema`` they were drawn under)."""

    project: dict[str, Any] = Field(description="The project's name, code, look and agent switches")
    tasks: list[dict[str, Any]] = Field(description="Its tasks, lists and items, as kept")
    notes: list[dict[str, Any]] = Field(description="The sticky notes on its boards, as kept")
    board: dict[str, Any] = Field(description="What is drawn on its boards: records and tldraw_schema")


class ProjectRestore(FrozenModel):
    """A version of a project to put it back to."""

    snapshot: ProjectSnapshot = Field(description="The project as it was (an earlier answer of the snapshot route)")
    when: str = Field(description="Which version it is, in words, for the lines in the tasks' threads", max_length=200)


class ProjectRestored(FrozenModel):
    """What putting a project back did."""

    archived: list[dict[str, Any]] = Field(description="Tasks and lists made since, archived: {id, title, was}")
    archive_project_id: int | None = Field(description="The project they were archived to; null when none were")
    archive_project_name: str | None = Field(description="Its name")
    tasks_changed: int = Field(description="How many tasks were put back as they were")
    tasks_made_again: int = Field(description="How many deleted tasks were made again")
    notes: int = Field(description="How many sticky notes the project has now")
    records: int = Field(description="How many drawn records it has now")


class ProjectFork(FrozenModel):
    """A new project to make from a version of another."""

    name: str = Field(description="The new project's name", min_length=1, max_length=80)
    snapshot: ProjectSnapshot = Field(description="The version to copy (an earlier answer of the snapshot route)")
    when: str = Field(description="Which version it is, in words, for the lines in the tasks' threads", max_length=200)


class ProjectForked(FrozenModel):
    """The project a fork made, and what each original became in it."""

    project: Project = Field(description="The new project")
    task_ids: dict[str, int] = Field(description="Each original task's id: the copy's")
    note_ids: dict[str, int] = Field(description="Each original sticky note's id: the copy's")
    shape_ids: dict[str, str] = Field(description="Each original drawn record's id (and note shape's): the copy's")


# -- search ----------------------------------------------------------------------

SearchKind = Literal["project", "task", "list", "label", "note"]


class SearchHit(FrozenModel):
    """One thing found: a project, a task, a list, a label, or a sticky note."""

    kind: SearchKind = Field(description="What it is")
    id: int | None = Field(description="Its id (a project's, a task's, a list's, or a note's); null for a label")
    title: str = Field(description="What to show: the name, title, label, or the note's words")
    detail: str = Field(description="A line under it: where it is, or what it says")
    project_id: int | None = Field(description="The project it is in (a label's: the one it is most used in)")
    project_name: str = Field(default="", description="That project's name")
    project_ids: list[int] = Field(default=[], description="For a label: every project with a task carrying it")
    task_id: int | None = Field(default=None, description="For a note on a task's own board: that task")
    status: str | None = Field(default=None, description="For a task or a list: its status")


class SearchResults(FrozenModel):
    """What a search found, best matches first."""

    query: str = Field(description="What was searched for")
    hits: list[SearchHit] = Field(description="What was found, at most 30")


class VoiceNoteAdded(FrozenModel):
    """A voice note and the tasks it became."""

    voice_note: VoiceNote = Field(description="The voice note as stored")
    tasks: list[Task] = Field(description="The tasks it became (empty when nothing to do was heard)")
    sticky_notes: list[StickyNote] = Field(default=[], description="The sticky notes it became, when it asked for any")


LinkKind = Literal["task", "list", "note", "project", "graph"]


class ShowRequest(FrozenModel):
    """What to put on the owner's screen in Imbue Studio: one thing in mlem, as its link names it."""

    kind: LinkKind = Field(description="task, list, note (a sticky note), project, or graph (a project's dependency graph)")
    id: int = Field(description="Its id", ge=1)


class ShowResult(FrozenModel):
    """Whether it is on the owner's screen in Imbue Studio now."""

    shown: bool = Field(description="True when an Imbue Studio window that shows the workspace now shows it")
    detail: str = Field(description="Why it was not shown, when it was not")
    path: str = Field(description="The page that shows it, under the app's address")


# -- mlem's Mac app ----------------------------------------------------------------


class MacCode(FrozenModel):
    """A one-time code that connects mlem's Mac app to this list, acting as the owner."""

    code: str = Field(description="The code to type into mlem's Mac app (it works once)")
    expires_at: str = Field(description="When it stops working (ISO 8601, UTC)")


class MacConnect(FrozenModel):
    """What mlem's Mac app sends to connect: the code the owner typed into it, and the Mac's name."""

    code: str = Field(min_length=1, max_length=40, description="The code mlem's Settings showed the owner")
    device: str = Field(default="", max_length=120, description="The Mac's name")


class MacApp(FrozenModel):
    """mlem's app on one of the owner's Macs, connected to act as them."""

    agent_id: str = Field(description="The key it reaches the list with (the voice helper's on that Mac)")
    name: str = Field(description="The key's name")
    device: str = Field(description="The Mac's name")
    connected_at: str = Field(description="When it was connected (ISO 8601, UTC)")
    seen_at: str = Field(description="When it last reached the list (ISO 8601, UTC)")
    is_open: bool = Field(description="True when it is running now (it reaches the list at least every minute)")


class MacAppList(FrozenModel):
    """The owner's Macs whose mlem app acts as them, most recently seen first."""

    macs: list[MacApp] = Field(description="The connected Mac apps, most recently seen first")


class MacStatus(FrozenModel):
    """Whether the caller is mlem's Mac app, connected to act as the owner."""

    is_connected: bool = Field(description="True when the caller is a Mac app the owner connected")
    device: str = Field(description="The Mac's name, when connected")


class MacDisconnected(FrozenModel):
    """A Mac app that no longer acts as the owner (its key still adds what the voice helper says)."""

    agent_id: str = Field(description="The key it reached the list with")
    device: str = Field(description="The Mac's name")


class VoiceNoteList(FrozenModel):
    """Recent voice notes, newest first."""

    voice_notes: list[VoiceNote] = Field(description="The voice notes, newest first")


VoiceHelperState = Literal["starting", "loading", "ready", "listening", "transcribing", "sending", "problem", "stopped"]


class VoiceHelperReport(FrozenModel):
    """What the voice helper on a Mac is doing right now."""

    device: str = Field(description="The computer the helper runs on", min_length=1, max_length=200)
    state: VoiceHelperState = Field(
        description="starting; loading (the speech model); ready; listening; transcribing; sending; problem; stopped (quit on the Mac)"
    )
    detail: str = Field(default="", description="More about the state, in words for the owner", max_length=500)
    hotkey: str = Field(default="", description="The key combination that starts listening", max_length=80)
    speech_model: str = Field(default="", description="The speech-recognition model it uses", max_length=200)
    helper_version: str = Field(default="", description="The helper's version", max_length=40)


class VoiceHelper(FrozenModel):
    """A voice helper and the last thing it reported."""

    agent_id: str = Field(description="The helper's key id")
    name: str = Field(description="The name the helper joined with")
    device: str = Field(description="The computer the helper runs on")
    state: VoiceHelperState = Field(description="What it was doing when it last reported")
    detail: str = Field(description="More about the state")
    hotkey: str = Field(description="The key combination that starts listening")
    speech_model: str = Field(description="The speech-recognition model it uses")
    helper_version: str = Field(description="The helper's version")
    reported_at: str = Field(description="When it last reported (ISO 8601, UTC); it reports at least every 5 minutes")


class TranscriptionStarted(FrozenModel):
    """A recording handed to the owner's Mac to write down."""

    id: str = Field(description="The transcription's id: ask GET /api/transcriptions/<id> for its words")
    helper_live: bool = Field(
        description="Whether mlem on the owner's Mac was heard from in the last 90 seconds (if not, it may never be taken)"
    )


class TranscriptionResult(FrozenModel):
    """Where a transcription is: waiting for the Mac, being written down there, done (with its words), or failed."""

    id: str = Field(description="The transcription's id")
    status: Literal["waiting", "working", "done", "failed"] = Field(description="waiting, working, done, or failed")
    text: str = Field(description="The words, once done")
    detail: str = Field(description="Why it failed, when it did")
    language: str | None = Field(default=None, description="The language the speech model heard")
    duration_seconds: float | None = Field(default=None, description="How long the recording was")


class TranscriptionWork(FrozenModel):
    """A recording for the voice helper to write down."""

    id: str = Field(description="The transcription's id, to answer with")
    audio_url: str = Field(description="Where to fetch the recording (a 16 kHz mono 16-bit WAV), under the list's address")
    prompt: str = Field(description="Words to bias the spelling toward (names, terms); may be empty")


class TranscriptionAnswer(FrozenModel):
    """The voice helper's answer: the words heard, or why it could not write them down."""

    text: str | None = Field(default=None, description="The words heard", max_length=100000)
    language: str | None = Field(default=None, description="The language heard", max_length=40)
    duration_seconds: float | None = Field(default=None, description="How long the recording was")
    error: str | None = Field(default=None, description="Why it could not be written down", max_length=2000)


class VoiceHelperList(FrozenModel):
    """Every voice helper that has reported, most recent first."""

    helpers: list[VoiceHelper] = Field(description="The helpers, most recently heard from first")


class AgentKey(FrozenModel):
    """An outside agent holding a key to this list."""

    agent_id: str = Field(description="The agent's id")
    name: str = Field(description="The name the agent joined with")
    created_at: str = Field(description="When it joined (ISO 8601)")
    expires_at: str | None = Field(description="When its key stops working, if ever (ISO 8601)")
    last_seen_at: str | None = Field(description="When it last reached the workspace (ISO 8601)")


class AgentAccess(FrozenModel):
    """Where outside agents reach this list, and who holds a key."""

    is_published: bool = Field(description="Whether the workspace is shared, which outside agents need")
    public_origin: str | None = Field(description="This app's address on the internet")
    mcp_url: str | None = Field(description="The MCP server's address")
    api_schema_url: str | None = Field(description="The address of the API's description")
    agents: list[AgentKey] = Field(description="Agents holding a key that opens this list")


class NewInvite(FrozenModel):
    """A key to create for a new agent."""

    name_hint: str = Field(default="", description="A suggested name for the agent", max_length=80)
    expires_in_days: int | None = Field(default=None, description="Stop the key working after this many days", ge=1, le=3650)


class Invite(FrozenModel):
    """A one-time code and the instructions to paste into the agent."""

    code: str = Field(description="The one-time code (works once, expires in 15 minutes)")
    expires_at: str = Field(description="When the code stops working (ISO 8601)")
    instructions: str = Field(description="Everything the agent needs, ready to paste into it")


class Revoked(FrozenModel):
    """An agent whose key was revoked."""

    agent_id: str = Field(description="The agent's id")
    name: str = Field(description="The agent's name")


# -- the calendar ----------------------------------------------------------------


class CalendarState(FrozenModel):
    """Whether tasks with a time go on the owner's Google Calendar, and how that is going."""

    enabled: bool = Field(description="Whether tasks with a time of day go on the calendar")
    is_this_data: bool = Field(
        description="Whether syncing was turned on for this copy of mlem's data (a copy elsewhere syncs nothing)"
    )
    can_reach: bool = Field(description="Whether this workspace has a way to reach the owner's connected accounts")
    calendar_name: str = Field(description="The calendar's name in Google Calendar")
    events: int = Field(description="How many events mlem keeps on it")
    synced_at: str | None = Field(description="When it was last brought in step (ISO 8601), since the app started")
    problem: str = Field(description="What went wrong the last time, if it did")


class CalendarSwitch(FrozenModel):
    """Turn putting tasks with a time on the calendar on or off."""

    enabled: bool = Field(description="On: tasks with a time go on the \"mlem\" calendar (made when there is none); off: it is left as it is")
