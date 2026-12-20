"""Outils de Jarvis pour piloter les projets TikTok."""

from __future__ import annotations

from typing import Any

from jarvis_shared.models import RiskLevel
from pydantic import BaseModel, Field

from ..tools.registry import ToolRegistry, ToolSpec
from .manager import StudioError, TikTokStudioManager


class ListProjectsArgs(BaseModel):
    pass


class CreateNextVideoArgs(BaseModel):
    project_id: str = Field(description="Identifiant donné par tiktok_list_projects.")


class StopVideoArgs(BaseModel):
    run_id: str = Field(description="Identifiant de la création en cours.")


class TikTokStudioToolkit:
    def __init__(self, studio: TikTokStudioManager) -> None:
        self._studio = studio

    def register_all(self, registry: ToolRegistry) -> None:
        specs = (
            (
                "tiktok_list_projects",
                "Liste les projets TikTok, la vidéo en cours, les dernières vidéos et la programmation.",
                self.list_projects,
                ListProjectsArgs,
                RiskLevel.READ_ONLY,
            ),
            (
                "tiktok_create_next_video",
                "Fait créer la vidéo suivante d'un projet TikTok par Claude Code, puis la fait "
                "contrôler par le HOCS. Dure longtemps, en arrière-plan : Tom est prévenu à la fin. "
                "Ne publie rien.",
                self.create_next_video,
                CreateNextVideoArgs,
                RiskLevel.SENSITIVE,
            ),
            (
                "tiktok_stop_video",
                "Arrête la création d'une vidéo TikTok en cours ou en attente.",
                self.stop_video,
                StopVideoArgs,
                RiskLevel.REVERSIBLE_WRITE,
            ),
        )
        for name, description, handler, args_model, risk in specs:
            registry.register(
                ToolSpec(
                    name=name,
                    description=description,
                    handler=handler,
                    args_model=args_model,
                    risk=risk,
                    # Légendes, défauts et erreurs viennent de Claude, de Gemini ou du projet.
                    returns_untrusted=True,
                    untrusted_source="tiktok_studio",
                    pass_model=True,
                )
            )

    async def list_projects(self, _args: ListProjectsArgs) -> dict[str, Any]:
        fields = {"id", "status", "defects", "error", "caption", "delivered_path", "created_at"}
        return {
            "ok": True,
            "projects": [
                {
                    "project_id": p.id,
                    "name": p.name,
                    "active_run": p.active_run.model_dump(include=fields) if p.active_run else None,
                    "recent_runs": [r.model_dump(include=fields) for r in p.recent_runs[:3]],
                    "schedule": p.schedule.model_dump(exclude={"handled_until"}),
                }
                for p in self._studio.list_projects()
            ],
        }

    async def create_next_video(self, args: CreateNextVideoArgs) -> dict[str, Any]:
        try:
            run = self._studio.create_next(args.project_id, trigger="agent")
        except StudioError as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "run_id": run.id, "status": run.status}

    async def stop_video(self, args: StopVideoArgs) -> dict[str, Any]:
        try:
            run = await self._studio.stop(args.run_id)
        except StudioError as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "run_id": run.id, "status": run.status}
