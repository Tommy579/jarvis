"""Importateur local d'archives personnelles (Instagram, WhatsApp, iMessage, ChatGPT/Claude, notes).

Extrait :
1. Le style d'expression de l'utilisateur vers `StyleProfileStore`.
2. Les entites, habitudes, preferences, proches et liens vers le cerveau SQLite + dossier Obsidian.
"""

from __future__ import annotations

import asyncio
import json
import re
import sqlite3
import tempfile
import time
import zipfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal

from jarvis_shared.models import EntityLink, Message, Role

from .entities import normalize_name
from .vault import VaultWriter

ArchiveSource = Literal["auto", "instagram", "whatsapp", "imessage", "chatgpt", "claude", "notes"]

_APPLE_EPOCH = datetime(2001, 1, 1, tzinfo=timezone.utc)

# Formats WhatsApp iOS & Android
_WA_IOS_RE = re.compile(
    r"^[\u200e\ufeff]?\[(\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4})[,\s]+(\d{1,2}:\d{2}(?::\d{2})?)\]\s+([^:]+):\s*(.*)$"
)
_WA_ANDROID_RE = re.compile(
    r"^[\u200e\ufeff]?(\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4})[,\sàa]+(\d{1,2}:\d{2}(?::\d{2})?)\s*[-–]\s*([^:]+):\s*(.*)$"
)

_SYSTEM_SKIP_SUBSTRINGS = (
    "<médias omis>",
    "<medias omis>",
    "<media omitted>",
    "image omise",
    "vidéo omise",
    "audio omis",
    "sticker omis",
    "chiffrés de bout en bout",
    "end-to-end encrypted",
    "a aimé un message",
    "liked a message",
    "a réagi",
    "reacted ",
    "sent an attachment",
    "a envoyé une pièce jointe",
)

# Masquage basique de secrets / donnees bancaires avant analyse
_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(?:FR|DE|ES|IT|BE|CH|GB)\d{2}[\s\-]?(?:[A-Z0-9]{4}[\s\-]?){3,7}\b", re.I), "[IBAN]"),
    (re.compile(r"\b(?:\d{4}[\s\-]?){3}\d{4}\b"), "[CARTE]"),
    (re.compile(r"\b(?:sk-|ghp_|xoxb-|AIza)[A-Za-z0-9_\-]{12,}\b"), "[CLE_API]"),
)


@dataclass
class ArchivedMessage:
    sender: str
    text: str
    timestamp: str | None
    is_owner: bool
    conversation: str
    source: str


def _fix_meta_mojibake(text: str) -> str:
    """Corrige l'UTF-8 encode en Latin-1 dans les exports JSON Meta (Instagram/Messenger)."""
    if not text:
        return ""
    try:
        return text.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return text


def _sanitize_text(text: str) -> str:
    cleaned = " ".join((text or "").split()).strip()
    for pat, repl in _SECRET_PATTERNS:
        cleaned = pat.sub(repl, cleaned)
    return cleaned


def _is_trivial_system_msg(text: str) -> bool:
    low = text.strip().lower()
    if len(low) < 2:
        return True
    return any(marker in low for marker in _SYSTEM_SKIP_SUBSTRINGS)


def _owner_norm_set(owner_names: Sequence[str]) -> set[str]:
    norms = {"moi", "me", "user", "human"}
    for name in owner_names:
        n = normalize_name(name)
        if n:
            norms.add(n)
    return norms


def _is_owner_sender(sender: str, owner_norms: set[str]) -> bool:
    s_norm = normalize_name(sender)
    if not s_norm:
        return False
    if s_norm in owner_norms:
        return True
    first_token = s_norm.split()[0]
    return first_token in owner_norms and len(first_token) >= 2


def parse_instagram_json(path: Path, owner_norms: set[str]) -> list[ArchivedMessage]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(raw, dict) or not isinstance(raw.get("messages"), list):
        return []

    conv_title = _fix_meta_mojibake(str(raw.get("title") or path.parent.name)).strip() or "Instagram"
    out: list[ArchivedMessage] = []
    for item in reversed(raw["messages"]):
        if not isinstance(item, dict):
            continue
        content = _fix_meta_mojibake(str(item.get("content") or ""))
        content = _sanitize_text(content)
        if _is_trivial_system_msg(content):
            continue
        sender = _fix_meta_mojibake(str(item.get("sender_name") or "Inconnu")).strip()
        ts_ms = item.get("timestamp_ms")
        ts_iso: str | None = None
        if isinstance(ts_ms, (int, float)) and ts_ms > 0:
            ts_iso = datetime.fromtimestamp(ts_ms / 1000.0, tz=timezone.utc).isoformat()
        out.append(
            ArchivedMessage(
                sender=sender,
                text=content,
                timestamp=ts_iso,
                is_owner=_is_owner_sender(sender, owner_norms),
                conversation=conv_title,
                source="instagram",
            )
        )
    return out


def parse_whatsapp_txt(path: Path, owner_norms: set[str]) -> list[ArchivedMessage]:
    try:
        raw_text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []

    conv_title = re.sub(r"^_?chat(?:\s+with|\s+avec)?\s*", "", path.stem, flags=re.I).strip() or path.stem
    out: list[ArchivedMessage] = []
    for line in raw_text.splitlines():
        m = _WA_IOS_RE.match(line) or _WA_ANDROID_RE.match(line)
        if m:
            date_s, time_s, sender, body = m.group(1), m.group(2), m.group(3).strip(), m.group(4)
            cleaned = _sanitize_text(body)
            if _is_trivial_system_msg(cleaned):
                continue
            out.append(
                ArchivedMessage(
                    sender=sender,
                    text=cleaned,
                    timestamp=f"{date_s} {time_s}",
                    is_owner=_is_owner_sender(sender, owner_norms),
                    conversation=conv_title,
                    source="whatsapp",
                )
            )
        elif out and line.strip():
            extra = _sanitize_text(line)
            if extra and not _is_trivial_system_msg(extra):
                out[-1].text = f"{out[-1].text} {extra}"
    return out


def parse_imessage_db(path: Path, owner_norms: set[str]) -> list[ArchivedMessage]:
    """Lit une base SQLite `chat.db` iMessage en lecture seule."""
    _ = owner_norms
    out: list[ArchivedMessage] = []
    try:
        conn = sqlite3.connect(f"file:{path.resolve()}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
    except sqlite3.Error:
        return []

    try:
        rows = conn.execute(
            """
            SELECT
                m.text AS text,
                m.is_from_me AS is_from_me,
                m.date AS apple_date,
                COALESCE(h.id, 'Inconnu') AS handle_id,
                COALESCE(c.display_name, c.chat_identifier, h.id, 'iMessage') AS conv_name
            FROM message m
            LEFT JOIN handle h ON h.ROWID = m.handle_id
            LEFT JOIN chat_message_join cmj ON cmj.message_id = m.ROWID
            LEFT JOIN chat c ON c.ROWID = cmj.chat_id
            WHERE m.text IS NOT NULL AND TRIM(m.text) != ''
            ORDER BY m.date ASC
            """
        ).fetchall()
    except sqlite3.Error:
        return []
    finally:
        conn.close()

    for row in rows:
        cleaned = _sanitize_text(str(row["text"] or ""))
        if _is_trivial_system_msg(cleaned):
            continue
        is_me = bool(row["is_from_me"])
        sender = "Tom" if is_me else str(row["handle_id"] or "Contact")
        raw_date = row["apple_date"]
        ts_iso: str | None = None
        if isinstance(raw_date, (int, float)) and raw_date > 0:
            # macOS/iOS recents stockent en nanosecondes depuis 2001-01-01
            seconds = raw_date / 1e9 if raw_date > 1e12 else float(raw_date)
            try:
                ts_iso = (_APPLE_EPOCH + timedelta(seconds=seconds)).isoformat()
            except OverflowError:
                ts_iso = None
        out.append(
            ArchivedMessage(
                sender=sender,
                text=cleaned,
                timestamp=ts_iso,
                is_owner=is_me,
                conversation=str(row["conv_name"] or sender),
                source="imessage",
            )
        )
    return out


def parse_imessage_json(path: Path, owner_norms: set[str]) -> list[ArchivedMessage]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    items = raw if isinstance(raw, list) else (raw.get("messages") if isinstance(raw, dict) else None)
    if not isinstance(items, list):
        return []
    out: list[ArchivedMessage] = []
    conv_title = path.stem
    for item in items:
        if not isinstance(item, dict):
            continue
        cleaned = _sanitize_text(str(item.get("text") or item.get("body") or ""))
        if _is_trivial_system_msg(cleaned):
            continue
        is_me = bool(item.get("is_from_me"))
        sender = "Tom" if is_me else str(item.get("sender") or item.get("handle") or "Contact")
        if not is_me:
            is_me = _is_owner_sender(sender, owner_norms)
        out.append(
            ArchivedMessage(
                sender=sender,
                text=cleaned,
                timestamp=str(item.get("date") or item.get("timestamp") or "") or None,
                is_owner=is_me,
                conversation=str(item.get("chat") or conv_title),
                source="imessage",
            )
        )
    return out


def parse_ai_conversations_json(path: Path, source_hint: str = "auto") -> list[ArchivedMessage]:
    """Parse les exports ChatGPT (`mapping`) ou Claude (`chat_messages`) `conversations.json`."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(raw, list):
        return []

    out: list[ArchivedMessage] = []
    for conv in raw:
        if not isinstance(conv, dict):
            continue
        title = str(conv.get("title") or conv.get("name") or "Conversation IA").strip()
        # Format ChatGPT
        if isinstance(conv.get("mapping"), dict) and source_hint in ("auto", "chatgpt"):
            for node in conv["mapping"].values():
                if not isinstance(node, dict):
                    continue
                msg = node.get("message")
                if not isinstance(msg, dict):
                    continue
                role = str((msg.get("author") or {}).get("role") or "").lower()
                if role != "user":
                    continue
                parts = (msg.get("content") or {}).get("parts") or []
                text = " ".join(str(p) for p in parts if isinstance(p, str))
                cleaned = _sanitize_text(text)
                if _is_trivial_system_msg(cleaned):
                    continue
                create_time = msg.get("create_time")
                ts_iso = (
                    datetime.fromtimestamp(float(create_time), tz=timezone.utc).isoformat()
                    if isinstance(create_time, (int, float)) and create_time > 0
                    else None
                )
                out.append(
                    ArchivedMessage(
                        sender="Tom",
                        text=cleaned,
                        timestamp=ts_iso,
                        is_owner=True,
                        conversation=title,
                        source="chatgpt",
                    )
                )
        # Format Claude
        elif isinstance(conv.get("chat_messages"), list) and source_hint in ("auto", "claude"):
            for msg in conv["chat_messages"]:
                if not isinstance(msg, dict):
                    continue
                if str(msg.get("sender") or "").lower() != "human":
                    continue
                cleaned = _sanitize_text(str(msg.get("text") or ""))
                if _is_trivial_system_msg(cleaned):
                    continue
                out.append(
                    ArchivedMessage(
                        sender="Tom",
                        text=cleaned,
                        timestamp=str(msg.get("created_at") or "") or None,
                        is_owner=True,
                        conversation=title,
                        source="claude",
                    )
                )
    return out


def parse_notes_file(path: Path) -> list[ArchivedMessage]:
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    blocks = [b.strip() for b in re.split(r"\n{2,}", raw) if b.strip()]
    out: list[ArchivedMessage] = []
    for blk in blocks:
        cleaned = _sanitize_text(blk)
        if len(cleaned) < 6:
            continue
        out.append(
            ArchivedMessage(
                sender="Tom",
                text=cleaned,
                timestamp=None,
                is_owner=True,
                conversation=path.stem,
                source="notes",
            )
        )
    return out


def _detect_and_parse_file(
    file_path: Path, source: ArchiveSource, owner_norms: set[str]
) -> list[ArchivedMessage]:
    suffix = file_path.suffix.lower()
    if suffix in (".db", ".sqlite", ".sqlite3") and source in ("auto", "imessage"):
        return parse_imessage_db(file_path, owner_norms)
    if suffix == ".json":
        if source == "instagram":
            return parse_instagram_json(file_path, owner_norms)
        if source in ("chatgpt", "claude"):
            return parse_ai_conversations_json(file_path, source_hint=source)
        if source == "imessage":
            return parse_imessage_json(file_path, owner_norms)
        # Auto-detection sur JSON
        msgs = parse_instagram_json(file_path, owner_norms)
        if msgs:
            return msgs
        msgs = parse_ai_conversations_json(file_path, source_hint="auto")
        if msgs:
            return msgs
        return parse_imessage_json(file_path, owner_norms)
    if suffix == ".txt":
        if source == "whatsapp":
            return parse_whatsapp_txt(file_path, owner_norms)
        if source == "notes":
            return parse_notes_file(file_path)
        wa = parse_whatsapp_txt(file_path, owner_norms)
        return wa if wa else parse_notes_file(file_path)
    if suffix == ".md" and source in ("auto", "notes"):
        return parse_notes_file(file_path)
    return []


_EXTRACTABLE_SUFFIXES = frozenset({".json", ".txt", ".md", ".db", ".sqlite", ".sqlite3", ".zip"})


def _safe_extract_zip(zip_path: Path, dest_dir: Path) -> None:
    dest_resolved = dest_dir.resolve()
    with zipfile.ZipFile(zip_path, "r") as zf:
        for member in zf.infolist():
            if member.is_dir():
                continue
            target = (dest_resolved / member.filename).resolve()
            if not target.is_relative_to(dest_resolved):
                continue
            if target.suffix.lower() not in _EXTRACTABLE_SUFFIXES:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(member, "r") as src, target.open("wb") as dst:
                dst.write(src.read())


def load_archive(
    path: Path,
    source: ArchiveSource = "auto",
    owner_names: Sequence[str] = ("Tom",),
) -> list[ArchivedMessage]:
    """Charge un fichier, un dossier ou un .zip d'archive personnelle."""
    target = Path(path).expanduser()
    if not target.exists():
        raise FileNotFoundError(f"Archive introuvable : {target}")
    owner_norms = _owner_norm_set(owner_names)

    if target.is_file() and target.suffix.lower() == ".zip":
        with tempfile.TemporaryDirectory(prefix="jarvis_archive_") as tmpdir:
            tmp_root = Path(tmpdir)
            _safe_extract_zip(target, tmp_root)
            return load_archive(tmp_root, source=source, owner_names=owner_names)

    if target.is_file():
        return _detect_and_parse_file(target, source, owner_norms)

    all_msgs: list[ArchivedMessage] = []
    for fpath in sorted(target.rglob("*")):
        if not fpath.is_file():
            continue
        if fpath.name.startswith(".") or "__MACOSX" in fpath.parts:
            continue
        if fpath.suffix.lower() == ".zip":
            all_msgs.extend(load_archive(fpath, source=source, owner_names=owner_names))
        else:
            all_msgs.extend(_detect_and_parse_file(fpath, source, owner_norms))
    return all_msgs


def _build_chunks(
    messages: list[ArchivedMessage], max_chars: int = 1800, max_chunks: int = 40
) -> list[tuple[str, str, str]]:
    """Regroupe les messages par conversation en blocs de taille bornee."""
    by_conv: dict[tuple[str, str], list[ArchivedMessage]] = {}
    for msg in messages:
        by_conv.setdefault((msg.source, msg.conversation), []).append(msg)

    raw_chunks: list[tuple[str, str, str]] = []
    for (src, conv), conv_msgs in by_conv.items():
        buf: list[str] = []
        buf_len = 0
        for msg in conv_msgs:
            tag = "Tom (moi)" if msg.is_owner else msg.sender
            line = f"{tag}: {msg.text[:320]}"
            if buf and buf_len + len(line) + 1 > max_chars:
                raw_chunks.append((src, conv, "\n".join(buf)))
                buf = [line]
                buf_len = len(line)
            else:
                buf.append(line)
                buf_len += len(line) + 1
        if buf:
            raw_chunks.append((src, conv, "\n".join(buf)))

    if len(raw_chunks) <= max_chunks:
        return raw_chunks
    # Echantillonnage uniforme pour couvrir toute l'archive
    step = len(raw_chunks) / max_chunks
    return [raw_chunks[int(i * step)] for i in range(max_chunks)]


async def import_personal_archive(
    engine: Any,
    router: Any,
    archive_path: Path,
    *,
    source: ArchiveSource = "auto",
    owner_names: Sequence[str] = ("Tom",),
    max_chunks: int = 40,
    use_llm: bool = True,
    dry_run: bool = False,
    backup_dir: Path | None = None,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
    cancel_event: asyncio.Event | None = None,
) -> dict[str, Any]:
    """Analyse une archive personnelle pour enrichir le style et les fiches Obsidian de Jarvis."""
    t_start = time.monotonic()

    def _emit(
        phase: str,
        progress_pct: int,
        *,
        chunks_processed: int = 0,
        chunks_total: int = 0,
        eta_seconds: float | None = None,
        messages_loaded: int = 0,
        owner_messages: int = 0,
        conversations_count: int = 0,
        style_samples: int = 0,
        facts_created: int = 0,
    ) -> None:
        if on_progress is None:
            return
        on_progress(
            {
                "phase": phase,
                "progress_pct": max(0, min(100, int(progress_pct))),
                "chunks_processed": chunks_processed,
                "chunks_total": chunks_total,
                "elapsed_seconds": round(time.monotonic() - t_start, 1),
                "eta_seconds": round(eta_seconds, 1) if eta_seconds is not None else None,
                "messages_loaded": messages_loaded,
                "owner_messages": owner_messages,
                "conversations": conversations_count,
                "style_samples": style_samples,
                "facts_created": facts_created,
            }
        )

    def _cancelled_result(
        *,
        messages_loaded: int = 0,
        owner_messages: int = 0,
        conversations_count: int = 0,
        chunks_processed: int = 0,
        style_samples: int = 0,
        facts_created: int = 0,
    ) -> dict[str, Any]:
        return {
            "cancelled": True,
            "dry_run": dry_run,
            "messages_loaded": messages_loaded,
            "owner_messages": owner_messages,
            "conversations": conversations_count,
            "chunks_processed": chunks_processed,
            "style_samples": style_samples,
            "facts_created": facts_created,
            "entities": len(engine.entities.list_active()),
            "links": len(engine.entities.list_links(include_archived=False)),
        }

    if cancel_event is not None and cancel_event.is_set():
        return _cancelled_result()

    _emit("extraction", 5)
    messages = await asyncio.to_thread(
        load_archive, archive_path, source=source, owner_names=owner_names
    )
    owner_texts = [m.text for m in messages if m.is_owner]
    conversations = sorted({f"{m.source}:{m.conversation}" for m in messages})
    chunks = _build_chunks(messages, max_chunks=max(1, max_chunks))
    chunks_total = len(chunks)

    if cancel_event is not None and cancel_event.is_set():
        return _cancelled_result(
            messages_loaded=len(messages),
            owner_messages=len(owner_texts),
            conversations_count=len(conversations),
        )

    if dry_run:
        _emit(
            "termine",
            100,
            chunks_total=chunks_total,
            eta_seconds=0.0,
            messages_loaded=len(messages),
            owner_messages=len(owner_texts),
            conversations_count=len(conversations),
        )
        return {
            "dry_run": True,
            "messages_loaded": len(messages),
            "owner_messages": len(owner_texts),
            "conversations": len(conversations),
            "chunks_planned": chunks_total,
            "style_samples": 0,
            "facts_created": 0,
            "entities": len(engine.entities.list_active()),
            "links": len(engine.entities.list_links(include_archived=False)),
        }

    if backup_dir is not None and engine.storage.db.db_path.is_file():
        from jarvis_core.backup import backup_database

        await asyncio.to_thread(backup_database, engine.storage.db.db_path, backup_dir)

    self_ent = engine.resolver.ensure_self()

    # 1. Enrichir le profil de style a partir des messages ecrits par l'utilisateur
    _emit(
        "style",
        15,
        chunks_total=chunks_total,
        messages_loaded=len(messages),
        owner_messages=len(owner_texts),
        conversations_count=len(conversations),
    )
    style_samples = engine.style_profile.absorb_external_messages(owner_texts, limit=600)
    if use_llm and router is not None and style_samples >= 3:
        await engine.style_profile.refresh_summary_async(router)

    if cancel_event is not None and cancel_event.is_set():
        return _cancelled_result(
            messages_loaded=len(messages),
            owner_messages=len(owner_texts),
            conversations_count=len(conversations),
            style_samples=style_samples,
        )

    # 2. Extraire entites, habitudes, proches et liens (cartes mentales)
    facts_created = 0
    chunks_processed = 0
    if use_llm and router is not None:
        t_analyse = time.monotonic()
        _emit(
            "analyse",
            20,
            chunks_processed=0,
            chunks_total=chunks_total,
            messages_loaded=len(messages),
            owner_messages=len(owner_texts),
            conversations_count=len(conversations),
            style_samples=style_samples,
            facts_created=0,
        )
        for idx, (src, conv, chunk_text) in enumerate(chunks, start=1):
            if cancel_event is not None and cancel_event.is_set():
                return _cancelled_result(
                    messages_loaded=len(messages),
                    owner_messages=len(owner_texts),
                    conversations_count=len(conversations),
                    chunks_processed=chunks_processed,
                    style_samples=style_samples,
                    facts_created=facts_created,
                )
            prompt = (
                f"Analyse cet extrait d'archive personnelle ({src} — conversation '{conv}') "
                "concernant Tom.\n"
                "Extrais UNIQUEMENT les faits durables, certains et utiles a son second cerveau : "
                "habitudes stables, gouts reels, traits de personnalite, proches/relations, "
                "projets, etudes, lieux, organisations, outils et sujets recurrents (importance >= 0.55).\n"
                "REGLES STRICTES :\n"
                "1. DESAMBIGUISATION DES PERSONNES : utilise le nom complet ou le pseudo/titre de conversation "
                "(\"Prenom Nom\" ou \"Prenom (@pseudo)\"), JAMAIS un simple prenom nu si une confusion d'homonyme est possible.\n"
                "2. INTERDIT : anecdotes ponctuelles (une soiree, un trajet, une question isolee), "
                "blagues/taquineries prises au premier degre, micro-details sur des tiers, et toute speculation.\n"
                "3. CONFIDENTIALITE : classe obligatoirement en sensitivity='tres_prive' "
                "tout ce qui touche a la sante, finances, vie intime/sentimentale, conflits ou secrets.\n"
                "Format JSON strict :\n"
                '{"entities":[{"name":"...","type":"soi|personne|projet|lieu|organisation|outil|sujet","aliases":["..."]}],'
                '"facts":[{"entity":"...","predicate":"...","object":"...","text":"...","category":"...","importance":0.6,'
                '"confidence":0.9,"sensitivity":"normal|prive|tres_prive","remplace":null}],'
                '"links":[{"source":"...","relation":"...","target":"..."}]}\n\n'
                f"Extrait :\n{chunk_text}"
            )
            try:
                delta = await router.complete(
                    role="memory",
                    messages=[Message(role=Role.USER, content=prompt)],
                    temperature=0.0,
                )
                created = engine.apply_extracted_facts_json(delta.text, min_confidence=0.85)
                facts_created += len(created)
                chunks_processed += 1
            except Exception:
                pass
            elapsed_analyse = time.monotonic() - t_analyse
            remaining = max(0, chunks_total - idx)
            eta = (elapsed_analyse / idx) * remaining if idx > 0 else None
            pct = 20 + int((idx / max(1, chunks_total)) * 72)
            _emit(
                "analyse",
                pct,
                chunks_processed=idx,
                chunks_total=chunks_total,
                eta_seconds=eta,
                messages_loaded=len(messages),
                owner_messages=len(owner_texts),
                conversations_count=len(conversations),
                style_samples=style_samples,
                facts_created=facts_created,
            )
    else:
        # Mode deterministe sans LLM : creer les contacts frequents et les relier a soi
        _emit(
            "analyse",
            50,
            chunks_processed=0,
            chunks_total=0,
            messages_loaded=len(messages),
            owner_messages=len(owner_texts),
            conversations_count=len(conversations),
            style_samples=style_samples,
        )
        contact_counts: dict[str, int] = {}
        for msg in messages:
            if not msg.is_owner and msg.sender and msg.sender != "Inconnu":
                contact_counts[msg.sender] = contact_counts.get(msg.sender, 0) + 1
        for contact_name, count in sorted(
            contact_counts.items(), key=lambda kv: kv[1], reverse=True
        )[:25]:
            if count < 2:
                continue
            person_ent = engine.resolver.resolve(contact_name, type="personne")
            engine.entities.add_link(
                EntityLink(
                    src_entity_id=self_ent.id,
                    dst_entity_id=person_ent.id,
                    relation="discute_avec",
                    weight=float(min(count, 20)),
                )
            )
            fact = engine.save_fact(
                subject=person_ent.name,
                predicate="echanges_archives",
                obj=f"{count} messages importes",
                text=f"Tom echange regulierement avec {person_ent.name} ({count} messages dans l'archive).",
                category="famille",
                confidence=0.85,
                source=f"archive_{source}",
                entity=person_ent.name,
                entity_type="personne",
                importance=0.6,
            )
            if fact:
                facts_created += 1

    if cancel_event is not None and cancel_event.is_set():
        return _cancelled_result(
            messages_loaded=len(messages),
            owner_messages=len(owner_texts),
            conversations_count=len(conversations),
            chunks_processed=chunks_processed,
            style_samples=style_samples,
            facts_created=facts_created,
        )

    # 3. Regenerer le dossier Obsidian (cartes mentales reliees, sans tres_prive)
    _emit(
        "obsidian",
        95,
        chunks_processed=chunks_processed,
        chunks_total=chunks_total,
        eta_seconds=1.0,
        messages_loaded=len(messages),
        owner_messages=len(owner_texts),
        conversations_count=len(conversations),
        style_samples=style_samples,
        facts_created=facts_created,
    )
    journal_note = (
        f"- Import d'archive personnelle (`{archive_path.name}`, source={source})\n"
        f"- Messages lus : {len(messages)} ({len(owner_texts)} de Tom)\n"
        f"- Échantillons de style absorbés : {style_samples}\n"
        f"- Faits créés : {facts_created}"
    )
    await asyncio.to_thread(
        VaultWriter(engine.wiki, engine.entities).write_all, journal_entry=journal_note
    )

    _emit(
        "termine",
        100,
        chunks_processed=chunks_processed,
        chunks_total=chunks_total,
        eta_seconds=0.0,
        messages_loaded=len(messages),
        owner_messages=len(owner_texts),
        conversations_count=len(conversations),
        style_samples=style_samples,
        facts_created=facts_created,
    )
    return {
        "cancelled": False,
        "dry_run": False,
        "messages_loaded": len(messages),
        "owner_messages": len(owner_texts),
        "conversations": len(conversations),
        "chunks_processed": chunks_processed,
        "style_samples": style_samples,
        "facts_created": facts_created,
        "entities": len(engine.entities.list_active()),
        "links": len(engine.entities.list_links(include_archived=False)),
    }
