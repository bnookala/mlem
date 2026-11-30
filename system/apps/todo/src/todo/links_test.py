"""The links to things in mlem, and putting what one names on the owner's screen in Imbue Studio, through a stand-in
for the workspace's window-arranging program."""

import json
import stat
from pathlib import Path

import pytest

from todo import links

ORIGIN = "https://todo-q7.ws-9.imbue.dev"


def test_each_kind_of_thing_has_its_own_link_and_its_page() -> None:
    assert links.link(ORIGIN, "task", 12) == f"{ORIGIN}/open/task/12"
    assert links.link(ORIGIN, "note", 3) == f"{ORIGIN}/open/note/3"
    assert links.link(ORIGIN, "project", 2) == f"{ORIGIN}/open/project/2"
    assert links.link(ORIGIN, "graph", 2) == f"{ORIGIN}/open/graph/2"
    assert links.task_link(ORIGIN, 7, "list") == f"{ORIGIN}/open/list/7"
    assert links.task_link(ORIGIN, 8, "task") == f"{ORIGIN}/open/task/8"
    # Never shared, nothing reaches it, so there is no link.
    assert links.link(None, "task", 12) is None
    assert [links.page_path(kind, 5) for kind in links.LINK_KINDS] == [
        "/?task=5",
        "/?task=5",
        "/?note=5",
        "/?project=5",
        "/?project=5&view=graph",
    ]


def _stand_in_layout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, clients: object, show_code: int = 0
) -> Path:
    """A workspace-layout that answers ``context`` with ``clients`` and records every call."""
    calls = tmp_path / "layout-calls.jsonl"
    program = tmp_path / "workspace-layout"
    program.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        f"open({str(calls)!r}, 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n"
        "if sys.argv[1] == 'context':\n"
        f"    print(json.dumps({clients!r}))\n"
        f"elif {show_code}:\n"
        "    print('could not tell which client this op is for', file=sys.stderr)\n"
        f"    sys.exit({show_code})\n"
    )
    program.chmod(program.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setattr(links, "LAYOUT_PROGRAM", str(program))
    return calls


def _calls(path: Path) -> list[list[str]]:
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_what_a_link_names_goes_on_the_screen_seen_last(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clients = [
        {
            "client_id": "phone",
            "is_connected": True,
            "last_seen": "2026-11-17T10:00:00Z",
        },
        {
            "client_id": "studio",
            "is_connected": True,
            "last_seen": "2026-11-17T18:00:00Z",
        },
        {
            "client_id": "old",
            "is_connected": False,
            "last_seen": "2026-11-17T19:00:00Z",
        },
    ]
    calls = _stand_in_layout(tmp_path, monkeypatch, clients)

    links.show_in_studio("/?task=12")

    assert _calls(calls) == [
        ["context"],
        ["show", "todo", "--path", "/?task=12", "--repoint", "/", "--client", "studio"],
    ]


def test_with_no_screen_showing_the_workspace_nothing_is_shown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _stand_in_layout(
        tmp_path,
        monkeypatch,
        [{"client_id": "old", "is_connected": False, "last_seen": "x"}],
    )

    with pytest.raises(
        links.ShowFailedError, match="No Imbue Studio window shows this workspace"
    ):
        links.show_in_studio("/?task=12")

    assert _calls(calls) == [["context"]]


def test_a_refused_show_says_why(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stand_in_layout(
        tmp_path,
        monkeypatch,
        [{"client_id": "studio", "is_connected": True, "last_seen": "x"}],
        show_code=1,
    )

    with pytest.raises(links.ShowFailedError, match="could not tell which client"):
        links.show_in_studio("/?note=3")


def test_without_the_window_program_nothing_is_shown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(links, "LAYOUT_PROGRAM", str(tmp_path / "missing"))

    with pytest.raises(links.ShowFailedError, match="could not be reached"):
        links.show_in_studio("/?task=1")
