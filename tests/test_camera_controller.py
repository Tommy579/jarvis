"""Tests du CameraController : affichage a frequence max et analyse bridee a 1 Hz."""

from __future__ import annotations

import base64

from jarvis_core.api.server import CameraController


def test_camera_controller_separates_display_fps_and_1hz_analysis() -> None:
    cam = CameraController(analysis_interval_seconds=1.0)

    # Frame 1 a t=10.0s : mise a jour affichage ET analyse
    cam._store_frame(b"frame-1", now_mono=10.0)
    assert cam.get_jpeg() == b"frame-1"
    assert cam.get_analysis_jpeg() == b"frame-1"
    assert base64.b64decode(cam.get_base64() or "") == b"frame-1"

    # Frame 2 a t=10.033s (30fps) : affichage mis a jour immediatement, analyse reste a frame-1
    cam._store_frame(b"frame-2", now_mono=10.033)
    assert cam.get_jpeg() == b"frame-2"
    assert cam.get_analysis_jpeg() == b"frame-1"

    # Frame 3 a t=10.5s : affichage mis a jour, analyse toujours a 1 Hz
    cam._store_frame(b"frame-3", now_mono=10.5)
    assert cam.get_jpeg() == b"frame-3"
    assert cam.get_analysis_jpeg() == b"frame-1"

    # Frame 4 a t=11.01s (>= 1s ecoulee) : analyse rafraichie
    cam._store_frame(b"frame-4", now_mono=11.01)
    assert cam.get_jpeg() == b"frame-4"
    assert cam.get_analysis_jpeg() == b"frame-4"
    assert base64.b64decode(cam.get_base64() or "") == b"frame-4"
