import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jarvis_core.memory.embeddings import EmbeddingEngine
from jarvis_core.memory.engine import MemoryEngine
from jarvis_core.memory.schema import MemoryDatabase
from jarvis_core.memory.storage import MemoryStorage
from jarvis_core.memory.triage import triage_memory
from jarvis_core.memory.wiki import MarkdownWiki
from jarvis_shared.models import EntityLink, Fact, Sensitivity


def _make_engine(tmp_path: Path) -> MemoryEngine:
    db_path = tmp_path / "jarvis.db"
    db = MemoryDatabase(db_path)
    storage = MemoryStorage(db_path, database=db)
    wiki = MarkdownWiki(tmp_path / "wiki", auto_git=False)
    return MemoryEngine(storage=storage, wiki=wiki, embedder=EmbeddingEngine(use_fastembed=False))


@dataclass
class _FakeDelta:
    text: str


class _TriageRouter:
    def __init__(self, decisions: dict[str, str]) -> None:
        self.decisions = decisions
        self.prompts: list[str] = []

    async def complete(
        self, role: str, messages: list[Any], temperature: float = 0.0, **kwargs: Any
    ) -> _FakeDelta:
        _ = (role, temperature, kwargs)
        self.prompts.append(messages[0].content)
        if "meme_entite" in messages[0].content:
            return _FakeDelta(text='{"meme_entite": false}')
        return _FakeDelta(text=json.dumps({"decisions": self.decisions}))


async def test_triage_keeps_protected_archives_noise_and_upgrades_private(
    tmp_path: Path,
) -> None:
    engine = _make_engine(tmp_path)
    self_ent = engine.resolver.ensure_self()
    proj = engine.resolver.resolve("Jarvis", type="projet")
    orphan_person = engine.resolver.resolve("BenoitBruit", type="personne")
    engine.entities.add_link(
        EntityLink(src_entity_id=self_ent.id, dst_entity_id=orphan_person.id, relation="connu")
    )

    f_onb = Fact(
        subject="Tom",
        predicate="fuseau",
        object="Europe/Paris",
        text="Tom habite en Europe/Paris",
        source="onboarding",
        entity_id=self_ent.id,
    )
    f_keep = Fact(
        subject="Jarvis",
        predicate="stack",
        object="Python",
        text="Jarvis est code en Python",
        source="conversation_extraction",
        entity_id=proj.id,
    )
    f_noise = Fact(
        subject="BenoitBruit",
        predicate="bus",
        object="ligne 1",
        text="BenoitBruit a pris le bus 1 mardi",
        source="conversation_extraction",
        entity_id=orphan_person.id,
    )
    f_err = Fact(
        subject="Tom",
        predicate="faux",
        object="absurde",
        text="Tom est ne en 1850",
        source="conversation_extraction",
        entity_id=self_ent.id,
    )
    f_priv = Fact(
        subject="Tom",
        predicate="sante",
        object="genou",
        text="Tom a une tendinite au genou",
        source="conversation_extraction",
        entity_id=self_ent.id,
    )
    for f in (f_onb, f_keep, f_noise, f_err, f_priv):
        engine.storage.insert_fact(f, [0.1])

    router = _TriageRouter(
        {
            f_onb.id: "bruit",  # Ne doit JAMAIS etre archive car source=onboarding
            f_keep.id: "keep",
            f_noise.id: "bruit",
            f_err.id: "errone",
            f_priv.id: "tres_prive",
        }
    )

    stats = await triage_memory(engine, router, backup_dir=tmp_path / "backups")
    assert stats["facts_before"] == 5
    assert stats["facts_after"] == 3
    assert stats["archived_bruit"] == 1
    assert stats["archived_errone"] == 1
    assert stats["upgraded_tres_prive"] == 1
    assert stats["orphans_pruned"] == 1

    # Onboarding intact
    assert engine.storage.get_fact_by_id(f_onb.id).superseded_by is None  # type: ignore[union-attr]
    # Bruit & erreur archives
    assert engine.storage.get_fact_by_id(f_noise.id).archived_reason == "bruit"  # type: ignore[union-attr]
    assert engine.storage.get_fact_by_id(f_err.id).archived_reason == "bruit"  # type: ignore[union-attr]
    # Tres prive protege et absent d'Obsidian
    priv_after = engine.storage.get_fact_by_id(f_priv.id)
    assert priv_after is not None and priv_after.sensitivity == Sensitivity.HIGHLY_PRIVATE
    for md in engine.wiki.root_dir.rglob("*.md"):
        content = md.read_text(encoding="utf-8")
        assert "tendinite" not in content
        assert "BenoitBruit" not in content
