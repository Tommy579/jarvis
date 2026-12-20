"""Studio TikTok : projets détectés par dossier, créations et programmations en base."""

from __future__ import annotations

from pathlib import Path

import pytest
from jarvis_core.memory.schema import MemoryDatabase
from jarvis_core.tiktok_studio.projects import discover_projects, get_project, projects_root
from jarvis_core.tiktok_studio.store import TikTokStudioStore
from jarvis_shared.rest_models import TikTokDefect, TikTokRun, TikTokSchedule
from pydantic import ValidationError


def _project(root: Path, name: str, instructions: str = "CLAUDE.md") -> Path:
    folder = root / name
    folder.mkdir(parents=True)
    (folder / instructions).write_text("instructions", encoding="utf-8")
    return folder


def _run(run_id: str, project_id: str = "a", created_at: str = "2026-12-20T10:00:00+00:00"):
    return TikTokRun(
        id=run_id,
        project_id=project_id,
        status="queued",
        trigger="manual",
        session_id="s",
        created_at=created_at,
    )


def test_discovers_only_folders_with_instructions(tmp_path: Path) -> None:
    _project(tmp_path, "b", "AGENTS.md")
    _project(tmp_path, "a")
    (tmp_path / "c").mkdir()
    _project(tmp_path, ".cache")
    (tmp_path / "fichier.txt").write_text("x", encoding="utf-8")
    assert [p.id for p in discover_projects(tmp_path)] == ["a", "b"]


def test_missing_root_returns_empty(tmp_path: Path) -> None:
    assert discover_projects(tmp_path / "x") == []


def test_root_comes_from_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JARVIS_TIKTOK_PROJECTS_DIR", str(tmp_path))
    assert projects_root() == tmp_path
    monkeypatch.delenv("JARVIS_TIKTOK_PROJECTS_DIR")
    assert projects_root() == Path.home() / "Documents" / "projets" / "tiktok"


def test_symlink_outside_root_ignored(tmp_path: Path) -> None:
    outside = _project(tmp_path / "ailleurs", "x")
    root = tmp_path / "racine"
    root.mkdir()
    (root / "lien").symlink_to(outside, target_is_directory=True)
    assert discover_projects(root) == []


def test_jarvis_json_overrides_defaults(tmp_path: Path) -> None:
    folder = _project(tmp_path, "blocky-studio")
    (folder / "jarvis.json").write_text(
        '{"name": "Blocky Studio", "min_duration_s": 60, "checks": ["visages lisibles"]}',
        encoding="utf-8",
    )
    project = get_project(tmp_path, "blocky-studio")
    assert project is not None
    assert (project.name, project.min_duration_s, project.max_duration_s) == (
        "Blocky Studio",
        60.0,
        None,
    )
    assert project.checks == ("visages lisibles",)


@pytest.mark.parametrize("content", ["{cassé", "[]", '{"min_duration_s": "long", "checks": 3}'])
def test_invalid_jarvis_json_falls_back(tmp_path: Path, content: str) -> None:
    folder = _project(tmp_path, "a")
    (folder / "jarvis.json").write_text(content, encoding="utf-8")
    project = get_project(tmp_path, "a")
    assert project is not None
    assert (project.name, project.min_duration_s, project.checks) == ("a", 5.0, ())


def test_get_project_rejects_traversal(tmp_path: Path) -> None:
    root = tmp_path / "racine"
    root.mkdir()
    _project(tmp_path, "x")
    assert get_project(root, "../x") is None


def test_store_roundtrip(tmp_path: Path) -> None:
    store = TikTokStudioStore(MemoryDatabase(tmp_path / "j.db"))
    old, recent = _run("1"), _run("2", created_at="2026-12-20T11:00:00+00:00")
    store.save_run(old)
    store.save_run(recent)
    store.save_run(_run("3", project_id="b"))
    old.status = "refused"
    old.defects = [TikTokDefect(timestamp="0:12", severity="grave", description="rose")]
    store.save_run(old)
    assert store.list_runs("a") == [recent, old]
    assert store.get_run("1") == old
    assert store.get_run("inconnu") is None
    assert len(store.list_runs()) == 3
    assert store.list_runs("a", limit=1) == [recent]


def test_schedule_defaults_disabled_and_persists(tmp_path: Path) -> None:
    db = MemoryDatabase(tmp_path / "j.db")
    store = TikTokStudioStore(db)
    assert store.get_schedule("a").enabled is False
    wanted = TikTokSchedule(enabled=True, time="07:30", days=[0, 4])
    store.save_schedule("a", wanted)
    assert TikTokStudioStore(db).get_schedule("a") == wanted


@pytest.mark.parametrize(
    "fields", [{"time": "25:00"}, {"time": "9h"}, {"days": []}, {"days": [7]}, {"days": [1, 1]}]
)
def test_schedule_rejects_bad_values(fields: dict) -> None:
    with pytest.raises(ValidationError):
        TikTokSchedule(**fields)
