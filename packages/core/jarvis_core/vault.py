"""Coffre-fort de secrets avec injection directe dans les outils sans fuite vers le LLM."""

from __future__ import annotations

import json
import re
from typing import Any

from jarvis_shared.models import RiskLevel, utc_now_iso
from jarvis_shared.rest_models import SecretCategory, VaultSecretMetadata
from pydantic import BaseModel, Field

from jarvis_core.security import SecretStore
from jarvis_core.tools.registry import ToolSpec

VAULT_INDEX_SETTING_KEY = "secret_vault_index"
VAULT_KEY_PREFIX = "JARVIS_VAULT_"
_VAULT_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,127}$")
VAULT_PLACEHOLDER_RE = re.compile(r"\{\{vault:([A-Za-z_][A-Za-z0-9_.-]{0,127})\}\}")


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
            raise ValueError(f"Cle de coffre-fort invalide : {key!r}")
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
        self.database.set_setting(
            VAULT_INDEX_SETTING_KEY, json.dumps(payload, ensure_ascii=False)
        )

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
        items = self.vault.list_keys(category=args.category, domain=args.domain)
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
                    "Liste les cles de secrets disponibles dans le coffre-fort (mots de passe, IBAN, cles API) "
                    "sans jamais exposer leurs valeurs. Utilise ensuite {{vault:CLE}} dans browser_fill."
                ),
                risk=RiskLevel.READ_ONLY,
                args_model=VaultListKeysArgs,
                handler=self.vault_list_keys,
                pass_model=True,
            )
        ]
