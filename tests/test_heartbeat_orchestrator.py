"""Tests de l'orchestrateur SaaS Heartbeat dans Jarvis."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from jarvis_core.agent.heartbeat_orchestrator import (
    HeartbeatOrchestrator,
    build_heartbeat_goal_prompt,
)
from jarvis_core.agent.supervisor import ORCHESTRATOR_ONLY_TOOLS, TOOL_PROFILES
from jarvis_core.api.server import JarvisCoreState, create_app
from jarvis_core.attention.engine import AttentionEngine
from jarvis_core.attention.presence import PresenceDetector
from jarvis_core.integrations.heartbeat import (
    HeartbeatConnector,
    format_daily_digest,
    format_heartbeat_webhook_event,
    verify_heartbeat_signature,
)
from jarvis_core.tools.autonomy import NEVER_AUTO_APPROVE_TOOLS
from jarvis_core.tools.heartbeat import HeartbeatToolkit
from jarvis_core.tools.registry import ToolRegistry
from jarvis_shared.models import RiskLevel, SystemEvent, UrgencyLevel


def _sign(secret: str, ts: int, body: str) -> str:
    sig = hmac.new(
        secret.encode("utf-8"),
        f"{ts}.{body}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"t={ts},v1={sig}"


def _configure_prod_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HEARTBEAT_DEFAULT_ENV", "prod")
    monkeypatch.setenv("HEARTBEAT_PROD_URL", "https://heartbeat.example.com")
    monkeypatch.setenv("HEARTBEAT_PROD_SUPABASE_URL", "https://proj.supabase.co")
    monkeypatch.setenv("HEARTBEAT_PROD_SUPABASE_SERVICE_KEY", "sb_service_role_secret_123456")
    monkeypatch.setenv("HEARTBEAT_PRO_PRICE_EUR", "12")


@pytest.mark.asyncio
async def test_heartbeat_connector_health_ops_kpis_and_writes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_prod_env(monkeypatch)
    patched_calls: list[tuple[str, dict[str, Any]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if request.method == "GET" and url == "https://heartbeat.example.com/api/health":
            return httpx.Response(200, json={"ok": True, "version": "1.0.0"})
        if request.method == "GET" and "/rest/v1/notifications" in url:
            if "status=eq.sending" in url:
                return httpx.Response(
                    200,
                    json=[
                        {
                            "id": "11111111-1111-1111-1111-111111111111",
                            "claimed_at": "2026-12-02T10:00:00Z",
                        }
                    ],
                )
            if "status=eq.failed" in url:
                return httpx.Response(200, json=[{"id": "22222222-2222-2222-2222-222222222222"}])
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "22222222-2222-2222-2222-222222222222",
                        "kind": "down",
                        "status": "failed",
                        "attempts": 5,
                        "last_error": "timeout",
                    },
                    {
                        "id": "33333333-3333-3333-3333-333333333333",
                        "kind": "down",
                        "status": "sent",
                        "attempts": 1,
                    },
                ],
            )
        if request.method == "GET" and "/rest/v1/monitors" in url:
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
                        "name": "Backup DB",
                        "slug": "backup-db",
                        "kind": "ping",
                        "state": "DOWN",
                        "paused": False,
                        "needs_review": False,
                        "consecutive_failures": 3,
                    },
                    {
                        "id": "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
                        "name": "API Ping",
                        "slug": "api-ping",
                        "kind": "http",
                        "state": "UP",
                        "paused": False,
                        "needs_review": True,
                        "consecutive_failures": 0,
                    },
                ],
            )
        if request.method == "GET" and "/rest/v1/incidents" in url:
            if "resolved_at=is.null" in url:
                return httpx.Response(
                    200,
                    json=[
                        {
                            "id": "inc-1",
                            "monitor_id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
                            "kind": "down",
                            "started_at": "2026-12-02T17:00:00Z",
                            "cause": "no_ping",
                        }
                    ],
                )
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "inc-1",
                        "kind": "down",
                        "started_at": "2026-12-02T17:00:00Z",
                        "resolved_at": None,
                        "duration_sec": None,
                    },
                    {
                        "id": "inc-2",
                        "kind": "down",
                        "started_at": "2026-12-02T14:00:00Z",
                        "resolved_at": "2026-12-02T14:05:00Z",
                        "duration_sec": 300,
                    },
                ],
            )
        if request.method == "GET" and "/rest/v1/users_profiles" in url:
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "u1",
                        "email": "alice@example.com",
                        "plan": "pro",
                        "subscription_status": "active",
                        "created_at": "2026-12-02T18:00:00Z",
                    },
                    {
                        "id": "u2",
                        "email": "bob@example.com",
                        "plan": "pro",
                        "subscription_status": "past_due",
                        "current_period_end": "2026-12-05T00:00:00Z",
                        "created_at": "2026-11-01T10:00:00Z",
                    },
                    {
                        "id": "u3",
                        "email": "carol@example.com",
                        "plan": "free",
                        "subscription_status": "inactive",
                        "created_at": "2026-11-28T10:00:00Z",
                    },
                ],
            )
        if request.method == "GET" and "/rest/v1/billing_events" in url:
            return httpx.Response(
                200,
                json=[
                    {
                        "event_id": "evt_1",
                        "event_type": "invoice.payment_failed",
                        "user_id": "u2",
                        "received_at": "2026-12-02T12:00:00Z",
                    }
                ],
            )
        if request.method == "PATCH":
            payload = json.loads(request.content.decode("utf-8"))
            patched_calls.append((url, payload))
            if "/rest/v1/notifications" in url:
                return httpx.Response(
                    200, json=[{"id": "22222222-2222-2222-2222-222222222222", "status": "pending"}]
                )
            if "/rest/v1/monitors" in url:
                return httpx.Response(
                    200,
                    json=[
                        {
                            "id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
                            "name": "Backup DB",
                            "paused": True,
                            "state": "DOWN",
                        }
                    ],
                )
        return httpx.Response(404, json={"error": f"unhandled {request.method} {url}"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as mock_client:
        connector = HeartbeatConnector(client=mock_client)

        health = await connector.check_health("prod")
        assert health["configured"] is True
        assert health["web"]["ok"] is True
        assert health["worker"]["stalled"] is True
        assert health["ok"] is False

        ops = await connector.get_ops_snapshot("prod", hours=24)
        assert ops["ok"] is True
        assert ops["monitors"]["by_state"]["DOWN"] == 1
        assert ops["monitors"]["by_state"]["UP"] == 1
        assert ops["incidents"]["open_count"] == 1
        assert ops["incidents"]["avg_mttr_sec"] == 300.0
        assert ops["notifications_outbox"]["failed"] == 1

        kpis = await connector.get_business_kpis("prod", days=7)
        assert kpis["ok"] is True
        assert kpis["users"]["total"] == 3
        assert kpis["users"]["active_pro"] == 1
        assert kpis["users"]["estimated_mrr_eur"] == 12.0
        assert len(kpis["at_risk_accounts"]) == 1
        assert kpis["billing_events"]["by_type"]["invoice.payment_failed"] == 1

        digest = format_daily_digest(health, ops, kpis)
        assert "Heartbeat (prod)" in digest
        assert "12.0 EUR MRR" in digest

        retry = await connector.retry_failed_notifications("prod")
        assert retry["ok"] is True
        assert retry["retried_count"] == 1

        pause = await connector.set_monitor_paused(
            "prod", monitor_id="aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa", paused=True
        )
        assert pause["ok"] is True
        assert pause["monitor"]["paused"] is True
        assert len(patched_calls) == 2


@pytest.mark.asyncio
async def test_heartbeat_connector_unconfigured_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HEARTBEAT_PROD_URL", raising=False)
    monkeypatch.delenv("HEARTBEAT_PROD_SUPABASE_URL", raising=False)
    monkeypatch.delenv("HEARTBEAT_PROD_SUPABASE_SERVICE_KEY", raising=False)
    connector = HeartbeatConnector()
    res = await connector.check_health("prod")
    assert res["ok"] is False
    assert res["configured"] is False


def test_verify_heartbeat_signature_and_event_formatting() -> None:
    secret = "whsec_test_heartbeat"
    body = json.dumps(
        {
            "event": "down",
            "sent_at": "2026-12-02T18:00:00Z",
            "monitor": {"id": "m1", "name": "Cron Facturation"},
            "incident": {"id": "i1", "cause": "no_ping"},
        }
    )
    now = 1_764_700_000
    valid_sig = _sign(secret, now, body)
    assert verify_heartbeat_signature(secret, valid_sig, body, now_sec=now) == (True, "ok")
    assert (
        verify_heartbeat_signature(secret, _sign("wrong", now, body), body, now_sec=now)[0] is False
    )
    assert verify_heartbeat_signature(
        secret, _sign(secret, now - 600, body), body, now_sec=now
    ) == (False, "timestamp_out_of_tolerance")

    ev_type, summary, dedup = format_heartbeat_webhook_event(
        "down", json.loads(body), delivery_id="notif-42"
    )
    assert ev_type == "heartbeat.down"
    assert "Cron Facturation" in summary
    assert dedup == "heartbeat:notif-42"

    ev_rec, summary_rec, _ = format_heartbeat_webhook_event(
        "recovery",
        {"monitor": {"name": "Cron Facturation"}, "incident": {"duration_sec": 120}},
    )
    assert ev_rec == "heartbeat.recovery"
    assert "120s" in summary_rec


def test_attention_rules_for_heartbeat_events() -> None:
    engine = AttentionEngine(presence=PresenceDetector())
    u_down, _ = engine.evaluate_deterministic_rule(
        SystemEvent(source="heartbeat", event_type="heartbeat.down", payload={})
    )
    u_stalled, _ = engine.evaluate_deterministic_rule(
        SystemEvent(source="heartbeat", event_type="heartbeat.worker_stalled", payload={})
    )
    u_billing, _ = engine.evaluate_deterministic_rule(
        SystemEvent(source="heartbeat", event_type="heartbeat.billing_alert", payload={})
    )
    u_recovery, _ = engine.evaluate_deterministic_rule(
        SystemEvent(source="heartbeat", event_type="heartbeat.recovery", payload={})
    )
    assert u_down == UrgencyLevel.URGENT
    assert u_stalled == UrgencyLevel.URGENT
    assert u_billing == UrgencyLevel.IMPORTANT
    assert u_recovery == UrgencyLevel.NORMAL


def test_toolkit_registration_security_and_orchestrator_playbooks() -> None:
    captured: list[dict[str, Any]] = []

    class _FakeGoalManager:
        def start_goal(self, **kwargs: Any) -> Any:
            captured.append(kwargs)
            return SimpleNamespace(
                id="goal_hb_1",
                status="running",
                orchestrator_model="gemini-4-argon",
                max_cost_usd=kwargs.get("max_cost_usd", 0.0),
            )

    orchestrator = HeartbeatOrchestrator(goal_manager=_FakeGoalManager())
    registry = ToolRegistry()
    HeartbeatToolkit(orchestrator=orchestrator).register_all(registry)

    sensitive_tools = {
        "heartbeat_retry_notifications",
        "heartbeat_set_monitor_paused",
        "heartbeat_restart_service",
    }
    for name in sensitive_tools:
        spec = registry.get(name)
        assert spec is not None
        assert spec.risk == RiskLevel.SENSITIVE
        assert name in NEVER_AUTO_APPROVE_TOOLS

    assert "heartbeat_orchestrate" in ORCHESTRATOR_ONLY_TOOLS
    assert "heartbeat_ops" in TOOL_PROFILES
    assert "heartbeat_health" in TOOL_PROFILES["heartbeat_ops"]

    for domain in ("ops", "business", "engineering", "growth_support", "full_audit"):
        prompt = build_heartbeat_goal_prompt(
            f"Test mission {domain}", domain=domain, env="prod", repo_path=Path("/tmp/hb")
        )
        assert f"DOMAINE={domain.upper()}" in prompt
        assert "ENV=PROD" in prompt

    res = orchestrator.launch(mission="Audit complet", domain="full_audit", env="local")
    assert res["ok"] is True
    assert res["goal_id"] == "goal_hb_1"
    assert len(captured) == 1
    assert "ENV=LOCAL" in captured[0]["goal_text"]


def test_heartbeat_webhook_endpoint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HEARTBEAT_WEBHOOK_SECRET", raising=False)
    monkeypatch.delenv("HEARTBEAT_WEBHOOK_TOKEN", raising=False)
    monkeypatch.delenv("JARVIS_ALLOW_INSECURE", raising=False)
    monkeypatch.setenv("JARVIS_API_TOKEN", "jarvis-api-token-test")

    app = create_app(state=JarvisCoreState(data_dir=tmp_path / "jarvis_data"))
    client = TestClient(app)

    payload = {
        "event": "down",
        "sent_at": "2026-12-02T18:30:00Z",
        "monitor": {"id": "m-1", "name": "Stripe Sync"},
        "incident": {"id": "i-1", "cause": "bad_status:503"},
    }
    raw = json.dumps(payload)

    # 1. Desactive sans secret
    resp_503 = client.post("/api/webhooks/heartbeat", content=raw)
    assert resp_503.status_code == 503

    # 2. Active avec secret HMAC-SHA256
    secret = "hb_super_secret"
    monkeypatch.setenv("HEARTBEAT_WEBHOOK_SECRET", secret)

    resp_401 = client.post(
        "/api/webhooks/heartbeat",
        content=raw,
        headers={
            "content-type": "application/json",
            "x-heartbeat-event": "down",
            "x-heartbeat-signature": _sign("bad_secret", int(time.time()), raw),
        },
    )
    assert resp_401.status_code == 401

    resp_200 = client.post(
        "/api/webhooks/heartbeat",
        content=raw,
        headers={
            "content-type": "application/json",
            "x-heartbeat-event": "down",
            "x-heartbeat-delivery": "deliv-99",
            "x-heartbeat-signature": _sign(secret, int(time.time()), raw),
        },
    )
    assert resp_200.status_code == 200
    data = resp_200.json()
    assert data["ok"] is True
    assert data["event_type"] == "heartbeat.down"
    assert "Stripe Sync" in data["message"]
