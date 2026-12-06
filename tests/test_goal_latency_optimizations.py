"""Tests d'optimisation de latence pour le mode Objectif (Watchdog, HOCS, streaming, 429)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from jarvis_core.agent.loop import AgentLoop
from jarvis_core.agent.orchestrator import GoalManager, GoalOrchestrator, SpawnSubagentArgs
from jarvis_core.agent.supervisor import SubagentSupervisor
from jarvis_core.llm.base import LLMProvider, RateLimitError
from jarvis_core.llm.catalog import ModelSelectionCatalog
from jarvis_core.llm.router import LLMRouter, RoleRoute
from jarvis_core.tools.registry import ToolRegistry, ToolSpec
from jarvis_shared.models import (
    Message,
    ModelCapabilities,
    Role,
    StreamDelta,
    ToolCall,
    Usage,
)
from pydantic import BaseModel


class _DummyArgs(BaseModel):
    q: str = "x"


class _SlowHeartbeatRouter:
    def __init__(self, chunk_delay: float = 0.05, total_chunks: int = 3) -> None:
        self.chunk_delay = chunk_delay
        self.total_chunks = total_chunks

    async def stream(self, **kwargs: Any) -> AsyncIterator[StreamDelta]:
        _ = kwargs
        for idx in range(self.total_chunks):
            await asyncio.sleep(self.chunk_delay)
            yield StreamDelta(text=f"part-{idx} ")
        yield StreamDelta(
            text="",
            usage=Usage(model="gemini-4-argon", provider="gemini", tokens_in=10, tokens_out=5),
        )


class _HocsLoopRouter:
    def __init__(self) -> None:
        self.calls: list[list[dict[str, Any]] | None] = []

    async def stream(self, **kwargs: Any) -> AsyncIterator[StreamDelta]:
        tools = kwargs.get("tools")
        self.calls.append(tools)
        if len(self.calls) == 1:
            yield StreamDelta(
                tool_calls=[ToolCall(id="tc-1", name="noop_read", arguments={"q": "check"})],
                usage=Usage(model="gemini-4-neon", provider="gemini", tokens_in=10, tokens_out=5),
            )
            return
        # Sur la derniere iteration (2/2), tools doit etre vide et le verdict JSON retourne.
        yield StreamDelta(
            text='```json\n{"verdict": "PASS", "missing_or_broken": [], "clean_message": "Tout est verifie."}\n```',
            usage=Usage(model="gemini-4-neon", provider="gemini", tokens_in=15, tokens_out=20),
        )


class _RateLimitProvider(LLMProvider):
    def __init__(self, name: str, *, fail_429_models: set[str] | None = None) -> None:
        self.name = name
        self.fail_429_models = fail_429_models or set()
        self.calls: list[str] = []

    async def fetch_available_models(self) -> dict[str, ModelCapabilities]:
        return {}

    async def complete(
        self,
        model: str,
        messages: list[Message],
        tools: list[dict[str, Any]] | None = None,
        fallback_models: list[str] | None = None,
        temperature: float = 0.2,
    ) -> StreamDelta:
        _ = (messages, tools, fallback_models, temperature)
        self.calls.append(model)
        if model in self.fail_429_models:
            raise RateLimitError("429 RESOURCE_EXHAUSTED")
        return StreamDelta(
            text=f"ok:{self.name}:{model}",
            usage=Usage(model=model, provider=self.name, tokens_in=5, tokens_out=3),
        )

    async def stream(
        self,
        model: str,
        messages: list[Message],
        tools: list[dict[str, Any]] | None = None,
        fallback_models: list[str] | None = None,
        temperature: float = 0.2,
    ) -> AsyncIterator[StreamDelta]:
        yield await self.complete(model, messages, tools=tools, fallback_models=fallback_models)


def test_supervisor_and_orchestrator_use_relaxed_default_timeouts() -> None:
    router = LLMRouter(providers={"gemini": _RateLimitProvider("gemini")})
    sup = SubagentSupervisor(
        goal_id="g1",
        router=router,
        tool_registry=ToolRegistry(),
        catalog=ModelSelectionCatalog(),
    )
    assert sup.default_step_timeout_s == 120.0
    assert sup.default_stall_timeout_s == 140.0

    mgr = GoalManager(
        router=router,
        tool_registry=ToolRegistry(),
        catalog=ModelSelectionCatalog(),
    )
    assert mgr.default_step_timeout_s == 120.0
    assert mgr.default_stall_timeout_s == 140.0
    assert GoalOrchestrator.__init__.__defaults__ is not None
    assert SpawnSubagentArgs(subtask_id="t1").stall_timeout_s is None


async def test_agent_loop_refreshes_heartbeat_during_streaming(monkeypatch: Any) -> None:
    monkeypatch.setattr(AgentLoop, "STREAM_HEARTBEAT_INTERVAL_S", 0.005)

    beats: list[dict[str, Any]] = []
    loop = AgentLoop(router=_SlowHeartbeatRouter(chunk_delay=0.01, total_chunks=3), tool_registry=ToolRegistry())
    res = await loop.run_turn(
        user_input="Test heartbeat",
        channel="subagent",
        on_heartbeat=lambda info: beats.append(dict(info)),
        supervised_subagent=True,
    )
    assert "part-0" in res.text
    phases = [b.get("phase") for b in beats]
    assert "llm_start" in phases
    assert "llm_stream" in phases


async def test_hocs_final_iteration_strips_tools_and_forces_verdict() -> None:
    reg = ToolRegistry()

    async def _noop(args: _DummyArgs) -> dict[str, Any]:
        return {"ok": True, "q": args.q}

    reg.register(
        ToolSpec(
            name="noop_read",
            description="Lecture",
            handler=_noop,
            args_model=_DummyArgs,
            pass_model=True,
        )
    )
    router = _HocsLoopRouter()
    loop = AgentLoop(
        router=router,
        tool_registry=reg,
        max_iterations=2,
        allowed_tools={"noop_read"},
        register_delegate_tool=False,
    )
    res = await loop.run_turn(
        user_input="Verifie l'objectif",
        channel="subagent",
        role_name="hocs",
        autonomous_run=True,
        max_iterations_override=2,
        preserve_full_output=True,
        supervised_subagent=True,
        skip_memory_write=True,
    )
    assert len(router.calls) == 2
    assert router.calls[0]  # 1ere iteration : outils disponibles
    assert router.calls[1] is None  # derniere iteration HOCS : tools_schema vide -> None
    assert "PASS" in res.text


async def test_router_429_prefers_cross_provider_fallback_and_cools_model() -> None:
    gem = _RateLimitProvider("gemini", fail_429_models={"gemini-4-argon"})
    orr = _RateLimitProvider("openrouter")
    router = LLMRouter(
        providers={"gemini": gem, "openrouter": orr},
        roles={
            "orchestrator": RoleRoute(
                role_name="orchestrator",
                model="gemini-4-argon",
                provider="gemini",
                fallback=["gemini-4-hydrogen", "deepseek/deepseek-v4.1-flash-1017"],
                thinking_mode="low",
            )
        },
    )
    delta = await router.complete("orchestrator", [Message(role=Role.USER, content="Planifie")])
    assert delta.text == "ok:openrouter:deepseek/deepseek-v4.1-flash-1017"
    # L'erreur 429 sur gemini-4-argon a bascule directement sur openrouter sans retenter gemini-4-hydrogen
    assert gem.calls == ["gemini-4-argon"]
    assert orr.calls == ["deepseek/deepseek-v4.1-flash-1017"]
    assert router._is_model_rate_limited("gemini", "gemini-4-argon") is True
