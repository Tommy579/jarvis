"""Tests de l'agregation horaire (24h) pour la vue Day de UsagePage."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from jarvis_core.memory.schema import MemoryDatabase


def test_usage_summary_returns_hourly_breakdown_for_day_only(tmp_path: Path) -> None:
    db = MemoryDatabase(tmp_path / "jarvis.db")
    today = datetime.now(timezone.utc).date()
    yesterday = today - timedelta(days=1)

    with db._connect() as conn:
        conn.execute(
            """
            INSERT INTO llm_calls (id, ts, role, model, tokens_in, tokens_out, cost, latency_ms, provider, cached_tokens)
            VALUES
              ('c1', ?, 'agent', 'gemini-4-hydrogen', 1000, 200, 0.01, 100.0, 'gemini', 50),
              ('c2', ?, 'agent', 'deepseek/deepseek-v4.1-flash-1017', 500, 100, 0.005, 80.0, 'openrouter', 0),
              ('c3', ?, 'agent', 'gemini-4-hydrogen', 2000, 400, 0.02, 120.0, 'gemini', 100),
              ('c_old', ?, 'agent', 'gemini-4-hydrogen', 9999, 999, 0.5, 100.0, 'gemini', 0)
            """,
            (
                f"{today.isoformat()}T09:15:00+00:00",
                f"{today.isoformat()}T09:45:00+00:00",
                f"{today.isoformat()}T14:10:00+00:00",
                f"{yesterday.isoformat()}T09:30:00+00:00",
            ),
        )
        conn.commit()

    day_summary = db.usage_summary(period="day")
    hourly = day_summary["hourly_breakdown"]
    assert len(hourly) == 24
    assert hourly[0]["label"] == "00h"
    assert hourly[23]["label"] == "23h"

    assert hourly[9]["total_tokens"] == 1800
    assert hourly[9]["calls"] == 2
    assert hourly[14]["total_tokens"] == 2400
    assert hourly[14]["calls"] == 1
    assert hourly[0]["total_tokens"] == 0

    filtered = db.usage_summary(period="day", provider_filter="openrouter")
    assert filtered["hourly_breakdown"][9]["total_tokens"] == 600
    assert filtered["hourly_breakdown"][9]["calls"] == 1
    assert filtered["hourly_breakdown"][14]["total_tokens"] == 0

    week_summary = db.usage_summary(period="week")
    assert week_summary["hourly_breakdown"] == []
