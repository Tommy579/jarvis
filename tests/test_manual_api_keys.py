"""Tests de gestion manuelle et masquee des cles API (OpenRouter, Console Cloud, FreeLLM)."""

from __future__ import annotations

import os
from pathlib import Path

from fastapi.testclient import TestClient
from jarvis_core.api.server import JarvisCoreState, create_app
from jarvis_core.integrations.base import delete_secret_env_0600, write_secret_env_0600
from jarvis_core.security import mask_api_key


def test_mask_api_key_never_exposes_full_secret() -> None:
    assert mask_api_key("") == ""
    assert mask_api_key("abcd") == "****************"
    assert mask_api_key("short6") == "sh******************"
    assert mask_api_key("abcd1234ef") == "abcd********************"
    masked = mask_api_key("sk-or-v1-supersecret-9876")
    assert masked == "sk-or-************************"
    assert "supersecret" not in masked
    assert "9876" not in masked


def test_env_write_and_delete_preserves_0600(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    write_secret_env_0600(env_file, "OPENROUTER_API_KEY", "sk-or-v1-test-1234")
    assert "OPENROUTER_API_KEY" in env_file.read_text(encoding="utf-8")
    if os.name != "nt":
        assert (env_file.stat().st_mode & 0o777) == 0o600

    delete_secret_env_0600(env_file, "OPENROUTER_API_KEY")
    assert "OPENROUTER_API_KEY" not in env_file.read_text(encoding="utf-8")
    if os.name != "nt":
        assert (env_file.stat().st_mode & 0o777) == 0o600


def test_manual_api_keys_crud_and_masking(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("JARVIS_ALLOW_INSECURE", "1")
    monkeypatch.delenv("JARVIS_API_TOKEN", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("FREELLM_API_KEY", raising=False)

    app = create_app(JarvisCoreState(data_dir=tmp_path / "data"))
    with TestClient(app) as client:
        res = client.get("/api/config/api-keys")
        assert res.status_code == 200
        keys = {item["provider"]: item for item in res.json()["keys"]}
        assert set(keys.keys()) == {"openrouter", "console_cloud", "freellm"}
        assert all(not item["configured"] and item["masked_key"] is None for item in keys.values())

        for provider, secret in (
            ("openrouter", "sk-or-v1-secret-value-1234"),
            ("console_cloud", "AQ.Ab8RN6-secret-cloud-9999"),
            ("freellm", "flm_secret_token_5678"),
        ):
            put_res = client.put(f"/api/config/api-keys/{provider}", json={"api_key": secret})
            assert put_res.status_code == 200
            body = put_res.json()
            assert body["ok"] is True
            assert body["key"]["configured"] is True
            assert body["key"]["masked_key"] is not None
            assert secret not in put_res.text

        list_res = client.get("/api/config/api-keys")
        assert list_res.status_code == 200
        assert "sk-or-v1-secret-value-1234" not in list_res.text
        assert "AQ.Ab8RN6-secret-cloud-9999" not in list_res.text
        assert "flm_secret_token_5678" not in list_res.text

        del_res = client.delete("/api/config/api-keys/freellm")
        assert del_res.status_code == 200
        assert del_res.json()["key"]["configured"] is False
        assert del_res.json()["key"]["masked_key"] is None

        bad_provider = client.put("/api/config/api-keys/unknown", json={"api_key": "abcd1234"})
        assert bad_provider.status_code == 404

        empty_key = client.put("/api/config/api-keys/openrouter", json={"api_key": "   "})
        assert empty_key.status_code == 400
