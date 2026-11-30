"""Start the `mlem-tasks` routine the moment something on mlem needs the agent, instead of at the next 15-minute check.

Runs for the life of the workspace as the supervisord program `mlem_tasks_wake`. It keeps a request open on mlem
that answers as soon as anything on the list changes, looks at the list as this workspace's agent sees it, and starts a
run of the routine when there is news: the owner followed up on a task the agent holds or finished (a reply, an
edited reply, a corrected voice note), or a task agents may claim is open and the agent has not given it back. The
run's own free check (`check_and_wake.py`) looks again and wakes the chat.

News is a task's id with the moment it last changed, so one change starts at most one run, and the agent's own work
(a claim, an update, a result) never starts one. A change that lands while a run is going starts a run once that one
ends, when it is still news then. A burst of changes (a voice note split into several tasks) settles for a few seconds
first, so it starts one run. While the routine is turned off, nothing is started. The 15-minute schedule stays as the
backstop: a task left mid-work, and anything that changed while this was down.

Usage: mlem-tasks-wake [--dry-run]
  (or uv run --no-sync .agents/skills/mlem-tasks/python/mlem_tasks_skill/wake_on_change.py [--dry-run])
  --dry-run   say when it would start a run and never start one.
"""

import os
import signal
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from mlem_tasks_skill.check_and_wake import given_back_by
from mlem_tasks_skill.mlem_api import MlemApiError, call

if TYPE_CHECKING:
    from routines.service import RoutinesService

ROUTINE_ID: Final[str] = "mlem-tasks"
# The routines live under the repo root: .agents/skills/mlem-tasks/python/mlem_tasks_skill/ is five levels below it.
REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[5]
# The longest mlem holds a request open.
LONG_WAIT_SECONDS: Final[int] = 50
# How quiet the list must be before a run starts, and the most a burst may hold it up.
SETTLE_SECONDS: Final[int] = 3
SETTLE_LIMIT_SECONDS: Final[float] = 30.0
# How often to look again while news waits on a run that is still going.
BUSY_RECHECK_SECONDS: Final[int] = 15
ERROR_BACKOFF_SECONDS: Final[float] = 30.0

_stopping = threading.Event()


class RoutineError(Exception):
    """The routine could not be read or started for a reason other than a run already going."""


def _log(message: str) -> None:
    print(f"{datetime.now().isoformat(timespec='seconds')} {message}", flush=True)


def news_keys(work: dict[str, Any]) -> dict[str, int]:
    """Every follow-up and open task on the agent's list, keyed by task and the moment it last changed."""
    keys = {f"follow-up:{task['id']}:{task['updated_at']}": task["id"] for task in work["answered"]}
    keys |= {f"open:{task['id']}:{task['updated_at']}": task["id"] for task in work["available"]}
    return keys


def _routines_service() -> "RoutinesService":
    """The workspace's routines, as the routines command run from the repo root sees them."""
    # The routines library (pydantic, httpx) loads only when there is news to start a run for.
    from routines.paths import REPO_ROOT_ENV, RoutinesPaths
    from routines.service import build_service

    return build_service(RoutinesPaths(repo_root=Path(os.environ.get(REPO_ROOT_ENV) or REPO_ROOT)), dict(os.environ))


def start_run() -> str:
    """Start a run of the routine: "started", "busy" (a run is going), or "off" (the owner turned it off)."""
    from routines.errors import RoutinesError, RunInFlightError
    from routines.primitives import RoutineId

    service = _routines_service()
    routine_id = RoutineId(ROUTINE_ID)
    try:
        row = service.detail(routine_id).row
        if not row.is_enabled:
            return "off"
        if row.is_running:
            return "busy"
        service.start_run_detached(routine_id)
    except RunInFlightError:
        return "busy"
    except RoutinesError as e:
        raise RoutineError(f"routine {ROUTINE_ID}: {e}") from e
    return "started"


def _settle(version: int) -> None:
    """Wait until the list has been quiet for a moment, so a burst of changes starts one run."""
    deadline = time.monotonic() + SETTLE_LIMIT_SECONDS
    while time.monotonic() < deadline:
        answer = call("GET", f"/api/tasks?after={version}&wait={SETTLE_SECONDS}")
        if answer["version"] == version:
            return
        version = answer["version"]


class Watcher:
    """The news already dealt with, and whether some still waits on a run that is going."""

    def __init__(self, is_dry_run: bool) -> None:
        self.is_dry_run = is_dry_run
        self.seen: set[str] = set()
        self.is_waiting_on_a_run = False

    def look(self) -> int:
        """Look at the list once and start a run if there is news; the list's version that was looked at."""
        work = call("GET", "/api/work")
        keys = news_keys(work)
        self.seen &= keys.keys()
        fresh: list[str] = []
        for key, task_id in keys.items():
            if key in self.seen:
                continue
            if key.startswith("open:") and given_back_by(task_id, work["agent_name"]):
                # Nothing has happened on it since the agent gave it back.
                self.seen.add(key)
                continue
            fresh.append(key)
        if fresh:
            self._start_for(fresh)
        else:
            self.is_waiting_on_a_run = False
        return work["version"]

    def _start_for(self, fresh: list[str]) -> None:
        if self.is_dry_run:
            _log(f"Would start {ROUTINE_ID} for: {', '.join(fresh)}")
            self.seen.update(fresh)
            self.is_waiting_on_a_run = False
            return
        outcome = start_run()
        if outcome == "started":
            _log(f"Started {ROUTINE_ID} for: {', '.join(fresh)}")
            self.seen.update(fresh)
            self.is_waiting_on_a_run = False
        elif outcome == "off":
            _log(f"{ROUTINE_ID} is turned off; leaving: {', '.join(fresh)}")
            self.seen.update(fresh)
            self.is_waiting_on_a_run = False
        else:
            if not self.is_waiting_on_a_run:
                _log(f"A run of {ROUTINE_ID} is going; starting another when it ends for: {', '.join(fresh)}")
            self.is_waiting_on_a_run = True

    def run_forever(self) -> None:
        _log(f"Watching mlem for news for {ROUTINE_ID}{' (dry run)' if self.is_dry_run else ''}.")
        last_problem = ""
        while not _stopping.is_set():
            try:
                version = self.look()
                wait = BUSY_RECHECK_SECONDS if self.is_waiting_on_a_run else LONG_WAIT_SECONDS
                answer = call("GET", f"/api/tasks?after={version}&wait={wait}")
                if answer["version"] != version:
                    _settle(answer["version"])
                if last_problem:
                    _log("mlem answers again.")
                    last_problem = ""
            except (MlemApiError, RoutineError, KeyError, ValueError) as e:
                problem = str(e)
                if problem != last_problem:
                    _log(f"Could not look at mlem (trying again every {ERROR_BACKOFF_SECONDS:.0f}s): {problem}")
                    last_problem = problem
                _stopping.wait(ERROR_BACKOFF_SECONDS)


def _stop(signal_number: int, _frame: object) -> None:
    _stopping.set()
    raise SystemExit(0)


def main(argv: list[str]) -> int:
    if "--help" in argv or "-h" in argv:
        print(__doc__)
        return 0
    signal.signal(signal.SIGTERM, _stop)
    Watcher(is_dry_run="--dry-run" in argv).run_forever()
    return 0


def cli() -> None:
    """The `mlem-tasks-wake` command, the supervisord program mlem_tasks_wake."""
    sys.exit(main(sys.argv[1:]))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
