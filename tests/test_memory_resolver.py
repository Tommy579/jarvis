from pathlib import Path

from jarvis_core.memory.embeddings import EmbeddingEngine
from jarvis_core.memory.entities import EntityStore
from jarvis_core.memory.resolver import EntityResolver
from jarvis_core.memory.schema import MemoryDatabase
from jarvis_core.memory.storage import MemoryStorage


def _make_resolver(tmp_path: Path) -> EntityResolver:
    db_path = tmp_path / "jarvis.db"
    db = MemoryDatabase(db_path)
    storage = MemoryStorage(db_path, database=db)
    store = EntityStore(storage)
    return EntityResolver(store, EmbeddingEngine(use_fastembed=False))


def test_resolve_exact_alias_case_and_accents(tmp_path: Path) -> None:
    resolver = _make_resolver(tmp_path)
    e1 = resolver.resolve("Préférences", "sujet")
    e2 = resolver.resolve("preferences", "sujet")
    assert e1.id == e2.id


def test_resolve_heartbeat_variants(tmp_path: Path) -> None:
    resolver = _make_resolver(tmp_path)
    e1 = resolver.resolve("Heartbeat", "projet")
    e2 = resolver.resolve("heartbeat", "projet")
    e3 = resolver.resolve("Heartbeat Monitoring", "projet", aliases=["heartbeat"])
    assert e1.id == e2.id == e3.id
    assert "Heartbeat Monitoring" in e3.aliases


def test_resolve_same_name_other_type_by_alias_still_merges(tmp_path: Path) -> None:
    resolver = _make_resolver(tmp_path)
    e1 = resolver.resolve("Supabase", "outil")
    e2 = resolver.resolve("supabase", "sujet")
    assert e1.id == e2.id


def test_ensure_self_idempotent(tmp_path: Path) -> None:
    resolver = _make_resolver(tmp_path)
    s1 = resolver.ensure_self()
    s2 = resolver.ensure_self()
    assert s1.id == s2.id
    assert s1.type == "soi"


def test_candidates_finds_mentioned_entity(tmp_path: Path) -> None:
    resolver = _make_resolver(tmp_path)
    hb = resolver.resolve("Heartbeat", "projet")
    cands = resolver.candidates("on bosse sur heartbeat ce soir")
    assert any(c.id == hb.id for c in cands)
