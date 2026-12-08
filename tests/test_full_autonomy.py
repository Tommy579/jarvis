"""Tests des 4 piliers d'autonomie 100% (SecretVault, GoalAutonomyScope, RevenueOracle, Sleep/Wake/Pivot)."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from jarvis_core.agent.orchestrator import GoalManager
from jarvis_core.integrations.revenue_oracle import RevenueOracle
from jarvis_core.llm.catalog import ModelSelectionCatalog
from jarvis_core.memory.schema import MemoryDatabase
from jarvis_core.security import SecretStore
from jarvis_core.tools.autonomy import (
    AutonomyPolicy,
    check_and_record_spend,
    scoped_goal_autonomy,
)
from jarvis_core.tools.registry import ToolRegistry, ToolSpec
from jarvis_core.vault import SecretVault, VaultToolkit
from jarvis_shared.models import (
    RiskLevel,
    StreamDelta,
    ToolCall,
    Usage,
)
from jarvis_shared.rest_models import (
    GoalAutonomyScope,
    GoalSecretSubmitRequest,
    RevenueOracleConfig,
)
from pydantic import BaseModel


class _DummyFillArgs(BaseModel):
    value: str


class _DummyWriteArgs(BaseModel):
    path: str


def _make_vault(tmp_path: Path) -> tuple[SecretVault, MemoryDatabase]:
    db = MemoryDatabase(tmp_path / "vault_test.db")
    store = SecretStore(
        service_name=f"jarvis-test-{tmp_path.name}", credentials_dir=tmp_path / "creds"
    )
    vault = SecretVault(store, database=db)
    return vault, db


@pytest.mark.asyncio
async def test_secret_vault_injection_and_scrubbing(tmp_path: Path) -> None:
    vault, db = _make_vault(tmp_path)
    secret_val = "FR7630006000011234567890189"
    meta = vault.put_secret(
        "user_iban",
        secret_val,
        category="iban",
        label="IBAN principal",
        domain="stripe.com",
    )
    assert meta.key == "user_iban"

    # list_keys ne doit jamais contenir la valeur brute
    keys = vault.list_keys()
    assert len(keys) == 1
    assert secret_val not in json.dumps([k.model_dump() for k in keys])

    # ToolRegistry injecte {{vault:user_iban}} dans exec_args mais masque la sortie et l'audit
    registry = ToolRegistry(secret_vault=vault)
    seen_by_handler: list[str] = []

    async def _fake_fill(args: _DummyFillArgs) -> dict[str, Any]:
        seen_by_handler.append(args.value)
        return {"ok": True, "actual_value": args.value}

    registry.register(
        ToolSpec(
            name="dummy_fill",
            description="fill",
            risk=RiskLevel.READ_ONLY,
            args_model=_DummyFillArgs,
            handler=_fake_fill,
            pass_model=True,
        )
    )
    for spec in VaultToolkit(vault).tool_specs():
        registry.register(spec)

    res = await registry.execute(
        ToolCall(id="tc1", name="dummy_fill", arguments={"value": "{{vault:user_iban}}"})
    )
    assert res.is_error is False
    assert seen_by_handler == [secret_val]
    assert secret_val not in json.dumps(res.output)
    assert "[REDACTED_SECRET]" in res.output["actual_value"]
    assert secret_val not in json.dumps(registry.audit_log)

    # Cle manquante -> erreur claire demandant request_secret
    res_missing = await registry.execute(
        ToolCall(id="tc2", name="dummy_fill", arguments={"value": "{{vault:unknown_pwd}}"})
    )
    assert res_missing.is_error is True
    assert res_missing.output.get("missing_secret") is True

    # Vault recharged depuis la DB
    vault2 = SecretVault(vault.secret_store, database=db)
    assert len(vault2.list_keys()) == 1


@pytest.mark.asyncio
async def test_scoped_goal_autonomy_and_spend_cap() -> None:
    policy = AutonomyPolicy(mode="autonomous")

    # Hors scope : stripe.com est bloque, write_file n'est jamais auto-approuve
    ok_out, _ = policy.check_url_allowed("https://dashboard.stripe.com/payouts")
    assert ok_out is False
    assert (
        policy.should_auto_approve("write_file", RiskLevel.SENSITIVE, autonomous_run=True) is False
    )

    scope = GoalAutonomyScope(
        unblock_domains=["stripe.com"],
        extra_auto_approve_tools=["write_file", "mail_send"],
        max_spend_eur=5.0,
    )
    with scoped_goal_autonomy(scope):
        ok_in, err_in = policy.check_url_allowed("https://dashboard.stripe.com/payouts")
        assert ok_in is True, err_in
        assert (
            policy.should_auto_approve("write_file", RiskLevel.SENSITIVE, autonomous_run=True)
            is True
        )
        assert (
            policy.can_bypass_untrusted_guard("mail_send", RiskLevel.SENSITIVE, autonomous_run=True)
            is True
        )

    # Hors contexte : les garde-fous globaux restent intacts
    ok_after, _ = policy.check_url_allowed("https://dashboard.stripe.com/payouts")
    assert ok_after is False
    assert (
        policy.should_auto_approve("write_file", RiskLevel.SENSITIVE, autonomous_run=True) is False
    )

    # Plafond de depense
    ok_s1, _ = check_and_record_spend(scope, 3.5)
    assert ok_s1 is True
    assert scope.spent_eur == 3.5
    ok_s2, err_s2 = check_and_record_spend(scope, 2.0)
    assert ok_s2 is False
    assert "depasse" in (err_s2 or "").lower()


@pytest.mark.asyncio
async def test_revenue_oracle_stripe_polar_and_ledger(tmp_path: Path) -> None:
    vault, db = _make_vault(tmp_path)
    vault.put_secret("stripe_api_key", "sk_live_123", category="api_key")
    vault.put_secret("polar_access_token", "polar_tok_456", category="api_key")

    async def _mock_get(url: str, **kwargs: Any) -> MagicMock:
        resp = MagicMock()
        resp.raise_for_status = MagicMock()
        if "/v1/charges" in url:
            resp.json.return_value = {
                "data": [
                    {
                        "id": "ch_1",
                        "livemode": True,
                        "status": "succeeded",
                        "currency": "eur",
                        "amount": 220,
                        "amount_refunded": 0,
                        "disputed": False,
                        "balance_transaction": {"net": 200},
                        "billing_details": {"email": "client@example.com"},
                    }
                ],
                "has_more": False,
            }
        elif "/v1/payouts" in url:
            resp.json.return_value = {"data": [], "has_more": False}
        else:
            resp.json.return_value = {
                "items": [
                    {
                        "id": "ord_1",
                        "paid": True,
                        "status": "paid",
                        "currency": "eur",
                        "net_amount": 300,
                    }
                ]
            }
        return resp

    mock_client = MagicMock()
    mock_client.get = AsyncMock(side_effect=_mock_get)

    oracle = RevenueOracle(
        vault.secret_store, secret_vault=vault, database=db, http_client=mock_client
    )
    oracle.record_manual_payment(1.25, source="virement", reference="REF-01", goal_id="g1")

    cfg = RevenueOracleConfig(
        target_eur=1.0,
        providers=["stripe", "polar", "manual_ledger"],
        baseline_eur=0.0,
    )
    res = await oracle.check(cfg, goal_id="g1")
    assert res.achieved is True
    assert res.sources["stripe"] == 2.0
    assert res.sources["polar"] == 3.0
    assert res.sources["manual_ledger"] == 1.25
    assert res.delta_eur == 6.25


class _ScriptedRouter:
    """Router LLM scripte pour tester sleep_goal, pivot_strategy, request_secret et oracle gate."""

    def __init__(self, script: list[list[ToolCall]]) -> None:
        self._script = list(script)
        self.calls = 0
        self.providers = {"gemini": MagicMock(is_available=lambda: True)}

    def get_role_route(self, role: str) -> Any:
        return MagicMock(model="gemini-4-argon", provider="gemini", fallback_models=[])

    def _is_provider_configured(self, prov: Any) -> bool:
        return True

    async def complete(self, **kwargs: Any) -> StreamDelta:
        idx = self.calls
        self.calls += 1
        tcs = self._script[idx] if idx < len(self._script) else []
        return StreamDelta(
            text="",
            tool_calls=tcs,
            usage=Usage(input_tokens=10, output_tokens=10, total_tokens=20),
            done=True,
        )


@pytest.mark.asyncio
async def test_goal_sleep_wake_pivot_secret_and_oracle_gate(tmp_path: Path) -> None:
    vault, db = _make_vault(tmp_path)
    oracle = RevenueOracle(vault.secret_store, secret_vault=vault, database=db)
    registry = ToolRegistry(autonomy_policy=AutonomyPolicy(mode="autonomous"), secret_vault=vault)

    # Script phase 1 : plan_goal -> mark_subtask -> complete_goal (refuse par oracle !) -> sleep_goal
    router = _ScriptedRouter(
        [
            [
                ToolCall(
                    id="c1",
                    name="plan_goal",
                    arguments={
                        "title": "Generer 1 EUR",
                        "success_criteria": ["Encaisser >= 1 EUR"],
                        "subtasks": [
                            {
                                "id": "s1",
                                "title": "Publier offre",
                                "instructions": "Publier",
                                "role_profile": "general",
                            }
                        ],
                    },
                )
            ],
            [
                ToolCall(
                    id="c2",
                    name="mark_subtask",
                    arguments={"subtask_id": "s1", "status": "completed", "summary": "Publie"},
                )
            ],
            [
                ToolCall(
                    id="c3",
                    name="complete_goal",
                    arguments={"final_summary": "Termine"},
                )
            ],
            [
                ToolCall(
                    id="c4",
                    name="sleep_goal",
                    arguments={"minutes": 5, "reason": "Attente paiement client"},
                )
            ],
        ]
    )

    manager = GoalManager(
        router=router,  # type: ignore[arg-type]
        tool_registry=registry,
        catalog=ModelSelectionCatalog(),
        database=db,
        secret_vault=vault,
        revenue_oracle=oracle,
    )

    goal = manager.start_goal(
        "Genere moi 1 euro",
        revenue_oracle=RevenueOracleConfig(target_eur=1.0, providers=["manual_ledger"]),
    )

    # Attendre la fin de la phase 1 (mise en veille)
    task = manager._bg_tasks[goal.id]
    await asyncio.wait_for(task, timeout=5.0)

    g_sleep = manager.get_goal(goal.id)
    assert g_sleep is not None
    assert g_sleep.status == "sleeping"
    assert g_sleep.wake_at is not None
    assert any(e.kind == "revenue_check" for e in g_sleep.events)
    assert any(e.kind == "sleep" for e in g_sleep.events)

    # Simuler l'echeance depassee + paiement recu -> tick_sleeping_goals reveille l'objectif
    g_sleep.wake_at = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    manager._persist_goal(g_sleep)
    oracle.record_manual_payment(1.50, source="stripe", reference="ch_123", goal_id=goal.id)

    # Preparer le script phase 2 : request_secret -> pause waiting_user
    router._script.append(
        [
            ToolCall(
                id="c5",
                name="request_secret",
                arguments={
                    "key": "payout_iban",
                    "category": "iban",
                    "reason": "IBAN pour virement",
                    "domain": "stripe.com",
                },
            )
        ]
    )
    woken = await manager.tick_sleeping_goals()
    assert goal.id in woken
    await asyncio.wait_for(manager._bg_tasks[goal.id], timeout=5.0)

    g_wait = manager.get_goal(goal.id)
    assert g_wait is not None
    assert g_wait.status == "waiting_user"
    assert g_wait.pending_secret_request is not None
    assert g_wait.pending_secret_request.key == "payout_iban"

    # Soumettre le secret : valeur stockee dans le vault, absente des events/pause_reason, puis pivot_strategy
    router._script.append(
        [
            ToolCall(
                id="c6",
                name="pivot_strategy",
                arguments={"reason": "Test pivot", "new_direction": "Nouvelle offre"},
            )
        ]
    )
    router._script.append(
        [
            ToolCall(
                id="c7",
                name="sleep_goal",
                arguments={"minutes": 10, "reason": "Cycle suivant"},
            )
        ]
    )
    secret_val = "FR7611112222333344445555666"
    g_resumed = manager.submit_goal_secret(
        goal.id,
        GoalSecretSubmitRequest(key="payout_iban", value=secret_val, category="iban", resume=True),
    )
    assert g_resumed is not None
    await asyncio.wait_for(manager._bg_tasks[goal.id], timeout=5.0)

    g_final = manager.get_goal(goal.id)
    assert g_final is not None
    assert g_final.pivot_count == 1
    assert vault.get_secret_value("payout_iban") == secret_val
    assert secret_val not in g_final.model_dump_json()
