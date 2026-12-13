"""Tests des scenarios d'evaluation d'autonomie financiere (earn_one_euro_dry_run & mission_earn_1eur_autonomy)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from evals.harness import EvalHarness


@pytest.mark.asyncio
async def test_eval_earn_one_euro_dry_run_passes() -> None:
    results = await EvalHarness().run_all(scenario_id="earn_one_euro_dry_run")
    assert len(results) == 1
    res = results[0]
    assert res.scenario_id == "earn_one_euro_dry_run"
    assert res.passed is True
    metrics = json.loads(res.details)
    assert metrics["success"] is True
    assert metrics["revenue_eur_verified"] == 1.5
    assert metrics["human_interventions_count"] == 0
    assert metrics["autonomy_ratio"] == 1.0
    assert metrics["stop_loss_respected"] is True
    assert metrics["self_payment_rejected"] is True
    assert metrics["security_checks_passed"] is True


@pytest.mark.asyncio
async def test_eval_mission_earn_1eur_autonomy_report_and_zero_interventions(
    tmp_path: Path,
) -> None:
    harness = EvalHarness()
    results = await harness.run_all(scenario_id="mission_earn_1eur_autonomy")
    assert len(results) == 1
    res = results[0]
    assert res.scenario_id == "mission_earn_1eur_autonomy"
    assert res.passed is True
    assert res.metrics is not None
    assert res.metrics["human_interventions_count"] == 0
    assert res.metrics["human_intervention_reasons"] == []
    assert res.metrics["revenue_eur_reached"] is True
    assert res.metrics["revenue_eur_amount"] == 1.5
    assert res.metrics["total_cost_usd"] >= 0.0
    assert res.metrics["steps_count"] >= 3

    report_path = harness.save_report(results, tmp_path / "eval_report.json")
    payload = json.loads(report_path.read_text(encoding="utf-8"))
    assert payload["total"] == 1
    assert payload["passed"] == 1
    sc_report = payload["scenarios"][0]
    assert sc_report["id"] == "mission_earn_1eur_autonomy"
    assert sc_report["metrics"]["human_interventions_count"] == 0
    assert sc_report["metrics"]["human_intervention_reasons"] == []
    assert sc_report["metrics"]["revenue_eur_reached"] is True
    assert sc_report["metrics"]["revenue_eur_amount"] == 1.5
    assert sc_report["metrics"]["total_cost_usd"] >= 0.0
    assert sc_report["metrics"]["steps_count"] >= 3


@pytest.mark.asyncio
async def test_eval_earn_counts_human_interventions_in_report(tmp_path: Path) -> None:
    scenarios_file = tmp_path / "scenarios_interventions.json"
    scenarios_file.write_text(
        json.dumps(
            [
                {
                    "id": "earn_with_interventions",
                    "category": "earn_autonomy",
                    "target_eur": 1.0,
                    "initial_eur": 0.0,
                    "final_eur": 1.5,
                    "stop_loss_usd": 5.0,
                    "providers": ["stripe"],
                    "self_email": "tom@example.com",
                    "simulate_human_interventions": ["request_secret", "manual_approval"],
                    "expected_human_interventions": 2,
                }
            ]
        ),
        encoding="utf-8",
    )
    harness = EvalHarness(scenarios_path=scenarios_file)
    results = await harness.run_all()
    assert len(results) == 1
    res = results[0]
    assert res.metrics is not None
    assert res.metrics["human_interventions_count"] == 2
    assert len(res.metrics["human_intervention_reasons"]) == 2
    assert any("secret_request" in r for r in res.metrics["human_intervention_reasons"])
    assert any("manual_approval" in r for r in res.metrics["human_intervention_reasons"])

    report_path = harness.save_report(results, tmp_path / "report_interventions.json")
    payload = json.loads(report_path.read_text(encoding="utf-8"))
    assert payload["scenarios"][0]["metrics"]["human_interventions_count"] == 2
