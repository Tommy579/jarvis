"""Un message recu pendant un tour doit etre mis en file, pas annuler le tour en cours."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from jarvis_core.api.server import JarvisCoreState, create_app

ROOT = Path(__file__).resolve().parents[1]
TOKEN = "tok-queue-42"


def _app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("JARVIS_ENV_PATH", str(tmp_path / ".env"))
    monkeypatch.setenv("JARVIS_API_TOKEN", TOKEN)
    monkeypatch.delenv("JARVIS_ALLOW_INSECURE", raising=False)
    state = JarvisCoreState(
        data_dir=tmp_path / "data",
        config_dir=ROOT / "config",
        legacy_profile_path=tmp_path / "missing.json",
    )
    return create_app(state)


def test_ws_met_en_file_au_lieu_d_annuler(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app = _app(tmp_path, monkeypatch)
    started: list[str] = []
    finished: list[str] = []

    async def _fake_turn(self: Any, text: str, **kwargs: Any) -> Any:
        _ = (self, kwargs)
        started.append(text)
        await asyncio.sleep(0.15)
        finished.append(text)
        return None

    monkeypatch.setattr(JarvisCoreState, "run_chat_turn", _fake_turn)

    with TestClient(app) as client:
        client.get(f"/api/models?token={TOKEN}")  # bootstrap cookie de session
        with client.websocket_connect("/ws") as ws:
            assert ws.receive_json()["type"] == "state"
            ws.send_json({"type": "user.text", "payload": {"text": "premier"}})
            ws.send_json({"type": "user.text", "payload": {"text": "deuxieme"}})

            seen: list[str] = []
            for _ in range(10):
                event = ws.receive_json()
                seen.append(event["type"])
                if event["type"] == "turn.queued":
                    assert event["payload"]["text"] == "deuxieme"
                    assert event["payload"]["position"] == 1
                if len(finished) >= 2 and event["type"] == "state":
                    if event["payload"].get("value") == "idle":
                        break

    assert "turn.queued" in seen, f"aucun evenement de mise en file : {seen}"
    # Le premier tour n'a pas ete annule : il a ete au bout, puis le second a suivi.
    assert started == ["premier", "deuxieme"]
    assert finished == ["premier", "deuxieme"]


def test_ws_interruption_vide_la_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app = _app(tmp_path, monkeypatch)
    started: list[str] = []

    async def _slow_turn(self: Any, text: str, **kwargs: Any) -> Any:
        _ = (self, kwargs)
        started.append(text)
        await asyncio.sleep(2.0)
        return None

    monkeypatch.setattr(JarvisCoreState, "run_chat_turn", _slow_turn)

    with TestClient(app) as client:
        client.get(f"/api/models?token={TOKEN}")
        with client.websocket_connect("/ws") as ws:
            assert ws.receive_json()["type"] == "state"
            ws.send_json({"type": "user.text", "payload": {"text": "long"}})
            ws.send_json({"type": "user.text", "payload": {"text": "en_attente"}})
            # L'interruption annule le tour en cours et vide la file : le message
            # en attente ne doit jamais demarrer.
            ws.send_json({"type": "user.interrupt", "payload": {"reason": "user_cancel"}})
            for _ in range(6):
                event = ws.receive_json()
                if event["type"] == "state" and event["payload"].get("value") == "idle":
                    break
            ws.send_json({"type": "user.text", "payload": {"text": "apres"}})
            for _ in range(6):
                event = ws.receive_json()
                if event["type"] == "state" and event["payload"].get("value") == "idle":
                    break

    assert "en_attente" not in started
    assert "apres" in started
