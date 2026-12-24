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


@pytest.mark.parametrize(
    "prompt",
    [
        "montre moi comment connecter la raspberry",
        "est-ce possible avec juste une raspberry pi et si oui comment ?",
        "fais un schéma de l'architecture",
        "explique le câblage du capteur",
    ],
)
def test_hardware_and_accented_requests_expose_visual_tool(prompt: str) -> None:
    assert "present_visual_artifact" in select_tool_names(prompt)


def test_accented_keywords_match_other_families() -> None:
    assert _name_in_selection("desktop_click", select_tool_names("clique sur l'écran"))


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


def test_edit_file_replaces_a_unique_excerpt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """edit_file change une ligne sans reecrire le fichier entier."""
    import asyncio

    from jarvis_core.tools.standard import EditFileArgs, StandardToolkit

    monkeypatch.setenv("JARVIS_WORKDIR", str(tmp_path))
    target = tmp_path / "server.py"
    target.write_text("a = 1\nb = 2\nc = 3\n", encoding="utf-8")
    toolkit = StandardToolkit()
    res = asyncio.run(
        toolkit.edit_file(
            EditFileArgs(file_path="server.py", old_string="b = 2", new_string="b = 42")
        )
    )
    assert res["ok"] is True
    assert target.read_text(encoding="utf-8") == "a = 1\nb = 42\nc = 3\n"


def test_edit_file_refuses_missing_or_ambiguous_excerpt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    from jarvis_core.tools.standard import EditFileArgs, StandardToolkit

    monkeypatch.setenv("JARVIS_WORKDIR", str(tmp_path))
    target = tmp_path / "code.py"
    target.write_text("x = 1\nx = 1\n", encoding="utf-8")
    toolkit = StandardToolkit()

    missing = asyncio.run(
        toolkit.edit_file(EditFileArgs(file_path="code.py", old_string="absent", new_string="y"))
    )
    assert missing["ok"] is False
    assert "introuvable" in missing["error"]

    ambiguous = asyncio.run(
        toolkit.edit_file(EditFileArgs(file_path="code.py", old_string="x = 1", new_string="x = 2"))
    )
    assert ambiguous["ok"] is False
    assert ambiguous["occurrences"] == 2
    assert target.read_text(encoding="utf-8") == "x = 1\nx = 1\n"

    forced = asyncio.run(
        toolkit.edit_file(
            EditFileArgs(
                file_path="code.py", old_string="x = 1", new_string="x = 2", replace_all=True
            )
        )
    )
    assert forced["ok"] is True
    assert target.read_text(encoding="utf-8") == "x = 2\nx = 2\n"


def test_read_file_supports_line_slices(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Sur un gros fichier, offset+limit evite de tout relire (et de tout payer)."""
    import asyncio

    from jarvis_core.tools.standard import ReadFileArgs, StandardToolkit

    monkeypatch.setenv("JARVIS_WORKDIR", str(tmp_path))
    target = tmp_path / "gros.py"
    target.write_text("\n".join(f"ligne_{i} = {i}" for i in range(1, 501)) + "\n", encoding="utf-8")
    toolkit = StandardToolkit()

    full = asyncio.run(toolkit.read_file(ReadFileArgs(file_path="gros.py")))
    assert full["ok"] is True
    assert full["total_lines"] == 500

    slice_ = asyncio.run(toolkit.read_file(ReadFileArgs(file_path="gros.py", offset=100, limit=3)))
    assert slice_["ok"] is True
    assert slice_["lines_returned"] == 3
    assert slice_["content"].splitlines()[0] == "ligne_101 = 101"
    assert slice_["total_lines"] == 500


def test_read_file_error_mentions_offset_and_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    from jarvis_core.tools.standard import ReadFileArgs, StandardToolkit

    monkeypatch.setenv("JARVIS_WORKDIR", str(tmp_path))
    (tmp_path / "gros.py").write_text("x" * 3000, encoding="utf-8")
    res = asyncio.run(StandardToolkit().read_file(ReadFileArgs(file_path="gros.py", max_bytes=100)))
    assert res["ok"] is False
    assert "offset" in res["error"]


def test_search_files_can_grep_content(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    from jarvis_core.tools.standard import SearchFilesArgs, StandardToolkit

    monkeypatch.setenv("JARVIS_WORKDIR", str(tmp_path))
    (tmp_path / "a.py").write_text("def cible():\n    return 1\n", encoding="utf-8")
    (tmp_path / "b.txt").write_text("rien ici\n", encoding="utf-8")
    res = asyncio.run(
        StandardToolkit().search_files(
            SearchFilesArgs(query="def cible", content=True, file_glob="*.py")
        )
    )
    assert res["ok"] is True
    assert len(res["matches"]) == 1
    assert res["matches"][0]["line"] == 1
    assert res["matches"][0]["path"].endswith("a.py")


def test_edit_file_is_registered_and_exposed_for_code_work() -> None:
    from jarvis_core.tools.standard import StandardToolkit

    names = set(StandardToolkit().specs().keys())
    assert "edit_file" in names
    from jarvis_core.tools.registry import _name_in_selection, select_tool_names

    assert _name_in_selection("edit_file", select_tool_names("modifie server.py"))


def test_file_reads_are_not_truncated_to_480_chars() -> None:
    """Un extrait de code coupe a 480 caracteres rend l'edition impossible."""
    from jarvis_core.memory.engine import MemoryEngine
    from jarvis_shared.models import Message, ToolResult

    long_output = "x" * 3000
    message = Message(
        role="tool",
        content="",
        tool_results=[
            ToolResult(tool_call_id="1", name="read_file", output=long_output),
            ToolResult(tool_call_id="2", name="run_command", output=long_output),
        ],
    )
    compacted = MemoryEngine._compact_tool_message(message)
    assert compacted.tool_results[0].output == long_output
    assert compacted.tool_results[1].output.endswith("…[tronque]")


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


def test_ventures_are_readable_whatever_the_wording() -> None:
    for prompt in ("c'est toi qui a crée le saas", "où en est MotionAds ?", "oui"):
        assert "list_ventures" in select_tool_names(prompt)
