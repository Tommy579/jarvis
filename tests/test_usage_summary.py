from datetime import datetime, timedelta, timezone
from pathlib import Path

from jarvis_core.memory.schema import MemoryDatabase


def test_usage_summary_periods_and_dynamic_providers(tmp_path: Path) -> None:
    db = MemoryDatabase(tmp_path / "usage.db")
    now = datetime.now(timezone.utc)
    today_iso = now.isoformat()
    ten_days_ago_iso = (now - timedelta(days=10)).isoformat()

    with db._connect() as conn:
        conn.execute(
            "INSERT INTO llm_calls (id, ts, role, model, tokens_in, tokens_out, cost, latency_ms, provider, cached_tokens) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("c1", today_iso, "agent", "gemini-4-hydrogen", 1000, 500, 0.05, 100.0, "gemini", 200),
        )
        conn.execute(
            "INSERT INTO llm_calls (id, ts, role, model, tokens_in, tokens_out, cost, latency_ms, provider, cached_tokens) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "c2",
                today_iso,
                "coder",
                "deepseek/deepseek-v4.1-flash-1017",
                400,
                100,
                0.01,
                80.0,
                "openrouter",
                0,
            ),
        )
        conn.execute(
            "INSERT INTO llm_calls (id, ts, role, model, tokens_in, tokens_out, cost, latency_ms, provider, cached_tokens) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("c3", ten_days_ago_iso, "agent", "qwen3.5:2b", 2000, 1000, 0.0, 150.0, "ollama", 0),
        )
        conn.commit()

    week = db.usage_summary(period="week")
    assert week["total_tokens"] == 2000
    prov_ids = {p["id"] for p in week["providers"]}
    assert prov_ids == {"vertex", "openrouter"}

    total = db.usage_summary(period="total")
    assert total["total_tokens"] == 5000
    assert {p["id"] for p in total["providers"]} == {"vertex", "openrouter", "ollama"}

    filtered = db.usage_summary(period="week", provider_filter="vertex")
    assert filtered["total_tokens"] == 1500
    assert len(filtered["model_breakdown"]) == 1
    assert filtered["model_breakdown"][0]["model"] == "gemini-4-hydrogen"
