"""Test du scenario d'evaluation deterministe earn_one_euro_dry_run."""

from __future__ import annotations

import json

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
