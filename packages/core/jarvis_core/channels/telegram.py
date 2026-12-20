"""Bot Telegram avec liste blanche stricte sur chat_id, commandes et clavier inline."""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

logger = logging.getLogger(__name__)

MAX_TEXT_CHARS = 4000
MAX_CAPTION_CHARS = 1024
MAX_MEDIA_BYTES = 15 * 1024 * 1024
MAX_CALLBACK_DATA_CHARS = 128
MAX_TELEGRAM_REPLY_CHARS = 4096
_MAX_BLOCKED_ATTEMPTS = 500
_TG_BOT_TOKEN_RE = re.compile(r"bot\d+:[A-Za-z0-9_-]{16,}")


_TELEGRAM_CONTINUATION_MARKER_RE = re.compile(
    r"(?:"
    r"(?:\.\.\.|…)\s*\[[^\]\n]{1,40}\]"
    r"|\[\s*(?:(?:la\s+)?suite(?:\s+[^\]\n]{0,30}|\s*(?:\.\.\.|…))?|[àa]\s+suivre(?:\s*(?:\.\.\.|…))?|continu(?:ed?|ation)(?:\s*(?:\.\.\.|…))?|more(?:\s*(?:\.\.\.|…))?|\.{2,}|…)\s*\]"
    r")",
    flags=re.IGNORECASE,
)


def redact_telegram_secrets(text: str, bot_token: str = "") -> str:
    """Masque tout jeton Telegram (bot<id>:<secret>) avant journalisation."""
    cleaned = _TG_BOT_TOKEN_RE.sub("bot***", str(text or ""))
    tok = (bot_token or "").strip()
    if tok:
        cleaned = cleaned.replace(tok, "***")
    return cleaned


def strip_telegram_continuation_markers(text: str) -> str:
    """Supprime '... [suite]' et tout marqueur de continuation entre crochets pour Telegram."""
    cleaned = _TELEGRAM_CONTINUATION_MARKER_RE.sub("", text or "")
    cleaned = re.sub(r"[ \t]+\n", "\n", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def split_telegram_text(text: str, limit: int = MAX_TELEGRAM_REPLY_CHARS) -> list[str]:
    """Nettoie les marqueurs de continuation et découpe sans tronquer sous la limite Telegram."""
    cleaned = strip_telegram_continuation_markers(text)
    if not cleaned:
        return []
    chunk_limit = max(1, int(limit))
    if len(cleaned) <= chunk_limit:
        return [cleaned]

    chunks: list[str] = []
    remaining = cleaned
    min_natural = max(1, chunk_limit // 3)
    while remaining:
        if len(remaining) <= chunk_limit:
            chunks.append(remaining)
            break
        window = remaining[:chunk_limit]
        cut = -1
        for sep, keep_sep in (
            ("\n\n", False),
            ("\n", False),
            (". ", True),
            ("! ", True),
            ("? ", True),
            (" ", False),
        ):
            pos = window.rfind(sep)
            if pos >= min_natural:
                cut = pos + (1 if keep_sep else 0)
                break
        if cut <= 0:
            for sep, keep_sep in (
                ("\n\n", False),
                ("\n", False),
                (". ", True),
                ("! ", True),
                ("? ", True),
                (" ", False),
            ):
                pos = window.rfind(sep)
                if pos > 0:
                    cut = pos + (1 if keep_sep else 0)
                    break
        if cut <= 0:
            cut = chunk_limit
        piece = remaining[:cut].rstrip()
        if not piece:
            piece = remaining[:chunk_limit]
            cut = chunk_limit
        chunks.append(piece)
        remaining = remaining[cut:].lstrip()
    return chunks


@dataclass(slots=True)
class TelegramMessageResult:
    authorized: bool
    reply_text: str
    voice_ogg: bytes | None = None
    inline_keyboard: list[list[dict[str, str]]] | None = None
    media_bytes: bytes | None = None
    media_filename: str | None = None
    media_kind: str | None = None


class TelegramStatusMessage:
    """Un seul message Telegram qui se met a jour au fil de la reflexion.

    Telegram permet de modifier un message deja envoye (editMessageText) : inutile
    d'en envoyer un par etape. L'animation de chargement n'existe pas dans un
    message, seul l'indicateur « en train d'ecrire » (sendChatAction) est anime ;
    il dure 5 secondes et doit etre relance. Le debit de modification n'est pas
    documente : on reste a une modification toutes les 1,2 s, dernier etat gagne.
    """

    MIN_EDIT_INTERVAL = 1.2
    TYPING_INTERVAL = 4.0
    MAX_STATUS_CHARS = 4000

    def __init__(
        self,
        bot: Any,
        chat_id: int,
        *,
        min_edit_interval: float | None = None,
        typing_interval: float | None = None,
    ) -> None:
        self.bot = bot
        self.chat_id = int(chat_id)
        self.message_id: int | None = None
        self.min_edit_interval = (
            self.MIN_EDIT_INTERVAL if min_edit_interval is None else float(min_edit_interval)
        )
        self.typing_interval = (
            self.TYPING_INTERVAL if typing_interval is None else float(typing_interval)
        )
        self._last_text = ""
        self._last_edit = 0.0
        self._pending: str | None = None
        self._flush_task: Any | None = None
        self._typing_task: Any | None = None
        self._closed = False
        self.edits = 0
        self.sends = 0
        self.failures = 0

    async def start(self, text: str) -> None:
        """Envoie le message de statut initial et lance l'indicateur de frappe."""
        import asyncio

        clean = _truncate_status(text)
        sent = await self.bot.send_message(chat_id=self.chat_id, text=clean)
        self.message_id = getattr(sent, "message_id", None)
        self._last_text = clean
        self.sends += 1
        self._last_edit = asyncio.get_running_loop().time()
        self._typing_task = asyncio.create_task(self._typing_loop())

    async def _typing_loop(self) -> None:
        import asyncio

        while not self._closed:
            try:
                await self.bot.send_chat_action(chat_id=self.chat_id, action="typing")
            except Exception as exc:  # noqa: BLE001 - jamais bloquant pour le tour
                logger.debug(
                    "Echec send_chat_action Telegram: %s", redact_telegram_secrets(str(exc))
                )
            await asyncio.sleep(self.typing_interval)

    async def update(self, text: str) -> None:
        """Programme une modification ; les etats intermediaires sont remplaces."""
        import asyncio

        if self._closed or self.message_id is None:
            return
        clean = _truncate_status(text)
        if not clean or clean == self._last_text:
            return
        self._pending = clean
        if self._flush_task is None or self._flush_task.done():
            self._flush_task = asyncio.create_task(self._flush())

    async def _flush(self) -> None:
        import asyncio

        while self._pending is not None and not self._closed:
            now = asyncio.get_running_loop().time()
            wait = self.min_edit_interval - (now - self._last_edit)
            if wait > 0:
                await asyncio.sleep(wait)
            text = self._pending
            self._pending = None
            if text is None or text == self._last_text:
                continue
            await self._edit(text)

    async def _edit(self, text: str) -> bool:
        import asyncio

        if self.message_id is None:
            return False
        try:
            await self.bot.edit_message_text(
                chat_id=self.chat_id, message_id=self.message_id, text=text
            )
        except Exception as exc:  # noqa: BLE001 - un statut ne doit jamais casser le tour
            message = str(exc).lower()
            if "not modified" in message:
                self._last_text = text
                return True
            if "429" in message or "retry after" in message or "too many requests" in message:
                # Telegram a throttle : on garde le dernier etat pour le prochain creneau.
                self._pending = text
                await asyncio.sleep(2.0)
                return False
            self.failures += 1
            logger.warning(
                "Echec edition message de statut Telegram: %s",
                redact_telegram_secrets(str(exc)),
            )
            return False
        self._last_text = text
        self._last_edit = asyncio.get_running_loop().time()
        self.edits += 1
        return True

    async def stop_typing(self) -> None:
        import asyncio

        if self._typing_task is not None and not self._typing_task.done():
            self._typing_task.cancel()
            try:
                await self._typing_task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        self._typing_task = None

    async def finish(self, text: str, *, reply_markup: Any | None = None) -> list[str]:
        """Remplace le statut par la conclusion. Rend les morceaux restants a envoyer.

        Si le texte tient sous la limite Telegram, il est ecrit dans le message de
        statut. Sinon le premier morceau y est ecrit et les autres sont rendus a
        l'appelant, qui les envoie en messages separes. Si l'edition echoue, tout le
        texte est rendu pour un envoi normal.
        """
        import asyncio

        await self.stop_typing()
        self._closed = True
        if self._flush_task is not None and not self._flush_task.done():
            self._flush_task.cancel()
        chunks = split_telegram_text(text)
        if not chunks:
            await self.delete()
            return []
        if self.message_id is None:
            return chunks
        first = chunks[0]
        try:
            await self.bot.edit_message_text(
                chat_id=self.chat_id,
                message_id=self.message_id,
                text=first,
                reply_markup=reply_markup,
            )
        except Exception as exc:  # noqa: BLE001
            message = str(exc).lower()
            if "not modified" in message:
                return chunks[1:]
            logger.warning(
                "Echec edition finale Telegram, envoi separe: %s",
                redact_telegram_secrets(str(exc)),
            )
            await asyncio.sleep(0)
            return chunks
        self.edits += 1
        self._last_text = first
        return chunks[1:]

    async def delete(self) -> None:
        if self.message_id is None:
            return
        try:
            await self.bot.delete_message(chat_id=self.chat_id, message_id=self.message_id)
        except Exception:  # noqa: BLE001 - suppression best-effort
            pass


def _truncate_status(text: str) -> str:
    clean = str(text or "").strip()
    if len(clean) <= TelegramStatusMessage.MAX_STATUS_CHARS:
        return clean
    return clean[: TelegramStatusMessage.MAX_STATUS_CHARS - 1].rstrip() + "…"


def build_approval_keyboard(approval_id: str) -> list[list[dict[str, str]]]:
    return [
        [
            {"text": "Accepter", "callback_data": f"approve:{approval_id}:yes"},
            {"text": "Refuser", "callback_data": f"approve:{approval_id}:no"},
        ]
    ]


def build_alert_keyboard(alert_id: str) -> list[list[dict[str, str]]]:
    return [
        [
            {"text": "Acquitter", "callback_data": f"ack:{alert_id}"},
            {"text": "Trop derangeant", "callback_data": f"noisy:{alert_id}"},
        ]
    ]


TELEGRAM_SUPPORTED_COMMANDS: frozenset[str] = frozenset(
    {
        "start",
        "help",
        "model",
        "models",
        "status",
        "pause",
        "brief",
        "remember",
        "forget",
        "quiet",
        "auto",
        "local",
        "council",
        "moa",
        "tasks",
        "stop",
        "goal",
        "goals",
        "workspace",
        "clear",
        "new",
        "context",
        "ctx",
        "compact",
        "usage",
        "tokens",
        "skills",
        "skill",
        "settings",
        "config",
        "tint",
        "theme",
        "ask",
    }
)

TELEGRAM_MENU_COMMANDS: tuple[tuple[str, str], ...] = (
    ("help", "Afficher toutes les commandes"),
    ("status", "État des services et modèles"),
    ("workspace", "Définir ou afficher le workspace actif"),
    ("clear", "Nouvelle conversation (effacer fil et contexte)"),
    ("context", "Répartition détaillée du contexte actuel"),
    ("compact", "Compacter l'historique pour accélérer les réponses"),
    ("usage", "Consommation de jetons et coût du jour"),
    ("model", "Afficher ou changer le modèle actif"),
    ("local", "Activer le modèle local (qwen3.5:2b)"),
    ("council", "Activer le mode conseil avancé"),
    ("auto", "Routage auto ou tâche autonome"),
    ("ask", "Demander approbation terminal niveau 3+"),
    ("goal", "Lancer un objectif autonome supervisé"),
    ("goals", "Lister les objectifs récents"),
    ("tasks", "Lister les tâches autonomes"),
    ("stop", "Arrêt d'urgence des tâches et objectifs"),
    ("brief", "Résumé des notifications et événements"),
    ("remember", "Mémoriser un fait"),
    ("forget", "Oublier un fait"),
    ("skills", "Serveurs MCP, outils et intégrations"),
    ("settings", "Résumé de la configuration actuelle"),
    ("tint", "Basculer l'accent visuel"),
    ("quiet", "Mode silencieux"),
    ("pause", "Suspendre les notifications"),
)

TELEGRAM_HELP_TEXT = (
    "👋 Bonjour ! Je suis Jarvis, votre assistant personnel.\n\n"
    "Vous pouvez m'écrire directement, m'envoyer des notes vocales ou des photos, "
    "ou utiliser les commandes suivantes :\n\n"
    "💬 Conversation & Mémoire\n"
    "- /clear (ou /new) : démarrer une nouvelle conversation et vider le contexte\n"
    "- /context (ou /ctx) : afficher la répartition du contexte actuel\n"
    "- /compact : compacter l'historique pour alléger le contexte\n"
    "- /brief : résumé des notifications et événements récents\n"
    "- /remember <fait> : mémoriser un fait\n"
    "- /forget <fait> : oublier un fait\n"
    "- /vocal <message> : demander une réponse vocale\n\n"
    "🧠 Modèles & Workspace\n"
    "- /model (ou /models) [modèle] : afficher les modèles ou changer le modèle actif\n"
    "- /local [message] : activer le modèle local (qwen3.5:2b)\n"
    "- /council (ou /moa) [message] : activer le mode conseil avancé\n"
    "- /auto [objectif] : rétablir le routage auto (sans argument) ou lancer une tâche autonome\n"
    "- /ask <demande> : notifier et demander approbation pour les commandes terminal niveau 3+\n"
    "- /workspace [dossier | reset] : définir ou afficher le dossier de travail actif\n\n"
    "🎯 Objectifs & Tâches\n"
    "- /goal <objectif> : lancer un objectif autonome supervisé\n"
    "- /goals : lister les objectifs récents\n"
    "- /tasks : lister les tâches autonomes récentes\n"
    "- /stop : arrêt d'urgence des tâches et objectifs\n\n"
    "⚙️ Système & Suivi\n"
    "- /status : état des services, modèle, capteurs, workspace et MCP\n"
    "- /usage (ou /tokens) : jetons consommés et coût IA du jour\n"
    "- /skills (ou /skill) : serveurs MCP, outils et intégrations actifs\n"
    "- /settings (ou /config) : résumé de la configuration actuelle\n"
    "- /tint (ou /theme) : basculer l'accent visuel (laiton / bleu Jarvis)\n"
    "- /quiet : mode silencieux\n"
    "- /pause : suspendre temporairement les notifications\n"
    "- /help : afficher cette aide complète"
)


class TelegramGateway:
    """Gestionnaire Telegram avec liste blanche stricte et support aiogram."""

    def __init__(
        self,
        bot_token: str | None = None,
        allowed_chat_id: int | str | None = None,
        on_text: Callable[[str], Awaitable[str]] | None = None,
        on_text_progress: Callable[[str, Callable[[str], Awaitable[None]]], Awaitable[str]]
        | None = None,
        on_voice: Callable[[bytes], Awaitable[tuple[str, bytes | None]]] | None = None,
        on_photo: Callable[[bytes, str], Awaitable[str]] | None = None,
        on_command: Callable[[str, str], Awaitable[str]] | None = None,
        on_approval: Callable[[str, bool], Awaitable[str]] | None = None,
        on_tiktok_catchup: Callable[[str, bool], Awaitable[str]] | None = None,
        on_alert_ack: Callable[[str, bool], Awaitable[str]] | None = None,
        pop_visual_media: Callable[[], tuple[bytes, str, str] | None] | None = None,
    ) -> None:
        self.bot_token = bot_token or os.environ.get("TELEGRAM_BOT_TOKEN", "")
        raw_chat = (
            allowed_chat_id
            if allowed_chat_id is not None
            else os.environ.get("TELEGRAM_ALLOWED_CHAT_ID", "")
        )
        self.allowed_chat_id = int(raw_chat) if str(raw_chat).strip() else None
        self.on_text = on_text
        self.on_text_progress = on_text_progress
        self.on_voice = on_voice
        self.on_photo = on_photo
        self.on_command = on_command
        self.on_approval = on_approval
        self.on_tiktok_catchup = on_tiktok_catchup
        self.on_alert_ack = on_alert_ack
        self.pop_visual_media = pop_visual_media
        self.blocked_attempts: list[int] = []

    def is_authorized(self, chat_id: int, user_id: int | None = None) -> bool:
        if self.allowed_chat_id is None:
            return False
        allowed = int(chat_id) == self.allowed_chat_id
        # Pour un chat prive (allowed_chat_id > 0), l'expediteur doit aussi correspondre
        if allowed and user_id is not None and self.allowed_chat_id > 0:
            allowed = int(user_id) == self.allowed_chat_id
        if not allowed:
            self.blocked_attempts.append(int(chat_id))
            if len(self.blocked_attempts) > _MAX_BLOCKED_ATTEMPTS:
                del self.blocked_attempts[:-_MAX_BLOCKED_ATTEMPTS]
            logger.warning("Tentative Telegram non autorisee depuis chat_id=%s", chat_id)
        return allowed

    async def handle_command(
        self, chat_id: int, command: str, arg: str = "", *, user_id: int | None = None
    ) -> TelegramMessageResult:
        if not self.is_authorized(chat_id, user_id=user_id):
            return TelegramMessageResult(authorized=False, reply_text="")
        if len(command) + len(arg) > MAX_TEXT_CHARS:
            return TelegramMessageResult(
                authorized=True,
                reply_text=f"Commande trop longue (max {MAX_TEXT_CHARS} caracteres).",
            )

        cmd = command.lstrip("/").split("@", 1)[0].lower()
        if cmd not in TELEGRAM_SUPPORTED_COMMANDS:
            return TelegramMessageResult(
                authorized=True,
                reply_text=(
                    "Commande inconnue. Tapez /help pour la liste complète.\n"
                    "Commandes disponibles : /start, /help, /status, /brief, /model, /local, "
                    "/council, /auto, /ask, /workspace, /usage, /clear, /goal, /goals, /tasks, "
                    "/stop, /skills, /settings, /tint, /remember, /forget, /pause, /quiet."
                ),
            )
        if self.on_command:
            reply = strip_telegram_continuation_markers(await self.on_command(cmd, arg.strip()))
            return TelegramMessageResult(authorized=True, reply_text=reply)
        if cmd in ("start", "help"):
            return TelegramMessageResult(
                authorized=True,
                reply_text=TELEGRAM_HELP_TEXT,
            )
        return TelegramMessageResult(authorized=True, reply_text=f"Commande /{cmd} recue.")

    async def handle_text(
        self,
        chat_id: int,
        text: str,
        *,
        user_id: int | None = None,
        status: TelegramStatusMessage | None = None,
    ) -> TelegramMessageResult:
        if not self.is_authorized(chat_id, user_id=user_id):
            return TelegramMessageResult(authorized=False, reply_text="")
        stripped = (text or "").strip()
        if len(stripped) > MAX_TEXT_CHARS:
            return TelegramMessageResult(
                authorized=True,
                reply_text=f"Message trop long (max {MAX_TEXT_CHARS} caracteres).",
            )
        if stripped.startswith("/"):
            parts = stripped.split(maxsplit=1)
            return await self.handle_command(
                chat_id,
                parts[0],
                parts[1] if len(parts) > 1 else "",
                user_id=user_id,
            )
        if status is not None and self.on_text_progress is not None:
            reply = strip_telegram_continuation_markers(
                await self.on_text_progress(stripped, status.update)
            )
            visual = self.pop_visual_media() if self.pop_visual_media is not None else None
            return TelegramMessageResult(
                authorized=True,
                reply_text=reply,
                media_bytes=visual[0] if visual else None,
                media_filename=visual[1] if visual else None,
                media_kind=visual[2] if visual else None,
            )
        if self.on_text:
            reply = strip_telegram_continuation_markers(await self.on_text(stripped))
            visual = self.pop_visual_media() if self.pop_visual_media is not None else None
            return TelegramMessageResult(
                authorized=True,
                reply_text=reply,
                media_bytes=visual[0] if visual else None,
                media_filename=visual[1] if visual else None,
                media_kind=visual[2] if visual else None,
            )
        return TelegramMessageResult(authorized=True, reply_text=f"Recu : {stripped}")

    async def handle_voice(
        self, chat_id: int, audio_bytes: bytes, *, user_id: int | None = None
    ) -> TelegramMessageResult:
        if not self.is_authorized(chat_id, user_id=user_id):
            return TelegramMessageResult(authorized=False, reply_text="")
        if len(audio_bytes) > MAX_MEDIA_BYTES:
            return TelegramMessageResult(
                authorized=True, reply_text="Fichier audio trop volumineux (max 15 Mo)."
            )
        if self.on_voice:
            reply_text, ogg_bytes = await self.on_voice(audio_bytes)
            visual = self.pop_visual_media() if self.pop_visual_media is not None else None
            return TelegramMessageResult(
                authorized=True,
                reply_text=strip_telegram_continuation_markers(reply_text),
                voice_ogg=ogg_bytes,
                media_bytes=visual[0] if visual else None,
                media_filename=visual[1] if visual else None,
                media_kind=visual[2] if visual else None,
            )
        return TelegramMessageResult(authorized=True, reply_text="Message vocal recu.")

    async def handle_photo(
        self, chat_id: int, image_bytes: bytes, caption: str = "", *, user_id: int | None = None
    ) -> TelegramMessageResult:
        if not self.is_authorized(chat_id, user_id=user_id):
            return TelegramMessageResult(authorized=False, reply_text="")
        if len(image_bytes) > MAX_MEDIA_BYTES:
            return TelegramMessageResult(
                authorized=True, reply_text="Image trop volumineuse (max 15 Mo)."
            )
        safe_caption = (caption or "").strip()[:MAX_CAPTION_CHARS]
        if self.on_photo:
            reply = strip_telegram_continuation_markers(
                await self.on_photo(image_bytes, safe_caption)
            )
            return TelegramMessageResult(authorized=True, reply_text=reply)
        return TelegramMessageResult(
            authorized=True, reply_text="Photo transmise au module vision."
        )

    async def handle_callback(
        self, chat_id: int, callback_data: str, *, user_id: int | None = None
    ) -> TelegramMessageResult:
        if not self.is_authorized(chat_id, user_id=user_id):
            return TelegramMessageResult(authorized=False, reply_text="")
        if len(callback_data or "") > MAX_CALLBACK_DATA_CHARS:
            return TelegramMessageResult(authorized=True, reply_text="Action inline invalide.")
        parts = callback_data.split(":")
        if len(parts) == 3 and parts[0] == "approve" and parts[2] in ("yes", "no"):
            approved = parts[2] == "yes"
            if self.on_approval:
                reply = strip_telegram_continuation_markers(
                    await self.on_approval(parts[1], approved)
                )
                return TelegramMessageResult(authorized=True, reply_text=reply)
            return TelegramMessageResult(
                authorized=True,
                reply_text=f"Action {parts[1]} {'approuvee' if approved else 'refusee'}.",
            )
        if len(parts) == 3 and parts[0] == "ttk" and parts[2] in ("yes", "no"):
            if self.on_tiktok_catchup:
                reply = await self.on_tiktok_catchup(parts[1], parts[2] == "yes")
                return TelegramMessageResult(authorized=True, reply_text=reply)
        if len(parts) == 2 and parts[0] in ("ack", "noisy"):
            too_noisy = parts[0] == "noisy"
            if self.on_alert_ack:
                reply = strip_telegram_continuation_markers(
                    await self.on_alert_ack(parts[1], too_noisy)
                )
                return TelegramMessageResult(authorized=True, reply_text=reply)
            return TelegramMessageResult(
                authorized=True, reply_text=f"Alerte {parts[1]} acquittee."
            )
        return TelegramMessageResult(authorized=True, reply_text="Action inline non reconnue.")

    @staticmethod
    def synthesize_voice(text: str) -> bytes | None:
        """Synthétise une réponse vocale via Google AI Studio (Gemini TTS)."""
        from jarvis_core.tts import synthesize_gemini_tts_wav, wav_to_mp3

        wav_bytes = synthesize_gemini_tts_wav(text[:600])
        if not wav_bytes:
            return None
        return wav_to_mp3(wav_bytes)

    def build_aiogram_dispatcher(self) -> Any:
        """Construit le Dispatcher aiogram pret pour le long polling."""
        import asyncio
        import io

        from aiogram import Bot, Dispatcher, F
        from aiogram.types import (
            BufferedInputFile,
            CallbackQuery,
            InlineKeyboardButton,
            InlineKeyboardMarkup,
            Message,
        )

        if not self.bot_token:
            raise RuntimeError("TELEGRAM_BOT_TOKEN manquant.")

        dp = Dispatcher()
        bot = Bot(token=self.bot_token)

        def _to_markup(rows: list[list[dict[str, str]]] | None) -> InlineKeyboardMarkup | None:
            if not rows:
                return None
            return InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(text=b["text"], callback_data=b["callback_data"])
                        for b in row
                    ]
                    for row in rows
                ]
            )

        async def _answer_split(
            message: Message,
            text: str,
            markup: InlineKeyboardMarkup | None = None,
        ) -> None:
            chunks = split_telegram_text(text)
            for idx, chunk in enumerate(chunks):
                chunk_markup = markup if idx == len(chunks) - 1 else None
                await message.answer(chunk, parse_mode=None, reply_markup=chunk_markup)

        async def _send_visual_media(message: Message, res: TelegramMessageResult) -> None:
            if not res.media_bytes:
                return
            try:
                if res.media_kind == "animation":
                    await message.answer_animation(
                        BufferedInputFile(
                            res.media_bytes, filename=res.media_filename or "motion.mp4"
                        ),
                        parse_mode=None,
                    )
                else:
                    await message.answer_photo(
                        BufferedInputFile(
                            res.media_bytes, filename=res.media_filename or "schema.png"
                        ),
                        parse_mode=None,
                    )
            except Exception as exc:
                logger.warning(
                    "Echec envoi media visuel Telegram: %s",
                    redact_telegram_secrets(str(exc), self.bot_token),
                )

        @dp.message(F.text)
        async def _on_text(message: Message) -> None:
            sender_id = getattr(message.from_user, "id", None)
            if not self.is_authorized(message.chat.id, user_id=sender_id):
                return
            text = message.text or ""
            wants_voice = text.lower().startswith("/vocal") or any(
                w in text.lower() for w in ("vocal", "en audio", "à l'oral", "parle", "dis-le")
            )
            clean_text = text[6:].strip() if text.lower().startswith("/vocal") else text
            # Suivi dynamique : un seul message modifie au fil de la reflexion, plutot
            # qu'un message par etape. Les commandes slash gardent le flux classique.
            status: TelegramStatusMessage | None = None
            if self.on_text_progress is not None and not clean_text.lstrip().startswith("/"):
                status = TelegramStatusMessage(bot, message.chat.id)
                try:
                    await status.start("🔎 Analyse de la demande…")
                except Exception as exc:  # noqa: BLE001 - on retombe sur le flux simple
                    logger.warning(
                        "Echec envoi message de statut Telegram: %s",
                        redact_telegram_secrets(str(exc)),
                    )
                    status = None
            res = await self.handle_text(
                message.chat.id, clean_text, user_id=sender_id, status=status
            )
            clean_reply = strip_telegram_continuation_markers(res.reply_text)
            if status is not None and res.authorized:
                if res.media_bytes:
                    # Media + texte : le message de statut est supprime, le media part
                    # separement avec le texte en legende.
                    await status.delete()
                    await _send_visual_media(message, res)
                    if clean_reply:
                        await _answer_split(
                            message, clean_reply, markup=_to_markup(res.inline_keyboard)
                        )
                    return
                remaining = await status.finish(
                    clean_reply, reply_markup=_to_markup(res.inline_keyboard)
                )
                for chunk in remaining:
                    await message.answer(chunk, parse_mode=None)
                if not clean_reply:
                    return
                if res.voice_ogg or wants_voice:
                    voice_bytes = res.voice_ogg or await asyncio.to_thread(
                        self.synthesize_voice, clean_reply
                    )
                    if voice_bytes:
                        await message.answer_voice(
                            BufferedInputFile(voice_bytes, filename="jarvis.mp3"),
                            parse_mode=None,
                        )
                return
            if res.authorized and clean_reply:
                await _send_visual_media(message, res)
                markup = _to_markup(res.inline_keyboard)
                if wants_voice or res.voice_ogg:
                    voice_bytes = res.voice_ogg or await asyncio.to_thread(
                        self.synthesize_voice, clean_reply
                    )
                    if voice_bytes:
                        if len(clean_reply) <= MAX_CAPTION_CHARS:
                            await message.answer_voice(
                                BufferedInputFile(voice_bytes, filename="jarvis.mp3"),
                                caption=clean_reply,
                                parse_mode=None,
                                reply_markup=markup,
                            )
                        else:
                            await message.answer_voice(
                                BufferedInputFile(voice_bytes, filename="jarvis.mp3"),
                                parse_mode=None,
                            )
                            await _answer_split(message, clean_reply, markup=markup)
                        return
                await _answer_split(message, clean_reply, markup=markup)

        @dp.message(F.voice | F.audio)
        async def _on_voice(message: Message) -> None:
            sender_id = getattr(message.from_user, "id", None)
            if not self.is_authorized(message.chat.id, user_id=sender_id):
                return
            voice_item = message.voice or message.audio
            if not voice_item:
                return
            file_size = int(getattr(voice_item, "file_size", 0) or 0)
            if file_size > MAX_MEDIA_BYTES:
                await message.answer("Fichier audio trop volumineux (max 15 Mo).", parse_mode=None)
                return
            try:
                dest = io.BytesIO()
                await bot.download(voice_item, destination=dest)
                audio_bytes = dest.getvalue()
                if len(audio_bytes) > MAX_MEDIA_BYTES:
                    await message.answer(
                        "Fichier audio trop volumineux (max 15 Mo).", parse_mode=None
                    )
                    return
                res = await self.handle_voice(message.chat.id, audio_bytes, user_id=sender_id)
                clean_reply = strip_telegram_continuation_markers(res.reply_text)
                if res.authorized and clean_reply:
                    await _send_visual_media(message, res)
                    markup = _to_markup(res.inline_keyboard)
                    voice_bytes = res.voice_ogg or await asyncio.to_thread(
                        self.synthesize_voice, clean_reply
                    )
                    if voice_bytes:
                        if len(clean_reply) <= MAX_CAPTION_CHARS:
                            await message.answer_voice(
                                BufferedInputFile(voice_bytes, filename="jarvis.mp3"),
                                caption=clean_reply,
                                parse_mode=None,
                                reply_markup=markup,
                            )
                        else:
                            await message.answer_voice(
                                BufferedInputFile(voice_bytes, filename="jarvis.mp3"),
                                parse_mode=None,
                            )
                            await _answer_split(message, clean_reply, markup=markup)
                        return
                    await _answer_split(message, clean_reply, markup=markup)
            except Exception as exc:
                logger.error(
                    "Erreur traitement audio Telegram: %s",
                    redact_telegram_secrets(str(exc), self.bot_token),
                )
                await message.answer(
                    "Erreur interne lors du traitement du message audio.", parse_mode=None
                )

        @dp.message(F.photo)
        async def _on_photo(message: Message) -> None:
            sender_id = getattr(message.from_user, "id", None)
            if not self.is_authorized(message.chat.id, user_id=sender_id):
                return
            if not message.photo:
                return
            photo_item = message.photo[-1]
            file_size = int(getattr(photo_item, "file_size", 0) or 0)
            if file_size > MAX_MEDIA_BYTES:
                await message.answer("Image trop volumineuse (max 15 Mo).", parse_mode=None)
                return
            try:
                dest = io.BytesIO()
                await bot.download(photo_item, destination=dest)
                img_bytes = dest.getvalue()
                if len(img_bytes) > MAX_MEDIA_BYTES:
                    await message.answer("Image trop volumineuse (max 15 Mo).", parse_mode=None)
                    return
                res = await self.handle_photo(
                    message.chat.id, img_bytes, message.caption or "", user_id=sender_id
                )
                clean_reply = strip_telegram_continuation_markers(res.reply_text)
                if res.authorized and clean_reply:
                    await _answer_split(message, clean_reply)
            except Exception as exc:
                logger.error(
                    "Erreur photo Telegram: %s",
                    redact_telegram_secrets(str(exc), self.bot_token),
                )
                await message.answer(
                    "Erreur interne lors du traitement de l'image.", parse_mode=None
                )

        @dp.callback_query()
        async def _on_cb(query: CallbackQuery) -> None:
            if not query.message:
                return
            sender_id = getattr(query.from_user, "id", None)
            res = await self.handle_callback(
                query.message.chat.id, query.data or "", user_id=sender_id
            )
            if res.authorized:
                await query.answer(res.reply_text[:180])
                try:
                    await query.message.edit_reply_markup(reply_markup=None)
                except Exception:
                    pass

        return bot, dp
