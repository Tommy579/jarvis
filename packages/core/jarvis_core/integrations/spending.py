"""Outil de depense plafonnee (spend_money) avec verrouillage atomique et validation humaine."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Callable
from typing import Any, Literal, Protocol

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
    paid: bool = False
    status: Literal["pending_human_payment", "confirmed", "rejected"] = "pending_human_payment"
    message: str = ""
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
    """Fournisseur par defaut sans paiement reel : enregistre la depense en statut pending pour Tom."""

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

    def get_entry(self, reference: str) -> dict[str, Any] | None:
        for entry in self._entries:
            if entry.get("reference") == reference:
                return entry
        return None

    def confirm_entry(self, reference: str) -> dict[str, Any] | None:
        entry = self.get_entry(reference)
        if entry is None:
            return None
        if entry.get("status") == "rejected":
            raise ValueError(f"La depense '{reference}' a deja ete rejetee.")
        entry["status"] = "confirmed"
        entry["confirmed_at"] = utc_now_iso()
        self._save()
        return dict(entry)

    def reject_entry(self, reference: str) -> dict[str, Any] | None:
        entry = self.get_entry(reference)
        if entry is None:
            return None
        if entry.get("status") == "confirmed":
            raise ValueError(f"La depense '{reference}' est deja confirmee.")
        if entry.get("status") == "rejected":
            raise ValueError(f"La depense '{reference}' est deja rejetee.")
        entry["status"] = "rejected"
        entry["rejected_at"] = utc_now_iso()
        self._save()
        return dict(entry)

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
            "status": "pending",
            "requires_human_payment": True,
            "recorded_at": now,
        }
        self._entries.append(entry)
        self._save()
        return PaymentResult(
            ok=True,
            paid=False,
            status="pending_human_payment",
            message=(
                f"Depense de {entry['amount_eur']:.2f} EUR chez {entry['merchant']} reservee "
                f"(ref {ref}), NON payee : en attente de paiement et confirmation par Tom."
            ),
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
        on_pending_created: Callable[[dict[str, Any]], Any] | None = None,
    ) -> None:
        self.provider = provider
        self.autonomy_policy = autonomy_policy
        self.on_spend_recorded = on_spend_recorded
        self.on_pending_created = on_pending_created
        self._locks: dict[str, asyncio.Lock] = {}
        self._notified_refs: set[str] = set()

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
                "paid": False,
                "error": "Arret d'urgence actif : toute depense est bloquee.",
                "blocked_by": "emergency_stop",
            }
        scope = ACTIVE_GOAL_SCOPE.get()
        goal_id = ACTIVE_GOAL_ID.get()
        if scope is None:
            return {
                "ok": False,
                "paid": False,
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
                    "paid": False,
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
                return {
                    "ok": False,
                    "paid": False,
                    "error": f"Echec fournisseur de paiement : {exc}",
                }

            if not res.ok:
                scope.spent_eur = prev_spent
                return res.model_dump()

            if self.on_spend_recorded is not None:
                self.on_spend_recorded(goal_id, scope)

            if (
                res.status == "pending_human_payment"
                and self.on_pending_created is not None
                and res.reference not in self._notified_refs
            ):
                self._notified_refs.add(res.reference)
                try:
                    self.on_pending_created(
                        {
                            "reference": res.reference,
                            "amount_eur": res.amount_eur,
                            "merchant": res.merchant,
                            "purpose": res.purpose,
                            "goal_id": goal_id,
                        }
                    )
                except Exception:
                    pass

            return {
                **res.model_dump(),
                "spent_eur": scope.spent_eur,
                "max_spend_eur": scope.max_spend_eur,
            }

    async def reject_spend(
        self, reference: str, *, goal_manager: Any = None
    ) -> dict[str, Any] | None:
        """Rejette une depense en attente et restitue atomiquement son montant au plafond du goal."""
        if not isinstance(self.provider, LedgerOnlyProvider):
            return None
        entry = self.provider.get_entry(reference)
        if entry is None:
            return None
        goal_id = entry.get("goal_id")
        lock_key = str(goal_id) if goal_id else f"ref:{reference}"
        async with self._lock_for(lock_key):
            rejected = self.provider.reject_entry(reference)
            if rejected is None:
                return None
            if goal_manager is not None and goal_id:
                goal = goal_manager.get_goal(str(goal_id))
                if goal is not None and goal.autonomy_scope is not None:
                    goal.autonomy_scope.spent_eur = max(
                        0.0,
                        round(
                            goal.autonomy_scope.spent_eur
                            - float(rejected.get("amount_eur") or 0.0),
                            4,
                        ),
                    )
                    goal_manager._persist_goal(goal)
            return rejected

    def tool_specs(self) -> list[ToolSpec]:
        return [
            ToolSpec(
                name="spend_money",
                description=(
                    "Reserve une depense en EUR strictement bornee par le plafond max_spend_eur de la mission "
                    "(sans carte visible par le LLM ; en mode registre, la depense reste NON payee jusqu'a "
                    "validation humaine par Tom)."
                ),
                risk=RiskLevel.SENSITIVE,
                args_model=SpendRequestArgs,
                handler=self.spend_money,
                pass_model=True,
            )
        ]
