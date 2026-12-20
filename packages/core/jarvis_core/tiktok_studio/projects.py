"""Projets TikTok : chaque dossier contenant CLAUDE.md ou AGENTS.md est un projet."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_INSTRUCTIONS = ("CLAUDE.md", "AGENTS.md")


@dataclass(frozen=True)
class ProjectConfig:
    id: str
    path: Path
    name: str
    min_duration_s: float = 5.0
    max_duration_s: float | None = None
    checks: tuple[str, ...] = ()


def projects_root() -> Path:
    override = os.environ.get("JARVIS_TIKTOK_PROJECTS_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    return Path.home() / "Documents" / "projets" / "tiktok"


def _read_settings(folder: Path) -> dict[str, Any]:
    try:
        data = json.loads((folder / "jarvis.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _load(folder: Path) -> ProjectConfig:
    data = _read_settings(folder)
    name = data.get("name")
    minimum = _number(data.get("min_duration_s"))
    checks = data.get("checks")
    return ProjectConfig(
        id=folder.name,
        path=folder.resolve(),
        name=name.strip() if isinstance(name, str) and name.strip() else folder.name,
        min_duration_s=5.0 if minimum is None else minimum,
        max_duration_s=_number(data.get("max_duration_s")),
        checks=tuple(str(c) for c in checks) if isinstance(checks, list) else (),
    )


def discover_projects(root: Path) -> list[ProjectConfig]:
    """Sous-dossiers directs de `root` qui portent des instructions, triés par nom."""
    try:
        folders = sorted(root.iterdir(), key=lambda p: p.name)
        real_root = root.resolve()
    except OSError:
        return []
    return [
        _load(folder)
        for folder in folders
        if not folder.name.startswith(".")
        and folder.is_dir()
        and folder.resolve().is_relative_to(real_root)
        and any((folder / name).is_file() for name in _INSTRUCTIONS)
    ]


def get_project(root: Path, project_id: str) -> ProjectConfig | None:
    """Cherche parmi les projets détectés : l'identifiant ne sert jamais de chemin."""
    return next((p for p in discover_projects(root) if p.id == project_id), None)
