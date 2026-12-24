"""Lecture des projets Venture Studio depuis la conversation."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from jarvis_core.agent.venture_studio import VentureStudioManager
from jarvis_core.memory.schema import MemoryDatabase
from jarvis_core.security import SecretStore
from jarvis_core.tools.ventures import VentureToolkit
from jarvis_core.vault import SecretVault


@pytest.mark.asyncio
async def test_list_ventures_reports_progress_blocker_and_code_folder(tmp_path: Path) -> None:
    code = tmp_path / "jarvis-projects" / "motionads-studio"
    code.mkdir(parents=True)
    db = MemoryDatabase(tmp_path / "v.db")
    store = SecretStore(service_name="jarvis-test-tool", credentials_dir=tmp_path / "creds")
    manager = VentureStudioManager(
        database=db, secret_vault=SecretVault(store, database=db), secret_store=store
    )
    goal = SimpleNamespace(
        id="goal_1",
        status="failed",
        progress_pct=75,
        current_phase="Deploiement",
        pause_reason="403 facturation",
        success_criteria=[f"Application deployee depuis {code} avec HTTPS"],
        goal="Mission",
    )
    manager.goal_manager = SimpleNamespace(get_goal=lambda _id: goal)
    manager.create_venture(name="MotionAds Studio", venture_type="micro_saas", goal_id="goal_1")
    toolkit = VentureToolkit(manager)

    found = await toolkit.list_ventures("motion ads")
    assert found["total"] == 1
    venture = found["ventures"][0]
    assert venture["goal"]["progress_pct"] == 75
    assert venture["goal"]["blocked_by"] == "403 facturation"
    assert venture["project_dir"] == str(code)

    other = await toolkit.list_ventures("inconnu")
    assert [v["name"] for v in other["ventures"]] == ["MotionAds Studio"]
    assert "inconnu" in other["note"]
