"""The link to each thing in mlem: a task, a list, a sticky note, a project, a project's dependency graph.

A link is the app's own address on the workspace's share domain plus ``/open/<kind>/<id>``. Clicked inside Imbue
Studio, the workspace opens it in mlem's window there (it routes this workspace's app addresses to their windows);
opened in a browser on a computer, the page hands it to Imbue Studio when Studio shows the workspace (``show``), and
shows it itself otherwise; on a phone it shows it itself. Either way the page opens what the link names and marks it.
"""

import json
import subprocess
from typing import Final, get_args

from loguru import logger

from todo.models import LinkKind

LINK_KINDS: Final[tuple[LinkKind, ...]] = get_args(LinkKind)

# The workspace's own window-arranging command (from the repo root, which the service runs from).
LAYOUT_PROGRAM: Final[str] = ".venv/bin/workspace-layout"
LAYOUT_TIMEOUT_SECONDS: Final[float] = 20.0
APP_NAME: Final[str] = "todo"


def open_path(kind: LinkKind, item_id: int) -> str:
    return f"/open/{kind}/{item_id}"


def link(origin: str | None, kind: LinkKind, item_id: int) -> str | None:
    """The link to one thing; None while the workspace has never been shared, as no address reaches it then."""
    return f"{origin}{open_path(kind, item_id)}" if origin else None


def task_link(origin: str | None, task_id: int, task_kind: str) -> str | None:
    return link(origin, "list" if task_kind == "list" else "task", task_id)


def page_path(kind: LinkKind, item_id: int) -> str:
    """Where the page shows what a link names: a task or list as the open task, a note on the Stickies board, a
    project as the project showing, a project's graph open over it."""
    if kind == "project":
        return f"/?project={item_id}"
    if kind == "graph":
        return f"/?project={item_id}&view=graph"
    if kind == "note":
        return f"/?note={item_id}"
    return f"/?task={item_id}"


class ShowFailedError(Exception):
    """The workspace could not put the page on a screen in Imbue Studio; the message says why."""


def show_in_studio(path: str) -> None:
    """Put mlem's page at ``path`` on the screen of the Imbue Studio window that shows this workspace: a mlem window
    already open there is pointed at it and raised, else one is opened. Raises ``ShowFailedError`` when no screen
    shows the workspace, or the workspace would not say which one to use."""
    client = _latest_connected_client()
    _run_layout(
        ["show", APP_NAME, "--path", path, "--repoint", "/", "--client", client]
    )


def _latest_connected_client() -> str:
    """The screen showing the workspace that was seen last: the one the owner is at."""
    try:
        clients = json.loads(_run_layout(["context"]))
    except ValueError as error:
        raise ShowFailedError(
            f"The workspace's screens could not be read: {error}"
        ) from error
    if not isinstance(clients, list):
        raise ShowFailedError("The workspace's screens could not be read.")
    connected = [
        client
        for client in clients
        if isinstance(client, dict)
        and client.get("is_connected")
        and client.get("client_id")
    ]
    if not connected:
        raise ShowFailedError("No Imbue Studio window shows this workspace right now.")
    latest = max(connected, key=lambda client: str(client.get("last_seen") or ""))
    return str(latest["client_id"])


def _run_layout(arguments: list[str]) -> str:
    try:
        completed = subprocess.run(
            [LAYOUT_PROGRAM, *arguments],
            capture_output=True,
            text=True,
            timeout=LAYOUT_TIMEOUT_SECONDS,
            stdin=subprocess.DEVNULL,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ShowFailedError(
            f"The workspace's windows could not be reached: {error}"
        ) from error
    if completed.returncode != 0:
        detail = completed.stderr.strip().splitlines()[-1:] or ["no reason given"]
        logger.info("workspace-layout {} refused: {}", arguments[0], detail[0])
        raise ShowFailedError(detail[0])
    return completed.stdout
