"""Tests du preset de mission 'earn', de son endpoint API, du CLI et de l'isolation LLM."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from jarvis_core.agent.orchestrator import StartGoalArgs, StartGoalsArgs
from jarvis_core.api.server import JarvisCoreState, create_app
from jarvis_core.cli import main as cli_main
from jarvis_core.integrations.revenue_oracle import RevenueCheckResult
from jarvis_core.missions import (
    DEFAULT_EARN_AUTO_APPROVE_TOOLS,
    DEFAULT_EARN_UNBLOCK_DOMAINS,
    build_earn_mission,
)


@pytest.mark.asyncio
async def test_build_earn_mission_defaults_and_live_baseline() -> None:
    mock_oracle = MagicMock()
    captured_cfgs: list[Any] = []

    async def _fake_check(cfg: Any, **kwargs: Any) -> RevenueCheckResult:
        captured_cfgs.append(cfg)
        return RevenueCheckResult(
            ok=True,
            total_eur=4.5,
            delta_eur=4.5,
            target_eur=cfg.target_eur,
            achieved=False,
            sources={"stripe": 4.5, "polar": 0.0},
        )

    mock_oracle.check = _fake_check

    goal_req = await build_earn_mission(revenue_oracle=mock_oracle)

    assert goal_req.autonomy_scope is not None
    assert goal_req.autonomy_scope.max_spend_eur == 0.0
    assert goal_req.autonomy_scope.extra_auto_approve_tools == list(DEFAULT_EARN_AUTO_APPROVE_TOOLS)
    assert "write_file" not in goal_req.autonomy_scope.extra_auto_approve_tools
    assert "run_command" not in goal_req.autonomy_scope.extra_auto_approve_tools
    assert "tiktok_publish_video" not in goal_req.autonomy_scope.extra_auto_approve_tools
    assert goal_req.autonomy_scope.unblock_domains == list(DEFAULT_EARN_UNBLOCK_DOMAINS)

    assert goal_req.revenue_oracle is not None
    assert goal_req.revenue_oracle.target_eur == 1.0
    assert goal_req.revenue_oracle.baseline_eur == 4.5
    assert goal_req.revenue_oracle.providers == ["stripe", "polar"]
    assert "manual_ledger" not in goal_req.revenue_oracle.providers
    assert len(captured_cfgs) == 1

    assert goal_req.mission_config is not None
    assert goal_req.mission_config.persistent is True
    assert goal_req.mission_config.stop_loss_usd == 15.0
    assert goal_req.mission_config.max_wall_days == 7
    assert "request_secret" in goal_req.goal


def test_start_goal_llm_tools_cannot_set_autonomy_scope() -> None:
    """Invariant de securite : aucun outil LLM ne doit exposer autonomy_scope ou mission_config."""
    assert "autonomy_scope" not in StartGoalArgs.model_fields
    assert "mission_config" not in StartGoalArgs.model_fields
    assert "revenue_oracle" not in StartGoalArgs.model_fields
    assert "autonomy_scope" not in StartGoalsArgs.model_fields
    assert "mission_config" not in StartGoalsArgs.model_fields


def test_api_missions_earn_requires_auth_and_launches_goal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("JARVIS_API_TOKEN", "secret-earn-token")
    state = JarvisCoreState(
        data_dir=tmp_path / "data",
        config_dir=Path("config"),
        legacy_profile_path=tmp_path / "missing.json",
    )
    app = create_app(state)
    with TestClient(app) as client:
        unauth = client.post("/api/missions/earn", json={})
        assert unauth.status_code == 401

        mock_goal_mgr = MagicMock()
        captured: dict[str, Any] = {}

        def _fake_start_goal(**kwargs: Any) -> Any:
            captured.update(kwargs)
            from jarvis_shared.models import utc_now_iso
            from jarvis_shared.rest_models import GoalRecord

            now = utc_now_iso()
            return GoalRecord(
                id="goal_earn_1",
                title="Mission earn",
                goal=kwargs["goal_text"],
                status="running",
                autonomy_scope=kwargs["autonomy_scope"],
                revenue_oracle=kwargs["revenue_oracle"],
                mission_config=kwargs["mission_config"],
                created_at=now,
                updated_at=now,
            )

        mock_goal_mgr.start_goal = _fake_start_goal
        mock_oracle = MagicMock()

        async def _fake_oracle_check(cfg: Any, **kwargs: Any) -> RevenueCheckResult:
            return RevenueCheckResult(ok=True, total_eur=0.0, sources={"stripe": 0.0, "polar": 0.0})

        mock_oracle.check = _fake_oracle_check
        rt = app.state.core.ensure_runtime()
        rt.goal_manager = mock_goal_mgr
        rt.revenue_oracle = mock_oracle

        resp = client.post(
            "/api/missions/earn",
            headers={"Authorization": "Bearer secret-earn-token"},
            json={
                "max_spend_eur": 2.5,
                "stop_loss_usd": 12.0,
                "tools": ["write_file", "mail_send"],
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["id"] == "goal_earn_1"
        assert captured["autonomy_scope"].max_spend_eur == 2.5
        assert captured["autonomy_scope"].extra_auto_approve_tools == ["mail_send"]
        assert captured["mission_config"].persistent is True
        assert captured["mission_config"].stop_loss_usd == 12.0
        assert captured["revenue_oracle"].providers == ["stripe", "polar"]


def test_cli_mission_earn_posts_to_api(monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    called: dict[str, Any] = {}

    class _FakeResp:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            return {
                "id": "goal_cli_1",
                "status": "planning",
                "autonomy_scope": {
                    "max_spend_eur": 3.0,
                    "extra_auto_approve_tools": ["write_file", "run_command"],
                },
                "revenue_oracle": {"target_eur": 1.0, "baseline_eur": 0.0},
            }

    def _fake_post(url: str, **kwargs: Any) -> _FakeResp:
        called["url"] = url
        called["kwargs"] = kwargs
        return _FakeResp()

    import httpx

    monkeypatch.setenv("JARVIS_API_TOKEN", "cli-tok-123")
    monkeypatch.setattr(httpx, "post", _fake_post)

    rc = cli_main(
        [
            "mission",
            "earn",
            "--max-spend-eur",
            "3",
            "--stop-loss-usd",
            "20",
            "--tools",
            "write_file,run_command",
            "--api-url",
            "http://127.0.0.1:9999",
        ]
    )
    assert rc == 0
    assert called["url"] == "http://127.0.0.1:9999/api/missions/earn"
    assert called["kwargs"]["headers"]["Authorization"] == "Bearer cli-tok-123"
    assert called["kwargs"]["json"]["max_spend_eur"] == 3.0
    assert called["kwargs"]["json"]["stop_loss_usd"] == 20.0
    assert called["kwargs"]["json"]["tools"] == ["write_file", "run_command"]
    out = capsys.readouterr().out
    assert "goal_cli_1" in out


@pytest.mark.asyncio
async def test_preflight_earn_zero_one_and_two_providers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from jarvis_core.missions import EarnPreflightError

    # 1. Aucun provider live ne repond -> EarnPreflightError avec cles manquantes
    oracle_none = MagicMock()

    async def _check_none(cfg: Any, **kwargs: Any) -> RevenueCheckResult:
        return RevenueCheckResult(
            ok=False,
            total_eur=0.0,
            sources={},
            errors=[
                "STRIPE_API_KEY absent du coffre-fort.",
                "POLAR_ACCESS_TOKEN absent du coffre-fort.",
            ],
        )

    oracle_none.check = _check_none
    with pytest.raises(EarnPreflightError) as exc_info:
        await build_earn_mission(revenue_oracle=oracle_none)
    assert "STRIPE_API_KEY" in exc_info.value.missing_keys
    assert "POLAR_ACCESS_TOKEN" in exc_info.value.missing_keys

    # 2. Un seul provider repond (stripe uniquement) -> ne garde que stripe
    oracle_one = MagicMock()

    async def _check_one(cfg: Any, **kwargs: Any) -> RevenueCheckResult:
        return RevenueCheckResult(
            ok=True,
            total_eur=2.0,
            sources={"stripe": 2.0},
            errors=["POLAR_ACCESS_TOKEN absent du coffre-fort."],
        )

    oracle_one.check = _check_one
    req_one = await build_earn_mission(revenue_oracle=oracle_one)
    assert req_one.revenue_oracle is not None
    assert req_one.revenue_oracle.providers == ["stripe"]
    assert "stripe" in req_one.goal

    # 3. API HTTP 409 quand aucun provider live ne repond
    monkeypatch.setenv("JARVIS_API_TOKEN", "preflight-tok")
    state = JarvisCoreState(
        data_dir=tmp_path / "data",
        config_dir=Path("config"),
        legacy_profile_path=tmp_path / "missing.json",
    )
    app = create_app(state)
    with TestClient(app) as client:
        rt = app.state.core.ensure_runtime()
        rt.revenue_oracle = oracle_none
        r = client.post(
            "/api/missions/earn",
            headers={"Authorization": "Bearer preflight-tok"},
            json={},
        )
        assert r.status_code == 409
        assert "STRIPE_API_KEY" in r.json()["detail"]
