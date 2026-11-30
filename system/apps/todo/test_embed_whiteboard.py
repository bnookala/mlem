"""The embedded whiteboard in a real browser, framed by a stand-in for etch on another origin of the same parent
domain: every message of the postMessage contract both ways, a page on another domain left unheard, and "Make a
task" from what is selected. It drives tldraw's development build, which is built from frontend/ and not kept in
git, so it is skipped when that build is not there."""

import functools
import http.server
import threading
import urllib.parse
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Browser, Frame, Page, expect, sync_playwright
from todo import runner
from todo.store import TodoStore
from todo.testing import VISITOR_IDENTITY
from werkzeug.serving import make_server

# The workspace's browser (as the conftest launches it), here with hosts of its own.
FORTRESS_CHROMIUM_PATH = Path("/opt/fortress/tilion-fortress/tilion")

pytestmark = [
    pytest.mark.browser,
    pytest.mark.skipif(
        not (runner.TLDRAW_DEV_BUILD_DIR / runner.TLDRAW_SCRIPT).is_file(),
        reason="tldraw's development build is not built (cd system && npm run build)",
    ),
]

# Hosts on two parent domains, all of them this machine: etch and mlem share one, the other is someone else's.
HOSTS = "MAP *.mlem.test 127.0.0.1, MAP *.other.test 127.0.0.1"

PARENT_PAGE = """<!doctype html>
<html><head><meta charset="utf-8"><title>etch stand-in</title></head>
<body style="margin:0">
<iframe id="board" style="position:fixed;left:200px;top:0;width:calc(100% - 200px);height:100%;border:0"></iframe>
<script>
  const frame = document.getElementById("board");
  frame.src = new URLSearchParams(location.search).get("src");
  window.received = [];
  window.addEventListener("message", (event) => {
    if (event.source === frame.contentWindow) window.received.push({ origin: event.origin, data: event.data });
  });
  window.send = (data) => frame.contentWindow.postMessage(data, new URL(frame.src).origin);
  window.sendAnywhere = (data) => frame.contentWindow.postMessage(data, "*");
</script>
</body></html>
"""

DRAW = """() => {
  const editor = window.mlemTldrawEditor;
  editor.createShapes([{ id: "shape:home", type: "frame", x: 100, y: 100, props: { w: 400, h: 300, name: "Home screen" } }]);
  editor.createShapes([
    { id: "shape:title", type: "text", parentId: "shape:home", x: 40, y: 40,
      props: { richText: { type: "doc", content: [{ type: "paragraph", content: [{ type: "text", text: "Search recipes" }] }] } } },
    { id: "shape:box", type: "geo", x: 700, y: 120, props: { w: 160, h: 90 } },
  ]);
}"""


@pytest.fixture
def mlem_port(monkeypatch: pytest.MonkeyPatch) -> Iterator[int]:
    """The app on a free port, drawing tldraw's development build (its store is the test's, through the conftest)."""
    monkeypatch.setattr(runner, "IS_TLDRAW_DEV", True)
    server = make_server("127.0.0.1", 0, runner.app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        yield server.server_port
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture
def parent_port(tmp_path: Path) -> Iterator[int]:
    """The stand-in for etch's page, served from its own port."""
    (tmp_path / "parent.html").write_text(PARENT_PAGE)
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(tmp_path))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture(scope="module")
def mapped_browser() -> Iterator[Browser]:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=str(FORTRESS_CHROMIUM_PATH), args=[f"--host-resolver-rules={HOSTS}"])
        try:
            yield browser
        finally:
            browser.close()


def _until(target: Page | Frame, script: str, timeout_ms: float = 15_000) -> Any:
    """What the script answers once it answers something truthy. Asked again and again with ``evaluate``, as
    ``wait_for_function`` would retry it by evaluating text, which mlem's content security policy refuses inside its
    frame whenever the first answer is falsy."""
    page = target if isinstance(target, Page) else target.page
    for _ in range(int(timeout_ms / 100)):
        answer = target.evaluate(f"() => ({script})")
        if answer:
            return answer
        page.wait_for_timeout(100)
    answer = target.evaluate(f"() => ({script})")
    assert answer, f"never came true: {script}"
    return answer


def _last(page: Page, kind: str) -> Any:
    return page.evaluate(f"window.received.filter((m) => m.data.type === '{kind}').at(-1)?.data ?? null")


def _framed(
    browser: Browser, parent_host: str, parent_port: int, mlem_port: int, project_id: int, headers: dict[str, str] | None = None
) -> tuple[Page, Frame]:
    page = browser.new_page(viewport={"width": 1300, "height": 820}, extra_http_headers=headers)
    page.set_default_timeout(15_000)
    src = f"http://todo.mlem.test:{mlem_port}/embed/whiteboard?project={project_id}"
    page.goto(f"http://{parent_host}:{parent_port}/parent.html?src={urllib.parse.quote(src, safe='')}")
    page.frame_locator("#board").locator(".tl-canvas").wait_for(timeout=30_000)
    frame = next(frame for frame in page.frames if frame != page.main_frame)
    _until(frame, "Boolean(window.mlemTldrawEditor)")
    return page, frame


def test_the_framing_page_hears_the_board_and_steers_it(
    mapped_browser: Browser, store: TodoStore, mlem_port: int, parent_port: int
) -> None:
    project = store.create_project("Recipes")
    page, frame = _framed(mapped_browser, "etch.mlem.test", parent_port, mlem_port, project.id)
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))

    # Ready, from mlem's origin, then the frames (none yet).
    ready = _until(page, "window.received.find((m) => m.data.type === 'mlem:ready')")
    assert ready == {"origin": f"http://todo.mlem.test:{mlem_port}", "data": {"type": "mlem:ready", "project_id": project.id}}
    _until(page, "window.received.some((m) => m.data.type === 'mlem:frames')")
    assert _last(page, "mlem:frames") == {"type": "mlem:frames", "frames": []}
    # The board opens on the hand tool: a drag moves around it.
    assert frame.evaluate("window.mlemTldrawEditor.getCurrentToolId()") == "hand"

    # A frame drawn, then renamed and moved: told each time.
    frame.evaluate(DRAW)
    _until(page, "window.received.filter((m) => m.data.type === 'mlem:frames').at(-1).data.frames.length === 1")
    assert _last(page, "mlem:frames")["frames"] == [{"id": "shape:home", "name": "Home screen", "x": 100, "y": 100, "w": 400, "h": 300}]
    frame.evaluate("() => { window.mlemTldrawEditor.updateShape({ id: 'shape:home', type: 'frame', x: 120, props: { name: 'Home' } }); }")
    _until(page, "window.received.filter((m) => m.data.type === 'mlem:frames').at(-1).data.frames[0].name === 'Home'")
    assert _last(page, "mlem:frames")["frames"][0]["x"] == 120

    # The selection, with the frame it is in.
    frame.evaluate("() => { window.mlemTldrawEditor.select('shape:title'); }")
    _until(page, "window.received.filter((m) => m.data.type === 'mlem:selection').at(-1)?.data.shape_ids.length === 1")
    assert _last(page, "mlem:selection") == {"type": "mlem:selection", "shape_ids": ["shape:title"], "frame_id": "shape:home"}

    # Select (ids not on the board are left out), then focus: the shape in the middle of the view, all of it.
    page.evaluate("window.send({ type: 'mlem:select', shape_ids: ['shape:box', 'shape:nowhere'] })")
    _until(frame, "window.mlemTldrawEditor.getSelectedShapeIds().join() === 'shape:box'")
    # Shapes the page asks to select are the person's to act on: the board leaves the hand for the select tool.
    assert frame.evaluate("window.mlemTldrawEditor.getCurrentToolId()") == "select"
    page.evaluate("window.send({ type: 'mlem:focus', shape_ids: ['shape:box'], animate: false })")
    _until(
        frame,
        """(() => { const e = window.mlemTldrawEditor, v = e.getViewportPageBounds(), b = e.getShapePageBounds('shape:box');
          return Math.abs(v.midX - b.midX) < 2 && Math.abs(v.midY - b.midY) < 2 && v.minX <= b.minX && v.maxX >= b.maxX })()""",
    )

    # The page keeps the Pieces list: the board's own Pieces button is not shown, and the page is told what is hidden on
    # this device and whether names show; it hides pieces, shows names and brings the board to a piece by message.
    expect(page.frame_locator("#board").locator(".mlem-groups-button")).to_be_hidden()
    _until(page, "window.received.some((m) => m.data.type === 'mlem:layer')")
    assert _last(page, "mlem:layer") == {"type": "mlem:layer", "hidden": [], "names_shown": False}
    page.evaluate("window.send({ type: 'mlem:hidden', ids: ['shape:home'] })")
    _until(page, "window.received.filter((m) => m.data.type === 'mlem:layer').at(-1).data.hidden.join() === 'shape:home'")
    page.evaluate("window.send({ type: 'mlem:names', on: true })")
    _until(page, "window.received.filter((m) => m.data.type === 'mlem:layer').at(-1).data.names_shown === true")
    page.evaluate("window.send({ type: 'mlem:show', id: 'shape:home' })")
    _until(page, "window.received.filter((m) => m.data.type === 'mlem:layer').at(-1).data.hidden.length === 0")
    _until(frame, "window.mlemTldrawEditor.getSelectedShapeIds().join() === 'shape:home'")
    page.evaluate("window.send({ type: 'mlem:names', on: false })")

    # Export: a PNG of the frame with what is in it; nothing on the board answers with why.
    page.evaluate("window.send({ type: 'mlem:export', request_id: 'r1', shape_ids: ['shape:home'] })")
    exported = _until(page, "window.received.find((m) => m.data.request_id === 'r1')?.data")
    assert exported["png"].startswith("data:image/png;base64,") and "error" not in exported
    size = page.evaluate("(src) => new Promise((ok) => { const i = new Image(); i.onload = () => ok([i.width, i.height]); i.src = src; })", exported["png"])
    assert size[0] / size[1] == pytest.approx(400 / 300, rel=0.02)
    page.evaluate("window.send({ type: 'mlem:export', request_id: 'r2', shape_ids: ['shape:nowhere'] })")
    failed = _until(page, "window.received.find((m) => m.data.request_id === 'r2')?.data")
    assert failed == {"type": "mlem:exported", "request_id": "r2", "png": None, "error": "None of those shapes are on the whiteboard."}

    # What changes in mlem shows up (a sticky note), and refresh reads the board again.
    store.add_note("Ask about allergies", "typed", "You", project_id=project.id)
    _until(
        frame,
        "window.mlemTldrawEditor.getCurrentPageShapes().some((s) => s.type === 'mlem-note' && s.props.text === 'Ask about allergies')",
    )
    page.evaluate("window.send({ type: 'mlem:refresh' })")
    assert errors == []


def test_a_page_on_another_domain_is_told_nothing_and_not_heard(
    mapped_browser: Browser, store: TodoStore, mlem_port: int, parent_port: int
) -> None:
    store.add_note("Gate code", "typed", "You")
    page, frame = _framed(mapped_browser, "etch.other.test", parent_port, mlem_port, store.default_project_id)
    frame.evaluate(DRAW)
    page.wait_for_timeout(1000)
    page.evaluate("window.sendAnywhere({ type: 'mlem:select', shape_ids: ['shape:box'] })")
    page.wait_for_timeout(500)

    assert page.evaluate("window.received.filter((m) => String(m.data.type).startsWith('mlem:')).length") == 0
    assert frame.evaluate("window.mlemTldrawEditor.getSelectedShapeIds().length") == 0


def test_make_a_task_from_what_is_selected(mapped_browser: Browser, store: TodoStore, mlem_port: int, parent_port: int) -> None:
    project = store.create_project("Recipes")
    page, frame = _framed(mapped_browser, "etch.mlem.test", parent_port, mlem_port, project.id)
    board = page.frame_locator("#board")
    _until(page, "window.received.some((m) => m.data.type === 'mlem:ready')")
    frame.evaluate(DRAW)
    # The board opens on the hand; the person picks the select tool to select.
    frame.evaluate("() => { window.mlemTldrawEditor.setCurrentTool('select'); window.mlemTldrawEditor.select('shape:title'); }")

    board.locator(".mlem-selection-bar button", has_text="Make a task").click()
    box = board.locator(".mlem-task-box")
    expect(box.locator(".mlem-task-box-head")).to_have_text("New task in Recipes")
    title = box.locator("input[type=text]")
    expect(title).to_have_value("Search recipes")
    expect(box.locator("select")).to_have_value("")
    expect(box.locator("input[type=checkbox]")).not_to_be_checked()
    # Typing in the box does not reach the board: no tool keys, and Backspace takes a letter, not the shape.
    title.press("End")
    title.type(" by drawing!")
    title.press("Backspace")
    assert frame.evaluate("[window.mlemTldrawEditor.getCurrentToolId(), Boolean(window.mlemTldrawEditor.getShape('shape:title'))]") == ["select", True]
    box.locator("button", has_text="Add to mlem").click()

    made = _until(page, "window.received.find((m) => m.data.type === 'mlem:task-made')?.data.task")
    expect(box).to_be_hidden()
    task = store.get_task(made["id"])
    assert (task.title, task.project_id, task.for_agents, task.list_id) == ("Search recipes by drawing", project.id, False, None)
    # Once mlem keeps what a task was made from, the task's badge shows on it, and a click asks to open the task.
    if made.get("canvas_ref") is not None:
        assert made["canvas_ref"] == {"shape_ids": ["shape:title"], "frame_id": "shape:home", "frame_name": "Home screen", "board_task_id": None}
        board.locator(".mlem-task-badge", has_text=made["code"]).click()
        opened = _until(page, "window.received.find((m) => m.data.type === 'mlem:open-task')?.data")
        assert opened == {"type": "mlem:open-task", "id": made["id"]}


def test_each_shape_keeps_who_drew_it_and_who_last_changed_it_as_people_work_on_the_board(
    mapped_browser: Browser, store: TodoStore, mlem_port: int, parent_port: int
) -> None:
    project = store.create_project("Recipes")
    owner_page, owner = _framed(mapped_browser, "etch.mlem.test", parent_port, mlem_port, project.id)

    def kept_box(page: Page, x: float) -> dict[str, Any]:
        """The box as mlem keeps it, once it is kept at x."""
        for _ in range(150):
            box = next((r for r in store.board_drawing(project_id=project.id).records if r["id"] == "shape:box"), None)
            if box is not None and box["x"] == x:
                return box
            page.wait_for_timeout(100)
        raise AssertionError(f"the box was never kept at x={x}")

    owner.evaluate(DRAW)
    assert kept_box(owner_page, 700)["meta"]["drawnBy"] == {"key": "owner", "name": "the owner", "kind": "owner"}

    # Someone let in through the sharing link moves the owner's box on their own screen.
    visitor_page, visitor = _framed(mapped_browser, "etch.mlem.test", parent_port, mlem_port, project.id, VISITOR_IDENTITY)
    _until(visitor, "Boolean(window.mlemTldrawEditor.getShape('shape:box'))")
    visitor.evaluate("() => { window.mlemTldrawEditor.updateShape({ id: 'shape:box', type: 'geo', x: 900 }); }")
    meta = kept_box(visitor_page, 900)["meta"]
    visitor_key = {"key": "user:u-visitor", "name": "friend@example.com", "kind": "person"}
    assert (meta["drawnBy"]["kind"], meta["changedBy"]) == ("owner", visitor_key)
    # Both screens come to show the names as kept, and neither sends the shape back for having heard them.
    for frame in (owner, visitor):
        _until(frame, "window.mlemTldrawEditor.getShape('shape:box')?.meta?.changedBy?.name === 'friend@example.com'")
    saves: list[str] = []

    def count_save(request: Any) -> None:
        if request.method == "POST" and "/api/board/drawing" in request.url:
            saves.append(request.url)

    for page in (owner_page, visitor_page):
        page.on("request", count_save)
    owner_page.wait_for_timeout(2500)
    assert saves == []
    # Two boards at once are heavy: let them go before the next test.
    visitor_page.close()
    owner_page.close()
