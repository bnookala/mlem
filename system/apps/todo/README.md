# todo

mlem, your to-do list and sticky notes board: say tasks and notes out loud on your Mac; outside agents work through the tasks, asking you questions as they go, and add to and draw on the board.

A Flask app (supervisord program `todo`, port 8086) with one page, an HTTP API described at `/api/schema`, and an
MCP server at `/mcp`.

## Pieces

- `store.py`: the list in one SQLite file, `DATA_DIR/todo.sqlite3` (`data/.apps/todo/` unless `TODO_DATA_DIR` says
  otherwise): tasks, each task's activity thread, and the voice notes tasks came from. One lock makes a claim atomic.
  A version number moves on every write; `wait_for_change` is how the page and waiting agents long-poll.
- `runner.py`: the routes, and who the caller is (below).
- `mcp_server.py`: a stateless, JSON-only MCP server over streamable HTTP (initialize, ping, tools/list,
  tools/call; protocol versions 2025-11-25, 2025-06-18, 2025-03-26). Notifications and responses get 202, GET and
  DELETE get 405, and a tool that cannot do what it was asked answers an `isError` result.
- `voice.py`: splits a voice note into tasks with keyless Claude (`claude_p.py` is a verbatim copy of the
  use-ai-integration skill's script; keep it that way). Each task keeps the exact words it came from (`said`) when
  they can be found in the note.
- `board.py`: where sticky notes go on the board, so that no two ever overlap (below).
- `whiteboard.py`: the whiteboard in an agent's terms: what is drawn on it read back plainly, and what an agent draws
  made into tldraw's own records (below).
- `note_shortener.py`: shortens a sticky note with keyless Claude (Haiku) when the owner asks.
- `labels.py`: labels tasks with keyless Claude (Haiku), in a thread the app starts (below).
- `titles.py`: gives a long typed title a short one with keyless Claude (Haiku), in a thread the app starts (below).
- `notify.py`: phone alerts through ntfy, in a thread the app starts (below).
- `when.py`: reads when a task is for out of the words that say so ("tomorrow at 5", "by Friday"), and words a day and
  time back the way the owner says them (below).
- `calendar_sync.py`: tasks with a time of day on a Google Calendar of their own, "mlem", in a thread the app starts
  ("Dates and reminders" below).
- `links.py`: the link to each task, list, sticky note and project, and putting what one names on the owner's screen
  in Imbue Studio ("Links" below).
- `reminders.py`: the clock's part: reminders when their time comes, the morning summary, and agents woken when a task
  they waited for reaches its day, in a thread the app starts (below).
- `lists.py`: reads "add eggs to the shopping list", and decides with Claude (Haiku) who a new list is for, in a thread the app starts (below).
- `typed.py`: reads the add box's asks around a task: for an agent ("have an agent ..."), and for a board of its own
  (", add a whiteboard and stickies").
- `agent_keys.py`: outside agents' keys, which are the workspace's visiting-agent grants scoped to `todo`, minted,
  listed and revoked through `.venv/bin/agent-access`.
- `static/`: the page. It wears the workspace's theme (`docs/system/themeable-apps.md`): its stylesheet sits in a
  cascade layer and takes every colour from a workspace token with mlem's own as the fallback, so on the standard
  theme it looks as it always has; the colours no token names (status pills, labels, the warm wash) are mixed from
  the theme's own under any other theme. Buttons drawn as mlem's own controls (checkboxes, chips, the switch) carry
  `data-part="todo.control"`, which keeps a theme's look for plain buttons off them. The tabs go between Tasks,
  Stickies (`?view=notes`) and Whiteboard (`?view=whiteboard`, shown when the app offers tldraw's board). Stickies is
  a board drawn in plain DOM under one CSS transform: it moves as tldraw's whiteboard does (dragging with the right or
  middle button from anywhere, scrolling, or a finger on the bare board; the left button moves only notes), zooms
  with a pinch (Ctrl with the wheel) or its buttons, and remembers the view in `localStorage`. Pinned tasks and lists
  sit under Pinned at the top of the list, in the order pinned (the pin beside a task's name, or a right-click on its
  row, which opens a menu of what can be done to it). The gear in the header opens Settings: its sections
  (`SETTINGS_SECTIONS` in `app.js`: Agents, for outside agents' keys; Projects; Voice from your Mac) are listed down
  the side, each drawing itself when shown, so a new setting is a new entry there; a project's own settings
  (`PROJECT_SETTINGS_SECTIONS`) and a task's (`TASK_SETTINGS_SECTIONS`) open in the same window. A project's board
  settings are also at `GET` and `PATCH /api/settings` (`?project=<id>`).
- `frontend/`: the sticky notes board on tldraw's whiteboard (TypeScript and React), built into `static/board/`
  and `static/board-dev/` ("On tldraw's whiteboard" below).
- `mlem/`: mlem, the voice helper that runs in the menu bar of the owner's Mac (its own README says how). It is not
  part of the app's package: `install.sh` sets it up on the Mac from a setup command the page makes.
- `screenshots/`: pictures of the page for the published guide (the template's README), taken from a throwaway copy
  of the app filled with made-up projects (never the owner's own list), with Claude switched off and tldraw's board off,
  as a new copy starts.

## Projects

Every task, list, sticky note and drawing is in a project (`projects` in the store; `project_id` on tasks, notes and
board records). There is always a default project, named "home" until renamed, which cannot be deleted (409): a list
from before projects gets it the first time it opens, with everything that was there and the board settings the
owner had kept (`notes_on_whiteboard`, `agents_on_whiteboard`, `agents_on_stickies`, which are now each project's).
A project has a name, a colour (one of the note colours), an icon (`PROJECT_ICONS`, drawn by the page) or its first
letter, labels for finding it (travel, japan, cooking), and its say on agents: whether they may connect to it at all
(off: they see none of it), work on its tasks, work through its lists, read and draw on its whiteboard, and read and
change its sticky notes. Each task and list keeps its own switch; the project's say is what makes that switch count,
and turning a project's tasks or lists (or the project) off takes back what an agent holds there. `GET`, `POST
/api/projects`, `GET`, `PATCH`, `DELETE /api/projects/<id>`, and `POST /api/projects/<id>/purge`, which empties a
project for good (every task and list, its notes and its drawing) but keeps the project. `?project=<id>` on
`/api/tasks`, `/api/notes`, `/api/board/drawing` and `/api/settings` names a project (the default when left out, or
every project for the task list); `project_id` on what is added puts it there. Voice notes and the Mac's menu bar
land in the default project. Agents get only the projects they may connect to (MCP `list_projects`, and `project_id`
on `list_tasks`, `add_task`, `create_list`, `add_to_list` and the board tools; a task in a project closed to agents
is 403 to them).

`GET /api/search?q=` (owner only) finds projects (by name or label), tasks and lists (by title, the title as typed,
or notes), the labels on tasks, and sticky notes (by what they say, or said before being shortened), each hit saying
what it is and which project it is in, projects first, then labels, lists, tasks, notes; at most 30.

On the page: the chip beside the title names the project showing and opens the projects page (every project as a
card: switch to it, rename it in place, its labels, its colour and icon, its counts, its settings, and Delete, which
says what is still in it and that it cannot be undone; the default is marked and has no Delete). Switching keeps the
project in `localStorage` (`mlem-project`) and the address (`?project=<id>`; a `?task=<id>` link opens its task's
project), swaps the tasks and the project's own Stickies and Whiteboard, and says "Now in ..." with a pulse on the
chip. A project's settings (from its card, or Settings > Projects, where projects are renamed too): Agents (the five
switches), Stickies & Whiteboard (`notes_on_whiteboard`), and a danger zone with Purge (warning about what is still
open) and Delete. The add box carries a project dropdown: the project showing unless another is picked, in which case
what is typed goes there and a toast offers to go there. The search box beside the gear fills a dropdown as you type,
each hit marked Project, Task, List, Label or Note; picking one goes there (a project switches, a task or list opens in
its project, a label narrows the list, a note is shown on its board).

## Who is calling

Requests through the share gateway carry a verified `X-Imbue-Identity` header: the owner (`"owner": true`), or an
agent (`agent_id`, `agent_name`). A request with no header comes from inside the workspace and is the owner, unless
it sets `X-Agent-Name`, which makes it a local agent `local:<name>`. Agents get 403 on what only the owner does
(editing, deleting, replying, editing replies, correcting what was said) and on agent keys.

## A task's life

Agents leave a task alone until the owner hands it over: every task starts kept for the owner (typed, spoken, or
added by an agent, which may say `for_agents` only when the owner asked it to), and the owner turns "Agents can work
on this" on. Only then is it open to agents. Asking for an agent in the words hands it over at once: "have an agent
compare flights" in the add box (`typed.py`) or a voice note (the split's `agent`), the ask taken off the title.

open -> working (an agent claims it) -> waiting (the agent asks the owner) -> working (the owner replies) -> done
(the agent completes it). An agent may release a task back to open. The owner can mark a task done, reopen it, take
it back, or turn "Agents can work on this" off, which also takes it back. A claim is idempotent for its holder and a
409 for anyone else.

A working task whose holder says nothing for an hour goes back to open, with an "expired" entry on its thread. Every
word from the holder, and every reply from the owner, restarts the hour. A task waiting on the owner never expires.
Scheduled agents (for example one that runs every 15 minutes) depend on this.

`GET /api/work` (MCP `get_work`) answers what the calling agent should look at: tasks it holds or finished where the
owner has followed up since it last acted, then everything it holds, then open tasks it may claim. With `wait` it
holds the answer until a follow-up or a claimable task appears (at most 50 seconds).

## Following up

The owner's follow-ups are a reply, an edit to one of their replies (`PATCH /api/tasks/<id>/events/<event id>`; what
it said before is kept, and an `edited` entry lands on the thread), and a correction of what they said in the voice
note a task came from (`POST /api/tasks/<id>/said`: Claude redoes the title and notes from the corrected words, and a
`corrected` entry records them with the title and notes as they were). The agent that has the task, or that finished
it, sees each one through `get_work`; it may claim a task it finished again once the owner has followed up on it.

Any agent may comment on any task (`POST /api/tasks/<id>/comments`, MCP `comment_on_task`). A comment or an update
with `tag_owner` marks the task as mentioning the owner until they look at it (`POST /api/tasks/<id>/seen`, which the
page sends when the task is on screen) or reply.

## Labels

Every task gets one or two short labels for what kind of thing it is (Home, Errands, Money...). A labeller thread,
started with the app, waits on the list's version and asks Claude for labels for every task that has none
(`labels` is null), up to 25 at a time, telling it the labels already in use so it reuses them; a new label is
tidied to the spelling one already has. Adding a task never waits on it. A task whose voice note the owner corrects
gets fresh labels, unless the owner chose them. The owner sets labels through `PATCH /api/tasks/<id>` (`labels`, at
most 3 kept); Claude leaves those alone, and an empty list stays empty. Labels never move a task's `updated_at`:
they are sorting, not news for an agent. When Claude fails, the labeller tries again after a minute, doubling to an
hour. The page shows the list's labels above it to narrow the list to one, and each task's on its row and in its
detail.

## Short titles

A task typed (or added by an agent) as a long paragraph gets a short title. A titler thread, started with the app,
looks at every title it has not looked at yet (`title_checked` is 0): one of 60 characters or fewer is left as it is,
and a longer one goes to Claude (Haiku), up to 20 at a time, for an imperative line of at most 8 words in the
writer's words. What was typed stays on the task as `title_as_given`, which the page shows under the title ("As
typed") and agents read with the notes. A title the owner wrote or edited is never shortened, even while Claude works,
and an answer no shorter than the title is not used. A voice correction that redoes the title has it looked at afresh
(the earlier text as typed goes with the old title). A shorter title never moves the task's `updated_at`. When Claude
fails, the titler tries again after a minute, doubling to an hour.

## Phone alerts

When an agent asks the owner something, tags them on an update or comment, finishes a task, or gives one back, or a
reminder falls due ("Dates and reminders" above), the app sends an alert to the owner's ntfy topic (https://ntfy.sh), with the task's link ("Links" below).
Where alerts go is `ntfy.json` in the data folder, `{"server": "https://ntfy.sh", "topic": "mlem"}`, read on every
look, so a change applies at once; with no file or no topic, nothing is sent, and what happens meanwhile is not sent
later. The id of the last thread entry alerted on is kept in `ntfy_sent.json` beside it, so a restart repeats
nothing and the first run starts from now. A failed send is tried again after 30 seconds, doubling to half an hour,
and nothing after it goes first; only an alert ntfy refuses outright (a 400 or 413: too large, or malformed) is skipped,
so it never holds up the rest. An alert's title is cut to 200 characters and its text to 1,000, inside ntfy's limits.
Anyone who knows a topic's name on the public ntfy server can read it.

## Dates and reminders

A task or a list may be for a day (`due_date`, YYYY-MM-DD) and a time of day (`due_time`, HH:MM), both in the owner's
time zone: `TODO_TIMEZONE`, else `data/.state/user_timezone` (what Imbue Studio last reported), else
`/etc/timezone`, else UTC (`runner.owner_zone`; `GET /api/tasks` says it as `time_zone`, and the page reads every day
and time in it, whatever zone the screen is in). `due_kind` is `on` (it is for that day: agents are not offered it,
and cannot claim it, until the day or time comes, nor an item until its list's) or `by` (a deadline: agents may start
at once). A time of day is reminded of on the owner's phone `remind_minutes_before` it (0, at the time, unless the
owner picks another or none); `remind_at` is that moment and `reminded_at` the moment it last went for, so moving the
time sends it again, while a time set in the past sends nothing late. A day with no time goes in the morning summary.

`when.py` reads the words: "tomorrow at 5" (an hour of 1 to 7 is afternoon or evening, 8 to 11 morning, unless am, pm
or a part of the day says), "by Friday", "before Friday 5pm", "on the 1st", "Nov 20", "11/20", "2026-12-01", "next
Tuesday at noon", "tonight", "in 2 hours", "in a week", "this weekend", "remind me to ... ". A time on its own is the
next time it comes round. Only words that plainly say a time are read: a bare number needs "at", a colon or am/pm; a
short day name needs "on", "by", "this" or "next"; a whole one on its own is read at the end of the words or before a
time ("the Friday game" is not); a date with slashes needs one of those or a year or to end the words; "every Monday"
is left alone. The add box reads what is typed (`POST /api/quick-add`), keeping it whole in `title_as_given`, unless
`keep_words` says not to; while typing, `GET /api/when?text=` shows what would be read (the chip by the words, whose
× keeps them). `POST /api/tasks` takes `when` in words (400 for words it cannot read) or `due_date` and `due_time`;
`PATCH` changes any of the four (an empty `due_date` takes the date away; `remind_minutes_before` -1 turns the
reminder off), or takes `when` in words (409 for words it cannot read): a task with no date has a When box for words,
showing what it read as they are typed (`GET /api/when?words=1&text=`), beside a day picker. A voice note's split gives each task's words for when (`when` in Claude's answer), read as of when
the note was said; words it cannot read go in the task's notes. Agents' `add_task` takes `when` too.

A task or a list moves to another project with `project_id` (from its right-click menu, or the project button in its
details): a list takes its items, and its board's notes and drawing go with it; an item moves only with its list. A
voice note's split is told the projects (their names and labels) and gives each entry the project said for it, matched
by name, short code or label; one said for a project there is none of goes in the default project, its notes saying so.

The page puts open tasks with a day under Overdue, Today and Upcoming (soonest first, each shown only with something
in it), above Open; a row shows its day (and a bell when a reminder is still to go), and a task's details have a When
row: on or by, the day, the time, the reminder, and Clear.

`reminders.py` runs in a thread: when a reminder falls due it writes a `reminder` entry on the task's thread (from
mlem, saying the day and time), which the phone alerter sends ("Reminder: Call mom"). At 8:00 in the owner's zone,
or as soon after as the app is up until noon, it sends one summary of what is for today (timed first) and what is
overdue, nothing on a day with neither; the day it last went is kept in `summary_sent.json`. When a task agents waited
for reaches its day, it moves the list's version, so an agent waiting for work looks again. It sleeps until the next
moment the clock matters or the list changes, never longer than a minute.

`calendar_sync.py` puts every task (and list) with a time of day on a Google Calendar of its own, "mlem", which shows
on top of the owner's in Google Calendar: one event per task, at its time for half an hour in the owner's zone,
showing as free, titled "Due: ..." for a deadline and "Done: ..." once done (an item's title names its list), with its
project, notes and a link back to it, and no reminder of the calendar's own (mlem sends the reminder). A day with no
time stays off the calendar. It is one way: an event changed in Google Calendar is written over when its task next
changes, an event deleted there is written again, and a calendar deleted there is made again. Requests go through the
workspace's connection gateway (`LATCHKEY_GATEWAY`), signed with the owner's connected Google account. Settings >
Calendar (`GET` and `PATCH /api/calendar`, owner only) turns it on, which makes the calendar (or takes the owner's
calendar of that name) and fills it at once; off leaves it as it is. `calendar.json` in the data folder keeps whether
it is on, the calendar's id, and the data folder it was turned on for: a copy of the data anywhere else (a preview, a
test) syncs nothing. The store's `calendar_events` keeps each task's event id, a fingerprint of what it last said
(only what changed is written), and its link (`calendar_link` on the task; its details link to it). After each change
to the list, and every five minutes, a thread brings the calendar in step; a failed request is tried again after 30
seconds, doubling to half an hour, and Settings shows the problem.

## Lists

A list (`kind` list) is a row of its own whose items are tasks of their own (`list_id` names the list, `position`
orders them), each with its thread, claim, questions and result; the list's `notes` are the owner's instructions for
how agents work through it, which an item's detail carries as `on_list`. A list is never claimed, and is not in
`available`; its status reads from its items (waiting while one waits on the owner, working while an agent has one,
done once every item is, open again when one is not or a new one is added). An agent finishing the last item writes a
`result` on the list in its name, which is the one alert for the whole list: an item's own result alerts nobody.
Whether agents may work on a list applies to every item (turning it off takes back any an agent holds). One the
owner makes starts kept for them, and the list decider thread (`lists.py`) asks Claude (Haiku) whether its wording asks
for an agent, keeping the reason in `agents_reason`; the owner's own switch always wins.
An agent's list (`POST /api/tasks` with `kind` list, or the MCP `create_list`) says for itself, defaulting to kept for
the owner, and names the task it was made for (`made_for_task_id`). `POST /api/quick-add` is the add box: "add eggs
and milk to the shopping list" adds each item to the list that name means (`list_name_key`: "the Shopping List" is
"shopping"; an open list before a done one), making it when there is none; any other text is a task. A voice note
does the same through the split's `list` field. Items carry an empty label list, so Claude labels only the list.
`PATCH` with `kind` turns a task nobody holds into a list, or a list into a task whose items stay as tasks.

## What blocks what

Any task, list or list item may wait on any other, in any project (`dependencies`: `blocker_id` blocks `blocked_id`):
`POST /api/tasks/<id>/blockers` with `blocker_id`, `DELETE /api/tasks/<id>/blockers/<blocker id>`, owner only. Each
task carries `blocked_by` and `blocking` (a summary of each task at the other end: its code, title, kind, status,
project and colour), `waiting_on` (its blockers not done yet), `is_blocked` (it, or for an item its list, still waits)
and `in_circle`. A list is done once its items are, so an item leads into its list; a dependency that closes a circle
(the blocker already waits on this, directly or through others) is kept, and every task on the circle says
`in_circle`, since none of them can start until a link is removed. Only waiting on itself, and the same dependency
twice, are refused. Agents are not offered a blocked task (`available` leaves it out) and cannot claim it until what
it waits on is done.

Every task, list and item has a number in its project, handed out by a trigger when it is made or moved there
(`projects.last_number`; never reused), and a `code`: the project's short code and that number (`MOHO-8`). It may have
a colour of its own from the sticky notes' palette (`color`, empty for its project's); `shown_color` is the one it is
drawn in.

The page shows "Blocked by" and "Blocking" on every task, list and item, each with a box that offers tasks as a name
or code is typed (this project's first, then other projects'), saying "Makes a circle" where one would; an item on
its list says what blocks it and what it blocks. The project's graph (the button beside the tabs, or
`/open/graph/<project id>`, which a project carries as `graph_link`) draws it on tldraw (`frontend/src/graph.tsx`):
each card in its colour with its symbol (circle a task, square a list, diamond an item) and code, laid out by
`graphLayout.ts` in rows (or columns) with lines that turn at right angles in the gaps and never cross a card; a line
closing a circle goes back round the outside, in red. Cards cannot be moved; right-click opens a card or copies its
link, and unfolds a list to show its linked items; an arrow drawn from one card to another adds a dependency. How a
project's graph is drawn is kept with the project (`graph_direction`, `graph_hide_unlinked`, `graph_open_lists`).

## Voice notes

`POST /api/voice-notes` keeps the note as sent, then splits it. The note records how that went: `split`, `empty`
(nothing to do was heard), or `failed`, in which case the whole note becomes one task so nothing said is lost. The
page shows each voice task's words in the note and the full note as it arrived.

A note that carries a `client_ref` the same caller already sent (mlem sending again after losing the answer) is not
added twice: the app answers the kept note and the tasks it became, waiting for its split if the first sending is
still splitting it.

## Sticky notes

The Stickies tab is a board of notes, every one the same size (`NOTE_WIDTH` by `NOTE_HEIGHT`, kept `GAP`
apart), so no two ever overlap: a note added with no place asked for takes the first free slot of a 4-wide grid,
reading left to right and top to bottom; a note dropped or added somewhere lands on the free spot nearest there
(`board.py`, and the same rule in the page, which shows where a dragged note will land). The store applies it under
its lock, so voice notes, the menu bar and the page never put two notes on one spot.

- `GET /api/notes` (owner only, long-polls like `/api/tasks`; `?project=<id>` for a project's board, the default
  project's when left out), `POST /api/notes` (anyone: the owner, mlem's menu bar naming its Mac as `device`, or an
  agent; `project_id` for a project's board), `PATCH` and `DELETE /api/notes/<id>` (owner only).
- A voice note that asks for a note ("sticky note: ...", "make a note that ...", "note to self ...") becomes a sticky
  note instead of a task, with the words it came from (`said`) and its voice note, which the note links to.
- Every note has a `color`, one of `NOTE_COLORS` (yellow, orange, red, pink, purple, blue, green, grey; yellow unless
  given another). On both boards a dot of every colour in a note's foot opens the palette in the foot's place; a
  bigger palette is always open on the board's left edge (the page's `#note-palette` on Stickies, where a pick is the
  next note's colour and the colour of the note being written; tldraw's `InFrontOfTheCanvas` on the whiteboard, under
  its menus, where a pick also colours the notes selected); the whiteboard's style panel offers the same colours for
  the notes selected and, with the note tool picked, for the next note. The Mac's menu has the colours as a small grid
  beside its note box (`mlem/mlem.py`). A new note takes the colour last picked on that device (`mlem-next-note-color` in localStorage, shared by both
  boards). A voice note that names a colour ("a pink sticky note saying call mum") gives the note that colour (the
  split's `color`, other words for one mapped to the nearest). The colours are `--note-*` in the page's stylesheet:
  mlem's own on the standard theme, a tint of each hue over the theme's surface under any other.

### A task's own board

A task or a list can have a board of its own (`board`: whiteboard, stickies, or both; none at first), apart from the
shared one: its notes carry its `task_id` (`GET /api/notes?task=<id>`, `POST /api/notes` with `task_id`) and its
drawing is kept apart (`?task=<id>` on `/api/board/drawing`); both go when the task is deleted, and stay when its
board is hidden (`board` none) to come back with it. The no-overlap rule holds within each board. Ending what is typed
or said with an ask gives it one (", add a whiteboard", ", add whiteboard and stickies"; the split's `board`), as do
the task's details (+ Stickies and + Board, each gone once added) and a right-click on its row. The gear beside
a task's name (or at the top of its board) opens its own settings: whether agents may work on it, read and change its
sticky notes, and read and draw on its whiteboard (`agents_on_stickies`, `agents_on_whiteboard`, on at first),
whether its whiteboard shows its notes (`notes_on_whiteboard`), and a danger zone that removes its stickies or its
whiteboard for good (`DELETE /api/tasks/<id>/board/<part>`; removing the last part takes notes and drawing both).
Deleting a task with a board says the board goes too. Opened, the board shows in place of the tasks with the way
back to the task, and Stickies or Whiteboard at its top when it has both; the page keeps one board state per board
(`newBoard` in `app.js`), the shared board's whiteboard kept loaded behind while a task's shows, a task's let go once
left. The tldraw board can be mounted more than once (`taskId` in its mount options), each with its own hooks.
- A note whose words run past its bottom edge offers Shorten: `POST /api/notes/<id>/shorten` asks Haiku for a
  version that fits, keeping what it said before as `original_text` (shown under Original, and put back with
  `PATCH {"restore_original": true}`). Claude's wording is dropped if the owner changed the note meanwhile.

### On tldraw's whiteboard

The notes can instead be drawn on [tldraw](https://tldraw.dev)'s whiteboard, which also draws, writes, ties notes
together with arrows, and holds shapes and pictures. Its board is built from `frontend/` (an npm workspace member;
`cd system && npm run build` builds every frontend) into `static/board/` and `static/board-dev/`, both left out of
saved files. The Stickies and Whiteboard tabs go between the two; the whiteboard is loaded once, behind mlem's own
board when that shows, and both keep the same view, so a switch, or a click on a note on Stickies (which opens it to
write in on the whiteboard), shows the other at once with every note where it was on screen. Settings can keep the
shared whiteboard to what is drawn on it (`notes_on_whiteboard`): its notes are then taken off it (never out of mlem),
and a click on a note on Stickies writes in it there. Settings can also close the shared board's sticky notes or its
whiteboard to agents (`agents_on_stickies`, `agents_on_whiteboard`): agents then get no notes (and cannot add one,
though the owner's Mac's note box still can) or no drawing. `GET /api/board/setup` tells the page which board to
draw:

- A tldraw licence key saved in `data/.apps/todo/tldraw_license_key` draws tldraw's production build
  (`static/board/`) under that key.
- Without one, an app started with `TODO_TLDRAW_DEV=1` draws tldraw's development build (`static/board-dev/`), keyless;
  only an app started that way serves that build at all. Otherwise it draws mlem's own board.
- Which of these a workspace gets is its owner's call: a key saved as above, or `environment=TODO_TLDRAW_DEV="1"` in
  the program's own `system/supervisord.conf.d/todo.conf`, or neither (mlem's own board). tldraw is under its own
  licence, not mlem's (`LICENSE`): it lets a keyless build run only in development, and a deployment used day to day
  on a cloud host reads as production; a key, from tldraw's free hobby licence or a paid one, settles it.

On tldraw's board each note is still mlem's (`/api/notes`), drawn as an `mlem-note` shape named `shape:note-<id>`:
writing on one, moving it (it lands on the nearest free spot, a dashed outline showing where while it is dragged),
deleting it, pasting a copy, and undoing any of those go to mlem. Notes stay unrotated, one size, and straight on the
page (never inside a frame or group), which is what keeps the no-overlap rule simple. Everything else on the board is
kept as tldraw's own records with the tldraw schema they were saved under (`GET` and `POST /api/board/drawing`, owner
only; `since` gives only what changed); deleting a note unties the arrows drawn to it.

### Outside agents on the board

The MCP server offers the board to outside agents: `get_board` reads every note (id, words, colour, place, who added it), the
size every note takes, and everything drawn around them in plain terms (each shape's id, kind, place, size, words,
colour, and for an arrow the note or shape at each end); `add_sticky_note`, `edit_sticky_note` (both take a note's
`color`) and `delete_sticky_note` change the notes under the same no-overlap rule; `draw_on_whiteboard` draws shapes (tldraw's geo
kinds), text, frames and arrows tied to notes or shapes (all or nothing); `erase_from_whiteboard` takes drawn shapes
away with what is inside a frame and the arrows' ties to them. The page follows every change live. `whiteboard.py`
makes what an agent draws in the form tldraw 5.6.0 writes (`testdata/tldraw_records.json` holds records the real board
wrote, which `whiteboard_test.py` holds the agent's to), marks it with the agent's name in `meta.addedBy`, and gives it
an index below the notes', so a frame drawn around notes lies under them. A tldraw upgrade means taking those records
again: a test fails until `TLDRAW_VERSION` matches the board's tldraw. Every board tool takes `task_id` to work on a
task's own board instead, and `add_task` takes `board`. A board's sticky notes or whiteboard closed to agents is
left out of `get_board` (its `shown` says what is in it) and refused by the tools that change it.

Every shape keeps who drew it and who last changed it, in `meta.drawnBy` and `meta.changedBy` (`{key, name, kind}`:
the owner, a person let in through the sharing link, or an agent). The store stamps them on every save from who saved
(`whiteboard.with_authors`): a new shape is the saver's, a changed one keeps who drew it and takes the saver as who
last changed it, and an unchanged one keeps both; names a page or an agent sends are never taken. `get_board` gives
them by name as `drawn_by` and `changed_by`; a shape from before mlem kept names reads as the owner's, or as the agent's
named in its `addedBy`. Pictures a program in the workspace puts up for an agent (`/api/board/pictures` with
`placed_for`, which etch sends with a conversation agent's screenshots) are that agent's.

## Links

Every task, list, sticky note and project carries its link (`link`): the app's address on the workspace's share
domain plus `/open/task/<id>`, `/open/list/<id>`, `/open/note/<id>` or `/open/project/<id>`, and a project's graph
`graph_link`, `/open/graph/<id>` (null while the
workspace has never been shared, as no address reaches it then). Whatever adds something answers with it: the page's
add box, `POST /api/tasks`, `/api/notes`, `/api/projects`, a voice note's tasks and notes, and agents' MCP tools
(whose instructions say to give the owner the link). Phone alerts and calendar events carry the task's link too.

`/open/<kind>/<id>` serves the page, which opens on what it names and marks it: a task or list opens in its project
with its row glowing (an item on a list, its list's row), a sticky note's board opens with the note in the middle
and glowing, a project shows with its chip flashing. The page then takes its own address for it (`/?task=<id>`,
`/?note=<id>`, `/?project=<id>`). Clicked inside Imbue Studio, the workspace opens a link in mlem's window there (it
routes its apps' addresses to their windows). Opened in a browser on a computer, the page first asks `POST /api/show`
to put it on the owner's screen in Imbue Studio; when a Studio window shows the workspace, mlem's window there is
pointed at it (or one opened, through the workspace's `workspace-layout show`, on the screen seen last) and the
browser is asked to switch to Studio (`imbue-studio://`), with "Show it here instead" on the page. Before that, when
mlem's Mac app (below) is open on one of the owner's Macs, the browser hands the link to it instead
(`mlem://open/<kind>/<id>`). With neither to show it, inside Studio or the Mac app, or on a phone or tablet, the page
shows it itself. `POST /api/show` is for the owner and their voice helper, and a copy of the data (a preview, a test)
never shows anything.

On the page, a task's or list's details have a link button beside the pin, the right-click menu has Copy link, each
project's card has one, and so does each sticky note on the Stickies board (on hover).

## mlem's Mac app

`mlem/mac-app/` is mlem's own app for the Mac (`~/Applications/mlem.app`): the list in a window of its own, in the
Dock, with its own menus, and the app that `mlem://open/<kind>/<id>` links open in (it takes a link to the list
itself too, from Go, Open Link). It is Swift (AppKit and a WebKit view), made on the Mac by `mac-app/build.sh`, which
the voice helper runs whenever the files in `mac-app/` change (it needs Apple's command line developer tools; what
the last try said is in `mac-app/build.log`). The app restarts into a newer copy of itself while it is in the
background.

The window shows the list's own page, served to it from the Mac by the app (`http://127.0.0.1:58086`, another port
when that one is taken): each request goes on to the list with the key of the voice helper on that Mac and the
`X-Mlem-Mac-App` header, so the window needs no sign-in (the owner's account signs in through Google, which refuses
sign-ins inside an app). Only the window's own requests are served (its address, and no request from another site's
page). That key acts as the owner only once the owner connected the Mac: Settings, mlem for Mac, Get a code
(`POST /api/mac/codes`: owner only; eight letters, once, for 15 minutes), typed into the app
(`POST /api/mac/connect`). A request with the key and without the header (the voice helper itself) stays an agent's.
The app asks `GET /api/mac/status` every minute, which tells it when it was disconnected and tells the list it is open
(`GET /api/macs`: seen within 150 seconds); `DELETE /api/macs/<agent_id>` disconnects one. On the page, the app puts
`window.mlemMac` (copying goes through it to the Mac's clipboard), and the page then hands no link elsewhere.

In the app, a mic sits between Task/List and the add box. A click asks the voice helper on that Mac to listen (or to
stop), as its shortcut does, over the Mac's distributed notifications (`local.mlem.listen`, carrying the project picked
beside the box); the helper says each change of what it is doing (`local.mlem.voice-state`, also its answer to
`local.mlem.voice-ping`), which the app passes to the page (`window.mlemVoiceState`): red while listening, pulsing
while writing down and adding. With no answer to a click, the page says the helper is not running. The helper sends
the picked project with the voice note (`project_id`), where what names no project goes. In the app, Settings (its
menu's Settings…, ⌘,) open on Voice from your Mac, which there has "Stop listening after a pause of": the choice goes
to the helper (`local.mlem.set-pause`), which keeps it in its `settings.json` and uses it from the next recording, and
comes back with each state (`pause`).

## Voice helpers

mlem reports what it is doing (`POST /api/voice-helpers/report`: starting, loading, ready, listening, transcribing,
sending, problem, stopped) on each change and at least every 5 minutes; `GET /api/voice-helpers` lists the latest
report of each helper. The page's header shows it (one quiet for over 7 minutes is shown as not running), and opens
Settings on Voice from your Mac: each helper, recent voice notes, and a button that makes mlem's setup command with a
one-time code.

## etch

etch (`system/apps/etch`) is the design-chat app whose projects are mlem's projects (the same ids). mlem gives it:

- **Where a task came from.** Tasks, lists and items carry `origin` (`{app, label, link, quote}`: the etch message,
  with an http(s) link back) and `canvas_ref` (`{shape_ids, frame_id, frame_name, board_task_id}`: what on the
  whiteboard it was made from), through POST /api/tasks, the list routes, PATCH (null clears) and MCP add_task /
  create_list / add_to_list. A task's details show "Came from" (the link, the quote), "On the canvas" (the project's
  whiteboard, or a task's own board, brought to those shapes) and Open in etch; rows show "from etch" (`etch.py`,
  `store.py`).
- **Open in etch** on every project card, a project's page (first in its settings window) and the header chip's
  right-click menu: etch's address beside mlem's (its label from `data/.state/apps.toml`, read per request; GET
  /api/etch), with `?project=<id>`. Projects also carry `etch_link`.
- **Speech to text on the owner's Mac** (`transcriptions.py`): POST /api/transcriptions takes a 16 kHz mono 16-bit WAV
  and GET /api/transcriptions/<id>?wait= answers its words; mlem on the Mac (helper 16+) long-polls
  /api/voice-helpers/transcriptions/next, fetches the WAV, writes it down with its speech model and answers. Unclaimed
  for 2 minutes it fails; the WAVs sit in `DATA_DIR/.nobackup/transcriptions` for a day; the jobs are in memory.
- **What the project's designs look like now** (`screens.py`): PUT/GET/DELETE /api/projects/<id>/screens[/<key>]
  keeps each design's stage, link and screenshots (PNG files under `DATA_DIR/screens/<project>/`, shrunk to 2000 px),
  shown on the project's page.
- **Pictures on the whiteboard** (`whiteboard.picture_frame`): POST /api/board/pictures puts PNGs in a new frame (in a
  row, captions under them) below or beside a named frame, replacing a frame of the same name, as tldraw's own image
  and asset records (held to real ones in `testdata/tldraw_records.json`). Shapes an agent draws inside a frame drawn
  in the same call become that frame's.

## What it keeps

Everything in the store is the owner's own record and grows at the pace they use the list; deleting a task deletes
its thread. The one thing the owner cannot clear is a voice note no task or sticky note points at (nothing to do was
heard, or what it became was deleted): those are let go 90 days after they arrived, when the next note comes in. Each voice helper
keeps one row, its latest report.

## Tests

`uv run --no-sync pytest` from `system/apps/todo` (the app is a project of its own, with its own venv). The tests use temporary stores and a stand-in for
`agent-access`, so they never touch the live list or mint a real key. `voice_test.py` reads real Claude answers
saved in `src/todo/testdata/`; a few tests there and in `labels_test.py` and `note_shortener_test.py`, marked `real_claude`, ask Claude for real. `test_todo_page.py` drives the
page in a browser (marked `browser`) and needs the shell's built modules (`cd system && npm ci && npm run build`).
`mlem/mlem_test.py` checks mlem's logic that needs no Mac parts (settings, the hotkey, telling speech from silence,
recordings, retries, joining, the outbox, reporting) against the real app behind a stand-in share gateway; mlem's
Mac parts (the menu bar, the microphone, MLX) are only exercised on a Mac.
