"""Tests unitaires pour les profils navigateur persistants et leur isolation."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
import yaml
from jarvis_core.tools.autonomy import scoped_goal_autonomy
from jarvis_core.tools.browser import (
    BrowserLaunchArgs,
    BrowserToolkit,
    resolve_browser_profile_dir,
    validate_profile_name,
    validate_upload_path,
)
from jarvis_shared.rest_models import GoalAutonomyScope
from pydantic import ValidationError


@pytest.mark.parametrize(
    "bad_name",
    [
        "",
        "../etc",
        "..",
        ".",
        "a/b",
        "a\\b",
        "my profile",
        "foo@bar",
        "foo;id",
        "default\n",
        "x" * 41,
    ],
)
def test_browser_profile_name_rejects_traversal_spaces_and_special_chars(bad_name: str) -> None:
    with pytest.raises(ValueError):
        validate_profile_name(bad_name)
    with pytest.raises(ValidationError):
        BrowserLaunchArgs(profile_name=bad_name)
    with pytest.raises(ValueError):
        BrowserToolkit(profile_name=bad_name)


@pytest.mark.parametrize("good_name", ["default", "stripe_prod", "mission-1", "a" * 40])
def test_browser_profile_name_accepts_valid_identifiers(good_name: str) -> None:
    assert validate_profile_name(good_name) == good_name
    args = BrowserLaunchArgs(profile_name=good_name)
    assert args.profile_name == good_name


@pytest.mark.asyncio
async def test_browser_profile_path_persists_across_reinitializations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    profiles_root = (tmp_path / "persistent_profiles").resolve()
    monkeypatch.setenv("JARVIS_BROWSER_PROFILES_DIR", str(profiles_root))

    tk1 = BrowserToolkit(cdp_url="http://127.0.0.1:9222", profile_name="stripe_prod")
    dir1 = tk1.get_profile_dir(create=True)
    assert dir1 == (profiles_root / "stripe_prod").resolve()
    cookie_marker = dir1 / "Default" / "Cookies"
    cookie_marker.parent.mkdir(parents=True, exist_ok=True)
    cookie_marker.write_text("session=persisted", encoding="utf-8")

    # Deuxieme initialisation independante : le meme chemin et les donnees persistent
    tk2 = BrowserToolkit(cdp_url="http://127.0.0.1:9222", profile_name="stripe_prod")
    dir2 = tk2.get_profile_dir(create=True)
    assert dir2 == dir1
    assert (dir2 / "Default" / "Cookies").read_text(encoding="utf-8") == "session=persisted"

    # Verification que browser_launch passe bien --user-data-dir=<dir2>
    launched_cmds: list[list[str]] = []

    def _fake_popen(cmd, **kwargs):
        launched_cmds.append(list(cmd))
        return type("Proc", (), {"poll": lambda self: None})()

    fake_tab = {
        "id": "t1",
        "type": "page",
        "title": "Stripe",
        "url": "https://dashboard.stripe.com",
        "webSocketDebuggerUrl": "ws://127.0.0.1:9222/devtools/page/t1",
    }
    with (
        patch.object(tk2, "_fetch_tabs", AsyncMock(side_effect=[RuntimeError("down"), [fake_tab]])),
        patch.object(tk2, "_find_browser_binary", return_value="/usr/bin/chromium"),
        patch("jarvis_core.tools.browser.subprocess.Popen", side_effect=_fake_popen),
    ):
        res = await tk2.browser_launch(BrowserLaunchArgs(headless=True, profile_name="stripe_prod"))

    assert res["ok"] is True
    assert res["profile_name"] == "stripe_prod"
    assert res["profile_dir"] == str(dir2)
    assert f"--user-data-dir={dir2}" in launched_cmds[0]


def test_browser_profile_default_uses_jarvis_data_dir_and_blocks_mission_workdir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = (tmp_path / "jarvis_data").resolve()
    monkeypatch.delenv("JARVIS_BROWSER_PROFILES_DIR", raising=False)
    monkeypatch.setenv("JARVIS_DATA_DIR", str(data_dir))

    resolved = resolve_browser_profile_dir("default", create=True)
    assert resolved == (data_dir / "browser_profiles" / "default").resolve()

    # Upload depuis browser_profiles interdit
    secret_cookie = resolved / "Cookies.txt"
    secret_cookie.write_text("cookie", encoding="utf-8")
    upload_path, err = validate_upload_path(str(secret_cookie))
    assert upload_path is None
    assert err is not None

    # Refus strict si JARVIS_BROWSER_PROFILES_DIR pointe dans le workdir d'une mission
    mission_wd = (tmp_path / "missions" / "goal_1").resolve()
    monkeypatch.setenv("JARVIS_BROWSER_PROFILES_DIR", str(mission_wd / "profiles"))
    with scoped_goal_autonomy(GoalAutonomyScope(), goal_id="goal_1", mission_workdir=mission_wd):
        with pytest.raises(ValueError, match="workdir"):
            resolve_browser_profile_dir("default", create=False)


def test_mission_compose_mounts_browser_profiles_only_on_core() -> None:
    compose_path = Path(__file__).resolve().parents[1] / "docker-compose.mission.yml"
    cfg = yaml.safe_load(compose_path.read_text(encoding="utf-8"))

    core_vols = cfg["services"]["jarvis-mission"]["volumes"]
    sandbox_vols = cfg["services"]["mission-sandbox"]["volumes"]

    assert "jarvis_browser_profiles:/data/browser_profiles" in core_vols
    assert "jarvis_browser_profiles" in cfg["volumes"]
    assert cfg["services"]["jarvis-mission"]["environment"]["JARVIS_BROWSER_PROFILES_DIR"] == (
        "/data/browser_profiles"
    )
    assert all("browser_profiles" not in str(v) for v in sandbox_vols)
