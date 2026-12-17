"""Connecteur TikTok Content Posting API v2 (OAuth 2.0, brouillons inbox et publication directe)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

import httpx

from ..memory.schema import MemoryDatabase
from ..security import redact_sensitive_text, validate_http_target_host
from .base import (
    BaseIntegration,
    build_tiktok_oauth_authorize_url,
    tiktok_oauth_redirect_uri,
)

_TIKTOK_API_BASE = "https://open.tiktokapis.com/v2"
_MAX_VIDEO_BYTES = 4 * 1024 * 1024 * 1024  # 4 Go max TikTok
_SINGLE_CHUNK_MAX_BYTES = 64 * 1024 * 1024  # 64 Mo max par chunk standard
_DEFAULT_CHUNK_BYTES = 10 * 1024 * 1024  # 10 Mo par défaut (> 5 Mo min)
_MAX_CHUNKS = 1000

_ALLOWED_VIDEO_MIME: dict[str, str] = {
    ".mp4": "video/mp4",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
}

_ALLOWED_PRIVACY_LEVELS: frozenset[str] = frozenset(
    {
        "SELF_ONLY",
        "MUTUAL_FOLLOW_FRIENDS",
        "FOLLOWER_OF_CREATOR",
        "PUBLIC_TO_EVERYONE",
    }
)

_ALLOWED_TIKTOK_UPLOAD_SUFFIXES: tuple[str, ...] = (
    ".tiktokapis.com",
    ".tiktokcdn.com",
    ".tiktokv.com",
    ".tiktok.com",
)


def _check_api_payload(resp: httpx.Response) -> dict[str, Any]:
    """Parse la reponse JSON TikTok et leve une erreur lisible si error.code != 'ok'."""
    payload = resp.json()
    if not isinstance(payload, dict):
        raise RuntimeError("Reponse TikTok invalide (objet JSON attendu).")
    error = payload.get("error")
    if isinstance(error, dict):
        code = str(error.get("code") or "").strip()
        if code and code != "ok":
            message = redact_sensitive_text(str(error.get("message") or "Erreur API TikTok"))
            raise RuntimeError(f"Erreur TikTok ({code}) : {message}")
    return payload


def _compute_chunks(video_size: int) -> tuple[int, int]:
    """Calcule (chunk_size, total_chunk_count) selon les regles TikTok Content Posting API."""
    if video_size <= 0 or video_size > _MAX_VIDEO_BYTES:
        raise ValueError("Taille de video invalide (doit etre comprise entre 1 octet et 4 Go).")
    if video_size <= _SINGLE_CHUNK_MAX_BYTES:
        return video_size, 1
    chunk_size = _DEFAULT_CHUNK_BYTES
    if video_size // chunk_size > _MAX_CHUNKS:
        chunk_size = _SINGLE_CHUNK_MAX_BYTES
    total_chunk_count = video_size // chunk_size
    return chunk_size, max(1, total_chunk_count)


def _validate_local_video(video_path: str) -> tuple[Path, int, str]:
    """Valide un fichier video local et retourne (chemin_resolu, taille_octets, content_type)."""
    raw = (video_path or "").strip()
    if not raw:
        raise ValueError("Chemin de fichier video requis.")
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        from ..tools.standard import default_workdir

        candidate = default_workdir() / candidate
    resolved = candidate.resolve()
    if not resolved.is_file():
        raise ValueError(f"Fichier video introuvable : {resolved}")
    content_type = _ALLOWED_VIDEO_MIME.get(resolved.suffix.lower())
    if not content_type:
        raise ValueError("Format video non supporte par TikTok (attendu : .mp4, .mov ou .webm).")
    size = resolved.stat().st_size
    if size <= 0 or size > _MAX_VIDEO_BYTES:
        raise ValueError("Taille de video invalide (doit etre comprise entre 1 octet et 4 Go).")
    return resolved, size, content_type


def _validate_remote_url(url: str, *, require_tiktok_host: bool = False) -> None:
    """Verifie qu'une URL est HTTPS, non-SSRF, et optionnellement hebergee par TikTok."""
    cleaned = (url or "").strip()
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        raise ValueError("Une URL https:// valide est requise.")
    ok, reason = validate_http_target_host(cleaned, allow_private=False)
    if not ok:
        raise ValueError(reason or "URL distante refusee par la politique SSRF.")
    if require_tiktok_host:
        host = parsed.hostname.strip().lower().strip(".")
        allowed = any(
            host == suffix.lstrip(".") or host.endswith(suffix)
            for suffix in _ALLOWED_TIKTOK_UPLOAD_SUFFIXES
        )
        if not allowed:
            raise ValueError(f"Hote upload_url TikTok non autorise : {host}")


class TikTokIntegration(BaseIntegration):
    """Connecteur officiel TikTok Content Posting API v2."""

    id = "tiktok"
    name = "TikTok"
    priority = 3
    description = "Publication et brouillons de videos via l'API TikTok Content Posting v2."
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
        return [
            "tiktok_creator_info",
            "tiktok_prepare_post",
            "tiktok_publish_status",
        ]

    async def get_creator_info(self) -> dict[str, Any]:
        """Consulte les capacites et niveaux de confidentialite du createur autorise."""
        resp = await self._oauth_request(
            "POST",
            f"{_TIKTOK_API_BASE}/post/publish/creator_info/query/",
            headers={"Content-Type": "application/json; charset=UTF-8"},
            json={},
        )
        payload = _check_api_payload(resp)
        data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
        return {"ok": True, "creator_info": data}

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

    async def _upload_file_chunks(
        self,
        upload_url: str,
        file_path: Path,
        video_size: int,
        chunk_size: int,
        total_chunk_count: int,
        content_type: str,
    ) -> None:
        """Envoie les chunks binaires d'une video vers l'URL pre-signee TikTok."""
        _validate_remote_url(upload_url, require_tiktok_host=True)
        async with httpx.AsyncClient(timeout=120.0) as client:
            with file_path.open("rb") as fh:
                for idx in range(total_chunk_count):
                    start = idx * chunk_size
                    is_last = idx == total_chunk_count - 1
                    length = (video_size - start) if is_last else chunk_size
                    end = start + length - 1
                    fh.seek(start)
                    chunk = fh.read(length)
                    if len(chunk) != length:
                        raise RuntimeError("Lecture incomplete du fichier video pendant l'envoi.")
                    resp = await client.put(
                        upload_url,
                        content=chunk,
                        headers={
                            "Content-Type": content_type,
                            "Content-Length": str(length),
                            "Content-Range": f"bytes {start}-{end}/{video_size}",
                        },
                    )
                    if resp.status_code not in (200, 201, 206):
                        raise RuntimeError(
                            f"Echec upload chunk {idx + 1}/{total_chunk_count} (HTTP {resp.status_code})."
                        )

    def _build_source_info(
        self,
        *,
        video_path: str | None,
        video_url: str | None,
    ) -> tuple[dict[str, Any], tuple[Path, int, int, int, str] | None]:
        has_path = bool((video_path or "").strip())
        has_url = bool((video_url or "").strip())
        if has_path == has_url:
            raise ValueError("Fournis exactement une source : video_path OU video_url.")
        if has_url:
            clean_url = (video_url or "").strip()
            _validate_remote_url(clean_url, require_tiktok_host=False)
            return {"source": "PULL_FROM_URL", "video_url": clean_url}, None

        resolved, size, content_type = _validate_local_video(video_path or "")
        chunk_size, total_chunk_count = _compute_chunks(size)
        return (
            {
                "source": "FILE_UPLOAD",
                "video_size": size,
                "chunk_size": chunk_size,
                "total_chunk_count": total_chunk_count,
            },
            (resolved, size, chunk_size, total_chunk_count, content_type),
        )

    async def upload_video_draft(
        self,
        *,
        video_path: str | None = None,
        video_url: str | None = None,
    ) -> dict[str, Any]:
        """Envoie une video dans les brouillons (inbox) du compte TikTok."""
        source_info, file_meta = self._build_source_info(video_path=video_path, video_url=video_url)
        resp = await self._oauth_request(
            "POST",
            f"{_TIKTOK_API_BASE}/post/publish/inbox/video/init/",
            headers={"Content-Type": "application/json; charset=UTF-8"},
            json={"source_info": source_info},
        )
        payload = _check_api_payload(resp)
        data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
        publish_id = str(data.get("publish_id") or "").strip()
        if not publish_id:
            raise RuntimeError("Reponse TikTok sans publish_id.")
        if file_meta is not None:
            upload_url = str(data.get("upload_url") or "").strip()
            if not upload_url:
                raise RuntimeError("Reponse TikTok sans upload_url pour FILE_UPLOAD.")
            file_path, size, chunk_size, total_chunk_count, content_type = file_meta
            await self._upload_file_chunks(
                upload_url, file_path, size, chunk_size, total_chunk_count, content_type
            )
        return {"ok": True, "mode": "inbox_draft", "publish_id": publish_id}

    async def publish_video(
        self,
        *,
        title: str,
        privacy_level: str = "SELF_ONLY",
        video_path: str | None = None,
        video_url: str | None = None,
        disable_duet: bool = False,
        disable_comment: bool = False,
        disable_stitch: bool = False,
        video_cover_timestamp_ms: int = 1000,
        is_aigc: bool = False,
        brand_content_toggle: bool = False,
        brand_organic_toggle: bool = False,
    ) -> dict[str, Any]:
        """Publie directement une video sur TikTok (Direct Post)."""
        if privacy_level not in _ALLOWED_PRIVACY_LEVELS:
            raise ValueError(
                f"privacy_level invalide ({privacy_level}). "
                f"Attendu : {', '.join(sorted(_ALLOWED_PRIVACY_LEVELS))}."
            )
        source_info, file_meta = self._build_source_info(video_path=video_path, video_url=video_url)
        post_info: dict[str, Any] = {
            "title": (title or "").strip()[:2200],
            "privacy_level": privacy_level,
            "disable_duet": bool(disable_duet),
            "disable_comment": bool(disable_comment),
            "disable_stitch": bool(disable_stitch),
            "video_cover_timestamp_ms": max(0, int(video_cover_timestamp_ms)),
            "brand_content_toggle": bool(brand_content_toggle),
            "brand_organic_toggle": bool(brand_organic_toggle),
        }
        if is_aigc:
            post_info["is_aigc"] = True

        resp = await self._oauth_request(
            "POST",
            f"{_TIKTOK_API_BASE}/post/publish/video/init/",
            headers={"Content-Type": "application/json; charset=UTF-8"},
            json={"post_info": post_info, "source_info": source_info},
        )
        payload = _check_api_payload(resp)
        data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
        publish_id = str(data.get("publish_id") or "").strip()
        if not publish_id:
            raise RuntimeError("Reponse TikTok sans publish_id.")
        if file_meta is not None:
            upload_url = str(data.get("upload_url") or "").strip()
            if not upload_url:
                raise RuntimeError("Reponse TikTok sans upload_url pour FILE_UPLOAD.")
            file_path, size, chunk_size, total_chunk_count, content_type = file_meta
            await self._upload_file_chunks(
                upload_url, file_path, size, chunk_size, total_chunk_count, content_type
            )
        return {
            "ok": True,
            "mode": "direct_post",
            "privacy_level": privacy_level,
            "publish_id": publish_id,
        }

    async def revoke_access(self) -> None:
        """Retire chez TikTok l'autorisation donnee a l'app (le jeton devient inutilisable)."""
        token = (self.access_token or "").strip()
        if not token:
            return
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                f"{_TIKTOK_API_BASE}/oauth/revoke/",
                data={
                    "client_key": os.environ.get("TIKTOK_CLIENT_KEY", "").strip(),
                    "client_secret": os.environ.get("TIKTOK_CLIENT_SECRET", "").strip(),
                    "token": token,
                },
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
        try:
            payload = resp.json()
        except ValueError:
            payload = {}
        error = payload.get("error") if isinstance(payload, dict) else None
        if resp.status_code >= 400 or (isinstance(error, str) and error):
            detail = payload.get("error_description") if isinstance(payload, dict) else ""
            raise RuntimeError(
                redact_sensitive_text(
                    f"Erreur TikTok ({error or resp.status_code}) : {detail or 'revocation refusee'}"
                )
            )

    async def fetch_publish_status(self, publish_id: str) -> dict[str, Any]:
        """Recupere l'avancement du traitement ou de la publication d'un publish_id."""
        clean_id = (publish_id or "").strip()
        if not clean_id:
            raise ValueError("publish_id requis.")
        resp = await self._oauth_request(
            "POST",
            f"{_TIKTOK_API_BASE}/post/publish/status/fetch/",
            headers={"Content-Type": "application/json; charset=UTF-8"},
            json={"publish_id": clean_id},
        )
        payload = _check_api_payload(resp)
        data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
        return {
            "ok": True,
            "publish_id": clean_id,
            "status": data.get("status"),
            "data": data,
        }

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
        try:
            info = await self.get_creator_info()
            summary = info.get("creator_info", {})
        except Exception:
            info = await self.get_user_info()
            summary = info.get("user", {})
        db.add_event(
            self.id,
            "tiktok.sync",
            {
                "creator_nickname": summary.get("creator_nickname") or summary.get("display_name"),
                "privacy_level_options": summary.get("privacy_level_options"),
            },
            urgency=0,
        )
        self.connected = True
        self.mark_synced()
        return {"ok": True, "summary": summary}
