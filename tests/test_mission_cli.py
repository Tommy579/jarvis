"""Tests unitaires de la CLI d'automatisation Mission Sandbox (init-sandbox, preflight, launch)."""

from __future__ import annotations

import json
import stat
import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import yaml
from jarvis_core.mission_cli import (
    run_init_sandbox,
    run_launch,
    run_preflight,
)
from jarvis_core.security import SecretStore, hash_api_token
from jarvis_core.tools.registry import ToolRegistry
from jarvis_core.tools.standard import StandardToolkit


def _cp(
    cmd: list[str], rc: int = 0, stdout: str = "", stderr: str = ""
) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args=cmd, returncode=rc, stdout=stdout, stderr=stderr)


def test_init_sandbox_generates_token_and_hash_idempotently(tmp_path: Path, capsys) -> None:
    token_path = tmp_path / "cfg" / "mission_client_token"
    env_file = tmp_path / ".env.mission"
    store = SecretStore(service_name="test-mission-cli", credentials_dir=tmp_path / "creds")

    rc1 = run_init_sandbox(
        project_root=tmp_path,
        token_path=token_path,
        env_file=env_file,
        skip_docker_check=True,
        secret_store=store,
    )
    assert rc1 == 0
    assert token_path.is_file()
    assert env_file.is_file()

    token = token_path.read_text(encoding="utf-8").strip()
    assert len(token) == 64
    assert stat.S_IMODE(token_path.stat().st_mode) == 0o600
    assert stat.S_IMODE(env_file.stat().st_mode) == 0o600

    env_text = env_file.read_text(encoding="utf-8")
    assert f"JARVIS_API_TOKEN_HASH={hash_api_token(token)}" in env_text
    assert "JARVIS_API_TOKEN=" not in env_text

    out1 = capsys.readouterr().out
    assert token not in out1
    assert "Prerequis Oracle live incomplets" in out1

    # Idempotence : le 2e appel conserve exactement le meme jeton
    rc2 = run_init_sandbox(
        project_root=tmp_path,
        token_path=token_path,
        env_file=env_file,
        skip_docker_check=True,
        secret_store=store,
    )
    assert rc2 == 0
    assert token_path.read_text(encoding="utf-8").strip() == token


def test_init_sandbox_fails_cleanly_when_docker_missing(tmp_path: Path, capsys) -> None:
    def _missing_docker(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        raise FileNotFoundError("docker")

    rc = run_init_sandbox(
        project_root=tmp_path,
        token_path=tmp_path / "tok",
        env_file=tmp_path / ".env.mission",
        run_fn=_missing_docker,
    )
    assert rc == 1
    assert "docker" in capsys.readouterr().out.lower()


def _make_preflight_mocks(
    *,
    leaked_env: str = "",
    net_isolated: bool = True,
    mount_type: str = "volume",
    vault_keys: list[dict[str, str]] | None = None,
    core_status: str = "running",
) -> tuple[Any, Any]:
    def _fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        joined = " ".join(cmd)
        if cmd[:2] == ["docker", "--version"]:
            return _cp(cmd, 0, "Docker version 27.0.0\n")
        if cmd[:3] == ["docker", "compose", "version"]:
            return _cp(cmd, 0, "Docker Compose version v2.29.0\n")
        if cmd[:2] == ["docker", "info"]:
            return _cp(cmd, 0, "27.0.0\n")
        if "up" in cmd and "--build" in cmd:
            return _cp(cmd, 0, "")
        if "down" in cmd:
            return _cp(cmd, 0, "")
        if "ps" in cmd and "-q" in cmd:
            if cmd[-1] == "jarvis-mission":
                return _cp(cmd, 0, "cid_jarvis_mission\n")
            if cmd[-1] == "mission-sandbox":
                return _cp(cmd, 0, "cid_mission_sandbox\n")
            return _cp(cmd, 0, "")
        if "logs" in cmd:
            return _cp(cmd, 0, "ModuleNotFoundError: No module named 'jarvis_core'\n")
        if "jarvis-mission" in cmd and "execute_in_sandbox" in joined:
            return _cp(
                cmd,
                0,
                json.dumps(
                    {
                        "ok": True,
                        "sandboxed": True,
                        "stdout": "1000\n/data/missions/preflight\n",
                        "cwd": "/data/missions/preflight",
                    }
                ),
            )
        if "mission-sandbox" in cmd and cmd[-1] == "env":
            base_env = (
                "PATH=/usr/local/bin:/usr/bin:/bin\n"
                "HOME=/home/sandbox\n"
                "GPG_KEY=7169605F62C751356D054A26A821E680E5FA6305\n"
            )
            return _cp(cmd, 0, base_env + leaked_env)
        if "mission-sandbox" in cmd and "ISOLATED" in joined:
            if net_isolated:
                return _cp(cmd, 0, "ISOLATED\n")
            return _cp(cmd, 2, "REACHABLE:http://jarvis-core:8765/api/health\n")
        if cmd[:2] == ["docker", "inspect"]:
            if "{{.State.Status}}" in cmd:
                return _cp(cmd, 0, f"{core_status}\n")
            assert cmd[-1] == "cid_mission_sandbox"
            return _cp(
                cmd,
                0,
                json.dumps(
                    [
                        {
                            "Type": mount_type,
                            "Destination": "/data/missions",
                            "Name": "jarvis_missions_data",
                        }
                    ]
                ),
            )
        return _cp(cmd, 1, "", f"unexpected cmd: {cmd}")

    def _fake_get(url: str, **kwargs: Any) -> MagicMock:
        resp = MagicMock()
        headers = kwargs.get("headers") or {}
        if url.endswith("/api/health"):
            resp.status_code = 200
            return resp
        if url.endswith("/api/goals"):
            resp.status_code = 200 if headers.get("Authorization") == "Bearer tok_123" else 401
            return resp
        if url.endswith("/api/vault/secrets"):
            resp.status_code = 200
            resp.json.return_value = vault_keys or []
            return resp
        resp.status_code = 404
        return resp

    return _fake_run, _fake_get


def test_preflight_all_checks_pass_and_teardown(tmp_path: Path) -> None:
    token_path = tmp_path / "tok"
    token_path.write_text("tok_123\n", encoding="utf-8")
    env_file = tmp_path / ".env.mission"
    env_file.write_text(
        f"JARVIS_API_TOKEN_HASH={hash_api_token('tok_123')}\nJARVIS_MISSION_SELF_EMAILS=tom@exemple.fr\n",
        encoding="utf-8",
    )
    compose_file = tmp_path / "docker-compose.mission.yml"
    compose_file.write_text("services: {}\n", encoding="utf-8")

    fake_run, fake_get = _make_preflight_mocks(
        vault_keys=[{"key": "stripe_api_key"}],
    )
    calls: list[list[str]] = []

    def _spy_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        return fake_run(cmd, **kwargs)

    store = SecretStore(service_name="test-mission-cli-pass", credentials_dir=tmp_path / "creds")
    report = run_preflight(
        project_root=tmp_path,
        compose_file=compose_file,
        env_file=env_file,
        token_path=token_path,
        teardown=True,
        run_fn=_spy_run,
        http_get=fake_get,
        secret_store=store,
    )
    assert report.passed is True
    assert report.oracle_live_ready is True
    assert all(c.status == "PASS" for c in report.checks)
    assert any("down" in c for c in calls)


def test_preflight_detects_secret_leak_network_breach_and_tmpfs(tmp_path: Path) -> None:
    token_path = tmp_path / "tok"
    token_path.write_text("tok_123\n", encoding="utf-8")
    env_file = tmp_path / ".env.mission"
    env_file.write_text(f"JARVIS_API_TOKEN_HASH={hash_api_token('tok_123')}\n", encoding="utf-8")
    compose_file = tmp_path / "docker-compose.mission.yml"
    compose_file.write_text("services: {}\n", encoding="utf-8")

    fake_run, fake_get = _make_preflight_mocks(
        leaked_env="STRIPE_API_KEY=sk_live_oops\n",
        net_isolated=False,
        mount_type="tmpfs",
    )
    store = SecretStore(service_name="test-mission-cli-fail", credentials_dir=tmp_path / "creds")
    report = run_preflight(
        project_root=tmp_path,
        compose_file=compose_file,
        env_file=env_file,
        token_path=token_path,
        run_fn=fake_run,
        http_get=fake_get,
        secret_store=store,
    )
    assert report.passed is False
    by_name = {c.name: c for c in report.checks}
    assert by_name["zero_secrets"].status == "FAIL"
    assert by_name["network_isolation"].status == "FAIL"
    assert by_name["volume_persistence"].status == "FAIL"
    assert by_name["oracle_live"].status == "WARN"


def test_launch_refuses_when_oracle_not_ready_and_succeeds_when_ready(
    tmp_path: Path, capsys
) -> None:
    token_path = tmp_path / "tok"
    token_path.write_text("tok_123\n", encoding="utf-8")
    env_file = tmp_path / ".env.mission"
    env_file.write_text(
        f"JARVIS_API_TOKEN_HASH={hash_api_token('tok_123')}\nJARVIS_MISSION_SELF_EMAILS=tom@exemple.fr\n",
        encoding="utf-8",
    )
    compose_file = tmp_path / "docker-compose.mission.yml"
    compose_file.write_text("services: {}\n", encoding="utf-8")
    strat_file = tmp_path / "strategy.txt"
    strat_file.write_text("Bounty GitHub sobre sans spam.", encoding="utf-8")

    store = SecretStore(service_name="test-mission-cli-launch", credentials_dir=tmp_path / "creds")
    fake_run_warn, fake_get_warn = _make_preflight_mocks(vault_keys=[])
    rc_refused = run_launch(
        project_root=tmp_path,
        strategy_file=strat_file,
        compose_file=compose_file,
        env_file=env_file,
        token_path=token_path,
        run_fn=fake_run_warn,
        http_get=fake_get_warn,
        secret_store=store,
    )
    assert rc_refused == 1
    assert "refuse" in capsys.readouterr().out.lower()

    fake_run_ok, fake_get_ok = _make_preflight_mocks(vault_keys=[{"key": "stripe_api_key"}])
    posted: dict[str, Any] = {}

    def _fake_post(url: str, **kwargs: Any) -> MagicMock:
        posted["url"] = url
        posted["json"] = kwargs.get("json")
        posted["headers"] = kwargs.get("headers")
        resp = MagicMock()
        resp.raise_for_status = MagicMock()
        resp.json.return_value = {"id": "goal_mission_1", "status": "running"}
        return resp

    rc_ok = run_launch(
        project_root=tmp_path,
        strategy_file=strat_file,
        compose_file=compose_file,
        env_file=env_file,
        token_path=token_path,
        run_fn=fake_run_ok,
        http_get=fake_get_ok,
        http_post=_fake_post,
        secret_store=store,
    )
    assert rc_ok == 0
    assert posted["url"] == "http://127.0.0.1:8765/api/missions/earn"
    assert posted["headers"] == {"Authorization": "Bearer tok_123"}
    assert posted["json"]["max_spend_eur"] == 0.0
    assert posted["json"]["stop_loss_usd"] == 5.0
    assert posted["json"]["target_eur"] == 1.0
    assert posted["json"]["extra_instructions"] == "Bounty GitHub sobre sans spam."
    out = capsys.readouterr().out
    assert "goal_mission_1" in out
    assert "tok_123" not in out


def test_preflight_fails_health_when_container_not_running_despite_http_200(
    tmp_path: Path,
) -> None:
    token_path = tmp_path / "tok"
    token_path.write_text("tok_123\n", encoding="utf-8")
    env_file = tmp_path / ".env.mission"
    env_file.write_text(f"JARVIS_API_TOKEN_HASH={hash_api_token('tok_123')}\n", encoding="utf-8")
    compose_file = tmp_path / "docker-compose.mission.yml"
    compose_file.write_text("services: {}\n", encoding="utf-8")

    fake_run, fake_get = _make_preflight_mocks(core_status="exited")
    store = SecretStore(service_name="test-mission-cli-exited", credentials_dir=tmp_path / "creds")
    report = run_preflight(
        project_root=tmp_path,
        compose_file=compose_file,
        env_file=env_file,
        token_path=token_path,
        run_fn=fake_run,
        http_get=fake_get,
        secret_store=store,
    )
    assert report.passed is False
    assert report.checks[0].name == "health"
    assert report.checks[0].status == "FAIL"


def test_mission_cli_commands_not_exposed_in_agent_toolkit() -> None:
    registry = ToolRegistry()
    StandardToolkit().register_all(registry)
    tool_names = set(registry._tools.keys())
    for forbidden in ("init_sandbox", "init-sandbox", "preflight", "mission_launch"):
        assert forbidden not in tool_names


def test_mission_compose_uses_named_data_volume() -> None:
    compose_path = Path(__file__).resolve().parents[1] / "docker-compose.mission.yml"
    cfg = yaml.safe_load(compose_path.read_text(encoding="utf-8"))
    volumes = cfg["services"]["jarvis-mission"]["volumes"]
    assert "jarvis_mission_data:/data" in volumes
    assert "jarvis_mission_data" in cfg["volumes"]
    assert all(
        "${HOME}" not in str(v) and "JARVIS_MISSION_DATA_HOST" not in str(v) for v in volumes
    )
