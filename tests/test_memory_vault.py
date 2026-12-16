from pathlib import Path

from jarvis_core.memory.entities import EntityStore
from jarvis_core.memory.schema import MemoryDatabase
from jarvis_core.memory.storage import MemoryStorage
from jarvis_core.memory.vault import GENERATED_BANNER, VaultWriter
from jarvis_core.memory.wiki import MarkdownWiki
from jarvis_shared.models import Entity, EntityLink, Fact, Sensitivity


def _make_vault(tmp_path: Path) -> tuple[MarkdownWiki, EntityStore, VaultWriter]:
    db_path = tmp_path / "jarvis.db"
    db = MemoryDatabase(db_path)
    storage = MemoryStorage(db_path, database=db)
    store = EntityStore(storage)
    wiki = MarkdownWiki(tmp_path / "wiki", auto_git=False)
    return wiki, store, VaultWriter(wiki, store)


def _with_fact(store: EntityStore, entity: Entity) -> Entity:
    """Les fiches sans fait ni lien ne sont pas ecrites : on leur en donne un."""
    store.storage.insert_fact(
        Fact(
            subject=entity.name,
            predicate="note",
            object="x",
            text=f"{entity.name} note",
            entity_id=entity.id,
        ),
        [0.1],
    )
    return entity


def test_page_has_frontmatter_banner_and_wikilinks(tmp_path: Path) -> None:
    wiki, store, writer = _make_vault(tmp_path)
    hb = store.upsert(Entity(name="Heartbeat", type="projet"), [0.1])
    sup = store.upsert(Entity(name="Supabase", type="outil"), [0.2])
    store.add_link(EntityLink(src_entity_id=hb.id, dst_entity_id=sup.id, relation="utilise"))

    writer.write_all()
    page = (wiki.root_dir / "Projets" / "Heartbeat.md").read_text(encoding="utf-8")
    assert "generated: jarvis" in page
    assert GENERATED_BANNER in page
    assert "[[Supabase]]" in page


def test_unsafe_and_colliding_names(tmp_path: Path) -> None:
    wiki, store, writer = _make_vault(tmp_path)
    _with_fact(store, store.upsert(Entity(name="Projet: A/B", type="projet"), [0.1]))
    _with_fact(store, store.upsert(Entity(name="Mars", type="lieu"), [0.2]))
    _with_fact(store, store.upsert(Entity(name="Mars", type="sujet"), [0.3]))
    _with_fact(store, store.upsert(Entity(name="X", type="sujet"), [0.4]))
    _with_fact(store, store.upsert(Entity(name="X", type="sujet"), [0.5]))

    res = writer.write_all()
    assert res["written"] == 5
    root = wiki.root_dir.resolve()
    md_files = [p for p in root.rglob("*.md") if p.name not in {"rules.md", "index.md"}]
    assert len(md_files) == 5
    for p in md_files:
        assert p.resolve().is_relative_to(root)


def test_tres_prive_never_written(tmp_path: Path) -> None:
    wiki, store, writer = _make_vault(tmp_path)
    hb = store.upsert(Entity(name="Heartbeat", type="projet"), [0.1])
    sec = store.upsert(
        Entity(name="SecretClinique", type="sujet", sensitivity=Sensitivity.HIGHLY_PRIVATE), [0.2]
    )
    store.add_link(EntityLink(src_entity_id=hb.id, dst_entity_id=sec.id, relation="lie_a"))
    store.storage.insert_fact(
        Fact(
            subject="Heartbeat",
            predicate="secret",
            object="donnee_sensible_123",
            text="Heartbeat secret donnee_sensible_123",
            entity_id=hb.id,
            sensitivity=Sensitivity.HIGHLY_PRIVATE,
        ),
        [0.1],
    )

    writer.write_all()
    for p in wiki.root_dir.rglob("*.md"):
        content = p.read_text(encoding="utf-8")
        assert "SecretClinique" not in content
        assert "donnee_sensible_123" not in content


def test_rules_md_untouched_and_stale_pages_removed(tmp_path: Path) -> None:
    wiki, store, writer = _make_vault(tmp_path)
    rules_path = wiki.root_dir / "rules.md"
    rules_path.write_text("# Regles perso\n- Ne pas toucher\n", encoding="utf-8")

    e1 = _with_fact(store, store.upsert(Entity(name="Alpha", type="projet"), [0.1]))
    e2 = _with_fact(store, store.upsert(Entity(name="Beta", type="projet"), [0.2]))
    writer.write_all()
    assert (wiki.root_dir / "Projets" / "Beta.md").exists()

    store.merge(e1.id, e2.id)
    res = writer.write_all()
    assert res["removed"] == 1
    assert not (wiki.root_dir / "Projets" / "Beta.md").exists()
    assert rules_path.read_text(encoding="utf-8") == "# Regles perso\n- Ne pas toucher\n"


def test_journal_prepends_entry(tmp_path: Path) -> None:
    wiki, _, writer = _make_vault(tmp_path)
    writer.write_all(journal_entry="Premiere entree")
    writer.write_all(journal_entry="Deuxieme entree")
    journal = (wiki.root_dir / "journal.md").read_text(encoding="utf-8")
    assert journal.index("Deuxieme entree") < journal.index("Premiere entree")
