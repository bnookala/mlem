"""mlem, your to-do list and sticky notes board: say tasks and notes out loud on your Mac; outside agents work through the tasks, asking you questions as they go, and add to and draw on the board.

Services run from /home/user/workspace (the repo root). Conventions:

- Persistent state (anything written and read across runs -- cursors,
  caches, snapshots, user records): read and write it under ``DATA_DIR``
  (defined below), never a hardcoded ``data/.apps/todo/`` at the
  call site. ``DATA_DIR`` defaults to ``data/.apps/todo/`` but
  honors the ``TODO_DATA_DIR`` env var, so an editing agent can point a
  throwaway instance at a *copy* of the data instead of the live store
  (see the update-app skill). Do NOT use ``Path(__file__)``-based
  paths for state -- the bug to avoid is one process writing to
  ``/home/user/workspace/data/.apps/...`` while another reads from
  ``/home/user/workspace/system/apps/<pkg>/data/...``.
- Static assets shipped alongside this file (templates, default
  configs, bundled JSON): ``Path(__file__).parent / "assets/..."`` is
  fine and is the right pattern.
- Listen port: bind ``PORT`` (defined below), which defaults to this
  app's assigned port but honors the ``TODO_PORT`` env var, so
  an editing agent can boot a throwaway instance on a *spare* port
  alongside the live one (see the update-app skill). Never hardcode
  the port at the ``run_simple`` call.

This is a synchronous Flask app served by the threaded Werkzeug server.
The app owns its own browser origin (the forwarder routes
``http://todo.<workspace-host>/`` straight to this port), so it serves
at ``/`` and root-absolute URLs, cookies, and service workers all work
unmodified -- nothing rewrites anything. Use ``flask_sock`` if you need
WebSockets.
"""

import base64
import hashlib
import html
import json
import os
from datetime import date, datetime, timezone, tzinfo
from datetime import time as TimeOfDay
from functools import cache
from pathlib import Path
from urllib.parse import quote, urlparse
from zoneinfo import ZoneInfo

from app_schema.api_schema import (
    DEFAULT_API_SCHEMA_PATH,
    RouteModels,
    RouteTable,
    SchemalessRoute,
    register_api_schema_route,
)
from app_schema.routes import error_response, model_response, parse_request_body
from flask import (
    Flask,
    Response,
    abort,
    jsonify,
    request,
    send_file,
    send_from_directory,
)
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.logging import setup_logging
from loguru import logger
from pydantic import Field
from werkzeug.serving import run_simple
from workspace_themes.flask_routes import (
    THEME_STATIC_ROUTE_TABLE,
    register_workspace_theme_route,
)

from todo import agent_keys, etch, links, mcp_server, pictures, screens, transcriptions, whiteboard
from todo.board import GAP, NOTE_HEIGHT, NOTE_WIDTH
from todo.calendar_sync import CalendarSync, gateway_sender, is_this_data
from todo.calendar_sync import read_config as read_calendar_config
from todo.labels import Labeller
from todo.lists import ListDecider, parse_add_to_list
from todo.models import (
    OWNER_AUTHOR,
    AgentAccess,
    BoardDrawing,
    BoardDrawingChange,
    BoardPictures,
    BoardPicturesPlaced,
    BoardSetup,
    CalendarState,
    CalendarSwitch,
    CommentBody,
    CompleteBody,
    Deleted,
    DeletedNote,
    DeletedDesign,
    DeletedProject,
    Design,
    EtchPlace,
    NewScreens,
    ProjectScreensList,
    Screenshot,
    Invite,
    MacAppList,
    MacCode,
    MacConnect,
    MacDisconnected,
    MacStatus,
    NewInvite,
    NewDependency,
    NewItems,
    NewNote,
    NewProject,
    NewTask,
    NewVoiceNote,
    NoteBoard,
    NoteEdit,
    Project,
    ProjectEdit,
    ProjectFork,
    ProjectForked,
    ProjectList,
    ProjectRestore,
    ProjectRestored,
    ProjectSnapshot,
    QuickAdd,
    QuickAdded,
    ReleaseBody,
    Revoked,
    SaidCorrection,
    SearchResults,
    Settings,
    SettingsEdit,
    ShapeAuthor,
    ShowRequest,
    ShowResult,
    StickyNote,
    Task,
    TaskDetail,
    TaskEdit,
    TaskList,
    TextBody,
    UpdateBody,
    VoiceHelper,
    VoiceHelperList,
    VoiceHelperReport,
    TranscriptionAnswer,
    TranscriptionResult,
    TranscriptionStarted,
    TranscriptionWork,
    VoiceNote,
    VoiceNoteAdded,
    VoiceNoteList,
    WhenRead,
    Work,
)
from todo.note_shortener import ShortenError, shorten_note
from todo.notify import Alerter
from todo.reminders import Reminders
from todo.store import (
    Actor,
    Due,
    NoteNotFoundError,
    ProjectNotFoundError,
    TaskConflictError,
    TaskNotFoundError,
    TodoStore,
    VoiceNoteNotFoundError,
    due_from_when,
    utc_now,
)
from todo.titles import Titler
from todo.typed import read_typed_task
from todo.voice import (
    VoiceSplitError,
    rewrite_from_correction,
    split_voice_note,
    whole_note_as_task,
)
from todo.when import ReadText, describe_due, read_text, read_when_words

# Persistent state for this app lives under DATA_DIR. It defaults to
# ``data/.apps/todo/`` but is overridable via the ``TODO_DATA_DIR`` env var
# so a throwaway instance can run against a *copy* of the data while editing --
# see the update-app skill. Always read/write state through DATA_DIR;
# never hardcode ``data/.apps/todo/`` at a call site, or the override is
# bypassed. A writing call site should ``DATA_DIR.mkdir(parents=True,
# exist_ok=True)`` before writing.
LIVE_DATA_DIR = Path("data/.apps/todo")
DATA_DIR = Path(os.environ.get("TODO_DATA_DIR", str(LIVE_DATA_DIR)))

# Listen port. Defaults to this app's assigned port but is overridable via
# the ``TODO_PORT`` env var so an editing agent can boot a throwaway
# instance on a spare port next to the live one (see the update-app skill).
# Never hardcode the port at the ``run_simple`` call, or the override is bypassed.
PORT = int(os.environ.get("TODO_PORT", "8086"))

# The browser-side modules the workspace shell builds and every app serves from
# its own origin: the app contract (how a page talks to the shell framing it),
# the element context menu (the right-click menu whose last rows hand the
# clicked element to a chat), and the page kit's theme script (which puts the
# workspace's theme on the page and follows the one the shell names). A module import is a fetch without cookies, which
# the forwarder refuses across origins, so they are served here rather than from
# the shell. Relative to the repo root the service runs from, like DATA_DIR.
SHELL_STATIC_MODULES_DIR = Path("system/apps/system_interface/imbue/system_interface/static/_static")
SHELL_STATIC_MODULE_NAMES = ('app_contract.js', 'context_menu.js', 'workspace_theme.js')

# The page and its stylesheet and script, shipped beside this file.
STATIC_DIR = Path(__file__).parent / "static"
PAGE_ASSET_NAMES = ("app.css", "app.js")
# The handwriting the sticky notes are written in on both boards (its licence is fonts/Shantell_Sans-OFL.txt).
PAGE_FONT_NAMES = ("Shantell_Sans-Informal_Bold.woff2",)

# The script every page serves (keep it on every page): it connects the page to
# the shell, reports where the page is on the handshake so the shell can reopen
# this app's window at the same place, and installs the element context menu.
# A page visited outside the shell runs it harmlessly: nothing arrives, and the
# menu's Explain and Modify rows grey out.
SHELL_PAGE_SCRIPT_BODY = """
  import { connectToShell } from "/_static/app_contract.js";
  import { installElementContextMenu } from "/_static/context_menu.js";
  let handshake = null;
  const connection = connectToShell({
    onHandshake: (received) => {
      handshake = received;
      connection.location(location.pathname + location.search, document.title);
    },
  });
  installElementContextMenu({ connection, handshake: () => handshake });
"""
SHELL_PAGE_SCRIPT = f'<script type="module">{SHELL_PAGE_SCRIPT_BODY}</script>'


def inline_script_source(body: str) -> str:
    """The Content-Security-Policy source admitting one inline <script> whose body is exactly ``body``."""
    return "'sha256-" + base64.b64encode(hashlib.sha256(body.encode()).digest()).decode() + "'"


# Every HTML page is served under this policy (the app is reachable from the
# internet once the workspace is shared): scripts only from this origin plus the
# inline blocks listed here by hash, fetches, sockets and images only from this
# origin, inline styles, frames of any http(s) page, no plugins. Anything else a
# page pulls in (a CDN script, Google Fonts, an image hosted elsewhere, a
# third-party API called from the browser) is blocked until its origin is added
# to the matching directive; a new inline <script> needs its
# ``inline_script_source`` added.
# The browser posts every block to ``/_csp-report`` below, which logs it on
# stderr (the supervisor log), so a blocked resource is never silent; the
# ``'report-sample'`` makes the browser include where a blocked inline script
# is and how it starts, since the report otherwise names it only as "inline".
CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    f"script-src 'self' 'report-sample' {inline_script_source(SHELL_PAGE_SCRIPT_BODY)}; "
    "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; frame-src http: https:; "
    "object-src 'none'; base-uri 'self'; form-action 'self'; "
    "report-uri /_csp-report"
)
BROWSER_EXTENSION_SCHEMES = ("chrome-extension:", "moz-extension:", "safari-web-extension:")


class HealthResponse(FrozenModel):
    """What the health probe answers."""

    status: str = Field(description="Always 'ok'")


# What every route exchanges, which the app's API document publishes and every parse and answer
# is checked against (build-app skill, "The app describes its own API"): a route that reads or
# answers JSON names its pydantic models here and uses ``parse_request_body`` and
# ``model_response``; a page, a file or a stream is declared schemaless with the reason.
ROUTE_TABLE: RouteTable = {
    ("GET", "/"): SchemalessRoute(reason="the app's page"),
    ("GET", "/open/{kind}/{item_id}"): SchemalessRoute(
        reason="the app's page, opened on the task, list, sticky note, project or project's graph a link names"
    ),
    ("POST", "/api/show"): RouteModels(request_model=ShowRequest, response_model=ShowResult),
    ("GET", "/_static/{basename}"): SchemalessRoute(reason="a browser-side module the shell builds"),
    **THEME_STATIC_ROUTE_TABLE,
    ("GET", "/static/{basename}"): SchemalessRoute(reason="the page's own stylesheet and script"),
    ("GET", "/static/fonts/{basename}"): SchemalessRoute(reason="the font the sticky notes are written in"),
    ("GET", "/health"): RouteModels(response_model=HealthResponse),
    ("POST", "/_csp-report"): SchemalessRoute(reason="the browser's report of what the page's policy blocked"),
    ("GET", "/api/tasks"): RouteModels(response_model=TaskList),
    ("POST", "/api/tasks"): RouteModels(request_model=NewTask, response_model=Task, success_status=201),
    ("POST", "/api/quick-add"): RouteModels(request_model=QuickAdd, response_model=QuickAdded, success_status=201),
    ("GET", "/api/when"): RouteModels(response_model=WhenRead),
    ("GET", "/api/calendar"): RouteModels(response_model=CalendarState),
    ("PATCH", "/api/calendar"): RouteModels(request_model=CalendarSwitch, response_model=CalendarState),
    ("POST", "/api/tasks/{task_id}/items"): RouteModels(
        request_model=NewItems, response_model=TaskDetail, success_status=201
    ),
    ("GET", "/api/tasks/{task_id}"): RouteModels(response_model=TaskDetail),
    ("PATCH", "/api/tasks/{task_id}"): RouteModels(request_model=TaskEdit, response_model=TaskDetail),
    ("DELETE", "/api/tasks/{task_id}/board/{part}"): RouteModels(response_model=TaskDetail),
    ("POST", "/api/tasks/{task_id}/blockers"): RouteModels(
        request_model=NewDependency, response_model=TaskDetail, success_status=201
    ),
    ("DELETE", "/api/tasks/{task_id}/blockers/{blocker_id}"): RouteModels(response_model=TaskDetail),
    ("DELETE", "/api/tasks/{task_id}"): RouteModels(response_model=Deleted),
    ("POST", "/api/tasks/{task_id}/replies"): RouteModels(request_model=TextBody, response_model=TaskDetail),
    ("PATCH", "/api/tasks/{task_id}/events/{event_id}"): RouteModels(request_model=TextBody, response_model=TaskDetail),
    ("POST", "/api/tasks/{task_id}/said"): RouteModels(request_model=SaidCorrection, response_model=TaskDetail),
    ("POST", "/api/tasks/{task_id}/seen"): RouteModels(response_model=TaskDetail),
    ("POST", "/api/tasks/{task_id}/claim"): RouteModels(response_model=TaskDetail),
    ("POST", "/api/tasks/{task_id}/updates"): RouteModels(request_model=UpdateBody, response_model=TaskDetail),
    ("POST", "/api/tasks/{task_id}/comments"): RouteModels(request_model=CommentBody, response_model=TaskDetail),
    ("POST", "/api/tasks/{task_id}/questions"): RouteModels(request_model=TextBody, response_model=TaskDetail),
    ("POST", "/api/tasks/{task_id}/complete"): RouteModels(request_model=CompleteBody, response_model=TaskDetail),
    ("POST", "/api/tasks/{task_id}/release"): RouteModels(request_model=ReleaseBody, response_model=TaskDetail),
    ("GET", "/api/work"): RouteModels(response_model=Work),
    ("GET", "/api/voice-notes"): RouteModels(response_model=VoiceNoteList),
    ("POST", "/api/voice-notes"): RouteModels(
        request_model=NewVoiceNote, response_model=VoiceNoteAdded, success_status=201
    ),
    ("GET", "/api/voice-notes/{note_id}"): RouteModels(response_model=VoiceNote),
    ("GET", "/api/notes"): RouteModels(response_model=NoteBoard),
    ("POST", "/api/notes"): RouteModels(request_model=NewNote, response_model=StickyNote, success_status=201),
    ("GET", "/api/notes/{note_id}"): RouteModels(response_model=StickyNote),
    ("PATCH", "/api/notes/{note_id}"): RouteModels(request_model=NoteEdit, response_model=StickyNote),
    ("DELETE", "/api/notes/{note_id}"): RouteModels(response_model=DeletedNote),
    ("POST", "/api/notes/{note_id}/shorten"): RouteModels(response_model=StickyNote),
    ("GET", "/api/board/setup"): RouteModels(response_model=BoardSetup),
    ("GET", "/api/board/drawing"): RouteModels(response_model=BoardDrawing),
    ("POST", "/api/board/drawing"): RouteModels(request_model=BoardDrawingChange, response_model=BoardDrawing),
    ("GET", "/static/board/{name}"): SchemalessRoute(reason="tldraw's board: its script, stylesheet, fonts, and icons"),
    ("GET", "/static/board-dev/{name}"): SchemalessRoute(
        reason="tldraw's development build, served only when TODO_TLDRAW_DEV=1 turns it on"
    ),
    ("GET", "/embed/whiteboard"): SchemalessRoute(reason="a page with one project's whiteboard alone, to sit in a frame"),
    ("GET", "/embed/whiteboard.js"): SchemalessRoute(reason="the script that starts the embedded whiteboard's page"),
    ("GET", "/api/settings"): RouteModels(response_model=Settings),
    ("PATCH", "/api/settings"): RouteModels(request_model=SettingsEdit, response_model=Settings),
    ("GET", "/api/projects"): RouteModels(response_model=ProjectList),
    ("POST", "/api/projects"): RouteModels(request_model=NewProject, response_model=Project, success_status=201),
    ("GET", "/api/projects/{project_id}"): RouteModels(response_model=Project),
    ("PATCH", "/api/projects/{project_id}"): RouteModels(request_model=ProjectEdit, response_model=Project),
    ("DELETE", "/api/projects/{project_id}"): RouteModels(response_model=DeletedProject),
    ("POST", "/api/projects/{project_id}/purge"): RouteModels(response_model=Project),
    ("GET", "/api/projects/{project_id}/snapshot"): RouteModels(response_model=ProjectSnapshot),
    ("POST", "/api/projects/{project_id}/restore"): RouteModels(request_model=ProjectRestore, response_model=ProjectRestored),
    ("POST", "/api/projects/fork"): RouteModels(request_model=ProjectFork, response_model=ProjectForked, success_status=201),
    ("GET", "/api/search"): RouteModels(response_model=SearchResults),
    ("GET", "/api/etch"): RouteModels(response_model=EtchPlace),
    ("POST", "/api/board/pictures"): RouteModels(request_model=BoardPictures, response_model=BoardPicturesPlaced, success_status=201),
    ("GET", "/api/projects/{project_id}/screens"): RouteModels(response_model=ProjectScreensList),
    ("PUT", "/api/projects/{project_id}/screens/{design_key}"): RouteModels(request_model=NewScreens, response_model=Design),
    ("DELETE", "/api/projects/{project_id}/screens/{design_key}"): RouteModels(response_model=DeletedDesign),
    ("GET", "/api/projects/{project_id}/screens/{design_key}/{file_name}"): SchemalessRoute(
        reason="one screenshot of a design, a PNG"
    ),
    ("POST", "/api/mac/codes"): RouteModels(response_model=MacCode, success_status=201),
    ("POST", "/api/mac/connect"): RouteModels(request_model=MacConnect, response_model=MacStatus),
    ("GET", "/api/mac/status"): RouteModels(response_model=MacStatus),
    ("GET", "/api/macs"): RouteModels(response_model=MacAppList),
    ("DELETE", "/api/macs/{agent_id}"): RouteModels(response_model=MacDisconnected),
    ("GET", "/api/voice-helpers"): RouteModels(response_model=VoiceHelperList),
    ("POST", "/api/voice-helpers/report"): RouteModels(request_model=VoiceHelperReport, response_model=VoiceHelper),
    ("POST", "/api/transcriptions"): RouteModels(response_model=TranscriptionStarted, success_status=201),
    ("GET", "/api/transcriptions/{job_id}"): RouteModels(response_model=TranscriptionResult),
    ("GET", "/api/voice-helpers/transcriptions/next"): RouteModels(response_model=TranscriptionWork),
    ("GET", "/api/voice-helpers/transcriptions/{job_id}/audio"): SchemalessRoute(
        reason="the recording to write down, a 16 kHz mono 16-bit WAV"
    ),
    ("POST", "/api/voice-helpers/transcriptions/{job_id}"): RouteModels(
        request_model=TranscriptionAnswer, response_model=TranscriptionResult
    ),
    ("GET", "/api/agent-access"): RouteModels(response_model=AgentAccess),
    ("POST", "/api/agent-access/invites"): RouteModels(request_model=NewInvite, response_model=Invite, success_status=201),
    ("DELETE", "/api/agent-access/agents/{agent_id}"): RouteModels(response_model=Revoked),
    ("GET", "/mcp"): SchemalessRoute(reason="the MCP server offers no event stream, so GET answers 405"),
    ("POST", "/mcp"): SchemalessRoute(reason="the MCP server: JSON-RPC messages over MCP's streamable HTTP transport"),
    ("DELETE", "/mcp"): SchemalessRoute(reason="the MCP server keeps no sessions, so DELETE answers 405"),
}

app = Flask("todo", static_folder=None)
# The app describes its own API: an OpenAPI document of every route below, served at the
# manifest's api_schema_path.
register_api_schema_route(
    app, DEFAULT_API_SCHEMA_PATH, title='mlem', description='mlem, your to-do list and sticky notes board: say tasks and notes out loud on your Mac; outside agents work through the tasks, asking you questions as they go, and add to and draw on the board.', route_table=ROUTE_TABLE
)
# The workspace's theme files, which the page kit loads from /_static/themes/ on this origin.
register_workspace_theme_route(app)

# Longest a request may wait for something to change (the page's live updates, an agent's "wait for work").
MAX_WAIT_SECONDS = 50


# Where the owner's time zone is kept: what Imbue Studio last reported (the workspace keeps it at boot), else the
# container's own. TODO_TIMEZONE names one outright.
TIMEZONE_FILES = (Path("data/.state/user_timezone"), Path("/etc/timezone"))


def owner_zone() -> tzinfo:
    """The owner's time zone, in which a task's day and time of day are read and kept; UTC when none is known."""
    names = [os.environ.get("TODO_TIMEZONE", "")]
    for path in TIMEZONE_FILES:
        try:
            names.append(path.read_text())
        except OSError:
            continue
    for name in names:
        try:
            return ZoneInfo(name.strip())
        except (ValueError, KeyError):
            continue
    return timezone.utc


@cache
def _store() -> TodoStore:
    return TodoStore(DATA_DIR / "todo.sqlite3", zone=owner_zone(), link_origin=agent_keys.public_origin)


@cache
def _calendar() -> CalendarSync:
    return CalendarSync(_store(), DATA_DIR, agent_keys.public_origin, gateway_sender())


class Caller(FrozenModel):
    """Who sent the request, from the identity the workspace's gateway stamps on it.

    No gateway header means the request came from inside the workspace: the owner, or an agent running there that
    names itself with ``X-Agent-Name``.
    """

    is_agent: bool
    is_owner: bool
    name: str
    agent_id: str | None
    user_id: str | None
    # mlem's app on one of the owner's Macs, connected to act as them (agent_id is then its key's).
    is_mac_app: bool = False


# What mlem's Mac app sends on every request, so its key acts as the owner (once the owner connected it); the voice
# helper on the same Mac sends the same key without it, and stays an agent.
MAC_APP_HEADER = "X-Mlem-Mac-App"


def current_caller() -> Caller:
    raw = request.headers.get("X-Imbue-Identity")
    if raw is None:
        local_name = request.headers.get("X-Agent-Name", "").strip()[:80]
        if local_name:
            return Caller(is_agent=True, is_owner=False, name=local_name, agent_id=f"local:{local_name}", user_id=None)
        return Caller(is_agent=False, is_owner=True, name="You", agent_id=None, user_id=None)
    try:
        identity = json.loads(raw)
    except ValueError:
        identity = {}
    if not isinstance(identity, dict):
        identity = {}
    if identity.get("agent_id"):
        name = str(identity.get("agent_name") or "Agent")
        agent_id = str(identity["agent_id"])
        if request.headers.get(MAC_APP_HEADER) and _store().mac_app(agent_id) is not None:
            return Caller(is_agent=False, is_owner=True, name="You", agent_id=agent_id, user_id=None, is_mac_app=True)
        return Caller(is_agent=True, is_owner=False, name=name, agent_id=agent_id, user_id=None)
    is_owner = bool(identity.get("owner"))
    user_id = identity.get("user_id")
    return Caller(
        is_agent=False,
        is_owner=is_owner,
        name="You" if is_owner else str(identity.get("email") or "A visitor"),
        agent_id=None,
        user_id=str(user_id) if user_id else None,
    )


def _shape_author(caller: Caller) -> ShapeAuthor:
    """The caller as a whiteboard keeps who drew or changed a shape: the owner (and the owner's Mac app, and programs
    in the workspace), a person let in through the sharing link, or an agent."""
    if caller.is_agent:
        return ShapeAuthor(key=f"agent:{caller.agent_id or caller.name}", name=caller.name, kind="agent")
    if caller.is_owner:
        return OWNER_AUTHOR
    return ShapeAuthor(key=f"user:{caller.user_id or caller.name}", name=caller.name, kind="person")


def _agent_actor(caller: Caller) -> Actor:
    """The caller as the agent acting on a task; someone without an agent's key acts as an agent in the workspace."""
    if caller.is_agent and caller.agent_id:
        return Actor(kind="agent", name=caller.name, agent_id=caller.agent_id)
    return Actor(kind="agent", name="Agent in your workspace", agent_id="local:workspace")


def _person_only() -> Response | None:
    if current_caller().is_agent:
        return error_response("Only the list's owner can do this; agents claim, update, ask, complete, or release.", 403)
    return None


def _owner_only() -> Response | None:
    caller = current_caller()
    if caller.is_agent or not caller.is_owner:
        return error_response("Only the workspace's owner can manage agent keys.", 403)
    return None


def _wait_seconds(raw: str | None) -> float:
    try:
        return max(0.0, min(float(raw or 0), MAX_WAIT_SECONDS))
    except ValueError:
        return 0.0


@app.after_request
def add_content_security_policy(response: Response) -> Response:
    if response.mimetype == "text/html":
        response.headers.setdefault("Content-Security-Policy", CONTENT_SECURITY_POLICY)
    return response


@app.route("/")
def index() -> Response:
    """The app's page."""
    page = (STATIC_DIR / "index.html").read_text()
    return Response(page.replace("</body>", SHELL_PAGE_SCRIPT + "</body>"), mimetype="text/html")


@app.route("/open/<kind>/<int:item_id>")
def open_link(kind: str, item_id: int) -> Response:
    """The app's page, opened on what a link names: /open/task/<id>, /open/list/<id>, /open/note/<id> (a sticky
    note), /open/project/<id>, or /open/graph/<project id> (a project's dependency graph). Every task, list, sticky note
    and project carries its link (`link`), and a project its graph's (`graph_link`)."""
    if kind not in links.LINK_KINDS:
        abort(404)
    return index()


@app.route("/static/<basename>")
def page_asset(basename: str) -> Response:
    """The page's own stylesheet or script."""
    if basename not in PAGE_ASSET_NAMES:
        abort(404)
    mimetype = "text/css" if basename.endswith(".css") else "text/javascript"
    return send_file(STATIC_DIR / basename, mimetype=mimetype, max_age=0)


@app.route("/static/fonts/<basename>")
def page_font(basename: str) -> Response:
    """The handwriting the sticky notes are written in."""
    if basename not in PAGE_FONT_NAMES:
        abort(404)
    return send_file(STATIC_DIR / "fonts" / basename, mimetype="font/woff2", max_age=86400)


@app.route("/_csp-report", methods=["POST"])
def content_security_policy_report() -> Response:
    """Where the browser reports what the page's security policy blocked."""
    body = request.get_json(force=True, silent=True)
    report = body.get("csp-report") if isinstance(body, dict) else None
    if not isinstance(report, dict):
        return Response(status=204)
    blocked, page, source, directive, line, sample = (
        str(report.get(key, ""))[:500]
        for key in ("blocked-uri", "document-uri", "source-file", "effective-directive", "line-number", "script-sample")
    )
    # A block caused by a browser extension is the policy doing its job and is not logged.
    if blocked.startswith(BROWSER_EXTENSION_SCHEMES) or source.startswith(BROWSER_EXTENSION_SCHEMES):
        return Response(status=204)
    # An inline script or style is reported as "inline": say where it is and how it starts instead.
    where = f" at {source}:{line}" if source and line else ""
    starting = f" starting {sample!r}" if sample else ""
    remedy = (
        "add its inline_script_source to CONTENT_SECURITY_POLICY if the page needs it"
        if blocked == "inline"
        else "add its origin to CONTENT_SECURITY_POLICY if the page needs it"
    )
    logger.error(
        "Content-Security-Policy blocked {!r} on {!r} ({}){}{}; {}", blocked, page, directive, where, starting, remedy
    )
    return Response(status=204)


@app.route("/_static/<basename>")
def shell_module(basename: str) -> Response:
    """One of the browser-side modules the workspace shell builds and every app serves from its own origin."""
    # The shell-built modules and nothing else: a name that is not one of
    # them is a 404, so this route can never read outside that directory.
    if basename not in SHELL_STATIC_MODULE_NAMES:
        abort(404)
    module_path = SHELL_STATIC_MODULES_DIR / basename
    if not module_path.is_file():
        abort(404)
    # Flask resolves a relative path against the app's own directory, not the cwd.
    return send_file(module_path.absolute(), mimetype="text/javascript")


@app.route("/health")
def health() -> Response:
    """Whether the app is up."""
    return model_response(HealthResponse(status="ok"))


# -- tasks -----------------------------------------------------------------


@app.errorhandler(TaskNotFoundError)
@app.errorhandler(VoiceNoteNotFoundError)
@app.errorhandler(NoteNotFoundError)
@app.errorhandler(ProjectNotFoundError)
def _not_found(error: Exception) -> Response:
    return error_response(str(error), 404)


def _project_arg() -> int | None:
    """The project a request is about (`?project=<id>`), or None for the default project (or every project)."""
    raw = request.args.get("project", "")
    return int(raw) if raw.isdigit() else None


@app.errorhandler(TaskConflictError)
def _conflict(error: TaskConflictError) -> Response:
    return error_response(str(error), 409)


@app.route("/api/tasks")
def list_tasks() -> Response:
    """List the tasks on the list, oldest first.

    Query parameters: `status` narrows the list to `open`, `working`, `waiting`, `done`, or `active` (everything not
    done); `project` (a project's id) to one project, else every project (for an agent, every project the owner lets
    agents into). `after` with `wait` (seconds, at most 50) holds the answer until the list's version differs from
    `after`, for live updates.
    """
    after = request.args.get("after")
    if after is not None and after.isdigit():
        _store().wait_for_change(int(after), _wait_seconds(request.args.get("wait")))
    status = request.args.get("status")
    if status not in (None, "all", "active", "open", "working", "waiting", "done"):
        return error_response("status must be one of active, open, working, waiting, done, all", 400)
    store = _store()
    version = store.version
    try:
        tasks = store.list_tasks(status, _project_arg(), is_for_agent=current_caller().is_agent)
    except ProjectNotFoundError:
        # A project deleted while the page waited on its list: there is nothing in it now.
        tasks = []
    return model_response(TaskList(tasks=tasks, version=version, time_zone=str(getattr(store.zone, "key", "UTC"))))


@app.route("/api/tasks", methods=["POST"])
def add_task() -> Response:
    """Add a task, a list, or an item to a list.

    Typed by the owner, or added by an agent (for example a follow-up it found, or a list it made for the owner from
    a request: `kind` list with its first `items`, and `made_for_task_id` naming the task it is for). A list's `notes`
    are its instructions for how agents work through it. Agents leave a task or a list alone unless it says
    `for_agents`, except a list the owner adds while Claude reads whether its wording asks for an agent. With
    `list_id`, the task is added as an item at the end of that list. `board` gives a task or a list a board of its
    own: a whiteboard, sticky notes (stickies), or both. `project_id` puts it in a project; left out, the default one.
    `when` says when it is for in words ("tomorrow at 5", "by Friday"), or `due_date` (with `due_time`) says it
    outright; a time of day is reminded of on the owner's phone at that time, unless `remind_minutes_before` says
    otherwise. Words mlem cannot read as a time answer 400. `origin` says where it came from outside mlem (a message
    in etch, with a link back) and `canvas_ref` which parts of its project's whiteboard it was made from; a list's
    first items carry them too.
    """
    body = parse_request_body(NewTask)
    caller = current_caller()
    store = _store()
    source = "agent" if caller.is_agent else "typed"
    try:
        due = _due_of(body, store)
    except UnreadableDueError as error:
        return error_response(str(error), 400)
    if body.list_id is not None:
        if body.kind != "task":
            return error_response("A list cannot be an item on another list.", 400)
        (item,) = store.add_items(body.list_id, [body.title], source, caller.name, body.origin, body.canvas_ref)
        if due is not None:
            store.set_due(item.id, due)
            (item,) = store.list_tasks_by_id([item.id])
        return model_response(item, 201)
    if body.kind == "list":
        listing = store.create_list(
            title=body.title,
            notes=body.notes,
            items=body.items,
            for_agents=bool(body.for_agents),
            source=source,
            added_by=caller.name,
            made_for_task_id=body.made_for_task_id,
            is_decided=caller.is_agent or body.for_agents is not None,
            project_id=body.project_id,
            due=due,
            origin=body.origin,
            canvas_ref=body.canvas_ref,
        )
        if body.board != "none":
            store.edit_task(listing.id, TaskEdit(board=body.board))
        (task,) = store.list_tasks_by_id([listing.id])
        return model_response(task, 201)
    if body.items:
        return error_response("Only a list has items.", 400)
    task = store.create_task(
        title=body.title,
        notes=body.notes,
        for_agents=bool(body.for_agents),
        source=source,
        added_by=caller.name,
        board=body.board,
        project_id=body.project_id,
        due=due,
        origin=body.origin,
        canvas_ref=body.canvas_ref,
    )
    return model_response(task, 201)


class UnreadableDueError(Exception):
    """A new task's day or time could not be read; the message says why, in words for the caller."""


def _due_of(body: NewTask, store: TodoStore) -> Due | None:
    """When a new task is for: read from ``when``'s words, or from ``due_date`` and ``due_time``; raises
    ``UnreadableDueError`` for words that say no time mlem reads, or a day that is not one."""
    if body.when is not None and body.when.strip():
        when = read_when_words(body.when, store.local_now())
        if when is None:
            raise UnreadableDueError(
                f"mlem could not read a day or time in “{body.when.strip()}”: try “tomorrow at 5”, “by Friday” or a date."
            )
        due = due_from_when(when)
    elif body.due_date is not None:
        try:
            due = Due(
                due_date=date.fromisoformat(body.due_date),
                due_time=TimeOfDay.fromisoformat(body.due_time) if body.due_time else None,
                kind=body.due_kind,
            )
        except ValueError as error:
            raise UnreadableDueError(f"That is not a day and time there is: {error}.") from error
    else:
        return None
    if due.due_time is not None:
        due = due.model_copy(update={"remind_before": body.remind_minutes_before if body.remind_minutes_before is not None else 0})
    return due


@app.route("/api/tasks/<int:task_id>/items", methods=["POST"])
def add_list_items(task_id: int) -> Response:
    """Add items to the end of a list; each is a task of its own, which agents may work on when the list says so."""
    caller = current_caller()
    body = parse_request_body(NewItems)
    store = _store()
    store.add_items(task_id, body.items, "agent" if caller.is_agent else "typed", caller.name, body.origin, body.canvas_ref)
    return model_response(store.get_task(task_id), 201)


@app.route("/api/quick-add", methods=["POST"])
def quick_add() -> Response:
    """Add what was typed in the add box: a task, a list, or ("add eggs to the shopping list") items on a list.

    With `kind` task, text that asks to add things to a list adds each to that list, found by its name ("the
    shopping list" is "Shopping list"), making it when there is none; any other text is a task, which agents leave
    alone until the owner turns "Agents can work on this" on, unless it asks for one ("have an agent compare
    flights"). With `kind` list, the text names a new list. Either may end by asking for a board of its own (", add
    a whiteboard", ", add whiteboard and stickies"); that ask, and the one for an agent, come off the title. Words
    saying when it is for ("tomorrow at 5", "by Friday", "remind me to ... tonight") come off the title too and set
    its day and time (a time of day is reminded of at that time), unless `keep_words` asks to keep them; the title
    as typed is kept. It all lands in `project_id` (the default project when left out), where a named list is looked
    for too.
    """
    body = parse_request_body(QuickAdd)
    caller = current_caller()
    store = _store()
    source = "agent" if caller.is_agent else "typed"
    text = " ".join(body.text.split())
    project_id = body.project_id if body.project_id is not None else store.default_project_id
    if body.kind == "task":
        asked = parse_add_to_list(text, lambda name: store.find_list(name, project_id) is not None)
        if asked is not None:
            listing, items, is_new = store.add_to_named_list(asked.list_name, asked.items, source, caller.name, project_id)
            (added_to,) = store.list_tasks_by_id([listing.id])
            return model_response(QuickAdded(task=None, added_to=added_to, items=items, made_list=is_new), 201)
    typed = read_typed_task(text)
    title, due = typed.title, None
    if not body.keep_words:
        read = read_text(typed.title, store.local_now())
        title, due = read.title, due_from_when(read.when) if read.when is not None else None
    title_as_given = text if title != typed.title else None
    if body.kind == "list":
        listing = store.create_list(
            title, "", [], typed.for_agents, source, caller.name,
            is_decided=caller.is_agent or typed.for_agents, project_id=project_id, due=due, title_as_given=title_as_given,
        )
        if typed.board != "none":
            store.edit_task(listing.id, TaskEdit(board=typed.board))
        (made,) = store.list_tasks_by_id([listing.id])
        return model_response(QuickAdded(task=made, added_to=None, items=[], made_list=True), 201)
    task = store.create_task(
        title=title, notes="", for_agents=typed.for_agents, source=source, added_by=caller.name, board=typed.board,
        project_id=project_id, due=due, title_as_given=title_as_given,
    )
    return model_response(QuickAdded(task=task, added_to=None, items=[], made_list=False), 201)


def _calendar_state() -> CalendarState:
    sync = _calendar()
    config = read_calendar_config(DATA_DIR)
    return CalendarState(
        enabled=config.enabled,
        is_this_data=not config.data_dir or is_this_data(config, DATA_DIR),
        can_reach=sync.send is not None,
        calendar_name=config.calendar_name,
        events=len(_store().calendar_events()),
        synced_at=sync.status.synced_at,
        problem=sync.status.problem,
    )


@app.route("/api/calendar")
def calendar_state() -> Response:
    """Whether tasks with a time of day go on the owner's Google Calendar (a calendar of their own, "mlem"), and how
    that is going. Owner only."""
    refused = _person_only()
    if refused is not None:
        return refused
    return model_response(_calendar_state())


@app.route("/api/calendar", methods=["PATCH"])
def switch_calendar() -> Response:
    """Turn putting tasks with a time of day on the owner's Google Calendar on or off. On makes the "mlem" calendar
    when there is none and fills it at once; off leaves the calendar and its events as they are. Owner only."""
    refused = _person_only()
    if refused is not None:
        return refused
    body = parse_request_body(CalendarSwitch)
    _calendar().turn(body.enabled)
    # Wakes the sync, which waits for the list to change.
    _store().touch()
    return model_response(_calendar_state())


@app.route("/api/when")
def read_when() -> Response:
    """Read what the add box holds so far for the day and time it says (`text`), as adding it would: the title left
    once those words come off, and when it is for. With `words=1`, `text` only says when, as a task's When box takes
    it. Nothing is added."""
    store = _store()
    text = " ".join(request.args.get("text", "")[:500].split())
    now = store.local_now()
    if request.args.get("words") == "1":
        # Only words saying when, as a task's When box takes them ("tomorrow at 5").
        read = ReadText(title="", when=read_when_words(text, now))
    else:
        read = read_text(read_typed_task(text).title, now)
    when = read.when
    return model_response(
        WhenRead(
            title=read.title,
            due_date=when.due_date.isoformat() if when is not None else None,
            due_time=when.due_time.strftime("%H:%M") if when is not None and when.due_time is not None else None,
            due_kind=when.kind if when is not None else "on",
            words=when.words if when is not None else "",
            asked_reminder=read.asked_reminder,
            described=describe_due(when.due_date, when.due_time, when.kind, now.date()) if when is not None else "",
        )
    )


@app.route("/api/tasks/<int:task_id>")
def get_task(task_id: int) -> Response:
    """Get one task in full: its thread of questions, replies, and updates, and the voice note it came from.

    An agent gets 403 on a task in a project the owner keeps agents out of.
    """
    store = _store()
    if current_caller().is_agent and not store.agent_may_see(task_id):
        return error_response(store.agent_task_gate(task_id) or "The owner has not let agents into this project.", 403)
    return model_response(store.get_task(task_id))


@app.route("/api/tasks/<int:task_id>", methods=["PATCH"])
def edit_task(task_id: int) -> Response:
    """Change a task: its title, notes, labels, whether agents may work on it, or mark it done, reopen it, or take it back.

    Owner only. Turning off `for_agents` while an agent holds the task takes it back from that agent. Labels the
    owner sets replace the ones Claude picked, and Claude leaves them alone from then on. `pinned` keeps it at the top
    of the list; `board` gives it a board of its own (or puts that away, keeping what is on it). `project_id` moves it
    to another project with its board (a list with its items; an item moves with its list, 409), taking back from an
    agent what the new project keeps agents off; an unknown project answers 404. `origin` and `canvas_ref` change
    where it came from and what on the whiteboard it was made from (null takes either away).
    """
    refused = _person_only()
    if refused is not None:
        return refused
    return model_response(_store().edit_task(task_id, parse_request_body(TaskEdit)))


@app.route("/api/tasks/<int:task_id>/blockers", methods=["POST"])
def add_task_blocker(task_id: int) -> Response:
    """Make a task, list or list item wait on another: it is blocked until that is done. Owner only.

    Anything may block anything, in any project. One that closes a circle (the blocker already waits on this, directly
    or through other things) is kept, and `in_circle` says so: nothing in a circle can start until a link is removed.
    Waiting on itself, or on the same thing twice, is refused (409). Agents are not offered a blocked task.
    """
    refused = _person_only()
    if refused is not None:
        return refused
    body = parse_request_body(NewDependency)
    return model_response(_store().add_blocker(task_id, body.blocker_id, current_caller().name), 201)


@app.route("/api/tasks/<int:task_id>/blockers/<int:blocker_id>", methods=["DELETE"])
def remove_task_blocker(task_id: int, blocker_id: int) -> Response:
    """Stop a task, list or list item waiting on another. Owner only."""
    refused = _person_only()
    if refused is not None:
        return refused
    return model_response(_store().remove_blocker(task_id, blocker_id))


@app.route("/api/tasks/<int:task_id>/board/<part>", methods=["DELETE"])
def remove_task_board_part(task_id: int, part: str) -> Response:
    """Remove a task's (or list's) own whiteboard or its sticky notes, with everything on it, for good. Owner only.

    `whiteboard` takes what is drawn on its whiteboard; `stickies` takes its sticky notes (off its whiteboard too).
    Removing the last part it has takes its notes and drawing both.
    """
    refused = _person_only()
    if refused is not None:
        return refused
    if part not in ("whiteboard", "stickies"):
        return error_response("The part to remove is whiteboard or stickies.", 404)
    return model_response(_store().remove_board_part(task_id, "whiteboard" if part == "whiteboard" else "stickies"))


@app.route("/api/tasks/<int:task_id>", methods=["DELETE"])
def delete_task(task_id: int) -> Response:
    """Delete a task and its thread. Owner only."""
    refused = _person_only()
    if refused is not None:
        return refused
    _store().delete_task(task_id)
    return model_response(Deleted(deleted=task_id))


@app.route("/api/tasks/<int:task_id>/replies", methods=["POST"])
def reply_to_task(task_id: int) -> Response:
    """Reply on a task's thread. Owner only.

    A reply to an agent's question hands the task back to that agent, which sees it through `GET /api/work`.
    """
    refused = _person_only()
    if refused is not None:
        return refused
    return model_response(_store().reply(task_id, parse_request_body(TextBody).text))


@app.route("/api/tasks/<int:task_id>/events/<int:event_id>", methods=["PATCH"])
def edit_reply(task_id: int, event_id: int) -> Response:
    """Edit one of your replies on a task. Owner only.

    What it said before is kept. The agent working the task, or that finished it, hears of the edit through
    `GET /api/work`, as it does of a new reply.
    """
    refused = _person_only()
    if refused is not None:
        return refused
    return model_response(_store().edit_reply(task_id, event_id, parse_request_body(TextBody).text))


@app.route("/api/tasks/<int:task_id>/said", methods=["POST"])
def correct_what_you_said(task_id: int) -> Response:
    """Correct what you said in the voice note a task came from, where the speech model heard it wrong. Owner only.

    Claude redoes the task's title and notes from your words. The thread records the correction, with the title and
    notes as they were, and the agent working the task, or that finished it, sees it through `GET /api/work`.
    """
    refused = _person_only()
    if refused is not None:
        return refused
    correction = parse_request_body(SaidCorrection).text
    store = _store()
    task = store.get_task(task_id)
    if task.voice_note is None:
        raise TaskConflictError("Only a task from a voice note has what you said to correct.")
    try:
        rewrite, problem = rewrite_from_correction(task.said or task.voice_note.text, correction, task.title, task.notes), ""
    except VoiceSplitError as error:
        logger.warning("Kept task {}'s title and notes after a correction: {}", task_id, error)
        rewrite, problem = None, "Claude could not redo them just now."
    return model_response(store.correct_said(task_id, correction, rewrite, problem))


@app.route("/api/tasks/<int:task_id>/seen", methods=["POST"])
def mark_task_seen(task_id: int) -> Response:
    """Note that you have looked at a task, so an agent's tag on it no longer asks for your attention. Owner only."""
    refused = _person_only()
    if refused is not None:
        return refused
    return model_response(_store().mark_seen(task_id))


@app.route("/api/tasks/<int:task_id>/claim", methods=["POST"])
def claim_task(task_id: int) -> Response:
    """Claim an open task, so no other agent works on it (409 when another agent has it, or it is not for agents).

    An agent may also claim a task it finished again, once the owner has followed up on it.
    """
    return model_response(_store().claim(task_id, _agent_actor(current_caller())))


@app.route("/api/tasks/<int:task_id>/updates", methods=["POST"])
def post_update(task_id: int) -> Response:
    """Post a progress update on a task the calling agent holds; `tag_owner` flags it for the owner's attention."""
    body = parse_request_body(UpdateBody)
    return model_response(_store().post_update(task_id, _agent_actor(current_caller()), body.text, body.tag_owner))


@app.route("/api/tasks/<int:task_id>/comments", methods=["POST"])
def comment_on_task(task_id: int) -> Response:
    """Comment on any task, held or not: answer the owner's comment, or say anything worth saying about it.

    `tag_owner` flags the comment for the owner's attention: the task shows as mentioning them until they look.
    """
    body = parse_request_body(CommentBody)
    return model_response(_store().comment(task_id, _agent_actor(current_caller()), body.text, body.tag_owner))


@app.route("/api/tasks/<int:task_id>/questions", methods=["POST"])
def ask_question(task_id: int) -> Response:
    """Ask the owner a question about a task the calling agent holds; the task waits on the owner's reply."""
    text = parse_request_body(TextBody).text
    return model_response(_store().ask_question(task_id, _agent_actor(current_caller()), text))


@app.route("/api/tasks/<int:task_id>/complete", methods=["POST"])
def complete_task(task_id: int) -> Response:
    """Mark a task the calling agent holds done, saying what was done."""
    result = parse_request_body(CompleteBody).result
    return model_response(_store().complete(task_id, _agent_actor(current_caller()), result))


@app.route("/api/tasks/<int:task_id>/release", methods=["POST"])
def release_task(task_id: int) -> Response:
    """Give a task the calling agent holds back to the list, saying why."""
    reason = parse_request_body(ReleaseBody).reason
    return model_response(_store().release(task_id, _agent_actor(current_caller()), reason))


@app.route("/api/work")
def get_work() -> Response:
    """What the calling agent should do next: replies from the owner, the tasks it holds, and open tasks to claim.

    Query parameter `wait` (seconds, at most 50): when there is no reply and no open task, hold the answer until
    there is one or the time runs out.
    """
    agent = _agent_actor(current_caller())
    return model_response(_store().wait_for_work(agent, _wait_seconds(request.args.get("wait"))))


# -- voice notes -----------------------------------------------------------


@app.route("/api/voice-notes")
def list_voice_notes() -> Response:
    """List recent voice notes, newest first, each kept exactly as it arrived (query parameter `limit`, default 20)."""
    raw_limit = request.args.get("limit", "20")
    limit = max(1, min(int(raw_limit), 200)) if raw_limit.isdigit() else 20
    return model_response(VoiceNoteList(voice_notes=_store().list_voice_notes(limit)))


@app.route("/api/voice-notes", methods=["POST"])
def add_voice_note() -> Response:
    """Add a voice note: keep it whole, then split it into separate tasks, and the sticky notes it asks for.

    The voice helper on the owner's Mac sends what it heard here. Each task, list item and sticky note goes in the
    project said for it ("for the Japan project", "Japan: ..."), else `project_id` (the project picked where it was
    said, as mlem's Mac app sends), else the default project (a list named without a project is looked for in every
    project). When the note cannot be split, it is kept as one task, so nothing said
    is lost.
    """
    body = parse_request_body(NewVoiceNote)
    caller = current_caller()
    store = _store()
    note, is_new = store.add_voice_note(
        text=body.text.strip(),
        device=body.device.strip(),
        heard_at=body.heard_at,
        submitted_by=caller.name,
        raw=body.model_dump(mode="json", exclude_unset=True),
    )
    if not is_new:
        # The same note sent again: answer what the first sending made of it, once that has finished.
        note = store.wait_for_split(note.id, MAX_WAIT_SECONDS)
        tasks = store.list_tasks_by_id(note.task_ids)
        sticky_notes = [store.get_note(note_id) for note_id in note.sticky_note_ids]
        return model_response(VoiceNoteAdded(voice_note=note, tasks=tasks, sticky_notes=sticky_notes), 201)
    added_by = f"Voice on {note.device}" if note.device else "Voice note"
    try:
        split = split_voice_note(note.text, store.project_words())
        status, detail = ("split", "") if split else ("empty", "")
    except VoiceSplitError as error:
        logger.warning("Kept voice note {} whole: {}", note.id, error)
        split, status, detail = [whole_note_as_task(note.text)], "failed", str(error)
    tasks = store.record_split(note.id, status, detail, split, added_by, project_id=body.project_id)
    note = store.get_voice_note(note.id)
    sticky_notes = [store.get_note(note_id) for note_id in note.sticky_note_ids]
    return model_response(VoiceNoteAdded(voice_note=note, tasks=tasks, sticky_notes=sticky_notes), 201)


@app.route("/api/voice-notes/<note_id>")
def get_voice_note(note_id: str) -> Response:
    """Get one voice note exactly as it arrived, with the tasks it became."""
    return model_response(_store().get_voice_note(note_id))


# -- sticky notes ------------------------------------------------------------


def _board_task() -> int | None:
    """The task whose own board a request is about (`?task=<id>`), or None for the board everyone shares."""
    raw = request.args.get("task", "")
    return int(raw) if raw.isdigit() else None


@app.route("/api/notes")
def list_notes() -> Response:
    """List the sticky notes on a board, oldest first, with the size every note takes up.

    Owner only. `project` (a project's id) names whose board: the default project's when left out. `task` (a task's
    or list's id) lists the notes on that task's own board instead. `after` with `wait` (seconds, at most 50) holds
    the answer until something in mlem changes, for live updates.
    """
    refused = _person_only()
    if refused is not None:
        return refused
    after = request.args.get("after")
    if after is not None and after.isdigit():
        _store().wait_for_change(int(after), _wait_seconds(request.args.get("wait")))
    store = _store()
    version = store.version
    return model_response(
        NoteBoard(
            notes=store.list_notes(_board_task(), _project_arg()),
            note_width=NOTE_WIDTH,
            note_height=NOTE_HEIGHT,
            gap=GAP,
            version=version,
        )
    )


@app.route("/api/notes", methods=["POST"])
def add_note() -> Response:
    """Put a sticky note on the board.

    With `x` and `y` it lands on the free spot nearest there; without, in the first free spot reading the board left
    to right and top to bottom. It never overlaps another note. mlem on the owner's Mac sends a note typed in its
    menu bar here, naming the Mac as `device`. It goes on a project's board (`project_id`; the default project's when
    left out), or with `task_id` on that task's (or list's) own board. It is yellow unless `color` says otherwise.
    """
    body = parse_request_body(NewNote)
    if (body.x is None) != (body.y is None):
        return error_response("Give both x and y, or neither.", 400)
    caller = current_caller()
    store = _store()
    # An agent adds notes where the owner lets agents at them; the owner's own Mac (a voice helper typing in its menu
    # bar) always may.
    is_owners_mac = bool(body.device.strip()) and any(
        helper.agent_id == caller.agent_id for helper in store.list_voice_helpers()
    )
    if caller.is_agent and not is_owners_mac and not store.agent_board_access(body.task_id, body.project_id)[0]:
        return error_response("The owner has not let agents change the sticky notes on this board.", 403)
    device = " ".join(body.device.split())
    if device:
        source, added_by = "typed", f"Menu bar on {device}"
    else:
        source, added_by = ("agent" if caller.is_agent else "typed"), caller.name
    wanted = (body.x, body.y) if body.x is not None and body.y is not None else None
    return model_response(
        store.add_note(body.text, source, added_by, wanted, body.task_id, body.color, body.project_id), 201
    )


@app.route("/api/notes/<int:note_id>")
def get_sticky_note(note_id: int) -> Response:
    """One sticky note, wherever it is: which project's board it is on, or which task's own board. Owner only."""
    refused = _person_only()
    if refused is not None:
        return refused
    return model_response(_store().get_note(note_id))


@app.route("/api/notes/<int:note_id>", methods=["PATCH"])
def edit_note(note_id: int) -> Response:
    """Change a sticky note: what it says, its colour, where it is (it lands on the free spot nearest where it was
    put, never over another note), or put back what it said before Claude shortened it. Owner only."""
    refused = _person_only()
    if refused is not None:
        return refused
    body = parse_request_body(NoteEdit)
    if (body.x is None) != (body.y is None):
        return error_response("Give both x and y, or neither.", 400)
    return model_response(_store().edit_note(note_id, body))


@app.route("/api/notes/<int:note_id>", methods=["DELETE"])
def delete_note(note_id: int) -> Response:
    """Take a sticky note off the board. Owner only."""
    refused = _person_only()
    if refused is not None:
        return refused
    _store().delete_note(note_id)
    return model_response(DeletedNote(deleted=note_id))


@app.route("/api/notes/<int:note_id>/shorten", methods=["POST"])
def shorten_sticky_note(note_id: int) -> Response:
    """Have Claude shorten a sticky note too long to read on the board; what it said before stays on the note as
    `original_text`, and an edit with `restore_original` puts it back. Owner only."""
    refused = _person_only()
    if refused is not None:
        return refused
    store = _store()
    was = store.get_note(note_id).text
    try:
        short = shorten_note(was)
    except ShortenError as error:
        logger.warning("Could not shorten sticky note {}: {}", note_id, error)
        return error_response(f"Claude could not shorten the note just now: {error}", 502)
    return model_response(store.record_shortened(note_id, was, short))


# -- the tldraw board ----------------------------------------------------------

# tldraw's whiteboard, built from ``frontend/`` into two folders: the build that runs under a tldraw licence key, and a
# development build that runs with none. A key saved in DATA_DIR/tldraw_license_key draws the first. Without one, the
# app draws the development build when started with TODO_TLDRAW_DEV=1, and mlem's own board otherwise. tldraw's licence
# lets a keyless build run only in development, so which one a workspace runs is its owner's call, made in the
# program's own system/supervisord.conf.d/todo.conf (README, "On tldraw's whiteboard"). Only an app started with
# TODO_TLDRAW_DEV=1 serves the development build at all.
TLDRAW_BUILD_DIR = STATIC_DIR / "board"
TLDRAW_DEV_BUILD_DIR = STATIC_DIR / "board-dev"
TLDRAW_SCRIPT = "board.js"
TLDRAW_STYLESHEET = "board.css"
IS_TLDRAW_DEV = os.environ.get("TODO_TLDRAW_DEV") == "1"
TLDRAW_RECORD_TYPES = ("shape", "binding", "asset")
# The sticky notes are kept as notes (/api/notes); the board draws each as a shape of this type.
TLDRAW_NOTE_SHAPE_TYPE = "mlem-note"
# A picture dropped on the board is kept inside its record; past this it is refused.
MAX_BOARD_RECORD_BYTES = 5_000_000


def tldraw_license_key() -> str:
    path = DATA_DIR / "tldraw_license_key"
    return path.read_text().strip() if path.is_file() else ""


@app.route("/api/board/setup")
def board_setup() -> Response:
    """Which board the page draws the sticky notes on: tldraw's whiteboard (under a saved tldraw licence key, or its
    development build when the app is started that way), or mlem's own board. Owner only."""
    refused = _person_only()
    if refused is not None:
        return refused
    key = tldraw_license_key()
    if key and (TLDRAW_BUILD_DIR / TLDRAW_SCRIPT).is_file():
        return model_response(
            BoardSetup(
                kind="tldraw",
                script=f"/static/board/{TLDRAW_SCRIPT}",
                stylesheet=f"/static/board/{TLDRAW_STYLESHEET}",
                license_key=key,
            )
        )
    if IS_TLDRAW_DEV and (TLDRAW_DEV_BUILD_DIR / TLDRAW_SCRIPT).is_file():
        return model_response(
            BoardSetup(
                kind="tldraw",
                script=f"/static/board-dev/{TLDRAW_SCRIPT}",
                stylesheet=f"/static/board-dev/{TLDRAW_STYLESHEET}",
            )
        )
    return model_response(BoardSetup(kind="notes"))


@app.route("/static/board/<path:name>")
def tldraw_build_file(name: str) -> Response:
    """A file of tldraw's board: its script, stylesheet, fonts, icons, or translations."""
    return send_from_directory(TLDRAW_BUILD_DIR.absolute(), name, max_age=0)


@app.route("/static/board-dev/<path:name>")
def tldraw_dev_build_file(name: str) -> Response:
    """A file of tldraw's development build, served only when the app is started with TODO_TLDRAW_DEV=1."""
    if not IS_TLDRAW_DEV:
        abort(404)
    return send_from_directory(TLDRAW_DEV_BUILD_DIR.absolute(), name, max_age=0)


# -- the embedded whiteboard ----------------------------------------------------

# One project's whiteboard on a page of its own, made to sit in a frame on another app's page (etch's), which it talks
# to with window.postMessage (frontend/src/embed.ts says what is said). The page's own script starts it once tldraw's
# script has loaded.
EMBED_SCRIPT = STATIC_DIR / "embed.js"
EMBED_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} · mlem whiteboard</title>
<link rel="icon" href="data:,">
<link rel="stylesheet" href="/static/app.css">
{stylesheet}
<script src="/_static/workspace_theme.js"></script>
</head>
<body class="mlem-embed">
<div class="mlem-embed-board mlem-tldraw" id="embed" data-project-id="{project_id}" data-license-key="{license_key}" data-snapshot="{snapshot}">{fallback}</div>
{scripts}
</body>
</html>
"""


@app.route("/embed/whiteboard")
def embed_whiteboard() -> Response:
    """One project's whiteboard alone (`project`, a project's id; the default project's when left out): tldraw's
    toolbar, style panel and menus with mlem's sticky notes, kept up to date like the Whiteboard tab, and no mlem
    header, tabs or task list. Made to sit in a frame on a page on the same parent domain, which it talks to with
    window.postMessage (mlem:ready, mlem:frames, mlem:selection, mlem:task-made, mlem:open-task; it takes mlem:focus,
    mlem:select, mlem:export and mlem:refresh). With ``snapshot=1`` it is instead a read-only board that draws a saved
    version the framing page hands it (mlem:snapshot; frontend/src/snapshot.tsx) and never reads or saves the live
    one. Owner only."""
    refused = _person_only()
    if refused is not None:
        return refused
    store = _store()
    project_id = _project_arg()
    project = store.get_project(project_id if project_id is not None else store.default_project_id)
    key = tldraw_license_key()
    if key and (TLDRAW_BUILD_DIR / TLDRAW_SCRIPT).is_file():
        folder = "board"
    elif IS_TLDRAW_DEV and (TLDRAW_DEV_BUILD_DIR / TLDRAW_SCRIPT).is_file():
        folder, key = "board-dev", ""
    else:
        folder, key = None, ""
    page = EMBED_PAGE.format(
        title=html.escape(project.name),
        project_id=project.id,
        snapshot="1" if request.args.get("snapshot") == "1" else "0",
        license_key=html.escape(key, quote=True),
        stylesheet=f'<link rel="stylesheet" href="/static/{folder}/{TLDRAW_STYLESHEET}">' if folder else "",
        fallback="" if folder else "This mlem has no whiteboard to show (tldraw's board is not set up).",
        # Not the shell's page script: the page framing this one is another app's, not the shell, and is told only
        # what embed.ts says.
        scripts=(
            f'<script type="module" src="/static/{folder}/{TLDRAW_SCRIPT}"></script>\n'
            '<script type="module" src="/embed/whiteboard.js"></script>'
            if folder
            else ""
        ),
    )
    return Response(page, mimetype="text/html")


@app.route("/embed/whiteboard.js")
def embed_whiteboard_script() -> Response:
    """The script that starts the embedded whiteboard's page."""
    return send_file(EMBED_SCRIPT, mimetype="text/javascript", max_age=0)


@app.route("/api/board/drawing")
def board_drawing() -> Response:
    """Everything on the tldraw board besides the sticky notes: shapes, drawings, text, arrows, and pictures, as
    tldraw's own records. With `since` (a `saved_at` from before), only the records saved since then. `project` names
    whose board (the default project's when left out); with `task`, a task's own board instead. Owner only."""
    refused = _person_only()
    if refused is not None:
        return refused
    return model_response(_store().board_drawing(request.args.get("since"), _board_task(), _project_arg()))


def _board_record_problem(record: dict) -> str | None:
    record_id = record.get("id")
    kind = record_id.split(":", 1)[0] if isinstance(record_id, str) else None
    if kind not in TLDRAW_RECORD_TYPES or record.get("typeName") != kind:
        return "Every record is a tldraw shape, binding, or asset, with an id that says which."
    if kind == "shape" and record.get("type") == TLDRAW_NOTE_SHAPE_TYPE:
        return "Sticky notes are kept at /api/notes."
    if len(json.dumps(record)) > MAX_BOARD_RECORD_BYTES:
        return f"{record_id} is too big to keep (a picture can be at most about 3 MB)."
    return None


@app.route("/api/board/drawing", methods=["POST"])
def save_board_drawing() -> Response:
    """Keep what the tldraw board added, changed, or removed besides the sticky notes: on a project's board (`project`;
    the default project's when left out), or with `task`, on that task's own. Owner only."""
    refused = _person_only()
    if refused is not None:
        return refused
    body = parse_request_body(BoardDrawingChange)
    for record in body.put:
        problem = _board_record_problem(record)
        if problem is not None:
            return error_response(problem, 400)
    store = _store()
    task_id, project_id = _board_task(), _project_arg()
    store.save_board_drawing(
        body.put, body.remove, body.tldraw_schema, task_id, project_id, by=_shape_author(current_caller())
    )
    return model_response(store.board_drawing(request.args.get("since"), task_id, project_id))


# -- settings ------------------------------------------------------------------


@app.route("/api/settings")
def get_settings() -> Response:
    """A project's board settings (`project`; the default project's when left out): whether its whiteboard shows the
    sticky notes, and whether agents may use its whiteboard and its notes. The same settings are on the project itself
    at /api/projects/<id>."""
    return model_response(_store().settings(_project_arg()))


@app.route("/api/settings", methods=["PATCH"])
def edit_settings() -> Response:
    """Change a project's board settings (`project`; the default project's when left out); leave out what stays the
    same. Owner only."""
    refused = _person_only()
    if refused is not None:
        return refused
    return model_response(_store().edit_settings(parse_request_body(SettingsEdit), _project_arg()))


# -- projects ------------------------------------------------------------------


@app.route("/api/projects")
def list_projects() -> Response:
    """Every project, the default one first: its name, colour, icon and labels, what it lets agents do, and how much
    it holds (tasks and lists not done, sticky notes, things drawn). An agent sees only the projects the owner lets
    agents into."""
    projects = _store().list_projects()
    if current_caller().is_agent:
        projects = [project for project in projects if project.agents_may_connect]
    return model_response(ProjectList(projects=_with_etch_links(projects)))


@app.route("/api/projects", methods=["POST"])
def add_project() -> Response:
    """Make a project, with a name, a colour (one of the sticky note colours), an icon and labels. Owner only."""
    refused = _person_only()
    if refused is not None:
        return refused
    body = parse_request_body(NewProject)
    return model_response(_with_etch_link(_store().create_project(body.name, body.color, body.icon, body.labels)), 201)


@app.route("/api/projects/<int:project_id>")
def get_project(project_id: int) -> Response:
    """One project, with how much it holds. An agent gets 403 on a project the owner keeps agents out of."""
    project = _store().get_project(project_id)
    if current_caller().is_agent and not project.agents_may_connect:
        return error_response(f"The owner has not let agents into the project “{project.name}”.", 403)
    return model_response(_with_etch_link(project))


@app.route("/api/projects/<int:project_id>", methods=["PATCH"])
def edit_project(project_id: int) -> Response:
    """Change a project: rename it, give it a colour, icon or labels, or change what agents may do in it. Owner only.

    Turning agents off its tasks or its lists, or out of the project, takes back every task there an agent holds.
    """
    refused = _person_only()
    if refused is not None:
        return refused
    return model_response(_with_etch_link(_store().edit_project(project_id, parse_request_body(ProjectEdit))))


@app.route("/api/projects/<int:project_id>", methods=["DELETE"])
def delete_project(project_id: int) -> Response:
    """Delete a project with everything in it: its tasks and lists, its sticky notes and its whiteboard. Owner only.
    The default project cannot be deleted (409)."""
    refused = _person_only()
    if refused is not None:
        return refused
    _store().delete_project(project_id)
    _screens().forget_project(project_id)
    return model_response(DeletedProject(deleted=project_id))


@app.route("/api/projects/<int:project_id>/purge", methods=["POST"])
def purge_project(project_id: int) -> Response:
    """Empty a project for good: every task and list, every sticky note and everything drawn in it is deleted, and
    cannot be had back. The project, its look and its settings stay. Owner only."""
    refused = _person_only()
    if refused is not None:
        return refused
    return model_response(_with_etch_link(_store().purge_project(project_id)))


# -- a project as a whole, for etch's project history ------------------------------------


@app.route("/api/projects/<int:project_id>/snapshot")
def project_snapshot(project_id: int) -> Response:
    """Everything in a project as kept rows, for etch to keep as a version of it: the project, its tasks and lists
    with their threads and what they wait on, its sticky notes, and what is drawn on its boards. Owner only."""
    refused = _person_only()
    if refused is not None:
        return refused
    return model_response(ProjectSnapshot(**_store().project_snapshot(project_id)))


@app.route("/api/projects/<int:project_id>/restore", methods=["POST"])
def restore_project(project_id: int) -> Response:
    """Put a project's tasks, sticky notes and drawing back to a version of it (a snapshot this app gave). Tasks and
    lists made since are archived to the project's archive, not deleted; tasks deleted since are made again. Owner
    only."""
    refused = _person_only()
    if refused is not None:
        return refused
    body = parse_request_body(ProjectRestore)
    return model_response(ProjectRestored(**_store().restore_project(project_id, body.snapshot.model_dump(), body.when)))


@app.route("/api/projects/fork", methods=["POST"])
def fork_project() -> Response:
    """Make a new project from a version of another (a snapshot this app gave): its own code, and a copy of every
    task, note and drawn thing with ids of its own. Owner only."""
    refused = _person_only()
    if refused is not None:
        return refused
    body = parse_request_body(ProjectFork)
    forked = _store().fork_project(body.name, body.snapshot.model_dump(), body.when)
    return model_response(
        ProjectForked(
            project=_with_etch_link(forked["project"]),
            task_ids={str(old): new for old, new in forked["task_ids"].items()},
            note_ids={str(old): new for old, new in forked["note_ids"].items()},
            shape_ids=forked["shape_ids"],
        ),
        201,
    )


# -- etch, the design-chat app whose projects are mlem's ------------------------------------


def _request_origin_parts() -> tuple[str, str]:
    """mlem's host and scheme as the browser reached it (through the workspace's forwarders, which name both)."""
    host = request.headers.get("X-Forwarded-Host", "").split(",")[0].strip() or request.host
    scheme = request.headers.get("X-Forwarded-Proto", "").split(",")[0].strip() or request.scheme
    return host, scheme


def _with_etch_links(projects: list[Project]) -> list[Project]:
    origin = etch.etch_origin(*_request_origin_parts())
    return [project.model_copy(update={"etch_link": etch.etch_project_link(origin, project.id)}) for project in projects]


def _with_etch_link(project: Project) -> Project:
    (linked,) = _with_etch_links([project])
    return linked


@app.route("/api/etch")
def etch_place() -> Response:
    """Where etch is (the design-chat app whose projects are mlem's): its label among the workspace's apps, for the
    page to put "Open in etch" on every project; both null when the workspace has no etch."""
    entry = etch.etch_entry()
    if entry is None:
        return model_response(EtchPlace(label=None, local_url=None))
    return model_response(EtchPlace(label=str(entry["label"]), local_url=str(entry.get("url") or "") or None))


# -- what a project's designs look like now (screenshots etch puts on the project's page) ------------------


@cache
def _screens() -> screens.ProjectScreens:
    return screens.ProjectScreens(DATA_DIR / "screens")


@app.errorhandler(screens.DesignNotFoundError)
def _no_design(error: Exception) -> Response:
    return error_response(str(error), 404)


def _design(project_id: int, raw: dict) -> Design:
    key = str(raw["design_key"])
    return Design(
        design_key=key,
        design_name=str(raw.get("design_name", "")),
        stage=raw.get("stage", "sketch"),
        link=raw.get("link"),
        updated_at=str(raw.get("updated_at", "")),
        screenshots=[
            Screenshot(
                url=f"/api/projects/{project_id}/screens/{quote(key, safe='')}/{shot['file']}",
                caption=str(shot.get("caption", "")),
                width=int(shot.get("width", 0)),
                height=int(shot.get("height", 0)),
            )
            for shot in raw.get("screenshots", [])
        ],
    )


def _project_page_gate(project_id: int) -> Response | None:
    """Refuse an outside agent the page of a project the owner keeps agents out of (an unknown project is a 404)."""
    project = _store().get_project(project_id)
    if current_caller().is_agent and not project.agents_may_connect:
        return error_response(f"The owner has not let agents into the project “{project.name}”.", 403)
    return None


@app.route("/api/projects/<int:project_id>/screens")
def list_project_screens(project_id: int) -> Response:
    """What a project's designs look like now: each design etch put on the project's page, with its stage (sketch,
    mock or app), its link, and its screenshots (each with the address mlem serves it at)."""
    refused = _project_page_gate(project_id)
    if refused is not None:
        return refused
    designs = [_design(project_id, raw) for raw in _screens().designs(project_id)]
    return model_response(ProjectScreensList(project_id=project_id, designs=designs))


@app.route("/api/projects/<int:project_id>/screens/<design_key>", methods=["PUT"])
def put_project_screens(project_id: int, design_key: str) -> Response:
    """Put a design's screenshots on the project's page (what it looks like now), replacing the ones it had: its name,
    its stage (sketch, mock or app), a link to it, and up to 12 PNG screenshots with captions, each shrunk to at most
    2000 pixels on its longest side."""
    refused = _project_page_gate(project_id)
    if refused is not None:
        return refused
    if not 0 < len(design_key) <= 200:
        return error_response("A design key is 1 to 200 characters.", 400)
    body = parse_request_body(NewScreens)
    try:
        shots = [(pictures.read_png(shot.png_base64), shot.caption.strip()) for shot in body.screenshots]
    except pictures.UnreadablePictureError as error:
        return error_response(str(error), 400)
    raw = _screens().put(project_id, design_key, body.design_name.strip(), body.stage, body.link, shots, utc_now())
    _store().touch()
    return model_response(_design(project_id, raw))


@app.route("/api/projects/<int:project_id>/screens/<design_key>", methods=["DELETE"])
def delete_project_screens(project_id: int, design_key: str) -> Response:
    """Take a design (and its screenshots) off the project's page."""
    refused = _project_page_gate(project_id)
    if refused is not None:
        return refused
    _screens().delete(project_id, design_key)
    _store().touch()
    return model_response(DeletedDesign(deleted=design_key))


@app.route("/api/projects/<int:project_id>/screens/<design_key>/<file_name>")
def project_screenshot(project_id: int, design_key: str, file_name: str) -> Response:
    """One screenshot of a design, a PNG."""
    refused = _project_page_gate(project_id)
    if refused is not None:
        return refused
    path = _screens().screenshot_path(project_id, design_key, file_name)
    if path is None:
        abort(404)
    return send_file(path.absolute(), mimetype="image/png", max_age=86400)


# -- pictures put on a project's whiteboard from outside (etch's screenshots of a clickable mock) ---------------


@app.route("/api/board/pictures", methods=["POST"])
def put_board_pictures() -> Response:
    """Put pictures (PNG screenshots, with captions) on a project's whiteboard, in a new frame named `title`, in a row:
    below the frame `near_frame_id` (beside it when below is taken), replacing an earlier frame of the same name.
    Pictures over 2000 pixels on a side are made smaller. Answers the frame's id; an open board shows it at once."""
    body = parse_request_body(BoardPictures)
    store = _store()
    project = store.get_project(body.project_id)
    caller = current_caller()
    if body.placed_for is not None and request.headers.get("X-Imbue-Identity") is not None:
        return error_response("Only a program in the workspace may say whom pictures are placed for.", 403)
    author = body.placed_for or _shape_author(caller)
    if caller.is_agent and not store.agent_board_access(None, project.id)[1]:
        return error_response(f"The owner has not let agents use the whiteboard of the project “{project.name}”.", 403)
    try:
        read = [(pictures.read_png(shot.png_base64), shot.caption.strip()) for shot in body.pictures]
    except pictures.UnreadablePictureError as error:
        return error_response(str(error), 400)
    board_pictures = [
        whiteboard.BoardPicture(
            data_url="data:image/png;base64," + base64.b64encode(picture.data).decode(),
            width=picture.width,
            height=picture.height,
            file_size=len(picture.data),
            caption=caption,
        )
        for picture, caption in read
    ]
    drawn = store.board_drawing(project_id=project.id).records
    spots = [(note.x, note.y) for note in store.list_notes(None, project.id)] if project.notes_on_whiteboard else []
    try:
        records, gone, frame_id = whiteboard.picture_frame(
            body.title.strip(), board_pictures, body.near_frame_id, drawn, spots, author.name if author.kind == "agent" else "You"
        )
    except whiteboard.DrawingError as error:
        return error_response(str(error), 400)
    store.save_board_drawing(records, gone, None, None, project.id, by=author)
    return model_response(BoardPicturesPlaced(frame_id=frame_id), 201)


@app.route("/api/search")
def search() -> Response:
    """Find projects (by name or label), tasks and lists (by title or notes), the labels on tasks, and sticky notes
    (by their words) whose words hold `q`. Owner only. Each hit says what it is and which project it is in."""
    refused = _person_only()
    if refused is not None:
        return refused
    query = request.args.get("q", "")[:200]
    return model_response(SearchResults(query=query, hits=_store().search(query)))


# -- voice helpers -----------------------------------------------------------


@app.route("/api/show", methods=["POST"])
def show_in_studio() -> Response:
    """Put a task, list, sticky note or project on the owner's screen in Imbue Studio: mlem's window there is pointed
    at it and raised (or one is opened). For the owner, and the voice helper on their Mac; `shown` is false, saying
    why, when no Imbue Studio window shows the workspace, and the link then opens in the browser instead."""
    caller = current_caller()
    is_helper = caller.is_agent and caller.agent_id in {helper.agent_id for helper in _store().list_voice_helpers()}
    if not is_helper and (caller.is_agent or not caller.is_owner):
        return error_response("Only the owner, and the voice helper on their Mac, can open things on their screen.", 403)
    body = parse_request_body(ShowRequest)
    store = _store()
    if body.kind == "note":
        store.get_note(body.id)
    elif body.kind in ("project", "graph"):
        store.get_project(body.id)
    else:
        store.get_task(body.id)
    path = links.page_path(body.kind, body.id)
    if DATA_DIR.resolve() != LIVE_DATA_DIR.resolve():
        # A copy of mlem (a preview, a test) never changes what is on the owner's screen.
        return model_response(ShowResult(shown=False, detail="This copy of mlem does not open things in Imbue Studio.", path=path))
    try:
        links.show_in_studio(path)
    except links.ShowFailedError as error:
        return model_response(ShowResult(shown=False, detail=str(error), path=path))
    return model_response(ShowResult(shown=True, detail="", path=path))


@app.route("/api/voice-helpers")
def list_voice_helpers() -> Response:
    """List the voice helpers on the owner's Macs and what each last said it was doing, most recent first."""
    return model_response(VoiceHelperList(helpers=_store().list_voice_helpers()))


@app.route("/api/voice-helpers/report", methods=["POST"])
def report_voice_helper() -> Response:
    """Say what the voice helper on a Mac is doing; it reports each change and at least every 5 minutes."""
    body = parse_request_body(VoiceHelperReport)
    caller = current_caller()
    agent_id = caller.agent_id or "local:workspace"
    return model_response(_store().record_voice_helper(agent_id, caller.name, body))


# -- speech to text for etch, on the owner's Mac ------------------------------------------------

# The longest a caller waits on a transcription, and the voice helper on its next one.
MAX_TRANSCRIPTION_WAIT_SECONDS = 30


@cache
def _transcriptions() -> transcriptions.Transcriptions:
    return transcriptions.Transcriptions(DATA_DIR / ".nobackup" / "transcriptions", utc_now)


def _transcription_result(job: transcriptions.TranscriptionJob) -> TranscriptionResult:
    return TranscriptionResult(
        id=job.id, status=job.status, text=job.text, detail=job.detail, language=job.language,
        duration_seconds=job.duration_seconds,
    )


def _is_from_inside_or_owner() -> bool:
    """The owner, or a program in the workspace (no gateway identity); not an outside agent or a visitor."""
    caller = current_caller()
    if request.headers.get("X-Imbue-Identity") is None:
        return True
    return caller.is_owner and not caller.is_agent


def _voice_helper_only() -> tuple[str | None, Response | None]:
    """The voice helper's key id, or the refusal: only a key that has reported as a voice helper may take recordings."""
    caller = current_caller()
    helper_ids = {helper.agent_id for helper in _store().list_voice_helpers()}
    if not caller.is_agent or caller.agent_id not in helper_ids:
        return None, error_response("Only mlem's voice helper on the owner's Mac takes recordings to write down.", 403)
    return caller.agent_id, None


@app.errorhandler(transcriptions.TranscriptionNotFoundError)
def _no_transcription(error: Exception) -> Response:
    return error_response(str(error), 404)


@app.route("/api/transcriptions", methods=["POST"])
def start_transcription() -> Response:
    """Have the owner's Mac write down a recording (for etch): the body is a 16 kHz mono 16-bit WAV (Content-Type
    audio/wav, at most 10 MB); `prompt` (query) gives words to bias the spelling toward. Answers its id, and whether
    mlem on the Mac was heard from in the last 90 seconds. Owner, or a program in the workspace, only.

    The Mac's voice helper takes it within 2 minutes or it fails ("Your Mac didn't pick this up").
    """
    if not _is_from_inside_or_owner():
        return error_response("Only the owner, or a program in the workspace, can have the Mac write something down.", 403)
    if (request.content_length or 0) > transcriptions.MAX_RECORDING_BYTES:
        return error_response("The recording is over 10 MB.", 413)
    data = request.get_data(cache=False)
    try:
        transcriptions.check_recording(data)
    except transcriptions.UnreadableRecordingError as error:
        return error_response(str(error), 400)
    jobs = _transcriptions()
    job = jobs.add(data, request.args.get("prompt", "").strip())
    reported = [_parse_moment(helper.reported_at) for helper in _store().list_voice_helpers() if helper.state != "stopped"]
    return model_response(TranscriptionStarted(id=job.id, helper_live=jobs.is_helper_live(reported)), 201)


def _parse_moment(iso: str) -> datetime:
    moment = datetime.fromisoformat(iso)
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=timezone.utc)


@app.route("/api/transcriptions/<job_id>")
def get_transcription(job_id: str) -> Response:
    """Where a transcription is: waiting, working, done (with its words) or failed (with why). `wait` (seconds, at
    most 30) holds the answer until it is done or failed. Owner, or a program in the workspace, only."""
    if not _is_from_inside_or_owner():
        return error_response("Only the owner, or a program in the workspace, reads what the Mac wrote down.", 403)
    wait = _transcription_wait(request.args.get("wait"))
    return model_response(_transcription_result(_transcriptions().get(job_id, wait)))


def _transcription_wait(raw: str | None) -> float:
    try:
        return max(0.0, min(float(raw or 0), MAX_TRANSCRIPTION_WAIT_SECONDS))
    except ValueError:
        return 0.0


@app.route("/api/voice-helpers/transcriptions/next")
def next_transcription() -> Response:
    """For mlem's voice helper: the next recording to write down, waiting up to `wait` seconds (at most 30) for one;
    204 when there is none. Fetch it from `audio_url`, then answer with POST /api/voice-helpers/transcriptions/<id>."""
    helper, refused = _voice_helper_only()
    if refused is not None:
        return refused
    assert helper is not None
    job = _transcriptions().next_job(helper, _transcription_wait(request.args.get("wait")))
    if job is None:
        return Response(status=204)
    return model_response(
        TranscriptionWork(id=job.id, audio_url=f"/api/voice-helpers/transcriptions/{job.id}/audio", prompt=job.prompt)
    )


@app.route("/api/voice-helpers/transcriptions/<job_id>/audio")
def transcription_audio(job_id: str) -> Response:
    """For mlem's voice helper: the recording to write down, a 16 kHz mono 16-bit WAV."""
    _, refused = _voice_helper_only()
    if refused is not None:
        return refused
    jobs = _transcriptions()
    jobs.get(job_id)
    path = jobs.recording_path(job_id)
    if not path.is_file():
        return error_response("That recording is gone.", 404)
    return send_file(path.absolute(), mimetype="audio/wav", max_age=0)


@app.route("/api/voice-helpers/transcriptions/<job_id>", methods=["POST"])
def answer_transcription(job_id: str) -> Response:
    """For mlem's voice helper: the words it heard in a recording (`text`, with `language` and `duration_seconds`),
    or why it could not write them down (`error`)."""
    _, refused = _voice_helper_only()
    if refused is not None:
        return refused
    body = parse_request_body(TranscriptionAnswer)
    jobs = _transcriptions()
    if body.error is not None or body.text is None:
        job = jobs.fail(job_id, body.error or "Your Mac sent back no words.")
    else:
        job = jobs.finish(job_id, body.text, body.language, body.duration_seconds)
    return model_response(_transcription_result(job))


# -- mlem's Mac app ---------------------------------------------------------


@app.route("/api/mac/codes", methods=["POST"])
def create_mac_code() -> Response:
    """Get a one-time code that connects mlem's app on a Mac to act as you here (it works once, for 15 minutes).
    Owner only: type it into mlem's Mac app."""
    caller = current_caller()
    if caller.is_agent or not caller.is_owner:
        return error_response("Only the list's owner can connect a Mac app.", 403)
    return model_response(_store().create_mac_code(), 201)


@app.route("/api/mac/connect", methods=["POST"])
def connect_mac() -> Response:
    """Connect mlem's Mac app with a code from the owner: from then on its requests (which carry the X-Mlem-Mac-App
    header) act as the owner. For the key of the voice helper on that Mac."""
    caller = current_caller()
    if caller.agent_id is None:
        return error_response("Only mlem's Mac app connects with a code; you are signed in already.", 403)
    body = parse_request_body(MacConnect)
    mac = _store().connect_mac(body.code, caller.agent_id, caller.name if caller.is_agent else "mlem", body.device)
    return model_response(MacStatus(is_connected=True, device=mac.device))


@app.route("/api/mac/status")
def mac_status() -> Response:
    """Whether the caller is mlem's Mac app, connected to act as the owner. The app asks every minute while it runs,
    which is how the list knows it is open."""
    caller = current_caller()
    if not caller.is_mac_app or caller.agent_id is None:
        return model_response(MacStatus(is_connected=False, device=""))
    mac = _store().mac_app(caller.agent_id)
    return model_response(MacStatus(is_connected=mac is not None, device=mac.device if mac else ""))


@app.route("/api/macs")
def list_mac_apps() -> Response:
    """The Macs whose mlem app acts as you, and whether each is open now. Owner only."""
    refused = _person_only()
    if refused is not None:
        return refused
    return model_response(MacAppList(macs=_store().list_mac_apps()))


@app.route("/api/macs/<agent_id>", methods=["DELETE"])
def disconnect_mac(agent_id: str) -> Response:
    """Stop a Mac's mlem app acting as you (the voice helper on it keeps adding what you say). Owner only."""
    refused = _person_only()
    if refused is not None:
        return refused
    return model_response(_store().disconnect_mac(agent_id))


# -- agent keys ------------------------------------------------------------


def _principal(caller: Caller) -> str:
    return f"user:{caller.user_id}" if caller.user_id else "user:owner"


@app.route("/api/agent-access")
def get_agent_access() -> Response:
    """Where outside agents reach this list (its MCP server and API), and which agents hold a key. Owner only."""
    refused = _owner_only()
    if refused is not None:
        return refused
    try:
        return model_response(agent_keys.describe_access())
    except agent_keys.AgentAccessError as error:
        return error_response(str(error), 502)


@app.route("/api/agent-access/invites", methods=["POST"])
def create_agent_invite() -> Response:
    """Create a key for a new agent: a one-time code, scoped to this list alone, and instructions to paste into it.

    Owner only.
    """
    refused = _owner_only()
    if refused is not None:
        return refused
    body = parse_request_body(NewInvite)
    try:
        invite = agent_keys.create_invite(_principal(current_caller()), body.name_hint.strip(), body.expires_in_days)
    except agent_keys.AgentAccessError as error:
        return error_response(str(error), 502)
    return model_response(invite, 201)


@app.route("/api/agent-access/agents/<agent_id>", methods=["DELETE"])
def revoke_agent(agent_id: str) -> Response:
    """Revoke an agent's key to this list; it can no longer reach the list. Owner only."""
    refused = _owner_only()
    if refused is not None:
        return refused
    try:
        revoked_id, name = agent_keys.revoke(agent_id, _principal(current_caller()))
    except agent_keys.AgentAccessError as error:
        return error_response(str(error), 409)
    return model_response(Revoked(agent_id=revoked_id, name=name))


# -- MCP -------------------------------------------------------------------


@app.route("/mcp", methods=["GET", "POST", "DELETE"])
def mcp_endpoint() -> Response:
    """The list's MCP server, for agents: get_work, claim_task, post_update, ask_question, complete_task, and more, and
    the sticky notes board: get_board, add_sticky_note, draw_on_whiteboard, and more.

    Streamable HTTP with JSON answers and no sessions; POST one JSON-RPC message (or a batch).
    """
    if request.method != "POST":
        return Response(status=405, headers={"Allow": "POST"})
    origin = request.headers.get("Origin")
    if origin and urlparse(origin).netloc != request.host:
        return Response("Cross-origin requests to the MCP server are refused.", status=403, mimetype="text/plain")
    try:
        payload = json.loads(request.get_data(as_text=True))
    except ValueError:
        response = jsonify({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
        response.status_code = 400
        return response
    agent = _agent_actor(current_caller())
    store = _store()
    if isinstance(payload, list):
        answers = [answer for message in payload if (answer := mcp_server.handle_message(message, agent, store))]
        return jsonify(answers) if answers else Response(status=202)
    answer = mcp_server.handle_message(payload, agent, store)
    return jsonify(answer) if answer is not None else Response(status=202)


def main() -> None:
    setup_logging()
    Labeller(_store()).start()
    ListDecider(_store()).start()
    Titler(_store()).start()
    Alerter(_store(), DATA_DIR, agent_keys.public_origin).start()
    Reminders(_store(), DATA_DIR, agent_keys.public_origin).start()
    _calendar().start()
    run_simple(
        "127.0.0.1", PORT, app, threaded=True, use_reloader=False, use_debugger=False
    )


if __name__ == "__main__":
    main()
