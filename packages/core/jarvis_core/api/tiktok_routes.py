"""Routes du sous-agent TikTok : compte, vidéos prêtes, publication sur clic humain, suivi."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from jarvis_shared.rest_models import (
    TikTokAccountStatus,
    TikTokPublishRequest,
    TikTokPublishResponse,
    TikTokPublishStatus,
    TikTokReadyVideo,
)

from ..integrations.base import delete_secret_env_0600
from ..integrations.tiktok import TikTokIntegration
from ..integrations.tiktok_queue import list_ready, move_to_published, resolve_ready_video
from ..security import redact_sensitive_text

_MEDIA_TYPES = {".mp4": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm"}


def _tiktok_error_detail(exc: Exception) -> str:
    """Message TikTok lisible (code + message) à partir d'une erreur du connecteur."""
    if isinstance(exc, httpx.HTTPStatusError) and exc.response is not None:
        try:
            error = exc.response.json().get("error") or {}
            code = str(error.get("code") or "").strip()
            message = str(error.get("message") or "").strip()
            if code:
                return redact_sensitive_text(f"Erreur TikTok ({code}) : {message}".strip(" :"))
        except Exception:  # nosec B110 - on retombe sur le message générique
            pass
    return redact_sensitive_text(str(exc)) or "Erreur TikTok inconnue."


def register_tiktok_routes(application: FastAPI, core_state: Any) -> None:
    publish_names: dict[str, dict[str, str]] = {}

    def _connector() -> TikTokIntegration:
        connector = core_state.integrations.get("tiktok")
        if not isinstance(connector, TikTokIntegration):
            raise HTTPException(status_code=404, detail="Intégration TikTok introuvable.")
        env_tok = os.environ.get("TIKTOK_ACCESS_TOKEN", "").strip()
        if env_tok and not connector.access_token:
            connector.access_token = env_tok
        return connector

    def _connected_connector() -> TikTokIntegration:
        connector = _connector()
        if not connector.access_token:
            raise HTTPException(status_code=401, detail="Compte TikTok non connecté.")
        return connector

    @application.get("/api/tiktok/status", response_model=TikTokAccountStatus)
    async def tiktok_status() -> TikTokAccountStatus:
        connector = _connector()
        configured = connector.is_oauth_client_configured()
        if not connector.access_token:
            return TikTokAccountStatus(connected=False, client_configured=configured)
        try:
            user = (await connector.get_user_info()).get("user") or {}
        except Exception:
            return TikTokAccountStatus(connected=False, client_configured=configured)
        return TikTokAccountStatus(
            connected=True,
            open_id=user.get("open_id"),
            display_name=user.get("display_name"),
            client_configured=configured,
        )

    @application.post("/api/tiktok/disconnect", response_model=TikTokAccountStatus)
    async def tiktok_disconnect() -> TikTokAccountStatus:
        connector = _connector()
        revoke_error: str | None = None
        try:
            await connector.revoke_access()
        except Exception as exc:
            revoke_error = _tiktok_error_detail(exc)
        for key in ("TIKTOK_ACCESS_TOKEN", "TIKTOK_REFRESH_TOKEN"):
            os.environ.pop(key, None)
            if not core_state._is_isolated_test:
                delete_secret_env_0600(core_state.env_file, key)
        connector.access_token = ""
        connector.connected = False
        core_state.save_integrations_state()
        return TikTokAccountStatus(
            connected=False,
            client_configured=connector.is_oauth_client_configured(),
            revoke_error=revoke_error,
        )

    @application.get("/api/tiktok/videos", response_model=list[TikTokReadyVideo])
    def tiktok_videos() -> list[TikTokReadyVideo]:
        return [TikTokReadyVideo(**vars(v)) for v in list_ready(core_state.data_dir)]

    @application.get("/api/tiktok/videos/{name}/file")
    def tiktok_video_file(name: str) -> FileResponse:
        try:
            path = resolve_ready_video(core_state.data_dir, name)
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail="Vidéo introuvable.") from None
        return FileResponse(path, media_type=_MEDIA_TYPES.get(path.suffix.lower(), "video/mp4"))

    @application.get("/api/tiktok/creator-info")
    async def tiktok_creator_info() -> dict[str, Any]:
        connector = _connected_connector()
        try:
            return (await connector.get_creator_info()).get("creator_info") or {}
        except Exception as exc:
            raise HTTPException(status_code=502, detail=_tiktok_error_detail(exc)) from None

    @application.post("/api/tiktok/publish", response_model=TikTokPublishResponse)
    async def tiktok_publish(payload: TikTokPublishRequest) -> TikTokPublishResponse:
        if payload.brand_content_toggle and payload.privacy_level == "SELF_ONLY":
            raise HTTPException(
                status_code=400,
                detail="Un contenu de marque ne peut pas être publié en « Moi uniquement ».",
            )
        try:
            path = resolve_ready_video(core_state.data_dir, payload.video_name)
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail="Vidéo introuvable.") from None
        connector = _connected_connector()
        try:
            info = (await connector.get_creator_info()).get("creator_info") or {}
        except Exception as exc:
            raise HTTPException(status_code=502, detail=_tiktok_error_detail(exc)) from None
        if payload.privacy_level not in (info.get("privacy_level_options") or []):
            raise HTTPException(
                status_code=400, detail="Niveau de confidentialité non proposé par TikTok."
            )
        try:
            result = await connector.publish_video(
                title=payload.caption,
                privacy_level=payload.privacy_level,
                video_path=str(path),
                disable_comment=not payload.allow_comment,
                disable_duet=not payload.allow_duet,
                disable_stitch=not payload.allow_stitch,
                is_aigc=payload.is_aigc,
                brand_content_toggle=payload.brand_content_toggle,
                brand_organic_toggle=payload.brand_organic_toggle,
            )
        except Exception as exc:
            raise HTTPException(status_code=502, detail=_tiktok_error_detail(exc)) from None
        publish_id = str(result["publish_id"])
        publish_names[publish_id] = {
            "video_name": payload.video_name,
            "privacy_level": payload.privacy_level,
        }
        return TikTokPublishResponse(publish_id=publish_id)

    @application.get("/api/tiktok/publish/{publish_id}", response_model=TikTokPublishStatus)
    async def tiktok_publish_status(publish_id: str) -> TikTokPublishStatus:
        connector = _connected_connector()
        try:
            res = await connector.fetch_publish_status(publish_id)
        except Exception as exc:
            raise HTTPException(status_code=502, detail=_tiktok_error_detail(exc)) from None
        status = str(res.get("status") or "")
        data = res.get("data") or {}
        done = status == "PUBLISH_COMPLETE"
        failed = status == "FAILED"
        entry = publish_names.get(publish_id)
        if done and entry:
            move_to_published(
                core_state.data_dir,
                entry["video_name"],
                {
                    "publish_id": publish_id,
                    "privacy_level": entry["privacy_level"],
                    "published_at": datetime.now(timezone.utc).isoformat(),
                },
            )
        return TikTokPublishStatus(
            publish_id=publish_id,
            status=status,
            done=done,
            failed=failed,
            fail_reason=(str(data.get("fail_reason")) if failed and data.get("fail_reason") else None),
        )
