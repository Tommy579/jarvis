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
from jarvis_core.integrations.tiktok import TikTokIntegration, _compute_chunks
from jarvis_core.tools.autonomy import NEVER_AUTO_APPROVE_TOOLS
from jarvis_core.tools.integrations import IntegrationToolkit
from jarvis_core.tools.registry import ToolRegistry, _name_in_selection, select_tool_names
from jarvis_shared.models import RiskLevel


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


def test_compute_chunks_rules() -> None:
    assert _compute_chunks(1024 * 1024) == (1024 * 1024, 1)
    assert _compute_chunks(64 * 1024 * 1024) == (64 * 1024 * 1024, 1)
    # 75 Mo -> chunks de 10 Mo, floor(75/10) = 7 (le dernier chunk absorbe le reste)
    assert _compute_chunks(75 * 1024 * 1024) == (10 * 1024 * 1024, 7)
    with pytest.raises(ValueError):
        _compute_chunks(0)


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


def test_tiktok_connector_upload_draft_publish_status_and_ssrf(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    video_file = tmp_path / "demo.mp4"
    video_bytes = b"ftypmp42" + b"\x00" * 1024
    video_file.write_bytes(video_bytes)

    connector = TikTokIntegration(access_token="tok-1", enabled=True)
    calls: list[tuple[str, str, Any]] = []

    async def fake_oauth_request(method: str, url: str, **kwargs: Any) -> httpx.Response:
        calls.append((method, url, kwargs.get("json")))
        if url.endswith("/inbox/video/init/"):
            return httpx.Response(
                200,
                request=httpx.Request(method, url),
                json={
                    "data": {
                        "publish_id": "v_inbox~1",
                        "upload_url": "https://open-upload.tiktokapis.com/video/?upload_id=1",
                    },
                    "error": {"code": "ok"},
                },
            )
        if url.endswith("/video/init/"):
            return httpx.Response(
                200,
                request=httpx.Request(method, url),
                json={
                    "data": {"publish_id": "v_pub~2"},
                    "error": {"code": "ok"},
                },
            )
        if url.endswith("/status/fetch/"):
            return httpx.Response(
                200,
                request=httpx.Request(method, url),
                json={
                    "data": {"status": "PUBLISH_COMPLETE"},
                    "error": {"code": "ok"},
                },
            )
        raise AssertionError(f"Unexpected URL: {url}")

    uploaded_chunks: list[dict[str, Any]] = []

    class _FakeUploadClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        async def __aenter__(self) -> _FakeUploadClient:
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def put(self, url: str, content: bytes = b"", headers: Any = None) -> httpx.Response:
            uploaded_chunks.append(
                {"url": url, "size": len(content), "headers": dict(headers or {})}
            )
            return httpx.Response(201, request=httpx.Request("PUT", url))

    monkeypatch.setattr(connector, "_oauth_request", fake_oauth_request)
    monkeypatch.setattr("jarvis_core.integrations.tiktok.httpx.AsyncClient", _FakeUploadClient)

    draft_res = asyncio.run(connector.upload_video_draft(video_path=str(video_file)))
    assert draft_res == {"ok": True, "mode": "inbox_draft", "publish_id": "v_inbox~1"}
    assert len(uploaded_chunks) == 1
    assert (
        uploaded_chunks[0]["headers"]["Content-Range"]
        == f"bytes 0-{len(video_bytes) - 1}/{len(video_bytes)}"
    )
    assert uploaded_chunks[0]["headers"]["Content-Type"] == "video/mp4"

    pub_res = asyncio.run(
        connector.publish_video(
            title="Test #ia",
            privacy_level="SELF_ONLY",
            video_url="https://cdn.example.com/video.mp4",
            is_aigc=True,
        )
    )
    assert pub_res["publish_id"] == "v_pub~2"
    assert calls[-1][2]["post_info"]["is_aigc"] is True
    assert calls[-1][2]["source_info"] == {
        "source": "PULL_FROM_URL",
        "video_url": "https://cdn.example.com/video.mp4",
    }

    status_res = asyncio.run(connector.fetch_publish_status("v_pub~2"))
    assert status_res["status"] == "PUBLISH_COMPLETE"

    # SSRF : URL locale refusee
    with pytest.raises(ValueError):
        asyncio.run(
            connector.publish_video(
                title="SSRF",
                privacy_level="SELF_ONLY",
                video_url="https://127.0.0.1/secret.mp4",
            )
        )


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
        asyncio.run(connector.get_creator_info())


def test_tiktok_tools_cannot_publish() -> None:
    registry = ToolRegistry()
    IntegrationToolkit().register_all(registry)

    assert registry.get("tiktok_publish_video") is None
    assert registry.get("tiktok_upload_draft") is None
    prepare_spec = registry.get("tiktok_prepare_post")
    assert prepare_spec is not None and prepare_spec.risk == RiskLevel.REVERSIBLE_WRITE
    info_spec = registry.get("tiktok_creator_info")
    status_spec = registry.get("tiktok_publish_status")
    assert info_spec is not None and info_spec.risk == RiskLevel.READ_ONLY
    assert status_spec is not None and status_spec.risk == RiskLevel.READ_ONLY

    selected = select_tool_names("prépare la vidéo tiktok")
    assert _name_in_selection("tiktok_prepare_post", selected)


def test_prepare_post_writes_sidecar(tmp_path: Path) -> None:
    from jarvis_core.integrations.tiktok_queue import list_ready, ready_dir
    from jarvis_core.tools.integrations import TikTokPreparePostArgs

    (ready_dir(tmp_path) / "final.mp4").write_bytes(b"x")
    toolkit = IntegrationToolkit(tiktok_data_dir=tmp_path)

    res = asyncio.run(
        toolkit.tiktok_prepare_post(
            TikTokPreparePostArgs(video_name="final.mp4", caption="Blocky #fun")
        )
    )
    assert res["ok"] is True
    assert list_ready(tmp_path)[0].caption == "Blocky #fun"

    missing = asyncio.run(
        toolkit.tiktok_prepare_post(TikTokPreparePostArgs(video_name="nope.mp4", caption="x"))
    )
    assert missing["ok"] is False


def test_tiktok_scopes_exclude_video_upload() -> None:
    assert TIKTOK_OAUTH_SCOPES == ("user.info.basic", "video.publish")


def test_publish_video_sends_brand_toggles(monkeypatch: pytest.MonkeyPatch) -> None:
    connector = TikTokIntegration(access_token="tok-1", enabled=True)
    sent: list[Any] = []

    async def fake_oauth_request(method: str, url: str, **kwargs: Any) -> httpx.Response:
        sent.append(kwargs.get("json"))
        return httpx.Response(
            200,
            request=httpx.Request(method, url),
            json={"data": {"publish_id": "p~1"}, "error": {"code": "ok"}},
        )

    monkeypatch.setattr(connector, "_oauth_request", fake_oauth_request)
    asyncio.run(
        connector.publish_video(
            title="t",
            privacy_level="PUBLIC_TO_EVERYONE",
            video_url="https://cdn.example.com/v.mp4",
            brand_content_toggle=True,
        )
    )
    post_info = sent[-1]["post_info"]
    assert post_info["brand_content_toggle"] is True
    assert post_info["brand_organic_toggle"] is False


def test_revoke_access_posts_token_and_client_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TIKTOK_CLIENT_KEY", "ck")
    monkeypatch.setenv("TIKTOK_CLIENT_SECRET", "cs")
    connector = TikTokIntegration(access_token="tok-1", enabled=True)
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["form"] = dict(parse_qs(request.content.decode()))
        return httpx.Response(200, json={})

    transport = httpx.MockTransport(handler)
    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        "jarvis_core.integrations.tiktok.httpx.AsyncClient",
        lambda *a, **k: real_client(transport=transport),
    )
    asyncio.run(connector.revoke_access())
    assert seen["url"] == "https://open.tiktokapis.com/v2/oauth/revoke/"
    assert seen["form"] == {"client_key": ["ck"], "client_secret": ["cs"], "token": ["tok-1"]}


def test_revoke_access_raises_on_tiktok_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TIKTOK_CLIENT_KEY", "ck")
    monkeypatch.setenv("TIKTOK_CLIENT_SECRET", "cs")
    connector = TikTokIntegration(access_token="tok-1", enabled=True)
    transport = httpx.MockTransport(
        lambda r: httpx.Response(200, json={"error": "invalid_request", "error_description": "bad"})
    )
    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        "jarvis_core.integrations.tiktok.httpx.AsyncClient",
        lambda *a, **k: real_client(transport=transport),
    )
    with pytest.raises(RuntimeError):
        asyncio.run(connector.revoke_access())
