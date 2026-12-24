"""Couche CEO multi-projets (VentureStudioManager) : ideation, supervision, pivot, kill et scale."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from jarvis_shared.models import RiskLevel
from jarvis_shared.rest_models import (
    CeoDecisionAction,
    CeoDecisionRecord,
    CeoStatusLiteral,
    RevenueOracleConfig,
    VentureRecord,
    VentureStudioConfig,
    VentureStudioConfigUpdate,
    VentureStudioOverview,
    VentureType,
)

from jarvis_core.agent.ideator import StrategicIdeator, VentureProposal
from jarvis_core.memory.schema import MemoryDatabase
from jarvis_core.missions import LIVE_REVENUE_PROVIDERS, EarnPreflightError, build_earn_mission
from jarvis_core.sandbox_runner import is_sandbox_ready

STUDIO_CONFIG_SETTING_KEY = "venture_studio_config"
STUDIO_LESSONS_SETTING_KEY = "venture_studio_lessons"
STUDIO_STATE_SETTING_KEY = "venture_studio_state"
CEO_IDEA_APPROVAL_TOOL = "ceo_propose_venture"
logger = logging.getLogger(__name__)
ACTIVE_VENTURE_STATUSES: frozenset[str] = frozenset(
    {"ideating", "building", "launching", "measuring", "scaling"}
)


def _parse_iso_dt(raw: str | None) -> datetime | None:
    if not raw or not str(raw).strip():
        return None
    try:
        dt = datetime.fromisoformat(str(raw).strip().replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return None


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (name or "venture").lower()).strip("-")
    return (slug[:36] or "venture").strip("-")


class VentureStudioManager:
    """Superviseur CEO orchestrant 1 a 5 ventures en parallele sur le socle earn."""

    def __init__(
        self,
        *,
        database: MemoryDatabase | None = None,
        db_path: str | Path | None = None,
        goal_manager: Any = None,
        router: Any = None,
        revenue_oracle: Any = None,
        spending_provider: Any = None,
        secret_vault: Any = None,
        secret_store: Any = None,
        integration_toolkit: Any = None,
        autonomy_policy: Any = None,
        sandbox_manager: Any = None,
        ideator: StrategicIdeator | None = None,
        approvals: Any = None,
        on_ws_event: Callable[[str, dict[str, Any]], Any] | None = None,
        now_fn: Callable[[], datetime] | None = None,
        funnel_metrics_fetcher: Callable[[VentureRecord], Awaitable[dict[str, Any]]] | None = None,
        debounce_seconds: float = 30.0,
    ) -> None:
        if database is not None:
            self.database = database
        elif db_path is not None:
            self.database = MemoryDatabase(db_path)
        else:
            raise ValueError("VentureStudioManager requiert `database` ou `db_path`.")

        self.goal_manager = goal_manager
        self.router = router
        self.revenue_oracle = revenue_oracle
        self.spending_provider = spending_provider
        self.secret_vault = secret_vault
        self.secret_store = secret_store
        self.integration_toolkit = integration_toolkit
        self.autonomy_policy = autonomy_policy
        self.sandbox_manager = sandbox_manager
        self.approvals = approvals
        self.on_ws_event = on_ws_event
        self._now_fn = now_fn or (lambda: datetime.now(timezone.utc))
        self._funnel_metrics_fetcher = funnel_metrics_fetcher

        self.ideator = ideator or StrategicIdeator(
            router=router,
            secret_vault=secret_vault,
            secret_store=secret_store,
            spending_provider=spending_provider,
        )

        self._state_lock = threading.RLock()
        self._cycle_lock = asyncio.Lock()
        self._debounce_seconds = max(0.0, float(debounce_seconds))
        self._loop_task: asyncio.Task[Any] | None = None
        self._wakeup_task: asyncio.Task[Any] | None = None
        self._pending_idea_approvals: dict[str, dict[str, Any]] = {}
        self._approval_tasks: dict[str, asyncio.Task[Any]] = {}
        self._config = self._load_config()
        persisted_state = self._load_state()
        self._ceo_status: CeoStatusLiteral = "active" if self._config.enabled else "idle"
        self._last_cycle_at: str | None = persisted_state.get("last_cycle_at")
        self._next_cycle_at: str | None = persisted_state.get("next_cycle_at")
        self._pause_reason: str | None = persisted_state.get("pause_reason")
        if not self._config.enabled and persisted_state.get("ceo_status") == "paused":
            self._ceo_status = "paused"
        if self._config.enabled:
            if not self._next_cycle_at:
                self._schedule_next_cycle()
            self._save_state()

    def _emit_ws(self, event_type: str, payload: dict[str, Any]) -> None:
        if self.on_ws_event is None:
            return
        try:
            self.on_ws_event(event_type, payload)
        except Exception:
            pass

    def _load_config(self) -> VentureStudioConfig:
        raw = self.database.get_setting(STUDIO_CONFIG_SETTING_KEY)
        if raw:
            try:
                return VentureStudioConfig.model_validate(json.loads(raw))
            except Exception:
                pass
        return VentureStudioConfig()

    def _save_config(self) -> None:
        self.database.set_setting(STUDIO_CONFIG_SETTING_KEY, self._config.model_dump_json())

    def _load_state(self) -> dict[str, Any]:
        raw = self.database.get_setting(STUDIO_STATE_SETTING_KEY)
        if raw:
            try:
                data = json.loads(raw)
                if isinstance(data, dict):
                    return data
            except Exception:
                pass
        return {}

    def _save_state(self) -> None:
        payload = {
            "ceo_status": self._ceo_status,
            "last_cycle_at": self._last_cycle_at,
            "next_cycle_at": self._next_cycle_at,
            "pause_reason": self._pause_reason,
        }
        self.database.set_setting(STUDIO_STATE_SETTING_KEY, json.dumps(payload, ensure_ascii=False))

    def get_config(self) -> VentureStudioConfig:
        with self._state_lock:
            self._config = self._load_config()
            return self._config.model_copy(deep=True)

    def update_config(self, patch: VentureStudioConfigUpdate) -> VentureStudioConfig:
        """Modifie les bornes du studio (appele UNIQUEMENT par l'API REST utilisateur)."""
        with self._state_lock:
            current = self.get_config()
            data = patch.model_dump(exclude_none=True)
            if "allowed_venture_types" in data:
                cleaned_types: list[VentureType] = []
                for vt in data["allowed_venture_types"]:
                    if vt not in cleaned_types:
                        cleaned_types.append(vt)
                if not cleaned_types:
                    raise ValueError("Au moins un type de venture autorise est requis.")
                data["allowed_venture_types"] = cleaned_types
            updated = current.model_copy(update=data)
            self._config = updated
            self._save_config()
            if updated.enabled:
                self._ceo_status = "active"
                self._pause_reason = None
                self._schedule_next_cycle()
            elif self._ceo_status == "active":
                self._ceo_status = "idle"
                self._next_cycle_at = None
            self._save_state()
            self._emit_ceo_status()
            return updated.model_copy(deep=True)

    def _schedule_next_cycle(self) -> None:
        next_dt = self._now_fn() + timedelta(minutes=int(self._config.review_interval_minutes))
        self._next_cycle_at = next_dt.isoformat()

    def _resolve_ceo_model(self) -> str:
        if self.router is not None and hasattr(self.router, "get_role_route"):
            try:
                return str(self.router.get_role_route("orchestrator").model or "")
            except Exception:
                pass
        return "orchestrator"

    def get_lessons(self) -> list[str]:
        raw = self.database.get_setting(STUDIO_LESSONS_SETTING_KEY)
        if not raw:
            return []
        try:
            data = json.loads(raw)
            if isinstance(data, list):
                return [str(x) for x in data if str(x).strip()]
        except Exception:
            pass
        return []

    def record_lesson(self, lesson: str) -> None:
        clean = (lesson or "").strip()[:320]
        if not clean:
            return
        with self._state_lock:
            lessons = self.get_lessons()
            if clean not in lessons:
                lessons.append(clean)
            if len(lessons) > 40:
                lessons = lessons[-40:]
            self.database.set_setting(
                STUDIO_LESSONS_SETTING_KEY, json.dumps(lessons, ensure_ascii=False)
            )

    def create_venture(
        self,
        *,
        name: str,
        venture_type: VentureType = "micro_saas",
        thesis: str = "",
        goal_id: str | None = None,
        allocated_llm_budget_usd: float | None = None,
        allocated_spend_eur: float | None = None,
        status: str = "ideating",
    ) -> VentureRecord:
        now = self._now_fn().isoformat()
        cfg = self.get_config()
        rec = VentureRecord(
            id=f"ven_{uuid.uuid4().hex[:10]}",
            name=name.strip()[:120],
            venture_type=venture_type,
            status=status,  # type: ignore[arg-type]
            goal_id=goal_id,
            thesis=thesis.strip(),
            allocated_llm_budget_usd=float(
                allocated_llm_budget_usd
                if allocated_llm_budget_usd is not None
                else cfg.default_venture_llm_budget_usd
            ),
            allocated_spend_eur=float(
                allocated_spend_eur
                if allocated_spend_eur is not None
                else cfg.default_venture_spend_eur
            ),
            created_at=now,
            updated_at=now,
        )
        self.database.upsert_venture(rec)
        self._emit_venture_updated(rec)
        return rec

    def get_venture(self, venture_id: str) -> VentureRecord | None:
        return self.database.get_venture(venture_id)

    def list_ventures(self, status: str | None = None, limit: int = 100) -> list[VentureRecord]:
        return self.database.list_ventures(status=status, limit=limit)

    def list_decisions(
        self, venture_id: str | None = None, limit: int = 20
    ) -> list[CeoDecisionRecord]:
        return self.database.list_ceo_decisions(venture_id=venture_id, limit=limit)

    def log_decision(
        self,
        *,
        action: CeoDecisionAction,
        rationale: str,
        venture_id: str | None = None,
        metrics_snapshot: dict[str, Any] | None = None,
    ) -> CeoDecisionRecord:
        dec = CeoDecisionRecord(
            id=f"cdec_{uuid.uuid4().hex[:10]}",
            venture_id=venture_id,
            action=action,
            rationale=rationale.strip()[:600],
            metrics_snapshot=dict(metrics_snapshot or {}),
            created_at=self._now_fn().isoformat(),
        )
        self.database.add_ceo_decision(dec)
        self._emit_ws("ceo_decision_logged", dec.model_dump())
        return dec

    def _emit_venture_updated(self, v: VentureRecord) -> None:
        self._emit_ws(
            "venture_updated",
            {
                "venture_id": v.id,
                "name": v.name,
                "venture_type": v.venture_type,
                "status": v.status,
                "goal_id": v.goal_id,
                "revenue_eur": v.revenue_eur,
                "llm_cost_usd": v.llm_cost_usd,
                "visitors": v.visitors,
                "paid_orders": v.paid_orders,
                "pivot_count": v.pivot_count,
            },
        )

    def _emit_ceo_status(self) -> None:
        ventures = self.list_ventures(limit=100)
        active = [v for v in ventures if v.status in ACTIVE_VENTURE_STATUSES]
        self._emit_ws(
            "ceo_status_updated",
            {
                "ceo_status": self._ceo_status,
                "ceo_model": self._resolve_ceo_model(),
                "active_ventures_count": len(active),
                "total_revenue_eur": round(sum(v.revenue_eur for v in ventures), 2),
                "total_llm_cost_usd": round(sum(v.llm_cost_usd for v in ventures), 4),
                "next_cycle_at": self._next_cycle_at,
                "last_cycle_at": self._last_cycle_at,
                "pause_reason": self._pause_reason,
            },
        )

    def get_overview(self) -> VentureStudioOverview:
        cfg = self.get_config()
        ventures = self.list_ventures(limit=100)
        self._sync_ventures_with_goals(ventures)
        decisions = self.list_decisions(limit=20)
        active = [v for v in ventures if v.status in ACTIVE_VENTURE_STATUSES]
        total_spend_eur = 0.0
        if self.goal_manager is not None:
            for v in ventures:
                if v.goal_id:
                    g = self.goal_manager.get_goal(v.goal_id)
                    if g is not None and g.autonomy_scope is not None:
                        total_spend_eur += float(g.autonomy_scope.spent_eur or 0.0)
        return VentureStudioOverview(
            ceo_status=self._ceo_status,
            ceo_model=self._resolve_ceo_model(),
            next_cycle_at=self._next_cycle_at,
            last_cycle_at=self._last_cycle_at,
            pause_reason=self._pause_reason,
            config=cfg,
            active_ventures_count=len(active),
            total_revenue_eur=round(sum(v.revenue_eur for v in ventures), 2),
            total_llm_cost_usd=round(sum(v.llm_cost_usd for v in ventures), 4),
            total_spend_eur=round(total_spend_eur, 2),
            ventures=ventures,
            recent_decisions=decisions,
        )

    def _sync_ventures_with_goals(self, ventures: list[VentureRecord]) -> None:
        if self.goal_manager is None:
            return
        for v in ventures:
            if not v.goal_id:
                continue
            g = self.goal_manager.get_goal(v.goal_id)
            if g is None:
                continue
            changed = False
            if abs(float(g.cost_usd) - v.llm_cost_usd) > 1e-6:
                v.llm_cost_usd = round(float(g.cost_usd), 4)
                changed = True
            if g.pivot_count > v.pivot_count:
                v.pivot_count = int(g.pivot_count)
                changed = True
            if changed:
                v.updated_at = self._now_fn().isoformat()
                self.database.upsert_venture(v)

    def start_ceo(self) -> VentureStudioOverview:
        if self.autonomy_policy is not None and getattr(
            self.autonomy_policy, "emergency_stop", False
        ):
            raise RuntimeError(
                "Arret d'urgence actif : desactivez emergency_stop avant de demarrer le CEO."
            )
        with self._state_lock:
            cfg = self.get_config()
            self._config = cfg.model_copy(update={"enabled": True})
            self._save_config()
            self._ceo_status = "active"
            self._pause_reason = None
            self._schedule_next_cycle()
            self._save_state()
            self._emit_ceo_status()
        return self.get_overview()

    def pause_ceo(
        self,
        reason: str | None = None,
        *,
        stop_active_missions: bool = False,
    ) -> VentureStudioOverview:
        with self._state_lock:
            self._cancel_wakeup()
            cfg = self.get_config()
            self._config = cfg.model_copy(update={"enabled": False})
            self._save_config()
            self._ceo_status = "paused"
            self._pause_reason = reason or "CEO mis en pause par l'utilisateur."
            self._next_cycle_at = None
            self._save_state()
            if stop_active_missions:
                for v in self.list_ventures(limit=100):
                    if v.status in ACTIVE_VENTURE_STATUSES:
                        if self.goal_manager is not None and v.goal_id:
                            try:
                                self.goal_manager.pause_goal(v.goal_id)
                            except Exception:
                                pass
                        v.status = "paused"
                        v.updated_at = self._now_fn().isoformat()
                        self.database.upsert_venture(v)
                        self._emit_venture_updated(v)
            self._emit_ceo_status()
        return self.get_overview()

    def emergency_stop(self) -> VentureStudioOverview:
        with self._state_lock:
            self.stop_background_loop()
            self._cancel_pending_approvals()
            cfg = self.get_config()
            self._config = cfg.model_copy(update={"enabled": False})
            self._save_config()
            self._ceo_status = "paused"
            self._pause_reason = "Arret d'urgence declenche."
            self._next_cycle_at = None
            self._save_state()
            for v in self.list_ventures(limit=100):
                if v.status in ACTIVE_VENTURE_STATUSES:
                    if self.goal_manager is not None and v.goal_id:
                        try:
                            self.goal_manager.cancel_goal(v.goal_id)
                        except Exception:
                            pass
                    v.status = "paused"
                    v.updated_at = self._now_fn().isoformat()
                    self.database.upsert_venture(v)
                    self._emit_venture_updated(v)
            self.log_decision(
                action="pause",
                rationale="Arret d'urgence : CEO et missions actives stoppes.",
            )
            self._emit_ceo_status()
        return self.get_overview()

    def pause_venture(self, venture_id: str) -> VentureRecord | None:
        v = self.get_venture(venture_id)
        if v is None:
            return None
        if self.goal_manager is not None and v.goal_id:
            try:
                self.goal_manager.pause_goal(v.goal_id)
            except Exception as exc:
                logger.warning("Echec pause_goal pour venture %s (%s): %s", v.id, v.goal_id, exc)
        v.status = "paused"
        v.updated_at = self._now_fn().isoformat()
        self.database.upsert_venture(v)
        self.log_decision(
            action="pause",
            venture_id=v.id,
            rationale="Venture mise en pause manuellement.",
            metrics_snapshot=self._snapshot_for(v),
        )
        self._emit_venture_updated(v)
        self._emit_ceo_status()
        return v

    def resume_venture(self, venture_id: str) -> VentureRecord | None:
        v = self.get_venture(venture_id)
        if v is None:
            return None
        if v.status == "killed":
            raise ValueError("Une venture tuee ne peut pas etre relancee.")
        if self.goal_manager is not None and v.goal_id:
            try:
                self.goal_manager.resume_goal(v.goal_id)
            except Exception as exc:
                logger.warning("Echec resume_goal pour venture %s (%s): %s", v.id, v.goal_id, exc)
        v.status = "building"
        v.updated_at = self._now_fn().isoformat()
        self.database.upsert_venture(v)
        self._emit_venture_updated(v)
        self._emit_ceo_status()
        return v

    def kill_venture(
        self, venture_id: str, *, reason: str = "Arret decide par l'utilisateur."
    ) -> VentureRecord | None:
        v = self.get_venture(venture_id)
        if v is None:
            return None
        if self.goal_manager is not None and v.goal_id:
            try:
                self.goal_manager.cancel_goal(v.goal_id)
            except Exception as exc:
                logger.warning("Echec cancel_goal pour venture %s (%s): %s", v.id, v.goal_id, exc)
        v.status = "killed"
        v.kill_reason = reason.strip()[:400]
        v.updated_at = self._now_fn().isoformat()
        v.last_evaluated_at = v.updated_at
        self.database.upsert_venture(v)
        self.record_lesson(f"Killed '{v.name}' ({v.venture_type}) : {v.kill_reason}")
        self.log_decision(
            action="kill",
            venture_id=v.id,
            rationale=v.kill_reason,
            metrics_snapshot=self._snapshot_for(v),
        )
        self._emit_venture_updated(v)
        self._emit_ceo_status()
        return v

    def scale_venture(
        self, venture_id: str, *, rationale: str = "Priorisation et scaling du canal rentable."
    ) -> VentureRecord | None:
        v = self.get_venture(venture_id)
        if v is None:
            return None
        if v.status == "killed":
            raise ValueError("Impossible de scaler une venture tuee.")
        cfg = self.get_config()
        all_ventures = self.list_ventures(limit=100)
        total_cost = sum(item.llm_cost_usd for item in all_ventures)
        remaining_portfolio = max(0.0, cfg.portfolio_stop_loss_usd - total_cost)
        bonus_budget = min(2.0, remaining_portfolio)
        if bonus_budget > 0:
            v.allocated_llm_budget_usd = round(v.allocated_llm_budget_usd + bonus_budget, 4)
        v.status = "scaling"
        v.updated_at = self._now_fn().isoformat()
        v.last_evaluated_at = v.updated_at
        self.database.upsert_venture(v)
        if self.goal_manager is not None and v.goal_id:
            try:
                self.goal_manager.steer_goal(
                    v.goal_id,
                    (
                        "[DIRECTIVE CEO - SCALE] Cette venture genere deja du revenu. "
                        "Double sur le canal d'acquisition qui convertit et optimise l'offre."
                    ),
                    resume=True,
                    extra_budget_usd=bonus_budget if bonus_budget >= 0.05 else None,
                )
            except Exception as exc:
                logger.warning(
                    "Echec steer_goal scale pour venture %s (%s): %s", v.id, v.goal_id, exc
                )
        self.log_decision(
            action="scale",
            venture_id=v.id,
            rationale=rationale,
            metrics_snapshot=self._snapshot_for(v),
        )
        self._emit_venture_updated(v)
        self._emit_ceo_status()
        return v

    @staticmethod
    def _snapshot_for(v: VentureRecord, *, diagnosis: str = "") -> dict[str, Any]:
        snap: dict[str, Any] = {
            "revenue_eur": round(v.revenue_eur, 2),
            "llm_cost_usd": round(v.llm_cost_usd, 4),
            "visitors": int(v.visitors),
            "paid_orders": int(v.paid_orders),
            "pivot_count": int(v.pivot_count),
        }
        if diagnosis:
            snap["diagnosis"] = diagnosis
        return snap

    async def _collect_venture_metrics(
        self, v: VentureRecord, goal: Any
    ) -> tuple[int, int, float, str]:
        visitors = v.visitors
        visitors_known = False
        paid_orders = v.paid_orders
        revenue_eur = v.revenue_eur
        diagnosis = "insufficient_data"

        if self._funnel_metrics_fetcher is not None:
            try:
                fm = await self._funnel_metrics_fetcher(v)
                if isinstance(fm, dict):
                    traffic = fm.get("traffic")
                    payments = fm.get("payments")
                    if (
                        isinstance(traffic, dict)
                        and traffic.get("visitors") is not None
                        and not traffic.get("error")
                    ):
                        visitors = int(traffic["visitors"])
                        visitors_known = True
                    if isinstance(payments, dict):
                        if payments.get("paid_orders") is not None:
                            paid_orders = int(payments["paid_orders"])
                        if payments.get("revenue_eur") is not None:
                            revenue_eur = float(payments["revenue_eur"])
                    if fm.get("diagnosis"):
                        diagnosis = str(fm["diagnosis"])
            except Exception:
                pass
        elif self.integration_toolkit is not None and hasattr(
            self.integration_toolkit, "get_funnel_metrics"
        ):
            try:
                from jarvis_core.tools.integrations import GetFunnelMetricsArgs

                fm = await self.integration_toolkit.get_funnel_metrics(
                    GetFunnelMetricsArgs(window_hours=24)
                )
                if isinstance(fm, dict) and fm.get("ok"):
                    traffic = fm.get("traffic")
                    payments = fm.get("payments")
                    if (
                        isinstance(traffic, dict)
                        and traffic.get("visitors") is not None
                        and not traffic.get("error")
                    ):
                        visitors = int(traffic["visitors"])
                        visitors_known = True
                    if isinstance(payments, dict):
                        if payments.get("paid_orders") is not None:
                            paid_orders = int(payments["paid_orders"])
                        if payments.get("revenue_eur") is not None:
                            revenue_eur = float(payments["revenue_eur"])
                    if fm.get("diagnosis"):
                        diagnosis = str(fm["diagnosis"])
            except Exception:
                pass

        if self.revenue_oracle is not None:
            try:
                oracle_cfg = (
                    goal.revenue_oracle.model_copy(deep=True)
                    if goal is not None and getattr(goal, "revenue_oracle", None) is not None
                    else RevenueOracleConfig(
                        target_eur=1.0,
                        providers=list(LIVE_REVENUE_PROVIDERS),
                        since=v.created_at,
                    )
                )
                rev_res = await self.revenue_oracle.check(
                    oracle_cfg,
                    goal_id=v.goal_id,
                    earn_mode=True,
                )
                if getattr(rev_res, "ok", False) and getattr(rev_res, "sources", None):
                    revenue_eur = max(revenue_eur, float(rev_res.delta_eur))
                    if paid_orders == 0 and revenue_eur >= 1.0:
                        paid_orders = 1
            except Exception:
                pass

        if paid_orders >= 1 or revenue_eur >= 1.0:
            diagnosis = "scale"
        elif visitors_known and visitors >= 30 and paid_orders == 0:
            diagnosis = "offer_conversion"
        elif visitors_known and visitors == 0:
            diagnosis = "distribution"
        else:
            diagnosis = "insufficient_data"

        return visitors, paid_orders, round(revenue_eur, 2), diagnosis

    @staticmethod
    def _format_idea_approval_description(proposal: VentureProposal, timeout_s: int) -> str:
        audience = proposal.target_audience or "Grand public, créateurs et petites entreprises"
        branding = (
            proposal.branding_direction
            or "Vitrine soignée, design anti-slop IA, aperçu réel avant achat"
        )
        channels = ", ".join(proposal.distribution_channels) or "Instagram, TikTok, email chauffé"
        return (
            f"Nouvelle idée SaaS proposée par le CEO : « {proposal.name} » "
            f"({proposal.venture_type}, {proposal.paid_offer_price_eur:.2f} €).\n"
            f"Concept : {proposal.problem_statement}\n"
            f"Audience : {audience}\n"
            f"Branding : {branding}\n"
            f"Canaux : {channels}\n"
            f"Sans réponse après {timeout_s}s, l'idée sera acceptée et lancée automatiquement."
        )

    def _cancel_pending_approvals(self) -> None:
        for task in list(self._approval_tasks.values()):
            if task is not None and not task.done():
                task.cancel()
        self._approval_tasks.clear()
        self._pending_idea_approvals.clear()

    def _request_idea_approval(
        self,
        *,
        proposal: VentureProposal,
        cfg: VentureStudioConfig,
        venture_budget_usd: float,
    ) -> str:
        timeout_s = int(cfg.idea_approval_timeout_seconds)
        description = self._format_idea_approval_description(proposal, timeout_s)
        req = self.approvals.create_request(
            tool_name=CEO_IDEA_APPROVAL_TOOL,
            arguments={
                "name": proposal.name,
                "venture_type": proposal.venture_type,
                "paid_offer_price_eur": proposal.paid_offer_price_eur,
                "target_audience": proposal.target_audience,
                "branding_direction": proposal.branding_direction,
                "distribution_channels": list(proposal.distribution_channels),
                "timeout_seconds": timeout_s,
            },
            description=description,
            risk=RiskLevel.SENSITIVE,
            ttl_seconds=float(timeout_s),
        )
        self._pending_idea_approvals[req.id] = {
            "proposal": proposal,
            "venture_budget_usd": venture_budget_usd,
            "requested_at": self._now_fn().isoformat(),
        }
        self.log_decision(
            action="hold",
            rationale=(
                f"Idée proposée pour validation : '{proposal.name}' "
                f"({proposal.paid_offer_price_eur:.2f} €) — "
                f"acceptation automatique après {timeout_s}s."
            ),
            metrics_snapshot={
                "approval_id": req.id,
                "timeout_seconds": timeout_s,
                "venture_type": proposal.venture_type,
            },
        )
        self._approval_tasks[req.id] = asyncio.create_task(
            self._await_idea_approval(req.id, proposal, cfg, venture_budget_usd),
            name=f"jarvis-ceo-idea-approval-{req.id[:12]}",
        )
        return req.id

    async def _await_idea_approval(
        self,
        approval_id: str,
        proposal: VentureProposal,
        cfg: VentureStudioConfig,
        venture_budget_usd: float,
    ) -> VentureRecord | None:
        timeout_s = float(cfg.idea_approval_timeout_seconds)
        try:
            status = await self.approvals.wait_for_decision(approval_id, timeout=timeout_s)
        except asyncio.CancelledError:
            return None
        finally:
            self._pending_idea_approvals.pop(approval_id, None)
            self._approval_tasks.pop(approval_id, None)

        if status == "denied":
            self.record_lesson(
                f"Idée refusée par l'utilisateur : '{proposal.name}' "
                f"({proposal.venture_type}) — {proposal.problem_statement[:140]}"
            )
            self.log_decision(
                action="hold",
                rationale=f"Idée '{proposal.name}' refusée par l'utilisateur : lancement annulé.",
                metrics_snapshot={"approval_id": approval_id, "decision": "denied"},
            )
            self._emit_ceo_status()
            return None

        if status in ("approved", "expired"):
            if status == "expired":
                mem_req = self.approvals.get_request(approval_id)
                if mem_req is not None:
                    mem_req.status = "approved"
                try:
                    self.database.decide_approval(approval_id, True)
                except Exception:
                    pass
                self._emit_ws(
                    "approval.resolved",
                    {
                        "id": approval_id,
                        "approved": True,
                        "status": "approved",
                        "channel": "timeout_auto_accept",
                    },
                )
            if self.autonomy_policy is not None and getattr(
                self.autonomy_policy, "emergency_stop", False
            ):
                self.log_decision(
                    action="pause",
                    rationale=(f"Lancement de '{proposal.name}' annulé : arrêt d'urgence actif."),
                )
                return None
            live_cfg = self.get_config()
            note = (
                "Approuvée par l'utilisateur"
                if status == "approved"
                else "Acceptée automatiquement après expiration de l'alerte"
            )
            spawned = await self._spawn_one_venture(
                proposal=proposal,
                cfg=live_cfg,
                venture_budget_usd=venture_budget_usd,
                approval_note=note,
            )
            self._emit_ceo_status()
            return spawned

        return None

    async def _spawn_one_venture(
        self,
        *,
        proposal: VentureProposal,
        cfg: VentureStudioConfig,
        venture_budget_usd: float,
        approval_note: str = "",
    ) -> VentureRecord | None:
        if self.goal_manager is None:
            return None

        slug = _slugify(proposal.name)
        sandbox_ok = is_sandbox_ready()
        plan_lines = "\n".join(f"- {step}" for step in proposal.first_48h_plan)
        promo_lines = "\n".join(f"- {step}" for step in proposal.promo_kit_plan)
        audience_text = (
            proposal.target_audience
            or "Public large : particuliers, vendeurs en ligne, créateurs et petites entreprises."
        )
        branding_text = (
            proposal.branding_direction
            or "Direction éditoriale soignée, typographie nette, aperçu réel avant achat, zéro cliché slop IA."
        )
        if proposal.venture_type in ("micro_saas", "dev_tool", "digital_product"):
            arch_block = (
                f"Offre V1 obligatoire : achat unique {proposal.paid_offer_price_eur:.2f} EUR "
                f"via Polar Checkout Link / License Key (`billing_type={proposal.billing_type}`, "
                "aucun don, aucun PWYW a 0 EUR, aucun abonnement pur en V1).\n"
                f"Paywall Zero-Auth Pay-to-Export : {proposal.paywall_preview or 'apercu gratuit sans compte -> paiement Polar debloque export/correctif complet.'}\n"
                f"Architecture : {proposal.edge_architecture} (100% Cloudflare Edge stateless, MVP < 6h).\n"
                f"Score interne : {proposal.effective_score}/10\n"
            )
        else:
            arch_block = f"Offre / Monétisation : {proposal.paid_offer_price_eur:.2f} EUR\n"
        promo_block = (
            "Kit Pub Humaine & Organique (PROMO_KIT.md obligatoire) :\n"
            "- Protocole de warm-up email progressif anti-spam (SPF/DKIM/DMARC, montée en volume douce, 3 modèles d'emails courts humains).\n"
            "- Scripts courts Instagram Reels & TikTok avant/après réalisables de manière humaine et organique.\n"
            + (f"{promo_lines}\n" if promo_lines else "")
        )
        extra_instructions = (
            f"[VENTURE STUDIO - BRIEF CEO]\n"
            f"Projet : {proposal.name} (type: {proposal.venture_type}, dossier: {slug})\n"
            f"Probleme cible : {proposal.problem_statement}\n"
            f"Audience cible : {audience_text} (expérience « zéro effort » : résultat bluffant et bien organisé en 1–2 clics).\n"
            f"Personal branding & design anti-slop IA : {branding_text} (zéro dégradé violet néon, zéro emoji décoratif, typographie et hiérarchie soignées, vrai aperçu produit).\n"
            f"{arch_block}"
            f"Canaux cibles : {', '.join(proposal.distribution_channels)}\n"
            f"{promo_block}"
            f"Plan 48h :\n{plan_lines}\n"
            f"Critere d'arret chiffre : {proposal.kill_criteria}"
        )

        try:
            goal_create = await build_earn_mission(
                revenue_oracle=self.revenue_oracle,
                max_spend_eur=cfg.default_venture_spend_eur,
                stop_loss_usd=venture_budget_usd,
                max_wall_days=max(1, int(cfg.kill_after_days_no_traction) + 3),
                target_eur=1.0,
                allow_shell=sandbox_ok,
                sandbox_ready=sandbox_ok,
                extra_instructions=extra_instructions,
            )
        except EarnPreflightError as exc:
            self.log_decision(
                action="hold",
                rationale=f"Spawn differe : {exc}",
            )
            return None

        goal_rec = self.goal_manager.start_goal(
            goal_text=goal_create.goal,
            max_cost_usd=goal_create.max_cost_usd,
            orchestrator_model=goal_create.orchestrator_model,
            allowed_models=goal_create.allowed_models,
            notify_on_finish=goal_create.notify_on_finish,
            autonomy_scope=goal_create.autonomy_scope,
            revenue_oracle=goal_create.revenue_oracle,
            mission_config=goal_create.mission_config,
        )
        venture = self.create_venture(
            name=proposal.name,
            venture_type=proposal.venture_type,
            thesis=proposal.to_thesis(),
            goal_id=goal_rec.id,
            allocated_llm_budget_usd=venture_budget_usd,
            allocated_spend_eur=cfg.default_venture_spend_eur,
            status="building",
        )
        note_suffix = f" [{approval_note}]" if approval_note else ""
        self.log_decision(
            action="spawn",
            venture_id=venture.id,
            rationale=(
                f"Lancement '{venture.name}' ({venture.venture_type}, offre "
                f"{proposal.paid_offer_price_eur:.2f} EUR){note_suffix} -> mission {goal_rec.id}."
            ),
            metrics_snapshot=self._snapshot_for(venture),
        )
        return venture

    def _cancel_wakeup(self) -> None:
        if self._wakeup_task is not None and not self._wakeup_task.done():
            self._wakeup_task.cancel()
        self._wakeup_task = None

    def auto_resume_on_boot(self, *, start_loop: bool = False) -> bool:
        """Reprend automatiquement le daemon CEO au demarrage si enabled=True et sain."""
        with self._state_lock:
            cfg = self.get_config()
            if not cfg.enabled:
                return False
            if self.autonomy_policy is not None and getattr(
                self.autonomy_policy, "emergency_stop", False
            ):
                self.pause_ceo("Arret d'urgence actif au demarrage.", stop_active_missions=True)
                return False
            ventures = self.list_ventures(limit=100)
            self._sync_ventures_with_goals(ventures)
            total_cost = round(sum(v.llm_cost_usd for v in ventures), 4)
            if total_cost >= cfg.portfolio_stop_loss_usd:
                self.pause_ceo(
                    f"Stop-loss portefeuille deja atteint (${total_cost:.2f} / ${cfg.portfolio_stop_loss_usd:.2f}).",
                    stop_active_missions=True,
                )
                return False
            self._ceo_status = "active"
            self._pause_reason = None
            if not self._next_cycle_at:
                self._schedule_next_cycle()
            self._save_state()
            self._emit_ceo_status()
            if start_loop:
                self.start_background_loop()
            return True

    def start_background_loop(self, poll_interval_s: float = 30.0) -> None:
        if self._loop_task is not None and not self._loop_task.done():
            return

        async def _loop() -> None:
            while True:
                try:
                    await asyncio.sleep(poll_interval_s)
                    await self.maybe_run_scheduled_cycle()
                except asyncio.CancelledError:
                    break
                except Exception:
                    continue

        try:
            self._loop_task = asyncio.create_task(_loop(), name="jarvis-ceo-daemon")
        except RuntimeError:
            self._loop_task = None

    def stop_background_loop(self) -> None:
        self._cancel_wakeup()
        self._cancel_pending_approvals()
        if self._loop_task is not None and not self._loop_task.done():
            self._loop_task.cancel()
        self._loop_task = None

    def _schedule_debounced_wakeup(self, reason: str) -> bool:
        cfg = self.get_config()
        if not cfg.enabled or self._ceo_status != "active":
            return False
        if self.autonomy_policy is not None and getattr(
            self.autonomy_policy, "emergency_stop", False
        ):
            return False

        self._cancel_wakeup()

        async def _debounced() -> None:
            try:
                if self._debounce_seconds > 0:
                    await asyncio.sleep(self._debounce_seconds)
                await self.run_ceo_cycle(force=False)
            except asyncio.CancelledError:
                return
            except Exception:
                return

        try:
            self._wakeup_task = asyncio.create_task(
                _debounced(), name=f"jarvis-ceo-wakeup-{reason[:24]}"
            )
            return True
        except RuntimeError:
            self._wakeup_task = None
            return False

    def notify_goal_event(self, goal_id: str, reason: str = "goal_finished") -> bool:
        """Reveil evenementiel debounced lorsqu'une mission enfant du CEO se termine/echoue."""
        cfg = self.get_config()
        if not cfg.enabled or self._ceo_status != "active":
            return False
        matched = any(
            v.goal_id == goal_id and v.status != "killed" for v in self.list_ventures(limit=100)
        )
        if not matched:
            return False
        return self._schedule_debounced_wakeup(reason)

    def notify_revenue_event(self, goal_id: str | None, amount_eur: float) -> bool:
        """Reveil evenementiel debounced lorsqu'une vente live est detectee sur une venture."""
        if amount_eur <= 0:
            return False
        cfg = self.get_config()
        if not cfg.enabled or self._ceo_status != "active":
            return False
        ventures = self.list_ventures(limit=100)
        if goal_id:
            matched = any(
                v.goal_id == goal_id and v.status in ACTIVE_VENTURE_STATUSES for v in ventures
            )
        else:
            matched = any(v.status in ACTIVE_VENTURE_STATUSES for v in ventures)
        if not matched:
            return False
        return self._schedule_debounced_wakeup("revenue_detected")

    async def maybe_run_scheduled_cycle(self) -> dict[str, Any] | None:
        cfg = self.get_config()
        if not cfg.enabled or self._ceo_status != "active":
            return None
        now = self._now_fn()
        if self._next_cycle_at is not None:
            next_dt = _parse_iso_dt(self._next_cycle_at)
            if next_dt is not None and now < next_dt:
                return None
        return await self.run_ceo_cycle(force=False)

    async def run_ceo_cycle(self, *, force: bool = False) -> dict[str, Any]:
        """Execute un cycle complet de supervision CEO : stop-loss, eval, kill/pivot/scale, spawn."""
        async with self._cycle_lock:
            cfg = self.get_config()
            if not force and not cfg.enabled:
                return {"ok": True, "skipped": True, "reason": "ceo_disabled"}

            if self.autonomy_policy is not None and getattr(
                self.autonomy_policy, "emergency_stop", False
            ):
                self.pause_ceo("Arret d'urgence actif.", stop_active_missions=True)
                return {"ok": False, "paused": True, "reason": "emergency_stop"}

            now = self._now_fn()
            now_iso = now.isoformat()
            ventures = self.list_ventures(limit=100)
            self._sync_ventures_with_goals(ventures)

            total_llm_cost = round(sum(v.llm_cost_usd for v in ventures), 4)
            if total_llm_cost >= cfg.portfolio_stop_loss_usd:
                reason = (
                    f"Stop-loss portefeuille atteint "
                    f"(${total_llm_cost:.2f} / ${cfg.portfolio_stop_loss_usd:.2f})."
                )
                self.log_decision(
                    action="pause",
                    rationale=reason,
                    metrics_snapshot={"total_llm_cost_usd": total_llm_cost},
                )
                self.pause_ceo(reason, stop_active_missions=True)
                self._last_cycle_at = now_iso
                return {
                    "ok": True,
                    "paused": True,
                    "reason": "portfolio_stop_loss",
                    "total_llm_cost_usd": total_llm_cost,
                }

            actions_taken: list[dict[str, Any]] = []
            active_ventures = [v for v in ventures if v.status in ACTIVE_VENTURE_STATUSES]

            for v in active_ventures:
                goal = (
                    self.goal_manager.get_goal(v.goal_id)
                    if (self.goal_manager and v.goal_id)
                    else None
                )
                visitors, paid_orders, revenue_eur, diagnosis = await self._collect_venture_metrics(
                    v, goal
                )
                v.visitors = visitors
                v.paid_orders = paid_orders
                v.revenue_eur = revenue_eur
                v.last_evaluated_at = now_iso
                v.updated_at = now_iso
                if goal is not None:
                    v.llm_cost_usd = round(float(goal.cost_usd), 4)
                    v.pivot_count = max(v.pivot_count, int(goal.pivot_count))

                created_dt = _parse_iso_dt(v.created_at) or now
                age_days = max(0.0, (now - created_dt).total_seconds() / 86400.0)
                deploy_anchor_dt = created_dt
                if goal is not None and getattr(goal, "mission_config", None) is not None:
                    deps = getattr(goal.mission_config, "deployments", None) or []
                    if deps:
                        dep_dt = _parse_iso_dt(getattr(deps[0], "checked_at", None))
                        if dep_dt is not None:
                            deploy_anchor_dt = dep_dt
                hours_since_deploy = max(0.0, (now - deploy_anchor_dt).total_seconds() / 3600.0)
                last_piv_dt = _parse_iso_dt(v.last_pivoted_at)
                hours_since_last_pivot = (
                    max(0.0, (now - last_piv_dt).total_seconds() / 3600.0)
                    if last_piv_dt is not None
                    else None
                )
                grace_elapsed = hours_since_deploy >= float(cfg.min_hours_before_pivot)
                pivot_cooldown_ok = (
                    hours_since_last_pivot is None
                    or hours_since_last_pivot >= float(cfg.min_hours_between_pivots)
                )

                no_traction_timeout = (
                    v.revenue_eur == 0.0
                    and grace_elapsed
                    and age_days >= float(cfg.kill_after_days_no_traction)
                    and (
                        (v.visitors == 0 and v.paid_orders == 0)
                        or (v.paid_orders == 0 and v.pivot_count >= 2)
                    )
                )
                budget_exhausted_no_sales = (
                    v.revenue_eur == 0.0
                    and v.paid_orders == 0
                    and v.allocated_llm_budget_usd > 0
                    and v.llm_cost_usd >= v.allocated_llm_budget_usd
                )

                if v.revenue_eur >= 1.0:
                    if v.status != "scaling":
                        self.database.upsert_venture(v)
                        scaled = self.scale_venture(
                            v.id,
                            rationale=(
                                f"Revenu verifie {v.revenue_eur:.2f} EUR "
                                f"({v.paid_orders} commande(s)) -> scaling."
                            ),
                        )
                        if scaled is not None:
                            actions_taken.append({"venture_id": v.id, "action": "scale"})
                    else:
                        self.database.upsert_venture(v)
                        self._emit_venture_updated(v)
                elif no_traction_timeout or budget_exhausted_no_sales:
                    kill_reason = (
                        f"Budget LLM epuise (${v.llm_cost_usd:.2f}/${v.allocated_llm_budget_usd:.2f}) sans vente."
                        if budget_exhausted_no_sales
                        else f"Aucune traction apres {age_days:.1f}j (visiteurs={v.visitors}, ventes={v.paid_orders})."
                    )
                    self.database.upsert_venture(v)
                    self.kill_venture(v.id, reason=kill_reason)
                    actions_taken.append({"venture_id": v.id, "action": "kill"})
                elif (
                    diagnosis in ("distribution", "offer_conversion")
                    and v.pivot_count < 2
                    and grace_elapsed
                    and pivot_cooldown_ok
                ):
                    v.pivot_count += 1
                    v.last_pivoted_at = now_iso
                    v.status = "measuring"
                    # Persister pivot_count et last_pivoted_at AVANT de relancer la mission enfant
                    self.database.upsert_venture(v)
                    directive = (
                        "Aucune visite detectee : change de canal d'acquisition et de hook sans recoder le produit."
                        if diagnosis == "distribution"
                        else "Trafic present sans vente : ajuste l'offre, la proposition de valeur ou le prix."
                    )
                    if self.goal_manager is not None and v.goal_id:
                        try:
                            self.goal_manager.steer_goal(
                                v.goal_id,
                                f"[DIRECTIVE CEO - PIVOT #{v.pivot_count}] Appelle `pivot_strategy` : {directive}",
                                resume=True,
                            )
                        except Exception as exc:
                            logger.warning(
                                "Echec steer_goal pivot pour venture %s (%s): %s",
                                v.id,
                                v.goal_id,
                                exc,
                            )
                    self.log_decision(
                        action="pivot",
                        venture_id=v.id,
                        rationale=f"Pivot #{v.pivot_count} ({diagnosis}) : {directive}",
                        metrics_snapshot=self._snapshot_for(v, diagnosis=diagnosis),
                    )
                    self._emit_venture_updated(v)
                    actions_taken.append({"venture_id": v.id, "action": "pivot"})
                else:
                    if (
                        v.status == "ideating"
                        and goal is not None
                        and goal.status in ("planning", "running")
                    ):
                        v.status = "building"
                    self.database.upsert_venture(v)
                    self._emit_venture_updated(v)

            # Phase SPAWN uniquement si des slots sont disponibles (Python-first: 0 appel LLM au repos)
            refreshed = self.list_ventures(limit=100)
            active_count = sum(1 for v in refreshed if v.status in ACTIVE_VENTURE_STATUSES)
            pending_count = len(self._pending_idea_approvals)
            occupied_count = active_count + pending_count
            total_llm_cost = round(sum(v.llm_cost_usd for v in refreshed), 4)
            remaining_portfolio = round(cfg.portfolio_stop_loss_usd - total_llm_cost, 4)

            llm_calls = 0
            spawn_attempted = False
            if occupied_count < cfg.max_active_ventures and remaining_portfolio >= 0.5:
                spawn_attempted = True
                slots_free = cfg.max_active_ventures - occupied_count
                if self.router is not None:
                    llm_calls += 1
                existing_for_ideator = list(refreshed)
                for pid, pending_item in self._pending_idea_approvals.items():
                    pending_prop = pending_item["proposal"]
                    existing_for_ideator.append(
                        VentureRecord(
                            id=f"pending_{pid}",
                            name=pending_prop.name,
                            venture_type=pending_prop.venture_type,
                            status="ideating",
                            thesis=pending_prop.to_thesis(),
                            created_at=str(pending_item.get("requested_at") or now_iso),
                            updated_at=now_iso,
                        )
                    )
                proposals = await self.ideator.generate_proposals(
                    count=slots_free,
                    allowed_types=list(cfg.allowed_venture_types),
                    existing_ventures=existing_for_ideator,
                    lessons=self.get_lessons(),
                )
                if not proposals:
                    self.log_decision(
                        action="hold",
                        rationale="Aucune idee executable (integrations de paiement ou types eligibles indisponibles).",
                    )
                for prop in proposals:
                    if remaining_portfolio < 0.5:
                        break
                    venture_budget = min(cfg.default_venture_llm_budget_usd, remaining_portfolio)
                    if self.approvals is not None and cfg.require_idea_approval:
                        approval_id = self._request_idea_approval(
                            proposal=prop,
                            cfg=cfg,
                            venture_budget_usd=venture_budget,
                        )
                        remaining_portfolio = round(remaining_portfolio - venture_budget, 4)
                        actions_taken.append(
                            {
                                "action": "propose_pending",
                                "approval_id": approval_id,
                                "name": prop.name,
                            }
                        )
                    else:
                        spawned = await self._spawn_one_venture(
                            proposal=prop,
                            cfg=cfg,
                            venture_budget_usd=venture_budget,
                        )
                        if spawned is None:
                            break
                        remaining_portfolio = round(remaining_portfolio - venture_budget, 4)
                        actions_taken.append({"venture_id": spawned.id, "action": "spawn"})

            self._last_cycle_at = now_iso
            if cfg.enabled:
                self._ceo_status = "active"
                self._schedule_next_cycle()
            self._save_state()
            self._emit_ceo_status()
            return {
                "ok": True,
                "paused": False,
                "noop": len(actions_taken) == 0 and not spawn_attempted,
                "llm_calls": llm_calls,
                "actions": actions_taken,
                "last_cycle_at": self._last_cycle_at,
                "next_cycle_at": self._next_cycle_at,
            }
