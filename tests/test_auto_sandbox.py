"""Tests unitaires pour AutoSandboxManager et l'isolation sandbox automatique en mode GUI."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from jarvis_core.api.server import JarvisCoreState, create_app
from jarvis_core.sandbox_runner import (
    AutoSandboxManager,
    get_active_sandbox_manager,
    set_active_sandbox_manager,
)
from jarvis_core.tools.autonomy import scoped_goal_autonomy
from jarvis_core.tools.standard import RunCommandArgs, StandardToolkit
from jarvis_shared.rest_models import GoalAutonomyScope


def _cp(cmd: list[str], rc: int = 0, stdout: str = "", stderr: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args=cmd, returncode=rc, stdout=stdout, stderr=stderr)


@pytest.mark.asyncio
async def test_auto_sandbox_starts_container_and_stops_cleanly(tmp_path: Path) -> None:
    calls: list[list[str]] = []
    project_root = tmp_path / "proj"
    project_root.mkdir()
    (project_root / "Dockerfile.sandbox").write_text("FROM python:3.12-slim\n", encoding="utf-8")

    def _fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(list(cmd))
        if cmd[:2] == ["docker", "info"]:
            return _cp(cmd, 0, "27.0.0\n")
        if cmd[:3] == ["docker", "image", "inspect"]:
            return _cp(cmd, 0, "[]")
        if cmd[:2] == ["docker", "run"]:
            return _cp(cmd, 0, "cid_gui_sandbox_1\n")
        if cmd[:3] == ["docker", "rm", "-f"]:
            return _cp(cmd, 0, "")
        return _cp(cmd, 1, "", f"unexpected: {cmd}")

    async def _fake_health(url: str) -> bool:
        return url == "http://127.0.0.1:49152"

    mgr = AutoSandboxManager(
        missions_root=tmp_path / "missions",
        project_root=project_root,
        container_name="test-gui-sbx",
        run_cmd=_fake_run,
        health_check=_fake_health,
        find_free_port=lambda: 49152,
    )
    res = await mgr.ensure_started(background_build=False)
    assert res["status"] == "ready"
    assert res["sandbox_ready"] is True
    assert res["sandbox_url"] == "http://127.0.0.1:49152"

    run_cmds = [c for c in calls if c[:2] == ["docker", "run"]]
    assert len(run_cmds) == 1
    flat = " ".join(run_cmds[0])
    assert "127.0.0.1:49152:8766" in flat
    assert "browser_profiles" not in flat
    assert ".env" not in flat
    assert "jarvis.db" not in flat

    await mgr.stop()
    assert mgr.sandbox_url == ""
    assert any(c[:3] == ["docker", "rm", "-f"] for c in calls)


@pytest.mark.asyncio
async def test_auto_sandbox_builds_when_image_absent(tmp_path: Path) -> None:
    calls: list[list[str]] = []
    project_root = tmp_path / "proj"
    project_root.mkdir()
    (project_root / "Dockerfile.sandbox").write_text("FROM python:3.12-slim\n", encoding="utf-8")
    built = False

    def _fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        nonlocal built
        calls.append(list(cmd))
        if cmd[:2] == ["docker", "info"]:
            return _cp(cmd, 0, "27.0.0\n")
        if cmd[:3] == ["docker", "image", "inspect"]:
            return _cp(cmd, 0 if built else 1, "")
        if cmd[:2] == ["docker", "build"]:
            built = True
            return _cp(cmd, 0, "Successfully built\n")
        if cmd[:2] == ["docker", "run"]:
            return _cp(cmd, 0, "cid_built_1\n")
        if cmd[:3] == ["docker", "rm", "-f"]:
            return _cp(cmd, 0, "")
        return _cp(cmd, 1, "")

    mgr = AutoSandboxManager(
        missions_root=tmp_path / "missions",
        project_root=project_root,
        container_name="test-build-sbx",
        run_cmd=_fake_run,
        health_check=lambda _u: _async_true(),
        find_free_port=lambda: 49153,
    )
    res = await mgr.ensure_started(background_build=False)
    assert built is True
    assert res["status"] == "ready"
    assert any(c[:2] == ["docker", "build"] for c in calls)
    await mgr.stop()


async def _async_true() -> bool:
    return True


@pytest.mark.asyncio
async def test_run_command_refuses_without_local_fallback_when_sandbox_unreachable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("JARVIS_SANDBOX_URL", raising=False)
    monkeypatch.delenv("JARVIS_SANDBOXED", raising=False)

    mgr = AutoSandboxManager(
        missions_root=tmp_path / "missions",
        project_root=tmp_path,
    )
    mgr.enforce_isolation = True
    mgr.status = "error"
    mgr.sandbox_url = ""
    prev = get_active_sandbox_manager()
    set_active_sandbox_manager(mgr)
    try:
        toolkit = StandardToolkit()
        mission_wd = (tmp_path / "missions" / "goal_no_fb").resolve()
        scope = GoalAutonomyScope(extra_auto_approve_tools=["run_command"])
        with scoped_goal_autonomy(scope, goal_id="goal_no_fb", mission_workdir=mission_wd):
            res = await toolkit.run_command(RunCommandArgs(command="echo should_never_run"))
        assert res["ok"] is False
        assert res.get("sandbox_error") is True
        assert "aucun fallback" in res["error"].lower()
    finally:
        set_active_sandbox_manager(prev)


def test_api_sandbox_status_and_rebuild_endpoints(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("JARVIS_API_TOKEN", "sbx-api-tok")
    state = JarvisCoreState(
        data_dir=tmp_path / "data",
        config_dir=Path("config"),
        legacy_profile_path=tmp_path / "missing.json",
    )
    app = create_app(state)
    with TestClient(app) as client:
        rt = app.state.core.ensure_runtime()
        fake_mgr = MagicMock()
        fake_mgr.status_dict.return_value = {
            "status": "ready",
            "sandbox_ready": True,
            "sandbox_url": "http://127.0.0.1:49200",
            "image": "jarvis-mission-sandbox:2.0.0",
            "container_name": "gui-sbx",
            "detail": "OK",
        }

        async def _fake_rebuild(background: bool = True) -> dict[str, Any]:
            return {
                "status": "building",
                "sandbox_ready": False,
                "sandbox_url": "",
                "image": "jarvis-mission-sandbox:2.0.0",
                "container_name": "gui-sbx",
                "detail": "Rebuild...",
            }

        fake_mgr.rebuild = _fake_rebuild
        rt.sandbox_manager = fake_mgr

        r1 = client.get("/api/sandbox/status", headers={"Authorization": "Bearer sbx-api-tok"})
        assert r1.status_code == 200
        assert r1.json()["status"] == "ready"
        assert r1.json()["sandbox_ready"] is True

        r2 = client.post("/api/sandbox/rebuild", headers={"Authorization": "Bearer sbx-api-tok"})
        assert r2.status_code == 200
        assert r2.json()["status"] == "building"
