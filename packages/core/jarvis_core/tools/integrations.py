"""Outils agent pour les integrations Mail et Agenda (Gmail, Outlook, Google/Apple Calendar)."""

from __future__ import annotations

import asyncio
import html
import os
import re
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from email.utils import parseaddr, parsedate_to_datetime
from typing import Any, Literal

from jarvis_shared.models import RiskLevel
from pydantic import BaseModel, Field

from ..integrations.apple_calendar import AppleCalendarIntegration
from ..integrations.gmail import GmailIntegration
from ..integrations.google_calendar import GoogleCalendarIntegration
from ..integrations.outlook import OutlookCalendarIntegration, OutlookMailIntegration
from ..integrations.tiktok import TikTokIntegration
from ..integrations.trading_bot import read_trading_status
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


class TikTokCreatorInfoArgs(BaseModel):
    pass


class TikTokUploadDraftArgs(BaseModel):
    video_path: str | None = Field(
        default=None,
        description="Chemin du fichier video local (.mp4, .mov ou .webm).",
    )
    video_url: str | None = Field(
        default=None,
        description="URL HTTPS publique de la video (si pas de fichier local).",
    )


class TikTokPublishVideoArgs(BaseModel):
    title: str = Field(
        ..., min_length=1, max_length=2200, description="Legende / description avec hashtags."
    )
    privacy_level: Literal[
        "SELF_ONLY",
        "MUTUAL_FOLLOW_FRIENDS",
        "FOLLOWER_OF_CREATOR",
        "PUBLIC_TO_EVERYONE",
    ] = Field(
        default="SELF_ONLY",
        description="Visibilite (SELF_ONLY recommande tant que l'app TikTok n'est pas auditee).",
    )
    video_path: str | None = Field(
        default=None,
        description="Chemin du fichier video local (.mp4, .mov ou .webm).",
    )
    video_url: str | None = Field(
        default=None,
        description="URL HTTPS publique de la video (si pas de fichier local).",
    )
    disable_duet: bool = Field(default=False, description="Desactiver les Duos.")
    disable_comment: bool = Field(default=False, description="Desactiver les commentaires.")
    disable_stitch: bool = Field(default=False, description="Desactiver les Collages (Stitch).")
    video_cover_timestamp_ms: int = Field(
        default=1000, ge=0, description="Instant (en ms) de la miniature video."
    )
    is_aigc: bool = Field(
        default=False,
        description="Indique si la video contient du contenu genere par IA.",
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
                return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
            except ValueError:
                pass

    raw_date = str(msg.get("date") or "").strip()
    if raw_date:
        try:
            dt = parsedate_to_datetime(raw_date)
            return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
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
    scrubbed = re.sub(r"(?:€|\$|£|\bEUR\b|\bUSD\b|\bGBP\b)\s*\d+(?:[.,]\d+)?", " ", scrubbed, flags=re.IGNORECASE)
    scrubbed = re.sub(r"\d+(?:[.,]\d+)?\s*(?:€|\$|£|\bEUR\b|\bUSD\b|\bGBP\b)", " ", scrubbed, flags=re.IGNORECASE)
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
    codes.sort(key=lambda c: (0 if (c.isdigit() and len(c) == 6) else 1))
    return codes


class IntegrationToolkit:
    """Expose les outils Mail et Agenda connectes dans ToolRegistry."""

    def __init__(
        self,
        *,
        sleep_fn: Callable[[float], Any] | None = None,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self._sleep_fn = sleep_fn or asyncio.sleep
        self._now_fn = now_fn or (lambda: datetime.now(timezone.utc))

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

    async def wait_for_verification_code(
        self, args: WaitForVerificationCodeArgs
    ) -> dict[str, Any]:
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
                        p
                        for p in (raw_subject, str(msg.get("bodyPreview", "")), plain_body)
                        if p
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

    async def tiktok_upload_draft(self, args: TikTokUploadDraftArgs) -> dict[str, Any]:
        connector = self._get_tiktok_connector()
        if connector is None:
            return {
                "ok": False,
                "error": "Aucun compte TikTok connecte (configure OAuth dans Config > Integrations).",
            }
        try:
            return await connector.upload_video_draft(
                video_path=args.video_path,
                video_url=args.video_url,
            )
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    async def tiktok_publish_video(self, args: TikTokPublishVideoArgs) -> dict[str, Any]:
        connector = self._get_tiktok_connector()
        if connector is None:
            return {
                "ok": False,
                "error": "Aucun compte TikTok connecte (configure OAuth dans Config > Integrations).",
            }
        try:
            return await connector.publish_video(
                title=args.title,
                privacy_level=args.privacy_level,
                video_path=args.video_path,
                video_url=args.video_url,
                disable_duet=args.disable_duet,
                disable_comment=args.disable_comment,
                disable_stitch=args.disable_stitch,
                video_cover_timestamp_ms=args.video_cover_timestamp_ms,
                is_aigc=args.is_aigc,
            )
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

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

    def register_all(self, registry: Any) -> None:
        """Enregistre les outils Mail et Agenda dans ToolRegistry."""
        specs: list[tuple[str, str, type[BaseModel], Any, RiskLevel, bool, str | None]] = [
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
                "tiktok_upload_draft",
                "Envoie une video (.mp4/.mov/.webm ou URL HTTPS) dans les brouillons (inbox) du compte TikTok.",
                TikTokUploadDraftArgs,
                self.tiktok_upload_draft,
                RiskLevel.REVERSIBLE_WRITE,
                False,
                None,
            ),
            (
                "tiktok_publish_video",
                "Publie directement une video sur TikTok (action sensible soumise a confirmation humaine).",
                TikTokPublishVideoArgs,
                self.tiktok_publish_video,
                RiskLevel.SENSITIVE,
                False,
                None,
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
