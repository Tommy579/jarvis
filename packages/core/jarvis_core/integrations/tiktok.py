"""Connecteur TikTok Content Posting API v2 (OAuth 2.0, brouillons inbox et publication directe)."""

from __future__ import annotations

import os
from typing import Any, Literal

import httpx

from ..memory.schema import MemoryDatabase
from ..security import redact_sensitive_text
from .base import (
    BaseIntegration,
    build_tiktok_oauth_authorize_url,
    tiktok_oauth_redirect_uri,
)

_TIKTOK_API_BASE = "https://open.tiktokapis.com/v2"


def _check_api_payload(resp: httpx.Response) -> dict[str, Any]:
    """Parse la reponse JSON TikTok et leve une erreur lisible si error.code != 'ok'."""
    payload = resp.json()
    if not isinstance(payload, dict):
        raise RuntimeError("Réponse TikTok invalide (objet JSON attendu).")
    error = payload.get("error")
    if isinstance(error, dict):
        code = str(error.get("code") or "").strip()
        if code and code != "ok":
            message = redact_sensitive_text(str(error.get("message") or "Erreur API TikTok"))
            raise RuntimeError(f"Erreur TikTok ({code}) : {message}")
    return payload


class TikTokIntegration(BaseIntegration):
    """Connecteur officiel TikTok Content Posting API v2."""

    id = "tiktok"
    name = "TikTok"
    priority = 3
    description = "Statistiques du compte TikTok pour le Venture Studio."
    auth_type: Literal["oauth", "api_key", "url", "csv"] = "oauth"
    oauth_provider: str | None = "tiktok"

    def __init__(self, access_token: str | None = None, enabled: bool = False) -> None:
        super().__init__(enabled=enabled)
        self._from_env_token = access_token is None
        self.access_token = (
            access_token if access_token is not None else os.environ.get("TIKTOK_ACCESS_TOKEN", "")
        ).strip()
        self.connected = bool(self.access_token)

    def is_oauth_client_configured(self) -> bool:
        return bool(
            os.environ.get("TIKTOK_CLIENT_KEY", "").strip()
            and os.environ.get("TIKTOK_CLIENT_SECRET", "").strip()
        )

    def get_authorize_url(self) -> str | None:
        client_key = os.environ.get("TIKTOK_CLIENT_KEY", "").strip()
        if client_key:
            return build_tiktok_oauth_authorize_url(client_key, tiktok_oauth_redirect_uri())
        return "https://developers.tiktok.com/apps/"

    def tools(self) -> list[str]:
        return []

    async def get_user_info(self) -> dict[str, Any]:
        """Consulte le profil de base du compte TikTok (scope user.info.basic)."""
        resp = await self._oauth_request(
            "GET",
            # username exige user.info.profile, que Jarvis ne demande pas :
            # TikTok refuserait toute la requete (scope_not_authorized).
            f"{_TIKTOK_API_BASE}/user/info/?fields=open_id,display_name",
        )
        payload = _check_api_payload(resp)
        data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
        user = data.get("user") if isinstance(data.get("user"), dict) else data
        return {"ok": True, "user": user}

    async def get_video_stats(self, limit: int = 20) -> dict[str, Any]:
        """Consulte les statistiques des videos publiees (scope video.list) sans lever d'exception."""
        if not self.access_token:
            return {"status": "missing_scope_or_unconfigured"}
        try:
            max_count = max(1, min(int(limit), 20))
            resp = await self._oauth_request(
                "POST",
                f"{_TIKTOK_API_BASE}/video/list/?fields=id,title,view_count,like_count,comment_count,share_count,create_time",
                headers={"Content-Type": "application/json; charset=UTF-8"},
                json={"max_count": max_count},
            )
            payload = _check_api_payload(resp)
            data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
            videos = data.get("videos") if isinstance(data.get("videos"), list) else []
            posts_count = len(videos)
            total_views = sum(int(v.get("view_count") or 0) for v in videos if isinstance(v, dict))
            avg_views = round(total_views / posts_count, 1) if posts_count > 0 else 0.0
            return {
                "status": "ok",
                "posts_count": posts_count,
                "total_views": total_views,
                "avg_views": avg_views,
            }
        except Exception:
            return {"status": "missing_scope_or_unconfigured"}

    async def sync(self, db: MemoryDatabase) -> dict[str, Any]:
        if not self.enabled:
            return {"skipped": True, "reason": "disabled"}
        if not self.access_token:
            return {"ok": False, "error": "Jeton OAuth TikTok manquant."}
        summary = (await self.get_user_info()).get("user", {})
        db.add_event(
            self.id,
            "tiktok.sync",
            {"creator_nickname": summary.get("display_name")},
            urgency=0,
        )
        self.connected = True
        self.mark_synced()
        return {"ok": True, "summary": summary}
