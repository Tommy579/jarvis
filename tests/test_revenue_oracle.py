"""Tests du durcissement de l'oracle financier (live only, charges/payouts, anti-auto-paiement, pagination)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from jarvis_core.integrations.revenue_oracle import RevenueOracle
from jarvis_core.memory.schema import MemoryDatabase
from jarvis_core.security import SecretStore
from jarvis_core.vault import SecretVault
from jarvis_shared.rest_models import RevenueOracleConfig


def _make_oracle(tmp_path: Path, mock_get: Any) -> tuple[RevenueOracle, SecretVault]:
    db = MemoryDatabase(tmp_path / "oracle.db")
    store = SecretStore(
        service_name=f"jarvis-ora-{tmp_path.name}", credentials_dir=tmp_path / "creds"
    )
    vault = SecretVault(store, database=db)
    client = MagicMock()
    client.get = AsyncMock(side_effect=mock_get)
    oracle = RevenueOracle(store, secret_vault=vault, database=db, http_client=client)
    return oracle, vault


def _resp(payload: dict[str, Any]) -> MagicMock:
    r = MagicMock()
    r.raise_for_status = MagicMock()
    r.json.return_value = payload
    return r


@pytest.mark.asyncio
async def test_oracle_rejects_test_key_livemode_false_and_manual_in_earn_mode(
    tmp_path: Path,
) -> None:
    async def _mock_get(url: str, **kwargs: Any) -> MagicMock:
        return _resp(
            {
                "data": [
                    {
                        "id": "ch_test",
                        "livemode": False,
                        "status": "succeeded",
                        "currency": "eur",
                        "amount": 500,
                    }
                ],
                "has_more": False,
            }
        )

    oracle, vault = _make_oracle(tmp_path, _mock_get)

    # 1. Cle sk_test_ refusee
    vault.put_secret("stripe_api_key", "sk_test_abc", category="api_key")
    res_test = await oracle.check(
        RevenueOracleConfig(target_eur=1.0, providers=["stripe", "manual_ledger"]),
        earn_mode=True,
    )
    assert res_test.achieved is False
    assert any("sk_test_" in e for e in res_test.errors)
    assert any("manual_ledger" in e for e in res_test.errors)

    # 2. Cle sk_live_ mais reponse livemode=False refusee
    vault.put_secret("stripe_api_key", "sk_live_abc", category="api_key")
    res_lm = await oracle.check(RevenueOracleConfig(target_eur=1.0, providers=["stripe"]))
    assert res_lm.achieved is False
    assert any("livemode=false" in e for e in res_lm.errors)


@pytest.mark.asyncio
async def test_oracle_stripe_pagination_refunds_disputes_and_self_exclusion(
    tmp_path: Path,
) -> None:
    since_dt = datetime.now(timezone.utc) - timedelta(hours=2)
    since_iso = since_dt.isoformat()
    self_email = "tom.perso@example.com"
    self_fp = "fp_tom_card_9999"

    seen_created_gte: list[int] = []

    async def _mock_get(url: str, **kwargs: Any) -> MagicMock:
        params = kwargs.get("params") or {}
        if "/v1/charges" in url:
            if "created[gte]" in params:
                seen_created_gte.append(int(params["created[gte]"]))
            if not params.get("starting_after"):
                # Page 1 : 1 charge valide avec remboursement partiel + 1 auto-paiement email + 1 dispute
                return _resp(
                    {
                        "data": [
                            {
                                "id": "ch_1",
                                "livemode": True,
                                "status": "succeeded",
                                "currency": "eur",
                                "amount": 300,
                                "amount_refunded": 100,
                                "disputed": False,
                                "balance_transaction": {"net": 280},
                                "billing_details": {"email": "buyer1@client.io"},
                                "customer": "cus_1",
                                "created": int(since_dt.timestamp()) + 1200,
                            },
                            {
                                "id": "ch_self_email",
                                "livemode": True,
                                "status": "succeeded",
                                "currency": "eur",
                                "amount": 500,
                                "disputed": False,
                                "billing_details": {"email": self_email.upper()},
                            },
                            {
                                "id": "ch_disputed",
                                "livemode": True,
                                "status": "succeeded",
                                "currency": "eur",
                                "amount": 500,
                                "disputed": True,
                            },
                        ],
                        "has_more": True,
                    }
                )
            # Page 2 : 1 auto-paiement carte + 1 paiement valide (net 250 cents)
            return _resp(
                {
                    "data": [
                        {
                            "id": "ch_self_fp",
                            "livemode": True,
                            "status": "succeeded",
                            "currency": "eur",
                            "amount": 500,
                            "disputed": False,
                            "payment_method_details": {"card": {"fingerprint": self_fp}},
                        },
                        {
                            "id": "ch_2",
                            "livemode": True,
                            "status": "succeeded",
                            "currency": "eur",
                            "amount": 270,
                            "amount_refunded": 0,
                            "disputed": False,
                            "balance_transaction": {"net": 250},
                            "billing_details": {"email": "buyer2@client.io"},
                            "customer": "cus_2",
                            "created": int(since_dt.timestamp()) + 3600,
                        },
                    ],
                    "has_more": False,
                }
            )
        if "/v1/payouts" in url:
            return _resp(
                {
                    "data": [
                        {
                            "id": "po_1",
                            "livemode": True,
                            "status": "paid",
                            "currency": "eur",
                            "amount": 430,
                        }
                    ],
                    "has_more": False,
                }
            )
        return _resp({})

    oracle, vault = _make_oracle(tmp_path, _mock_get)
    vault.put_secret("stripe_api_key", "sk_live_real", category="api_key")

    cfg = RevenueOracleConfig(
        target_eur=1.0,
        providers=["stripe"],
        baseline_eur=999.0,  # doit etre ignore quand since est defini
        since=since_iso,
        self_emails=[self_email],
        self_card_fingerprints=[self_fp],
        require_payout=True,
    )
    res = await oracle.check(cfg, earn_mode=True)

    assert len(seen_created_gte) >= 1
    # ch_1 (280 - 100 = 180 cents) + ch_2 (250 cents) = 430 cents = 4.30 EUR
    assert res.collected_eur == 4.30
    assert res.delta_eur == 4.30
    assert res.paid_out_eur == 4.30
    assert res.achieved is True
    assert len(res.excluded) == 3

    # Aucun email/fingerprint complet ni cle ne doit apparaitre dans le resultat serialise
    dumped = json.dumps(res.model_dump())
    assert self_email not in dumped
    assert self_fp not in dumped
    assert "sk_live_real" not in dumped


@pytest.mark.asyncio
async def test_oracle_polar_pagination_require_payout_and_suspicious_flags(
    tmp_path: Path,
) -> None:
    since_dt = datetime.now(timezone.utc) - timedelta(minutes=3)
    since_iso = since_dt.isoformat()

    async def _mock_get(url: str, **kwargs: Any) -> MagicMock:
        params = kwargs.get("params") or {}
        if "polar.sh" in url:
            page = int(params.get("page", 1))
            if page == 1:
                return _resp(
                    {
                        "items": [
                            {
                                "id": "ord_old",
                                "paid": True,
                                "currency": "eur",
                                "net_amount": 9000,
                                "created_at": (since_dt - timedelta(days=5)).isoformat(),
                                "customer": {"id": "c_old", "email": "old@client.io"},
                            },
                            {
                                "id": "ord_self",
                                "paid": True,
                                "currency": "eur",
                                "net_amount": 500,
                                "created_at": datetime.now(timezone.utc).isoformat(),
                                "customer": {"id": "c_self", "email": "me@tom.fr"},
                            },
                        ],
                        "pagination": {"max_page": 2},
                    }
                )
            return _resp(
                {
                    "items": [
                        {
                            "id": "ord_new",
                            "paid": True,
                            "currency": "eur",
                            "net_amount": 150,
                            "refunded_amount": 50,
                            "created_at": datetime.now(timezone.utc).isoformat(),
                            "customer": {"id": "c_one", "email": "real@buyer.io"},
                        }
                    ],
                    "pagination": {"max_page": 2},
                }
            )
        raise RuntimeError("Stripe timeout")

    oracle, vault = _make_oracle(tmp_path, _mock_get)
    vault.put_secret("stripe_api_key", "sk_live_ok", category="api_key")
    vault.put_secret("polar_access_token", "polar_live_ok", category="api_key")

    cfg = RevenueOracleConfig(
        target_eur=1.0,
        providers=["stripe", "polar"],
        since=since_iso,
        self_emails=["me@tom.fr"],
        require_payout=False,
    )
    res = await oracle.check(cfg, earn_mode=True)

    # Erreur partielle Stripe mais Polar reussit -> 1.00 EUR
    assert res.ok is True
    assert any("Stripe" in e for e in res.errors)
    assert res.collected_eur == 1.0
    assert res.achieved is True
    # 3 signaux suspects : 1 seul client, < 10 min apres lancement, montant exact = 1.0 EUR
    assert len(res.suspicious) == 3

    # Si require_payout=True et paid_out_eur=0 -> pas encore atteint
    cfg.require_payout = True
    res_po = await oracle.check(cfg, earn_mode=True)
    assert res_po.achieved is False
