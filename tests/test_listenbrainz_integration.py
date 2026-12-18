import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from jarvis_core.api.server import JarvisCoreState, create_app
from jarvis_core.integrations.lifestyle import ListenBrainzIntegration
from jarvis_core.memory.schema import MemoryDatabase
from jarvis_core.tools.integrations import IntegrationToolkit, MusicTasteProfileArgs
from jarvis_core.tools.registry import ToolRegistry

ROOT_DIR = Path(__file__).resolve().parents[1]


def _mock_listenbrainz_transport() -> httpx.MockTransport:
    def _handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/artists"):
            payload: dict[str, Any] = {
                "payload": {
                    "artists": [
                        {"artist_name": "Daft Punk", "listen_count": 120},
                        {"artist_name": "Justice", "listen_count": 85},
                    ]
                }
            }
        elif path.endswith("/recordings"):
            payload = {
                "payload": {
                    "recordings": [
                        {
                            "track_name": "Veridis Quo",
                            "artist_name": "Daft Punk",
                            "listen_count": 45,
                        }
                    ]
                }
            }
        elif path.endswith("/listens"):
            payload = {
                "payload": {
                    "listens": [
                        {
                            "track_metadata": {
                                "track_name": "Genesis",
                                "artist_name": "Justice",
                            }
                        }
                    ]
                }
            }
        else:
            return httpx.Response(404, text="{}")
        return httpx.Response(200, text=json.dumps(payload))

    return httpx.MockTransport(_handler)


async def test_analyze_taste_and_sync(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LISTENBRAINZ_USERNAME", "tom_apple")
    integration = ListenBrainzIntegration(enabled=True)
    assert integration.connected is True

    async with httpx.AsyncClient(transport=_mock_listenbrainz_transport()) as client:
        res = await integration.analyze_taste(period="3month", limit=5, client=client)

    assert res["ok"] is True
    assert res["username"] == "tom_apple"
    assert res["period"] == "quarter"
    assert [a["name"] for a in res["top_artists"]] == ["Daft Punk", "Justice"]
    assert res["top_tracks"][0]["name"] == "Veridis Quo"
    assert res["recent_tracks"][0]["name"] == "Genesis"
    assert "Daft Punk" in res["summary"]

    db = MemoryDatabase(tmp_path / "jarvis.db")
    monkeypatch.setattr(
        integration,
        "analyze_taste",
        lambda period="quarter", limit=10: _fake_taste_result(),
    )
    sync_res = await integration.sync(db)
    assert sync_res["ok"] is True
    facts = db.list_facts(query="Daft Punk")
    assert any(f.predicate == "gouts_musicaux" and f.source == "listenbrainz" for f in facts)


async def _fake_taste_result() -> dict[str, Any]:
    return {
        "ok": True,
        "username": "tom_apple",
        "period": "quarter",
        "top_artists": [{"name": "Daft Punk", "playcount": 120}],
        "top_tracks": [{"name": "Veridis Quo", "artist": "Daft Punk", "playcount": 45}],
        "recent_tracks": [],
        "summary": "Artistes favoris (quarter) : Daft Punk ; Titres recents/favoris : Veridis Quo",
    }


async def test_music_taste_profile_tool_registered(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LISTENBRAINZ_USERNAME", "tom_apple")

    async def _patched_analyze(
        self: ListenBrainzIntegration, period: str = "quarter", limit: int = 10
    ) -> dict[str, Any]:
        return await _fake_taste_result()

    monkeypatch.setattr(ListenBrainzIntegration, "analyze_taste", _patched_analyze)

    registry = ToolRegistry()
    toolkit = IntegrationToolkit()
    toolkit.register_all(registry)
    assert "music_taste_profile" in registry._tools

    out = await toolkit.music_taste_profile(MusicTasteProfileArgs(period="1month", limit=5))
    assert out["ok"] is True
    assert out["top_artists"][0]["name"] == "Daft Punk"


def test_configure_listenbrainz_endpoint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JARVIS_API_TOKEN", "test-lb-token")
    monkeypatch.setenv("JARVIS_ENV_PATH", str(tmp_path / ".env"))
    state = JarvisCoreState(
        data_dir=tmp_path / "data",
        config_dir=ROOT_DIR / "config",
        legacy_profile_path=tmp_path / "none.json",
    )
    client = TestClient(create_app(state))
    headers = {"Authorization": "Bearer test-lb-token"}

    resp = client.post(
        "/api/integrations/listenbrainz/configure",
        headers=headers,
        json={"url": "https://listenbrainz.org/user/tom_music/"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["id"] == "listenbrainz"
    assert data["connected"] is True

    resp2 = client.post(
        "/api/integrations/listenbrainz/configure",
        headers=headers,
        json={"client_id": "@tom_autre", "token": "opt-token"},
    )
    assert resp2.status_code == 200
    assert resp2.json()["connected"] is True
