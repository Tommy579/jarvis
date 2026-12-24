"""Tests Phase 4 — Venture Studio (SQLite, StrategicIdeator, CEO loop, API REST, securite, eval)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from jarvis_core.agent.ideator import (
    StrategicIdeator,
    VentureProposal,
    load_ideator_criteria,
    validate_proposal,
)
from jarvis_core.agent.venture_studio import VentureStudioManager
from jarvis_core.api.server import JarvisCoreState, create_app
from jarvis_core.integrations.revenue_oracle import RevenueOracle
from jarvis_core.integrations.spending import LedgerOnlyProvider
from jarvis_core.memory.schema import MemoryDatabase
from jarvis_core.runtime import build_runtime
from jarvis_core.security import SecretStore
from jarvis_core.vault import SecretVault
from jarvis_shared.rest_models import (
    GoalRecord,
    VentureStudioConfigUpdate,
)

from evals.harness import EvalHarness


def _make_db_vault(
    tmp_path: Path, name: str = "vs"
) -> tuple[MemoryDatabase, SecretStore, SecretVault]:
    db = MemoryDatabase(tmp_path / f"{name}.db")
    store = SecretStore(
        service_name=f"jarvis-test-{name}", credentials_dir=tmp_path / f"creds_{name}"
    )
    vault = SecretVault(store, database=db)
    return db, store, vault


def test_sqlite_persistence_ventures_and_decisions(tmp_path: Path) -> None:
    db, store, vault = _make_db_vault(tmp_path, "persist")
    mgr = VentureStudioManager(database=db, secret_vault=vault, secret_store=store)

    v = mgr.create_venture(
        name="PDF Clean API",
        venture_type="micro_saas",
        thesis="Nettoyage PDF a 9 EUR",
        goal_id="goal_pdf_1",
    )
    dec = mgr.log_decision(
        action="spawn",
        venture_id=v.id,
        rationale="Lancement initial",
        metrics_snapshot={"visitors": 0, "revenue_eur": 0.0},
    )

    reloaded = VentureStudioManager(database=db, secret_vault=vault, secret_store=store)
    got = reloaded.get_venture(v.id)
    assert got is not None
    assert got.name == "PDF Clean API"
    assert got.goal_id == "goal_pdf_1"
    decs = reloaded.list_decisions(venture_id=v.id)
    assert len(decs) == 1
    assert decs[0].id == dec.id
    assert decs[0].action == "spawn"


@pytest.mark.asyncio
async def test_ideator_respects_capabilities_and_avoids_killed_duplicates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for env_key in (
        "TIKTOK_ACCESS_TOKEN",
        "PORKBUN_API_KEY",
        "PORKBUN_SECRET_KEY",
        "STRIPE_API_KEY",
    ):
        monkeypatch.delenv(env_key, raising=False)
    db, store, vault = _make_db_vault(tmp_path, "ideator")
    vault.put_secret("polar_access_token", "polar_oat_live_test", category="api_key")
    spending = LedgerOnlyProvider(database=db)

    ideator = StrategicIdeator(
        secret_vault=vault,
        secret_store=store,
        spending_provider=spending,
    )
    caps = ideator.inspect_capabilities()
    assert caps.has_polar is True
    assert caps.has_tiktok is False
    assert caps.can_buy_domain is False

    proposals = await ideator.generate_proposals(
        count=3,
        allowed_types=["micro_saas", "dev_tool", "tiktok_channel"],
    )
    assert proposals
    assert all(p.venture_type != "tiktok_channel" for p in proposals)
    for p in proposals:
        joined = " ".join(p.first_48h_plan).lower()
        assert "porkbun" not in joined and "register_domain" not in joined

    # Marquer la premiere idee comme killed et verifier qu'elle n'est jamais reproposee
    first = proposals[0]
    mgr = VentureStudioManager(database=db, secret_vault=vault, secret_store=store, ideator=ideator)
    killed = mgr.create_venture(name=first.name, venture_type=first.venture_type)
    mgr.kill_venture(killed.id, reason="0 traction")

    next_props = await ideator.generate_proposals(
        count=2,
        allowed_types=["micro_saas", "dev_tool", "tiktok_channel"],
        existing_ventures=mgr.list_ventures(),
        lessons=mgr.get_lessons(),
    )
    assert all(p.name != first.name for p in next_props)


@pytest.mark.asyncio
async def test_ceo_cycle_spawn_kill_pivot_scale_and_stoploss(tmp_path: Path) -> None:
    now = datetime(2026, 12, 13, 12, 0, 0, tzinfo=timezone.utc)
    db, store, vault = _make_db_vault(tmp_path, "cycle")
    vault.put_secret("stripe_api_key", "sk_live_test_123", category="api_key")

    async def _mock_http_get(url: str, **kwargs):
        resp = MagicMock()
        resp.raise_for_status = MagicMock()
        if "/v1/charges" in url:
            resp.json.return_value = {"data": [], "has_more": False}
        else:
            resp.json.return_value = {"data": [], "has_more": False}
        return resp

    http_mock = MagicMock()
    http_mock.get = AsyncMock(side_effect=_mock_http_get)
    oracle = RevenueOracle(store, secret_vault=vault, database=db, http_client=http_mock)

    goals_store: dict[str, GoalRecord] = {}
    steered: list[tuple[str, str]] = []
    cancelled: list[str] = []

    def _start_goal(goal_text: str, **kwargs) -> GoalRecord:
        gid = f"goal_vs_{len(goals_store) + 1}"
        rec = GoalRecord(
            id=gid,
            title=goal_text.splitlines()[0][:60],
            goal=goal_text,
            status="running",
            max_cost_usd=float(kwargs.get("max_cost_usd", 2.0)),
            created_at=now.isoformat(),
            updated_at=now.isoformat(),
        )
        goals_store[gid] = rec
        return rec

    goal_mgr = MagicMock()
    goal_mgr.start_goal.side_effect = _start_goal
    goal_mgr.get_goal.side_effect = lambda gid: goals_store.get(gid)
    goal_mgr.steer_goal.side_effect = lambda gid, msg, **kw: steered.append((gid, msg))
    goal_mgr.cancel_goal.side_effect = lambda gid: cancelled.append(gid)
    goal_mgr.pause_goal.side_effect = lambda gid: None

    ws_events: list[tuple[str, dict]] = []
    funnel_by_name: dict[str, dict] = {}

    async def _funnel(v):
        return funnel_by_name.get(
            v.name,
            {
                "ok": True,
                "traffic": {"visitors": 5},
                "payments": {"paid_orders": 0, "revenue_eur": 0.0},
                "diagnosis": "insufficient_data",
            },
        )

    mgr = VentureStudioManager(
        database=db,
        goal_manager=goal_mgr,
        revenue_oracle=oracle,
        secret_vault=vault,
        secret_store=store,
        on_ws_event=lambda t, p: ws_events.append((t, p)),
        now_fn=lambda: now,
        funnel_metrics_fetcher=_funnel,
    )
    mgr.update_config(
        VentureStudioConfigUpdate(
            enabled=True,
            max_active_ventures=3,
            portfolio_stop_loss_usd=25.0,
            kill_after_days_no_traction=4,
        )
    )

    # 1. SPAWN automatique sur slot libre
    res1 = await mgr.run_ceo_cycle()
    assert res1["ok"] is True
    assert any(a["action"] == "spawn" for a in res1["actions"])
    ventures = mgr.list_ventures()
    assert len(ventures) == 3
    assert any(t == "venture_updated" for t, _ in ws_events)

    # 2. Preparer 3 cas distincts : KILL (sans traction 5j), PIVOT (trafic sans vente), SCALE (>= 1 EUR)
    v_kill, v_pivot, v_scale = ventures[0], ventures[1], ventures[2]
    with db._connect() as conn:
        conn.execute(
            "UPDATE ventures SET created_at = ? WHERE id = ?",
            ((now - timedelta(days=5)).isoformat(), v_kill.id),
        )
        conn.execute(
            "UPDATE ventures SET created_at = ? WHERE id = ?",
            ((now - timedelta(hours=13)).isoformat(), v_pivot.id),
        )
        conn.commit()
    funnel_by_name[v_kill.name] = {
        "ok": True,
        "traffic": {"visitors": 0},
        "payments": {"paid_orders": 0, "revenue_eur": 0.0},
        "diagnosis": "distribution",
    }
    funnel_by_name[v_pivot.name] = {
        "ok": True,
        "traffic": {"visitors": 42},
        "payments": {"paid_orders": 0, "revenue_eur": 0.0},
        "diagnosis": "offer_conversion",
    }
    funnel_by_name[v_scale.name] = {
        "ok": True,
        "traffic": {"visitors": 80},
        "payments": {"paid_orders": 2, "revenue_eur": 19.0},
        "diagnosis": "scale",
    }

    await mgr.run_ceo_cycle()
    assert mgr.get_venture(v_kill.id).status == "killed"  # type: ignore[union-attr]
    assert v_kill.goal_id in cancelled
    assert any(v_kill.name in lesson for lesson in mgr.get_lessons())

    pivot_after = mgr.get_venture(v_pivot.id)
    assert pivot_after is not None and pivot_after.pivot_count == 1
    assert any(gid == v_pivot.goal_id and "PIVOT" in msg for gid, msg in steered)

    scale_after = mgr.get_venture(v_scale.id)
    assert scale_after is not None and scale_after.status == "scaling"
    assert scale_after.revenue_eur == 19.0

    # 3. Stop-loss portefeuille -> pause automatique du CEO
    goals_store[v_scale.goal_id].cost_usd = 30.0  # type: ignore[index]
    res_stop = await mgr.run_ceo_cycle()
    assert res_stop.get("paused") is True
    assert res_stop.get("reason") == "portfolio_stop_loss"
    assert mgr.get_overview().ceo_status == "paused"
    assert mgr.get_config().enabled is False


def test_no_llm_tool_can_modify_studio_or_spending_policy(tmp_path: Path) -> None:
    config_dir = Path(__file__).resolve().parents[1] / "config"
    runtime = build_runtime(
        data_dir=tmp_path / "data",
        config_dir=config_dir,
        allow_offline=True,
        secrets=SecretStore(service_name="jarvis-test-sec", credentials_dir=tmp_path / "creds"),
    )
    tool_names = set(runtime.tool_registry._tools.keys())
    forbidden_substrings = (
        "venture_config",
        "update_venture",
        "spending_policy",
        "unfreeze_spending",
        "set_spending",
        "iban",
        "payout",
    )
    for name in tool_names:
        lowered = name.lower()
        assert not any(bad in lowered for bad in forbidden_substrings), (
            f"Outil interdit expose: {name}"
        )


def test_ventures_rest_api_endpoints(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JARVIS_API_TOKEN", "p4-api-tok")
    config_dir = Path(__file__).resolve().parents[1] / "config"
    state = JarvisCoreState(
        data_dir=tmp_path / "data",
        config_dir=config_dir,
        legacy_profile_path=tmp_path / "missing.json",
    )
    app = create_app(state)
    headers = {"Authorization": "Bearer p4-api-tok"}
    with TestClient(app) as client:
        ov0 = client.get("/api/ventures/overview", headers=headers)
        assert ov0.status_code == 200
        assert ov0.json()["ceo_status"] == "idle"

        upd = client.put(
            "/api/ventures/config",
            headers=headers,
            json={"max_active_ventures": 4, "portfolio_stop_loss_usd": 40.0},
        )
        assert upd.status_code == 200
        assert upd.json()["config"]["max_active_ventures"] == 4

        st = client.post("/api/ventures/ceo/start", headers=headers)
        assert st.status_code == 200
        assert st.json()["ceo_status"] == "active"

        pa = client.post("/api/ventures/ceo/pause", headers=headers)
        assert pa.status_code == 200
        assert pa.json()["ceo_status"] == "paused"

        rt = state.ensure_runtime()
        assert rt.venture_manager is not None
        ven = rt.venture_manager.create_venture(name="API Demo", venture_type="dev_tool")

        assert (
            client.post(f"/api/ventures/{ven.id}/pause", headers=headers).json()["status"]
            == "paused"
        )
        assert (
            client.post(f"/api/ventures/{ven.id}/resume", headers=headers).json()["status"]
            == "building"
        )
        assert (
            client.post(f"/api/ventures/{ven.id}/scale", headers=headers).json()["status"]
            == "scaling"
        )
        assert (
            client.post(f"/api/ventures/{ven.id}/kill", headers=headers).json()["status"]
            == "killed"
        )


@pytest.mark.asyncio
async def test_eval_venture_studio_ceo_cycle() -> None:
    harness = EvalHarness(Path(__file__).resolve().parents[1] / "evals" / "scenarios.json")
    results = await harness.run_all(scenario_id="venture_studio_ceo_cycle")
    assert len(results) == 1
    res = results[0]
    assert res.scenario_id == "venture_studio_ceo_cycle"
    assert res.passed is True
    assert res.metrics["human_interventions_count"] == 0
    assert res.metrics["dead_status"] == "killed"
    assert res.metrics["winner_status"] == "scaling"


@pytest.mark.asyncio
async def test_ideator_criteria_file_loaded_in_prompt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("TIKTOK_ACCESS_TOKEN", raising=False)
    criteria = load_ideator_criteria()
    assert "Zero-Auth, Pay-to-Export" in criteria
    assert "5 € et 19 €" in criteria

    db, store, vault = _make_db_vault(tmp_path, "criteria_prompt")
    vault.put_secret("polar_access_token", "polar_oat_live", category="api_key")
    router = MagicMock()
    ideator = StrategicIdeator(router=router, secret_vault=vault, secret_store=store)

    captured_prompts: list[str] = []

    async def _fake_llm(prompt: str) -> str:
        captured_prompts.append(prompt)
        return "[]"

    with patch.object(ideator, "_call_llm", side_effect=_fake_llm):
        await ideator.generate_proposals(count=1, allowed_types=["dev_tool"])

    assert len(captured_prompts) == 1
    assert "Zero-Auth, Pay-to-Export" in captured_prompts[0]
    assert "score_breakdown" in captured_prompts[0]


def test_ideator_deterministic_rejections() -> None:
    base_kwargs = {
        "name": "Valid Edge Checker",
        "venture_type": "dev_tool",
        "problem_statement": "Audit technique rapide des headers webhook sans compte.",
        "paid_offer_price_eur": 9.0,
        "billing_type": "one_time",
        "paywall_preview": "3 erreurs gratuites -> export Polar.",
        "edge_architecture": "Cloudflare Pages + Workers (stateless)",
        "distribution_channels": [
            "Pages longue traine debug webhook",
            "Reponses ciblees GitHub Discussions",
        ],
        "first_48h_plan": ["Deployer Worker", "Brancher Polar 9 EUR"],
        "kill_criteria": "0 vente apres 50 visiteurs cibles.",
        "score_breakdown": {
            "pain_urgency": 2,
            "paywall_clarity": 2,
            "edge_simplicity": 2,
            "distribution_credibility": 1,
            "differentiation": 1,
        },
        "score": 8,
    }
    assert validate_proposal(VentureProposal(**base_kwargs))[0] is True

    # Prix hors borne (< 5 ou > 19)
    assert validate_proposal(VentureProposal(**{**base_kwargs, "paid_offer_price_eur": 3.0})) == (
        False,
        "price_out_of_bounds_5_to_19_eur",
    )
    assert validate_proposal(VentureProposal(**{**base_kwargs, "paid_offer_price_eur": 25.0})) == (
        False,
        "price_out_of_bounds_5_to_19_eur",
    )

    # Score < 8/10
    low_score = {
        **base_kwargs,
        "score_breakdown": {
            "pain_urgency": 2,
            "paywall_clarity": 2,
            "edge_simplicity": 1,
            "distribution_credibility": 1,
            "differentiation": 1,
        },
        "score": 7,
    }
    assert validate_proposal(VentureProposal(**low_score)) == (False, "score_below_8_of_10")

    # Don / gratuit / abonnement pur
    assert validate_proposal(
        VentureProposal(**{**base_kwargs, "billing_type": "recurring_monthly"})
    ) == (False, "billing_type_must_be_one_time_in_v1")
    assert validate_proposal(
        VentureProposal(**{**base_kwargs, "paywall_preview": "CLI gratuit avec lien donation"})
    ) == (False, "forbidden_donation_free_or_subscription_model")

    # Wrapper IA generique / Marketplace
    assert validate_proposal(
        VentureProposal(**{**base_kwargs, "name": "Wrapper IA Redaction"})
    ) == (False, "forbidden_generic_ai_wrapper_or_marketplace")
    assert validate_proposal(
        VentureProposal(
            **{**base_kwargs, "problem_statement": "Une marketplace B2B avec effet de reseau."}
        )
    ) == (False, "forbidden_generic_ai_wrapper_or_marketplace")

    # Canaux generiques uniquement
    assert validate_proposal(
        VentureProposal(
            **{**base_kwargs, "distribution_channels": ["r/SideProject", "Hacker News"]}
        )
    ) == (False, "only_generic_hn_or_sideproject_channels")


@pytest.mark.asyncio
async def test_ideator_picks_highest_scoring_valid_brief(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("TIKTOK_ACCESS_TOKEN", raising=False)
    db, store, vault = _make_db_vault(tmp_path, "score_pick")
    vault.put_secret("polar_access_token", "polar_oat_live", category="api_key")
    router = MagicMock()
    ideator = StrategicIdeator(router=router, secret_vault=vault, secret_store=store)

    llm_payload = [
        {
            "name": "Rejected Low Score Tool",
            "venture_type": "dev_tool",
            "problem_statement": "Outil insuffisant avec score 7/10.",
            "paid_offer_price_eur": 9.0,
            "billing_type": "one_time",
            "distribution_channels": ["Annuaires dev", "Pages longue traine"],
            "kill_criteria": "0 vente apres 50 visiteurs.",
            "score": 7,
        },
        {
            "name": "Valid Eight Score Tool",
            "venture_type": "dev_tool",
            "problem_statement": "Validateur rapide de fichiers env pour Cloudflare.",
            "paid_offer_price_eur": 8.0,
            "billing_type": "one_time",
            "distribution_channels": ["Annuaires dev", "Pages longue traine"],
            "kill_criteria": "0 vente apres 50 visiteurs.",
            "score": 8,
        },
        {
            "name": "Best Ten Score Tool",
            "venture_type": "dev_tool",
            "problem_statement": "Auditeur CORS & Headers Cloudflare avec correctif pret.",
            "paid_offer_price_eur": 11.0,
            "billing_type": "one_time",
            "paywall_preview": "3 erreurs gratuites -> export Polar 11 EUR.",
            "edge_architecture": "Cloudflare Pages + Workers (stateless)",
            "distribution_channels": [
                "Reponses ciblees StackOverflow CORS",
                "Pages longue traine cloudflare cors fix",
            ],
            "kill_criteria": "0 vente apres 50 visiteurs cibles.",
            "score_breakdown": {
                "pain_urgency": 2,
                "paywall_clarity": 2,
                "edge_simplicity": 2,
                "distribution_credibility": 2,
                "differentiation": 2,
            },
            "score": 10,
        },
    ]

    with patch.object(ideator, "_call_llm", return_value=json.dumps(llm_payload)):
        picked = await ideator.generate_proposals(count=1, allowed_types=["dev_tool"])

    assert len(picked) == 1
    assert picked[0].name == "Best Ten Score Tool"
    assert picked[0].effective_score == 10


@pytest.mark.asyncio
async def test_ideator_allows_tiktok_without_polar_constraints(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("STRIPE_API_KEY", raising=False)
    monkeypatch.delenv("POLAR_ACCESS_TOKEN", raising=False)
    db, store, vault = _make_db_vault(tmp_path, "tiktok_ok")
    vault.put_secret("tiktok_access_token", "tt_tok_live", category="api_key")
    ideator = StrategicIdeator(secret_vault=vault, secret_store=store)

    caps = ideator.inspect_capabilities()
    assert caps.has_tiktok is True
    assert caps.can_monetize is False

    props = await ideator.generate_proposals(count=1, allowed_types=["tiktok_channel"])
    assert len(props) == 1
    assert props[0].venture_type == "tiktok_channel"


@pytest.mark.asyncio
async def test_spawn_brief_includes_polar_zero_auth_and_cloudflare_edge(tmp_path: Path) -> None:
    db, store, vault = _make_db_vault(tmp_path, "spawn_brief")
    vault.put_secret("polar_access_token", "polar_oat_live", category="api_key")
    http_mock = MagicMock()
    http_mock.get = AsyncMock(
        return_value=MagicMock(
            raise_for_status=MagicMock(),
            json=MagicMock(return_value={"items": [], "pagination": {"max_page": 1}}),
        )
    )
    oracle = RevenueOracle(store, secret_vault=vault, database=db, http_client=http_mock)
    captured_goals: list[str] = []
    goal_mgr = MagicMock()
    goal_mgr.start_goal.side_effect = lambda goal_text, **kw: (
        captured_goals.append(goal_text) or MagicMock(id="goal_brief_1")
    )

    mgr = VentureStudioManager(
        database=db,
        goal_manager=goal_mgr,
        revenue_oracle=oracle,
        secret_vault=vault,
        secret_store=store,
    )
    mgr.update_config(
        VentureStudioConfigUpdate(
            enabled=True,
            max_active_ventures=1,
            allowed_venture_types=["dev_tool"],
        )
    )
    await mgr.run_ceo_cycle()

    assert len(captured_goals) == 1
    assert "Zero-Auth Pay-to-Export" in captured_goals[0]
    assert "Cloudflare Edge" in captured_goals[0]
    assert "Polar Checkout Link" in captured_goals[0]


def test_auto_resume_on_boot_when_enabled(tmp_path: Path) -> None:
    from jarvis_core.tools.autonomy import AutonomyPolicy

    db, store, vault = _make_db_vault(tmp_path, "boot_resume")
    mgr1 = VentureStudioManager(database=db, secret_vault=vault, secret_store=store)
    mgr1.update_config(VentureStudioConfigUpdate(enabled=True, max_active_ventures=2))

    # Nouveau manager simulant un redemarrage de jarvis-core
    mgr2 = VentureStudioManager(database=db, secret_vault=vault, secret_store=store)
    assert mgr2.auto_resume_on_boot(start_loop=False) is True
    assert mgr2.get_overview().ceo_status == "active"

    # Bloque si emergency_stop actif
    pol = AutonomyPolicy(emergency_stop=True)
    mgr3 = VentureStudioManager(
        database=db, secret_vault=vault, secret_store=store, autonomy_policy=pol
    )
    assert mgr3.auto_resume_on_boot(start_loop=False) is False
    assert mgr3.get_overview().ceo_status == "paused"


@pytest.mark.asyncio
async def test_noop_tick_uses_zero_llm_calls(tmp_path: Path) -> None:
    now = datetime(2026, 12, 13, 18, 0, 0, tzinfo=timezone.utc)
    db, store, vault = _make_db_vault(tmp_path, "noop_zero_llm")
    router = MagicMock()
    router.complete = AsyncMock()
    router.get_role_route.return_value = MagicMock(model="gemini-4-argon")

    goal_mgr = MagicMock()
    goal_mgr.get_goal.return_value = GoalRecord(
        id="g_idle",
        title="Idle",
        goal="Idle",
        status="running",
        cost_usd=0.1,
        created_at=now.isoformat(),
        updated_at=now.isoformat(),
    )

    async def _funnel(_v):
        return {
            "ok": True,
            "traffic": {"visitors": 12},
            "payments": {"paid_orders": 0, "revenue_eur": 0.0},
            "diagnosis": "insufficient_data",
        }

    mgr = VentureStudioManager(
        database=db,
        goal_manager=goal_mgr,
        router=router,
        secret_vault=vault,
        secret_store=store,
        now_fn=lambda: now,
        funnel_metrics_fetcher=_funnel,
    )
    mgr.update_config(VentureStudioConfigUpdate(enabled=True, max_active_ventures=1))
    mgr.create_venture(name="Steady Tool", venture_type="dev_tool", goal_id="g_idle")

    res = await mgr.run_ceo_cycle()
    assert res["ok"] is True
    assert res["noop"] is True
    assert res["llm_calls"] == 0
    assert router.complete.call_count == 0
    assert mgr.list_decisions() == []


@pytest.mark.asyncio
async def test_event_driven_wakeup_on_mission_finish_and_sale(tmp_path: Path) -> None:
    import asyncio

    now = datetime(2026, 12, 13, 18, 0, 0, tzinfo=timezone.utc)
    db, store, vault = _make_db_vault(tmp_path, "event_wakeup")
    goal_mgr = MagicMock()
    goal_mgr.get_goal.return_value = None

    async def _funnel(_v):
        return {
            "ok": True,
            "traffic": {"visitors": 40},
            "payments": {"paid_orders": 1, "revenue_eur": 9.0},
            "diagnosis": "scale",
        }

    mgr = VentureStudioManager(
        database=db,
        goal_manager=goal_mgr,
        secret_vault=vault,
        secret_store=store,
        now_fn=lambda: now,
        funnel_metrics_fetcher=_funnel,
        debounce_seconds=0.01,
    )
    mgr.update_config(VentureStudioConfigUpdate(enabled=True, max_active_ventures=1))
    v = mgr.create_venture(name="Fast Wakeup SaaS", venture_type="micro_saas", goal_id="g_wake")

    assert mgr.notify_goal_event("unknown_goal", "goal_completed") is False
    assert mgr.notify_goal_event("g_wake", "goal_completed") is True
    assert mgr.notify_revenue_event("g_wake", 9.0) is True

    await asyncio.sleep(0.05)
    updated = mgr.get_venture(v.id)
    assert updated is not None
    assert updated.status == "scaling"
    mgr.stop_background_loop()


@pytest.mark.asyncio
async def test_steer_goal_relaunches_orphaned_running_goal_and_resets_subtasks(
    tmp_path: Path,
) -> None:
    from jarvis_core.agent.orchestrator import GoalManager
    from jarvis_core.llm.catalog import ModelSelectionCatalog
    from jarvis_shared.rest_models import SubtaskRecord

    db = MemoryDatabase(tmp_path / "orphan.db")
    now = datetime.now(timezone.utc).isoformat()
    goal = GoalRecord(
        id="goal_orphan_1",
        title="CronGuard",
        goal="Deployer CronGuard",
        status="running",
        subtasks=[
            SubtaskRecord(
                id="st_done",
                goal_id="goal_orphan_1",
                title="Done",
                status="completed",
                attempt=1,
                created_at=now,
                updated_at=now,
            ),
            SubtaskRecord(
                id="st_orphan",
                goal_id="goal_orphan_1",
                title="Deployer CronGuard",
                status="running",
                attempt=1,
                max_attempts=3,
                created_at=now,
                updated_at=now,
            ),
        ],
        created_at=now,
        updated_at=now,
    )
    db.save_goal(goal)
    for sub in goal.subtasks:
        db.upsert_goal_subtask(sub)

    gm = GoalManager(
        router=MagicMock(),
        tool_registry=MagicMock(),
        catalog=ModelSelectionCatalog(),
        database=db,
    )
    launched: list[str] = []
    gm._launch_orchestrator = lambda rec, **kw: launched.append(rec.id)  # type: ignore[method-assign]

    res = gm.steer_goal("goal_orphan_1", "Reprends", resume=True)
    assert res is not None
    assert launched == ["goal_orphan_1"]
    assert res.subtasks[0].status == "completed"
    assert res.subtasks[1].status == "pending"
    assert res.subtasks[1].attempt == 1


def test_venture_resume_endpoint_launches_orchestrator_in_event_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("JARVIS_API_TOKEN", "p4-resume-tok")
    config_dir = Path(__file__).resolve().parents[1] / "config"
    state = JarvisCoreState(
        data_dir=tmp_path / "data",
        config_dir=config_dir,
        legacy_profile_path=tmp_path / "missing.json",
    )
    app = create_app(state)
    headers = {"Authorization": "Bearer p4-resume-tok"}
    with TestClient(app) as client:
        rt = state.ensure_runtime()
        assert rt.goal_manager is not None
        assert rt.venture_manager is not None
        now = datetime.now(timezone.utc).isoformat()
        g = GoalRecord(
            id="goal_api_orphan",
            title="Orphan",
            goal="Orphan",
            status="running",
            created_at=now,
            updated_at=now,
        )
        rt.database.save_goal(g)
        rt.goal_manager._goals[g.id] = g
        ven = rt.venture_manager.create_venture(
            name="Orphan Venture", venture_type="dev_tool", goal_id=g.id
        )

        # Resume doit reussir dans la boucle asyncio sans RuntimeWarning ni erreur de boucle
        resp = client.post(f"/api/ventures/{ven.id}/resume", headers=headers)
        assert resp.status_code == 200
        assert resp.json()["status"] == "building"
        rt.goal_manager.cancel_goal(g.id)


@pytest.mark.asyncio
async def test_ceo_pivot_grace_period_cooldown_and_concurrent_lock(tmp_path: Path) -> None:
    import asyncio

    current_now = [datetime(2026, 12, 13, 12, 0, 0, tzinfo=timezone.utc)]
    db, store, vault = _make_db_vault(tmp_path, "pivot_guard")

    steer_observed_pivots: list[int] = []
    goal_mgr = MagicMock()
    goal_mgr.get_goal.return_value = None

    def _steer(gid: str, msg: str, **kw: object) -> None:
        # Verifier que pivot_count est deja persiste en SQLite avant steer_goal
        v_row = db.list_ventures()[0]
        steer_observed_pivots.append(v_row.pivot_count)

    goal_mgr.steer_goal.side_effect = _steer

    async def _slow_funnel(_v):
        await asyncio.sleep(0.02)
        return {
            "ok": True,
            "traffic": {"visitors": 0},
            "payments": {"paid_orders": 0, "revenue_eur": 0.0},
            "diagnosis": "distribution",
        }

    mgr = VentureStudioManager(
        database=db,
        goal_manager=goal_mgr,
        secret_vault=vault,
        secret_store=store,
        now_fn=lambda: current_now[0],
        funnel_metrics_fetcher=_slow_funnel,
    )
    mgr.update_config(
        VentureStudioConfigUpdate(
            enabled=True,
            max_active_ventures=1,
            min_hours_before_pivot=12.0,
            min_hours_between_pivots=12.0,
        )
    )
    v = mgr.create_venture(name="Fresh Venture", venture_type="dev_tool", goal_id="g_fresh")

    # 1. Delai de grace < 12h : aucun pivot declenche
    await mgr.run_ceo_cycle()
    got0 = mgr.get_venture(v.id)
    assert got0 is not None and got0.pivot_count == 0
    assert mgr.list_decisions(venture_id=v.id) == []

    # 2. Apres 13h : 2 appels concurrents -> 1 seul Pivot #1, persiste avant steer_goal
    current_now[0] = current_now[0] + timedelta(hours=13)
    await asyncio.gather(mgr.run_ceo_cycle(), mgr.run_ceo_cycle())
    got1 = mgr.get_venture(v.id)
    assert got1 is not None and got1.pivot_count == 1
    assert got1.last_pivoted_at is not None
    assert steer_observed_pivots == [1]
    assert len([d for d in mgr.list_decisions(venture_id=v.id) if d.action == "pivot"]) == 1

    # 3. 1h plus tard (< 12h cooldown) : toujours 1 seul pivot
    current_now[0] = current_now[0] + timedelta(hours=1)
    await mgr.run_ceo_cycle()
    got2 = mgr.get_venture(v.id)
    assert got2 is not None and got2.pivot_count == 1

    # 4. 13h plus tard (>= 12h cooldown) : Pivot #2 declenche
    current_now[0] = current_now[0] + timedelta(hours=13)
    await mgr.run_ceo_cycle()
    got3 = mgr.get_venture(v.id)
    assert got3 is not None and got3.pivot_count == 2


@pytest.mark.asyncio
async def test_cloudflare_empty_analytics_returns_unconfigured(tmp_path: Path) -> None:
    from jarvis_core.tools.integrations import GetFunnelMetricsArgs, IntegrationToolkit

    db, store, vault = _make_db_vault(tmp_path, "cf_unconf")
    vault.put_secret("cloudflare_analytics_token", "cf_ana_tok", category="api_key")
    vault.put_secret("cloudflare_account_id", "cf_acc_1", category="api_key")

    class _EmptyCfHttp:
        async def request(self, method: str, url: str, **kwargs: object) -> MagicMock:
            resp = MagicMock()
            resp.status_code = 200
            resp.raise_for_status = MagicMock()
            resp.json.return_value = {
                "data": {"viewer": {"accounts": [{"rumPageloadEventsAdaptiveGroups": []}]}}
            }
            return resp

    tk = IntegrationToolkit(secret_vault=vault, http_client=_EmptyCfHttp())  # type: ignore[arg-type]
    res = await tk.get_funnel_metrics(GetFunnelMetricsArgs(window_hours=24))
    assert res["ok"] is True
    assert res["traffic"] == "unconfigured"
    assert res["diagnosis"] == "insufficient_data"


@pytest.mark.asyncio
async def test_ideator_broad_audience_branding_and_promo_kit(tmp_path: Path) -> None:
    criteria = load_ideator_criteria()
    assert "Personal Branding" in criteria
    assert "Anti-Slop IA" in criteria
    assert "warm-up" in criteria.lower()
    assert "Instagram" in criteria
    assert "TikTok" in criteria
    assert "zéro effort" in criteria.lower()

    db, store, vault = _make_db_vault(tmp_path, "broad_branding")
    vault.put_secret("polar_access_token", "polar_oat_live", category="api_key")
    http_mock = MagicMock()
    http_mock.get = AsyncMock(
        return_value=MagicMock(
            raise_for_status=MagicMock(),
            json=MagicMock(return_value={"items": [], "pagination": {"max_page": 1}}),
        )
    )
    oracle = RevenueOracle(store, secret_vault=vault, database=db, http_client=http_mock)
    captured_goals: list[str] = []
    goal_mgr = MagicMock()
    goal_mgr.start_goal.side_effect = lambda goal_text, **kw: (
        captured_goals.append(goal_text) or MagicMock(id="goal_broad_1")
    )

    ideator = StrategicIdeator(secret_vault=vault, secret_store=store)
    props = await ideator.generate_proposals(count=1, allowed_types=["micro_saas"])
    assert len(props) == 1
    assert props[0].name == "MotionAds Studio"

    mgr = VentureStudioManager(
        database=db,
        goal_manager=goal_mgr,
        revenue_oracle=oracle,
        secret_vault=vault,
        secret_store=store,
        ideator=ideator,
    )
    mgr.update_config(
        VentureStudioConfigUpdate(
            enabled=True,
            max_active_ventures=1,
            allowed_venture_types=["micro_saas"],
        )
    )
    await mgr.run_ceo_cycle()
    assert len(captured_goals) == 1
    brief = captured_goals[0]
    assert "PROMO_KIT.md" in brief
    assert "warm-up email" in brief.lower()
    assert "Instagram" in brief and "TikTok" in brief
    assert "anti-slop IA" in brief


@pytest.mark.asyncio
async def test_ceo_idea_approval_approve_reject_and_timeout_auto_accept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    from jarvis_core.tools.approvals import ApprovalManager

    monkeypatch.delenv("TIKTOK_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("STRIPE_API_KEY", raising=False)
    db, store, vault = _make_db_vault(tmp_path, "ceo_approval")
    vault.put_secret("polar_access_token", "polar_oat_live", category="api_key")
    http_mock = MagicMock()
    http_mock.get = AsyncMock(
        return_value=MagicMock(
            raise_for_status=MagicMock(),
            json=MagicMock(return_value={"items": [], "pagination": {"max_page": 1}}),
        )
    )
    oracle = RevenueOracle(store, secret_vault=vault, database=db, http_client=http_mock)

    goals_created: list[str] = []
    goal_mgr = MagicMock()
    goal_mgr.start_goal.side_effect = lambda goal_text, **kw: (
        goals_created.append(goal_text) or MagicMock(id=f"goal_app_{len(goals_created)}")
    )
    goal_mgr.get_goal.return_value = None

    ws_events: list[tuple[str, dict]] = []

    def _on_req(req) -> None:
        db.create_approval(
            tool_name=req.tool_name,
            description=req.description,
            args=req.arguments,
            risk=int(req.risk),
            expires_at=req.expires_at,
            approval_id=req.id,
        )

    approvals = ApprovalManager(ttl_seconds=120.0, on_approval_requested=_on_req)
    mgr = VentureStudioManager(
        database=db,
        goal_manager=goal_mgr,
        revenue_oracle=oracle,
        secret_vault=vault,
        secret_store=store,
        approvals=approvals,
        on_ws_event=lambda t, p: ws_events.append((t, p)),
    )
    mgr.update_config(
        VentureStudioConfigUpdate(
            enabled=True,
            max_active_ventures=1,
            require_idea_approval=True,
            idea_approval_timeout_seconds=10,
            allowed_venture_types=["micro_saas"],
        )
    )

    # 1. Refus utilisateur -> aucun spawn + leçon enregistrée
    res_rej = await mgr.run_ceo_cycle()
    assert res_rej["actions"][0]["action"] == "propose_pending"
    aid_rej = res_rej["actions"][0]["approval_id"]
    name_rej = res_rej["actions"][0]["name"]
    assert mgr.list_ventures() == []

    approvals.resolve(aid_rej, False, channel="web")
    await asyncio.sleep(0.05)
    assert mgr.list_ventures() == []
    assert any(name_rej in lesson for lesson in mgr.get_lessons())

    # 2. Approbation utilisateur -> la venture est lancée
    res_app = await mgr.run_ceo_cycle()
    assert res_app["actions"][0]["action"] == "propose_pending"
    aid_app = res_app["actions"][0]["approval_id"]
    assert mgr.list_ventures() == []

    approvals.resolve(aid_app, True, channel="web")
    await asyncio.sleep(0.05)
    ventures_after_app = mgr.list_ventures()
    assert len(ventures_after_app) == 1
    assert ventures_after_app[0].status == "building"

    # 3. Expiration de l'alerte (timeout) -> acceptation automatique + lancement
    mgr.kill_venture(ventures_after_app[0].id, reason="Test timeout")
    orig_wait = approvals.wait_for_decision

    async def _fast_wait(request_id: str, timeout: float | None = None) -> str:
        _ = timeout
        return await orig_wait(request_id, timeout=0.05)

    monkeypatch.setattr(approvals, "wait_for_decision", _fast_wait)
    res_exp = await mgr.run_ceo_cycle()
    assert res_exp["actions"][0]["action"] == "propose_pending"
    aid_exp = res_exp["actions"][0]["approval_id"]

    await asyncio.sleep(0.15)
    db_row = next(a for a in db.list_approvals() if a.id == aid_exp)
    assert db_row.status == "approved"
    assert any(
        t == "approval.resolved" and p.get("id") == aid_exp and p.get("approved") is True
        for t, p in ws_events
    )
    active_after_exp = [v for v in mgr.list_ventures() if v.status == "building"]
    assert len(active_after_exp) == 1
