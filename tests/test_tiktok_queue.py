"""File d'attente des vidéos TikTok prêtes à publier."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from jarvis_core.integrations.tiktok_queue import (
    list_ready,
    move_to_published,
    published_dir,
    ready_dir,
    resolve_ready_video,
    write_sidecar,
)


def _video(data_dir: Path, name: str, size: int = 10) -> Path:
    p = ready_dir(data_dir) / name
    p.write_bytes(b"\x00" * size)
    return p


def test_list_ready_reads_sidecar_and_ignores_non_video(tmp_path: Path) -> None:
    _video(tmp_path, "b.mp4", 20)
    _video(tmp_path, "a.mov")
    (ready_dir(tmp_path) / "notes.txt").write_text("x")
    (ready_dir(tmp_path) / "b.json").write_text(json.dumps({"caption": "Hi", "is_aigc": False}))

    videos = list_ready(tmp_path)

    assert [v.name for v in videos] == ["a.mov", "b.mp4"]
    assert videos[0].caption == "" and videos[0].is_aigc is True
    assert videos[1].caption == "Hi" and videos[1].is_aigc is False
    assert videos[1].size_bytes == 20


@pytest.mark.parametrize(
    "name", ["../.env", "/etc/passwd", ".hidden.mp4", "notes.txt", "absent.mp4", "sub/x.mp4"]
)
def test_resolve_rejects_traversal(tmp_path: Path, name: str) -> None:
    _video(tmp_path, "ok.mp4")
    (ready_dir(tmp_path) / ".hidden.mp4").write_bytes(b"x")
    (ready_dir(tmp_path) / "notes.txt").write_text("x")
    with pytest.raises(FileNotFoundError):
        resolve_ready_video(tmp_path, name)
    assert resolve_ready_video(tmp_path, "ok.mp4") == ready_dir(tmp_path) / "ok.mp4"


def test_write_sidecar_roundtrip(tmp_path: Path) -> None:
    _video(tmp_path, "v.mp4")
    path = write_sidecar(tmp_path, "v.mp4", caption="Blocky #fun", is_aigc=True)
    assert path == ready_dir(tmp_path) / "v.json"
    video = list_ready(tmp_path)[0]
    assert video.caption == "Blocky #fun" and video.is_aigc is True


def test_write_sidecar_requires_ready_video(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        write_sidecar(tmp_path, "absent.mp4", caption="x", is_aigc=True)


def test_move_to_published_is_idempotent(tmp_path: Path) -> None:
    _video(tmp_path, "v.mp4")
    write_sidecar(tmp_path, "v.mp4", caption="c", is_aigc=True)

    assert move_to_published(tmp_path, "v.mp4", {"publish_id": "p~1"}) is True
    assert move_to_published(tmp_path, "v.mp4", {"publish_id": "p~1"}) is False

    assert not (ready_dir(tmp_path) / "v.mp4").exists()
    assert (published_dir(tmp_path) / "v.mp4").exists()
    meta = json.loads((published_dir(tmp_path) / "v.json").read_text())
    assert meta["publish_id"] == "p~1" and meta["caption"] == "c"
