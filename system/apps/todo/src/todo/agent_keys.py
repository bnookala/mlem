"""Outside agents' keys to this list, through the workspace's own visiting-agent access.

A key is a visiting-agent grant scoped to this app alone: the share gateway admits a request that carries it, and
tells this app which agent sent it (``X-Imbue-Identity``). Minting, listing, and revoking go through the workspace's
``agent-access`` program, the same one the Imbue Studio Share panel uses. Paths are relative to the repo root, which
the service runs from.
"""

import json
import subprocess
import tomllib
from pathlib import Path

from todo.models import AgentAccess, AgentKey, Invite

APP_NAME = "todo"
AGENT_ACCESS_PROGRAM = Path(".venv/bin/agent-access")
APPS_REGISTRY = Path("data/.state/apps.toml")
# The domain the workspace was last shared under (the share gateway writes it; it outlives an unshare).
SHARE_DOMAIN_FILE = Path("data/.state/share_domain")
# Present exactly while the workspace is shared; only its existence is read.
SHARE_MATERIALS_FILE = Path("data/.secrets/share.env")


class AgentAccessError(Exception):
    """The workspace's agent-access program refused or failed; the message says why."""


def _run(arguments: list[str]) -> dict[str, object]:
    try:
        completed = subprocess.run(
            [str(AGENT_ACCESS_PROGRAM), *arguments, "--json"],
            capture_output=True,
            text=True,
            timeout=60,
            stdin=subprocess.DEVNULL,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise AgentAccessError(f"The workspace's agent access could not be reached: {error}") from error
    if completed.returncode != 0:
        try:
            message = str(json.loads(completed.stderr)["error"])
        except (ValueError, KeyError, TypeError):
            message = completed.stderr.strip()[:300] or f"agent-access exited {completed.returncode}"
        raise AgentAccessError(message)
    try:
        answer = json.loads(completed.stdout)
    except ValueError as error:
        raise AgentAccessError(f"The workspace's agent access answered something unreadable: {error}") from error
    if not isinstance(answer, dict):
        raise AgentAccessError("The workspace's agent access answered something unreadable.")
    return answer


def _share_domain() -> str | None:
    try:
        domain = SHARE_DOMAIN_FILE.read_text().strip()
    except OSError:
        return None
    return domain or None


def public_origin() -> str | None:
    """This app's address on the internet, once the workspace has been shared."""
    domain = _share_domain()
    try:
        registry = tomllib.loads(APPS_REGISTRY.read_text())
    except (OSError, tomllib.TOMLDecodeError):
        return None
    for entry in registry.get("apps", []):
        if entry.get("name") == APP_NAME and entry.get("label") and domain:
            return f"https://{entry['label']}.{domain}"
    return None


def _holds_this_app(scope: object) -> bool:
    return isinstance(scope, list) and APP_NAME in scope


def describe_access() -> AgentAccess:
    origin = public_origin()
    listed = _run(["list"])
    agents_raw = listed.get("agents", [])
    assert isinstance(agents_raw, list)
    agents = [
        AgentKey(
            agent_id=str(entry["agent_id"]),
            name=str(entry["name"]),
            created_at=str(entry["created_at"]),
            expires_at=entry.get("expires_at"),
            last_seen_at=entry.get("last_seen_at"),
        )
        for entry in agents_raw
        if _holds_this_app(entry.get("scope"))
    ]
    return AgentAccess(
        is_published=SHARE_MATERIALS_FILE.exists(),
        public_origin=origin,
        mcp_url=f"{origin}/mcp" if origin else None,
        api_schema_url=f"{origin}/api/schema" if origin else None,
        agents=agents,
    )


def _connection_steps(origin: str, workspace_domain: str) -> str:
    """What the agent does after joining: connect to the list's MCP server or API, and how to work the list."""
    config_path = f"~/.config/imbue-workspace/{workspace_domain}/config.json"
    token = (
        f"$(node -p \"require(require('os').homedir() + '/.config/imbue-workspace/{workspace_domain}/config.json').token\")"
    )
    return f"""
Then connect to the to-do list. After joining, your access token is the "token" field of {config_path}; send it as
"Authorization: Bearer <token>" on every request to {origin}.

4. Add the list's MCP server (preferred). For Claude Code:
   claude mcp add --transport http todo {origin}/mcp --header "Authorization: Bearer {token}"
   Other MCP clients: a streamable HTTP server at {origin}/mcp with that Authorization header.
   Without MCP, use the HTTP API described at {origin}/api/schema with the same header (or `wsvisit get todo/<path>` for reads).

5. Work the list:
   - get_work (GET /api/work?wait=<seconds>) answers replies the owner sent you, the tasks you hold, and open tasks you may claim.
   - claim_task before you start a task, so no other agent works on it too.
   - post_update as you make progress. ask_question when only the owner can decide; the task waits on them, and their
     reply comes back to you through get_work. Several rounds of questions are fine, until the task is resolved.
   - complete_task with what you did (links, confirmation numbers), or release_task with the reason if you cannot do it.
   - A task you hold with no word from you for an hour goes back to open."""


def create_invite(granter: str, name_hint: str, expires_in_days: int | None) -> Invite:
    """A one-time code for a new agent, scoped to this list, and the full instructions to paste into the agent."""
    arguments = ["invite", "--granter", granter, "--scope", APP_NAME]
    if name_hint:
        arguments += ["--name-hint", name_hint]
    if expires_in_days is not None:
        arguments += ["--expires-in-days", str(expires_in_days)]
    minted = _run(arguments)
    origin = public_origin()
    domain = _share_domain()
    instructions = str(minted["instructions"]).rstrip()
    if origin and domain:
        instructions += "\n" + _connection_steps(origin, domain)
    return Invite(code=str(minted["code"]), expires_at=str(minted["expires_at"]), instructions=instructions)


def revoke(agent_id: str, revoker: str) -> tuple[str, str]:
    """Revoke an agent's key to this list; answers its id and name."""
    access = describe_access()
    if not any(agent.agent_id == agent_id for agent in access.agents):
        raise AgentAccessError("No agent with that id holds a key to this list.")
    revoked = _run(["revoke", agent_id, "--revoker", revoker, "--owner"])
    return str(revoked["revoked"]), str(revoked["name"])
