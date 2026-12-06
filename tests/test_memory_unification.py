from pathlib import Path

from jarvis_core.memory.embeddings import EmbeddingEngine
from jarvis_core.memory.engine import MemoryEngine
from jarvis_core.memory.schema import MemoryDatabase
from jarvis_core.memory.storage import MemoryStorage
from jarvis_core.memory.wiki import MarkdownWiki


def test_single_writer_on_same_file(tmp_path: Path) -> None:
    db_path = tmp_path / "jarvis.db"
    db = MemoryDatabase(db_path)
    storage = MemoryStorage(db_path, database=db)
    assert storage.get_today_spend_usd() == 0.0
    assert "settings" in db.table_names()


def test_fastembed_semantic_embeddings_and_reindex(tmp_path: Path) -> None:
    db_path = tmp_path / "jarvis_fastembed.db"
    db = MemoryDatabase(db_path)
    storage = MemoryStorage(db_path, database=db)
    wiki = MarkdownWiki(tmp_path / "wiki")

    # 1. Enregistre un fait et un episode avec l'ancien repli n-gram (128 dims)
    legacy_engine = MemoryEngine(
        storage=storage,
        wiki=wiki,
        embedder=EmbeddingEngine(use_fastembed=False),
    )
    legacy_engine.save_fact(
        subject="Tom",
        predicate="préfère",
        obj="le café noir chaque matin",
        text="Tom boit du café noir chaque matin",
        category="preferences",
    )
    legacy_engine.record_episode(
        kind="conversation",
        channel="web",
        summary="Discussion sur les vacances d'été en Bretagne",
    )
    assert len(storage.list_active_facts()[0][1]) == 128
    assert len(storage.list_episodes()[0][1]) == 128

    # 2. Passe sur fastembed : re-indexation automatique en 384 dims + rappel semantique
    fast_embedder = EmbeddingEngine(use_fastembed=True)
    assert fast_embedder.using_fastembed is True
    semantic_engine = MemoryEngine(storage=storage, wiki=wiki, embedder=fast_embedder)

    facts = storage.list_active_facts()
    episodes = storage.list_episodes()
    assert len(facts[0][1]) == 384
    assert len(episodes[0][1]) == 384

    recalled = semantic_engine.search("Quelle boisson chaude aime Tom ?", limit=3)
    assert any("café noir" in item["text"] for item in recalled)
