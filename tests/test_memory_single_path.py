from pathlib import Path

from jarvis_core.memory.embeddings import EmbeddingEngine
from jarvis_core.memory.engine import MemoryEngine
from jarvis_core.memory.schema import MemoryDatabase
from jarvis_core.memory.storage import MemoryStorage
from jarvis_core.memory.wiki import MarkdownWiki
from jarvis_core.tools.standard import (
    MemoryForgetArgs,
    MemorySaveArgs,
    MemorySearchArgs,
    StandardToolkit,
)


def _make_toolkit(tmp_path: Path) -> tuple[StandardToolkit, MemoryEngine]:
    db_path = tmp_path / "jarvis.db"
    db = MemoryDatabase(db_path)
    storage = MemoryStorage(db_path, database=db)
    wiki = MarkdownWiki(tmp_path / "wiki", auto_git=False)
    engine = MemoryEngine(storage=storage, wiki=wiki, embedder=EmbeddingEngine(use_fastembed=False))
    tk = StandardToolkit(database=db, memory_engine=engine)
    return tk, engine


async def test_tool_save_goes_through_engine_contradiction(tmp_path: Path) -> None:
    tk, engine = _make_toolkit(tmp_path)
    r1 = await tk.memory_save(
        MemorySaveArgs(
            subject="Heartbeat",
            predicate="chemin",
            object="~/old",
            text="Heartbeat est dans ~/old",
        )
    )
    r2 = await tk.memory_save(
        MemorySaveArgs(
            subject="Heartbeat",
            predicate="chemin",
            object="~/new",
            text="Heartbeat est dans ~/new",
        )
    )
    assert r1["ok"] and r2["ok"]
    active = engine.storage.list_active_facts()
    assert len(active) == 1
    assert active[0][0].object == "~/new"
    old = engine.storage.get_fact_by_id(r1["fact"]["id"])
    assert old is not None and old.archived_reason == "remplace"


async def test_tool_forget_archives_not_deletes(tmp_path: Path) -> None:
    tk, engine = _make_toolkit(tmp_path)
    saved = await tk.memory_save(
        MemorySaveArgs(subject="Tom", predicate="aime", object="the", text="Tom aime le the")
    )
    fid = saved["fact"]["id"]
    res = await tk.memory_forget(MemoryForgetArgs(fact_id=fid))
    assert res["ok"] is True
    assert res["deleted_count"] == 1
    row = engine.storage.get_fact_by_id(fid)
    assert row is not None
    assert row.archived_reason == "oubli_utilisateur"


async def test_tool_search_excludes_tres_prive_via_engine(tmp_path: Path) -> None:
    tk, _ = _make_toolkit(tmp_path)
    await tk.memory_save(
        MemorySaveArgs(
            subject="Tom",
            predicate="allergie",
            object="arachides",
            text="Tom est allergique aux arachides",
            sensitivity="très privé",
        )
    )
    await tk.memory_save(
        MemorySaveArgs(
            subject="Tom",
            predicate="boisson",
            object="cafe",
            text="Tom aime le cafe",
            sensitivity="normal",
        )
    )
    res = await tk.memory_search(MemorySearchArgs(query="Tom arachides cafe", limit=10))
    assert res["ok"] is True
    texts = [f["text"] for f in res["facts"]]
    assert all("arachides" not in t for t in texts)
    assert any("cafe" in t for t in texts)
