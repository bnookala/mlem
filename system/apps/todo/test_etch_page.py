"""What etch brings to mlem's page, in a real browser over the real app on a temporary store: where a task came from
(a message in etch, the shapes on the whiteboard), Open in etch on every project, and a project's page with what its
designs look like now."""

import base64
import io
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest
from PIL import Image
from playwright.sync_api import Browser, BrowserContext, Page, expect
from todo import runner
from todo.models import CanvasRef, TaskOrigin
from todo.pictures import read_png
from todo.screens import ProjectScreens
from todo.store import TodoStore
from todo.testing import CLOCK_START, FakeAgentAccess
from werkzeug.serving import make_server

pytestmark = [pytest.mark.browser, pytest.mark.timeout(120, func_only=False)]

ORIGIN = TaskOrigin(
    label="etch · Home screen · your message at 3:12 PM",
    link="http://127.0.0.1:8088/?project=2&conversation=4",
    quote="Can we have little filter buttons under search?",
)
CANVAS = CanvasRef(shape_ids=["shape:filters"], frame_id="shape:home", frame_name="Home screen v2")


@pytest.fixture
def origin(agent_access: FakeAgentAccess) -> Iterator[str]:
    agent_access.apps_registry.write_text(
        '[[apps]]\nname = "todo"\nlabel = "todo-x"\nurl = "http://localhost:8086"\n\n'
        '[[apps]]\nname = "etch"\nlabel = "etch-y"\nurl = "http://localhost:8088"\n'
    )
    server = make_server("127.0.0.1", 0, runner.app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture
def project_screens(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ProjectScreens:
    held = ProjectScreens(tmp_path / "screens")
    monkeypatch.setattr(runner, "_screens", lambda: held)
    return held


@pytest.fixture
def page(module_browser: Browser) -> Iterator[Page]:
    context: BrowserContext = module_browser.new_context(viewport={"width": 1280, "height": 860})
    errors: list[str] = []
    page = context.new_page()
    page.set_default_timeout(10_000)
    page.on("pageerror", lambda error: errors.append(str(error)))
    try:
        yield page
    finally:
        context.close()
    assert errors == []


def _png(width: int, height: int) -> str:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), (40, 120, 80)).save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode()


def test_a_task_from_etch_says_where_it_came_from_and_links_back(page: Page, origin: str, store: TodoStore) -> None:
    project = store.create_project("Recipe app")
    task = store.create_task(
        title="Add category filters", notes="", for_agents=False, source="agent", added_by="etch",
        project_id=project.id, origin=ORIGIN, canvas_ref=CANVAS,
    )
    listing = store.create_list(
        title="Build Home screen v2", notes="", items=["Search box"], for_agents=False, source="agent",
        added_by="etch", project_id=project.id, origin=ORIGIN,
    )

    page.goto(f"{origin}/?project={project.id}&task={task.id}")

    expect(page.locator(f"#task-{task.id} .from-etch")).to_have_text("from etch")
    expect(page.locator("#detail-origin-link")).to_have_text(f"{ORIGIN.label} ↗")
    expect(page.locator("#detail-origin-link")).to_have_attribute("href", ORIGIN.link)
    expect(page.locator("#detail-origin-quote")).to_have_text(f"“{ORIGIN.quote}”")
    expect(page.locator("#detail-canvas-link")).to_have_text("Home screen v2")
    expect(page.locator("#detail-open-in-etch")).to_have_attribute("href", ORIGIN.link)

    page.click(f"#task-{listing.id}")
    expect(page.locator("#list-items .from-etch")).to_have_count(1)
    expect(page.locator("#detail-origin-link")).to_be_visible()


def test_every_project_opens_in_etch_and_its_page_shows_its_designs(
    page: Page, origin: str, store: TodoStore, project_screens: ProjectScreens
) -> None:
    project = store.create_project("Recipe app")
    store.create_task(title="Add filters", notes="", for_agents=False, source="agent", added_by="etch", project_id=project.id, origin=ORIGIN)
    project_screens.put(project.id, "shape:home", "Home screen", "mock", None, [(read_png(_png(39, 78)), "Home"), (read_png(_png(39, 78)), "Tap a recipe")], CLOCK_START)
    project_screens.put(project.id, "shopping", "Shopping list", "app", "http://127.0.0.1:8088/?project=x", [], CLOCK_START)

    page.goto(f"{origin}/?project={project.id}")
    page.click("#project-chip")
    card = page.locator(f".project-card[data-project-id='{project.id}']")
    expect(card).to_be_visible()
    expect(card.locator(".project-etch")).to_have_attribute("href", f"http://localhost:8088/?project={project.id}")

    card.locator(".project-page").click()
    expect(page.locator("#settings-title")).to_contain_text("Recipe app")
    designs = page.locator("#project-page-screens .design")
    expect(designs).to_have_count(2)
    expect(designs.nth(0).locator(".design-name")).to_have_text("Home screen")
    expect(designs.nth(0).locator(".stage-chip")).to_have_text("Clickable mock")
    expect(designs.nth(0).locator(".shot-caption")).to_have_text(["Home", "Tap a recipe"])
    expect(designs.nth(0).locator(".design-etch")).to_have_attribute("href", f"http://localhost:8088/?project={project.id}")
    expect(designs.nth(1).locator(".stage-chip")).to_have_text("Working app")
    expect(designs.nth(1).locator(".design-etch")).to_have_attribute("href", "http://127.0.0.1:8088/?project=x")
    assert page.locator(".shot img").first.evaluate("(img) => img.complete && img.naturalWidth") == 39
    expect(page.locator("#project-page-tasks .from-etch")).to_have_count(1)

    page.locator(".shot").nth(1).click()
    expect(page.locator("#shot-viewer figcaption")).to_have_text("Home screen · Tap a recipe")
    page.keyboard.press("Escape")
    expect(page.locator("#shot-viewer")).to_have_count(0)


def test_the_project_chip_has_a_menu_with_open_in_etch(page: Page, origin: str, store: TodoStore) -> None:
    project = store.create_project("Recipe app")

    page.goto(f"{origin}/?project={project.id}")
    page.click("#project-chip", button="right")

    expect(page.locator("#menu .menu-item")).to_have_text(["This project's page", "Open in etch", "Every project", "This project's settings"])
    page.locator("#menu .menu-item", has_text="This project's page").click()
    expect(page.locator("#settings-nav .on")).to_have_text("Project page")
