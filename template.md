---
title: "mlem"
description: "Your to-do list, sticky notes and whiteboard: say tasks out loud on your Mac, and hand them to agents who work through them and ask you questions as they go."
thumbnail: "template.svg"
version: v1
format: v2
---

# mlem

This file is the manifest for the **mlem** template (slug:
`mlem`). It is the one document a future agent reads to understand,
present, and adapt this template. If you are an agent in a workspace that was
created from this template, this file is your script: read all of it, then
follow "How to adapt it" below.

## What it is

Your to-do list, sticky notes and whiteboard: say tasks out loud on your Mac, and hand them to agents who work through them and ask you questions as they go.

mlem is a to-do app for one person and the agents who help them. Tasks go in typed into the add box ("call the
plumber tomorrow at 5" gets a day and a time) or spoken on the owner's Mac, where Claude splits what was said into
separate tasks. It holds lists whose items are tasks, projects (a default one named "home", plus any the owner makes),
dates with reminders on the phone and an 8 AM summary, a sticky notes board where notes never overlap, a whiteboard
(tldraw's, off until the adopter turns it on), a link to every task, list, note and project, and a graph per project
of which tasks block which. Agents take a task only once the owner turns on "Agents can work on this" for it (or types
"have an agent ..."): a background helper in the workspace then works it, asks the owner questions on the task as it
goes, and says what it did when it finishes. Outside agents (Claude Code elsewhere, any MCP client) can connect with a
key from Settings > Agents. While it runs the owner sees one window, mlem: Tasks and Stickies tabs (and Whiteboard,
once turned on), a project chip beside the title, a search box, and a gear that opens Settings. It ships with no data:
a new copy starts with an empty "home" project.

## How it works

The snapshot includes these paths (each is a repo-root-relative path copied
from the original agent onto a clean default-workspace-template base):

- `system/apps/todo`
- `system/supervisord.conf.d/todo.conf`
- `.agents/skills/mlem-tasks`
- `.claude/agents/mlem-task-worker.md`
- `system/supervisord.conf.d/mlem_tasks_wake.conf`
- `system/routines/mlem-tasks.toml`
- `system/package.json`
- `system/package-lock.json`
- `.gitignore`
- `uv.lock`

What each path is:

- `system/apps/todo` -- the mlem app (internal name `todo`, display name mlem). A Flask app with one page, an HTTP API
  described at `/api/schema`, and an MCP server at `/mcp`. Everything it keeps is in `data/.apps/todo/`: one SQLite
  file (`todo.sqlite3`) and a few small settings files beside it (`ntfy.json`, `calendar.json`,
  `tldraw_license_key`). Inside it: `frontend/` is the tldraw whiteboard (TypeScript and React), which the workspace's
  `npm run build` (in `system/`) builds into `src/todo/static/board/` (the build that runs under a tldraw licence key)
  and `src/todo/static/board-dev/` (tldraw's development build); `mlem/` is the voice helper that runs in the menu bar
  of the owner's Mac (not in the workspace), and `mlem/mac-app/` the Swift Mac app that helper builds on the Mac;
  `LICENSE` is the MIT licence for mlem's own code, with what it does not cover. The app's own `README.md` documents
  every part.
- `system/supervisord.conf.d/todo.conf` -- the supervisord program `todo`: it syncs the app's own venv, registers the
  app with `forward_port.py` from its `app.toml` at `http://localhost:8086`, and runs it. `app.toml` sets
  `stop_when_no_windows = false`, so it keeps running for agents and the Mac helper with no window open. Its comment
  says how to turn on tldraw's whiteboard.
- `.agents/skills/mlem-tasks` -- the skill the background helper runs (on Sonnet 5.5): it answers the owner's replies,
  carries on with tasks it holds, claims open ones, does the simple ones itself and hands complex ones to
  `mlem-task-worker`. Its `python/` is the root uv workspace member `mlem-tasks-skill`: `check_and_wake.py` (the free
  check the routine runs first), `wake_on_change.py` (the watcher, console script `mlem-tasks-wake`) and `mlem_api.py`
  (every call to mlem). With no joined outside-agent config it calls mlem at `http://localhost:8086` as the local
  agent "workspace agent" (`X-Agent-Name`), so it needs no setup.
- `.claude/agents/mlem-task-worker.md` -- the Claude Code agent (Opus 5.5, high effort) the skill hands one complex
  task to.
- `system/supervisord.conf.d/mlem_tasks_wake.conf` -- the supervisord program `mlem_tasks_wake`: keeps a request open
  on mlem and starts the helper's routine within seconds of news (a task agents may take, or the owner's reply).
- `system/routines/mlem-tasks.toml` -- the routine "Work the mlem list": every 15 minutes as a backstop, it runs the
  free check and starts the skill in a chat only when there is something to do.
- `system/package.json`, `system/package-lock.json` -- add `apps/todo/frontend` to the workspace's npm workspaces, so
  the board's packages (`tldraw` and `@tldraw/assets` 5.6.0) install with `npm ci` and the board builds with every
  other frontend.
- `.gitignore` -- ignores the two built board folders.
- `uv.lock` -- the root lock, with the `mlem-tasks-skill` member added.

At runtime: `todo` serves the page, the API and the MCP server on port 8086. Inside the app, threads send reminders and
the morning summary, phone alerts through ntfy, and the Google Calendar sync (through the workspace's latchkey gateway,
`LATCHKEY_GATEWAY`), and label and shorten titles with keyless Claude (`src/todo/claude_p.py`). Outside agents and the
Mac helper reach mlem through the workspace's share gateway when sharing is on, each with its own key (a visiting-agent
grant scoped to `todo`, minted through `.venv/bin/agent-access`). Links put what they name on the owner's screen
through `workspace-layout`. `mlem_tasks_wake` and the `mlem-tasks` routine start the helper, which works the list
through the same HTTP API. mlem's hooks for etch (the owner's design-chat app, not included) stay in the code and hide
themselves when the workspace has no etch.

## Recipe

This template is version `v1`. It is not a fork of the
workspace it came from -- it is DERIVED from it by a recipe: include these
paths, leave these out, apply these published-version rules. An update re-runs
the recipe against the current workspace and publishes the result as the next
version, so anything excluded stays excluded even though it still exists in the
source workspace.

The recipe is machine-read, so it lives in the sibling
[`template.toml`](template.toml) -- its `[recipe]` table -- along with
the structured requirements and the environment this template needs
installed. That file is authoritative for all of it; this one holds the prose.

## Requirements

Everything the adopting agent must deal with before this template is really
theirs. Two kinds of entry, handled at different times:

- **Activation** -- what must be SET UP before anything runs, in the
  machine-readable `requires_` forms below. The adopting agent acts on these
  ITSELF, first, before asking anything.
- **Adaptation** -- what must be DECIDED or REWIRED, in prose. Worked through
  interactively with the user, after activation.


**Activation:**

- requires_permission: google-calendar-api / google-calendar-read-calendar-list (only for the optional Google Calendar sync, off until the owner turns it on in Settings > Calendar: finds the "mlem" calendar mlem made)
- requires_permission: google-calendar-api / google-calendar-write-calendars (only for the calendar sync: makes mlem's own calendar, "mlem")
- requires_permission: google-calendar-api / google-calendar-write-events (only for the calendar sync: writes, moves and removes one event per task with a time of day)
- requires_llm: keyless -- `claude -p` on the owner's Claude subscription (`src/todo/claude_p.py`, the use-ai-integration script) splits voice notes into tasks, gives long titles short ones, labels tasks, decides who a new list is for and shortens sticky notes (mostly Haiku); the background helper's routine runs chats on Sonnet 5.5 (the mlem-tasks skill) and Opus 5.5 (the mlem-task-worker agent). Needs a signed-in Claude account in the workspace; an adopter on the keyed path switches `claude_p.py` per use-ai-integration.

**Adaptation:**

- **tldraw's whiteboard is off.** The published copy runs mlem's own Stickies board and hides the Whiteboard tab.
  Ask the owner whether they want the whiteboard and how: a tldraw licence key (free hobby or paid, from
  https://tldraw.dev) saved in `data/.apps/todo/tldraw_license_key`, or the line `environment=TODO_TLDRAW_DEV="1"`
  added to `system/supervisord.conf.d/todo.conf` (tldraw's development build, which tldraw's licence allows for
  development only). Restart mlem after either. Leaving it off is fine.
- **Phone alerts are off, and have no settings screen.** With no `data/.apps/todo/ntfy.json`, nothing is sent. If the
  owner wants alerts, have them install the ntfy app and subscribe to a topic name nobody could guess, then write
  `{"server": "https://ntfy.sh", "topic": "<that name>"}` to that file (read on every alert, no restart). Anyone who
  knows a public ntfy topic can read it.
- **Voice from the Mac and the Mac app need a hand to set up.** Optional. They need workspace sharing on (the Mac
  reaches mlem over the share address), an Apple Silicon Mac on macOS 14 or newer, and mlem's Mac folder on the Mac:
  copy `system/apps/todo/mlem/` to `~/mlem` on the owner's Mac (the file-sharing skill), with `settings.json` made
  from `settings.example.json` (`todo_origin`: mlem's share address; `auth_origin`: the workspace's sign-in address).
  Then the owner creates the setup command in Settings > Voice from your Mac and pastes it into Apple's Terminal (some
  other terminals cannot get microphone permission). It downloads a speech model (about 1.6 GB, once). The Mac app
  needs Xcode's command line tools and is connected with a one-time code from Settings > mlem for Mac. A newer copy
  of the helper reaches the Mac only when the agent copies the folder there again. Both are tested on one Mac only.
- **Outside agents need sharing on.** Keys from Settings > Agents work only while the workspace is shared.
- **etch is not included.** mlem's hooks for the owner's design-chat app stay in the code and hide themselves; nothing
  to do unless etch is added later.

## Environment

What this template needs INSTALLED, beyond what the template already has.
Declared in `template.toml`'s `[environment]` table; an adopting agent
converges it at ITS OWN pinned apt snapshot timestamp, so package versions come
out consistent with the rest of that agent's environment rather than frozen to
whatever this publisher happened to have.

Nothing extra -- runs on the stock workspace environment.

## How to adapt it

Instructions for the NEXT agent -- the one adapting this template into a
new agent. This is the `use-template` skill's template path; in short:

1. Read this entire file first, especially "Requirements" below. It holds two
   kinds of entry and they are handled at different times: the machine-readable
   `requires_` lines are ACTIVATION (set them up before anything runs), and
   the prose bullets are ADAPTATION (decide or rewire them afterwards).
2. Present the template to the user in plain, non-technical language: what
   it is, what it does, and what it needs from them (name the activation
   requirements).
3. Ask whether they want to use the same connectors (e.g. their own Slack).
   If YES: ACTIVATE FIRST -- initiate every `requires_permission` line NOW
   via a latchkey permission request (see the `connect-external-service` skill; the request
   opens the approval/login flow in the Imbue Studio app), wire up any
   `requires_secret` values, start the services, and get the app showing
   THE USER'S OWN DATA. Done for a data-backed app means the user can open it
   and see their own data -- NOT that a service starts or an endpoint returns
   200. Then tell them it is live and to take a look.
4. Only AFTER that (or immediately, if they chose different connectors -- the
   swap is then the first adaptation) ask: "How do you want to adapt it?"
5. Work through each requirement interactively, one at a time. Translate each
   into plain language, ask for a decision only when you genuinely need one,
   and resolve the obvious ones yourself.
6. When done, append a dated entry to "Adaptation history" below (never
   rewrite earlier entries) and commit.

## Publication history

This template's changelog: what each published version changed. The PUBLISHER
appends one entry per version (newest last); earlier entries are never rewritten.
This is distinct from "Adaptation history" below, which is the ADOPTERS' log.

### v1 (2026-11-29) -- mlem: tasks, lists, projects, dates and phone reminders, sticky notes, the tldraw whiteboard (off by default), MCP for outside agents, the background helper that works tasks the owner hands to agents, and the Mac voice helper and Mac app

## Adaptation history

Each agent that adapts this template appends one dated entry below. Earlier
entries are never rewritten.
