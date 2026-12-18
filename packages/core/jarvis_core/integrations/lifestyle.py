"""Connecteurs Spotify, Sante (Health Connect / HA) et Finances (import CSV / DSP2 tres prive)."""

from __future__ import annotations

import csv
import io
import os
from typing import Any, Literal

import httpx
from jarvis_shared.rest_models import FactCreate

from ..memory.schema import MemoryDatabase
from .base import (
    BaseIntegration,
    build_spotify_oauth_authorize_url,
    default_oauth_redirect_uri,
)


class SpotifyIntegration(BaseIntegration):
    id = "spotify"
    name = "Spotify"
    priority = 3
    description = "Preferences musicales et lecture via l'API Spotify."
    auth_type: Literal["oauth", "api_key", "url", "csv"] = "oauth"
    oauth_provider: str | None = "spotify"

    def __init__(self, enabled: bool = False) -> None:
        super().__init__(enabled=enabled)
        self._from_env_token = True
        self.access_token = os.environ.get("SPOTIFY_ACCESS_TOKEN", "")
        self.connected = bool(self.access_token)

    def is_oauth_client_configured(self) -> bool:
        return bool(
            os.environ.get("SPOTIFY_CLIENT_ID", "").strip()
            and os.environ.get("SPOTIFY_CLIENT_SECRET", "").strip()
        )

    def get_authorize_url(self) -> str | None:
        client_id = os.environ.get("SPOTIFY_CLIENT_ID", "").strip()
        if client_id:
            return build_spotify_oauth_authorize_url(
                client_id, default_oauth_redirect_uri("spotify")
            )
        return "https://developer.spotify.com/dashboard"

    def tools(self) -> list[str]:
        return []

    async def sync(self, db: MemoryDatabase) -> dict[str, Any]:
        if not self.enabled:
            return {"skipped": True, "reason": "disabled"}
        self.mark_synced()
        return {"ok": True, "connected": self.connected}


class ListenBrainzIntegration(BaseIntegration):
    id = "listenbrainz"
    name = "ListenBrainz (Apple Music)"
    priority = 3
    description = (
        "Analyse des gouts musicaux et historique d'ecoute Apple Music via l'API gratuite ListenBrainz."
    )
    auth_type: Literal["oauth", "api_key", "url", "csv"] = "api_key"

    API_URL = "https://api.listenbrainz.org"
    _PERIOD_MAP: dict[str, str] = {
        "overall": "all_time",
        "all_time": "all_time",
        "7day": "week",
        "week": "week",
        "1month": "month",
        "month": "month",
        "3month": "quarter",
        "quarter": "quarter",
        "6month": "half_yearly",
        "half_yearly": "half_yearly",
        "12month": "year",
        "year": "year",
    }

    def __init__(self, enabled: bool = False) -> None:
        super().__init__(enabled=enabled)
        self.username = os.environ.get("LISTENBRAINZ_USERNAME", "").strip()
        self.user_token = os.environ.get("LISTENBRAINZ_TOKEN", "").strip()
        self.connected = bool(self.username)

    def get_authorize_url(self) -> str | None:
        return "https://listenbrainz.org/settings/"

    def tools(self) -> list[str]:
        return ["music_taste_profile"]

    async def _get(
        self,
        path: str,
        params: dict[str, Any] | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> dict[str, Any]:
        headers: dict[str, str] = {"User-Agent": "JARVIS/2.0 (personal-assistant)"}
        if self.user_token:
            headers["Authorization"] = f"Token {self.user_token}"
        url = f"{self.API_URL}{path}"
        try:
            if client is not None:
                resp = await client.get(url, params=params, headers=headers, timeout=10.0)
            else:
                async with httpx.AsyncClient(timeout=10.0) as local_client:
                    resp = await local_client.get(url, params=params, headers=headers)
            if resp.status_code == 204:
                return {"payload": {}}
            if resp.status_code >= 400:
                return {"error": resp.status_code, "message": resp.text[:200]}
            data = resp.json()
        except Exception as exc:
            return {"error": 0, "message": str(exc)}
        return data if isinstance(data, dict) else {"error": 0, "message": "Reponse invalide"}

    async def analyze_taste(
        self,
        period: str = "quarter",
        limit: int = 10,
        client: httpx.AsyncClient | None = None,
    ) -> dict[str, Any]:
        if not self.username:
            return {"ok": False, "error": "LISTENBRAINZ_USERNAME requis."}

        lb_range = self._PERIOD_MAP.get(period, "quarter")

        artists_data = await self._get(
            f"/1/stats/user/{self.username}/artists",
            {"range": lb_range, "count": limit},
            client=client,
        )
        if artists_data.get("error"):
            return {
                "ok": False,
                "error": str(artists_data.get("message") or "Erreur API ListenBrainz"),
            }

        tracks_data = await self._get(
            f"/1/stats/user/{self.username}/recordings",
            {"range": lb_range, "count": limit},
            client=client,
        )
        recent_data = await self._get(
            f"/1/user/{self.username}/listens",
            {"count": min(limit, 15)},
            client=client,
        )

        raw_artists = ((artists_data.get("payload") or {}).get("artists")) or []
        top_artists = [
            {
                "name": str(a.get("artist_name") or "").strip(),
                "playcount": int(a.get("listen_count") or 0),
            }
            for a in raw_artists
            if isinstance(a, dict) and a.get("artist_name")
        ]

        raw_tracks = ((tracks_data.get("payload") or {}).get("recordings")) or []
        top_tracks = [
            {
                "name": str(t.get("track_name") or "").strip(),
                "artist": str(t.get("artist_name") or "").strip(),
                "playcount": int(t.get("listen_count") or 0),
            }
            for t in raw_tracks
            if isinstance(t, dict) and t.get("track_name")
        ]

        raw_recent = ((recent_data.get("payload") or {}).get("listens")) or []
        recent_tracks: list[dict[str, str]] = []
        for item in raw_recent:
            if not isinstance(item, dict):
                continue
            meta = item.get("track_metadata") or {}
            tname = str(meta.get("track_name") or "").strip()
            aname = str(meta.get("artist_name") or "").strip()
            if tname:
                recent_tracks.append({"name": tname, "artist": aname})

        # Si les stats agregees sont encore vides (nouveau compte), deduire les artistes depuis les ecoutes recentes
        if not top_artists and recent_tracks:
            counts: dict[str, int] = {}
            for rt in recent_tracks:
                if rt["artist"]:
                    counts[rt["artist"]] = counts.get(rt["artist"], 0) + 1
            top_artists = [
                {"name": name, "playcount": cnt}
                for name, cnt in sorted(counts.items(), key=lambda kv: kv[1], reverse=True)[:limit]
            ]

        artist_names = ", ".join(str(a["name"]) for a in top_artists[:5])
        track_names = ", ".join(str(t["name"]) for t in (top_tracks or recent_tracks)[:3])
        summary_parts = []
        if artist_names:
            summary_parts.append(f"Artistes favoris ({lb_range}) : {artist_names}")
        if track_names:
            summary_parts.append(f"Titres recents/favoris : {track_names}")
        summary = " ; ".join(summary_parts) if summary_parts else "Aucune ecoute trouvee."

        return {
            "ok": True,
            "username": self.username,
            "period": lb_range,
            "top_artists": top_artists,
            "top_tracks": top_tracks,
            "recent_tracks": recent_tracks,
            "summary": summary,
        }

    async def sync(self, db: MemoryDatabase) -> dict[str, Any]:
        if not self.enabled:
            return {"skipped": True, "reason": "disabled"}
        if not self.connected:
            return {
                "ok": False,
                "connected": False,
                "error": "LISTENBRAINZ_USERNAME manquant.",
            }
        profile = await self.analyze_taste(period="quarter", limit=10)
        if not profile.get("ok"):
            return {"ok": False, "connected": True, "error": profile.get("error")}
        if profile["top_artists"] or profile["recent_tracks"]:
            db.create_fact(
                FactCreate(
                    subject="Tom",
                    predicate="gouts_musicaux",
                    object=profile["summary"][:200],
                    text=profile["summary"],
                    category="preferences",
                    confidence=0.9,
                    source=self.id,
                    sensitivity="normal",
                )
            )
        self.mark_synced()
        return {
            "ok": True,
            "connected": True,
            "top_artists": len(profile["top_artists"]),
            "recent_tracks": len(profile["recent_tracks"]),
        }


class HealthIntegration(BaseIntegration):
    id = "health"
    name = "Sante (Health Connect)"
    priority = 3
    description = (
        "Sommeil, pas et activite via Health Connect / Home Assistant (donnees tres privees)."
    )

    def __init__(self, enabled: bool = False) -> None:
        super().__init__(enabled=enabled)
        self.connected = bool(os.environ.get("HOME_ASSISTANT_URL"))

    def tools(self) -> list[str]:
        return []

    async def sync(self, db: MemoryDatabase) -> dict[str, Any]:
        if not self.enabled:
            return {"skipped": True, "reason": "disabled"}
        self.mark_synced()
        return {"ok": True, "sensitivity": "très privé"}


class FinanceIntegration(BaseIntegration):
    id = "finance"
    name = "Finances (CSV / DSP2)"
    priority = 3
    description = "Import CSV bancaire ou agregateur DSP2 classe strictement en tres prive."
    auth_type: Literal["oauth", "api_key", "url", "csv"] = "csv"

    def __init__(self, enabled: bool = False) -> None:
        super().__init__(enabled=enabled)
        self.connected = True

    def tools(self) -> list[str]:
        return []

    def import_csv_text(self, csv_text: str, db: MemoryDatabase) -> int:
        reader = csv.DictReader(io.StringIO(csv_text))
        count = 0
        for row in reader:
            label = (row.get("label") or row.get("libelle") or row.get("description") or "").strip()
            amount = (row.get("amount") or row.get("montant") or "").strip()
            date_str = (row.get("date") or "").strip()
            if not label or not amount:
                continue
            db.create_fact(
                FactCreate(
                    subject="Tom",
                    predicate="operation_bancaire",
                    object=f"{label} ({amount})",
                    text=f"[{date_str}] {label} : {amount}",
                    category="finances",
                    confidence=0.95,
                    source=self.id,
                    sensitivity="très privé",
                )
            )
            count += 1
        self.mark_synced()
        return count

    async def sync(self, db: MemoryDatabase) -> dict[str, Any]:
        if not self.enabled:
            return {"skipped": True, "reason": "disabled"}
        self.mark_synced()
        return {"ok": True, "sensitivity": "très privé"}
