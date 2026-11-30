"""Reglage de la vitesse de lecture (TTS) : API, persistance et application."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from jarvis_core import tts
from jarvis_core.api.server import JarvisCoreState, create_app

ROOT_DIR = Path(__file__).resolve().parents[1]


def _app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, token: str = "tok-tts"):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("JARVIS_ENV_PATH", str(tmp_path / ".env"))
    monkeypatch.setenv("JARVIS_API_TOKEN", token)
    monkeypatch.delenv("GEMINI_TTS_SPEED", raising=False)
    state = JarvisCoreState(
        data_dir=tmp_path / "data",
        config_dir=ROOT_DIR / "config",
        legacy_profile_path=tmp_path / "none.json",
    )
    return create_app(state), state


def test_get_tts_settings_returns_default(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app, _ = _app(tmp_path, monkeypatch)
    with TestClient(app) as client:
        res = client.get("/api/voice/settings", headers={"Authorization": "Bearer tok-tts"})
        assert res.status_code == 200
        assert res.json()["speed"] == pytest.approx(1.4)


def test_put_tts_settings_applies_to_synthesis(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, state = _app(tmp_path, monkeypatch)
    headers = {"Authorization": "Bearer tok-tts"}
    with TestClient(app) as client:
        res = client.put("/api/voice/settings", headers=headers, json={"speed": 1.15})
        assert res.status_code == 200
        assert res.json()["speed"] == pytest.approx(1.15)
        # Le module TTS utilise immediatement la nouvelle valeur (GUI + Telegram).
        assert tts._tts_speed() == pytest.approx(1.15)
    # Persiste en base : un redemarrage relit la valeur.
    assert state.db.get_setting(tts.TTS_SETTINGS_KEY) is not None


def test_tts_speed_is_clamped_to_supported_range(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pydantic refuse hors bornes : l'API ne peut pas recevoir 5.0."""
    app, _ = _app(tmp_path, monkeypatch)
    headers = {"Authorization": "Bearer tok-tts"}
    with TestClient(app) as client:
        too_fast = client.put("/api/voice/settings", headers=headers, json={"speed": 5.0})
        assert too_fast.status_code == 422
        too_slow = client.put("/api/voice/settings", headers=headers, json={"speed": 0.1})
        assert too_slow.status_code == 422
        # La borne interne reste defensive meme si on court-circuite Pydantic.
        assert tts.clamp_speed(9.0) == 2.0
        assert tts.clamp_speed(0.01) == 0.5


def test_tts_speed_survives_restart(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app1, _ = _app(tmp_path, monkeypatch)
    headers = {"Authorization": "Bearer tok-tts"}
    with TestClient(app1) as client:
        client.put("/api/voice/settings", headers=headers, json={"speed": 1.25})

    monkeypatch.setenv("GEMINI_TTS_SPEED", "1.9")  # l'env ne doit pas ecraser le choix GUI
    app2, _ = _app(tmp_path, monkeypatch)
    with TestClient(app2) as client:
        res = client.get("/api/voice/settings", headers=headers)
        assert res.json()["speed"] == pytest.approx(1.25)
        assert tts._tts_speed() == pytest.approx(1.25)
