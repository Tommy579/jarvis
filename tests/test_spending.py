"""Tests de l'outil spend_money : plafond, atomicite concurrente, persistance et securite."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from jarvis_core.agent.orchestrator import GoalManager
from jarvis_core.integrations.spending import (
    LedgerOnlyProvider,
    PaymentResult,
    SpendingToolkit,
    SpendRequestArgs,
)
from jarvis_core.llm.catalog import ModelSelectionCatalog
from jarvis_core.memory.schema import MemoryDatabase
from jarvis_core.tools.autonomy import (
    NEVER_AUTO_APPROVE_TOOLS,
    AutonomyPolicy,
    scoped_goal_autonomy,
)
from jarvis_core.tools.registry import ToolRegistry
from jarvis_shared.models import RiskLevel, ToolCall
from jarvis_shared.rest_models import GoalAutonomyScope
from pydantic import ValidationError


def test_spend_money_is_never_auto_approved_without_scope() -> None:
    assert "spend_money" in NEVER_AUTO_APPROVE_TOOLS
    policy = AutonomyPolicy(mode="autonomous")
    assert (
        policy.should_auto_approve("spend_money", RiskLevel.SENSITIVE, autonomous_run=True) is False
    )

    scope = GoalAutonomyScope(extra_auto_approve_tools=["spend_money"], max_spend_eur=5.0)
    with scoped_goal_autonomy(scope):
        assert (
            policy.should_auto_approve("spend_money", RiskLevel.SENSITIVE, autonomous_run=True)
            is True
        )


def test_spend_request_args_rejects_non_positive_amount() -> None:
    with pytest.raises(ValidationError):
        SpendRequestArgs(amount_eur=0.0, merchant="Namecheap", purpose="Domaine")
    with pytest.raises(ValidationError):
        SpendRequestArgs(amount_eur=-2.0, merchant="Namecheap", purpose="Domaine")


@pytest.mark.asyncio
async def test_spend_money_refuses_missing_scope_zero_cap_and_emergency_stop(
    tmp_path: Path,
) -> None:
    db = MemoryDatabase(tmp_path / "spend.db")
    provider = LedgerOnlyProvider(database=db)
    policy = AutonomyPolicy(mode="autonomous")
    toolkit = SpendingToolkit(provider, autonomy_policy=policy)

    # 1. Absence de scope
    res_no_scope = await toolkit.spend_money(
        SpendRequestArgs(amount_eur=1.0, merchant="Stripe", purpose="Frais")
    )
    assert res_no_scope["ok"] is False
    assert res_no_scope["blocked_by"] == "missing_scope"

    # 2. Plafond nul (max_spend_eur = 0)
    zero_scope = GoalAutonomyScope(max_spend_eur=0.0)
    with scoped_goal_autonomy(zero_scope):
        res_zero = await toolkit.spend_money(
            SpendRequestArgs(amount_eur=1.0, merchant="Stripe", purpose="Frais")
        )
        assert res_zero["ok"] is False
        assert zero_scope.spent_eur == 0.0

    # 3. Emergency stop actif
    policy.emergency_stop = True
    valid_scope = GoalAutonomyScope(max_spend_eur=10.0)
    with scoped_goal_autonomy(valid_scope):
        res_stop = await toolkit.spend_money(
            SpendRequestArgs(amount_eur=1.0, merchant="Stripe", purpose="Frais")
        )
        assert res_stop["ok"] is False
        assert res_stop["blocked_by"] == "emergency_stop"
    assert provider.list_entries() == []


@pytest.mark.asyncio
async def test_spend_money_concurrent_calls_atomic_and_persisted(tmp_path: Path) -> None:
    db = MemoryDatabase(tmp_path / "spend_atomic.db")
    policy = AutonomyPolicy(mode="autonomous")

    class _SlowProvider(LedgerOnlyProvider):
        async def pay(
            self,
            amount_eur: float,
            merchant: str,
            purpose: str,
            *,
            goal_id: str | None = None,
        ) -> PaymentResult:
            await asyncio.sleep(0.02)
            return await super().pay(amount_eur, merchant, purpose, goal_id=goal_id)

    slow_provider = _SlowProvider(database=db)

    fake_router = MagicMock()
    fake_router.providers = {"gemini": MagicMock()}
    fake_router._is_provider_configured = lambda p: True
    fake_router.get_role_route.return_value = MagicMock(model="gemini-4-argon", provider="gemini")

    registry = ToolRegistry(autonomy_policy=policy)
    manager = GoalManager(
        router=fake_router,
        tool_registry=registry,
        catalog=ModelSelectionCatalog(),
        database=db,
    )
    scope = GoalAutonomyScope(
        extra_auto_approve_tools=["spend_money"],
        max_spend_eur=5.0,
    )
    goal = manager.start_goal("Mission achat domaine", autonomy_scope=scope)
    # Annuler la tache de fond pour tester spend_money directement avec le vrai GoalManager
    manager.cancel_goal(goal.id)
    goal.status = "running"
    manager._persist_goal(goal)

    toolkit = SpendingToolkit(
        slow_provider,
        autonomy_policy=policy,
        on_spend_recorded=manager.persist_goal_scope,
    )
    for spec in toolkit.tool_specs():
        registry.register(spec)

    # 3 appels concurrents de 2.0 EUR pour un plafond de 5.0 EUR -> au plus 2 reussissent (4.0 EUR)
    with scoped_goal_autonomy(scope, goal_id=goal.id):
        results = await asyncio.gather(
            registry.execute(
                ToolCall(
                    id="s1",
                    name="spend_money",
                    arguments={"amount_eur": 2.0, "merchant": "OVH", "purpose": "Domaine 1"},
                ),
                autonomous_run=True,
                task_id=goal.id,
            ),
            registry.execute(
                ToolCall(
                    id="s2",
                    name="spend_money",
                    arguments={"amount_eur": 2.0, "merchant": "OVH", "purpose": "Domaine 2"},
                ),
                autonomous_run=True,
                task_id=goal.id,
            ),
            registry.execute(
                ToolCall(
                    id="s3",
                    name="spend_money",
                    arguments={"amount_eur": 2.0, "merchant": "OVH", "purpose": "Domaine 3"},
                ),
                autonomous_run=True,
                task_id=goal.id,
            ),
        )

    ok_count = sum(1 for r in results if isinstance(r.output, dict) and r.output.get("ok") is True)
    fail_count = sum(
        1 for r in results if isinstance(r.output, dict) and r.output.get("ok") is False
    )
    assert ok_count == 2
    assert fail_count == 1
    assert scope.spent_eur == 4.0

    # Verifier la persistance apres rechargement complet depuis SQLite
    reloaded = db.get_goal(goal.id)
    assert reloaded is not None
    assert reloaded.autonomy_scope is not None
    assert reloaded.autonomy_scope.spent_eur == 4.0

    # Verifier que LedgerOnlyProvider a bien persiste ses 2 entrees en base en statut pending
    provider_reloaded = LedgerOnlyProvider(database=db)
    entries = provider_reloaded.list_entries(goal_id=goal.id)
    assert len(entries) == 2
    assert all(e["requires_human_payment"] is True for e in entries)
    assert all(e["status"] == "pending" for e in entries)
    for r in results:
        if r.output.get("ok") is True:
            assert r.output["paid"] is False
            assert r.output["status"] == "pending_human_payment"
            assert "NON payee" in r.output["message"]


@pytest.mark.asyncio
async def test_spend_money_notifies_once_and_reject_refunds_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastapi.testclient import TestClient
    from jarvis_core.api.server import JarvisCoreState, create_app

    db = MemoryDatabase(tmp_path / "spend_reject.db")
    provider = LedgerOnlyProvider(database=db)
    policy = AutonomyPolicy(mode="autonomous")

    fake_router = MagicMock()
    fake_router.providers = {"gemini": MagicMock()}
    fake_router._is_provider_configured = lambda p: True
    fake_router.get_role_route.return_value = MagicMock(model="gemini-4-argon", provider="gemini")

    registry = ToolRegistry(autonomy_policy=policy)
    manager = GoalManager(
        router=fake_router,
        tool_registry=registry,
        catalog=ModelSelectionCatalog(),
        database=db,
    )
    scope = GoalAutonomyScope(extra_auto_approve_tools=["spend_money"], max_spend_eur=5.0)
    goal = manager.start_goal("Mission", autonomy_scope=scope)
    manager.cancel_goal(goal.id)
    goal.status = "running"
    manager._persist_goal(goal)

    notifs: list[dict[str, object]] = []
    toolkit = SpendingToolkit(
        provider,
        autonomy_policy=policy,
        on_spend_recorded=manager.persist_goal_scope,
        on_pending_created=notifs.append,
    )
    with scoped_goal_autonomy(scope, goal_id=goal.id):
        res = await toolkit.spend_money(
            SpendRequestArgs(amount_eur=3.0, merchant="Namecheap", purpose="Domaine .fr")
        )
    assert res["ok"] is True
    assert res["paid"] is False
    assert res["status"] == "pending_human_payment"
    assert scope.spent_eur == 3.0
    assert len(notifs) == 1

    # Rejet restitue le plafond et persiste le goal
    rejected = await toolkit.reject_spend(res["reference"], goal_manager=manager)
    assert rejected is not None
    assert rejected["status"] == "rejected"
    assert manager.get_goal(goal.id).autonomy_scope.spent_eur == 0.0  # type: ignore[union-attr]

    # Endpoints humains /api/spending proteges par jeton API
    monkeypatch.setenv("JARVIS_API_TOKEN", "spend-tok")
    state = JarvisCoreState(
        data_dir=tmp_path / "api_data",
        config_dir=Path("config"),
        legacy_profile_path=tmp_path / "missing.json",
    )
    app = create_app(state)
    with TestClient(app) as client:
        assert client.get("/api/spending").status_code == 401
        r_list = client.get("/api/spending", headers={"Authorization": "Bearer spend-tok"})
        assert r_list.status_code == 200
