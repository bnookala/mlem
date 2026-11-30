"""The to-do page in a real browser, over the real app on a temporary store: adding tasks, the page following what
agents do live, answering an agent, what was said in a voice note, the owner's controls, and connecting an agent
(over a stand-in for the workspace's agent-access program)."""

import json
import re
import threading
from collections.abc import Callable, Iterator
from datetime import date, datetime, timedelta, timezone
from datetime import time as TimeOfDay
from pathlib import Path
from typing import Literal

import pytest
from playwright.sync_api import Browser, BrowserContext, Dialog, Page, Route, expect
from todo import runner
from todo.board import overlaps
from todo.calendar_sync import CalendarSync
from todo.calendar_sync_test import FakeGoogle
from todo.models import ProjectEdit, TaskEdit, VoiceHelperReport, VoiceHelperState
from todo.store import Actor, Due, SplitTask, TodoStore
from todo.testing import FakeAgentAccess, FakeClock, listed_grant
from todo.titles import Titler
from werkzeug.serving import make_server

pytestmark = [pytest.mark.browser, pytest.mark.timeout(120, func_only=False)]

ADA = Actor(kind="agent", name="Ada Agent", agent_id="agent-ada")


@pytest.fixture
def origin() -> Iterator[str]:
    """The app served on a free port (its store is the test's, through the conftest)."""
    server = make_server("127.0.0.1", 0, runner.app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


class PageErrors:
    """Everything the page reported going wrong: uncaught errors and console errors."""

    def __init__(self) -> None:
        self.seen: list[str] = []


@pytest.fixture
def context(module_browser: Browser) -> Iterator[BrowserContext]:
    context = module_browser.new_context(viewport={"width": 1280, "height": 860})
    try:
        yield context
    finally:
        context.close()


@pytest.fixture
def errors() -> PageErrors:
    return PageErrors()


def _open(context: BrowserContext, origin: str, errors: PageErrors) -> Page:
    page = context.new_page()
    page.set_default_timeout(10_000)
    page.on("pageerror", lambda error: errors.seen.append(f"pageerror: {error}"))
    page.on("console", lambda message: errors.seen.append(f"console: {message.text}") if message.type == "error" else None)
    page.goto(origin + "/")
    expect(page.locator("#list .section-head").first).to_be_visible()
    return page


@pytest.fixture
def page(context: BrowserContext, origin: str, errors: PageErrors) -> Iterator[Page]:
    page = _open(context, origin, errors)
    yield page
    assert errors.seen == []


def _until(page: Page, script: str) -> None:
    """Wait for ``script`` (a function) to come true in the page. ``wait_for_function`` would test it by evaluating
    text, which the page's content security policy refuses whenever the first test comes out false."""
    for _ in range(200):
        if page.evaluate(script):
            return
        page.wait_for_timeout(50)
    assert page.evaluate(script)


def _add(store: TodoStore, title: str, for_agents: bool = True) -> int:
    return store.create_task(title=title, notes="", for_agents=for_agents, source="typed", added_by="You").id


def _accept_dialogs(page: Page) -> None:
    def accept(dialog: Dialog) -> None:
        dialog.accept()

    page.on("dialog", accept)


def test_an_empty_list_says_how_to_start(page: Page) -> None:
    expect(page.locator(".section-head")).to_have_text([
        "Waiting on you(0)", "Agent working(0)", "Open(0)", "Done(0)",
    ])
    expect(page.locator(".empty-section")).to_have_text([
        "Nothing waiting on you.", "No agent is working on anything right now.", "No open tasks. Add one above.",
    ])
    expect(page.locator("#detail")).to_have_text("Your list is empty. Add a task above.")
    expect(page.locator("#voice-status")).to_have_text("Voice from your Mac: set up")


def test_a_typed_task_lands_in_open_and_opens_its_details(page: Page, store: TodoStore) -> None:
    page.fill("#add-input", "Renew the car insurance")
    page.press("#add-input", "Enter")

    row = page.locator(".task.open")
    expect(row.locator(".task-title")).to_have_text("Renew the car insurance")
    expect(row).to_have_class("task open selected")
    expect(page.locator("#detail-title")).to_have_text("Renew the car insurance")
    expect(page.locator(".d-meta")).to_contain_text("Typed by you")
    expect(page.locator("#add-input")).to_have_value("")
    # Marking it done and deleting it sit beside its name.
    expect(page.locator(".d-head #detail-title")).to_be_visible()
    expect(page.locator(".d-head .d-head-actions .btn")).to_have_text(["Mark done", "Delete"])
    (task,) = store.list_tasks()
    assert (task.title, task.source, task.for_agents) == ("Renew the car insurance", "typed", False)

    # Agents leave it alone until the owner hands it over.
    expect(page.locator("#detail-for-agents")).to_have_attribute("aria-checked", "false")
    expect(row.locator(".task-meta")).not_to_contain_text("For agents")
    page.click("#detail-for-agents")
    expect(row.locator(".task-meta .for-agents")).to_have_text("For agents")
    assert store.get_task(task.id).for_agents is True


def test_the_page_follows_an_agent_live_and_the_owner_answers_its_question(page: Page, store: TodoStore) -> None:
    task_id = _add(store, "Book the dentist")
    expect(page.locator(".task.open .task-title")).to_have_text("Book the dentist")

    store.claim(task_id, ADA)
    store.ask_question(task_id, ADA, "Morning or afternoon?")

    waiting = page.locator(".task.waiting")
    expect(waiting.locator(".task-question")).to_have_text("Ada Agent asks: Morning or afternoon?")
    expect(page.locator('.section-head[data-section="waiting"]')).to_have_text("Waiting on you(1)")
    waiting.click()
    expect(page.locator(".thread .ev")).to_have_count(2)
    expect(page.locator(".thread .ev.question .ev-text")).to_have_text("Morning or afternoon?")
    expect(page.locator("#reply-text")).to_have_attribute("placeholder", "Answer Ada Agent...")

    page.fill("#reply-text", "Morning, before 10.")
    page.click("#send-reply")

    expect(page.locator(".thread .ev.reply .ev-text")).to_have_text("Morning, before 10.")
    expect(page.locator(".task.working .task-title")).to_have_text("Book the dentist")
    task = store.get_task(task_id)
    assert (task.status, task.has_new_reply) == ("working", True)

    store.complete(task_id, ADA, "Booked Tuesday 9:00, confirmation 7781.")
    page.click('.section-head[data-section="done"]')
    expect(page.locator(".task.done .task-title")).to_have_text("Book the dentist")
    expect(page.locator(".result-box")).to_have_text("Booked Tuesday 9:00, confirmation 7781.")
    expect(page.locator(".d-meta")).to_contain_text("Last with Ada Agent")


def test_a_voice_task_shows_what_was_said_and_the_whole_note_as_it_arrived(page: Page, store: TodoStore) -> None:
    raw = {"text": "Email Sarah the deck. Also book the dentist.", "device": "MacBook Pro", "duration_seconds": 5}
    note, _ = store.add_voice_note(
        text=raw["text"], device="MacBook Pro", heard_at=None, submitted_by="Voice helper", raw=raw
    )
    first, _second = store.record_split(
        note.id, "split", "",
        [SplitTask(title="Email Sarah the deck", said="Email Sarah the deck", notes=""),
         SplitTask(title="Book the dentist", said="book the dentist", notes="")],
        "Voice on MacBook Pro",
    )

    page.locator(f"#task-{first.id}").click()
    expect(page.locator(".said mark")).to_have_text("Email Sarah the deck")
    expect(page.locator(".said").first).to_have_text("“Email Sarah the deck. Also book the dentist.”")
    expect(page.locator(f"#task-{first.id} .task-meta")).to_contain_text("From voice")

    page.click("#open-voice-note")

    overlay = page.locator("#voice-note")
    expect(overlay).to_have_class("overlay show")
    expect(overlay.locator(".note-outcome")).to_have_text("Became 2 tasks.")
    expect(overlay.locator(".note-tasks li")).to_have_text(["Email Sarah the deck", "Book the dentist"])
    overlay.locator("details.raw summary").click()
    assert json.loads(overlay.locator("details.raw pre").inner_text()) == raw

    overlay.locator(".note-tasks a", has_text="Book the dentist").click()
    expect(overlay).not_to_have_class("overlay show")
    expect(page.locator("#detail-title")).to_have_text("Book the dentist")
    expect(page.locator(".said mark")).to_have_text("book the dentist")


def test_the_owner_takes_a_task_back_by_turning_agents_off_then_marks_it_done(page: Page, store: TodoStore) -> None:
    task_id = _add(store, "Pay the water bill")
    store.claim(task_id, ADA)
    page.locator(f"#task-{task_id}").click()
    expect(page.locator("#detail-take-back")).to_have_text("Take back from Ada Agent")

    page.click("#detail-for-agents")

    expect(page.locator("#detail-for-agents")).to_have_attribute("aria-checked", "false")
    expect(page.locator(".thread .ev.released .ev-head")).to_contain_text("You took this back")
    expect(page.locator(f"#task-{task_id} .task-meta")).not_to_contain_text("For agents")
    task = store.get_task(task_id)
    assert (task.status, task.for_agents, task.agent_name) == ("open", False, None)

    page.click("#detail-done")

    expect(page.locator("#detail-done")).to_have_text("Mark not done")
    assert store.get_task(task_id).status == "done"
    expect(page.locator('.section-head[data-section="done"]')).to_have_text("Done(1)")
    page.click('.section-head[data-section="done"]')
    page.locator(f"#task-{task_id} .check").click()
    expect(page.locator("#detail-done")).to_have_text("Mark done")
    assert store.get_task(task_id).status == "open"


def test_the_owner_edits_the_title_and_notes_in_place(page: Page, store: TodoStore) -> None:
    task_id = _add(store, "Call the plumber")
    page.locator(f"#task-{task_id}").click()

    title = page.locator("#detail-title")
    title.click()
    page.keyboard.press("End")
    page.keyboard.type(" about the leak")
    page.keyboard.press("Enter")
    page.fill("#detail-notes", "Under the kitchen sink.")
    page.locator(".d-meta").click()

    expect(page.locator(f"#task-{task_id} .task-title")).to_have_text("Call the plumber about the leak")
    expect(page.locator("#detail-notes")).to_have_value("Under the kitchen sink.")
    task = store.get_task(task_id)
    assert (task.title, task.notes) == ("Call the plumber about the leak", "Under the kitchen sink.")


def test_the_box_for_what_agents_should_know_shows_only_where_an_agent_may_do_the_work(page: Page, store: TodoStore) -> None:
    kept = _add(store, "Water the plants", for_agents=False)
    page.locator(f"#task-{kept}").click()
    expect(page.locator("#detail-for-agents")).to_have_attribute("aria-checked", "false")
    expect(page.locator("#detail-notes")).to_have_count(0)
    expect(page.locator("#detail")).not_to_contain_text("Notes for the agent")

    # Handing it to agents brings the box; the project keeping agents off its tasks takes it away again.
    page.click("#detail-for-agents")
    expect(page.locator("#detail-notes")).to_be_visible()
    store.edit_project(store.default_project_id, ProjectEdit(agents_on_tasks=False))
    expect(page.locator(".switch-row .switch-hint")).to_contain_text("Agents are kept off the tasks")
    expect(page.locator("#detail-notes")).to_have_count(0)

    # Something already written keeps its box, so it never drops out of sight.
    written = store.create_task(title="Renew the passport", notes="Photos are in the drawer.", for_agents=False, source="typed", added_by="You").id
    page.locator(f"#task-{written}").click()
    expect(page.locator("#detail-notes")).to_have_value("Photos are in the drawer.")

    # A list kept for the owner has no instructions box until agents may work through it.
    listing = store.create_list(title="Groceries", notes="", items=[], for_agents=False, source="typed", added_by="You")
    page.locator(f"#task-{listing.id}").click()
    expect(page.locator("#detail-title")).to_have_text("Groceries")
    expect(page.locator("#detail")).not_to_contain_text("Instructions for agents")
    page.click("#detail-for-agents")
    expect(page.locator("#detail")).to_contain_text("Instructions for agents")
    expect(page.locator("#detail-notes")).to_be_visible()


def _width(page: Page, selector: str) -> float:
    box = page.locator(selector).bounding_box()
    assert box is not None
    return box["width"]


def _drag_divider_to(page: Page, x: float) -> None:
    divider = page.locator("#pane-divider").bounding_box()
    assert divider is not None
    page.mouse.move(divider["x"] + divider["width"] / 2, divider["y"] + 200)
    page.mouse.down()
    page.mouse.move(x, divider["y"] + 200, steps=5)
    page.mouse.up()


def test_the_line_between_the_list_and_the_details_drags_within_bounds_and_is_kept(page: Page, store: TodoStore) -> None:
    _add(store, "Water the plants")
    main = page.locator(".main").bounding_box()
    assert main is not None
    first = _width(page, "#list")
    assert abs(first - main["width"] * 0.44) < 2

    _drag_divider_to(page, main["x"] + 400)
    assert abs(_width(page, "#list") - 400) < 2
    page.reload()
    expect(page.locator("#list .section-head").first).to_be_visible()
    assert abs(_width(page, "#list") - 400) < 2

    # Neither side is squeezed out: the list keeps 260px, the details 320px.
    _drag_divider_to(page, main["x"] + 20)
    assert abs(_width(page, "#list") - 260) < 2
    _drag_divider_to(page, main["x"] + main["width"] - 10)
    assert abs(_width(page, "#detail") - 320) < 2

    # The arrow keys move it too, and a double-click puts it back.
    page.locator("#pane-divider").focus()
    before = _width(page, "#list")
    page.keyboard.press("ArrowLeft")
    assert _width(page, "#list") < before - 10
    page.locator("#pane-divider").dblclick()
    assert abs(_width(page, "#list") - first) < 2
    page.reload()
    expect(page.locator("#list .section-head").first).to_be_visible()
    assert abs(_width(page, "#list") - first) < 2


def test_a_project_closed_to_agents_leaves_out_the_agents_sections(page: Page, store: TodoStore) -> None:
    _add(store, "Water the plants")
    heads = page.locator(".section-head")
    expect(heads).to_have_text(["Waiting on you(0)", "Agent working(0)", "Open(1)", "Done(0)"])

    store.edit_project(store.default_project_id, ProjectEdit(agents_may_connect=False))
    expect(heads).to_have_text(["Open(1)", "Done(0)"])

    # Let back in, but only to its lists: agents still have something to work on there.
    store.edit_project(store.default_project_id, ProjectEdit(agents_may_connect=True, agents_on_tasks=False))
    expect(heads).to_have_text(["Waiting on you(0)", "Agent working(0)", "Open(1)", "Done(0)"])
    store.edit_project(store.default_project_id, ProjectEdit(agents_on_lists=False))
    expect(heads).to_have_text(["Open(1)", "Done(0)"])


def test_deleting_a_task_after_confirming(page: Page, store: TodoStore) -> None:
    task_id = _add(store, "Old errand")
    _add(store, "Keeper")
    _accept_dialogs(page)
    page.locator(f"#task-{task_id}").click()

    page.click("#detail-delete")

    expect(page.locator(f"#task-{task_id}")).to_have_count(0)
    assert [task.title for task in store.list_tasks()] == ["Keeper"]


def test_titles_and_questions_show_as_text_never_as_markup(page: Page, store: TodoStore) -> None:
    task_id = _add(store, '<img src=x onerror="window.__ran=1">Fix the gate')
    store.claim(task_id, ADA)
    store.ask_question(task_id, ADA, "<b>bold</b> or not?")

    expect(page.locator(f"#task-{task_id} .task-title")).to_have_text('<img src=x onerror="window.__ran=1">Fix the gate')
    expect(page.locator(f"#task-{task_id} .task-question")).to_have_text("Ada Agent asks: <b>bold</b> or not?")
    assert page.locator("#list img").count() == 0
    assert page.evaluate("window.__ran") is None


def test_a_refusal_from_the_app_shows_in_the_banner(page: Page, store: TodoStore, errors: PageErrors) -> None:
    task_id = _add(store, "Going away")
    page.locator(f"#task-{task_id}").click()
    store.delete_task(task_id)
    # The page may still show the task for a moment; acting on it is refused, and the page says why.
    page.evaluate(f"patch({task_id}, {{status: 'done'}})")

    expect(page.locator("#banner")).to_have_text(f"There is no task {task_id}.")
    # The browser logs the refused request itself; that one is expected.
    assert all("status of 404" in error for error in errors.seen)
    errors.seen.clear()


def test_connecting_an_agent_shows_the_address_the_keys_and_a_new_keys_instructions(
    context: BrowserContext, origin: str, errors: PageErrors, agent_access: FakeAgentAccess
) -> None:
    agent_access.share("ws-123.imbue.dev", "a1b2")
    agent_access.answer("list", {"agents": [listed_grant("agent-copilot", "Copilot", ["todo"], last_seen_at=None)]})
    agent_access.answer("invite", {
        "code": "JOIN-1234", "expires_at": "2026-11-08T12:15:00+00:00", "instructions": "Join with JOIN-1234.\n",
    })
    agent_access.answer("revoke", {"revoked": "agent-copilot", "name": "Copilot"})
    page = _open(context, origin, errors)
    _accept_dialogs(page)

    page.click("#open-settings")

    dialog = page.locator("#settings")
    expect(dialog.locator("#settings-nav button")).to_have_text(["Agents", "Projects", "Calendar", "Voice from your Mac", "mlem for Mac"])
    expect(dialog.locator("#settings-nav button.on")).to_have_text("Agents")
    expect(dialog.locator("#settings-section h3")).to_have_text("Agents")
    expect(dialog.locator("#mcp-url")).to_have_text("https://a1b2.ws-123.imbue.dev/mcp")
    expect(dialog.locator(".agents-list li .who")).to_have_text(["Copilot"])
    expect(dialog.locator(".agents-list li .when")).to_have_text(["not connected yet"])
    expect(dialog.locator(".warn")).to_have_count(0)

    page.click("#create-key")
    page.fill("#invite-name", "Claude Code on my MacBook")
    page.click("#invite-go")

    instructions = page.locator("#invite-instructions")
    expect(instructions).to_have_value(_starts_with("Join with JOIN-1234."))
    assert "claude mcp add --transport http todo https://a1b2.ws-123.imbue.dev/mcp" in instructions.input_value()
    assert ["invite", "--granter", "user:owner", "--scope", "todo", "--name-hint", "Claude Code on my MacBook", "--json"] in agent_access.calls

    with page.expect_response(lambda response: "/api/agent-access/agents/" in response.url) as revoked:
        dialog.locator(".agents-list li .btn.danger").click()
    assert revoked.value.status == 200
    assert ["revoke", "agent-copilot", "--revoker", "user:owner", "--owner", "--json"] in agent_access.calls

    # Another section shows in its place, and the window opens again where it was left.
    dialog.locator("#settings-nav button", has_text="Voice from your Mac").click()
    expect(dialog.locator("#settings-section h3")).to_have_text("Voice from your Mac")
    expect(dialog.locator("#mcp-url")).to_have_count(0)
    page.click("#close-settings")
    expect(dialog).not_to_have_class("overlay show")
    page.click("#open-settings")
    expect(dialog.locator("#settings-nav button.on")).to_have_text("Voice from your Mac")
    page.keyboard.press("Escape")
    assert errors.seen == []


def test_connecting_an_agent_says_so_when_the_workspace_is_not_shared(
    context: BrowserContext, origin: str, errors: PageErrors, agent_access: FakeAgentAccess
) -> None:
    agent_access.answer("list", {"agents": []})
    page = _open(context, origin, errors)

    page.click("#open-settings")

    expect(page.locator("#settings .warn")).to_contain_text("Your workspace isn't shared right now")
    expect(page.locator("#settings #mcp-url")).to_have_count(0)
    expect(page.locator("#settings .muted")).to_have_text("No agent has a key yet.")
    page.keyboard.press("Escape")
    expect(page.locator("#settings")).not_to_have_class("overlay show")
    assert errors.seen == []


def _report(store: TodoStore, state: VoiceHelperState, detail: str = "") -> None:
    store.record_voice_helper(
        "va-mlem", "mlem on Kim's MacBook Pro",
        VoiceHelperReport(
            device="Kim's MacBook Pro", state=state, detail=detail, hotkey="Control-Option-Space",
            speech_model="whisper-large-v3-turbo", helper_version="1",
        ),
    )


def test_setting_up_mlem_makes_a_setup_command_with_a_one_time_code(
    context: BrowserContext, origin: str, errors: PageErrors, agent_access: FakeAgentAccess
) -> None:
    agent_access.answer("invite", {"code": "JOIN-1234", "expires_at": "2026-11-08T23:45:00+00:00", "instructions": "Join."})
    page = _open(context, origin, errors)

    page.click("#voice-status")

    panel = page.locator("#settings")
    expect(panel).to_have_class("overlay show")
    expect(panel.locator("#settings-nav button.on")).to_have_text("Voice from your Mac")
    expect(panel.locator(".setup-steps li")).to_have_count(3)
    expect(panel.locator(".helper-card")).to_have_count(0)
    page.click("#create-setup")

    expect(page.locator("#setup-command")).to_have_text("bash ~/mlem/install.sh JOIN-1234")
    expect(panel.locator(".muted")).to_contain_text("The code in it works once")
    assert agent_access.calls == [
        ["invite", "--granter", "user:owner", "--scope", "todo", "--name-hint", "mlem, the voice helper on your Mac", "--json"]
    ]

    # A code works once and expires, so the panel offers a fresh command in its place.
    agent_access.answer("invite", {"code": "JOIN-5678", "expires_at": "2026-11-08T23:59:00+00:00", "instructions": "Join."})
    page.click("#create-setup")
    expect(page.locator("#setup-command")).to_have_text("bash ~/mlem/install.sh JOIN-5678")
    expect(page.locator("#setup-command")).to_have_count(1)
    assert len(agent_access.calls) == 2
    page.keyboard.press("Escape")
    expect(panel).not_to_have_class("overlay show")
    assert errors.seen == []


def test_the_header_follows_what_mlem_is_doing(page: Page, store: TodoStore, clock: FakeClock) -> None:
    clock.now = datetime.now(timezone.utc)

    _report(store, "ready")
    status = page.locator("#voice-status")
    expect(status).to_have_text("mlem on your Mac is ready · Control-Option-Space")
    expect(status.locator(".dot")).to_have_class(re.compile(r"^dot\s*$"))

    _report(store, "listening")
    expect(status).to_have_text("mlem on your Mac is listening")
    expect(status.locator(".dot")).to_have_class("dot busy")

    _report(store, "problem", "The microphone could not be opened")
    expect(status).to_have_text("mlem on your Mac needs attention")
    expect(status.locator(".dot")).to_have_class("dot problem")

    _report(store, "stopped", "mlem was quit on the Mac")
    expect(status).to_contain_text("mlem on your Mac is off · last seen")
    expect(status.locator(".dot")).to_have_class("dot off")


def test_mlem_that_has_gone_quiet_shows_as_not_running_with_how_to_start_it(
    page: Page, store: TodoStore, clock: FakeClock
) -> None:
    clock.now = datetime.now(timezone.utc) - timedelta(minutes=10)
    _report(store, "ready")
    expect(page.locator("#voice-status")).to_contain_text("mlem on your Mac is off · last seen")

    page.click("#voice-status")

    card = page.locator("#settings .helper-card")
    expect(card.locator(".helper-head")).to_have_text("Kim's MacBook Pro")
    expect(card.locator(".helper-state")).to_contain_text("Not running.")
    expect(card.locator(".helper-state")).to_contain_text("bash ~/mlem/start.sh")
    expect(card.locator(".helper-meta")).to_contain_text("Starts listening with Control-Option-Space · Speech model: whisper-large-v3-turbo")
    expect(page.locator("#create-setup")).to_have_text("Create a new setup command")


def test_the_mlem_panel_lists_recent_voice_notes_and_opens_them(page: Page, store: TodoStore, clock: FakeClock) -> None:
    clock.now = datetime.now(timezone.utc)
    _report(store, "ready", "")
    note, _ = store.add_voice_note(
        text="Water the plants on Sunday.", device="Kim's MacBook Pro", heard_at=None, submitted_by="mlem",
        raw={"text": "Water the plants on Sunday.", "client_ref": "rec-1"},
    )
    store.record_split(note.id, "split", "", [SplitTask(title="Water the plants on Sunday", said=None, notes="")], "Voice on Mac")
    expect(page.locator("#voice-status")).to_have_text("mlem on your Mac is ready · Control-Option-Space")

    page.click("#voice-status")

    panel = page.locator("#settings")
    expect(panel.locator(".helper-state")).to_have_text("mlem on your Mac is ready · Control-Option-Space.")
    expect(panel.locator(".notes-list li a")).to_have_text(["Water the plants on Sunday."])
    expect(panel.locator(".notes-list li .when")).to_contain_text(["1 task"])
    panel.locator(".notes-list li a").click()
    expect(page.locator("#voice-note")).to_have_class("overlay show")
    expect(page.locator("#voice-note .note-outcome")).to_have_text("Became 1 task.")

    # Escape closes the note first, then the panel under it.
    page.keyboard.press("Escape")
    expect(page.locator("#voice-note")).not_to_have_class("overlay show")
    expect(panel).to_have_class("overlay show")
    page.keyboard.press("Escape")
    expect(panel).not_to_have_class("overlay show")


def test_on_a_phone_a_task_opens_full_screen_and_goes_back_to_the_list(
    phone_context: BrowserContext, origin: str, errors: PageErrors, store: TodoStore
) -> None:
    task_id = _add(store, "Pick up the dry cleaning")
    # A thread long enough that the task scrolls well past one screen.
    for number in range(1, 31):
        store.reply(task_id, f"Note {number}: the receipt is in the blue folder by the door.")
    page = _open(phone_context, origin, errors)
    expect(page.locator("#list")).to_be_visible()
    expect(page.locator("#detail")).to_be_hidden()

    page.locator(f"#task-{task_id}").tap()

    expect(page.locator("#detail")).to_be_visible()
    expect(page.locator("#list")).to_be_hidden()

    # Scrolled to the end of the task, the way back to the list is still on screen, below the header and on top of
    # the thread scrolling under it.
    detail = page.locator("#detail")
    detail.evaluate("detail => detail.scrollTo(0, detail.scrollHeight)")
    _until(page, "() => document.querySelector('#detail').scrollTop > 400")
    back = page.locator("#detail .back")
    expect(back).to_be_in_viewport()
    button = back.bounding_box()
    header = page.locator("header.top").bounding_box()
    assert button is not None and header is not None
    assert button["y"] >= header["y"] + header["height"]
    centre = [button["x"] + button["width"] / 2, button["y"] + button["height"] / 2]
    assert page.evaluate("([x, y]) => document.elementFromPoint(x, y).textContent", centre) == "← All tasks"
    back.tap()
    expect(page.locator("#list")).to_be_visible()
    assert errors.seen == []


def _starts_with(prefix: str) -> re.Pattern[str]:
    """A pattern for ``to_have_value`` matching any text that starts with ``prefix``."""
    return re.compile("^" + re.escape(prefix))


def test_the_owner_sees_an_agents_tag_edits_a_reply_and_corrects_what_they_said(
    page: Page, store: TodoStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    def rewrite(heard: str, said: str, title: str, notes: str) -> SplitTask:
        return SplitTask(title="Sell my tickets to Olafur Arnalds", said=None, notes="On Thursday")

    monkeypatch.setattr(runner, "rewrite_from_correction", rewrite)
    _add(store, "Water the plants")
    said = "I need to sell my tickets to all of our articles on Thursday."
    note, _ = store.add_voice_note(text=said, device="MacBook Pro", heard_at=None, submitted_by="mlem", raw={"text": said})
    (task,) = store.record_split(
        note.id, "split", "", [SplitTask(title="Sell my tickets to all of our articles", said=said, notes="")], "Voice on MacBook Pro"
    )
    store.comment(task.id, ADA, "Resale listings start at $85.", tag_owner=True)

    row = page.locator(f"#task-{task.id}")
    expect(row.locator(".tag-chip")).to_have_text("@ You")
    row.click()
    expect(row.locator(".tag-chip")).to_have_count(0)
    expect(page.locator(".ev.mentions .ev-text")).to_have_text("Resale listings start at $85.")

    page.fill("#reply-text", "Budget is $50.")
    page.click("#send-reply")
    reply = page.locator(".ev.reply")
    reply.locator(".ev-edit").click()
    page.fill("#event-edit", "Budget is $80.")
    page.click("#event-edit-save")
    expect(reply.locator(".ev-text")).to_have_text("Budget is $80.")
    reply.locator("details.earlier summary").click()
    expect(reply.locator(".earlier-text")).to_have_text("Before: Budget is $50.")

    page.click("#edit-said")
    expect(page.locator("#said-edit")).to_have_value(said)
    page.fill("#said-edit", "I need to sell my tickets to Olafur Arnalds on Thursday.")
    page.click("#said-edit-save")
    expect(page.locator("#detail-title")).to_have_text("Sell my tickets to Olafur Arnalds")
    expect(page.locator("#said-corrected")).to_have_text("“I need to sell my tickets to Olafur Arnalds on Thursday.”")
    expect(page.locator(".heard-as")).to_have_text(f"Heard as: “{said}”")
    expect(page.locator("#detail-notes")).to_have_value("On Thursday")
    expect(page.locator(".ev.corrected .ev-head")).to_contain_text("You corrected what you said")


def test_the_owner_sees_labels_narrows_the_list_by_one_and_changes_a_tasks_labels(page: Page, store: TodoStore) -> None:
    plants, bill, gate = _add(store, "Water the plants"), _add(store, "Pay the gas bill"), _add(store, "Fix the gate")
    store.record_labels({plants: ["Home"], bill: ["Money", "Home"]})
    page.reload()

    # The list's labels sit above it, the most used first; a task Claude has not labelled yet says so.
    bar = page.locator("#label-bar .label-chip")
    expect(bar).to_have_text(["Home2", "Money1"])
    expect(page.locator(f"#task-{bill} .label-chip")).to_have_text(["Money", "Home"])
    page.locator(f"#task-{gate}").click()
    expect(page.locator("#detail-labels")).to_have_text("Picking labels...")

    # A label narrows the list to its tasks, from the bar or from a task's row, and Show all brings the rest back.
    page.locator('#label-bar .label-chip[data-label="Money"]').click()
    expect(page.locator(".task")).to_have_count(1)
    expect(page.locator("#detail-title")).to_have_text("Fix the gate")
    page.locator("#clear-label-filter").click()
    expect(page.locator(".task")).to_have_count(3)
    page.locator(f'#task-{plants} .label-chip[data-label="Home"]').click()
    expect(page.locator(".task")).to_have_count(2)
    page.locator("#clear-label-filter").click()

    # The owner takes a label off and puts a new one on, reusing the list's spelling.
    page.locator(f"#task-{bill}").click()
    page.locator('#detail-labels .label-chip[data-label="Home"] .label-x').click()
    expect(page.locator("#detail-labels .label-chip")).to_have_text(["Money×"])
    page.locator("#add-label").click()
    page.locator("#label-input").fill("home")
    page.locator("#label-input").press("Enter")
    expect(page.locator("#detail-labels .label-chip")).to_have_text(["Money×", "Home×"])
    assert store.get_task(bill).labels == ["Money", "Home"]
    page.locator("#add-label").click()
    page.locator("#label-input").fill("Utilities")
    page.locator("#label-input").press("Enter")
    expect(page.locator(f"#task-{bill} .label-chip")).to_have_text(["Money", "Home", "Utilities"])


TYPED_PARAGRAPH = (
    "Need to find a contact/manager from xanterra for Mammoth Hot Springs Hotel & Cabins. We stayed there earlier "
    "this year, and my partner really liked the <b>bison</b> they sold."
)


def test_a_long_typed_title_is_shortened_live_with_what_was_typed_a_click_away(page: Page, store: TodoStore) -> None:
    short_id = _add(store, "Water the plants")
    long_id = _add(store, TYPED_PARAGRAPH)
    page.locator(f"#task-{long_id}").click()
    expect(page.locator("#detail-title")).to_have_text(TYPED_PARAGRAPH)
    expect(page.locator("#detail-as-typed")).to_have_count(0)

    Titler(store, lambda tasks: {task.id: "Find Xanterra contact for bison" for task in tasks}).title_once()

    # The page follows the shorter title in the list and the detail; what was typed sits folded under it, as text.
    expect(page.locator(f"#task-{long_id} .task-title")).to_have_text("Find Xanterra contact for bison")
    expect(page.locator("#detail-title")).to_have_text("Find Xanterra contact for bison")
    as_typed = page.locator("#detail-as-typed")
    expect(as_typed.locator("summary")).to_have_text("As typed")
    expect(as_typed.locator(".earlier-text")).to_be_hidden()
    as_typed.locator("summary").click()
    expect(as_typed.locator(".earlier-text")).to_have_text(TYPED_PARAGRAPH)
    assert page.locator("#detail b").count() == 0

    # A title short enough was never touched, so it has nothing folded under it.
    page.locator(f"#task-{short_id}").click()
    expect(page.locator("#detail-title")).to_have_text("Water the plants")
    expect(page.locator("#detail-as-typed")).to_have_count(0)


def test_a_link_to_one_task_opens_that_task(context: BrowserContext, origin: str, errors: PageErrors, store: TodoStore) -> None:
    first = _add(store, "Water the plants")
    finished = _add(store, "Renew the car registration")
    store.claim(finished, ADA)
    store.complete(finished, ADA, "Renewed. Confirmation DMV-1.")
    page = context.new_page()
    page.on("pageerror", lambda error: errors.seen.append(f"pageerror: {error}"))

    # An alert's link opens its task, though it is done and another is first on the list.
    page.goto(f"{origin}/?task={finished}")
    expect(page.locator("#detail-title")).to_have_text("Renew the car registration")
    expect(page.locator(f"#task-{finished}")).to_have_class(re.compile(r"\bselected\b"))

    # Only on the first load: the owner moves on, and the page following the list keeps their choice.
    page.locator(f"#task-{first}").click()
    store.reply(finished, "Thanks")
    expect(page.locator(f"#task-{finished} .task-title")).to_have_text("Renew the car registration")
    expect(page.locator("#detail-title")).to_have_text("Water the plants")

    # A link to a task no longer on the list opens the list as usual.
    page.goto(f"{origin}/?task=999")
    expect(page.locator("#detail-title")).to_have_text("Water the plants")
    assert errors.seen == []


def test_on_a_phone_a_link_to_one_task_opens_it_full_screen(
    phone_context: BrowserContext, origin: str, errors: PageErrors, store: TodoStore
) -> None:
    # Another task waits on the owner, so it, not the linked one, would come first.
    waiting = _add(store, "Water the plants")
    store.claim(waiting, ADA)
    store.ask_question(waiting, ADA, "Every day?")
    task_id = _add(store, "Book the dentist")
    page = phone_context.new_page()
    page.on("pageerror", lambda error: errors.seen.append(f"pageerror: {error}"))

    page.goto(f"{origin}/?task={task_id}")

    expect(page.locator("#detail")).to_be_visible()
    expect(page.locator("#list")).to_be_hidden()
    expect(page.locator("#detail-title")).to_have_text("Book the dentist")
    page.locator("#detail .back").tap()
    expect(page.locator("#list")).to_be_visible()
    assert errors.seen == []


def test_lists_take_items_by_name_open_each_item_as_a_task_and_undo_an_addition(page: Page, store: TodoStore) -> None:
    page.fill("#add-input", "add eggs and milk to the shopping list")
    page.press("#add-input", "Enter")
    expect(page.locator("#toast")).to_contain_text("Made “Shopping list” with “Eggs”, “Milk”")
    expect(page.locator("#detail-title")).to_have_text("Shopping list")
    expect(page.locator("#list-items .item-text")).to_have_text(["Eggs", "Milk"])

    page.fill("#add-item", "Bread")
    page.press("#add-item", "Enter")
    expect(page.locator("#list-items .item-text")).to_have_text(["Eggs", "Milk", "Bread"])
    expect(page.locator("#add-item")).to_be_focused()

    page.fill("#add-input", "add jam to my shopping list")
    page.press("#add-input", "Enter")
    expect(page.locator("#toast")).to_contain_text("Added “Jam” to Shopping list")
    expect(page.locator("#list-items .item-text")).to_have_text(["Eggs", "Milk", "Bread", "Jam"])
    page.click("#toast-undo")
    expect(page.locator("#list-items .item-text")).to_have_text(["Eggs", "Milk", "Bread"])

    page.locator("#list-items .item", has_text="Eggs").locator(".box").click()
    expect(page.locator("#list-items .item.done .item-text")).to_have_text(["Eggs"])
    expect(page.locator(".list-row .progress")).to_have_text("1 of 3")

    page.locator("#list-items .item", has_text="Milk").click()
    expect(page.locator("#detail-title")).to_have_text("Milk")
    expect(page.locator(".d-meta")).to_contain_text("Item 2 of 3 on the list")
    page.click("#back-to-list")
    expect(page.locator("#detail-title")).to_have_text("Shopping list")


def test_a_list_named_in_list_mode_opens_ready_for_items_and_shows_an_agents_question_on_its_item(
    page: Page, store: TodoStore
) -> None:
    page.click("#kind-list")
    page.fill("#add-input", "Compare lodges")
    page.press("#add-input", "Enter")
    expect(page.locator("#detail-title")).to_have_text("Compare lodges")
    expect(page.locator("#add-item")).to_be_focused()
    expect(page.locator("#kind-task")).to_have_attribute("aria-pressed", "true")

    listing = [task for task in store.list_tasks() if task.kind == "list"][0]
    store.edit_task(listing.id, TaskEdit(for_agents=True, notes="In order. Ask before booking."))
    (item,) = store.add_items(listing.id, ["Check which lodges sell food"], "typed", "You")
    store.claim(item.id, ADA)
    store.ask_question(item.id, ADA, "Include Mammoth?")

    expect(page.locator("#list-items .item-q")).to_have_text("Ada Agent asks: Include Mammoth?")
    expect(page.locator(".list-row .task-question")).to_contain_text("Include Mammoth?")
    page.locator("#list-items .item").first.click()
    expect(page.locator("#list-instructions")).to_contain_text("In order. Ask before booking.")


# -- the workspace's theme -----------------------------------------------------

# A night theme as the page kit loads it: the workspace colours, and a look for plain buttons the way the server
# writes a theme's button rule for the bare controls of a page-kit page.
NIGHT_THEME_CSS = """
:root { --c-bg: #101418; --c-surface: #1c2126; --c-text-primary: #e0e4e8; --c-accent: #3f8f6c; --c-warning: #e3bc72; }
:is(button):where(:root[data-page-kit] *):where(:not([data-part])) { border-color: rgb(255, 0, 0); }
"""


# The hue each label colour is tinted from under the night theme: its warning colour, mlem's own hues, and mlem's own
# green, which the theme leaves to the standard theme's success colour.
LABEL_HUES_UNDER_THE_NIGHT_THEME = {
    "lc-0": "#e3bc72", "lc-1": "#4a7fb0", "lc-2": "#5d9b4a", "lc-3": "#c0566a", "lc-4": "#7d65b8", "lc-5": "#3f9488",
}


def _wearing_the_night_theme(context: BrowserContext, origin: str, errors: PageErrors) -> Page:
    context.add_init_script("localStorage.setItem('workspace-theme', JSON.stringify({id: 'night', revision: ''}))")
    context.route(
        "**/_static/themes/night/theme.css",
        lambda route: route.fulfill(status=200, content_type="text/css", body=NIGHT_THEME_CSS),
    )
    return _open(context, origin, errors)


def _computed(page: Page, selector: str, prop: str) -> str:
    return page.locator(selector).first.evaluate(f"(element) => getComputedStyle(element).{prop}")


def _as_computed(page: Page, colour: str) -> str:
    """How the browser writes ``colour`` once computed, so a mixed colour compares exactly."""
    return page.evaluate(
        """(colour) => {
            const probe = document.createElement("div");
            probe.style.color = colour;
            document.body.append(probe);
            const computed = getComputedStyle(probe).color;
            probe.remove();
            return computed;
        }""",
        colour,
    )


def test_under_a_workspace_theme_the_page_takes_its_colours_and_keeps_mlems_own_controls(
    context: BrowserContext, origin: str, errors: PageErrors, store: TodoStore
) -> None:
    task_id = _add(store, "Water the plants")
    store.record_labels({task_id: ["Home"]})
    page = _wearing_the_night_theme(context, origin, errors)
    page.locator(".task", has_text="Water the plants").click()
    expect(page.locator("#detail-done")).to_be_visible()

    expect(page.locator("html")).to_have_attribute("data-ui-theme", "night")
    assert _computed(page, "body", "backgroundColor") == "rgb(16, 20, 24)"
    assert _computed(page, "body", "color") == "rgb(224, 228, 232)"
    assert _computed(page, "#add-form .btn.primary", "backgroundColor") == "rgb(63, 143, 108)"
    assert _computed(page, ".detail", "backgroundColor") == "rgb(28, 33, 38)"
    # A label's colour is no workspace colour: under a theme it is a tint of its hue over the theme's surface.
    chip = page.locator("#list .task .label-chip").first
    colour_class = re.search(r"lc-\d", chip.get_attribute("class") or "")
    assert colour_class is not None
    hue = LABEL_HUES_UNDER_THE_NIGHT_THEME[colour_class.group(0)]
    assert chip.evaluate("(element) => getComputedStyle(element).backgroundColor") == _as_computed(
        page, f"color-mix(in srgb, {hue} 24%, #1c2126)"
    )

    # The theme's look for plain buttons reaches mlem's buttons, and not the controls drawn as mlem's own.
    assert _computed(page, "#detail-done", "borderTopColor") == "rgb(255, 0, 0)"
    expect(page.locator("#detail-delete")).to_have_attribute("data-variant", "destructive")
    expect(page.locator("#add-form .btn.primary")).to_have_attribute("data-variant", "primary")
    for own in ("#list .task .check", "#list .task .label-chip", "#detail .label-x", "#add-label", "#kind-task", "#voice-status", "#open-settings"):
        expect(page.locator(own).first).to_have_attribute("data-part", "todo.control")
        assert _computed(page, own, "borderTopColor") != "rgb(255, 0, 0)", own
    assert errors.seen == []


def test_on_the_standard_theme_the_page_keeps_mlems_own_colours(page: Page, store: TodoStore) -> None:
    _add(store, "Water the plants")
    page.locator(".task", has_text="Water the plants").click()
    expect(page.locator("#detail-done")).to_be_visible()

    expect(page.locator("html")).not_to_have_attribute("data-ui-theme", "night")
    assert page.locator("link[data-workspace-theme]").count() == 0
    assert _computed(page, "body", "backgroundColor") == "rgb(251, 248, 242)"
    assert _computed(page, "body", "color") == "rgb(42, 33, 24)"
    assert _computed(page, "#add-form .btn.primary", "backgroundColor") == "rgb(151, 99, 12)"
    assert _computed(page, ".task .pill", "backgroundColor") == "rgb(238, 233, 223)"


# -- the sticky notes board ----------------------------------------------------

LONG_NOTE = (
    "Idea: a weekly review every Sunday evening, with the calendar open, going through every open loop, writing down "
    "what got done and what slipped, and then choosing the three things that matter most for the coming week."
)


def _no_two_overlap(store: TodoStore) -> bool:
    spots = [(note.x, note.y) for note in store.list_notes()]
    return not any(overlaps(a, b) for index, a in enumerate(spots) for b in spots[index + 1 :])


def test_the_board_shows_the_notes_a_dragged_note_lands_clear_and_new_notes_are_written_in_place(
    page: Page, store: TodoStore
) -> None:
    gate = store.add_note("Gate code 4412", "typed", "You")
    sam = store.add_note("Call Sam", "typed", "You")
    store.add_note(LONG_NOTE, "typed", "You")

    page.locator("#tab-notes").click()

    expect(page).to_have_url(re.compile(r"\?view=notes$"))
    expect(page.locator("#add-form")).to_be_hidden()
    expect(page.locator(".sticky")).to_have_count(3)
    expect(page.locator(".sticky", has_text="Idea:").locator(".sticky-shorten")).to_be_visible()
    expect(page.locator(".sticky", has_text="Gate code").locator(".sticky-shorten")).to_be_hidden()

    # Dragged onto Call Sam, Gate code shows where it will land, and lands there: clear of every other note.
    start = page.locator(".sticky", has_text="Gate code").bounding_box()
    target = page.locator(".sticky", has_text="Call Sam").bounding_box()
    assert start is not None and target is not None
    page.mouse.move(start["x"] + 40, start["y"] + 40)
    page.mouse.down()
    page.mouse.move(start["x"] + 60, start["y"] + 50, steps=3)
    page.mouse.move(target["x"] + 50, target["y"] + 30, steps=6)
    expect(page.locator(".landing")).to_be_visible()
    page.mouse.up()
    expect(page.locator(".landing")).to_have_count(0)
    _until(page, "() => !document.querySelector('.sticky.dragging')")
    page.wait_for_timeout(300)
    moved = store.get_note(gate.id)
    assert (moved.x, moved.y) != (gate.x, gate.y)
    assert _no_two_overlap(store)
    assert store.get_note(sam.id) == sam

    # A double-click on the bare board opens a new note there, saved once something is written in it.
    page.mouse.dblclick(1100, 760)
    box = page.locator(".sticky.draft textarea")
    expect(box).to_be_focused()
    page.keyboard.type("Typed on the board")
    page.keyboard.press("Escape")
    expect(page.locator(".sticky", has_text="Typed on the board")).to_have_count(1)
    assert [note.text for note in store.list_notes()][-1] == "Typed on the board"
    assert _no_two_overlap(store)

    # A click opens a note to write in, and Escape keeps what was written.
    page.locator(".sticky", has_text="Call Sam").click()
    expect(page.locator(".sticky.editing textarea")).to_be_focused()
    page.keyboard.type(" about Friday")
    page.keyboard.press("Escape")
    expect(page.locator(".sticky", has_text="Call Sam about Friday")).to_have_count(1)
    assert store.get_note(sam.id).text == "Call Sam about Friday"

    # Deleting a note offers it back.
    page.locator(".sticky", has_text="Call Sam about Friday").hover()
    page.locator(".sticky", has_text="Call Sam about Friday").locator(".sticky-x").click()
    expect(page.locator(".sticky", has_text="Call Sam")).to_have_count(0)
    page.locator("#toast-undo").click()
    expect(page.locator(".sticky", has_text="Call Sam about Friday")).to_have_count(1)
    assert len(store.list_notes()) == 4


NOTE_COLORS = ["yellow", "orange", "red", "pink", "purple", "blue", "green", "grey"]


def _saving_a_note(page: Page):  # noqa: ANN202 - Playwright's own context manager type
    return page.expect_response(lambda response: response.request.method in ("PATCH", "POST") and "/api/notes" in response.url)


def test_a_note_is_coloured_from_the_palette_in_its_foot_and_a_new_note_takes_the_last_colour_picked(
    page: Page, store: TodoStore
) -> None:
    gate = store.add_note("Gate code 4412", "typed", "You")
    store.add_note("Call mum", "typed", "You", color="pink")

    page.locator("#tab-notes").click()

    note = page.locator(".sticky", has_text="Gate code")
    expect(note).to_have_attribute("data-note-color", "yellow")
    expect(page.locator(".sticky", has_text="Call mum")).to_have_attribute("data-note-color", "pink")
    assert _computed(page, '.sticky[data-note-color="yellow"]', "backgroundColor") == "rgb(251, 232, 180)"
    assert _computed(page, '.sticky[data-note-color="pink"]', "backgroundColor") == "rgb(249, 208, 226)"

    # The dot in its foot opens the palette there, the note's colour marked; Escape puts the foot back.
    note.hover()
    note.locator(".sticky-color").click()
    swatches = note.locator(".sticky-palette .sticky-swatch")
    assert swatches.evaluate_all("(els) => els.map((el) => [el.dataset.noteColor, el.getAttribute('aria-pressed')])") == [
        [color, str(color == "yellow").lower()] for color in NOTE_COLORS
    ]
    page.keyboard.press("Escape")
    expect(note.locator(".sticky-palette")).to_have_count(0)
    expect(note.locator(".sticky-meta")).to_be_visible()

    # A colour picked is the note's at once, and kept.
    note.hover()
    note.locator(".sticky-color").click()
    with _saving_a_note(page):
        note.locator('.sticky-swatch[data-note-color="green"]').click()
    expect(note).to_have_attribute("data-note-color", "green")
    expect(note.locator(".sticky-palette")).to_have_count(0)
    assert store.get_note(gate.id).color == "green"

    # A press elsewhere closes an open palette without changing anything.
    note.hover()
    note.locator(".sticky-color").click()
    page.mouse.click(1200, 780)
    expect(note.locator(".sticky-palette")).to_have_count(0)
    assert store.get_note(gate.id).color == "green"

    # A new note is written in the colour picked last, and saved in it.
    page.locator("#note-add").click()
    expect(page.locator(".sticky.draft")).to_have_attribute("data-note-color", "green")
    page.keyboard.type("Water the plants")
    page.keyboard.press("Escape")
    expect(page.locator(".sticky", has_text="Water the plants")).to_have_attribute("data-note-color", "green")
    assert [(saved.text, saved.color) for saved in store.list_notes()] == [
        ("Gate code 4412", "green"),
        ("Call mum", "pink"),
        ("Water the plants", "green"),
    ]


def test_opening_an_item_shows_its_details_at_once_then_whatever_changed_since(page: Page, store: TodoStore) -> None:
    dentist = _add(store, "Book the dentist", for_agents=False)
    passport = _add(store, "Renew the passport", for_agents=False)
    expect(page.locator(f"#task-{passport}")).to_be_visible()
    # The page fetches the details of the items in the list ahead, in the background.
    _until(page, f"() => detailCopies.has({dentist}) && detailCopies.has({passport})")

    # Over a slow connection (its details held), the item opens at once from the page's copy.
    held: list[Route] = []
    page.route(f"**/api/tasks/{passport}", lambda route: held.append(route) if route.request.method == "GET" else route.continue_())
    store.comment(passport, ADA, "The office opens at nine.")
    page.locator(f"#task-{passport}").click()
    expect(page.locator("#detail-title")).to_have_text("Renew the passport")
    expect(page.locator(f"#task-{passport}")).to_have_class(re.compile(r"\bselected\b"))
    assert held
    expect(page.locator("#detail")).not_to_contain_text("The office opens at nine.")
    # The fresh details come, with what changed since the copy was kept.
    for route in held:
        route.continue_()
    page.unroute(f"**/api/tasks/{passport}")
    expect(page.locator("#detail")).to_contain_text("The office opens at nine.")

    # Back to the first item, at once too.
    page.locator(f"#task-{dentist}").click()
    expect(page.locator("#detail-title")).to_have_text("Book the dentist")


def test_a_new_note_stays_on_the_board_as_written_while_it_is_saved(page: Page, store: TodoStore) -> None:
    store.add_note("Gate code 4412", "typed", "You")
    held: list[Route] = []
    page.route("**/api/notes", lambda route: held.append(route) if route.request.method == "POST" else route.continue_())
    page.locator("#tab-notes").click()
    expect(page.locator(".sticky[data-id]")).to_have_count(1)

    page.locator("#note-add").click()
    page.keyboard.type("Water the plants")
    page.keyboard.press("Escape")

    # The save is held: the note shows as written (no longer open to write in) and does not blink out meanwhile.
    _until(page, "() => !document.querySelector('.sticky.draft')")
    assert len(held) == 1
    expect(page.locator(".sticky", has_text="Water the plants")).to_be_visible()
    expect(page.locator(".sticky textarea")).to_have_count(0)
    held[0].continue_()
    # Saved, it is the one note it was, now the board's.
    expect(page.locator(".sticky[data-id]", has_text="Water the plants")).to_have_count(1)
    expect(page.locator(".sticky", has_text="Water the plants")).to_have_count(1)
    assert [note.text for note in store.list_notes()] == ["Gate code 4412", "Water the plants"]


def _ringed(page: Page, selector: str) -> list[str]:
    return page.locator(f"{selector}[aria-pressed='true']").evaluate_all("(els) => els.map((el) => el.dataset.noteColor)")


def test_the_palette_on_the_boards_left_edge_colours_new_notes_and_the_note_being_written(
    page: Page, store: TodoStore
) -> None:
    gate = store.add_note("Gate code 4412", "typed", "You")
    # Notes open to write in on Stickies itself (the owner's own setting).
    page.evaluate("() => fetch('/api/settings', {method: 'PATCH', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({notes_on_whiteboard: false})})")

    page.locator("#tab-notes").click()

    palette = "#note-palette .sticky-swatch"
    expect(page.locator(palette)).to_have_count(8)
    assert _ringed(page, palette) == ["yellow"]
    page.locator(f"{palette}[data-note-color='purple']").click()
    assert _ringed(page, palette) == ["purple"]
    assert store.get_note(gate.id).color == "yellow"

    # A new note starts purple; a pick while it is written changes it, and the typing carries on in it.
    page.locator("#note-add").click()
    expect(page.locator(".sticky.draft")).to_have_attribute("data-note-color", "purple")
    page.keyboard.type("Water ")
    page.locator(f"{palette}[data-note-color='blue']").click()
    expect(page.locator(".sticky.draft")).to_have_attribute("data-note-color", "blue")
    expect(page.locator(".sticky.draft textarea")).to_be_focused()
    page.keyboard.type("the plants")
    page.keyboard.press("Escape")
    expect(page.locator(".sticky", has_text="Water the plants")).to_have_attribute("data-note-color", "blue")

    # A note being written takes the colour picked, and keeps being written.
    page.locator(".sticky", has_text="Gate code").click()
    expect(page.locator(".sticky.editing textarea")).to_be_focused()
    with _saving_a_note(page):
        page.locator(f"{palette}[data-note-color='orange']").click()
    # (Its words are in the box while it is written, so it is found by its id.)
    expect(page.locator(f".sticky[data-id='{gate.id}']")).to_have_attribute("data-note-color", "orange")
    expect(page.locator(".sticky.editing textarea")).to_be_focused()
    page.keyboard.press("Escape")
    assert [(saved.text, saved.color) for saved in store.list_notes()] == [("Gate code 4412", "orange"), ("Water the plants", "blue")]
    assert _ringed(page, palette) == ["orange"]

    # The in-note palette sits centred in its note.
    note = page.locator(".sticky", has_text="Gate code")
    note.hover()
    note.locator(".sticky-color").click()
    left, right = note.evaluate(
        """(el) => {
            const box = el.getBoundingClientRect();
            const dots = [...el.querySelectorAll('.sticky-palette .sticky-swatch')].map((dot) => dot.getBoundingClientRect());
            return [dots[0].left - box.left, box.right - dots[dots.length - 1].right];
        }"""
    )
    assert abs(left - right) < 1 and left >= 12


def test_under_a_workspace_theme_a_notes_colour_is_a_tint_of_its_hue(
    context: BrowserContext, origin: str, errors: PageErrors, store: TodoStore
) -> None:
    store.add_note("Gate code 4412", "typed", "You")
    store.add_note("Call mum", "typed", "You", color="blue")
    page = _wearing_the_night_theme(context, origin, errors)

    page.locator("#tab-notes").click()

    expect(page.locator(".sticky")).to_have_count(2)
    assert _computed(page, '.sticky[data-note-color="yellow"]', "backgroundColor") == _as_computed(
        page, "color-mix(in srgb, #e3bc72 30%, #1c2126)"
    )
    assert _computed(page, '.sticky[data-note-color="blue"]', "backgroundColor") == _as_computed(
        page, "color-mix(in srgb, #4a85c4 30%, #1c2126)"
    )
    assert _computed(page, '.sticky[data-note-color="blue"] .sticky-text', "color") == "rgb(224, 228, 232)"
    assert errors.seen == []


def test_the_board_zooms_with_its_buttons_and_a_pinch_and_moves_as_the_whiteboard_does(page: Page, store: TodoStore) -> None:
    for number in range(9):
        store.add_note(f"Note {number}", "typed", "You")
    expect(page.locator(".tabs [data-view]")).to_have_text(["Tasks", "Stickies", "Whiteboard"])
    # This app offers no whiteboard, so there is no Whiteboard tab.
    expect(page.locator("#tab-whiteboard")).to_be_hidden()
    page.locator("#tab-notes").click()
    expect(page.locator(".sticky")).to_have_count(9)
    level = page.locator("#zoom-level")
    expect(level).to_have_text("100%")
    # A plain board, the notes in mlem's handwriting, and no Show all (the switch between boards took its place).
    expect(page.locator("#zoom-fit")).to_have_count(0)
    assert page.locator("#board").evaluate("board => getComputedStyle(board).backgroundImage") == "none"
    assert page.evaluate("""async () => {
        await document.fonts.ready;
        const text = getComputedStyle(document.querySelector(".sticky-text"));
        return [text.fontFamily.startsWith('"mlem hand"'), text.fontWeight, document.fonts.check('700 15px "mlem hand"')];
    }""") == [True, "700", True]

    page.locator("#zoom-in").click()
    expect(level).to_have_text("125%")
    page.locator("#zoom-level").click()
    expect(level).to_have_text("100%")
    page.mouse.move(640, 500)
    page.keyboard.down("Control")
    page.mouse.wheel(0, 300)
    page.keyboard.up("Control")
    expect(level).not_to_have_text("100%")

    # As on the whiteboard, the right button moves the board, from a note too, and opens no menu there; so does the
    # middle one. The left one moves only notes: dragged on the bare board, it leaves the board where it is.
    note = page.locator(".sticky", has_text="Note 4")
    spots = [(stored.x, stored.y) for stored in store.list_notes()]

    def drag(start: tuple[float, float], by: tuple[int, int], button: Literal["left", "middle", "right"]) -> tuple[int, int]:
        before = note.bounding_box()
        assert before is not None
        page.mouse.move(*start)
        page.mouse.down(button=button)
        page.mouse.move(start[0] + by[0], start[1] + by[1], steps=5)
        page.mouse.up(button=button)
        after = note.bounding_box()
        assert after is not None
        return round(after["x"] - before["x"]), round(after["y"] - before["y"])

    on_note = note.bounding_box()
    assert on_note is not None
    assert drag((on_note["x"] + 30, on_note["y"] + 30), (60, 40), "right") == (60, 40)
    assert drag((8, 300), (50, 20), "middle") == (50, 20)
    assert drag((8, 300), (120, 80), "left") == (0, 0)
    page.wait_for_timeout(300)
    assert [(stored.x, stored.y) for stored in store.list_notes()] == spots
    # Whether the right-click was marked handled before the workspace's element menu (on the document) sees it.
    assert page.evaluate("""() => ["#board .sticky", "#board", "#zoom-in"].map((selector) => {
        let isHandled = null;
        const look = (event) => { isHandled = event.defaultPrevented; };
        document.body.addEventListener("contextmenu", look);
        document.querySelector(selector).dispatchEvent(new MouseEvent("contextmenu", { bubbles: true, cancelable: true }));
        document.body.removeEventListener("contextmenu", look);
        return isHandled;
    })""") == [True, True, False]


# Stands in for tldraw's whiteboard (built from frontend/): draws the notes' words, and keeps what it was asked.
STUB_WHITEBOARD = """
window.mlemTldrawBoard = {
  mount(host, options) {
    window.stubMounts = (window.stubMounts || 0) + 1;
    window.stubViews = [...(window.stubViews || []), options.view];
    window.stubBoards = [...(window.stubBoards || []), options.taskId ?? null];
    const drawn = document.createElement("div");
    drawn.className = "stub-whiteboard";
    host.append(drawn);
    return {
      ready: Promise.resolve(),
      setNotes(notes) { drawn.textContent = "whiteboard: " + notes.map((note) => note.text).join(", "); },
      refreshDrawing() { return Promise.resolve(); },
      showNote() {},
      editNote(id) { window.stubEdits = [...(window.stubEdits || []), id]; },
      camera() { return { x: 10, y: 20, z: 0.5 }; },
      setCamera(view) { window.stubCameras = [...(window.stubCameras || []), view]; },
      setShown(isShown) { window.stubShown = isShown; },
      setNotesShown(isShown) { window.stubNotesShown = isShown; },
      unmount() { window.stubUnmounts = (window.stubUnmounts || 0) + 1; drawn.remove(); },
    };
  },
};
"""


def _offer_the_stub_whiteboard(page: Page, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The app offers the whiteboard, drawn by the stand-in; the page, already open, reads that afresh."""
    (tmp_path / "board.js").write_text(STUB_WHITEBOARD)
    (tmp_path / "board.css").write_text("")
    monkeypatch.setattr(runner, "IS_TLDRAW_DEV", True)
    monkeypatch.setattr(runner, "TLDRAW_DEV_BUILD_DIR", tmp_path)
    page.reload()
    expect(page.locator("#tab-whiteboard")).to_be_visible()


def test_the_tabs_go_between_the_tasks_the_sticky_notes_and_the_whiteboard_on_the_same_stretch(
    page: Page, store: TodoStore, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, agent_access: FakeAgentAccess
) -> None:
    # Settings opens on its Agents section, which lists the keys.
    agent_access.answer("list", {"agents": []})
    gate = store.add_note("Gate code 4412", "typed", "You")
    _offer_the_stub_whiteboard(page, monkeypatch, tmp_path)
    tabs = page.locator(".tabs [data-view]")
    expect(tabs).to_have_text(["Tasks", "Stickies", "Whiteboard"])

    # The whiteboard, in place of the tasks.
    page.locator("#tab-whiteboard").click()
    expect(page.locator(".stub-whiteboard")).to_have_text("whiteboard: Gate code 4412")
    expect(page.locator("#tab-whiteboard")).to_have_attribute("aria-selected", "true")
    expect(page.locator("#zoom-in")).to_be_hidden()
    expect(page.locator(".sticky", has_text="Gate code 4412")).to_be_hidden()
    expect(page.locator("#board-head")).to_be_hidden()
    assert "view=whiteboard" in page.url

    # Stickies shows mlem's own board, on the stretch the whiteboard showed; the whiteboard stays loaded behind it,
    # out of sight and off the keyboard.
    page.locator("#tab-notes").click()
    expect(page.locator(".sticky", has_text="Gate code 4412")).to_be_visible()
    expect(page.locator(".stub-whiteboard")).to_be_hidden()
    expect(page.locator("#zoom-level")).to_have_text("50%")
    assert page.evaluate("[window.stubMounts, window.stubUnmounts, window.stubShown]") == [1, None, False]

    # Back on the whiteboard at once: the same one, set to the stretch mlem's own board showed before it is uncovered.
    page.locator("#tab-whiteboard").click()
    expect(page.locator(".stub-whiteboard")).to_be_visible()
    expect(page.locator("#board-loading")).to_be_hidden()
    assert page.evaluate("[window.stubMounts, window.stubCameras, window.stubShown]") == [1, [{"x": 10, "y": 20, "z": 0.5}], True]

    # The tab is in the page's address: Stickies opens again on a reload, the whiteboard loading behind it.
    page.locator("#tab-notes").click()
    page.reload()
    expect(page.locator(".sticky", has_text="Gate code 4412")).to_be_visible()
    expect(page.locator("#tab-notes")).to_have_attribute("aria-selected", "true")
    _until(page, "() => window.stubMounts === 1 && window.stubShown === false")
    expect(page.locator(".stub-whiteboard")).to_be_hidden()
    assert page.evaluate("[window.stubViews, window.stubBoards]") == [[{"x": 10, "y": 20, "z": 0.5}], [None]]

    # A click on a note opens it to write in on the whiteboard, which shows the same stretch of the board.
    page.locator(".sticky", has_text="Gate code 4412").click()
    expect(page.locator(".stub-whiteboard")).to_be_visible()
    expect(page.locator("#tab-whiteboard")).to_have_attribute("aria-selected", "true")
    assert page.evaluate("[window.stubEdits, window.stubCameras.at(-1), window.stubMounts]") == [[gate.id], {"x": 10, "y": 20, "z": 0.5}, 1]

    # The owner keeps the whiteboard to what is drawn on it: the notes go from it, and a note is written in place on
    # Stickies instead.
    page.click("#project-chip")
    page.locator(".project-card", has_text="home").locator(".project-settings").click()
    page.locator("#settings-nav button", has_text="Stickies & Whiteboard").click()
    page.click("#project-setting-notes-on-whiteboard")
    expect(page.locator("#project-setting-notes-on-whiteboard")).to_have_attribute("aria-checked", "false")
    assert store.settings().notes_on_whiteboard is False
    _until(page, "() => window.stubNotesShown === false")
    page.keyboard.press("Escape")
    page.locator("#tab-notes").click()
    page.locator(".sticky", has_text="Gate code 4412").click()
    expect(page.locator(".sticky.editing .sticky-box")).to_be_focused()
    expect(page.locator("#tab-notes")).to_have_attribute("aria-selected", "true")
    assert page.evaluate("window.stubEdits") == [gate.id]


def test_a_task_gets_a_board_of_its_own_from_its_details_or_a_right_click_and_goes_back_to_the_task(
    page: Page, store: TodoStore, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    garden = store.create_task("Plan the garden", "", False, "typed", "You", board="both")
    store.add_note("Gate code 4412", "typed", "You")
    store.add_note("Tomatoes by the fence", "typed", "You", task_id=garden.id)
    bank = _add(store, "Call the bank")
    _offer_the_stub_whiteboard(page, monkeypatch, tmp_path)

    page.locator(".task", has_text="Plan the garden").click()
    expect(page.locator("#detail-board .btn")).to_have_text(["Open board", "Open stickies"])

    # Its sticky notes, in place of the tasks: only its own, with the way back and the switch to its whiteboard. The
    # tabs say what is on screen.
    page.click("#detail-open-stickies")
    expect(page.locator("#board-title")).to_have_text("Plan the garden")
    expect(page.locator(".sticky .sticky-text")).to_have_text(["Tomatoes by the fence"])
    expect(page.locator("#board-switch")).to_be_visible()
    expect(page.locator("#tab-notes")).to_have_attribute("aria-selected", "true")
    expect(page.locator("#tab-tasks")).to_have_attribute("aria-selected", "false")
    page.locator("#board").dblclick(position={"x": 700, "y": 500})
    page.keyboard.type("Beans by the shed")
    page.locator("#board").click(position={"x": 100, "y": 600})
    expect(page.locator(".sticky .sticky-text")).to_have_text(["Tomatoes by the fence", "Beans by the shed"])
    assert [note.text for note in store.list_notes(garden.id)] == ["Tomatoes by the fence", "Beans by the shed"]

    # Its whiteboard, a board of its own.
    page.locator("#board-switch [data-board=whiteboard]").click()
    expect(page.locator(".stub-whiteboard")).to_have_text("whiteboard: Tomatoes by the fence, Beans by the shed")
    expect(page.locator("#tab-whiteboard")).to_have_attribute("aria-selected", "true")
    assert page.evaluate("window.stubBoards") == [garden.id]

    # Back to the task, its whiteboard let go.
    page.click("#board-back")
    expect(page.locator("#detail-title")).to_have_text("Plan the garden")
    expect(page.locator("#tab-tasks")).to_have_attribute("aria-selected", "true")
    expect(page.locator("#board")).to_be_hidden()
    assert page.evaluate("window.stubUnmounts") == 1

    # A right-click on a task without one offers it stickies or a board, each on its own, and opens what it adds.
    page.locator(".task", has_text="Call the bank").click(button="right")
    expect(page.locator("#menu .menu-item")).to_have_text(
        ["Add stickies", "Add a board", "Settings", "Copy link", "Pin to the top", "Mark done", "Delete"]
    )
    page.locator("#menu .menu-item", has_text="Add stickies").click()
    expect(page.locator("#board-title")).to_have_text("Call the bank")
    expect(page.locator("#board-empty")).to_have_text("No sticky notes on this board yet. Add one, or double-click the board.")
    expect(page.locator("#board-switch")).to_be_hidden()
    assert store.get_task(bank).board == "stickies"

    # In its details, + Stickies is gone and + Board is left; a board added beside its stickies opens.
    page.click("#board-back")
    expect(page.locator("#detail-board .btn")).to_have_text(["Open stickies", "+ Board"])
    page.click("#detail-add-whiteboard")
    expect(page.locator(".stub-whiteboard").last).to_be_visible()
    expect(page.locator("#tab-whiteboard")).to_have_attribute("aria-selected", "true")
    assert store.get_task(bank).board == "both"
    page.click("#board-back")
    expect(page.locator("#detail-board .btn")).to_have_text(["Open board", "Open stickies"])

    # The shared board is as it was.
    page.locator("#tab-notes").click()
    expect(page.locator(".sticky .sticky-text")).to_have_text(["Gate code 4412"])
    expect(page.locator("#board-head")).to_be_hidden()


def test_pinned_tasks_and_lists_sit_at_the_top_of_the_list(page: Page, store: TodoStore, clock: FakeClock) -> None:
    _add(store, "Water the plants")
    bank = _add(store, "Call the bank")
    pinned_rows = page.locator('.section-head[data-section="pinned"] ~ .task')

    page.locator(".task", has_text="Call the bank").click()
    page.click("#detail-pin")
    expect(page.locator(".section-head").first).to_have_text("Pinned(1)")
    expect(page.locator("#detail-pin")).to_have_attribute("aria-pressed", "true")

    clock.advance(timedelta(minutes=1))
    page.locator(".task", has_text="Water the plants").click(button="right")
    page.locator("#menu .menu-item", has_text="Pin to the top").click()
    expect(page.locator(".section-head").first).to_have_text("Pinned(2)")
    expect(pinned_rows.locator(".task-title").first).to_have_text("Call the bank")
    expect(page.locator('.section-head[data-section="open"]')).to_have_text("Open(0)")

    # Done, it stays pinned until unpinned.
    page.locator(".task", has_text="Call the bank").click()
    page.click("#detail-done")
    expect(page.locator(".task.done", has_text="Call the bank")).to_be_visible()
    expect(page.locator(".section-head").first).to_have_text("Pinned(2)")
    page.click("#detail-pin")
    expect(page.locator(".section-head").first).to_have_text("Pinned(1)")
    assert store.get_task(bank).pinned_at is None


def test_a_long_note_is_shortened_by_claude_its_first_words_a_click_away(
    page: Page, store: TodoStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runner, "shorten_note", lambda text: "Sunday review: pick 3 priorities")
    store.add_note(LONG_NOTE, "typed", "You")
    page.locator("#tab-notes").click()

    page.locator(".sticky-shorten").click()

    note = page.locator(".sticky", has_text="Sunday review: pick 3 priorities")
    expect(note).to_have_count(1)
    expect(note.locator(".sticky-shorten")).to_be_hidden()
    note.locator("button", has_text="Original").click()
    expect(page.locator("#note-original-text")).to_have_text(LONG_NOTE)
    page.locator("#restore-note").click()
    expect(page.locator(".sticky", has_text="Idea: a weekly review")).to_have_count(1)
    assert store.list_notes()[0].text == LONG_NOTE


def test_a_spoken_sticky_note_opens_the_voice_note_it_came_from(page: Page, store: TodoStore) -> None:
    voice, _ = store.add_voice_note(text="Sticky note: the gate code is 4412.", device="Mac", heard_at=None, submitted_by="mlem", raw={})
    store.record_split(
        voice.id, "split", "", [SplitTask(title="The gate code is 4412", said="Sticky note: the gate code is 4412", notes="", is_sticky_note=True)], "Voice on Mac"
    )
    page.locator("#tab-notes").click()

    page.locator(".sticky", has_text="The gate code is 4412").locator(".sticky-link").click()

    expect(page.locator("#voice-note-body .said")).to_have_text("“Sticky note: the gate code is 4412.”")
    expect(page.locator("#voice-note-body .note-outcome")).to_have_text("Became 1 sticky note.")
    expect(page.locator("#voice-note-body .note-tasks a")).to_have_text(["The gate code is 4412"])


def test_on_a_phone_the_tabs_sit_under_the_header_and_the_board_opens_readable(
    phone_context: BrowserContext, origin: str, errors: PageErrors, store: TodoStore
) -> None:
    for number in range(8):
        store.add_note(f"Note {number}", "typed", "You")
    page = _open(phone_context, origin, errors)

    page.locator("#tab-notes").tap()

    expect(page.locator("#open-settings")).to_be_in_viewport()
    expect(page.locator("#tab-notes")).to_be_in_viewport()
    expect(page.locator(".sticky", has_text="Note 0")).to_be_in_viewport()
    assert int(page.locator("#zoom-level").inner_text().rstrip("%")) >= 70
    assert errors.seen == []


def test_a_tasks_own_settings_close_its_board_to_agents_and_remove_it_for_good(
    page: Page, store: TodoStore, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    garden = store.create_task("Plan the garden", "", False, "typed", "You", board="both")
    store.add_note("Tomatoes by the fence", "typed", "You", task_id=garden.id)
    questions: list[str] = []

    def accept(dialog: Dialog) -> None:
        questions.append(dialog.message)
        dialog.accept()

    page.on("dialog", accept)
    _offer_the_stub_whiteboard(page, monkeypatch, tmp_path)
    page.locator(".task", has_text="Plan the garden").click()

    # The gear beside its name opens its own settings.
    page.click("#detail-settings")
    dialog = page.locator("#settings")
    expect(dialog.locator("#settings-title")).to_have_text("Settings for “Plan the garden”")
    expect(dialog.locator("#settings-nav button")).to_have_text(["Agents", "Board & Stickies", "Danger zone"])
    expect(dialog.locator(".switch")).to_have_count(3)
    # What does not apply is left out, not written as "null".
    expect(dialog.locator("#settings-section")).not_to_contain_text("null")
    assert dialog.locator(".switch").evaluate_all("(switches) => switches.map((one) => one.getAttribute('aria-checked'))") == [
        "false", "true", "true",
    ]
    page.click("#task-setting-agents-on-whiteboard")
    expect(page.locator("#task-setting-agents-on-whiteboard")).to_have_attribute("aria-checked", "false")
    page.click("#task-setting-for-agents")
    expect(page.locator("#task-setting-for-agents")).to_have_attribute("aria-checked", "true")
    task = store.get_task(garden.id)
    assert (task.for_agents, task.agents_on_whiteboard, task.agents_on_stickies) == (True, False, True)
    expect(page.locator("#detail-for-agents")).to_have_attribute("aria-checked", "true")

    # Its board can keep to what is drawn on it.
    dialog.locator("#settings-nav button", has_text="Board & Stickies").click()
    page.click("#task-setting-notes-on-whiteboard")
    expect(page.locator("#task-setting-notes-on-whiteboard")).to_have_attribute("aria-checked", "false")
    assert store.get_task(garden.id).notes_on_whiteboard is False

    # The danger zone removes its stickies for good, after saying so.
    dialog.locator("#settings-nav button", has_text="Danger zone").click()
    page.click("#task-remove-stickies")
    expect(page.locator("#task-remove-stickies")).to_have_count(0)
    assert "cannot be undone" in questions[-1]
    assert (store.get_task(garden.id).board, store.list_notes(garden.id)) == ("whiteboard", [])
    page.keyboard.press("Escape")
    expect(page.locator("#detail-board .btn")).to_have_text(["Open board", "+ Stickies"])

    # Deleting it says its board goes too.
    page.click("#detail-delete")
    expect(page.locator(".task", has_text="Plan the garden")).to_have_count(0)
    assert "It has its board: everything on it is deleted too. This cannot be undone." in questions[-1]


def test_a_projects_board_can_be_closed_to_agents_from_its_settings(page: Page, store: TodoStore) -> None:
    page.click("#project-chip")
    page.locator(".project-card", has_text="home").locator(".project-settings").click()
    expect(page.locator("#settings-title")).to_have_text("Settings for the project “home”")
    expect(page.locator("#settings-nav button")).to_have_text(["Project page", "Agents", "Stickies & Whiteboard", "Danger zone"])
    switches = page.locator("#settings-section .switch")
    expect(switches).to_have_count(5)
    assert switches.evaluate_all("(switches) => switches.map((one) => one.getAttribute('aria-checked'))") == ["true"] * 5

    page.click("#project-setting-stickies")
    expect(page.locator("#project-setting-stickies")).to_have_attribute("aria-checked", "false")
    page.click("#project-setting-whiteboard")
    expect(page.locator("#project-setting-whiteboard")).to_have_attribute("aria-checked", "false")

    settings = store.settings()
    assert (settings.agents_on_stickies, settings.agents_on_whiteboard, settings.notes_on_whiteboard) == (False, False, True)


# -- projects --------------------------------------------------------------------


def _settled(page: Page, check: Callable[[], bool]) -> None:
    """Wait for what the page asked the app to do to land in the store."""
    for _ in range(100):
        if check():
            return
        page.wait_for_timeout(50)
    assert check()


def test_projects_are_made_dressed_switched_between_and_added_to_from_the_add_box(
    page: Page, store: TodoStore, agent_access: FakeAgentAccess
) -> None:
    agent_access.answer("list", {"agents": []})
    _add(store, "Book the dentist", for_agents=False)
    expect(page.locator("#project-chip .project-name")).to_have_text("home")
    expect(page.locator("#add-project .project-name")).to_have_text("home")

    # The projects page: the default project is marked and cannot be deleted; a new project is made and dressed.
    page.click("#project-chip")
    dialog = page.locator("#projects")
    expect(dialog).to_have_class("overlay show")
    home_card = dialog.locator(".project-card", has_text="home")
    expect(home_card.locator(".default-badge")).to_have_text("Default")
    expect(home_card.locator(".current-badge")).to_have_text("Showing")
    expect(home_card.locator(".project-delete")).to_have_count(0)
    expect(home_card.locator(".project-counts")).to_have_text("1 open task")
    page.fill("#new-project-name", "Japan")
    page.press("#new-project-name", "Enter")
    # A new project opens its Appearance window over the projects page; a colour or icon is saved as it is picked, and
    # the window shows the project as it now looks. Escape closes the window alone.
    japan_card = dialog.locator(".project-card", has_text="Japan")
    appearance = page.locator("#appearance")
    expect(appearance).to_have_class("overlay show")
    expect(appearance.locator(".appearance-name")).to_have_text("Japan")
    appearance.locator(".color-dots .sticky-swatch[data-note-color='red']").click()
    expect(appearance.locator(".color-dots .sticky-swatch[aria-pressed='true']")).to_have_attribute("data-note-color", "red")
    appearance.locator(".icon-pick[data-icon='plane']").click()
    expect(appearance.locator(".icon-pick.on")).to_have_attribute("data-icon", "plane")
    expect(appearance.locator(".appearance-preview .project-glyph")).to_have_attribute("data-note-color", "red")
    page.keyboard.press("Escape")
    expect(appearance).to_have_class("overlay")
    expect(dialog).to_have_class("overlay show")
    expect(japan_card.locator(".project-glyph")).to_have_attribute("data-note-color", "red")
    japan_card.locator(".project-look-toggle", has_text="Appearance").click()
    expect(appearance).to_have_class("overlay show")
    page.click("#close-appearance")
    expect(appearance).to_have_class("overlay")
    japan_card.locator(".project-labels .label-input").fill("travel")
    japan_card.locator(".project-labels .label-input").press("Enter")
    expect(japan_card.locator(".project-labels .label-chip")).to_have_text(["travel×"])
    (japan,) = [project for project in store.list_projects() if not project.is_default]
    assert (japan.name, japan.color, japan.icon, japan.labels) == ("Japan", "red", "plane", ["travel"])
    expect(japan_card.locator(".project-delete")).to_have_count(1)

    # Switching shows Japan's (empty) list, says so, and remembers it in the address; the task open in home leaves the
    # details with it.
    expect(page.locator("#detail-title")).to_have_text("Book the dentist")
    japan_card.locator(".project-switch").click()
    expect(page.locator("#detail-title")).to_have_count(0)
    expect(page.locator("#detail .detail-empty")).to_have_text("Your list is empty. Add a task above.")
    expect(dialog).to_have_class("overlay")
    expect(page.locator("#project-chip .project-name")).to_have_text("Japan")
    expect(page.locator("#toast")).to_have_text("Now in Japan")
    expect(page).to_have_url(re.compile(rf"\?project={japan.id}$"))
    expect(page.locator(".task")).to_have_count(0)
    expect(page.locator("#add-project .project-name")).to_have_text("Japan")
    # The cue is only to be read: it fades two seconds on.
    expect(page.locator("#toast")).to_be_hidden(timeout=3000)

    # What is typed lands in the project showing, unless the add box's dropdown names another.
    page.fill("#add-input", "Buy a JR pass")
    page.press("#add-input", "Enter")
    expect(page.locator(".task .task-title")).to_have_text(["Buy a JR pass"])
    assert store.get_task(store.list_tasks(project_id=japan.id)[0].id).project_name == "Japan"
    # The dropdown's box narrows the projects to those whose name, short code or label holds what is typed; Enter picks.
    page.click("#add-project")
    expect(page.locator("#menu .picker-name")).to_have_text(["home", "Japan"])
    expect(page.locator("#menu .picker-option.on .picker-note")).to_have_text("showing")
    expect(page.locator("#menu .picker-find")).to_be_focused()
    page.keyboard.type("trav")
    expect(page.locator("#menu .picker-name")).to_have_text(["Japan"])
    page.locator("#menu .picker-find").fill("zzz")
    expect(page.locator("#menu .picker-empty")).to_have_text("No project matches “zzz”")
    page.keyboard.press("Escape")
    expect(page.locator("#menu")).to_have_count(0)
    page.click("#add-project")
    page.keyboard.type("HOM")
    page.keyboard.press("Enter")
    expect(page.locator("#menu")).to_have_count(0)
    expect(page.locator("#add-input")).to_be_focused()
    expect(page.locator("#add-project")).to_have_class(re.compile(r"\belsewhere\b"))
    page.fill("#add-input", "Buy milk")
    page.press("#add-input", "Enter")
    expect(page.locator("#toast")).to_have_text("Added “Buy milk” to homeGo there")
    expect(page.locator(".task .task-title")).to_have_text(["Buy a JR pass"])
    assert [task.title for task in store.list_tasks(project_id=store.default_project_id)] == ["Book the dentist", "Buy milk"]
    page.click("#toast-undo")
    expect(page.locator("#project-chip .project-name")).to_have_text("home")
    expect(page.locator("#detail-title")).to_have_text("Buy milk")

    # The page opens on the project last shown; a link to a task opens that task's project.
    page.reload()
    expect(page.locator("#project-chip .project-name")).to_have_text("home")
    jr = store.list_tasks(project_id=japan.id)[0]
    page.goto(page.url.split("?")[0] + f"?task={jr.id}")
    expect(page.locator("#project-chip .project-name")).to_have_text("Japan")
    expect(page.locator("#detail-title")).to_have_text("Buy a JR pass")
    # Back in home, one of home's tasks shows in the details, not Japan's.
    page.click("#project-chip")
    dialog.locator(".project-card", has_text="home").locator(".project-switch").click()
    expect(page.locator("#project-chip .project-name")).to_have_text("home")
    expect(page.locator("#detail-title")).to_have_text(re.compile(r"^(Book the dentist|Buy milk)$"))

    # Renaming the default project, from Settings.
    page.click("#open-settings")
    page.locator("#settings-nav button", has_text="Projects").click()
    rows = page.locator("#settings-projects li")
    expect(rows).to_have_count(2)
    expect(rows.first.locator(".default-badge")).to_have_text("Default")
    rows.first.locator(".project-rename").fill("Home base")
    rows.first.locator(".project-rename").press("Enter")
    expect(page.locator("#menu")).to_have_count(0)
    expect(rows.first.locator(".project-rename")).to_have_value("Home base")
    assert store.list_projects()[0].name == "Home base"


def test_a_projects_appearance_shows_each_pick_at_once_and_saves_them_in_order(
    page: Page, store: TodoStore, errors: PageErrors
) -> None:
    held: list[Route] = []
    page.click("#project-chip")
    page.locator(".project-card", has_text="home").locator(".project-look-toggle").click()
    appearance = page.locator("#appearance")
    expect(appearance).to_have_class("overlay show")
    page.route("**/api/projects/*", lambda route: held.append(route) if route.request.method == "PATCH" else route.continue_())

    # Two picks while the connection is slow: each shows at once, in the window, on the card and on the chip.
    appearance.locator(".icon-pick[data-icon='heart']").click()
    appearance.locator(".sticky-swatch[data-note-color='blue']").click()
    expect(appearance.locator(".icon-pick.on")).to_have_attribute("data-icon", "heart")
    expect(appearance.locator(".sticky-swatch[aria-pressed='true']")).to_have_attribute("data-note-color", "blue")
    expect(appearance.locator(".appearance-preview .project-glyph")).to_have_attribute("data-note-color", "blue")
    expect(page.locator(".project-card", has_text="home").locator(".project-glyph")).to_have_attribute("data-note-color", "blue")
    expect(page.locator("#project-chip .project-glyph")).to_have_attribute("data-note-color", "blue")
    # They are saved one after another: the colour is sent once the icon is saved, and neither flicks back meanwhile.
    page.wait_for_timeout(200)
    assert len(held) == 1
    assert (store.list_projects()[0].icon, store.list_projects()[0].color) == ("home", "yellow")
    held[0].continue_()
    expect(appearance.locator(".icon-pick.on")).to_have_attribute("data-icon", "heart")
    expect(appearance.locator(".sticky-swatch[aria-pressed='true']")).to_have_attribute("data-note-color", "blue")
    page.wait_for_timeout(200)
    assert len(held) == 2
    held[1].continue_()
    expect(appearance.locator(".sticky-swatch[aria-pressed='true']")).to_have_attribute("data-note-color", "blue")
    page.wait_for_timeout(200)
    assert (store.list_projects()[0].icon, store.list_projects()[0].color) == ("heart", "blue")

    # A pick the app cannot save goes back to what the app has, with a note of what went wrong.
    page.unroute("**/api/projects/*")
    page.route("**/api/projects/*", lambda route: route.fulfill(status=500, content_type="application/json", body="{}") if route.request.method == "PATCH" else route.continue_())
    appearance.locator(".icon-pick[data-icon='gift']").click()
    expect(appearance.locator(".icon-pick.on")).to_have_attribute("data-icon", "heart")
    expect(page.locator("#banner")).to_be_visible()
    assert store.list_projects()[0].icon == "heart"
    # The browser logs the refused request itself; that one is expected.
    assert errors.seen and all("status of 500" in error for error in errors.seen)
    errors.seen.clear()


def test_search_finds_things_across_projects_and_goes_to_them(page: Page, store: TodoStore) -> None:
    japan = store.create_project("Japan", "red", "plane", ["travel"])
    ryokan = store.create_task(title="Book the ryokan", notes="", for_agents=False, source="typed", added_by="You", project_id=japan.id)
    store.record_labels({ryokan.id: ["Travel"]})
    dentist = _add(store, "Book the dentist", for_agents=False)
    store.record_labels({dentist: ["Health"]})
    note = store.add_note("Ryokan near Kyoto", "typed", "You", project_id=japan.id)
    page.reload()
    expect(page.locator("#project-chip .project-name")).to_have_text("home")

    page.fill("#search-input", "ryo")
    hits = page.locator("#search-results .search-hit")
    expect(hits).to_have_count(2)
    expect(hits.locator(".hit-kind")).to_have_text(["Task", "Note"])
    expect(hits.locator(".hit-title")).to_have_text(["Book the ryokan", "Ryokan near Kyoto"])
    expect(hits.locator(".hit-project")).to_have_text(["Japan", "Japan"])
    expect(hits.first).to_have_class("search-hit active")
    page.fill("#search-input", "nothing like this")
    expect(page.locator("#search-results .search-empty")).to_have_text("Nothing found for “nothing like this”")

    # Enter on a task opens it in its project.
    page.fill("#search-input", "ryokan")
    expect(page.locator("#search-results .search-hit")).to_have_count(2)
    page.press("#search-input", "Enter")
    expect(page.locator("#project-chip .project-name")).to_have_text("Japan")
    expect(page.locator("#detail-title")).to_have_text("Book the ryokan")
    expect(page.locator("#search-input")).to_have_value("")
    expect(page.locator("#search-results")).to_be_hidden()

    # A label narrows the list to it; a project switches to it, with the cue.
    page.fill("#search-input", "heal")
    page.locator("#search-results .search-hit[data-kind='label']").click()
    expect(page.locator("#project-chip .project-name")).to_have_text("home")
    expect(page.locator("#label-bar .label-chip.active")).to_have_text("Health1")
    expect(page.locator(".task .task-title")).to_have_text(["Book the dentist"])
    page.fill("#search-input", "jap")
    page.locator("#search-results .search-hit[data-kind='project']").click()
    expect(page.locator("#project-chip .project-name")).to_have_text("Japan")
    expect(page.locator("#toast")).to_have_text("Now in Japan")
    expect(page.locator("#project-chip")).to_have_class(re.compile(r"\bcue\b"))

    # A sticky note is shown on its project's board.
    page.fill("#search-input", "kyoto")
    page.locator("#search-results .search-hit[data-kind='note']").click()
    expect(page.locator("#tab-notes")).to_have_attribute("aria-selected", "true")
    expect(page.locator(f".sticky[data-id='{note.id}']")).to_be_visible()
    expect(page.locator(".sticky[data-id]")).to_have_count(1)


def test_deleting_or_purging_a_project_warns_about_what_is_inside_and_never_deletes_the_default(page: Page, store: TodoStore) -> None:
    japan = store.create_project("Japan")
    store.create_task(title="Book the ryokan", notes="", for_agents=False, source="typed", added_by="You", project_id=japan.id)
    store.create_list("Packing", "", ["Socks"], False, "typed", "You", project_id=japan.id)
    store.add_note("Onsen", "typed", "You", project_id=japan.id)
    questions: list[str] = []

    def answer(dialog: Dialog) -> None:
        questions.append(dialog.message)
        if "Purge" in dialog.message:
            dialog.dismiss()
        else:
            dialog.accept()

    page.on("dialog", answer)
    page.reload()

    # The default project's settings offer a purge but no delete, and say why.
    page.click("#project-chip")
    page.locator(".project-card", has_text="home").locator(".project-settings").click()
    page.locator("#settings-nav button", has_text="Danger zone").click()
    expect(page.locator("#project-purge")).to_be_visible()
    expect(page.locator("#project-delete")).to_have_count(0)
    expect(page.locator("#project-default-note")).to_contain_text("cannot be deleted")
    page.click("#close-settings")

    # Japan's danger zone says what is still open; a purge asks and, dismissed, changes nothing.
    page.click("#project-chip")
    page.locator(".project-card", has_text="Japan").locator(".project-settings").click()
    page.locator("#settings-nav button", has_text="Danger zone").click()
    expect(page.locator("#project-danger-open")).to_have_text("“Japan” still has 2 tasks not done and 1 list not done.")
    page.click("#project-purge")
    _settled(page, lambda: len(questions) == 1)
    assert "Purge “Japan”?" in questions[0] and "It still has 2 tasks not done and 1 list not done." in questions[0] and "cannot be undone" in questions[0]
    assert store.get_project(japan.id).tasks_total == 3

    # Deleting warns about everything inside, and takes it all; the page is back on the default project.
    page.click("#project-delete")
    _settled(page, lambda: len(questions) == 2)
    assert questions[1] == (
        "Delete the project “Japan”?\n\nIt still has 2 tasks not done, 1 list not done, 1 sticky note. All of it is deleted "
        "with the project.\n\nThis cannot be undone."
    )
    expect(page.locator("#settings")).to_have_class("overlay")
    expect(page.locator("#project-chip .project-name")).to_have_text("home")
    _settled(page, lambda: [project.name for project in store.list_projects()] == ["home"])
    assert store.list_tasks() == []


# -- dates -------------------------------------------------------------------------


def test_a_time_typed_with_a_task_is_read_shown_and_changed_in_its_details(page: Page, store: TodoStore, clock: FakeClock) -> None:
    # The page reads days in the owner's zone, which the test store keeps as UTC, against the browser's own clock.
    clock.now = datetime.now(timezone.utc)
    page.fill("#add-input", "Remind me to call mom tomorrow at 5")
    expect(page.locator("#add-when .add-when-text")).to_have_text("Tomorrow at 5:00 PM")
    page.press("#add-input", "Enter")
    expect(page.locator("#detail-title")).to_have_text("Call mom")
    expect(page.locator("#add-when")).to_be_hidden()
    expect(page.locator('.section-head[data-section="upcoming"]')).to_have_text("Upcoming(1)")
    expect(page.locator(".task", has_text="Call mom").locator(".due-chip")).to_have_text("Tomorrow 5:00 PM")
    expect(page.locator("#when-hint")).to_have_text("Reminder on your phone at 5:00 PM.")

    # The reminder moves to a quarter of an hour before, in place; taking the date away takes the task out of Upcoming.
    expect(page.locator("#detail-remind option:checked")).to_have_text("Remind at the time")
    page.select_option("#detail-remind", "15")
    expect(page.locator("#when-hint")).to_have_text("Reminder on your phone at 4:45 PM.")
    expect(page.locator("#detail-remind option:checked")).to_have_text("Remind 15 min before")
    (task,) = store.list_tasks()
    assert (task.due_time, task.remind_minutes_before) == ("17:00", 15)
    page.locator("#detail-due-clear").click()
    expect(page.locator("#detail-due-date")).to_have_value("")
    expect(page.locator('.section-head[data-section="upcoming"]')).to_have_count(0)
    assert store.list_tasks()[0].due_date is None

    # With no date, the When box takes words, says what it read, and keeps it on Enter; words with no time are refused.
    page.fill("#detail-when-words", "someday")
    expect(page.locator("#when-read")).to_have_text("No day or time in that yet")
    page.press("#detail-when-words", "Enter")
    expect(page.locator("#when-read")).to_have_text("mlem can't read a day or time in that: try “tomorrow at 5” or “by Friday”.")
    assert store.list_tasks()[0].due_date is None
    page.fill("#detail-when-words", "tomorrow at 9")
    expect(page.locator("#when-read")).to_have_text("Tomorrow at 9:00 AM")
    page.press("#detail-when-words", "Enter")
    expect(page.locator("#detail-due-time")).to_have_value("09:00")
    assert (store.list_tasks()[0].due_time, store.list_tasks()[0].remind_minutes_before) == ("09:00", 0)
    # A task with a date can be given a new one in words too.
    page.fill("#detail-when-words", "tomorrow at 7pm")
    expect(page.locator("#when-read")).to_have_text("Tomorrow at 7:00 PM")
    page.press("#detail-when-words", "Enter")
    expect(page.locator("#detail-due-time")).to_have_value("19:00")
    page.locator("#detail-due-clear").click()
    expect(page.locator("#detail-when-words")).to_be_visible()

    # The chip's × keeps the words in the title.
    page.fill("#add-input", "Call bob at 5")
    expect(page.locator("#add-when")).to_be_visible()
    page.click("#add-when-keep")
    expect(page.locator("#add-when")).to_be_hidden()
    page.press("#add-input", "Enter")
    expect(page.locator("#detail-title")).to_have_text("Call bob at 5")

    # A day already past is overdue, at the top of what is open.
    store.create_task(
        title="Renew the passport", notes="", for_agents=False, source="typed", added_by="You",
        due=Due(due_date=(clock.now - timedelta(days=2)).date()),
    )
    expect(page.locator('.section-head[data-section="overdue"]')).to_have_text("Overdue(1)")
    expect(page.locator(".task", has_text="Renew the passport").locator(".due-chip.overdue")).to_be_visible()


def test_a_reminder_shows_on_the_tasks_thread(page: Page, store: TodoStore, clock: FakeClock) -> None:
    # Made ten minutes ago, for five minutes ago: its reminder is due now, by the app's clock and the browser's.
    clock.now = datetime.now(timezone.utc) - timedelta(minutes=10)
    due = clock.now + timedelta(minutes=5)
    task = store.create_task(
        title="Check the oven", notes="", for_agents=False, source="typed", added_by="You",
        due=Due(due_date=due.date(), due_time=due.time().replace(second=0, microsecond=0), remind_before=0),
    )
    clock.now = datetime.now(timezone.utc)
    assert store.fire_due_reminders() == [task.id]
    page.locator(f"#task-{task.id}").click()
    expect(page.locator(".ev.reminder .ev-head")).to_contain_text("mlem reminded you")
    expect(page.locator("#when-hint")).to_contain_text("Reminded at")


def test_the_owner_puts_tasks_with_a_time_on_google_calendar_from_settings(
    page: Page, store: TodoStore, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, agent_access: FakeAgentAccess
) -> None:
    agent_access.answer("list", {"agents": []})
    # A stand-in for Google, and a data folder of the test's own: nothing reaches a real calendar.
    google = FakeGoogle()
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    sync = CalendarSync(store, data_dir, lambda: None, google.send)
    monkeypatch.setattr(runner, "DATA_DIR", data_dir)
    monkeypatch.setattr(runner, "_calendar", lambda: sync)
    task = store.create_task(
        title="Call mom", notes="", for_agents=False, source="typed", added_by="You",
        due=Due(due_date=date(2026, 11, 10), due_time=TimeOfDay(17, 0), remind_before=0),
    )

    page.click("#open-settings")
    page.locator("#settings-nav button", has_text="Calendar").click()
    expect(page.locator("#calendar-setting")).to_have_attribute("aria-checked", "false")
    expect(page.locator("#calendar-body .setting-hint")).to_have_text("Off: the calendar and its events are left as they are.")
    page.click("#calendar-setting")
    expect(page.locator("#calendar-setting")).to_have_attribute("aria-checked", "true")
    assert sync.sync_once() == 1
    expect(page.locator("#calendar-body .setting-hint")).to_contain_text("1 event on “mlem”", timeout=10_000)
    page.click("#close-settings")

    # The task's details link to its event.
    page.locator(f"#task-{task.id}").click()
    expect(page.locator("#when-calendar")).to_have_attribute("href", "https://calendar.example/event2")


def test_a_task_moves_to_another_project_from_its_menu_or_its_details(page: Page, store: TodoStore) -> None:
    japan = store.create_project("Japan")
    passport = _add(store, "Renew the passport")
    dentist = _add(store, "Book the dentist")
    # The page learns of the new project with the list's next change.
    expect(page.locator(f"#task-{dentist}")).to_be_visible()
    _until(page, "() => state.projects.length === 2")

    page.locator(f"#task-{passport}").click(button="right")
    page.locator("#menu .menu-item", has_text="Move to another project").click()
    expect(page.locator("#menu .menu-item")).to_have_text(["home (where it is)", "JJapan"])
    page.locator("#menu .menu-item", has_text="Japan").click()
    expect(page.locator("#toast")).to_contain_text("Moved the task “Renew the passport” to Japan")
    expect(page.locator(f"#task-{passport}")).to_have_count(0)
    assert store.get_task(passport).project_id == japan.id

    # From its details: the project button.
    page.locator(f"#task-{dentist}").click()
    expect(page.locator("#detail-project")).to_contain_text("home")
    page.click("#detail-project")
    page.locator("#menu .menu-item", has_text="Japan").click()
    expect(page.locator(f"#task-{dentist}")).to_have_count(0)
    page.click("#toast-undo")
    expect(page.locator("#project-chip .project-name")).to_have_text("Japan")
    expect(page.locator("#detail-title")).to_have_text("Book the dentist")
    expect(page.locator(".ev.moved .ev-text")).to_have_text("You moved this from “home” to “Japan”.")


# -- links -----------------------------------------------------------------------------------


def _open_link(context: BrowserContext, url: str, errors: PageErrors) -> Page:
    page = context.new_page()
    page.set_default_timeout(10_000)
    page.on("pageerror", lambda error: errors.seen.append(f"pageerror: {error}"))
    page.goto(url)
    return page


def test_a_link_opens_the_task_it_names_marks_it_and_its_link_is_a_click_away(
    context: BrowserContext, origin: str, errors: PageErrors, store: TodoStore
) -> None:
    context.grant_permissions(["clipboard-read", "clipboard-write"], origin=origin)
    _add(store, "Water the plants")
    task_id = _add(store, "Book the dentist")

    # No Imbue Studio window shows the workspace here, so the link opens in this browser.
    page = _open_link(context, f"{origin}/open/task/{task_id}", errors)

    expect(page.locator("#detail-title")).to_have_text("Book the dentist")
    assert page.url == f"{origin}/?task={task_id}"
    expect(page.locator(f"#task-{task_id}")).to_have_class(re.compile(r"\blinked\b"))
    page.locator("#detail-link").click()
    expect(page.locator("#toast")).to_have_text("Copied the link to “Book the dentist”")
    assert page.evaluate("navigator.clipboard.readText()") == f"{origin}/open/task/{task_id}"
    # The right-click menu on a row copies too.
    page.locator("#list .task", has_text="Water the plants").click(button="right")
    page.get_by_text("Copy link", exact=True).click()
    assert page.evaluate("navigator.clipboard.readText()").startswith(f"{origin}/open/task/")
    assert errors.seen == []


def test_a_link_to_a_project_shows_that_project_and_each_project_has_one(
    context: BrowserContext, origin: str, errors: PageErrors, store: TodoStore
) -> None:
    context.grant_permissions(["clipboard-read", "clipboard-write"], origin=origin)
    japan = store.create_project("Japan")

    page = _open_link(context, f"{origin}/open/project/{japan.id}", errors)

    expect(page.locator("#project-chip")).to_contain_text("Japan")
    assert page.url == f"{origin}/?project={japan.id}"
    page.locator("#project-chip").click()
    page.locator(f".project-card[data-project-id='{japan.id}'] .project-link").click()
    assert page.evaluate("navigator.clipboard.readText()") == f"{origin}/open/project/{japan.id}"
    assert errors.seen == []


def test_a_link_to_a_sticky_note_opens_its_board_with_the_note_marked(
    context: BrowserContext, origin: str, errors: PageErrors, store: TodoStore
) -> None:
    context.grant_permissions(["clipboard-read", "clipboard-write"], origin=origin)
    store.add_note("Gate code 4412", "typed", "You")
    note = store.add_note("Call the plumber", "typed", "You")

    page = _open_link(context, f"{origin}/open/note/{note.id}", errors)

    expect(page.locator(f".sticky[data-id='{note.id}']")).to_have_class(re.compile(r"\blinked\b"))
    assert page.evaluate("document.body.classList.contains('view-notes')")
    assert "note=" not in page.url
    page.locator(f".sticky[data-id='{note.id}']").hover()
    page.locator(f".sticky[data-id='{note.id}'] .sticky-copy-link").click()
    assert page.evaluate("navigator.clipboard.readText()") == f"{origin}/open/note/{note.id}"
    assert errors.seen == []


def test_a_link_opened_in_a_computers_browser_goes_to_imbue_studio_when_studio_shows_the_workspace(
    context: BrowserContext, origin: str, store: TodoStore
) -> None:
    task_id = _add(store, "Book the dentist")
    asked: list[str | None] = []

    def studio_shows_it(route: Route) -> None:
        asked.append(route.request.post_data)
        route.fulfill(status=200, content_type="application/json", body=json.dumps({"shown": True, "detail": "", "path": f"/?task={task_id}"}))

    page = context.new_page()
    page.route("**/api/show", studio_shows_it)
    # The page then asks the browser to switch to Imbue Studio, which a test browser never finishes loading.
    page.goto(f"{origin}/open/task/{task_id}", wait_until="commit")

    expect(page.locator("#handed h1")).to_have_text("Opened in Imbue Studio")
    expect(page.locator("#handed-here")).to_have_text("Show it here instead")
    assert [json.loads(body or "{}") for body in asked] == [{"kind": "task", "id": task_id}]


def test_a_link_opened_in_a_computers_browser_goes_to_the_mac_app_while_it_is_open(
    context: BrowserContext, origin: str, store: TodoStore
) -> None:
    task_id = _add(store, "Book the dentist")
    store.connect_mac(store.create_mac_code().code, "agent-mac", "mlem on Kim's MacBook", "Kim's MacBook")
    asked: list[str] = []

    page = context.new_page()
    page.route("**/api/show", lambda route: (asked.append("show"), route.abort()))
    # The page hands the link to the app (mlem://), which a test browser never finishes loading.
    page.goto(f"{origin}/open/task/{task_id}", wait_until="commit")

    expect(page.locator("#handed h1")).to_have_text("Opened in mlem on your Mac")
    expect(page.locator("#handed p")).to_have_text("mlem's app on Kim's MacBook shows it.")
    expect(page.locator("#handed-here")).to_have_text("Show it here instead")
    # Imbue Studio is not asked.
    assert asked == []


def test_inside_the_mac_app_a_link_opens_right_there_and_a_copied_link_goes_through_the_app(
    context: BrowserContext, origin: str, errors: PageErrors, store: TodoStore
) -> None:
    task_id = _add(store, "Book the dentist")
    store.connect_mac(store.create_mac_code().code, "agent-mac", "mlem on Kim's MacBook", "Kim's MacBook")
    # What the Mac app puts on the page before the page's own script runs.
    context.add_init_script(
        "window.copied = []; window.mlemMac = Object.freeze({ version: 1, copy(text) { window.copied.push(text); return true; } });"
    )

    page = _open_link(context, f"{origin}/open/task/{task_id}", errors)

    expect(page.locator("#detail-title")).to_have_text("Book the dentist")
    assert page.url == f"{origin}/?task={task_id}"
    expect(page.locator(f"#task-{task_id}")).to_have_class(re.compile(r"\blinked\b"))
    page.locator("#detail-link").click()
    expect(page.locator("#toast")).to_have_text("Copied the link to “Book the dentist”")
    assert page.evaluate("window.copied") == [f"{origin}/open/task/{task_id}"]
    assert errors.seen == []


def test_in_the_mac_app_a_mic_beside_the_add_box_has_mlem_on_the_mac_listen_for_the_project_picked(
    context: BrowserContext, origin: str, errors: PageErrors, store: TodoStore
) -> None:
    japan = store.create_project("Japan")
    # The Mac app's part of the page: what the mic asks of it, and asking what the voice helper is doing.
    context.add_init_script(
        "window.asked = []; window.mlemMac = Object.freeze({ version: 2, copy() { return true; },"
        " listen(projectId) { window.asked.push(['listen', projectId]); }, askVoiceState() { window.asked.push(['state']); } });"
    )
    page = _open_link(context, f"{origin}/?project={japan.id}", errors)
    expect(page.locator("#project-chip")).to_contain_text("Japan")

    mic = page.locator("#add-voice")
    expect(mic).to_be_visible()
    # Between Task or List and the add box.
    assert page.evaluate("[...document.getElementById('add-form').children].map((el) => el.className || el.id)") == [
        "kind", "voice-btn", "add-field", "btn primary",
    ]
    assert page.evaluate("window.asked") == [["state"]]

    mic.click()
    assert page.evaluate("window.asked")[-1] == ["listen", japan.id]
    # The voice helper says it is listening: the mic goes red, and a click stops it.
    page.evaluate("window.mlemVoiceState({ state: 'listening', text: 'Listening... (press again to stop)' })")
    expect(mic).to_have_class("voice-btn listening")
    expect(mic).to_have_attribute("aria-pressed", "true")
    page.evaluate("window.mlemVoiceState({ state: 'transcribing', text: 'Writing down what you said...' })")
    expect(mic).to_have_class("voice-btn busy")
    expect(mic).to_have_attribute("title", "Writing down what you said...")
    page.evaluate("window.mlemVoiceState({ state: 'ready', text: 'Ready' })")
    expect(mic).to_have_class("voice-btn")
    # No answer to a click: the helper is not running, and the page says how to start it.
    mic.click()
    expect(page.locator("#toast")).to_contain_text("mlem's voice helper is not running on this Mac")
    assert errors.seen == []


def test_in_the_mac_app_voice_settings_set_how_long_a_pause_ends_what_is_said(
    context: BrowserContext, origin: str, errors: PageErrors, agent_access: FakeAgentAccess
) -> None:
    # Settings open on Agents, which reads the agent keys first.
    agent_access.share("ws-123.imbue.dev", "a1b2")
    agent_access.answer("list", {"agents": []})
    context.add_init_script(
        "window.asked = []; window.mlemMac = Object.freeze({ version: 3, copy() { return true; }, listen() {},"
        " askVoiceState() { window.asked.push(['state']); }, setPause(seconds) { window.asked.push(['pause', seconds]); } });"
    )
    page = _open(context, origin, errors)
    page.click("#open-settings")
    page.locator("#settings-nav button", has_text="Voice from your Mac").click()

    choice = page.locator("#voice-pause")
    expect(choice).to_be_visible()
    # Until mlem on the Mac says what it uses, nothing is picked.
    expect(choice).to_have_value("")
    page.evaluate("window.mlemVoiceState({ state: 'ready', text: 'Ready', pause: 3.5 })")
    expect(choice).to_have_value("3.5")

    choice.select_option("5")
    assert page.evaluate("window.asked")[-1] == ["pause", 5]
    page.evaluate("window.mlemVoiceState({ state: 'ready', text: 'Ready', pause: 5 })")
    expect(choice).to_have_value("5")
    expect(page.locator("#voice-pause-hint")).to_contain_text("Pause this long and mlem takes what you said")
    # No answer: mlem on the Mac is not running, the choice goes back, and the page says so.
    choice.select_option("8")
    expect(page.locator("#voice-pause-hint")).to_contain_text("could not be changed")
    expect(choice).to_have_value("5")
    assert errors.seen == []


def test_outside_the_mac_app_there_is_no_mic_beside_the_add_box(page: Page, agent_access: FakeAgentAccess) -> None:
    agent_access.share("ws-123.imbue.dev", "a1b2")
    agent_access.answer("list", {"agents": []})
    expect(page.locator("#add-input")).to_be_visible()
    expect(page.locator("#add-voice")).to_have_count(0)
    # Nor a pause to set in Settings: only the Mac app reaches mlem on the Mac.
    page.click("#open-settings")
    page.locator("#settings-nav button", has_text="Voice from your Mac").click()
    expect(page.locator("#settings-section h3")).to_have_text("Voice from your Mac")
    expect(page.locator("#voice-pause")).to_have_count(0)


def test_settings_give_a_code_that_connects_a_mac_app_and_disconnect_it(
    page: Page, store: TodoStore, agent_access: FakeAgentAccess
) -> None:
    # Settings open on Agents, which reads the agent keys first.
    agent_access.share("ws-123.imbue.dev", "a1b2")
    agent_access.answer("list", {"agents": []})
    _accept_dialogs(page)
    page.click("#open-settings")
    dialog = page.locator("#settings")
    dialog.locator("#settings-nav button", has_text="mlem for Mac").click()
    expect(dialog.locator("#settings-section h3")).to_have_text("mlem for Mac")
    expect(dialog.locator(".mac-card")).to_have_count(0)

    dialog.locator("#create-mac-code").click()
    code = dialog.locator("#mac-code").inner_text()
    assert re.fullmatch(r"[A-Z2-9]{4}-[A-Z2-9]{4}", code)
    # The Mac app takes the code (as POST /api/mac/connect does with the voice helper's key): the page shows the Mac.
    store.connect_mac(code, "agent-mac", "mlem on Kim's MacBook", "Kim's MacBook")

    card = dialog.locator(".mac-card")
    expect(card).to_contain_text("Kim's MacBook", timeout=10_000)
    expect(card).to_contain_text("Open now.")
    expect(card).to_contain_text("acts as you, with the key “mlem on Kim's MacBook”")
    expect(dialog.locator("#create-mac-code")).to_have_text("Connect another Mac")

    card.locator(".mac-disconnect").click()
    expect(dialog.locator(".mac-card")).to_have_count(0)
    assert store.list_mac_apps() == []


def test_a_link_opened_on_a_phone_shows_it_there(module_browser: Browser, origin: str, store: TodoStore) -> None:
    task_id = _add(store, "Book the dentist")
    phone = module_browser.new_context(
        viewport={"width": 390, "height": 800}, has_touch=True, is_mobile=True,
        user_agent="Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148",
    )
    asked: list[str] = []
    try:
        page = phone.new_page()
        page.route("**/api/show", lambda route: (asked.append("show"), route.abort()))
        page.goto(f"{origin}/open/task/{task_id}")
        expect(page.locator("#detail-title")).to_have_text("Book the dentist")
    finally:
        phone.close()
    assert asked == []


# -- what blocks what: the panels on each task, and the project's graph -------------------------------------------------

# Stands in for the graph drawn on tldraw (built from frontend/): keeps what it was asked to draw, and lends the page's
# hooks (open, toggleList...) to the test.
STUB_GRAPH = """
window.mlemTldrawGraph = {
  mount(host, options) {
    window.stubGraphHooks = options.hooks;
    window.stubGraphs = [{ nodes: options.nodes, lines: options.lines, direction: options.direction }];
    const drawn = document.createElement("div");
    drawn.className = "stub-graph";
    host.append(drawn);
    const show = (nodes) => { drawn.textContent = nodes.map((node) => node.code + " " + node.title).join(", "); };
    show(options.nodes);
    return {
      ready: Promise.resolve(),
      setGraph(nodes, lines, direction) { window.stubGraphs.push({ nodes, lines, direction }); show(nodes); },
      focus(id) { window.stubGraphFocus = id; },
      fit() {},
      unmount() { drawn.remove(); },
    };
  },
};
"""


def _offer_the_stub_graph(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / "board.js").write_text(STUB_WHITEBOARD + STUB_GRAPH)
    (tmp_path / "board.css").write_text("")
    monkeypatch.setattr(runner, "IS_TLDRAW_DEV", True)
    monkeypatch.setattr(runner, "TLDRAW_DEV_BUILD_DIR", tmp_path)


def _last_graph(page: Page) -> dict:
    return page.evaluate("window.stubGraphs[window.stubGraphs.length - 1]")


def test_the_project_graph_opens_draws_what_blocks_what_and_keeps_its_settings_with_the_project(
    context: BrowserContext, origin: str, errors: PageErrors, store: TodoStore, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    project = store.create_project("Move house", color="green")
    quotes = store.create_task("Get quotes", "", False, "typed", "You", project_id=project.id)
    movers = store.create_task("Book the movers", "", False, "typed", "You", project_id=project.id)
    store.create_task("Cancel the gym", "", False, "typed", "You", project_id=project.id)
    packing = store.create_list("Packing", "", ["Buy boxes", "Pack books"], False, "typed", "You", project_id=project.id)
    boxes = store.get_task(packing.id).items[0]
    store.add_blocker(movers.id, quotes.id)
    store.add_blocker(boxes.id, movers.id)
    _offer_the_stub_graph(monkeypatch, tmp_path)
    page = _open(context, origin, errors)
    page.goto(f"{origin}/?project={project.id}&view=graph")

    # Opened from its address: what is linked, a folded list standing for its linked item, the unlinked task left out.
    expect(page.locator(".stub-graph")).to_have_text("MOHO-1 Get quotes, MOHO-2 Book the movers, MOHO-4 Packing")
    expect(page.locator("#graph-loading")).to_be_hidden()
    expect(page.locator("#graph-title")).to_have_text("Move house: what blocks what")
    expect(page.locator("#graph-unlinked")).to_have_text("Hide unlinked (1 hidden)")
    drawn = _last_graph(page)
    assert drawn["direction"] == "down"
    assert sorted((line["from"], line["to"], line["kind"]) for line in drawn["lines"]) == [
        (quotes.id, movers.id, "block"),
        (movers.id, packing.id, "block"),
    ]
    assert [node["fold"] for node in drawn["nodes"] if node["kind"] == "list"] == ["▸ 1 linked"]

    # Each setting is kept with the project.
    page.locator("#graph-direction [data-direction=right]").click()
    _until(page, "() => window.stubGraphs[window.stubGraphs.length - 1].direction === 'right'")
    page.evaluate(f"window.stubGraphHooks.toggleList({packing.id})")
    expect(page.locator(".stub-graph")).to_contain_text("MOHO-5 Buy boxes")
    page.locator("#graph-unlinked").click()
    expect(page.locator(".stub-graph")).to_contain_text("MOHO-3 Cancel the gym")
    for _ in range(100):
        saved = store.get_project(project.id)
        if not saved.graph_hide_unlinked:
            break
        page.wait_for_timeout(50)
    assert (saved.graph_direction, saved.graph_open_lists, saved.graph_hide_unlinked) == ("right", [packing.id], False)

    # A card opens its task, and the graph goes away.
    page.evaluate(f"window.stubGraphHooks.open({boxes.id})")
    expect(page.locator("body")).not_to_have_class(re.compile("view-graph"))
    expect(page.locator("#detail .d-title")).to_have_text("Buy boxes")
    assert "view=graph" not in page.url
    assert errors.seen == []


def test_the_owner_adds_a_blocker_by_typing_its_code_and_is_told_of_a_circle(page: Page, store: TodoStore) -> None:
    first = _add(store, "Sign the lease", for_agents=False)
    then = _add(store, "Forward the mail", for_agents=False)
    page.locator(f"#task-{then}").click()

    search = page.locator("#deps-search-before")
    search.fill("HOME-1")
    expect(page.locator("#deps-suggest-before .dep-suggestion")).to_have_text([re.compile("HOME-1.*Sign the lease")])
    search.press("Enter")

    expect(page.locator("#deps-before")).to_contain_text("Sign the lease")
    expect(page.locator(f"#task-{then} .waiting-chip")).to_have_text("Waiting on 1")
    # The tag leads the line under the title, so a narrow row never wraps it onto a line of its own.
    expect(page.locator(f"#task-{then} .task-meta .waiting-chip")).to_have_count(1)
    expect(page.locator(f"#task-{then} .task-line .waiting-chip")).to_have_count(0)
    assert [ref.id for ref in store.get_task(then).blocked_by] == [first]
    expect(page.locator("#deps-search-before")).to_be_focused()

    # The other way round makes a circle: offered, said so, and kept with a warning.
    page.locator(f"#task-{first}").click()
    page.locator("#deps-search-before").fill("forward")
    expect(page.locator("#deps-suggest-before .dep-circle")).to_have_text("Makes a circle")
    page.locator("#deps-search-before").press("Enter")
    expect(page.locator("#deps-circle")).to_be_visible()
    assert store.get_task(first).in_circle is True

    # Taken out again from its row.
    page.locator("#deps-before .dep-remove").click()
    expect(page.locator("#deps-circle")).to_have_count(0)
    assert store.get_task(first).blocked_by == []


def test_a_task_takes_its_projects_colour_until_one_is_picked(page: Page, store: TodoStore) -> None:
    task_id = _add(store, "Water the plants", for_agents=False)
    page.locator(f"#task-{task_id}").click()
    symbol = page.locator("#detail-symbol .symbol")
    project_color = store.get_project(store.default_project_id).color
    expect(symbol).to_have_attribute("data-note-color", project_color)

    page.locator("#detail-symbol").click()
    page.locator(".menu-item", has_text="Purple").click()

    expect(symbol).to_have_attribute("data-note-color", "purple")
    assert store.get_task(task_id).color == "purple"
    page.locator("#detail-symbol").click()
    page.locator(".menu-item", has_text="Project's colour").click()
    expect(symbol).to_have_attribute("data-note-color", project_color)
    assert store.get_task(task_id).color is None


def test_a_graph_with_nothing_linked_says_how_to_start(
    context: BrowserContext, origin: str, errors: PageErrors, store: TodoStore, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _add(store, "Water the plants", for_agents=False)
    _offer_the_stub_graph(monkeypatch, tmp_path)
    page = _open(context, origin, errors)

    page.locator("#open-graph").click()

    expect(page.locator("#graph-empty")).to_contain_text("Nothing in this project blocks anything yet")
    page.locator("#graph-unlinked").click()
    expect(page.locator("#graph-empty")).to_be_hidden()
    expect(page.locator(".stub-graph")).to_have_text("HOME-1 Water the plants")
    assert errors.seen == []


def test_settings_opened_over_the_graph_covers_its_key_and_notes(
    context: BrowserContext,
    origin: str,
    errors: PageErrors,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    agent_access: FakeAgentAccess,
) -> None:
    agent_access.answer("list", {"agents": []})
    _offer_the_stub_graph(monkeypatch, tmp_path)
    page = _open(context, origin, errors)
    page.locator("#open-graph").click()
    expect(page.locator("#graph-empty")).to_be_visible()
    expect(page.locator("#graph-key")).to_be_visible()

    page.locator("#open-settings").click()
    expect(page.locator("#settings .modal")).to_be_visible()

    # Whatever is on top at the middle of the key and of the note belongs to Settings, not to the graph.
    for part in ("#graph-key", "#graph-empty"):
        on_top = page.evaluate(
            """(selector) => {
                const box = document.querySelector(selector).getBoundingClientRect();
                const hit = document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2);
                return Boolean(hit && hit.closest("#settings"));
            }""",
            part,
        )
        assert on_top, f"{part} shows through Settings"
    assert errors.seen == []


def test_a_waiting_list_and_its_waiting_item_carry_the_tag_under_their_titles(page: Page, store: TodoStore) -> None:
    store.create_task("Get paid", "", False, "typed", "You")
    first = store.list_tasks()[0].id
    shopping = store.create_list("Shopping", "", ["Eggs", "Milk"], False, "typed", "You")
    eggs = store.get_task(shopping.id).items[0]
    store.add_blocker(shopping.id, first)
    store.add_blocker(eggs.id, first)
    page.reload()

    row = page.locator(f"#task-{shopping.id}")
    expect(row.locator(".task-meta .waiting-chip")).to_have_text("Waiting on 1")
    expect(row.locator(".task-line .waiting-chip")).to_have_count(0)

    row.click()
    item = page.locator(f"#item-{eggs.id}")
    expect(item.locator(".item-deps .waiting-chip")).to_have_text("Waiting on 1")
    expect(item.locator(".item-deps")).to_contain_text("Blocked by HOME-1 Get paid")
    expect(item.locator(".item-line .waiting-chip")).to_have_count(0)
