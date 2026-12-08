"""Tests du mode mission persistante : relance apres paused_budget, stop-loss, veille, lecons, oracle."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from jarvis_core.agent.orchestrator import GoalManager
from jarvis_core.integrations.revenue_oracle import RevenueOracle
from jarvis_core.llm.base import BudgetExceededError
from jarvis_core.llm.catalog import ModelSelectionCatalog
from jarvis_core.memory.schema import MemoryDatabase
from jarvis_core.security import SecretStore
from jarvis_core.tools.autonomy import AutonomyPolicy
from jarvis_core.tools.registry import ToolRegistry
from jarvis_core.vault import SecretVault
from jarvis_shared.models import StreamDelta, ToolCall, Usage
from jarvis_shared.rest_models import (
    GoalAutonomyScope,
    MissionConfig,
    RevenueOracleConfig,
)


class _PersistentRouter:
    """Router LLM scripte avec suivi des prompts de reprise et simulation de BudgetExceededError."""

    def __init__(
        self, turns: list[list[ToolCall] | Exception], *, cost_per_call: float = 0.0
    ) -> None:
        self._turns = list(turns)
        self.calls = 0
        self.cost_per_call = cost_per_call
        self.seen_user_prompts: list[str] = []
        self.providers = {"gemini": MagicMock(is_available=lambda: True)}

    def get_role_route(self, role: str) -> Any:
        return MagicMock(model="gemini-4-argon", provider="gemini", fallback_models=[])

    def _is_provider_configured(self, prov: Any) -> bool:
        return True

    async def complete(self, **kwargs: Any) -> StreamDelta:
        msgs = kwargs.get("messages") or []
        for m in reversed(msgs):
            if getattr(m, "role", None) and str(m.role.value) == "user":
                self.seen_user_prompts.append(str(m.content or ""))
                break
        idx = self.calls
        self.calls += 1
        item = self._turns[idx] if idx < len(self._turns) else []
        if isinstance(item, Exception):
            raise item
        return StreamDelta(
            text="",
            tool_calls=item,
            usage=Usage(
                input_tokens=10,
                output_tokens=10,
                total_tokens=20,
                cost_usd=self.cost_per_call,
            ),
            done=True,
        )


def _make_manager(
    tmp_path: Path,
    router: Any,
    *,
    policy: AutonomyPolicy | None = None,
    oracle: RevenueOracle | None = None,
    channels: dict[str, Any] | None = None,
) -> tuple[GoalManager, MemoryDatabase, RevenueOracle]:
    db = MemoryDatabase(tmp_path / "persistent.db")
    store = SecretStore(
        service_name=f"jarvis-p-{tmp_path.name}", credentials_dir=tmp_path / "creds"
    )
    vault = SecretVault(store, database=db)
    rev = oracle or RevenueOracle(store, secret_vault=vault, database=db)
    pol = policy or AutonomyPolicy(mode="autonomous")
    reg = ToolRegistry(autonomy_policy=pol, secret_vault=vault)
    mgr = GoalManager(
        router=router,
        tool_registry=reg,
        catalog=ModelSelectionCatalog(),
        database=db,
        policy=pol,
        channels=channels or {},
        secret_vault=vault,
        revenue_oracle=rev,
        auto_restart_delay_s=0.0,
    )
    return mgr, db, rev


@pytest.mark.asyncio
async def test_persistent_mission_auto_resumes_after_paused_budget_and_injects_lessons(
    tmp_path: Path,
) -> None:
    # Cycle 1 : plan_goal -> pivot_strategy (remplit lessons) -> cout >= max_cost_usd (0.10) -> paused_budget
    # Cycle 2 : relance auto avec extra_budget_usd et lessons injectees -> request_secret (waiting_user)
    router = _PersistentRouter(
        [
            [
                ToolCall(
                    id="t1",
                    name="plan_goal",
                    arguments={
                        "title": "Offre 1",
                        "success_criteria": ["1 EUR"],
                        "subtasks": [
                            {
                                "id": "s1",
                                "title": "Landing page",
                                "instructions": "Faire page",
                                "role_profile": "general",
                            }
                        ],
                    },
                )
            ],
            [
                ToolCall(
                    id="t2",
                    name="pivot_strategy",
                    arguments={"reason": "Zero trafic", "new_direction": "Micro-outil API"},
                )
            ],
            [
                ToolCall(
                    id="t3",
                    name="request_secret",
                    arguments={"key": "stripe_key", "category": "api_key", "reason": "Cle Stripe"},
                )
            ],
        ],
        cost_per_call=0.06,
    )
    mgr, _db, _rev = _make_manager(tmp_path, router)
    goal = mgr.start_goal(
        "Genere 1 EUR",
        max_cost_usd=0.10,
        revenue_oracle=RevenueOracleConfig(target_eur=1.0, providers=["manual_ledger"]),
        mission_config=MissionConfig(persistent=True, stop_loss_usd=5.0),
    )

    # Attendre que la relance automatique se termine sur waiting_user
    for _ in range(40):
        g = mgr.get_goal(goal.id)
        if g and g.status == "waiting_user" and goal.id not in mgr._bg_tasks:
            break
        await asyncio.sleep(0.05)

    final = mgr.get_goal(goal.id)
    assert final is not None
    assert final.status == "waiting_user"
    assert final.mission_config is not None
    assert len(final.mission_config.lessons) == 1
    assert "Zero trafic" in final.mission_config.lessons[0]
    # La reprise a bien injecte les lecons dans le prompt orchestrateur
    assert any("Zero trafic" in p for p in router.seen_user_prompts[2:])
    assert final.max_cost_usd > 0.10


@pytest.mark.asyncio
async def test_persistent_mission_abandoned_on_stop_loss_and_notifies(tmp_path: Path) -> None:
    sent_msgs: list[str] = []

    class _FakeTg:
        async def send(self, text: str, urgency: int = 0) -> None:
            sent_msgs.append(text)

    router = _PersistentRouter(
        [
            [
                ToolCall(
                    id="t1",
                    name="plan_goal",
                    arguments={
                        "title": "Offre",
                        "success_criteria": ["1 EUR"],
                        "subtasks": [
                            {
                                "id": "s1",
                                "title": "Test",
                                "instructions": "Test",
                                "role_profile": "general",
                            }
                        ],
                    },
                )
            ]
        ],
        cost_per_call=0.50,
    )
    mgr, _db, _rev = _make_manager(tmp_path, router, channels={"telegram": _FakeTg()})
    goal = mgr.start_goal(
        "Genere 1 EUR",
        max_cost_usd=0.40,
        autonomy_scope=GoalAutonomyScope(spent_eur=1.5),
        revenue_oracle=RevenueOracleConfig(target_eur=1.0, providers=["manual_ledger"]),
        mission_config=MissionConfig(
            persistent=True,
            stop_loss_usd=0.45,
            lessons=["Essai 1 sans conversion"],
        ),
    )
    await asyncio.wait_for(mgr._bg_tasks[goal.id], timeout=5.0)

    final = mgr.get_goal(goal.id)
    assert final is not None
    assert final.status == "abandoned"
    assert "Stop-loss atteint" in final.final_summary
    assert "1.50 EUR" in final.final_summary
    assert "Essai 1 sans conversion" in final.final_summary
    assert len(sent_msgs) == 1
    assert "Stop-loss atteint" in sent_msgs[0]


@pytest.mark.asyncio
async def test_persistent_mission_abandoned_on_max_wall_days(tmp_path: Path) -> None:
    router = _PersistentRouter(
        [
            [
                ToolCall(
                    id="t1",
                    name="plan_goal",
                    arguments={
                        "title": "Offre",
                        "success_criteria": ["1 EUR"],
                        "subtasks": [
                            {
                                "id": "s1",
                                "title": "Test",
                                "instructions": "Test",
                                "role_profile": "general",
                            }
                        ],
                    },
                )
            ]
        ],
        cost_per_call=0.20,
    )
    mgr, _db, _rev = _make_manager(tmp_path, router)
    goal = mgr.start_goal(
        "Genere 1 EUR",
        max_cost_usd=0.15,
        revenue_oracle=RevenueOracleConfig(target_eur=1.0, providers=["manual_ledger"]),
        mission_config=MissionConfig(persistent=True, stop_loss_usd=10.0, max_wall_days=3),
    )
    # Antidater created_at de 4 jours
    goal.created_at = (datetime.now(timezone.utc) - timedelta(days=4)).isoformat()
    mgr._persist_goal(goal)

    await asyncio.wait_for(mgr._bg_tasks[goal.id], timeout=5.0)
    final = mgr.get_goal(goal.id)
    assert final is not None
    assert final.status == "abandoned"
    assert "3 jours" in final.final_summary


@pytest.mark.asyncio
async def test_persistent_mission_daily_budget_sleeps_until_next_day(tmp_path: Path) -> None:
    router = _PersistentRouter([BudgetExceededError(10.0, 10.0, "openrouter")])
    mgr, _db, _rev = _make_manager(tmp_path, router)
    goal = mgr.start_goal(
        "Genere 1 EUR",
        max_cost_usd=1.0,
        revenue_oracle=RevenueOracleConfig(target_eur=1.0, providers=["manual_ledger"]),
        mission_config=MissionConfig(persistent=True, stop_loss_usd=10.0),
    )
    await asyncio.wait_for(mgr._bg_tasks[goal.id], timeout=5.0)

    final = mgr.get_goal(goal.id)
    assert final is not None
    assert final.status == "sleeping"
    assert final.wake_at is not None
    assert "Plafond journalier" in (final.sleep_reason or "")


@pytest.mark.asyncio
async def test_persistent_mission_stops_on_emergency_stop_and_never_resumes_waiting_user(
    tmp_path: Path,
) -> None:
    policy = AutonomyPolicy(mode="autonomous")
    router = _PersistentRouter(
        [
            [
                ToolCall(
                    id="t1",
                    name="request_secret",
                    arguments={"key": "iban", "category": "iban", "reason": "IBAN requis"},
                )
            ]
        ]
    )
    mgr, _db, _rev = _make_manager(tmp_path, router, policy=policy)
    goal = mgr.start_goal(
        "Genere 1 EUR",
        max_cost_usd=1.0,
        revenue_oracle=RevenueOracleConfig(target_eur=1.0, providers=["manual_ledger"]),
        mission_config=MissionConfig(persistent=True, stop_loss_usd=10.0),
    )
    await asyncio.wait_for(mgr._bg_tasks[goal.id], timeout=5.0)
    assert mgr.get_goal(goal.id).status == "waiting_user"  # type: ignore[union-attr]
    assert router.calls == 1

    # Emergency stop bloque toute relance
    policy.emergency_stop = True
    with pytest.raises(RuntimeError):
        mgr.start_goal("Autre", mission_config=MissionConfig(persistent=True))


@pytest.mark.asyncio
async def test_persistent_mission_honors_user_pause_and_resumes_only_manually(
    tmp_path: Path,
) -> None:
    router = _PersistentRouter(
        [
            [
                ToolCall(
                    id="t1",
                    name="plan_goal",
                    arguments={
                        "title": "Offre",
                        "success_criteria": ["1 EUR"],
                        "subtasks": [
                            {
                                "id": "s1",
                                "title": "Step 1",
                                "instructions": "Faire",
                                "role_profile": "general",
                            }
                        ],
                    },
                )
            ],
            [
                ToolCall(
                    id="t2",
                    name="request_secret",
                    arguments={"key": "iban", "category": "iban", "reason": "IBAN"},
                )
            ],
        ]
    )
    mgr, _db, _rev = _make_manager(tmp_path, router)
    goal = mgr.start_goal(
        "Genere 1 EUR",
        max_cost_usd=5.0,
        revenue_oracle=RevenueOracleConfig(target_eur=1.0, providers=["manual_ledger"]),
        mission_config=MissionConfig(persistent=True, stop_loss_usd=10.0),
    )

    # Pause utilisateur pendant l'execution -> doit rester en paused (jamais relance auto)
    paused = mgr.pause_goal(goal.id)
    assert paused is not None
    assert paused.mission_config is not None
    assert paused.mission_config.user_paused is True
    await asyncio.wait_for(mgr._bg_tasks[goal.id], timeout=5.0)
    after_pause = mgr.get_goal(goal.id)
    assert after_pause is not None
    assert after_pause.status == "paused"
    assert after_pause.mission_config is not None
    assert after_pause.mission_config.user_paused is True

    # Reprise manuelle -> user_paused repasse a False et l'execution reprend
    resumed = mgr.resume_goal(goal.id)
    assert resumed is not None
    assert resumed.mission_config is not None
    assert resumed.mission_config.user_paused is False
    await asyncio.wait_for(mgr._bg_tasks[goal.id], timeout=5.0)
    assert mgr.get_goal(goal.id).status == "waiting_user"  # type: ignore[union-attr]


@pytest.mark.asyncio
async def test_tick_sleeping_goals_abandons_expired_max_wall_days(tmp_path: Path) -> None:
    router = _PersistentRouter([])
    mgr, _db, _rev = _make_manager(tmp_path, router)
    goal = mgr.start_goal(
        "Genere 1 EUR",
        revenue_oracle=RevenueOracleConfig(target_eur=1.0, providers=["manual_ledger"]),
        mission_config=MissionConfig(persistent=True, stop_loss_usd=10.0, max_wall_days=2),
    )
    mgr.cancel_goal(goal.id)
    goal.status = "sleeping"
    goal.wake_at = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    goal.created_at = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()
    mgr._persist_goal(goal)

    woken = await mgr.tick_sleeping_goals()
    assert woken == []
    final = mgr.get_goal(goal.id)
    assert final is not None
    assert final.status == "abandoned"
    assert "2 jours" in final.final_summary
