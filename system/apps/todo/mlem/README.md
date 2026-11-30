# mlem

Press Control-Option-V (or just say "mlem mlem"), say what you need to do, and it lands on your to-do list in Imbue
Studio, split into separate tasks. Press the keys again to stop, or just stop talking for a few seconds (mlem waits
3.5 seconds, so you can stop and think mid-sentence).

Your voice is turned into text on this Mac (Whisper large-v3-turbo, running on the Mac's own chip). Only the text
goes to your list. Every recording stays on this Mac, next to a note of what it became.

mlem runs as its own small Mac app, `~/mlem/mlem.app`, so your Mac asks about the microphone for mlem itself, not
for the terminal app you happened to start it from.

- **Start it**: it starts by itself when you log in. To start or restart it by hand: `bash ~/mlem/start.sh` (from
  any terminal app), or open `mlem.app` in your mlem folder. If mlem is stuck and will not quit: `bash ~/mlem/restart.sh`
  stops it for certain (ending it outright after five seconds) and starts it again.
- **Stop it**: click the microphone in the menu bar, then Quit mlem.
- **Updates**: when a newer `mlem.py` lands in `~/mlem` (your workspace copies it there), mlem restarts itself into it
  the next time it is idle: not listening, sending, or with its menu open. Nothing to do on your side.
- **Say "mlem mlem"**: mlem listens for it all the time, so the Mac shows its microphone in use. Say it and what to
  add in one breath ("mlem mlem, add eggs to the shopping list"), or say it, wait for the chime, then speak. A
  small speech model on this Mac (about 150 MB, downloaded once) hears only the first two seconds of what is said
  around it, and nothing of it is kept or sent unless it begins "mlem mlem". Name a project to put things there
  ("mlem mlem, book the ryokan for Japan"). Turn it off with Listen for “mlem mlem” in mlem's menu (or
  `"wake_word": false` in `settings.json`); the shortcut works either way. It works best in a quiet room: over
  nonstop sound (music, the TV) it may need saying twice.
- **Teach it how you say "mlem mlem"**: if it often misses you, click the microphone in the menu bar, then Teach
  “mlem mlem”, Teach it how you say it, and say "mlem mlem" five times, the way you usually would, with a pause after
  each (each try makes a sound). mlem notes how the small model writes each try it did not already take for "mlem
  mlem", and takes it from then on; a notification says what it learned. Teach it again any time (another room,
  another microphone) to add more. It learns only the words the model wrote, never the sound. Forget the ways it
  learned, in the same menu, takes it back to the usual ways. What each lesson heard is in
  `~/Library/Application Support/mlem/wake_taught.json`.
- **mlem's Mac app**: your list in a window of its own, in the Dock: open mlem in the Applications folder in your
  home folder. The first time, it asks for a code: in mlem in Imbue Studio, open Settings, then mlem for Mac, click
  Get a code, and type it into the app. It then shows your list as you, and links to tasks, lists, sticky notes and
  projects open in it (`mlem://` links, and links to your list opened in a browser while the app is open). mlem's
  menu bar helper makes the app from the `mac-app` folder here, and makes it again when that changes; that needs
  Apple's command line developer tools (`xcode-select --install` in Terminal, once). What the last try said is in
  `mac-app/build.log`; to make it yourself: `bash ~/mlem/mac-app/build.sh`. Disconnect it in mlem's Settings, under
  mlem for Mac.
- **Talk from the Mac app**: the mic between Task/List and the add box has mlem listen, as Control-Option-V does. It
  turns red while mlem listens; click it again to stop (or just stop talking). What you say goes in the project picked
  beside the box, unless you name another. The menu bar mlem does the listening, so it must be running.
- **How long a pause ends what you say**: in the Mac app, open Settings (⌘,), then Voice from your Mac, and pick
  "Stop listening after a pause of". It takes effect from your next recording (it is `stop_after_silence_seconds` in
  `settings.json`).
- **Links to what you added**: mlem's menu lists what it added last (tasks, lists and sticky notes, newest first),
  each with its link under it. Click one to copy its link; hold Option and click to open it: in mlem's Mac app once
  it is connected, else in mlem in Imbue Studio (or in your browser when no Imbue Studio window shows your
  workspace). A link opens mlem on that thing with it marked: pasted in Imbue Studio it opens there, and opened
  anywhere else on this Mac it goes to mlem's Mac app while that is open, else to Imbue Studio when Studio shows your
  workspace, else stays in the browser. What the menu lists is kept in
  `~/Library/Application Support/mlem/recent_added.json`.
- **Add a sticky note**: click the microphone in the menu bar, type the note in the box in its menu, and press
  Return. It goes on the Sticky notes board in mlem. Saying "sticky note: ..." in a voice note does the same.
  The dots beside the box pick the note's colour (the ringed one); mlem keeps the last one picked for the notes after
  it. Saying a colour in a voice note ("a pink sticky note saying ...") colours that note.
- **Talking in etch**: when you speak in etch (the design app in your workspace), etch sends the recording to your
  list, and mlem on this Mac writes it down with the same speech model and sends back only the words. Nothing to set
  up: mlem asks for etch's recordings while it runs, and the recording is deleted from this Mac as soon as it is
  written down (your workspace keeps it for a day). If mlem is not running, etch says so.
- **Pick the microphone**: click the microphone in the menu bar, then Microphone. If a recording is pure
  silence, mlem tries each microphone and switches to one that hears.
- **Don't start it at login**: set `"start_at_login": false` in `settings.json` and run `start.sh`, or turn mlem
  off in System Settings, General, Login Items.
- **Recordings**: `~/Library/Application Support/mlem/recordings`, or Show recordings in mlem's menu.
- **Settings**: `~/mlem/settings.json` (the hotkey, how long a pause ends a note, the language, starting at login).
  Run `start.sh` after changing it.
- **What it did**: `~/Library/Application Support/mlem/mlem.log`
- **Check the connection**: `cd ~/mlem && .venv/bin/python mlem.py send buy milk` (or `mlem.py note ...` for a
  sticky note)

If the shortcut does nothing, another app may be using it: pick another `hotkey` in `settings.json` (like
`control+option+m`), then run `start.sh`.

If mlem never hears you, turn on mlem in System Settings, Privacy & Security, Microphone, then run `start.sh`.

If mlem can't reach your list, what you said is kept and sent once it can.
