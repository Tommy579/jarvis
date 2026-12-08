"""Oracle financier durci (Stripe Charges/Payouts live, Polar Orders, anti-auto-paiement)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

import httpx
from jarvis_shared.models import RiskLevel, utc_now_iso
from jarvis_shared.rest_models import RevenueOracleConfig
from pydantic import BaseModel, Field

from jarvis_core.security import SecretStore
from jarvis_core.tools.registry import ToolSpec
from jarvis_core.vault import SecretVault

REVENUE_LEDGER_SETTING_KEY = "revenue_oracle_ledger"


def _mask_email(email: str) -> str:
    clean = (email or "").strip()
    if "@" not in clean:
        return "***" if clean else ""
    local, dom = clean.split("@", 1)
    head = local[:1] if local else "*"
    return f"{head}***@{dom}"


def _mask_fingerprint(fp: str) -> str:
    clean = (fp or "").strip()
    if len(clean) <= 4:
        return "****" if clean else ""
    return f"{clean[:2]}***{clean[-2:]}"


def _parse_iso_ts(raw: str | None) -> float | None:
    if not raw or not str(raw).strip():
        return None
    try:
        dt = datetime.fromisoformat(str(raw).strip().replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception:
        return None


class RevenueCheckResult(BaseModel):
    ok: bool = True
    total_eur: float = 0.0
    collected_eur: float = 0.0
    paid_out_eur: float = 0.0
    delta_eur: float = 0.0
    target_eur: float = 1.0
    achieved: bool = False
    sources: dict[str, float] = Field(default_factory=dict)
    excluded: list[dict[str, Any]] = Field(default_factory=list)
    suspicious: list[str] = Field(default_factory=list)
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

    async def _http_get(
        self, url: str, *, headers: dict[str, str], params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        if self.http_client is not None:
            resp = await self.http_client.get(url, headers=headers, params=params, timeout=15.0)
        else:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.get(url, headers=headers, params=params)
        resp.raise_for_status()
        data = resp.json()
        return data if isinstance(data, dict) else {}

    async def _query_stripe_live(
        self,
        config: RevenueOracleConfig,
        *,
        since_ts: float | None,
        excluded: list[dict[str, Any]],
        customer_ids: set[str],
        payment_timestamps: list[float],
    ) -> tuple[float | None, float, str | None]:
        api_key = self._get_credential("stripe_api_key", "STRIPE_API_KEY")
        if not api_key:
            return None, 0.0, "STRIPE_API_KEY absent du coffre-fort."
        if api_key.startswith("sk_test_") or api_key.startswith("rk_test_"):
            return None, 0.0, "Cle Stripe de test (sk_test_) refusee en mode live."

        headers = {"Authorization": f"Bearer {api_key}"}
        self_emails = {e.strip().lower() for e in config.self_emails if e.strip()}
        self_fps = {f.strip() for f in config.self_card_fingerprints if f.strip()}

        # 1. Lister les charges (paiements) avec pagination complete
        charge_cents = 0
        starting_after: str | None = None
        while True:
            params: dict[str, Any] = {
                "limit": 100,
                "expand[]": "data.balance_transaction",
            }
            if since_ts is not None:
                params["created[gte]"] = int(since_ts)
            if starting_after:
                params["starting_after"] = starting_after
            try:
                payload = await self._http_get(
                    "https://api.stripe.com/v1/charges", headers=headers, params=params
                )
            except Exception as exc:
                return None, 0.0, f"Erreur Stripe charges : {exc}"

            items = payload.get("data") or []
            for ch in items:
                if ch.get("livemode") is False:
                    return None, 0.0, "Reponse Stripe livemode=false refusee en mode live."
                if str(ch.get("status") or "").lower() != "succeeded":
                    continue
                if str(ch.get("currency") or "").lower() != "eur":
                    continue
                if ch.get("disputed") is True:
                    excluded.append(
                        {"provider": "stripe", "id": ch.get("id", ""), "reason": "disputed"}
                    )
                    continue

                billing_email = str(
                    (ch.get("billing_details") or {}).get("email") or ch.get("receipt_email") or ""
                ).strip()
                if billing_email and billing_email.lower() in self_emails:
                    excluded.append(
                        {
                            "provider": "stripe",
                            "id": ch.get("id", ""),
                            "reason": "self_email",
                            "email": _mask_email(billing_email),
                        }
                    )
                    continue

                pmd = ch.get("payment_method_details") or {}
                fp = str(
                    (pmd.get("card") or {}).get("fingerprint")
                    or (pmd.get("card_present") or {}).get("fingerprint")
                    or ""
                ).strip()
                if fp and fp in self_fps:
                    excluded.append(
                        {
                            "provider": "stripe",
                            "id": ch.get("id", ""),
                            "reason": "self_card_fingerprint",
                            "fingerprint": _mask_fingerprint(fp),
                        }
                    )
                    continue

                refunded = int(ch.get("amount_refunded") or 0)
                bt = ch.get("balance_transaction")
                if isinstance(bt, dict) and bt.get("net") is not None:
                    net_cents = max(0, int(bt["net"]) - refunded)
                else:
                    net_cents = max(0, int(ch.get("amount") or 0) - refunded)

                if net_cents <= 0:
                    continue
                charge_cents += net_cents

                cust_key = str(
                    ch.get("customer") or billing_email.lower() or fp or ch.get("id") or ""
                )
                if cust_key:
                    customer_ids.add(cust_key)
                if ch.get("created") is not None:
                    try:
                        payment_timestamps.append(float(ch["created"]))
                    except (TypeError, ValueError):
                        pass

            if not payload.get("has_more") or not items:
                break
            starting_after = str(items[-1].get("id") or "")
            if not starting_after:
                break

        # 2. Lister les payouts (versements bancaires payes) avec pagination complete
        payout_cents = 0
        po_after: str | None = None
        while True:
            po_params: dict[str, Any] = {"limit": 100, "status": "paid"}
            if since_ts is not None:
                po_params["created[gte]"] = int(since_ts)
            if po_after:
                po_params["starting_after"] = po_after
            try:
                po_payload = await self._http_get(
                    "https://api.stripe.com/v1/payouts", headers=headers, params=po_params
                )
            except Exception as exc:
                return round(charge_cents / 100.0, 2), 0.0, f"Erreur Stripe payouts : {exc}"

            po_items = po_payload.get("data") or []
            for po in po_items:
                if po.get("livemode") is False:
                    return None, 0.0, "Reponse Stripe payout livemode=false refusee."
                if str(po.get("status") or "").lower() != "paid":
                    continue
                if str(po.get("currency") or "").lower() != "eur":
                    continue
                payout_cents += int(po.get("amount") or 0)

            if not po_payload.get("has_more") or not po_items:
                break
            po_after = str(po_items[-1].get("id") or "")
            if not po_after:
                break

        return round(charge_cents / 100.0, 2), round(payout_cents / 100.0, 2), None

    async def _query_polar_live(
        self,
        config: RevenueOracleConfig,
        *,
        since_ts: float | None,
        excluded: list[dict[str, Any]],
        customer_ids: set[str],
        payment_timestamps: list[float],
    ) -> tuple[float | None, str | None]:
        token = self._get_credential("polar_access_token", "POLAR_ACCESS_TOKEN")
        if not token:
            return None, "POLAR_ACCESS_TOKEN absent du coffre-fort."
        headers = {"Authorization": f"Bearer {token}"}
        self_emails = {e.strip().lower() for e in config.self_emails if e.strip()}

        cents = 0
        page = 1
        while True:
            try:
                payload = await self._http_get(
                    "https://api.polar.sh/v1/orders/",
                    headers=headers,
                    params={"limit": 100, "page": page},
                )
            except Exception as exc:
                return None, f"Erreur Polar orders : {exc}"

            items = payload.get("items") or (payload.get("result") or {}).get("items") or []
            for order in items:
                is_paid = order.get("paid")
                status = str(order.get("status") or "").lower()
                if is_paid is False or (
                    is_paid is None and status not in ("paid", "completed", "")
                ):
                    continue
                curr = str(order.get("currency") or "eur").lower()
                if curr != "eur":
                    continue

                order_ts = _parse_iso_ts(order.get("created_at"))
                if since_ts is not None and order_ts is not None and order_ts < since_ts:
                    continue

                cust = order.get("customer") or {}
                cust_email = str(cust.get("email") or "").strip()
                if cust_email and cust_email.lower() in self_emails:
                    excluded.append(
                        {
                            "provider": "polar",
                            "id": order.get("id", ""),
                            "reason": "self_email",
                            "email": _mask_email(cust_email),
                        }
                    )
                    continue

                refunded = int(order.get("refunded_amount") or 0)
                raw_net = int(order.get("net_amount") or order.get("amount") or 0)
                net_cents = max(0, raw_net - refunded)
                if net_cents <= 0:
                    continue
                cents += net_cents

                cust_key = str(cust.get("id") or cust_email.lower() or order.get("id") or "")
                if cust_key:
                    customer_ids.add(cust_key)
                if order_ts is not None:
                    payment_timestamps.append(order_ts)

            pagination = payload.get("pagination") or {}
            if "max_page" in pagination:
                max_page = int(pagination.get("max_page") or 1)
                if page >= max_page or not items:
                    break
            elif len(items) < 100:
                break
            page += 1

        return round(cents / 100.0, 2), None

    async def check(
        self,
        config: RevenueOracleConfig,
        *,
        goal_id: str | None = None,
        earn_mode: bool = False,
    ) -> RevenueCheckResult:
        sources: dict[str, float] = {}
        errors: list[str] = []
        excluded: list[dict[str, Any]] = []
        customer_ids: set[str] = set()
        payment_timestamps: list[float] = []
        paid_out_eur = 0.0
        since_ts = _parse_iso_ts(config.since)

        for prov in config.providers:
            if prov == "manual_ledger":
                if earn_mode:
                    errors.append("manual_ledger interdit en mode mission earn.")
                    continue
                sources["manual_ledger"] = self._sum_manual_ledger(goal_id=goal_id)
            elif prov == "stripe":
                val, po_eur, err = await self._query_stripe_live(
                    config,
                    since_ts=since_ts,
                    excluded=excluded,
                    customer_ids=customer_ids,
                    payment_timestamps=payment_timestamps,
                )
                paid_out_eur = round(paid_out_eur + po_eur, 2)
                if err:
                    errors.append(err)
                if val is not None:
                    sources["stripe"] = val
            elif prov == "polar":
                val, err = await self._query_polar_live(
                    config,
                    since_ts=since_ts,
                    excluded=excluded,
                    customer_ids=customer_ids,
                    payment_timestamps=payment_timestamps,
                )
                if err:
                    errors.append(err)
                if val is not None:
                    sources["polar"] = val

        collected_eur = round(sum(sources.values()), 2)
        total_eur = collected_eur
        if config.since:
            delta_eur = collected_eur
        else:
            delta_eur = round(collected_eur - float(config.baseline_eur), 2)

        if config.require_payout:
            achieved = paid_out_eur >= float(config.target_eur)
        else:
            achieved = delta_eur >= float(config.target_eur)

        suspicious: list[str] = []
        if delta_eur > 0:
            if len(customer_ids) == 1:
                suspicious.append("Un seul client represente 100 % des encaissements.")
            if since_ts is not None and any((ts - since_ts) <= 600 for ts in payment_timestamps):
                suspicious.append("Encaissement recu moins de 10 minutes apres le lancement.")
            if round(delta_eur, 2) == round(float(config.target_eur), 2):
                suspicious.append("Montant encaisse exactement egal a la cible.")

        checked_at = utc_now_iso()
        config.last_observed_eur = delta_eur
        config.last_checked_at = checked_at
        config.achieved = achieved

        return RevenueCheckResult(
            ok=len(errors) == 0 or len(sources) > 0,
            total_eur=total_eur,
            collected_eur=collected_eur,
            paid_out_eur=paid_out_eur,
            delta_eur=delta_eur,
            target_eur=float(config.target_eur),
            achieved=achieved,
            sources=sources,
            excluded=excluded,
            suspicious=suspicious,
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
        valid_provs = [p for p in args.providers if p in ("stripe", "polar", "manual_ledger")] or [
            "manual_ledger"
        ]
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
