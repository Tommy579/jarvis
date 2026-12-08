"""Tests de configuration et priorisation des modeles autorises pour les sous-agents."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from jarvis_core.api.server import JarvisCoreState, create_app
from jarvis_core.llm.catalog import ModelSelectionCatalog


def test_catalog_apply_user_selection_updates_priority_and_keeps_benchmarks() -> None:
    cat = ModelSelectionCatalog()
    cat.apply_user_selection(["gemini-4-carbon", "deepseek/deepseek-v4.1-flash-1017"])

    assert cat.allowed_models == ["gemini-4-carbon", "deepseek/deepseek-v4.1-flash-1017"]
    carbon = cat.get("gemini-4-carbon")
    deepseek = cat.get("deepseek/deepseek-v4.1-flash-1017")
    assert carbon is not None and carbon.priority == 1
    assert deepseek is not None and deepseek.priority == 2
    # Pour 'coder', deepseek (coding=9) bat carbon (coding=6 < floor 7) meme si carbon est #1.
    assert cat.resolve_model(None, role_profile="coder") == "deepseek/deepseek-v4.1-flash-1017"
    # Pour 'triage' (domain=intelligence), carbon (6) vs deepseek (8) -> deepseek reste competent,
    # mais si les deux sont qualifies (ex: writing 7 vs 7), le #1 utilisateur gagne.
    assert cat.resolve_model(None, role_profile="writer") == "gemini-4-carbon"


def test_subagent_models_api_persists_across_restart(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("JARVIS_ALLOW_INSECURE", "1")
    monkeypatch.delenv("JARVIS_API_TOKEN", raising=False)

    data_dir = tmp_path / "data"
    app1 = create_app(JarvisCoreState(data_dir=data_dir))
    with TestClient(app1) as client1:
        res = client1.get("/api/models/subagents")
        assert res.status_code == 200
        models = res.json()["models"]
        assert len(models) > 0
        assert all(m["enabled"] for m in models)

        put_res = client1.put(
            "/api/models/subagents",
            json={"models": ["gemini-4-argon", "deepseek/deepseek-v4.1-flash-1017"]},
        )
        assert put_res.status_code == 200
        updated = put_res.json()["models"]
        enabled = [m for m in updated if m["enabled"]]
        assert [m["id"] for m in enabled] == [
            "gemini-4-argon",
            "deepseek/deepseek-v4.1-flash-1017",
        ]
        assert [m["priority"] for m in enabled] == [1, 2]

        bad_res = client1.put("/api/models/subagents", json={"models": []})
        assert bad_res.status_code == 422

    # Redemarrage simule sur la meme base SQLite
    app2 = create_app(JarvisCoreState(data_dir=data_dir))
    with TestClient(app2) as client2:
        rt2 = app2.state.core.ensure_runtime()
        assert rt2.goal_catalog is not None
        assert rt2.goal_catalog.allowed_models == [
            "gemini-4-argon",
            "deepseek/deepseek-v4.1-flash-1017",
        ]

        del_res = client2.delete("/api/models/subagents")
        assert del_res.status_code == 200
        assert len([m for m in del_res.json()["models"] if m["enabled"]]) >= 4


def test_openrouter_subagents_remain_available_alongside_vertex() -> None:
    from typing import Any

    from jarvis_core.llm.base import LLMProvider
    from jarvis_core.llm.router import LLMRouter
    from jarvis_shared.models import ModelCapabilities, StreamDelta

    class _VertexStub(LLMProvider):
        name = "gemini"
        vertexai = True
        project = "demo-proj"
        api_key = ""

        async def fetch_available_models(self) -> dict[str, ModelCapabilities]:
            return {}

        async def complete(self, *args: Any, **kwargs: Any) -> StreamDelta:
            return StreamDelta(text="ok")

        async def stream(self, *args: Any, **kwargs: Any):
            yield StreamDelta(text="ok")

    class _OpenRouterStub(LLMProvider):
        name = "openrouter"
        api_key = "sk-or-test"

        async def fetch_available_models(self) -> dict[str, ModelCapabilities]:
            return {}

        async def complete(self, *args: Any, **kwargs: Any) -> StreamDelta:
            return StreamDelta(text="ok")

        async def stream(self, *args: Any, **kwargs: Any):
            yield StreamDelta(text="ok")

    router = LLMRouter(providers={"gemini": _VertexStub(), "openrouter": _OpenRouterStub()})
    cat = ModelSelectionCatalog()

    avail_ids = {p.model_id for p in cat.available_profiles(router)}
    assert "deepseek/deepseek-v4.1-flash-1017" in avail_ids
    ui_items = {m["id"]: m for m in cat.describe_catalog_for_ui(router)}
    assert ui_items["deepseek/deepseek-v4.1-flash-1017"]["available"] is True

    router._mark_provider_exhausted("openrouter", ttl_s=60.0)
    ui_exhausted = {m["id"]: m for m in cat.describe_catalog_for_ui(router)}
    assert ui_exhausted["deepseek/deepseek-v4.1-flash-1017"]["available"] is False


def test_catalog_exposes_freellm_models_and_infers_provider() -> None:
    cat = ModelSelectionCatalog()
    ids = {m["id"] for m in cat.describe_catalog_for_ui(None)}

    assert {"auto", "gpt-oss-120b", "claude-sonnet-4-5", "qwen3.8-27b"} <= ids
    freellm_profs = [cat.get(mid) for mid in ("auto", "gpt-oss-120b", "free-router")]
    assert all(p is not None and p.provider == "freellm" for p in freellm_profs)
    # Un identifiant FreeLLM ajoute a la main doit conserver son fournisseur.
    custom = cat._build_custom_profile("claude-opus-4-5")
    assert custom.provider == "freellm"
