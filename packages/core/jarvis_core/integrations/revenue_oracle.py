"""Oracle financier objectif (Stripe, Polar, registre verifie) pour valider un gain reel en EUR."""

from __future__ import annotations

import json
from typing import Any

import httpx
from jarvis_shared.models import RiskLevel, utc_now_iso
from jarvis_shared.rest_models import RevenueOracleConfig
from pydantic import BaseModel, Field

from jarvis_core.security import SecretStore
from jarvis_core.tools.registry import ToolSpec
from jarvis_core.vault import SecretVault

REVENUE_LEDGER_SETTING_KEY = "revenue_oracle_ledger"


class RevenueCheckResult(BaseModel):
    ok: bool = True
    total_eur: float = 0.0
    delta_eur: float = 0.0
    target_eur: float = 1.0
    achieved: bool = False
    sources: dict[str, float] = Field(default_factory=dict)
    checked_at: str = Field(default_factory=utc_now_iso)
    errors: list[str] = Field(default_factory=list)


class RevenueOracle:
    """Interroge des sources financieres externes et un registre local pour verifier un encaissement reel."""

    def __init__(
        self,
        secret_store: SecretStore,
        secret_vault: SecretVault | None = None,
        database: Any = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.secret_store = secret_store
        self.secret_vault = secret_vault
        self.database = database
        self.http_client = http_client
        self._mem_ledger: list[dict[str, Any]] = []
        self._load_ledger()

    def _load_ledger(self) -> None:
        if self.database is None or not hasattr(self.database, "get_setting"):
            return
        raw = self.database.get_setting(REVENUE_LEDGER_SETTING_KEY)
        if not raw:
            return
        try:
            data = json.loads(raw)
        except Exception:
            return
        if isinstance(data, list):
            self._mem_ledger = [dict(item) for item in data if isinstance(item, dict)]

    def _save_ledger(self) -> None:
        if self.database is None or not hasattr(self.database, "set_setting"):
            return
        self.database.set_setting(
            REVENUE_LEDGER_SETTING_KEY, json.dumps(self._mem_ledger, ensure_ascii=False)
        )

    def _get_credential(self, vault_key: str, env_key: str) -> str:
        if self.secret_vault is not None:
            val = self.secret_vault.get_secret_value(vault_key)
            if val:
                return val
            val = self.secret_vault.get_secret_value(env_key)
            if val:
                return val
        return self.secret_store.get_secret(env_key, default="")

    def record_manual_payment(
        self,
        amount_eur: float,
        *,
        source: str = "manual",
        reference: str = "",
        goal_id: str | None = None,
    ) -> dict[str, Any]:
        if amount_eur <= 0:
            raise ValueError("Le montant encaisse doit etre strictement positif.")
        entry = {
            "amount_eur": round(float(amount_eur), 4),
            "source": (source or "manual").strip(),
            "reference": (reference or "").strip(),
            "goal_id": goal_id,
            "recorded_at": utc_now_iso(),
        }
        self._mem_ledger.append(entry)
        self._save_ledger()
        return entry

    def _sum_manual_ledger(self, goal_id: str | None = None) -> float:
        total = 0.0
        for item in self._mem_ledger:
            item_gid = item.get("goal_id")
            if goal_id is not None and item_gid is not None and item_gid != goal_id:
                continue
            try:
                total += float(item.get("amount_eur") or 0.0)
            except (TypeError, ValueError):
                continue
        return round(total, 2)

    async def _query_stripe_eur(self) -> tuple[float | None, str | None]:
        api_key = self._get_credential("stripe_api_key", "STRIPE_API_KEY")
        if not api_key:
            return None, "STRIPE_API_KEY absent du coffre-fort."
        headers = {"Authorization": f"Bearer {api_key}"}
        try:
            if self.http_client is not None:
                resp = await self.http_client.get(
                    "https://api.stripe.com/v1/balance", headers=headers, timeout=15.0
                )
            else:
                async with httpx.AsyncClient(timeout=15.0) as client:
                    resp = await client.get(
                        "https://api.stripe.com/v1/balance", headers=headers
                    )
            resp.raise_for_status()
            payload = resp.json()
        except Exception as exc:
            return None, f"Erreur Stripe balance : {exc}"

        cents = 0
        for bucket in ("available", "pending"):
            for entry in payload.get(bucket) or []:
                if str(entry.get("currency") or "").lower() == "eur":
                    cents += int(entry.get("amount") or 0)
        return round(cents / 100.0, 2), None

    async def _query_polar_eur(self) -> tuple[float | None, str | None]:
        token = self._get_credential("polar_access_token", "POLAR_ACCESS_TOKEN")
        if not token:
            return None, "POLAR_ACCESS_TOKEN absent du coffre-fort."
        headers = {"Authorization": f"Bearer {token}"}
        try:
            if self.http_client is not None:
                resp = await self.http_client.get(
                    "https://api.polar.sh/v1/orders/?limit=100", headers=headers, timeout=15.0
                )
            else:
                async with httpx.AsyncClient(timeout=15.0) as client:
                    resp = await client.get(
                        "https://api.polar.sh/v1/orders/?limit=100", headers=headers
                    )
            resp.raise_for_status()
            payload = resp.json()
        except Exception as exc:
            return None, f"Erreur Polar orders : {exc}"

        cents = 0
        items = payload.get("items") or payload.get("result", {}).get("items") or []
        for order in items:
            if str(order.get("status") or "").lower() in ("paid", "completed", ""):
                curr = str(order.get("currency") or "eur").lower()
                if curr == "eur":
                    cents += int(order.get("net_amount") or order.get("amount") or 0)
        return round(cents / 100.0, 2), None

    async def check(
        self, config: RevenueOracleConfig, *, goal_id: str | None = None
    ) -> RevenueCheckResult:
        sources: dict[str, float] = {}
        errors: list[str] = []

        for prov in config.providers:
            if prov == "manual_ledger":
                sources["manual_ledger"] = self._sum_manual_ledger(goal_id=goal_id)
            elif prov == "stripe":
                val, err = await self._query_stripe_eur()
                if err:
                    errors.append(err)
                if val is not None:
                    sources["stripe"] = val
            elif prov == "polar":
                val, err = await self._query_polar_eur()
                if err:
                    errors.append(err)
                if val is not None:
                    sources["polar"] = val

        total_eur = round(sum(sources.values()), 2)
        delta_eur = round(total_eur - float(config.baseline_eur), 2)
        achieved = delta_eur >= float(config.target_eur)
        checked_at = utc_now_iso()

        config.last_observed_eur = delta_eur
        config.last_checked_at = checked_at
        config.achieved = achieved

        return RevenueCheckResult(
            ok=len(errors) == 0 or len(sources) > 0,
            total_eur=total_eur,
            delta_eur=delta_eur,
            target_eur=float(config.target_eur),
            achieved=achieved,
            sources=sources,
            checked_at=checked_at,
            errors=errors,
        )


class CheckRevenueBalanceArgs(BaseModel):
    providers: list[str] = Field(default_factory=lambda: ["manual_ledger"])
    target_eur: float = Field(default=1.0, gt=0.0)
    goal_id: str | None = None


class RevenueOracleToolkit:
    """Outil lecture seule permettant a un agent de consulter le solde financier verifie."""

    def __init__(self, oracle: RevenueOracle) -> None:
        self.oracle = oracle

    async def check_revenue_balance(self, args: CheckRevenueBalanceArgs) -> dict[str, Any]:
        valid_provs = [
            p for p in args.providers if p in ("stripe", "polar", "manual_ledger")
        ] or ["manual_ledger"]
        cfg = RevenueOracleConfig(
            target_eur=args.target_eur,
            providers=valid_provs,  # type: ignore[arg-type]
        )
        res = await self.oracle.check(cfg, goal_id=args.goal_id)
        return res.model_dump()

    def tool_specs(self) -> list[ToolSpec]:
        return [
            ToolSpec(
                name="check_revenue_balance",
                description=(
                    "Interroge l'oracle financier (Stripe, Polar, registre verifie) pour connaitre "
                    "les revenus reels encaisses en EUR."
                ),
                risk=RiskLevel.READ_ONLY,
                args_model=CheckRevenueBalanceArgs,
                handler=self.check_revenue_balance,
                pass_model=True,
            )
        ]
