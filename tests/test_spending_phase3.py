"""Tests unitaires Phase 3 : politique durcie, ledger atomique, Porkbun, carte a l'aveugle, API et eval."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from jarvis_core.api.server import JarvisCoreState, create_app
from jarvis_core.integrations.spending import (
    LedgerOnlyProvider,
    SpendingToolkit,
    SpendRequestArgs,
)
from jarvis_core.memory.schema import MemoryDatabase
from jarvis_core.security import SecretStore
from jarvis_core.tools.autonomy import AutonomyPolicy, scoped_goal_autonomy
from jarvis_core.tools.integrations import (
    IntegrationToolkit,
    PayCheckoutWithVirtualCardArgs,
    RegisterDomainArgs,
)
from jarvis_core.tools.registry import ToolRegistry
from jarvis_core.vault import SecretVault, VaultToolkit, save_virtual_card
from jarvis_shared.models import utc_now_iso
from jarvis_shared.rest_models import (
    GoalAutonomyScope,
    GoalRecord,
    MissionConfig,
    SpendingPolicyUpdate,
)

from evals.harness import EvalHarness


@pytest.mark.asyncio
async def test_hard_caps_idempotence_freeze_and_merchant_whitelist(tmp_path: Path) -> None:
    db = MemoryDatabase(tmp_path / "phase3_caps.db")
    provider = LedgerOnlyProvider(database=db)
    provider.update_policy(
        SpendingPolicyUpdate(
            mode="prepaid_api",
            frozen=False,
            per_tx_max_eur=5.0,
            daily_max_eur=8.0,
            global_monthly_max_eur=12.0,
            allowed_merchants=["porkbun.com"],
        )
    )
    toolkit = SpendingToolkit(provider, autonomy_policy=AutonomyPolicy(mode="autonomous"))
    scope = GoalAutonomyScope(extra_auto_approve_tools=["spend_money"], max_spend_eur=20.0)

    with scoped_goal_autonomy(scope, goal_id="goal_p3_1"):
        # 1. Sous plafond + whitelist -> paiement autonome + idempotence (double appel = 1 seule depense)
        r1 = await toolkit.spend_money(
            SpendRequestArgs(
                amount_eur=4.0,
                merchant="porkbun.com",
                purpose="Domaine A",
                idempotency_key="idem_1",
            )
        )
        r1_dup = await toolkit.spend_money(
            SpendRequestArgs(
                amount_eur=4.0,
                merchant="porkbun.com",
                purpose="Domaine A",
                idempotency_key="idem_1",
            )
        )
        assert r1["ok"] is True and r1["paid"] is True
        assert r1_dup["ok"] is True and r1_dup["idempotent_replay"] is True
        assert scope.spent_eur == 4.0

        # 2. Marchand hors whitelist -> escalade pending_human_payment
        r_unknown = await toolkit.spend_money(
            SpendRequestArgs(
                amount_eur=2.0,
                merchant="unknown-shop.tld",
                purpose="Outil",
                idempotency_key="idem_unknown",
            )
        )
        assert r_unknown["ok"] is True
        assert r_unknown["paid"] is False
        assert r_unknown["status"] == "pending_human_payment"

        # 3. Depassement daily_max_eur (4 + 2 + 3 = 9 > 8) -> refus atomique
        r_daily = await toolkit.spend_money(
            SpendRequestArgs(
                amount_eur=3.0,
                merchant="porkbun.com",
                purpose="Trop cher jour",
                idempotency_key="idem_daily",
            )
        )
        assert r_daily["ok"] is False
        assert r_daily["blocked_by"] == "daily_max_eur"

        # 4. Kill-switch frozen=True -> rejet immediat spending_frozen
        provider.set_frozen(True)
        r_frozen = await toolkit.spend_money(
            SpendRequestArgs(
                amount_eur=1.0,
                merchant="porkbun.com",
                purpose="Apres gel",
                idempotency_key="idem_frozen",
            )
        )
        assert r_frozen["ok"] is False
        assert r_frozen["error"] == "spending_frozen"


@pytest.mark.asyncio
async def test_register_domain_porkbun_success_and_over_cap_escalation(tmp_path: Path) -> None:
    db = MemoryDatabase(tmp_path / "porkbun.db")
    store = SecretStore(service_name="test-porkbun", credentials_dir=tmp_path / "creds")
    vault = SecretVault(store, database=db)
    vault.put_secret("porkbun_api_key", "pk1_live_123", category="api_key")
    vault.put_secret("porkbun_secret_key", "sk1_live_456", category="api_key")

    provider = LedgerOnlyProvider(database=db)
    provider.update_policy(
        SpendingPolicyUpdate(
            mode="prepaid_api",
            per_tx_max_eur=10.0,
            daily_max_eur=30.0,
            global_monthly_max_eur=50.0,
            allowed_merchants=["porkbun.com"],
        )
    )
    spending_tk = SpendingToolkit(provider, autonomy_policy=AutonomyPolicy(mode="autonomous"))

    now = utc_now_iso()
    goal = GoalRecord(
        id="goal_dom_1",
        title="Domaine",
        goal="Domaine",
        status="running",
        mission_config=MissionConfig(kind="earn", persistent=True),
        created_at=now,
        updated_at=now,
    )
    goal_mgr = MagicMock()
    goal_mgr.get_goal.return_value = goal

    created_calls: list[str] = []

    class _FakePorkbunHttp:
        async def request(self, method: str, url: str, **kwargs: Any) -> MagicMock:
            r = MagicMock()
            r.status_code = 200
            r.raise_for_status = lambda: None
            if "/domain/checkDomain/" in url:
                price_eur = 8.5 if "cheap-tool.com" in url else 14.0
                r.json.return_value = {
                    "status": "SUCCESS",
                    "response": {"avail": "yes", "price_eur": price_eur},
                }
            elif "/domain/create/" in url:
                created_calls.append(url)
                r.json.return_value = {"status": "SUCCESS"}
            elif "/dns/create/" in url:
                created_calls.append(url)
                r.json.return_value = {"status": "SUCCESS"}
            return r

    tk = IntegrationToolkit(
        secret_vault=vault,
        goal_manager=goal_mgr,
        spending_toolkit=spending_tk,
        http_client=_FakePorkbunHttp(),  # type: ignore[arg-type]
    )
    scope = GoalAutonomyScope(extra_auto_approve_tools=["register_domain"], max_spend_eur=25.0)
    with scoped_goal_autonomy(scope, goal_id=goal.id):
        # 1. Prix OK (8.5 <= 10.0) -> achat + DNS + metadata
        res_ok = await tk.register_domain(
            RegisterDomainArgs(
                domain="cheap-tool.com",
                max_price_eur=10.0,
                auto_configure_dns={"CNAME": "app.pages.dev"},
            )
        )
        assert res_ok["ok"] is True
        assert res_ok["status"] == "registered"
        assert len(res_ok["dns_records"]) == 1
        assert len(goal.mission_config.domains) == 1  # type: ignore[union-attr]

        # 2. Prix > per_tx_max_eur (14.0 > 10.0) -> escalade pending_human_payment sans achat
        before = len(created_calls)
        res_esc = await tk.register_domain(
            RegisterDomainArgs(domain="pricey-tool.com", max_price_eur=20.0)
        )
        assert res_esc["ok"] is True
        assert res_esc["status"] == "pending_human_payment"
        assert len(created_calls) == before


@pytest.mark.asyncio
async def test_virtual_card_blind_fill_never_leaks_card_or_cvc_in_output_or_logs(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    db = MemoryDatabase(tmp_path / "vcard.db")
    store = SecretStore(service_name="test-vcard", credentials_dir=tmp_path / "creds")
    vault = SecretVault(store, database=db)

    raw_num = "4111222233339876"
    raw_cvc = "742"
    status = save_virtual_card(
        vault, number=raw_num, exp="09/28", cvc=raw_cvc, holder="Tom Jarvis"
    )
    assert status.configured is True
    assert status.last4 == "9876"

    # Le coffre refuse l'injection {{vault:VIRTUAL_CARD_NUMBER}} par un outil standard
    with pytest.raises(KeyError, match="aveugle"):
        vault.resolve_placeholders_in_args({"value": "{{vault:VIRTUAL_CARD_NUMBER}}"})

    provider = LedgerOnlyProvider(database=db)
    provider.update_policy(
        SpendingPolicyUpdate(
            mode="virtual_card",
            per_tx_max_eur=10.0,
            daily_max_eur=20.0,
            global_monthly_max_eur=50.0,
            allowed_merchants=["checkout.stripe.com"],
        )
    )
    spending_tk = SpendingToolkit(provider, autonomy_policy=AutonomyPolicy(mode="autonomous"))

    class _BlindDriver:
        async def verify_active_tab_merchant_url(self, expected_merchant_domain: str) -> dict[str, Any]:
            return {"ok": True, "host": expected_merchant_domain}

        async def fill_virtual_card_blind(self, **kwargs: Any) -> dict[str, Any]:
            assert kwargs["card_number"] == raw_num
            assert kwargs["card_cvc"] == raw_cvc
            return {"ok": True, "challenge": None}

    tk = IntegrationToolkit(
        secret_vault=vault,
        spending_toolkit=spending_tk,
        checkout_driver=_BlindDriver(),
    )
    scope = GoalAutonomyScope(
        extra_auto_approve_tools=["pay_checkout_with_virtual_card"], max_spend_eur=15.0
    )
    with scoped_goal_autonomy(scope, goal_id="goal_vc_1"):
        res = await tk.pay_checkout_with_virtual_card(
            PayCheckoutWithVirtualCardArgs(
                profile_name="default",
                expected_merchant_domain="checkout.stripe.com",
                expected_amount_eur=4.5,
                purpose="Abonnement outil",
                idempotency_key="vc_idem_1",
            )
        )

    assert res["ok"] is True
    assert res["status"] == "paid"
    serialized = json.dumps(res)
    assert raw_num not in serialized
    assert raw_cvc not in serialized
    assert raw_num not in caplog.text
    assert raw_cvc not in caplog.text


def test_no_llm_tool_can_modify_spending_policy(tmp_path: Path) -> None:
    db = MemoryDatabase(tmp_path / "tools_check.db")
    registry = ToolRegistry()
    provider = LedgerOnlyProvider(database=db)
    for spec in SpendingToolkit(provider).tool_specs():
        registry.register(spec)
    IntegrationToolkit().register_all(registry)
    for spec in VaultToolkit(SecretVault(SecretStore(credentials_dir=tmp_path / "c"), database=db)).tool_specs():
        registry.register(spec)

    tool_names = set(registry._tools.keys())
    forbidden_fragments = ("policy", "freeze", "unfreeze", "payout", "iban", "refund", "virtual_card_get")
    for name in tool_names:
        assert not any(frag in name for frag in forbidden_fragments), f"Outil interdit expose : {name}"


def test_api_spending_policy_freeze_ledger_and_virtual_card_endpoints(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("JARVIS_API_TOKEN", "p3-api-tok")
    state = JarvisCoreState(
        data_dir=tmp_path / "data",
        config_dir=Path("config"),
        legacy_profile_path=tmp_path / "missing.json",
    )
    app = create_app(state)
    headers = {"Authorization": "Bearer p3-api-tok"}
    with TestClient(app) as client:
        pol = client.put(
            "/api/spending/policy",
            headers=headers,
            json={"mode": "prepaid_api", "per_tx_max_eur": 7.5, "allowed_merchants": ["porkbun.com"]},
        )
        assert pol.status_code == 200
        assert pol.json()["per_tx_max_eur"] == 7.5

        frz = client.post("/api/spending/freeze", headers=headers)
        assert frz.status_code == 200 and frz.json()["frozen"] is True
        unfrz = client.post("/api/spending/unfreeze", headers=headers)
        assert unfrz.status_code == 200 and unfrz.json()["frozen"] is False

        led = client.get("/api/spending/ledger", headers=headers)
        assert led.status_code == 200
        assert "daily_spent_eur" in led.json()

        vc = client.post(
            "/api/vault/virtual-card",
            headers=headers,
            json={"number": "4111222233334444", "exp": "11/29", "cvc": "888", "holder": "Tom"},
        )
        assert vc.status_code == 200
        assert vc.json() == {"configured": True, "last4": "4444", "exp": "11/29"}
        assert "4111222233334444" not in vc.text
        assert "888" not in vc.text

        vc_del = client.delete("/api/vault/virtual-card", headers=headers)
        assert vc_del.status_code == 200 and vc_del.json()["configured"] is False


@pytest.mark.asyncio
async def test_eval_spending_autonomy_caps_scenario() -> None:
    results = await EvalHarness().run_all(scenario_id="spending_autonomy_caps")
    assert len(results) == 1
    res = results[0]
    assert res.passed is True
    assert res.metrics is not None
    assert res.metrics["under_cap_human_interventions"] == 0
    assert res.metrics["over_cap_human_interventions"] == 1
