"""Doublures partagées des tests du studio TikTok : aucun Claude, Gemini ni ffmpeg."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

from jarvis_core.memory.schema import MemoryDatabase
from jarvis_core.tiktok_studio.claude_runner import ClaudeResult, ClaudeSessionLost
from jarvis_core.tiktok_studio.manager import TikTokStudioManager
from jarvis_core.tiktok_studio.review import ReviewVerdict
from jarvis_core.tiktok_studio.store import TikTokStudioStore
from jarvis_core.tiktok_studio.video_checks import TechnicalReport
from jarvis_shared.rest_models import TikTokDefect

GRAVE = TikTokDefect(timestamp="0:12", severity="grave", description="Texture rose")


class FakeRunner:
    """Écrit une vidéo à chaque appel ; `gate` fermé = création en cours."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.gate = asyncio.Event()
        self.gate.set()
        self.error: Exception | None = None
        self.lost_sessions: set[str] = set()
        self.running = self.max_running = 0

    async def run(self, **kwargs: Any) -> ClaudeResult:
        self.calls.append(kwargs)
        self.running += 1
        self.max_running = max(self.max_running, self.running)
        try:
            await self.gate.wait()
            if self.error:
                raise self.error
            if kwargs["resume"] and kwargs["session_id"] in self.lost_sessions:
                raise ClaudeSessionLost("session inconnue")
            video = kwargs["project"].path / "final.mp4"
            video.write_text(f"video {len(self.calls)}", encoding="utf-8")
            return ClaudeResult(video, "Légende #a", "Et toi ?")
        finally:
            self.running -= 1


class FakeReviewer:
    def __init__(self) -> None:
        self.answers: list[Any] = []
        self.seen: list[str] = []

    async def review(self, video: Path, project: Any, report: Any) -> ReviewVerdict:
        self.seen.append(video.read_text(encoding="utf-8"))
        answer = self.answers.pop(0) if self.answers else []
        if isinstance(answer, Exception):
            raise answer
        return ReviewVerdict(not answer, answer, "gemini-4-neon")


class Studio:
    def __init__(self, tmp_path: Path) -> None:
        self.root = tmp_path / "projets"
        for name in ("a", "b"):
            (self.root / name).mkdir(parents=True, exist_ok=True)
            (self.root / name / "CLAUDE.md").write_text("x", encoding="utf-8")
        self.data_dir = tmp_path / "data"
        self.store = TikTokStudioStore(MemoryDatabase(tmp_path / "j.db"))
        self.runner, self.reviewer = FakeRunner(), FakeReviewer()
        self.report = TechnicalReport(duration_s=60)
        self.emergency = False
        self.notified: list[tuple[str, dict[str, Any]]] = []
        self.manager = self.new_manager()

    def new_manager(self) -> TikTokStudioManager:
        async def checker(path: Path, project: Any) -> TechnicalReport:
            return self.report

        return TikTokStudioManager(
            store=self.store,
            root=self.root,
            data_dir=self.data_dir,
            runner=self.runner,
            reviewer=self.reviewer,
            checker=checker,
            notify=lambda message, **kw: self.notified.append((message, kw)),
            is_emergency_stopped=lambda: self.emergency,
        )

    @property
    def ready(self) -> list[str]:
        return sorted(p.name for p in (self.data_dir / "tiktok" / "pretes").glob("*"))

    async def until(self, run_id: str, *statuses: str):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            run = self.store.get_run(run_id)
            if run and run.status in statuses:
                return run
            await asyncio.sleep(0.005)
        raise AssertionError(f"statut {self.store.get_run(run_id)} au lieu de {statuses}")
