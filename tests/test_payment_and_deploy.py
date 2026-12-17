"""Tests unitaires pour create_payment_offer (Stripe/Polar) et deploy_project (Cloudflare/Vercel)."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from jarvis_core.memory.schema import MemoryDatabase
from jarvis_core.security import SecretStore
from jarvis_core.tools.autonomy import scoped_goal_autonomy
from jarvis_core.tools.integrations import (
    CreatePaymentOfferArgs,
    DeployProjectArgs,
    IntegrationToolkit,
)
from jarvis_core.tools.registry import ToolRegistry
from jarvis_core.vault import SecretVault
from jarvis_shared.models import utc_now_iso
from jarvis_shared.rest_models import GoalAutonomyScope, GoalRecord, MissionConfig
from pydantic import ValidationError


def _fake_resp(status_code: int = 200, json_data: dict[str, Any] | None = None) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = json_data or {}

    def _raise() -> None:
        if status_code >= 400:
            raise RuntimeError(f"HTTP {status_code}")

    resp.raise_for_status = _raise
    return resp


def _make_goal_mgr(goal: GoalRecord) -> MagicMock:
    mgr = MagicMock()
    mgr.get_goal.return_value = goal
    return mgr


@pytest.mark.asyncio
@pytest.mark.parametrize("billing_type", ["one_time", "recurring_monthly"])
async def test_create_payment_offer_stripe_one_time_and_monthly(
    tmp_path: Path, billing_type: str
) -> None:
    db = MemoryDatabase(tmp_path / "pay.db")
    store = SecretStore(service_name="test-pay-stripe", credentials_dir=tmp_path / "creds")
    vault = SecretVault(store, database=db)
    vault.put_secret("stripe_api_key", "sk_live_mock_999", category="api_key")

    now = utc_now_iso()
    goal = GoalRecord(
        id="goal_pay_1",
        title="Earn",
        goal="Earn",
        status="running",
        mission_config=MissionConfig(kind="earn", persistent=True),
        created_at=now,
        updated_at=now,
    )
    captured_requests: list[tuple[str, str, dict[str, Any]]] = []

    class _FakeHttp:
        async def request(self, method: str, url: str, **kwargs: Any) -> MagicMock:
            captured_requests.append((method, url, kwargs))
            if url.endswith("/v1/products"):
                return _fake_resp(200, {"id": "prod_live_1", "livemode": True})
            if url.endswith("/v1/prices"):
                return _fake_resp(200, {"id": "price_live_1"})
            if url.endswith("/v1/payment_links"):
                return _fake_resp(200, {"id": "plink_1", "url": "https://buy.stripe.com/live123"})
            return _fake_resp(404)

    tk = IntegrationToolkit(secret_vault=vault, goal_manager=_make_goal_mgr(goal), http_client=_FakeHttp())  # type: ignore[arg-type]
    with scoped_goal_autonomy(GoalAutonomyScope(), goal_id=goal.id):
        res = await tk.create_payment_offer(
            CreatePaymentOfferArgs(
                provider="stripe",
                name="EnvDiff Pro",
                description="CLI dotenv audit",
                price_eur=9.0,
                billing_type=billing_type,  # type: ignore[arg-type]
            )
        )

    assert res["ok"] is True
    assert res["provider"] == "stripe"
    assert res["product_id"] == "prod_live_1"
    assert res["checkout_url"] == "https://buy.stripe.com/live123"
    assert res["price_eur"] == 9.0
    assert goal.mission_config is not None
    assert len(goal.mission_config.offers) == 1
    assert goal.mission_config.offers[0].billing_type == billing_type

    prod_call = captured_requests[0][2]["data"]
    assert prod_call["metadata[mission_id]"] == "goal_pay_1"
    price_call = captured_requests[1][2]["data"]
    assert price_call["currency"] == "eur"
    assert price_call["unit_amount"] == "900"
    if billing_type == "recurring_monthly":
        assert price_call["recurring[interval]"] == "month"
    else:
        assert "recurring[interval]" not in price_call


@pytest.mark.asyncio
async def test_create_payment_offer_polar_and_rejects_test_keys_and_invalid_price(
    tmp_path: Path,
) -> None:
    db = MemoryDatabase(tmp_path / "polar.db")
    store = SecretStore(service_name="test-pay-polar", credentials_dir=tmp_path / "creds")
    vault = SecretVault(store, database=db)

    # Rejet sk_test_
    vault.put_secret("stripe_api_key", "sk_test_invalid_123", category="api_key")
    tk = IntegrationToolkit(secret_vault=vault)
    res_test = await tk.create_payment_offer(
        CreatePaymentOfferArgs(
            provider="stripe",
            name="Test",
            description="Desc",
            price_eur=5.0,
        )
    )
    assert res_test["ok"] is False
    assert "sk_test_" in res_test["error"]

    # Rejet prix <= 0 ou > 500
    with pytest.raises(ValidationError):
        CreatePaymentOfferArgs(provider="polar", name="X", description="Y", price_eur=0.0)
    with pytest.raises(ValidationError):
        CreatePaymentOfferArgs(provider="polar", name="X", description="Y", price_eur=501.0)

    # Polar OK
    vault.put_secret("polar_access_token", "polar_oat_live_ok", category="api_key")

    class _FakePolarHttp:
        async def request(self, method: str, url: str, **kwargs: Any) -> MagicMock:
            if url.endswith("/v1/products/"):
                return _fake_resp(200, {"id": "polar_prod_1"})
            if url.endswith("/v1/checkout-links/"):
                return _fake_resp(200, {"id": "cl_1", "url": "https://buy.polar.sh/polar_cl_ok"})
            return _fake_resp(404)

    tk_polar = IntegrationToolkit(secret_vault=vault, http_client=_FakePolarHttp())  # type: ignore[arg-type]
    res_polar = await tk_polar.create_payment_offer(
        CreatePaymentOfferArgs(
            provider="polar",
            name="Pack",
            description="Desc",
            price_eur=12.0,
            billing_type="recurring_monthly",
        )
    )
    assert res_polar["ok"] is True
    assert res_polar["checkout_url"] == "https://buy.polar.sh/polar_cl_ok"

    # Aucun outil de payout/IBAN/remboursement expose
    reg = ToolRegistry()
    tk_polar.register_all(reg)
    names = set(reg._tools.keys())
    assert not any(bad in n for n in names for bad in ("payout", "iban", "refund"))


@pytest.mark.asyncio
async def test_deploy_project_sandbox_build_no_token_leak_and_healthcheck(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mission_wd = (tmp_path / "missions" / "goal_dep_1").resolve()
    site_dir = mission_wd / "site"
    dist_dir = site_dir / "dist"
    dist_dir.mkdir(parents=True)
    (dist_dir / "index.html").write_text("<h1>Hello</h1>", encoding="utf-8")

    db = MemoryDatabase(tmp_path / "dep.db")
    store = SecretStore(service_name="test-deploy", credentials_dir=tmp_path / "creds")
    vault = SecretVault(store, database=db)
    vault.put_secret("cloudflare_api_token", "cf_secret_tok_xyz", category="api_key")
    vault.put_secret("cloudflare_account_id", "acc_12345", category="api_key")

    now = utc_now_iso()
    goal = GoalRecord(
        id="goal_dep_1",
        title="Deploy",
        goal="Deploy",
        status="running",
        mission_config=MissionConfig(kind="earn", persistent=True),
        created_at=now,
        updated_at=now,
    )

    sandbox_calls: list[dict[str, Any]] = []

    async def _fake_exec_sandbox(url: str, **kwargs: Any) -> dict[str, Any]:
        sandbox_calls.append({"url": url, **kwargs})
        return {"ok": True, "returncode": 0, "stdout": "built", "sandboxed": True}

    monkeypatch.setattr("jarvis_core.tools.integrations.execute_in_sandbox", _fake_exec_sandbox)
    fake_sbx = MagicMock(sandbox_ready=True, sandbox_url="http://127.0.0.1:49999")

    hc_status = 200

    class _FakeHttp:
        async def request(self, method: str, url: str, **kwargs: Any) -> MagicMock:
            if "api.cloudflare.com" in url:
                return _fake_resp(
                    200,
                    {"result": {"id": "dep_cf_1", "url": "https://my-app.pages.dev"}},
                )
            if url == "https://my-app.pages.dev/":
                return _fake_resp(hc_status, {})
            return _fake_resp(404)

    async def _fast_sleep(_s: float) -> None:
        return None

    tk = IntegrationToolkit(
        sleep_fn=_fast_sleep,
        secret_vault=vault,
        goal_manager=_make_goal_mgr(goal),
        sandbox_manager=fake_sbx,
        http_client=_FakeHttp(),  # type: ignore[arg-type]
    )

    with scoped_goal_autonomy(GoalAutonomyScope(), goal_id=goal.id, mission_workdir=mission_wd):
        # 1. Rejet path traversal
        bad_trav = await tk.deploy_project(
            DeployProjectArgs(
                project_dir="../outside",
                provider="cloudflare_pages",
                project_name="my-app",
            )
        )
        assert bad_trav["ok"] is False

        # 2. Build dans sandbox (zero fuite de token) + deploy + healthcheck 200
        ok_res = await tk.deploy_project(
            DeployProjectArgs(
                project_dir="site",
                provider="cloudflare_pages",
                project_name="my-app",
                build_command="npm run build",
                output_dir="dist",
            )
        )
        assert ok_res["ok"] is True
        assert ok_res["healthy"] is True
        assert ok_res["status_code"] == 200
        assert ok_res["url"] == "https://my-app.pages.dev"
        assert len(sandbox_calls) == 1
        assert "cf_secret_tok_xyz" not in str(sandbox_calls[0])
        assert goal.mission_config is not None
        assert len(goal.mission_config.deployments) == 1

        # 3. Healthcheck 500 -> healthy=False
        hc_status = 500
        fail_hc = await tk.deploy_project(
            DeployProjectArgs(
                project_dir="site",
                provider="cloudflare_pages",
                project_name="my-app",
                output_dir="dist",
            )
        )
        assert fail_hc["ok"] is False
        assert fail_hc["healthy"] is False
        assert fail_hc["status_code"] == 500

    with pytest.raises(ValidationError):
        DeployProjectArgs(
            project_dir="site",
            provider="vercel",
            project_name="INVALID_NAME!",
        )


@pytest.mark.asyncio
async def test_cloudflare_pages_direct_upload_flow(tmp_path: Path) -> None:
    mission_wd = (tmp_path / "missions" / "goal_cf_du").resolve()
    dist_dir = mission_wd / "site" / "dist"
    dist_dir.mkdir(parents=True)
    (dist_dir / "index.html").write_text("<h1>CronGuard</h1>", encoding="utf-8")

    db = MemoryDatabase(tmp_path / "cf_du.db")
    store = SecretStore(service_name="test-cf-du", credentials_dir=tmp_path / "creds_du")
    vault = SecretVault(store, database=db)
    vault.put_secret("cloudflare_api_token", "cf_tok_du", category="api_key")
    vault.put_secret("cloudflare_account_id", "acc_du_1", category="api_key")

    calls: list[tuple[str, str, dict[str, Any]]] = []

    class _FakeDirectUploadHttp:
        async def request(self, method: str, url: str, **kwargs: Any) -> MagicMock:
            calls.append((method, url, kwargs))
            if url.endswith("/pages/projects"):
                return _fake_resp(200, {"result": {"name": "cronguard"}})
            if url.endswith("/upload-token"):
                return _fake_resp(200, {"result": {"jwt": "jwt_upload_tok"}})
            if url.endswith("/pages/assets/upload"):
                return _fake_resp(200, {"success": True})
            if url.endswith("/pages/assets/upsert-hashes"):
                return _fake_resp(200, {"success": True})
            if url.endswith("/deployments"):
                return _fake_resp(
                    200,
                    {"result": {"id": "dep_du_1", "url": "https://cronguard.pages.dev"}},
                )
            if url == "https://cronguard.pages.dev/":
                return _fake_resp(200, {})
            return _fake_resp(404)

    tk = IntegrationToolkit(
        secret_vault=vault,
        http_client=_FakeDirectUploadHttp(),  # type: ignore[arg-type]
    )
    with scoped_goal_autonomy(GoalAutonomyScope(), goal_id="goal_cf_du", mission_workdir=mission_wd):
        res = await tk.deploy_project(
            DeployProjectArgs(
                project_dir="site",
                provider="cloudflare_pages",
                project_name="cronguard",
                output_dir="dist",
            )
        )

    assert res["ok"] is True
    assert res["url"] == "https://cronguard.pages.dev"
    urls = [u for _, u, _ in calls]
    assert any(u.endswith("/upload-token") for u in urls)
    assert any(u.endswith("/pages/assets/upload") for u in urls)
    assert any(u.endswith("/pages/assets/upsert-hashes") for u in urls)
    dep_call = next(kw for _, u, kw in calls if u.endswith("/deployments"))
    assert "files" in dep_call and "manifest" in dep_call["files"]


def test_gemini_schema_sanitizes_exclusive_minimum() -> None:
    from google.genai import types
    from jarvis_core.llm.gemini import GeminiProvider

    raw = {
        "type": "object",
        "properties": {
            "amount_eur": {"type": "number", "exclusiveMinimum": 0.0},
            "score": {"type": "integer", "exclusiveMaximum": 11},
        },
        "additionalProperties": False,
    }
    sanitized = GeminiProvider._sanitize_gemini_schema(raw)
    assert "exclusiveMinimum" not in sanitized["properties"]["amount_eur"]
    assert sanitized["properties"]["amount_eur"]["minimum"] == 0.0
    assert "exclusiveMaximum" not in sanitized["properties"]["score"]
    assert sanitized["properties"]["score"]["maximum"] == 11
    schema_obj = types.Schema.model_validate(sanitized)
    assert schema_obj.properties["amount_eur"].minimum == 0.0
