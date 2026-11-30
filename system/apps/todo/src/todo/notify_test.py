"""Phone alerts through ntfy: where they go, what each says, which of an agent's doings send one, and the alerter that
keeps up with the list (over a stand-in sender, and a stand-in ntfy server on loopback for the real send)."""

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from imbue.mngr.utils.polling import wait_for

from todo.models import TaskEdit
from todo.notify import (
    BATCH_SIZE,
    CONFIG_FILENAME,
    LONGEST_MESSAGE,
    LONGEST_TITLE,
    SENT_FILENAME,
    Alert,
    Alerter,
    AlertError,
    AlertRefusedError,
    NtfyConfig,
    compose,
    read_config,
    send_to_ntfy,
)
from todo.store import Actor, AlertEvent, TodoStore

ADA = Actor(kind="agent", name="Ada", agent_id="agent-ada")
ORIGIN = "https://todo-abc.example.com"


def _add(store: TodoStore, title: str = "Renew the car registration") -> int:
    return store.create_task(title=title, notes="", for_agents=True, source="typed", added_by="You").id


def _turn_on(data_dir: Path, topic: str = "mlem") -> None:
    (data_dir / CONFIG_FILENAME).write_text(json.dumps({"server": "https://ntfy.example", "topic": topic}))


class StandInNtfy:
    """Keeps every alert it is sent, or fails while ``failures_left`` lasts; refuses for good any alert whose message
    is in ``refuses``."""

    def __init__(self, failures_left: int = 0, refuses: tuple[str, ...] = ()) -> None:
        self.failures_left = failures_left
        self.refuses = refuses
        self.sent: list[tuple[str, Alert]] = []

    def __call__(self, server: str, alert: Alert) -> None:
        if self.failures_left:
            self.failures_left -= 1
            raise AlertError("ntfy could not be reached: offline")
        if alert.message in self.refuses:
            raise AlertRefusedError("ntfy answered 400: title too long")
        self.sent.append((server, alert))

    @property
    def titles(self) -> list[str]:
        return [alert.title for _, alert in self.sent]


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    path = tmp_path / "data"
    path.mkdir()
    return path


def _alerter(store: TodoStore, data_dir: Path, ntfy: StandInNtfy) -> Alerter:
    return Alerter(store, data_dir, lambda: ORIGIN, ntfy)


# -- where alerts go -----------------------------------------------------------


def test_alerts_are_off_with_no_file_no_topic_or_a_file_that_cannot_be_read(data_dir: Path) -> None:
    assert read_config(data_dir) is None
    (data_dir / CONFIG_FILENAME).write_text('{"topic": "  "}')
    assert read_config(data_dir) is None
    (data_dir / CONFIG_FILENAME).write_text("not json")
    assert read_config(data_dir) is None


def test_a_topic_alone_goes_to_the_public_ntfy_server(data_dir: Path) -> None:
    (data_dir / CONFIG_FILENAME).write_text('{"topic": "mlem"}')

    assert read_config(data_dir) == NtfyConfig(server="https://ntfy.sh", topic="mlem")


# -- what an alert says --------------------------------------------------------


def _event(kind: str, text: str = "Want me to pay $68?", mentions_you: bool = False) -> AlertEvent:
    return AlertEvent(
        event_id=7,
        kind=kind,
        actor_name="Ada",
        text=text,
        mentions_you=mentions_you,
        task_id=3,
        task_title="Renew car",
    )


@pytest.mark.parametrize(
    ("kind", "title", "priority", "tags"),
    [
        ("question", "Ada asks: Renew car", 4, ["question"]),
        ("result", "Done: Renew car", 3, ["white_check_mark"]),
        ("released", "Ada gave back: Renew car", 3, ["leftwards_arrow_with_hook"]),
        ("update", "Ada tagged you: Renew car", 4, ["bell"]),
        ("comment", "Ada tagged you: Renew car", 4, ["bell"]),
    ],
)
def test_each_alert_names_who_did_what_on_which_task_and_opens_the_task(
    kind: str, title: str, priority: int, tags: list[str]
) -> None:
    alert = compose(_event(kind), "mlem", ORIGIN)

    assert alert == Alert(
        topic="mlem",
        title=title,
        message="Want me to pay $68?",
        priority=priority,
        tags=tags,
        click=f"{ORIGIN}/open/task/3",
    )


def test_a_long_text_is_cut_an_empty_one_points_at_mlem_and_no_share_means_no_link() -> None:
    long = compose(_event("result", text="x" * 5000), "mlem", ORIGIN)
    empty = compose(_event("released", text="  "), "mlem", None)

    assert len(long.message) == LONGEST_MESSAGE and long.message.endswith("…")
    assert (empty.message, empty.click) == ("Open it in mlem.", None)


def test_a_task_title_of_any_length_is_cut_well_inside_the_kilobyte_ntfy_takes_for_a_title() -> None:
    event = AlertEvent(
        event_id=7,
        kind="question",
        actor_name="Ada",
        text="Which one?",
        mentions_you=False,
        task_id=3,
        task_title="🦬" * 3000,
    )

    alert = compose(event, "mlem", ORIGIN)

    assert len(alert.title) == LONGEST_TITLE
    assert alert.title.startswith("Ada asks: 🦬") and alert.title.endswith("…")
    assert len(alert.title.encode()) < 1024
    assert len(compose(_event("result", text="🦬" * 5000), "mlem", ORIGIN).message.encode()) <= 4096


# -- which doings send one -----------------------------------------------------


def test_a_question_a_tag_a_result_and_a_give_back_alert_but_a_claim_a_plain_update_and_the_owner_do_not(
    store: TodoStore, data_dir: Path
) -> None:
    _turn_on(data_dir)
    ntfy = StandInNtfy()
    alerter = _alerter(store, data_dir, ntfy)
    alerter.send_once()
    first, second = _add(store, "Renew car"), _add(store, "Book dentist")

    store.claim(first, ADA)
    store.post_update(first, ADA, "Looking at the DMV site.")
    store.ask_question(first, ADA, "Want me to pay $68?")
    store.reply(first, "Yes")
    store.comment(first, ADA, "Deadline is the 30th.", tag_owner=True)
    store.complete(first, ADA, "Renewed. Confirmation DMV-1.")
    store.claim(second, ADA)
    store.release(second, ADA, "Needs your insurance login.")
    store.claim(second, ADA)
    store.edit_task(second, TaskEdit(status="open"))
    assert alerter.send_once() is True

    assert ntfy.titles == [
        "Ada asks: Renew car",
        "Ada tagged you: Renew car",
        "Done: Renew car",
        "Ada gave back: Book dentist",
    ]
    assert {server for server, _ in ntfy.sent} == {"https://ntfy.example"}
    assert alerter.send_once() is False


# -- the alerter ---------------------------------------------------------------


def test_the_first_run_starts_from_now_and_a_restart_never_repeats_an_alert(store: TodoStore, data_dir: Path) -> None:
    _turn_on(data_dir)
    task = _add(store)
    store.claim(task, ADA)
    store.ask_question(task, ADA, "Before alerts existed?")
    ntfy = StandInNtfy()

    assert _alerter(store, data_dir, ntfy).send_once() is False
    store.reply(task, "Yes")
    store.ask_question(task, ADA, "And now?")
    _alerter(store, data_dir, ntfy).send_once()
    _alerter(store, data_dir, ntfy).send_once()

    assert ntfy.titles == ["Ada asks: Renew the car registration"]


def test_what_happens_while_alerts_are_off_is_not_sent_once_they_are_turned_on(
    store: TodoStore, data_dir: Path
) -> None:
    ntfy = StandInNtfy()
    alerter = _alerter(store, data_dir, ntfy)
    alerter.send_once()
    task = _add(store)
    store.claim(task, ADA)
    store.ask_question(task, ADA, "While off?")
    assert alerter.send_once() is False

    _turn_on(data_dir, topic="my-topic")
    store.reply(task, "Yes")
    store.ask_question(task, ADA, "Now on?")
    alerter.send_once()

    assert [(alert.topic, alert.message) for _, alert in ntfy.sent] == [("my-topic", "Now on?")]


def test_a_failed_send_keeps_the_ones_before_it_and_is_sent_on_the_next_try(store: TodoStore, data_dir: Path) -> None:
    _turn_on(data_dir)
    ntfy = StandInNtfy()
    alerter = _alerter(store, data_dir, ntfy)
    alerter.send_once()
    task = _add(store)
    store.claim(task, ADA)
    store.ask_question(task, ADA, "First?")
    store.reply(task, "Yes")
    store.ask_question(task, ADA, "Second?")
    alerter.send_once()
    ntfy.sent.clear()
    store.reply(task, "Yes")
    store.ask_question(task, ADA, "Third?")
    store.reply(task, "Yes")
    store.ask_question(task, ADA, "Fourth?")
    ntfy.failures_left = 1

    with pytest.raises(AlertError):
        alerter.send_once()
    alerter.send_once()

    assert [alert.message for _, alert in ntfy.sent] == ["Third?", "Fourth?"]


def test_an_alert_ntfy_refuses_for_good_is_skipped_and_the_ones_after_it_still_go(store: TodoStore, data_dir: Path) -> None:
    _turn_on(data_dir)
    ntfy = StandInNtfy(refuses=("Second?",))
    alerter = _alerter(store, data_dir, ntfy)
    alerter.send_once()
    task = _add(store)
    store.claim(task, ADA)
    for question in ("First?", "Second?", "Third?"):
        store.ask_question(task, ADA, question)
        store.reply(task, "Yes")

    assert alerter.send_once() is True
    assert alerter.send_once() is False

    assert [alert.message for _, alert in ntfy.sent] == ["First?", "Third?"]


def test_more_alerts_than_one_batch_all_go_in_order(store: TodoStore, data_dir: Path) -> None:
    _turn_on(data_dir)
    ntfy = StandInNtfy()
    alerter = _alerter(store, data_dir, ntfy)
    alerter.send_once()
    task = _add(store)
    store.claim(task, ADA)
    questions = [f"Question {number}?" for number in range(BATCH_SIZE + 3)]
    for question in questions:
        store.ask_question(task, ADA, question)
        store.reply(task, "Yes")

    rounds = 0
    while alerter.send_once():
        rounds += 1

    assert rounds == 2
    assert [alert.message for _, alert in ntfy.sent] == questions


@pytest.mark.parametrize("saved", ["not json", '{"last_event_id": "abc"}', '{"last_event_id": true}', "[3]", "{}"])
def test_a_record_of_what_was_sent_that_cannot_be_read_starts_alerts_afresh_from_now(
    store: TodoStore, data_dir: Path, saved: str
) -> None:
    _turn_on(data_dir)
    task = _add(store)
    store.claim(task, ADA)
    store.ask_question(task, ADA, "Before the record was lost?")
    (data_dir / SENT_FILENAME).write_text(saved)
    ntfy = StandInNtfy()
    alerter = _alerter(store, data_dir, ntfy)

    assert alerter.send_once() is False
    store.reply(task, "Yes")
    store.ask_question(task, ADA, "After?")
    alerter.send_once()

    assert [alert.message for _, alert in ntfy.sent] == ["After?"]
    assert json.loads((data_dir / SENT_FILENAME).read_text()) == {"last_event_id": store.latest_event_id()}


def test_the_running_alerter_sends_soon_after_an_agent_asks_and_tries_again_after_a_failure(
    store: TodoStore, data_dir: Path
) -> None:
    _turn_on(data_dir)
    ntfy = StandInNtfy(failures_left=1)
    alerter = _alerter(store, data_dir, ntfy)
    alerter.send_once()
    alerter.retry_seconds = 0.05
    thread = threading.Thread(target=alerter.run_forever, daemon=True)
    thread.start()
    try:
        task = _add(store)
        store.claim(task, ADA)
        store.ask_question(task, ADA, "Pay it?")

        wait_for(lambda: bool(ntfy.sent), timeout=5, error_message="the alert was never sent")
        assert ntfy.titles == ["Ada asks: Renew the car registration"]
    finally:
        alerter.stopping.set()
        store.reply(task, "Wake the alerter so it sees it should stop")
        thread.join(timeout=5)
    assert not thread.is_alive()


# -- the send itself -----------------------------------------------------------


class _Recorder(BaseHTTPRequestHandler):
    received: list[tuple[str, dict[str, Any]]] = []
    answer_status = 200

    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.received.append((self.path, json.loads(body)))
        self.send_response(self.answer_status)
        self.end_headers()
        self.wfile.write(b'{"id": "abc"}')

    def log_message(self, format: str, *args: Any) -> None:
        return None


@pytest.fixture
def ntfy_server() -> Iterator[str]:
    _Recorder.received = []
    _Recorder.answer_status = 200
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Recorder)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def test_an_alert_is_published_as_json_to_the_servers_root(ntfy_server: str) -> None:
    alert = Alert(topic="mlem", title="Done: Renew car", message="Renewed.", priority=3, tags=["white_check_mark"])

    send_to_ntfy(ntfy_server, alert)

    assert _Recorder.received == [
        (
            "/",
            {
                "topic": "mlem",
                "title": "Done: Renew car",
                "message": "Renewed.",
                "priority": 3,
                "tags": ["white_check_mark"],
            },
        )
    ]


@pytest.mark.parametrize("status", [429, 500, 403])
def test_a_refusal_that_may_pass_or_an_unreachable_server_is_an_alert_error_to_try_again(
    ntfy_server: str, status: int
) -> None:
    alert = Alert(topic="mlem", title="t", message="m", priority=3, tags=[])
    _Recorder.answer_status = status

    with pytest.raises(AlertError, match=f"ntfy answered {status}") as raised:
        send_to_ntfy(ntfy_server, alert)
    assert not isinstance(raised.value, AlertRefusedError)
    with pytest.raises(AlertError, match="could not be reached") as raised:
        send_to_ntfy("http://127.0.0.1:9", alert)
    assert not isinstance(raised.value, AlertRefusedError)


@pytest.mark.parametrize("status", [400, 413])
def test_an_alert_ntfy_will_never_take_is_refused_for_good(ntfy_server: str, status: int) -> None:
    _Recorder.answer_status = status

    with pytest.raises(AlertRefusedError, match=f"ntfy answered {status}"):
        send_to_ntfy(ntfy_server, Alert(topic="mlem", title="t", message="m", priority=3, tags=[]))


def test_the_owner_is_never_the_one_alerted_about(store: TodoStore, data_dir: Path) -> None:
    _turn_on(data_dir)
    ntfy = StandInNtfy()
    alerter = _alerter(store, data_dir, ntfy)
    alerter.send_once()
    task = _add(store)

    store.reply(task, "A note to self")
    store.edit_task(task, TaskEdit(status="done"))

    assert alerter.send_once() is False
    assert ntfy.sent == []
