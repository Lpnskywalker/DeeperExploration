"""Pure-Python helpers shared by the Blender UI and its tests."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any


SCHEMA_VERSION = 1


def discover_project_root(start: Path | None = None) -> Path | None:
    configured = os.environ.get("DEEPER_EXPLORATION_ROOT")
    candidates: list[Path] = []
    if configured:
        candidates.append(Path(configured))
    if start is not None:
        resolved = start.resolve()
        candidates.extend([resolved, *resolved.parents])
    candidates.extend(
        [
            Path.cwd(),
            Path.home() / "Documents" / "DeeperExploration",
        ]
    )
    for candidate in candidates:
        if (candidate / "pyproject.toml").is_file() and (
            candidate / "src" / "deep_explorer" / "pipeline.py"
        ).is_file():
            return candidate.resolve()
    return None


def default_python(project_root: Path | None) -> Path | None:
    if project_root is None:
        return None
    candidates = (
        project_root / ".venv" / "Scripts" / "python.exe",
        project_root / ".venv" / "bin" / "python",
    )
    return next((path for path in candidates if path.is_file()), None)


def worker_environment(project_root: Path) -> dict[str, str]:
    environment = os.environ.copy()
    source_directory = str(project_root / "src")
    current = environment.get("PYTHONPATH")
    environment["PYTHONPATH"] = (
        source_directory if not current else source_directory + os.pathsep + current
    )
    return environment


def worker_command(
    python_executable: Path,
    action: str,
    response_path: Path,
    request_path: Path | None = None,
) -> list[str]:
    command = [
        str(python_executable),
        "-m",
        "deep_explorer.blender_worker",
        action,
    ]
    if request_path is not None:
        command.extend(["--request", str(request_path)])
    command.extend(["--output", str(response_path)])
    return command


def make_conversion_request(
    source: Path,
    destination: Path,
    *,
    scale: float,
    axis_conversion: str,
    recalculate_normals: bool,
    reduction_percent: float,
    overwrite: bool,
    validate_after_write: bool,
) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "source": str(source),
        "destination": str(destination),
        "mesh": {
            "scale": scale,
            "axis_conversion": axis_conversion,
            "recalculate_normals": recalculate_normals,
            "reduction_percent": reduction_percent,
        },
        "overwrite": overwrite,
        "validate_after_write": validate_after_write,
    }


def write_json(path: Path, value: dict[str, Any]) -> None:
    path.write_text(json.dumps(value, indent=2), encoding="utf-8")


def read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("Backend response was not a JSON object")
    return value
