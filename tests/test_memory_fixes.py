"""Correctifs de la revue memoire : contradictions, liens Obsidian, jardinier, confidentialite, migration."""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jarvis_core.memory.embeddings import EmbeddingEngine
from jarvis_core.memory.engine import MemoryEngine
from jarvis_core.memory.gardener import MemoryGardener
from jarvis_core.memory.migrate import migrate_memory
from jarvis_core.memory.schema import MemoryDatabase
from jarvis_core.memory.storage import MemoryStorage
from jarvis_core.memory.vault import VaultWriter
from jarvis_core.memory.wiki import MarkdownWiki
from jarvis_shared.models import Entity, EntityLink, Fact, Sensitivity


def _make_engine(tmp_path: Path) -> MemoryEngine:
    db_path = tmp_path / "jarvis.db"
    db = MemoryDatabase(db_path)
    storage = MemoryStorage(db_path, database=db)
    wiki = MarkdownWiki(tmp_path / "wiki", auto_git=False)
    return MemoryEngine(storage=storage, wiki=wiki, embedder=EmbeddingEngine(use_fastembed=False))


@dataclass
class _FakeDelta:
    text: str


class _Router:
    def __init__(self, responses: list[Any] | None = None, trusted: bool = False) -> None:
        self.responses = list(responses or [])
        self.prompts: list[str] = []
        self.trusted = trusted

    def is_role_provider_trusted_for_highly_private(self, role: str) -> bool:
        return self.trusted

    async def complete(
        self, role: str, messages: list[Any], temperature: float = 0.0
    ) -> _FakeDelta:
        self.prompts.append(messages[0].content)
        item = (
            self.responses.pop(0)
            if self.responses
            else '{"doublons":[],"contradictions":[],"resume":"ok"}'
        )
        if isinstance(item, Exception):
            raise item
        return _FakeDelta(text=str(item))


# --- 1. Contradictions : seuls les predicats a valeur unique remplacent ---


def test_multi_valued_predicate_keeps_both_values(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path)
    f1 = engine.save_fact("Tom", "utilise", "le navigateur Chromium")
    f2 = engine.save_fact("Tom", "utilise", "Moodle")
    active = {f.id for f, _, _ in engine.storage.list_active_facts()}
    assert {f1.id, f2.id} <= active


def test_single_valued_predicate_still_replaces(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path)
    old = engine.save_fact("Tom", "port", "8000", entity="Heartbeat", entity_type="projet")
    new = engine.save_fact("Tom", "port", "4321", entity="Heartbeat", entity_type="projet")
    reloaded = engine.storage.get_fact_by_id(old.id)
    assert reloaded is not None and reloaded.superseded_by == new.id
    assert reloaded.archived_reason == "remplace"


def test_single_valued_detection() -> None:
    assert MemoryEngine.is_single_valued_predicate("habite_a")
    assert MemoryEngine.is_single_valued_predicate("est situé dans")
    assert MemoryEngine.is_single_valued_predicate("chemin")
    assert not MemoryEngine.is_single_valued_predicate("utilise")
    assert not MemoryEngine.is_single_valued_predicate("aime")
    assert not MemoryEngine.is_single_valued_predicate("étudie")


def test_explicit_replace_restricted_to_same_entity(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path)
    other = engine.save_fact("Tom", "aime", "le jazz")
    engine.save_fact(
        "Tom", "langage", "Python", entity="Heartbeat", entity_type="projet", replaces=other.id
    )
    reloaded = engine.storage.get_fact_by_id(other.id)
    assert reloaded is not None and reloaded.superseded_by is None


# --- 2. Liens Obsidian vers le vrai nom de fichier ---


def _entity(engine: MemoryEngine, name: str, etype: str) -> Entity:
    ent = Entity(name=name, type=etype)  # type: ignore[arg-type]
    engine.entities.upsert(ent, [0.1])
    return ent


def test_wikilinks_point_to_sanitized_and_suffixed_files(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path)
    hb = _entity(engine, "Heartbeat", "projet")
    weird = _entity(engine, "Projet: A/B", "projet")
    x1 = _entity(engine, "X", "sujet")
    x2 = _entity(engine, "X", "sujet")
    for target in (weird, x1, x2):
        engine.entities.add_link(
            EntityLink(src_entity_id=hb.id, dst_entity_id=target.id, relation="lie a")
        )
    VaultWriter(engine.wiki, engine.entities).write_all()
    root = engine.wiki.root_dir
    page = (root / "Projets" / "Heartbeat.md").read_text(encoding="utf-8")
    assert "[[Projet A B|Projet: A/B]]" in page
    assert "[[X]]" in page
    assert "[[X (sujet)|X]]" in page
    assert (root / "Sujets" / "X (sujet).md").is_file()
    index = (root / "index.md").read_text(encoding="utf-8")
    assert "[[Projet A B|Projet: A/B]]" in index


def test_same_basename_in_two_folders_uses_path(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path)
    hb = _entity(engine, "Heartbeat", "projet")
    mars_lieu = _entity(engine, "Mars", "lieu")
    mars_sujet = _entity(engine, "Mars", "sujet")
    for target in (mars_lieu, mars_sujet):
        engine.entities.add_link(
            EntityLink(src_entity_id=hb.id, dst_entity_id=target.id, relation="parle de")
        )
    VaultWriter(engine.wiki, engine.entities).write_all()
    page = (engine.wiki.root_dir / "Projets" / "Heartbeat.md").read_text(encoding="utf-8")
    assert "[[Lieux/Mars|Mars]]" in page
    assert "[[Sujets/Mars|Mars]]" in page


# --- 3. Jardinier : rien n'est oublie au-dela du plafond ---


def _project_with_fact(engine: MemoryEngine, name: str) -> Entity:
    ent = engine.resolver.resolve(name, type="projet")
    engine.storage.insert_fact(
        Fact(subject=ent.name, predicate="p", object="o", text=f"{name} p o", entity_id=ent.id),
        [0.1],
    )
    return ent


async def test_entities_beyond_cap_reviewed_on_next_runs(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path)
    for name in ("Alpha", "Bravo", "Charlie", "Delta", "Echo"):
        _project_with_fact(engine, name)
    router = _Router()
    gardener = MemoryGardener(engine, max_entities=2)
    await gardener.run(router)
    await gardener.run(router)
    await gardener.run(router)
    reviewed = [p for p in router.prompts if p.startswith("Revue de la fiche")]
    names = {p.split("'")[1] for p in reviewed}
    assert names == {"Alpha", "Bravo", "Charlie", "Delta", "Echo"}
    await gardener.run(router)
    assert len([p for p in router.prompts if p.startswith("Revue de la fiche")]) == 5


async def test_failed_entity_retried_next_run(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path)
    _project_with_fact(engine, "Alpha")
    router = _Router([RuntimeError("down")])
    gardener = MemoryGardener(engine)
    first = await gardener.run(router)
    assert first["skipped_entities"] == 1
    second = await gardener.run(router)
    assert second["summaries_rewritten"] == 1


# --- 4. Fusions : pas de redemande des paires refusees, pas de faux candidats ---


async def test_rejected_merge_pair_not_asked_again(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path)
    e1 = Entity(name="Heartbeat", type="projet")
    e2 = Entity(name="Heartbeat App", type="projet")
    engine.entities.upsert(e1, [0.1])
    engine.entities.upsert(e2, [0.2])
    router = _Router(['{"meme_entite": false}'])
    await MemoryGardener(engine).run(router, full=True)
    await MemoryGardener(engine).run(router, full=True)
    merge_prompts = [p for p in router.prompts if p.startswith("Ces deux fiches")]
    assert len(merge_prompts) == 1


async def test_substring_inside_word_is_not_merge_candidate(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path)
    engine.entities.upsert(Entity(name="App", type="outil"), [1.0, 0.0])
    engine.entities.upsert(Entity(name="WhatsApp", type="outil"), [0.0, 1.0])
    router = _Router()
    await MemoryGardener(engine).run(router, full=True)
    assert not [p for p in router.prompts if p.startswith("Ces deux fiches")]


async def test_unmodified_pairs_not_compared_incrementally(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path)
    engine.entities.upsert(Entity(name="Heartbeat", type="projet"), [0.1])
    engine.entities.upsert(Entity(name="Heartbeat App", type="projet"), [0.2])
    router = _Router(['{"meme_entite": false}'])
    await MemoryGardener(engine).run(router)
    first_count = len(router.prompts)
    await MemoryGardener(engine).run(router)
    assert len(router.prompts) == first_count


# --- 5. Candidats : pas de correspondance au milieu d'un mot ---


def test_short_entity_name_not_matched_inside_word(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path)
    ia = Entity(name="IA", type="sujet")
    engine.entities.upsert(ia, [1.0, 0.0])  # vecteur incompatible : seule la mention compte
    inside = engine.resolver.candidates("un repas familial via le centre")
    assert ia.id not in {e.id for e in inside}
    direct = engine.resolver.candidates("je bosse sur l'IA ce soir")
    assert ia.id in {e.id for e in direct}
    block = engine.build_memory_block("un repas familial via le centre")[0]
    assert "#### IA" not in block


# --- 6. Confidentialite : rien de tres_prive vers un fournisseur non fiable ---


async def test_gardener_hides_tres_prive_facts_from_untrusted_provider(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path)
    ent = engine.resolver.resolve("Sante", type="sujet")
    engine.storage.insert_fact(
        Fact(subject="Sante", predicate="p", object="o", text="Fait banal sante", entity_id=ent.id),
        [0.1],
    )
    engine.storage.insert_fact(
        Fact(
            subject="Sante",
            predicate="diagnostic",
            object="secret",
            text="Diagnostic SECRET-XYZ",
            entity_id=ent.id,
            sensitivity=Sensitivity.HIGHLY_PRIVATE,
        ),
        [0.1],
    )
    router = _Router(trusted=False)
    await MemoryGardener(engine).run(router, full=True)
    assert router.prompts
    assert all("SECRET-XYZ" not in p for p in router.prompts)

    trusted = _Router(trusted=True)
    await MemoryGardener(engine).run(trusted, full=True)
    assert any("SECRET-XYZ" in p for p in trusted.prompts)


async def test_extraction_prompt_hides_tres_prive_candidate_facts(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path)
    ent = engine.resolver.resolve("Heartbeat", type="projet")
    engine.storage.insert_fact(
        Fact(
            subject="Heartbeat",
            predicate="cle",
            object="x",
            text="Cle SECRET-ABC",
            entity_id=ent.id,
            sensitivity=Sensitivity.HIGHLY_PRIVATE,
        ),
        [0.1],
    )
    router = _Router(['{"entities":[],"facts":[],"links":[]}'])
    await engine.extract_facts_from_turn_async("heartbeat est en prod", "ok", router)
    assert "SECRET-ABC" not in router.prompts[0]


async def test_migration_hides_tres_prive_from_untrusted_provider(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path)
    engine.storage.insert_fact(
        Fact(
            subject="Tom",
            predicate="diagnostic",
            object="secret",
            text="Diagnostic SECRET-MIG",
            sensitivity=Sensitivity.HIGHLY_PRIVATE,
        ),
        [0.1],
    )
    router = _Router(trusted=False)
    res = await migrate_memory(engine, router, None, use_llm=True)
    assert res["facts_attached"] == 1
    assert all("SECRET-MIG" not in p for p in router.prompts)


# --- 7. Migration : les liens sont crees ---


async def test_migration_creates_links_from_classification(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path)
    fact = Fact(
        subject="Tom",
        predicate="stack",
        object="Supabase",
        text="Le projet Heartbeat repose sur Supabase et Docker",
    )
    engine.storage.insert_fact(fact, [0.1])
    classification = {
        fact.id: {
            "entity": "Heartbeat",
            "type": "projet",
            "liens": [
                {"relation": "utilise", "cible": "Supabase", "type": "outil"},
                {"relation": "utilise", "cible": "Docker", "type": "outil"},
            ],
        }
    }
    router = _Router([json.dumps(classification)])
    res = await migrate_memory(engine, router, None, use_llm=True)
    assert res["links"] == 2
    hb = engine.entities.find_by_normalized_name("heartbeat")[0]
    targets = {
        engine.entities.get(lnk.dst_entity_id).name  # type: ignore[union-attr]
        for lnk in engine.entities.list_links(hb.id)
    }
    assert targets == {"Supabase", "Docker"}
    supabase = engine.entities.find_by_normalized_name("supabase")[0]
    assert supabase.type == "outil"


# --- 8. use_count : seuls les faits montres comptent ---


def test_only_displayed_facts_marked_used(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path)
    facts = [
        engine.save_fact(
            "Tom",
            f"detail{i}",
            f"valeur{i}",
            text=f"Heartbeat {word}",
            entity="Heartbeat",
            entity_type="projet",
            importance=0.9 - i * 0.1,
        )
        for i, word in enumerate(
            ["Python", "Docker", "Supabase", "Astro", "Postgres", "Node", "Caddy", "Grafana"]
        )
    ]
    assert len({f.id for f in facts}) == 8
    engine.build_memory_block("heartbeat")
    counts = {
        r["id"]: int(r["use_count"])
        for r in engine.storage._fetchall("SELECT id, use_count FROM facts")
    }
    shown = [f.id for f in facts[:6]]
    hidden = [f.id for f in facts[6:]]
    assert all(counts[fid] == 1 for fid in shown)
    assert all(counts[fid] == 0 for fid in hidden)


# --- 9. Fiches vides : ni page ni noeud du graphe ---


def test_orphan_entities_hidden_from_vault_and_graph(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path)
    engine.resolver.ensure_self()
    orphan = _entity(engine, "Contact Sans Fait", "personne")
    with_fact = engine.resolver.resolve("Heartbeat", type="projet")
    engine.save_fact("Tom", "langage", "Python", entity="Heartbeat", entity_type="projet")
    linked_only = _entity(engine, "Supabase", "outil")
    engine.entities.add_link(
        EntityLink(src_entity_id=with_fact.id, dst_entity_id=linked_only.id, relation="utilise")
    )

    VaultWriter(engine.wiki, engine.entities).write_all()
    root = engine.wiki.root_dir
    assert (root / "Tom.md").is_file()
    assert (root / "Projets" / "Heartbeat.md").is_file()
    assert (root / "Outils" / "Supabase.md").is_file()
    assert not (root / "Personnes" / "Contact Sans Fait.md").exists()
    assert "Contact Sans Fait" not in (root / "index.md").read_text(encoding="utf-8")

    graph = engine.graph_snapshot()
    names = {n.name for n in graph.nodes}
    assert {"Heartbeat", "Supabase"} <= names
    assert orphan.name not in names


def test_incoming_links_shown_with_direction(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path)
    tom = engine.resolver.ensure_self()
    hb = engine.resolver.resolve("Heartbeat", type="projet")
    engine.save_fact("Tom", "langage", "Python", entity="Heartbeat", entity_type="projet")
    engine.entities.add_link(
        EntityLink(src_entity_id=tom.id, dst_entity_id=hb.id, relation="travaille_sur")
    )
    VaultWriter(engine.wiki, engine.entities).write_all()
    hb_page = (engine.wiki.root_dir / "Projets" / "Heartbeat.md").read_text(encoding="utf-8")
    tom_page = (engine.wiki.root_dir / "Tom.md").read_text(encoding="utf-8")
    assert "- travaille_sur → [[Heartbeat]]" in tom_page
    assert "- ← [[Tom]] (travaille_sur)" in hb_page
    block = engine.build_memory_block("heartbeat")[0]
    assert "← travaille_sur : Tom" in block


def test_private_fact_does_not_hide_existing_entity(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path)
    engine.save_fact("Tom", "port", "4321", entity="Heartbeat", entity_type="projet")
    engine.save_fact(
        "Tom",
        "cle",
        "x",
        text="SECRET-HB",
        entity="Heartbeat",
        entity_type="projet",
        sensitivity=Sensitivity.HIGHLY_PRIVATE,
    )
    hb = engine.entities.find_by_normalized_name("heartbeat")[0]
    assert hb.sensitivity == Sensitivity.NORMAL
    assert hb.id in {e.id for e in engine.entities.list_visible()}
    card = engine.entity_card(hb.id)
    assert card is not None and all("SECRET-HB" not in f.text for f in card.facts)


def test_entity_created_by_private_fact_stays_private(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path)
    engine.save_fact(
        "Tom",
        "diagnostic",
        "x",
        entity="CliniqueSecrete",
        entity_type="lieu",
        sensitivity=Sensitivity.HIGHLY_PRIVATE,
    )
    ent = engine.entities.find_by_normalized_name("cliniquesecrete")[0]
    assert ent.sensitivity == Sensitivity.HIGHLY_PRIVATE
