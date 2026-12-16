import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jarvis_core.memory.embeddings import EmbeddingEngine
from jarvis_core.memory.engine import MemoryEngine
from jarvis_core.memory.migrate import migrate_memory
from jarvis_core.memory.schema import MemoryDatabase
from jarvis_core.memory.storage import MemoryStorage
from jarvis_core.memory.wiki import MarkdownWiki
from jarvis_shared.models import Fact


def _make_engine(tmp_path: Path) -> MemoryEngine:
    db_path = tmp_path / "jarvis.db"
    db = MemoryDatabase(db_path)
    storage = MemoryStorage(db_path, database=db)
    wiki = MarkdownWiki(tmp_path / "wiki", auto_git=False)
    return MemoryEngine(storage=storage, wiki=wiki, embedder=EmbeddingEngine(use_fastembed=False))


@dataclass
class _FakeDelta:
    text: str


class _ScriptedRouter:
    def __init__(self, responses: list[str]) -> None:
        self.responses = list(responses)

    async def complete(self, role: str, messages: list[Any], temperature: float = 0.0) -> _FakeDelta:
        text = self.responses.pop(0) if self.responses else "{}"
        return _FakeDelta(text=text)


async def test_migrate_attaches_all_active_facts(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path)
    for i in range(6):
        engine.storage.insert_fact(
            Fact(
                subject="Tom",
                predicate=f"note_{i}",
                object=f"val_{i}",
                text=f"Heartbeat note {i} val_{i}",
            ),
            [0.1],
        )

    res = await migrate_memory(engine, None, tmp_path / "backups", use_llm=False)
    assert res["facts_attached"] == 6
    assert all(f.entity_id is not None for f, _, _ in engine.storage.list_active_facts())


async def test_migrate_idempotent(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path)
    engine.storage.insert_fact(
        Fact(subject="Tom", predicate="ville", object="Paris", text="Tom habite a Paris"),
        [0.1],
    )
    r1 = await migrate_memory(engine, None, None, use_llm=False)
    r2 = await migrate_memory(engine, None, None, use_llm=False)
    assert r1["facts_attached"] == 1
    assert r2["facts_attached"] == 0
    assert r1["entities"] == r2["entities"]
    assert r1["links"] == r2["links"]


async def test_migrate_empty_db(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path)
    res = await migrate_memory(engine, None, None, use_llm=False)
    assert res["facts_attached"] == 0
    assert res["entities"] == 1


async def test_legacy_pages_moved_to_archive_rules_kept(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path)
    (engine.wiki.root_dir / "préférences.md").write_text("# Prefs\n- Cafe\n", encoding="utf-8")
    (engine.wiki.root_dir / "rules.md").write_text("# Regles\n- Garde\n", encoding="utf-8")

    res = await migrate_memory(engine, None, None, use_llm=False)
    assert res["pages_archived"] >= 1
    assert (engine.wiki.root_dir / "_archive" / "préférences.md").is_file()
    assert not (engine.wiki.root_dir / "préférences.md").exists()
    assert (engine.wiki.root_dir / "rules.md").read_text(encoding="utf-8") == "# Regles\n- Garde\n"


async def test_heartbeat_single_entity_with_llm(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path)
    facts: list[Fact] = []
    for i in range(6):
        f = Fact(
            subject="Tom",
            predicate="chemin" if i < 3 else f"detail_{i}",
            object=f"~/hb_{i}",
            text=f"Heartbeat chemin ~/hb_{i}" if i < 3 else f"Heartbeat detail {i}",
        )
        engine.storage.insert_fact(f, engine.embedder.embed(f.text))
        facts.append(f)

    classification = {f.id: {"entity": "Heartbeat", "type": "projet"} for f in facts}
    review = {
        "doublons": [],
        "contradictions": [{"garder": facts[2].id, "archiver": [facts[0].id, facts[1].id]}],
        "resume": "Heartbeat est un projet de monitoring.",
    }
    router = _ScriptedRouter(
        [
            json.dumps(classification),
            json.dumps(review),
        ]
    )
    res = await migrate_memory(engine, router, None, use_llm=True)
    assert res["facts_attached"] == 6

    hb_entities = engine.entities.find_by_normalized_name("heartbeat")
    assert len(hb_entities) == 1
    active_paths = [f for f in engine.entities.facts_for(hb_entities[0].id) if f.predicate == "chemin"]
    assert len(active_paths) == 1
    assert active_paths[0].id == facts[2].id
