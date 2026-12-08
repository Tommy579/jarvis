"""Tests d'isolation systeme : JARVIS_API_TOKEN_HASH et conteneur frere mission-sandbox."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from jarvis_core.api.server import JarvisCoreState, create_app
from jarvis_core.sandbox_runner import create_sandbox_server
from jarvis_core.security import hash_api_token
from jarvis_core.tools.autonomy import scoped_goal_autonomy
from jarvis_core.tools.standard import RunCommandArgs, StandardToolkit
from jarvis_shared.rest_models import GoalAutonomyScope


def test_api_token_hash_auth_without_plaintext_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    raw_token = "super-secret-token-hash-only"
    token_hash = hash_api_token(raw_token)

    monkeypatch.delenv("JARVIS_API_TOKEN", raising=False)
    monkeypatch.delenv("JARVIS_ALLOW_INSECURE", raising=False)
    monkeypatch.setenv("JARVIS_API_TOKEN_HASH", token_hash)

    state = JarvisCoreState(
        data_dir=tmp_path / "data",
        config_dir=Path("config"),
        legacy_profile_path=tmp_path / "missing.json",
    )
    app = create_app(state)
    with TestClient(app) as client:
        # Sans jeton -> 401
        assert client.get("/api/goals").status_code == 401

        # Mauvais jeton -> 401
        assert (
            client.get("/api/goals", headers={"Authorization": "Bearer wrong-token"}).status_code
            == 401
        )

        # Bon jeton -> 200 (valide par SHA-256 + compare_digest)
        ok_resp = client.get("/api/goals", headers={"Authorization": f"Bearer {raw_token}"})
        assert ok_resp.status_code == 200

        # Cookie de session signe sans JARVIS_API_TOKEN en clair
        sess_resp = client.post(
            "/api/auth/session", headers={"Authorization": f"Bearer {raw_token}"}
        )
        assert sess_resp.status_code == 200
        assert client.get("/api/goals").status_code == 200


@pytest.mark.asyncio
async def test_run_command_delegates_to_sandbox_server_without_local_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    missions_root = tmp_path / "missions_root"
    sock_path = tmp_path / "sandbox.sock"
    server = create_sandbox_server(missions_root=missions_root, socket_path=str(sock_path))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    monkeypatch.setenv("JARVIS_API_TOKEN", "secret-must-not-leak-to-sandbox")
    monkeypatch.setenv("JARVIS_SANDBOX_URL", f"unix://{sock_path}")

    toolkit = StandardToolkit()
    goal_id = "goal_sbx_1"
    mission_wd = missions_root / goal_id
    scope = GoalAutonomyScope(extra_auto_approve_tools=["run_command"])

    try:
        with scoped_goal_autonomy(scope, goal_id=goal_id, mission_workdir=mission_wd):
            # 1. La commande s'execute via le serveur sandbox dans <missions_root>/<goal_id>
            res = await toolkit.run_command(
                RunCommandArgs(command="pwd && env && touch created_in_sandbox.txt")
            )
            assert res["ok"] is True
            assert res.get("sandboxed") is True
            assert str(mission_wd.resolve()) in res["stdout"]
            assert "secret-must-not-leak-to-sandbox" not in res["stdout"]
            assert (mission_wd / "created_in_sandbox.txt").is_file()

            # 2. Si la sandbox est arretee/indisponible -> echec explicite SANS fallback local
            server.shutdown()
            server.server_close()
            sock_path.unlink(missing_ok=True)

            res_down = await toolkit.run_command(RunCommandArgs(command="echo should_not_run"))
            assert res_down["ok"] is False
            assert res_down.get("sandbox_error") is True
            assert "aucun fallback" in res_down["error"].lower()
    finally:
        try:
            server.shutdown()
            server.server_close()
        except Exception:
            pass
