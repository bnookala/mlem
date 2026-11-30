"""The free check behind the `mlem-tasks` routine: look at mlem without a model, and wake the routine's chat only
when there is something for it to do.

Something to do is any of: the owner replied on a task this agent holds or finished (`answered`), a task this agent
holds is still marked working (a run that ended mid-task), or an open task agents may claim that this agent has not
already given back. A task whose newest thread entry is this agent's own release stays skipped until anything new
happens on it (the owner edits it, replies, or another agent touches it).

Usage: uv run --no-sync .agents/skills/mlem-tasks/python/mlem_tasks_skill/check_and_wake.py [--dry-run]
  --dry-run   say what it would do and never wake the chat.
"""

import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Final, NoReturn

from mlem_tasks_skill.mlem_api import MlemApiError, call

SKILL_NAME: Final[str] = "mlem-tasks"


def given_back_by(task_id: int, agent_name: str) -> bool:
    """Whether the newest entry on the task's thread is this agent releasing it, and the task is unchanged since.

    An edit to the title or notes leaves no thread entry, so it shows as the task changing after the release.
    """
    task = call("GET", f"/api/tasks/{task_id}")
    events = task.get("events", [])
    if not events:
        return False
    newest = max(events, key=lambda event: event["id"])
    is_release = newest.get("kind") == "released" and newest.get("actor_name") == agent_name
    return is_release and _moment(task["updated_at"]) <= _moment(newest["at"])


def _moment(stamp: str) -> datetime:
    return datetime.fromisoformat(stamp)


def reasons_to_wake(work: dict[str, Any]) -> list[str]:
    """One plain line per thing waiting for the agent; empty when there is nothing."""
    agent_name = work["agent_name"]
    reasons = [f"you replied on task {task['id']} ({task['title'][:60]})" for task in work["answered"]]
    reasons += [
        f"task {task['id']} is still being worked on ({task['title'][:60]})"
        for task in work["in_progress"]
        if task["status"] == "working"
    ]
    reasons += [
        f"task {task['id']} is open ({task['title'][:60]})"
        for task in work["available"]
        if not given_back_by(task["id"], agent_name)
    ]
    return reasons


def _write_result(summary: str) -> None:
    run_dir = os.environ.get("ROUTINES_RUN_DIR")
    if run_dir:
        (Path(run_dir) / "result.json").write_text(json.dumps({"summary": summary}))


def wake() -> NoReturn:
    """Wake the routine's chat with /mlem-tasks and wait for its turn, exactly as `routines wake mlem-tasks` does:
    inside the routine's run, the chat's summary becomes the run's. Exits with the wake's status."""
    # The routines command (click, pydantic) loads only when there is something to wake the chat for.
    from imbue.imbue_common.logging import setup_logging

    from routines.cli import routines

    setup_logging(level=os.environ.get("ROUTINES_LOG_LEVEL", "INFO"))
    routines.main(args=["wake", SKILL_NAME], prog_name="routines")


def main(argv: list[str]) -> int:
    if "--help" in argv or "-h" in argv:
        print(__doc__)
        return 0
    is_dry_run = "--dry-run" in argv
    try:
        reasons = reasons_to_wake(call("GET", "/api/work"))
    except MlemApiError as e:
        print(f"Could not check mlem: {e}", file=sys.stderr)
        _write_result("Couldn't reach mlem to check it.")
        return 1
    if not reasons:
        print("Nothing new on mlem.")
        _write_result("Nothing new on mlem.")
        return 0
    print("Waking the agent: " + "; ".join(reasons))
    if is_dry_run:
        return 0
    sys.stdout.flush()
    wake()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
