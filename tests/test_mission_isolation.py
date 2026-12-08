"""Tests d'isolation de mission (run_command, workdir isole, allow_shell + JARVIS_SANDBOXED)."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from jarvis_shared.models import utc_now_iso
from jarvis_shared.rest_models import GoalAutonomyScope, GoalRecord

from jarvis_core.api.server import JarvisCoreState, create_app
from jarvis_core.tools.autonomy import scoped_goal_autonomy
from jarvis_core.tools.standard import (
    EditFileArgs,
    RunCommandArgs,
    StandardToolkit,
    WriteFileArgs,
    default_workdir,
    is_dangerous_command,
)


@pytest.mark.parametrize(
    "cmd",
    [
        "cat .env",
        "cat ./.env",
        "grep TOKEN .env",
        'python -c "open(\'.env\').read()"',
        "cat .env.production",
        "cat /proc/self/environ",
        "cat /proc/1/environ",
        "ls /run/credentials/jarvis-core.service",
        "cat $CREDENTIALS_DIRECTORY/JARVIS_API_TOKEN",
        "sqlite3 ~/.local/share/jarvis/jarvis.db .dump",
    ],
)
def test_is_dangerous_command_blocks_sensitive_secret_reads(cmd: str) -> None:
    reason = is_dangerous_command(cmd)
    assert reason is not None, f"Commande attendue bloquee : {cmd}"


def test_is_dangerous_command_blocks_jarvis_data_dir_and_local_api_in_mission(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = (tmp_path / "jarvis-priv").resolve()
    data_dir.mkdir(parents=True)
    monkeypatch.setenv("JARVIS_DATA_DIR", str(data_dir))
    assert is_dangerous_command(f"ls {data_dir}") is not None

    # En contexte de mission, les appels vers l'API locale du core sont refuses
    scope = GoalAutonomyScope(unblock_domains=["stripe.com"])
    with scoped_goal_autonomy(scope, goal_id="goal_iso_1"):
        assert is_dangerous_command("curl http://127.0.0.1:8765/api/goals") is not None
        assert is_dangerous_command("curl http://localhost:8765/api/autonomy/policy") is not None

    # Hors mission, le blocage API locale ne s'applique pas
    assert is_dangerous_command("curl http://127.0.0.1:8765/health") is None


def test_is_dangerous_command_known_shell_obfuscation_limitation() -> None:
    """Documente honnetement ce que le filtrage regex ne couvre PAS (defense meilleur effort)."""
    obfuscated = 'base64 < .e""nv'
    assert is_dangerous_command(obfuscated) is None


@pytest.mark.asyncio
async def test_mission_workdir_blocks_writes_and_commands_outside_isolated_dir(
    tmp_path: Path,
) -> None:
    mission_dir = (tmp_path / "missions" / "goal_earn_42").resolve()
    outside_dir = (tmp_path / "repo_code").resolve()
    outside_dir.mkdir(parents=True)
    outside_file = outside_dir / "server.py"
    outside_file.write_text("# core", encoding="utf-8")

    toolkit = StandardToolkit()
    scope = GoalAutonomyScope(extra_auto_approve_tools=["write_file", "run_command"])

    with scoped_goal_autonomy(scope, goal_id="goal_earn_42", mission_workdir=mission_dir):
        assert default_workdir() == mission_dir

        # Ecriture dans le dossier de mission autorisee
        ok_write = await toolkit.write_file(
            WriteFileArgs(file_path="index.html", content="<h1>Offre</h1>", create_dirs=True)
        )
        assert ok_write["ok"] is True
        assert (mission_dir / "index.html").is_file()

        # Ecriture hors du dossier de mission refusee
        bad_write = await toolkit.write_file(
            WriteFileArgs(file_path=str(outside_dir / "pwn.py"), content="x=1")
        )
        assert bad_write["ok"] is False
        assert "isole" in bad_write["error"]

        # Edit hors du dossier de mission refuse
        bad_edit = await toolkit.edit_file(
            EditFileArgs(file_path=str(outside_file), old_string="# core", new_string="# pwn")
        )
        assert bad_edit["ok"] is False

        # run_command avec cwd hors du dossier de mission refuse
        bad_cmd = await toolkit.run_command(RunCommandArgs(command="ls", cwd=str(outside_dir)))
        assert bad_cmd["ok"] is False
        assert "isole" in bad_cmd["error"]


def test_api_missions_earn_allow_shell_requires_sandbox_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("JARVIS_API_TOKEN", "tok-sandbox")
    monkeypatch.delenv("JARVIS_SANDBOXED", raising=False)

    state = JarvisCoreState(
        data_dir=tmp_path / "data",
        config_dir=Path("config"),
        legacy_profile_path=tmp_path / "missing.json",
    )
    app = create_app(state)
    with TestClient(app) as client:
        mock_mgr = MagicMock()
        captured: dict[str, Any] = {}

        def _fake_start(**kwargs: Any) -> GoalRecord:
            captured.update(kwargs)
            now = utc_now_iso()
            return GoalRecord(
                id="g_sand",
                title="Earn",
                goal=kwargs["goal_text"],
                status="running",
                autonomy_scope=kwargs["autonomy_scope"],
                revenue_oracle=kwargs["revenue_oracle"],
                mission_config=kwargs["mission_config"],
                created_at=now,
                updated_at=now,
            )

        mock_mgr.start_goal = _fake_start
        mock_oracle = MagicMock()

        async def _fake_check(cfg: Any, **kwargs: Any) -> Any:
            from jarvis_core.integrations.revenue_oracle import RevenueCheckResult

            return RevenueCheckResult(ok=True, total_eur=0.0, sources={"stripe": 0.0})

        mock_oracle.check = _fake_check
        rt = app.state.core.ensure_runtime()
        rt.goal_manager = mock_mgr
        rt.revenue_oracle = mock_oracle

        # Sans JARVIS_SANDBOXED=1 -> 409
        r_denied = client.post(
            "/api/missions/earn",
            headers={"Authorization": "Bearer tok-sandbox"},
            json={"allow_shell": True},
        )
        assert r_denied.status_code == 409
        assert "JARVIS_SANDBOXED=1" in r_denied.json()["detail"]

        # Avec JARVIS_SANDBOXED=1 -> 200 et write_file + run_command autorises
        monkeypatch.setenv("JARVIS_SANDBOXED", "1")
        r_ok = client.post(
            "/api/missions/earn",
            headers={"Authorization": "Bearer tok-sandbox"},
            json={"allow_shell": True},
        )
        assert r_ok.status_code == 200
        tools = captured["autonomy_scope"].extra_auto_approve_tools
        assert "write_file" in tools
        assert "run_command" in tools
        assert captured["mission_config"].kind == "earn"
