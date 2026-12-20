"""Orchestrateur TikTok : création, contrôle, correction et livraison, une vidéo à la fois."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import shutil
import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from jarvis_shared.rest_models import TikTokDefect, TikTokProject, TikTokRun, TikTokSchedule

from .claude_runner import (
    CREATE_PROMPT,
    RESUME_PROMPT,
    ClaudeResult,
    ClaudeRunError,
    ClaudeSessionLost,
    correction_prompt,
    kill_run_processes,
)
from .projects import ProjectConfig, discover_projects, get_project
from .review import ReviewUnavailable
from .schedule import DAY_NAMES, GRACE, latest_due
from .store import TikTokStudioStore
from .video_checks import check_video

logger = logging.getLogger(__name__)

MAX_CORRECTIONS = 2
ACTIVE_STATUSES = frozenset({"queued", "creating", "reviewing", "correcting"})


class StudioError(Exception):
    """Demande impossible, avec un message affichable et un code HTTP."""

    def __init__(self, message: str, code: int = 409) -> None:
        super().__init__(message)
        self.code = code


def _catchup_key(project_id: str) -> str:
    """Identifiant court : un nom de dossier peut dépasser la limite des boutons Telegram."""
    return hashlib.sha256(project_id.encode()).hexdigest()[:8]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class TikTokStudioManager:
    def __init__(
        self,
        *,
        store: TikTokStudioStore,
        root: Path,
        data_dir: Path,
        runner: Any,
        reviewer: Any,
        notify: Callable[..., None],
        is_emergency_stopped: Callable[[], bool],
        checker: Callable[..., Any] = check_video,
        timezone: str = "Europe/Paris",
    ) -> None:
        self.store = store
        self.root = root
        self.data_dir = Path(data_dir) / "tiktok"
        self.runner = runner
        self.reviewer = reviewer
        self.checker = checker
        self._tz = ZoneInfo(timezone)
        self._notify = notify
        self._is_emergency_stopped = is_emergency_stopped
        self._active: dict[str, TikTokRun] = {}
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._turn = asyncio.Lock()
        self._emergency_task: asyncio.Task[int] | None = None

    # --- Lecture ---

    def list_projects(self) -> list[TikTokProject]:
        active = {run.project_id: run for run in self._active.values()}
        return [
            TikTokProject(
                id=project.id,
                name=project.name,
                schedule=self.store.get_schedule(project.id),
                active_run=active.get(project.id),
                recent_runs=self.store.list_runs(project.id, limit=10),
            )
            for project in discover_projects(self.root)
        ]

    def get_run(self, run_id: str) -> TikTokRun:
        run = self._active.get(run_id) or self.store.get_run(run_id)
        if run is None:
            raise StudioError("Création introuvable.", 404)
        return run

    def get_project_state(self, project_id: str) -> TikTokProject:
        self._project(project_id)
        return next(p for p in self.list_projects() if p.id == project_id)

    def video_path(self, run_id: str) -> Path:
        """Fichier de la création, uniquement s'il est dans le dossier de données TikTok."""
        run = self.get_run(run_id)
        path = Path(run.delivered_path or run.source_path or "/").resolve()
        if not path.is_relative_to(self.data_dir.resolve()) or not path.is_file():
            raise StudioError("Vidéo introuvable.", 404)
        return path

    def _project(self, project_id: str) -> ProjectConfig:
        project = get_project(self.root, project_id)
        if project is None:
            raise StudioError("Projet TikTok introuvable.", 404)
        return project

    def _is_busy(self, project_id: str) -> bool:
        return any(run.project_id == project_id for run in self._active.values())

    # --- Ordres ---

    def create_next(self, project_id: str, trigger: str = "manual") -> TikTokRun:
        project = self._project(project_id)
        run = TikTokRun(
            id=uuid.uuid4().hex,
            project_id=project.id,
            status="queued",
            trigger=trigger,  # type: ignore[arg-type]
            session_id=str(uuid.uuid4()),
            created_at=_now(),
        )
        self._launch(project, run)
        # Lancer une vidéo répond aussi à la question d'une vidéo manquée.
        schedule = self.store.get_schedule(project.id)
        if schedule.pending_catchup:
            schedule.pending_catchup = None
            self.store.save_schedule(project.id, schedule)
        return run

    def resume(self, run_id: str) -> TikTokRun:
        return self._relaunch(run_id, {"interrupted", "stopped", "failed"})

    def retry_review(self, run_id: str) -> TikTokRun:
        return self._relaunch(run_id, {"review_unavailable"})

    def _relaunch(self, run_id: str, allowed: set[str]) -> TikTokRun:
        run = self.get_run(run_id)
        if run.status not in allowed:
            raise StudioError("Cette création ne peut pas être reprise.")
        project = self._project(run.project_id)
        run.error = run.finished_at = None
        self._launch(project, run)
        return run

    def _launch(self, project: ProjectConfig, run: TikTokRun) -> None:
        if self._is_emergency_stopped():
            raise StudioError("Arrêt d'urgence actif : aucune création possible.")
        if self._is_busy(project.id):
            raise StudioError(f"Une vidéo de {project.name} est déjà en cours.")
        run.status = "queued"
        self.store.save_run(run)
        self._active[run.id] = run
        self._tasks[run.id] = asyncio.create_task(self._work(project, run))

    def accept_anyway(self, run_id: str) -> TikTokRun:
        run = self.get_run(run_id)
        if run.status != "refused" or not run.source_path or not Path(run.source_path).is_file():
            raise StudioError("Seule une vidéo refusée peut être validée quand même.")
        run.forced = True
        self._deliver(run)
        return run

    async def stop(self, run_id: str) -> TikTokRun:
        run = self.get_run(run_id)
        if run.id not in self._active:
            raise StudioError("Cette création n'est pas en cours.")
        await self._cancel([run])
        self._finish(run, "stopped")
        return run

    async def emergency_stop(self) -> int:
        runs = list(self._active.values())
        await self._cancel(runs)
        for run in runs:
            self._finish(run, "stopped")
        return len(runs)

    async def shutdown(self) -> None:
        """Arrête tout ; le prochain démarrage signalera ces créations comme interrompues."""
        await self._cancel(list(self._active.values()))

    async def _cancel(self, runs: list[TikTokRun]) -> None:
        # Toutes annulées avant d'attendre : sinon la suivante prendrait le tour libéré.
        tasks = [self._tasks.pop(run.id) for run in runs if run.id in self._tasks]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        for run in runs:
            self._active.pop(run.id, None)

    def recover_on_startup(self) -> None:
        for run in self.store.list_runs(limit=500):
            if run.status in ACTIVE_STATUSES and run.id not in self._active:
                kill_run_processes(run.id)
                self._finish(run, "interrupted")
                self._tell(run, "a été interrompue. Tu peux la reprendre dans son panneau.")

    # --- Programmation ---

    def set_schedule(
        self,
        project_id: str,
        *,
        enabled: bool,
        time: str,
        days: list[int],
        now: datetime | None = None,
    ) -> TikTokSchedule:
        project = self._project(project_id)
        moment = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        # Une vidéo manquée attend toujours sa réponse, même si l'horaire change.
        pending = self.store.get_schedule(project.id).pending_catchup if enabled else None
        schedule = TikTokSchedule(
            enabled=enabled,
            time=time,
            days=days,
            handled_until=moment.isoformat(),
            pending_catchup=pending,
        )
        self.store.save_schedule(project.id, schedule)
        return schedule

    def tick(self, now: datetime | None = None) -> None:
        """Appelé régulièrement : lance les créations à l'heure, demande pour les manquées."""
        if self._is_emergency_stopped():
            if self._active and (self._emergency_task is None or self._emergency_task.done()):
                self._emergency_task = asyncio.create_task(self.emergency_stop())
            return
        moment = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        for project in discover_projects(self.root):
            schedule = self.store.get_schedule(project.id)
            due = latest_due(schedule, moment, self._tz)
            if due is None:
                continue
            schedule.handled_until = due.isoformat()
            if self._is_busy(project.id):
                self.store.save_schedule(project.id, schedule)
                self._notify(
                    f"Création programmée de {project.name} sautée : une vidéo est déjà en cours.",
                    dedup_key=f"tiktok:skip:{project.id}:{due.isoformat()}",
                )
            elif moment - due <= GRACE:
                schedule.pending_catchup = None
                self.store.save_schedule(project.id, schedule)
                self.create_next(project.id, trigger="schedule")
            else:
                schedule.pending_catchup = due.isoformat()
                self.store.save_schedule(project.id, schedule)
                self._ask_catchup(project, due)

    def remind_catchups(self) -> None:
        for project in discover_projects(self.root):
            pending = self.store.get_schedule(project.id).pending_catchup
            if pending:
                self._ask_catchup(project, datetime.fromisoformat(pending))

    def _ask_catchup(self, project: ProjectConfig, due: datetime) -> None:
        local = due.astimezone(self._tz)
        key = _catchup_key(project.id)
        self._notify(
            f"La vidéo de {project.name} prévue {DAY_NAMES[local.weekday()]} à {local:%H:%M} "
            "n'a pas été créée. Je la crée maintenant ?",
            dedup_key=f"tiktok:catchup:{project.id}:{due.isoformat()}",
            buttons=[
                [
                    {"text": "Créer", "callback_data": f"ttk:{key}:yes"},
                    {"text": "Ignorer", "callback_data": f"ttk:{key}:no"},
                ]
            ],
        )

    def answer_catchup(self, project_id: str, accept: bool) -> TikTokRun | None:
        project = self._project(project_id)
        schedule = self.store.get_schedule(project.id)
        if not schedule.pending_catchup:
            raise StudioError("Aucune vidéo manquée en attente de réponse.")
        if accept:
            return self.create_next(project.id, trigger="catchup")
        schedule.pending_catchup = None
        self.store.save_schedule(project.id, schedule)
        return None

    def answer_catchup_key(self, key: str, accept: bool) -> str:
        """Réponse d'un bouton Telegram."""
        for project in discover_projects(self.root):
            if _catchup_key(project.id) == key:
                try:
                    self.answer_catchup(project.id, accept)
                except StudioError as exc:
                    return str(exc)
                if accept:
                    return f"Création de la vidéo de {project.name} lancée."
                return f"D'accord, j'attends la prochaine date prévue pour {project.name}."
        return "Projet TikTok introuvable."

    # --- Enchaînement ---

    async def _work(self, project: ProjectConfig, run: TikTokRun) -> None:
        try:
            async with self._turn:
                await self._produce(project, run)
        except ReviewUnavailable as exc:
            run.error = str(exc)
            self._finish(run, "review_unavailable")
            self._tell(run, "est créée, mais le contrôle HOCS est impossible pour l'instant.")
        except ClaudeRunError as exc:
            run.error = str(exc)
            self._finish(run, "failed")
            self._tell(run, f"n'a pas pu être créée. {exc}")
        except Exception as exc:
            logger.exception("Création TikTok %s en échec", run.id)
            run.error = f"Erreur inattendue : {exc}"
            self._finish(run, "failed")
            self._tell(run, f"n'a pas pu être créée. {run.error}")
        # Annulation : `_cancel` retire lui-même la création, et l'appelant fixe son état.
        self._active.pop(run.id, None)
        self._tasks.pop(run.id, None)

    async def _produce(self, project: ProjectConfig, run: TikTokRun) -> None:
        if run.started_at is None:
            run.started_at = _now()
        if not run.source_path or not Path(run.source_path).is_file():
            prompt = RESUME_PROMPT if run.session_started else CREATE_PROMPT
            await self._ask_claude(project, run, "creating", prompt)
        while True:
            self._set_status(run, "reviewing")
            video = Path(run.source_path or "")
            report = await self.checker(video, project)
            if report.blocking:
                passed = False
                run.defects = [
                    TikTokDefect(timestamp="0:00", severity="grave", description=text)
                    for text in report.blocking
                ]
            else:
                verdict = await self.reviewer.review(video, project, report)
                passed, run.defects = verdict.passed, verdict.defects
            if passed:
                self._deliver(run)
                self._tell(run, "est prête.")
                return
            logger.warning(
                "Vidéo TikTok %s refusée (correction %s) : %s", run.id, run.corrections,
                " ; ".join(f"{d.timestamp} {d.severity} {d.description}" for d in run.defects),
            )  # fmt: skip
            if run.corrections >= MAX_CORRECTIONS:
                self._finish(run, "refused")
                self._tell(
                    run, f"est refusée par le HOCS après {MAX_CORRECTIONS} corrections : "
                    + " ; ".join(f"{d.timestamp} {d.description}" for d in run.defects)
                )  # fmt: skip
                return
            run.corrections += 1
            prompt = correction_prompt(run.defects)
            run.fresh_after = _now()
            await self._ask_claude(project, run, "correcting", prompt)

    async def _ask_claude(
        self, project: ProjectConfig, run: TikTokRun, status: str, prompt: str
    ) -> None:
        resume = run.session_started
        # Une interruption doit reprendre Claude, pas recontrôler l'ancienne version.
        run.source_path = None
        run.session_started = True
        self._set_status(run, status)
        not_before = self._fresh_after(run)

        async def launch(prompt: str, resume: bool) -> ClaudeResult:
            return await self.runner.run(
                project=project,
                run_id=run.id,
                session_id=run.session_id,
                prompt=prompt,
                resume=resume,
                not_before=not_before,
            )

        try:
            result = await launch(prompt, resume)
        except ClaudeSessionLost:
            run.session_id = str(uuid.uuid4())
            self.store.save_run(run)
            fresh = correction_prompt(run.defects) if run.corrections else CREATE_PROMPT
            result = await launch(fresh, False)
        # Copie figée : le projet réutilise souvent le même nom de fichier d'une vidéo à l'autre.
        snapshot = self._folder("controle") / f"{run.id}{result.video_path.suffix.lower()}"
        await asyncio.to_thread(shutil.copyfile, result.video_path, snapshot)
        run.source_path = str(snapshot)
        run.caption, run.pinned_comment = result.caption, result.pinned_comment
        self.store.save_run(run)

    def _deliver(self, run: TikTokRun) -> None:
        source = Path(run.source_path or "")
        day = datetime.now().strftime("%Y-%m-%d")
        target = self._folder("pretes") / f"{run.project_id}-{day}-{run.id[:6]}{source.suffix}"
        sidecar = {
            "caption": run.caption,
            "project": run.project_id,
            "pinned_comment": run.pinned_comment,
            "run_id": run.id,
        }
        target.with_suffix(".json").write_text(
            json.dumps(sidecar, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        os.replace(source, target)
        run.source_path, run.delivered_path = None, str(target)
        self._finish(run, "ready")

    # --- Aides ---

    def _fresh_after(self, run: TikTokRun) -> float:
        """Les projets réécrivent souvent le même fichier : celui d'une autre création est écarté."""
        own = run.fresh_after or run.started_at or run.created_at
        others = [
            other.finished_at
            for other in self.store.list_runs(run.project_id, limit=500)
            if other.id != run.id and other.finished_at
        ]
        return max(datetime.fromisoformat(moment).timestamp() for moment in [own, *others])

    def _folder(self, name: str) -> Path:
        folder = self.data_dir / name
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        return folder

    def _set_status(self, run: TikTokRun, status: str) -> None:
        run.status = status  # type: ignore[assignment]
        self.store.save_run(run)

    def _finish(self, run: TikTokRun, status: str) -> None:
        run.finished_at = _now()
        self._set_status(run, status)

    def _tell(self, run: TikTokRun, text: str) -> None:
        project = get_project(self.root, run.project_id)
        name = project.name if project else run.project_id
        self._notify(f"La vidéo de {name} {text}", dedup_key=f"tiktok:{run.id}:{run.status}")
