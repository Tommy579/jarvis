"""Tests unitaires pour TikTok stats, get_funnel_metrics, pivot_strategy et endpoints Phase 2."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient
from jarvis_core.agent.orchestrator import GoalManager
from jarvis_core.api.server import JarvisCoreState, create_app
from jarvis_core.integrations.revenue_oracle import RevenueCheckResult
from jarvis_core.integrations.tiktok import TikTokIntegration
from jarvis_core.llm.catalog import ModelSelectionCatalog
from jarvis_core.memory.schema import MemoryDatabase
from jarvis_core.security import SecretStore
from jarvis_core.tools.autonomy import AutonomyPolicy
from jarvis_core.tools.integrations import (
    GetFunnelMetricsArgs,
    IntegrationToolkit,
    compute_funnel_diagnosis,
)
from jarvis_core.tools.registry import ToolRegistry
from jarvis_core.vault import SecretVault
from jarvis_shared.models import StreamDelta, ToolCall, Usage
from jarvis_shared.rest_models import MissionConfig


@pytest.mark.asyncio
async def test_tiktok_get_video_stats_success_and_missing_scope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tk_empty = TikTokIntegration(access_token="", enabled=True)
    assert await tk_empty.get_video_stats() == {"status": "missing_scope_or_unconfigured"}

    tk = TikTokIntegration(access_token="tt_tok_1", enabled=True)
    fake_resp = MagicMock()
    fake_resp.json.return_value = {
        "error": {"code": "ok"},
        "data": {"videos": [{"id": "v1", "view_count": 120}, {"id": "v2", "view_count": 80}]},
    }
    monkeypatch.setattr(tk, "_oauth_request", AsyncMock(return_value=fake_resp))
    stats = await tk.get_video_stats(limit=10)
    assert stats == {"status": "ok", "posts_count": 2, "total_views": 200, "avg_views": 100.0}

    monkeypatch.setattr(tk, "_oauth_request", AsyncMock(side_effect=RuntimeError("scope_missing")))
    assert await tk.get_video_stats() == {"status": "missing_scope_or_unconfigured"}


def test_compute_funnel_diagnosis_all_four_cases() -> None:
    assert compute_funnel_diagnosis(0, 0) == "distribution"
    assert compute_funnel_diagnosis(30, 0) == "offer_conversion"
    assert compute_funnel_diagnosis(12, 1) == "scale"
    assert compute_funnel_diagnosis(12, 0) == "insufficient_data"
    assert compute_funnel_diagnosis(None, None) == "insufficient_data"


@pytest.mark.asyncio
async def test_get_funnel_metrics_empty_and_full_aggregation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("TIKTOK_ACCESS_TOKEN", raising=False)
    tk_empty = IntegrationToolkit()
    empty_res = await tk_empty.get_funnel_metrics(GetFunnelMetricsArgs(window_hours=24))
    assert empty_res["ok"] is True
    assert empty_res["traffic"] == "unconfigured"
    assert empty_res["payments"] == "unconfigured"
    assert empty_res["social"] == "unconfigured"
    assert empty_res["diagnosis"] == "insufficient_data"

    db = MemoryDatabase(tmp_path / "funnel.db")
    store = SecretStore(service_name="test-funnel", credentials_dir=tmp_path / "creds")
    vault = SecretVault(store, database=db)
    vault.put_secret("plausible_api_key", "pl_key", category="api_key")
    vault.put_secret("plausible_site_id", "tool.pages.dev", category="api_key")
    vault.put_secret("stripe_api_key", "sk_live_funnel", category="api_key")

    class _FakeHttp:
        async def request(self, method: str, url: str, **kwargs: Any) -> MagicMock:
            r = MagicMock()
            r.status_code = 200
            r.raise_for_status = lambda: None
            if "stats/aggregate" in url:
                r.json.return_value = {
                    "results": {"visitors": {"value": 45}, "pageviews": {"value": 90}}
                }
            elif "stats/breakdown" in url:
                r.json.return_value = {"results": [{"source": "GitHub"}]}
            return r

    mock_oracle = MagicMock()
    mock_oracle.check = AsyncMock(
        return_value=RevenueCheckResult(
            ok=True, total_eur=0.0, collected_eur=0.0, sources={"stripe": 0.0}
        )
    )
    tk_full = IntegrationToolkit(
        secret_vault=vault,
        revenue_oracle=mock_oracle,
        http_client=_FakeHttp(),  # type: ignore[arg-type]
    )
    full_res = await tk_full.get_funnel_metrics(GetFunnelMetricsArgs(window_hours=24))
    assert full_res["traffic"]["visitors"] == 45
    assert full_res["traffic"]["top_referrers"] == ["GitHub"]
    assert full_res["payments"]["paid_orders"] == 0
    assert full_res["diagnosis"] == "offer_conversion"


@pytest.mark.asyncio
async def test_pivot_strategy_captures_funnel_snapshot(tmp_path: Path) -> None:
    db = MemoryDatabase(tmp_path / "pivot.db")
    store = SecretStore(service_name="test-pivot", credentials_dir=tmp_path / "creds")
    vault = SecretVault(store, database=db)
    vault.put_secret("plausible_api_key", "pl_key", category="api_key")
    vault.put_secret("plausible_site_id", "app.pages.dev", category="api_key")

    class _FakeHttp:
        async def request(self, method: str, url: str, **kwargs: Any) -> MagicMock:
            r = MagicMock()
            r.status_code = 200
            r.raise_for_status = lambda: None
            if "stats/aggregate" in url:
                r.json.return_value = {
                    "results": {"visitors": {"value": 0}, "pageviews": {"value": 0}}
                }
            else:
                r.json.return_value = {"results": []}
            return r

    registry = ToolRegistry(autonomy_policy=AutonomyPolicy(mode="autonomous"), secret_vault=vault)
    IntegrationToolkit(secret_vault=vault, http_client=_FakeHttp()).register_all(registry)  # type: ignore[arg-type]

    scripted = [
        [
            ToolCall(
                id="p1",
                name="pivot_strategy",
                arguments={"reason": "Zero trafic", "new_direction": "Poster sur Reddit"},
            )
        ],
        [
            ToolCall(
                id="p2",
                name="request_user_input",
                arguments={"question": "Stop test", "reason": "done"},
            )
        ],
    ]

    class _PivotRouter:
        def __init__(self) -> None:
            self.idx = 0
            prov = MagicMock(is_available=lambda: True)
            prov.name = "gemini"
            self.providers = {"gemini": prov}

        def get_role_route(self, role: str) -> Any:
            return MagicMock(model="gemini-4-argon", provider="gemini", fallback_models=[])

        def _is_provider_configured(self, prov: Any) -> bool:
            return True

        def _candidate_chain(self, route: Any) -> list[tuple[Any, str]]:
            return [(self.providers["gemini"], route.model)]

        async def complete(self, **kwargs: Any) -> StreamDelta:
            tcs = scripted[self.idx] if self.idx < len(scripted) else []
            self.idx += 1
            return StreamDelta(
                text="",
                tool_calls=tcs,
                usage=Usage(model="gemini-4-argon", provider="gemini", tokens_in=10, tokens_out=10),
                done=True,
            )

    mgr = GoalManager(
        router=_PivotRouter(),  # type: ignore[arg-type]
        tool_registry=registry,
        catalog=ModelSelectionCatalog(),
        database=db,
        secret_vault=vault,
    )
    goal = mgr.start_goal(
        "Mission pivot",
        mission_config=MissionConfig(kind="earn", persistent=True),
    )
    await mgr._bg_tasks[goal.id]
    final_goal = mgr.get_goal(goal.id)
    assert final_goal is not None
    assert final_goal.mission_config is not None
    assert final_goal.mission_config.last_funnel_metrics is not None
    assert final_goal.mission_config.last_funnel_metrics["diagnosis"] == "distribution"
    assert any("diag=distribution" in lesson for lesson in final_goal.mission_config.lessons)


def test_api_vault_verify_profiles_and_mail_otp_endpoints(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("JARVIS_API_TOKEN", "phase2-tok")
    monkeypatch.setenv("JARVIS_BROWSER_PROFILES_DIR", str(tmp_path / "profiles"))
    monkeypatch.delenv("GOOGLE_OAUTH_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("MICROSOFT_OAUTH_ACCESS_TOKEN", raising=False)

    state = JarvisCoreState(
        data_dir=tmp_path / "data",
        config_dir=Path("config"),
        legacy_profile_path=tmp_path / "missing.json",
    )
    app = create_app(state)
    headers = {"Authorization": "Bearer phase2-tok"}
    with TestClient(app) as client:
        # Rejet sk_test_ a l'enregistrement
        bad = client.post(
            "/api/vault/secrets",
            headers=headers,
            json={"key": "stripe_api_key", "value": "sk_test_123"},
        )
        assert bad.status_code == 400

        # Verification provider absent -> ok=False propre
        ver = client.post("/api/vault/verify/stripe", headers=headers)
        assert ver.status_code == 200
        assert ver.json()["ok"] is False

        # Browser profiles list + reset
        profs = client.get("/api/browser/profiles", headers=headers)
        assert profs.status_code == 200
        assert any(p["name"] == "default" for p in profs.json()["profiles"])

        reset = client.post("/api/browser/profiles/stripe_prod/reset", headers=headers)
        assert reset.status_code == 200
        assert (tmp_path / "profiles" / "stripe_prod").is_dir()

        # Mail OTP status
        otp = client.get("/api/mail/otp/status", headers=headers)
        assert otp.status_code == 200
        assert otp.json() == {"configured": False, "provider": None}
