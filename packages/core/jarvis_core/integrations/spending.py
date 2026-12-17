"""Outil de depense plafonnee (spend_money) avec politique durcie, idempotence et ledger SQLite atomique."""

from __future__ import annotations

import asyncio
import hashlib
import json
import threading
import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any, Literal, Protocol

from jarvis_shared.models import RiskLevel, utc_now_iso
from jarvis_shared.rest_models import (
    GoalAutonomyScope,
    SpendingPolicyConfig,
    SpendingPolicyUpdate,
)
from pydantic import BaseModel, Field

from jarvis_core.tools.autonomy import (
    ACTIVE_GOAL_ID,
    ACTIVE_GOAL_SCOPE,
    AutonomyPolicy,
    check_and_record_spend,
    extract_domain,
)
from jarvis_core.tools.registry import ToolSpec

SPENDING_LEDGER_SETTING_KEY = "spending_ledger"
SPENDING_POLICY_SETTING_KEY = "spending_policy"


def merchant_matches_whitelist(merchant: str, allowed_merchants: list[str]) -> bool:
    """Verifie qu'un marchand correspond strictement a un domaine autorise."""
    host = extract_domain(merchant)
    if not host:
        return False
    for pat in allowed_merchants:
        dom = extract_domain(pat.lstrip("*."))
        if dom and (host == dom or host.endswith(f".{dom}")):
            return True
    return False


def derive_idempotency_key(
    goal_id: str | None, merchant: str, purpose: str, amount_eur: float
) -> str:
    """Derive une cle d'idempotence deterministe a partir des parametres de la depense."""
    raw = f"{goal_id or ''}|{merchant.strip().lower()}|{purpose.strip()}|{round(float(amount_eur), 4):.4f}"
    return f"auto_{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:24]}"


class SpendRequestArgs(BaseModel):
    amount_eur: float = Field(gt=0.0, le=10000.0, description="Montant de la depense en EUR.")
    merchant: str = Field(
        min_length=1, max_length=200, description="Nom ou domaine du marchand / fournisseur."
    )
    purpose: str = Field(min_length=1, max_length=500, description="Objet precis de la depense.")
    idempotency_key: str | None = Field(
        default=None,
        max_length=200,
        description="Cle d'idempotence unique pour eviter tout double paiement lors d'un retry.",
    )


class PaymentResult(BaseModel):
    ok: bool = True
    paid: bool = False
    status: Literal[
        "pending_human_payment", "confirmed", "rejected", "paid", "failed", "reserved"
    ] = "pending_human_payment"
    message: str = ""
    amount_eur: float
    merchant: str
    purpose: str
    reference: str
    idempotency_key: str = ""
    requires_human_payment: bool = True
    blocked_by: str | None = None
    idempotent_replay: bool = False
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
    """Gestionnaire de ledger SQLite atomique + politique de depense durcie."""

    def __init__(self, database: Any = None) -> None:
        self.database = database
        self._lock = threading.RLock()
        self._entries: list[dict[str, Any]] = []
        self._policy = SpendingPolicyConfig()
        self._ensure_table()
        self._load()

    def _has_sql(self) -> bool:
        return self.database is not None and hasattr(self.database, "_connect")

    def _ensure_table(self) -> None:
        if not self._has_sql():
            return
        with self.database._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS spending_ledger (
                    reference TEXT PRIMARY KEY,
                    idempotency_key TEXT UNIQUE,
                    amount_eur REAL NOT NULL,
                    merchant TEXT NOT NULL,
                    purpose TEXT NOT NULL,
                    goal_id TEXT,
                    provider TEXT NOT NULL DEFAULT 'ledger_only',
                    status TEXT NOT NULL,
                    requires_human_payment INTEGER NOT NULL DEFAULT 1,
                    reason TEXT NOT NULL DEFAULT '',
                    recorded_at TEXT NOT NULL,
                    confirmed_at TEXT,
                    rejected_at TEXT
                )
                """
            )
            conn.commit()

    def _load(self) -> None:
        with self._lock:
            if self.database is not None and hasattr(self.database, "get_setting"):
                raw_pol = self.database.get_setting(SPENDING_POLICY_SETTING_KEY)
                if raw_pol:
                    try:
                        self._policy = SpendingPolicyConfig.model_validate(json.loads(raw_pol))
                    except Exception:
                        self._policy = SpendingPolicyConfig()
            if self._has_sql():
                with self.database._connect() as conn:
                    rows = conn.execute(
                        "SELECT * FROM spending_ledger ORDER BY recorded_at ASC"
                    ).fetchall()
                    if rows:
                        self._entries = [self._row_to_dict(r) for r in rows]
                        return
            if self.database is not None and hasattr(self.database, "get_setting"):
                raw = self.database.get_setting(SPENDING_LEDGER_SETTING_KEY)
                if raw:
                    try:
                        data = json.loads(raw)
                        if isinstance(data, list):
                            self._entries = [dict(item) for item in data if isinstance(item, dict)]
                            if self._has_sql() and self._entries:
                                with self.database._connect() as conn:
                                    for item in self._entries:
                                        conn.execute(
                                            """
                                            INSERT OR IGNORE INTO spending_ledger (
                                                reference, idempotency_key, amount_eur, merchant, purpose,
                                                goal_id, provider, status, requires_human_payment, reason,
                                                recorded_at, confirmed_at, rejected_at
                                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                                            """,
                                            (
                                                item.get("reference"),
                                                item.get("idempotency_key")
                                                or item.get("reference"),
                                                float(item.get("amount_eur") or 0.0),
                                                str(item.get("merchant") or ""),
                                                str(item.get("purpose") or ""),
                                                item.get("goal_id"),
                                                str(item.get("provider") or "ledger_only"),
                                                str(item.get("status") or "pending"),
                                                1
                                                if item.get("requires_human_payment", True)
                                                else 0,
                                                str(item.get("reason") or ""),
                                                str(item.get("recorded_at") or utc_now_iso()),
                                                item.get("confirmed_at"),
                                                item.get("rejected_at"),
                                            ),
                                        )
                                    conn.commit()
                    except Exception:
                        pass

    @staticmethod
    def _row_to_dict(row: Any) -> dict[str, Any]:
        d = dict(row)
        d["requires_human_payment"] = bool(d.get("requires_human_payment"))
        return d

    def _save_policy(self) -> None:
        if self.database is not None and hasattr(self.database, "set_setting"):
            self.database.set_setting(SPENDING_POLICY_SETTING_KEY, self._policy.model_dump_json())

    def _save(self) -> None:
        if self.database is not None and hasattr(self.database, "set_setting"):
            self.database.set_setting(
                SPENDING_LEDGER_SETTING_KEY, json.dumps(self._entries, ensure_ascii=False)
            )

    def get_policy(self) -> SpendingPolicyConfig:
        with self._lock:
            if self.database is not None and hasattr(self.database, "get_setting"):
                raw_pol = self.database.get_setting(SPENDING_POLICY_SETTING_KEY)
                if raw_pol:
                    try:
                        self._policy = SpendingPolicyConfig.model_validate(json.loads(raw_pol))
                    except Exception:
                        pass
            return self._policy.model_copy(deep=True)

    def update_policy(self, patch: SpendingPolicyUpdate) -> SpendingPolicyConfig:
        """Modifie la politique de depense (appele UNIQUEMENT par l'API REST utilisateur)."""
        with self._lock:
            current = self.get_policy()
            data = patch.model_dump(exclude_none=True)
            if "allowed_merchants" in data:
                cleaned = []
                for m in data["allowed_merchants"]:
                    dom = extract_domain(str(m))
                    if dom and dom not in cleaned:
                        cleaned.append(dom)
                data["allowed_merchants"] = cleaned
            updated = current.model_copy(update=data)
            self._policy = updated
            self._save_policy()
            return updated.model_copy(deep=True)

    def set_frozen(self, frozen: bool) -> SpendingPolicyConfig:
        return self.update_policy(SpendingPolicyUpdate(frozen=bool(frozen)))

    def compute_period_totals(self, *, now_utc: datetime | None = None) -> tuple[float, float]:
        """Calcule les totaux depenses aujourd'hui et ce mois-ci (hors failed/rejected)."""
        now = now_utc or datetime.now(timezone.utc)
        day_prefix = now.strftime("%Y-%m-%d")
        month_prefix = now.strftime("%Y-%m")
        entries = self.list_entries()
        daily = 0.0
        monthly = 0.0
        for e in entries:
            st = str(e.get("status") or "").lower()
            if st in ("rejected", "failed"):
                continue
            ts = str(e.get("recorded_at") or "")
            amt = float(e.get("amount_eur") or 0.0)
            if ts.startswith(month_prefix):
                monthly += amt
            if ts.startswith(day_prefix):
                daily += amt
        return round(daily, 4), round(monthly, 4)

    def list_entries(self, goal_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if self._has_sql():
                with self.database._connect() as conn:
                    if goal_id is None:
                        rows = conn.execute(
                            "SELECT * FROM spending_ledger ORDER BY recorded_at ASC"
                        ).fetchall()
                    else:
                        rows = conn.execute(
                            "SELECT * FROM spending_ledger WHERE goal_id = ? ORDER BY recorded_at ASC",
                            (goal_id,),
                        ).fetchall()
                    return [self._row_to_dict(r) for r in rows]
            if goal_id is None:
                return [dict(e) for e in self._entries]
            return [dict(e) for e in self._entries if e.get("goal_id") == goal_id]

    def list_entries_paginated(
        self,
        *,
        limit: int = 25,
        offset: int = 0,
        goal_id: str | None = None,
        status: str | None = None,
    ) -> dict[str, Any]:
        all_items = self.list_entries(goal_id=goal_id)
        if status:
            want = status.strip().lower()
            all_items = [e for e in all_items if str(e.get("status") or "").lower() == want]
        all_items.reverse()
        total = len(all_items)
        safe_limit = max(1, min(int(limit), 200))
        safe_offset = max(0, int(offset))
        daily, monthly = self.compute_period_totals()
        return {
            "entries": all_items[safe_offset : safe_offset + safe_limit],
            "total": total,
            "limit": safe_limit,
            "offset": safe_offset,
            "daily_spent_eur": daily,
            "monthly_spent_eur": monthly,
            "policy": self.get_policy(),
        }

    def get_entry(self, reference: str) -> dict[str, Any] | None:
        with self._lock:
            if self._has_sql():
                with self.database._connect() as conn:
                    row = conn.execute(
                        "SELECT * FROM spending_ledger WHERE reference = ?", (reference,)
                    ).fetchone()
                    return self._row_to_dict(row) if row is not None else None
            for entry in self._entries:
                if entry.get("reference") == reference:
                    return dict(entry)
            return None

    def get_entry_by_idempotency_key(self, idempotency_key: str) -> dict[str, Any] | None:
        if not idempotency_key:
            return None
        with self._lock:
            if self._has_sql():
                with self.database._connect() as conn:
                    row = conn.execute(
                        "SELECT * FROM spending_ledger WHERE idempotency_key = ?",
                        (idempotency_key,),
                    ).fetchone()
                    return self._row_to_dict(row) if row is not None else None
            for entry in self._entries:
                if entry.get("idempotency_key") == idempotency_key:
                    return dict(entry)
            return None

    def _upsert_entry(self, entry: dict[str, Any]) -> None:
        with self._lock:
            replaced = False
            for idx, existing in enumerate(self._entries):
                if existing.get("reference") == entry.get("reference"):
                    self._entries[idx] = dict(entry)
                    replaced = True
                    break
            if not replaced:
                self._entries.append(dict(entry))
            if self._has_sql():
                with self.database._connect() as conn:
                    conn.execute(
                        """
                        INSERT INTO spending_ledger (
                            reference, idempotency_key, amount_eur, merchant, purpose,
                            goal_id, provider, status, requires_human_payment, reason,
                            recorded_at, confirmed_at, rejected_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(reference) DO UPDATE SET
                            status = excluded.status,
                            requires_human_payment = excluded.requires_human_payment,
                            reason = excluded.reason,
                            confirmed_at = excluded.confirmed_at,
                            rejected_at = excluded.rejected_at
                        """,
                        (
                            entry["reference"],
                            entry.get("idempotency_key") or entry["reference"],
                            float(entry["amount_eur"]),
                            entry["merchant"],
                            entry["purpose"],
                            entry.get("goal_id"),
                            entry.get("provider") or "ledger_only",
                            entry["status"],
                            1 if entry.get("requires_human_payment", True) else 0,
                            entry.get("reason") or "",
                            entry["recorded_at"],
                            entry.get("confirmed_at"),
                            entry.get("rejected_at"),
                        ),
                    )
                    conn.commit()
            self._save()

    def confirm_entry(self, reference: str) -> dict[str, Any] | None:
        with self._lock:
            entry = self.get_entry(reference)
            if entry is None:
                return None
            if entry.get("status") == "rejected":
                raise ValueError(f"La depense '{reference}' a deja ete rejetee.")
            entry["status"] = "confirmed"
            entry["requires_human_payment"] = False
            entry["confirmed_at"] = utc_now_iso()
            self._upsert_entry(entry)
            return dict(entry)

    def reject_entry(self, reference: str) -> dict[str, Any] | None:
        with self._lock:
            entry = self.get_entry(reference)
            if entry is None:
                return None
            if entry.get("status") in ("confirmed", "paid"):
                raise ValueError(f"La depense '{reference}' est deja confirmee.")
            if entry.get("status") == "rejected":
                raise ValueError(f"La depense '{reference}' est deja rejetee.")
            entry["status"] = "rejected"
            entry["rejected_at"] = utc_now_iso()
            self._upsert_entry(entry)
            return dict(entry)

    def finalize_spend(
        self, reference: str, *, status: str = "paid", reason: str = ""
    ) -> dict[str, Any] | None:
        with self._lock:
            entry = self.get_entry(reference)
            if entry is None:
                return None
            entry["status"] = status
            entry["requires_human_payment"] = False
            if reason:
                entry["reason"] = reason
            entry["confirmed_at"] = utc_now_iso()
            self._upsert_entry(entry)
            return dict(entry)

    def fail_spend(self, reference: str, *, reason: str = "") -> dict[str, Any] | None:
        with self._lock:
            entry = self.get_entry(reference)
            if entry is None:
                return None
            entry["status"] = "failed"
            entry["requires_human_payment"] = False
            if reason:
                entry["reason"] = reason
            entry["rejected_at"] = utc_now_iso()
            self._upsert_entry(entry)
            return dict(entry)

    def reserve_spend(
        self,
        amount_eur: float,
        merchant: str,
        purpose: str,
        *,
        goal_id: str | None = None,
        idempotency_key: str | None = None,
        provider_name: str | None = None,
        force_human: bool = False,
    ) -> PaymentResult:
        """Verifie de facon atomique les plafonds, l'idempotence et l'escalade humaine."""
        amt = round(float(amount_eur), 4)
        clean_merchant = merchant.strip()
        clean_purpose = purpose.strip()
        idem = (idempotency_key or "").strip() or derive_idempotency_key(
            goal_id, clean_merchant, clean_purpose, amt
        )

        with self._lock:
            # 1. Idempotence obligatoire
            existing = self.get_entry_by_idempotency_key(idem)
            if existing is not None and existing.get("status") not in ("failed", "rejected"):
                st = str(existing.get("status") or "pending")
                res_status: Literal[
                    "pending_human_payment", "confirmed", "rejected", "paid", "failed", "reserved"
                ] = (
                    "pending_human_payment" if st == "pending" else st  # type: ignore[assignment]
                )
                return PaymentResult(
                    ok=True,
                    paid=st in ("paid", "confirmed"),
                    status=res_status,
                    message=f"Rejeu idempotent de la depense {existing['reference']}.",
                    amount_eur=float(existing["amount_eur"]),
                    merchant=str(existing["merchant"]),
                    purpose=str(existing["purpose"]),
                    reference=str(existing["reference"]),
                    idempotency_key=idem,
                    requires_human_payment=bool(existing.get("requires_human_payment", False)),
                    idempotent_replay=True,
                    recorded_at=str(existing["recorded_at"]),
                )

            policy = self.get_policy()
            if policy.frozen:
                return PaymentResult(
                    ok=False,
                    paid=False,
                    status="failed",
                    amount_eur=amt,
                    merchant=clean_merchant,
                    purpose=clean_purpose,
                    reference="",
                    idempotency_key=idem,
                    requires_human_payment=False,
                    blocked_by="spending_frozen",
                    error="spending_frozen",
                )

            now = datetime.now(timezone.utc)
            now_iso = now.isoformat()
            day_prefix = now.strftime("%Y-%m-%d")
            month_prefix = now.strftime("%Y-%m")

            # Verification atomique SQLite BEGIN IMMEDIATE si SQL disponible
            if self._has_sql():
                with self.database._connect() as conn:
                    conn.execute("BEGIN IMMEDIATE")
                    row_idem = conn.execute(
                        "SELECT * FROM spending_ledger WHERE idempotency_key = ?", (idem,)
                    ).fetchone()
                    if row_idem is not None and row_idem["status"] not in ("failed", "rejected"):
                        d = self._row_to_dict(row_idem)
                        conn.rollback()
                        st = str(d["status"])
                        return PaymentResult(
                            ok=True,
                            paid=st in ("paid", "confirmed"),
                            status=(
                                "pending_human_payment" if st == "pending" else st  # type: ignore[arg-type]
                            ),
                            message=f"Rejeu idempotent de la depense {d['reference']}.",
                            amount_eur=float(d["amount_eur"]),
                            merchant=str(d["merchant"]),
                            purpose=str(d["purpose"]),
                            reference=str(d["reference"]),
                            idempotency_key=idem,
                            requires_human_payment=bool(d.get("requires_human_payment", False)),
                            idempotent_replay=True,
                            recorded_at=str(d["recorded_at"]),
                        )

                    daily_row = conn.execute(
                        "SELECT COALESCE(SUM(amount_eur), 0.0) AS s FROM spending_ledger "
                        "WHERE status NOT IN ('rejected', 'failed') AND recorded_at LIKE ?",
                        (f"{day_prefix}%",),
                    ).fetchone()
                    monthly_row = conn.execute(
                        "SELECT COALESCE(SUM(amount_eur), 0.0) AS s FROM spending_ledger "
                        "WHERE status NOT IN ('rejected', 'failed') AND recorded_at LIKE ?",
                        (f"{month_prefix}%",),
                    ).fetchone()
                    daily_spent = float(daily_row["s"] or 0.0)
                    monthly_spent = float(monthly_row["s"] or 0.0)
                    conn.commit()
            else:
                daily_spent, monthly_spent = self.compute_period_totals(now_utc=now)

            if daily_spent + amt > policy.daily_max_eur + 1e-9:
                return PaymentResult(
                    ok=False,
                    paid=False,
                    status="failed",
                    amount_eur=amt,
                    merchant=clean_merchant,
                    purpose=clean_purpose,
                    reference="",
                    idempotency_key=idem,
                    requires_human_payment=False,
                    blocked_by="daily_max_eur",
                    error=f"Plafond journalier depasse ({daily_spent + amt:.2f} EUR > {policy.daily_max_eur:.2f} EUR).",
                )
            if monthly_spent + amt > policy.global_monthly_max_eur + 1e-9:
                return PaymentResult(
                    ok=False,
                    paid=False,
                    status="failed",
                    amount_eur=amt,
                    merchant=clean_merchant,
                    purpose=clean_purpose,
                    reference="",
                    idempotency_key=idem,
                    requires_human_payment=False,
                    blocked_by="global_monthly_max_eur",
                    error=f"Plafond mensuel global depasse ({monthly_spent + amt:.2f} EUR > {policy.global_monthly_max_eur:.2f} EUR).",
                )

            # Escalade ou reservation autonome
            escalation_reason = ""
            if force_human:
                escalation_reason = "human_approval_required"
            elif policy.mode == "ledger_only":
                escalation_reason = "ledger_only_mode"
            elif amt > policy.per_tx_max_eur + 1e-9:
                escalation_reason = "exceeds_per_tx_max"
            elif not merchant_matches_whitelist(clean_merchant, policy.allowed_merchants):
                escalation_reason = "merchant_not_whitelisted"

            ref = f"spend_{uuid.uuid4().hex[:10]}"
            if existing is not None and existing.get("status") in ("failed", "rejected"):
                # Reutilisation propre apres echec/rejet precedent
                ref = str(existing["reference"])

            is_pending = bool(escalation_reason)
            entry = {
                "reference": ref,
                "idempotency_key": idem,
                "amount_eur": amt,
                "merchant": clean_merchant,
                "purpose": clean_purpose,
                "goal_id": goal_id,
                "provider": provider_name or policy.mode,
                "status": "pending" if is_pending else "reserved",
                "requires_human_payment": is_pending,
                "reason": escalation_reason,
                "recorded_at": now_iso,
                "confirmed_at": None,
                "rejected_at": None,
            }
            self._upsert_entry(entry)

            if is_pending:
                return PaymentResult(
                    ok=True,
                    paid=False,
                    status="pending_human_payment",
                    message=(
                        f"Depense de {amt:.2f} EUR chez {clean_merchant} reservee "
                        f"(ref {ref}), NON payee : en attente de paiement et confirmation par Tom ({escalation_reason})."
                    ),
                    amount_eur=amt,
                    merchant=clean_merchant,
                    purpose=clean_purpose,
                    reference=ref,
                    idempotency_key=idem,
                    requires_human_payment=True,
                    recorded_at=now_iso,
                )

            return PaymentResult(
                ok=True,
                paid=False,
                status="reserved",
                message=f"Montant {amt:.2f} EUR reserve de facon atomique (ref {ref}).",
                amount_eur=amt,
                merchant=clean_merchant,
                purpose=clean_purpose,
                reference=ref,
                idempotency_key=idem,
                requires_human_payment=False,
                recorded_at=now_iso,
            )

    async def pay(
        self,
        amount_eur: float,
        merchant: str,
        purpose: str,
        *,
        goal_id: str | None = None,
        idempotency_key: str | None = None,
    ) -> PaymentResult:
        return self.reserve_spend(
            amount_eur,
            merchant,
            purpose,
            goal_id=goal_id,
            idempotency_key=idempotency_key,
        )


class SpendingToolkit:
    """Expose l'outil `spend_money` et l'orchestration atomique des plafonds."""

    def __init__(
        self,
        provider: PaymentProvider,
        *,
        autonomy_policy: AutonomyPolicy | None = None,
        on_spend_recorded: Callable[[str | None, GoalAutonomyScope], Any] | None = None,
        on_pending_created: Callable[[dict[str, Any]], Any] | None = None,
        approval_manager: Any = None,
    ) -> None:
        self.provider = provider
        self.autonomy_policy = autonomy_policy
        self.on_spend_recorded = on_spend_recorded
        self.on_pending_created = on_pending_created
        self.approval_manager = approval_manager
        self._locks: dict[str, asyncio.Lock] = {}
        self._notified_refs: set[str] = set()

    def _lock_for(self, key: str) -> asyncio.Lock:
        lock = self._locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[key] = lock
        return lock

    def get_policy(self) -> SpendingPolicyConfig:
        if isinstance(self.provider, LedgerOnlyProvider):
            return self.provider.get_policy()
        return SpendingPolicyConfig()

    def _notify_pending(self, res: PaymentResult, goal_id: str | None) -> None:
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

    async def reserve_for_provider(
        self,
        *,
        amount_eur: float,
        merchant: str,
        purpose: str,
        idempotency_key: str | None = None,
        provider_name: str = "prepaid_api",
    ) -> dict[str, Any]:
        """Reserve atomiquement une depense avant execution par un provider reel (Porkbun/Carte)."""
        if self.autonomy_policy is not None and self.autonomy_policy.emergency_stop:
            return {
                "ok": False,
                "paid": False,
                "error": "Arret d'urgence actif : toute depense est bloquee.",
                "blocked_by": "emergency_stop",
            }
        policy = self.get_policy()
        if policy.frozen:
            return {
                "ok": False,
                "paid": False,
                "error": "spending_frozen",
                "blocked_by": "spending_frozen",
            }
        scope = ACTIVE_GOAL_SCOPE.get()
        goal_id = ACTIVE_GOAL_ID.get()
        if scope is None:
            return {
                "ok": False,
                "paid": False,
                "error": "Aucun scope de depense actif pour cet objectif.",
                "blocked_by": "missing_scope",
            }

        lock_key = goal_id or f"scope:{id(scope)}"
        async with self._lock_for(lock_key):
            idem = (idempotency_key or "").strip() or derive_idempotency_key(
                goal_id, merchant, purpose, amount_eur
            )
            if isinstance(self.provider, LedgerOnlyProvider):
                existing = self.provider.get_entry_by_idempotency_key(idem)
                if existing is not None and existing.get("status") not in ("failed", "rejected"):
                    st = str(existing.get("status") or "pending")
                    return {
                        "ok": True,
                        "paid": st in ("paid", "confirmed"),
                        "status": "pending_human_payment" if st == "pending" else st,
                        "reference": str(existing["reference"]),
                        "idempotency_key": idem,
                        "idempotent_replay": True,
                        "amount_eur": float(existing["amount_eur"]),
                        "merchant": str(existing["merchant"]),
                        "purpose": str(existing["purpose"]),
                        "spent_eur": scope.spent_eur,
                        "max_spend_eur": scope.max_spend_eur,
                    }

            prev_spent = scope.spent_eur
            ok, err = check_and_record_spend(scope, float(amount_eur))
            if not ok:
                return {
                    "ok": False,
                    "paid": False,
                    "error": err or "Plafond de depense mission refuse.",
                    "blocked_by": "mission_max_spend_eur",
                    "spent_eur": scope.spent_eur,
                    "max_spend_eur": scope.max_spend_eur,
                }

            if isinstance(self.provider, LedgerOnlyProvider):
                res = self.provider.reserve_spend(
                    float(amount_eur),
                    merchant,
                    purpose,
                    goal_id=goal_id,
                    idempotency_key=idem,
                    provider_name=provider_name,
                )
            else:
                res = await self.provider.pay(
                    float(amount_eur),
                    merchant,
                    purpose,
                    goal_id=goal_id,
                )

            if not res.ok:
                scope.spent_eur = prev_spent
                return res.model_dump()

            if self.on_spend_recorded is not None:
                self.on_spend_recorded(goal_id, scope)

            self._notify_pending(res, goal_id)
            return {
                **res.model_dump(),
                "spent_eur": scope.spent_eur,
                "max_spend_eur": scope.max_spend_eur,
            }

    async def finalize_for_provider(
        self, reference: str, *, status: str = "paid", reason: str = ""
    ) -> None:
        if isinstance(self.provider, LedgerOnlyProvider) and reference:
            self.provider.finalize_spend(reference, status=status, reason=reason)

    async def fail_for_provider(
        self, reference: str, amount_eur: float, *, reason: str = ""
    ) -> None:
        scope = ACTIVE_GOAL_SCOPE.get()
        goal_id = ACTIVE_GOAL_ID.get()
        lock_key = goal_id or (f"scope:{id(scope)}" if scope is not None else f"ref:{reference}")
        async with self._lock_for(lock_key):
            if isinstance(self.provider, LedgerOnlyProvider) and reference:
                self.provider.fail_spend(reference, reason=reason)
            if scope is not None:
                scope.spent_eur = max(0.0, round(scope.spent_eur - float(amount_eur), 4))
                if self.on_spend_recorded is not None:
                    self.on_spend_recorded(goal_id, scope)

    async def spend_money(self, args: SpendRequestArgs) -> dict[str, Any]:
        if self.autonomy_policy is not None and self.autonomy_policy.emergency_stop:
            return {
                "ok": False,
                "paid": False,
                "error": "Arret d'urgence actif : toute depense est bloquee.",
                "blocked_by": "emergency_stop",
            }
        policy = self.get_policy()
        if policy.frozen:
            return {
                "ok": False,
                "paid": False,
                "error": "spending_frozen",
                "blocked_by": "spending_frozen",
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
            idem = (args.idempotency_key or "").strip() or derive_idempotency_key(
                goal_id, args.merchant, args.purpose, float(args.amount_eur)
            )
            if isinstance(self.provider, LedgerOnlyProvider):
                existing = self.provider.get_entry_by_idempotency_key(idem)
                if existing is not None and existing.get("status") not in ("failed", "rejected"):
                    st = str(existing.get("status") or "pending")
                    return {
                        "ok": True,
                        "paid": st in ("paid", "confirmed"),
                        "status": "pending_human_payment" if st == "pending" else st,
                        "message": f"Rejeu idempotent de la depense {existing['reference']}.",
                        "amount_eur": float(existing["amount_eur"]),
                        "merchant": str(existing["merchant"]),
                        "purpose": str(existing["purpose"]),
                        "reference": str(existing["reference"]),
                        "idempotency_key": idem,
                        "requires_human_payment": bool(
                            existing.get("requires_human_payment", False)
                        ),
                        "idempotent_replay": True,
                        "spent_eur": scope.spent_eur,
                        "max_spend_eur": scope.max_spend_eur,
                    }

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
                if isinstance(self.provider, LedgerOnlyProvider):
                    res = self.provider.reserve_spend(
                        float(args.amount_eur),
                        args.merchant,
                        args.purpose,
                        goal_id=goal_id,
                        idempotency_key=idem,
                    )
                    if res.ok and res.status == "reserved":
                        self.provider.finalize_spend(res.reference, status="paid")
                        res.status = "paid"
                        res.paid = True
                        res.message = (
                            f"Depense de {res.amount_eur:.2f} EUR chez {res.merchant} autorisee "
                            f"(ref {res.reference})."
                        )
                else:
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

            self._notify_pending(res, goal_id)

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
                    "Reserve une depense en EUR strictement bornee par les plafonds durs et la whitelist "
                    "(sans carte visible par le LLM ; en mode registre ou hors plafond, la depense reste NON payee "
                    "jusqu'a validation humaine par Tom)."
                ),
                risk=RiskLevel.SENSITIVE,
                args_model=SpendRequestArgs,
                handler=self.spend_money,
                pass_model=True,
            )
        ]
