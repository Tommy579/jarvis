from pathlib import Path

from jarvis_core.api.server import resolve_workspace_directory


def test_resolve_workspace_finds_nested_project_under_documents(
    tmp_path: Path, monkeypatch
) -> None:
    fake_home = tmp_path / "home"
    target = fake_home / "Documents" / "projets" / "jarvis"
    target.mkdir(parents=True)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))

    resolved, display = resolve_workspace_directory("jarvis")
    assert resolved == target.resolve()
    assert display == "~/Documents/projets/jarvis"

    resolved_sub, display_sub = resolve_workspace_directory("mon_app")
    assert resolved_sub is None
    assert display_sub == "mon_app"
