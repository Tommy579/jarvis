"""Tests de cas limites critiques (Phase 3 — ORCH-QUALITY-BUILD).

Couvre les zones sensibles identifiees comme non couvertes par la suite existante :

1. Machine a etats des objectifs (GoalStatus / SubtaskStatus / progression).
2. Deduplication des alertes (AttentionEngine.active_alerts, acknowledge, too_noisy).
3. Protection SSRF (validate_http_target_host / is_forbidden_ip_address).
4. Quotas : plafond d'appels journalier et rate-limiter a fenetre glissante.
5. Authentification de l'API (analogue de l'endpoint de ping a jeton) et webhooks.
"""

from __future__ import annotations

import ipaddress
from pathlib import Path

import pydantic
import pytest
from fastapi.testclient import TestClient
from jarvis_core.agent.orchestrator import _compute_progress
from jarvis_core.api.server import JarvisCoreState, create_app
from jarvis_core.attention.engine import AttentionEngine
from jarvis_core.attention.presence import PresenceDetector
from jarvis_core.security import (
    SlidingWindowRateLimiter,
    is_forbidden_ip_address,
    validate_http_target_host,
)
from jarvis_core.tools.autonomy import AutonomyPolicy
from jarvis_shared.models import SystemEvent, UrgencyLevel
from jarvis_shared.notifications import NotificationPolicy
from jarvis_shared.rest_models import GoalRecord, SubtaskRecord

ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# 1. Machine a etats des objectifs
# ---------------------------------------------------------------------------


def _subtask(status: str, goal_id: str = "g1") -> SubtaskRecord:
    return SubtaskRecord(id=f"s-{status}", goal_id=goal_id, title="t", status=status)


def test_goal_status_literal_rejects_unknown_state() -> None:
    """Toute valeur hors de l'enum GoalStatus doit etre refusee par le modele."""
    with pytest.raises(pydantic.ValidationError):
        GoalRecord(
            id="g1",
            title="t",
            goal="g",
            status="bogus_state",
            created_at="2024-01-01T00:00:00Z",
            updated_at="2024-01-01T00:00:00Z",
        )


def test_goal_status_accepts_all_declared_states() -> None:
    """Les 10 etats declares de la machine a etats sont acceptes et le defaut est 'planning'."""
    states = [
        "planning",
        "running",
        "verifying",
        "waiting_user",
        "waiting_approval",
        "paused",
        "paused_budget",
        "completed",
        "failed",
        "cancelled",
    ]
    for state in states:
        goal = GoalRecord(
            id="g1",
            title="t",
            goal="g",
            status=state,
            created_at="2024-01-01T00:00:00Z",
            updated_at="2024-01-01T00:00:00Z",
        )
        assert goal.status == state

    default_goal = GoalRecord(
        id="g1",
        title="t",
        goal="g",
        created_at="2024-01-01T00:00:00Z",
        updated_at="2024-01-01T00:00:00Z",
    )
    assert default_goal.status == "planning"


def test_subtask_status_rejects_unknown_state() -> None:
    """Le statut d'une sous-tache est lui aussi contraint."""
    with pytest.raises(pydantic.ValidationError):
        SubtaskRecord(id="s1", goal_id="g1", title="t", status="n_importe_quoi")


def test_progress_never_reaches_100_before_verification() -> None:
    """La progression est plafonnee a 99 % : 100 % est reserve a la verification finale."""
    assert _compute_progress([]) == 0
    assert _compute_progress([_subtask("pending"), _subtask("pending")]) == 0
    assert _compute_progress([_subtask("completed"), _subtask("pending")]) == 50
    assert _compute_progress([_subtask("completed"), _subtask("completed")]) == 99
    assert _compute_progress([_subtask("completed")] * 5) == 99


def test_progress_counts_skipped_but_not_failed() -> None:
    """Une sous-tache 'skipped' compte comme faite, une sous-tache 'failed' non."""
    assert _compute_progress([_subtask("skipped"), _subtask("pending")]) == 50
    assert _compute_progress([_subtask("failed"), _subtask("pending")]) == 0
    assert _compute_progress([_subtask("failed"), _subtask("completed")]) == 50


# ---------------------------------------------------------------------------
# 2. Deduplication des alertes
# ---------------------------------------------------------------------------


def _probe_event(dedup_key: str | None = "probe:svc", event_id: str = "abc") -> SystemEvent:
    return SystemEvent(
        source="uptime",
        event_type="probe.failed",
        payload={"consecutive_failures": 3, "message": "Service en echec", "id": event_id},
        dedup_key=dedup_key,
    )


async def test_duplicate_alert_is_suppressed_while_active() -> None:
    """Un second evenement de meme dedup_key alors que l'alerte est 'sent' ne redispatch rien."""
    engine = AttentionEngine(presence=PresenceDetector(), policy=NotificationPolicy())

    first = await engine.ingest_event(_probe_event(), current_hour=14)
    assert first is not None
    assert first.dedup_key == "probe:svc"
    assert engine.active_alerts["probe:svc"].status == "sent"

    second = await engine.ingest_event(_probe_event(), current_hour=14)
    assert second is None, "La deduplication doit supprimer la seconde alerte identique"


async def test_dedup_key_is_derived_when_absent() -> None:
    """Sans dedup_key explicite, la cle est derivee de source:event_type:payload.id."""
    engine = AttentionEngine(presence=PresenceDetector(), policy=NotificationPolicy())

    first = await engine.ingest_event(_probe_event(dedup_key=None, event_id="abc"), current_hour=14)
    assert first is not None
    assert first.dedup_key == "uptime:probe.failed:abc"
    assert await engine.ingest_event(_probe_event(dedup_key=None, event_id="abc"), 14) is None

    # Un identifiant different produit une nouvelle alerte (pas de sur-deduplication)
    other = await engine.ingest_event(_probe_event(dedup_key=None, event_id="def"), current_hour=14)
    assert other is not None
    assert other.dedup_key == "uptime:probe.failed:def"


async def test_distinct_dedup_keys_are_independent() -> None:
    """Deux cles differentes ne se bloquent pas mutuellement."""
    engine = AttentionEngine(presence=PresenceDetector(), policy=NotificationPolicy())

    assert await engine.ingest_event(_probe_event("k1"), current_hour=14) is not None
    assert await engine.ingest_event(_probe_event("k2"), current_hour=14) is not None
    assert await engine.ingest_event(_probe_event("k1"), current_hour=14) is None
    assert await engine.ingest_event(_probe_event("k2"), current_hour=14) is None


async def test_acknowledge_releases_dedup_lock() -> None:
    """Une alerte acquittee n'est plus 'sent' : un nouvel evenement identique repasse."""
    engine = AttentionEngine(presence=PresenceDetector(), policy=NotificationPolicy())

    assert await engine.ingest_event(_probe_event(), current_hour=14) is not None
    assert engine.acknowledge("probe:svc") is True
    assert engine.active_alerts["probe:svc"].status == "acked"
    assert engine.active_alerts["probe:svc"].acked_at is not None

    again = await engine.ingest_event(_probe_event(), current_hour=14)
    assert again is not None, "Apres acquittement, l'alerte doit pouvoir etre re-emise"


def test_acknowledge_unknown_key_returns_false() -> None:
    """Acquitter une cle inconnue ne leve pas et renvoie False."""
    engine = AttentionEngine(presence=PresenceDetector(), policy=NotificationPolicy())
    assert engine.acknowledge("inexistant") is False


async def test_mark_too_noisy_marks_alert_and_source() -> None:
    """mark_too_noisy marque l'alerte et memorise la source pour abaisser son urgence future.

    L'abaissement ne s'applique que si le prefixe de la dedup_key correspond a la
    source de l'evenement (ici 'uptime').
    """
    engine = AttentionEngine(presence=PresenceDetector(), policy=NotificationPolicy())
    event = _probe_event(dedup_key="uptime:probe.failed:abc")

    assert await engine.ingest_event(event, current_hour=14) is not None
    engine.mark_too_noisy("uptime:probe.failed:abc")

    assert engine.active_alerts["uptime:probe.failed:abc"].status == "too_noisy"
    assert "uptime" in engine.noisy_sources

    # La source bruyante est desormais classee INFO -> differee au digest, sans canaux
    downgraded = await engine.ingest_event(event, current_hour=14)
    assert downgraded is not None
    assert downgraded.urgency == UrgencyLevel.INFO
    assert downgraded.channels == []
    assert downgraded.deferred_to_digest is True


# ---------------------------------------------------------------------------
# 3. Protection SSRF
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:8765/api/models",
        "http://localhost/admin",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]:8080/",
        "http://0.0.0.0/",
        "http://[::ffff:127.0.0.1]/",
        "http://[::ffff:169.254.169.254]/",
        "http://2130706433/",  # 127.0.0.1 en decimal
        "http://0x7f000001/",  # 127.0.0.1 en hexadecimal
        "http://0177.0.0.1/",  # 127.0.0.1 en octal
        "http://127.1/",  # forme abregee
        "http://127.0.0.1.nip.io/",  # DNS rebinding vers loopback
        "file:///etc/passwd",
        "ftp://example.com/x",
        "javascript:alert(1)",
        "",
    ],
)
def test_ssrf_targets_are_rejected(url: str) -> None:
    """Toutes les formes d'URL vers une cible locale/reservee doivent etre refusees."""
    ok, reason = validate_http_target_host(url)
    assert ok is False, f"SSRF devrait etre bloque : {url!r}"
    assert reason, "Un motif de refus doit etre fourni"


@pytest.mark.parametrize(
    "url",
    [
        "view-source:https://example.com",
        "blob:https://example.com/uuid",
        "file:///etc/passwd",
        "file:/etc/passwd",
        "//evil.tld/x",
        "https://example.com@evil.tld/login",
        "javascript:alert(1)",
        "https://evil.tld\r\n/example.com",
        "https://evil.tld/",
    ],
)
def test_autonomy_policy_rejects_unsafe_navigation_urls(url: str) -> None:
    """La couche autonomie bloque schemas interdits, URLs relatives et domaines hors liste blanche.

    Note : validate_http_target_host ne juge que la cible reseau ; c'est
    AutonomyPolicy.check_url_allowed qui applique la liste blanche de domaines et
    neutralise les schemas dangereux ou les identifiants d'URL trompeurs.
    """
    policy = AutonomyPolicy(mode="autonomous", allowed_domains=["example.com"])
    ok, reason = policy.check_url_allowed(url)
    assert ok is False, f"URL devrait etre refusee : {url!r}"
    assert reason


def test_autonomy_policy_allows_whitelisted_subdomain() -> None:
    """Un sous-domaine de la liste blanche reste autorise."""
    policy = AutonomyPolicy(mode="autonomous", allowed_domains=["example.com"])
    ok, reason = policy.check_url_allowed("https://sub.example.com/path")
    assert ok is True
    assert reason is None


def test_ssrf_allows_public_https_target() -> None:
    """Une URL publique valide reste autorisee (pas de faux positif)."""
    ok, reason = validate_http_target_host("https://example.com/path")
    assert ok is True
    assert reason is None


def test_forbidden_ip_address_classification() -> None:
    """Classification des plages interdites, y compris IPv6 mappe et adresses invalides."""
    for bad in (
        "127.0.0.1",
        "::1",
        "::ffff:127.0.0.1",
        "169.254.169.254",
        "10.0.0.1",
        "192.168.1.10",
        "172.16.0.1",
        "0.0.0.0",
        "224.0.0.1",
        "not-an-ip",
    ):
        assert is_forbidden_ip_address(bad) is True, f"Devrait etre interdit : {bad}"

    assert is_forbidden_ip_address("8.8.8.8") is False


def test_allow_private_opt_in_keeps_loopback_blocked() -> None:
    """Meme avec allow_private=True, le loopback et le link-local restent bloques."""
    assert is_forbidden_ip_address("10.0.0.1", allow_private=True) is False
    assert is_forbidden_ip_address("127.0.0.1", allow_private=True) is True
    assert is_forbidden_ip_address("169.254.169.254", allow_private=True) is True


def test_cgnat_range_is_not_treated_as_private() -> None:
    """Documente le comportement actuel : 100.64.0.0/10 (CGNAT) n'est pas classe prive.

    Ce test fige le comportement observe pour detecter toute evolution ; il ne
    constitue pas une garantie de securite sur cette plage.
    """
    assert ipaddress.ip_address("100.64.0.1").is_private is False
    assert is_forbidden_ip_address("100.64.0.1") is False


# ---------------------------------------------------------------------------
# 4. Quotas : plafond d'appels et rate-limiter
# ---------------------------------------------------------------------------


def test_daily_call_quota_blocks_then_allows_emergency() -> None:
    """Le plafond journalier bloque les appels non critiques mais jamais l'urgence extreme."""
    policy = NotificationPolicy(max_calls_per_day=2, min_seconds_between_calls=0)
    engine = AttentionEngine(presence=PresenceDetector(), policy=policy)

    assert engine._can_place_call(UrgencyLevel.URGENT) is True
    engine._record_call_placed()
    assert engine._can_place_call(UrgencyLevel.URGENT) is True
    engine._record_call_placed()

    # Quota atteint : plus d'appel non critique
    assert engine._can_place_call(UrgencyLevel.URGENT) is False
    # L'urgence extreme passe toujours (emergency_override par defaut)
    assert engine._can_place_call(UrgencyLevel.CRITICAL) is True


def test_min_seconds_between_calls_is_enforced() -> None:
    """Un second appel non critique est refuse si le delai minimal n'est pas ecoule."""
    policy = NotificationPolicy(max_calls_per_day=10, min_seconds_between_calls=1800)
    engine = AttentionEngine(presence=PresenceDetector(), policy=policy)

    assert engine._can_place_call(UrgencyLevel.URGENT) is True
    engine._record_call_placed()
    assert engine._can_place_call(UrgencyLevel.URGENT) is False


def test_disabled_policy_never_places_calls() -> None:
    """Une politique desactivee interdit tout appel, meme en urgence extreme."""
    engine = AttentionEngine(presence=PresenceDetector(), policy=NotificationPolicy(enabled=False))
    assert engine._can_place_call(UrgencyLevel.CRITICAL) is False


def test_no_call_allowed_without_emergency_override() -> None:
    """Sans allow_calls ni allow_emergency_calls ni override, aucun appel n'est place."""
    policy = NotificationPolicy(
        allow_calls=False, allow_emergency_calls=False, emergency_override=False
    )
    engine = AttentionEngine(presence=PresenceDetector(), policy=policy)
    assert engine._can_place_call(UrgencyLevel.CRITICAL) is False


def test_rate_limiter_window_boundary_and_is_limited_is_read_only() -> None:
    """is_limited ne consomme pas de jeton ; la fenetre glissante libere a la borne exacte."""
    limiter = SlidingWindowRateLimiter(max_requests=2, window_seconds=10.0)

    assert limiter.allow("a", now=0.0) is True
    assert limiter.is_limited("a", now=0.0) is False
    assert limiter.allow("a", now=1.0) is True
    assert limiter.is_limited("a", now=1.0) is True

    # is_limited est idempotent : il ne consomme rien
    assert limiter.is_limited("a", now=1.0) is True
    assert limiter.is_limited("a", now=1.0) is True

    # Quota atteint : refus
    assert limiter.allow("a", now=2.0) is False

    # A now=10.0, l'hit a 0.0 sort de la fenetre (cutoff inclusif) -> un jeton se libere
    assert limiter.allow("a", now=10.0) is True
    assert limiter.allow("a", now=10.5) is False


def test_rate_limiter_bounds_tracked_keys() -> None:
    """Le nombre de cles suivies est borne pour eviter une fuite memoire."""
    limiter = SlidingWindowRateLimiter(max_requests=5, window_seconds=60.0, max_keys=16)
    for idx in range(200):
        limiter.allow(f"ip-{idx}", now=float(idx))
    assert len(limiter._hits) <= 16


def test_rate_limiter_keys_are_isolated() -> None:
    """Le quota d'une cle n'affecte pas une autre cle."""
    limiter = SlidingWindowRateLimiter(max_requests=1, window_seconds=60.0)
    assert limiter.allow("ip1", now=0.0) is True
    assert limiter.allow("ip1", now=0.0) is False
    assert limiter.allow("ip2", now=0.0) is True


# ---------------------------------------------------------------------------
# 5. Authentification API (endpoint a jeton) et webhooks
# ---------------------------------------------------------------------------


def _make_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, token: str = "tok-edge-123"):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("JARVIS_ENV_PATH", str(tmp_path / ".env"))
    monkeypatch.setenv("JARVIS_API_TOKEN", token)
    monkeypatch.delenv("JARVIS_ALLOW_INSECURE", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    state = JarvisCoreState(
        data_dir=tmp_path / "data",
        config_dir=ROOT / "config",
        legacy_profile_path=tmp_path / "missing.json",
    )
    return create_app(state)


def test_health_endpoint_is_public_but_api_requires_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Seul /api/health est public ; toute autre route /api/ exige un jeton valide."""
    app = _make_app(tmp_path, monkeypatch)
    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/models").status_code == 401
        assert (
            client.get("/api/models", headers={"Authorization": "Bearer mauvais"}).status_code
            == 401
        )
        assert (
            client.get("/api/models", headers={"Authorization": "Bearer tok-edge-123"}).status_code
            == 200
        )


def test_unknown_api_route_is_not_leaked_without_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Une route inexistante renvoie 401 (et non 404) : pas d'enumeration de routes."""
    app = _make_app(tmp_path, monkeypatch)
    with TestClient(app) as client:
        assert client.get("/api/route-inexistante").status_code == 401


def test_trading_webhook_requires_explicit_auth(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Le webhook trading n'est pas public : sans authentification il est refuse."""
    app = _make_app(tmp_path, monkeypatch)
    with TestClient(app) as client:
        assert client.post("/api/webhooks/trading", json={}).status_code == 401
