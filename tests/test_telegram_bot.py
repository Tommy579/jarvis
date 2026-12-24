"""Tests pour TelegramGateway et les interactions bidirectionnelles Telegram."""

from pathlib import Path

import pytest
from jarvis_core.api.server import (
    JarvisCoreState,
    execute_telegram_command,
    execute_telegram_text,
    resolve_workspace_directory,
)
from jarvis_core.channels.telegram import TELEGRAM_SUPPORTED_COMMANDS, TelegramGateway


@pytest.mark.asyncio
async def test_telegram_gateway_permissions() -> None:
    gw = TelegramGateway(bot_token="fake_tok", allowed_chat_id=123456)

    # Non autorisé
    res_unauth = await gw.handle_text(999999, "Hello")
    assert res_unauth.authorized is False
    assert 999999 in gw.blocked_attempts

    # Autorisé
    res_auth = await gw.handle_text(123456, "Hello Jarvis")
    assert res_auth.authorized is True
    assert "Reçu" in res_auth.reply_text


@pytest.mark.asyncio
async def test_telegram_gateway_commands_and_callbacks() -> None:
    async def mock_cmd(cmd: str, arg: str) -> str:
        return f"OK {cmd} with {arg}"

    async def mock_approval(app_id: str, approved: bool) -> str:
        return f"Approbation {app_id}: {approved}"

    async def mock_alert(alert_id: str, noisy: bool) -> str:
        return f"Alerte {alert_id} noisy={noisy}"

    gw = TelegramGateway(
        bot_token="fake_tok",
        allowed_chat_id=123456,
        on_command=mock_cmd,
        on_approval=mock_approval,
        on_alert_ack=mock_alert,
    )

    # Commandes
    cmd_res = await gw.handle_text(123456, "/status details")
    assert cmd_res.authorized is True
    assert cmd_res.reply_text == "OK status with details"

    unknown_cmd = await gw.handle_text(123456, "/foobar")
    assert "Commandes disponibles" in unknown_cmd.reply_text

    # Callbacks inline
    cb_app = await gw.handle_callback(123456, "approve:req_123:yes")
    assert "Approbation req_123: True" in cb_app.reply_text

    cb_deny = await gw.handle_callback(123456, "approve:req_123:no")
    assert "Approbation req_123: False" in cb_deny.reply_text

    cb_ack = await gw.handle_callback(123456, "ack:alert_42")
    assert "Alerte alert_42 noisy=False" in cb_ack.reply_text

    cb_noisy = await gw.handle_callback(123456, "noisy:alert_42")
    assert "Alerte alert_42 noisy=True" in cb_noisy.reply_text


@pytest.mark.asyncio
async def test_telegram_gateway_voice_and_photo() -> None:
    async def mock_voice(audio_bytes: bytes) -> tuple[str, bytes | None]:
        assert len(audio_bytes) > 0
        return ("Réponse vocale", b"OGG_SIMULATED")

    async def mock_photo(img_bytes: bytes, caption: str) -> str:
        return f"Image analysée ({len(img_bytes)} bytes): {caption}"

    gw = TelegramGateway(
        bot_token="fake_tok",
        allowed_chat_id=123456,
        on_voice=mock_voice,
        on_photo=mock_photo,
    )

    v_res = await gw.handle_voice(123456, b"\x00\x01\x02\x03")
    assert v_res.authorized is True
    assert v_res.reply_text == "Réponse vocale"
    assert v_res.voice_ogg == b"OGG_SIMULATED"

    p_res = await gw.handle_photo(123456, b"\xff\xd8\xff\xe0", caption="Regarde ça")
    assert p_res.authorized is True
    assert "Regarde ça" in p_res.reply_text


def test_telegram_dispatcher_build() -> None:
    gw = TelegramGateway(
        bot_token="123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11", allowed_chat_id=123456
    )
    bot, dp = gw.build_aiogram_dispatcher()
    assert bot is not None
    assert dp is not None
    assert dp.message is not None


@pytest.mark.asyncio
async def test_telegram_gui_commands_whitelist_and_help() -> None:
    received: list[tuple[str, str]] = []

    async def mock_cmd(cmd: str, arg: str) -> str:
        received.append((cmd, arg))
        return f"OK {cmd}:{arg}"

    gw = TelegramGateway(bot_token="fake_tok", allowed_chat_id=123456, on_command=mock_cmd)
    gui_commands = [
        "/workspace",
        "/clear",
        "/new",
        "/usage",
        "/tokens",
        "/local",
        "/council",
        "/moa",
        "/auto",
        "/model",
        "/models",
        "/status",
        "/goal",
        "/goals",
        "/skills",
        "/skill",
        "/settings",
        "/config",
        "/tint",
        "/theme",
        "/help",
    ]
    for raw in gui_commands:
        res = await gw.handle_text(123456, f"{raw} test")
        assert res.authorized is True
        assert res.reply_text == f"OK {raw.lstrip('/')}:test"

    assert len(received) == len(gui_commands)

    # /help sans callback doit afficher toutes les commandes
    gw_default = TelegramGateway(bot_token="fake_tok", allowed_chat_id=123456)
    help_res = await gw_default.handle_text(123456, "/help")
    assert help_res.authorized is True
    for cmd in (
        "/workspace",
        "/clear",
        "/usage",
        "/local",
        "/council",
        "/auto",
        "/goal",
        "/skills",
        "/settings",
        "/tint",
        "/status",
        "/model",
        "/help",
    ):
        assert cmd in help_res.reply_text
    assert "goal" in TELEGRAM_SUPPORTED_COMMANDS


@pytest.mark.asyncio
async def test_telegram_execute_gui_commands(tmp_path: Path, monkeypatch) -> None:
    state = JarvisCoreState(data_dir=tmp_path)
    state.ensure_runtime()

    captured_prompts: list[str] = []

    async def fake_run_chat_turn(text: str, **kwargs):
        captured_prompts.append(text)
        return type("Msg", (), {"content": f"ECHO: {text}"})()

    monkeypatch.setattr(state, "run_chat_turn", fake_run_chat_turn)

    # /help liste toutes les commandes
    help_out = await execute_telegram_command(state, "help", "")
    for expected in (
        "/workspace",
        "/clear",
        "/usage",
        "/local",
        "/council",
        "/auto",
        "/goal",
        "/skills",
        "/settings",
        "/tint",
        "/help",
    ):
        assert expected in help_out

    # /workspace + message + reset (resolution vers ~/Documents/marges)
    fake_home = tmp_path / "home"
    marges_dir = fake_home / "Documents" / "marges"
    marges_dir.mkdir(parents=True)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))

    ws_empty = await execute_telegram_command(state, "workspace", "")
    assert "Aucun workspace" in ws_empty
    ws_missing = await execute_telegram_command(state, "workspace", "dossier_inexistant")
    assert "Dossier introuvable" in ws_missing
    ws_set = await execute_telegram_command(state, "workspace", "marges")
    assert ws_set == "Workspace actif défini sur : ~/Documents/marges"
    resolved_p, display_p = resolve_workspace_directory("marges")
    assert resolved_p == marges_dir.resolve()
    assert display_p == "~/Documents/marges"
    text_reply = await execute_telegram_text(state, "analyse ce dossier")
    assert "[Workspace actif : ~/Documents/marges]" in text_reply
    assert captured_prompts[-1] == "[Workspace actif : ~/Documents/marges]\nanalyse ce dossier"
    ws_reset = await execute_telegram_command(state, "workspace", "reset")
    assert "réinitialisé" in ws_reset

    # /local, /council, /auto (sans arg)
    initial_model = state.get_agent_model().model
    local_out = await execute_telegram_command(state, "local", "")
    assert "qwen3.5:2b" in local_out
    assert state.get_agent_model().model == "qwen3.5:2b"

    council_out = await execute_telegram_command(state, "council", "question test")
    assert state.get_agent_model().model == "gemini-3.1-pro-preview"
    assert "ECHO: question test" == council_out

    auto_out = await execute_telegram_command(state, "auto", "")
    assert initial_model in auto_out
    assert state.get_agent_model().model == initial_model

    # /clear / /new
    state.db.add_message("user", "hello")
    clear_out = await execute_telegram_command(state, "clear", "")
    assert "1 message" in clear_out
    assert state.db.list_messages() == []

    # /usage, /status, /model, /skills, /settings, /tint
    assert "Usage IA du jour" in await execute_telegram_command(state, "usage", "")
    assert "Jarvis opérationnel" in await execute_telegram_command(state, "status", "")
    assert "Configuration des modèles" in await execute_telegram_command(state, "models", "")
    assert "Skills et outils" in await execute_telegram_command(state, "skills", "")
    assert "Paramètres actuels" in await execute_telegram_command(state, "settings", "")
    tint_out = await execute_telegram_command(state, "tint", "")
    assert "Accent" in tint_out
    assert "Usage : /goal" in await execute_telegram_command(state, "goal", "")


@pytest.mark.asyncio
async def test_telegram_never_truncates_or_adds_suite_marker(tmp_path: Path) -> None:
    from types import SimpleNamespace

    from jarvis_core.agent.loop import AgentLoop
    from jarvis_core.channels.telegram import (
        MAX_TELEGRAM_REPLY_CHARS,
        split_telegram_text,
        strip_telegram_continuation_markers,
    )
    from jarvis_core.llm.base import LLMProvider
    from jarvis_core.llm.router import LLMRouter, RoleRoute
    from jarvis_core.memory.engine import MemoryEngine
    from jarvis_core.memory.storage import MemoryStorage
    from jarvis_core.memory.wiki import MarkdownWiki
    from jarvis_core.tools.registry import ToolRegistry
    from jarvis_shared.models import ModelCapabilities, Role, StreamDelta, Usage

    # 1. Le prompt systeme assemble pour Telegram ne contient aucune consigne [suite]
    wiki = MarkdownWiki(tmp_path / "wiki", auto_git=False)
    storage = MemoryStorage(tmp_path / "mem.db")
    engine = MemoryEngine(storage=storage, wiki=wiki)
    tg_context = engine.assemble_context(
        query="Explique moi en detail", history=[], channel="telegram"
    )
    tg_system_text = "\n".join(m.content for m in tg_context if m.role == Role.SYSTEM)
    assert "[suite]" not in tg_system_text.lower()
    assert "... [suite]" not in tg_system_text.lower()

    # 2. AgentLoop sur Telegram livre le texte complet (> 320 chars) et nettoie tout marqueur
    long_body = " ".join(
        f"Phrase detaillee numero {i} avec explication complete." for i in range(1, 25)
    )
    llm_raw_reply = f"{long_body}\n\n... [suite]"
    captured_messages: list[list] = []

    class _MockProvider(LLMProvider):
        name = "mock"

        async def fetch_available_models(self) -> dict[str, ModelCapabilities]:
            return {}

        async def complete(self, *args, **kwargs) -> StreamDelta:
            return StreamDelta(text=llm_raw_reply)

        async def stream(self, messages, *args, **kwargs):
            captured_messages.append(list(messages))
            yield StreamDelta(
                text=llm_raw_reply,
                usage=Usage(
                    model="mock-agent", provider="mock", tokens_in=10, tokens_out=100, cost_usd=0.0
                ),
            )

    router = LLMRouter(
        providers={"mock": _MockProvider()},
        roles={"agent": RoleRoute(role_name="agent", model="mock-agent", provider="mock")},
    )
    loop = AgentLoop(router=router, tool_registry=ToolRegistry(), memory_engine=engine)
    turn_res = await loop.run_turn("Donne tous les details", channel="telegram")

    prompt_sent = "\n".join(m.content for m in captured_messages[0] if m.role == Role.SYSTEM)
    assert "[suite]" not in prompt_sent.lower()
    assert "... [suite]" not in turn_res.text.lower()
    assert "[suite]" not in turn_res.text.lower()
    assert len(turn_res.text) > 320
    assert "Phrase detaillee numero 24 avec explication complete." in turn_res.text

    # 3. Nettoyage de tout marqueur de continuation entre crochets et decoupage > 4096 chars
    assert strip_telegram_continuation_markers("Texte utile [à suivre]") == "Texte utile"
    assert strip_telegram_continuation_markers("Texte utile... [continued]") == "Texte utile"
    assert strip_telegram_continuation_markers("Texte utile [suite...]") == "Texte utile"

    very_long_reply = "\n\n".join(
        f"Paragraphe {i} : " + ("contenu detaille sans perte " * 12) for i in range(1, 30)
    )
    assert len(very_long_reply) > MAX_TELEGRAM_REPLY_CHARS
    chunks = split_telegram_text(f"{very_long_reply} ... [suite]")
    assert len(chunks) >= 2
    assert all(len(c) <= MAX_TELEGRAM_REPLY_CHARS for c in chunks)
    joined = "\n\n".join(chunks)
    assert "... [suite]" not in joined
    assert "[suite]" not in joined
    assert "Paragraphe 1 :" in joined
    assert "Paragraphe 29 :" in joined

    # 4. execute_telegram_text et TelegramGateway + dispatcher envoient tous les morceaux complets
    state = JarvisCoreState(data_dir=tmp_path / "state_data")
    state.ensure_runtime()
    state.runtime.agent = loop
    exec_out = await execute_telegram_text(state, "Donne tous les details")
    assert "... [suite]" not in exec_out
    assert "Phrase detaillee numero 24" in exec_out

    async def _long_on_text(_text: str) -> str:
        return f"{very_long_reply} ... [suite]"

    gw = TelegramGateway(
        bot_token="123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11",
        allowed_chat_id=123456,
        on_text=_long_on_text,
    )
    gw_res = await gw.handle_text(123456, "Donne la suite")
    assert gw_res.authorized is True
    assert "... [suite]" not in gw_res.reply_text
    assert "Paragraphe 29 :" in gw_res.reply_text

    _bot, dp = gw.build_aiogram_dispatcher()
    text_handler = next(
        obs.callback for obs in dp.message.handlers if obs.callback.__name__ == "_on_text"
    )
    answered: list[str] = []

    async def _fake_answer(chunk: str, **kwargs) -> None:
        answered.append(chunk)

    fake_msg = SimpleNamespace(
        chat=SimpleNamespace(id=123456),
        from_user=SimpleNamespace(id=123456),
        text="Donne un rapport complet",
        answer=_fake_answer,
    )
    await text_handler(fake_msg)
    assert len(answered) >= 2
    assert all(len(c) <= MAX_TELEGRAM_REPLY_CHARS for c in answered)
    full_sent = "\n\n".join(answered)
    assert "... [suite]" not in full_sent
    assert "[suite]" not in full_sent
    assert "Paragraphe 1 :" in full_sent
    assert "Paragraphe 29 :" in full_sent


async def test_telegram_tiktok_catchup_callback() -> None:
    answers: list[tuple[str, bool]] = []

    async def on_catchup(key: str, accept: bool) -> str:
        answers.append((key, accept))
        return "Création lancée."

    gw = TelegramGateway(bot_token="t", allowed_chat_id=1, on_tiktok_catchup=on_catchup)
    assert (await gw.handle_callback(1, "ttk:ab12cd34:yes")).reply_text == "Création lancée."
    await gw.handle_callback(1, "ttk:ab12cd34:no")
    assert (await gw.handle_callback(2, "ttk:ab12cd34:yes")).authorized is False
    await gw.handle_callback(1, "ttk:ab12cd34:maybe")
    assert answers == [("ab12cd34", True), ("ab12cd34", False)]
