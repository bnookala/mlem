"""mlem: press Control-Option-V (or say "mlem mlem"), say what you need to do, and it lands on your to-do list.

"mlem mlem" said aloud starts a recording as the shortcut does. mlem listens for it all the time (turn that off in its
menu): a small speech model on this Mac hears only the first two seconds of each burst of speech, and nothing of what
it hears goes anywhere unless it begins "mlem mlem". Said in one breath ("mlem mlem, add eggs to the shopping list"),
the note is what follows; said alone, mlem chimes and listens for the note.

Its menu also has a box for a sticky note: what you type there (then Return) goes on the Sticky notes board in mlem
in Imbue Studio, in the colour picked from the dots beside the box (the last one picked, until another is).

Runs in the menu bar of an Apple Silicon Mac. Whisper large-v3-turbo, through MLX, turns your voice into text on
this Mac; only the text goes to your mlem list in Imbue Studio, which splits it into separate tasks. Every
recording stays on this Mac, next to what it became.

It also writes down what is said in etch (the workspace's design-chat app): etch hands its recordings to the list,
mlem asks the list for them while it runs, and sends back only the words, heard with the same speech model.

Its menu also picks the microphone it listens to (the Mac's default, or any other); after a recording of pure
silence it tries each and switches to one that hears.

It runs as its own small Mac app, mlem.app (built on the Mac by make-app), because macOS asks whether the app that
started a program may use the microphone: started from a terminal app, mlem could hear only if that terminal app may,
and some (Rex) can never ask.

Commands (install.sh and start.sh run the first four for you):
  mlem.py join <code>       connect to your to-do list with the one-time code the list gave you
  mlem.py download-model    download the speech model (about 1.6 GB, once)
  mlem.py make-app          build mlem.app next to this file, and start it at login (unless settings say not to)
  mlem.py run               the menu-bar helper (mlem.app runs it, through app.sh)
  mlem.py send <words...>   send typed words as if you had said them, to check the connection
  mlem.py note <words...>   put typed words on your sticky notes board (--color pink for a pink one)
  mlem.py hear <wav file>   turn a recording into text and send it
  mlem.py status            show how mlem is set up
"""

import argparse
import fcntl
import hashlib
import json
import logging
import os
import platform
import plistlib
import queue
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
import wave
from collections import deque
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, NamedTuple
from xml.parsers.expat import ExpatError

import certifi
import numpy as np

# The parts that exist only on a Mac. Without them the commands that need no microphone or menu bar
# (join, send, status) still work, which is also how this file is checked off a Mac.
try:
    import AppKit
    import Foundation
    import mlx_whisper
    import objc
    import rumps
    import sounddevice
    from huggingface_hub import snapshot_download
    from quickmachotkey import constants as hotkey_constants
    from quickmachotkey import mask, quickHotKey

    MAC_PARTS_MISSING = ""
except ImportError as missing:
    MAC_PARTS_MISSING = str(missing)
    AppKit = None
    Foundation = None
    mlx_whisper = None
    objc = None
    rumps = None
    sounddevice = None
    snapshot_download = None
    quickHotKey = None
    mask = None
    hotkey_constants = None

HELPER_VERSION = "16"
HERE = Path(__file__).resolve().parent
SETTINGS_FILE = HERE / "settings.json"
STATE_DIR = Path.home() / "Library" / "Application Support" / "mlem"
CONNECTION_FILE = STATE_DIR / "connection.json"
KEY_FILE = STATE_DIR / "agent_key"
RECORDINGS_DIR = STATE_DIR / "recordings"
OUTBOX_DIR = STATE_DIR / "outbox"
# Sticky notes typed in the menu bar that the list has not taken yet.
STICKY_OUTBOX_DIR = STATE_DIR / "sticky-outbox"
LOCK_FILE = STATE_DIR / "mlem.lock"
ICON_IDLE = HERE / "icons" / "mlem-idle.png"
ICON_LISTENING = HERE / "icons" / "mlem-listening.png"
ICON_BUSY = HERE / "icons" / "mlem-busy.png"
APP_BUNDLE = HERE / "mlem.app"
APP_ICON = HERE / "icons" / "mlem.icns"
APP_ID = "local.mlem"
# Bump when the app's script or its Info.plist changes. A rebuilt app is a new app to macOS, which then asks for the
# microphone again; app.sh, which the app runs, can change freely.
APP_VERSION = "1"
LOGIN_ITEM = Path.home() / "Library" / "LaunchAgents" / f"{APP_ID}.plist"
MICROPHONE_ASKED_FILE = STATE_DIR / "asked-for-microphone"
# The microphone mlem switched to, by name, after the Mac's default one gave only silence.
INPUT_DEVICE_FILE = STATE_DIR / "input_device"
# The colour picked last beside the menu's note box, which the next note typed there takes.
NOTE_COLOR_FILE = STATE_DIR / "note_color"
# "off" when the owner turned listening for "mlem mlem" off in the menu ("on" when they turned it back on).
WAKE_FILE = STATE_DIR / "wake_word"
# How the owner says "mlem mlem", as the small model writes it, learned in the lessons the menu gives (and what each
# lesson heard).
TAUGHT_FILE = STATE_DIR / "wake_taught.json"
# What mlem added last, newest first, each with its link: the menu shows them, and a click copies the link.
RECENT_FILE = STATE_DIR / "recent_added.json"
# Recordings etch sends to be written down here, each kept only while it is (a minute or so at most).
ETCH_RECORDINGS_DIR = STATE_DIR / "etch-recordings"
# A sticky note's colours, in the board's order, each with its paper and its edge as the board draws them.
NOTE_COLORS: dict[str, tuple[str, str]] = {
    "yellow": ("#fbe8b4", "#c99a3c"),
    "orange": ("#fcd7b6", "#e08a48"),
    "red": ("#f7c3bd", "#d4685c"),
    "pink": ("#f9d0e2", "#d47aa5"),
    "purple": ("#e1d5f4", "#9a80d2"),
    "blue": ("#cde2f6", "#6a9bd0"),
    "green": ("#d5ebc8", "#7caf62"),
    "grey": ("#e4e1dc", "#a29c93"),
}

SAMPLE_RATE = 16000
CHUNK_SECONDS = 0.1
# The first moments of a recording, before anyone speaks, tell how loud the room is: the quietest of them, as mlem's own
# start sound plays through some of them.
CALIBRATION_SECONDS = 0.3
# Speech must be at least this loud (RMS of samples in -1..1), and louder than the room by NOISE_MARGIN.
MIN_SPEECH_LEVEL = 0.008
NOISE_MARGIN = 2.5
# The room is read again as the recording goes, from the quietest fifth of its last few seconds (the gaps between
# words), once there are enough of them; a room that turns out quieter than its first moments said lowers the bar, so
# speech is not taken for quiet because those moments were loud.
ROOM_RECENT_MOMENTS = 50
ROOM_RECENT_LEAST = 10
ROOM_QUIET_PERCENTILE = 20
# How long a quiet stretch ends a recording once someone has spoken: long enough to stop and think mid-sentence. A
# press of the shortcut, or a click on the mic in mlem's Mac app, ends it sooner.
STOP_AFTER_SILENCE_SECONDS = 3.5
# The shortest and longest pause mlem's Mac app may set.
PAUSE_SHORTEST_SECONDS = 1.0
PAUSE_LONGEST_SECONDS = 15.0
# A recording in which nobody spoke for this long stops on its own.
NOTHING_HEARD_SECONDS = 8.0
# A recording quieter than this throughout is not worth turning into text.
MIN_PEAK_TO_TRANSCRIBE = 0.015
# "mlem mlem": how much of the start of a burst of speech is heard for it, the pause that ends a burst, how much from
# just before a burst is kept with it, and how long a bare "mlem mlem" waits for the note to begin.
WAKE_PHRASE = "mlem mlem"
WAKE_CHECK_SECONDS = 2.0
WAKE_BURST_END_SECONDS = 0.5
WAKE_PRE_ROLL_SECONDS = 0.3
WAKE_FOLLOW_UP_SECONDS = 6.0
# Sound that goes on without a pause (a TV, music) is listened to afresh this long after a start that was not "mlem mlem".
WAKE_RECHECK_SECONDS = 3.0
# The longest a burst is held for its verdict.
WAKE_LONGEST_WAIT_SECONDS = 60.0
# How many quiet moments tell how loud the room is, and how many it takes before speech is told from it.
WAKE_ROOM_MOMENTS = 100
WAKE_ROOM_SETTLED = 3
# While mlem listens for "mlem mlem" the microphone is open, so microphones that came or went are looked for only
# every this many refreshes (and only between bursts of speech).
WAKE_MICROPHONE_REFRESH_EVERY = 10
# A lesson in how the owner says "mlem mlem": how many tries it asks for, and how long it waits for the next before it
# ends with what it has.
LESSON_TRIES = 5
LESSON_WAIT_SECONDS = 45.0
TEACH_TITLE = "Teach it how you say it..."
# A try longer than this many words was more than "mlem mlem", and is not learned from.
LESSON_MOST_WORDS = 4
# How many ways of saying it are kept (the newest), and how many lessons' tries are kept with them.
TAUGHT_MOST = 30
TAUGHT_LESSONS_KEPT = 10
REPORT_EVERY_SECONDS = 300
# macOS lets mlem use the microphone only if the app that started it may: mlem.app when it runs as its own app, else
# the terminal app it was started from (some, like Rex, can never ask, so they never appear in the list to turn on).
MIC_BLOCKED_IN_APP = (
    "Your Mac kept the microphone from mlem. In System Settings, Privacy & Security, Microphone, turn on mlem, then "
    "run bash ~/mlem/start.sh."
)
MIC_BLOCKED_OUTSIDE_APP = (
    "Your Mac kept the microphone from mlem, which was started straight from a terminal app. Run bash ~/mlem/start.sh "
    "instead: it opens mlem as its own app, which asks for the microphone itself."
)
MICROPHONE_REASON = "mlem listens when you press its shortcut, and turns what you say into tasks on your list."
# How long each microphone is listened to when mlem looks for one that hears something.
PROBE_SECONDS = 0.4
# How often the Microphone menu looks again for microphones that came or went (never while it is open).
MICROPHONE_REFRESH_SECONDS = 30
# AVAuthorizationStatus, as AVFoundation answers for the app that started mlem.
MICROPHONE_PERMISSIONS = {0: "not asked", 1: "restricted", 2: "denied", 3: "allowed"}
# What mlem.app does. It is an AppleScript app that stays open with no Dock icon; every program it starts (app.sh, and
# through it mlem.py) is mlem's to macOS. It quits once mlem has (checking every five seconds), and stops mlem when it
# is quit itself, as at logout.
APP_SCRIPT = """-- mlem.app: runs mlem as its own Mac app. See mlem.py in this folder.
on run
	my appScript("start")
end run

on idle
	try
		my appScript("running")
	on error
		quit
	end try
	return 5
end idle

on quit
	try
		my appScript("stop")
	end try
	continue quit
end quit

on appScript(whatToDo)
	set mlemFolder to do shell script "/usr/bin/dirname " & quoted form of (POSIX path of (path to me))
	do shell script "/bin/bash " & quoted form of (mlemFolder & "/app.sh") & " " & whatToDo
end appScript
"""
OUTBOX_RETRY_SECONDS = 120
# How many of the things added last the menu shows (with their links), and how many are kept.
RECENT_SHOWN = 5
RECENT_KEPT = 10
# Opens (or brings forward) Imbue Studio, the app the owner's workspace and mlem's window are in.
STUDIO_URL = "imbue-studio://"
# mlem's own Mac app: made from the files in mac-app beside this one (by its build.sh, which mlem runs whenever they
# change), and put in the Applications folder in the owner's home. mlem:// links open in it.
MAC_APP_SOURCE = HERE / "mac-app"
MAC_APP = Path.home() / "Applications" / "mlem.app"
# What the Mac app sends with the helper's key, so the list takes it for the owner once the owner connected it.
MAC_APP_HEADER = "X-Mlem-Mac-App"
MAC_APP_BUILD_TIMEOUT_SECONDS = 900
# mlem's Mac app and this helper talk through the Mac's own notifications: the mic in the app's add row asks it to
# listen (for the project picked beside the add box) or stop, or asks what it is doing; and it tells the app each change
# of what it is doing, which the mic shows.
MAC_APP_LISTEN_NOTIFICATION = "local.mlem.listen"
MAC_APP_PING_NOTIFICATION = "local.mlem.voice-ping"
MAC_APP_STATE_NOTIFICATION = "local.mlem.voice-state"
# The app's Settings set how long a pause ends what is said (kept in settings.json, used from the next recording).
MAC_APP_PAUSE_NOTIFICATION = "local.mlem.set-pause"
# mlem restarts itself into a newer copy of this file (one the workspace put in the mlem folder) when it is idle, once
# the copy has sat unchanged this long, so a copy still being written is left alone; it looks for one this often.
# Writing down what is said in etch: how long one ask for the next recording waits on the list, how long to wait after
# the list could not be reached, after it refused (this key has not reported as the voice helper yet), and after it had
# no such thing (an older mlem in the workspace); a quick empty answer is waited after too, so nothing spins; and the
# longest the speech thread may take over one recording.
ETCH_POLL_SECONDS = 25
ETCH_RETRY_SECONDS = 10.0
ETCH_REFUSED_SECONDS = 60.0
ETCH_NOT_OFFERED_SECONDS = 600.0
ETCH_QUICK_EMPTY_SECONDS = 2.0
ETCH_TRANSCRIBE_TIMEOUT_SECONDS = 300.0
UPDATE_SETTLE_SECONDS = 15.0
UPDATE_CHECK_SECONDS = 20.0
REQUEST_TIMEOUT_SECONDS = 60
SSL_CONTEXT = ssl.create_default_context(cafile=certifi.where())

MODIFIER_NAMES = {
    "control": "controlKey",
    "ctrl": "controlKey",
    "option": "optionKey",
    "alt": "optionKey",
    "command": "cmdKey",
    "cmd": "cmdKey",
    "shift": "shiftKey",
}


class MlemError(Exception):
    """Something mlem cannot do; the message says why, in words for the person using it."""


class RequestFailedError(MlemError):
    """The to-do list did not take a request."""

    def __init__(self, message: str, status: int | None) -> None:
        super().__init__(message)
        self.status = status

    @property
    def is_retryable(self) -> bool:
        """Whether trying again later can work (no answer at all, or the list was busy or starting)."""
        return self.status is None or self.status >= 500 or self.status == 429

    @property
    def is_key_refused(self) -> bool:
        return self.status in (401, 403)


# What mlem says, one stamped line each, on its standard output (which start.sh sends to mlem.log); main sets it up.
LOG = logging.getLogger("mlem")


def say(message: str) -> None:
    """One line for whoever is watching the terminal or the log."""
    LOG.info(message)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def pause(seconds: float) -> None:
    threading.Event().wait(seconds)


# -- settings and connection ---------------------------------------------------


class Settings:
    """settings.json, next to this file: where the list is, and how mlem listens."""

    def __init__(self, raw: dict[str, Any]) -> None:
        self.todo_origin = str(raw["todo_origin"]).rstrip("/")
        self.auth_origin = str(raw["auth_origin"]).rstrip("/")
        self.hotkey = str(raw.get("hotkey", "control+option+v"))
        self.speech_model = str(raw.get("speech_model", "mlx-community/whisper-large-v3-turbo"))
        self.language = raw.get("language") or None
        self.stop_after_silence_seconds = float(raw.get("stop_after_silence_seconds", STOP_AFTER_SILENCE_SECONDS))
        self.longest_recording_seconds = float(raw.get("longest_recording_seconds", 300))
        self.start_at_login = bool(raw.get("start_at_login", True))
        # Listening for "mlem mlem" (the menu turns it on and off too), and the small model that hears it.
        self.wake_word = bool(raw.get("wake_word", True))
        self.wake_model = str(raw.get("wake_model", "mlx-community/whisper-base.en-mlx"))


def load_settings() -> Settings:
    try:
        return Settings(json.loads(SETTINGS_FILE.read_text()))
    except (OSError, ValueError, KeyError) as error:
        raise MlemError(f"mlem's settings file ({SETTINGS_FILE}) could not be read: {error}") from error


class Connection:
    """mlem's own key to the list, from joining with a one-time code. Kept only on this Mac."""

    def __init__(self, raw: dict[str, Any]) -> None:
        self.token = str(raw["token"])
        self.agent_id = str(raw.get("agent_id", ""))
        self.name = str(raw.get("name", "mlem"))
        self.joined_at = str(raw.get("joined_at", ""))


def load_connection() -> Connection:
    try:
        return Connection(json.loads(CONNECTION_FILE.read_text()))
    except FileNotFoundError as error:
        raise MlemError(
            "mlem is not connected to your list yet. Run install.sh with a setup command's code."
        ) from error
    except (OSError, ValueError, KeyError) as error:
        raise MlemError(f"mlem's connection file ({CONNECTION_FILE}) could not be read: {error}") from error


def device_name() -> str:
    """The Mac's name as its owner set it ("Kim's MacBook Pro")."""
    try:
        name = subprocess.run(
            ["scutil", "--get", "ComputerName"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        name = ""
    return name.strip() or platform.node() or "Mac"


def write_private(path: Path, text: str) -> None:
    """Write a file only this Mac's user can read."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(text)
    os.chmod(temporary, 0o600)
    temporary.replace(path)


def chosen_note_color() -> str:
    """The colour picked last beside the menu's note box; yellow until one is."""
    try:
        color = NOTE_COLOR_FILE.read_text().strip()
    except OSError:
        return "yellow"
    return color if color in NOTE_COLORS else "yellow"


def choose_note_color(color: str) -> None:
    """Keep ``color`` for the notes typed in the menu from now on."""
    if color not in NOTE_COLORS:
        raise MlemError(f"A sticky note is one of {', '.join(NOTE_COLORS)}, not {color}.")
    write_private(NOTE_COLOR_FILE, color)


# -- talking to the list ---------------------------------------------------------


def wake_word_wanted(settings: Settings) -> bool:
    """Whether to listen for "mlem mlem": as the owner last set it in the menu, else as settings.json says (on)."""
    try:
        said = WAKE_FILE.read_text().strip()
    except OSError:
        return settings.wake_word
    return said != "off"


def request_json(
    method: str,
    url: str,
    body: dict[str, Any] | None,
    token: str | None,
    attempts: int = 3,
    extra_headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Send a JSON request and answer the JSON reply; raises RequestFailedError.

    A list that was stopped answers 503 for a moment while it starts, and a network blip drops a request, so both are
    tried again a few times before giving up.
    """
    data = None if body is None else json.dumps(body).encode()
    headers = {"Accept": "application/json", "User-Agent": f"mlem/{HELPER_VERSION}"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    headers.update(extra_headers or {})
    failure = RequestFailedError("The request was not sent.", None)
    for attempt in range(attempts):
        is_last = attempt == attempts - 1
        request = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS, context=SSL_CONTEXT) as response:
                payload = response.read()
            return json.loads(payload) if payload else {}
        except urllib.error.HTTPError as error:
            failure = RequestFailedError(_error_detail(error), error.code)
            if not failure.is_retryable or is_last:
                raise failure from error
            retry_after = error.headers.get("Retry-After", "")
            pause(min(float(retry_after), 10.0) if retry_after.replace(".", "", 1).isdigit() else 2.0 * (attempt + 1))
        except (urllib.error.URLError, OSError, ValueError) as error:
            reason = getattr(error, "reason", error)
            failure = RequestFailedError(f"Could not reach your list: {reason}", None)
            if is_last:
                raise failure from error
            pause(2.0 * (attempt + 1))
    raise failure


def _error_detail(error: urllib.error.HTTPError) -> str:
    try:
        text = error.read().decode(errors="replace")
    except OSError:
        text = ""
    try:
        parsed = json.loads(text)
    except ValueError:
        parsed = None
    if isinstance(parsed, dict):
        detail = parsed.get("detail") or parsed.get("error") or parsed.get("message")
        if detail:
            return f"{detail} ({error.code})"
    return f"The list answered {error.code}: {text[:200]}".strip()


def request_bytes(url: str, token: str) -> bytes:
    """Fetch a file from the list with mlem's key; raises RequestFailedError."""
    headers = {"User-Agent": f"mlem/{HELPER_VERSION}", "Authorization": f"Bearer {token}"}
    request = urllib.request.Request(url, method="GET", headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS, context=SSL_CONTEXT) as response:
            return response.read()
    except urllib.error.HTTPError as error:
        raise RequestFailedError(_error_detail(error), error.code) from error
    except (urllib.error.URLError, OSError) as error:
        raise RequestFailedError(f"Could not reach your list: {getattr(error, 'reason', error)}", None) from error


def join(code: str) -> Connection:
    """Trade a one-time code for mlem's own key to the list, and keep it on this Mac."""
    settings = load_settings()
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    public_key_file = Path(str(KEY_FILE) + ".pub")
    if not public_key_file.exists():
        # The key identifies this Mac to the workspace: joining again from here keeps the same key id.
        subprocess.run(
            [
                "ssh-keygen",
                "-q",
                "-t",
                "ed25519",
                "-N",
                "",
                "-C",
                "mlem",
                "-f",
                str(KEY_FILE),
            ],
            check=True,
        )
    name = f"mlem on {device_name()}"
    document = request_json(
        "POST",
        f"{settings.auth_origin}/_agent/join",
        {
            "code": code.strip(),
            "public_key": public_key_file.read_text().strip(),
            "name": name,
        },
        token=None,
        attempts=1,
    )
    if not document.get("token"):
        raise MlemError("The list accepted the code but sent back no key.")
    raw = {
        "token": document["token"],
        "agent_id": document.get("agent_id", ""),
        "name": document.get("name", name),
        "joined_at": utc_now_iso(),
    }
    write_private(CONNECTION_FILE, json.dumps(raw, indent=2))
    return Connection(raw)


def send_voice_note(note: dict[str, Any]) -> dict[str, Any]:
    """Hand a voice note to the list; answers the note as kept and the tasks it became."""
    settings = load_settings()
    connection = load_connection()
    return request_json("POST", f"{settings.todo_origin}/api/voice-notes", note, connection.token)


def send_sticky_note(note: dict[str, Any]) -> dict[str, Any]:
    """Put a sticky note on the board; answers the note as it landed."""
    settings = load_settings()
    connection = load_connection()
    return request_json("POST", f"{settings.todo_origin}/api/notes", note, connection.token)


# -- what was added, and its link ------------------------------------------------


def added_things(answer: dict[str, Any], origin: str, at: str) -> list[dict[str, Any]]:
    """What a voice note became (its tasks and lists, and the sticky notes it asked for), or a sticky note as it
    landed, each with its link: what the list answered, else made from mlem's address for the list."""
    if "id" in answer and "text" in answer:
        found = [("note", answer)]
    else:
        found = [("list" if task.get("kind") == "list" else "task", task) for task in answer.get("tasks", [])]
        found += [("note", note) for note in answer.get("sticky_notes", [])]
    things = []
    for kind, thing in found:
        item_id = thing.get("id")
        if not isinstance(item_id, int):
            continue
        link = thing.get("link")
        if not isinstance(link, str) or not link.startswith(("https://", "http://")):
            link = f"{origin.rstrip('/')}/open/{kind}/{item_id}"
        title = str(thing.get("text" if kind == "note" else "title") or "").strip()
        things.append({"title": title or "(no words)", "kind": kind, "id": item_id, "link": link, "at": at})
    return things


def load_recent() -> list[dict[str, Any]]:
    """What was added last, newest first."""
    try:
        recent = json.loads(RECENT_FILE.read_text())
    except (OSError, ValueError):
        return []
    if not isinstance(recent, list):
        return []
    return [
        thing
        for thing in recent
        if isinstance(thing, dict) and isinstance(thing.get("link"), str) and isinstance(thing.get("title"), str)
    ][:RECENT_KEPT]


def remember_added(recent: list[dict[str, Any]], things: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Put what was just added first (in the order it was said), keep the newest few, and save them."""
    kept = [*things, *[thing for thing in recent if thing["link"] not in {new["link"] for new in things}]][:RECENT_KEPT]
    write_private(RECENT_FILE, json.dumps(kept, indent=2))
    return kept


def short_link(link: str) -> str:
    """A link short enough for the menu: its address's first part, then what it opens (todo-q7c2k9…/open/task/12)."""
    rest = link.split("://", 1)[-1]
    host, _, path = rest.partition("/")
    first = host.split(".", 1)[0]
    return f"{first}…/{path}" if first != host else rest


def copy_to_clipboard(text: str) -> bool:
    try:
        completed = subprocess.run(["pbcopy"], input=text, text=True, capture_output=True, timeout=5, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return completed.returncode == 0


def mac_app_link(thing: dict[str, Any]) -> str:
    return f"mlem://open/{thing.get('kind')}/{thing.get('id')}"


def mac_app_is_connected() -> bool:
    """Whether mlem's Mac app is on this Mac and the owner connected it to act as them (it reaches the list with this
    helper's key)."""
    if not MAC_APP.exists():
        return False
    try:
        answer = request_json(
            "GET",
            f"{load_settings().todo_origin}/api/mac/status",
            None,
            load_connection().token,
            attempts=1,
            extra_headers={MAC_APP_HEADER: "1"},
        )
    except MlemError as error:
        say(f"Could not ask your list whether mlem's Mac app is connected: {error}")
        return False
    return bool(answer.get("is_connected"))


def open_thing(thing: dict[str, Any]) -> str:
    """Open it in mlem's Mac app when it is on this Mac and connected, else in Imbue Studio (else the browser); answers
    where: "app", "studio" or "browser"."""
    if mac_app_is_connected():
        subprocess.run(["open", mac_app_link(thing)], check=False)
        return "app"
    return "studio" if open_in_studio(thing) else "browser"


def open_in_studio(thing: dict[str, Any]) -> bool:
    """Show it in Imbue Studio, where mlem's window points at it, when a Studio window shows the workspace; else open
    its link in the browser. Answers whether it went to Studio."""
    settings = load_settings()
    try:
        connection = load_connection()
        answer = request_json(
            "POST",
            f"{settings.todo_origin}/api/show",
            {"kind": thing.get("kind"), "id": thing.get("id")},
            connection.token,
            attempts=1,
        )
    except MlemError as error:
        say(f"Could not ask your list to show {thing['link']} in Imbue Studio: {error}")
        answer = {}
    if answer.get("shown"):
        subprocess.run(["open", STUDIO_URL], check=False)
        return True
    say(f"Opening {thing['link']} in the browser: {answer.get('detail') or 'Imbue Studio did not show it'}")
    subprocess.run(["open", thing["link"]], check=False)
    return False


def report_state(state: str, detail: str, hotkey: str) -> None:
    settings = load_settings()
    connection = load_connection()
    request_json(
        "POST",
        f"{settings.todo_origin}/api/voice-helpers/report",
        {
            "device": device_name(),
            "state": state,
            "detail": detail[:500],
            "hotkey": hotkey,
            "speech_model": settings.speech_model.rsplit("/", 1)[-1],
            "helper_version": HELPER_VERSION,
        },
        connection.token,
        attempts=1,
    )


def describe_tasks(answer: dict[str, Any]) -> str:
    """What a voice note became (its tasks, and the sticky notes it asked for), in one line for a notification."""
    titles = [str(task.get("title", "")) for task in answer.get("tasks", [])]
    notes = [str(note.get("text", "")) for note in answer.get("sticky_notes", [])]
    if not titles and not notes:
        return "Heard you, but found nothing to do in it."
    counts = []
    if titles:
        counts.append(f"{len(titles)} task{'s' if len(titles) != 1 else ''}")
    if notes:
        counts.append(f"{len(notes)} sticky note{'s' if len(notes) != 1 else ''}")
    everything = titles + notes
    shown = "; ".join(everything[:3]) + ("; ..." if len(everything) > 3 else "")
    return f"Added {' and '.join(counts)}: {shown}"


# -- the outbox: notes the list has not taken yet --------------------------------


def save_to_outbox(note: dict[str, Any]) -> Path:
    path = OUTBOX_DIR / f"{note['client_ref']}.json"
    write_private(path, json.dumps(note, indent=2))
    return path


def flush_outbox(on_sent: Callable[[dict[str, Any], dict[str, Any]], None]) -> int:
    """Try every note waiting in the outbox again, oldest first; answers how many are still waiting."""
    waiting = sorted(OUTBOX_DIR.glob("*.json"), key=lambda path: path.stat().st_mtime) if OUTBOX_DIR.exists() else []
    for path in waiting:
        try:
            note = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        try:
            answer = send_voice_note(note)
        except RequestFailedError as error:
            if error.is_retryable:
                return len(list(OUTBOX_DIR.glob("*.json")))
            say(f"The list refused a waiting note ({error}); keeping it in {path}.")
            continue
        path.unlink(missing_ok=True)
        record_outcome(note, answer)
        on_sent(note, answer)
    return len(list(OUTBOX_DIR.glob("*.json"))) if OUTBOX_DIR.exists() else 0


def save_sticky_to_outbox(note: dict[str, Any]) -> Path:
    path = STICKY_OUTBOX_DIR / f"{uuid.uuid4().hex}.json"
    write_private(path, json.dumps(note, indent=2))
    return path


def flush_sticky_outbox(on_sent: Callable[[dict[str, Any]], None] = lambda _answer: None) -> int:
    """Try every sticky note waiting in the outbox again, oldest first; answers how many are still waiting."""
    if not STICKY_OUTBOX_DIR.exists():
        return 0
    for path in sorted(STICKY_OUTBOX_DIR.glob("*.json"), key=lambda path: path.stat().st_mtime):
        try:
            note = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        try:
            answer = send_sticky_note(note)
        except RequestFailedError as error:
            if error.is_retryable:
                break
            say(f"The list refused a waiting sticky note ({error}); keeping it in {path}.")
            continue
        path.unlink(missing_ok=True)
        on_sent(answer)
    return len(list(STICKY_OUTBOX_DIR.glob("*.json")))


# -- listening -------------------------------------------------------------------


class SpeechDetector:
    """Tells, from the loudness of each moment of a recording, whether someone spoke and whether they stopped."""

    def __init__(
        self,
        stop_after_silence_seconds: float,
        longest_recording_seconds: float,
        started_at: float,
        room_level: float | None = None,
        nothing_heard_seconds: float = NOTHING_HEARD_SECONDS,
    ) -> None:
        """``room_level`` is how loud the room is, when already known (a recording "mlem mlem" started, which the
        listener measured); else the recording's first moments tell."""
        self.stop_after_silence_seconds = stop_after_silence_seconds
        self.longest_recording_seconds = longest_recording_seconds
        self.started_at = started_at
        self.nothing_heard_seconds = nothing_heard_seconds
        self.is_room_known = room_level is not None
        self.room_levels: list[float] = [room_level] if room_level is not None else []
        # The levels of the last few seconds after the first moments, to read the room again from.
        self.recent_levels: deque[float] = deque(maxlen=ROOM_RECENT_MOMENTS)
        self.first_speech_at: float | None = None
        self.last_speech_at: float | None = None
        self.peak = 0.0

    @property
    def threshold(self) -> float:
        room = min(self.room_levels) if self.room_levels else 0.0
        if len(self.recent_levels) >= ROOM_RECENT_LEAST:
            room = min(room, float(np.percentile(self.recent_levels, ROOM_QUIET_PERCENTILE)))
        return max(MIN_SPEECH_LEVEL, room * NOISE_MARGIN)

    def feed(self, samples: np.ndarray, now: float) -> None:
        if samples.size == 0:
            return
        level = float(np.sqrt(np.mean(np.square(samples))))
        self.peak = max(self.peak, float(np.max(np.abs(samples))))
        if not self.is_room_known and now - self.started_at < CALIBRATION_SECONDS:
            self.room_levels.append(level)
            return
        self.recent_levels.append(level)
        if level > self.threshold:
            if self.first_speech_at is None:
                self.first_speech_at = now
            self.last_speech_at = now

    @property
    def heard_speech(self) -> bool:
        return self.first_speech_at is not None

    def reason_to_stop(self, now: float) -> str | None:
        """'pause' once the speaker has gone quiet, 'nothing' when nobody spoke, 'longest' at the length limit."""
        if now - self.started_at >= self.longest_recording_seconds:
            return "longest"
        if self.last_speech_at is None:
            return "nothing" if now - self.started_at >= self.nothing_heard_seconds else None
        if now - self.last_speech_at >= self.stop_after_silence_seconds:
            return "pause"
        return None


class Recorder:
    """The microphone, from start() until stop(), at 16 kHz mono (what Whisper hears): its own, for the shortcut, or
    the wake listener's, for a recording "mlem mlem" started (after_wake), which the listener feeds."""

    def __init__(self, settings: Settings, device: int | None, *, has_own_microphone: bool = True) -> None:
        self.detector = SpeechDetector(
            settings.stop_after_silence_seconds,
            settings.longest_recording_seconds,
            time.monotonic(),
        )
        self.chunks: list[np.ndarray] = []
        self._lock = threading.Lock()
        self.started_at = datetime.now(timezone.utc)
        self.is_from_wake = False
        self.is_stopped = False
        # Where what is said goes when it names no project: the project picked in mlem's Mac app, when its mic started
        # this recording (else the default project).
        self.project_id: int | None = None
        self._stream = None
        if has_own_microphone:
            self._stream = sounddevice.InputStream(
                device=device,
                samplerate=SAMPLE_RATE,
                channels=1,
                dtype="float32",
                blocksize=int(SAMPLE_RATE * CHUNK_SECONDS),
                callback=self._on_audio,
            )

    @classmethod
    def after_wake(
        cls, settings: Settings, chunks: list[np.ndarray], room_level: float, has_more: bool, now: float
    ) -> "Recorder":
        """The recording "mlem mlem" started, holding what was said from just before it. Said with the note in one
        breath (``has_more``), it stops at the usual pause; said alone, it waits WAKE_FOLLOW_UP_SECONDS for the note."""
        recorder = cls(settings, None, has_own_microphone=False)
        recorder.is_from_wake = True
        recorder.chunks = list(chunks)
        held = sum(chunk.size for chunk in chunks) / SAMPLE_RATE
        recorder.started_at = datetime.now(timezone.utc) - timedelta(seconds=held)
        recorder.detector = SpeechDetector(
            settings.stop_after_silence_seconds,
            settings.longest_recording_seconds,
            now,
            room_level=room_level,
            nothing_heard_seconds=WAKE_FOLLOW_UP_SECONDS,
        )
        recorder.detector.peak = max((float(np.max(np.abs(chunk))) for chunk in chunks if chunk.size), default=0.0)
        if has_more:
            recorder.detector.first_speech_at = recorder.detector.last_speech_at = now
        return recorder

    def start(self) -> None:
        if self._stream is not None:
            self._stream.start()

    def _on_audio(self, indata: np.ndarray, frames: int, time_info: Any, status: Any) -> None:
        self.feed(indata[:, 0].copy(), time.monotonic())

    def feed(self, samples: np.ndarray, now: float) -> None:
        with self._lock:
            self.chunks.append(samples)
            self.detector.feed(samples, now)

    def reason_to_stop(self) -> str | None:
        with self._lock:
            return self.detector.reason_to_stop(time.monotonic())

    def stop(self) -> np.ndarray:
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
        with self._lock:
            self.is_stopped = True
            return np.concatenate(self.chunks) if self.chunks else np.zeros(0, dtype=np.float32)


# -- "mlem mlem" ---------------------------------------------------------------------

# One "mlem" as a speech model may write it: "mlem", "Mlem", "m'lem", "lem", "blem", "lamb", "plum"...
_WAKE_WORD = re.compile(r"^(?:m|b|p|em|um|uh)?['’\-]?l[aeiouy]+[mn]+[bps]?e?$")
# Both said as one word: "mlemmlem", "mlem-mlem", "mlemlem".
_WAKE_JOINED = re.compile(r"^(?:m|b|p)?['’]?(l[aeiouy]+[mn]+)-?(?:m|b|p)?['’]?\1$")
_WORDS = re.compile(r"[A-Za-z'’\-]+")
# How far into what was heard "mlem mlem" is looked for: a burst's start may begin with other speech (a word to someone,
# the TV), and a note with a few words before it.
WAKE_WITHIN_WORDS = 8
# What a speech model writes for a cough, a breath, or the room, and words too common to start a recording: a lesson
# never learns these as the way "mlem mlem" is said.
_NOT_TAUGHT = frozenset(
    {
        "you", "thank you", "thanks", "thank you for watching", "thanks for watching", "bye", "bye bye", "okay", "ok",
        "so", "oh", "uh", "um", "hmm", "mm", "huh", "yeah", "yes", "no", "the", "a", "i", "hi", "hey", "hello", "well",
        "and", "but", "what", "right", "sure", "please", "let me", "i'm", "it's",
    }
)


def plain_words(text: str) -> tuple[str, ...]:
    """``text``'s words as a lesson learns them: lowercased, without the punctuation around them."""
    return tuple(word for word in (found.group().lower().strip("'’-") for found in _WORDS.finditer(text)) if word)


def split_wake(text: str, taught: Sequence[tuple[str, ...]] = ()) -> tuple[bool, str]:
    """Whether ``text`` (what a speech model heard) holds "mlem mlem" within its first few words, and what was said
    after it. ``taught`` are the ways the owner says it that lessons learned (see WakeLesson): one of a few words is
    looked for as far in as the usual spellings, one of a single word only at the very start."""
    found = list(_WORDS.finditer(text))[:WAKE_WITHIN_WORDS]
    words = [word.group().lower().strip("'’-") for word in found]
    for index, word in enumerate(found):
        lower = word.group().lower()
        if _WAKE_JOINED.match(lower):
            return True, text[word.end() :].lstrip(" ,.!?;:-—")
        if index + 1 < len(found) and _WAKE_WORD.match(lower) and _WAKE_WORD.match(found[index + 1].group().lower()):
            return True, text[found[index + 1].end() :].lstrip(" ,.!?;:-—")
        for phrase in taught:
            if (index == 0 or len(phrase) > 1) and tuple(words[index : index + len(phrase)]) == phrase:
                return True, text[found[index + len(phrase) - 1].end() :].lstrip(" ,.!?;:-—")
    return False, text


def strip_wake(text: str, taught: Sequence[tuple[str, ...]] = ()) -> str:
    """A note's words from after the "mlem mlem" that started it (what came before is not the note)."""
    is_wake, rest = split_wake(text, taught)
    return (rest[:1].upper() + rest[1:]) if is_wake else text


class WakeLesson:
    """A lesson in how the owner says "mlem mlem", from the menu: they say it LESSON_TRIES times, the small model hears
    each try, and each way it writes a try that mlem did not already take for "mlem mlem" is learned, unless it is what
    the model writes for a cough or the room, a short common word, or more words than "mlem mlem". Only what the model
    wrote is kept, never the sound."""

    def __init__(self, taught: Sequence[tuple[str, ...]], now: float) -> None:
        self.taught_before = list(taught)
        self.learned: list[tuple[str, ...]] = []
        # What the model wrote for each try, in order.
        self.heard: list[str] = []
        self.knew_before = 0
        self.not_heard = 0
        self.not_kept: list[str] = []
        self.last_try_at = now

    @property
    def is_done(self) -> bool:
        return len(self.heard) >= LESSON_TRIES

    def is_over(self, now: float) -> bool:
        """Every try heard, or none for LESSON_WAIT_SECONDS."""
        return self.is_done or now - self.last_try_at >= LESSON_WAIT_SECONDS

    def keep_waiting(self, now: float) -> None:
        """Wait LESSON_WAIT_SECONDS from now (while mlem is not listening yet, nobody can be heard)."""
        self.last_try_at = now

    def hear(self, heard: str, now: float) -> str:
        """One try, as the small model wrote it; answers what came of it: "knew", "learned", "nothing" (it heard no
        words), or "not kept"."""
        self.heard.append(heard)
        self.last_try_at = now
        if split_wake(heard, self.taught_before)[0]:
            self.knew_before += 1
            return "knew"
        words = plain_words(heard)
        if not words:
            self.not_heard += 1
            return "nothing"
        if words in self.learned:
            return "learned"
        if len(words) > LESSON_MOST_WORDS or " ".join(words) in _NOT_TAUGHT or (len(words) == 1 and len(words[0]) < 4):
            self.not_kept.append(heard)
            return "not kept"
        self.learned.append(words)
        return "learned"

    def prompt(self) -> str:
        return f"Teaching: say “{WAKE_PHRASE}” (try {len(self.heard) + 1} of {LESSON_TRIES})"

    def summary(self) -> str:
        """What the lesson came to, for the owner."""
        tries = len(self.heard)
        if not tries:
            return f"mlem heard no tries, so it learned nothing. Teach it again, and say “{WAKE_PHRASE}” after the sound."
        understood = tries - self.not_heard - len(self.not_kept)
        if self.knew_before == tries:
            parts = [f"mlem already understood all {tries} tries: nothing new to learn."]
        else:
            parts = [f"mlem understood {self.knew_before} of your {tries} tries before this lesson, and {understood} now."]
        if self.learned:
            parts.append("It learned " + ", ".join(f"“{' '.join(phrase)}”" for phrase in self.learned) + ".")
        if self.not_heard:
            parts.append(f"{self.not_heard} {'try was' if self.not_heard == 1 else 'tries were'} too quiet to hear.")
        if self.not_kept:
            parts.append("Not learned, as too common: " + ", ".join(f"“{heard}”" for heard in self.not_kept) + ".")
        return " ".join(parts)


def _read_taught_file() -> dict[str, Any]:
    try:
        raw = json.loads(TAUGHT_FILE.read_text())
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        say(f"What mlem learned about how you say “{WAKE_PHRASE}” could not be read ({error}); it starts afresh.")
        return {}
    return raw if isinstance(raw, dict) else {}


def load_taught() -> list[tuple[str, ...]]:
    """The ways of saying "mlem mlem" that lessons learned (none until one has)."""
    phrases = _read_taught_file().get("phrases", [])
    return [
        tuple(phrase)
        for phrase in phrases if isinstance(phrase, list) and phrase and all(isinstance(word, str) and word for word in phrase)
    ] if isinstance(phrases, list) else []


def _write_taught(phrases: Sequence[tuple[str, ...]], lessons: list[Any]) -> None:
    write_private(TAUGHT_FILE, json.dumps({"phrases": [list(phrase) for phrase in phrases], "lessons": lessons}, indent=2))


def save_lesson(lesson: WakeLesson, at: datetime) -> list[tuple[str, ...]]:
    """Keep what a lesson learned with what earlier ones did (the newest TAUGHT_MOST ways), and what it heard (the
    last TAUGHT_LESSONS_KEPT lessons'); answers every way now known."""
    raw = _read_taught_file()
    known = load_taught()
    phrases = [*known, *(phrase for phrase in lesson.learned if phrase not in known)][-TAUGHT_MOST:]
    lessons = raw.get("lessons", []) if isinstance(raw.get("lessons"), list) else []
    lessons = [
        *lessons,
        {
            "at": at.isoformat(timespec="seconds"),
            "heard": lesson.heard,
            "learned": [" ".join(phrase) for phrase in lesson.learned],
        },
    ][-TAUGHT_LESSONS_KEPT:]
    _write_taught(phrases, lessons)
    return phrases


def forget_taught() -> None:
    """Forget every way of saying "mlem mlem" that lessons learned (what they heard stays, for the record)."""
    raw = _read_taught_file()
    _write_taught([], raw.get("lessons", []) if isinstance(raw.get("lessons"), list) else [])


class WakeSegmenter:
    """Finds each burst of speech in what the microphone hears all the time, for "mlem mlem" to be listened for in its
    start: once a burst has gone on WAKE_CHECK_SECONDS, or ended sooner, its start (with a little from before it) is
    handed over to be heard. The burst is kept while that is decided: "mlem mlem" makes it the start of a recording
    (take), anything else lets it go (ignore) until it ends. Nothing else is kept."""

    def __init__(self) -> None:
        self.quiet_levels: deque[float] = deque(maxlen=WAKE_ROOM_MOMENTS)
        self.before: deque[np.ndarray] = deque(maxlen=max(1, round(WAKE_PRE_ROLL_SECONDS / CHUNK_SECONDS)))
        self.burst: list[np.ndarray] = []
        # idle, burst (gathering), waiting (handed over, kept until decided), ignoring (not "mlem mlem": until it ends)
        self.state = "idle"
        self.burst_id = 0
        self.burst_started_at = 0.0
        self.last_speech_at = 0.0
        self.ignored_at = 0.0

    @property
    def room_level(self) -> float:
        return float(np.median(self.quiet_levels)) if self.quiet_levels else 0.0

    @property
    def threshold(self) -> float:
        return max(MIN_SPEECH_LEVEL, self.room_level * NOISE_MARGIN)

    def feed(self, samples: np.ndarray, now: float) -> tuple[int, np.ndarray] | None:
        """Take in a moment of sound; answers a burst's start to be heard for "mlem mlem" (with its id), when it is
        time."""
        if samples.size == 0:
            return None
        level = float(np.sqrt(np.mean(np.square(samples))))
        is_speech = len(self.quiet_levels) >= WAKE_ROOM_SETTLED and level > self.threshold
        if self.state == "idle":
            if not is_speech:
                self.quiet_levels.append(level)
                self.before.append(samples)
                return None
            self.state = "burst"
            self.burst_id += 1
            self.burst = [*self.before, samples]
            self.before.clear()
            self.burst_started_at = self.last_speech_at = now
            return None
        if is_speech:
            self.last_speech_at = now
        has_ended = now - self.last_speech_at >= WAKE_BURST_END_SECONDS
        if self.state == "ignoring":
            if has_ended:
                self.state = "idle"
            elif now - self.ignored_at >= WAKE_RECHECK_SECONDS:
                # Sound with no pause in it: listen afresh from here.
                self.state = "burst"
                self.burst_id += 1
                self.burst = [samples]
                self.burst_started_at = now
            return None
        self.burst.append(samples)
        if self.state == "waiting" and now - self.burst_started_at >= WAKE_LONGEST_WAIT_SECONDS:
            # Heard for so long with no verdict (the speech thread busy with a long note): let it go.
            self.ignore(now)
            return None
        if self.state == "burst" and (now - self.burst_started_at >= WAKE_CHECK_SECONDS or has_ended):
            self.state = "waiting"
            start = np.concatenate(self.burst)[: int(SAMPLE_RATE * (WAKE_CHECK_SECONDS + WAKE_PRE_ROLL_SECONDS))]
            return self.burst_id, start
        return None

    def is_waiting_on(self, burst_id: int) -> bool:
        return self.state == "waiting" and self.burst_id == burst_id

    def take(self) -> list[np.ndarray]:
        """The burst, for the recording "mlem mlem" starts; listening for it begins afresh after."""
        burst, self.burst = self.burst, []
        self.state = "idle"
        return burst

    def ignore(self, now: float) -> None:
        """Not "mlem mlem": let the burst go, and wait for it to end (or for WAKE_RECHECK_SECONDS more of it) before
        listening again."""
        self.burst = []
        self.state = "ignoring"
        self.ignored_at = now

    def reset(self) -> None:
        self.burst = []
        self.before.clear()
        self.state = "idle"


class WakeModel:
    """A small Whisper (English, about 150 MB) that hears the start of each burst of speech for "mlem mlem". It is
    loaded beside the speech model, not in its place (mlx_whisper.transcribe keeps one model at a time, so it is
    decoded here with mlx_whisper's own parts), and run on the speech thread, as MLX asks."""

    def __init__(self, repo: str) -> None:
        self.repo = repo
        self.model: Any = None

    def is_downloaded(self) -> bool:
        cache = Path(os.environ.get("HF_HOME", Path.home() / ".cache" / "huggingface")) / "hub"
        folder = cache / ("models--" + self.repo.replace("/", "--")) / "snapshots"
        return folder.exists() and any(folder.glob("*/weights.*"))

    def load(self) -> None:
        """Download it (once) and load it, hearing a moment of silence so the first check is quick."""
        self.model = mlx_whisper.load_models.load_model(self.repo)
        self.hear(np.zeros(SAMPLE_RATE, dtype=np.float32))

    def hear(self, audio: np.ndarray) -> str:
        whisper_audio = mlx_whisper.audio
        mel = whisper_audio.log_mel_spectrogram(audio, n_mels=self.model.dims.n_mels)
        segment = whisper_audio.pad_or_trim(mel, whisper_audio.N_FRAMES, axis=-2)
        options = mlx_whisper.decoding.DecodingOptions(language="en", without_timestamps=True, fp16=False)
        return str(mlx_whisper.decoding.decode(self.model, segment, options).text).strip()


class WakeListener:
    """The microphone, open all the time while mlem listens for "mlem mlem". Each burst of speech's start goes to
    ``on_check`` (which has it heard on the speech thread, then calls verdict); once "mlem mlem" is heard, what the
    microphone hears goes to the recording it started, until that stops. While the shortcut's own recording runs
    (``is_busy``), it hears nothing."""

    def __init__(
        self,
        device: int | None,
        on_check: Callable[[int, np.ndarray], None],
        is_busy: Callable[[], bool],
    ) -> None:
        self.segmenter = WakeSegmenter()
        self.recording: Recorder | None = None
        self.on_check = on_check
        self.is_busy = is_busy
        self._lock = threading.Lock()
        self._stream = sounddevice.InputStream(
            device=device,
            samplerate=SAMPLE_RATE,
            channels=1,
            dtype="float32",
            blocksize=int(SAMPLE_RATE * CHUNK_SECONDS),
            callback=self._on_audio,
        )

    def start(self) -> None:
        self._stream.start()

    def stop(self) -> None:
        self._stream.stop()
        self._stream.close()

    def _on_audio(self, indata: np.ndarray, frames: int, time_info: Any, status: Any) -> None:
        samples = indata[:, 0].copy()
        now = time.monotonic()
        with self._lock:
            if self.recording is not None and self.recording.is_stopped:
                self.recording = None
            if self.recording is not None:
                self.recording.feed(samples, now)
                return
            if self.is_busy():
                self.segmenter.reset()
                return
            check = self.segmenter.feed(samples, now)
        if check is not None:
            self.on_check(*check)

    def verdict(self, burst_id: int, is_wake: bool, has_more: bool, settings: Settings) -> Recorder | None:
        """What was heard in a burst's start: "mlem mlem" makes the burst the start of a recording (answered), anything
        else lets it go. A verdict on a burst no longer waiting is let go."""
        with self._lock:
            if not self.segmenter.is_waiting_on(burst_id):
                return None
            if not is_wake or self.is_busy():
                self.segmenter.ignore(time.monotonic())
                return None
            self.recording = Recorder.after_wake(
                settings, self.segmenter.take(), self.segmenter.room_level, has_more, time.monotonic()
            )
            return self.recording

    def is_mid_speech(self) -> bool:
        """Whether something is being heard or recorded now (the microphone should not be restarted)."""
        with self._lock:
            return self.recording is not None or self.segmenter.state != "idle"


def save_recording(audio: np.ndarray, client_ref: str, started_at: datetime) -> Path:
    """Keep the recording on this Mac as a 16-bit WAV file; answers where."""
    RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)
    path = RECORDINGS_DIR / f"{started_at.astimezone().strftime('%Y-%m-%d %H.%M.%S')} {client_ref[:8]}.wav"
    pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(SAMPLE_RATE)
        file.writeframes(pcm.tobytes())
    return path


def load_recording(path: Path) -> np.ndarray | None:
    """A WAV file mlem made (16 kHz, mono, 16-bit) as samples; None for any other kind of file."""
    with wave.open(str(path), "rb") as file:
        if file.getframerate() != SAMPLE_RATE or file.getnchannels() != 1 or file.getsampwidth() != 2:
            return None
        frames = file.readframes(file.getnframes())
    return np.frombuffer(frames, dtype="<i2").astype(np.float32) / 32768.0


def record_outcome(note: dict[str, Any], answer: dict[str, Any] | None) -> None:
    """Keep what a recording became next to it: the note as sent, and the list's answer."""
    recording = note.get("recording")
    if not recording:
        return
    sidecar = Path(recording).with_suffix(".json")
    try:
        sidecar.write_text(json.dumps({"sent": note, "answer": answer}, indent=2))
    except OSError as error:
        say(f"Could not keep the outcome next to {recording}: {error}")


# -- the speech model --------------------------------------------------------------


class SpeechModel:
    """Whisper through MLX. MLX ties what it computes to the thread that made it, so one thread does all of it."""

    def __init__(self, repo: str, language: str | None) -> None:
        self.repo = repo
        self.language = language

    def is_downloaded(self) -> bool:
        cache = Path(os.environ.get("HF_HOME", Path.home() / ".cache" / "huggingface")) / "hub"
        folder = cache / ("models--" + self.repo.replace("/", "--")) / "snapshots"
        return folder.exists() and any(folder.glob("*/*.safetensors"))

    def download(self) -> None:
        snapshot_download(repo_id=self.repo)

    def warm_up(self) -> None:
        """Load the model by hearing a second of silence, so the first real note is quick."""
        self.transcribe(np.zeros(SAMPLE_RATE, dtype=np.float32))

    def transcribe(self, audio: np.ndarray, prompt: str | None = None) -> tuple[str, str | None]:
        """The words in ``audio`` and the language heard; ``prompt`` gives words to spell as given (names, terms)."""
        if mlx_whisper is None:
            raise MlemError(f"The speech model needs mlem's Mac parts, which are not installed ({MAC_PARTS_MISSING}).")
        options: dict[str, Any] = {"initial_prompt": prompt} if prompt else {}
        result = mlx_whisper.transcribe(
            audio,
            path_or_hf_repo=self.repo,
            language=self.language,
            condition_on_previous_text=False,
            verbose=None,
            **options,
        )
        return str(result.get("text", "")).strip(), result.get("language")


# -- writing down what is said in etch ------------------------------------------------------


class EtchTranscriber:
    """Writes down, on this Mac, what is said in etch (the workspace's design-chat app): it asks the list for the next
    recording etch sent, fetches it, has the speech model write it down, and answers with the words (or why not).

    ``hand_to_speech`` turns samples and a prompt into (words, language); in the menu-bar helper it hands them to the
    speech thread, where MLX must run.
    """

    def __init__(self, hand_to_speech: Callable[[np.ndarray, str], tuple[str, str | None]]) -> None:
        self.hand_to_speech = hand_to_speech
        self.is_busy = False

    def take_one(self) -> float:
        """Ask for the next recording (waiting up to ETCH_POLL_SECONDS for one) and write it down; answers how long to
        wait before asking again."""
        asked_at = time.monotonic()
        try:
            settings = load_settings()
            connection = load_connection()
            job = request_json(
                "GET",
                f"{settings.todo_origin}/api/voice-helpers/transcriptions/next?wait={ETCH_POLL_SECONDS}",
                None,
                connection.token,
                attempts=1,
            )
        except RequestFailedError as error:
            if error.status == 404:
                return ETCH_NOT_OFFERED_SECONDS
            return ETCH_REFUSED_SECONDS if error.status in (401, 403) else ETCH_RETRY_SECONDS
        except MlemError:
            return ETCH_RETRY_SECONDS
        if not job.get("id"):
            return ETCH_QUICK_EMPTY_SECONDS if time.monotonic() - asked_at < ETCH_QUICK_EMPTY_SECONDS else 0.0
        job_id = str(job["id"])
        self.is_busy = True
        try:
            answer = self.write_down(settings, connection, job)
            if "error" in answer:
                say(f"Could not write down etch's recording {job_id}: {answer['error']}")
            else:
                say(f"Wrote down etch's recording {job_id} ({answer['duration_seconds']}s): {answer['text'][:200]}")
            try:
                request_json("POST", f"{settings.todo_origin}/api/voice-helpers/transcriptions/{job_id}", answer, connection.token)
            except MlemError as error:
                say(f"Could not send back what etch's recording {job_id} said: {error}")
                return ETCH_RETRY_SECONDS
        finally:
            self.is_busy = False
        return 0.0

    def write_down(self, settings: Settings, connection: Connection, job: dict[str, Any]) -> dict[str, Any]:
        """The answer for one recording: its words, language and length, or the error."""
        job_id = str(job["id"])
        try:
            data = request_bytes(f"{settings.todo_origin}{job.get('audio_url') or ''}", connection.token)
            ETCH_RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)
            path = ETCH_RECORDINGS_DIR / f"{re.sub(r'[^A-Za-z0-9]', '', job_id)[:40] or 'recording'}.wav"
            path.write_bytes(data)
            try:
                audio = load_recording(path)
            except (wave.Error, EOFError):
                audio = None
            finally:
                path.unlink(missing_ok=True)
            if audio is None:
                return {"error": "The recording is not a 16 kHz mono 16-bit WAV."}
            text, language = self.hand_to_speech(audio, str(job.get("prompt") or ""))
        except (MlemError, OSError) as error:
            return {"error": str(error)}
        return {"text": text, "language": language, "duration_seconds": round(audio.size / SAMPLE_RATE, 2)}


def hotkey_parts(hotkey: str) -> tuple[list[str], str]:
    """'control+option+space' as (['control', 'option'], 'space')."""
    names = [part.strip().lower() for part in hotkey.split("+") if part.strip()]
    if len(names) < 2:
        raise MlemError(f"The hotkey {hotkey!r} needs at least one modifier and a key, like control+option+v.")
    return names[:-1], names[-1]


def describe_hotkey(hotkey: str) -> str:
    modifiers, key = hotkey_parts(hotkey)
    words = {"ctrl": "Control", "alt": "Option", "cmd": "Command"}
    return "-".join([words.get(name, name.capitalize()) for name in modifiers] + [key.capitalize()])


def hotkey_codes(hotkey: str) -> tuple[int, int]:
    """The (virtual key, modifier mask) the Mac registers a hotkey with."""
    modifiers, key = hotkey_parts(hotkey)
    unknown = [name for name in modifiers if name not in MODIFIER_NAMES]
    if unknown:
        raise MlemError(f"Unknown modifier {unknown[0]!r} in the hotkey; use control, option, command, or shift.")
    key_name = {"space": "kVK_Space", "return": "kVK_Return", "tab": "kVK_Tab"}.get(key)
    if key_name is None:
        key_name = f"kVK_ANSI_{key.upper()}" if len(key) == 1 else f"kVK_{key.upper()}"
    if not hasattr(hotkey_constants, key_name):
        raise MlemError(f"Unknown key {key!r} in the hotkey.")
    flags = [getattr(hotkey_constants, MODIFIER_NAMES[name]) for name in modifiers]
    return getattr(hotkey_constants, key_name), mask(*flags)


def system_uses_hotkey(hotkey: str) -> bool:
    """Whether macOS itself is set to use Control-Option-Space (to switch keyboard input sources)."""
    if sorted(hotkey_parts(hotkey)[0]) != ["control", "option"] or hotkey_parts(hotkey)[1] != "space":
        return False
    try:
        exported = subprocess.run(
            ["defaults", "export", "com.apple.symbolichotkeys", "-"],
            capture_output=True,
            check=True,
        ).stdout
        hotkeys = plistlib.loads(exported).get("AppleSymbolicHotKeys", {})
    except (
        OSError,
        subprocess.CalledProcessError,
        plistlib.InvalidFileException,
        ValueError,
    ):
        return False
    # 61 is "Select next source in Input menu", which macOS binds to Control-Option-Space.
    entry = hotkeys.get("61", {})
    return bool(entry.get("enabled"))


def notify(message: str, subtitle: str = "") -> None:
    """A Mac notification. osascript works from any program, unlike the notification API, which needs an app bundle."""
    script = 'on run argv\ndisplay notification (item 1 of argv) with title "mlem" subtitle (item 2 of argv)\nend run'
    subprocess.run(
        ["osascript", "-e", script, message[:240], subtitle[:120]],
        capture_output=True,
        check=False,
    )


# -- what was just added, in the menu --------------------------------

# A menu row for what was just added: its words, and under them its link, small and grey.
RECENT_TITLE_LONGEST = 48


def _utf16_length(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def show_recent_slot(item: Any, alternate: Any, thing: dict[str, Any] | None) -> None:
    """Fill one of the menu's rows for what was just added (a click copies its link; with Option held, the row opens
    it, in mlem's Mac app or Imbue Studio), or hide it when there is nothing for it."""
    menu_item, alternate_item = item._menuitem, alternate._menuitem
    menu_item.setHidden_(thing is None)
    alternate_item.setHidden_(thing is None)
    if thing is None:
        return
    title = thing["title"] if len(thing["title"]) <= RECENT_TITLE_LONGEST else thing["title"][: RECENT_TITLE_LONGEST - 1] + "…"
    shown_link = short_link(thing["link"])
    text = f"{title}\n{shown_link}"
    words = AppKit.NSMutableAttributedString.alloc().initWithString_(text)
    words.addAttribute_value_range_(AppKit.NSFontAttributeName, AppKit.NSFont.menuFontOfSize_(0), (0, _utf16_length(text)))
    link_range = (_utf16_length(title) + 1, _utf16_length(shown_link))
    words.addAttribute_value_range_(AppKit.NSFontAttributeName, AppKit.NSFont.systemFontOfSize_(11), link_range)
    words.addAttribute_value_range_(AppKit.NSForegroundColorAttributeName, AppKit.NSColor.secondaryLabelColor(), link_range)
    menu_item.setTitle_(title)
    menu_item.setAttributedTitle_(words)
    menu_item.setToolTip_(f"Click to copy its link: {thing['link']}")
    menu_item.setKeyEquivalentModifierMask_(0)
    alternate_item.setTitle_(f"Open “{title}”")
    alternate_item.setKeyEquivalentModifierMask_(AppKit.NSEventModifierFlagOption)
    alternate_item.setAlternate_(True)


# -- the box for a new sticky note, inside the menu --------------------------------

NOTE_FIELD_WIDTH = 340
NOTE_FIELD_HEIGHT = 36
NOTE_FIELD_INSET = 14
# The colour dots right of the box: four across, two down, each this square (its dot a little inside, to leave room
# for the ring round the one picked), this far apart, and this far from the box.
NOTE_SWATCH_SIZE = 16
NOTE_SWATCH_GAP = 1
NOTE_SWATCH_COLUMNS = 4
NOTE_SWATCHES_MARGIN = 8
# The Command keys that edit text: an app that lives in the menu bar has no Edit menu to handle them.
NOTE_EDIT_KEYS = {"x": "cut:", "c": "copy:", "v": "paste:", "a": "selectAll:"}
_note_view_class: Any = None


def note_view_class() -> Any:
    """The text box inside mlem's menu where a sticky note is typed (made once, on the Mac only)."""
    global _note_view_class
    if _note_view_class is not None:
        return _note_view_class
    # The app before any of its views.
    AppKit.NSApplication.sharedApplication()

    command_keys = (
        AppKit.NSEventModifierFlagCommand
        | AppKit.NSEventModifierFlagShift
        | AppKit.NSEventModifierFlagOption
        | AppKit.NSEventModifierFlagControl
    )
    # The box takes the typing while the menu is open (tracking) as well as after.
    open_menu_modes = [AppKit.NSEventTrackingRunLoopMode, Foundation.NSDefaultRunLoopMode]

    def ns_color(hex_color: str) -> Any:
        red, green, blue = (int(hex_color[index : index + 2], 16) / 255 for index in (1, 3, 5))
        return AppKit.NSColor.colorWithSRGBRed_green_blue_alpha_(red, green, blue, 1.0)

    class MlemSwatch(AppKit.NSView):
        """One colour dot beside the note box: a click picks it for the note. It never takes the typing from the box."""

        def initWithColor_picker_(self, color: str, picker: Any) -> Any:
            self = objc.super(MlemSwatch, self).initWithFrame_(
                Foundation.NSMakeRect(0, 0, NOTE_SWATCH_SIZE, NOTE_SWATCH_SIZE)
            )
            if self is None:
                return None
            self.swatchColor = color
            self.picker = picker
            self.setToolTip_(color.capitalize())
            self.setAccessibilityElement_(True)
            self.setAccessibilityRole_(AppKit.NSAccessibilityButtonRole)
            self.setAccessibilityLabel_(f"{color.capitalize()} note")
            return self

        def drawRect_(self, _rect: Any) -> None:
            paper, edge = NOTE_COLORS[self.swatchColor]
            bounds = self.bounds()
            if self.swatchColor == self.picker.chosen:
                ring = AppKit.NSBezierPath.bezierPathWithOvalInRect_(Foundation.NSInsetRect(bounds, 0.75, 0.75))
                ring.setLineWidth_(1.5)
                AppKit.NSColor.labelColor().setStroke()
                ring.stroke()
            dot = AppKit.NSBezierPath.bezierPathWithOvalInRect_(Foundation.NSInsetRect(bounds, 3.5, 3.5))
            ns_color(paper).setFill()
            dot.fill()
            dot.setLineWidth_(1.0)
            ns_color(edge).setStroke()
            dot.stroke()

        def acceptsFirstMouse_(self, _event: Any) -> bool:
            return True

        def mouseDown_(self, _event: Any) -> None:
            self.picker.pickColor_(self.swatchColor)

    class MlemNoteField(AppKit.NSTextField):
        """A text box that cuts, copies, pastes and selects all with Command-X, C, V and A."""

        def performKeyEquivalent_(self, event: Any) -> bool:
            editor = self.currentEditor()
            action = NOTE_EDIT_KEYS.get(str(event.charactersIgnoringModifiers() or "").lower())
            is_command_alone = (event.modifierFlags() & command_keys) == AppKit.NSEventModifierFlagCommand
            if editor is not None and action and is_command_alone:
                AppKit.NSApplication.sharedApplication().sendAction_to_from_(action, editor, self)
                return True
            return objc.super(MlemNoteField, self).performKeyEquivalent_(event)

    class MlemNoteView(AppKit.NSView):
        """The menu's line for a new sticky note: a text box that takes the typing as soon as the menu opens, and the
        colour dots beside it. Return adds the note, in the colour picked, and closes the menu; Escape closes it,
        keeping what was typed for next time."""

        def initWithHandler_(self, handler: Callable[[str, str], None]) -> Any:
            self = objc.super(MlemNoteView, self).initWithFrame_(
                Foundation.NSMakeRect(0, 0, NOTE_FIELD_WIDTH, NOTE_FIELD_HEIGHT)
            )
            if self is None:
                return None
            self.handler = handler
            # What the log last said about the box taking the typing, and whether typing ever reached it.
            self.said_focused = None
            self.said_typed = False
            self.setAutoresizingMask_(AppKit.NSViewWidthSizable)
            self.chosen = chosen_note_color()
            rows = (len(NOTE_COLORS) + NOTE_SWATCH_COLUMNS - 1) // NOTE_SWATCH_COLUMNS
            swatches_width = NOTE_SWATCH_COLUMNS * NOTE_SWATCH_SIZE + (NOTE_SWATCH_COLUMNS - 1) * NOTE_SWATCH_GAP
            swatches_height = rows * NOTE_SWATCH_SIZE + (rows - 1) * NOTE_SWATCH_GAP
            swatches_left = NOTE_FIELD_WIDTH - NOTE_FIELD_INSET - swatches_width
            swatches_bottom = (NOTE_FIELD_HEIGHT - swatches_height) / 2
            self.swatches = []
            for index, color in enumerate(NOTE_COLORS):
                column, row = index % NOTE_SWATCH_COLUMNS, index // NOTE_SWATCH_COLUMNS
                swatch = MlemSwatch.alloc().initWithColor_picker_(color, self)
                # The first row on top.
                swatch.setFrameOrigin_(
                    Foundation.NSMakePoint(
                        swatches_left + column * (NOTE_SWATCH_SIZE + NOTE_SWATCH_GAP),
                        swatches_bottom + (rows - 1 - row) * (NOTE_SWATCH_SIZE + NOTE_SWATCH_GAP),
                    )
                )
                swatch.setAutoresizingMask_(AppKit.NSViewMinXMargin)
                self.addSubview_(swatch)
                self.swatches.append(swatch)
            field_width = swatches_left - NOTE_SWATCHES_MARGIN - NOTE_FIELD_INSET
            self.field = MlemNoteField.alloc().initWithFrame_(
                Foundation.NSMakeRect(NOTE_FIELD_INSET, (NOTE_FIELD_HEIGHT - 22) / 2, field_width, 22)
            )
            self.field.setAutoresizingMask_(AppKit.NSViewWidthSizable)
            self.field.setBezelStyle_(AppKit.NSTextFieldRoundedBezel)
            self.field.setPlaceholderString_("New sticky note: type, then Return")
            self.field.cell().setScrollable_(True)
            # Only Return adds the note, not the menu closing with words in the box.
            self.field.cell().setSendsActionOnEndEditing_(False)
            self.field.setTarget_(self)
            self.field.setAction_("addNote:")
            self.field.setDelegate_(self)
            self.addSubview_(self.field)
            return self

        def viewDidMoveToWindow(self) -> None:
            objc.super(MlemNoteView, self).viewDidMoveToWindow()
            if self.window() is not None:
                # Once the menu has finished opening, so the box has the typing without a click.
                self.performSelector_withObject_afterDelay_inModes_("takeTheTyping:", None, 0.0, open_menu_modes)

        def takeTheTyping_(self, _sender: Any) -> None:
            window = self.window()
            if window is None:
                return
            focused = bool(window.makeFirstResponder_(self.field))
            editor = self.field.currentEditor()
            if editor is not None:
                # After anything left from last time, rather than over it.
                editor.moveToEndOfDocument_(None)
            if focused != self.said_focused:
                say("The note box in the menu " + ("has the typing." if focused else "could not take the typing."))
                self.said_focused = focused

        def controlTextDidChange_(self, _notification: Any) -> None:
            if not self.said_typed:
                say("Typing reached the note box in the menu.")
                self.said_typed = True

        @objc.typedSelector(b"Z@:@@:")
        def control_textView_doCommandBySelector_(self, _control: Any, _text_view: Any, command: Any) -> bool:
            name = command.decode() if isinstance(command, bytes) else str(command)
            if name == "cancelOperation:":
                self.closeMenu()
                return True
            return False

        def addNote_(self, _sender: Any) -> None:
            text = str(self.field.stringValue()).strip()
            if not text:
                return
            self.field.setStringValue_("")
            self.closeMenu()
            self.handler(text, self.chosen)

        def pickColor_(self, color: Any) -> None:
            """The note's colour, kept for the notes after it; the typing stays in the box."""
            self.chosen = str(color)
            say(f"Note colour picked in the menu: {self.chosen}.")
            try:
                choose_note_color(self.chosen)
            except OSError as error:
                say(f"Could not keep the note colour for next time ({error}).")
            for swatch in self.swatches:
                swatch.setNeedsDisplay_(True)
            if self.window() is not None and self.field.currentEditor() is None:
                self.window().makeFirstResponder_(self.field)

        def closeMenu(self) -> None:
            item = self.enclosingMenuItem()
            menu = item.menu() if item is not None else None
            if menu is not None:
                menu.cancelTracking()

        def isShowing(self) -> bool:
            window = self.window()
            return window is not None and bool(window.isVisible())

    _note_view_class = MlemNoteView
    return _note_view_class


# -- updating itself -----------------------------------------------------------------


def code_fingerprint(path: Path) -> str | None:
    """What a file holds, as a hash; None while it cannot be read (a copy being swapped in)."""
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def compiles(path: Path) -> bool:
    try:
        compile(path.read_bytes(), str(path), "exec")
    except (OSError, SyntaxError, ValueError):
        return False
    return True


class CodeUpdate:
    """Notices this file replaced by a different copy, ready once the copy has sat unchanged for
    UPDATE_SETTLE_SECONDS (so one still being written is not taken half-way) and compiles."""

    def __init__(self, path: Path, clock: Callable[[], float] = time.monotonic) -> None:
        self.path = path
        self.clock = clock
        self.running = code_fingerprint(path)
        self.seen = self.running
        self.seen_at = clock()

    def is_ready(self) -> bool:
        current = code_fingerprint(self.path)
        if current is None:
            return False
        if current != self.seen:
            self.seen, self.seen_at = current, self.clock()
            return False
        if current == self.running:
            return False
        return self.clock() - self.seen_at >= UPDATE_SETTLE_SECONDS and compiles(self.path)


def restart_in_place() -> None:
    """Become a fresh run of the same command: same process, so mlem.app still owns it (and its microphone
    permission), with the lock released as the old run's files close."""
    sys.stdout.flush()
    sys.stderr.flush()
    os.execv(sys.executable, sys.orig_argv)


# -- mlem's Mac app -------------------------------------------------------------------

_mac_app_observer_class: Any = None


def mac_app_observer_class() -> Any:
    """What hears mlem's Mac app (made once, on the Mac only)."""
    global _mac_app_observer_class
    if _mac_app_observer_class is None:

        class MlemMacAppObserver(Foundation.NSObject):
            def initWithHandler_(self, handler: Callable[[str, dict[str, Any]], None]) -> Any:
                self = objc.super(MlemMacAppObserver, self).init()
                if self is None:
                    return None
                self.handler = handler
                return self

            def heard_(self, notification: Any) -> None:
                self.handler(str(notification.name()), dict(notification.userInfo() or {}))

        _mac_app_observer_class = MlemMacAppObserver
    return _mac_app_observer_class


def listen_to_mac_app(handler: Callable[[str, dict[str, Any]], None]) -> Any:
    """Hear the mic in mlem's Mac app, and its asking what mlem is doing (on the main thread, even while mlem is in
    the background); answers the observer, which must be kept."""
    observer = mac_app_observer_class().alloc().initWithHandler_(handler)
    center = Foundation.NSDistributedNotificationCenter.defaultCenter()
    for name in (MAC_APP_LISTEN_NOTIFICATION, MAC_APP_PING_NOTIFICATION, MAC_APP_PAUSE_NOTIFICATION):
        center.addObserver_selector_name_object_suspensionBehavior_(
            observer, "heard:", name, None, Foundation.NSNotificationSuspensionBehaviorDeliverImmediately
        )
    return observer


def tell_mac_app(state: str, text: str, pause: float) -> None:
    """Tell mlem's Mac app what mlem is doing, for its mic, and how long a pause ends what is said, for its Settings
    (nothing happens when the app is not open)."""
    if Foundation is None:
        return
    Foundation.NSDistributedNotificationCenter.defaultCenter().postNotificationName_object_userInfo_deliverImmediately_(
        MAC_APP_STATE_NOTIFICATION, None, {"state": state, "text": text, "pause": pause}, True
    )


def save_pause(seconds: float) -> float:
    """Keep how long a pause ends a recording in settings.json (within the shortest and longest allowed), leaving the
    rest of the file as it is; answers the pause kept."""
    kept = round(min(max(seconds, PAUSE_SHORTEST_SECONDS), PAUSE_LONGEST_SECONDS), 1)
    try:
        raw = json.loads(SETTINGS_FILE.read_text())
    except (OSError, ValueError) as error:
        raise MlemError(f"mlem's settings file ({SETTINGS_FILE}) could not be read: {error}") from error
    raw["stop_after_silence_seconds"] = kept
    temporary = SETTINGS_FILE.with_name(SETTINGS_FILE.name + ".tmp")
    temporary.write_text(json.dumps(raw, indent=2, ensure_ascii=False) + "\n")
    temporary.replace(SETTINGS_FILE)
    return kept


def mac_app_source_files(source: Path) -> list[Path]:
    """What the Mac app is made from, in the order build.sh reads it to tell one copy from another."""
    return [
        *sorted((source / "Sources").glob("*.swift")),
        source / "Info.plist",
        source / "build.sh",
        source.parent / "icons" / "mlem.icns",
    ]


def mac_app_fingerprint(source: Path) -> str | None:
    """Which copy of the Mac app's source is in the folder, as build.sh works it out (--print-hash); None while there
    is none, or a part of it cannot be read (a copy being swapped in)."""
    files = mac_app_source_files(source)
    if not any(path.suffix == ".swift" for path in files):
        return None
    digest = hashlib.sha256()
    try:
        for path in files:
            digest.update(path.read_bytes())
    except OSError:
        return None
    return digest.hexdigest()[:16]


def built_mac_app_fingerprint(app: Path) -> str | None:
    """Which copy of the source the Mac app in place was made from."""
    try:
        info = plistlib.loads((app / "Contents" / "Info.plist").read_bytes())
    except (OSError, ValueError, ExpatError):
        return None
    made_from = info.get("MlemSourceHash")
    return made_from if isinstance(made_from, str) else None


def run_mac_app_build(source: Path) -> tuple[int, str]:
    """Run build.sh; answers how it ended and what it said, which goes in build.log beside it too."""
    try:
        completed = subprocess.run(
            ["/bin/bash", str(source / "build.sh")],
            capture_output=True,
            text=True,
            timeout=MAC_APP_BUILD_TIMEOUT_SECONDS,
            stdin=subprocess.DEVNULL,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        code, output = 1, f"build.sh did not finish: {error}"
    else:
        code, output = completed.returncode, completed.stdout + completed.stderr
    try:
        (source / "build.log").write_text(output)
    except OSError as error:
        say(f"Could not keep what making mlem's Mac app said: {error}")
    return code, output


class MacAppBuilt(NamedTuple):
    is_made: bool
    # The first time it was made on this Mac (no app was in place before).
    is_first: bool
    # It could not be made because Apple's developer tools are not on this Mac.
    needs_tools: bool
    detail: str


class MacAppBuild:
    """Makes mlem's Mac app again whenever its source in the mlem folder changes: once the copy has sat unchanged for
    UPDATE_SETTLE_SECONDS (so one still being written is left alone), and never twice from a copy that failed."""

    def __init__(
        self,
        source: Path,
        app: Path,
        clock: Callable[[], float] = time.monotonic,
        run: Callable[[Path], tuple[int, str]] = run_mac_app_build,
    ) -> None:
        self.source = source
        self.app = app
        self.clock = clock
        self.run = run
        self.seen: str | None = None
        self.seen_at = 0.0
        self.failed: str | None = None
        self.is_building = False

    def wanted(self) -> str | None:
        """The copy of the source to make the app from now, if it is time to."""
        current = mac_app_fingerprint(self.source)
        if current is None or self.is_building:
            return None
        if current != self.seen:
            self.seen, self.seen_at = current, self.clock()
            return None
        if current in (built_mac_app_fingerprint(self.app), self.failed):
            return None
        return current if self.clock() - self.seen_at >= UPDATE_SETTLE_SECONDS else None

    def build(self, fingerprint: str) -> MacAppBuilt:
        """Make it (this takes a while), and answer what came of it."""
        self.is_building = True
        try:
            had_one = self.app.exists()
            code, output = self.run(self.source)
        finally:
            self.is_building = False
        detail = next((line.strip() for line in reversed(output.splitlines()) if line.strip()), f"it ended with {code}")
        if code == 0:
            self.failed = None
            return MacAppBuilt(is_made=True, is_first=not had_one, needs_tools=False, detail=detail)
        self.failed = fingerprint
        return MacAppBuilt(is_made=False, is_first=False, needs_tools=code == 3, detail=detail)


# -- the menu-bar helper -------------------------------------------------------------


class Reporter:
    """Tells the list what mlem is doing: each change at once, and the current state every 5 minutes."""

    def __init__(self, hotkey: str) -> None:
        self.hotkey = hotkey
        self._changed = threading.Condition()
        self._latest = ("starting", "")
        # What was last reported: the state, its detail, and how to start listening.
        self._sent: tuple[str, str, str] | None = None
        self.key_refused = False
        threading.Thread(target=self._run, name="reporter", daemon=True).start()

    def set(self, state: str, detail: str = "") -> None:
        with self._changed:
            self._latest = (state, detail)
            self._changed.notify()

    def resend(self) -> None:
        """Report again now (after the Mac wakes: the list has heard nothing while it slept)."""
        with self._changed:
            self._sent = None
            self._changed.notify()

    def set_hotkey(self, hotkey: str) -> None:
        """How to start listening, as reported from now on (the shortcut, and "mlem mlem" while mlem listens for it)."""
        with self._changed:
            self.hotkey = hotkey
            self._changed.notify()

    def _run(self) -> None:
        last_sent_at = 0.0
        while threading.main_thread().is_alive():
            with self._changed:
                if (*self._latest, self.hotkey) == self._sent:
                    self._changed.wait(
                        max(
                            0.0,
                            REPORT_EVERY_SECONDS - (time.monotonic() - last_sent_at),
                        )
                    )
                state, detail = self._latest
                hotkey = self.hotkey
            if (state, detail, hotkey) == self._sent and time.monotonic() - last_sent_at < REPORT_EVERY_SECONDS:
                continue
            try:
                report_state(state, detail, hotkey)
                self.key_refused = False
            except RequestFailedError as error:
                self.key_refused = error.is_key_refused
                say(f"Could not tell the list what mlem is doing: {error}")
            except MlemError as error:
                say(str(error))
            self._sent = (state, detail, hotkey)
            last_sent_at = time.monotonic()


class MlemApp:
    """The menu-bar item, the hotkey, the microphone, and the thread that turns speech into tasks."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.hotkey_text = describe_hotkey(settings.hotkey)
        # Listening for "mlem mlem": whether the owner wants it, the small model that hears it, and the microphone
        # it keeps open (None while it is off, or not started yet).
        self.wants_wake = wake_word_wanted(settings)
        self.wake_model = WakeModel(settings.wake_model)
        self.wake: WakeListener | None = None
        # How the owner says it, as lessons learned, and the lesson going on (None between lessons).
        self.taught = load_taught()
        self.lesson: WakeLesson | None = None
        self.microphone_refreshes = 0
        self.reporter = Reporter(self.hotkey_text)
        self.model = SpeechModel(settings.speech_model, settings.language)
        self.recorder: Recorder | None = None
        self.is_checking_microphones = False
        self.model_ready = False
        self.is_loading_model = False
        self.is_processing = False
        # Sticky notes on their way to the list from the menu bar's box.
        self.sticky_sends = 0
        self.sticky_sends_lock = threading.Lock()
        self.code_update = CodeUpdate(Path(__file__).resolve())
        # What is said in etch, written down here with the same speech model (on the speech thread).
        self.etch = EtchTranscriber(self.transcribe_on_speech_thread)
        self.mac_app_build = MacAppBuild(MAC_APP_SOURCE, MAC_APP)
        # What mlem is doing, as last shown (and told to mlem's Mac app), and what hears the app's mic.
        self.state_now = ("starting", "Starting...")
        self.mac_app_observer: Any = None
        # What the worker threads want done on the main thread, which alone may touch the menu bar.
        self.ui: queue.Queue[Callable[[], None]] = queue.Queue()
        # The speech thread's work: ("note", audio, started_at, is_from_wake, project_id) to turn into tasks, ("wake", burst id,
        # audio) to hear for "mlem mlem", ("load-wake",) to get the small model ready, ("transcribe", audio, prompt, reply
        # queue) to write down a recording etch sent; None ends it.
        self.jobs: queue.Queue[tuple[Any, ...] | None] = queue.Queue()

        self.app = rumps.App("mlem", icon=str(ICON_IDLE), template=True, quit_button=None)
        self.status_item = rumps.MenuItem("Starting...")
        self.listen_item = rumps.MenuItem(f"Start listening ({self.hotkey_text})", callback=self.on_listen_clicked)
        self.wake_item = rumps.MenuItem(f"Listen for “{WAKE_PHRASE}”", callback=self.on_wake_clicked)
        self.wake_item.state = 1 if self.wants_wake else 0
        # Teach “mlem mlem”: a lesson in how the owner says it, and forgetting what lessons learned.
        self.teach_menu = rumps.MenuItem(f"Teach “{WAKE_PHRASE}”")
        self.teach_item = rumps.MenuItem(TEACH_TITLE, callback=self.on_teach_clicked)
        self.forget_item = rumps.MenuItem("Nothing learned yet")
        # Filled in by show_microphones; what it lists, to rebuild it only when that changes.
        self.microphone_item = rumps.MenuItem("Microphone")
        self.shown_microphones: list[tuple[str, str | None, bool]] = []
        self.note_view: Any = None
        # What was just added: a row each (a click copies its link), and with Option held one that opens it.
        self.recent = load_recent()
        self.recent_header = rumps.MenuItem("Nothing added yet")
        self.recent_slots = [
            (
                rumps.MenuItem(f"recent-{index}", callback=lambda _item, index=index: self.on_recent_clicked(index)),
                rumps.MenuItem(f"recent-open-{index}", callback=lambda _item, index=index: self.on_recent_open_clicked(index)),
            )
            for index in range(RECENT_SHOWN)
        ]
        menu: list[Any] = [
            self.status_item, self.make_note_item(), self.listen_item, self.wake_item, self.teach_menu, self.microphone_item,
        ]
        if system_uses_hotkey(settings.hotkey):
            menu.append(
                rumps.MenuItem(
                    f"Hotkey does nothing? macOS also uses {self.hotkey_text}: change it here...",
                    callback=self.on_open_keyboard_shortcuts,
                )
            )
        self.app.menu = [
            *menu,
            None,
            self.recent_header,
            *[item for slot in self.recent_slots for item in slot],
            None,
            rumps.MenuItem("Open my to-do list", callback=self.on_open_list),
            rumps.MenuItem("Show recordings", callback=self.on_show_recordings),
            None,
            rumps.MenuItem("Quit mlem", callback=self.on_quit),
        ]
        self.teach_menu.add(self.teach_item)
        self.teach_menu.add(self.forget_item)
        self.show_taught()
        self.show_recent()
        self.ticker = rumps.Timer(self.tick, CHUNK_SECONDS)
        self.ticker.start()
        self.show_microphones()
        self.microphone_timer = rumps.Timer(self.on_microphone_timer, MICROPHONE_REFRESH_SECONDS)
        self.microphone_timer.start()
        rumps.events.on_wake.register(self.on_mac_woke)
        threading.Thread(target=self.speech_worker, name="speech", daemon=True).start()
        threading.Thread(target=self.outbox_worker, name="outbox", daemon=True).start()
        threading.Thread(target=self.update_worker, name="update", daemon=True).start()
        threading.Thread(target=self.etch_worker, name="etch", daemon=True).start()
        if started_by_app() and not MICROPHONE_ASKED_FILE.exists():
            self.is_checking_microphones = True
            threading.Thread(target=self.ask_for_microphone, name="ask-microphone", daemon=True).start()

    # -- state shown in the menu bar and reported to the list

    def show(self, state: str, text: str, detail: str = "") -> None:
        """Set what mlem is doing; safe from any thread."""
        self.ui.put(lambda: self._apply(state, text))
        self.reporter.set(state, detail)

    def _apply(self, state: str, text: str) -> None:
        self.state_now = (state, text)
        tell_mac_app(state, text, self.settings.stop_after_silence_seconds)
        self.status_item.title = text
        if state == "listening":
            self.app.template = None
            self.app.icon = str(ICON_LISTENING)
        else:
            self.app.template = True
            self.app.icon = str(
                ICON_BUSY if state in ("loading", "transcribing", "sending", "starting") else ICON_IDLE
            )
        self.listen_item.title = (
            f"Stop listening ({self.hotkey_text})" if state == "listening" else f"Start listening ({self.hotkey_text})"
        )

    def show_ready(self) -> None:
        if self.lesson is not None:
            self.show(
                "ready",
                self.lesson.prompt() if self.wake is not None else f"Teaching: getting ready to hear “{WAKE_PHRASE}”...",
            )
        elif self.wake is not None:
            self.show("ready", f"Ready: say “{WAKE_PHRASE}” or press {self.hotkey_text}")
        else:
            self.show("ready", f"Ready: press {self.hotkey_text} and speak")

    def tick(self, _timer: Any) -> None:
        """Every tenth of a second on the main thread: apply what the workers asked, and stop a finished recording."""
        while not self.ui.empty():
            self.ui.get_nowait()()
        if self.lesson is not None:
            if self.wake is None and self.wants_wake:
                # Still getting ready to listen: nobody can be heard yet.
                self.lesson.keep_waiting(time.monotonic())
            elif self.lesson.is_over(time.monotonic()):
                self.end_lesson()
        if self.recorder is not None:
            reason = self.recorder.reason_to_stop()
            if reason is not None:
                self.stop_listening(reason)

    # -- listening

    def on_hotkey(self) -> None:
        self.toggle_listening()

    def on_listen_clicked(self, _item: Any) -> None:
        self.toggle_listening()

    def on_mac_app_asked(self, name: str, asked: dict[str, Any]) -> None:
        """On the main thread: mlem's Mac app's mic was clicked (listen, for the project it names, or stop), its
        Settings set how long a pause ends a recording, or the app asks what mlem is doing. Either way the app is then
        told, once what was asked has shown."""
        if name == MAC_APP_PAUSE_NOTIFICATION:
            seconds = asked.get("seconds")
            if isinstance(seconds, (int, float)) and not isinstance(seconds, bool):
                try:
                    self.settings.stop_after_silence_seconds = save_pause(float(seconds))
                except (MlemError, OSError) as error:
                    say(f"Could not keep the pause set in mlem's Mac app: {error}")
                else:
                    say(f"A pause of {self.settings.stop_after_silence_seconds} seconds now ends a recording (set in mlem's Mac app).")
        elif name == MAC_APP_LISTEN_NOTIFICATION:
            project = asked.get("project_id")
            project_id = project if isinstance(project, int) and not isinstance(project, bool) and project > 0 else None
            say("The mic in mlem's Mac app was clicked.")
            if self.recorder is not None:
                self.stop_listening("asked")
            else:
                self.toggle_listening(project_id)
        self.ui.put(lambda: tell_mac_app(*self.state_now, self.settings.stop_after_silence_seconds))

    def toggle_listening(self, project_id: int | None = None) -> None:
        if self.recorder is not None:
            self.stop_listening("asked")
            return
        if self.is_checking_microphones:
            notify("Still checking the microphones; try again in a moment.")
            return
        try:
            device = chosen_input_device()
            say(f"Listening to {input_device_name(device)}")
            self.recorder = Recorder(self.settings, device)
            self.recorder.project_id = project_id
            self.recorder.start()
        except (sounddevice.PortAudioError, OSError) as error:
            self.recorder = None
            self.play("Basso")
            self.show("problem", "The microphone could not be opened", str(error))
            notify(f"The microphone could not be opened: {error}")
            return
        self.play("Tink")
        self.show("listening", "Listening... (press again to stop)")

    def stop_listening(self, reason: str) -> None:
        recorder = self.recorder
        self.recorder = None
        if recorder is None:
            return
        audio = recorder.stop()
        self.play("Pop")
        detector = recorder.detector
        if recorder.is_from_wake and reason == "nothing":
            # "mlem mlem" said alone, and nothing after it.
            notify(f"Heard “{WAKE_PHRASE}”, then nothing. Say what to add right after it.")
            self.show_ready()
            return
        if detector.peak == 0.0:
            # Pure silence: either macOS keeps the microphone from mlem, or the microphone gives nothing. The microphone
            # "mlem mlem" is listened for with is closed while they are checked, and opened again after.
            self.stop_wake()
            self.is_checking_microphones = True
            self.show("problem", "Heard only silence: checking the microphones...")
            threading.Thread(target=self.check_microphones, name="check-microphones", daemon=True).start()
            return
        if not detector.heard_speech and detector.peak < MIN_PEAK_TO_TRANSCRIBE:
            notify("Didn't hear anything.")
            self.show_ready()
            return
        self.show("transcribing", "Writing down what you said...")
        self.jobs.put(("note", audio, recorder.started_at, recorder.is_from_wake, recorder.project_id))

    def ask_for_microphone(self) -> None:
        try:
            ask_for_microphone()
        finally:
            self.is_checking_microphones = False

    def check_microphones(self) -> None:
        try:
            is_fixed, message = check_microphones(self.hotkey_text)
        finally:
            self.is_checking_microphones = False
        self.ui.put(self.show_microphones)
        self.ui.put(self.start_wake)
        say(message)
        notify(message)
        if is_fixed:
            self.show_ready()
        else:
            self.show("problem", "mlem hears only silence", message)

    # -- the Microphone menu

    def on_microphone_timer(self, _timer: Any) -> None:
        # PortAudio may start over only while no microphone is open. While mlem listens for "mlem mlem" its microphone
        # is open, so it is closed a moment for this, now and then and between bursts of speech.
        if self.recorder is not None or self.is_checking_microphones:
            return
        if self.wake is not None:
            self.microphone_refreshes += 1
            if self.microphone_refreshes % WAKE_MICROPHONE_REFRESH_EVERY or self.wake.is_mid_speech():
                return
            self.stop_wake()
            restart_audio()
            self.show_microphones()
            self.start_wake()
            return
        restart_audio()
        self.show_microphones()

    def show_microphones(self) -> None:
        """List the microphones under Microphone, ticking the one mlem listens to; on the main thread."""
        choices = microphone_choices()
        if choices == self.shown_microphones:
            return
        if self.shown_microphones:
            self.microphone_item.clear()
        self.shown_microphones = choices
        for title, _name, is_chosen in choices:
            item = rumps.MenuItem(title, callback=self.on_microphone_picked)
            item.state = 1 if is_chosen else 0
            self.microphone_item.add(item)
        chosen = next((title for title, _name, is_chosen in choices if is_chosen), choices[0][0])
        self.microphone_item.title = f"Microphone: {chosen}"

    def on_microphone_picked(self, item: Any) -> None:
        name = next((name for title, name, _ in self.shown_microphones if title == item.title), None)
        choose_microphone(name)
        say(f"Microphone picked: {item.title}")
        self.show_microphones()
        self.restart_wake()

    def play(self, sound: str) -> None:
        played = AppKit.NSSound.soundNamed_(sound)
        if played is not None:
            played.play()

    # -- the speech thread: load the model, then turn each recording into tasks

    def speech_worker(self) -> None:
        self.is_loading_model = True
        try:
            if not self.model.is_downloaded():
                message = "Downloading the speech model (about 1.6 GB, once)..."
                self.show("loading", message, message)
            else:
                self.show("loading", "Loading the speech model...")
            self.model.warm_up()
        except (OSError, RuntimeError, ValueError) as error:
            self.show("problem", "The speech model could not be loaded", str(error))
            notify(f"The speech model could not be loaded: {error}")
            return
        finally:
            self.is_loading_model = False
        self.model_ready = True
        if self.wants_wake:
            self.load_wake()
        self.show_ready()
        job = self.jobs.get()
        while job is not None:
            if job[0] == "wake":
                self.check_wake(job[1], job[2])
            elif job[0] == "load-wake":
                self.load_wake()
                self.show_ready()
            elif job[0] == "transcribe":
                self.transcribe_for_etch(job[1], job[2], job[3])
            else:
                self.is_processing = True
                try:
                    self.process(job[1], job[2], job[3], job[4])
                finally:
                    self.is_processing = False
            job = self.jobs.get()

    def process(
        self, audio: np.ndarray, started_at: datetime, is_from_wake: bool = False, project_id: int | None = None
    ) -> None:
        client_ref = uuid.uuid4().hex
        recording = save_recording(audio, client_ref, started_at)
        duration = round(audio.size / SAMPLE_RATE, 1)
        try:
            text, language = self.model.transcribe(audio)
        except (OSError, RuntimeError, ValueError) as error:
            self.show("problem", "What you said could not be written down", str(error))
            notify(f"What you said could not be written down. The recording is kept at {recording}.")
            return
        if is_from_wake:
            text = strip_wake(text, self.taught)
        if not text:
            notify("Couldn't make out any words.")
            self.show_ready()
            return
        note = {
            "text": text,
            "device": device_name(),
            "heard_at": started_at.isoformat(timespec="seconds"),
            "duration_seconds": duration,
            "speech_model": self.settings.speech_model,
            "language": language,
            "recording": str(recording),
            "client_ref": client_ref,
        }
        if project_id is not None:
            note["project_id"] = project_id
        say(f"Heard ({duration}s): {text}")
        self.show("sending", "Adding your tasks...")
        try:
            answer = send_voice_note(note)
        except RequestFailedError as error:
            record_outcome(note, None)
            save_to_outbox(note)
            if error.is_key_refused:
                self.show("problem", "mlem's key to your list stopped working", str(error))
                notify(
                    "mlem's key to your list stopped working. What you said is saved; create a new setup command "
                    "in mlem in Imbue Studio to reconnect."
                )
            else:
                notify(
                    "Couldn't reach your list. What you said is saved, and mlem will keep trying.",
                    text[:100],
                )
                self.show_ready()
            return
        except MlemError as error:
            save_to_outbox(note)
            self.show("problem", str(error))
            notify(str(error))
            return
        record_outcome(note, answer)
        notify(self.remember_added(answer), f"“{text[:100]}”")
        self.show_ready()

    # -- writing down what is said in etch

    def etch_worker(self) -> None:
        """Takes the recordings etch sends, one at a time, once the speech model is ready."""
        while threading.main_thread().is_alive():
            if not self.model_ready:
                pause(5.0)
                continue
            pause(self.etch.take_one())

    def transcribe_on_speech_thread(self, audio: np.ndarray, prompt: str) -> tuple[str, str | None]:
        """Hand a recording to the speech thread (MLX runs only there) and wait for its words."""
        reply: queue.Queue[tuple[str, str | None] | MlemError] = queue.Queue()
        self.jobs.put(("transcribe", audio, prompt, reply))
        try:
            outcome = reply.get(timeout=ETCH_TRANSCRIBE_TIMEOUT_SECONDS)
        except queue.Empty as error:
            raise MlemError("The speech model took too long over it.") from error
        if isinstance(outcome, MlemError):
            raise outcome
        return outcome

    def transcribe_for_etch(self, audio: np.ndarray, prompt: str, reply: "queue.Queue[Any]") -> None:
        """On the speech thread: write down a recording etch sent, with the speech model the voice notes use."""
        self.is_processing = True
        try:
            reply.put(self.model.transcribe(audio, prompt or None))
        except (MlemError, OSError, RuntimeError, ValueError, TypeError) as error:
            reply.put(MlemError(f"The speech model could not write it down: {error}"))
        finally:
            self.is_processing = False

    # -- "mlem mlem"

    def load_wake(self) -> None:
        """On the speech thread: get the small model ready (downloading it once), then open the microphone for it."""
        if self.wake_model.model is None:
            self.is_loading_model = True
            try:
                if not self.wake_model.is_downloaded():
                    message = f"Getting “{WAKE_PHRASE}” ready (about 150 MB, once)..."
                    self.show("loading", message, message)
                self.wake_model.load()
            except (OSError, RuntimeError, ValueError, KeyError, AttributeError, TypeError) as error:
                say(f"The model that hears “{WAKE_PHRASE}” could not be loaded: {error}")
                notify(f"“{WAKE_PHRASE}” could not start ({error}). The shortcut still works.")
                self.ui.put(self.wake_could_not_start)
                return
            finally:
                self.is_loading_model = False
        self.ui.put(self.start_wake)

    def start_wake(self) -> None:
        """On the main thread: open the microphone and listen for "mlem mlem" (not while the microphones are checked:
        they are opened again after)."""
        if self.wake is not None or not self.wants_wake or self.wake_model.model is None or self.is_checking_microphones:
            return
        try:
            listener = WakeListener(
                chosen_input_device(),
                on_check=lambda burst_id, audio: self.jobs.put(("wake", burst_id, audio)),
                is_busy=lambda: self.recorder is not None and not self.recorder.is_from_wake,
            )
            listener.start()
        except (sounddevice.PortAudioError, OSError) as error:
            say(f"Could not open the microphone to listen for “{WAKE_PHRASE}”: {error}")
            notify(f"Could not listen for “{WAKE_PHRASE}”: {error}")
            return
        self.wake = listener
        self.reporter.set_hotkey(f"{self.hotkey_text} or “{WAKE_PHRASE}”")
        say(f"Listening for “{WAKE_PHRASE}” on {input_device_name(chosen_input_device())}")
        if self.recorder is None and self.model_ready and not self.is_processing:
            self.show_ready()

    def stop_wake(self) -> None:
        """On the main thread: close the microphone "mlem mlem" was listened for with (a recording it started goes on)."""
        listener, self.wake = self.wake, None
        if listener is None:
            return
        try:
            listener.stop()
        except (sounddevice.PortAudioError, OSError) as error:
            say(f"Could not close the microphone listening for “{WAKE_PHRASE}”: {error}")

    def restart_wake(self) -> None:
        if self.wake is not None:
            self.stop_wake()
            self.start_wake()

    def check_wake(self, burst_id: int, audio: np.ndarray) -> None:
        """On the speech thread: hear a burst's start for "mlem mlem"; when it is, what follows is a recording."""
        listener = self.wake
        if listener is None or self.wake_model.model is None:
            return
        try:
            heard = self.wake_model.hear(audio)
        except (OSError, RuntimeError, ValueError) as error:
            say(f"Could not hear a moment of speech for “{WAKE_PHRASE}”: {error}")
            heard = ""
        if self.lesson is not None:
            # A try in a lesson: learned from, never the start of a note.
            listener.verdict(burst_id, False, False, self.settings)
            self.ui.put(lambda: self.lesson_try(heard))
            return
        is_wake, rest = split_wake(heard, self.taught)
        recorder = listener.verdict(burst_id, is_wake, bool(rest.strip()), self.settings)
        if recorder is not None:
            say(f"Heard “{WAKE_PHRASE}”")
            self.ui.put(lambda: self.begin_wake_recording(recorder))

    def begin_wake_recording(self, recorder: Recorder) -> None:
        """On the main thread: "mlem mlem" was heard, so what follows is a note, as if the shortcut were pressed."""
        if self.recorder is not None or self.is_checking_microphones:
            recorder.stop()
            return
        self.recorder = recorder
        self.play("Tink")
        self.show("listening", f"Listening... (heard “{WAKE_PHRASE}”; press {self.hotkey_text} to stop)")

    def set_wake_item(self, is_on: bool) -> None:
        self.wake_item.state = 1 if is_on else 0

    def wake_could_not_start(self) -> None:
        """On the main thread: the menu shows it off; the next start of mlem tries again, as the owner left it on."""
        self.wants_wake = False
        self.set_wake_item(False)

    def on_wake_clicked(self, _item: Any) -> None:
        self.wants_wake = not self.wants_wake
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        WAKE_FILE.write_text("on" if self.wants_wake else "off")
        self.set_wake_item(self.wants_wake)
        if not self.wants_wake:
            self.end_lesson()
            self.stop_wake()
            self.reporter.set_hotkey(self.hotkey_text)
            if self.recorder is None and self.model_ready:
                self.show_ready()
            return
        if self.wake_model.model is None:
            self.jobs.put(("load-wake",))
        else:
            self.start_wake()

    # -- teaching it how the owner says "mlem mlem"

    def on_teach_clicked(self, _item: Any) -> None:
        """Begin a lesson (turning listening for "mlem mlem" on, which a lesson needs), or end the one going on."""
        if self.lesson is not None:
            self.end_lesson()
            return
        if self.recorder is not None or self.is_checking_microphones:
            notify("Teach mlem once it has finished listening.")
            return
        self.lesson = WakeLesson(self.taught, time.monotonic())
        self.teach_item.title = "Stop the lesson"
        say(f"A lesson in how you say “{WAKE_PHRASE}” begins.")
        notify(
            f"Say “{WAKE_PHRASE}” {LESSON_TRIES} times, the way you usually would, with a pause after each. "
            "Each try makes a sound.",
            "Teaching mlem",
        )
        if not self.wants_wake:
            self.on_wake_clicked(self.wake_item)
        self.show_ready()

    def lesson_try(self, heard: str) -> None:
        """On the main thread: one try of the lesson, as the small model wrote it."""
        lesson = self.lesson
        if lesson is None or lesson.is_done:
            return
        outcome = lesson.hear(heard, time.monotonic())
        say(f"Lesson try {len(lesson.heard)} of {LESSON_TRIES}: heard “{heard}” ({outcome})")
        if lesson.is_done:
            self.end_lesson()
            return
        self.play("Morse")
        self.show_ready()

    def end_lesson(self) -> None:
        """On the main thread: keep what the lesson learned, and say what it came to."""
        lesson, self.lesson = self.lesson, None
        if lesson is None:
            return
        if lesson.heard:
            try:
                self.taught = save_lesson(lesson, datetime.now(timezone.utc))
            except OSError as error:
                say(f"What the lesson learned could not be kept ({error}); it is used until mlem quits.")
                self.taught = [*self.taught, *(phrase for phrase in lesson.learned if phrase not in self.taught)]
        message = lesson.summary()
        say(message)
        self.play("Glass")
        notify(message, "Teaching mlem")
        self.show_taught()
        if self.recorder is None and self.model_ready and not self.is_processing:
            self.show_ready()

    def show_taught(self) -> None:
        """The Teach menu as things stand: a lesson going on or not, and how many ways of saying it were learned."""
        self.teach_item.title = "Stop the lesson" if self.lesson is not None else TEACH_TITLE
        count = len(self.taught)
        self.forget_item.title = f"Forget the {count} way{'' if count == 1 else 's'} it learned" if count else "Nothing learned yet"
        self.forget_item.set_callback(self.on_forget_clicked if count else None)

    def on_forget_clicked(self, _item: Any) -> None:
        try:
            forget_taught()
        except OSError as error:
            notify(f"mlem could not forget what it learned: {error}")
            return
        say(f"Forgot the {len(self.taught)} way(s) of saying “{WAKE_PHRASE}” that lessons learned.")
        notify(f"mlem forgot how it learned you say “{WAKE_PHRASE}”. It still knows the usual ways.")
        self.taught = []
        self.show_taught()

    def on_mac_woke(self) -> None:
        """After the Mac sleeps, the list has heard nothing from mlem, and the microphone may have gone away."""
        self.reporter.resend()
        self.ui.put(self.restart_wake)

    def outbox_worker(self) -> None:
        def sent_late(note: dict[str, Any], answer: dict[str, Any]) -> None:
            notify(self.remember_added(answer), "Sent now: it couldn't reach your list earlier")

        while threading.main_thread().is_alive():
            waiting = flush_outbox(sent_late)
            if waiting:
                say(f"{waiting} voice note(s) still waiting to reach your list.")
            waiting_stickies = flush_sticky_outbox(self.remember_added)
            if waiting_stickies:
                say(f"{waiting_stickies} sticky note(s) still waiting to reach your list.")
            pause(OUTBOX_RETRY_SECONDS)

    # -- updating itself

    def is_idle(self) -> bool:
        """Nothing would be lost by restarting: not listening, loading, turning speech into a note, sending a sticky
        note, checking the microphones, or giving a lesson."""
        return (
            self.recorder is None
            and not self.is_loading_model
            and not self.is_processing
            and self.jobs.empty()
            and not self.is_checking_microphones
            and self.sticky_sends == 0
            and not self.etch.is_busy
            and self.lesson is None
            and not (self.wake is not None and self.wake.is_mid_speech())
            and not self.mac_app_build.is_building
        )

    def update_worker(self) -> None:
        while threading.main_thread().is_alive():
            pause(UPDATE_CHECK_SECONDS)
            wanted = self.mac_app_build.wanted()
            if wanted is not None:
                self.build_mac_app(wanted)
            if self.code_update.is_ready() and self.is_idle():
                self.ui.put(self.restart_into_new_version)

    def build_mac_app(self, fingerprint: str) -> None:
        """Make mlem's Mac app from its newer source (on the update thread: nothing waits on it)."""
        say(f"Making mlem's Mac app from its newer source ({fingerprint})...")
        built = self.mac_app_build.build(fingerprint)
        if built.is_made:
            say(f"Made mlem's Mac app: {MAC_APP}")
            if built.is_first:
                notify("mlem's Mac app is ready", "Open mlem in your Applications folder, and connect it with a code from mlem's Settings.")
        elif built.needs_tools:
            say(f"Could not make mlem's Mac app: {built.detail}")
            notify("mlem's Mac app needs Apple's developer tools", "In Terminal, run: xcode-select --install")
        else:
            say(f"Could not make mlem's Mac app ({MAC_APP_SOURCE / 'build.log'} says why): {built.detail}")

    def restart_into_new_version(self) -> None:
        """On the main thread: restart into the newer copy, unless something started meanwhile (or the note box is
        open, the note box with it); the next check tries again."""
        is_typing_a_note = self.note_view is not None and bool(self.note_view.isShowing())
        if not self.is_idle() or is_typing_a_note:
            return
        say("A newer mlem is in its folder: restarting into it.")
        report_state_quietly("starting", "Restarting into a newer version of mlem", self.hotkey_text)
        restart_in_place()

    # -- sticky notes

    def make_note_item(self) -> Any:
        """The menu's box for a new sticky note; on a Mac that cannot put a box in a menu, Add a note..., which asks
        in a window."""
        try:
            self.note_view = note_view_class().alloc().initWithHandler_(self.add_sticky_note)
            # The box takes its own clicks; the item has an action only so macOS draws it as usable.
            item = rumps.MenuItem("New sticky note", callback=lambda _item: None)
            item._menuitem.setView_(self.note_view)
            return item
        except (AttributeError, TypeError, objc.error) as error:
            say(f"The note box could not go in the menu ({error}); Add a note... asks in a window instead.")
            self.note_view = None
            return rumps.MenuItem("Add a note...", callback=self.on_add_note_clicked)

    def on_add_note_clicked(self, _item: Any) -> None:
        # Asked on the next tick, once the menu has closed.
        self.ui.put(self.ask_for_note_in_window)

    def ask_for_note_in_window(self) -> None:
        window = rumps.Window(
            message="What should the note say?",
            title="New sticky note",
            default_text="",
            ok="Add",
            cancel="Cancel",
            dimensions=(320, 80),
        )
        answer = window.run()
        if answer.clicked and answer.text.strip():
            self.add_sticky_note(answer.text.strip(), chosen_note_color())

    def add_sticky_note(self, text: str, color: str) -> None:
        with self.sticky_sends_lock:
            self.sticky_sends += 1
        threading.Thread(
            target=self.send_sticky_note_counted, args=(text, color), name="sticky-note", daemon=True
        ).start()

    def send_sticky_note_counted(self, text: str, color: str) -> None:
        try:
            self.send_sticky_note(text, color)
        finally:
            with self.sticky_sends_lock:
                self.sticky_sends -= 1

    def send_sticky_note(self, text: str, color: str) -> None:
        note = {"text": text, "device": device_name(), "color": color}
        try:
            answer = send_sticky_note(note)
        except RequestFailedError as error:
            if error.is_key_refused:
                save_sticky_to_outbox(note)
                notify("mlem's key to your list stopped working. Your note is saved; reconnect mlem to send it.")
            elif error.is_retryable:
                save_sticky_to_outbox(note)
                notify("Couldn't reach your list. Your note is saved, and mlem will keep trying.", text[:100])
            else:
                notify(f"Your list refused the note: {error}", text[:100])
            return
        except MlemError as error:
            save_sticky_to_outbox(note)
            notify(str(error), text[:100])
            return
        say(f"Sticky note added: {text}")
        self.remember_added(answer)
        notify("Added to your sticky notes. Its link is in mlem's menu.", text[:100])

    # -- what was just added, and its link

    def remember_added(self, answer: dict[str, Any]) -> str:
        """Keep what the list made of a voice note or a sticky note for the menu, with its link (from any thread);
        answers what to tell the owner."""
        things = added_things(answer, self.settings.todo_origin, utc_now_iso())
        if things:
            self.ui.put(lambda: self.show_added(things))
        said = describe_tasks(answer)
        if not things or "id" in answer:
            return said
        return f"{said} ({'its link is' if len(things) == 1 else 'their links are'} in mlem's menu)"

    def show_added(self, things: list[dict[str, Any]]) -> None:
        try:
            self.recent = remember_added(self.recent, things)
        except OSError as error:
            say(f"Could not keep what was added in {RECENT_FILE}: {error}")
            self.recent = [*things, *self.recent][:RECENT_KEPT]
        self.show_recent()

    def show_recent(self) -> None:
        """The menu's rows for what was just added, newest first."""
        if self.recent:
            self.recent_header.title = "Just added: click to copy a link (Option-click opens it)"
        else:
            self.recent_header.title = "Nothing added yet"
        for index, (item, alternate) in enumerate(self.recent_slots):
            show_recent_slot(item, alternate, self.recent[index] if index < len(self.recent) else None)

    def on_recent_clicked(self, index: int) -> None:
        if index >= len(self.recent):
            return
        thing = self.recent[index]
        if copy_to_clipboard(thing["link"]):
            notify(f"Copied the link to “{thing['title'][:80]}”", short_link(thing["link"]))
        else:
            notify(f"Could not copy the link. It is {thing['link']}")

    def on_recent_open_clicked(self, index: int) -> None:
        if index >= len(self.recent):
            return
        thing = self.recent[index]
        threading.Thread(target=open_thing, args=(thing,), name="open-thing", daemon=True).start()

    # -- menu items

    def on_open_list(self, _item: Any) -> None:
        if MAC_APP.exists():
            subprocess.run(["open", str(MAC_APP)], check=False)
        else:
            subprocess.run(["open", self.settings.todo_origin], check=False)

    def on_show_recordings(self, _item: Any) -> None:
        RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)
        subprocess.run(["open", str(RECORDINGS_DIR)], check=False)

    def on_open_keyboard_shortcuts(self, _item: Any) -> None:
        subprocess.run(
            ["open", "x-apple.systempreferences:com.apple.Keyboard-Settings.extension"],
            check=False,
        )

    def on_quit(self, _item: Any) -> None:
        report_state_quietly("stopped", "mlem was quit on the Mac", self.hotkey_text)
        rumps.quit_application()

    def run(self) -> None:
        virtual_key, modifiers = hotkey_codes(self.settings.hotkey)

        # The hotkey library sets attributes on the function it registers, which a bound method does not allow.
        def on_hotkey() -> None:
            self.on_hotkey()

        quickHotKey(virtualKey=virtual_key, modifierMask=modifiers)(on_hotkey)
        self.mac_app_observer = listen_to_mac_app(self.on_mac_app_asked)
        self.show("starting", "Starting...")
        # A menu-bar helper: no Dock icon and no app menu.
        AppKit.NSApplication.sharedApplication().setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)
        self.app.run()


def ask_for_microphone() -> None:
    """Open the microphone for a moment, so macOS asks about it when mlem first opens, not at the first shortcut."""
    try:
        with sounddevice.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32"):
            pause(0.5)
    except (sounddevice.PortAudioError, OSError) as error:
        say(f"Could not open the microphone to ask for it: {error}")
        return
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    MICROPHONE_ASKED_FILE.touch()


def microphone_permission() -> str:
    """What macOS says about mlem and the microphone: allowed, denied, restricted, not asked, or unknown."""
    if AppKit is None:
        return "unknown"
    bundle = AppKit.NSBundle.bundleWithPath_("/System/Library/Frameworks/AVFoundation.framework")
    if bundle is None or not bundle.load():
        return "unknown"
    capture_device = AppKit.NSClassFromString("AVCaptureDevice")
    try:
        # "soun" is AVMediaTypeAudio.
        status = int(capture_device.authorizationStatusForMediaType_("soun"))
    except (AttributeError, TypeError, ValueError):
        return "unknown"
    return MICROPHONE_PERMISSIONS.get(status, "unknown")


def input_devices() -> list[dict[str, Any]]:
    return [dict(device) for device in sounddevice.query_devices() if device["max_input_channels"] > 0]


def chosen_input_device() -> int | None:
    """The microphone mlem switched to, if it is still there; None means the Mac's default microphone."""
    try:
        name = INPUT_DEVICE_FILE.read_text().strip()
    except OSError:
        return None
    return next((device["index"] for device in input_devices() if device["name"] == name), None)


def input_device_name(device: int | None) -> str:
    try:
        return str(sounddevice.query_devices(device, kind="input")["name"])
    except (sounddevice.PortAudioError, ValueError):
        return "no microphone"


def listen_level(device: int) -> float:
    """The loudest sample a microphone gives in a moment, or -1 if it cannot be opened."""
    try:
        with sounddevice.InputStream(device=device, samplerate=SAMPLE_RATE, channels=1, dtype="float32") as stream:
            samples, _overflowed = stream.read(int(SAMPLE_RATE * PROBE_SECONDS))
    except (sounddevice.PortAudioError, OSError):
        return -1.0
    return float(np.max(np.abs(samples))) if samples.size else 0.0


def describe_level(level: float) -> str:
    if level < 0:
        return "could not open"
    return "silent" if level == 0 else "hears sound"


def restart_audio() -> None:
    """Start PortAudio over: it learns of microphones that came or went, a new default, and a changed permission
    only when it starts. Only while no microphone is open."""
    sounddevice._terminate()
    sounddevice._initialize()


def choose_microphone(name: str | None) -> None:
    """Listen to this microphone from now on; None goes back to the Mac's default one."""
    if name is None:
        INPUT_DEVICE_FILE.unlink(missing_ok=True)
        return
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    INPUT_DEVICE_FILE.write_text(name)


def microphone_choices() -> list[tuple[str, str | None, bool]]:
    """What the Microphone menu lists: the Mac's default (naming the microphone it is now), then each microphone.

    Each is its title (made unique, as menu titles must be), the microphone's name (None for the Mac's default), and
    whether mlem listens to it.
    """
    chosen = chosen_input_device()
    choices: list[tuple[str, str | None, bool]] = [
        (f"Mac's default ({input_device_name(None)})", None, chosen is None)
    ]
    titles = {choices[0][0]}
    for device in input_devices():
        title, count = device["name"], 2
        while title in titles:
            title, count = f"{device['name']} ({count})", count + 1
        titles.add(title)
        choices.append((title, device["name"], device["index"] == chosen))
    return choices


def check_microphones(hotkey: str) -> tuple[bool, str]:
    """After a recording of pure silence: find out why, and switch to a microphone that hears something if there is
    one. Answers whether mlem can listen again, and what to tell the owner."""
    restart_audio()
    permission = microphone_permission()
    if permission in ("denied", "restricted"):
        return False, mic_blocked_advice()
    current = input_device_name(chosen_input_device())
    levels = [(device["name"], listen_level(device["index"])) for device in input_devices()]
    found = "; ".join(f"{name}: {describe_level(level)}" for name, level in levels) or "none found"
    heard = [(name, level) for name, level in levels if level > 0]
    if not heard:
        if permission == "allowed":
            return False, (
                "Every microphone gave only silence, though your Mac lets mlem use them. Check the input level in "
                f"System Settings, Sound, Input. (Microphones: {found}.)"
            )
        return False, f"{mic_blocked_advice()} (Microphones: {found}. Permission: {permission}.)"
    # The Mac's own microphone first, else the loudest.
    name = max(heard, key=lambda entry: ("MacBook" in entry[0] or "Built-in" in entry[0], entry[1]))[0]
    choose_microphone(name)
    if name == current:
        return True, f"“{name}” hears sound now. Press {hotkey} and try again."
    return True, (
        f"mlem was listening to “{current}”, which gave only silence, so it now listens to “{name}”. Press {hotkey} "
        f"and try again. (Microphones: {found}.)"
    )


def started_by_app() -> bool:
    """Whether mlem.app started this mlem (app.sh says so), so macOS asks about the microphone for mlem itself."""
    return os.environ.get("MLEM_IN_APP") == "1"


def mic_blocked_advice() -> str:
    return MIC_BLOCKED_IN_APP if started_by_app() else MIC_BLOCKED_OUTSIDE_APP


# -- mlem as its own Mac app -----------------------------------------------------------


def run_tool(command: list[str]) -> None:
    try:
        result = subprocess.run(command, capture_output=True, text=True, check=False)
    except OSError as error:
        raise MlemError(f"{command[0]} could not run to make mlem's app: {error}") from error
    if result.returncode != 0:
        raise MlemError(f"{command[0]} could not make mlem's app: {result.stderr.strip() or result.returncode}")


def built_app_version() -> str | None:
    try:
        info = plistlib.loads((APP_BUNDLE / "Contents" / "Info.plist").read_bytes())
    except (OSError, ValueError, ExpatError):
        return None
    version = info.get("MlemAppVersion")
    return version if isinstance(version, str) else None


def make_app(run: Callable[[list[str]], None] = run_tool) -> bool:
    """Build mlem.app next to this file, unless this version of it is built already; answers whether it built one.

    osacompile makes the app from APP_SCRIPT; then it is named mlem, kept out of the Dock, given the reason it wants
    the microphone and mlem's icon, and signed again (as this Mac's own), since changing it undoes osacompile's
    signature.
    """
    if built_app_version() == APP_VERSION:
        return False
    shutil.rmtree(APP_BUNDLE, ignore_errors=True)
    with tempfile.TemporaryDirectory() as scratch:
        source = Path(scratch) / "mlem.applescript"
        source.write_text(APP_SCRIPT)
        run(["osacompile", "-s", "-o", str(APP_BUNDLE), str(source)])
    contents = APP_BUNDLE / "Contents"
    info = plistlib.loads((contents / "Info.plist").read_bytes())
    info.update(
        {
            "CFBundleIdentifier": APP_ID,
            "CFBundleName": "mlem",
            "CFBundleDisplayName": "mlem",
            "LSUIElement": True,
            "NSMicrophoneUsageDescription": MICROPHONE_REASON,
            "MlemAppVersion": APP_VERSION,
        }
    )
    if APP_ICON.exists():
        # The asset catalog osacompile adds would win over the icon file, so it goes.
        info.pop("CFBundleIconName", None)
        (contents / "Resources" / "Assets.car").unlink(missing_ok=True)
        shutil.copyfile(APP_ICON, contents / "Resources" / "mlem.icns")
        info["CFBundleIconFile"] = "mlem"
    (contents / "Info.plist").write_bytes(plistlib.dumps(info))
    run(["codesign", "--force", "--sign", "-", str(APP_BUNDLE)])
    return True


def set_start_at_login(is_on: bool) -> None:
    """Open mlem.app at login (a login item the Mac lists under mlem), or stop doing so."""
    if not is_on:
        LOGIN_ITEM.unlink(missing_ok=True)
        return
    item = plistlib.dumps(
        {
            "Label": APP_ID,
            "ProgramArguments": ["/usr/bin/open", str(APP_BUNDLE)],
            "RunAtLoad": True,
            "AssociatedBundleIdentifiers": [APP_ID],
        }
    )
    if LOGIN_ITEM.exists() and LOGIN_ITEM.read_bytes() == item:
        return
    LOGIN_ITEM.parent.mkdir(parents=True, exist_ok=True)
    LOGIN_ITEM.write_bytes(item)


def report_state_quietly(state: str, detail: str, hotkey: str) -> None:
    try:
        report_state(state, detail, hotkey)
    except MlemError as error:
        say(f"Could not tell the list mlem is stopping: {error}")


def hold_single_instance() -> Any:
    """Keep a second copy of mlem from starting; answers the open lock file, which must stay open."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    lock = LOCK_FILE.open("w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as error:
        raise MlemError("mlem is already running (look for it in the menu bar).") from error
    lock.write(str(os.getpid()))
    lock.flush()
    return lock


def require_mac_parts() -> None:
    if MAC_PARTS_MISSING:
        raise MlemError(f"This needs mlem's Mac parts, which are not installed ({MAC_PARTS_MISSING}). Run install.sh.")


# -- commands ------------------------------------------------------------------


def command_join(args: argparse.Namespace) -> None:
    connection = join(args.code)
    say(f"Connected to your list as “{connection.name}”.")


def command_download_model(_args: argparse.Namespace) -> None:
    require_mac_parts()
    settings = load_settings()
    model = SpeechModel(settings.speech_model, settings.language)
    if model.is_downloaded():
        say("The speech model is already on this Mac.")
        return
    say(f"Downloading the speech model ({settings.speech_model}, about 1.6 GB, once)...")
    model.download()
    say("Loading it once to check it works...")
    model.warm_up()
    say("The speech model is ready.")


def command_run(_args: argparse.Namespace) -> None:
    require_mac_parts()
    settings = load_settings()
    load_connection()
    lock = hold_single_instance()
    say(f"mlem {HELPER_VERSION} starting; press {describe_hotkey(settings.hotkey)} to talk.")
    MlemApp(settings).run()
    lock.close()


def command_send(args: argparse.Namespace) -> None:
    text = " ".join(args.words).strip()
    if not text:
        raise MlemError("Say what to send, like: mlem.py send buy milk and call the dentist")
    answer = send_voice_note(
        {
            "text": text,
            "device": device_name(),
            "heard_at": utc_now_iso(),
            "client_ref": uuid.uuid4().hex,
        }
    )
    say(describe_tasks(answer))


def command_note(args: argparse.Namespace) -> None:
    text = " ".join(args.words).strip()
    if not text:
        raise MlemError("Say what the note says, like: mlem.py note the gate code is 4412")
    note = {"text": text, "device": device_name()}
    if args.color:
        note["color"] = args.color
    send_sticky_note(note)
    say(f"Added to your sticky notes: {text}")


def command_hear(args: argparse.Namespace) -> None:
    require_mac_parts()
    settings = load_settings()
    path = Path(args.wav).expanduser()
    audio = load_recording(path)
    model = SpeechModel(settings.speech_model, settings.language)
    started = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
    if audio is None:
        result = mlx_whisper.transcribe(str(path), path_or_hf_repo=settings.speech_model, language=settings.language)
        text, language, duration = (
            str(result.get("text", "")).strip(),
            result.get("language"),
            None,
        )
    else:
        text, language = model.transcribe(audio)
        duration = round(audio.size / SAMPLE_RATE, 1)
    say(f"Heard: {text}")
    if not text:
        return
    note = {
        "text": text,
        "device": device_name(),
        "heard_at": started.isoformat(timespec="seconds"),
        "duration_seconds": duration,
        "speech_model": settings.speech_model,
        "language": language,
        "recording": str(path.resolve()),
        "client_ref": uuid.uuid4().hex,
    }
    answer = send_voice_note(note)
    record_outcome(note, answer)
    say(describe_tasks(answer))


def command_make_app(_args: argparse.Namespace) -> None:
    settings = load_settings()
    if make_app():
        say(f"Made mlem's app: {APP_BUNDLE}")
    set_start_at_login(settings.start_at_login)


def command_status(_args: argparse.Namespace) -> None:
    settings = load_settings()
    say(f"Your list: {settings.todo_origin}")
    try:
        connection = load_connection()
        say(f"Connected as “{connection.name}” since {connection.joined_at}.")
    except MlemError as error:
        say(str(error))
    say(f"Hotkey: {describe_hotkey(settings.hotkey)}")
    if not MAC_PARTS_MISSING:
        say(f"Microphone: {input_device_name(chosen_input_device())} (permission: {microphone_permission()})")
    say(f"mlem's app: {APP_BUNDLE if built_app_version() else 'not made yet (start.sh makes it)'}")
    say(f"Starts at login: {'yes' if LOGIN_ITEM.exists() else 'no'}")
    model = SpeechModel(settings.speech_model, settings.language)
    say(f"Speech model: {settings.speech_model} ({'on this Mac' if model.is_downloaded() else 'not downloaded yet'})")
    recordings = len(list(RECORDINGS_DIR.glob("*.wav"))) if RECORDINGS_DIR.exists() else 0
    waiting = len(list(OUTBOX_DIR.glob("*.json"))) if OUTBOX_DIR.exists() else 0
    waiting += len(list(STICKY_OUTBOX_DIR.glob("*.json"))) if STICKY_OUTBOX_DIR.exists() else 0
    say(f"Recordings kept: {recordings} in {RECORDINGS_DIR}")
    say(f"Notes waiting to reach your list: {waiting}")


def main() -> int:
    parser = argparse.ArgumentParser(prog="mlem", description="Say your to-dos; they land on your list.")
    commands = parser.add_subparsers(dest="command", required=True)
    join_parser = commands.add_parser("join", help="connect to your list with a setup command's one-time code")
    join_parser.add_argument("code")
    join_parser.set_defaults(handler=command_join)
    commands.add_parser("download-model", help="download the speech model").set_defaults(
        handler=command_download_model
    )
    commands.add_parser("run", help="the menu-bar helper").set_defaults(handler=command_run)
    send_parser = commands.add_parser("send", help="send typed words as if you had said them")
    send_parser.add_argument("words", nargs="+")
    send_parser.set_defaults(handler=command_send)
    note_parser = commands.add_parser("note", help="put typed words on your sticky notes board")
    note_parser.add_argument("--color", choices=list(NOTE_COLORS), help="the note's colour (yellow when left out)")
    note_parser.add_argument("words", nargs="+")
    note_parser.set_defaults(handler=command_note)
    hear_parser = commands.add_parser("hear", help="turn a recording into text and send it")
    hear_parser.add_argument("wav")
    hear_parser.set_defaults(handler=command_hear)
    commands.add_parser("make-app", help="build mlem.app and start it at login").set_defaults(handler=command_make_app)
    commands.add_parser("status", help="show how mlem is set up").set_defaults(handler=command_status)
    args = parser.parse_args()
    logging.basicConfig(stream=sys.stdout, level=logging.INFO, format="[%(asctime)s] %(message)s", datefmt="%H:%M:%S")
    try:
        args.handler(args)
    except MlemError as error:
        say(str(error))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
