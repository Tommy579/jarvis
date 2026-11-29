"""Tests du suivi dynamique Telegram : un seul message modifie, pas un par etape."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from jarvis_core.api.server import JarvisCoreState, execute_telegram_text
from jarvis_core.channels.telegram import (
    MAX_TELEGRAM_REPLY_CHARS,
    TelegramStatusMessage,
    split_telegram_text,
)


class _SentMessage:
    def __init__(self, message_id: int) -> None:
        self.message_id = message_id


class _FakeBot:
    """Bot minimal qui enregistre envois, editions et actions de frappe."""

    def __init__(self, fail_edit: str | None = None) -> None:
        self.sent: list[dict[str, Any]] = []
        self.edits: list[dict[str, Any]] = []
        self.typing: list[dict[str, Any]] = []
        self.deleted: list[int] = []
        self.fail_edit = fail_edit
        self._next_id = 100

    async def send_message(self, **kwargs: Any) -> _SentMessage:
        self.sent.append(kwargs)
        self._next_id += 1
        return _SentMessage(self._next_id)

    async def edit_message_text(self, **kwargs: Any) -> None:
        if self.fail_edit is not None:
            raise RuntimeError(self.fail_edit)
        self.edits.append(kwargs)

    async def send_chat_action(self, **kwargs: Any) -> None:
        self.typing.append(kwargs)

    async def delete_message(self, **kwargs: Any) -> None:
        self.deleted.append(kwargs["message_id"])


@pytest.mark.asyncio
async def test_status_sends_one_message_then_edits_it() -> None:
    bot = _FakeBot()
    status = TelegramStatusMessage(bot, 42, min_edit_interval=0.05, typing_interval=0.05)
    await status.start("Analyse…")
    assert len(bot.sent) == 1
    assert bot.sent[0]["chat_id"] == 42
    assert status.message_id == 101

    await status.update("Outil 1")
    await asyncio.sleep(0.15)
    assert len(bot.edits) == 1
    assert bot.edits[0]["message_id"] == 101
    assert bot.edits[0]["text"] == "Outil 1"

    remaining = await status.finish("Voici la reponse finale.")
    assert remaining == []
    assert len(bot.sent) == 1, "aucun message supplementaire pour une reponse courte"
    assert bot.edits[-1]["text"] == "Voici la reponse finale."
    assert status.edits == 2


@pytest.mark.asyncio
async def test_status_throttles_and_keeps_latest_state() -> None:
    bot = _FakeBot()
    status = TelegramStatusMessage(bot, 7, min_edit_interval=0.2, typing_interval=5.0)
    await status.start("Analyse…")
    for label in ("etape 1", "etape 2", "etape 3", "etape 4"):
        await status.update(label)
    await asyncio.sleep(0.05)
    # Le throttle n'a pas encore laisse passer la premiere edition.
    assert len(bot.edits) <= 1
    await asyncio.sleep(0.35)
    assert len(bot.edits) <= 2
    assert bot.edits[-1]["text"] == "etape 4", "le dernier etat gagne"
    await status.finish("fin")


@pytest.mark.asyncio
async def test_status_finish_returns_overflow_chunks() -> None:
    bot = _FakeBot()
    status = TelegramStatusMessage(bot, 9, min_edit_interval=0.05, typing_interval=5.0)
    await status.start("Analyse…")
    long_text = "A" * (MAX_TELEGRAM_REPLY_CHARS + 500)
    remaining = await status.finish(long_text)
    expected = split_telegram_text(long_text)
    assert len(expected) > 1
    assert bot.edits[-1]["text"] == expected[0]
    assert remaining == expected[1:]


@pytest.mark.asyncio
async def test_status_survives_edit_errors() -> None:
    bot = _FakeBot(fail_edit="Bad Request: message to edit not found")
    status = TelegramStatusMessage(bot, 3, min_edit_interval=0.05, typing_interval=5.0)
    await status.start("Analyse…")
    await status.update("etape")
    await asyncio.sleep(0.15)
    # L'edition echoue mais le tour continue : le texte final est rendu a l'appelant
    # pour un envoi normal, rien n'est perdu.
    remaining = await status.finish("Reponse finale")
    assert remaining == ["Reponse finale"]


@pytest.mark.asyncio
async def test_status_not_modified_keeps_single_message() -> None:
    bot = _FakeBot(fail_edit="Bad Request: message is not modified")
    status = TelegramStatusMessage(bot, 4, min_edit_interval=0.05, typing_interval=5.0)
    await status.start("Analyse…")
    # « not modified » signifie que le message affiche deja ce texte : pas de renvoi.
    remaining = await status.finish("Reponse finale")
    assert remaining == []


@pytest.mark.asyncio
async def test_status_typing_loop_is_cancelled() -> None:
    bot = _FakeBot()
    status = TelegramStatusMessage(bot, 11, min_edit_interval=0.05, typing_interval=0.05)
    await status.start("Analyse…")
    await asyncio.sleep(0.12)
    assert len(bot.typing) >= 1
    await status.finish("fini")
    count = len(bot.typing)
    await asyncio.sleep(0.12)
    assert len(bot.typing) == count, "la boucle de frappe doit etre arretee"


@pytest.mark.asyncio
async def test_execute_telegram_text_pushes_status(tmp_path: Path, monkeypatch) -> None:
    state = JarvisCoreState(data_dir=tmp_path)
    state.ensure_runtime()

    seen: list[str] = []

    async def fake_run_chat_turn(text: str, **kwargs: Any):
        on_tool = kwargs.get("on_tool_call")
        on_delta = kwargs.get("on_delta")
        assert on_tool is not None and on_delta is not None
        await on_tool(type("TC", (), {"name": "read_file"})(), 1)
        await on_delta("msg_1", "bonjour")
        return type("Msg", (), {"content": "Termine."})()

    monkeypatch.setattr(state, "run_chat_turn", fake_run_chat_turn)

    async def _status(message: str) -> None:
        seen.append(message)

    reply = await execute_telegram_text(state, "lis le fichier", on_status=_status)
    assert reply == "Termine."
    assert seen == ["🔧 read_file — en cours…", "✍️ Rédaction de la réponse…"]
