"""What a project's designs look like now: the screenshots etch puts on the project's page in mlem.

Each project keeps its designs (one per etch design, by etch's ``design_key``) in a folder of its own under the app's
data: an ``index.json`` naming each design, its stage and link, and its screenshots, which are PNG files beside it
(never sqlite rows). Putting a design replaces its screenshots; deleting it removes them.
"""

import hashlib
import json
import secrets
import shutil
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Final

from todo.pictures import Picture

INDEX_NAME: Final[str] = "index.json"


class DesignNotFoundError(Exception):
    """The project has no design by that key."""


def _folder_name(design_key: str) -> str:
    """A folder name for a design key, whatever the key holds (etch's keys may be tldraw ids, "shape:abc")."""
    return hashlib.sha256(design_key.encode()).hexdigest()[:16]


class ProjectScreens:
    """Every project's designs and their screenshots, under one folder."""

    def __init__(self, folder: Path) -> None:
        self._folder = folder
        self._lock = threading.Lock()

    def _project_folder(self, project_id: int) -> Path:
        return self._folder / str(project_id)

    def _read_index(self, project_id: int) -> list[dict[str, Any]]:
        try:
            raw = json.loads((self._project_folder(project_id) / INDEX_NAME).read_text())
        except (OSError, ValueError):
            return []
        return raw if isinstance(raw, list) else []

    def _write_index(self, project_id: int, designs: list[dict[str, Any]]) -> None:
        folder = self._project_folder(project_id)
        folder.mkdir(parents=True, exist_ok=True)
        temporary = folder / f".{INDEX_NAME}.{secrets.token_hex(4)}"
        temporary.write_text(json.dumps(designs, indent=1))
        temporary.replace(folder / INDEX_NAME)

    def designs(self, project_id: int) -> list[dict[str, Any]]:
        """A project's designs as kept, in the order first put: design_key, design_name, stage, link, updated_at and
        screenshots (each a file name, caption, width and height)."""
        with self._lock:
            return self._read_index(project_id)

    def put(
        self,
        project_id: int,
        design_key: str,
        design_name: str,
        stage: str,
        link: str | None,
        screenshots: list[tuple[Picture, str]],
        now: datetime,
    ) -> dict[str, Any]:
        """Keep a design's screenshots, replacing the ones it had."""
        with self._lock:
            designs = self._read_index(project_id)
            folder = self._project_folder(project_id) / _folder_name(design_key)
            if folder.exists():
                shutil.rmtree(folder)
            folder.mkdir(parents=True)
            batch = secrets.token_hex(4)
            kept = []
            for number, (picture, caption) in enumerate(screenshots, start=1):
                name = f"{number}-{batch}.png"
                (folder / name).write_bytes(picture.data)
                kept.append({"file": name, "caption": caption, "width": picture.width, "height": picture.height})
            design = {
                "design_key": design_key, "design_name": design_name, "stage": stage, "link": link,
                "updated_at": now.isoformat(timespec="seconds"), "screenshots": kept,
            }
            index = next((at for at, known in enumerate(designs) if known.get("design_key") == design_key), None)
            if index is None:
                designs.append(design)
            else:
                designs[index] = design
            self._write_index(project_id, designs)
            return design

    def delete(self, project_id: int, design_key: str) -> None:
        with self._lock:
            designs = self._read_index(project_id)
            if not any(known.get("design_key") == design_key for known in designs):
                raise DesignNotFoundError(f"Project {project_id} has no design “{design_key}”.")
            shutil.rmtree(self._project_folder(project_id) / _folder_name(design_key), ignore_errors=True)
            self._write_index(project_id, [known for known in designs if known.get("design_key") != design_key])

    def screenshot_path(self, project_id: int, design_key: str, file_name: str) -> Path | None:
        """Where one screenshot is, when the design has a screenshot by that name."""
        with self._lock:
            for known in self._read_index(project_id):
                if known.get("design_key") == design_key and any(shot.get("file") == file_name for shot in known.get("screenshots", [])):
                    path = self._project_folder(project_id) / _folder_name(design_key) / file_name
                    return path if path.is_file() else None
        return None

    def forget_project(self, project_id: int) -> None:
        with self._lock:
            shutil.rmtree(self._project_folder(project_id), ignore_errors=True)
