"""Tests de l'etat de travail : /status doit dire si Jarvis travaille ou non."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from jarvis_core.api.server import JarvisCoreState, _current_activity, _tg_format_status


def _goal(**overrides: object) -> SimpleNamespace:
    base = {
        "id": "g1",
        "title": "Preparer le rapport",
        "status": "running",
        "progress_pct": 42,
        "current_phase": "Recherche",
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def _task(**overrides: object) -> SimpleNamespace:
    base = {
        "id": "t1",
        "goal": "Verifier les dependances",
        "status": "running",
        "iterations": 3,
        "max_iterations": 10,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


class _FakeManager:
    def __init__(self, items: list[SimpleNamespace]) -> None:
        self._items = items

    def list_goals(self, limit: int = 20) -> list[SimpleNamespace]:
        return self._items[:limit]

    def list_tasks(self, limit: int = 20) -> list[SimpleNamespace]:
        return self._items[:limit]


def _state(tmp_path: Path, goals: list[SimpleNamespace], tasks: list[SimpleNamespace]):
    state = JarvisCoreState(data_dir=tmp_path)
    rt = state.ensure_runtime()
    rt.goal_manager = _FakeManager(goals)  # type: ignore[assignment]
    rt.task_manager = _FakeManager(tasks)  # type: ignore[assignment]
    return state


def test_au_repos_quand_aucune_tache(tmp_path: Path) -> None:
    activity = _current_activity(_state(tmp_path, [], []))
    assert activity["working"] is False
    assert "au repos" in activity["label"]


def test_objectif_en_cours_est_du_travail(tmp_path: Path) -> None:
    activity = _current_activity(_state(tmp_path, [_goal()], []))
    assert activity["working"] is True
    assert activity["goals"] == 1
    assert "Preparer le rapport" in activity["label"]
    assert "42%" in activity["label"]


def test_tache_autonome_en_cours_est_du_travail(tmp_path: Path) -> None:
    activity = _current_activity(_state(tmp_path, [], [_task()]))
    assert activity["working"] is True
    assert activity["tasks"] == 1
    assert "Verifier les dependances" in activity["label"]
    assert "3/10" in activity["label"]


def test_objectif_en_pause_n_est_pas_du_travail(tmp_path: Path) -> None:
    activity = _current_activity(_state(tmp_path, [_goal(status="paused")], []))
    assert activity["working"] is False


def test_objectif_en_attente_utilisateur_n_est_pas_du_travail(tmp_path: Path) -> None:
    activity = _current_activity(_state(tmp_path, [_goal(status="waiting_user")], []))
    assert activity["working"] is False


def test_statut_telegram_montre_l_activite_et_plus_les_mcp(tmp_path: Path) -> None:
    text = _tg_format_status(_state(tmp_path, [_goal()], []))
    assert "Activité" in text
    assert "Preparer le rapport" in text
    assert "Serveurs MCP" not in text
    assert "🟠" in text


def test_statut_telegram_au_repos(tmp_path: Path) -> None:
    text = _tg_format_status(_state(tmp_path, [], []))
    assert "Activité" in text
    assert "au repos" in text
    assert "🟠" not in text
