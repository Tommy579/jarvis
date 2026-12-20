"""Contrôle technique des vidéos, sur de petites vidéos générées par ffmpeg."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from jarvis_core.tiktok_studio.projects import ProjectConfig
from jarvis_core.tiktok_studio.video_checks import (
    _probe,
    check_video,
    extract_frames,
    make_light_copy,
)

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg absent")


def make_video(
    path: Path, *, size: str = "180x320", seconds: float = 6, audio: bool = True, vf: str = "null"
) -> Path:
    cmd = ["ffmpeg", "-v", "error", "-y"]
    cmd += ["-f", "lavfi", "-i", f"testsrc2=s={size}:r=10:d={seconds}"]
    if audio:
        cmd += ["-f", "lavfi", "-i", f"sine=d={seconds}"]
    cmd += ["-vf", vf, "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(path)]
    subprocess.run(cmd, check=True)
    return path


@pytest.fixture
def project(tmp_path: Path) -> ProjectConfig:
    return ProjectConfig(id="a", path=tmp_path, name="A")


async def test_valid_vertical_video_has_no_blocking(tmp_path: Path, project: ProjectConfig) -> None:
    report = await check_video(make_video(tmp_path / "v.mp4"), project)
    assert report.blocking == []
    assert report.duration_s == pytest.approx(6, abs=0.3)


@pytest.mark.parametrize(
    ("options", "word"),
    [({"size": "320x180"}, "format"), ({"audio": False}, "son"), ({"seconds": 2}, "durée")],
)
async def test_blocking_problems(
    tmp_path: Path, project: ProjectConfig, options: dict, word: str
) -> None:
    report = await check_video(make_video(tmp_path / "v.mp4", **options), project)
    assert len(report.blocking) == 1
    assert word in report.blocking[0].lower()


async def test_too_long_blocks(tmp_path: Path) -> None:
    project = ProjectConfig(id="a", path=tmp_path, name="A", max_duration_s=5.5)
    report = await check_video(make_video(tmp_path / "v.mp4"), project)
    assert "durée" in report.blocking[0].lower()


async def test_corrupt_file_blocks_without_raising(tmp_path: Path, project: ProjectConfig) -> None:
    broken = tmp_path / "v.mp4"
    broken.write_bytes(b"pas une video")
    report = await check_video(broken, project)
    assert "illisible" in report.blocking[0].lower()


async def test_truncated_file_blocks(tmp_path: Path, project: ProjectConfig) -> None:
    video = make_video(tmp_path / "v.mkv")
    data = bytearray(video.read_bytes())
    data[len(data) // 3 : 2 * len(data) // 3] = bytes(len(data) // 3)
    video.write_bytes(data[: 2 * len(data) // 3])
    report = await check_video(video, project)
    assert report.blocking


async def test_black_passage_is_hint_not_blocking(tmp_path: Path, project: ProjectConfig) -> None:
    video = make_video(tmp_path / "v.mp4", vf="drawbox=c=black:t=fill:enable='between(t,2,3)'")
    report = await check_video(video, project)
    assert report.blocking == []
    assert any("noir" in h and "0:02" in h for h in report.hints)


async def test_extract_frames_bounded_and_sorted(tmp_path: Path) -> None:
    video = make_video(tmp_path / "v.mp4")
    frames = await extract_frames(video, tmp_path / "f", max_frames=2)
    assert len(frames) == 2
    frames = await extract_frames(video, tmp_path / "g")
    times = [t for t, _ in frames]
    assert 3 <= len(times) <= 60
    assert times == sorted(set(times))
    assert all(p.stat().st_size > 0 for _, p in frames)


async def test_extract_frames_one_per_shot(tmp_path: Path) -> None:
    # 10 plans d'une seconde de couleurs très différentes
    colors = ["red", "blue", "white", "black", "yellow"] * 2
    vf = ",".join(
        f"drawbox=c={c}:t=fill:enable='between(t,{i},{i}.95)'" for i, c in enumerate(colors)
    )
    video = make_video(tmp_path / "v.mp4", seconds=10, vf=vf)
    times = [t for t, _ in await extract_frames(video, tmp_path / "f")]
    assert len(times) >= 9
    assert any(0.2 < t < 0.8 for t in times)


async def test_light_copy_keeps_duration_and_sound_but_shrinks(tmp_path: Path) -> None:
    video = make_video(tmp_path / "v.mp4", size="1080x1920", seconds=2)
    copy = await make_light_copy(video, tmp_path / "copie.mp4")
    assert copy.stat().st_size < video.stat().st_size
    info = await _probe(copy)
    assert float(info["format"]["duration"]) == pytest.approx(2, abs=0.2)
    assert {s["codec_type"] for s in info["streams"]} == {"video", "audio"}


async def test_light_copy_of_a_broken_file_is_an_error(tmp_path: Path) -> None:
    (tmp_path / "v.mp4").write_bytes(b"pas une video")
    with pytest.raises(RuntimeError):
        await make_light_copy(tmp_path / "v.mp4", tmp_path / "copie.mp4")
