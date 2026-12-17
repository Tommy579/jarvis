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


class LastFmIntegration(BaseIntegration):
    id = "lastfm"
    name = "Last.fm (Apple Music)"
    priority = 3
    description = "Analyse des gouts musicaux et historique d'ecoute Apple Music via l'API Last.fm."
    auth_type: Literal["oauth", "api_key", "url", "csv"] = "api_key"

    API_URL = "https://ws.audioscrobbler.com/2.0/"
    _IGNORED_TAGS = frozenset({"seen live", "favorites", "favourite", "albums i own"})

    def __init__(self, enabled: bool = False) -> None:
        super().__init__(enabled=enabled)
        self.api_key = os.environ.get("LASTFM_API_KEY", "").strip()
        self.username = os.environ.get("LASTFM_USERNAME", "").strip()
        self.connected = bool(self.api_key and self.username)

    def get_authorize_url(self) -> str | None:
        return "https://www.last.fm/api/account/create"

    def tools(self) -> list[str]:
        return ["music_taste_profile"]

    async def _request(
        self,
        method: str,
        extra_params: dict[str, Any] | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "method": method,
            "api_key": self.api_key,
            "format": "json",
            **(extra_params or {}),
        }
        try:
            if client is not None:
                resp = await client.get(self.API_URL, params=params, timeout=10.0)
            else:
                async with httpx.AsyncClient(timeout=10.0) as local_client:
                    resp = await local_client.get(self.API_URL, params=params)
            data = resp.json()
        except Exception as exc:
            return {"error": 0, "message": str(exc)}
        if isinstance(data, dict) and data.get("error"):
            return data
        if resp.status_code >= 400:
            return {"error": resp.status_code, "message": resp.text[:200]}
        return data if isinstance(data, dict) else {"error": 0, "message": "Reponse invalide"}

    async def analyze_taste(
        self,
        period: str = "3month",
        limit: int = 10,
        client: httpx.AsyncClient | None = None,
    ) -> dict[str, Any]:
        if not self.api_key or not self.username:
            return {"ok": False, "error": "LASTFM_API_KEY et LASTFM_USERNAME requis."}

        artists_data = await self._request(
            "user.gettopartists",
            {"user": self.username, "period": period, "limit": limit},
            client=client,
        )
        if artists_data.get("error"):
            return {
                "ok": False,
                "error": str(artists_data.get("message") or "Erreur API Last.fm"),
            }

        tracks_data = await self._request(
            "user.gettoptracks",
            {"user": self.username, "period": period, "limit": limit},
            client=client,
        )
        recent_data = await self._request(
            "user.getrecenttracks",
            {"user": self.username, "limit": min(limit, 10)},
            client=client,
        )

        raw_artists = (artists_data.get("topartists") or {}).get("artist") or []
        if isinstance(raw_artists, dict):
            raw_artists = [raw_artists]
        top_artists = [
            {
                "name": str(a.get("name") or "").strip(),
                "playcount": int(a.get("playcount") or 0),
            }
            for a in raw_artists
            if isinstance(a, dict) and a.get("name")
        ]

        raw_tracks = (tracks_data.get("toptracks") or {}).get("track") or []
        if isinstance(raw_tracks, dict):
            raw_tracks = [raw_tracks]
        top_tracks = [
            {
                "name": str(t.get("name") or "").strip(),
                "artist": str((t.get("artist") or {}).get("name") or "").strip(),
                "playcount": int(t.get("playcount") or 0),
            }
            for t in raw_tracks
            if isinstance(t, dict) and t.get("name")
        ]

        raw_recent = (recent_data.get("recenttracks") or {}).get("track") or []
        if isinstance(raw_recent, dict):
            raw_recent = [raw_recent]
        recent_tracks = [
            {
                "name": str(t.get("name") or "").strip(),
                "artist": str((t.get("artist") or {}).get("#text") or "").strip(),
            }
            for t in raw_recent
            if isinstance(t, dict) and t.get("name")
        ]

        genre_scores: dict[str, int] = {}
        for artist in top_artists[:5]:
            tags_data = await self._request(
                "artist.gettoptags",
                {"artist": artist["name"]},
                client=client,
            )
            raw_tags = (tags_data.get("toptags") or {}).get("tag") or []
            if isinstance(raw_tags, dict):
                raw_tags = [raw_tags]
            for tag in raw_tags[:5]:
                if not isinstance(tag, dict):
                    continue
                tag_name = str(tag.get("name") or "").strip().lower()
                if not tag_name or tag_name in self._IGNORED_TAGS:
                    continue
                genre_scores[tag_name] = genre_scores.get(tag_name, 0) + max(
                    1, int(tag.get("count") or 1)
                )

        top_genres = [
            g for g, _ in sorted(genre_scores.items(), key=lambda kv: kv[1], reverse=True)[:8]
        ]

        artist_names = ", ".join(str(a["name"]) for a in top_artists[:5])
        genre_names = ", ".join(top_genres[:5])
        summary_parts = []
        if artist_names:
            summary_parts.append(f"Artistes favoris ({period}) : {artist_names}")
        if genre_names:
            summary_parts.append(f"Genres dominants : {genre_names}")
        summary = " ; ".join(summary_parts) if summary_parts else "Aucune ecoute trouvee."

        return {
            "ok": True,
            "username": self.username,
            "period": period,
            "top_artists": top_artists,
            "top_tracks": top_tracks,
            "recent_tracks": recent_tracks,
            "top_genres": top_genres,
            "summary": summary,
        }

    async def sync(self, db: MemoryDatabase) -> dict[str, Any]:
        if not self.enabled:
            return {"skipped": True, "reason": "disabled"}
        if not self.connected:
            return {
                "ok": False,
                "connected": False,
                "error": "LASTFM_API_KEY ou LASTFM_USERNAME manquant.",
            }
        profile = await self.analyze_taste(period="3month", limit=10)
        if not profile.get("ok"):
            return {"ok": False, "connected": True, "error": profile.get("error")}
        if profile["top_artists"] or profile["top_genres"]:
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
            "top_genres": profile["top_genres"],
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
