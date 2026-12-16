from pathlib import Path

from jarvis_core.memory.entities import EntityStore
from jarvis_core.memory.schema import MemoryDatabase
from jarvis_core.memory.storage import MemoryStorage
from jarvis_shared.models import Entity, EntityLink, Fact


def _make_store(tmp_path: Path) -> tuple[MemoryDatabase, MemoryStorage, EntityStore]:
    db_path = tmp_path / "jarvis.db"
    db = MemoryDatabase(db_path)
    storage = MemoryStorage(db_path, database=db)
    return db, storage, EntityStore(storage)


def test_migration_10_creates_tables(tmp_path: Path) -> None:
    db, _, _ = _make_store(tmp_path)
    assert {"entities", "entity_links"} <= db.table_names()
    assert db.schema_version >= 10


def test_upsert_and_find_by_alias(tmp_path: Path) -> None:
    _, _, store = _make_store(tmp_path)
    ent = Entity(name="Heartbeat", type="projet", aliases=["Heartbeat Monitoring"])
    store.upsert(ent, [0.1, 0.2])

    found = store.find_by_normalized_name("heartbeat monitoring")
    assert [e.id for e in found] == [ent.id]


def test_add_link_dedup_increments_weight(tmp_path: Path) -> None:
    _, _, store = _make_store(tmp_path)
    a = store.upsert(Entity(name="Heartbeat", type="projet"), [0.1])
    b = store.upsert(Entity(name="Supabase", type="outil"), [0.2])

    l1 = store.add_link(EntityLink(src_entity_id=a.id, dst_entity_id=b.id, relation="utilise"))
    l2 = store.add_link(EntityLink(src_entity_id=a.id, dst_entity_id=b.id, relation="utilise"))
    assert l1.id == l2.id
    links = store.list_links(a.id)
    assert len(links) == 1
    assert links[0].weight == 2.0


def test_merge_moves_facts_and_links(tmp_path: Path) -> None:
    _, storage, store = _make_store(tmp_path)
    a = store.upsert(Entity(name="Heartbeat", type="projet"), [0.1])
    b = store.upsert(Entity(name="Heartbeat Monitoring", type="projet"), [0.2])
    c = store.upsert(Entity(name="Supabase", type="outil"), [0.3])

    f_b = Fact(
        subject="Heartbeat Monitoring",
        predicate="chemin",
        object="~/heartbeat",
        text="Heartbeat Monitoring est dans ~/heartbeat",
        entity_id=b.id,
    )
    storage.insert_fact(f_b, [0.4])
    # Lien entre b et a (deviendra auto-lien apres merge) + lien b -> c + lien a -> c
    store.add_link(EntityLink(src_entity_id=b.id, dst_entity_id=a.id, relation="alias_de"))
    store.add_link(EntityLink(src_entity_id=a.id, dst_entity_id=c.id, relation="utilise"))
    store.add_link(EntityLink(src_entity_id=b.id, dst_entity_id=c.id, relation="utilise"))

    store.merge(a.id, b.id)

    facts_a = store.facts_for(a.id)
    assert [f.id for f in facts_a] == [f_b.id]
    assert facts_a[0].entity_id == a.id

    dropped = store.get(b.id)
    assert dropped is not None and dropped.merged_into == a.id

    kept = store.get(a.id)
    assert kept is not None and "Heartbeat Monitoring" in kept.aliases

    active_ids = {e.id for e, _ in store.list_active()}
    assert active_ids == {a.id, c.id}

    links_a = store.list_links(a.id)
    assert len(links_a) == 1
    assert links_a[0].dst_entity_id == c.id
    assert links_a[0].weight == 2.0


def test_archive_fact_sets_reason(tmp_path: Path) -> None:
    _, storage, store = _make_store(tmp_path)
    f = Fact(subject="Tom", predicate="aime", object="cafe", text="Tom aime le cafe")
    storage.insert_fact(f, [0.1])

    store.archive_fact(f.id, "bruit")
    assert storage.list_active_facts() == []
    fetched = storage.get_fact_by_id(f.id)
    assert fetched is not None
    assert fetched.archived_reason == "bruit"
    assert fetched.superseded_by == "bruit"
