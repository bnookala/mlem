"""What the to-do app's tests share: a clock a test moves by hand, the identities callers arrive with, and a stand-in
for the workspace's ``agent-access`` program, so no test ever mints or revokes a real agent key."""

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

# The moment every test's clock starts at.
CLOCK_START = datetime(2026, 11, 8, 12, 0, tzinfo=timezone.utc)

# The share gateway's verified identity for the workspace's owner, signed in through the share URL.
OWNER_IDENTITY = {"X-Imbue-Identity": json.dumps({"owner": True, "user_id": "u-owner", "email": "owner@example.com"})}

# Someone signed in through the share URL who is not the owner.
VISITOR_IDENTITY = {"X-Imbue-Identity": json.dumps({"owner": False, "user_id": "u-visitor", "email": "friend@example.com"})}


def agent_identity(agent_id: str, agent_name: str) -> dict[str, str]:
    """The share gateway's verified identity for an outside agent holding a key."""
    identity = {"owner": False, "agent_id": agent_id, "agent_name": agent_name, "granter": "user:u-owner"}
    return {"X-Imbue-Identity": json.dumps(identity)}


class FakeClock:
    """A clock that stands still until the test moves it."""

    def __init__(self) -> None:
        self.now = CLOCK_START

    def __call__(self) -> datetime:
        return self.now

    def advance(self, delta: timedelta) -> None:
        self.now += delta


# The stand-in program: it records its arguments, then answers the command it was given from answers.json beside it.
_STAND_IN_SOURCE = """
import json
import os
import sys
from pathlib import Path

here = Path(__file__).resolve().parent
with (here / "calls.jsonl").open("a") as calls:
    calls.write(json.dumps(sys.argv[1:]) + "\\n")
answers = json.loads((here / "answers.json").read_text())
answer = answers.get(sys.argv[1], {"code": 9, "stderr": "the stand-in has no answer for this command"})
os.write(1, answer.get("stdout", "").encode())
os.write(2, answer.get("stderr", "").encode())
sys.exit(answer.get("code", 0))
"""


class FakeAgentAccess:
    """The workspace's ``agent-access`` program and the share files it reads, under a temporary directory.

    Point ``todo.agent_keys`` at ``program``, ``apps_registry``, ``share_domain_file`` and ``share_materials_file``;
    set what each command answers with ``answer`` or ``refuse``; read what was run from ``calls``.
    """

    def __init__(self, directory: Path) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        self.directory = directory
        self.program = directory / "agent-access"
        self.program.write_text(f"#!{sys.executable}\n{_STAND_IN_SOURCE}")
        self.program.chmod(0o755)
        self.apps_registry = directory / "apps.toml"
        self.share_domain_file = directory / "share_domain"
        self.share_materials_file = directory / "share.env"
        self._answers: dict[str, dict[str, Any]] = {}
        self._save_answers()

    def _save_answers(self) -> None:
        (self.directory / "answers.json").write_text(json.dumps(self._answers))

    def answer(self, command: str, payload: dict[str, Any]) -> None:
        """``command`` succeeds and prints ``payload`` as its JSON answer."""
        self._answers[command] = {"stdout": json.dumps(payload), "code": 0}
        self._save_answers()

    def answer_text(self, command: str, stdout: str) -> None:
        """``command`` succeeds and prints ``stdout`` as it is."""
        self._answers[command] = {"stdout": stdout, "code": 0}
        self._save_answers()

    def refuse(self, command: str, message: str, code: int = 2) -> None:
        """``command`` fails the way the real program does under ``--json``: one JSON object on stderr."""
        self._answers[command] = {"stderr": json.dumps({"error": message, "kind": "refused"}), "code": code}
        self._save_answers()

    def fail_without_json(self, command: str, stderr: str, code: int) -> None:
        """``command`` fails with plain text on stderr (or none at all)."""
        self._answers[command] = {"stderr": stderr, "code": code}
        self._save_answers()

    def share(self, domain: str, label: str, is_published: bool = True) -> None:
        """The workspace was shared under ``domain``, with this app at ``label``; still shared when ``is_published``."""
        self.share_domain_file.write_text(domain + "\n")
        self.apps_registry.write_text(f'[[apps]]\nname = "other"\nlabel = "x1"\n\n[[apps]]\nname = "todo"\nlabel = "{label}"\n')
        if is_published:
            self.share_materials_file.write_text("SHARED=1\n")
        elif self.share_materials_file.exists():
            self.share_materials_file.unlink()

    @property
    def calls(self) -> list[list[str]]:
        """The argument lists the program was run with, in order."""
        calls_file = self.directory / "calls.jsonl"
        if not calls_file.exists():
            return []
        return [json.loads(line) for line in calls_file.read_text().splitlines()]


def listed_grant(agent_id: str, name: str, scope: object, last_seen_at: str | None = None) -> dict[str, Any]:
    """One grant as ``agent-access list --json`` reports it."""
    return {
        "agent_id": agent_id,
        "name": name,
        "fingerprint": "SHA256:abc",
        "scope": scope,
        "granter": "user:u-owner",
        "created_at": "2026-11-08T01:00:00+00:00",
        "expires_at": None,
        "last_seen_at": last_seen_at,
    }
