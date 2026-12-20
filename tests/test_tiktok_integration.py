"""Tests d'integration TikTok Content Posting API v2 (OAuth PKCE, chunks, outils, securite)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient
from jarvis_core.api.server import JarvisCoreState, create_app
from jarvis_core.integrations.base import (
    TIKTOK_OAUTH_SCOPES,
    build_tiktok_oauth_authorize_url,
    refresh_oauth_access_token,
)
from jarvis_core.integrations.tiktok import TikTokIntegration


def test_build_tiktok_oauth_authorize_url_uses_client_key_comma_scopes_and_pkce() -> None:
    url = build_tiktok_oauth_authorize_url(
        client_key="tt-key-123",
        redirect_uri="https://example.com/api/oauth/tiktok/callback",
        state="state-abc",
        code_challenge="challenge-xyz",
    )
    parsed = urlparse(url)
    assert parsed.scheme == "https"
    assert parsed.netloc == "www.tiktok.com"
    assert parsed.path == "/v2/auth/authorize/"
    qs = parse_qs(parsed.query)
    assert qs["client_key"] == ["tt-key-123"]
    assert qs["response_type"] == ["code"]
    assert qs["scope"] == [",".join(TIKTOK_OAUTH_SCOPES)]
    assert qs["state"] == ["state-abc"]
    assert qs["code_challenge"] == ["challenge-xyz"]
    assert qs["code_challenge_method"] == ["S256"]


def test_tiktok_oauth_configure_url_and_callback_flow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("TIKTOK_CLIENT_KEY", raising=False)
    monkeypatch.delenv("TIKTOK_CLIENT_SECRET", raising=False)
    monkeypatch.delenv("TIKTOK_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("TIKTOK_REFRESH_TOKEN", raising=False)
    monkeypatch.delenv("TIKTOK_REDIRECT_URI", raising=False)
    monkeypatch.setenv("JARVIS_ENV_PATH", str(tmp_path / ".env"))

    state = JarvisCoreState(data_dir=tmp_path)
    client = TestClient(create_app(state))

    cfg_resp = client.post(
        "/api/integrations/tiktok/configure",
        json={
            "client_id": "tt-client-key",
            "client_secret": "tt-client-secret",
            "url": "https://jarvis.example.com/api/oauth/tiktok/callback",
        },
    )
    assert cfg_resp.status_code == 200
    assert cfg_resp.json()["oauth_client_configured"] is True

    url_resp = client.get("/api/integrations/tiktok/oauth/url")
    assert url_resp.status_code == 200
    url_payload = url_resp.json()
    assert url_payload["mode"] == "redirect"
    assert url_payload["redirect_uri"] == "https://jarvis.example.com/api/oauth/tiktok/callback"
    qs = parse_qs(urlparse(url_payload["url"]).query)
    assert qs["client_key"] == ["tt-client-key"]
    assert qs["code_challenge_method"] == ["S256"]
    oauth_state = qs["state"][0]

    captured_post: dict[str, Any] = {}

    class _FakeAsyncClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        async def __aenter__(self) -> _FakeAsyncClient:
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def post(self, url: str, data: Any = None, headers: Any = None) -> httpx.Response:
            captured_post["url"] = url
            captured_post["data"] = dict(data or {})
            captured_post["headers"] = dict(headers or {})
            return httpx.Response(
                200,
                request=httpx.Request("POST", url),
                json={
                    "access_token": "tt-access-123",
                    "refresh_token": "tt-refresh-456",
                    "expires_in": 7200,
                },
            )

    monkeypatch.setattr("jarvis_core.api.server.httpx.AsyncClient", _FakeAsyncClient)

    cb_resp = client.get(
        f"/api/oauth/tiktok/callback?code=auth-code-999&state={oauth_state}",
        follow_redirects=False,
    )
    assert cb_resp.status_code == 302
    assert cb_resp.headers["location"] == "/config?oauth=success&provider=tiktok"
    assert captured_post["url"] == "https://open.tiktokapis.com/v2/oauth/token/"
    assert captured_post["data"]["client_key"] == "tt-client-key"
    assert "client_id" not in captured_post["data"]
    assert captured_post["data"]["code_verifier"]
    assert state.integrations.get("tiktok").connected is True
    assert state.integrations.get("tiktok").enabled is True


def test_refresh_tiktok_rotates_refresh_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("", encoding="utf-8")
    monkeypatch.setenv("JARVIS_ENV_PATH", str(env_file))
    monkeypatch.setenv("TIKTOK_CLIENT_KEY", "tt-key")
    monkeypatch.setenv("TIKTOK_CLIENT_SECRET", "tt-secret")
    monkeypatch.setenv("TIKTOK_ACCESS_TOKEN", "old-access")
    monkeypatch.setenv("TIKTOK_REFRESH_TOKEN", "old-refresh")

    seen: dict[str, Any] = {}

    class _FakeAsyncClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        async def __aenter__(self) -> _FakeAsyncClient:
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def post(self, url: str, data: Any = None, headers: Any = None) -> httpx.Response:
            seen["url"] = url
            seen["data"] = dict(data or {})
            return httpx.Response(
                200,
                request=httpx.Request("POST", url),
                json={
                    "access_token": "new-access",
                    "refresh_token": "rotated-refresh",
                },
            )

    monkeypatch.setattr("jarvis_core.integrations.base.httpx.AsyncClient", _FakeAsyncClient)
    new_tok = asyncio.run(refresh_oauth_access_token("tiktok", failed_token="old-access"))
    assert new_tok == "new-access"
    assert seen["data"]["client_key"] == "tt-key"
    assert "client_id" not in seen["data"]
    assert "rotated-refresh" in env_file.read_text(encoding="utf-8")


def test_tiktok_api_error_code_on_http_200_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    connector = TikTokIntegration(access_token="tok-1", enabled=True)

    async def fake_oauth_request(method: str, url: str, **kwargs: Any) -> httpx.Response:
        return httpx.Response(
            200,
            request=httpx.Request(method, url),
            json={"error": {"code": "spam_risk_too_many_posts", "message": "Rate limit"}},
        )

    monkeypatch.setattr(connector, "_oauth_request", fake_oauth_request)
    with pytest.raises(RuntimeError, match="spam_risk_too_many_posts"):
        asyncio.run(connector.get_user_info())


def test_tiktok_scopes_exclude_video_upload() -> None:
    assert TIKTOK_OAUTH_SCOPES == ("user.info.basic", "video.publish")
