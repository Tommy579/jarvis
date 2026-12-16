from pathlib import Path

from jarvis_core.memory.embeddings import EmbeddingEngine
from jarvis_core.memory.engine import MemoryEngine
from jarvis_core.memory.schema import MemoryDatabase
from jarvis_core.memory.storage import MemoryStorage
from jarvis_core.memory.wiki import MarkdownWiki
from jarvis_shared.models import EntityLink, Sensitivity


def _make_engine(tmp_path: Path) -> MemoryEngine:
    db_path = tmp_path / "jarvis.db"
    db = MemoryDatabase(db_path)
    storage = MemoryStorage(db_path, database=db)
    wiki = MarkdownWiki(tmp_path / "wiki", auto_git=False)
    return MemoryEngine(storage=storage, wiki=wiki, embedder=EmbeddingEngine(use_fastembed=False))


def test_block_contains_entity_card_and_neighbors(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path)
    engine.save_fact(
        "Heartbeat",
        "statut",
        "en production",
        text="Heartbeat est en production",
        entity="Heartbeat",
        entity_type="projet",
    )
    hb = engine.entities.find_by_normalized_name("heartbeat")[0]
    sup = engine.resolver.resolve("Supabase", type="outil")
    engine.entities.add_link(EntityLink(src_entity_id=hb.id, dst_entity_id=sup.id, relation="utilise"))

    block, _, _ = engine.build_memory_block("où en est heartbeat ?", provider_trusted=False)
    assert "#### Heartbeat" in block
    assert "Supabase" in block


def test_block_max_four_cards(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path)
    for idx in range(7):
        name = f"ProjetAlpha{idx}"
        engine.save_fact(
            name,
            "description",
            f"projetalpha{idx} test",
            text=f"{name} est un projetalpha",
            entity=name,
            entity_type="projet",
        )
    block, _, _ = engine.build_memory_block("projetalpha", provider_trusted=False)
    assert block.count("#### ") <= 4


def test_profile_capped_3200_chars(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path)
    for i in range(200):
        engine.save_fact(
            "Tom",
            f"detail_{i}",
            "valeur_" + ("x" * 60),
            text=f"Tom detail {i} " + ("x" * 60),
        )
    _, profile_section, _ = engine.build_memory_block("Tom", provider_trusted=False)
    assert len(profile_section) <= 3200


def test_tres_prive_fact_and_entity_hidden_when_untrusted(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path)
    hb = engine.resolver.resolve("Heartbeat", type="projet")
    secret_ent = engine.resolver.resolve(
        "DossierMedical", type="sujet", sensitivity=Sensitivity.HIGHLY_PRIVATE
    )
    engine.entities.add_link(
        EntityLink(src_entity_id=hb.id, dst_entity_id=secret_ent.id, relation="lie_a")
    )
    engine.save_fact(
        "Heartbeat",
        "statut",
        "actif",
        text="Heartbeat est actif",
        entity="Heartbeat",
        entity_type="projet",
    )
    engine.save_fact(
        "Heartbeat",
        "secret",
        "token_secret_xyz",
        text="Heartbeat secret token_secret_xyz",
        entity="Heartbeat",
        entity_type="projet",
        sensitivity=Sensitivity.HIGHLY_PRIVATE,
    )

    block, _, _ = engine.build_memory_block("heartbeat", provider_trusted=False)
    assert "DossierMedical" not in block
    assert "token_secret_xyz" not in block


def test_assemble_context_under_budget(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path)
    for i in range(150):
        engine.save_fact(
            "Tom",
            f"pref_{i}",
            "longue valeur " + ("z" * 80),
            text=f"Tom pref {i} " + ("z" * 80),
        )
    msgs = engine.assemble_context(query="Tom", history=[])
    system_chars = sum(len(m.content) for m in msgs[:2])
    assert system_chars <= engine.TOKEN_BUDGET * 4
