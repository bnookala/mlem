"""mlem, the voice helper, without its Mac parts: settings and its key, the hotkey, telling speech from silence,
keeping recordings, talking to the list (retries, refusals), joining, the outbox, and reporting what it is doing.

The list it talks to is the real To-do app on a temporary store, behind a stand-in for the share gateway that admits
mlem's key the way the real one does. Nothing here touches the Mac's state: every path mlem keeps things under points
into the test's temporary folder.
"""

import json
import os
import plistlib
import queue
import socket
import stat
import subprocess
import threading
import time
import wave
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta, timezone
from functools import reduce
from operator import or_
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import mlem
import numpy as np
import pytest
from imbue.mngr.utils.polling import wait_for
from werkzeug.serving import make_server
from werkzeug.wrappers import Request, Response

from todo import runner
from todo.models import NOTE_COLORS as BOARD_NOTE_COLORS
from todo.store import SplitTask, TodoStore
from todo.transcriptions import Transcriptions

TOKEN = "tok-mlem"
MLEM_IDENTITY = json.dumps({"owner": False, "agent_id": "va-mlem", "agent_name": "mlem on Test Mac", "granter": "user:u1"})
CHUNK = int(mlem.SAMPLE_RATE * mlem.CHUNK_SECONDS)

# The Carbon key codes and modifier flags quickmachotkey's constants carry on a Mac.
CARBON = SimpleNamespace(
    kVK_Space=0x31, kVK_Return=0x24, kVK_Tab=0x30, kVK_ANSI_K=0x28, kVK_ANSI_V=0x09, kVK_F5=0x60,
    cmdKey=0x0100, shiftKey=0x0200, optionKey=0x0800, controlKey=0x1000,
)


class StandIn:
    """The workspace as mlem reaches it from the Mac.

    ``/_agent/join`` trades a code for a key; ``/scripted`` answers what a test lines up; everything else goes
    through a stand-in for the share gateway to the real To-do app, which admits only mlem's key and tells the app
    which agent is calling, as the real gateway does.
    """

    def __init__(self) -> None:
        self.joins: list[dict[str, Any]] = []
        self.join_answer: dict[str, Any] = {"token": TOKEN, "agent_id": "va-mlem", "name": "mlem on Test Mac"}
        self.scripted: list[tuple[int, str, dict[str, str]]] = []
        self.scripted_requests: list[dict[str, Any]] = []

    def __call__(self, environ: dict[str, Any], start_response: Callable[..., Any]) -> Any:
        request = Request(environ)
        if request.path == "/_agent/join":
            self.joins.append(json.loads(request.get_data(as_text=True)))
            return Response(json.dumps(self.join_answer), mimetype="application/json")(environ, start_response)
        if request.path == "/scripted":
            self.scripted_requests.append(
                {"method": request.method, "headers": dict(request.headers), "body": request.get_data(as_text=True)}
            )
            status, body, headers = self.scripted.pop(0)
            return Response(body, status=status, headers=headers)(environ, start_response)
        if request.headers.get("Authorization") != f"Bearer {TOKEN}":
            refusal = json.dumps({"detail": "This key does not open the workspace."})
            return Response(refusal, status=401, mimetype="application/json")(environ, start_response)
        environ.pop("HTTP_AUTHORIZATION")
        environ["HTTP_X_IMBUE_IDENTITY"] = MLEM_IDENTITY
        return runner.app(environ, start_response)


@pytest.fixture
def stand_in() -> StandIn:
    return StandIn()


@pytest.fixture
def origin(stand_in: StandIn) -> Iterator[str]:
    server = make_server("127.0.0.1", 0, stand_in, threaded=True)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture
def unreachable() -> str:
    """An address nothing listens on."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    return f"http://127.0.0.1:{port}"


@pytest.fixture
def pauses(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """mlem's pauses between tries, taken note of instead of waited out."""
    taken: list[float] = []
    monkeypatch.setattr(mlem, "pause", taken.append)
    return taken


@pytest.fixture(autouse=True)
def mlem_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Everything mlem keeps, under the test's temporary folder; and the Mac's name."""
    state = tmp_path / "mlem-state"
    monkeypatch.setattr(mlem, "STATE_DIR", state)
    monkeypatch.setattr(mlem, "CONNECTION_FILE", state / "connection.json")
    monkeypatch.setattr(mlem, "KEY_FILE", state / "agent_key")
    monkeypatch.setattr(mlem, "RECORDINGS_DIR", state / "recordings")
    monkeypatch.setattr(mlem, "OUTBOX_DIR", state / "outbox")
    monkeypatch.setattr(mlem, "STICKY_OUTBOX_DIR", state / "sticky-outbox")
    monkeypatch.setattr(mlem, "LOCK_FILE", state / "mlem.lock")
    monkeypatch.setattr(mlem, "SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(mlem, "MICROPHONE_ASKED_FILE", state / "asked-for-microphone")
    monkeypatch.setattr(mlem, "INPUT_DEVICE_FILE", state / "input_device")
    monkeypatch.setattr(mlem, "NOTE_COLOR_FILE", state / "note_color")
    monkeypatch.setattr(mlem, "WAKE_FILE", state / "wake_word")
    monkeypatch.setattr(mlem, "TAUGHT_FILE", state / "wake_taught.json")
    monkeypatch.setattr(mlem, "RECENT_FILE", state / "recent_added.json")
    monkeypatch.setattr(mlem, "APP_BUNDLE", tmp_path / "mlem-folder" / "mlem.app")
    monkeypatch.setattr(mlem, "APP_ICON", tmp_path / "mlem-folder" / "icons" / "mlem.icns")
    monkeypatch.setattr(mlem, "LOGIN_ITEM", tmp_path / "LaunchAgents" / "local.mlem.plist")
    monkeypatch.setattr(mlem, "device_name", lambda: "Test Mac")
    monkeypatch.delenv("MLEM_IN_APP", raising=False)
    return state


def _write_settings(todo_origin: str, auth_origin: str | None = None, **extra: Any) -> None:
    raw = {"todo_origin": todo_origin + "/", "auth_origin": (auth_origin or todo_origin) + "/", **extra}
    mlem.SETTINGS_FILE.write_text(json.dumps(raw))


def _connect(token: str = TOKEN) -> None:
    mlem.write_private(mlem.CONNECTION_FILE, json.dumps({"token": token, "agent_id": "va-mlem", "name": "mlem on Test Mac"}))


@pytest.fixture
def connected(origin: str) -> str:
    """mlem set up and joined, pointing at the stand-in workspace."""
    _write_settings(origin)
    _connect()
    return origin


@pytest.fixture
def splits(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Stands in for Claude in the app: one task per sentence."""
    calls: list[str] = []

    def split(text: str, projects: list[str] | None = None) -> list[SplitTask]:
        calls.append(text)
        return [SplitTask(title=part.strip(), said=part.strip(), notes="") for part in text.split(".") if part.strip()]

    monkeypatch.setattr(runner, "split_voice_note", split)
    return calls


def _note(text: str = "Email Sarah the deck. Book the dentist.", **extra: Any) -> dict[str, Any]:
    return {
        "text": text,
        "device": "Test Mac",
        "heard_at": "2026-11-08T22:10:00+00:00",
        "duration_seconds": 4.2,
        "speech_model": "mlx-community/whisper-large-v3-turbo",
        "language": "en",
        "client_ref": "ref-" + text[:12].replace(" ", "-"),
        **extra,
    }


# -- without the Mac parts -------------------------------------------------------


def test_mlem_loads_without_its_mac_parts_and_says_so_when_a_command_needs_them() -> None:
    assert mlem.MAC_PARTS_MISSING

    with pytest.raises(mlem.MlemError, match="Mac parts, which are not installed .* Run install.sh"):
        mlem.require_mac_parts()


# -- settings and the key ----------------------------------------------------------


def test_settings_fill_in_what_they_leave_out(origin: str) -> None:
    _write_settings(origin)

    settings = mlem.load_settings()

    assert (settings.todo_origin, settings.auth_origin) == (origin, origin)
    assert (settings.hotkey, settings.speech_model, settings.language) == (
        "control+option+v", "mlx-community/whisper-large-v3-turbo", None,
    )
    assert (settings.stop_after_silence_seconds, settings.longest_recording_seconds) == (3.5, 300.0)
    assert settings.start_at_login


@pytest.mark.parametrize("content", [None, "{not json", '{"auth_origin": "https://a"}'], ids=["missing", "garbled", "no-list"])
def test_settings_that_cannot_be_read_say_which_file(content: str | None) -> None:
    if content is not None:
        mlem.SETTINGS_FILE.write_text(content)

    with pytest.raises(mlem.MlemError, match="settings file .*settings.json.* could not be read"):
        mlem.load_settings()


def test_a_missing_or_garbled_key_says_what_to_do() -> None:
    with pytest.raises(mlem.MlemError, match="not connected to your list yet. Run install.sh"):
        mlem.load_connection()

    mlem.write_private(mlem.CONNECTION_FILE, '{"name": "no token"}')
    with pytest.raises(mlem.MlemError, match="connection file .* could not be read"):
        mlem.load_connection()


def test_private_files_are_readable_only_by_their_owner(mlem_home: Path) -> None:
    mlem.write_private(mlem_home / "deep" / "secret.json", '{"token": "x"}')

    path = mlem_home / "deep" / "secret.json"
    assert path.read_text() == '{"token": "x"}'
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert list(path.parent.iterdir()) == [path]


# -- the hotkey ----------------------------------------------------------------------


@pytest.fixture
def carbon(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mlem, "hotkey_constants", CARBON)
    monkeypatch.setattr(mlem, "mask", lambda *flags: reduce(or_, flags, 0))


@pytest.mark.parametrize(
    "hotkey, described",
    [
        ("control+option+space", "Control-Option-Space"),
        (" Ctrl + Alt + Space ", "Control-Option-Space"),
        ("cmd+shift+k", "Command-Shift-K"),
        ("option+f5", "Option-F5"),
    ],
)
def test_a_hotkey_is_described_in_the_macs_words(hotkey: str, described: str) -> None:
    assert mlem.describe_hotkey(hotkey) == described


@pytest.mark.usefixtures("carbon")
@pytest.mark.parametrize(
    "hotkey, codes",
    [
        ("control+option+v", (0x09, 0x1800)),
        ("control+option+space", (0x31, 0x1800)),
        ("cmd+shift+k", (0x28, 0x0300)),
        ("ctrl+return", (0x24, 0x1000)),
        ("option+tab", (0x30, 0x0800)),
        ("command+f5", (0x60, 0x0100)),
    ],
)
def test_a_hotkey_becomes_the_codes_the_mac_registers(hotkey: str, codes: tuple[int, int]) -> None:
    assert mlem.hotkey_codes(hotkey) == codes


@pytest.mark.usefixtures("carbon")
@pytest.mark.parametrize(
    "hotkey, message",
    [
        ("space", "needs at least one modifier and a key"),
        ("", "needs at least one modifier and a key"),
        ("hyper+space", "Unknown modifier 'hyper'"),
        ("control+banana", "Unknown key 'banana'"),
    ],
)
def test_a_hotkey_mlem_cannot_register_is_refused_with_the_reason(hotkey: str, message: str) -> None:
    with pytest.raises(mlem.MlemError, match=message):
        mlem.hotkey_codes(hotkey)


def test_mlem_notices_when_macos_itself_uses_control_option_space(monkeypatch: pytest.MonkeyPatch) -> None:
    exported: dict[str, Any] = {"AppleSymbolicHotKeys": {"61": {"enabled": True}}}
    asked: list[list[str]] = []

    def defaults(command: list[str], **_: Any) -> subprocess.CompletedProcess[bytes]:
        asked.append(command)
        return subprocess.CompletedProcess(command, 0, stdout=plistlib.dumps(exported))

    monkeypatch.setattr(mlem, "subprocess", SimpleNamespace(run=defaults, CalledProcessError=subprocess.CalledProcessError))

    assert mlem.system_uses_hotkey("control+option+space") is True
    assert mlem.system_uses_hotkey("option+control+space") is True
    assert asked[0] == ["defaults", "export", "com.apple.symbolichotkeys", "-"]
    exported["AppleSymbolicHotKeys"]["61"]["enabled"] = False
    assert mlem.system_uses_hotkey("control+option+space") is False
    asked.clear()
    assert mlem.system_uses_hotkey("cmd+shift+k") is False
    assert asked == []


def test_without_macos_settings_to_read_the_hotkey_is_taken_as_free(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(command: list[str], **_: Any) -> subprocess.CompletedProcess[bytes]:
        raise FileNotFoundError("defaults")

    monkeypatch.setattr(mlem, "subprocess", SimpleNamespace(run=missing, CalledProcessError=subprocess.CalledProcessError))

    assert mlem.system_uses_hotkey("control+option+space") is False


# -- telling speech from silence -------------------------------------------------------


def _feed(detector: Any, segments: list[tuple[str, float]], now: float, rng: np.random.Generator) -> tuple[list[str | None], float]:
    """Feed the detector room noise and speech in chunks, as the microphone would; answers each moment's verdict."""
    verdicts: list[str | None] = []
    for kind, seconds in segments:
        for _ in range(round(seconds / mlem.CHUNK_SECONDS)):
            samples = rng.normal(0, 0.002, CHUNK)
            if kind == "speech":
                samples += 0.1 * np.sin(2 * np.pi * 220 * np.arange(CHUNK) / mlem.SAMPLE_RATE)
            elif kind == "soft speech":
                samples += 0.04 * np.sin(2 * np.pi * 220 * np.arange(CHUNK) / mlem.SAMPLE_RATE)
            elif kind == "start sound":
                samples += 0.15 * np.sin(2 * np.pi * 1200 * np.arange(CHUNK) / mlem.SAMPLE_RATE)
            elif kind == "loud room":
                samples = rng.normal(0, 0.03, CHUNK)
            detector.feed(samples.astype(np.float32), now)
            now += mlem.CHUNK_SECONDS
            verdicts.append(detector.reason_to_stop(now))
    return verdicts, now


def test_a_recording_stops_after_the_speaker_pauses() -> None:
    rng = np.random.default_rng(1)
    detector = mlem.SpeechDetector(stop_after_silence_seconds=2.0, longest_recording_seconds=300, started_at=0.0)

    verdicts, now = _feed(detector, [("room", 0.5), ("speech", 3.0), ("room", 1.5)], 0.0, rng)
    assert detector.heard_speech
    assert set(verdicts) == {None}
    assert detector.first_speech_at == pytest.approx(0.5)

    assert detector.last_speech_at == pytest.approx(3.4)

    verdicts, now = _feed(detector, [("room", 0.6)], now, rng)
    assert verdicts[:2] == [None, None]
    assert verdicts[-1] == "pause"


def test_a_pause_to_think_mid_sentence_does_not_end_the_recording() -> None:
    rng = np.random.default_rng(5)
    detector = mlem.SpeechDetector(mlem.STOP_AFTER_SILENCE_SECONDS, 300, 0.0)

    # "Add a task to the..." three seconds of thinking, "...dentist".
    verdicts, now = _feed(detector, [("room", 0.5), ("speech", 1.5), ("room", 3.0), ("speech", 1.0)], 0.0, rng)
    assert set(verdicts) == {None}

    verdicts, _ = _feed(detector, [("room", mlem.STOP_AFTER_SILENCE_SECONDS + 0.1)], now, rng)
    assert verdicts[-1] == "pause"
    assert set(verdicts[:-2]) == {None}


def test_mlems_own_start_sound_does_not_make_soft_speech_after_it_count_as_quiet() -> None:
    rng = np.random.default_rng(6)
    detector = mlem.SpeechDetector(mlem.STOP_AFTER_SILENCE_SECONDS, 300, 0.0)

    # The start sound plays through the first moments; then someone speaks softly, with the usual gaps between words.
    verdicts, _ = _feed(detector, [("start sound", 0.2), ("room", 0.1), *[("soft speech", 0.6), ("room", 0.2)] * 8], 0.0, rng)

    assert detector.heard_speech
    assert set(verdicts) == {None}
    assert detector.threshold == mlem.MIN_SPEECH_LEVEL


def test_a_room_read_again_as_the_recording_goes_lowers_a_bar_its_loud_first_moments_set() -> None:
    rng = np.random.default_rng(7)
    detector = mlem.SpeechDetector(mlem.STOP_AFTER_SILENCE_SECONDS, 300, 0.0)

    _feed(detector, [("start sound", 0.3)], 0.0, rng)
    loud_bar = detector.threshold
    _feed(detector, [("soft speech", 0.4), ("room", 0.8)], 0.3, rng)

    assert loud_bar > 0.2
    assert detector.threshold == mlem.MIN_SPEECH_LEVEL


def test_a_recording_where_nobody_speaks_stops_after_eight_seconds() -> None:
    rng = np.random.default_rng(2)
    detector = mlem.SpeechDetector(2.0, 300, 0.0)

    verdicts, _ = _feed(detector, [("room", mlem.NOTHING_HEARD_SECONDS + 0.1)], 0.0, rng)

    assert verdicts[-1] == "nothing"
    assert set(verdicts[:-2]) == {None}
    assert not detector.heard_speech
    assert detector.peak < mlem.MIN_PEAK_TO_TRANSCRIBE


def test_a_recording_stops_at_its_longest_even_mid_sentence() -> None:
    rng = np.random.default_rng(3)
    detector = mlem.SpeechDetector(2.0, 5.0, 0.0)

    verdicts, _ = _feed(detector, [("room", 0.5), ("speech", 5.0)], 0.0, rng)

    assert verdicts[-1] == "longest"
    assert "pause" not in verdicts


def test_a_loud_room_is_not_taken_for_speech() -> None:
    rng = np.random.default_rng(4)
    detector = mlem.SpeechDetector(2.0, 300, 0.0)

    _feed(detector, [("loud room", 3.0)], 0.0, rng)

    # The room measured in the first moments sets the bar: the same noise after them is not speech.
    assert detector.threshold > mlem.MIN_SPEECH_LEVEL
    assert not detector.heard_speech


def test_an_empty_moment_changes_nothing() -> None:
    detector = mlem.SpeechDetector(2.0, 300, 0.0)

    detector.feed(np.zeros(0, dtype=np.float32), 0.5)

    assert (detector.room_levels, detector.peak, detector.heard_speech) == ([], 0.0, False)
    assert detector.threshold == mlem.MIN_SPEECH_LEVEL


# -- keeping recordings ----------------------------------------------------------------


def test_a_recording_is_kept_as_a_wav_that_reads_back_the_same(mlem_home: Path) -> None:
    audio = (0.25 * np.sin(np.linspace(0, 200, mlem.SAMPLE_RATE))).astype(np.float32)
    started_at = datetime(2026, 11, 8, 22, 5, 9, tzinfo=timezone.utc)

    path = mlem.save_recording(audio, "abcdef0123456789", started_at)

    assert path.parent == mlem_home / "recordings"
    assert path.name == started_at.astimezone().strftime("%Y-%m-%d %H.%M.%S") + " abcdef01.wav"
    back = mlem.load_recording(path)
    assert back is not None
    assert back.size == audio.size
    assert float(np.max(np.abs(back - audio))) < 1e-3


def test_sound_past_full_scale_is_clipped_not_wrapped() -> None:
    path = mlem.save_recording(np.array([2.0, -2.0, 0.5], dtype=np.float32), "clip", datetime.now(timezone.utc))

    back = mlem.load_recording(path)

    assert back is not None
    assert back.tolist() == pytest.approx([32767 / 32768, -32767 / 32768, 16383 / 32768])


@pytest.mark.parametrize("rate, channels", [(44100, 1), (16000, 2)])
def test_a_wav_mlem_did_not_make_is_left_to_the_speech_model(tmp_path: Path, rate: int, channels: int) -> None:
    path = tmp_path / "other.wav"
    with wave.open(str(path), "wb") as file:
        file.setnchannels(channels)
        file.setsampwidth(2)
        file.setframerate(rate)
        file.writeframes(b"\x00\x00" * channels * 10)

    assert mlem.load_recording(path) is None


def test_what_a_recording_became_is_kept_next_to_it(tmp_path: Path) -> None:
    (tmp_path / "recordings").mkdir()
    recording = tmp_path / "recordings" / "2026-11-08 22.05.09 abcdef01.wav"
    note = _note(recording=str(recording))
    answer = {"voice_note": {"id": "vn_1"}, "tasks": [{"title": "Email Sarah the deck"}]}

    mlem.record_outcome(note, answer)
    assert json.loads(recording.with_suffix(".json").read_text()) == {"sent": note, "answer": answer}

    mlem.record_outcome(_note(), answer)
    assert sorted(path.name for path in recording.parent.iterdir()) == ["2026-11-08 22.05.09 abcdef01.json"]


@pytest.mark.parametrize(
    "titles, said",
    [
        ([], "Heard you, but found nothing to do in it."),
        (["Buy milk"], "Added 1 task: Buy milk"),
        (["a", "b", "c"], "Added 3 tasks: a; b; c"),
        (["a", "b", "c", "d"], "Added 4 tasks: a; b; c; ..."),
    ],
)
def test_a_notification_says_what_a_note_became(titles: list[str], said: str) -> None:
    assert mlem.describe_tasks({"tasks": [{"title": title} for title in titles]}) == said


def test_a_notification_counts_the_sticky_notes_a_voice_note_asked_for() -> None:
    answer = {"tasks": [{"title": "Call the plumber"}], "sticky_notes": [{"text": "The gate code is 4412"}]}

    assert mlem.describe_tasks(answer) == "Added 1 task and 1 sticky note: Call the plumber; The gate code is 4412"
    assert mlem.describe_tasks({"tasks": [], "sticky_notes": [{"text": "a"}, {"text": "b"}]}) == "Added 2 sticky notes: a; b"


def test_a_blocked_microphone_says_what_to_do_in_mlems_own_app_and_outside_it(monkeypatch: pytest.MonkeyPatch) -> None:
    assert mlem.mic_blocked_advice() == mlem.MIC_BLOCKED_OUTSIDE_APP
    assert "Run bash ~/mlem/start.sh instead: it opens mlem as its own app" in mlem.mic_blocked_advice()

    monkeypatch.setenv("MLEM_IN_APP", "1")

    assert mlem.mic_blocked_advice() == mlem.MIC_BLOCKED_IN_APP
    assert "Privacy & Security, Microphone, turn on mlem" in mlem.mic_blocked_advice()


# -- talking to the list -----------------------------------------------------------------


def test_a_list_that_is_starting_is_tried_again_after_the_wait_it_asks_for(
    origin: str, stand_in: StandIn, pauses: list[float]
) -> None:
    stand_in.scripted = [(503, "starting", {"Retry-After": "1.5"}), (200, '{"ok": true}', {})]

    answer = mlem.request_json("POST", origin + "/scripted", {"a": 1}, "tok")

    assert answer == {"ok": True}
    assert pauses == [1.5]
    assert [request["body"] for request in stand_in.scripted_requests] == ['{"a": 1}', '{"a": 1}']
    headers = stand_in.scripted_requests[0]["headers"]
    assert (headers["Authorization"], headers["Content-Type"], headers["User-Agent"]) == (
        "Bearer tok", "application/json", f"mlem/{mlem.HELPER_VERSION}",
    )


def test_a_list_that_stays_busy_is_given_up_on_after_three_tries(origin: str, stand_in: StandIn, pauses: list[float]) -> None:
    stand_in.scripted = [(503, "busy", {}), (429, "slow down", {"Retry-After": "600"}), (502, "bad gateway", {})]

    with pytest.raises(mlem.RequestFailedError) as raised:
        mlem.request_json("GET", origin + "/scripted", None, None)

    assert raised.value.status == 502
    assert raised.value.is_retryable
    assert str(raised.value) == "The list answered 502: bad gateway"
    # The second wait is the 429's Retry-After, capped at ten seconds.
    assert pauses == [2.0, 10.0]
    assert "Authorization" not in stand_in.scripted_requests[0]["headers"]


@pytest.mark.parametrize("status, is_key_refused", [(400, False), (401, True), (403, True), (404, False)])
def test_a_refusal_is_not_tried_again_and_says_why(
    origin: str, stand_in: StandIn, pauses: list[float], status: int, is_key_refused: bool
) -> None:
    stand_in.scripted = [(status, json.dumps({"detail": "Not like that"}), {"Content-Type": "application/json"})]

    with pytest.raises(mlem.RequestFailedError) as raised:
        mlem.request_json("POST", origin + "/scripted", {}, "tok")

    assert str(raised.value) == f"Not like that ({status})"
    assert (raised.value.is_retryable, raised.value.is_key_refused) == (False, is_key_refused)
    assert len(stand_in.scripted_requests) == 1
    assert pauses == []


def test_an_unreachable_list_is_tried_three_times(unreachable: str, pauses: list[float]) -> None:
    with pytest.raises(mlem.RequestFailedError, match="Could not reach your list") as raised:
        mlem.request_json("GET", unreachable + "/api/work", None, None)

    assert raised.value.status is None
    assert raised.value.is_retryable
    assert pauses == [2.0, 4.0]


def test_an_empty_answer_is_an_empty_object(origin: str, stand_in: StandIn) -> None:
    stand_in.scripted = [(200, "", {})]

    assert mlem.request_json("DELETE", origin + "/scripted", None, "tok") == {}


# -- joining -------------------------------------------------------------------------------


def test_joining_trades_the_code_for_a_key_kept_only_on_this_mac(origin: str, stand_in: StandIn, mlem_home: Path) -> None:
    _write_settings("https://todo.example", auth_origin=origin)

    connection = mlem.join("  JOIN-1234 \n")

    (sent,) = stand_in.joins
    public_key = (mlem_home / "agent_key.pub").read_text().strip()
    assert sent == {"code": "JOIN-1234", "public_key": public_key, "name": "mlem on Test Mac"}
    assert public_key.startswith("ssh-ed25519 ")
    assert (connection.token, connection.agent_id, connection.name) == (TOKEN, "va-mlem", "mlem on Test Mac")
    kept = json.loads(mlem.CONNECTION_FILE.read_text())
    assert (kept["token"], kept["agent_id"]) == (TOKEN, "va-mlem")
    assert stat.S_IMODE(mlem.CONNECTION_FILE.stat().st_mode) == 0o600
    assert stat.S_IMODE((mlem_home / "agent_key").stat().st_mode) == 0o600

    mlem.join("JOIN-5678")

    # Joining again from the same Mac keeps the same key.
    assert stand_in.joins[1]["public_key"] == public_key


def test_a_join_answer_without_a_key_is_an_error(origin: str, stand_in: StandIn) -> None:
    _write_settings(origin)
    stand_in.join_answer = {"agent_id": "va-mlem"}

    with pytest.raises(mlem.MlemError, match="accepted the code but sent back no key"):
        mlem.join("JOIN-1234")

    assert not mlem.CONNECTION_FILE.exists()


# -- notes reaching the list ------------------------------------------------------------------


@pytest.mark.usefixtures("connected")
def test_a_note_reaches_the_list_as_mlem_and_becomes_its_tasks(splits: list[str], store: TodoStore) -> None:
    note = _note(recording="/Users/kim/Library/Application Support/mlem/recordings/x.wav")

    answer = mlem.send_voice_note(note)

    assert [task["title"] for task in answer["tasks"]] == ["Email Sarah the deck", "Book the dentist"]
    kept = answer["voice_note"]
    assert (kept["submitted_by"], kept["device"], kept["raw"]) == ("mlem on Test Mac", "Test Mac", note)
    assert [task.added_by for task in store.list_tasks()] == ["Voice on Test Mac", "Voice on Test Mac"]


@pytest.mark.usefixtures("connected")
def test_a_note_sent_again_is_kept_once(splits: list[str], store: TodoStore) -> None:
    note = _note()

    first = mlem.send_voice_note(note)
    again = mlem.send_voice_note(note)

    assert again["voice_note"]["id"] == first["voice_note"]["id"]
    assert [task["id"] for task in again["tasks"]] == [task["id"] for task in first["tasks"]]
    assert len(store.list_voice_notes(10)) == 1
    assert len(store.list_tasks()) == 2
    assert splits == [note["text"]]


def test_a_key_the_workspace_no_longer_honours_is_reported_as_such(origin: str, pauses: list[float]) -> None:
    _write_settings(origin)
    _connect(token="revoked")

    with pytest.raises(mlem.RequestFailedError) as raised:
        mlem.send_voice_note(_note())

    assert raised.value.is_key_refused
    assert str(raised.value) == "This key does not open the workspace. (401)"
    assert pauses == []


@pytest.mark.usefixtures("connected")
def test_mlem_tells_the_list_what_it_is_doing(store: TodoStore) -> None:
    mlem.report_state("ready", "x" * 600, "Control-Option-Space")

    (helper,) = store.list_voice_helpers()
    assert (helper.agent_id, helper.name, helper.device, helper.state) == ("va-mlem", "mlem on Test Mac", "Test Mac", "ready")
    assert (helper.hotkey, helper.speech_model, helper.helper_version) == ("Control-Option-Space", "whisper-large-v3-turbo", mlem.HELPER_VERSION)
    assert helper.detail == "x" * 500


@pytest.mark.usefixtures("connected")
def test_send_types_a_note_as_if_it_were_said(splits: list[str], store: TodoStore) -> None:
    mlem.command_send(SimpleNamespace(words=["buy", "milk.", "Call", "mum"]))

    (note,) = store.list_voice_notes(5)
    assert note.text == "buy milk. Call mum"
    assert note.raw["client_ref"]
    assert [task.title for task in store.list_tasks()] == ["buy milk", "Call mum"]
    with pytest.raises(mlem.MlemError, match="Say what to send"):
        mlem.command_send(SimpleNamespace(words=["  "]))


@pytest.mark.usefixtures("connected")
def test_note_puts_typed_words_on_the_board_as_typed_on_this_mac(store: TodoStore) -> None:
    mlem.command_note(SimpleNamespace(words=["the", "gate", "code", "is", "4412"], color=None))

    (note,) = store.list_notes()
    assert (note.text, note.source, note.added_by) == ("the gate code is 4412", "typed", "Menu bar on Test Mac")
    with pytest.raises(mlem.MlemError, match="Say what the note says"):
        mlem.command_note(SimpleNamespace(words=["  "], color=None))


@pytest.mark.usefixtures("connected")
def test_note_puts_a_note_in_the_colour_asked_for(store: TodoStore) -> None:
    mlem.command_note(SimpleNamespace(words=["call", "mum"], color="pink"))
    mlem.command_note(SimpleNamespace(words=["bins", "out"], color=None))

    assert [(note.text, note.color) for note in store.list_notes()] == [("call mum", "pink"), ("bins out", "yellow")]


def test_the_colour_picked_beside_the_note_box_is_kept_for_the_next_notes() -> None:
    assert mlem.chosen_note_color() == "yellow"

    mlem.choose_note_color("green")

    assert mlem.chosen_note_color() == "green"
    assert stat.S_IMODE(mlem.NOTE_COLOR_FILE.stat().st_mode) == 0o600
    with pytest.raises(mlem.MlemError, match="not teal"):
        mlem.choose_note_color("teal")
    assert mlem.chosen_note_color() == "green"
    # A file mlem cannot read as a colour leaves notes yellow.
    mlem.NOTE_COLOR_FILE.write_text("chartreuse")
    assert mlem.chosen_note_color() == "yellow"


def test_the_note_colours_are_the_boards() -> None:
    assert list(mlem.NOTE_COLORS) == list(BOARD_NOTE_COLORS)


# -- the outbox ----------------------------------------------------------------------------------


def test_a_sticky_note_the_list_could_not_take_waits_and_goes_later(
    origin: str, unreachable: str, pauses: list[float], store: TodoStore
) -> None:
    _connect()
    path = mlem.save_sticky_to_outbox({"text": "Gate code 4412", "device": "Test Mac", "color": "blue"})
    assert stat.S_IMODE(path.stat().st_mode) == 0o600

    _write_settings(unreachable)
    assert mlem.flush_sticky_outbox() == 1
    assert store.list_notes() == []

    _write_settings(origin)
    assert mlem.flush_sticky_outbox() == 0
    assert [(note.text, note.color) for note in store.list_notes()] == [("Gate code 4412", "blue")]
    assert list(mlem.STICKY_OUTBOX_DIR.iterdir()) == []



def test_a_note_the_list_could_not_take_waits_in_the_outbox_and_goes_later(
    origin: str, unreachable: str, pauses: list[float], splits: list[str], store: TodoStore, tmp_path: Path
) -> None:
    _connect()
    recording = tmp_path / "rec.wav"
    first, second = _note("Water the plants.", recording=str(recording)), _note("Call the bank.")
    for age, note in ((60, first), (30, second)):
        path = mlem.save_to_outbox(note)
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        # The outbox sends the oldest first.
        os.utime(path, (time.time() - age, time.time() - age))
    sent: list[tuple[dict[str, Any], dict[str, Any]]] = []

    _write_settings(unreachable)
    assert mlem.flush_outbox(lambda note, answer: sent.append((note, answer))) == 2
    assert sent == []

    _write_settings(origin)
    assert mlem.flush_outbox(lambda note, answer: sent.append((note, answer))) == 0

    assert [note["text"] for note, _ in sent] == ["Water the plants.", "Call the bank."]
    assert [task.title for task in store.list_tasks()] == ["Water the plants", "Call the bank"]
    assert list(mlem.OUTBOX_DIR.iterdir()) == []
    assert json.loads(recording.with_suffix(".json").read_text())["answer"] == sent[0][1]


def test_a_note_the_list_refuses_stays_in_the_outbox_and_the_rest_still_go(
    connected: str, splits: list[str], store: TodoStore, pauses: list[float]
) -> None:
    # A field the list does not know: it refuses the note, and trying again would not change that.
    refused = {**_note("Refused."), "volume": 11}
    mlem.save_to_outbox(refused)
    (mlem.OUTBOX_DIR / "garbled.json").write_text("{not json")
    mlem.save_to_outbox(_note("Call the bank."))

    assert mlem.flush_outbox(lambda note, answer: None) == 2

    assert sorted(path.name for path in mlem.OUTBOX_DIR.iterdir()) == sorted([f"{refused['client_ref']}.json", "garbled.json"])
    assert [task.title for task in store.list_tasks()] == ["Call the bank"]


def test_an_empty_outbox_has_nothing_waiting() -> None:
    assert mlem.flush_outbox(lambda note, answer: None) == 0


# -- reporting --------------------------------------------------------------------------------------


def _until(condition: Callable[[], bool], seconds: float = 5.0) -> bool:
    deadline = time.monotonic() + seconds
    while not condition() and time.monotonic() < deadline:
        threading.Event().wait(0.02)
    return condition()


@pytest.mark.usefixtures("connected")
def test_the_reporter_reports_each_change_at_once_and_the_state_again_every_so_often(
    monkeypatch: pytest.MonkeyPatch, store: TodoStore
) -> None:
    reported: list[str] = []
    real_report = mlem.report_state

    def report(state: str, detail: str, hotkey: str) -> None:
        reported.append(state)
        real_report(state, detail, hotkey)

    monkeypatch.setattr(mlem, "report_state", report)
    monkeypatch.setattr(mlem, "REPORT_EVERY_SECONDS", 0.4)

    reporter = mlem.Reporter("Control-Option-Space")
    assert _until(lambda: reported[:1] == ["starting"])
    reporter.set("listening", "Listening...")
    assert _until(lambda: "listening" in reported)
    assert store.list_voice_helpers()[0].state == "listening"
    count = len(reported)
    assert _until(lambda: len(reported) > count)
    assert reported[-1] == "listening"
    assert reporter.key_refused is False

    _connect(token="revoked")
    reporter.set("ready")
    assert _until(lambda: reporter.key_refused)
    # Quiet from here: the same state, reported no more often than every five minutes once the test is over.
    _connect()
    monkeypatch.setattr(mlem, "REPORT_EVERY_SECONDS", 300)


@pytest.mark.usefixtures("connected")
def test_a_new_way_to_start_listening_is_reported_at_once_and_kept(monkeypatch: pytest.MonkeyPatch, store: TodoStore) -> None:
    reported: list[tuple[str, str]] = []
    real_report = mlem.report_state

    def report(state: str, detail: str, hotkey: str) -> None:
        reported.append((state, hotkey))
        real_report(state, detail, hotkey)

    monkeypatch.setattr(mlem, "report_state", report)
    reporter = mlem.Reporter("Control-Option-V")
    reporter.set("ready")
    assert _until(lambda: ("ready", "Control-Option-V") in reported)
    reporter.set_hotkey("Control-Option-V or “mlem mlem”")
    assert _until(lambda: reported[-1] == ("ready", "Control-Option-V or “mlem mlem”"))
    assert _until(lambda: any(helper.hotkey == "Control-Option-V or “mlem mlem”" for helper in store.list_voice_helpers()))


def test_the_list_hears_when_mlem_is_quit_even_if_it_cannot_be_reached(
    unreachable: str, pauses: list[float], caplog: pytest.LogCaptureFixture
) -> None:
    _write_settings(unreachable)
    _connect()
    caplog.set_level("INFO", logger="mlem")

    mlem.report_state_quietly("stopped", "mlem was quit on the Mac", "Control-Option-Space")

    assert "Could not tell the list mlem is stopping: Could not reach your list" in caplog.text


# -- finding a microphone that hears ---------------------------------------------------------------------


class FakeStream:
    def __init__(self, level: float) -> None:
        self.level = level

    def __enter__(self) -> "FakeStream":
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def read(self, frames: int) -> tuple[np.ndarray, bool]:
        return np.full((frames, 1), self.level, dtype=np.float32), False


class FakeSoundDevice:
    """sounddevice as mlem uses it, over microphones that each give one level (None: it cannot be opened)."""

    PortAudioError = type("PortAudioError", (Exception,), {})

    def __init__(self, microphones: list[tuple[str, float | None]]) -> None:
        self.microphones = microphones
        self.restarts = 0
        self.opened: list[int] = []

    def query_devices(self, device: int | None = None, kind: str | None = None) -> Any:
        listed = [{"index": index, "name": name, "max_input_channels": 1} for index, (name, _) in enumerate(self.microphones)]
        listed.append({"index": len(listed), "name": "MacBook Pro Speakers", "max_input_channels": 0})
        if kind == "input":
            return listed[0 if device is None else device]
        return listed

    def _terminate(self) -> None:
        self.restarts += 1

    def _initialize(self) -> None:
        return None

    def InputStream(self, device: int, **_settings: Any) -> FakeStream:  # noqa: N802 - sounddevice's name
        self.opened.append(device)
        level = self.microphones[device][1]
        if level is None:
            raise self.PortAudioError("cannot open")
        return FakeStream(level)


def _microphones(
    monkeypatch: pytest.MonkeyPatch, microphones: list[tuple[str, float | None]], permission: str = "allowed"
) -> FakeSoundDevice:
    fake = FakeSoundDevice(microphones)
    monkeypatch.setattr(mlem, "sounddevice", fake)
    monkeypatch.setattr(mlem, "microphone_permission", lambda: permission)
    return fake


def test_a_silent_default_microphone_is_swapped_for_one_that_hears(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _microphones(
        monkeypatch,
        [("Studio Display Microphone", 0.0), ("Loopback Audio", 0.9), ("MacBook Pro Microphone", 0.05), ("iPhone Microphone", None)],
    )

    is_fixed, message = mlem.check_microphones("Control-Option-V")

    assert is_fixed
    assert message.startswith(
        "mlem was listening to “Studio Display Microphone”, which gave only silence, so it now listens to "
        "“MacBook Pro Microphone”. Press Control-Option-V and try again."
    )
    assert "iPhone Microphone: could not open" in message
    # PortAudio starts over first, to see microphones and permissions as they are now.
    assert fake.restarts == 1
    assert mlem.INPUT_DEVICE_FILE.read_text() == "MacBook Pro Microphone"
    assert mlem.chosen_input_device() == 2
    assert mlem.input_device_name(mlem.chosen_input_device()) == "MacBook Pro Microphone"


def test_a_remembered_microphone_that_is_gone_falls_back_to_the_macs_default(monkeypatch: pytest.MonkeyPatch) -> None:
    _microphones(monkeypatch, [("MacBook Pro Microphone", 0.1)])
    assert mlem.chosen_input_device() is None

    mlem.STATE_DIR.mkdir(parents=True)
    mlem.INPUT_DEVICE_FILE.write_text("USB Headset")
    assert mlem.chosen_input_device() is None


def test_microphones_that_are_all_silent_though_allowed_point_at_the_input_level(monkeypatch: pytest.MonkeyPatch) -> None:
    _microphones(monkeypatch, [("MacBook Pro Microphone", 0.0)])

    is_fixed, message = mlem.check_microphones("Control-Option-V")

    assert not is_fixed
    assert message == (
        "Every microphone gave only silence, though your Mac lets mlem use them. Check the input level in "
        "System Settings, Sound, Input. (Microphones: MacBook Pro Microphone: silent.)"
    )
    assert not mlem.INPUT_DEVICE_FILE.exists()


def test_a_microphone_the_mac_keeps_from_mlem_is_not_tried(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MLEM_IN_APP", "1")
    fake = _microphones(monkeypatch, [("MacBook Pro Microphone", 0.0)], permission="denied")

    assert mlem.check_microphones("Control-Option-V") == (False, mlem.MIC_BLOCKED_IN_APP)
    assert fake.opened == []


def test_silence_without_word_from_the_mac_says_how_to_allow_the_microphone(monkeypatch: pytest.MonkeyPatch) -> None:
    _microphones(monkeypatch, [("MacBook Pro Microphone", 0.0)], permission="unknown")

    is_fixed, message = mlem.check_microphones("Control-Option-V")

    assert not is_fixed
    assert message == (
        f"{mlem.MIC_BLOCKED_OUTSIDE_APP} (Microphones: MacBook Pro Microphone: silent. Permission: unknown.)"
    )


def test_the_same_microphone_hearing_again_is_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    _microphones(monkeypatch, [("MacBook Pro Microphone", 0.2)])

    assert mlem.check_microphones("Control-Option-V") == (
        True, "“MacBook Pro Microphone” hears sound now. Press Control-Option-V and try again."
    )


def test_the_microphone_menu_lists_the_default_then_each_microphone_and_ticks_the_one_in_use(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _microphones(
        monkeypatch,
        [("MacBook Pro Microphone", 0.0), ("Opal C1 Audio Mic", 0.1), ("USB Audio", 0.1), ("USB Audio", 0.2)],
    )

    assert mlem.microphone_choices() == [
        ("Mac's default (MacBook Pro Microphone)", None, True),
        ("MacBook Pro Microphone", "MacBook Pro Microphone", False),
        ("Opal C1 Audio Mic", "Opal C1 Audio Mic", False),
        ("USB Audio", "USB Audio", False),
        ("USB Audio (2)", "USB Audio", False),
    ]

    mlem.choose_microphone("Opal C1 Audio Mic")
    assert [is_chosen for *_, is_chosen in mlem.microphone_choices()] == [False, False, True, False, False]
    assert mlem.chosen_input_device() == 1

    mlem.choose_microphone(None)
    assert not mlem.INPUT_DEVICE_FILE.exists()
    assert [is_chosen for *_, is_chosen in mlem.microphone_choices()] == [True, False, False, False, False]


def test_without_the_mac_parts_the_microphone_permission_is_unknown() -> None:
    assert mlem.microphone_permission() == "unknown"


# -- mlem as its own Mac app -------------------------------------------------------------------------------


class FakeTools:
    """osacompile and codesign as make_app runs them; osacompile lays out an applet the way the real one does."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.scripts: list[str] = []
        self.signed_info: list[dict[str, Any]] = []

    def __call__(self, command: list[str]) -> None:
        self.calls.append(command)
        bundle = mlem.APP_BUNDLE / "Contents"
        if command[0] == "osacompile":
            self.scripts.append(Path(command[-1]).read_text())
            (bundle / "MacOS").mkdir(parents=True)
            (bundle / "MacOS" / "applet").write_text("applet")
            (bundle / "Resources").mkdir()
            (bundle / "Resources" / "applet.icns").write_bytes(b"script icon")
            (bundle / "Resources" / "Assets.car").write_bytes(b"script icon catalog")
            applet_info = {
                "CFBundleExecutable": "applet",
                "CFBundleIdentifier": "com.apple.ScriptEditor.id.mlem",
                "CFBundleIconFile": "applet",
                "CFBundleIconName": "applet",
                "OSAAppletStayOpen": True,
            }
            (bundle / "Info.plist").write_bytes(plistlib.dumps(applet_info))
        if command[0] == "codesign":
            self.signed_info.append(plistlib.loads((bundle / "Info.plist").read_bytes()))


def test_mlem_is_made_into_its_own_app_that_asks_for_the_microphone_as_mlem() -> None:
    mlem.APP_ICON.parent.mkdir(parents=True)
    mlem.APP_ICON.write_bytes(b"mlem icon")
    tools = FakeTools()

    assert mlem.make_app(tools)

    bundle = str(mlem.APP_BUNDLE)
    assert [call[:4] for call in tools.calls] == [["osacompile", "-s", "-o", bundle], ["codesign", "--force", "--sign", "-"]]
    assert tools.calls[1] == ["codesign", "--force", "--sign", "-", bundle]
    # The app runs app.sh next to it to start mlem, check on it, and stop it.
    for what in ("start", "running", "stop"):
        assert f'my appScript("{what}")' in tools.scripts[0]
    assert 'quoted form of (mlemFolder & "/app.sh")' in tools.scripts[0]
    info = plistlib.loads((mlem.APP_BUNDLE / "Contents" / "Info.plist").read_bytes())
    assert info == {
        "CFBundleExecutable": "applet",
        "CFBundleIdentifier": "local.mlem",
        "CFBundleName": "mlem",
        "CFBundleDisplayName": "mlem",
        "CFBundleIconFile": "mlem",
        "LSUIElement": True,
        "NSMicrophoneUsageDescription": mlem.MICROPHONE_REASON,
        "MlemAppVersion": mlem.APP_VERSION,
        "OSAAppletStayOpen": True,
    }
    # Signed once everything about it is final, since any change after would undo the signature.
    assert tools.signed_info == [info]
    resources = mlem.APP_BUNDLE / "Contents" / "Resources"
    assert (resources / "mlem.icns").read_bytes() == b"mlem icon"
    assert not (resources / "Assets.car").exists()


def test_a_built_app_is_left_alone_so_the_mac_keeps_its_microphone_permission(monkeypatch: pytest.MonkeyPatch) -> None:
    mlem.make_app(FakeTools())
    again = FakeTools()

    assert not mlem.make_app(again)
    assert again.calls == []

    monkeypatch.setattr(mlem, "APP_VERSION", "2")
    newer = FakeTools()
    assert mlem.make_app(newer)
    assert [call[0] for call in newer.calls] == ["osacompile", "codesign"]
    assert plistlib.loads((mlem.APP_BUNDLE / "Contents" / "Info.plist").read_bytes())["MlemAppVersion"] == "2"


def test_a_tool_that_fails_to_make_the_app_says_why() -> None:
    with pytest.raises(mlem.MlemError, match="sh could not make mlem's app: no such script"):
        mlem.run_tool(["sh", "-c", "echo no such script >&2; exit 3"])
    with pytest.raises(mlem.MlemError, match="could not run to make mlem's app"):
        mlem.run_tool(["/no/such/osacompile"])


def test_mlem_starts_at_login_until_told_not_to() -> None:
    mlem.set_start_at_login(True)

    assert plistlib.loads(mlem.LOGIN_ITEM.read_bytes()) == {
        "Label": "local.mlem",
        "ProgramArguments": ["/usr/bin/open", str(mlem.APP_BUNDLE)],
        "RunAtLoad": True,
        "AssociatedBundleIdentifiers": ["local.mlem"],
    }
    written = mlem.LOGIN_ITEM.stat().st_mtime_ns
    mlem.set_start_at_login(True)
    assert mlem.LOGIN_ITEM.stat().st_mtime_ns == written

    mlem.set_start_at_login(False)
    assert not mlem.LOGIN_ITEM.exists()
    mlem.set_start_at_login(False)


def test_make_app_follows_the_start_at_login_setting(origin: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mlem, "make_app", lambda: False)
    _write_settings(origin)
    mlem.command_make_app(SimpleNamespace())
    assert mlem.LOGIN_ITEM.exists()

    _write_settings(origin, start_at_login=False)
    mlem.command_make_app(SimpleNamespace())
    assert not mlem.LOGIN_ITEM.exists()


def _app_sh(folder: Path, home: Path, what: str) -> int:
    environment = {**os.environ, "HOME": str(home)}
    return subprocess.run(["bash", str(folder / "app.sh"), what], env=environment, timeout=10, check=False).returncode


def test_the_app_starts_mlem_as_its_own_restarts_it_and_stops_it(tmp_path: Path) -> None:
    folder = tmp_path / "mlem-folder"
    (folder / ".venv" / "bin").mkdir(parents=True)
    (folder / "app.sh").write_text((Path(mlem.__file__).parent / "app.sh").read_text())
    # Stands in for mlem: notes how it was started, then runs until stopped.
    python = folder / ".venv" / "bin" / "python"
    python.write_text(
        '#!/bin/bash\necho "$MLEM_IN_APP $*" >> "$(dirname "$0")/../../started"\n'
        "trap 'kill $!; exit 0' TERM\nsleep 30 &\nwait\n"
    )
    python.chmod(0o755)
    started = folder / "started"

    def running_count() -> int:
        found = subprocess.run(["pgrep", "-f", f"{folder}/mlem.py run"], capture_output=True, text=True, check=False)
        return len(found.stdout.split())

    try:
        # start comes back at once, as the app waits on it, and leaves mlem running in the background.
        assert _app_sh(folder, tmp_path, "start") == 0
        wait_for(lambda: started.exists() and running_count() == 1, poll_interval=0.05)
        assert started.read_text() == f"1 {folder}/mlem.py run\n"
        assert (tmp_path / "Library" / "Application Support" / "mlem" / "mlem.log").exists()
        assert _app_sh(folder, tmp_path, "running") == 0

        # Starting again replaces the running mlem rather than adding a second.
        assert _app_sh(folder, tmp_path, "start") == 0
        wait_for(lambda: len(started.read_text().splitlines()) == 2 and running_count() == 1, poll_interval=0.05)

        assert _app_sh(folder, tmp_path, "stop") == 0
        wait_for(lambda: running_count() == 0, poll_interval=0.05)
        assert _app_sh(folder, tmp_path, "running") == 1
        assert _app_sh(folder, tmp_path, "stop") == 0
        assert _app_sh(folder, tmp_path, "start-everything") == 2
    finally:
        subprocess.run(["pkill", "-f", f"{folder}/mlem.py run"], check=False)


# -- status ---------------------------------------------------------------------------------------------


def test_status_says_how_mlem_is_set_up(origin: str, caplog: pytest.LogCaptureFixture) -> None:
    _write_settings(origin, hotkey="cmd+shift+k")
    _connect()
    mlem.save_recording(np.zeros(10, dtype=np.float32), "abc", datetime.now(timezone.utc) - timedelta(minutes=1))
    mlem.save_to_outbox(_note())
    caplog.set_level("INFO", logger="mlem")

    mlem.command_status(SimpleNamespace())

    assert f"Your list: {origin}" in caplog.text
    assert "Connected as “mlem on Test Mac”" in caplog.text
    assert "Hotkey: Command-Shift-K" in caplog.text
    assert "mlem's app: not made yet (start.sh makes it)" in caplog.text
    assert "Starts at login: no" in caplog.text
    assert "Recordings kept: 1 in" in caplog.text
    assert "Notes waiting to reach your list: 1" in caplog.text


def _code_update(tmp_path: Path, first: str) -> tuple[Path, list[float], mlem.CodeUpdate]:
    code = tmp_path / "mlem.py"
    code.write_text(first)
    now = [100.0]
    return code, now, mlem.CodeUpdate(code, clock=lambda: now[0])


def test_a_newer_copy_of_mlem_is_taken_once_it_has_sat_unchanged_for_a_while(tmp_path: Path) -> None:
    code, now, update = _code_update(tmp_path, "VERSION = 3\n")
    unchanged = update.is_ready()
    code.write_text("VERSION = 4\n")
    just_copied = update.is_ready()
    now[0] += mlem.UPDATE_SETTLE_SECONDS - 1
    almost = update.is_ready()
    now[0] += 1

    assert (unchanged, just_copied, almost, update.is_ready()) == (False, False, False, True)


def test_a_copy_still_being_written_is_waited_for_and_a_broken_one_is_never_taken(tmp_path: Path) -> None:
    code, now, update = _code_update(tmp_path, "VERSION = 3\n")
    code.write_text("VERSION = 4\nhalf_written = (")
    update.is_ready()
    now[0] += mlem.UPDATE_SETTLE_SECONDS
    broken = update.is_ready()
    code.write_text("VERSION = 4\nhalf_written = ()\n")
    finished_now = update.is_ready()
    now[0] += mlem.UPDATE_SETTLE_SECONDS

    assert (broken, finished_now, update.is_ready()) == (False, False, True)


def test_the_running_copy_put_back_or_a_missing_file_is_no_update(tmp_path: Path) -> None:
    code, now, update = _code_update(tmp_path, "VERSION = 3\n")
    code.write_text("VERSION = 4\n")
    update.is_ready()
    code.write_text("VERSION = 3\n")
    now[0] += mlem.UPDATE_SETTLE_SECONDS
    put_back = update.is_ready()
    code.unlink()
    now[0] += mlem.UPDATE_SETTLE_SECONDS

    assert (put_back, update.is_ready()) == (False, False)


def test_restarting_runs_the_same_command_again_in_the_same_process(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, list[str]]] = []
    monkeypatch.setattr(mlem.os, "execv", lambda path, argv: calls.append((path, list(argv))))

    mlem.restart_in_place()

    assert calls == [(mlem.sys.executable, list(mlem.sys.orig_argv))]


def test_only_one_mlem_runs_at_a_time() -> None:
    lock = mlem.hold_single_instance()
    try:
        with pytest.raises(mlem.MlemError, match="already running"):
            mlem.hold_single_instance()
    finally:
        lock.close()

    mlem.hold_single_instance().close()


# -- "mlem mlem" -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("heard", "rest"),
    [
        ("Mlem mlem.", ""),
        ("Mlem, mlem, add eggs to the shopping list.", "add eggs to the shopping list."),
        ("Lem lem, call the dentist", "call the dentist"),
        ("M'lem m'lem buy socks", "buy socks"),
        ("Blem blem.", ""),
        ("Mlemmlem, sticky note: gate code", "sticky note: gate code"),
        ("mlem-mlem", ""),
        ("Okay, so, mlem mlem, book flights", "book flights"),
        ("Hey. Lamb lamb. Remind me to stretch", "Remind me to stretch"),
        ("Mlemlem. I had a task today to...", "I had a task today to..."),
    ],
)
def test_mlem_mlem_is_heard_as_speech_models_write_it(heard: str, rest: str) -> None:
    assert mlem.split_wake(heard) == (True, rest)


@pytest.mark.parametrize(
    "heard",
    ["Mlem.", "Lemon lemon tart", "Let me look", "Thank you.", "", "I said the word mlem once", "one two three four five six seven eight mlem mlem"],
)
def test_other_speech_is_not_mlem_mlem(heard: str) -> None:
    assert mlem.split_wake(heard) == (False, heard)


def test_a_note_mlem_mlem_started_keeps_only_what_followed_it() -> None:
    assert mlem.strip_wake("Mlem, mlem. add eggs to the shopping list.") == "Add eggs to the shopping list."
    assert mlem.strip_wake("Uh, the TV said something. Mlem mlem, call mom") == "Call mom"
    assert mlem.strip_wake("Mlem mlem.") == ""
    assert mlem.strip_wake("Call mom") == "Call mom"


def test_the_ways_a_lesson_learned_are_heard_as_mlem_mlem() -> None:
    taught = [("clem", "clem"), ("glemglem",)]
    assert mlem.split_wake("Clem, clem. Call mom") == (False, "Clem, clem. Call mom")
    assert mlem.split_wake("Clem, clem. Call mom", taught) == (True, "Call mom")
    assert mlem.split_wake("Okay, so, clem clem, book flights", taught) == (True, "book flights")
    assert mlem.split_wake("Glemglem! Buy socks", taught) == (True, "Buy socks")
    # One word learned starts a note only at the very start of what was heard; a phrase only whole.
    assert mlem.split_wake("I said glemglem once", taught) == (False, "I said glemglem once")
    assert mlem.split_wake("Clem called", taught) == (False, "Clem called")
    assert mlem.strip_wake("Clem clem, add eggs.", taught) == "Add eggs."


def test_a_lesson_learns_how_the_owner_says_mlem_mlem_and_not_noise_or_other_speech() -> None:
    lesson = mlem.WakeLesson([("clem", "clem")], 100.0)
    assert lesson.prompt() == "Teaching: say “mlem mlem” (try 1 of 5)"
    assert [lesson.hear(heard, 101.0 + index) for index, heard in enumerate(["Mlem mlem.", "Clem, clem.", "Flem flem.", "Flem, flem!"])] == [
        "knew", "knew", "learned", "learned",
    ]
    assert not lesson.is_over(110.0)
    assert lesson.hear("", 111.0) == "nothing"
    assert lesson.is_done and lesson.is_over(111.0)
    assert lesson.learned == [("flem", "flem")]
    assert lesson.summary() == (
        "mlem understood 2 of your 5 tries before this lesson, and 4 now. It learned “flem flem”. 1 try was too quiet to hear."
    )

    noisy = mlem.WakeLesson([], 0.0)
    for heard in ["Thank you.", "Add eggs to the shopping list, please.", "Lem.", "Nem, nem", "Glem"]:
        noisy.hear(heard, 1.0)
    assert noisy.learned == [("nem", "nem"), ("glem",)]
    assert noisy.summary() == (
        "mlem understood 0 of your 5 tries before this lesson, and 2 now. It learned “nem nem”, “glem”. "
        "Not learned, as too common: “Thank you.”, “Add eggs to the shopping list, please.”, “Lem.”."
    )

    # Nobody tried for long enough: the lesson ends with what it has.
    quiet = mlem.WakeLesson([], 0.0)
    assert not quiet.is_over(mlem.LESSON_WAIT_SECONDS - 1)
    quiet.keep_waiting(30.0)
    assert not quiet.is_over(mlem.LESSON_WAIT_SECONDS + 1)
    assert quiet.is_over(30.0 + mlem.LESSON_WAIT_SECONDS)
    assert quiet.summary().startswith("mlem heard no tries, so it learned nothing.")
    sure = mlem.WakeLesson([], 0.0)
    sure.hear("Mlem mlem", 1.0)
    assert sure.summary() == "mlem already understood all 1 tries: nothing new to learn."


class _MenuItem:
    """A menu item as the lesson's menu uses it."""

    def __init__(self) -> None:
        self.title = ""
        self.callback: Any = None

    def set_callback(self, callback: Any) -> None:
        self.callback = callback


def test_a_lesson_from_the_menu_learns_how_the_owner_says_it_and_never_starts_a_note(monkeypatch: pytest.MonkeyPatch) -> None:
    notes: list[str] = []
    monkeypatch.setattr(mlem, "notify", lambda message, subtitle="": notes.append(message))
    verdicts: list[tuple[int, bool]] = []
    heard = iter(["Flem flem.", "Mlem mlem", "Flem, flem", "", "Thank you.", "Flem flem, buy socks"])
    shown: list[str] = []
    sounds: list[str] = []
    # The menu-bar app, with stand-ins for the menu and the microphone (which need a Mac).
    app = SimpleNamespace(
        lesson=None, taught=mlem.load_taught(), recorder=None, is_checking_microphones=False, wants_wake=True,
        model_ready=True, is_processing=False, settings=None, ui=queue.Queue(), hotkey_text="Control-Option-V",
        wake=SimpleNamespace(verdict=lambda burst_id, is_wake, has_more, settings: verdicts.append((burst_id, is_wake))),
        wake_model=SimpleNamespace(model=object(), hear=lambda audio: next(heard)),
        teach_item=_MenuItem(), forget_item=_MenuItem(), wake_item=_MenuItem(),
        show=lambda state, text, detail="": shown.append(text), play=sounds.append,
    )
    for name in ("on_teach_clicked", "lesson_try", "end_lesson", "show_taught", "on_forget_clicked", "show_ready", "check_wake", "tick"):
        setattr(app, name, getattr(mlem.MlemApp, name).__get__(app))
    app.show_taught()
    assert (app.forget_item.title, app.forget_item.callback) == ("Nothing learned yet", None)

    app.on_teach_clicked(None)
    assert app.teach_item.title == "Stop the lesson"
    assert shown[-1] == "Teaching: say “mlem mlem” (try 1 of 5)"
    for burst_id in range(1, 6):
        app.check_wake(burst_id, np.zeros(1600, dtype=np.float32))
        app.tick(None)
        if burst_id == 1:
            assert shown[-1] == "Teaching: say “mlem mlem” (try 2 of 5)"
    # No try became the start of a note, the plain "mlem mlem" included.
    assert verdicts == [(burst_id, False) for burst_id in range(1, 6)]
    assert app.lesson is None and app.teach_item.title == mlem.TEACH_TITLE
    assert app.taught == mlem.load_taught() == [("flem", "flem")]
    assert notes[-1] == (
        "mlem understood 1 of your 5 tries before this lesson, and 3 now. It learned “flem flem”. 1 try was too quiet to "
        "hear. Not learned, as too common: “Thank you.”."
    )
    assert sounds == ["Morse"] * 4 + ["Glass"]
    assert app.forget_item.title == "Forget the 1 way it learned" and app.forget_item.callback is not None

    # Said the way it learned, it starts a note.
    app.check_wake(6, np.zeros(1600, dtype=np.float32))
    assert verdicts[-1] == (6, True)

    app.on_forget_clicked(None)
    assert app.taught == mlem.load_taught() == []
    assert (app.forget_item.title, app.forget_item.callback) == ("Nothing learned yet", None)


def test_what_lessons_learned_is_kept_added_to_and_forgotten() -> None:
    assert mlem.load_taught() == []
    first = mlem.WakeLesson([], 0.0)
    for heard in ["Clem clem.", "Mlem mlem", "Glem"]:
        first.hear(heard, 1.0)
    at = datetime(2026, 11, 15, 20, 0, tzinfo=timezone.utc)
    assert mlem.save_lesson(first, at) == [("clem", "clem"), ("glem",)]
    second = mlem.WakeLesson(mlem.load_taught(), 0.0)
    for heard in ["Clem clem.", "Flem flem"]:
        second.hear(heard, 1.0)
    assert mlem.save_lesson(second, at + timedelta(hours=1)) == [("clem", "clem"), ("glem",), ("flem", "flem")]
    assert mlem.load_taught() == [("clem", "clem"), ("glem",), ("flem", "flem")]
    kept = json.loads(mlem.TAUGHT_FILE.read_text())
    assert kept["lessons"] == [
        {"at": "2026-11-15T20:00:00+00:00", "heard": ["Clem clem.", "Mlem mlem", "Glem"], "learned": ["clem clem", "glem"]},
        {"at": "2026-11-15T21:00:00+00:00", "heard": ["Clem clem.", "Flem flem"], "learned": ["flem flem"]},
    ]
    assert stat.S_IMODE(mlem.TAUGHT_FILE.stat().st_mode) == 0o600

    mlem.forget_taught()
    assert mlem.load_taught() == []
    assert len(json.loads(mlem.TAUGHT_FILE.read_text())["lessons"]) == 2

    mlem.TAUGHT_FILE.write_text("{not json")
    assert mlem.load_taught() == []


QUIET = np.full(1600, 0.002, dtype=np.float32)
LOUD = np.full(1600, 0.2, dtype=np.float32)


def _listen(segmenter: mlem.WakeSegmenter, chunks: list[np.ndarray], start: float = 0.0) -> list[tuple[float, int, int]]:
    """Feed a tenth of a second at a time; what was handed over to be heard, as (when, burst id, samples)."""
    handed = []
    for index, chunk in enumerate(chunks):
        now = start + index * mlem.CHUNK_SECONDS
        check = segmenter.feed(chunk, now)
        if check is not None:
            handed.append((round(now, 1), check[0], check[1].size))
    return handed


def test_the_start_of_a_burst_of_speech_is_heard_once_it_has_gone_on_two_seconds() -> None:
    segmenter = mlem.WakeSegmenter()
    handed = _listen(segmenter, [QUIET] * 10 + [LOUD] * 40)
    # Speech began at 1.0 s: its first two seconds, with the 0.3 s before it, are handed over at 3.0 s.
    assert handed == [(3.0, 1, int(mlem.SAMPLE_RATE * 2.3))]
    assert segmenter.state == "waiting"


def test_a_short_burst_is_heard_once_it_ends_and_mlem_mlem_makes_it_a_recording() -> None:
    segmenter = mlem.WakeSegmenter()
    handed = _listen(segmenter, [QUIET] * 10 + [LOUD] * 8 + [QUIET] * 6)
    assert [(when, burst) for when, burst, _ in handed] == [(2.2, 1)]
    assert segmenter.is_waiting_on(1)
    burst = segmenter.take()
    # 0.3 s from before, 0.8 s of speech, and the 0.6 s after it heard while the burst waited.
    assert sum(chunk.size for chunk in burst) == int(mlem.SAMPLE_RATE * 1.7)
    assert segmenter.state == "idle"
    assert segmenter.room_level == pytest.approx(0.002)


def test_speech_that_is_not_mlem_mlem_is_let_go_and_unbroken_sound_is_heard_again_every_few_seconds() -> None:
    segmenter = mlem.WakeSegmenter()
    _listen(segmenter, [QUIET] * 10 + [LOUD] * 21)
    assert segmenter.is_waiting_on(1)
    segmenter.ignore(3.0)
    assert not segmenter.is_waiting_on(1)
    handed = _listen(segmenter, [LOUD] * 60, start=3.1)
    # Three seconds on it listens afresh, and hears that burst's first two seconds.
    assert [burst for _, burst, _ in handed] == [2]
    segmenter.ignore(9.0)
    _listen(segmenter, [QUIET] * 6, start=9.1)
    assert segmenter.state == "idle"


def test_a_burst_left_waiting_too_long_is_let_go() -> None:
    segmenter = mlem.WakeSegmenter()
    _listen(segmenter, [QUIET] * 10 + [LOUD] * 21)
    _listen(segmenter, [LOUD] * 600, start=3.1)
    assert segmenter.state in ("ignoring", "burst")
    assert not segmenter.is_waiting_on(1)


def test_the_recording_mlem_mlem_starts_waits_for_the_note_or_stops_at_the_usual_pause(origin: str) -> None:
    _write_settings(origin)
    settings = mlem.load_settings()
    assert (settings.wake_word, settings.wake_model) == (True, "mlx-community/whisper-base.en-mlx")
    said_alone = mlem.Recorder.after_wake(settings, [LOUD] * 8, 0.002, False, 100.0)
    assert said_alone.is_from_wake and said_alone.detector.peak == pytest.approx(0.2)
    assert said_alone.detector.reason_to_stop(105.0) is None
    assert said_alone.detector.reason_to_stop(106.0) == "nothing"
    said_alone.feed(LOUD, 103.0)
    pause = settings.stop_after_silence_seconds
    assert said_alone.detector.reason_to_stop(103.0 + pause - 0.5) is None
    assert said_alone.detector.reason_to_stop(103.0 + pause) == "pause"

    in_one_breath = mlem.Recorder.after_wake(settings, [LOUD] * 8, 0.002, True, 100.0)
    assert in_one_breath.detector.reason_to_stop(100.0 + pause - 0.5) is None
    assert in_one_breath.detector.reason_to_stop(100.0 + pause) == "pause"
    audio = in_one_breath.stop()
    assert audio.size == 8 * 1600 and in_one_breath.is_stopped


def test_listening_for_mlem_mlem_is_on_unless_the_owner_turned_it_off(origin: str) -> None:
    _write_settings(origin)
    settings = mlem.load_settings()
    assert mlem.wake_word_wanted(settings)
    mlem.STATE_DIR.mkdir(parents=True, exist_ok=True)
    mlem.WAKE_FILE.write_text("off")
    assert not mlem.wake_word_wanted(settings)
    mlem.WAKE_FILE.write_text("on")
    _write_settings(origin, wake_word=False)
    assert mlem.wake_word_wanted(mlem.load_settings())
    mlem.WAKE_FILE.unlink()
    assert not mlem.wake_word_wanted(mlem.load_settings())


def test_restart_ends_a_mlem_that_will_not_stop_and_starts_it_again(tmp_path: Path) -> None:
    folder = tmp_path / "mlem-folder"
    (folder / ".venv" / "bin").mkdir(parents=True)
    (folder / "restart.sh").write_text((Path(mlem.__file__).parent / "restart.sh").read_text())
    # Stands in for start.sh, which opens mlem.app on a Mac: it notes that it ran.
    (folder / "start.sh").write_text('#!/bin/bash\necho started >> "$(dirname "$0")/started"\n')
    # Stands in for a stuck mlem: it shrugs off being asked to stop.
    stuck = folder / ".venv" / "bin" / "python"
    stuck.write_text("#!/bin/bash\ntrap '' TERM\nwhile true; do sleep 0.1; done\n")
    stuck.chmod(0o755)
    process = subprocess.Popen([str(stuck), f"{folder}/mlem.py", "run"])
    environment = {**os.environ, "HOME": str(tmp_path), "MLEM_STOP_GRACE": "1"}
    try:
        wait_for(lambda: subprocess.run(["pgrep", "-f", f"{folder}/mlem.py run"], capture_output=True, check=False).returncode == 0, poll_interval=0.05)
        result = subprocess.run(["bash", str(folder / "restart.sh")], env=environment, capture_output=True, text=True, timeout=20, check=False)
        assert result.returncode == 0, result.stderr
        assert result.stdout.splitlines() == [
            "Stopping mlem...", "mlem did not stop by itself, so it is being ended.", "Starting mlem...",
        ]
        assert process.wait(timeout=5) == -9
        assert (folder / "started").read_text() == "started\n"

        # With nothing running, it just starts mlem.
        again = subprocess.run(["bash", str(folder / "restart.sh")], env=environment, capture_output=True, text=True, timeout=20, check=False)
        assert again.stdout.splitlines() == ["mlem was not running.", "Starting mlem..."]
        assert (folder / "started").read_text() == "started\nstarted\n"
    finally:
        process.kill()


# -- what was just added, and its link ---------------------------------------------------------

AT = "2026-11-17T18:00:00+00:00"


@pytest.mark.usefixtures("connected")
def test_what_a_voice_note_became_comes_back_with_the_links_to_each_thing(
    splits: list[str], store: TodoStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, origin: str
) -> None:
    # The workspace shared: the list answers each thing with its link.
    shared = TodoStore(tmp_path / "shared" / "todo.sqlite3", link_origin=lambda: "https://todo-q7.ws-9.imbue.dev")
    monkeypatch.setattr(runner, "_store", lambda: shared)
    answer = mlem.send_voice_note(_note("Email Sarah the deck. Book the dentist."))
    sticky = mlem.send_sticky_note({"text": "Gate code 4412", "device": "Test Mac"})

    things = mlem.added_things(answer, origin + "/", AT) + mlem.added_things(sticky, origin + "/", AT)

    first, second = (task["id"] for task in answer["tasks"])
    assert things == [
        {"title": "Email Sarah the deck", "kind": "task", "id": first, "link": f"https://todo-q7.ws-9.imbue.dev/open/task/{first}", "at": AT},
        {"title": "Book the dentist", "kind": "task", "id": second, "link": f"https://todo-q7.ws-9.imbue.dev/open/task/{second}", "at": AT},
        {"title": "Gate code 4412", "kind": "note", "id": sticky["id"], "link": f"https://todo-q7.ws-9.imbue.dev/open/note/{sticky['id']}", "at": AT},
    ]


@pytest.mark.usefixtures("connected")
def test_a_list_that_answers_no_link_gets_one_made_from_mlems_address(splits: list[str], store: TodoStore, origin: str) -> None:
    answer = mlem.send_voice_note(_note("Book the dentist."))
    (task,) = answer["tasks"]
    assert task["link"] is None

    (thing,) = mlem.added_things(answer, origin + "/", AT)

    assert thing["link"] == f"{origin}/open/task/{task['id']}"
    assert mlem.added_things({"tasks": [{"title": "no id"}], "sticky_notes": []}, origin, AT) == []


def test_what_was_added_last_is_kept_newest_first_a_few_at_a_time(mlem_home: Path) -> None:
    def thing(number: int) -> dict[str, Any]:
        return {"title": f"Thing {number}", "kind": "task", "id": number, "link": f"https://l.example/open/task/{number}", "at": AT}

    assert mlem.load_recent() == []
    recent = mlem.remember_added([], [thing(1), thing(2)])
    recent = mlem.remember_added(recent, [thing(3)])
    assert [kept["id"] for kept in recent] == [3, 1, 2]
    # Added again (a voice note sent twice), it moves up rather than showing twice.
    recent = mlem.remember_added(recent, [thing(2)])
    assert [kept["id"] for kept in recent] == [2, 3, 1]
    for number in range(4, 20):
        recent = mlem.remember_added(recent, [thing(number)])
    assert [kept["id"] for kept in mlem.load_recent()] == list(range(19, 9, -1))
    assert stat.S_IMODE(mlem.RECENT_FILE.stat().st_mode) == 0o600
    mlem.RECENT_FILE.write_text("not json")
    assert mlem.load_recent() == []
    mlem.RECENT_FILE.write_text(json.dumps([{"title": "no link"}, thing(4), "junk"]))
    assert mlem.load_recent() == [thing(4)]


def test_a_link_is_shortened_for_the_menu() -> None:
    long_link = "https://todo-q7c2k9.0123456789abcdef0123456789abcdef.us2.personal-imbue.com/open/task/212"
    assert mlem.short_link(long_link) == "todo-q7c2k9…/open/task/212"
    assert mlem.short_link("http://localhost/open/note/3") == "localhost/open/note/3"


@pytest.mark.usefixtures("connected")
def test_the_menu_shows_what_was_just_added_and_a_click_copies_its_link(
    splits: list[str], store: TodoStore, origin: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    notes: list[tuple[str, str]] = []
    monkeypatch.setattr(mlem, "notify", lambda message, subtitle="": notes.append((message, subtitle)))
    slots: list[tuple[str, str | None]] = []
    monkeypatch.setattr(mlem, "show_recent_slot", lambda item, alternate, thing: slots.append((item, thing and thing["title"])))
    copied: list[str] = []
    monkeypatch.setattr(mlem, "copy_to_clipboard", lambda text: copied.append(text) or True)
    opened: list[dict[str, Any]] = []
    monkeypatch.setattr(mlem, "open_thing", opened.append)
    # The menu-bar app, with stand-ins for its menu (which needs a Mac).
    app = SimpleNamespace(
        settings=mlem.load_settings(), ui=queue.Queue(), recent=mlem.load_recent(), recent_header=_MenuItem(),
        recent_slots=[(f"row-{index}", f"open-{index}") for index in range(mlem.RECENT_SHOWN)],
    )
    for name in ("remember_added", "show_added", "show_recent", "on_recent_clicked", "on_recent_open_clicked"):
        setattr(app, name, getattr(mlem.MlemApp, name).__get__(app))
    app.show_recent()
    assert app.recent_header.title == "Nothing added yet"
    assert slots == [(f"row-{index}", None) for index in range(mlem.RECENT_SHOWN)]

    said = app.remember_added(mlem.send_voice_note(_note("Email Sarah the deck. Book the dentist.")))
    app.remember_added(mlem.send_sticky_note({"text": "Gate code 4412", "device": "Test Mac"}))
    while not app.ui.empty():
        app.ui.get()()

    assert said == "Added 2 tasks: Email Sarah the deck; Book the dentist (their links are in mlem's menu)"
    assert app.recent_header.title == "Just added: click to copy a link (Option-click opens it)"
    assert slots[-mlem.RECENT_SHOWN:] == [
        ("row-0", "Gate code 4412"), ("row-1", "Email Sarah the deck"), ("row-2", "Book the dentist"), ("row-3", None), ("row-4", None),
    ]
    assert [thing["title"] for thing in mlem.load_recent()] == ["Gate code 4412", "Email Sarah the deck", "Book the dentist"]

    app.on_recent_clicked(1)
    task_id = app.recent[1]["id"]
    assert copied == [f"{origin}/open/task/{task_id}"]
    assert notes[-1] == ("Copied the link to “Email Sarah the deck”", mlem.short_link(copied[0]))
    app.on_recent_open_clicked(0)
    wait_for(lambda: len(opened) == 1, timeout=5)
    assert opened[0]["kind"] == "note"
    # A row with nothing in it does nothing.
    app.on_recent_clicked(4)
    assert len(copied) == 1


@pytest.mark.usefixtures("connected")
def test_opening_shows_it_in_imbue_studio_or_else_in_the_browser(store: TodoStore, origin: str, monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[list[str]] = []
    real_run = subprocess.run
    monkeypatch.setattr(mlem.subprocess, "run", lambda command, **kwargs: ran.append(command) if command[0] == "open" else real_run(command, **kwargs))
    shown: list[str] = []
    note = mlem.send_sticky_note({"text": "Gate code 4412", "device": "Test Mac"})
    (thing,) = mlem.added_things(note, origin, AT)
    # mlem is the owner's voice helper once it has said what it is doing.
    mlem.report_state("ready", "", "Control-Option-V")

    show_for_real = runner.links.show_in_studio
    monkeypatch.setattr(runner.links, "show_in_studio", shown.append)
    assert mlem.open_in_studio(thing) is True
    assert (shown, ran) == ([f"/?note={note['id']}"], [["open", "imbue-studio://"]])

    # No Imbue Studio window shows the workspace (here the window program is out of reach): the browser opens it.
    monkeypatch.setattr(runner.links, "show_in_studio", show_for_real)
    assert mlem.open_in_studio(thing) is False
    assert ran[-1] == ["open", thing["link"]]


# -- mlem's Mac app ----------------------------------------------------------------

MAC_APP_SOURCE = Path(__file__).resolve().parent / "mac-app"


@pytest.mark.skipif(not Path("/usr/bin/shasum").exists(), reason="build.sh works out its fingerprint with shasum")
def test_mlem_tells_one_copy_of_the_mac_apps_source_from_another_as_build_sh_does() -> None:
    printed = subprocess.run(
        ["bash", str(MAC_APP_SOURCE / "build.sh"), "--print-hash"], capture_output=True, text=True, check=True
    ).stdout.strip()

    assert mlem.mac_app_fingerprint(MAC_APP_SOURCE) == printed
    assert len(printed) == 16


def _mac_app_source(tmp_path: Path) -> Path:
    source = tmp_path / "mlem-folder" / "mac-app"
    (source / "Sources").mkdir(parents=True)
    (source / "Sources" / "App.swift").write_text("// the app\n")
    (source / "Info.plist").write_text("<plist/>")
    (source / "build.sh").write_text("echo made")
    (tmp_path / "mlem-folder" / "icons").mkdir()
    (tmp_path / "mlem-folder" / "icons" / "mlem.icns").write_bytes(b"icon")
    return source


def test_the_mac_app_is_made_again_once_its_newer_source_has_sat_for_a_while(tmp_path: Path) -> None:
    source = _mac_app_source(tmp_path)
    app = tmp_path / "Applications" / "mlem.app"
    now = [100.0]
    runs: list[Path] = []

    def make(folder: Path) -> tuple[int, str]:
        runs.append(folder)
        (app / "Contents").mkdir(parents=True, exist_ok=True)
        made_from = mlem.mac_app_fingerprint(folder)
        (app / "Contents" / "Info.plist").write_bytes(plistlib.dumps({"MlemSourceHash": made_from}))
        return 0, f"Compiling...\nBUILT {made_from} {app}\n"

    build = mlem.MacAppBuild(source, app, clock=lambda: now[0], run=make)
    first = mlem.mac_app_fingerprint(source)
    assert first is not None

    # Seen, but not yet settled: it may still be arriving.
    assert build.wanted() is None
    now[0] += mlem.UPDATE_SETTLE_SECONDS - 1
    assert build.wanted() is None
    now[0] += 1
    assert build.wanted() == first
    built = build.build(first)
    assert built == mlem.MacAppBuilt(is_made=True, is_first=True, needs_tools=False, detail=f"BUILT {first} {app}")
    assert mlem.built_mac_app_fingerprint(app) == first
    # Made from this copy: nothing more to do until the source changes.
    now[0] += 60
    assert build.wanted() is None

    (source / "Sources" / "Links.swift").write_text("// links\n")
    second = mlem.mac_app_fingerprint(source)
    assert second not in (None, first)
    assert build.wanted() is None
    now[0] += mlem.UPDATE_SETTLE_SECONDS
    assert build.wanted() == second
    assert second is not None
    assert build.build(second).is_first is False
    assert runs == [source, source]


def test_a_copy_that_could_not_be_made_is_not_tried_again(tmp_path: Path) -> None:
    source = _mac_app_source(tmp_path)
    now = [100.0]
    build = mlem.MacAppBuild(
        source,
        tmp_path / "Applications" / "mlem.app",
        clock=lambda: now[0],
        run=lambda _folder: (3, "NO_DEVELOPER_TOOLS: making mlem's Mac app needs Apple's command line developer tools.\n"),
    )
    build.wanted()
    now[0] += mlem.UPDATE_SETTLE_SECONDS
    wanted = build.wanted()
    assert wanted is not None

    built = build.build(wanted)

    assert (built.is_made, built.needs_tools) == (False, True)
    assert built.detail.startswith("NO_DEVELOPER_TOOLS")
    now[0] += 600
    assert build.wanted() is None
    # A newer copy is tried.
    (source / "Sources" / "App.swift").write_text("// fixed\n")
    build.wanted()
    now[0] += mlem.UPDATE_SETTLE_SECONDS
    assert build.wanted() not in (None, wanted)


def test_with_no_swift_files_there_is_no_mac_app_to_make(tmp_path: Path) -> None:
    source = _mac_app_source(tmp_path)
    (source / "Sources" / "App.swift").unlink()

    assert mlem.mac_app_fingerprint(source) is None
    assert mlem.MacAppBuild(source, tmp_path / "mlem.app").wanted() is None


@pytest.mark.usefixtures("connected")
def test_opening_goes_to_the_mac_app_once_the_owner_connected_it(
    store: TodoStore, origin: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ran: list[list[str]] = []
    real_run = subprocess.run
    monkeypatch.setattr(mlem.subprocess, "run", lambda command, **kwargs: ran.append(command) if command[0] == "open" else real_run(command, **kwargs))
    monkeypatch.setattr(runner.links, "show_in_studio", lambda path: None)
    app = tmp_path / "Applications" / "mlem.app"
    monkeypatch.setattr(mlem, "MAC_APP", app)
    note = mlem.send_sticky_note({"text": "Gate code 4412", "device": "Test Mac"})
    (thing,) = mlem.added_things(note, origin, AT)
    mlem.report_state("ready", "", "Control-Option-V")

    # No Mac app on this Mac: Imbue Studio, as before.
    assert mlem.open_thing(thing) == "studio"
    # On this Mac, but not connected yet: still Imbue Studio.
    app.mkdir(parents=True)
    assert mlem.open_thing(thing) == "studio"

    store.connect_mac(store.create_mac_code().code, "va-mlem", "mlem on Test Mac", "Test Mac")

    assert mlem.open_thing(thing) == "app"
    assert ran[-1] == ["open", f"mlem://open/note/{note['id']}"]



def test_the_mic_in_the_mac_app_starts_and_stops_listening_and_hears_back_what_mlem_is_doing(monkeypatch: pytest.MonkeyPatch) -> None:
    told: list[tuple[str, str, float]] = []
    monkeypatch.setattr(mlem, "tell_mac_app", lambda state, text, pause: told.append((state, text, pause)))
    asked: list[tuple[str, int | None]] = []
    app = SimpleNamespace(
        recorder=None, ui=queue.Queue(), state_now=("ready", "Ready"), settings=SimpleNamespace(stop_after_silence_seconds=3.5)
    )
    app.toggle_listening = lambda project_id=None: (asked.append(("listen", project_id)), setattr(app, "recorder", "recording"))
    app.stop_listening = lambda reason: (asked.append(("stop", None)), setattr(app, "recorder", None))
    heard = mlem.MlemApp.on_mac_app_asked.__get__(app)

    heard(mlem.MAC_APP_LISTEN_NOTIFICATION, {"project_id": 4})
    heard(mlem.MAC_APP_LISTEN_NOTIFICATION, {})
    heard(mlem.MAC_APP_LISTEN_NOTIFICATION, {"project_id": True})
    heard(mlem.MAC_APP_PING_NOTIFICATION, {})

    assert asked == [("listen", 4), ("stop", None), ("listen", None)]
    # Each time, once what was asked has shown, the app is told what mlem is doing.
    while not app.ui.empty():
        app.ui.get()()
    assert told == [("ready", "Ready", 3.5)] * 4


def test_the_mac_apps_settings_set_how_long_a_pause_ends_a_recording(origin: str, monkeypatch: pytest.MonkeyPatch) -> None:
    _write_settings(origin, hotkey="control+option+m", stop_after_silence_seconds=2.0)
    told: list[tuple[str, str, float]] = []
    monkeypatch.setattr(mlem, "tell_mac_app", lambda state, text, pause: told.append((state, text, pause)))
    app = SimpleNamespace(recorder=None, ui=queue.Queue(), state_now=("ready", "Ready"), settings=mlem.load_settings())
    heard = mlem.MlemApp.on_mac_app_asked.__get__(app)

    heard(mlem.MAC_APP_PAUSE_NOTIFICATION, {"seconds": 5.0})
    while not app.ui.empty():
        app.ui.get()()

    # Used from the next recording, kept for the next start, and told back to the app; the rest of the file is as it was.
    assert app.settings.stop_after_silence_seconds == 5.0
    assert told == [("ready", "Ready", 5.0)]
    kept = mlem.load_settings()
    assert (kept.stop_after_silence_seconds, kept.hotkey, kept.todo_origin) == (5.0, "control+option+m", origin)
    # Too short or too long is held to what makes sense; a pause that is not a number changes nothing.
    heard(mlem.MAC_APP_PAUSE_NOTIFICATION, {"seconds": 0.2})
    assert app.settings.stop_after_silence_seconds == mlem.PAUSE_SHORTEST_SECONDS
    heard(mlem.MAC_APP_PAUSE_NOTIFICATION, {"seconds": 99})
    assert app.settings.stop_after_silence_seconds == mlem.PAUSE_LONGEST_SECONDS
    heard(mlem.MAC_APP_PAUSE_NOTIFICATION, {"seconds": "long"})
    assert mlem.load_settings().stop_after_silence_seconds == mlem.PAUSE_LONGEST_SECONDS


@pytest.mark.usefixtures("connected")
def test_what_is_said_from_the_mac_apps_mic_goes_in_the_project_picked_there(
    splits: list[str], store: TodoStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(mlem, "notify", lambda message, subtitle="": None)
    japan = store.create_project("Japan")
    shown: list[str] = []
    app = SimpleNamespace(
        settings=mlem.load_settings(), taught=[], model=SimpleNamespace(transcribe=lambda audio: ("Book the ryokan.", "en")),
        show=lambda state, text, detail="": shown.append(state), show_ready=lambda: shown.append("ready"),
        remember_added=lambda answer: "Added",
    )

    mlem.MlemApp.process(app, np.zeros(16000, dtype=np.float32), datetime.now(timezone.utc), False, japan.id)

    assert [(task.title, task.project_id) for task in store.list_tasks("open", japan.id)] == [("Book the ryokan", japan.id)]
    assert shown == ["sending", "ready"]


# -- writing down what is said in etch -------------------------------------------------------


def _etch_wav(seconds: float = 0.5) -> bytes:
    path = Path(mlem.STATE_DIR) / "made.wav"
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(mlem.SAMPLE_RATE)
        file.writeframes(b"\x01\x00" * int(seconds * mlem.SAMPLE_RATE))
    data = path.read_bytes()
    path.unlink()
    return data


@pytest.fixture
def etch_jobs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    held = Transcriptions(tmp_path / "transcriptions", lambda: datetime.now(timezone.utc))
    monkeypatch.setattr(runner, "_transcriptions", lambda: held)
    return held


def test_mlem_writes_down_a_recording_etch_sent_and_answers_with_its_words(connected: str, etch_jobs: Any) -> None:
    mlem.report_state("ready", "", "Control-Option-V")
    job = etch_jobs.add(_etch_wav(), "etch mlem")
    heard: list[tuple[int, str]] = []

    def speech(audio: np.ndarray, prompt: str) -> tuple[str, str | None]:
        heard.append((audio.size, prompt))
        return "Make the buttons rounder.", "en"

    transcriber = mlem.EtchTranscriber(speech)
    wait = transcriber.take_one()

    assert wait == 0.0
    assert heard == [(mlem.SAMPLE_RATE // 2, "etch mlem")]
    done = etch_jobs.get(job.id)
    assert (done.status, done.text, done.language, done.duration_seconds) == ("done", "Make the buttons rounder.", "en", 0.5)
    assert not transcriber.is_busy
    assert not list(mlem.ETCH_RECORDINGS_DIR.glob("*.wav"))


def test_mlem_says_why_when_the_speech_model_cannot_write_it_down(connected: str, etch_jobs: Any) -> None:
    mlem.report_state("ready", "", "Control-Option-V")
    job = etch_jobs.add(_etch_wav(), "")

    def broken(audio: np.ndarray, prompt: str) -> tuple[str, str | None]:
        raise mlem.MlemError("The speech model took too long over it.")

    mlem.EtchTranscriber(broken).take_one()

    failed = etch_jobs.get(job.id)
    assert (failed.status, failed.detail) == ("failed", "The speech model took too long over it.")


def test_with_nothing_to_write_down_mlem_asks_again_without_spinning(connected: str, etch_jobs: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    mlem.report_state("ready", "", "Control-Option-V")
    monkeypatch.setattr(mlem, "ETCH_POLL_SECONDS", 0)

    assert mlem.EtchTranscriber(lambda audio, prompt: ("", None)).take_one() == mlem.ETCH_QUICK_EMPTY_SECONDS


def test_mlem_waits_long_on_a_list_that_offers_no_transcriptions_and_a_while_when_refused(
    connected: str, stand_in: StandIn, etch_jobs: Any
) -> None:
    transcriber = mlem.EtchTranscriber(lambda audio, prompt: ("", None))

    # This key has not reported as the voice helper: refused.
    assert transcriber.take_one() == mlem.ETCH_REFUSED_SECONDS

    _write_settings(connected + "/scripted")
    stand_in.scripted.append((404, '{"detail": "Not Found"}', {"Content-Type": "application/json"}))
    assert transcriber.take_one() == mlem.ETCH_NOT_OFFERED_SECONDS


def test_mlem_waits_briefly_when_the_list_cannot_be_reached(unreachable: str) -> None:
    _write_settings(unreachable)
    _connect()

    assert mlem.EtchTranscriber(lambda audio, prompt: ("", None)).take_one() == mlem.ETCH_RETRY_SECONDS


def test_the_speech_model_says_so_without_the_mac_parts() -> None:
    with pytest.raises(mlem.MlemError, match="Mac parts"):
        mlem.SpeechModel("mlx-community/whisper-large-v3-turbo", None).transcribe(np.zeros(16000, dtype=np.float32), "etch")


def test_the_menu_bar_app_hands_etchs_recordings_to_the_speech_thread_with_their_prompt() -> None:
    prompts: list[str | None] = []

    def transcribe(audio: np.ndarray, prompt: str | None = None) -> tuple[str, str | None]:
        prompts.append(prompt)
        if prompt == "break":
            raise RuntimeError("MLX fell over")
        return f"{audio.size} samples heard", "en"

    # The menu-bar app, with a stand-in for the speech model (which needs a Mac).
    app = SimpleNamespace(jobs=queue.Queue(), is_processing=False, model=SimpleNamespace(transcribe=transcribe))
    for name in ("transcribe_on_speech_thread", "transcribe_for_etch"):
        setattr(app, name, getattr(mlem.MlemApp, name).__get__(app))

    def speech_thread() -> None:
        for _ in range(3):
            job = app.jobs.get()
            assert job[0] == "transcribe"
            app.transcribe_for_etch(job[1], job[2], job[3])

    thread = threading.Thread(target=speech_thread, daemon=True)
    thread.start()
    assert app.transcribe_on_speech_thread(np.zeros(800, dtype=np.float32), "etch, mlem") == ("800 samples heard", "en")
    assert app.transcribe_on_speech_thread(np.zeros(10, dtype=np.float32), "") == ("10 samples heard", "en")
    with pytest.raises(mlem.MlemError, match="could not write it down: MLX fell over"):
        app.transcribe_on_speech_thread(np.zeros(10, dtype=np.float32), "break")
    thread.join(timeout=5)

    assert prompts == ["etch, mlem", None, "break"]
    assert not app.is_processing
