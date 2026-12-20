"""API et outils d'agent du studio TikTok ; la publication TikTok n'existe plus."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from jarvis_core.api.server import JarvisCoreState, create_app
from jarvis_core.security import hash_api_token
from jarvis_core.tools.registry import _name_in_selection, select_tool_names
from jarvis_shared.models import RiskLevel
from jarvis_shared.rest_models import TikTokDefect, TikTokSchedule

from tests.tiktok_studio_fakes import GRAVE, FakeReviewer, FakeRunner


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    root = tmp_path / "projets"
    for name in ("blocky studio", "b"):
        (root / name).mkdir(parents=True)
        (root / name / "CLAUDE.md").write_text("x", encoding="utf-8")
    monkeypatch.setenv("JARVIS_TIKTOK_PROJECTS_DIR", str(root))
    monkeypatch.setenv("JARVIS_ALLOW_INSECURE", "1")
    state = JarvisCoreState(data_dir=tmp_path / "data")
    with TestClient(create_app(state)) as client:
        studio = state.runtime.tiktok_studio
        studio.runner, studio.reviewer = FakeRunner(), FakeReviewer()

        async def checker(path: Path, project: Any) -> Any:
            from jarvis_core.tiktok_studio.video_checks import TechnicalReport

            return TechnicalReport()

        studio.checker = checker
        yield {"client": client, "studio": studio, "registry": state.runtime.tool_registry}


def wait_status(env: dict[str, Any], status: str) -> dict[str, Any]:
    import time

    for _ in range(300):
        runs = env["client"].get("/api/tiktok/projects").json()[1]["recent_runs"]
        if runs and runs[0]["status"] == status:
            return runs[0]
        time.sleep(0.01)
    raise AssertionError(runs)


URL = "/api/tiktok/projects/blocky%20studio"


def test_create_watch_and_download(env: dict[str, Any]) -> None:
    client = env["client"]
    assert [p["id"] for p in client.get("/api/tiktok/projects").json()] == ["b", "blocky studio"]
    created = client.post(f"{URL}/runs")
    assert created.status_code == 200 and created.json()["trigger"] == "manual"
    run = wait_status(env, "ready")
    video = client.get(f"/api/tiktok/runs/{run['id']}/video")
    assert (video.status_code, video.content) == (200, b"video 1")
    assert video.headers["content-type"] == "video/mp4"


def test_errors_are_readable(env: dict[str, Any]) -> None:
    client = env["client"]
    assert client.post("/api/tiktok/projects/inconnu/runs").status_code == 404
    env["studio"].runner.gate.clear()
    client.post(f"{URL}/runs")
    second = client.post(f"{URL}/runs")
    assert second.status_code == 409 and "déjà en cours" in second.json()["detail"]
    run = client.get("/api/tiktok/projects").json()[1]["active_run"]
    assert client.get(f"/api/tiktok/runs/{run['id']}/video").status_code == 404
    assert client.post(f"/api/tiktok/runs/{run['id']}/exploser").status_code == 422
    assert client.post(f"/api/tiktok/runs/{run['id']}/stop").json()["status"] == "stopped"


def test_accept_refused_video(env: dict[str, Any]) -> None:
    env["studio"].reviewer.answers = [[GRAVE]] * 3
    env["client"].post(f"{URL}/runs")
    run = wait_status(env, "refused")
    assert TikTokDefect(**run["defects"][0]) == GRAVE
    assert env["client"].get(f"/api/tiktok/runs/{run['id']}/video").content == b"video 3"
    accepted = env["client"].post(f"/api/tiktok/runs/{run['id']}/accept").json()
    assert (accepted["status"], accepted["forced"]) == ("ready", True)


def test_schedule_and_catchup(env: dict[str, Any]) -> None:
    client, studio = env["client"], env["studio"]
    body = {"enabled": True, "time": "07:30", "days": [4, 0]}
    saved = client.put(f"{URL}/schedule", json=body).json()
    assert (saved["time"], saved["days"], saved["pending_catchup"]) == ("07:30", [0, 4], None)
    for wrong in ({"time": "26:00"}, {"days": []}):
        assert client.put(f"{URL}/schedule", json=body | wrong).status_code == 422
    assert client.post(f"{URL}/catchup", json={"accept": True}).status_code == 409
    due = "2026-12-21T06:30:00+00:00"
    for accept, runs in ((False, 0), (True, 1)):
        studio.store.save_schedule(
            "blocky studio", TikTokSchedule(enabled=True, handled_until=due, pending_catchup=due)
        )
        project = client.post(f"{URL}/catchup", json={"accept": accept}).json()
        assert project["schedule"]["pending_catchup"] is None
        assert len(project["recent_runs"]) == runs


def test_video_outside_data_folder_is_refused(env: dict[str, Any], tmp_path: Path) -> None:
    secret = tmp_path / "secret.mp4"
    secret.write_text("secret", encoding="utf-8")
    env["client"].post(f"{URL}/runs")
    run = env["studio"].get_run(wait_status(env, "ready")["id"])
    run.delivered_path = str(secret)
    env["studio"].store.save_run(run)
    assert env["client"].get(f"/api/tiktok/runs/{run.id}/video").status_code == 404


def test_routes_require_auth(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("JARVIS_ALLOW_INSECURE", raising=False)
    monkeypatch.setenv("JARVIS_API_TOKEN_HASH", hash_api_token("jeton-de-test"))
    client = TestClient(create_app(JarvisCoreState(data_dir=tmp_path)))
    assert client.get("/api/tiktok/projects").status_code == 401
    assert client.post("/api/tiktok/projects/a/runs").status_code == 401
    assert client.get("/api/tiktok/runs/x/video").status_code == 401


async def test_agent_tools(env: dict[str, Any]) -> None:
    registry = env["registry"]
    assert registry.get("tiktok_list_projects").risk == RiskLevel.READ_ONLY
    create = registry.get("tiktok_create_next_video")
    assert create.risk == RiskLevel.SENSITIVE
    assert registry.get("tiktok_stop_video").risk == RiskLevel.REVERSIBLE_WRITE
    listing = await registry.get("tiktok_list_projects").handler(
        registry.get("tiktok_list_projects").args_model()
    )
    assert [p["project_id"] for p in listing["projects"]] == ["b", "blocky studio"]
    unknown = await create.handler(create.args_model(project_id="inconnu"))
    assert unknown == {"ok": False, "error": "Projet TikTok introuvable."}
    for phrase in ("crée la prochaine vidéo", "où en est blocky ?"):
        assert _name_in_selection("tiktok_create_next_video", select_tool_names(phrase))


def test_publishing_is_gone(env: dict[str, Any]) -> None:
    for name in ("tiktok_creator_info", "tiktok_prepare_post", "tiktok_publish_status"):
        assert env["registry"].get(name) is None
    assert env["client"].post("/api/tiktok/publish", json={}).status_code in (404, 405)
    assert env["client"].post("/api/tiktok/disconnect").status_code in (404, 405)
    # L'intégration de Config reste : le Venture Studio y lit ses statistiques.
    names = [i["id"] for i in env["client"].get("/api/integrations").json()]
    assert "tiktok" in names
