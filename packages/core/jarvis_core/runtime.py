"""Construction du runtime JARVIS 2.0 : providers, routeur, outils, memoire, attention, canaux et agent."""

from __future__ import annotations

import asyncio
import logging
import os
import secrets as _secrets
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from jarvis_shared.models import (
    AgentState,
    ApprovalRequest,
    Message,
    ModelCapabilities,
    NotificationRecord,
    StreamDelta,
    UrgencyLevel,
    Usage,
)

from jarvis_core.agent.autonomous import AutonomousTaskManager
from jarvis_core.agent.heartbeat_orchestrator import HeartbeatOrchestrator
from jarvis_core.agent.loop import AgentLoop
from jarvis_core.agent.orchestrator import GoalManager, GoalToolkit
from jarvis_core.agent.venture_studio import VentureStudioManager
from jarvis_core.attention.engine import AttentionDecision, AttentionEngine
from jarvis_core.attention.presence import PresenceDetector
from jarvis_core.channels.telegram import (
    TelegramGateway,
    build_alert_keyboard,
    strip_telegram_continuation_markers,
)
from jarvis_core.integrations.revenue_oracle import RevenueOracle, RevenueOracleToolkit
from jarvis_core.integrations.spending import LedgerOnlyProvider, SpendingToolkit
from jarvis_core.llm.base import LLMProvider
from jarvis_core.llm.catalog import ModelSelectionCatalog
from jarvis_core.llm.freellm import FreeLLMProvider
from jarvis_core.llm.gemini import GeminiProvider
from jarvis_core.llm.ollama import OllamaProvider
from jarvis_core.llm.openrouter import OpenRouterProvider
from jarvis_core.llm.router import (
    DEFAULT_ROLE_ROUTES,
    LLMRouter,
    RoleRoute,
    normalize_thinking_mode,
)
from jarvis_core.mcp.client import MCPClientManager
from jarvis_core.memory.engine import MemoryEngine
from jarvis_core.memory.schema import MemoryDatabase
from jarvis_core.memory.storage import MemoryStorage
from jarvis_core.memory.wiki import MarkdownWiki
from jarvis_core.notifications.dispatcher import ChannelDispatcher
from jarvis_core.notifications.policy import PolicyStore
from jarvis_core.resources import resolve_base_root
from jarvis_core.sandbox_runner import AutoSandboxManager
from jarvis_core.security import SecretStore
from jarvis_core.skills import Skill, get_default_skills_dir, load_skills
from jarvis_core.tiktok_studio.claude_runner import ClaudeRunner
from jarvis_core.tiktok_studio.manager import TikTokStudioManager
from jarvis_core.tiktok_studio.projects import projects_root
from jarvis_core.tiktok_studio.review import VideoReviewer
from jarvis_core.tiktok_studio.store import TikTokStudioStore
from jarvis_core.tiktok_studio.toolkit import TikTokStudioToolkit
from jarvis_core.tools.approvals import ApprovalManager
from jarvis_core.tools.autonomy import AutonomyPolicy
from jarvis_core.tools.browser import BrowserToolkit
from jarvis_core.tools.cli_agents import CLIAgentToolkit
from jarvis_core.tools.desktop_a11y import DesktopA11yToolkit
from jarvis_core.tools.heartbeat import HeartbeatToolkit
from jarvis_core.tools.integrations import IntegrationToolkit
from jarvis_core.tools.notifications import NotificationToolkit
from jarvis_core.tools.registry import ToolRegistry, detect_platform
from jarvis_core.tools.standard import StandardToolkit
from jarvis_core.tools.ventures import VentureToolkit
from jarvis_core.tools.visual_artifact import VisualArtifactToolkit
from jarvis_core.vault import SecretVault, VaultToolkit

logger = logging.getLogger(__name__)


class _OfflineProvider(LLMProvider):
    """Fournisseur de repli local quand aucune cle LLM n'est configuree (mode offline)."""

    name = "offline"

    async def fetch_available_models(self) -> dict[str, ModelCapabilities]:
        return {}

    async def complete(
        self,
        model: str,
        messages: list[Message],
        tools: list[dict[str, Any]] | None = None,
        fallback_models: list[str] | None = None,
        temperature: float = 0.2,
        thinking_mode: str | None = None,
    ) -> StreamDelta:
        _ = (tools, fallback_models, temperature, thinking_mode)
        text = "Mode hors-ligne actif : configurez OPENROUTER_API_KEY ou GEMINI_API_KEY dans .env."
        tokens_in = sum(len(m.content.split()) for m in messages if m.content)
        return StreamDelta(
            text=text,
            usage=Usage(
                model=model, provider=self.name, tokens_in=tokens_in, tokens_out=14, cost_usd=0.0
            ),
        )

    async def stream(
        self,
        model: str,
        messages: list[Message],
        tools: list[dict[str, Any]] | None = None,
        fallback_models: list[str] | None = None,
        temperature: float = 0.2,
        thinking_mode: str | None = None,
    ) -> AsyncIterator[StreamDelta]:
        delta = await self.complete(
            model, messages, tools, fallback_models, temperature, thinking_mode=thinking_mode
        )
        yield delta


def _provider_is_usable(prov: LLMProvider | None) -> bool:
    """Un fournisseur compte s'il a une cle API ou un projet Vertex exploitable."""
    if prov is None:
        return False
    key = getattr(prov, "api_key", None)
    if key is None:
        return True  # repli hors-ligne : pas de cle requise
    if str(key).strip():
        return True
    return bool(getattr(prov, "vertexai", False) and getattr(prov, "project", None))


class _TelegramSender:
    def __init__(self, gateway: TelegramGateway) -> None:
        self.gateway = gateway

    async def send(self, message: str, urgency: int = 1, inline_keyboard: Any = None) -> Any:
        if not self.gateway.bot_token or self.gateway.allowed_chat_id is None:
            return {"ok": False}
        from aiogram import Bot
        from aiogram.types import BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup

        clean_message = _strip_suite_marker(message)
        bot = Bot(token=self.gateway.bot_token)
        try:
            markup = None
            if inline_keyboard:
                markup = InlineKeyboardMarkup(
                    inline_keyboard=[
                        [
                            InlineKeyboardButton(text=b["text"], callback_data=b["callback_data"])
                            for b in row
                        ]
                        for row in inline_keyboard
                    ]
                )
            safe_text = clean_message if len(clean_message) <= 4096 else clean_message[:4095] + "…"
            sent = await bot.send_message(
                chat_id=self.gateway.allowed_chat_id,
                text=safe_text,
                parse_mode=None,
                disable_notification=int(urgency) <= 1,
                reply_markup=markup,
            )
            if int(urgency) >= 3:
                try:
                    voice_bytes = await asyncio.to_thread(
                        self.gateway.synthesize_voice, clean_message
                    )
                    if voice_bytes:
                        await bot.send_voice(
                            chat_id=self.gateway.allowed_chat_id,
                            voice=BufferedInputFile(voice_bytes, filename="alerte.mp3"),
                            caption="Alerte vocale Jarvis",
                            parse_mode=None,
                        )
                except Exception:
                    pass
            return sent
        finally:
            await bot.session.close()


@dataclass
class JarvisRuntime:
    database: MemoryDatabase
    router: LLMRouter
    tool_registry: ToolRegistry
    memory_engine: MemoryEngine
    approvals: ApprovalManager
    agent: AgentLoop
    approval_queue: asyncio.Queue[ApprovalRequest]
    attention: AttentionEngine
    channels: dict[str, Any]
    alert_queue: asyncio.Queue[tuple[NotificationRecord, AttentionDecision]] = field(
        default_factory=lambda: asyncio.Queue(maxsize=64)
    )
    policy_store: PolicyStore | None = None
    dispatcher: ChannelDispatcher | None = None
    autonomy_policy: AutonomyPolicy | None = None
    task_manager: AutonomousTaskManager | None = None
    goal_catalog: ModelSelectionCatalog | None = None
    goal_manager: GoalManager | None = None
    venture_manager: VentureStudioManager | None = None
    tiktok_studio: TikTokStudioManager | None = None
    mcp_manager: MCPClientManager | None = None
    browser_toolkit: BrowserToolkit | None = None
    visual_artifact_toolkit: VisualArtifactToolkit | None = None
    secret_vault: SecretVault | None = None
    revenue_oracle: RevenueOracle | None = None
    spending_provider: LedgerOnlyProvider | None = None
    spending_toolkit: SpendingToolkit | None = None
    sandbox_manager: AutoSandboxManager | None = None
    integration_toolkit: IntegrationToolkit | None = None
    scheduler: Any = None
    action_token_secret: str = ""
    skills: list[Skill] = field(default_factory=list)
    skills_dir: Path | None = None


# Canaux qui correspondent a une surface d'affichage locale (UI web, voix de la sphere,
# notification bureau). L'AttentionEngine les nomme « sphere / toast / voice » alors que
# la file WebSocket attend « web / desktop / voice » : sans cette table de correspondance,
# toute notification de niveau 1 ou 2 est silencieusement perdue (seul le niveau 3+
# declenchait un envoi Telegram).
UI_CHANNELS = frozenset({"sphere", "sphere_alert", "toast", "web", "desktop", "voice"})


def _strip_suite_marker(text: str) -> str:
    return strip_telegram_continuation_markers(text)


def _format_alert_telegram_message(notif: NotificationRecord, decision: AttentionDecision) -> str:
    """Formate une alerte Telegram minimale sans emoji ni troncature [suite]."""
    reason = _strip_suite_marker((decision.reason or notif.reason or "").strip())
    msg = _strip_suite_marker((notif.message or "").strip())
    if reason and msg and reason.lower() not in msg.lower():
        return f"Alerte : {reason}\n{msg}"
    detail = msg or reason or "Alerte JARVIS"
    return detail if detail.lower().startswith("alerte") else f"Alerte : {detail}"


def build_notification_dispatcher(
    senders: dict[str, Any],
    alert_queue: asyncio.Queue[tuple[NotificationRecord, AttentionDecision]],
    schedule_send: Callable[..., None],
) -> Callable[[NotificationRecord, AttentionDecision], None]:
    """Construit la fonction de distribution : envoie sur les canaux reels et pousse a l'UI."""

    def _dispatch(notif: NotificationRecord, decision: AttentionDecision) -> None:
        urgency_val = int(notif.urgency)
        is_alert = urgency_val >= 3
        alert_text = _format_alert_telegram_message(notif, decision) if is_alert else ""
        alert_kb = build_alert_keyboard(notif.dedup_key or notif.id) if is_alert else None
        telegram_sent = False

        for channel in decision.channels:
            sender = senders.get(channel)
            if sender is None:
                continue
            if is_alert and channel in ("telegram", "telegram_silent"):
                telegram_sent = True
                schedule_send(sender, alert_text, urgency_val, inline_keyboard=alert_kb)
            else:
                schedule_send(sender, notif.message, urgency_val)

        if is_alert and not telegram_sent:
            tg_sender = senders.get("telegram")
            if tg_sender is not None:
                schedule_send(tg_sender, alert_text, urgency_val, inline_keyboard=alert_kb)

        if is_alert or any(ch in UI_CHANNELS for ch in decision.channels):
            if alert_queue.full():
                try:
                    alert_queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                alert_queue.put_nowait((notif, decision))
            except asyncio.QueueFull:
                pass

    return _dispatch


def _load_roles(config_dir: Path) -> dict[str, RoleRoute]:
    models_file = config_dir / "models.yaml"
    if not models_file.exists():
        return DEFAULT_ROLE_ROUTES
    raw = yaml.safe_load(models_file.read_text(encoding="utf-8")) or {}
    default_provider = str(raw.get("defaults", {}).get("provider", "openrouter"))
    roles: dict[str, RoleRoute] = {}
    for name, cfg in (raw.get("roles") or {}).items():
        if not isinstance(cfg, dict):
            continue
        roles[str(name)] = RoleRoute(
            role_name=str(name),
            model=str(cfg.get("model", "")),
            provider=str(cfg.get("provider", default_provider)),
            fallback=[str(f) for f in cfg.get("fallback", [])],
            thinking_mode=normalize_thinking_mode(cfg.get("thinking_mode") or cfg.get("reasoning")),
        )
    return roles or DEFAULT_ROLE_ROUTES


def _load_latency_config(config_dir: Path) -> tuple[str | None, str | None]:
    """Lit la section `latency` de models.yaml : modele rapide pour les tours simples."""
    models_file = config_dir / "models.yaml"
    if not models_file.exists():
        return None, None
    try:
        raw = yaml.safe_load(models_file.read_text(encoding="utf-8")) or {}
    except Exception:
        return None, None
    latency = raw.get("latency")
    if not isinstance(latency, dict):
        return None, None
    if str(latency.get("fast_chat_enabled", "true")).lower() in {"false", "0", "no", "off"}:
        return None, None
    model = latency.get("fast_chat_model")
    provider = latency.get("fast_chat_provider")
    return (str(model) if model else None, str(provider) if provider else None)


def _build_channels(store: SecretStore, database: MemoryDatabase | None = None) -> dict[str, Any]:
    senders: dict[str, Any] = {}
    tg_token = store.get_secret("TELEGRAM_BOT_TOKEN")
    tg_chat = store.get_secret("TELEGRAM_ALLOWED_CHAT_ID")
    if tg_token and tg_chat:
        tg_sender = _TelegramSender(TelegramGateway(bot_token=tg_token, allowed_chat_id=tg_chat))
        senders["telegram"] = tg_sender
        senders["telegram_silent"] = tg_sender

    return senders


def _parse_hour(raw: str, default: int) -> int:
    try:
        part = raw.split(":", 1)[0].strip()
        val = int(part)
        if 0 <= val <= 23:
            return val
    except (ValueError, AttributeError):
        pass
    return default


def build_runtime(
    data_dir: Path,
    config_dir: Path,
    secrets: SecretStore | None = None,
    on_state_change: Callable[[AgentState], Any] | None = None,
    on_sentence_ready: Callable[[str], Any] | None = None,
    *,
    database: MemoryDatabase | None = None,
    providers: dict[str, LLMProvider] | None = None,
    channels: dict[str, Any] | None = None,
    allow_offline: bool = False,
    on_ws_event: Callable[[str, dict[str, Any]], Any] | None = None,
    skills_dir: Path | None = None,
) -> JarvisRuntime:
    from dotenv import load_dotenv

    if not os.environ.get("PYTEST_CURRENT_TEST"):
        load_dotenv(override=False)
    store = secrets or SecretStore()
    active_providers: dict[str, LLMProvider] = dict(providers) if providers is not None else {}
    if not active_providers:
        or_key = store.get_secret("OPENROUTER_API_KEY")
        if or_key:
            active_providers["openrouter"] = OpenRouterProvider(api_key=or_key)
        gem_key = store.get_secret("GEMINI_API_KEY")
        use_vertex = os.getenv("GOOGLE_GENAI_USE_VERTEXAI", "false").lower() in ("true", "1", "yes")
        # Vertex sans projet configure ne peut rien appeler : le considerer comme absent
        # evite de masquer le mode hors-ligne (et le repli local des proposants).
        if use_vertex and not store.get_secret("GOOGLE_CLOUD_PROJECT"):
            use_vertex = False
        if gem_key or use_vertex:
            active_providers["gemini"] = GeminiProvider(api_key=gem_key or "")
        ollama_url = store.get_secret("OLLAMA_BASE_URL")
        if ollama_url:
            active_providers["ollama"] = OllamaProvider(base_url=ollama_url)
        free_key = store.get_secret("FREELLM_API_KEY")
        if free_key:
            active_providers["freellm"] = FreeLLMProvider(api_key=free_key)
    if allow_offline and not any(_provider_is_usable(p) for p in active_providers.values()):
        # Aucun fournisseur reellement utilisable : on bascule sur le repli hors-ligne
        # plutot que de laisser le routeur echouer a chaque tour de parole.
        offline = _OfflineProvider()
        active_providers.setdefault("openrouter", offline)
        active_providers.setdefault("gemini", offline)
    if not active_providers:
        raise RuntimeError("Aucune clé LLM configurée (OPENROUTER_API_KEY ou GEMINI_API_KEY).")
    if providers is None and "ollama" not in active_providers:
        active_providers["ollama"] = OllamaProvider()

    db = database or MemoryDatabase(data_dir / "jarvis.db")
    storage = MemoryStorage(data_dir / "jarvis.db", database=db)
    wiki = MarkdownWiki(data_dir / "wiki", auto_git=False)
    policy_store = PolicyStore(db, wiki_dir=wiki.root_dir if wiki else None)
    policy = policy_store.get()

    raw_budget = db.get_setting("daily_budget_usd")
    daily_budget = float(raw_budget) if raw_budget is not None else 10.0
    router = LLMRouter(
        providers=active_providers,
        roles=_load_roles(config_dir),
        daily_budget_usd=daily_budget,
        usage_logger=lambda role, usage: storage.log_llm_call(role, usage),
        daily_spend_getter=storage.get_today_spend_usd,
        daily_provider_spend_getter=storage.get_today_spend_usd,
    )

    senders = _build_channels(store, database=db)
    if channels:
        senders.update(channels)

    action_token_secret = (
        store.get_secret("ACTION_TOKEN_SECRET") or ""
    ).strip() or _secrets.token_urlsafe(32)
    dispatcher = ChannelDispatcher(
        db=db,
        secret_store=store,
        public_base_url=store.get_secret("PUBLIC_WEBHOOK_BASE_URL"),
        telegram_sender=senders.get("telegram"),
        action_token_secret=action_token_secret,
    )

    approval_queue: asyncio.Queue[ApprovalRequest] = asyncio.Queue()

    def _on_request(req: ApprovalRequest) -> None:
        db.create_approval(
            tool_name=req.tool_name,
            description=req.description,
            args=req.arguments,
            risk=int(req.risk),
            expires_at=req.expires_at,
            approval_id=req.id,
            task_id=req.task_id,
            target=req.target,
            artifact_ref=req.artifact_ref,
            review_score=req.review_score,
            reversible=req.reversible,
        )
        approval_queue.put_nowait(req)
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(dispatcher.request_approval(req, policy_store.get()))
        except RuntimeError:
            pass

    autonomy_policy = AutonomyPolicy.load_from_db(db)
    autonomy_policy.stop_flag_path = data_dir / "STOP.flag"

    def _record_db_audit(entry: dict[str, Any]) -> None:
        args = entry.get("arguments") or {}
        target = str(
            args.get("url") or args.get("ref") or args.get("command") or args.get("file_path") or ""
        )
        db.record_autonomy_audit(
            tool_name=str(entry.get("name", "")),
            risk=int(entry.get("risk", 0)),
            status=str(entry.get("status", "")),
            target=target,
            summary=str(args)[:400],
            task_id=entry.get("task_id"),
            error=entry.get("error"),
        )

    secret_vault = SecretVault(store, database=db)
    revenue_oracle = RevenueOracle(store, secret_vault=secret_vault, database=db)
    sandbox_manager = AutoSandboxManager(
        missions_root=data_dir / "missions",
        project_root=resolve_base_root(),
    )

    approvals = ApprovalManager(
        ttl_seconds=float(policy.approval_ttl_seconds),
        voice_pin=store.get_secret("JARVIS_VOICE_PIN") or None,
        on_approval_requested=_on_request,
    )
    registry = ToolRegistry(
        approval_manager=approvals,
        current_platform=detect_platform(),
        autonomy_policy=autonomy_policy,
        audit_recorder=_record_db_audit,
        secret_vault=secret_vault,
    )
    standard_toolkit = StandardToolkit(database=db, autonomy_policy=autonomy_policy)
    standard_toolkit.register_all(registry)
    NotificationToolkit(database=db, policy_store=policy_store).register_all(registry)
    integration_toolkit = IntegrationToolkit(
        secret_vault=secret_vault,
        secret_store=store,
        revenue_oracle=revenue_oracle,
        sandbox_manager=sandbox_manager,
    )
    integration_toolkit.register_all(registry)
    DesktopA11yToolkit().register_all(registry)
    CLIAgentToolkit().register_all(registry)
    for spec in VaultToolkit(secret_vault).tool_specs():
        registry.register(spec)
    for spec in RevenueOracleToolkit(revenue_oracle).tool_specs():
        registry.register(spec)
    visual_artifact_toolkit = VisualArtifactToolkit(on_ws_event=on_ws_event)
    visual_artifact_toolkit.register_all(registry)

    mcp_manager = MCPClientManager(registry)
    mcp_manager.load_from_yaml(config_dir / "mcp.yaml")

    # Le serveur MCP Playwright et les outils browser_* pilotent le meme port CDP : on
    # n'active qu'une seule implementation a la fois (sinon deux jeux d'outils concurrents
    # sur les memes onglets et un prompt inutilement double).
    playwright_mcp = mcp_manager.servers.get("playwright")
    browser_toolkit: BrowserToolkit | None = None
    if playwright_mcp is not None and playwright_mcp.enabled:
        logger.warning(
            "Serveur MCP 'playwright' active : outils browser_* integres non enregistres "
            "(une seule implementation du controle navigateur a la fois)."
        )
    else:
        browser_toolkit = BrowserToolkit(autonomy_policy=autonomy_policy, data_dir=data_dir)
        browser_toolkit.register_all(registry)

    alert_queue: asyncio.Queue[tuple[NotificationRecord, AttentionDecision]] = asyncio.Queue(
        maxsize=64
    )

    def _schedule_send(
        sender: Any,
        text: str,
        urgency: int,
        inline_keyboard: Any = None,
    ) -> None:
        try:
            loop = asyncio.get_running_loop()
            if inline_keyboard is not None and isinstance(sender, _TelegramSender):
                coro = sender.send(text, urgency=urgency, inline_keyboard=inline_keyboard)
            else:
                coro = sender.send(text, urgency=urgency)
            loop.create_task(coro)
        except RuntimeError:
            pass

    dispatch_notification = build_notification_dispatcher(senders, alert_queue, _schedule_send)

    q_start_h = _parse_hour(policy.quiet_start, 23)
    q_end_h = _parse_hour(policy.quiet_end, 8)
    attention = AttentionEngine(
        presence=PresenceDetector(quiet_start_hour=q_start_h, quiet_end_hour=q_end_h),
        storage=db,
        router=router,
        on_dispatch=dispatch_notification,
        policy_store=policy_store,
    )

    from .memory.engine import DEFAULT_PERSONA_PROMPT

    persona_file = config_dir / "persona.md"
    persona_prompt = DEFAULT_PERSONA_PROMPT
    if persona_file.is_file():
        try:
            custom_persona = persona_file.read_text(encoding="utf-8").strip()
            if custom_persona:
                persona_prompt = f"{custom_persona}\n\n{DEFAULT_PERSONA_PROMPT}"
        except OSError:
            pass

    memory_engine = MemoryEngine(
        storage=storage,
        wiki=wiki,
        persona_prompt=persona_prompt,
    )
    standard_toolkit.memory_engine = memory_engine
    task_manager = AutonomousTaskManager(
        router=router,
        tool_registry=registry,
        memory_engine=memory_engine,
        database=db,
        policy=autonomy_policy,
        channels=senders,
        alert_queue=alert_queue,
    )

    goal_catalog = ModelSelectionCatalog.from_yaml(config_dir)
    goal_manager = GoalManager(
        router=router,
        tool_registry=registry,
        catalog=goal_catalog,
        memory_engine=memory_engine,
        database=db,
        policy=autonomy_policy,
        channels=senders,
        alert_queue=alert_queue,
        on_ws_event=on_ws_event,
        secret_vault=secret_vault,
        revenue_oracle=revenue_oracle,
        strict_handoff=True,
    )
    integration_toolkit.bind_goal_manager(goal_manager)
    GoalToolkit(goal_manager).register_all(registry)

    def _notify_pending_spend(entry: dict[str, Any]) -> None:
        ref = str(entry.get("reference") or "")
        amt = float(entry.get("amount_eur") or 0.0)
        merch = str(entry.get("merchant") or "")
        purp = str(entry.get("purpose") or "")
        gid = str(entry.get("goal_id") or "")
        msg = (
            f"Dépense en attente de paiement par Tom ({amt:.2f} EUR chez {merch})\n"
            f"Objet : {purp}\nRéférence : {ref} | Objectif : {gid}"
        )
        tg = senders.get("telegram")
        if tg is not None:
            _schedule_send(tg, msg, int(UrgencyLevel.IMPORTANT))
        notif = NotificationRecord(
            channel="web",
            urgency=UrgencyLevel.IMPORTANT,
            message=msg,
            reason="spending:pending",
        )
        dec = AttentionDecision(
            urgency=UrgencyLevel.IMPORTANT,
            channels=["web", "desktop"],
            message=msg,
            reason="spending:pending",
            dedup_key=f"spend:{ref}",
        )
        if alert_queue.full():
            try:
                alert_queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            alert_queue.put_nowait((notif, dec))
        except asyncio.QueueFull:
            pass

    spending_provider = LedgerOnlyProvider(database=db)
    spending_toolkit = SpendingToolkit(
        spending_provider,
        autonomy_policy=autonomy_policy,
        on_spend_recorded=goal_manager.persist_goal_scope,
        on_pending_created=_notify_pending_spend,
        approval_manager=approvals,
    )
    integration_toolkit.bind_spending_and_browser(
        spending_toolkit=spending_toolkit,
        browser_toolkit=browser_toolkit,
    )
    for spec in spending_toolkit.tool_specs():
        registry.register(spec)
    heartbeat_orchestrator = HeartbeatOrchestrator(goal_manager=goal_manager)
    HeartbeatToolkit(orchestrator=heartbeat_orchestrator).register_all(registry)

    def _notify_tiktok(message: str, *, dedup_key: str, buttons: Any = None) -> None:
        tg = senders.get("telegram")
        if tg is not None:
            _schedule_send(tg, message, int(UrgencyLevel.IMPORTANT), buttons)
        fields: dict[str, Any] = {
            "urgency": UrgencyLevel.IMPORTANT,
            "message": message,
            "reason": "tiktok:studio",
        }
        notif = NotificationRecord(channel="web", **fields)
        dec = AttentionDecision(channels=["web", "desktop"], dedup_key=dedup_key, **fields)
        if alert_queue.full():
            try:
                alert_queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        alert_queue.put_nowait((notif, dec))

    tiktok_studio = TikTokStudioManager(
        store=TikTokStudioStore(db),
        root=projects_root(),
        data_dir=data_dir,
        runner=ClaudeRunner(),
        reviewer=VideoReviewer(lambda: router.providers.get("gemini")),
        notify=_notify_tiktok,
        is_emergency_stopped=lambda: autonomy_policy.emergency_stop,
        timezone=policy.timezone or "Europe/Paris",
    )

    TikTokStudioToolkit(tiktok_studio).register_all(registry)

    MAIN_AGENT_EXCLUDED_TOOLS = {"write_file", "edit_file", "run_command"}
    fast_chat_model, fast_chat_provider = _load_latency_config(config_dir)
    agent = AgentLoop(
        router=router,
        tool_registry=registry,
        memory_engine=memory_engine,
        excluded_tools=MAIN_AGENT_EXCLUDED_TOOLS,
        on_state_change=on_state_change,
        on_sentence_ready=on_sentence_ready,
        fast_chat_model=fast_chat_model,
        fast_chat_provider=fast_chat_provider,
        model_catalog=goal_catalog,
        on_ws_event=on_ws_event,
        alert_queue=alert_queue,
    )

    async def _recover_failed_goal(failed_goal: Any, error_text: str) -> bool:
        prompt = (
            "[RÉCUPÉRATION AUTOMATIQUE D'OBJECTIF EN ÉCHEC]\n"
            f"L'orchestrateur de l'objectif `{failed_goal.id}` (« {failed_goal.title} ») a échoué "
            f"malgré {goal_manager.max_auto_restarts} relances automatiques.\n"
            f"Erreur rencontrée : {error_text}\n\n"
            "Analyse la cause de l'erreur (inspecte l'état avec `get_goal_status` si besoin) et essaie de la résoudre :\n"
            "- Si c'est une erreur de modèle ou de contexte, relance l'objectif via `resume_goal` ou ajuste ce qui bloqué.\n"
            "- Si tu n'arrives vraiment pas à résoudre l'erreur, explique brièvement pourquoi."
        )
        try:
            await agent.run_turn(
                prompt,
                channel="system",
                autonomous_run=True,
                task_id=failed_goal.id,
                max_iterations_override=8,
                skip_memory_write=True,
            )
        except Exception:
            return False
        latest = goal_manager.get_goal(failed_goal.id)
        return bool(
            latest is not None
            and (latest.status != "failed" or failed_goal.id in goal_manager._bg_tasks)
        )

    goal_manager.on_goal_failure_recovery = _recover_failed_goal
    venture_manager = VentureStudioManager(
        database=db,
        goal_manager=goal_manager,
        router=router,
        revenue_oracle=revenue_oracle,
        spending_provider=spending_provider,
        secret_vault=secret_vault,
        secret_store=store,
        integration_toolkit=integration_toolkit,
        autonomy_policy=autonomy_policy,
        sandbox_manager=sandbox_manager,
        approvals=approvals,
        on_ws_event=on_ws_event,
    )

    VentureToolkit(venture_manager).register_all(registry)

    def _on_goal_persisted_for_ceo(goal: Any, prev_status: str | None, prev_rev: float) -> None:
        if goal.status != prev_status and goal.status in (
            "completed",
            "failed",
            "abandoned",
            "cancelled",
        ):
            venture_manager.notify_goal_event(goal.id, f"goal_{goal.status}")
        if goal.revenue_oracle is not None:
            new_rev = float(getattr(goal.revenue_oracle, "last_observed_eur", 0.0) or 0.0)
            if new_rev > prev_rev:
                venture_manager.notify_revenue_event(goal.id, new_rev - prev_rev)

    goal_manager.on_goal_persisted = _on_goal_persisted_for_ceo
    venture_manager.auto_resume_on_boot(start_loop=False)
    resolved_skills_dir = skills_dir or get_default_skills_dir()
    try:
        loaded_skills = load_skills(resolved_skills_dir)
    except Exception as exc:
        logger.warning("Impossible de charger les skills depuis %s : %s", resolved_skills_dir, exc)
        loaded_skills = []

    return JarvisRuntime(
        database=db,
        router=router,
        tool_registry=registry,
        memory_engine=memory_engine,
        approvals=approvals,
        agent=agent,
        approval_queue=approval_queue,
        attention=attention,
        channels=senders,
        alert_queue=alert_queue,
        policy_store=policy_store,
        dispatcher=dispatcher,
        autonomy_policy=autonomy_policy,
        task_manager=task_manager,
        goal_catalog=goal_catalog,
        goal_manager=goal_manager,
        venture_manager=venture_manager,
        tiktok_studio=tiktok_studio,
        mcp_manager=mcp_manager,
        browser_toolkit=browser_toolkit,
        visual_artifact_toolkit=visual_artifact_toolkit,
        secret_vault=secret_vault,
        revenue_oracle=revenue_oracle,
        spending_provider=spending_provider,
        spending_toolkit=spending_toolkit,
        sandbox_manager=sandbox_manager,
        integration_toolkit=integration_toolkit,
        action_token_secret=action_token_secret,
        skills=loaded_skills,
        skills_dir=resolved_skills_dir,
    )
