"""Contrôle technique d'une vidéo et extraction d'images nettes, avec ffprobe et ffmpeg."""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .projects import ProjectConfig

_TIMEOUT_S = 300.0
_RATIO = 9 / 16
_MIN_SHOTS = 8


@dataclass(frozen=True)
class TechnicalReport:
    blocking: list[str] = field(default_factory=list)
    hints: list[str] = field(default_factory=list)
    duration_s: float = 0.0


def format_time(seconds: float) -> str:
    return f"{int(seconds) // 60}:{int(seconds) % 60:02d}"


async def _exec(*cmd: str) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), _TIMEOUT_S)
    except BaseException:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
        raise
    return proc.returncode or 0, out.decode(errors="replace"), err.decode(errors="replace")


async def _probe(path: Path) -> dict:
    code, out, err = await _exec(
        "ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)
    )
    if code != 0:
        raise ValueError(err.strip() or "ffprobe a échoué")
    return json.loads(out)


def _ranges(log: str, name: str) -> list[float]:
    return [max(0.0, float(v)) for v in re.findall(rf"{name}_start: ?(-?[\d.]+)", log)]


async def check_video(path: Path, project: ProjectConfig) -> TechnicalReport:
    try:
        data = await _probe(path)
        streams = data.get("streams") or []
        video = next(s for s in streams if s.get("codec_type") == "video")
        duration = float(data["format"]["duration"])
        ratio = int(video["width"]) / int(video["height"])
    except FileNotFoundError:
        raise
    except (StopIteration, ValueError, KeyError, ZeroDivisionError, TimeoutError):
        return TechnicalReport(blocking=["Fichier vidéo illisible."])

    blocking: list[str] = []
    if abs(ratio - _RATIO) / _RATIO > 0.01:
        blocking.append(f"Mauvais format : {video['width']}x{video['height']} au lieu de 9:16.")
    has_audio = any(s.get("codec_type") == "audio" for s in streams)
    if not has_audio:
        blocking.append("Aucun son dans la vidéo.")
    if duration < project.min_duration_s:
        blocking.append(
            f"Durée trop courte : {duration:.0f} s, minimum {project.min_duration_s:.0f} s."
        )
    if project.max_duration_s is not None and duration > project.max_duration_s:
        blocking.append(
            f"Durée trop longue : {duration:.0f} s, maximum {project.max_duration_s:.0f} s."
        )

    cmd = ["ffmpeg", "-hide_banner", "-nostats", "-progress", "pipe:1", "-i", str(path)]
    cmd += ["-vf", "blackdetect=d=0.3,freezedetect=d=1.5"]
    if has_audio:
        cmd += ["-af", "silencedetect=d=2"]
    try:
        code, progress, log = await _exec(*cmd, "-f", "null", "/dev/null")
    except TimeoutError:
        return TechnicalReport(
            [*blocking, "Fichier vidéo illisible : décodage bloqué."], [], duration
        )
    decoded = [int(v) / 1_000_000 for v in re.findall(r"out_time_us=(\d+)", progress)]
    truncated = not decoded or decoded[-1] < duration - 1.0
    if (
        code != 0
        or truncated
        or re.search(r"Error (submitting|while decoding)|Invalid data found", log)
    ):
        blocking.append("Fichier vidéo illisible : erreurs de décodage.")

    blacks = [float(v) for v in re.findall(r"black_start:([\d.]+)", log)]
    hints = [f"Image noire à {format_time(t)}" for t in blacks]
    hints += [f"Image figée à {format_time(t)}" for t in _ranges(log, "freeze")]
    hints += [f"Silence à {format_time(t)}" for t in _ranges(log, "silence")]
    return TechnicalReport(blocking, hints, duration)


async def _sample_times(path: Path, max_frames: int) -> list[float]:
    duration = float((await _probe(path))["format"]["duration"])
    _, _, log = await _exec(
        "ffmpeg", "-hide_banner", "-nostats", "-i", str(path),
        "-vf", "select='gt(scene,0.3)',showinfo", "-an", "-f", "null", "-",
    )  # fmt: skip
    cuts = [float(v) for v in re.findall(r"pts_time:([\d.]+)", log)]
    bounds = [0.0, *cuts, duration]
    times = [(a + b) / 2 for a, b in zip(bounds, bounds[1:], strict=False) if b - a > 0.1]
    if len(times) < _MIN_SHOTS:
        times = [t + 1.0 for t in range(0, max(1, int(duration)), 2) if t + 1.0 < duration] or [
            duration / 2
        ]
    if len(times) > max_frames:
        step = len(times) / max_frames
        times = [times[int(i * step)] for i in range(max_frames)]
    return times


async def extract_frames(
    path: Path, out_dir: Path, *, max_frames: int = 60
) -> list[tuple[float, Path]]:
    """Une image au milieu de chaque plan, ou toutes les 2 s si les plans sont peu nombreux."""
    out_dir.mkdir(parents=True, exist_ok=True)
    slots = asyncio.Semaphore(3)

    async def grab(index: int, moment: float) -> tuple[float, Path] | None:
        target = out_dir / f"{index:03d}.jpg"
        async with slots:
            await _exec(
                "ffmpeg", "-v", "error", "-y", "-ss", f"{moment:.3f}", "-i", str(path),
                "-frames:v", "1", "-vf", "scale=720:-2", "-q:v", "3", str(target),
            )  # fmt: skip
        return (moment, target) if target.is_file() else None

    times = await _sample_times(path, max_frames)
    grabbed = await asyncio.gather(*(grab(i, t) for i, t in enumerate(times)))
    return [frame for frame in grabbed if frame is not None]


async def make_light_copy(path: Path, target: Path) -> Path:
    """Copie réduite, même durée et même son : Gemini la lit aussi bien, l'envoi est bien plus court."""
    code, _, log = await _exec(
        "ffmpeg", "-v", "error", "-y", "-i", str(path), "-vf", "scale=-2:min(1280\\,ih)",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-pix_fmt", "yuv420p",
        "-maxrate", "1200k", "-bufsize", "2400k", "-c:a", "aac", "-b:a", "64k", str(target),
    )  # fmt: skip
    if code != 0:
        raise RuntimeError(f"Copie de contrôle impossible : {log.strip()[-200:]}")
    return target
