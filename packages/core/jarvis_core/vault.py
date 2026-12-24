"""Coffre-fort de secrets avec injection directe dans les outils sans fuite vers le LLM."""

from __future__ import annotations

import json
import re
from typing import Any

from jarvis_shared.models import RiskLevel, utc_now_iso
from jarvis_shared.rest_models import SecretCategory, VaultSecretMetadata, VirtualCardStatus
from pydantic import BaseModel

from jarvis_core.security import SecretStore
from jarvis_core.tools.registry import ToolSpec

VAULT_INDEX_SETTING_KEY = "secret_vault_index"
VAULT_KEY_PREFIX = "JARVIS_VAULT_"
_VAULT_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,127}$")
VAULT_PLACEHOLDER_RE = re.compile(r"\{\{vault:([A-Za-z_][A-Za-z0-9_.-]{0,127})\}\}")
BLIND_ONLY_VAULT_KEYS: frozenset[str] = frozenset(
    {
        "VIRTUAL_CARD_NUMBER",
        "VIRTUAL_CARD_EXP",
        "VIRTUAL_CARD_CVC",
        "VIRTUAL_CARD_HOLDER",
    }
)


class SecretVault:
    """Stocke les secrets dans SecretStore et leurs metadonnees en base sans exposer les valeurs au LLM."""

    def __init__(self, secret_store: SecretStore, database: Any = None) -> None:
        self.secret_store = secret_store
        self.database = database
        self._mem_secrets: dict[str, str] = {}
        self._metadata: dict[str, VaultSecretMetadata] = {}
        self._load_index()

    def _validate_key(self, key: str) -> str:
        clean = (key or "").strip()
        if not clean or not _VAULT_KEY_RE.match(clean):
            raise ValueError(f"Clé de coffre-fort invalide : {key!r}")
        return clean

    def _load_index(self) -> None:
        if self.database is None or not hasattr(self.database, "get_setting"):
            return
        raw = self.database.get_setting(VAULT_INDEX_SETTING_KEY)
        if not raw:
            return
        try:
            items = json.loads(raw)
        except Exception:
            return
        if isinstance(items, dict):
            for k, meta in items.items():
                try:
                    self._metadata[str(k)] = VaultSecretMetadata.model_validate(meta)
                except Exception:
                    continue

    def _save_index(self) -> None:
        if self.database is None or not hasattr(self.database, "set_setting"):
            return
        payload = {k: v.model_dump() for k, v in self._metadata.items()}
        self.database.set_setting(VAULT_INDEX_SETTING_KEY, json.dumps(payload, ensure_ascii=False))

    def put_secret(
        self,
        key: str,
        value: str,
        *,
        category: SecretCategory = "password",
        label: str = "",
        domain: str = "",
    ) -> VaultSecretMetadata:
        clean_key = self._validate_key(key)
        if not isinstance(value, str) or not value or "\x00" in value:
            raise ValueError("Valeur de secret invalide.")
        now = utc_now_iso()
        existing = self._metadata.get(clean_key)
        meta = VaultSecretMetadata(
            key=clean_key,
            category=category,
            label=label.strip(),
            domain=domain.strip().lower(),
            created_at=existing.created_at if existing else now,
            updated_at=now,
        )
        self._mem_secrets[clean_key] = value
        self.secret_store.set_secret(f"{VAULT_KEY_PREFIX}{clean_key}", value)
        self._metadata[clean_key] = meta
        self._save_index()
        return meta

    def get_secret_value(self, key: str) -> str | None:
        clean_key = self._validate_key(key)
        if clean_key in self._mem_secrets:
            return self._mem_secrets[clean_key]
        val = self.secret_store.get_secret(f"{VAULT_KEY_PREFIX}{clean_key}", default="")
        if val:
            self._mem_secrets[clean_key] = val
            return val
        return None

    def list_keys(
        self,
        *,
        category: SecretCategory | None = None,
        domain: str | None = None,
    ) -> list[VaultSecretMetadata]:
        dom = (domain or "").strip().lower()
        out: list[VaultSecretMetadata] = []
        for meta in self._metadata.values():
            if category and meta.category != category:
                continue
            if dom and dom not in meta.domain:
                continue
            out.append(meta)
        out.sort(key=lambda m: m.key)
        return out

    def delete_secret(self, key: str) -> bool:
        clean_key = self._validate_key(key)
        existed = clean_key in self._metadata or clean_key in self._mem_secrets
        self._metadata.pop(clean_key, None)
        self._mem_secrets.pop(clean_key, None)
        try:
            self.secret_store.set_secret(f"{VAULT_KEY_PREFIX}{clean_key}", "")
        except Exception:
            pass
        self._save_index()
        return existed

    def resolve_placeholders_in_args(
        self, args: dict[str, Any]
    ) -> tuple[dict[str, Any], list[str]]:
        """Remplace les marqueurs {{vault:CLE}} dans les arguments d'un outil et retourne les valeurs injectees."""
        resolved_secrets: list[str] = []

        def _walk(node: Any) -> Any:
            if isinstance(node, str):
                if "{{" not in node:
                    return node

                def _replace(match: re.Match[str]) -> str:
                    k = match.group(1)
                    if k.upper() in BLIND_ONLY_VAULT_KEYS:
                        raise KeyError(
                            "Secret carte virtuelle réservé au paiement à l'aveugle : injection directe interdite."
                        )
                    val = self.get_secret_value(k)
                    if val is None or val == "":
                        raise KeyError(
                            f"Secret '{k}' introuvable dans le coffre-fort. "
                            f"Demande-le a l'utilisateur via request_secret(key='{k}')."
                        )
                    if val not in resolved_secrets:
                        resolved_secrets.append(val)
                    return val

                return VAULT_PLACEHOLDER_RE.sub(_replace, node)
            if isinstance(node, list):
                return [_walk(item) for item in node]
            if isinstance(node, dict):
                return {k: _walk(v) for k, v in node.items()}
            return node

        resolved = _walk(args)
        return resolved, resolved_secrets

    @staticmethod
    def scrub_secrets(obj: Any, secrets: list[str]) -> Any:
        """Masque toute occurrence d'un secret injecte dans la sortie d'un outil."""
        active = [s for s in secrets if s]
        if not active:
            return obj

        def _clean(node: Any) -> Any:
            if isinstance(node, str):
                out = node
                for s in active:
                    if s in out:
                        out = out.replace(s, "[REDACTED_SECRET]")
                return out
            if isinstance(node, list):
                return [_clean(item) for item in node]
            if isinstance(node, dict):
                return {k: _clean(v) for k, v in node.items()}
            return node

        return _clean(obj)


class VaultListKeysArgs(BaseModel):
    category: SecretCategory | None = None
    domain: str | None = None


class VaultToolkit:
    """Expose la liste des cles disponibles dans le coffre-fort (sans jamais exposer les valeurs)."""

    def __init__(self, vault: SecretVault) -> None:
        self.vault = vault

    async def vault_list_keys(self, args: VaultListKeysArgs) -> dict[str, Any]:
        items = [
            m
            for m in self.vault.list_keys(category=args.category, domain=args.domain)
            if m.key.upper() not in BLIND_ONLY_VAULT_KEYS
        ]
        return {
            "ok": True,
            "count": len(items),
            "keys": [
                {
                    "key": m.key,
                    "category": m.category,
                    "label": m.label,
                    "domain": m.domain,
                }
                for m in items
            ],
            "usage": "Utilise {{vault:CLE}} dans browser_fill ou les outils compatibles sans jamais demander la valeur en clair.",
        }

    def tool_specs(self) -> list[ToolSpec]:
        return [
            ToolSpec(
                name="vault_list_keys",
                description=(
                    "Liste les clés de secrets disponibles dans le coffre-fort (mots de passe, IBAN, clés API) "
                    "sans jamais exposer leurs valeurs. Utilise ensuite {{vault:CLE}} dans browser_fill."
                ),
                risk=RiskLevel.READ_ONLY,
                args_model=VaultListKeysArgs,
                handler=self.vault_list_keys,
                pass_model=True,
            )
        ]


def save_virtual_card(
    vault: SecretVault,
    *,
    number: str,
    exp: str,
    cvc: str,
    holder: str,
) -> VirtualCardStatus:
    """Enregistre la carte virtuelle dans le coffre-fort sans jamais renvoyer le numero complet."""
    digits = re.sub(r"[\s-]+", "", (number or "").strip())
    if not digits.isdigit() or not (12 <= len(digits) <= 19):
        raise ValueError("Numéro de carte invalide (12 à 19 chiffres attendus).")
    clean_exp = (exp or "").strip()
    m_exp = re.fullmatch(r"(0[1-9]|1[0-2])/?(\d{2}|\d{4})", clean_exp)
    if not m_exp:
        raise ValueError("Date d'expiration invalide (format MM/YY attendu).")
    yy = m_exp.group(2)[-2:]
    normalized_exp = f"{m_exp.group(1)}/{yy}"
    clean_cvc = (cvc or "").strip()
    if not clean_cvc.isdigit() or not (3 <= len(clean_cvc) <= 4):
        raise ValueError("CVC invalide (3 ou 4 chiffres attendus).")
    clean_holder = " ".join((holder or "").strip().split())
    if not clean_holder:
        raise ValueError("Nom du titulaire requis.")

    vault.put_secret(
        "VIRTUAL_CARD_NUMBER", digits, category="card", label="Carte virtuelle (numéro)"
    )
    vault.put_secret(
        "VIRTUAL_CARD_EXP", normalized_exp, category="card", label="Carte virtuelle (exp)"
    )
    vault.put_secret("VIRTUAL_CARD_CVC", clean_cvc, category="card", label="Carte virtuelle (cvc)")
    vault.put_secret(
        "VIRTUAL_CARD_HOLDER", clean_holder, category="card", label="Carte virtuelle (titulaire)"
    )
    return VirtualCardStatus(configured=True, last4=digits[-4:], exp=normalized_exp)


def get_virtual_card_status(vault: SecretVault | None) -> VirtualCardStatus:
    """Retourne uniquement configured/last4/exp sans jamais exposer la carte complete."""
    if vault is None:
        return VirtualCardStatus(configured=False, last4="", exp="")
    num = vault.get_secret_value("VIRTUAL_CARD_NUMBER") or ""
    exp = vault.get_secret_value("VIRTUAL_CARD_EXP") or ""
    cvc = vault.get_secret_value("VIRTUAL_CARD_CVC") or ""
    digits = re.sub(r"\D+", "", num)
    if len(digits) < 4 or not exp or not cvc:
        return VirtualCardStatus(configured=False, last4="", exp="")
    return VirtualCardStatus(configured=True, last4=digits[-4:], exp=exp)


def delete_virtual_card(vault: SecretVault) -> bool:
    """Supprime toutes les cles de carte virtuelle du coffre-fort."""
    removed = False
    for k in BLIND_ONLY_VAULT_KEYS:
        if vault.delete_secret(k):
            removed = True
    return removed


def get_virtual_card_secrets_blind(vault: SecretVault | None) -> dict[str, str] | None:
    """Acces interne strictement reserve a pay_checkout_with_virtual_card."""
    if vault is None:
        return None
    num = vault.get_secret_value("VIRTUAL_CARD_NUMBER") or ""
    exp = vault.get_secret_value("VIRTUAL_CARD_EXP") or ""
    cvc = vault.get_secret_value("VIRTUAL_CARD_CVC") or ""
    holder = vault.get_secret_value("VIRTUAL_CARD_HOLDER") or ""
    if not (num and exp and cvc and holder):
        return None
    return {"number": num, "exp": exp, "cvc": cvc, "holder": holder}


def scrub_card_data(text: str, card: dict[str, str] | None) -> str:
    """Supprime toute trace de numero de carte, CVC ou titulaire dans une chaine."""
    out = str(text or "")
    if not card or not out:
        return out
    num = re.sub(r"\D+", "", card.get("number", ""))
    candidates: list[str] = []
    if num:
        candidates.append(num)
        if len(num) >= 12:
            groups = [num[i : i + 4] for i in range(0, len(num), 4)]
            candidates.append(" ".join(groups))
            candidates.append("-".join(groups))
    for k in ("cvc", "holder", "exp"):
        val = (card.get(k) or "").strip()
        if len(val) >= 3:
            candidates.append(val)
    for secret in candidates:
        if secret and secret in out:
            out = out.replace(secret, "[REDACTED_CARD]")
    return out
