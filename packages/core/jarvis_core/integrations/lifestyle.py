"""Connecteurs Spotify, Sante (Health Connect / HA) et Finances (import CSV / DSP2 tres prive)."""

from __future__ import annotations

import csv
import html
import io
import os
from typing import Any, Literal

import httpx
from jarvis_shared.rest_models import FactCreate, FactUpdate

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


class LibreFmIntegration(BaseIntegration):
    """Ecoutes Apple Music scrobblees (ex. via Finale) sur Libre.fm.

    Libre.fm reprend l'API Last.fm 2.0 mais sans cle API : seul le pseudo est requis.
    Le service limite le debit, d'ou un nombre d'appels volontairement reduit.
    """

    id = "librefm"
    name = "Libre.fm (Apple Music)"
    priority = 3
    description = (
        "Analyse des gouts musicaux et historique d'ecoute Apple Music via l'API gratuite Libre.fm."
    )
    auth_type: Literal["oauth", "api_key", "url", "csv"] = "api_key"

    API_URL = "https://libre.fm/2.0/"

    def __init__(self, enabled: bool = False) -> None:
        super().__init__(enabled=enabled)
        self.username = os.environ.get("LIBREFM_USERNAME", "").strip()
        self.connected = bool(self.username)

    def get_authorize_url(self) -> str | None:
        return "https://libre.fm/"

    def tools(self) -> list[str]:
        return ["music_taste_profile"]

    async def _request(
        self,
        method: str,
        extra_params: dict[str, Any] | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"method": method, "format": "json", **(extra_params or {})}
        headers = {"User-Agent": "JARVIS/2.0 (personal-assistant)"}
        try:
            if client is not None:
                resp = await client.get(self.API_URL, params=params, headers=headers, timeout=10.0)
            else:
                async with httpx.AsyncClient(timeout=10.0) as local_client:
                    resp = await local_client.get(self.API_URL, params=params, headers=headers)
            if resp.status_code == 429:
                return {
                    "error": 429,
                    "message": "Libre.fm limite les requetes, reessaie plus tard.",
                }
            data = resp.json()
        except Exception as exc:
            return {"error": 0, "message": str(exc)}
        if isinstance(data, dict) and data.get("error"):
            return data
        if resp.status_code >= 400:
            return {"error": resp.status_code, "message": resp.text[:200]}
        return data if isinstance(data, dict) else {"error": 0, "message": "Reponse invalide"}

    @staticmethod
    def _as_list(value: Any) -> list[Any]:
        # L'API renvoie un objet seul (et non une liste) quand il n'y a qu'un resultat.
        if isinstance(value, dict):
            return [value]
        return value if isinstance(value, list) else []

    async def analyze_taste(
        self,
        period: str = "3month",
        limit: int = 10,
        client: httpx.AsyncClient | None = None,
    ) -> dict[str, Any]:
        if not self.username:
            return {"ok": False, "error": "LIBREFM_USERNAME requis."}

        artists_data = await self._request(
            "user.gettopartists",
            {"user": self.username, "period": period, "limit": limit},
            client=client,
        )
        if artists_data.get("error"):
            return {
                "ok": False,
                "error": str(artists_data.get("message") or "Erreur API Libre.fm"),
            }
        tracks_data = await self._request(
            "user.gettoptracks",
            {"user": self.username, "period": period, "limit": limit},
            client=client,
        )
        recent_data = await self._request(
            "user.getrecenttracks",
            {"user": self.username, "limit": min(limit, 15)},
            client=client,
        )

        top_artists = [
            {
                "name": html.unescape(str(a.get("name") or "")).strip(),
                "playcount": int(a.get("playcount") or 0),
            }
            for a in self._as_list((artists_data.get("topartists") or {}).get("artist"))
            if isinstance(a, dict) and a.get("name")
        ]
        top_tracks = [
            {
                "name": html.unescape(str(t.get("name") or "")).strip(),
                "artist": html.unescape(str((t.get("artist") or {}).get("name") or "")).strip(),
                "playcount": int(t.get("playcount") or 0),
            }
            for t in self._as_list((tracks_data.get("toptracks") or {}).get("track"))
            if isinstance(t, dict) and t.get("name")
        ]
        recent_tracks = [
            {
                "name": html.unescape(str(t.get("name") or "")).strip(),
                "artist": html.unescape(str((t.get("artist") or {}).get("#text") or "")).strip(),
            }
            for t in self._as_list((recent_data.get("recenttracks") or {}).get("track"))
            if isinstance(t, dict) and t.get("name")
        ]

        artist_names = ", ".join(str(a["name"]) for a in top_artists[:5])
        track_names = ", ".join(str(t["name"]) for t in (top_tracks or recent_tracks)[:3])
        summary_parts = []
        if artist_names:
            summary_parts.append(f"Artistes favoris ({period}) : {artist_names}")
        if track_names:
            summary_parts.append(f"Titres recents/favoris : {track_names}")
        summary = " ; ".join(summary_parts) if summary_parts else "Aucune ecoute trouvee."

        return {
            "ok": True,
            "username": self.username,
            "period": period,
            "top_artists": top_artists,
            "top_tracks": top_tracks,
            "recent_tracks": recent_tracks,
            "summary": summary,
        }

    async def sync(self, db: MemoryDatabase) -> dict[str, Any]:
        if not self.enabled:
            return {"skipped": True, "reason": "disabled"}
        if not self.connected:
            return {"ok": False, "connected": False, "error": "LIBREFM_USERNAME manquant."}
        profile = await self.analyze_taste(period="3month", limit=10)
        if not profile.get("ok"):
            return {"ok": False, "connected": True, "error": profile.get("error")}
        if profile["top_artists"] or profile["recent_tracks"]:
            self._store_taste_fact(db, profile["summary"])
        self.mark_synced()
        return {
            "ok": True,
            "connected": True,
            "top_artists": len(profile["top_artists"]),
            "recent_tracks": len(profile["recent_tracks"]),
        }

    def _store_taste_fact(self, db: MemoryDatabase, summary: str) -> None:
        """Un seul fait 'gouts_musicaux' actif : le nouveau remplace (supersede) l'ancien."""
        previous = [
            f
            for f in db.list_facts(category="preferences", limit=500)
            if f.predicate == "gouts_musicaux" and f.source == self.id
        ]
        if any(f.text == summary for f in previous):
            return
        new_fact = db.create_fact(
            FactCreate(
                subject="Tom",
                predicate="gouts_musicaux",
                object=summary[:200],
                text=summary,
                category="preferences",
                confidence=0.9,
                source=self.id,
                sensitivity="normal",
            )
        )
        for old in previous:
            db.update_fact(old.id, FactUpdate(superseded_by=new_fact.id))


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
