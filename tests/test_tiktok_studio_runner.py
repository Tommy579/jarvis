"""Lancement de Claude Code par projet, avec un faux exécutable `claude`."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path

import psutil
import pytest
from jarvis_core.tiktok_studio.claude_runner import (
    ClaudeRunError,
    ClaudeRunner,
    ClaudeSessionLost,
    claude_env,
    correction_prompt,
    kill_run_processes,
)
from jarvis_core.tiktok_studio.projects import ProjectConfig
from jarvis_shared.rest_models import TikTokDefect


@pytest.fixture
def project(tmp_path: Path) -> ProjectConfig:
    folder = tmp_path / "blocky"
    folder.mkdir()
    return ProjectConfig(id="blocky", path=folder, name="Blocky")


def fake_claude(tmp_path: Path, body: str) -> str:
    script = tmp_path / "claude"
    script.write_text(
        f"#!{sys.executable}\nimport json, os, subprocess, sys, time\n"
        "def answer(path):\n"
        "    print(json.dumps({'is_error': False, 'structured_output': {'video_path': path,"
        " 'caption': 'Légende #a', 'pinned_comment': 'Et toi ?'}}))\n" + body,
        encoding="utf-8",
    )
    script.chmod(0o755)
    return str(script)


async def launch(executable: str, project: ProjectConfig, **overrides):
    timeout_s = overrides.pop("timeout_s", 20)
    options = {"run_id": f"t{time.time_ns()}", "session_id": "sid", "prompt": "Crée",
               "resume": False, "not_before": time.time()} | overrides  # fmt: skip
    return await ClaudeRunner(executable, timeout_s=timeout_s).run(project=project, **options)


async def test_returns_new_video_from_project_folder(
    tmp_path: Path, project: ProjectConfig
) -> None:
    exe = fake_claude(tmp_path, "open('final.mp4', 'w').write('v')\nanswer('final.mp4')\n")
    result = await launch(exe, project)
    assert result.video_path == project.path / "final.mp4"
    assert (result.caption, result.pinned_comment) == ("Légende #a", "Et toi ?")


async def test_old_video_is_rejected(tmp_path: Path, project: ProjectConfig) -> None:
    old = project.path / "final.mp4"
    old.write_text("ancienne", encoding="utf-8")
    os.utime(old, (time.time() - 3600,) * 2)
    with pytest.raises(ClaudeRunError, match="nouvelle"):
        await launch(fake_claude(tmp_path, f"answer({str(old)!r})\n"), project)


async def test_video_outside_project_rejected(tmp_path: Path, project: ProjectConfig) -> None:
    exe = fake_claude(
        tmp_path,
        "open('../dehors.mp4', 'w').write('v')\nos.symlink('../dehors.mp4', 'lien.mp4')\n"
        "answer(os.path.abspath('lien.mp4'))\n",
    )
    with pytest.raises(ClaudeRunError, match="dossier du projet"):
        await launch(exe, project)


@pytest.mark.parametrize(
    "body",
    [
        "sys.stderr.write('limite atteinte'); sys.exit(1)\n",
        "print('pas du json')\n",
        "print(json.dumps({'is_error': True, 'result': 'limite atteinte'}))\n",
        "print(json.dumps({'is_error': False, 'result': 'fini'}))\n",
        "answer('absente.mp4')\n",
    ],
)
async def test_failures_raise(tmp_path: Path, project: ProjectConfig, body: str) -> None:
    with pytest.raises(ClaudeRunError):
        await launch(fake_claude(tmp_path, body), project)


async def test_missing_executable_raises(project: ProjectConfig) -> None:
    with pytest.raises(ClaudeRunError, match="introuvable"):
        await launch("/nulle/part/claude", project)


async def test_command_flags(tmp_path: Path, project: ProjectConfig) -> None:
    body = (
        "json.dump([sys.argv, os.getcwd()], open('vu.json', 'w'))\n"
        "open('f.mp4', 'w').write('v')\nanswer('f.mp4')\n"
    )
    exe = fake_claude(tmp_path, body)
    await launch(exe, project)
    argv, cwd = json.loads((project.path / "vu.json").read_text(encoding="utf-8"))
    assert argv[argv.index("--session-id") + 1] == "sid"
    assert argv[argv.index("--permission-mode") + 1] == "bypassPermissions"
    assert "--no-session-persistence" not in argv
    assert cwd == str(project.path)
    await launch(exe, project, resume=True)
    argv, _ = json.loads((project.path / "vu.json").read_text(encoding="utf-8"))
    assert argv[argv.index("--resume") + 1] == "sid"
    assert "--session-id" not in argv


# L'enfant change de session, comme Blender lancé en arrière-plan par Claude.
_WITH_CHILD = (
    "child = subprocess.Popen(['sleep', '60'], start_new_session=True)\n"
    "open('pid', 'w').write(str(child.pid))\ntime.sleep(60)\n"
)


async def _child_pid(project: ProjectConfig) -> int:
    for _ in range(200):
        if (project.path / "pid").exists() and (text := (project.path / "pid").read_text()):
            return int(text)
        await asyncio.sleep(0.05)
    raise AssertionError("enfant non lancé")


def _alive(pid: int) -> bool:
    return psutil.pid_exists(pid) and psutil.Process(pid).status() != psutil.STATUS_ZOMBIE


async def _wait_dead(pid: int) -> None:
    for _ in range(100):
        if not _alive(pid):
            return
        await asyncio.sleep(0.05)
    raise AssertionError("processus encore vivant")


async def test_timeout_kills_everything(tmp_path: Path, project: ProjectConfig) -> None:
    with pytest.raises(ClaudeRunError, match="délai"):
        await launch(fake_claude(tmp_path, _WITH_CHILD), project, timeout_s=2)
    await _wait_dead(await _child_pid(project))


async def test_cancel_kills_child_in_other_session(tmp_path: Path, project: ProjectConfig) -> None:
    task = asyncio.create_task(launch(fake_claude(tmp_path, _WITH_CHILD), project))
    pid = await _child_pid(project)
    assert _alive(pid)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await _wait_dead(pid)


async def test_kill_spares_other_runs(tmp_path: Path, project: ProjectConfig) -> None:
    task = asyncio.create_task(launch(fake_claude(tmp_path, _WITH_CHILD), project, run_id="r1"))
    pid = await _child_pid(project)
    assert kill_run_processes("r") == 0
    assert _alive(pid)
    assert kill_run_processes("r1") >= 2
    with pytest.raises(ClaudeRunError):
        await task
    await _wait_dead(pid)


def test_env_has_no_jarvis_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    secrets = ("TELEGRAM_BOT_TOKEN", "GEMINI_API_KEY", "ANTHROPIC_API_KEY", "TIKTOK_ACCESS_TOKEN",
               "JARVIS_API_TOKEN", "CLAUDECODE")  # fmt: skip
    for key in secrets:
        monkeypatch.setenv(key, "secret")
    env = claude_env("r1")
    assert not set(secrets) & set(env)
    assert env["HOME"] == os.environ["HOME"]
    assert env["BASH_DEFAULT_TIMEOUT_MS"] == env["BASH_MAX_TIMEOUT_MS"] == "10800000"
    assert env["JARVIS_TIKTOK_RUN"] == "r1"


def test_correction_prompt_lists_defects() -> None:
    prompt = correction_prompt(
        [TikTokDefect(timestamp="0:12", severity="grave", description="Texture rose")]
    )
    assert "0:12" in prompt and "Texture rose" in prompt
    assert "même vidéo" in prompt and "voix" in prompt


async def test_unknown_session_has_its_own_error(tmp_path: Path, project: ProjectConfig) -> None:
    """Message réel de Claude Code pour une session qu'il ne connaît pas."""
    body = "sys.exit('No conversation found with session ID: sid')\n"
    with pytest.raises(ClaudeSessionLost):
        await launch(fake_claude(tmp_path, body), project, resume=True)
