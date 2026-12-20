"""Routes de l'orchestrateur TikTok : projets, créations, programmation et vidéos."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from jarvis_shared.rest_models import (
    TikTokCatchupRequest,
    TikTokProject,
    TikTokRun,
    TikTokSchedule,
    TikTokScheduleRequest,
)

from ..tiktok_studio.manager import StudioError, TikTokStudioManager

_MEDIA_TYPES = {".mp4": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm"}


def register_tiktok_routes(application: FastAPI, core_state: Any) -> None:
    def _studio() -> TikTokStudioManager:
        studio = core_state.ensure_runtime().tiktok_studio
        if studio is None:
            raise HTTPException(status_code=503, detail="Studio TikTok indisponible.")
        return studio

    @application.exception_handler(StudioError)
    async def _studio_error(_request: Request, exc: StudioError) -> JSONResponse:
        return JSONResponse(status_code=exc.code, content={"detail": str(exc)})

    # Routes asynchrones : le studio crée ses tâches dans la boucle principale.

    @application.get("/api/tiktok/projects", response_model=list[TikTokProject])
    async def tiktok_projects() -> list[TikTokProject]:
        return _studio().list_projects()

    @application.post("/api/tiktok/projects/{project_id}/runs", response_model=TikTokRun)
    async def tiktok_create(project_id: str) -> TikTokRun:
        return _studio().create_next(project_id)

    @application.put("/api/tiktok/projects/{project_id}/schedule", response_model=TikTokSchedule)
    async def tiktok_schedule(project_id: str, payload: TikTokScheduleRequest) -> TikTokSchedule:
        return _studio().set_schedule(
            project_id, enabled=payload.enabled, time=payload.time, days=payload.days
        )

    @application.post("/api/tiktok/projects/{project_id}/catchup", response_model=TikTokProject)
    async def tiktok_catchup(project_id: str, payload: TikTokCatchupRequest) -> TikTokProject:
        studio = _studio()
        studio.answer_catchup(project_id, payload.accept)
        return studio.get_project_state(project_id)

    @application.post("/api/tiktok/runs/{run_id}/{action}", response_model=TikTokRun)
    async def tiktok_run_action(
        run_id: str, action: Literal["stop", "resume", "retry-review", "accept"]
    ) -> TikTokRun:
        studio = _studio()
        if action == "stop":
            return await studio.stop(run_id)
        if action == "resume":
            return studio.resume(run_id)
        if action == "retry-review":
            return studio.retry_review(run_id)
        return studio.accept_anyway(run_id)

    @application.get("/api/tiktok/runs/{run_id}/video")
    async def tiktok_video(run_id: str) -> FileResponse:
        path = _studio().video_path(run_id)
        return FileResponse(path, media_type=_MEDIA_TYPES.get(path.suffix.lower(), "video/mp4"))
