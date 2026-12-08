"""Outil de depense plafonnee (spend_money) avec verrouillage atomique et registre persistant."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Callable
from typing import Any, Protocol

from jarvis_shared.models import RiskLevel, utc_now_iso
from jarvis_shared.rest_models import GoalAutonomyScope
from pydantic import BaseModel, Field

from jarvis_core.tools.autonomy import (
    ACTIVE_GOAL_ID,
    ACTIVE_GOAL_SCOPE,
    AutonomyPolicy,
    check_and_record_spend,
)
from jarvis_core.tools.registry import ToolSpec

SPENDING_LEDGER_SETTING_KEY = "spending_ledger"


class SpendRequestArgs(BaseModel):
    amount_eur: float = Field(gt=0.0, le=10000.0, description="Montant de la depense en EUR.")
    merchant: str = Field(
        min_length=1, max_length=200, description="Nom du marchand ou fournisseur."
    )
    purpose: str = Field(min_length=1, max_length=500, description="Objet precis de la depense.")


class PaymentResult(BaseModel):
    ok: bool = True
    amount_eur: float
    merchant: str
    purpose: str
    reference: str
    requires_human_payment: bool = True
    recorded_at: str = Field(default_factory=utc_now_iso)
    error: str | None = None


class PaymentProvider(Protocol):
    async def pay(
        self,
        amount_eur: float,
        merchant: str,
        purpose: str,
        *,
        goal_id: str | None = None,
    ) -> PaymentResult: ...


class LedgerOnlyProvider:
    """Fournisseur par defaut sans paiement reel : enregistre la depense en registre pour validation humaine."""

    def __init__(self, database: Any = None) -> None:
        self.database = database
        self._entries: list[dict[str, Any]] = []
        self._load()

    def _load(self) -> None:
        if self.database is None or not hasattr(self.database, "get_setting"):
            return
        raw = self.database.get_setting(SPENDING_LEDGER_SETTING_KEY)
        if not raw:
            return
        try:
            data = json.loads(raw)
        except Exception:
            return
        if isinstance(data, list):
            self._entries = [dict(item) for item in data if isinstance(item, dict)]

    def _save(self) -> None:
        if self.database is None or not hasattr(self.database, "set_setting"):
            return
        self.database.set_setting(
            SPENDING_LEDGER_SETTING_KEY, json.dumps(self._entries, ensure_ascii=False)
        )

    def list_entries(self, goal_id: str | None = None) -> list[dict[str, Any]]:
        if goal_id is None:
            return list(self._entries)
        return [e for e in self._entries if e.get("goal_id") == goal_id]

    async def pay(
        self,
        amount_eur: float,
        merchant: str,
        purpose: str,
        *,
        goal_id: str | None = None,
    ) -> PaymentResult:
        ref = f"spend_{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()
        entry = {
            "reference": ref,
            "amount_eur": round(float(amount_eur), 4),
            "merchant": merchant.strip(),
            "purpose": purpose.strip(),
            "goal_id": goal_id,
            "requires_human_payment": True,
            "recorded_at": now,
        }
        self._entries.append(entry)
        self._save()
        return PaymentResult(
            ok=True,
            amount_eur=entry["amount_eur"],
            merchant=entry["merchant"],
            purpose=entry["purpose"],
            reference=ref,
            requires_human_payment=True,
            recorded_at=now,
        )


class SpendingToolkit:
    """Expose l'outil `spend_money` avec verification atomique du plafond par objectif."""

    def __init__(
        self,
        provider: PaymentProvider,
        *,
        autonomy_policy: AutonomyPolicy | None = None,
        on_spend_recorded: Callable[[str | None, GoalAutonomyScope], Any] | None = None,
    ) -> None:
        self.provider = provider
        self.autonomy_policy = autonomy_policy
        self.on_spend_recorded = on_spend_recorded
        self._locks: dict[str, asyncio.Lock] = {}

    def _lock_for(self, key: str) -> asyncio.Lock:
        lock = self._locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[key] = lock
        return lock

    async def spend_money(self, args: SpendRequestArgs) -> dict[str, Any]:
        if self.autonomy_policy is not None and self.autonomy_policy.emergency_stop:
            return {
                "ok": False,
                "error": "Arret d'urgence actif : toute depense est bloquee.",
                "blocked_by": "emergency_stop",
            }
        scope = ACTIVE_GOAL_SCOPE.get()
        goal_id = ACTIVE_GOAL_ID.get()
        if scope is None:
            return {
                "ok": False,
                "error": "Aucun scope de depense actif pour cet objectif (spend_money refuse).",
                "blocked_by": "missing_scope",
            }

        lock_key = goal_id or f"scope:{id(scope)}"
        async with self._lock_for(lock_key):
            prev_spent = scope.spent_eur
            ok, err = check_and_record_spend(scope, float(args.amount_eur))
            if not ok:
                return {
                    "ok": False,
                    "error": err or "Plafond de depense refuse.",
                    "spent_eur": scope.spent_eur,
                    "max_spend_eur": scope.max_spend_eur,
                }
            try:
                res = await self.provider.pay(
                    float(args.amount_eur),
                    args.merchant,
                    args.purpose,
                    goal_id=goal_id,
                )
            except Exception as exc:
                scope.spent_eur = prev_spent
                return {"ok": False, "error": f"Echec fournisseur de paiement : {exc}"}

            if not res.ok:
                scope.spent_eur = prev_spent
                return res.model_dump()

            if self.on_spend_recorded is not None:
                self.on_spend_recorded(goal_id, scope)

            return {
                **res.model_dump(),
                "spent_eur": scope.spent_eur,
                "max_spend_eur": scope.max_spend_eur,
            }

    def tool_specs(self) -> list[ToolSpec]:
        return [
            ToolSpec(
                name="spend_money",
                description=(
                    "Enregistre ou execute une depense en EUR strictement bornee par le plafond "
                    "max_spend_eur de la mission (aucune donnee de carte visible par le LLM)."
                ),
                risk=RiskLevel.SENSITIVE,
                args_model=SpendRequestArgs,
                handler=self.spend_money,
                pass_model=True,
            )
        ]
