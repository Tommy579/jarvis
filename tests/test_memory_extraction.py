import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jarvis_core.memory.embeddings import EmbeddingEngine
from jarvis_core.memory.engine import MemoryEngine
from jarvis_core.memory.schema import MemoryDatabase
from jarvis_core.memory.storage import MemoryStorage
from jarvis_core.memory.wiki import MarkdownWiki


def _make_engine(tmp_path: Path) -> MemoryEngine:
    db_path = tmp_path / "jarvis.db"
    db = MemoryDatabase(db_path)
    storage = MemoryStorage(db_path, database=db)
    wiki = MarkdownWiki(tmp_path / "wiki", auto_git=False)
    return MemoryEngine(storage=storage, wiki=wiki, embedder=EmbeddingEngine(use_fastembed=False))


@dataclass
class _FakeDelta:
    text: str


class _FakeRouter:
    def __init__(self, response_text: str) -> None:
        self.response_text = response_text
        self.seen: list[Any] = []

    async def complete(self, role: str, messages: list[Any], temperature: float = 0.0) -> _FakeDelta:
        self.seen.append((role, messages, temperature))
        return _FakeDelta(text=self.response_text)


def test_contradiction_on_same_entity_archives_old(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path)
    f1 = engine.save_fact(
        "Tom",
        "chemin",
        "~/Documents/heartbeat",
        entity="Heartbeat",
        entity_type="projet",
    )
    f2 = engine.save_fact(
        "Tom",
        "chemin",
        "/home/tom/Documents/projets/heartbeat",
        entity="Heartbeat",
        entity_type="projet",
    )
    active = engine.storage.list_active_facts()
    assert len(active) == 1
    assert active[0][0].id == f2.id

    old = engine.storage.get_fact_by_id(f1.id)
    assert old is not None
    assert old.archived_reason == "remplace"
    assert old.superseded_by == f2.id


def test_paraphrased_subject_maps_to_same_entity(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path)
    payload = {
        "entities": [
            {"name": "Heartbeat", "type": "projet", "aliases": ["Heartbeat Monitoring"]},
        ],
        "facts": [
            {"entity": "heartbeat", "predicate": "langage", "object": "Python", "text": "Heartbeat est en Python"},
            {"entity": "Heartbeat Monitoring", "predicate": "statut", "object": "actif", "text": "Heartbeat Monitoring est actif"},
        ],
    }
    facts = engine.apply_extraction_payload(payload)
    assert len(facts) == 2
    assert facts[0].entity_id is not None
    assert facts[0].entity_id == facts[1].entity_id


def test_apply_payload_creates_links_and_unknown_target_as_sujet(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path)
    payload = {
        "entities": [{"name": "Heartbeat", "type": "projet"}],
        "facts": [{"entity": "Heartbeat", "predicate": "langage", "object": "Python", "text": "Heartbeat utilise Python"}],
        "links": [{"source": "Heartbeat", "relation": "utilise", "target": "Supabase"}],
    }
    engine.apply_extraction_payload(payload)
    hb = engine.entities.find_by_normalized_name("heartbeat")[0]
    sup = engine.entities.find_by_normalized_name("supabase")[0]
    assert sup.type == "sujet"
    links = engine.entities.list_links(hb.id)
    assert len(links) == 1
    assert links[0].relation == "utilise"
    assert links[0].dst_entity_id == sup.id


def test_apply_payload_explicit_remplace(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path)
    old = engine.save_fact("Heartbeat", "port", "8000", entity="Heartbeat", entity_type="projet")
    payload = {
        "facts": [
            {
                "entity": "Heartbeat",
                "predicate": "ecoute_sur",
                "object": "9000",
                "text": "Heartbeat ecoute sur 9000",
                "remplace": old.id,
            }
        ]
    }
    created = engine.apply_extraction_payload(payload)
    assert len(created) == 1
    old_after = engine.storage.get_fact_by_id(old.id)
    assert old_after is not None
    assert old_after.archived_reason == "remplace"


def test_garbage_json_writes_nothing(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path)
    assert engine.apply_extracted_facts_json("pas du json {") == []
    assert engine.storage.list_active_facts() == []


def test_partial_payload_keeps_valid_items(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path)
    raw = json.dumps(
        {
            "facts": [
                {"entity": "Heartbeat", "object": "incomplet"},
                {"entity": "Heartbeat", "predicate": "langage", "object": "Python", "text": "Heartbeat est en Python"},
            ]
        }
    )
    created = engine.apply_extracted_facts_json(raw)
    assert len(created) == 1


def test_legacy_facts_format_still_supported(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path)
    raw = json.dumps(
        {
            "facts": [
                {
                    "subject": "Tom",
                    "predicate": "habite",
                    "object": "Paris",
                    "text": "Tom habite a Paris",
                    "category": "identite",
                    "confidence": 0.95,
                }
            ]
        }
    )
    created = engine.apply_extracted_facts_json(raw)
    assert len(created) == 1
    assert created[0].entity_id is not None


async def test_extraction_prompt_contains_candidate_facts(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path)
    existing = engine.save_fact("Heartbeat", "statut", "en dev", entity="Heartbeat", entity_type="projet")
    fake = _FakeRouter('{"entities":[],"facts":[],"links":[]}')
    await engine.extract_facts_from_turn_async("heartbeat est en prod", "ok", fake)
    assert len(fake.seen) == 1
    prompt_sent = fake.seen[0][1][0].content
    assert existing.id in prompt_sent
