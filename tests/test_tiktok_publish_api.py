"""Routes du sous-agent TikTok : statut, vidéos prêtes, publication sur clic, suivi."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient
from jarvis_core.api.server import JarvisCoreState, create_app
from jarvis_core.integrations.tiktok import TikTokIntegration
from jarvis_core.integrations.tiktok_queue import published_dir, ready_dir

CREATOR_INFO = {
    "creator_nickname": "Noopie",
    "privacy_level_options": ["PUBLIC_TO_EVERYONE", "SELF_ONLY"],
    "comment_disabled": False,
    "duet_disabled": True,
    "stitch_disabled": False,
    "max_video_post_duration_sec": 600,
}


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    for key in (
        "TIKTOK_ACCESS_TOKEN",
        "TIKTOK_REFRESH_TOKEN",
        "TIKTOK_REDIRECT_URI",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("TIKTOK_CLIENT_KEY", "ck")
    monkeypatch.setenv("TIKTOK_CLIENT_SECRET", "cs")
    monkeypatch.setenv("JARVIS_ENV_PATH", str(tmp_path / ".env"))
    state = JarvisCoreState(data_dir=tmp_path)
    connector = state.integrations.get("tiktok")
    assert isinstance(connector, TikTokIntegration)
    calls: dict[str, list[Any]] = {"publish": []}

    async def get_user_info() -> dict[str, Any]:
        return {"ok": True, "user": {"open_id": "oid", "display_name": "Noopie"}}

    async def get_creator_info() -> dict[str, Any]:
        return {"ok": True, "creator_info": CREATOR_INFO}

    async def publish_video(**kwargs: Any) -> dict[str, Any]:
        calls["publish"].append(kwargs)
        return {"ok": True, "publish_id": "p~1"}

    async def revoke_access() -> None:
        calls.setdefault("revoke", []).append(True)

    async def fetch_publish_status(publish_id: str) -> dict[str, Any]:
        return {"ok": True, "status": "PUBLISH_COMPLETE", "data": {}}

    monkeypatch.setattr(connector, "get_user_info", get_user_info)
    monkeypatch.setattr(connector, "get_creator_info", get_creator_info)
    monkeypatch.setattr(connector, "publish_video", publish_video)
    monkeypatch.setattr(connector, "fetch_publish_status", fetch_publish_status)
    monkeypatch.setattr(connector, "revoke_access", revoke_access)
    (ready_dir(tmp_path) / "final.mp4").write_bytes(b"videobytes")
    return {
        "client": TestClient(create_app(state)),
        "state": state,
        "connector": connector,
        "calls": calls,
        "data_dir": tmp_path,
        "monkeypatch": monkeypatch,
    }


def _connect(env: dict[str, Any]) -> None:
    env["connector"].access_token = "tok"


def _payload(**over: Any) -> dict[str, Any]:
    body = {
        "video_name": "final.mp4",
        "caption": "Blocky #fun",
        "privacy_level": "PUBLIC_TO_EVERYONE",
        "allow_comment": True,
        "allow_duet": False,
        "allow_stitch": True,
        "is_aigc": True,
    }
    body.update(over)
    return body


def test_status_disconnected_without_token(env: dict[str, Any]) -> None:
    res = env["client"].get("/api/tiktok/status")
    assert res.status_code == 200
    assert res.json()["connected"] is False
    assert res.json()["client_configured"] is True


def test_status_connected_shows_account(env: dict[str, Any]) -> None:
    _connect(env)
    body = env["client"].get("/api/tiktok/status").json()
    assert body["connected"] is True and body["display_name"] == "Noopie"


def test_status_disconnected_when_tiktok_errors(env: dict[str, Any]) -> None:
    _connect(env)

    async def boom() -> dict[str, Any]:
        raise RuntimeError("Erreur TikTok (access_token_invalid)")

    env["monkeypatch"].setattr(env["connector"], "get_user_info", boom)
    res = env["client"].get("/api/tiktok/status")
    assert res.status_code == 200 and res.json()["connected"] is False


def test_disconnect_clears_tokens(env: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    _connect(env)
    monkeypatch.setenv("TIKTOK_ACCESS_TOKEN", "tok")
    monkeypatch.setenv("TIKTOK_REFRESH_TOKEN", "ref")
    res = env["client"].post("/api/tiktok/disconnect")
    assert res.status_code == 200 and res.json()["connected"] is False
    assert env["connector"].access_token == ""
    import os

    assert "TIKTOK_ACCESS_TOKEN" not in os.environ
    assert env["client"].get("/api/tiktok/status").json()["connected"] is False
    assert env["calls"]["revoke"] == [True]
    assert res.json()["revoke_error"] is None


def test_disconnect_clears_tokens_even_if_revoke_fails(env: dict[str, Any]) -> None:
    _connect(env)

    async def refuse() -> None:
        raise RuntimeError("Erreur TikTok (invalid_request)")

    env["monkeypatch"].setattr(env["connector"], "revoke_access", refuse)
    res = env["client"].post("/api/tiktok/disconnect")
    assert res.status_code == 200
    assert res.json()["connected"] is False
    assert "invalid_request" in res.json()["revoke_error"]
    assert env["connector"].access_token == ""


def test_videos_lists_ready_and_file_serves_bytes(env: dict[str, Any]) -> None:
    videos = env["client"].get("/api/tiktok/videos").json()
    assert [v["name"] for v in videos] == ["final.mp4"]
    res = env["client"].get("/api/tiktok/videos/final.mp4/file")
    assert res.status_code == 200 and res.content == b"videobytes"
    assert res.headers["content-type"] == "video/mp4"


@pytest.mark.parametrize("name", ["..%2F.env", ".env", "absent.mp4"])
def test_video_file_rejects_traversal(env: dict[str, Any], name: str) -> None:
    (env["data_dir"] / "tiktok" / ".env").write_text("SECRET=1")
    res = env["client"].get(f"/api/tiktok/videos/{name}/file")
    assert res.status_code == 404
    assert b"SECRET" not in res.content


def test_publish_requires_privacy(env: dict[str, Any]) -> None:
    _connect(env)
    body = _payload()
    del body["privacy_level"]
    assert env["client"].post("/api/tiktok/publish", json=body).status_code == 422
    assert env["calls"]["publish"] == []


def test_publish_requires_connection(env: dict[str, Any]) -> None:
    res = env["client"].post("/api/tiktok/publish", json=_payload())
    assert res.status_code == 401
    assert env["calls"]["publish"] == []


def test_publish_rejects_branded_self_only(env: dict[str, Any]) -> None:
    _connect(env)
    res = env["client"].post(
        "/api/tiktok/publish",
        json=_payload(privacy_level="SELF_ONLY", brand_content_toggle=True),
    )
    assert res.status_code == 400
    assert env["calls"]["publish"] == []


def test_publish_rejects_privacy_not_in_options(env: dict[str, Any]) -> None:
    _connect(env)
    res = env["client"].post("/api/tiktok/publish", json=_payload(privacy_level="FOLLOWER_OF_CREATOR"))
    assert res.status_code == 400
    assert env["calls"]["publish"] == []


def test_publish_rejects_unknown_video(env: dict[str, Any]) -> None:
    _connect(env)
    res = env["client"].post("/api/tiktok/publish", json=_payload(video_name="../.env"))
    assert res.status_code == 404


def test_publish_maps_interactions_and_returns_id(env: dict[str, Any]) -> None:
    _connect(env)
    res = env["client"].post("/api/tiktok/publish", json=_payload())
    assert res.status_code == 200 and res.json() == {"publish_id": "p~1"}
    sent = env["calls"]["publish"][0]
    assert sent["disable_comment"] is False
    assert sent["disable_duet"] is True
    assert sent["disable_stitch"] is False
    assert sent["is_aigc"] is True
    assert sent["title"] == "Blocky #fun"
    assert sent["video_path"] == str(ready_dir(env["data_dir"]) / "final.mp4")


def test_publish_tiktok_error_is_502_with_message(env: dict[str, Any]) -> None:
    _connect(env)

    async def refuse(**_: Any) -> dict[str, Any]:
        req = httpx.Request("POST", "https://open.tiktokapis.com/v2/post/publish/video/init/")
        resp = httpx.Response(
            403,
            request=req,
            json={
                "error": {
                    "code": "unaudited_client_can_only_post_to_private_accounts",
                    "message": "Private only",
                }
            },
        )
        raise httpx.HTTPStatusError("403", request=req, response=resp)

    env["monkeypatch"].setattr(env["connector"], "publish_video", refuse)
    res = env["client"].post("/api/tiktok/publish", json=_payload())
    assert res.status_code == 502
    assert "unaudited_client_can_only_post_to_private_accounts" in res.json()["detail"]


def test_status_complete_moves_video_once(env: dict[str, Any]) -> None:
    _connect(env)
    env["client"].post("/api/tiktok/publish", json=_payload())
    for _ in range(2):
        res = env["client"].get("/api/tiktok/publish/p~1")
        assert res.status_code == 200
        assert res.json()["done"] is True and res.json()["failed"] is False
    assert (published_dir(env["data_dir"]) / "final.mp4").exists()
    assert not (ready_dir(env["data_dir"]) / "final.mp4").exists()


def test_oauth_url_return_to_goals_and_rejects_external(env: dict[str, Any]) -> None:
    client = env["client"]

    def state_for(return_to: str) -> str:
        res = client.get("/api/integrations/tiktok/oauth/url", params={"return_to": return_to})
        assert res.status_code == 200
        return parse_qs(urlparse(res.json()["url"]).query)["state"][0]

    good, bad = state_for("/goals"), state_for("https://evil.example")
    assert env["state"].oauth_states[good]["return_to"] == "/goals"
    assert env["state"].oauth_states[bad]["return_to"] == "/config"
