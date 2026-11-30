"""Ordre de priorite des modeles pour les sous-agents, avec performance par tache."""

from __future__ import annotations

from pathlib import Path

from jarvis_core.llm.catalog import ModelProfile, ModelSelectionCatalog

ROOT = Path(__file__).resolve().parents[1]

EXPECTED_ORDER = [
    "gemini-4-hydrogen",
    "gemini-4-neon",
    "deepseek/deepseek-v4.1-flash-1017",
    "moonshotai/kimi-k3",
    "gemini-4-carbon",
]


def _catalog() -> ModelSelectionCatalog:
    return ModelSelectionCatalog.from_yaml(ROOT / "config")


def test_priority_order_is_the_requested_one() -> None:
    catalog = _catalog()
    ordered = sorted(catalog.available_profiles(), key=lambda p: p.priority)
    assert [p.model_id for p in ordered[:5]] == EXPECTED_ORDER


def test_neon_is_in_the_catalog_and_aliased() -> None:
    catalog = _catalog()
    assert catalog.is_allowed("gemini-4-neon")
    assert catalog.normalize_id("neon") == "gemini-4-neon"
    assert catalog.normalize_id("4-neon") == "gemini-4-neon"


def test_priority_wins_over_cost_for_every_subagent_role() -> None:
    """Le modele prioritaire passe avant le moins cher (comportement demande)."""
    catalog = _catalog()
    for role in ("coder", "browser", "research", "writer", "verifier", "general"):
        assert catalog.resolve_model(None, role_profile=role) == "gemini-4-hydrogen", role


def test_weak_model_is_skipped_despite_its_priority() -> None:
    """Un modele prioritaire mais faible sur le domaine est ecarte."""
    profiles = [
        ModelProfile(
            model_id="top",
            provider="gemini",
            tier="cheap",
            input_cost_per_1m=1.0,
            output_cost_per_1m=2.0,
            domain_scores={"coding": 10},
            priority=9,
        ),
        ModelProfile(
            model_id="prioritaire_mais_faible",
            provider="gemini",
            tier="ultra_cheap",
            input_cost_per_1m=0.1,
            output_cost_per_1m=0.2,
            domain_scores={"coding": 4},
            priority=1,
        ),
    ]
    catalog = ModelSelectionCatalog(profiles=profiles)
    assert catalog.resolve_model(None, role_profile="coder") == "top"


def test_vision_requirement_filters_models() -> None:
    profiles = [
        ModelProfile(
            model_id="texte_seul",
            provider="openrouter",
            tier="cheap",
            input_cost_per_1m=0.1,
            output_cost_per_1m=0.2,
            supports_vision=False,
            domain_scores={"vision": 10},
            priority=1,
        ),
        ModelProfile(
            model_id="voit",
            provider="gemini",
            tier="cheap",
            input_cost_per_1m=0.3,
            output_cost_per_1m=0.6,
            supports_vision=True,
            domain_scores={"vision": 9},
            priority=2,
        ),
    ]
    catalog = ModelSelectionCatalog(profiles=profiles)
    assert catalog.resolve_model(None, role_profile="browser", require_vision=True) == "voit"


def test_delegated_subagent_uses_priority_model() -> None:
    """delegate_subagent doit suivre l'ordre de priorite, pas la route du role."""
    import asyncio
    from typing import Any

    from jarvis_core.agent.loop import AgentLoop
    from jarvis_core.llm.base import LLMProvider, StreamDelta
    from jarvis_core.llm.catalog import ModelSelectionCatalog
    from jarvis_core.llm.router import LLMRouter, RoleRoute
    from jarvis_shared.models import Usage

    class _Stub(LLMProvider):
        def __init__(self) -> None:
            self.name = "gemini"
            self.trusted_for_highly_private = True
            self.models: list[str] = []

        async def fetch_available_models(self) -> dict[str, Any]:
            return {}

        async def complete(
            self,
            model: str,
            messages,
            tools=None,
            fallback_models=None,
            temperature=0.2,
            thinking_mode=None,
        ) -> StreamDelta:
            self.models.append(model)
            return StreamDelta(
                text="fait.",
                usage=Usage(
                    model=model, provider=self.name, tokens_in=5, tokens_out=3, cost_usd=0.0
                ),
            )

        async def stream(
            self,
            model: str,
            messages,
            tools=None,
            fallback_models=None,
            temperature=0.2,
            thinking_mode=None,
        ):
            yield await self.complete(
                model, messages, tools, fallback_models, temperature, thinking_mode
            )

    stub = _Stub()
    router = LLMRouter(
        providers={"gemini": stub},
        roles={"coder": RoleRoute("coder", "gemini-4-carbon", "gemini", [])},
    )
    catalog = ModelSelectionCatalog.from_yaml(ROOT / "config")
    import tempfile
    from pathlib import Path as _Path

    from jarvis_core.memory.engine import MemoryEngine
    from jarvis_core.memory.storage import MemoryStorage
    from jarvis_core.memory.wiki import MarkdownWiki
    from jarvis_core.tools.registry import ToolRegistry

    with tempfile.TemporaryDirectory() as tmp:
        mem = MemoryEngine(
            storage=MemoryStorage(_Path(tmp) / "m.db"),
            wiki=MarkdownWiki(_Path(tmp) / "wiki"),
            persona_prompt="Tu es Jarvis.",
        )
        loop = AgentLoop(
            router=router,
            tool_registry=ToolRegistry(),
            memory_engine=mem,
            model_catalog=catalog,
        )
        result = asyncio.run(loop.delegate("verifie le port", role_name="coder"))
    assert result.text
    # La route du role pointait sur carbon, la priorite impose hydrogen.
    assert stub.models[0] == "gemini-4-hydrogen"


def test_escalation_chain_follows_priority_order() -> None:
    catalog = _catalog()
    chain = catalog.escalation_chain("gemini-4-carbon")
    assert chain[:3] == ["gemini-4-hydrogen", "gemini-4-neon", "deepseek/deepseek-v4.1-flash-1017"]


def test_orchestrator_description_shows_priority_and_scores() -> None:
    catalog = _catalog()
    description = catalog.describe_for_orchestrator()
    assert "priorité 1" in description
    assert "gemini-4-neon" in description
    # Les scores par domaine sont visibles pour arbitrer selon la tache.
    assert "redaction=" in description
    assert "vision=" in description
