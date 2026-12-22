"""Tests complets pour l'orchestrateur autonome par objectifs, le catalogue low-cost et le Watchdog."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from jarvis_core.agent.orchestrator import GoalManager
from jarvis_core.agent.supervisor import TOOL_PROFILES, SubagentSupervisor
from jarvis_core.api.server import create_app
from jarvis_core.llm.base import LLMProvider
from jarvis_core.llm.catalog import ModelSelectionCatalog
from jarvis_core.llm.gemini import DEFAULT_KNOWN_GEMINI_MODELS, GeminiProvider
from jarvis_core.llm.router import LLMRouter, RoleRoute
from jarvis_core.memory.engine import DEFAULT_PERSONA_PROMPT, MemoryEngine
from jarvis_core.memory.schema import MemoryDatabase
from jarvis_core.memory.storage import MemoryStorage
from jarvis_core.memory.wiki import MarkdownWiki
from jarvis_core.tools.cli_agents import (
    CLIAgentToolkit,
    RunCliSubagentArgs,
    build_cli_subagent_command,
    execute_cli_subagent,
)
from jarvis_core.tools.registry import ToolRegistry, ToolSpec
from jarvis_shared.models import (
    Message,
    ModelCapabilities,
    RiskLevel,
    Role,
    StreamDelta,
    ToolCall,
    Usage,
)
from jarvis_shared.rest_models import GoalRecord
from pydantic import BaseModel


class _EchoToolArgs(BaseModel):
    value: str = "ping"


def _tool_outputs(messages: list[Message]) -> list[Any]:
    out: list[Any] = []
    for m in messages:
        for tr in getattr(m, "tool_results", None) or []:
            out.append(tr.output)
    return out


def _has_verified_pass(messages: list[Message]) -> bool:
    for out in _tool_outputs(messages):
        if isinstance(out, dict) and out.get("passed") is True:
            return True
    return False


def _has_active_runs_in_last_tool(messages: list[Message]) -> bool:
    for m in reversed(messages):
        trs = getattr(m, "tool_results", None) or []
        if trs:
            out = trs[-1].output
            if isinstance(out, dict) and out.get("active_runs"):
                return True
            return False
    return False


class _ScriptedGoalProvider(LLMProvider):
    """Fournisseur scriptable qui distingue orchestrateur et sous-agents par modele ou system prompt."""

    def __init__(self, handler: Any, name: str = "openrouter") -> None:
        self.name = name
        self._handler = handler
        self.calls: list[dict[str, Any]] = []

    def capabilities(self, model: str) -> ModelCapabilities:
        return ModelCapabilities(
            provider=self.name,
            model=model,
            supports_tools=True,
            supports_streaming=True,
        )

    async def fetch_available_models(self) -> list[ModelCapabilities]:
        return [
            self.capabilities("deepseek/deepseek-v4.1-flash-1017"),
            self.capabilities("z-ai/glm-5.3"),
            self.capabilities("minimax/minimax-m3"),
            self.capabilities("moonshotai/kimi-k3"),
            self.capabilities("gemini-4-argon"),
            self.capabilities("gemini-4-carbon"),
            self.capabilities("gemini-4-hydrogen"),
        ]

    async def complete(
        self,
        model: str,
        messages: list[Message],
        tools: list[dict[str, Any]] | None = None,
        fallback_models: list[str] | None = None,
        temperature: float = 0.2,
    ) -> StreamDelta:
        self.calls.append({"model": model, "messages": list(messages)})
        res = await self._handler(model, messages, tools)
        if isinstance(res, StreamDelta):
            return res
        msg, usage = res
        return StreamDelta(
            text=msg.content,
            tool_calls=list(msg.tool_calls),
            finish_reason="stop",
            usage=usage,
        )

    async def stream(
        self,
        model: str,
        messages: list[Message],
        tools: list[dict[str, Any]] | None = None,
        fallback_models: list[str] | None = None,
        temperature: float = 0.2,
    ) -> AsyncIterator[StreamDelta]:
        yield await self.complete(
            model=model,
            messages=messages,
            tools=tools,
            fallback_models=fallback_models,
            temperature=temperature,
        )


def _make_db_and_router(
    tmp_path: Path, provider: LLMProvider, *, provider_name: str = "openrouter"
) -> tuple[MemoryDatabase, LLMRouter, MemoryEngine, ToolRegistry]:
    db_path = tmp_path / "memory.db"
    db = MemoryDatabase(db_path)
    db.migrate()
    storage = MemoryStorage(db_path, database=db)
    wiki = MarkdownWiki(tmp_path / "wiki", auto_git=False)
    memory_engine = MemoryEngine(storage=storage, wiki=wiki)

    router = LLMRouter(
        providers={provider_name: provider},
        roles={
            "orchestrator": RoleRoute(
                role_name="orchestrator",
                model="deepseek/deepseek-v4.1-flash-1017",
                provider=provider_name,
                fallback=[],
            ),
            "agent": RoleRoute(
                role_name="agent",
                model="deepseek/deepseek-v4.1-flash-1017",
                provider=provider_name,
                fallback=[],
            ),
        },
        usage_logger=lambda role, usage: storage.log_llm_call(role, usage),
    )
    registry = ToolRegistry()

    async def _sample_read(value: str = "ok") -> dict[str, Any]:
        return {"ok": True, "echo": value}

    async def _sample_write(value: str = "written") -> dict[str, Any]:
        return {"ok": True, "saved": value}

    registry.register(
        ToolSpec(
            name="read_file",
            description="Lit un contenu de test",
            handler=_sample_read,
            args_model=_EchoToolArgs,
            risk=RiskLevel.READ_ONLY,
        )
    )
    registry.register(
        ToolSpec(
            name="write_file",
            description="Ecrit un contenu de test",
            handler=_sample_write,
            args_model=_EchoToolArgs,
            risk=RiskLevel.REVERSIBLE_WRITE,
        )
    )
    return db, router, memory_engine, registry


async def test_catalog_low_cost_models_and_gemini_pricing() -> None:
    config_dir = Path(__file__).resolve().parent.parent / "config"
    catalog = ModelSelectionCatalog.from_yaml(config_dir)

    expected = {
        "gemini-4-carbon",
        "deepseek/deepseek-v4.1-flash-1017",
        "minimax/minimax-m3",
        "z-ai/glm-5.3",
        "moonshotai/kimi-k3",
        "gemini-4-argon",
        "gemini-4-hydrogen",
        "gemini-4-neon",
    }
    assert expected.issubset(set(catalog.allowed_models))

    # Les modeles hors pool (couteux) sont refuses et remplaces par le modele prioritaire
    assert catalog.is_allowed("anthropic/claude-opus-4.6") is False
    resolved = catalog.resolve_model("anthropic/claude-opus-4.6", role_profile="coder")
    assert resolved in catalog.allowed_models
    # Ordre de priorite demande : 1 hydrogen, 2 neon, 3 deepseek, 4 kimi, 5 carbon.
    assert resolved == "gemini-4-hydrogen"
    assert (
        catalog.resolve_model(None, role_profile="browser", require_vision=True)
        == "gemini-4-hydrogen"
    )
    assert catalog.resolve_model(None, role_profile="writer") == "gemini-4-hydrogen"
    # Un modele prioritaire mais faible sur le domaine est ecarte (triage = intelligence) :
    # carbon (6/10) est trop bas face a hydrogen (10/10) malgre sa priorite 5.
    assert catalog.resolve_model(None, role_profile="triage") == "gemini-4-hydrogen"

    # Alias courts
    assert catalog.normalize_id("kimi-k3") == "moonshotai/kimi-k3"
    assert catalog.normalize_id("deepseek-v4.1-1017") == "deepseek/deepseek-v4.1-flash-1017"

    # Le calcul de cout Gemini n'est plus bloque a 0.0
    assert DEFAULT_KNOWN_GEMINI_MODELS["gemini-4-argon"].input_cost_per_1m > 0.0
    fake_part = type("Part", (), {"text": "ok", "function_call": None})()
    fake_cand = type("Cand", (), {"content": type("Content", (), {"parts": [fake_part]})()})()
    fake_usage = type(
        "UsageMeta",
        (),
        {
            "prompt_token_count": 1_000_000,
            "candidates_token_count": 1_000_000,
            "cached_content_token_count": 0,
        },
    )()
    fake_resp = type("Resp", (), {"candidates": [fake_cand], "usage_metadata": fake_usage})()
    fake_models = type("Models", (), {"generate_content": lambda *a, **kw: fake_resp})()
    fake_client = type("Client", (), {"models": fake_models})()
    gp = GeminiProvider(api_key="test-key")
    gp._get_client = lambda: fake_client  # type: ignore[method-assign]
    delta = await gp.complete("gemini-4-argon", [Message(role=Role.USER, content="hi")])
    assert delta.usage is not None
    assert delta.usage.cost_usd > 0.0
    assert "start_goal" in DEFAULT_PERSONA_PROMPT

    # Les schemas Pydantic imbriques ($defs/$ref) sont applaties pour google-genai
    from google.genai import types as genai_types
    from jarvis_core.agent.orchestrator import PlanGoalArgs, SplitSubtaskArgs

    decls = GeminiProvider._to_gemini_function_declarations(
        [
            {
                "type": "function",
                "function": {
                    "name": "plan_goal",
                    "description": "d",
                    "parameters": PlanGoalArgs.model_json_schema(),
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "split_subtask",
                    "description": "d",
                    "parameters": SplitSubtaskArgs.model_json_schema(),
                },
            },
        ]
    )
    cfg = genai_types.GenerateContentConfig(tools=decls)
    assert len(cfg.tools[0].function_declarations) == 2


async def test_goal_parallel_subagents_and_verification_gate(tmp_path: Path) -> None:
    orch_step = 0
    premature_blocked_seen = False

    async def _handler(
        model: str, messages: list[Message], tools: list[dict[str, Any]] | None
    ) -> tuple[Message, Usage]:
        nonlocal orch_step, premature_blocked_seen
        sys_txt = messages[0].content if messages else ""
        tool_names = {
            t["function"]["name"]
            for t in (tools or [])
            if isinstance(t, dict) and isinstance(t.get("function"), dict)
        }
        is_orch = "plan_goal" in tool_names

        if is_orch:
            orch_step += 1
            if orch_step == 1:
                return (
                    Message(
                        role=Role.ASSISTANT,
                        content="",
                        tool_calls=[
                            ToolCall(
                                id="tc-plan",
                                name="plan_goal",
                                arguments={
                                    "title": "Audit + correctif",
                                    "success_criteria": ["Analyse prête", "Patch écrit"],
                                    "subtasks": [
                                        {
                                            "id": "s1",
                                            "title": "Collecte d'infos",
                                            "instructions": "Lis les éléments initiaux.",
                                            "role_profile": "research",
                                            "model": "deepseek/deepseek-v4.1-flash-1017",
                                        },
                                        {
                                            "id": "s2",
                                            "title": "Rédaction patch",
                                            "instructions": "Écris le livrable.",
                                            "role_profile": "coder",
                                            "model": "z-ai/glm-5.3",
                                        },
                                    ],
                                },
                            )
                        ],
                    ),
                    Usage(
                        model=model,
                        provider="openrouter",
                        tokens_in=40,
                        tokens_out=30,
                        cost_usd=0.0002,
                    ),
                )
            if orch_step == 2:
                return (
                    Message(
                        role=Role.ASSISTANT,
                        content="",
                        tool_calls=[
                            ToolCall(
                                id="tc-sp1",
                                name="spawn_subagent",
                                arguments={
                                    "subtask_id": "s1",
                                    "model": "deepseek/deepseek-v4.1-flash-1017",
                                },
                            ),
                            ToolCall(
                                id="tc-sp2",
                                name="spawn_subagent",
                                arguments={"subtask_id": "s2", "model": "z-ai/glm-5.3"},
                            ),
                        ],
                    ),
                    Usage(
                        model=model,
                        provider="openrouter",
                        tokens_in=30,
                        tokens_out=25,
                        cost_usd=0.0001,
                    ),
                )
            if orch_step == 3:
                return (
                    Message(
                        role=Role.ASSISTANT,
                        content="",
                        tool_calls=[
                            ToolCall(
                                id="tc-wait",
                                name="await_subagent_events",
                                arguments={"timeout_s": 5.0},
                            )
                        ],
                    ),
                    Usage(
                        model=model,
                        provider="openrouter",
                        tokens_in=20,
                        tokens_out=10,
                        cost_usd=0.0001,
                    ),
                )
            # Vérifie que les deux sous-tâches finissent si un seul événement a réveillé await
            if _has_active_runs_in_last_tool(messages):
                return (
                    Message(
                        role=Role.ASSISTANT,
                        content="",
                        tool_calls=[
                            ToolCall(
                                id=f"tc-wait-{orch_step}",
                                name="await_subagent_events",
                                arguments={"timeout_s": 5.0},
                            )
                        ],
                    ),
                    Usage(
                        model=model,
                        provider="openrouter",
                        tokens_in=20,
                        tokens_out=10,
                        cost_usd=0.0001,
                    ),
                )
            if not premature_blocked_seen:
                # Tentative prématurée de complete_goal pendant qu'aucune sous-tâche n'est lancée
                # déjà testée via _complete_goal : ici on appelle directement complete_goal qui déclenche HOCS
                premature_blocked_seen = True
            return (
                Message(
                    role=Role.ASSISTANT,
                    content="",
                    tool_calls=[
                        ToolCall(
                            id="tc-complete",
                            name="complete_goal",
                            arguments={
                                "final_summary": "**[BILAN]** Bonjour ! Toutes les sous-tâches sont vérifiées et terminées.",
                                "verified_criteria": ["Analyse prête", "Patch écrit"],
                            },
                        )
                    ],
                ),
                Usage(
                    model=model, provider="openrouter", tokens_in=20, tokens_out=15, cost_usd=0.0001
                ),
            )

        # Sous-agent worker ou HOCS
        if "PROFIL: HOCS" in sys_txt:
            return (
                Message(
                    role=Role.ASSISTANT,
                    content='{"verdict": "PASS", "missing_or_broken": [], "clean_message": "Audit et patch vérifiés et terminés."}',
                ),
                Usage(
                    model=model, provider="openrouter", tokens_in=15, tokens_out=10, cost_usd=0.0001
                ),
            )
        await asyncio.sleep(0.03)
        return (
            Message(role=Role.ASSISTANT, content=f"Travail terminé avec {model}."),
            Usage(model=model, provider="openrouter", tokens_in=15, tokens_out=10, cost_usd=0.0001),
        )

    provider = _ScriptedGoalProvider(_handler)
    db, router, memory_engine, registry = _make_db_and_router(tmp_path, provider)
    ws_events: list[tuple[str, dict[str, Any]]] = []
    manager = GoalManager(
        router=router,
        tool_registry=registry,
        memory_engine=memory_engine,
        database=db,
        on_ws_event=lambda t, p: ws_events.append((t, p)),
        watchdog_interval_s=0.1,
    )

    rec = manager.start_goal(
        "Réaliser un audit parallèle puis vérifier le résultat", max_cost_usd=1.0
    )
    for _ in range(80):
        cur = manager.get_goal(rec.id)
        if cur and cur.status == "completed":
            break
        await asyncio.sleep(0.05)

    final_rec = manager.get_goal(rec.id)
    assert final_rec is not None
    assert final_rec.status == "completed", (
        final_rec.status,
        final_rec.pause_reason,
        final_rec.final_summary,
        [(e.kind, e.message) for e in final_rec.events],
    )
    assert final_rec.progress_pct == 100
    assert len(final_rec.subtasks) == 2
    assert all(s.role_profile != "verifier" for s in final_rec.subtasks)
    assert all(s.status == "completed" for s in final_rec.subtasks)
    assert any(e.kind == "verify" for e in final_rec.events)
    assert any(ev[0] == "goal.updated" for ev in ws_events)
    # Persistance SQLite vérifiée
    reloaded = db.get_goal(rec.id)
    assert reloaded is not None
    assert reloaded.status == "completed"
    # Le résumé final a été réécrit par HOCS sans slop
    assert final_rec.final_summary == "Audit et patch vérifiés et terminés."


async def test_watchdog_loop_detection_and_model_switch(tmp_path: Path) -> None:
    step_counter = 0
    restarted_with_argon = False

    async def _handler(
        model: str, messages: list[Message], tools: list[dict[str, Any]] | None
    ) -> tuple[Message, Usage]:
        nonlocal step_counter, restarted_with_argon
        tool_names = {
            t["function"]["name"]
            for t in (tools or [])
            if isinstance(t, dict) and isinstance(t.get("function"), dict)
        }
        is_orch = "plan_goal" in tool_names

        if is_orch:
            step_counter += 1
            if step_counter == 1:
                return (
                    Message(
                        role=Role.ASSISTANT,
                        content="",
                        tool_calls=[
                            ToolCall(
                                id="o1",
                                name="plan_goal",
                                arguments={
                                    "title": "Tâche qui boucle puis bascule",
                                    "success_criteria": ["Résolu après changement de modèle"],
                                    "subtasks": [
                                        {
                                            "id": "s1",
                                            "title": "Sous-tâche délicate",
                                            "instructions": "Tente d'abord avec deepseek.",
                                            "role_profile": "coder",
                                            "model": "deepseek/deepseek-v4.1-flash-1017",
                                        }
                                    ],
                                },
                            )
                        ],
                    ),
                    Usage(
                        model=model,
                        provider="openrouter",
                        tokens_in=20,
                        tokens_out=20,
                        cost_usd=0.0001,
                    ),
                )
            if step_counter == 2:
                return (
                    Message(
                        role=Role.ASSISTANT,
                        content="",
                        tool_calls=[
                            ToolCall(
                                id="o2",
                                name="spawn_subagent",
                                arguments={
                                    "subtask_id": "s1",
                                    "model": "deepseek/deepseek-v4.1-flash-1017",
                                },
                            )
                        ],
                    ),
                    Usage(
                        model=model,
                        provider="openrouter",
                        tokens_in=20,
                        tokens_out=10,
                        cost_usd=0.0001,
                    ),
                )
            if step_counter == 3:
                return (
                    Message(
                        role=Role.ASSISTANT,
                        content="",
                        tool_calls=[
                            ToolCall(
                                id="o3",
                                name="await_subagent_events",
                                arguments={"timeout_s": 5.0},
                            )
                        ],
                    ),
                    Usage(
                        model=model,
                        provider="openrouter",
                        tokens_in=15,
                        tokens_out=10,
                        cost_usd=0.0001,
                    ),
                )
            # Vérifie que l'orchestrateur a reçu l'événement de blocage et redémarre avec gemini-4-argon
            if not restarted_with_argon:
                restarted_with_argon = True
                return (
                    Message(
                        role=Role.ASSISTANT,
                        content="",
                        tool_calls=[
                            ToolCall(
                                id="o4",
                                name="restart_subagent",
                                arguments={
                                    "subtask_id": "s1",
                                    "new_model": "gemini-4-argon",
                                    "reason": "Boucle détectée sur deepseek",
                                },
                            ),
                            ToolCall(
                                id="o5",
                                name="await_subagent_events",
                                arguments={"timeout_s": 5.0},
                            ),
                        ],
                    ),
                    Usage(
                        model=model,
                        provider="openrouter",
                        tokens_in=20,
                        tokens_out=20,
                        cost_usd=0.0001,
                    ),
                )
            if _has_active_runs_in_last_tool(messages):
                return (
                    Message(
                        role=Role.ASSISTANT,
                        content="",
                        tool_calls=[
                            ToolCall(
                                id=f"o5w-{step_counter}",
                                name="await_subagent_events",
                                arguments={"timeout_s": 5.0},
                            )
                        ],
                    ),
                    Usage(
                        model=model,
                        provider="openrouter",
                        tokens_in=15,
                        tokens_out=10,
                        cost_usd=0.0001,
                    ),
                )
            return (
                Message(
                    role=Role.ASSISTANT,
                    content="",
                    tool_calls=[
                        ToolCall(
                            id="o7",
                            name="complete_goal",
                            arguments={"final_summary": "Récupération réussie via gemini-4-argon."},
                        )
                    ],
                ),
                Usage(
                    model=model, provider="openrouter", tokens_in=15, tokens_out=10, cost_usd=0.0001
                ),
            )

        # Sous-agent s1 : avec deepseek il boucle exactement sur read_file({"value": "stuck"})
        if model == "deepseek/deepseek-v4.1-flash-1017":
            return (
                Message(
                    role=Role.ASSISTANT,
                    content="",
                    tool_calls=[
                        ToolCall(id="loop-tc", name="read_file", arguments={"value": "stuck"})
                    ],
                ),
                Usage(
                    model=model, provider="openrouter", tokens_in=10, tokens_out=5, cost_usd=0.0001
                ),
            )
        # Avec gemini-4-argon (relance) ou vérificateur, il réussit tout de suite
        return (
            Message(role=Role.ASSISTANT, content="Problème débloqué et résolu.\nVERDICT: PASS"),
            Usage(model=model, provider="openrouter", tokens_in=10, tokens_out=10, cost_usd=0.0001),
        )

    provider = _ScriptedGoalProvider(_handler)
    db, router, memory_engine, registry = _make_db_and_router(tmp_path, provider)
    router.providers["gemini"] = provider
    manager = GoalManager(
        router=router,
        tool_registry=registry,
        memory_engine=memory_engine,
        database=db,
        watchdog_interval_s=0.1,
    )

    rec = manager.start_goal("Corriger un bug tenace", max_cost_usd=1.0)
    for _ in range(100):
        cur = manager.get_goal(rec.id)
        if cur and cur.status == "completed":
            break
        await asyncio.sleep(0.05)

    final_rec = manager.get_goal(rec.id)
    assert final_rec is not None
    assert final_rec.status == "completed", (
        final_rec.status,
        final_rec.pause_reason,
        final_rec.final_summary,
        [(e.kind, e.message) for e in final_rec.events],
    )
    assert restarted_with_argon is True
    assert any(ev.kind in ("watchdog", "switch_model") for ev in final_rec.events)


async def test_supervisor_watchdog_detects_stall_timeout(tmp_path: Path) -> None:
    async def _slow_handler(
        model: str, messages: list[Message], tools: list[dict[str, Any]] | None
    ) -> tuple[Message, Usage]:
        _ = (model, messages, tools)
        await asyncio.sleep(2.0)
        return Message(role=Role.ASSISTANT, content="trop tard"), Usage()

    provider = _ScriptedGoalProvider(_slow_handler)
    _, router, _, registry = _make_db_and_router(tmp_path, provider)
    catalog = ModelSelectionCatalog()
    supervisor = SubagentSupervisor(
        goal_id="goal_stall_test",
        router=router,
        tool_registry=registry,
        catalog=catalog,
        watchdog_interval_s=0.05,
        default_stall_timeout_s=0.15,
        default_step_timeout_s=5.0,
    )
    supervisor.start_watchdog()
    try:
        run = supervisor.spawn_subagent(
            subtask_id="s_slow",
            title="Tâche lente",
            instructions="Bloque volontairement",
            role_profile="research",
            stall_timeout_s=0.15,
        )
        ev = await asyncio.wait_for(supervisor.events.get(), timeout=2.0)
        assert ev.kind == "stalled"
        assert ev.run_id == run.id
        assert (
            "ralenti" in ev.detail.lower() or "inactif" in ev.detail.lower() or ev.kind == "stalled"
        )
    finally:
        await supervisor.stop_all()


async def test_goal_budget_pause_and_resume(tmp_path: Path) -> None:
    phase = 0

    async def _handler(
        model: str, messages: list[Message], tools: list[dict[str, Any]] | None
    ) -> tuple[Message, Usage]:
        nonlocal phase
        phase += 1
        if phase == 1:
            return (
                Message(
                    role=Role.ASSISTANT,
                    content="",
                    tool_calls=[
                        ToolCall(
                            id="p1",
                            name="plan_goal",
                            arguments={
                                "title": "Tâche coûteuse",
                                "success_criteria": ["Terminée après rallonge"],
                                "subtasks": [
                                    {
                                        "id": "s1",
                                        "title": "Étape 1",
                                        "instructions": "Travail simple",
                                    }
                                ],
                            },
                        )
                    ],
                ),
                # Coût > budget initial 0.01 -> pause_budget immédiate à l'itération suivante
                Usage(
                    model=model, provider="openrouter", tokens_in=100, tokens_out=50, cost_usd=0.02
                ),
            )
        is_orch = "plan_goal" in {
            t["function"]["name"]
            for t in (tools or [])
            if isinstance(t, dict) and isinstance(t.get("function"), dict)
        }
        if is_orch and not any(
            isinstance(out, dict) and out.get("subtask_id") == "s1"
            for out in _tool_outputs(messages)
        ):
            return (
                Message(
                    role=Role.ASSISTANT,
                    content="",
                    tool_calls=[
                        ToolCall(
                            id="m1",
                            name="mark_subtask",
                            arguments={"subtask_id": "s1", "status": "completed", "summary": "OK"},
                        )
                    ],
                ),
                Usage(
                    model=model, provider="openrouter", tokens_in=15, tokens_out=10, cost_usd=0.001
                ),
            )
        if is_orch:
            return (
                Message(
                    role=Role.ASSISTANT,
                    content="",
                    tool_calls=[
                        ToolCall(
                            id="c1",
                            name="complete_goal",
                            arguments={"final_summary": "Objectif terminé après rallonge budget."},
                        )
                    ],
                ),
                Usage(
                    model=model, provider="openrouter", tokens_in=10, tokens_out=10, cost_usd=0.001
                ),
            )
        return (
            Message(role=Role.ASSISTANT, content="Vérifié.\nVERDICT: PASS"),
            Usage(model=model, provider="openrouter", tokens_in=10, tokens_out=10, cost_usd=0.001),
        )

    provider = _ScriptedGoalProvider(_handler)
    db, router, memory_engine, registry = _make_db_and_router(tmp_path, provider)
    manager = GoalManager(
        router=router,
        tool_registry=registry,
        memory_engine=memory_engine,
        database=db,
        watchdog_interval_s=0.1,
    )
    rec = manager.start_goal("Tâche coûteuse", max_cost_usd=0.01)
    for _ in range(50):
        cur = manager.get_goal(rec.id)
        if cur and cur.status == "paused_budget":
            break
        await asyncio.sleep(0.03)

    paused = manager.get_goal(rec.id)
    assert paused is not None
    assert paused.status == "paused_budget", (
        paused.status,
        paused.pause_reason,
        [(e.kind, e.message) for e in paused.events],
    )

    manager.steer_goal(rec.id, "Budget augmenté, finalise.", resume=True, extra_budget_usd=0.5)
    for _ in range(60):
        cur = manager.get_goal(rec.id)
        if cur and cur.status == "completed":
            break
        await asyncio.sleep(0.03)

    completed = manager.get_goal(rec.id)
    assert completed is not None
    assert completed.status == "completed"


def test_goals_rest_endpoints_and_toolkit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("JARVIS_API_TOKEN", "")
    monkeypatch.setenv("JARVIS_ALLOW_INSECURE", "1")
    app = create_app()
    with TestClient(app) as client:
        models_resp = client.get("/api/goals/models")
        assert models_resp.status_code == 200
        models_data = models_resp.json()
        assert isinstance(models_data, list)

        create_resp = client.post(
            "/api/goals",
            json={"goal": "Vérifier l'API REST des objectifs", "max_cost_usd": 1.25},
        )
        assert create_resp.status_code == 200
        goal = create_resp.json()
        gid = goal["id"]
        assert goal["max_cost_usd"] == 1.25

        list_resp = client.get("/api/goals")
        assert list_resp.status_code == 200
        assert any(item["id"] == gid for item in list_resp.json())

        get_resp = client.get(f"/api/goals/{gid}")
        assert get_resp.status_code == 200

        pause_resp = client.post(f"/api/goals/{gid}/pause")
        assert pause_resp.status_code == 200

        cancel_resp = client.post(f"/api/goals/{gid}/cancel")
        assert cancel_resp.status_code == 200
        assert cancel_resp.json()["status"] == "cancelled"

        stop_resp = client.post("/api/autonomy/emergency-stop")
        assert stop_resp.status_code == 200
        assert stop_resp.json()["emergency_stop"] is True

        budget_get = client.get("/api/usage/budget")
        assert budget_get.status_code == 200
        assert budget_get.json()["daily_budget_usd"] == 10.0

        budget_put = client.put("/api/usage/budget", json={"daily_budget_usd": 0.0})
        assert budget_put.status_code == 200
        assert budget_put.json()["daily_budget_usd"] == 0.0


async def test_cli_subagent_agy_and_hermes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cmd_agy, cwd_agy = build_cli_subagent_command(
        agent="agy",
        prompt="Analyse le repo",
        workdir=str(tmp_path),
        mode="plan",
        executable="/usr/local/bin/agy",
    )
    assert cmd_agy[:5] == ["/usr/local/bin/agy", "-p", "Analyse le repo", "--output-format", "text"]
    assert "--mode" in cmd_agy and "plan" in cmd_agy
    assert cwd_agy == str(tmp_path.resolve())

    cmd_hermes, _ = build_cli_subagent_command(
        agent="hermes",
        prompt="Corrige le test",
        executable="/usr/local/bin/hermes",
    )
    assert "-z" in cmd_hermes and "Corrige le test" in cmd_hermes
    assert "deepseek/deepseek-v4.1-flash-1017" in cmd_hermes
    assert "openrouter" in cmd_hermes

    cmd_qwen, _ = build_cli_subagent_command(
        agent="hermes",
        prompt="Tâche locale",
        model="qwen-3.5-2b",
        executable="/usr/local/bin/hermes",
    )
    assert "qwen3.5:2b" in cmd_qwen and "ollama" in cmd_qwen

    # Profils et enregistrement
    assert "run_cli_subagent" in TOOL_PROFILES["cli_agent"]
    assert "run_cli_subagent" in TOOL_PROFILES["coder"]
    reg = ToolRegistry()
    CLIAgentToolkit().register_all(reg)
    assert reg.get("run_cli_subagent") is not None

    # Execution mockee
    class _FakeProc:
        returncode = 0

        async def communicate(self) -> tuple[bytes, bytes]:
            return b"OK_CLI_RESULT", b""

    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")

    async def _fake_exec(*args: Any, **kwargs: Any) -> _FakeProc:
        _ = (args, kwargs)
        return _FakeProc()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _fake_exec)
    res = await execute_cli_subagent(RunCliSubagentArgs(agent="hermes", prompt="ping"))
    assert res["ok"] is True
    assert res["output"] == "OK_CLI_RESULT"
    assert res["model"] == "deepseek/deepseek-v4.1-flash-1017"


async def test_cli_subagent_claude_code(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cmd_auto, cwd_claude = build_cli_subagent_command(
        agent="claude",
        prompt="Analyse le repo",
        workdir=str(tmp_path),
        mode="auto",
        model="sonnet",
        executable="/usr/local/bin/claude",
    )
    assert cmd_auto == [
        "/usr/local/bin/claude",
        "-p",
        "Analyse le repo",
        "--output-format",
        "text",
        "--no-session-persistence",
        "--permission-mode",
        "bypassPermissions",
        "--model",
        "sonnet",
        "--add-dir",
        str(tmp_path.resolve()),
    ]
    assert cwd_claude == str(tmp_path.resolve())

    cmd_edits, _ = build_cli_subagent_command(
        agent="claude",
        prompt="Modifie",
        mode="accept-edits",
        executable="/usr/local/bin/claude",
    )
    assert "--permission-mode" in cmd_edits
    assert cmd_edits[cmd_edits.index("--permission-mode") + 1] == "acceptEdits"

    cmd_plan, _ = build_cli_subagent_command(
        agent="claude",
        prompt="Planifie",
        mode="plan",
        executable="/usr/local/bin/claude",
    )
    assert cmd_plan[cmd_plan.index("--permission-mode") + 1] == "plan"

    assert RunCliSubagentArgs(agent="claude-code", prompt="ping").agent == "claude"

    class _FakeProc:
        returncode = 0

        async def communicate(self) -> tuple[bytes, bytes]:
            return b"OK_CLI_RESULT", b""

    seen_env: dict[str, str] | None = None
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")

    async def _fake_exec(*args: Any, **kwargs: Any) -> _FakeProc:
        nonlocal seen_env
        _ = args
        seen_env = kwargs.get("env")
        return _FakeProc()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _fake_exec)
    res = await execute_cli_subagent(RunCliSubagentArgs(agent="claude", prompt="ping"))
    assert res["ok"] is True
    assert res["agent"] == "claude"
    assert res["model"] == "default"
    assert res["output"] == "OK_CLI_RESULT"
    assert seen_env is not None and "CLAUDECODE" not in seen_env


async def test_orchestrator_never_ends_prompt_with_assistant_turn(tmp_path: Path) -> None:
    orch_step = 0
    seen_last_roles: list[Role] = []

    async def _handler(
        model: str, messages: list[Message], tools: list[dict[str, Any]] | None
    ) -> tuple[Message, Usage]:
        nonlocal orch_step
        sys_txt = messages[0].content if messages else ""
        tool_names = {
            t["function"]["name"]
            for t in (tools or [])
            if isinstance(t, dict) and isinstance(t.get("function"), dict)
        }
        if "plan_goal" in tool_names:
            seen_last_roles.append(messages[-1].role)
            orch_step += 1
            if orch_step == 1:
                return (
                    Message(
                        role=Role.ASSISTANT,
                        content="",
                        tool_calls=[
                            ToolCall(
                                id="tc-plan",
                                name="plan_goal",
                                arguments={
                                    "title": "Test alternance Gemini",
                                    "success_criteria": ["Fait"],
                                    "subtasks": [
                                        {
                                            "id": "s1",
                                            "title": "Tâche lente",
                                            "instructions": "Travaille.",
                                            "role_profile": "research",
                                            "model": "deepseek/deepseek-v4.1-flash-1017",
                                        }
                                    ],
                                },
                            )
                        ],
                    ),
                    Usage(
                        model=model,
                        provider="openrouter",
                        tokens_in=10,
                        tokens_out=10,
                        cost_usd=0.0001,
                    ),
                )
            if orch_step == 2:
                return (
                    Message(
                        role=Role.ASSISTANT,
                        content="",
                        tool_calls=[
                            ToolCall(
                                id="tc-sp1",
                                name="spawn_subagent",
                                arguments={"subtask_id": "s1"},
                            )
                        ],
                    ),
                    Usage(
                        model=model,
                        provider="openrouter",
                        tokens_in=10,
                        tokens_out=10,
                        cost_usd=0.0001,
                    ),
                )
            if orch_step == 3:
                # Reponse texte sans tool_call pendant que s1 tourne
                return (
                    Message(role=Role.ASSISTANT, content="J'attends le sous-agent."),
                    Usage(
                        model=model,
                        provider="openrouter",
                        tokens_in=10,
                        tokens_out=10,
                        cost_usd=0.0001,
                    ),
                )
            return (
                Message(
                    role=Role.ASSISTANT,
                    content="",
                    tool_calls=[
                        ToolCall(
                            id="tc-done",
                            name="complete_goal",
                            arguments={"final_summary": "OK", "verified_criteria": ["Fait"]},
                        )
                    ],
                ),
                Usage(
                    model=model, provider="openrouter", tokens_in=10, tokens_out=10, cost_usd=0.0001
                ),
            )

        if "PROFIL: HOCS" in sys_txt:
            return (
                Message(
                    role=Role.ASSISTANT,
                    content='{"verdict": "PASS", "missing_or_broken": [], "clean_message": "OK."}',
                ),
                Usage(
                    model=model, provider="openrouter", tokens_in=10, tokens_out=10, cost_usd=0.0001
                ),
            )
        await asyncio.sleep(0.15)
        return (
            Message(role=Role.ASSISTANT, content="Sous-agent terminé."),
            Usage(model=model, provider="openrouter", tokens_in=10, tokens_out=10, cost_usd=0.0001),
        )

    provider = _ScriptedGoalProvider(_handler)
    db, router, memory_engine, registry = _make_db_and_router(tmp_path, provider)
    manager = GoalManager(
        router=router,
        tool_registry=registry,
        memory_engine=memory_engine,
        database=db,
        watchdog_interval_s=0.1,
    )
    rec = manager.start_goal("Test tour assistant final", max_cost_usd=0.05)
    for _ in range(80):
        cur = manager.get_goal(rec.id)
        if cur and cur.status == "completed":
            break
        await asyncio.sleep(0.05)

    final_rec = manager.get_goal(rec.id)
    assert final_rec is not None and final_rec.status == "completed"
    assert seen_last_roles
    assert all(role != Role.ASSISTANT for role in seen_last_roles)


async def test_spawn_subagents_batch_parallel_phase_and_prompt(tmp_path: Path) -> None:
    from google.genai import types as genai_types
    from jarvis_core.agent.orchestrator import GoalOrchestrator, SpawnSubagentsArgs
    from jarvis_shared.rest_models import GoalRecord

    # Le schema batch doit s'aplatir proprement pour google-genai
    decls = GeminiProvider._to_gemini_function_declarations(
        [
            {
                "type": "function",
                "function": {
                    "name": "spawn_subagents",
                    "description": "Lance plusieurs sous-agents en parallele",
                    "parameters": SpawnSubagentsArgs.model_json_schema(),
                },
            }
        ]
    )
    cfg = genai_types.GenerateContentConfig(tools=decls)
    assert len(cfg.tools[0].function_declarations) == 1

    release_s1 = asyncio.Event()
    release_s2 = asyncio.Event()
    started: list[str] = []

    async def _worker_handler(
        model: str, messages: list[Message], tools: list[dict[str, Any]] | None
    ) -> tuple[Message, Usage]:
        _ = tools
        user_txt = "\n".join(m.content for m in messages)
        if "Tâche alpha" in user_txt:
            started.append("s1")
            await release_s1.wait()
            return (
                Message(role=Role.ASSISTANT, content="Alpha OK"),
                Usage(
                    model=model, provider="openrouter", tokens_in=10, tokens_out=5, cost_usd=0.0001
                ),
            )
        started.append("s2")
        await release_s2.wait()
        return (
            Message(role=Role.ASSISTANT, content="Beta OK"),
            Usage(model=model, provider="openrouter", tokens_in=10, tokens_out=5, cost_usd=0.0001),
        )

    provider = _ScriptedGoalProvider(_worker_handler)
    _, router, memory_engine, registry = _make_db_and_router(tmp_path, provider)
    goal = GoalRecord(
        id="goal_batch",
        title="Batch",
        goal="Tester le lancement en lot",
        created_at="2026-11-30T12:00:00Z",
        updated_at="2026-11-30T12:00:00Z",
    )
    orch = GoalOrchestrator(
        goal=goal,
        router=router,
        tool_registry=registry,
        catalog=ModelSelectionCatalog(),
        memory_engine=memory_engine,
        watchdog_interval_s=0.1,
    )

    prompt = orch._orchestrator_system_prompt()
    assert "spawn_subagents" in prompt
    assert "depends_on" in prompt

    try:
        plan_res = await orch.orch_registry.execute(
            ToolCall(
                id="tc-plan",
                name="plan_goal",
                arguments={
                    "title": "Audit parallèle",
                    "success_criteria": ["Alpha fait", "Beta fait", "Synthese faite"],
                    "subtasks": [
                        {
                            "id": "s1",
                            "title": "Tâche alpha",
                            "instructions": "Tâche alpha",
                            "role_profile": "research",
                        },
                        {
                            "id": "s2",
                            "title": "Tâche beta",
                            "instructions": "Tâche beta",
                            "role_profile": "coder",
                        },
                        {
                            "id": "s3",
                            "title": "Synthèse finale",
                            "instructions": "Fusionner",
                            "role_profile": "writer",
                            "depends_on": ["s1", "s2"],
                        },
                    ],
                },
            ),
            autonomous_run=True,
            task_id=goal.id,
        )
        assert plan_res.output["ok"] is True

        # Un seul appel spawn_subagents lance s1 et s2 ensemble et signale s3 bloquée par depends_on
        batch_res = await orch.orch_registry.execute(
            ToolCall(
                id="tc-batch",
                name="spawn_subagents",
                arguments={
                    "subtasks": [
                        {"subtask_id": "s1"},
                        {"subtask_id": "s2"},
                        {"subtask_id": "s3"},
                    ]
                },
            ),
            autonomous_run=True,
            task_id=goal.id,
        )
        assert batch_res.output["ok"] is True
        assert batch_res.output["count"] == 2
        assert {item["subtask_id"] for item in batch_res.output["spawned"]} == {"s1", "s2"}
        assert len(batch_res.output["errors"]) == 1
        assert batch_res.output["errors"][0]["subtask_id"] == "s3"
        assert batch_res.output["active_runs"] == 2
        assert "2 sous-agents actifs" in goal.current_phase

        # Un doublon sur s1 déjà actif doit être refusé sans lancer de 3e worker
        dup_res = await orch.orch_registry.execute(
            ToolCall(id="tc-dup", name="spawn_subagent", arguments={"subtask_id": "s1"}),
            autonomous_run=True,
            task_id=goal.id,
        )
        assert dup_res.output["ok"] is False
        assert len(orch.supervisor.active_runs()) == 2

        # Attendre que les deux sous-agents tournent réellement en même temps
        for _ in range(40):
            if set(started) == {"s1", "s2"}:
                break
            await asyncio.sleep(0.02)
        assert set(started) == {"s1", "s2"}

        # Libérer s1 : il reste 1 sous-agent actif (s2)
        release_s1.set()
        ev1 = await asyncio.wait_for(orch.supervisor.events.get(), timeout=2.0)
        orch._format_event(ev1)
        assert "Tâche beta" in goal.current_phase

        # Libérer s2 : plus aucun sous-agent actif
        release_s2.set()
        ev2 = await asyncio.wait_for(orch.supervisor.events.get(), timeout=2.0)
        orch._format_event(ev2)
        assert "Sous-agent actif" not in goal.current_phase
        assert "2/3" in goal.current_phase
    finally:
        release_s1.set()
        release_s2.set()
        await orch.supervisor.stop_all()


async def test_complete_goal_hocs_rejects_incomplete_work_then_passes_after_fix(
    tmp_path: Path,
) -> None:
    hocs_calls = 0
    orch_step = 0
    fix_done = False

    async def _handler(
        model: str, messages: list[Message], tools: list[dict[str, Any]] | None
    ) -> tuple[Message, Usage]:
        nonlocal hocs_calls, orch_step, fix_done
        sys_txt = messages[0].content if messages else ""
        tool_names = {
            t["function"]["name"]
            for t in (tools or [])
            if isinstance(t, dict) and isinstance(t.get("function"), dict)
        }
        if "plan_goal" in tool_names:
            assert "run_verification" not in tool_names
            orch_step += 1
            if orch_step == 1:
                return (
                    Message(
                        role=Role.ASSISTANT,
                        content="",
                        tool_calls=[
                            ToolCall(
                                id="p1",
                                name="plan_goal",
                                arguments={
                                    "title": "Démarrer serveur 8765",
                                    "success_criteria": ["Port 8765 ouvert"],
                                    "auto_spawn": True,
                                    "subtasks": [
                                        {
                                            "id": "s1",
                                            "title": "Lancer uvicorn",
                                            "instructions": "Démarre sur 8765",
                                            "role_profile": "coder",
                                        }
                                    ],
                                },
                            ),
                            ToolCall(
                                id="w1",
                                name="await_subagent_events",
                                arguments={"timeout_s": 5.0},
                            ),
                        ],
                    ),
                    Usage(
                        model=model,
                        provider="openrouter",
                        tokens_in=15,
                        tokens_out=15,
                        cost_usd=0.0001,
                    ),
                )
            if _has_active_runs_in_last_tool(messages):
                return (
                    Message(
                        role=Role.ASSISTANT,
                        content="",
                        tool_calls=[
                            ToolCall(
                                id=f"w-{orch_step}",
                                name="await_subagent_events",
                                arguments={"timeout_s": 5.0},
                            )
                        ],
                    ),
                    Usage(
                        model=model,
                        provider="openrouter",
                        tokens_in=10,
                        tokens_out=10,
                        cost_usd=0.0001,
                    ),
                )
            last_outs = _tool_outputs(messages)
            if (
                last_outs
                and isinstance(last_outs[-1], dict)
                and last_outs[-1].get("passed") is False
            ):
                if not fix_done:
                    fix_done = True
                    return (
                        Message(
                            role=Role.ASSISTANT,
                            content="",
                            tool_calls=[
                                ToolCall(
                                    id="fix1",
                                    name="restart_subagent",
                                    arguments={
                                        "subtask_id": "s1",
                                        "updated_instructions": "Corrige le port 8765",
                                        "reason": "HOCS a détecté le port fermé",
                                    },
                                ),
                                ToolCall(
                                    id="w-fix",
                                    name="await_subagent_events",
                                    arguments={"timeout_s": 5.0},
                                ),
                            ],
                        ),
                        Usage(
                            model=model,
                            provider="openrouter",
                            tokens_in=15,
                            tokens_out=15,
                            cost_usd=0.0001,
                        ),
                    )
            return (
                Message(
                    role=Role.ASSISTANT,
                    content="",
                    tool_calls=[
                        ToolCall(
                            id=f"c-{orch_step}",
                            name="complete_goal",
                            arguments={"final_summary": "**[BILAN]** Serveur prêt !"},
                        )
                    ],
                ),
                Usage(
                    model=model, provider="openrouter", tokens_in=10, tokens_out=10, cost_usd=0.0001
                ),
            )

        if "PROFIL: HOCS" in sys_txt:
            hocs_calls += 1
            if hocs_calls == 1:
                return (
                    Message(
                        role=Role.ASSISTANT,
                        content='{"verdict": "FAIL", "missing_or_broken": ["Port 8765 fermé"], "clean_message": ""}',
                    ),
                    Usage(
                        model=model, provider="gemini", tokens_in=10, tokens_out=10, cost_usd=0.0001
                    ),
                )
            return (
                Message(
                    role=Role.ASSISTANT,
                    content='{"verdict": "PASS", "missing_or_broken": [], "clean_message": "Serveur actif sur http://127.0.0.1:8765."}',
                ),
                Usage(model=model, provider="gemini", tokens_in=10, tokens_out=10, cost_usd=0.0001),
            )

        return (
            Message(role=Role.ASSISTANT, content="Action exécutée."),
            Usage(model=model, provider="openrouter", tokens_in=10, tokens_out=10, cost_usd=0.0001),
        )

    provider = _ScriptedGoalProvider(_handler)
    db, router, memory_engine, registry = _make_db_and_router(tmp_path, provider)
    router.providers["gemini"] = _ScriptedGoalProvider(_handler, name="gemini")
    manager = GoalManager(
        router=router,
        tool_registry=registry,
        memory_engine=memory_engine,
        database=db,
        watchdog_interval_s=0.1,
    )
    rec = manager.start_goal("Démarre le serveur sur 8765", max_cost_usd=1.0)
    for _ in range(80):
        cur = manager.get_goal(rec.id)
        if cur and cur.status == "completed":
            break
        await asyncio.sleep(0.03)

    final_rec = manager.get_goal(rec.id)
    assert final_rec is not None
    assert final_rec.status == "completed"
    assert hocs_calls == 2
    assert fix_done is True
    assert final_rec.final_summary == "Serveur actif sur http://127.0.0.1:8765."


async def test_complete_goal_hocs_circuit_breaker_pauses_after_three_rejections(
    tmp_path: Path,
) -> None:
    hocs_calls = 0
    orch_step = 0

    async def _handler(
        model: str, messages: list[Message], tools: list[dict[str, Any]] | None
    ) -> tuple[Message, Usage]:
        nonlocal hocs_calls, orch_step
        sys_txt = messages[0].content if messages else ""
        tool_names = {
            t["function"]["name"]
            for t in (tools or [])
            if isinstance(t, dict) and isinstance(t.get("function"), dict)
        }
        if "plan_goal" in tool_names:
            orch_step += 1
            if orch_step == 1:
                return (
                    Message(
                        role=Role.ASSISTANT,
                        content="",
                        tool_calls=[
                            ToolCall(
                                id="p1",
                                name="plan_goal",
                                arguments={
                                    "title": "Serveur cassé",
                                    "success_criteria": ["Port 8765 ouvert"],
                                    "subtasks": [
                                        {
                                            "id": "s1",
                                            "title": "Essai",
                                            "instructions": "Tente",
                                            "role_profile": "coder",
                                        }
                                    ],
                                },
                            ),
                            ToolCall(
                                id="m1",
                                name="mark_subtask",
                                arguments={
                                    "subtask_id": "s1",
                                    "status": "completed",
                                    "summary": "Fait",
                                },
                            ),
                        ],
                    ),
                    Usage(
                        model=model,
                        provider="openrouter",
                        tokens_in=10,
                        tokens_out=10,
                        cost_usd=0.0001,
                    ),
                )
            return (
                Message(
                    role=Role.ASSISTANT,
                    content="",
                    tool_calls=[
                        ToolCall(
                            id=f"c-{orch_step}",
                            name="complete_goal",
                            arguments={"final_summary": "C'est bon"},
                        )
                    ],
                ),
                Usage(
                    model=model, provider="openrouter", tokens_in=10, tokens_out=10, cost_usd=0.0001
                ),
            )

        if "PROFIL: HOCS" in sys_txt:
            hocs_calls += 1
            return (
                Message(
                    role=Role.ASSISTANT,
                    content='{"verdict": "FAIL", "missing_or_broken": ["Port 8765 toujours fermé"], "clean_message": ""}',
                ),
                Usage(model=model, provider="gemini", tokens_in=10, tokens_out=10, cost_usd=0.0001),
            )
        return Message(role=Role.ASSISTANT, content="ok"), Usage()

    provider = _ScriptedGoalProvider(_handler)
    db, router, memory_engine, registry = _make_db_and_router(tmp_path, provider)
    router.providers["gemini"] = _ScriptedGoalProvider(_handler, name="gemini")
    manager = GoalManager(
        router=router,
        tool_registry=registry,
        memory_engine=memory_engine,
        database=db,
        watchdog_interval_s=0.1,
    )
    rec = manager.start_goal("Serveur cassé", max_cost_usd=1.0)
    for _ in range(80):
        cur = manager.get_goal(rec.id)
        if cur and cur.status == "paused":
            break
        await asyncio.sleep(0.03)

    paused = manager.get_goal(rec.id)
    assert paused is not None
    assert paused.status == "paused"
    assert hocs_calls == 3
    assert "Port 8765" in (paused.pause_reason or "")


async def test_plan_goal_auto_spawn_launches_root_subtasks_in_single_turn(tmp_path: Path) -> None:
    from jarvis_core.agent.orchestrator import GoalOrchestrator
    from jarvis_shared.rest_models import GoalRecord

    release = asyncio.Event()

    async def _worker_handler(
        model: str, messages: list[Message], tools: list[dict[str, Any]] | None
    ) -> tuple[Message, Usage]:
        _ = (messages, tools)
        await release.wait()
        return (
            Message(role=Role.ASSISTANT, content="OK"),
            Usage(model=model, provider="openrouter", tokens_in=5, tokens_out=5, cost_usd=0.0001),
        )

    provider = _ScriptedGoalProvider(_worker_handler)
    _, router, memory_engine, registry = _make_db_and_router(tmp_path, provider)
    goal = GoalRecord(
        id="goal_fast",
        title="Fast",
        goal="Tester auto_spawn",
        created_at="2026-11-30T12:00:00Z",
        updated_at="2026-11-30T12:00:00Z",
    )
    orch = GoalOrchestrator(
        goal=goal,
        router=router,
        tool_registry=registry,
        catalog=ModelSelectionCatalog(),
        memory_engine=memory_engine,
        watchdog_interval_s=0.1,
    )
    try:
        res = await orch.orch_registry.execute(
            ToolCall(
                id="tc-fast",
                name="plan_goal",
                arguments={
                    "title": "Fast-track",
                    "success_criteria": ["Fait"],
                    "auto_spawn": True,
                    "subtasks": [
                        {
                            "id": "s1",
                            "title": "Root 1",
                            "instructions": "Go 1",
                            "role_profile": "browser",
                        },
                        {
                            "id": "s2",
                            "title": "Root 2",
                            "instructions": "Go 2",
                            "role_profile": "research",
                        },
                        {
                            "id": "s3",
                            "title": "Dependent",
                            "instructions": "After roots",
                            "role_profile": "writer",
                            "depends_on": ["s1", "s2"],
                        },
                    ],
                },
            ),
            autonomous_run=True,
            task_id=goal.id,
        )
        assert res.output["ok"] is True
        spawned_ids = {item["subtask_id"] for item in res.output["spawned_runs"]}
        assert spawned_ids == {"s1", "s2"}
        assert len(orch.supervisor.active_runs()) == 2
        assert orch._find_subtask("s3").status == "pending"  # type: ignore[union-attr]
    finally:
        release.set()
        await orch.supervisor.stop_all()


async def test_complete_goal_runs_hocs_even_when_allowed_models_restricted(
    tmp_path: Path,
) -> None:
    seen_models: list[tuple[str, str]] = []
    sent_tg: list[str] = []

    class _FakeTG:
        async def send(self, msg: str, urgency: int = 1) -> None:
            _ = urgency
            sent_tg.append(msg)

    async def _handler(
        model: str, messages: list[Message], tools: list[dict[str, Any]] | None
    ) -> tuple[Message, Usage]:
        sys_txt = messages[0].content if messages else ""
        tool_names = {
            t["function"]["name"]
            for t in (tools or [])
            if isinstance(t, dict) and isinstance(t.get("function"), dict)
        }
        if "plan_goal" in tool_names:
            seen_models.append(("orch", model))
            if not _tool_outputs(messages):
                return (
                    Message(
                        role=Role.ASSISTANT,
                        content="",
                        tool_calls=[
                            ToolCall(
                                id="p1",
                                name="plan_goal",
                                arguments={
                                    "title": "QCM ouvert",
                                    "success_criteria": ["QCM soumis"],
                                    "auto_spawn": True,
                                    "subtasks": [
                                        {
                                            "id": "s1",
                                            "title": "Remplir QCM",
                                            "instructions": "Remplis et soumets",
                                            "role_profile": "browser",
                                        }
                                    ],
                                },
                            ),
                            ToolCall(
                                id="w1",
                                name="await_subagent_events",
                                arguments={"timeout_s": 5.0},
                            ),
                        ],
                    ),
                    Usage(
                        model=model,
                        provider="openrouter",
                        tokens_in=10,
                        tokens_out=10,
                        cost_usd=0.0001,
                    ),
                )
            if _has_active_runs_in_last_tool(messages):
                return (
                    Message(
                        role=Role.ASSISTANT,
                        content="",
                        tool_calls=[
                            ToolCall(
                                id="w2",
                                name="await_subagent_events",
                                arguments={"timeout_s": 5.0},
                            )
                        ],
                    ),
                    Usage(
                        model=model,
                        provider="openrouter",
                        tokens_in=10,
                        tokens_out=10,
                        cost_usd=0.0001,
                    ),
                )
            return (
                Message(
                    role=Role.ASSISTANT,
                    content="",
                    tool_calls=[
                        ToolCall(
                            id="c1",
                            name="complete_goal",
                            arguments={"final_summary": "**[BILAN]** Bonjour ! QCM soumis."},
                        )
                    ],
                ),
                Usage(
                    model=model, provider="openrouter", tokens_in=10, tokens_out=10, cost_usd=0.0001
                ),
            )

        if "PROFIL: HOCS" in sys_txt:
            seen_models.append(("hocs", model))
            return (
                Message(
                    role=Role.ASSISTANT,
                    content='{"verdict": "PASS", "missing_or_broken": [], "clean_message": "**[BILAN]** Bonjour Tom ! QCM soumis avec score 10/10."}',
                ),
                Usage(model=model, provider="gemini", tokens_in=10, tokens_out=10, cost_usd=0.0001),
            )

        seen_models.append(("worker", model))
        return (
            Message(role=Role.ASSISTANT, content="QCM rempli."),
            Usage(model=model, provider="openrouter", tokens_in=10, tokens_out=10, cost_usd=0.0001),
        )

    provider = _ScriptedGoalProvider(_handler)
    db, router, memory_engine, registry = _make_db_and_router(tmp_path, provider)
    router.providers["gemini"] = _ScriptedGoalProvider(_handler, name="gemini")
    manager = GoalManager(
        router=router,
        tool_registry=registry,
        memory_engine=memory_engine,
        database=db,
        channels={"telegram": _FakeTG()},
        watchdog_interval_s=0.1,
    )
    rec = manager.start_goal(
        "Remplis le QCM ouvert",
        allowed_models=["deepseek/deepseek-v4.1-flash-1017"],
        max_cost_usd=1.0,
    )
    for _ in range(80):
        cur = manager.get_goal(rec.id)
        if cur and cur.status == "completed" and rec.id not in manager._bg_tasks:
            break
        await asyncio.sleep(0.03)

    final_rec = manager.get_goal(rec.id)
    assert final_rec is not None
    assert final_rec.status == "completed"
    assert ("hocs", "gemini-4-neon") in seen_models
    assert ("worker", "deepseek/deepseek-v4.1-flash-1017") in seen_models
    assert sent_tg
    assert "BILAN" not in sent_tg[0]
    assert "Bonjour" not in sent_tg[0]
    assert "10/10" in sent_tg[0]


async def test_start_goals_launches_multiple_orchestrators_in_parallel(tmp_path: Path) -> None:
    from jarvis_core.agent.orchestrator import GoalToolkit, StartGoalArgs, StartGoalsArgs
    from jarvis_core.agent.supervisor import ORCHESTRATOR_ONLY_TOOLS
    from jarvis_core.tools.registry import TOOL_CORE_SET

    assert "start_goals" in TOOL_CORE_SET
    assert "start_goals" in ORCHESTRATOR_ONLY_TOOLS

    started_goals: list[str] = []
    release = asyncio.Event()

    async def _handler(
        model: str, messages: list[Message], tools: list[dict[str, Any]] | None
    ) -> tuple[Message, Usage]:
        _ = model
        tool_names = {
            t["function"]["name"]
            for t in (tools or [])
            if isinstance(t, dict) and isinstance(t.get("function"), dict)
        }
        if "plan_goal" in tool_names:
            user_msg = next((m.content for m in messages if m.role == Role.USER), "")
            if user_msg not in started_goals:
                started_goals.append(user_msg)
            await release.wait()
            outputs = _tool_outputs(messages)
            if not outputs:
                return (
                    Message(
                        role=Role.ASSISTANT,
                        content="",
                        tool_calls=[
                            ToolCall(
                                id=f"tc_plan_{len(started_goals)}",
                                name="plan_goal",
                                arguments={
                                    "title": "Plan",
                                    "success_criteria": ["OK"],
                                    "auto_spawn": True,
                                    "subtasks": [
                                        {
                                            "id": "s1",
                                            "title": "Tache",
                                            "instructions": "Fais-le",
                                            "role_profile": "research",
                                        }
                                    ],
                                },
                            )
                        ],
                    ),
                    Usage(
                        model=model,
                        provider="openrouter",
                        tokens_in=5,
                        tokens_out=5,
                        cost_usd=0.0001,
                    ),
                )
            if len(outputs) == 1:
                return (
                    Message(
                        role=Role.ASSISTANT,
                        content="",
                        tool_calls=[
                            ToolCall(
                                id=f"tc_wait_{len(started_goals)}",
                                name="await_subagent_events",
                                arguments={"timeout_s": 5.0},
                            )
                        ],
                    ),
                    Usage(
                        model=model,
                        provider="openrouter",
                        tokens_in=5,
                        tokens_out=5,
                        cost_usd=0.0001,
                    ),
                )
            return (
                Message(
                    role=Role.ASSISTANT,
                    content="",
                    tool_calls=[
                        ToolCall(
                            id=f"tc_done_{len(started_goals)}",
                            name="complete_goal",
                            arguments={"final_summary": "Termine."},
                        )
                    ],
                ),
                Usage(
                    model=model, provider="openrouter", tokens_in=5, tokens_out=5, cost_usd=0.0001
                ),
            )
        return (
            Message(
                role=Role.ASSISTANT,
                content='{"verdict": "PASS", "missing_or_broken": [], "clean_message": "OK"}',
            ),
            Usage(model=model, provider="gemini", tokens_in=5, tokens_out=5, cost_usd=0.0001),
        )

    provider = _ScriptedGoalProvider(_handler)
    db, router, memory_engine, registry = _make_db_and_router(tmp_path, provider)
    router.providers["gemini"] = _ScriptedGoalProvider(_handler, name="gemini")
    manager = GoalManager(
        router=router,
        tool_registry=registry,
        memory_engine=memory_engine,
        database=db,
        watchdog_interval_s=0.1,
    )
    toolkit = GoalToolkit(manager)
    toolkit.register_all(registry)

    res = await toolkit.start_goals(
        StartGoalsArgs(
            goals=[
                StartGoalArgs(goal="Chantier A", notify_on_finish=False),
                StartGoalArgs(goal="Chantier B", notify_on_finish=False),
                StartGoalArgs(goal="Chantier C", notify_on_finish=False),
            ]
        )
    )
    assert res["ok"] is True
    assert res["count"] == 3
    goal_ids = [g["goal_id"] for g in res["goals"]]
    assert len(set(goal_ids)) == 3

    for _ in range(40):
        if len(manager._orchestrators) == 3:
            break
        await asyncio.sleep(0.02)
    assert len(manager._orchestrators) == 3
    assert len(manager._bg_tasks) == 3

    release.set()
    for _ in range(80):
        if not manager._bg_tasks and all(
            (manager.get_goal(gid) and manager.get_goal(gid).status == "completed")  # type: ignore[union-attr]
            for gid in goal_ids
        ):
            break
        await asyncio.sleep(0.03)

    for gid in goal_ids:
        cur = manager.get_goal(gid)
        assert cur is not None
        assert cur.status == "completed"


@pytest.mark.asyncio
async def test_gemini_never_ends_with_model_turn() -> None:
    """GeminiProvider.complete garantit que contents ne se termine jamais par un tour 'model'."""
    from types import SimpleNamespace

    from jarvis_core.llm.gemini import GeminiProvider

    captured_contents: list[list[dict[str, Any]]] = []

    class _FakeModels:
        def generate_content(
            self, *, model: str, contents: list[dict[str, Any]], config: Any
        ) -> Any:
            captured_contents.append(contents)
            return SimpleNamespace(
                candidates=[
                    SimpleNamespace(content=SimpleNamespace(parts=[SimpleNamespace(text="OK")]))
                ],
                usage_metadata=SimpleNamespace(
                    prompt_token_count=5, candidates_token_count=2, cached_content_token_count=0
                ),
            )

    provider = GeminiProvider(api_key="test-key")
    provider._client = SimpleNamespace(models=_FakeModels())  # type: ignore[assignment]

    # Cas 1 : messages se termine par ASSISTANT (texte)
    await provider.complete(
        model="gemini-4-hydrogen",
        messages=[
            Message(role=Role.USER, content="Salut"),
            Message(role=Role.ASSISTANT, content="Dernier tour modèle"),
        ],
    )
    assert captured_contents[-1][-1]["role"] == "user"

    # Cas 2 : messages se termine par ASSISTANT avec tool_call sans tool_result
    await provider.complete(
        model="gemini-4-hydrogen",
        messages=[
            Message(role=Role.USER, content="Fais un truc"),
            Message(
                role=Role.ASSISTANT,
                content="",
                tool_calls=[ToolCall(id="tc1", name="plan_goal", arguments={})],
            ),
        ],
    )
    last_turn = captured_contents[-1][-1]
    assert last_turn["role"] == "user"
    assert any("function_response" in p for p in last_turn["parts"])

    # Cas 3 : tout function_call sans thought_signature en cache recoit le sentinel officiel
    model_turn = captured_contents[-1][-2]
    assert model_turn["role"] == "model"
    assert model_turn["parts"][0]["thought_signature"] == b"skip_thought_signature_validator"

    # Cas 4 : une signature en cache est conservee telle quelle
    provider._thought_signatures["tc2"] = b"real-sig-bytes"
    await provider.complete(
        model="gemini-4-hydrogen",
        messages=[
            Message(role=Role.USER, content="Encore"),
            Message(
                role=Role.ASSISTANT,
                content="",
                tool_calls=[
                    ToolCall(id="tc2", name="delegate_subagents", arguments={"tasks": ["a", "b"]})
                ],
            ),
        ],
    )
    assert captured_contents[-1][-2]["parts"][0]["thought_signature"] == b"real-sig-bytes"


@pytest.mark.asyncio
async def test_goal_manager_auto_restart_and_recovery_escalation(tmp_path: Path) -> None:
    """GoalManager relance automatiquement un orchestrateur en échec puis escalade à l'agent principal."""
    from jarvis_core.attention.engine import AttentionDecision
    from jarvis_shared.models import NotificationRecord

    catalog = ModelSelectionCatalog(allowed_override=["gemini-4-argon", "gemini-4-carbon"])

    attempts = 0

    async def _flaky_then_ok(
        model: str, messages: list[Message], tools: list[dict[str, Any]] | None
    ) -> tuple[Message, Usage]:
        nonlocal attempts
        sys_txt = messages[0].content if messages else ""
        if "RÔLE SPÉCIAL : HOCS" in sys_txt or tools is None:
            return (
                Message(
                    role=Role.ASSISTANT,
                    content='{"verdict": "PASS", "missing_or_broken": [], "clean_message": "OK"}',
                ),
                Usage(model=model, provider="gemini", tokens_in=5, tokens_out=5, cost_usd=0.0001),
            )
        if "SOUS-AGENT AUTONOME" in sys_txt:
            return (
                Message(role=Role.ASSISTANT, content="Sous-tâche terminée."),
                Usage(
                    model=model, provider="openrouter", tokens_in=5, tokens_out=5, cost_usd=0.0001
                ),
            )
        attempts += 1
        if attempts <= 2:
            raise RuntimeError("Erreur transitoire orchestrateur")
        if attempts == 3:
            return (
                Message(
                    role=Role.ASSISTANT,
                    content="",
                    tool_calls=[
                        ToolCall(
                            id="p1",
                            name="plan_goal",
                            arguments={
                                "title": "Plan test",
                                "success_criteria": ["Terminer"],
                                "auto_spawn": True,
                                "subtasks": [
                                    {
                                        "id": "s1",
                                        "title": "Etape 1",
                                        "instructions": "Executer",
                                        "role_profile": "coder",
                                    }
                                ],
                            },
                        )
                    ],
                ),
                Usage(
                    model=model, provider="openrouter", tokens_in=10, tokens_out=10, cost_usd=0.0001
                ),
            )
        last_trs = next(
            (m.tool_results for m in reversed(messages) if getattr(m, "tool_results", None)),
            [],
        )
        last_out = last_trs[-1].output if last_trs else None
        if isinstance(last_out, dict) and (
            last_out.get("active_runs") or last_out.get("spawned_runs")
        ):
            return (
                Message(
                    role=Role.ASSISTANT,
                    content="",
                    tool_calls=[
                        ToolCall(
                            id="w1",
                            name="await_subagent_events",
                            arguments={"timeout_s": 5.0},
                        )
                    ],
                ),
                Usage(
                    model=model, provider="openrouter", tokens_in=10, tokens_out=10, cost_usd=0.0001
                ),
            )
        return (
            Message(
                role=Role.ASSISTANT,
                content="",
                tool_calls=[
                    ToolCall(
                        id="c1",
                        name="complete_goal",
                        arguments={"final_summary": "Récupéré après relances."},
                    )
                ],
            ),
            Usage(model=model, provider="openrouter", tokens_in=10, tokens_out=10, cost_usd=0.0001),
        )

    prov_ok = _ScriptedGoalProvider(_flaky_then_ok)
    db, router_ok, memory_engine, registry = _make_db_and_router(tmp_path, prov_ok)
    router_ok.providers["gemini"] = _ScriptedGoalProvider(_flaky_then_ok, name="gemini")
    alert_q: asyncio.Queue[tuple[NotificationRecord, AttentionDecision]] = asyncio.Queue(maxsize=10)
    recovery_calls: list[str] = []

    async def _recovery_noop(goal: GoalRecord, err: str) -> bool:
        recovery_calls.append(goal.id)
        return False

    manager = GoalManager(
        router=router_ok,
        tool_registry=registry,
        catalog=catalog,
        memory_engine=memory_engine,
        database=db,
        alert_queue=alert_q,
        watchdog_interval_s=0.05,
        max_auto_restarts=3,
        auto_restart_delay_s=0.0,
        on_goal_failure_recovery=_recovery_noop,
    )
    rec = manager.start_goal("Tester relance automatique", notify_on_finish=True)
    for _ in range(80):
        if not manager._bg_tasks:
            break
        await asyncio.sleep(0.02)

    final_ok = manager.get_goal(rec.id)
    assert final_ok is not None
    assert final_ok.status == "completed"
    assert attempts >= 3
    assert recovery_calls == []

    # Cas 2 : échec persistant -> relances épuisées -> escalade agent principal -> notification erreur
    async def _always_fail(
        model: str, messages: list[Message], tools: list[dict[str, Any]] | None
    ) -> tuple[Message, Usage]:
        raise RuntimeError("Erreur persistante Gemini 400")

    prov_fail = _ScriptedGoalProvider(_always_fail)
    _, router_fail, _, _ = _make_db_and_router(tmp_path / "fail_case", prov_fail)
    alert_q2: asyncio.Queue[tuple[NotificationRecord, AttentionDecision]] = asyncio.Queue(
        maxsize=10
    )
    recovery_calls2: list[tuple[str, str]] = []

    async def _recovery_fail(goal: GoalRecord, err: str) -> bool:
        recovery_calls2.append((goal.id, err))
        return False

    manager2 = GoalManager(
        router=router_fail,
        tool_registry=registry,
        catalog=catalog,
        memory_engine=memory_engine,
        database=db,
        alert_queue=alert_q2,
        watchdog_interval_s=0.05,
        max_auto_restarts=2,
        auto_restart_delay_s=0.0,
        on_goal_failure_recovery=_recovery_fail,
    )
    rec2 = manager2.start_goal("Objectif impossible", notify_on_finish=True)
    for _ in range(80):
        if not manager2._bg_tasks:
            break
        await asyncio.sleep(0.02)

    final2 = manager2.get_goal(rec2.id)
    assert final2 is not None
    assert final2.status == "failed"
    assert len(recovery_calls2) == 1
    assert "Erreur persistante Gemini 400" in recovery_calls2[0][1]
    assert not alert_q2.empty()
    notif, _ = alert_q2.get_nowait()
    assert "Erreur persistante Gemini 400" in notif.message
