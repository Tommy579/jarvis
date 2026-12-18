import json
import os
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from jarvis_core.api.server import JarvisCoreState, create_app
from jarvis_core.integrations.lifestyle import LibreFmIntegration
from jarvis_core.memory.schema import MemoryDatabase
from jarvis_core.tools.integrations import IntegrationToolkit, MusicTasteProfileArgs
from jarvis_core.tools.registry import ToolRegistry

ROOT_DIR = Path(__file__).resolve().parents[1]


def _mock_librefm_transport() -> httpx.MockTransport:
    def _handler(request: httpx.Request) -> httpx.Response:
        assert "api_key" not in request.url.params
        method = request.url.params.get("method")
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
            # Un seul resultat : l'API renvoie un objet, pas une liste.
            payload = {
                "toptracks": {
                    "track": {
                        "name": "Veridis Quo",
                        "playcount": "45",
                        "artist": {"name": "Daft Punk"},
                    }
                }
            }
        elif method == "user.getrecenttracks":
            payload = {
                "recenttracks": {"track": [{"name": "Genesis", "artist": {"#text": "Justice"}}]}
            }
        else:
            return httpx.Response(404, text="{}")
        return httpx.Response(200, text=json.dumps(payload))

    return httpx.MockTransport(_handler)


async def test_analyze_taste(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LIBREFM_USERNAME", "tom_apple")
    integration = LibreFmIntegration(enabled=True)
    assert integration.connected is True

    async with httpx.AsyncClient(transport=_mock_librefm_transport()) as client:
        res = await integration.analyze_taste(period="3month", limit=5, client=client)

    assert res["ok"] is True
    assert res["username"] == "tom_apple"
    assert [a["name"] for a in res["top_artists"]] == ["Daft Punk", "Justice"]
    assert res["top_tracks"] == [{"name": "Veridis Quo", "artist": "Daft Punk", "playcount": 45}]
    assert res["recent_tracks"][0] == {"name": "Genesis", "artist": "Justice"}
    assert "Daft Punk" in res["summary"]


async def test_rate_limited_returns_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LIBREFM_USERNAME", "tom_apple")
    transport = httpx.MockTransport(lambda r: httpx.Response(429, text="error code: 1015"))
    async with httpx.AsyncClient(transport=transport) as client:
        res = await LibreFmIntegration(enabled=True).analyze_taste(client=client)
    assert res["ok"] is False
    assert "limite" in res["error"]


def _fake_result(summary: str) -> Any:
    async def _fake(period: str = "3month", limit: int = 10) -> dict[str, Any]:
        return {
            "ok": True,
            "username": "tom_apple",
            "period": period,
            "top_artists": [{"name": "Daft Punk", "playcount": 120}],
            "top_tracks": [],
            "recent_tracks": [],
            "summary": summary,
        }

    return _fake


async def test_sync_keeps_a_single_active_fact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LIBREFM_USERNAME", "tom_apple")
    integration = LibreFmIntegration(enabled=True)
    db = MemoryDatabase(tmp_path / "jarvis.db")

    def active_facts() -> list[Any]:
        return [
            f
            for f in db.list_facts(category="preferences")
            if f.predicate == "gouts_musicaux" and f.source == "librefm"
        ]

    monkeypatch.setattr(integration, "analyze_taste", _fake_result("Artistes favoris : Daft Punk"))
    assert (await integration.sync(db))["ok"] is True
    assert (await integration.sync(db))["ok"] is True  # meme resume : pas de doublon
    assert len(active_facts()) == 1

    monkeypatch.setattr(integration, "analyze_taste", _fake_result("Artistes favoris : Justice"))
    await integration.sync(db)
    facts = active_facts()
    assert [f.text for f in facts] == ["Artistes favoris : Justice"]


async def test_music_taste_profile_tool_registered(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LIBREFM_USERNAME", "tom_apple")

    async def _patched(
        self: LibreFmIntegration, period: str = "3month", limit: int = 10
    ) -> dict[str, Any]:
        return await _fake_result("Artistes favoris : Daft Punk")(period, limit)

    monkeypatch.setattr(LibreFmIntegration, "analyze_taste", _patched)

    registry = ToolRegistry()
    toolkit = IntegrationToolkit()
    toolkit.register_all(registry)
    assert "music_taste_profile" in registry._tools

    out = await toolkit.music_taste_profile(MusicTasteProfileArgs(period="1month", limit=5))
    assert out["ok"] is True
    assert out["period"] == "1month"


def test_configure_librefm_endpoint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JARVIS_API_TOKEN", "test-lf-token")
    monkeypatch.setenv("JARVIS_ENV_PATH", str(tmp_path / ".env"))
    monkeypatch.delenv("LIBREFM_USERNAME", raising=False)
    state = JarvisCoreState(
        data_dir=tmp_path / "data",
        config_dir=ROOT_DIR / "config",
        legacy_profile_path=tmp_path / "none.json",
    )
    client = TestClient(create_app(state))
    headers = {"Authorization": "Bearer test-lf-token"}

    resp = client.post(
        "/api/integrations/librefm/configure",
        headers=headers,
        json={"url": "https://libre.fm/user/tom_music/"},
    )
    assert resp.status_code == 200
    assert resp.json()["id"] == "librefm"
    assert resp.json()["connected"] is True
    assert os.environ["LIBREFM_USERNAME"] == "tom_music"

    resp2 = client.post("/api/integrations/librefm/configure", headers=headers, json={})
    assert resp2.status_code == 400
