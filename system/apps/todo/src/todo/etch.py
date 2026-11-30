"""Where etch is: the design-chat app whose projects are mlem's projects (the same project ids).

etch's page for a project is etch's own address with ``?project=<id>``. Its address is mlem's own as the browser
reached it with the first label swapped for etch's label in the workspace's app registry, read on every request (no
etch in the registry, no link). A page reached by a bare host (localhost, an IP address) goes to the address the
registry gives etch inside the workspace instead.
"""

import ipaddress
import tomllib
from typing import Final

from todo import agent_keys

ETCH_APP_NAME: Final[str] = "etch"


def etch_entry() -> dict | None:
    """etch's row in the workspace's app registry, or None when there is no etch."""
    try:
        registry = tomllib.loads(agent_keys.APPS_REGISTRY.read_text())
    except (OSError, tomllib.TOMLDecodeError):
        return None
    for entry in registry.get("apps", []):
        if isinstance(entry, dict) and entry.get("name") == ETCH_APP_NAME and entry.get("label"):
            return entry
    return None


def _is_bare(hostname: str) -> bool:
    if "." not in hostname:
        return True
    try:
        ipaddress.ip_address(hostname)
    except ValueError:
        return False
    return True


def etch_origin(host: str, scheme: str) -> str | None:
    """etch's address beside mlem's ``host`` (as the request named it, port and all), or None with no etch."""
    entry = etch_entry()
    if entry is None:
        return None
    hostname = host.rsplit(":", 1)[0] if not host.startswith("[") else host
    if not host or _is_bare(hostname.strip("[]")):
        url = str(entry.get("url") or "")
        return url.rstrip("/") or None
    rest = host.split(".", 1)[1]
    return f"{scheme}://{entry['label']}.{rest}"


def etch_project_link(origin: str | None, project_id: int) -> str | None:
    return f"{origin}/?project={project_id}" if origin else None
