"""Dossiers TikTok « prêtes à publier » et « publiées » dans le dossier de données Jarvis."""

from __future__ import annotations

import json
import shutil
import subprocess  # nosec B404 - ffprobe avec arguments fixes, sans shell
from dataclasses import dataclass
from pathlib import Path
from typing import Any

VIDEO_SUFFIXES: tuple[str, ...] = (".mp4", ".mov", ".webm")


@dataclass(frozen=True)
class ReadyVideo:
    name: str
    size_bytes: int
    duration_sec: float | None
    caption: str
    is_aigc: bool


def _ensure(path: Path) -> Path:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def ready_dir(data_dir: Path) -> Path:
    return _ensure(Path(data_dir) / "tiktok" / "pretes")


def published_dir(data_dir: Path) -> Path:
    return _ensure(Path(data_dir) / "tiktok" / "publiees")


def _read_sidecar(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _duration(path: Path) -> float | None:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return None
    try:
        out = subprocess.run(  # nosec B603
            [
                ffprobe,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(path),
            ],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        return round(float(out.stdout.strip()), 2)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def resolve_ready_video(data_dir: Path, name: str) -> Path:
    """Renvoie le chemin d'une vidéo de `pretes/`, sans jamais sortir de ce dossier."""
    clean = name or ""
    if (
        not clean
        or "/" in clean
        or "\\" in clean
        or clean.startswith(".")
        or Path(clean).suffix.lower() not in VIDEO_SUFFIXES
    ):
        raise FileNotFoundError(name)
    folder = ready_dir(data_dir)
    path = folder / clean
    if path.parent != folder or not path.is_file():
        raise FileNotFoundError(name)
    return path


def list_ready(data_dir: Path) -> list[ReadyVideo]:
    videos: list[ReadyVideo] = []
    for path in sorted(ready_dir(data_dir).iterdir(), key=lambda p: p.name):
        if path.name.startswith(".") or not path.is_file():
            continue
        if path.suffix.lower() not in VIDEO_SUFFIXES:
            continue
        meta = _read_sidecar(path.with_suffix(".json"))
        videos.append(
            ReadyVideo(
                name=path.name,
                size_bytes=path.stat().st_size,
                duration_sec=_duration(path),
                caption=str(meta.get("caption") or ""),
                is_aigc=bool(meta.get("is_aigc", True)),
            )
        )
    return videos


def write_sidecar(data_dir: Path, name: str, *, caption: str, is_aigc: bool) -> Path:
    video = resolve_ready_video(data_dir, name)
    sidecar = video.with_suffix(".json")
    meta = _read_sidecar(sidecar)
    meta.update({"caption": caption, "is_aigc": bool(is_aigc)})
    sidecar.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return sidecar


def move_to_published(data_dir: Path, name: str, record: dict[str, Any]) -> bool:
    """Déplace la vidéo et son compagnon dans `publiees/`. Renvoie False si déjà fait."""
    try:
        video = resolve_ready_video(data_dir, name)
    except FileNotFoundError:
        return False
    target_dir = published_dir(data_dir)
    sidecar = video.with_suffix(".json")
    meta = _read_sidecar(sidecar)
    meta.update(record)
    shutil.move(str(video), str(target_dir / video.name))
    (target_dir / sidecar.name).write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    sidecar.unlink(missing_ok=True)
    return True
