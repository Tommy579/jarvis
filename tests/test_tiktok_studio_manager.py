"""Enchaînement du studio TikTok : création, contrôle, correction, livraison."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from pathlib import Path

import pytest
from jarvis_core.tiktok_studio.claude_runner import CREATE_PROMPT, RESUME_PROMPT, ClaudeRunError
from jarvis_core.tiktok_studio.manager import StudioError
from jarvis_core.tiktok_studio.review import ReviewUnavailable
from jarvis_core.tiktok_studio.video_checks import TechnicalReport
from jarvis_core.tools.autonomy import AutonomyPolicy
from jarvis_shared.models import RiskLevel

from tests.tiktok_studio_fakes import GRAVE, Studio


@pytest.fixture
async def studio(tmp_path: Path):
    studio = Studio(tmp_path)
    yield studio
    await studio.manager.shutdown()


async def test_happy_path_delivers_copy_and_sidecar(studio: Studio) -> None:
    run = studio.manager.create_next("a")
    assert run.status == "queued"
    done = await studio.until(run.id, "ready")
    delivered = Path(done.delivered_path)
    assert delivered.read_text() == "video 1"
    assert delivered.name.startswith("a-") and delivered.parent.name == "pretes"
    sidecar = json.loads(delivered.with_suffix(".json").read_text(encoding="utf-8"))
    assert sidecar == {"caption": "Légende #a", "project": "a", "pinned_comment": "Et toi ?",
                       "run_id": run.id}  # fmt: skip
    assert (studio.root / "a" / "final.mp4").exists()
    call = studio.runner.calls[0]
    assert (call["prompt"], call["resume"]) == (CREATE_PROMPT, False)
    assert "prête" in studio.notified[-1][0]


async def test_correction_resumes_same_session_then_ready(studio: Studio) -> None:
    studio.reviewer.answers = [[GRAVE], []]
    done = await studio.until(studio.manager.create_next("a").id, "ready")
    first, second = studio.runner.calls
    assert done.corrections == 1
    assert second["resume"] is True
    assert first["session_id"] == second["session_id"]
    assert "Texture rose" in second["prompt"]
    assert second["not_before"] > first["not_before"]
    assert Path(done.delivered_path).read_text() == "video 2"
    assert done.defects == []


async def test_two_failed_corrections_refuse(studio: Studio) -> None:
    studio.reviewer.answers = [[GRAVE]] * 3
    done = await studio.until(studio.manager.create_next("a").id, "refused")
    assert len(studio.runner.calls) == len(studio.reviewer.seen) == 3
    assert (done.corrections, done.defects) == (2, [GRAVE])
    assert studio.ready == []
    assert "refusée" in studio.notified[-1][0]


async def test_technical_block_skips_gemini(studio: Studio) -> None:
    studio.report = TechnicalReport(blocking=["Aucun son dans la vidéo."])
    done = await studio.until(studio.manager.create_next("a").id, "refused")
    assert studio.reviewer.seen == []
    assert "Aucun son" in done.defects[0].description
    assert "Aucun son" in studio.runner.calls[1]["prompt"]


async def test_review_unavailable_then_retry_review(studio: Studio) -> None:
    studio.reviewer.answers = [ReviewUnavailable("Gemini absent")]
    run = studio.manager.create_next("a")
    await studio.until(run.id, "review_unavailable")
    assert studio.ready == []
    studio.manager.retry_review(run.id)
    await studio.until(run.id, "ready")
    assert len(studio.runner.calls) == 1


async def test_claude_failure_then_resume(studio: Studio) -> None:
    studio.runner.error = ClaudeRunError("limite atteinte")
    run = studio.manager.create_next("a")
    failed = await studio.until(run.id, "failed")
    assert failed.error == "limite atteinte"
    studio.runner.error = None
    studio.manager.resume(run.id)
    done = await studio.until(run.id, "ready")
    assert done.error is None
    call = studio.runner.calls[1]
    assert (call["prompt"], call["resume"]) == (RESUME_PROMPT, True)
    assert call["not_before"] == studio.runner.calls[0]["not_before"]


async def test_unexpected_error_is_failed_not_stuck(studio: Studio) -> None:
    studio.reviewer.answers = [OSError("disque plein")]
    await studio.until(studio.manager.create_next("a").id, "failed")
    await studio.until(studio.manager.create_next("a").id, "ready")


async def test_double_create_same_project_409(studio: Studio) -> None:
    studio.runner.gate.clear()
    studio.manager.create_next("a")
    with pytest.raises(StudioError) as caught:
        studio.manager.create_next("a")
    assert caught.value.code == 409


async def test_unknown_project_and_run_404(studio: Studio) -> None:
    for call in (
        lambda: studio.manager.create_next("inconnu"),
        lambda: studio.manager.resume("inconnu"),
    ):
        with pytest.raises(StudioError) as caught:
            call()
        assert caught.value.code == 404


async def test_two_projects_run_one_after_other(studio: Studio) -> None:
    studio.runner.gate.clear()
    first, second = studio.manager.create_next("a"), studio.manager.create_next("b")
    await studio.until(first.id, "creating")
    await asyncio.sleep(0.02)
    assert studio.store.get_run(second.id).status == "queued"
    studio.runner.gate.set()
    await studio.until(first.id, "ready")
    await studio.until(second.id, "ready")
    assert studio.runner.max_running == 1


async def test_stop_running_and_queued(studio: Studio) -> None:
    studio.runner.gate.clear()
    first, second = studio.manager.create_next("a"), studio.manager.create_next("b")
    await studio.until(first.id, "creating")
    assert (await studio.manager.stop(second.id)).status == "stopped"
    assert (await studio.manager.stop(first.id)).status == "stopped"
    assert len(studio.runner.calls) == 1 and studio.runner.running == 0
    with pytest.raises(StudioError):
        await studio.manager.stop(first.id)
    studio.runner.gate.set()
    await studio.until(studio.manager.create_next("a").id, "ready")


async def test_restart_marks_interrupted_and_never_restarts(studio: Studio) -> None:
    studio.runner.gate.clear()
    run, queued = studio.manager.create_next("a"), studio.manager.create_next("b")
    await studio.until(run.id, "creating")
    await studio.manager.shutdown()
    studio.runner.gate.set()
    studio.manager = studio.new_manager()
    studio.manager.recover_on_startup()
    await asyncio.sleep(0.02)
    assert studio.store.get_run(run.id).status == "interrupted"
    assert studio.store.get_run(queued.id).status == "interrupted"
    assert len(studio.runner.calls) == 1
    assert "interrompue" in studio.notified[-1][0]
    studio.manager.resume(run.id)
    await studio.until(run.id, "ready")
    studio.manager.resume(queued.id)
    await studio.until(queued.id, "ready")
    assert [c["prompt"] for c in studio.runner.calls[1:]] == [RESUME_PROMPT, CREATE_PROMPT]


async def test_accept_anyway_only_from_refused(studio: Studio) -> None:
    studio.reviewer.answers = [[GRAVE]] * 3
    refused = await studio.until(studio.manager.create_next("a").id, "refused")
    ready = await studio.until(studio.manager.create_next("a").id, "ready")
    with pytest.raises(StudioError):
        studio.manager.accept_anyway(ready.id)
    accepted = studio.manager.accept_anyway(refused.id)
    assert (accepted.status, accepted.forced) == ("ready", True)
    # La vidéo suivante a écrasé final.mp4 : c'est bien la vidéo refusée qui est livrée.
    assert Path(accepted.delivered_path).read_text() == "video 3"


async def test_emergency_stop_kills_and_blocks(studio: Studio) -> None:
    studio.runner.gate.clear()
    run = studio.manager.create_next("a")
    await studio.until(run.id, "creating")
    studio.emergency = True
    assert await studio.manager.emergency_stop() == 1
    assert studio.store.get_run(run.id).status == "stopped"
    with pytest.raises(StudioError):
        studio.manager.create_next("a")
    with pytest.raises(StudioError):
        studio.manager.resume(run.id)


async def test_list_projects(studio: Studio) -> None:
    studio.runner.gate.clear()
    run = studio.manager.create_next("a")
    a, b = studio.manager.list_projects()
    assert (a.id, a.active_run.id, a.recent_runs[0].id) == ("a", run.id, run.id)
    assert (b.active_run, b.recent_runs, b.schedule.enabled) == (None, [], False)


def test_emergency_stop_route_stops_creations(tmp_path: Path, monkeypatch) -> None:
    from fastapi.testclient import TestClient
    from jarvis_core.api.server import JarvisCoreState, create_app

    monkeypatch.setenv("JARVIS_ALLOW_INSECURE", "1")
    state = JarvisCoreState(data_dir=tmp_path)
    calls: list[str] = []

    async def emergency_stop() -> int:
        calls.append("stop")
        return 0

    with TestClient(create_app(state)) as client:
        monkeypatch.setattr(state.runtime.tiktok_studio, "emergency_stop", emergency_stop)
        assert client.post("/api/autonomy/emergency-stop").status_code == 200
    assert calls == ["stop"]


async def test_resume_never_accepts_the_video_of_a_newer_run(studio: Studio) -> None:
    """B a écrasé output/final.mp4 depuis l'arrêt de A : ce fichier n'est pas celui de A."""
    studio.runner.error = ClaudeRunError("limite atteinte")
    old = studio.manager.create_next("a")
    await studio.until(old.id, "failed")
    studio.runner.error = None
    newer = await studio.until(studio.manager.create_next("a").id, "ready")
    studio.manager.resume(old.id)
    await studio.until(old.id, "ready")
    finished = datetime.fromisoformat(newer.finished_at).timestamp()
    assert studio.runner.calls[-1]["not_before"] >= finished


async def test_resume_after_stopped_correction_rejects_the_refused_version(studio: Studio) -> None:
    studio.reviewer.answers = [[GRAVE]]
    run = studio.manager.create_next("a")
    await studio.until(run.id, "reviewing", "correcting")
    studio.runner.gate.clear()
    await studio.until(run.id, "correcting")
    while len(studio.runner.calls) < 2:
        await asyncio.sleep(0.005)
    correction_start = studio.runner.calls[1]["not_before"]
    await studio.manager.stop(run.id)
    studio.runner.gate.set()
    studio.manager.resume(run.id)
    await studio.until(run.id, "ready")
    assert studio.runner.calls[2]["not_before"] == pytest.approx(correction_start, abs=0.001)


@pytest.mark.parametrize("corrections", [0, 1])
async def test_lost_session_starts_a_new_one(studio: Studio, corrections: int) -> None:
    """Claude n'avait jamais enregistré sa session : « Reprendre » doit quand même marcher."""
    studio.runner.error = ClaudeRunError("introuvable")
    run = studio.manager.create_next("a")
    failed = await studio.until(run.id, "failed")
    failed.corrections, failed.defects = corrections, [GRAVE] * corrections
    studio.store.save_run(failed)
    studio.runner.error = None
    studio.runner.lost_sessions = {failed.session_id}
    studio.manager.resume(run.id)
    await studio.until(run.id, "ready")
    call = studio.runner.calls[-1]
    assert call["resume"] is False
    assert call["session_id"] != failed.session_id
    assert ("Texture rose" in call["prompt"]) if corrections else call["prompt"] == CREATE_PROMPT


def test_autonomous_agent_never_creates_without_approval() -> None:
    """Une création consomme des crédits : une mission de fond ne la lance jamais seule."""
    policy = AutonomyPolicy(mode="autonomous")
    assert not policy.should_auto_approve(
        "tiktok_create_next_video", RiskLevel.SENSITIVE, autonomous_run=True
    )
