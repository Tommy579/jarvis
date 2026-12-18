"""Outils agent pour les integrations Mail et Agenda (Gmail, Outlook, Google/Apple Calendar)."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import html
import json
import mimetypes
import os
import re
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from email.utils import parseaddr, parsedate_to_datetime
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

import httpx
from jarvis_shared.models import RiskLevel, utc_now_iso
from jarvis_shared.rest_models import (
    MissionConfig,
    MissionDeploymentRecord,
    MissionOfferRecord,
    RevenueOracleConfig,
)
from pydantic import BaseModel, Field, field_validator

from ..integrations.apple_calendar import AppleCalendarIntegration
from ..integrations.gmail import GmailIntegration
from ..integrations.google_calendar import GoogleCalendarIntegration
from ..integrations.lifestyle import ListenBrainzIntegration
from ..integrations.outlook import OutlookCalendarIntegration, OutlookMailIntegration
from ..integrations.tiktok import TikTokIntegration
from ..integrations.tiktok_queue import write_sidecar
from ..integrations.trading_bot import read_trading_status
from ..sandbox_runner import execute_in_sandbox, get_active_sandbox_url
from .autonomy import ACTIVE_GOAL_ID, ACTIVE_MISSION_WORKDIR, extract_domain
from .browser import validate_profile_name
from .registry import ToolSpec


class MailSearchArgs(BaseModel):
    query: str = Field(
        default="is:unread", description="Requete de recherche mail (ex: is:unread, from:alice)."
    )
    max_results: int = Field(default=10, ge=1, le=25, description="Nombre maximal de messages.")
    provider: Literal["auto", "google", "outlook"] = Field(
        default="auto", description="Fournisseur cible (auto, google ou outlook)."
    )


class MailComposeArgs(BaseModel):
    to: str = Field(..., min_length=3, description="Adresse courriel du destinataire.")
    subject: str = Field(..., min_length=1, description="Objet du courriel.")
    body: str = Field(..., min_length=1, description="Contenu texte du courriel.")
    provider: Literal["auto", "google", "outlook"] = Field(
        default="auto", description="Fournisseur cible (auto, google ou outlook)."
    )


class CalendarListArgs(BaseModel):
    max_results: int = Field(default=10, ge=1, le=25, description="Nombre maximal d'evenements.")
    provider: Literal["auto", "google", "outlook", "apple"] = Field(
        default="auto", description="Fournisseur agenda (auto, google, outlook ou apple)."
    )


class CalendarCreateArgs(BaseModel):
    summary: str = Field(..., min_length=1, description="Titre de l'evenement.")
    start_iso: str = Field(..., min_length=10, description="Date/heure de debut ISO 8601.")
    end_iso: str = Field(..., min_length=10, description="Date/heure de fin ISO 8601.")
    provider: Literal["auto", "google", "outlook"] = Field(
        default="auto", description="Fournisseur cible (auto, google ou outlook)."
    )


class TradingStatusArgs(BaseModel):
    history_limit: int = Field(
        default=5, ge=1, le=30, description="Nombre de cycles recents a lire."
    )
    audit_limit: int = Field(
        default=10, ge=1, le=50, description="Nombre d'evenements d'audit recents."
    )


class MusicTasteProfileArgs(BaseModel):
    period: Literal["overall", "7day", "1month", "3month", "6month", "12month"] = Field(
        default="3month",
        description="Periode d'analyse des ecoutes Last.fm.",
    )
    limit: int = Field(default=10, ge=1, le=25, description="Nombre max d'artistes/titres.")


class TikTokCreatorInfoArgs(BaseModel):
    pass


class TikTokPreparePostArgs(BaseModel):
    video_name: str = Field(
        ...,
        min_length=1,
        description="Nom du fichier video dans jarvis-data/tiktok/pretes/ (ex. final.mp4).",
    )
    caption: str = Field(
        ..., max_length=2200, description="Legende proposee (texte + hashtags)."
    )
    is_aigc: bool = Field(
        default=True, description="La video contient du contenu genere par IA."
    )


class TikTokPublishStatusArgs(BaseModel):
    publish_id: str = Field(
        ..., min_length=1, description="Identifiant publish_id retourne par TikTok."
    )


class WaitForVerificationCodeArgs(BaseModel):
    sender_filter: str = Field(
        ...,
        min_length=1,
        max_length=200,
        description="Sous-chaine ou domaine attendu de l'expediteur (ex: stripe.com, github.com).",
    )
    subject_contains: str | None = Field(
        default=None,
        max_length=200,
        description="Sous-chaine optionnelle attendue dans l'objet du courriel.",
    )
    timeout_seconds: int = Field(
        default=120,
        ge=1,
        le=300,
        description="Delai maximal d'attente en secondes (borne a 300s).",
    )
    poll_interval_seconds: int = Field(
        default=5,
        ge=1,
        le=60,
        description="Intervalle de verification en secondes.",
    )
    since_minutes: int = Field(
        default=5,
        ge=1,
        le=1440,
        description="Fenetre temporelle des courriels recents a inspecter (en minutes).",
    )


_CTRL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]+")
_STRICT_EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_HTML_HREF_RE = re.compile(r"""href\s*=\s*["']([^"']+)["']""", re.IGNORECASE)
_PLAIN_URL_RE = re.compile(r"https?://[^\s<>\"'\]\)]+")
_STATIC_ASSET_EXT_RE = re.compile(
    r"\.(?:png|jpe?g|gif|svg|css|ico|woff2?|ttf)(?:$|[?#])", re.IGNORECASE
)
_VERIFICATION_URL_KEYWORDS = (
    "verify",
    "confirm",
    "activate",
    "auth",
    "login",
    "signin",
    "sign-in",
    "magic",
    "validate",
)
_CONTEXT_OTP_RE = re.compile(
    r"(?i)(?:code|otp|pin|passcode|verification|v[eé]rification|2fa|token|security|s[eé]curit[eé]|confirmation)"
    r"[^\n\r]{0,40}?\b([A-Z0-9]{4,8}|[0-9]{3}-[0-9]{3})\b"
)
_STANDALONE_DIGIT_OTP_RE = re.compile(r"\b(\d{4,8})\b")


def _sanitize_sender_address(raw_sender: str) -> str:
    """Extrait uniquement l'adresse courriel nettoyee (jamais le nom d'affichage libre)."""
    _, addr = parseaddr(str(raw_sender or ""))
    cleaned = _CTRL_CHARS_RE.sub("", addr).strip()
    if not cleaned:
        m = _STRICT_EMAIL_RE.search(str(raw_sender or ""))
        cleaned = m.group(0) if m else ""
    return cleaned[:120]


def _parse_message_datetime(msg: dict[str, Any]) -> datetime | None:
    """Normalise la date de reception d'un message Gmail ou Outlook en UTC."""
    internal_ms = msg.get("internalDate")
    if internal_ms is not None and str(internal_ms).strip().isdigit():
        try:
            return datetime.fromtimestamp(int(str(internal_ms).strip()) / 1000.0, tz=timezone.utc)
        except (OSError, OverflowError, ValueError):
            pass

    for key in ("received_at", "receivedDateTime"):
        raw_iso = str(msg.get(key) or "").strip()
        if raw_iso:
            try:
                dt = datetime.fromisoformat(raw_iso.replace("Z", "+00:00"))
                return (
                    dt.replace(tzinfo=timezone.utc)
                    if dt.tzinfo is None
                    else dt.astimezone(timezone.utc)
                )
            except ValueError:
                pass

    raw_date = str(msg.get("date") or "").strip()
    if raw_date:
        try:
            dt = parsedate_to_datetime(raw_date)
            return (
                dt.replace(tzinfo=timezone.utc)
                if dt.tzinfo is None
                else dt.astimezone(timezone.utc)
            )
        except (TypeError, ValueError):
            pass
    return None


def extract_verification_urls(text: str, html_text: str = "") -> list[str]:
    """Extrait de maniere deterministe les URLs de verification / magic links."""
    candidates: list[str] = []
    if html_text:
        for m in _HTML_HREF_RE.finditer(html_text):
            candidates.append(html.unescape(m.group(1)))
    combined_plain = f"{text or ''}\n{html.unescape(html_text or '')}"
    for m in _PLAIN_URL_RE.finditer(combined_plain):
        candidates.append(m.group(0))

    seen: set[str] = set()
    urls: list[str] = []
    for raw in candidates:
        cleaned = raw.strip().rstrip(".,;)>'\"")
        if not cleaned or _CTRL_CHARS_RE.search(cleaned) or any(ch.isspace() for ch in cleaned):
            continue
        low = cleaned.lower()
        if not low.startswith(("http://", "https://")):
            continue
        if _STATIC_ASSET_EXT_RE.search(low) or "unsubscribe" in low:
            continue
        if not any(kw in low for kw in _VERIFICATION_URL_KEYWORDS):
            continue
        if cleaned not in seen:
            seen.add(cleaned)
            urls.append(cleaned)
    return urls


def extract_verification_codes(text: str, html_text: str = "") -> list[str]:
    """Extrait de maniere deterministe les codes OTP en ignorant prix, dates et annees."""
    stripped_html = html.unescape(_HTML_TAG_RE.sub(" ", html_text or ""))
    combined = f"{text or ''}\n{stripped_html}"
    # Supprime URLs, adresses mail, couleurs hex, prix/devises, dates, heures, decimaux, CSS, tels.
    scrubbed = re.sub(r"https?://\S+", " ", combined)
    scrubbed = re.sub(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}", " ", scrubbed)
    scrubbed = re.sub(r"#[0-9a-fA-F]{3,8}\b", " ", scrubbed)
    scrubbed = re.sub(
        r"(?:€|\$|£|\bEUR\b|\bUSD\b|\bGBP\b)\s*\d+(?:[.,]\d+)?", " ", scrubbed, flags=re.IGNORECASE
    )
    scrubbed = re.sub(
        r"\d+(?:[.,]\d+)?\s*(?:€|\$|£|\bEUR\b|\bUSD\b|\bGBP\b)", " ", scrubbed, flags=re.IGNORECASE
    )
    scrubbed = re.sub(r"\b\d{4}[-/]\d{1,2}[-/]\d{1,2}\b", " ", scrubbed)
    scrubbed = re.sub(r"\b\d{1,2}[-/]\d{1,2}[-/]\d{2,4}\b", " ", scrubbed)
    scrubbed = re.sub(r"\b\d{1,2}:\d{2}(?::\d{2})?\b", " ", scrubbed)
    scrubbed = re.sub(r"\b\d+[.,]\d+\b", " ", scrubbed)
    scrubbed = re.sub(r"\b\d+(?:px|em|rem|pt|vh|vw|%)\b", " ", scrubbed, flags=re.IGNORECASE)
    scrubbed = re.sub(r"\+\d[\d\s-]{6,}", " ", scrubbed)

    codes: list[str] = []
    seen: set[str] = set()

    def _add(cand: str) -> None:
        normalized = cand.strip()
        if not normalized or not any(ch.isdigit() for ch in normalized):
            return
        if normalized.isdigit() and len(normalized) == 4 and 1900 <= int(normalized) <= 2099:
            return
        if normalized not in seen:
            seen.add(normalized)
            codes.append(normalized)

    for m in _CONTEXT_OTP_RE.finditer(scrubbed):
        _add(m.group(1))
    for m in _STANDALONE_DIGIT_OTP_RE.finditer(scrubbed):
        _add(m.group(1))

    # Place les codes 6 chiffres en tete s'il y en a plusieurs.
    codes.sort(key=lambda c: 0 if (c.isdigit() and len(c) == 6) else 1)
    return codes


PROJECT_NAME_RE = re.compile(r"^[a-z0-9-]{3,40}$")
_SAFE_HEALTH_PATH_RE = re.compile(r"^/[A-Za-z0-9._~!$&'()*+,;=:@/?%-]*$")


def is_test_payment_key(provider: str, key: str) -> bool:
    """Detecte les cles de test/sandbox pour Stripe et Polar."""
    clean = (key or "").strip()
    low = clean.lower()
    if not clean:
        return True
    if provider == "stripe":
        return low.startswith(("sk_test_", "rk_test_", "pk_test_", "pk_live_")) or "_test_" in low
    if provider == "polar":
        return low.startswith(("polar_oat_test_", "test_")) or "sandbox" in low
    return False


def compute_funnel_diagnosis(visitors: int | None, paid_orders: int | None) -> str:
    """Calcule un diagnostic actionnable du funnel d'acquisition."""
    if paid_orders is not None and paid_orders >= 1:
        return "scale"
    if visitors is not None and visitors == 0:
        return "distribution"
    if visitors is not None and visitors >= 30 and (paid_orders is None or paid_orders == 0):
        return "offer_conversion"
    return "insufficient_data"


class CreatePaymentOfferArgs(BaseModel):
    provider: Literal["polar", "stripe"] = Field(
        ..., description="Fournisseur de paiement live (polar ou stripe)."
    )
    name: str = Field(..., min_length=1, max_length=120, description="Nom commercial de l'offre.")
    description: str = Field(
        ..., min_length=1, max_length=1000, description="Description claire de l'offre."
    )
    price_eur: float = Field(
        ..., ge=1.0, le=500.0, description="Prix en EUR strictement compris entre 1.0 et 500.0."
    )
    billing_type: Literal["one_time", "recurring_monthly"] = Field(
        default="one_time", description="Mode de facturation (one_time ou recurring_monthly)."
    )
    success_url: str | None = Field(
        default=None, description="URL de redirection apres paiement reussi (http/https)."
    )
    metadata: dict[str, str] | None = Field(
        default=None, description="Metadonnees additionnelles associees au produit."
    )


class DeployProjectArgs(BaseModel):
    project_dir: str = Field(
        ...,
        min_length=1,
        max_length=200,
        description="Chemin relatif du projet dans le workdir de la mission (ex: '.' ou 'site').",
    )
    provider: Literal["cloudflare_pages", "cloudflare_workers", "vercel"] = Field(
        ..., description="Plateforme cible de deploiement."
    )
    project_name: str = Field(
        ...,
        min_length=3,
        max_length=40,
        description="Nom du projet (regex stricte ^[a-z0-9-]{3,40}$).",
    )
    build_command: str | None = Field(
        default=None,
        max_length=400,
        description="Commande de build optionnelle executee uniquement dans la sandbox.",
    )
    output_dir: str = Field(
        default="dist",
        min_length=1,
        max_length=200,
        description="Dossier relatif contenant les artefacts a deployer.",
    )
    healthcheck_path: str = Field(
        default="/",
        min_length=1,
        max_length=200,
        description="Chemin HTTP verifie apres deploiement.",
    )

    @field_validator("project_name")
    @classmethod
    def _validate_project_name(cls, value: str) -> str:
        if not PROJECT_NAME_RE.fullmatch(value):
            raise ValueError("Nom de projet invalide : uniquement ^[a-z0-9-]{3,40}$.")
        return value


class GetFunnelMetricsArgs(BaseModel):
    window_hours: int = Field(
        default=24,
        ge=1,
        le=720,
        description="Fenetre d'observation des metriques (en heures).",
    )


FQDN_RE = re.compile(r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}$")


class RegisterDomainArgs(BaseModel):
    domain: str = Field(
        ..., min_length=4, max_length=253, description="Nom de domaine FQDN a enregistrer."
    )
    max_price_eur: float = Field(..., gt=0.0, le=500.0, description="Prix maximal accepte en EUR.")
    auto_configure_dns: dict[str, str] | None = Field(
        default=None,
        description="Enregistrements DNS optionnels apres achat (ex: {'CNAME': 'app.pages.dev'}).",
    )
    idempotency_key: str | None = Field(
        default=None, max_length=200, description="Cle d'idempotence anti double-achat."
    )

    @field_validator("domain")
    @classmethod
    def _validate_fqdn(cls, value: str) -> str:
        clean = (value or "").strip().lower().rstrip(".")
        if not FQDN_RE.fullmatch(clean):
            raise ValueError(f"Nom de domaine FQDN invalide : {value!r}")
        return clean


class PayCheckoutWithVirtualCardArgs(BaseModel):
    profile_name: str = Field(
        default="default",
        description="Profil navigateur persistant contenant le checkout actif.",
    )
    expected_merchant_domain: str = Field(
        ..., min_length=3, max_length=200, description="Domaine marchand HTTPS attendu."
    )
    expected_amount_eur: float = Field(
        ..., gt=0.0, le=10000.0, description="Montant exact attendu en EUR."
    )
    purpose: str = Field(..., min_length=1, max_length=500, description="Objet de l'achat.")
    idempotency_key: str = Field(
        ..., min_length=1, max_length=200, description="Cle d'idempotence obligatoire."
    )

    @field_validator("profile_name")
    @classmethod
    def _validate_profile(cls, value: str) -> str:
        return validate_profile_name(value)


class IntegrationToolkit:
    """Expose les outils Mail et Agenda connectes dans ToolRegistry."""

    def __init__(
        self,
        *,
        sleep_fn: Callable[[float], Any] | None = None,
        now_fn: Callable[[], datetime] | None = None,
        secret_vault: Any = None,
        secret_store: Any = None,
        revenue_oracle: Any = None,
        goal_manager: Any = None,
        sandbox_manager: Any = None,
        spending_toolkit: Any = None,
        browser_toolkit: Any = None,
        checkout_driver: Any = None,
        http_client: httpx.AsyncClient | None = None,
        tiktok_data_dir: Path | None = None,
    ) -> None:
        self._tiktok_data_dir = tiktok_data_dir
        self._sleep_fn = sleep_fn or asyncio.sleep
        self._now_fn = now_fn or (lambda: datetime.now(timezone.utc))
        self.secret_vault = secret_vault
        self.secret_store = secret_store
        self.revenue_oracle = revenue_oracle
        self.goal_manager = goal_manager
        self.sandbox_manager = sandbox_manager
        self.spending_toolkit = spending_toolkit
        self.browser_toolkit = browser_toolkit
        self.checkout_driver = checkout_driver
        self.http_client = http_client

    def bind_goal_manager(self, goal_manager: Any) -> None:
        self.goal_manager = goal_manager

    def bind_spending_and_browser(
        self, *, spending_toolkit: Any = None, browser_toolkit: Any = None
    ) -> None:
        if spending_toolkit is not None:
            self.spending_toolkit = spending_toolkit
        if browser_toolkit is not None:
            self.browser_toolkit = browser_toolkit

    def _get_vault_secret(self, vault_key: str, env_key: str) -> str:
        if self.secret_vault is not None:
            for candidate in (vault_key, env_key):
                try:
                    val = self.secret_vault.get_secret_value(candidate)
                    if val:
                        return str(val).strip()
                except Exception:
                    continue
        if self.secret_store is not None:
            try:
                val = self.secret_store.get_secret(env_key, default="")
                if val:
                    return str(val).strip()
            except Exception:
                pass
        return ""

    def _get_active_goal(self) -> Any:
        gid = ACTIVE_GOAL_ID.get()
        if not gid or self.goal_manager is None:
            return None
        return self.goal_manager.get_goal(gid)

    def _persist_active_goal(self, goal: Any) -> None:
        if (
            goal is not None
            and self.goal_manager is not None
            and hasattr(self.goal_manager, "_persist_goal")
        ):
            self.goal_manager._persist_goal(goal)

    async def _http_request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
        json_body: Any | None = None,
        data: dict[str, Any] | None = None,
        content: bytes | None = None,
        files: Any | None = None,
        timeout: float = 20.0,
    ) -> httpx.Response:
        if self.http_client is not None:
            kwargs: dict[str, Any] = {"headers": headers, "params": params, "timeout": timeout}
            if json_body is not None:
                kwargs["json"] = json_body
            if data is not None:
                kwargs["data"] = data
            if content is not None:
                kwargs["content"] = content
            if files is not None:
                kwargs["files"] = files
            return await self.http_client.request(method, url, **kwargs)
        async with httpx.AsyncClient(timeout=timeout) as client:
            return await client.request(
                method,
                url,
                headers=headers,
                params=params,
                json=json_body,
                data=data,
                content=content,
                files=files,
            )

    @staticmethod
    def _google_token() -> str:
        return os.environ.get("GOOGLE_OAUTH_ACCESS_TOKEN", "").strip()

    @staticmethod
    def _microsoft_token() -> str:
        return os.environ.get("MICROSOFT_OAUTH_ACCESS_TOKEN", "").strip()

    @staticmethod
    def _apple_ics_url() -> str:
        return os.environ.get("APPLE_CALENDAR_ICS_URL", "").strip()

    @staticmethod
    def _tiktok_token() -> str:
        return os.environ.get("TIKTOK_ACCESS_TOKEN", "").strip()

    def _pick_mail_connector(
        self, provider: str
    ) -> tuple[str, GmailIntegration | OutlookMailIntegration] | tuple[None, None]:
        g_tok = self._google_token()
        m_tok = self._microsoft_token()
        if provider == "google" or (provider == "auto" and g_tok):
            return (
                ("google", GmailIntegration(access_token=g_tok, enabled=True))
                if g_tok
                else (None, None)
            )
        if provider == "outlook" or (provider == "auto" and m_tok):
            return (
                ("outlook", OutlookMailIntegration(access_token=m_tok, enabled=True))
                if m_tok
                else (None, None)
            )
        return (None, None)

    async def mail_search(self, args: MailSearchArgs) -> dict[str, Any]:
        prov, connector = self._pick_mail_connector(args.provider)
        if connector is None:
            return {"ok": False, "error": "Aucun compte mail connecte (Gmail ou Outlook)."}
        if isinstance(connector, GmailIntegration):
            raw = await connector.list_messages(query=args.query, max_results=args.max_results)
            sem = asyncio.Semaphore(5)

            async def _fetch_one(msg_id: str) -> dict[str, Any]:
                async with sem:
                    return await connector.get_message(msg_id)

            ids = [str(m["id"]) for m in raw[: args.max_results] if m.get("id")]
            detailed = await asyncio.gather(*(_fetch_one(mid) for mid in ids)) if ids else []
            return {"ok": True, "provider": prov, "messages": list(detailed)}
        raw = await connector.list_messages(max_results=args.max_results, query=args.query)
        return {"ok": True, "provider": prov, "messages": raw}

    async def wait_for_verification_code(self, args: WaitForVerificationCodeArgs) -> dict[str, Any]:
        """Attend un courriel OTP/magic-link recent et renvoie uniquement un JSON strict."""
        prov, connector = self._pick_mail_connector("auto")
        if connector is None or prov is None:
            return {"ok": False, "error": "no_mail_provider_configured"}

        provider_label = "gmail" if prov == "google" else "outlook"
        timeout_s = max(1, min(int(args.timeout_seconds), 300))
        poll_s = max(1, int(args.poll_interval_seconds))
        sender_needle = args.sender_filter.strip().lower()
        subject_needle = (args.subject_contains or "").strip().lower()

        started_at = self._now_fn()
        cutoff = started_at - timedelta(minutes=int(args.since_minutes))
        elapsed = 0.0

        while True:
            candidates: list[tuple[datetime, str, list[str], list[str]]] = []
            if isinstance(connector, GmailIntegration):
                query = f"from:{args.sender_filter.strip()} after:{int(cutoff.timestamp())}"
                raw_list = await connector.list_messages(query=query, max_results=10)
                for item in raw_list[:10]:
                    msg_id = str(item.get("id") or "")
                    if not msg_id:
                        continue
                    try:
                        msg = await connector.get_message(msg_id, include_body=True)
                    except TypeError:
                        msg = await connector.get_message(msg_id)
                    raw_sender = str(msg.get("from", ""))
                    raw_subject = str(msg.get("subject", ""))
                    msg_dt = _parse_message_datetime(msg)
                    if sender_needle not in raw_sender.lower():
                        continue
                    if subject_needle and subject_needle not in raw_subject.lower():
                        continue
                    if msg_dt is None or msg_dt < cutoff:
                        continue
                    plain = "\n".join(
                        p
                        for p in (
                            raw_subject,
                            str(msg.get("snippet", "")),
                            str(msg.get("body_text", "")),
                        )
                        if p
                    )
                    html_body = str(msg.get("body_html", ""))
                    codes = extract_verification_codes(plain, html_body)
                    urls = extract_verification_urls(plain, html_body)
                    if codes or urls:
                        candidates.append((msg_dt, raw_sender, codes, urls))
            else:
                since_iso = cutoff.strftime("%Y-%m-%dT%H:%M:%SZ")
                try:
                    raw_list = await connector.list_messages(
                        max_results=10, include_body=True, since_iso=since_iso
                    )
                except TypeError:
                    raw_list = await connector.list_messages(max_results=10)
                for msg in raw_list[:10]:
                    raw_sender = str(
                        (msg.get("from") or {}).get("emailAddress", {}).get("address", "")
                        or msg.get("from", "")
                    )
                    raw_subject = str(msg.get("subject", ""))
                    msg_dt = _parse_message_datetime(msg)
                    if sender_needle not in raw_sender.lower():
                        continue
                    if subject_needle and subject_needle not in raw_subject.lower():
                        continue
                    if msg_dt is None or msg_dt < cutoff:
                        continue
                    body_obj = msg.get("body") or {}
                    body_content = str(body_obj.get("content", "") or "")
                    body_type = str(body_obj.get("contentType", "") or "").lower()
                    html_body = body_content if body_type == "html" else ""
                    plain_body = "" if body_type == "html" else body_content
                    plain = "\n".join(
                        p for p in (raw_subject, str(msg.get("bodyPreview", "")), plain_body) if p
                    )
                    codes = extract_verification_codes(plain, html_body)
                    urls = extract_verification_urls(plain, html_body)
                    if codes or urls:
                        candidates.append((msg_dt, raw_sender, codes, urls))

            if candidates:
                candidates.sort(key=lambda c: c[0], reverse=True)
                best_dt, best_sender, best_codes, best_urls = candidates[0]
                return {
                    "ok": True,
                    "provider": provider_label,
                    "sender": _sanitize_sender_address(best_sender),
                    "received_at": best_dt.isoformat(),
                    "codes": best_codes,
                    "verification_urls": best_urls,
                }

            remaining = timeout_s - elapsed
            if remaining <= 0:
                return {"ok": False, "error": "timeout", "provider": provider_label}
            step_sleep = min(float(poll_s), remaining)
            await self._sleep_fn(step_sleep)
            elapsed += step_sleep

    async def mail_draft(self, args: MailComposeArgs) -> dict[str, Any]:
        prov, connector = self._pick_mail_connector(args.provider)
        if connector is None:
            return {"ok": False, "error": "Aucun compte mail connecte (Gmail ou Outlook)."}
        res = await connector.create_draft(args.to, args.subject, args.body)
        return {**res, "provider": prov}

    async def mail_send(self, args: MailComposeArgs) -> dict[str, Any]:
        prov, connector = self._pick_mail_connector(args.provider)
        if connector is None:
            return {"ok": False, "error": "Aucun compte mail connecte (Gmail ou Outlook)."}
        res = await connector.send_message(args.to, args.subject, args.body)
        return {**res, "provider": prov}

    async def calendar_list_events(self, args: CalendarListArgs) -> dict[str, Any]:
        events: list[dict[str, Any]] = []
        errors: dict[str, str] = {}
        g_tok = self._google_token()
        m_tok = self._microsoft_token()
        a_url = self._apple_ics_url()

        requested_available = False
        if args.provider in ("auto", "google") and g_tok:
            requested_available = True
            try:
                items = await GoogleCalendarIntegration(
                    access_token=g_tok, enabled=True
                ).list_upcoming_events(max_results=args.max_results)
                events.extend({"provider": "google", **ev} for ev in items)
            except Exception as exc:
                errors["google"] = str(exc)
        if args.provider in ("auto", "outlook") and m_tok:
            requested_available = True
            try:
                items = await OutlookCalendarIntegration(
                    access_token=m_tok, enabled=True
                ).list_upcoming_events(max_results=args.max_results)
                events.extend({"provider": "outlook", **ev} for ev in items)
            except Exception as exc:
                errors["outlook"] = str(exc)
        if args.provider in ("auto", "apple") and a_url:
            requested_available = True
            try:
                items = await AppleCalendarIntegration(
                    ics_url=a_url, enabled=True
                ).list_upcoming_events(max_results=args.max_results)
                events.extend({"provider": "apple", **ev} for ev in items)
            except Exception as exc:
                errors["apple"] = str(exc)

        if not requested_available:
            label = args.provider if args.provider != "auto" else "Google, Outlook ou Apple"
            return {"ok": False, "error": f"Aucun agenda connecte ({label})."}

        events.sort(key=lambda ev: str(ev.get("start") or ""))
        out: dict[str, Any] = {"ok": True, "events": events[: args.max_results]}
        if errors:
            out["partial_errors"] = errors
        return out

    async def calendar_create_event(self, args: CalendarCreateArgs) -> dict[str, Any]:
        g_tok = self._google_token()
        m_tok = self._microsoft_token()
        if args.provider == "google" or (args.provider == "auto" and g_tok):
            if not g_tok:
                return {"ok": False, "error": "Jeton Google Calendar manquant."}
            res = await GoogleCalendarIntegration(access_token=g_tok, enabled=True).create_event(
                args.summary, args.start_iso, args.end_iso
            )
            return {**res, "provider": "google"}
        if args.provider == "outlook" or (args.provider == "auto" and m_tok):
            if not m_tok:
                return {"ok": False, "error": "Jeton Outlook Calendar manquant."}
            res = await OutlookCalendarIntegration(access_token=m_tok, enabled=True).create_event(
                args.summary, args.start_iso, args.end_iso
            )
            return {**res, "provider": "outlook"}
        return {"ok": False, "error": "Aucun agenda editable connecte (Google ou Outlook)."}

    async def trading_status(self, args: TradingStatusArgs) -> dict[str, Any]:
        """Lit l'etat du TraderBot (positions, equite, historique des cycles et audit)."""
        return await asyncio.to_thread(
            read_trading_status,
            history_limit=args.history_limit,
            audit_limit=args.audit_limit,
        )

    def _get_tiktok_connector(self) -> TikTokIntegration | None:
        token = self._tiktok_token()
        if not token:
            return None
        return TikTokIntegration(access_token=token, enabled=True)

    async def tiktok_creator_info(self, _args: TikTokCreatorInfoArgs) -> dict[str, Any]:
        connector = self._get_tiktok_connector()
        if connector is None:
            return {
                "ok": False,
                "error": "Aucun compte TikTok connecte (configure OAuth dans Config > Integrations).",
            }
        try:
            return await connector.get_creator_info()
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    async def tiktok_prepare_post(self, args: TikTokPreparePostArgs) -> dict[str, Any]:
        """Prepare une publication (legende, label IA) sans rien publier : l'humain publie."""
        if self._tiktok_data_dir is None:
            return {"ok": False, "error": "Dossier TikTok indisponible."}
        try:
            sidecar = write_sidecar(
                self._tiktok_data_dir,
                args.video_name,
                caption=args.caption,
                is_aigc=args.is_aigc,
            )
        except FileNotFoundError:
            return {
                "ok": False,
                "error": "Video introuvable dans jarvis-data/tiktok/pretes/.",
            }
        return {
            "ok": True,
            "video_name": args.video_name,
            "sidecar": str(sidecar),
            "next_step": "La publication se fait par un clic humain dans le panneau TikTok.",
        }

    async def tiktok_publish_status(self, args: TikTokPublishStatusArgs) -> dict[str, Any]:
        connector = self._get_tiktok_connector()
        if connector is None:
            return {
                "ok": False,
                "error": "Aucun compte TikTok connecte (configure OAuth dans Config > Integrations).",
            }
        try:
            return await connector.fetch_publish_status(args.publish_id)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    @staticmethod
    def _resolve_mission_relpath(
        raw_rel: str, mission_root: Path, *, allow_dot: bool = True
    ) -> Path:
        cleaned = (raw_rel or "").strip()
        if not cleaned:
            raise ValueError("Chemin relatif requis.")
        if "\x00" in cleaned:
            raise ValueError("Caractere nul interdit dans le chemin.")
        cand = Path(cleaned)
        if cand.is_absolute():
            raise ValueError(f"Chemin absolu interdit hors mission : {raw_rel!r}")
        if ".." in cand.parts:
            raise ValueError(f"Traversee '..' interdite : {raw_rel!r}")
        if cleaned == "." and not allow_dot:
            raise ValueError("Chemin '.' non autorise ici.")
        resolved = (mission_root / cand).resolve()
        if resolved != mission_root and not resolved.is_relative_to(mission_root):
            raise ValueError(f"Chemin hors du dossier mission : {raw_rel!r}")
        return resolved

    async def create_payment_offer(self, args: CreatePaymentOfferArgs) -> dict[str, Any]:
        """Cree un produit et un lien de paiement reel (Stripe live ou Polar) sans exposer payout/IBAN."""
        if args.success_url:
            parsed_url = urlparse(args.success_url.strip())
            if parsed_url.scheme.lower() not in {"http", "https"} or not parsed_url.hostname:
                return {"ok": False, "error": "success_url invalide (http:// ou https:// attendu)."}

        mission_id = ACTIVE_GOAL_ID.get() or ""
        merged_meta: dict[str, str] = {
            str(k)[:40]: str(v)[:200] for k, v in (args.metadata or {}).items()
        }
        if mission_id:
            merged_meta["mission_id"] = mission_id

        price_eur = round(float(args.price_eur), 2)
        amount_cents = int(round(price_eur * 100))

        if args.provider == "stripe":
            api_key = self._get_vault_secret("stripe_api_key", "STRIPE_API_KEY")
            if not api_key:
                return {"ok": False, "error": "STRIPE_API_KEY absent du coffre-fort."}
            if is_test_payment_key("stripe", api_key):
                return {
                    "ok": False,
                    "error": "Cle Stripe de test/sandbox (sk_test_/rk_test_) refusee : utilisez une cle live.",
                }
            headers = {"Authorization": f"Bearer {api_key}"}
            try:
                prod_data: dict[str, Any] = {
                    "name": args.name.strip(),
                    "description": args.description.strip(),
                }
                for mk, mv in merged_meta.items():
                    prod_data[f"metadata[{mk}]"] = mv
                prod_resp = await self._http_request(
                    "POST",
                    "https://api.stripe.com/v1/products",
                    headers=headers,
                    data=prod_data,
                )
                prod_resp.raise_for_status()
                prod_json = prod_resp.json()
                if prod_json.get("livemode") is False:
                    return {"ok": False, "error": "Reponse Stripe livemode=false refusee."}
                product_id = str(prod_json.get("id") or "").strip()
                if not product_id:
                    return {"ok": False, "error": "Reponse Stripe sans product_id."}

                price_data: dict[str, Any] = {
                    "product": product_id,
                    "unit_amount": str(amount_cents),
                    "currency": "eur",
                }
                if args.billing_type == "recurring_monthly":
                    price_data["recurring[interval]"] = "month"
                price_resp = await self._http_request(
                    "POST",
                    "https://api.stripe.com/v1/prices",
                    headers=headers,
                    data=price_data,
                )
                price_resp.raise_for_status()
                price_json = price_resp.json()
                price_id = str(price_json.get("id") or "").strip()
                if not price_id:
                    return {"ok": False, "error": "Reponse Stripe sans price_id."}

                link_data: dict[str, Any] = {
                    "line_items[0][price]": price_id,
                    "line_items[0][quantity]": "1",
                }
                for mk, mv in merged_meta.items():
                    link_data[f"metadata[{mk}]"] = mv
                if args.success_url:
                    link_data["after_completion[type]"] = "redirect"
                    link_data["after_completion[redirect][url]"] = args.success_url.strip()

                link_resp = await self._http_request(
                    "POST",
                    "https://api.stripe.com/v1/payment_links",
                    headers=headers,
                    data=link_data,
                )
                link_resp.raise_for_status()
                link_json = link_resp.json()
                checkout_url = str(link_json.get("url") or "").strip()
                if not checkout_url:
                    return {"ok": False, "error": "Reponse Stripe sans checkout_url."}
            except Exception as exc:
                err_msg = str(exc).replace(api_key, "[REDACTED]")
                return {"ok": False, "error": f"Erreur creation offre Stripe : {err_msg}"}

        else:
            token = self._get_vault_secret("polar_access_token", "POLAR_ACCESS_TOKEN")
            if not token:
                return {"ok": False, "error": "POLAR_ACCESS_TOKEN absent du coffre-fort."}
            if is_test_payment_key("polar", token):
                return {
                    "ok": False,
                    "error": "Cle Polar de test/sandbox refusee : utilisez un jeton live.",
                }
            headers = {"Authorization": f"Bearer {token}"}
            try:
                price_spec: dict[str, Any] = {
                    "amount_type": "fixed",
                    "price_amount": amount_cents,
                    "price_currency": "eur",
                }
                prod_payload: dict[str, Any] = {
                    "name": args.name.strip(),
                    "description": args.description.strip(),
                    "prices": [price_spec],
                    "metadata": merged_meta,
                }
                if args.billing_type == "recurring_monthly":
                    prod_payload["recurring_interval"] = "month"
                prod_resp = await self._http_request(
                    "POST",
                    "https://api.polar.sh/v1/products/",
                    headers=headers,
                    json_body=prod_payload,
                )
                prod_resp.raise_for_status()
                prod_json = prod_resp.json()
                product_id = str(prod_json.get("id") or "").strip()
                if not product_id:
                    return {"ok": False, "error": "Reponse Polar sans product_id."}

                checkout_payload: dict[str, Any] = {
                    "products": [product_id],
                    "metadata": merged_meta,
                }
                if args.success_url:
                    checkout_payload["success_url"] = args.success_url.strip()
                link_resp = await self._http_request(
                    "POST",
                    "https://api.polar.sh/v1/checkout-links/",
                    headers=headers,
                    json_body=checkout_payload,
                )
                link_resp.raise_for_status()
                link_json = link_resp.json()
                checkout_url = str(link_json.get("url") or "").strip()
                if not checkout_url:
                    return {"ok": False, "error": "Reponse Polar sans checkout_url."}
            except Exception as exc:
                err_msg = str(exc).replace(token, "[REDACTED]")
                return {"ok": False, "error": f"Erreur creation offre Polar : {err_msg}"}

        offer = MissionOfferRecord(
            provider=args.provider,
            product_id=product_id,
            checkout_url=checkout_url,
            name=args.name.strip(),
            price_eur=price_eur,
            billing_type=args.billing_type,
            created_at=utc_now_iso(),
        )
        goal = self._get_active_goal()
        if goal is not None:
            if goal.mission_config is None:
                goal.mission_config = MissionConfig()
            goal.mission_config.offers.append(offer)
            self._persist_active_goal(goal)

        return {
            "ok": True,
            "provider": args.provider,
            "product_id": product_id,
            "checkout_url": checkout_url,
            "price_eur": price_eur,
            "billing_type": args.billing_type,
        }

    async def deploy_project(self, args: DeployProjectArgs) -> dict[str, Any]:
        """Build dans la sandbox (sans secrets) puis deploie depuis jarvis-core avec healthcheck HTTP."""
        mission_wd = ACTIVE_MISSION_WORKDIR.get()
        if mission_wd is None:
            return {
                "ok": False,
                "error": "deploy_project exige un workdir de mission actif (ACTIVE_MISSION_WORKDIR).",
            }
        mission_root = mission_wd.resolve()
        try:
            project_path = self._resolve_mission_relpath(
                args.project_dir, mission_root, allow_dot=True
            )
            dist_path = self._resolve_mission_relpath(args.output_dir, project_path, allow_dot=True)
            if not dist_path.is_relative_to(mission_root):
                raise ValueError("output_dir hors du workdir mission.")
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}

        if not project_path.exists():
            return {"ok": False, "error": f"Dossier projet introuvable : {args.project_dir}"}

        health_path = (args.healthcheck_path or "/").strip()
        if not health_path.startswith("/"):
            health_path = f"/{health_path}"
        if not _SAFE_HEALTH_PATH_RE.fullmatch(health_path):
            return {"ok": False, "error": "healthcheck_path invalide."}

        if args.build_command and args.build_command.strip():
            from .standard import is_dangerous_command

            danger = is_dangerous_command(args.build_command, cwd=str(project_path))
            if danger:
                return {"ok": False, "error": f"Commande de build refusee : {danger}"}
            sandbox_url = ""
            if self.sandbox_manager is not None and self.sandbox_manager.sandbox_ready:
                sandbox_url = self.sandbox_manager.sandbox_url
            if not sandbox_url:
                sandbox_url = get_active_sandbox_url()
            if not sandbox_url:
                return {
                    "ok": False,
                    "sandbox_error": True,
                    "error": "Sandbox requis pour build_command : execution sur l'hote refusee.",
                }
            rel_cwd: str | None = None
            if project_path != mission_root:
                rel_cwd = str(project_path.relative_to(mission_root))
            mission_id = ACTIVE_GOAL_ID.get() or mission_root.name
            build_res = await execute_in_sandbox(
                sandbox_url,
                mission_id=mission_id,
                command=args.build_command.strip(),
                cwd=rel_cwd,
                timeout_seconds=120,
            )
            if not build_res.get("ok"):
                return {
                    "ok": False,
                    "sandbox_error": bool(build_res.get("sandbox_error")),
                    "error": build_res.get("error")
                    or build_res.get("stderr")
                    or "Echec du build dans la sandbox.",
                }

        if not dist_path.exists():
            return {"ok": False, "error": f"Dossier de sortie introuvable : {args.output_dir}"}

        deploy_url = ""
        deployment_id = ""
        used_secret = ""
        try:
            if args.provider in ("cloudflare_pages", "cloudflare_workers"):
                cf_token = self._get_vault_secret("cloudflare_api_token", "CLOUDFLARE_API_TOKEN")
                cf_account = self._get_vault_secret(
                    "cloudflare_account_id", "CLOUDFLARE_ACCOUNT_ID"
                )
                if not cf_token or not cf_account:
                    return {
                        "ok": False,
                        "error": "CLOUDFLARE_API_TOKEN et CLOUDFLARE_ACCOUNT_ID requis dans le coffre-fort.",
                    }
                used_secret = cf_token
                headers = {"Authorization": f"Bearer {cf_token}"}
                if args.provider == "cloudflare_pages":
                    manifest: dict[str, str] = {}
                    upload_payload: list[dict[str, Any]] = []
                    for fpath in sorted(dist_path.rglob("*")):
                        if not fpath.is_file():
                            continue
                        rel_file = fpath.relative_to(dist_path).as_posix()
                        raw_bytes = fpath.read_bytes()
                        file_hash = hashlib.sha256(raw_bytes).hexdigest()[:32]
                        mime, _ = mimetypes.guess_type(fpath.name)
                        manifest[f"/{rel_file}"] = file_hash
                        upload_payload.append(
                            {
                                "key": file_hash,
                                "value": base64.b64encode(raw_bytes).decode("ascii"),
                                "metadata": {"contentType": mime or "application/octet-stream"},
                                "base64": True,
                            }
                        )
                        if len(upload_payload) >= 200:
                            break

                    # Creer le projet Pages s'il n'existe pas encore (ignorer 409/already exists)
                    try:
                        await self._http_request(
                            "POST",
                            f"https://api.cloudflare.com/client/v4/accounts/{cf_account}/pages/projects",
                            headers=headers,
                            json_body={"name": args.project_name, "production_branch": "main"},
                        )
                    except Exception:
                        pass

                    # Direct Upload Cloudflare Pages : upload-token -> assets/upload -> upsert-hashes -> manifest multipart
                    try:
                        tok_resp = await self._http_request(
                            "GET",
                            f"https://api.cloudflare.com/client/v4/accounts/{cf_account}/pages/projects/{args.project_name}/upload-token",
                            headers=headers,
                        )
                        tok_data = (
                            tok_resp.json() if getattr(tok_resp, "status_code", 500) < 400 else {}
                        )
                        upload_jwt = str(
                            (
                                (tok_data.get("result") or {}) if isinstance(tok_data, dict) else {}
                            ).get("jwt")
                            or ""
                        )
                    except Exception:
                        upload_jwt = ""

                    if upload_jwt:
                        upload_headers = {"Authorization": f"Bearer {upload_jwt}"}
                        up_resp = await self._http_request(
                            "POST",
                            "https://api.cloudflare.com/client/v4/pages/assets/upload",
                            headers=upload_headers,
                            json_body=upload_payload,
                        )
                        up_resp.raise_for_status()
                        hash_resp = await self._http_request(
                            "POST",
                            "https://api.cloudflare.com/client/v4/pages/assets/upsert-hashes",
                            headers=upload_headers,
                            json_body={"hashes": list(manifest.values())},
                        )
                        hash_resp.raise_for_status()

                    resp = await self._http_request(
                        "POST",
                        f"https://api.cloudflare.com/client/v4/accounts/{cf_account}/pages/projects/{args.project_name}/deployments",
                        headers=headers,
                        files={"manifest": (None, json.dumps(manifest))},
                    )
                    if getattr(resp, "status_code", 200) >= 400:
                        detail = str(getattr(resp, "text", "") or "")[:300]
                        if detail:
                            raise RuntimeError(f"HTTP {resp.status_code}: {detail}")
                    resp.raise_for_status()
                    res_obj = (
                        (resp.json().get("result") or {}) if isinstance(resp.json(), dict) else {}
                    )
                    deployment_id = str(res_obj.get("id") or "")
                    deploy_url = str(
                        res_obj.get("url") or f"https://{args.project_name}.pages.dev"
                    ).strip()
                else:
                    script_file = (
                        dist_path / "worker.js"
                        if (dist_path / "worker.js").is_file()
                        else next((p for p in sorted(dist_path.glob("*.js")) if p.is_file()), None)
                    )
                    worker_code = (
                        script_file.read_text(encoding="utf-8", errors="replace")
                        if script_file is not None
                        else "export default { fetch() { return new Response('ok'); } };"
                    )
                    resp = await self._http_request(
                        "PUT",
                        f"https://api.cloudflare.com/client/v4/accounts/{cf_account}/workers/scripts/{args.project_name}",
                        headers={**headers, "Content-Type": "application/javascript"},
                        content=worker_code.encode("utf-8"),
                    )
                    resp.raise_for_status()
                    res_obj = (
                        (resp.json().get("result") or {}) if isinstance(resp.json(), dict) else {}
                    )
                    deployment_id = str(res_obj.get("id") or args.project_name)
                    deploy_url = str(
                        res_obj.get("url") or f"https://{args.project_name}.workers.dev"
                    ).strip()
            else:
                vercel_token = self._get_vault_secret("vercel_token", "VERCEL_TOKEN")
                if not vercel_token:
                    return {"ok": False, "error": "VERCEL_TOKEN absent du coffre-fort."}
                used_secret = vercel_token
                vercel_files: list[dict[str, str]] = []
                for fpath in sorted(dist_path.rglob("*")):
                    if fpath.is_file():
                        rel_file = fpath.relative_to(dist_path).as_posix()
                        vercel_files.append(
                            {
                                "file": rel_file,
                                "data": base64.b64encode(fpath.read_bytes()).decode("ascii"),
                                "encoding": "base64",
                            }
                        )
                resp = await self._http_request(
                    "POST",
                    "https://api.vercel.com/v13/deployments",
                    headers={"Authorization": f"Bearer {vercel_token}"},
                    json_body={
                        "name": args.project_name,
                        "files": vercel_files[:200],
                        "target": "production",
                    },
                )
                resp.raise_for_status()
                body = resp.json()
                deployment_id = str(body.get("id") or "")
                raw_url = str(body.get("url") or f"{args.project_name}.vercel.app").strip()
                deploy_url = (
                    raw_url if raw_url.startswith(("http://", "https://")) else f"https://{raw_url}"
                )
        except Exception as exc:
            err_msg = str(exc)
            if used_secret:
                err_msg = err_msg.replace(used_secret, "[REDACTED]")
            return {"ok": False, "error": f"Erreur deploiement {args.provider} : {err_msg}"}

        check_url = f"{deploy_url.rstrip('/')}{health_path}"
        status_code = 0
        healthy = False
        for attempt in range(3):
            try:
                hc_resp = await self._http_request("GET", check_url, timeout=15.0)
                status_code = int(hc_resp.status_code)
                if 200 <= status_code < 400:
                    healthy = True
                    break
            except Exception:
                status_code = 0
            if attempt < 2:
                await self._sleep_fn(0.5)

        checked_at = utc_now_iso()
        record = MissionDeploymentRecord(
            provider=args.provider,
            project_name=args.project_name,
            url=deploy_url,
            deployment_id=deployment_id,
            status_code=status_code,
            healthy=healthy,
            checked_at=checked_at,
        )
        goal = self._get_active_goal()
        if goal is not None:
            if goal.mission_config is None:
                goal.mission_config = MissionConfig()
            goal.mission_config.deployments.append(record)
            self._persist_active_goal(goal)

        return {
            "ok": healthy,
            "provider": args.provider,
            "project_name": args.project_name,
            "url": deploy_url,
            "deployment_id": deployment_id,
            "status_code": status_code,
            "healthy": healthy,
            "checked_at": checked_at,
            **(
                {}
                if healthy
                else {"error": f"Healthcheck HTTP echoue sur {check_url} (status={status_code})."}
            ),
        }

    async def get_funnel_metrics(self, args: GetFunnelMetricsArgs) -> dict[str, Any]:
        """Agrege trafic web, paiements et stats sociales avec diagnostic actionnable."""
        window_hours = max(1, min(int(args.window_hours), 720))

        # 1. Trafic web (Plausible ou Cloudflare Web Analytics)
        traffic: dict[str, Any] | str = "unconfigured"
        visitors_count: int | None = None
        plausible_key = self._get_vault_secret("plausible_api_key", "PLAUSIBLE_API_KEY")
        plausible_site = self._get_vault_secret("plausible_site_id", "PLAUSIBLE_SITE_ID")
        cf_analytics_tok = self._get_vault_secret(
            "cloudflare_analytics_token", "CLOUDFLARE_ANALYTICS_TOKEN"
        )
        cf_account = self._get_vault_secret("cloudflare_account_id", "CLOUDFLARE_ACCOUNT_ID")

        if plausible_key and plausible_site:
            try:
                period = "day" if window_hours <= 24 else "7d"
                resp = await self._http_request(
                    "GET",
                    "https://plausible.io/api/v1/stats/aggregate",
                    headers={"Authorization": f"Bearer {plausible_key}"},
                    params={
                        "site_id": plausible_site,
                        "period": period,
                        "metrics": "visitors,pageviews",
                    },
                    timeout=10.0,
                )
                resp.raise_for_status()
                results = resp.json().get("results") or {}
                visitors_count = int((results.get("visitors") or {}).get("value") or 0)
                pageviews_count = int((results.get("pageviews") or {}).get("value") or 0)
                top_referrers: list[str] = []
                try:
                    bd = await self._http_request(
                        "GET",
                        "https://plausible.io/api/v1/stats/breakdown",
                        headers={"Authorization": f"Bearer {plausible_key}"},
                        params={
                            "site_id": plausible_site,
                            "period": period,
                            "property": "visit:source",
                            "limit": 5,
                        },
                        timeout=10.0,
                    )
                    if bd.status_code == 200:
                        top_referrers = [
                            str(item.get("source") or "")
                            for item in (bd.json().get("results") or [])
                            if item.get("source")
                        ]
                except Exception:
                    pass
                traffic = {
                    "provider": "plausible",
                    "visitors": visitors_count,
                    "pageviews": pageviews_count,
                    "top_referrers": top_referrers,
                }
            except Exception as exc:
                traffic = {"provider": "plausible", "error": str(exc)}
        elif cf_analytics_tok and cf_account:
            try:
                since_dt = (self._now_fn() - timedelta(hours=window_hours)).strftime(
                    "%Y-%m-%dT%H:%M:%SZ"
                )
                gql = (
                    "query($accountTag: String!, $since: Time!) { "
                    "viewer { accounts(filter: {accountTag: $accountTag}) { "
                    "rumPageloadEventsAdaptiveGroups(limit: 5, filter: {datetime_geq: $since}) { "
                    "sum { visits } count dimensions { refererHost } } } } }"
                )
                resp = await self._http_request(
                    "POST",
                    "https://api.cloudflare.com/client/v4/graphql",
                    headers={"Authorization": f"Bearer {cf_analytics_tok}"},
                    json_body={
                        "query": gql,
                        "variables": {"accountTag": cf_account, "since": since_dt},
                    },
                    timeout=10.0,
                )
                resp.raise_for_status()
                accounts = (
                    ((resp.json().get("data") or {}).get("viewer") or {}).get("accounts")
                ) or []
                groups = (
                    accounts[0].get("rumPageloadEventsAdaptiveGroups") if accounts else []
                ) or []
                if groups:
                    visitors_count = sum(
                        int(((g.get("sum") or {}).get("visits")) or 0) for g in groups
                    )
                    pageviews_count = sum(int(g.get("count") or 0) for g in groups)
                    top_referrers = [
                        str((g.get("dimensions") or {}).get("refererHost") or "")
                        for g in groups
                        if (g.get("dimensions") or {}).get("refererHost")
                    ]
                    traffic = {
                        "provider": "cloudflare_analytics",
                        "visitors": visitors_count,
                        "pageviews": pageviews_count,
                        "top_referrers": top_referrers,
                    }
                else:
                    # Aucun site Cloudflare Web Analytics lie/actif : ne pas retourner 0 (faux diagnostic distribution)
                    traffic = "unconfigured"
            except Exception as exc:
                traffic = {"provider": "cloudflare_analytics", "error": str(exc)}

        # 2. Paiements (revenue_oracle + offres de la mission)
        payments: dict[str, Any] | str = "unconfigured"
        paid_orders_count: int | None = None
        goal = self._get_active_goal()
        if self.revenue_oracle is not None:
            providers_to_check: list[Literal["stripe", "polar", "manual_ledger"]] = []
            if goal is not None and goal.revenue_oracle is not None:
                providers_to_check = list(goal.revenue_oracle.providers)
            else:
                if self._get_vault_secret("stripe_api_key", "STRIPE_API_KEY"):
                    providers_to_check.append("stripe")
                if self._get_vault_secret("polar_access_token", "POLAR_ACCESS_TOKEN"):
                    providers_to_check.append("polar")
            if providers_to_check:
                since_iso = (self._now_fn() - timedelta(hours=window_hours)).isoformat()
                cfg = (
                    goal.revenue_oracle.model_copy(deep=True)
                    if goal is not None and goal.revenue_oracle is not None
                    else RevenueOracleConfig(providers=providers_to_check, since=since_iso)
                )
                if not cfg.since:
                    cfg.since = since_iso
                res = await self.revenue_oracle.check(
                    cfg,
                    goal_id=goal.id if goal is not None else None,
                    earn_mode=True,
                )
                if res.sources:
                    rev_eur = float(res.collected_eur)
                    paid_orders_count = 1 if rev_eur > 0 else 0
                    payments = {
                        "paid_orders": paid_orders_count,
                        "revenue_eur": rev_eur,
                        "sources": res.sources,
                    }

        # 3. Social (TikTok video.list)
        social: dict[str, Any] | str = "unconfigured"
        tiktok_tok = self._tiktok_token() or self._get_vault_secret(
            "tiktok_access_token", "TIKTOK_ACCESS_TOKEN"
        )
        if tiktok_tok:
            tk_stats = await TikTokIntegration(
                access_token=tiktok_tok, enabled=True
            ).get_video_stats(limit=20)
            if tk_stats.get("status") == "ok":
                social = {
                    "posts_count": int(tk_stats.get("posts_count") or 0),
                    "total_views": int(tk_stats.get("total_views") or 0),
                    "avg_views": float(tk_stats.get("avg_views") or 0.0),
                }
            else:
                social = tk_stats

        diagnosis = compute_funnel_diagnosis(visitors_count, paid_orders_count)
        snapshot = {
            "ok": True,
            "window_hours": window_hours,
            "traffic": traffic,
            "payments": payments,
            "social": social,
            "diagnosis": diagnosis,
            "captured_at": utc_now_iso(),
        }
        if goal is not None:
            if goal.mission_config is None:
                goal.mission_config = MissionConfig()
            goal.mission_config.last_funnel_metrics = snapshot
            self._persist_active_goal(goal)
        return snapshot

    async def register_domain(self, args: RegisterDomainArgs) -> dict[str, Any]:
        """Verifie prix/dispo Porkbun, passe par spending.py, achete et configure les DNS."""
        if self.spending_toolkit is None:
            return {"ok": False, "error": "Gestionnaire de depenses non initialise."}
        policy = self.spending_toolkit.get_policy()
        if policy.frozen:
            return {"ok": False, "error": "spending_frozen"}

        api_key = self._get_vault_secret("porkbun_api_key", "PORKBUN_API_KEY")
        secret_key = self._get_vault_secret("porkbun_secret_key", "PORKBUN_SECRET_KEY")
        if not api_key or not secret_key:
            return {
                "ok": False,
                "error": "PORKBUN_API_KEY et PORKBUN_SECRET_KEY requis dans le coffre-fort.",
            }

        auth_body = {"apikey": api_key, "secretapikey": secret_key}
        try:
            check_resp = await self._http_request(
                "POST",
                f"https://api.porkbun.com/api/json/v3/domain/checkDomain/{args.domain}",
                json_body=auth_body,
            )
            check_resp.raise_for_status()
            check_data = check_resp.json()
        except Exception as exc:
            err = str(exc).replace(api_key, "[REDACTED]").replace(secret_key, "[REDACTED]")
            return {"ok": False, "error": f"Erreur verification domaine Porkbun : {err}"}

        if str(check_data.get("status") or "").upper() != "SUCCESS":
            return {
                "ok": False,
                "error": str(check_data.get("message") or "Domaine indisponible."),
            }
        resp_info = check_data.get("response") or check_data
        avail = str(resp_info.get("avail") or "").lower()
        if avail in ("no", "false", "0"):
            return {"ok": False, "error": f"Domaine {args.domain} deja enregistre."}

        raw_price_eur = resp_info.get("price_eur")
        if raw_price_eur is not None:
            price_eur = round(float(raw_price_eur), 2)
        else:
            raw_usd = float(resp_info.get("price") or 0.0)
            if raw_usd <= 0:
                return {"ok": False, "error": "Prix du domaine indisponible."}
            price_eur = round(raw_usd * 0.95, 2)

        if price_eur > float(args.max_price_eur):
            return {
                "ok": False,
                "error": f"Prix {price_eur:.2f} EUR superieur a max_price_eur ({args.max_price_eur:.2f} EUR).",
                "price_eur": price_eur,
            }

        idem = (args.idempotency_key or "").strip() or f"domain_{args.domain}"
        res_spend = await self.spending_toolkit.reserve_for_provider(
            amount_eur=price_eur,
            merchant="porkbun.com",
            purpose=f"Enregistrement domaine {args.domain}",
            idempotency_key=idem,
            provider_name="prepaid_api",
        )
        if not res_spend.get("ok"):
            return res_spend
        if res_spend.get("status") == "pending_human_payment":
            return {
                "ok": True,
                "domain": args.domain,
                "price_eur": price_eur,
                "status": "pending_human_payment",
                "reference": res_spend.get("reference", ""),
                "message": res_spend.get("message", ""),
            }
        ref = str(res_spend.get("reference") or "")
        if res_spend.get("idempotent_replay") and res_spend.get("status") in ("paid", "confirmed"):
            return {
                "ok": True,
                "domain": args.domain,
                "price_eur": price_eur,
                "status": "registered",
                "reference": ref,
                "idempotent_replay": True,
            }

        try:
            create_resp = await self._http_request(
                "POST",
                f"https://api.porkbun.com/api/json/v3/domain/create/{args.domain}",
                json_body={
                    **auth_body,
                    "cost": int(round(price_eur * 100)),
                    "agreeToTerms": "yes",
                },
            )
            create_resp.raise_for_status()
            create_data = create_resp.json()
            if str(create_data.get("status") or "").upper() != "SUCCESS":
                raise RuntimeError(str(create_data.get("message") or "Achat Porkbun refuse."))
        except Exception as exc:
            err = str(exc).replace(api_key, "[REDACTED]").replace(secret_key, "[REDACTED]")
            await self.spending_toolkit.fail_for_provider(ref, price_eur, reason=err[:200])
            return {"ok": False, "error": f"Echec achat Porkbun : {err}"}

        await self.spending_toolkit.finalize_for_provider(ref, status="paid")

        dns_applied: list[dict[str, str]] = []
        if args.auto_configure_dns:
            for rtype, content in args.auto_configure_dns.items():
                clean_type = str(rtype).strip().upper()
                if clean_type not in ("A", "AAAA", "CNAME", "TXT"):
                    continue
                try:
                    dns_resp = await self._http_request(
                        "POST",
                        f"https://api.porkbun.com/api/json/v3/dns/create/{args.domain}",
                        json_body={
                            **auth_body,
                            "type": clean_type,
                            "name": "",
                            "content": str(content).strip(),
                            "ttl": "600",
                        },
                    )
                    if dns_resp.status_code < 400:
                        dns_applied.append({"type": clean_type, "content": str(content).strip()})
                except Exception:
                    pass

        goal = self._get_active_goal()
        if goal is not None:
            if goal.mission_config is None:
                goal.mission_config = MissionConfig()
            goal.mission_config.domains.append(
                {
                    "domain": args.domain,
                    "provider": "porkbun",
                    "price_eur": price_eur,
                    "dns": dns_applied,
                    "registered_at": utc_now_iso(),
                }
            )
            self._persist_active_goal(goal)

        return {
            "ok": True,
            "domain": args.domain,
            "price_eur": price_eur,
            "status": "registered",
            "reference": ref,
            "dns_records": dns_applied,
        }

    async def pay_checkout_with_virtual_card(
        self, args: PayCheckoutWithVirtualCardArgs
    ) -> dict[str, Any]:
        """Remplit une carte virtuelle a l'aveugle dans Playwright sans jamais exposer la carte."""
        from ..vault import get_virtual_card_secrets_blind, scrub_card_data

        if self.spending_toolkit is None:
            return {"ok": False, "error": "Gestionnaire de depenses non initialise."}
        policy = self.spending_toolkit.get_policy()
        if policy.frozen:
            return {"ok": False, "error": "spending_frozen"}
        if policy.mode != "virtual_card":
            return {"ok": False, "error": "virtual_card_mode_disabled"}

        card = get_virtual_card_secrets_blind(self.secret_vault)
        if card is None:
            return {"ok": False, "error": "virtual_card_not_configured"}

        expected_dom = extract_domain(args.expected_merchant_domain)
        driver = self.checkout_driver or self.browser_toolkit
        if driver is None:
            return {"ok": False, "error": "Navigateur non disponible pour le checkout."}

        if hasattr(driver, "verify_active_tab_merchant_url"):
            try:
                url_check = await driver.verify_active_tab_merchant_url(expected_dom)
            except Exception as exc:
                return {"ok": False, "error": scrub_card_data(str(exc), card)}
            if not url_check.get("ok"):
                return {"ok": False, "error": url_check.get("error", "merchant_domain_mismatch")}

        amount_eur = round(float(args.expected_amount_eur), 2)
        res_spend = await self.spending_toolkit.reserve_for_provider(
            amount_eur=amount_eur,
            merchant=expected_dom,
            purpose=args.purpose,
            idempotency_key=args.idempotency_key,
            provider_name="virtual_card",
        )
        if not res_spend.get("ok"):
            return res_spend
        ref = str(res_spend.get("reference") or "")
        if res_spend.get("status") == "pending_human_payment":
            return {
                "ok": True,
                "status": "pending_human_payment",
                "merchant": expected_dom,
                "amount_eur": amount_eur,
                "reference": ref,
            }
        if res_spend.get("idempotent_replay") and res_spend.get("status") in ("paid", "confirmed"):
            return {
                "ok": True,
                "status": "paid",
                "merchant": expected_dom,
                "amount_eur": amount_eur,
                "reference": ref,
                "idempotent_replay": True,
            }

        try:
            fill_res = await driver.fill_virtual_card_blind(
                profile_name=args.profile_name,
                expected_merchant_domain=expected_dom,
                card_number=card["number"],
                card_exp=card["exp"],
                card_cvc=card["cvc"],
                card_holder=card["holder"],
            )
        except Exception as exc:
            err = scrub_card_data(str(exc), card)
            await self.spending_toolkit.fail_for_provider(ref, amount_eur, reason=err[:200])
            return {"ok": False, "error": f"Echec paiement carte : {err}"}

        challenge = fill_res.get("challenge")
        if challenge == "email_otp":
            otp_res = await self.wait_for_verification_code(
                WaitForVerificationCodeArgs(
                    sender_filter=expected_dom,
                    timeout_seconds=90,
                    poll_interval_seconds=5,
                    since_minutes=5,
                )
            )
            codes = otp_res.get("codes") if otp_res.get("ok") else []
            if codes and hasattr(driver, "submit_3ds_otp_code"):
                sub_res = await driver.submit_3ds_otp_code(str(codes[0]))
                if sub_res.get("ok"):
                    fill_res = {"ok": True, "challenge": None}
        elif challenge == "bank_app_3ds":
            goal = self._get_active_goal()
            if goal is not None:
                goal.status = "waiting_user"
                goal.pause_reason = f"Validation 3DS application bancaire requise pour {expected_dom} ({amount_eur:.2f} EUR)."
                self._persist_active_goal(goal)
            return {
                "ok": False,
                "status": "waiting_user",
                "reason": "3ds_bank_app_required",
                "merchant": expected_dom,
                "amount_eur": amount_eur,
                "reference": ref,
            }

        if not fill_res.get("ok"):
            err = scrub_card_data(str(fill_res.get("error") or "checkout_failed"), card)
            await self.spending_toolkit.fail_for_provider(ref, amount_eur, reason=err[:200])
            return {"ok": False, "error": err}

        await self.spending_toolkit.finalize_for_provider(ref, status="paid")
        return {
            "ok": True,
            "status": "paid",
            "merchant": expected_dom,
            "amount_eur": amount_eur,
            "reference": ref,
        }

    async def music_taste_profile(self, args: MusicTasteProfileArgs) -> dict[str, Any]:
        """Analyse les gouts musicaux Apple Music via ListenBrainz."""
        connector = ListenBrainzIntegration(enabled=True)
        return await connector.analyze_taste(period=args.period, limit=args.limit)

    def register_all(self, registry: Any) -> None:
        """Enregistre les outils Mail et Agenda dans ToolRegistry."""
        specs: list[tuple[str, str, type[BaseModel], Any, RiskLevel, bool, str | None]] = [
            (
                "music_taste_profile",
                "Analyse les gouts musicaux et ecoutes recentes Apple Music via ListenBrainz (artistes, titres).",
                MusicTasteProfileArgs,
                self.music_taste_profile,
                RiskLevel.READ_ONLY,
                False,
                None,
            ),
            (
                "mail_search",
                "Recherche et lit les courriels recents (Gmail ou Outlook).",
                MailSearchArgs,
                self.mail_search,
                RiskLevel.READ_ONLY,
                True,
                "mail",
            ),
            (
                "wait_for_verification_code",
                "Attend un courriel recent de verification (OTP / magic link) filtre par expediteur et retourne uniquement les codes et URLs extraits (sans corps brut).",
                WaitForVerificationCodeArgs,
                self.wait_for_verification_code,
                RiskLevel.READ_ONLY,
                False,
                None,
            ),
            (
                "mail_draft",
                "Cree un brouillon de courriel (Gmail ou Outlook) sans l'envoyer.",
                MailComposeArgs,
                self.mail_draft,
                RiskLevel.REVERSIBLE_WRITE,
                False,
                None,
            ),
            (
                "mail_send",
                "Envoie un courriel via Gmail ou Outlook (action sensible soumise a confirmation).",
                MailComposeArgs,
                self.mail_send,
                RiskLevel.SENSITIVE,
                False,
                None,
            ),
            (
                "calendar_list_events",
                "Liste les prochains rendez-vous de l'agenda (Google, Outlook ou Apple .ics).",
                CalendarListArgs,
                self.calendar_list_events,
                RiskLevel.READ_ONLY,
                True,
                "calendar",
            ),
            (
                "calendar_create_event",
                "Cree un nouvel evenement dans l'agenda (Google ou Outlook).",
                CalendarCreateArgs,
                self.calendar_create_event,
                RiskLevel.REVERSIBLE_WRITE,
                False,
                None,
            ),
            (
                "trading_status",
                "Consulte l'etat du TraderBot (positions, actions, equite, PnL, stops, derniers ordres et cycles).",
                TradingStatusArgs,
                self.trading_status,
                RiskLevel.READ_ONLY,
                False,
                None,
            ),
            (
                "tiktok_creator_info",
                "Consulte les parametres et niveaux de visibilite autorises pour le compte TikTok connecte.",
                TikTokCreatorInfoArgs,
                self.tiktok_creator_info,
                RiskLevel.READ_ONLY,
                True,
                "tiktok",
            ),
            (
                "tiktok_prepare_post",
                "Prepare une publication TikTok (legende, label IA) pour une video de jarvis-data/tiktok/pretes/. Ne publie rien : la publication se fait par un clic humain.",
                TikTokPreparePostArgs,
                self.tiktok_prepare_post,
                RiskLevel.REVERSIBLE_WRITE,
                True,
                "tiktok",
            ),
            (
                "tiktok_publish_status",
                "Verifie l'etat du traitement ou de la publication d'une video TikTok via son publish_id.",
                TikTokPublishStatusArgs,
                self.tiktok_publish_status,
                RiskLevel.READ_ONLY,
                True,
                "tiktok",
            ),
            (
                "create_payment_offer",
                "Cree un produit et un lien de paiement reel (Stripe live ou Polar) entre 1 et 500 EUR sans exposer de payout ou IBAN.",
                CreatePaymentOfferArgs,
                self.create_payment_offer,
                RiskLevel.SENSITIVE,
                False,
                None,
            ),
            (
                "deploy_project",
                "Build un projet de mission dans la sandbox (sans secrets) et le deploie sur Cloudflare Pages/Workers ou Vercel avec healthcheck HTTP.",
                DeployProjectArgs,
                self.deploy_project,
                RiskLevel.SENSITIVE,
                False,
                None,
            ),
            (
                "get_funnel_metrics",
                "Agrege le trafic web (Plausible/Cloudflare), les paiements et les stats TikTok pour diagnostiquer distribution vs conversion.",
                GetFunnelMetricsArgs,
                self.get_funnel_metrics,
                RiskLevel.READ_ONLY,
                False,
                None,
            ),
            (
                "register_domain",
                "Verifie le prix d'un domaine sur Porkbun, reserve le budget via spending.py, achete le domaine et configure les DNS.",
                RegisterDomainArgs,
                self.register_domain,
                RiskLevel.SENSITIVE,
                False,
                None,
            ),
            (
                "pay_checkout_with_virtual_card",
                "Remplit et soumet a l'aveugle la carte virtuelle plafonnee sur le checkout HTTPS actif (sans jamais exposer la carte).",
                PayCheckoutWithVirtualCardArgs,
                self.pay_checkout_with_virtual_card,
                RiskLevel.SENSITIVE,
                False,
                None,
            ),
        ]
        for name, desc, args_model, handler, risk, returns_untrusted, untrusted_source in specs:
            registry.register(
                ToolSpec(
                    name=name,
                    description=desc,
                    handler=handler,
                    args_model=args_model,
                    risk=risk,
                    returns_untrusted=returns_untrusted,
                    untrusted_source=untrusted_source,
                    pass_model=True,
                )
            )
