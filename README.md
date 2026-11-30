<p align="center">
  <img alt="mlem" src="template.svg" width="480">
</p>

# mlem

<p align="center">
  <a href="https://studio.imbue.com/open?git_url=https://github.com/bnookala/mlem"><img alt="Open in Imbue Studio" height="64" src="https://img.shields.io/badge/Open%20in%20Imbue%20Studio-D8D1C0?style=for-the-badge"></a>
</p>

Didn't work? Create a Studio workspace and paste this to your agent:
` /use-template https://github.com/bnookala/mlem`

## Why you care

Your to-do list, sticky notes and whiteboard: say tasks out loud on your Mac, and hand them to agents who work through them and ask you questions as they go.

Most to-do lists only hold what you type. mlem also takes what you say, and lets you hand a task to an agent. The
agent does the work in your workspace, asks you when it needs a decision, and tells you when it is done. Your tasks,
lists, sticky notes and drawings stay in one place that is yours.

mlem's own code is MIT. Its whiteboard is built on tldraw, which has its own licence: see [Licence](#licence).

## What it looks like

These pictures use made-up projects.

**Your projects.** Each project has its own tasks, lists and sticky notes, and its own say on what agents may do there.
Click the chip beside the title to switch projects or make a new one.

![The Projects window: home, Kitchen redo, Lisbon trip, Work and Book club, each with its own colour and icon](system/apps/todo/screenshots/projects.png)

**A project's tasks.** What waits on you comes first, then what agents are working on, then what is coming up. Each
task shows its labels, its date, and the tasks it waits on.

![The Kitchen redo project: a task waiting on you, one an agent is working on, and tasks that wait on others](system/apps/todo/screenshots/project-tasks.png)

**An agent asking you something.** The agent posts what it found and asks on the task. Answer there, and it carries on.

![An agent's question on a task: two electricians, which one to book, with a box to answer](system/apps/todo/screenshots/agent-question.png)

**The project's sticky notes.** Notes never land on top of each other.

![The Kitchen redo project's sticky notes board, six notes in different colours](system/apps/todo/screenshots/stickies.png)

## How to use it

### Install it

There are two ways.

- **In a new workspace.** Click **Open in Imbue Studio** above. Studio makes a new workspace with mlem in it, builds
  mlem's board, and starts it.
- **In a workspace you already have.** Start a chat with your Imbue agent and paste this line (the space at the front
  is on purpose):

  ` /use-template https://github.com/bnookala/mlem`

  Your agent adds mlem, builds its board and starts it. It tells you what mlem can do and asks about the optional
  extras below.

Your agent may ask you to approve access to your Google Calendar. mlem only uses it for the calendar (below), so you
can say no now and turn it on later.

### First steps

1. Open **mlem** from your app list.
2. Type a task in the box at the top and click **Add**. Say when in plain words: "call the plumber tomorrow at 5".
   mlem picks out the day and the time.
3. To make a list, click **List** beside the box first. Each thing on a list is a task of its own. You can also type
   "add eggs to the shopping list".
4. Projects keep things apart: a trip, the house, work. Click the chip beside the title (it starts as "home") to make
   a project, give it a colour and an icon, or switch to another one. What you add goes into the project showing.
5. Open the **Stickies** tab for a board of sticky notes. Click **Add note**, or double-click an empty spot. Notes
   never land on top of each other.
6. The gear at the top opens **Settings**.

### Hand tasks to agents

Agents leave your tasks alone until you say so.

1. Open a task and turn on **Agents can work on this**. Or start a new task with "have an agent": "have an agent find
   three plumbers near me with good reviews". A whole list can be handed over the same way.
2. A helper in your workspace picks it up within seconds. It does simple tasks on Claude Sonnet and hands bigger ones
   to Claude Opus. It uses your own Claude plan.
3. It posts updates on the task. When only you can decide something, it asks you on the task, and the task waits for
   your reply.
4. When it is done, it says what it did, with links.

The helper also checks every 15 minutes, in case it missed something. To stop it, open the **Routines** app, pick
**Work the mlem list**, and turn it off.

### Optional extras

#### Outside agents

Claude Code on your laptop, or any app that speaks MCP, can work through your list too.

1. Turn on sharing for your workspace (the Share panel in Imbue Studio). Outside agents cannot reach mlem without it.
2. In mlem, open **Settings > Agents** and click **Create a key for a new agent**.
3. Follow what it shows to connect the agent.

Each agent gets its own key, and you can revoke it there. A project's own settings decide what agents may see in it.

#### Phone alerts

mlem can send alerts to your phone when an agent asks you something or finishes a task, when a reminder is due, and
with a summary of your day at 8 AM. It uses ntfy, a free notification app.

1. Install the ntfy app on your phone.
2. Pick a topic name nobody could guess (a few random words and numbers) and subscribe to it in the app.
3. Ask your agent: "Set mlem's phone alerts to the ntfy topic *your topic name*." There is no settings screen for this
   yet.

Anyone who knows the topic name can read your alerts, so keep it to yourself.

#### Google Calendar

mlem can put your tasks that have a time of day on a calendar of their own, called "mlem", next to yours in Google
Calendar. It only writes: a change made in Google Calendar is not read back.

1. Open **Settings > Calendar** and turn on **Put tasks with a time on Google Calendar**.
2. If it says mlem cannot reach your Google account, ask your agent to connect your Google Calendar for mlem, and
   approve the connection when Imbue Studio asks.

#### Voice from your Mac, and the Mac app

Press Control-Option-V, or just say "mlem mlem", then say what you need to do. Your voice is turned into text on your
Mac, and only the text comes to your list, where Claude splits it into tasks. Name a project to put things there.

You need a Mac with Apple Silicon (M1 or newer) on macOS 14 or newer, and sharing turned on for your workspace.

1. Ask your agent: "Put mlem's voice helper on my Mac." It copies mlem's Mac folder into a folder named `mlem` in your
   home folder, and fills in where your list is.
2. In mlem, open **Settings > Voice from your Mac** and click **Create your setup command**.
3. Open Apple's **Terminal** app on your Mac, paste the command, and press Return. Use Terminal itself: some other
   terminal apps cannot get permission to use the microphone.
4. mlem installs itself, downloads its speech model (about 1.6 GB, once), and appears in your menu bar. When your Mac
   asks to let mlem use the microphone, click **Allow**.

**The Mac app** shows your list in a window of its own, in your Dock. The voice helper builds it on your Mac, which
needs Apple's command line tools: run `xcode-select --install` in Terminal once. Then open mlem from the Applications
folder in your home folder, and type in the code from **Settings > mlem for Mac > Get a code**.

The voice helper and the Mac app have only been tested on one Mac so far.

#### The whiteboard

mlem can show your sticky notes on tldraw's whiteboard, where you can also draw shapes, write, tie notes together with
arrows, and drop in pictures. It is off at first; the Stickies board works without it. There are two ways to turn it
on:

- **With a tldraw licence key.** Get one from [tldraw.dev](https://tldraw.dev) (there is a free hobby licence, and
  paid ones). Ask your agent to save it for mlem and restart mlem.
- **With tldraw's development build.** Ask your agent to add the line `environment=TODO_TLDRAW_DEV="1"` to mlem's
  program file (`system/supervisord.conf.d/todo.conf`) and restart mlem. tldraw's licence allows this build for
  development only, so read [tldraw's licence](https://github.com/tldraw/tldraw/blob/main/LICENSE.md) first.

Once it is on, a **Whiteboard** tab appears next to Stickies.

## Ideas for making it yours

- **A settings screen for phone alerts.** Ask your agent to add a Phone alerts section to Settings, so you can set
  your ntfy topic (or your own ntfy server) yourself and send a test alert.
- **A different model for the helper.** The helper sorts tasks on Sonnet and hands the big ones to Opus. Run
  everything on one model, or lower its effort to use less of your plan.
- **A weekly review.** Add a routine that reads your list every Sunday evening and sends you a summary: what got done,
  what is overdue, and what is waiting on you.
- **Your own project icons.** Draw a new set of icons for projects, or add the ones you miss (a plane, a pram, a
  paintbrush).
- **Two-way calendar.** Have mlem read changes you make in Google Calendar back into the task, so moving an event
  moves the task.

## Licence

- **mlem's own code is MIT.** That is the mlem app (`system/apps/todo/`), the helper's skill and agent, and mlem's
  program and routine files. [`system/apps/todo/LICENSE`](system/apps/todo/LICENSE) lists exactly which files.
- **The whiteboard is built on tldraw, which has its own licence**: the
  [tldraw license](https://github.com/tldraw/tldraw/blob/main/LICENSE.md), not MIT. tldraw needs a licence key to be
  used in production. So nobody may build mlem and publish it outwardly as an application for others to use without
  their own tldraw licence.
- **The font** Shantell Sans is under the SIL Open Font License (the licence file sits beside it in the
  app's `fonts` folder).
- **Everything else in this repository is Imbue's workspace**, under its own terms
  ([`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md), [`system/apps/system_interface/LICENSE`](system/apps/system_interface/LICENSE)).

## What this is

This repository is a published **Imbue Studio template**: a clean, bootable
snapshot of what an agent built, ready to adapt into your own. It is NOT the
generic workspace template -- it is this specific project.

[`template.md`](template.md) is the full manifest -- what it is, how it
works, what it needs to run, and what to adapt -- with the
machine-readable half (recipe, requirements, and the environment it needs
installed) in [`template.toml`](template.toml).
