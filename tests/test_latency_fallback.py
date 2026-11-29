"""Tests du repli borne : un fournisseur en panne ne doit pas enchainer 5 appels muets."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest
from jarvis_core.llm.base import LLMProvider
from jarvis_core.llm.router import MAX_FALLBACK_ATTEMPTS, LLMRouter, ProviderError
from jarvis_shared.models import Message, ModelCapabilities, Role, StreamDelta


class _FailingProvider(LLMProvider):
    """Fournisseur qui echoue toujours, en comptant ses appels."""

    def __init__(self, name: str = "gemini") -> None:
        self.name = name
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
        thinking_mode: str | None = None,
    ) -> StreamDelta:
        _ = (messages, tools, fallback_models, temperature, thinking_mode)
        self.calls.append(model)
        raise RuntimeError("fournisseur indisponible")

    async def stream(
        self,
        model: str,
        messages: list[Message],
        tools: list[dict[str, Any]] | None = None,
        fallback_models: list[str] | None = None,
        temperature: float = 0.2,
        thinking_mode: str | None = None,
    ) -> AsyncIterator[StreamDelta]:
        _ = (messages, tools, fallback_models, temperature, thinking_mode)
        self.calls.append(model)
        raise RuntimeError("fournisseur indisponible")
        yield StreamDelta()  # pragma: no cover - rend la fonction generatrice


def _router_with_failing_chain() -> tuple[LLMRouter, _FailingProvider]:
    provider = _FailingProvider(name="gemini")
    router = LLMRouter(providers={"gemini": provider})
    router.set_role_model(
        "agent",
        "gemini-4-carbon",
        provider="gemini",
    )
    router.get_role_route("agent").fallback = [
        "gemini-4-argon",
        "gemini-4-hydrogen",
        "gemini-3.5-flash-lite",
    ]
    return router, provider


def test_fallback_cap_is_two() -> None:
    assert MAX_FALLBACK_ATTEMPTS == 2


async def test_complete_stops_after_two_attempts() -> None:
    router, provider = _router_with_failing_chain()
    with pytest.raises(ProviderError):
        await router.complete("agent", [Message(role=Role.USER, content="Salut")])
    assert len(provider.calls) == MAX_FALLBACK_ATTEMPTS


async def test_stream_stops_after_two_attempts() -> None:
    router, provider = _router_with_failing_chain()
    with pytest.raises(ProviderError):
        async for _ in router.stream("agent", [Message(role=Role.USER, content="Salut")]):
            pass
    assert len(provider.calls) == MAX_FALLBACK_ATTEMPTS
