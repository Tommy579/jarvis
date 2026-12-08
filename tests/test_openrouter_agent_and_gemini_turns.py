"""Tests de routage OpenRouter en agent principal et assainissement des tours Gemini."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from jarvis_core.agent.loop import AgentLoop, is_trivial_turn
from jarvis_core.llm.base import LLMProvider, ProviderError
from jarvis_core.llm.gemini import GeminiProvider
from jarvis_core.llm.router import LLMRouter, RoleRoute
from jarvis_core.memory.embeddings import EmbeddingEngine
from jarvis_core.memory.engine import MemoryEngine
from jarvis_core.memory.storage import MemoryStorage
from jarvis_core.memory.wiki import MarkdownWiki
from jarvis_core.tools.registry import ToolRegistry, ToolSpec
from jarvis_shared.models import (
    Message,
    ModelCapabilities,
    RiskLevel,
    Role,
    StreamDelta,
    ToolCall,
    ToolResult,
    Usage,
)
from pydantic import BaseModel


def test_gemini_prepare_request_separates_tool_response_and_next_user_turn() -> None:
    provider = GeminiProvider(api_key="test-key")
    messages = [
        Message(role=Role.USER, content="Verifie le fichier"),
        Message(
            role=Role.ASSISTANT,
            content="",
            tool_calls=[ToolCall(id="tc_1", name="read_file", arguments={"path": "a.txt"})],
        ),
        Message(
            role=Role.TOOL,
            tool_results=[ToolResult(tool_call_id="tc_1", name="read_file", output={"ok": True})],
        ),
        Message(role=Role.USER, content="Et sur mobile ?"),
    ]
    _, contents, _ = provider._prepare_request("gemini-4-argon", messages, None, 0.2, "low")

    assert [c["role"] for c in contents] == ["user", "model", "user", "model", "user"]
    assert "function_response" in contents[2]["parts"][0]
    assert all("text" not in p for p in contents[2]["parts"])
    assert contents[3]["parts"] == [{"text": "Bien reçu."}]
    assert contents[4]["parts"] == [{"text": "Et sur mobile ?"}]


def test_gemini_prepare_request_converts_orphaned_leading_tool_to_text() -> None:
    provider = GeminiProvider(api_key="test-key")
    messages = [
        Message(
            role=Role.TOOL,
            tool_results=[
                ToolResult(tool_call_id="tc_old", name="read_file", output={"content": "abc"})
            ],
        ),
        Message(role=Role.USER, content="Que contient le fichier ?"),
    ]
    _, contents, _ = provider._prepare_request("gemini-4-argon", messages, None, 0.2, "low")

    assert len(contents) == 1
    assert contents[0]["role"] == "user"
    assert all("function_response" not in p for p in contents[0]["parts"])
    assert any("read_file" in p.get("text", "") for p in contents[0]["parts"])
    assert any("Que contient le fichier ?" in p.get("text", "") for p in contents[0]["parts"])


def test_gemini_prepare_request_closes_dangling_function_call_before_user_turn() -> None:
    provider = GeminiProvider(api_key="test-key")
    messages = [
        Message(role=Role.USER, content="Lance une recherche"),
        Message(
            role=Role.ASSISTANT,
            content="",
            tool_calls=[ToolCall(id="tc_1", name="web_search", arguments={"q": "test"})],
        ),
        Message(role=Role.USER, content="Finalement non, reponds directement."),
    ]
    _, contents, _ = provider._prepare_request("gemini-4-argon", messages, None, 0.2, "low")

    assert [c["role"] for c in contents] == ["user", "model", "user", "model", "user"]
    assert "function_call" in contents[1]["parts"][0]
    assert "function_response" in contents[2]["parts"][0]
    assert contents[2]["parts"][0]["function_response"]["name"] == "web_search"
    assert contents[3]["parts"] == [{"text": "Bien reçu."}]
    assert contents[4]["parts"] == [{"text": "Finalement non, reponds directement."}]


def test_gemini_prepare_request_preserves_valid_active_tool_turn() -> None:
    provider = GeminiProvider(api_key="test-key")
    messages = [
        Message(role=Role.USER, content="Lis a.txt"),
        Message(
            role=Role.ASSISTANT,
            content="",
            tool_calls=[ToolCall(id="tc_1", name="read_file", arguments={"path": "a.txt"})],
        ),
        Message(
            role=Role.TOOL,
            tool_results=[ToolResult(tool_call_id="tc_1", name="read_file", output={"ok": True})],
        ),
    ]
    _, contents, _ = provider._prepare_request("gemini-4-argon", messages, None, 0.2, "low")

    assert [c["role"] for c in contents] == ["user", "model", "user"]
    assert "function_call" in contents[1]["parts"][0]
    assert "function_response" in contents[2]["parts"][0]


def test_is_trivial_turn_strips_workspace_and_rejects_continuation() -> None:
    assert is_trivial_turn("[Workspace actif : ~/proj]\nsalut") is True
    assert is_trivial_turn("[Workspace actif : ~/proj]\nreprends") is False
    assert is_trivial_turn("[Workspace actif : ~/proj]\ncontinue") is False


@pytest.mark.asyncio
async def test_agent_loop_does_not_hijack_openrouter_agent_with_fast_chat_model(
    tmp_path: Path,
) -> None:
    calls: list[tuple[str, str, str | None]] = []

    class _RecordingProvider(LLMProvider):
        def __init__(self, name: str) -> None:
            self.name = name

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
            _ = (messages, tools, fallback_models, temperature, thinking_mode)
            return StreamDelta(text="ok", usage=Usage(model=model, provider=self.name))

        async def stream(
            self,
            model: str,
            messages: list[Message],
            tools: list[dict[str, Any]] | None = None,
            fallback_models: list[str] | None = None,
            temperature: float = 0.2,
            thinking_mode: str | None = None,
        ) -> AsyncIterator[StreamDelta]:
            _ = (messages, tools, fallback_models, temperature)
            calls.append((self.name, model, thinking_mode))
            yield StreamDelta(
                text="Réponse OK.",
                usage=Usage(model=model, provider=self.name, tokens_in=10, tokens_out=4),
            )

    router = LLMRouter(
        providers={
            "openrouter": _RecordingProvider("openrouter"),
            "gemini": _RecordingProvider("gemini"),
        },
        roles={
            "agent": RoleRoute(
                role_name="agent",
                model="deepseek/deepseek-v4.1-flash-1017",
                provider="openrouter",
                fallback=["gemini-4-argon"],
                thinking_mode="low",
            )
        },
    )
    loop = AgentLoop(
        router=router,
        tool_registry=ToolRegistry(),
        fast_chat_model="gemini-3.5-flash-lite",
        fast_chat_provider="gemini",
    )

    res = await loop.run_turn("[Workspace actif : ~/proj]\nsur mobile c'est géré comment")
    assert res.text == "Réponse OK."
    assert calls == [("openrouter", "deepseek/deepseek-v4.1-flash-1017", "off")]

    # Quand le role agent est sur Gemini, un salut trivial utilise bien fast_chat_model
    router.set_role_model("agent", "gemini-4-hydrogen", provider="gemini", thinking_mode="low")
    calls.clear()
    res2 = await loop.run_turn("salut")
    assert res2.text == "Réponse OK."
    assert calls == [("gemini", "gemini-3.5-flash-lite", "off")]


@pytest.mark.asyncio
async def test_agent_loop_closes_history_after_error_following_tool_call(tmp_path: Path) -> None:
    reg = ToolRegistry()

    class _PingArgs(BaseModel):
        value: str

    reg.register(
        ToolSpec(
            name="ping_tool",
            description="Ping",
            handler=lambda value: {"ok": True, "value": value},
            args_model=_PingArgs,
            risk=RiskLevel.READ_ONLY,
        )
    )

    step = 0

    class _ToolThenFailRouter:
        def is_role_provider_trusted_for_highly_private(self, _role: str) -> bool:
            return False

        def get_role_route(self, role: str) -> RoleRoute:
            return RoleRoute(
                role_name=role, model="deepseek/deepseek-v4.1-flash-1017", provider="openrouter"
            )

        async def stream(self, **kwargs: Any) -> AsyncIterator[StreamDelta]:
            nonlocal step
            _ = kwargs
            step += 1
            if step == 1:
                yield StreamDelta(
                    text="",
                    tool_calls=[ToolCall(id="tc_1", name="ping_tool", arguments={"value": "x"})],
                    usage=Usage(model="fake", provider="openrouter", tokens_in=20, tokens_out=5),
                )
            else:
                raise ProviderError("Panne simulée")

    loop = AgentLoop(router=_ToolThenFailRouter(), tool_registry=reg)  # type: ignore[arg-type]
    res = await loop.run_turn("Teste l'outil")
    assert "momentanément indisponible" in res.text
    assert loop.history[-1].role == Role.ASSISTANT
    assert any(m.role == Role.TOOL for m in loop.history)


def test_memory_engine_trim_history_never_starts_with_tool_message(tmp_path: Path) -> None:
    storage = MemoryStorage(tmp_path / "m.db")
    wiki = MarkdownWiki(tmp_path / "wiki")
    mem = MemoryEngine(storage=storage, wiki=wiki, embedder=EmbeddingEngine())

    history = [
        Message(role=Role.USER, content="Question 1 " + ("A" * 400)),
        Message(
            role=Role.ASSISTANT,
            content="",
            tool_calls=[ToolCall(id="tc_1", name="read_file", arguments={"path": "a"})],
        ),
        Message(
            role=Role.TOOL,
            tool_results=[ToolResult(tool_call_id="tc_1", name="read_file", output={"ok": True})],
        ),
        Message(role=Role.ASSISTANT, content="Réponse 1"),
        Message(role=Role.USER, content="Question 2"),
        Message(role=Role.ASSISTANT, content="Réponse 2"),
    ]
    trimmed_topic = mem._trim_history(history, topic_changed=True)
    non_system_topic = [m for m in trimmed_topic if m.role != Role.SYSTEM]
    assert non_system_topic
    assert non_system_topic[0].role != Role.TOOL

    # Cas budget de tokens force a couper juste avant le message TOOL
    mem.HISTORY_TOKEN_BUDGET = 25
    trimmed_budget = mem._trim_history(history[:5], topic_changed=False)
    non_system_budget = [m for m in trimmed_budget if m.role != Role.SYSTEM]
    assert non_system_budget
    assert non_system_budget[0].role != Role.TOOL


@pytest.mark.asyncio
async def test_router_stream_error_preserves_primary_and_fallback_causes() -> None:
    class _FailingProvider(LLMProvider):
        def __init__(self, name: str, err_msg: str) -> None:
            self.name = name
            self._err_msg = err_msg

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
            raise ProviderError(self._err_msg)

        async def stream(
            self,
            model: str,
            messages: list[Message],
            tools: list[dict[str, Any]] | None = None,
            fallback_models: list[str] | None = None,
            temperature: float = 0.2,
            thinking_mode: str | None = None,
        ) -> AsyncIterator[StreamDelta]:
            raise ProviderError(self._err_msg)
            yield  # pragma: no cover

    router = LLMRouter(
        providers={
            "openrouter": _FailingProvider("openrouter", "OpenRouter primary timeout"),
            "gemini": _FailingProvider("gemini", "Gemini fallback 400"),
        },
        roles={
            "agent": RoleRoute(
                role_name="agent",
                model="deepseek/deepseek-v4.1-flash-1017",
                provider="openrouter",
                fallback=["gemini-4-argon"],
            )
        },
    )

    with pytest.raises(ProviderError) as exc_info:
        async for _ in router.stream(
            role="agent", messages=[Message(role=Role.USER, content="hi")]
        ):
            pass

    err_str = str(exc_info.value)
    assert "openrouter/deepseek/deepseek-v4.1-flash-1017: OpenRouter primary timeout" in err_str
    assert "gemini/gemini-4-argon: Gemini fallback 400" in err_str
