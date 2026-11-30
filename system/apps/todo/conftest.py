"""The to-do app's test fixtures: a store on a temporary file with a hand-moved clock, the app serving it, and a
stand-in for the workspace's ``agent-access`` program, and the browser the page tests drive.

Three guards run for every test, so none can reach the live workspace by accident: the app's store is a temporary
one, the agent-access program the app would run is a path that does not exist until a test asks for the stand-in,
and so is the window-arranging program that would put things on the owner's screen. Between tests the app's store is
a scratch one too.
"""

from collections.abc import Iterator
from pathlib import Path
from typing import Final

import pytest
from flask.testing import FlaskClient
from playwright.sync_api import Browser, BrowserContext, ViewportSize, sync_playwright
from todo import agent_keys, links, runner
from todo.store import TodoStore
from todo.testing import FakeAgentAccess, FakeClock

# The workspace's browser, Fortress (a Chromium fork). Playwright finds only the browsers it downloaded itself, so the
# launch names it. This app's suite is its own pytest root, which the repo root's conftest (and its browser) does not
# reach.
FORTRESS_CHROMIUM_PATH: Final[Path] = Path("/opt/fortress/tilion-fortress/tilion")

# A phone (an iPhone 15 upright), with touch.
PHONE_VIEWPORT: Final[ViewportSize] = {"width": 393, "height": 852}

# The repo root the app runs from, which its relative paths are read against; its suite runs from this directory.
REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[3]


@pytest.fixture(scope="module")
def module_browser() -> Iterator[Browser]:
    """A Chromium for one test module, closed with its Playwright when the module ends."""
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=str(FORTRESS_CHROMIUM_PATH))
        try:
            yield browser
        finally:
            browser.close()


@pytest.fixture
def phone_context(module_browser: Browser) -> Iterator[BrowserContext]:
    """A touch-enabled browser context the size of a phone."""
    context = module_browser.new_context(viewport=PHONE_VIEWPORT, has_touch=True)
    try:
        yield context
    finally:
        context.close()


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture(autouse=True, scope="session")
def _no_store_outside_a_test(tmp_path_factory: pytest.TempPathFactory) -> Iterator[None]:
    """A store for whatever the app is asked between tests: a page test's server thread can still answer a request
    its browser sent after the test's own store was put back, and the app's own store path is relative to where the
    suite runs, so that request would otherwise open a store in this directory (or, from the repo root, the live one)."""
    between_tests = tmp_path_factory.mktemp("between-tests") / "todo.sqlite3"
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(runner, "_store", lambda: TodoStore(between_tests))
        yield


@pytest.fixture
def store(tmp_path: Path, clock: FakeClock) -> TodoStore:
    return TodoStore(tmp_path / "store" / "todo.sqlite3", clock=clock)


@pytest.fixture(autouse=True)
def _app_uses_the_test_store(monkeypatch: pytest.MonkeyPatch, store: TodoStore) -> None:
    monkeypatch.setattr(runner, "_store", lambda: store)


@pytest.fixture(autouse=True)
def _no_real_agent_access(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    missing = tmp_path / "no-agent-access"
    monkeypatch.setattr(agent_keys, "AGENT_ACCESS_PROGRAM", missing / "agent-access")
    monkeypatch.setattr(agent_keys, "APPS_REGISTRY", missing / "apps.toml")
    monkeypatch.setattr(agent_keys, "SHARE_DOMAIN_FILE", missing / "share_domain")
    monkeypatch.setattr(agent_keys, "SHARE_MATERIALS_FILE", missing / "share.env")


@pytest.fixture(autouse=True)
def _shell_modules_from_the_repo_root(monkeypatch: pytest.MonkeyPatch) -> None:
    """The shell's built page modules, which the app serves from a path relative to the repo root."""
    monkeypatch.setattr(runner, "SHELL_STATIC_MODULES_DIR", REPO_ROOT / runner.SHELL_STATIC_MODULES_DIR)


@pytest.fixture(autouse=True)
def _no_real_screen(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(links, "LAYOUT_PROGRAM", str(tmp_path / "no-workspace-layout" / "workspace-layout"))


@pytest.fixture
def client() -> FlaskClient:
    return runner.app.test_client()


@pytest.fixture
def agent_access(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> FakeAgentAccess:
    fake = FakeAgentAccess(tmp_path / "agent-access")
    monkeypatch.setattr(agent_keys, "AGENT_ACCESS_PROGRAM", fake.program)
    monkeypatch.setattr(agent_keys, "APPS_REGISTRY", fake.apps_registry)
    monkeypatch.setattr(agent_keys, "SHARE_DOMAIN_FILE", fake.share_domain_file)
    monkeypatch.setattr(agent_keys, "SHARE_MATERIALS_FILE", fake.share_materials_file)
    return fake
