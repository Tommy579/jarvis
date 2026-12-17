import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from jarvis_core.api.server import JarvisCoreState, create_app
from jarvis_core.integrations.lifestyle import LastFmIntegration
from jarvis_core.memory.schema import MemoryDatabase
from jarvis_core.tools.integrations import IntegrationToolkit, MusicTasteProfileArgs
from jarvis_core.tools.registry import ToolRegistry

ROOT_DIR = Path(__file__).resolve().parents[1]


def _mock_lastfm_transport() -> httpx.MockTransport:
    def _handler(request: httpx.Request) -> httpx.Response:
        method = request.url.params.get("method", "")
        if method == "user.gettopartists":
            payload: dict[str, Any] = {
                "topartists": {
                    "artist": [
                        {"name": "Daft Punk", "playcount": "120"},
                        {"name": "Justice", "playcount": "85"},
                    ]
                }
            }
        elif method == "user.gettoptracks":
            payload = {
                "toptracks": {
                    "track": [
                        {"name": "Veridis Quo", "playcount": "45", "artist": {"name": "Daft Punk"}}
                    ]
                }
            }
        elif method == "user.getrecenttracks":
            payload = {
                "recenttracks": {
                    "track": [
                        {"name": "Genesis", "artist": {"#text": "Justice"}}
                    ]
                }
            }
        elif method == "artist.gettoptags":
            payload = {
                "toptags": {
                    "tag": [
                        {"name": "electronic", "count": 100},
                        {"name": "french house", "count": 80},
                        {"name": "seen live", "count": 50},
                    ]
                }
            }
        else:
            payload = {"error": 3, "message": "Invalid Method"}
        return httpx.Response(200, text=json.dumps(payload))

    return httpx.MockTransport(_handler)


async def test_analyze_taste_and_sync(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LASTFM_API_KEY", "lfm-key-123")
    monkeypatch.setenv("LASTFM_USERNAME", "tom_apple")
    integration = LastFmIntegration(enabled=True)
    assert integration.connected is True

    async with httpx.AsyncClient(transport=_mock_lastfm_transport()) as client:
        res = await integration.analyze_taste(period="3month", limit=5, client=client)

    assert res["ok"] is True
    assert res["username"] == "tom_apple"
    assert [a["name"] for a in res["top_artists"]] == ["Daft Punk", "Justice"]
    assert res["top_tracks"][0]["name"] == "Veridis Quo"
    assert res["recent_tracks"][0]["name"] == "Genesis"
    assert "electronic" in res["top_genres"]
    assert "seen live" not in res["top_genres"]
    assert "Daft Punk" in res["summary"]

    db = MemoryDatabase(tmp_path / "jarvis.db")
    monkeypatch.setattr(
        integration,
        "analyze_taste",
        lambda period="3month", limit=10: _fake_taste_result(),
    )
    sync_res = await integration.sync(db)
    assert sync_res["ok"] is True
    facts = db.list_facts(query="Daft Punk")
    assert any(f.predicate == "gouts_musicaux" and f.source == "lastfm" for f in facts)


async def _fake_taste_result() -> dict[str, Any]:
    return {
        "ok": True,
        "username": "tom_apple",
        "period": "3month",
        "top_artists": [{"name": "Daft Punk", "playcount": 120}],
        "top_tracks": [],
        "recent_tracks": [],
        "top_genres": ["electronic"],
        "summary": "Artistes favoris (3month) : Daft Punk ; Genres dominants : electronic",
    }


async def test_music_taste_profile_tool_registered(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LASTFM_API_KEY", "lfm-key-123")
    monkeypatch.setenv("LASTFM_USERNAME", "tom_apple")

    async def _patched_analyze(self: LastFmIntegration, period: str = "3month", limit: int = 10) -> dict[str, Any]:
        return await _fake_taste_result()

    monkeypatch.setattr(LastFmIntegration, "analyze_taste", _patched_analyze)

    registry = ToolRegistry()
    toolkit = IntegrationToolkit()
    toolkit.register_all(registry)
    assert "music_taste_profile" in registry._tools

    out = await toolkit.music_taste_profile(MusicTasteProfileArgs(period="1month", limit=5))
    assert out["ok"] is True
    assert out["top_artists"][0]["name"] == "Daft Punk"


def test_configure_lastfm_endpoint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JARVIS_API_TOKEN", "test-lfm-token")
    monkeypatch.setenv("JARVIS_ENV_PATH", str(tmp_path / ".env"))
    state = JarvisCoreState(
        data_dir=tmp_path / "data",
        config_dir=ROOT_DIR / "config",
        legacy_profile_path=tmp_path / "none.json",
    )
    client = TestClient(create_app(state))
    headers = {"Authorization": "Bearer test-lfm-token"}

    resp = client.post(
        "/api/integrations/lastfm/configure",
        headers=headers,
        json={"token": "api-abc", "url": "https://www.last.fm/user/tom_music/"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["id"] == "lastfm"
    assert data["connected"] is True

    resp2 = client.post(
        "/api/integrations/lastfm/configure",
        headers=headers,
        json={"client_id": "@tom_autre"},
    )
    assert resp2.status_code == 200
    assert resp2.json()["connected"] is True
