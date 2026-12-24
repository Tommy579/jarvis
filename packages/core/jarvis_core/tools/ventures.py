"""Lecture des projets du Venture Studio (SaaS crees par le CEO autonome) depuis la conversation."""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from jarvis_shared.models import RiskLevel
from pydantic import BaseModel, Field

from .registry import ToolRegistry, ToolSpec

if TYPE_CHECKING:
    from ..agent.venture_studio import VentureStudioManager

_PROJECT_DIR_RE = re.compile(r"/[\w./-]*?/jarvis-projects/[\w-]+")


class ListVenturesArgs(BaseModel):
    name: str = Field(
        default="",
        max_length=120,
        description="Nom ou partie du nom d'un projet. Vide : tous les projets.",
    )


def _project_dir(*texts: str) -> str | None:
    for text in texts:
        for match in _PROJECT_DIR_RE.findall(text):
            if Path(match).is_dir():
                return match
    return None


class VentureToolkit:
    """Expose `list_ventures`, en lecture seule."""

    def __init__(self, manager: VentureStudioManager) -> None:
        self.manager = manager

    def register_all(self, registry: ToolRegistry) -> None:
        registry.register(
            ToolSpec(
                name="list_ventures",
                description=(
                    "Liste les projets du Venture Studio : les SaaS et produits que JARVIS a crees "
                    "lui-meme via son agent CEO. Donne l'etat, l'avancement, la cause d'un blocage, "
                    "le dossier du code, les revenus et les dernieres decisions. A appeler des que "
                    "l'utilisateur parle d'un SaaS, d'un projet cree par JARVIS, du CEO ou du studio."
                ),
                risk=RiskLevel.READ_ONLY,
                handler=self.list_ventures,
                args_model=ListVenturesArgs,
            )
        )

    async def list_ventures(self, name: str = "") -> dict[str, Any]:
        ventures = self.manager.list_ventures(limit=50)
        wanted = re.sub(r"\W+", "", name).lower()
        matching = [v for v in ventures if wanted in re.sub(r"\W+", "", v.name).lower()]
        # Nom inconnu : tout montrer vaut mieux que laisser croire qu'il n'y a aucun projet.
        shown = matching or ventures
        items: list[dict[str, Any]] = []
        for v in shown[:10]:
            item: dict[str, Any] = {
                "name": v.name,
                "type": v.venture_type,
                "status": v.status,
                "thesis": v.thesis[:400],
                "revenue_eur": v.revenue_eur,
                "llm_cost_usd": v.llm_cost_usd,
                "created_at": v.created_at,
            }
            if v.kill_reason:
                item["kill_reason"] = v.kill_reason[:300]
            goal_manager = self.manager.goal_manager
            goal = goal_manager.get_goal(v.goal_id) if goal_manager and v.goal_id else None
            if goal is not None:
                item["goal"] = {
                    "id": goal.id,
                    "status": goal.status,
                    "progress_pct": goal.progress_pct,
                    "phase": goal.current_phase,
                    "blocked_by": (goal.pause_reason or "")[:300] or None,
                }
                item["project_dir"] = _project_dir(" ".join(goal.success_criteria), goal.goal)
            item["decisions"] = [
                {"action": d.action, "why": d.rationale[:200], "at": d.created_at}
                for d in self.manager.list_decisions(venture_id=v.id, limit=3)
            ]
            items.append(item)
        result: dict[str, Any] = {"ok": True, "total": len(ventures), "ventures": items}
        if wanted and not matching and ventures:
            result["note"] = f"Aucun projet nomme « {name} » : voici tous les projets."
        return result
