import asyncio
from pathlib import Path
from typing import Any

import pytest
from jarvis_core.memory import engine as engine_mod
from jarvis_core.memory import gardener as gardener_mod
from jarvis_core.memory.embeddings import EmbeddingEngine
from jarvis_core.memory.engine import MemoryEngine
from jarvis_core.memory.gardener import MemoryGardener
from jarvis_core.memory.schema import MemoryDatabase
from jarvis_core.memory.storage import MemoryStorage
from jarvis_core.memory.wiki import MarkdownWiki


class _HangingRouter:
    """Simule un appel LLM qui ne revient jamais (reseau lent, client sans timeout)."""

    async def complete(self, role: str, messages: list[Any], temperature: float = 0.0) -> Any:
        await asyncio.sleep(3600)


def _engine(tmp_path: Path) -> MemoryEngine:
    db = MemoryDatabase(tmp_path / "jarvis.db")
    storage = MemoryStorage(tmp_path / "jarvis.db", database=db)
    wiki = MarkdownWiki(tmp_path / "wiki", auto_git=False)
    return MemoryEngine(storage=storage, wiki=wiki, embedder=EmbeddingEngine(use_fastembed=False))


async def test_extraction_gives_up_on_hanging_llm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(engine_mod, "MEMORY_LLM_TIMEOUT_S", 0.05)
    eng = _engine(tmp_path)
    facts = await asyncio.wait_for(
        eng.extract_facts_from_turn_async(
            "Je joue au padel tous les jeudis avec Hugo.", "Note.", _HangingRouter()
        ),
        timeout=5,
    )
    assert facts == []


async def test_gardener_finishes_on_hanging_llm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(gardener_mod, "MEMORY_LLM_TIMEOUT_S", 0.05)
    eng = _engine(tmp_path)
    eng.save_fact("Tom", "joue_au", "padel", entity="Tom", entity_type="soi")
    eng.save_fact("Hugo", "ami_de", "Tom", entity="Hugo", entity_type="personne")
    result = await asyncio.wait_for(MemoryGardener(eng).run(_HangingRouter(), full=True), timeout=5)
    assert result["skipped_entities"] >= 1
