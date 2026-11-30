"""Phone alerts through ntfy (https://ntfy.sh): the owner hears at once when an agent asks them something, finishes a
task, gives one back, or tags them, and when mlem reminds them of a task.

Where alerts go is the data folder's ``ntfy.json`` (``{"server": "https://ntfy.sh", "topic": "mlem"}``), read on every
look so a change applies without a restart; with no file, or no topic, nothing is sent. An alerter thread runs for the
life of the app: whenever the list changes it sends each new alert, oldest first, and keeps the id of the last one sent
in ``ntfy_sent.json`` beside it, so a restart neither repeats an alert nor sends the list's history (the first run
starts from the newest entry). A send that fails is tried again, waiting longer each time, and nothing after it goes
first; only an alert ntfy refuses outright (too large, or malformed) is skipped. Anyone who knows a topic's name on
the public ntfy server can read it, so the topic is the owner's to choose.
"""

import json
import threading
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any, Final

from imbue.imbue_common.frozen_model import FrozenModel
from loguru import logger
from pydantic import ValidationError

from todo.links import link
from todo.store import AlertEvent, TodoStore

CONFIG_FILENAME: Final[str] = "ntfy.json"
SENT_FILENAME: Final[str] = "ntfy_sent.json"
DEFAULT_SERVER: Final[str] = "https://ntfy.sh"
# Alerts read at a time; the rest follow on the next look.
BATCH_SIZE: Final[int] = 20
# An alert's text is cut to this, well inside ntfy's 4,096-byte message limit.
LONGEST_MESSAGE: Final[int] = 1000
# An alert's title is cut to this, well inside the 1 KB ntfy refuses a title over (a task's title can be any length).
LONGEST_TITLE: Final[int] = 200
# What ntfy answers for a message it will never take, however often it is sent: it is skipped, not tried again.
REFUSED_FOR_GOOD: Final[frozenset[int]] = frozenset({400, 413})
SEND_TIMEOUT_SECONDS: Final[float] = 15.0
# How long to wait after a send fails before trying again: the first wait, and the longest.
FIRST_RETRY_SECONDS: Final[float] = 30.0
LONGEST_RETRY_SECONDS: Final[float] = 1800.0
# The alerter looks again at least this often, though nothing changed (a topic set while the list was quiet).
IDLE_LOOK_SECONDS: Final[float] = 300.0


class AlertError(Exception):
    """An alert could not be sent."""


class AlertRefusedError(AlertError):
    """ntfy refused the alert itself (too large, or malformed), so sending it again would never work."""


class NtfyConfig(FrozenModel):
    """Where alerts go."""

    server: str = DEFAULT_SERVER
    topic: str = ""


class Alert(FrozenModel):
    """One message for ntfy, in its JSON publishing format."""

    topic: str
    title: str
    message: str
    priority: int
    tags: list[str]
    click: str | None = None


def read_config(data_dir: Path) -> NtfyConfig | None:
    """Where alerts go, or None when they are off (no file, no topic, or a file that cannot be read)."""
    path = data_dir / CONFIG_FILENAME
    try:
        config = NtfyConfig.model_validate(json.loads(path.read_text()))
    except FileNotFoundError:
        return None
    except (OSError, json.JSONDecodeError, ValidationError) as error:
        logger.warning("Phone alerts are off: {} could not be read: {}", path, error)
        return None
    return config if config.topic.strip() else None


def compose(event: AlertEvent, topic: str, origin: str | None) -> Alert:
    """The alert for one thread entry (an agent's, or mlem's reminder): who did what, on which task, with a link that
    opens the task."""
    if event.kind == "reminder":
        title, priority, tags = f"Reminder: {event.task_title}", 4, ["alarm_clock"]
    elif event.kind == "question":
        title, priority, tags = (
            f"{event.actor_name} asks: {event.task_title}",
            4,
            ["question"],
        )
    elif event.kind == "result":
        title, priority, tags = f"Done: {event.task_title}", 3, ["white_check_mark"]
    elif event.kind == "released":
        title, priority, tags = (
            f"{event.actor_name} gave back: {event.task_title}",
            3,
            ["leftwards_arrow_with_hook"],
        )
    else:
        title, priority, tags = (
            f"{event.actor_name} tagged you: {event.task_title}",
            4,
            ["bell"],
        )
    return Alert(
        topic=topic,
        title=_cut(title, LONGEST_TITLE),
        message=_cut(event.text.strip() or "Open it in mlem.", LONGEST_MESSAGE),
        priority=priority,
        tags=tags,
        click=link(origin, "task", event.task_id),
    )


def _cut(text: str, longest: int) -> str:
    return text if len(text) <= longest else text[: longest - 1].rstrip() + "…"


def send_to_ntfy(server: str, alert: Alert) -> None:
    """Publish one alert to the ntfy server; raises ``AlertError``, or ``AlertRefusedError`` when ntfy will never
    take this alert."""
    body = json.dumps(alert.model_dump(exclude_none=True)).encode()
    request = urllib.request.Request(
        server.rstrip("/") + "/",
        data=body,
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=SEND_TIMEOUT_SECONDS) as response:
            response.read()
    except urllib.error.HTTPError as error:
        problem = f"ntfy answered {error.code}: {error.read().decode(errors='replace')[:200]}"
        if error.code in REFUSED_FOR_GOOD:
            raise AlertRefusedError(problem) from error
        raise AlertError(problem) from error
    except (urllib.error.URLError, OSError) as error:
        raise AlertError(f"ntfy could not be reached: {error}") from error


Sender = Callable[[str, Alert], None]


class Alerter:
    """Sends each new alert to the owner's ntfy topic, as the list changes."""

    def __init__(
        self,
        store: TodoStore,
        data_dir: Path,
        origin: Callable[[], str | None],
        send: Sender = send_to_ntfy,
    ) -> None:
        self.store = store
        self.data_dir = data_dir
        self.origin = origin
        self.send = send
        self.stopping = threading.Event()
        self.retry_seconds = FIRST_RETRY_SECONDS

    def _last_sent(self) -> int | None:
        """The id of the last thread entry alerted on; None before the first run (or when the file is unreadable,
        which starts alerts afresh from now)."""
        try:
            saved: Any = json.loads((self.data_dir / SENT_FILENAME).read_text())
        except (OSError, json.JSONDecodeError):
            return None
        last = saved.get("last_event_id") if isinstance(saved, dict) else None
        return last if isinstance(last, int) and not isinstance(last, bool) else None

    def _keep_last_sent(self, event_id: int) -> None:
        path = self.data_dir / SENT_FILENAME
        staging = path.with_suffix(".tmp")
        staging.write_text(json.dumps({"last_event_id": event_id}))
        staging.replace(path)

    def send_once(self) -> bool:
        """Send one batch of new alerts; whether there was any. Raises ``AlertError`` when a send fails, having
        kept every alert sent before it. An alert ntfy refuses for good is skipped, so it never holds up the rest."""
        last_sent = self._last_sent()
        if last_sent is None:
            # The first run: alerts start from now, not from the list's history.
            self._keep_last_sent(self.store.latest_event_id())
            return False
        config = read_config(self.data_dir)
        if config is None:
            # Alerts are off: what happens meanwhile is not sent later, when they are turned on.
            latest = self.store.latest_event_id()
            if latest != last_sent:
                self._keep_last_sent(latest)
            return False
        events = self.store.alerts_after(last_sent, BATCH_SIZE)
        origin = self.origin()
        for event in events:
            try:
                self.send(config.server, compose(event, config.topic.strip(), origin))
            except AlertRefusedError as error:
                logger.warning(
                    "Skipped a phone alert for task {} ({}) that ntfy refused: {}",
                    event.task_id,
                    event.kind,
                    error,
                )
            else:
                logger.info("Sent a phone alert for task {} ({})", event.task_id, event.kind)
            self._keep_last_sent(event.event_id)
        return bool(events)

    def run_forever(self) -> None:
        while not self.stopping.is_set():
            version = self.store.version
            try:
                if self.send_once():
                    self.retry_seconds = FIRST_RETRY_SECONDS
                    continue
            except AlertError as error:
                logger.warning(
                    "Could not send a phone alert; trying again in {:.0f}s: {}",
                    self.retry_seconds,
                    error,
                )
                self.stopping.wait(self.retry_seconds)
                self.retry_seconds = min(self.retry_seconds * 2, LONGEST_RETRY_SECONDS)
                continue
            self.store.wait_for_change(version, IDLE_LOOK_SECONDS)

    def start(self) -> threading.Thread:
        thread = threading.Thread(target=self.run_forever, name="alerter", daemon=True)
        thread.start()
        return thread
