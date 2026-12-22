"""Tests de selection explicite du fournisseur LLM par role (router + API + persistance)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from jarvis_core.api.server import JarvisCoreState, create_app
from jarvis_core.llm.base import LLMProvider
from jarvis_core.llm.router import LLMRouter, RoleRoute
from jarvis_shared.models import Message, ModelCapabilities, StreamDelta


class _StubProvider(LLMProvider):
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
    ) -> StreamDelta:
        _ = (model, messages, tools, fallback_models, temperature)
        return StreamDelta(text="ok")

    async def stream(self, *args: Any, **kwargs: Any):
        yield StreamDelta(text="ok")


def test_router_set_role_model_preserves_explicit_provider() -> None:
    router = LLMRouter(
        providers={
            "gemini": _StubProvider("gemini"),
            "openrouter": _StubProvider("openrouter"),
            "ollama": _StubProvider("ollama"),
        },
        roles={"agent": RoleRoute("agent", "gemini-4-hydrogen", "gemini")},
    )

    route = router.set_role_model("agent", "custom-model:latest", provider="openrouter")
    assert route.provider == "openrouter"
    assert route.model == "custom-model:latest"

    route2 = router.set_role_model("agent", "google/gemini-2.5-flash", provider="gemini")
    assert route2.provider == "gemini"
    assert route2.model == "google/gemini-2.5-flash"


def test_put_models_role_persists_explicit_provider_and_validates(tmp_path: Path) -> None:
    state1 = JarvisCoreState(data_dir=tmp_path)
    client1 = TestClient(create_app(state1))

    resp = client1.put(
        "/api/models/role",
        json={
            "role": "agent",
            "model": "qwen3.5:2b",
            "provider": "openrouter",
            "thinking_mode": "low",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["provider"] == "openrouter"
    assert body["model"] == "qwen3.5:2b"
    assert body["thinking_mode"] == "low"

    bad = client1.put(
        "/api/models/role",
        json={"role": "agent", "model": "gemini-4-argon", "provider": "invalid_prov"},
    )
    assert bad.status_code == 422

    state2 = JarvisCoreState(data_dir=tmp_path)
    agent_cfg = next(m for m in state2.models if m.role == "agent")
    assert agent_cfg.provider == "openrouter"
    assert agent_cfg.model == "qwen3.5:2b"


def test_refresh_model_providers_clears_402_exhaustion_and_reports_credits(tmp_path: Path) -> None:
    class _OpenRouterWithCredits(_StubProvider):
        async def fetch_credits(self) -> dict[str, Any]:
            return {"total_credits": 20.0, "total_usage": 7.5, "remaining_usd": 12.5}

    state = JarvisCoreState(data_dir=tmp_path)
    app = create_app(state)
    rt = state.ensure_runtime()
    rt.router.providers["openrouter"] = _OpenRouterWithCredits("openrouter")
    rt.router._mark_provider_exhausted("openrouter", ttl_s=600.0)

    client = TestClient(app)
    before = client.get("/api/models/providers")
    assert before.status_code == 200
    or_before = next(p for p in before.json()["providers"] if p["id"] == "openrouter")
    assert or_before["exhausted"] is True
    assert or_before["available"] is False

    refreshed = client.post("/api/models/providers/refresh")
    assert refreshed.status_code == 200
    payload = refreshed.json()
    assert "openrouter" in payload["cleared_exhausted"]
    or_after = next(p for p in payload["providers"] if p["id"] == "openrouter")
    assert or_after["exhausted"] is False
    assert or_after["available"] is True
    assert or_after["credits_remaining_usd"] == 12.5
    assert "$12.50" in or_after["detail"]


def test_describe_providers_masks_unconfigured_and_exposes_freellm() -> None:
    class _KeyedProvider(_StubProvider):
        def __init__(self, name: str, api_key: str = "") -> None:
            super().__init__(name)
            self.api_key = api_key

    router = LLMRouter(
        providers={
            "openrouter": _KeyedProvider("openrouter", "or-key"),
            "freellm": _KeyedProvider("freellm", "flm-key"),
            "gemini": _KeyedProvider("gemini", ""),
        }
    )

    described = router.describe_providers()
    ids = [p["id"] for p in described]

    assert ids == ["openrouter", "freellm"]
    assert all(p["configured"] and p["available"] for p in described)
    freellm = next(p for p in described if p["id"] == "freellm")
    assert freellm["label"] == "FreeLLM API"
    assert freellm["models_count"] >= 1


def test_describe_providers_hides_provider_absent_from_router() -> None:
    router = LLMRouter(providers={"openrouter": _StubProvider("openrouter")})

    router.providers["openrouter"].api_key = ""  # type: ignore[attr-defined]

    assert router.describe_providers() == []


def test_freellm_models_route_to_freellm_provider() -> None:
    router = LLMRouter(
        providers={
            "openrouter": _StubProvider("openrouter"),
            "freellm": _StubProvider("freellm"),
        }
    )

    route = router.set_role_model("agent", "gpt-oss-120b")
    assert route.provider == "freellm"
    assert route.model == "gpt-oss-120b"


def test_freellm_only_global_fallback() -> None:
    class _KeyedProvider(_StubProvider):
        def __init__(self, name: str, api_key: str = "") -> None:
            super().__init__(name)
            self.api_key = api_key

    freellm_prov = _KeyedProvider("freellm", "flm-only-key")
    router = LLMRouter(
        providers={"freellm": freellm_prov},
        roles={"agent": RoleRoute("agent", "gemini-4-hydrogen", "gemini")},
    )

    chain = router._candidate_chain(router.get_role_route("agent"))
    assert (freellm_prov, "auto") in chain
