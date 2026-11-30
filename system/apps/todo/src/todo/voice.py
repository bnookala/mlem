"""Turning a voice note into separate tasks (and the sticky notes it asks for), with Claude: a task the speaker asks
an agent to do is handed to agents, one they ask a whiteboard or stickies for gets a board of its own, and a sticky
note is the colour they name."""

import json
import re

from loguru import logger
from pydantic import BaseModel, ValidationError

from todo.claude_p import ClaudeCLIError, claude_p_completion
from todo.models import NOTE_COLORS, NoteColor, TaskBoard
from todo.store import SplitTask

SPLIT_MODEL = "claude-haiku-5-5"

SPLIT_SYSTEM_PROMPT = """You turn a voice note someone dictated into entries for their to-do list, and sticky notes for their board.
Answer with JSON only, no prose and no code fence, in exactly this shape:
{"tasks": [{"title": "...", "said": "...", "notes": "...", "list": "", "agent": false, "board": "", "when": "", "project": ""}], "sticky_notes": [{"text": "...", "said": "...", "color": "", "project": ""}]}
- One entry per distinct thing to do. Keep together what is one job; split what is separate.
- When the speaker asks to add things to a named list ("add eggs and milk to the shopping list", "put sunscreen on the packing list"), make one entry per thing, its title just the thing ("Eggs"), with list set to the list's name as they said it ("the shopping list"). Otherwise list is "".
- title: a short imperative line in the speaker's words, keeping names, places, and amounts ("Email Sarah the Q4 deck"). The words saying when it is for go in when, not the title.
- when: the words saying when the entry is for, copied as said and nothing else ("tomorrow at 5", "on Friday", "by the 20th", "tonight", "in two hours", "next Tuesday morning", "before Friday"); "remind me to call mum at 6" gives title "Call mum", when "at 6". "" when no time is said. A repeat ("every Monday") is not a when: leave it in the title.
- said: the exact span of the note this entry came from, copied character for character.
- notes: any extra detail from the note that does not fit the title, else "".
- agent: true only when the speaker asks for an agent (or an AI, an assistant, Claude) to do that entry ("have an agent compare flights to Lisbon", "get the agent to find a plumber"); the title then leaves the asking out ("Compare flights to Lisbon"). Otherwise false: the speaker does it themself.
- board: when the speaker asks for a board for that entry, which: "whiteboard" ("add a whiteboard"), "stickies" ("add stickies", "with sticky notes"), or "both" ("add a whiteboard and stickies"). The title leaves that ask out ("plan the garden, add a whiteboard" gives "Plan the garden"). Otherwise "". Asking for a whiteboard or stickies for an entry gives it a board; it is not a sticky note.
- Ignore filler, false starts, and corrections the speaker took back ("no wait, Tuesday" means Tuesday).
- When the speaker asks for a sticky note or a note ("sticky note: ...", "add a note that ...", "make a note ...", "note to self ...", "jot down ..."), make it a sticky note, never a task: text is what the note should say, in their words, without the asking ("make a sticky note that the gate code is 4412" gives "The gate code is 4412"; "sticky note, call the plumber" gives "Call the plumber"); said is the exact span it came from. Only an explicit ask for a note makes one; "remind me to ..." is a task.
- color: when the speaker names a colour for a sticky note ("a pink sticky note saying call mum", "make a blue note that the wifi password is on the fridge", "sticky note, green: water the plants"), the nearest of yellow, orange, red, pink, purple, blue, green, grey; its text then leaves the colour out ("Call mum"). Otherwise "". A colour that is part of what the note says stays in the text ("note to self: buy the red paint" gives text "Buy the red paint", color "").
- project: when the speaker says which of their projects an entry or a sticky note is for ("for the Japan project", "in Japan", "under cooking", "Japan: book the ryokan", "add socks to the packing list in Japan"), that project's name exactly as the list of their projects gives it (the closest one); the title or text then leaves the project out ("Book the ryokan"). "" when no project is said. A project's name that is only part of what to do ("buy a book about Japan") does not name the project.
- The note may begin with "mlem mlem", the words that started the recording: leave them out.
- If the note holds nothing to do and no sticky note, answer {"tasks": [], "sticky_notes": []}."""

REWRITE_SYSTEM_PROMPT = """You fix one entry on someone's to-do list after they corrected the words a speech model heard
when they dictated it. You get what the speech model heard, what they actually said, and the entry as it stands.
Answer with JSON only, no prose and no code fence, in exactly this shape:
{"title": "...", "notes": "..."}
- title: a short imperative line in the speaker's words, keeping names, dates, places, and amounts as they actually said them.
- notes: the entry's notes with whatever the correction changes fixed and everything else kept as it is; "" if none.
- Change only what the correction changes."""

# The boards a spoken entry can ask for, by the word Claude answers with.
_BOARDS: dict[str, TaskBoard] = {"whiteboard": "whiteboard", "stickies": "stickies", "both": "both"}
# A sticky note's colour by the word Claude answers with, other words for one included.
_NOTE_COLORS: dict[str, NoteColor] = {color: color for color in NOTE_COLORS} | {
    "gray": "grey",
    "violet": "purple",
    "lilac": "purple",
    "lavender": "purple",
    "magenta": "pink",
    "rose": "pink",
    "teal": "blue",
    "turquoise": "blue",
    "cyan": "blue",
    "mint": "green",
    "lime": "green",
    "gold": "yellow",
    "white": "grey",
    "silver": "grey",
}

# What Claude sometimes leaves at the front of a list item's title: the asking, which is not the thing.
_LIST_ASK = re.compile(r"^(?:add|put)\s+", re.IGNORECASE)

# A title longer than this is cut when a note is kept whole as one task.
WHOLE_NOTE_TITLE_LENGTH = 120


class VoiceSplitError(Exception):
    """Claude's answer could not be turned into tasks."""


class _SplitEntry(BaseModel):
    title: str
    said: str = ""
    notes: str = ""
    list: str = ""
    agent: bool = False
    board: str = ""
    when: str = ""
    project: str = ""


class _StickyEntry(BaseModel):
    text: str
    said: str = ""
    color: str = ""
    project: str = ""


class _SplitAnswer(BaseModel):
    tasks: list[_SplitEntry]
    sticky_notes: list[_StickyEntry] = []


class _RewriteAnswer(BaseModel):
    title: str
    notes: str = ""


def json_body(answer: str) -> str:
    """Claude's answer without a code fence around it, should it add one."""
    body = answer.strip()
    fenced = re.match(r"^```(?:json)?\s*(.*?)\s*```$", body, flags=re.DOTALL)
    return fenced.group(1) if fenced else body


def _find_span(text: str, said: str) -> str | None:
    """``said`` as it appears in ``text`` (ignoring case and spacing differences), or None when it does not."""
    said = said.strip()
    if not said:
        return None
    if said in text:
        return said
    pattern = r"\s+".join(re.escape(word) for word in said.split())
    match = re.search(pattern, text, flags=re.IGNORECASE)
    return match.group(0) if match else None


def _item_title(title: str) -> str:
    """An item for a list is just the thing ("Socks"), not the asking ("Add socks")."""
    thing = _LIST_ASK.sub("", title.strip()).strip() or title.strip()
    return thing[:1].upper() + thing[1:]


def parse_split_answer(text: str, answer: str) -> list[SplitTask]:
    """Claude's answer for the voice note ``text`` as tasks, then sticky notes; raises ``VoiceSplitError`` when it is
    not usable."""
    try:
        parsed = _SplitAnswer.model_validate(json.loads(json_body(answer)))
    except (json.JSONDecodeError, ValidationError) as error:
        raise VoiceSplitError(f"Claude's answer was not the expected JSON: {error}") from error
    tasks = [
        SplitTask(
            title=_item_title(entry.title) if entry.list.strip() else entry.title.strip(),
            said=_find_span(text, entry.said),
            notes=entry.notes.strip(),
            list_name=entry.list.strip() or None,
            for_agents=entry.agent,
            board=_BOARDS.get(entry.board.strip().lower(), "none"),
            when=entry.when.strip() or None,
            project=entry.project.strip() or None,
        )
        for entry in parsed.tasks
        if entry.title.strip()
    ]
    sticky_notes = [
        SplitTask(
            title=entry.text.strip(),
            said=_find_span(text, entry.said),
            notes="",
            is_sticky_note=True,
            color=_NOTE_COLORS.get(entry.color.strip().lower(), "yellow"),
            project=entry.project.strip() or None,
        )
        for entry in parsed.sticky_notes
        if entry.text.strip()
    ]
    return tasks + sticky_notes


def split_voice_note(text: str, projects: list[str] | None = None) -> list[SplitTask]:
    """The separate tasks and sticky notes in a voice note (empty when it holds neither), each with the project it
    was said to be for among ``projects`` (each a name, with any other words for it); raises ``VoiceSplitError``."""
    known = "; ".join(projects or []) or "home"
    prompt = f"The speaker's projects: {known}\n\nThe voice note:\n\n{text}"
    try:
        result = claude_p_completion(prompt, system=SPLIT_SYSTEM_PROMPT, model=SPLIT_MODEL)
    except (ClaudeCLIError, OSError) as error:
        raise VoiceSplitError(f"Claude could not be reached: {error}") from error
    logger.info("Split a voice note of {} characters (cost ${})", len(text), result.cost_usd)
    return parse_split_answer(text, result.text)


def parse_rewrite_answer(answer: str) -> SplitTask:
    """Claude's redone title and notes; raises ``VoiceSplitError`` when the answer is not usable."""
    try:
        parsed = _RewriteAnswer.model_validate(json.loads(json_body(answer)))
    except (json.JSONDecodeError, ValidationError) as error:
        raise VoiceSplitError(f"Claude's answer was not the expected JSON: {error}") from error
    if not parsed.title.strip():
        raise VoiceSplitError("Claude's answer had no title.")
    return SplitTask(title=parsed.title.strip(), said=None, notes=parsed.notes.strip())


def rewrite_from_correction(heard: str, said: str, title: str, notes: str) -> SplitTask:
    """A task's title and notes redone from what the owner actually said; raises ``VoiceSplitError``."""
    prompt = (
        f"What the speech model heard:\n{heard}\n\nWhat they actually said:\n{said}\n\n"
        f"The entry as it stands:\nTitle: {title}\nNotes: {notes or '(none)'}"
    )
    try:
        result = claude_p_completion(prompt, system=REWRITE_SYSTEM_PROMPT, model=SPLIT_MODEL)
    except (ClaudeCLIError, OSError) as error:
        raise VoiceSplitError(f"Claude could not be reached: {error}") from error
    logger.info("Redid a task from a correction of {} characters (cost ${})", len(said), result.cost_usd)
    return parse_rewrite_answer(result.text)


def whole_note_as_task(text: str) -> SplitTask:
    """The voice note kept whole as one task, for when it could not be split."""
    title = " ".join(text.split())
    if len(title) > WHOLE_NOTE_TITLE_LENGTH:
        title = title[: WHOLE_NOTE_TITLE_LENGTH - 3].rstrip() + "..."
    return SplitTask(title=title, said=None, notes="This voice note could not be split into separate tasks automatically.")
