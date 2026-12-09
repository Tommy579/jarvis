"""Tests unitaires du payload OpenRouter (plafond de 3 modeles maximum)."""

from __future__ import annotations

from jarvis_core.llm.openrouter import OPENROUTER_MAX_MODELS, OpenRouterProvider
from jarvis_shared.models import Message, Role


def test_models_array_capped_to_three() -> None:
    provider = OpenRouterProvider(api_key="sk-test")
    payload = provider.build_payload(
        model="a/main",
        messages=[Message(role=Role.USER, content="x")],
        fallback_models=["b/1", "a/main", "c/2", "b/1", "d/3", "e/4"],
    )
    assert len(payload["models"]) <= 3
    assert len(payload["models"]) == OPENROUTER_MAX_MODELS
    assert payload["models"] == ["a/main", "b/1", "c/2"]
    assert payload["model"] == "a/main"


def test_no_models_key_without_real_fallback() -> None:
    provider = OpenRouterProvider(api_key="sk-test")
    for fallbacks in (None, [], ["a/main"]):
        payload = provider.build_payload(
            model="a/main",
            messages=[Message(role=Role.USER, content="x")],
            fallback_models=fallbacks,
        )
        assert "models" not in payload
        assert payload["model"] == "a/main"
