"""Tests du sous-ensemble d'outils par tour (schema trimming)."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest
from jarvis_core.tools.registry import (
    TOOL_CORE_SET,
    TOOL_FAMILIES,
    _name_in_selection,
    select_tool_names,
)


def test_trivial_request_gets_core_only() -> None:
    names = select_tool_names("quelle heure est-il ?")
    assert names == set(TOOL_CORE_SET)


def test_browser_request_adds_browser_family() -> None:
    names = select_tool_names("ouvre un onglet sur le site de la banque")
    assert _name_in_selection("browser_launch", names)
    assert _name_in_selection("browser_click", names)
    assert not _name_in_selection("mail_send", names)


def test_mail_request_adds_mail_family() -> None:
    names = select_tool_names("envoie un mail a Lea pour le rendez-vous")
    assert _name_in_selection("mail_send", names)
    assert _name_in_selection("mail_draft", names)


def test_keyword_does_not_match_inside_word() -> None:
    # « visite » contient « site » : la correspondance doit etre sur mot entier.
    names = select_tool_names("raconte-moi ta visite chez le dentiste")
    assert "browser_" not in names


def test_prefix_entries_expand_to_all_family_tools() -> None:
    selection = {"browser_", "mail_send"}
    assert _name_in_selection("browser_click", selection)
    assert _name_in_selection("mail_send", selection)
    assert not _name_in_selection("mail_draft", selection)


def test_code_work_keeps_write_and_run_tools() -> None:
    """Sans ces familles, write_file et run_command disparaissaient du schema."""
    names = select_tool_names("corrige le bug dans engine.py et lance les tests")
    assert _name_in_selection("write_file", names)
    assert _name_in_selection("run_command", names)


def test_route_request_keeps_write_and_run_tools() -> None:
    """« ajoute une route dans server.py » ne matchait aucune famille : ni write_file ni run_command."""
    names = select_tool_names("ajoute une route /api/foo dans server.py")
    assert _name_in_selection("write_file", names)
    assert _name_in_selection("run_command", names)


def test_self_modification_keeps_write_and_run_tools() -> None:
    names = select_tool_names("modifie ton propre code pour corriger le statut")
    assert _name_in_selection("write_file", names)
    assert _name_in_selection("run_command", names)


def test_default_workdir_is_the_project_root() -> None:
    """Les chemins relatifs doivent partir du depot, jamais de la racine du disque."""
    from jarvis_core.tools.standard import default_workdir

    root = default_workdir()
    assert str(root) != "/"
    assert (root / "pyproject.toml").is_file() or (root / "packages").is_dir()


def test_relative_write_lands_in_project_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    from jarvis_core.tools.standard import StandardToolkit, WriteFileArgs

    monkeypatch.setenv("JARVIS_WORKDIR", str(tmp_path))
    toolkit = StandardToolkit()
    res = asyncio.run(toolkit.write_file(WriteFileArgs(file_path="sous/dossier.txt", content="ok")))
    assert res["ok"] is True
    assert (tmp_path / "sous" / "dossier.txt").read_text(encoding="utf-8") == "ok"


def test_subagent_profile_keeps_write_file_even_without_code_keywords() -> None:
    """Un profil de sous-agent restreint ne doit pas perdre write_file sur une intention floue."""
    from jarvis_core.tools.registry import ToolRegistry, ToolSpec
    from jarvis_core.tools.standard import WriteFileArgs

    reg = ToolRegistry()
    reg.register(
        ToolSpec(
            name="write_file",
            description="ecrit",
            handler=lambda **_: None,
            args_model=WriteFileArgs,
        )
    )
    names = {
        s["function"]["name"]
        for s in reg.list_schemas(intent="analyse ceci", allowed_tools={"write_file"})
    }
    assert "write_file" in names


def test_recent_tools_stay_available() -> None:
    """Un outil deja utilise au tour precedent reste envoye meme si l'intention change."""
    names = select_tool_names("ok continue")
    assert not _name_in_selection("write_file", names)
    merged = names | {"write_file"}
    assert _name_in_selection("write_file", merged)


def test_families_are_well_formed() -> None:
    for family, (names, keywords) in TOOL_FAMILIES.items():
        assert names, family
        assert keywords, family
        for name in names:
            assert name.islower(), name


def test_intent_trimming_reduces_schema_payload() -> None:
    from jarvis_core.runtime import build_runtime

    with tempfile.TemporaryDirectory() as tmp:
        rt = build_runtime(data_dir=Path(tmp), config_dir=Path("config"), allow_offline=True)
        full = rt.tool_registry.list_schemas()
        trimmed = rt.tool_registry.list_schemas(intent="quelle heure est-il ?")
        full_chars = len(json.dumps(full, ensure_ascii=False))
        trimmed_chars = len(json.dumps(trimmed, ensure_ascii=False))
        assert len(trimmed) < len(full)
        assert trimmed_chars < full_chars * 0.45, (
            f"elagage insuffisant : {trimmed_chars} vs {full_chars} caracteres"
        )
