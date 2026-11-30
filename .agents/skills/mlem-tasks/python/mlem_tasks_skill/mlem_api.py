"""Call mlem (the to-do list's API) as this workspace's agent.

Usage: uv run --no-sync .agents/skills/mlem-tasks/python/mlem_tasks_skill/mlem_api.py METHOD PATH [JSON_BODY]
  ... mlem_api.py GET /api/work
  ... mlem_api.py POST /api/tasks/4/claim
  ... mlem_api.py POST /api/tasks/4/updates '{"text": "Found the form; filling it in."}'

When this workspace joined mlem as an outside agent (`wsvisit join`), it goes over the share with that agent's key,
from the helper's saved config (~/.config/imbue-workspace/<domain>/config.json; sent as a bearer and never printed).
Otherwise it calls the app inside the workspace as the local agent named LOCAL_AGENT_NAME (mlem's `X-Agent-Name`),
which needs no setup. Prints the answer as JSON and exits 1 on an HTTP error, with the list's own message.
"""

import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Final

APP_NAME: Final[str] = "todo"
CONFIG_ROOT: Final[Path] = Path.home() / ".config" / "imbue-workspace"
# The app inside the workspace (its supervisord program serves it here), used when no joined workspace grants it.
LOCAL_ORIGIN: Final[str] = os.environ.get("MLEM_LOCAL_URL", "http://localhost:8086").rstrip("/")
# What mlem shows on the threads of the tasks this agent works, when it calls from inside the workspace.
LOCAL_AGENT_NAME: Final[str] = "workspace agent"
# An app the shell stopped answers 503 with Retry-After while it starts; that is "starting", not a failure.
STARTING_RETRIES: Final[int] = 10
REQUEST_TIMEOUT_SECONDS: Final[float] = 60.0


class MlemApiError(Exception):
    """The list could not be reached, or refused the request."""


def _access() -> tuple[str, dict[str, str]]:
    """Where the list is and the headers that say who is calling.

    The first joined workspace that grants the app wins (its address over the share, its key as a bearer); with none,
    the app inside this workspace, called as the local agent LOCAL_AGENT_NAME.
    """
    for config_path in sorted(CONFIG_ROOT.glob("*/config.json")):
        config = json.loads(config_path.read_text())
        for app in config.get("apps", []):
            if app.get("name") == APP_NAME and config.get("token"):
                return str(app["origin"]).rstrip("/"), {"Authorization": f"Bearer {config['token']}"}
    return LOCAL_ORIGIN, {"X-Agent-Name": LOCAL_AGENT_NAME}


def call(method: str, path: str, body: dict[str, Any] | None = None) -> Any:
    """One request to the list; the parsed JSON answer."""
    origin, identity = _access()
    data = json.dumps(body).encode() if body is not None else (b"{}" if method.upper() == "POST" else None)
    request = urllib.request.Request(f"{origin}{path}", data=data, method=method.upper())
    for name, value in identity.items():
        request.add_header(name, value)
    request.add_header("Accept", "application/json")
    if data is not None:
        request.add_header("Content-Type", "application/json")
    for _attempt in range(STARTING_RETRIES):
        try:
            with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
                raw = response.read()
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            if e.code == 503 and e.headers.get("Retry-After"):
                time.sleep(min(float(e.headers.get("Retry-After") or 2), 5.0))
                continue
            raise MlemApiError(f"{method.upper()} {path} answered {e.code}: {e.read().decode(errors='replace')}") from e
        except urllib.error.URLError as e:
            raise MlemApiError(f"Could not reach the list at {origin}: {e.reason}") from e
    raise MlemApiError(f"{method.upper()} {path}: the list was still starting after {STARTING_RETRIES} tries.")


def main(argv: list[str]) -> int:
    if "--help" in argv or "-h" in argv:
        print(__doc__)
        return 0
    if len(argv) not in (2, 3):
        print(__doc__, file=sys.stderr)
        return 2
    body = json.loads(argv[2]) if len(argv) == 3 else None
    try:
        answer = call(argv[0], argv[1], body)
    except MlemApiError as e:
        print(str(e), file=sys.stderr)
        return 1
    print(json.dumps(answer, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
