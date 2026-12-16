import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from jarvis_core.memory.embeddings import EmbeddingEngine
from jarvis_core.memory.engine import MemoryEngine
from jarvis_core.memory.gardener import MemoryGardener
from jarvis_core.memory.schema import MemoryDatabase
from jarvis_core.memory.storage import MemoryStorage
from jarvis_core.memory.wiki import MarkdownWiki
from jarvis_shared.models import Entity, Fact


def _make_engine(tmp_path: Path) -> MemoryEngine:
    db_path = tmp_path / "jarvis.db"
    db = MemoryDatabase(db_path)
    storage = MemoryStorage(db_path, database=db)
    wiki = MarkdownWiki(tmp_path / "wiki", auto_git=False)
    return MemoryEngine(storage=storage, wiki=wiki, embedder=EmbeddingEngine(use_fastembed=False))


@dataclass
class _FakeDelta:
    text: str


class _QueuedRouter:
    def __init__(self, responses: list[Any]) -> None:
        self.responses = list(responses)
        self.calls = 0

    async def complete(self, role: str, messages: list[Any], temperature: float = 0.0) -> _FakeDelta:
        self.calls += 1
        item = self.responses.pop(0) if self.responses else "{}"
        if isinstance(item, Exception):
            raise item
        return _FakeDelta(text=str(item))


async def test_review_archives_duplicates_and_contradictions_and_rewrites_summary(
    tmp_path: Path,
) -> None:
    engine = _make_engine(tmp_path)
    hb = engine.resolver.resolve("Heartbeat", type="projet")
    f_dup1 = Fact(
        subject="Heartbeat", predicate="langage", object="Python", text="Heartbeat utilise Python", entity_id=hb.id
    )
    f_dup2 = Fact(
        subject="Heartbeat", predicate="stack", object="Python 3.12", text="Heartbeat tourne sous Python", entity_id=hb.id
    )
    f_old = Fact(
        subject="Heartbeat", predicate="port", object="8000", text="Heartbeat sur port 8000", entity_id=hb.id
    )
    f_new = Fact(
        subject="Heartbeat", predicate="ecoute", object="9000", text="Heartbeat sur port 9000", entity_id=hb.id
    )
    for f in (f_dup1, f_dup2, f_old, f_new):
        engine.storage.insert_fact(f, engine.embedder.embed(f.text))

    router = _QueuedRouter(
        [
            json.dumps(
                {
                    "doublons": [f_dup2.id],
                    "contradictions": [{"garder": f_new.id, "archiver": [f_old.id]}],
                    "resume": "Heartbeat est un projet Python sur le port 9000.",
                }
            )
        ]
    )
    res = await MemoryGardener(engine).run(router)
    assert res["archived_duplicates"] == 1
    assert res["archived_contradictions"] == 1
    assert res["summaries_rewritten"] == 1
    active_ids = {f.id for f in engine.entities.facts_for(hb.id)}
    assert active_ids == {f_dup1.id, f_new.id}
    hb_after = engine.entities.get(hb.id)
    assert hb_after is not None and "port 9000" in hb_after.summary


async def test_router_failure_skips_entity_and_changes_nothing(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path)
    hb = engine.resolver.resolve("Heartbeat", type="projet")
    hb.summary = "Resume initial"
    engine.entities.upsert(hb, [0.1])
    f1 = Fact(subject="Heartbeat", predicate="statut", object="actif", text="Heartbeat est actif", entity_id=hb.id)
    engine.storage.insert_fact(f1, [0.1])

    done_called: list[dict[str, int]] = []
    router = _QueuedRouter([RuntimeError("LLM down")])
    res = await MemoryGardener(engine).run(router, on_done=done_called.append)
    assert res["skipped_entities"] == 1
    assert len(done_called) == 1
    assert [f.id for f in engine.entities.facts_for(hb.id)] == [f1.id]
    hb_after = engine.entities.get(hb.id)
    assert hb_after is not None and hb_after.summary == "Resume initial"


async def test_noise_archived_only_when_all_three_conditions(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path)
    now = datetime.now(timezone.utc)
    old_ts = (now - timedelta(days=61)).isoformat()
    recent_ts = (now - timedelta(days=10)).isoformat()

    f_noise = Fact(
        subject="Tom", predicate="a", object="b", text="bruit ancien", importance=0.2, created_at=old_ts, updated_at=old_ts
    )
    f_used = Fact(
        subject="Tom", predicate="c", object="d", text="utilise ancien", importance=0.2, created_at=old_ts, updated_at=old_ts
    )
    f_recent = Fact(
        subject="Tom", predicate="e", object="f", text="recent faible", importance=0.2, created_at=recent_ts, updated_at=recent_ts
    )
    for f in (f_noise, f_used, f_recent):
        engine.storage.insert_fact(f, [0.1])
    engine.storage.mark_fact_used(f_used.id)

    res = await MemoryGardener(engine).run(None, now=now)
    assert res["archived_noise"] == 1
    assert engine.storage.get_fact_by_id(f_noise.id).archived_reason == "bruit"  # type: ignore[union-attr]
    assert engine.storage.get_fact_by_id(f_used.id).superseded_by is None  # type: ignore[union-attr]
    assert engine.storage.get_fact_by_id(f_recent.id).superseded_by is None  # type: ignore[union-attr]


async def test_entity_merge_confirmed_by_model(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path)
    e1 = Entity(name="Heartbeat", type="projet", mention_count=5)
    e2 = Entity(name="Heartbeat App", type="projet", mention_count=1)
    engine.entities.upsert(e1, [0.1])
    engine.entities.upsert(e2, [0.1])

    router = _QueuedRouter(['{"meme_entite": true}', "{}"])
    res = await MemoryGardener(engine).run(router)
    assert res["merged_entities"] == 1
    assert engine.entities.get(e2.id).merged_into == e1.id  # type: ignore[union-attr]


async def test_cap_limits_reviewed_entities(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path)
    for idx in range(5):
        ent = engine.resolver.resolve(f"Proj{idx}", type="projet")
        engine.storage.insert_fact(
            Fact(subject=ent.name, predicate="p", object="o", text=f"Proj{idx} p o", entity_id=ent.id),
            [0.1],
        )

    router = _QueuedRouter(['{"doublons":[],"contradictions":[],"resume":"ok"}'] * 5)
    await MemoryGardener(engine, max_entities=2).run(router)
    assert router.calls == 2


async def test_incremental_uses_last_garden_at(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path)
    ent = engine.resolver.resolve("ProjetX", type="projet")
    engine.storage.insert_fact(
        Fact(subject=ent.name, predicate="p", object="o", text="ProjetX p o", entity_id=ent.id),
        [0.1],
    )
    t1 = datetime.now(timezone.utc)
    router = _QueuedRouter(['{"doublons":[],"contradictions":[],"resume":"ok"}'])
    await MemoryGardener(engine).run(router, now=t1)
    assert router.calls == 1

    t2 = t1 + timedelta(minutes=5)
    await MemoryGardener(engine).run(router, now=t2)
    assert router.calls == 1
