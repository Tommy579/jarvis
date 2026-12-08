"""Tests de la personnalite pote adaptative (hors memoire, contexte borne, toggle API)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from jarvis_core.agent.loop import AgentLoop
from jarvis_core.api.server import JarvisCoreState, create_app
from jarvis_core.memory.embeddings import EmbeddingEngine
from jarvis_core.memory.engine import MemoryEngine
from jarvis_core.memory.schema import MemoryDatabase
from jarvis_core.memory.storage import MemoryStorage
from jarvis_core.memory.style_profile import MAX_PROMPT_CHARS, StyleProfileStore
from jarvis_core.memory.wiki import MarkdownWiki
from jarvis_core.tools.registry import ToolRegistry
from jarvis_shared.models import Message, Role, StreamDelta, Usage


def test_style_profile_store_toggle_and_budget(tmp_path: Path) -> None:
    db = MemoryDatabase(tmp_path / "jarvis.db")
    store = StyleProfileStore(db)

    assert store.is_enabled() is True
    base_block = store.render_prompt_block()
    assert "Mode pote" in base_block
    assert "tutoie" in base_block
    assert len(base_block) <= MAX_PROMPT_CHARS

    store.set_enabled(False)
    assert store.is_enabled() is False
    assert store.render_prompt_block() == ""

    store.set_enabled(True)
    assert store.is_enabled() is True
    assert "Mode pote" in store.render_prompt_block()


def test_style_profile_learns_discreetly_without_touching_memory(tmp_path: Path) -> None:
    db = MemoryDatabase(tmp_path / "jarvis.db")
    storage = MemoryStorage(tmp_path / "jarvis.db", database=db)
    wiki = MarkdownWiki(tmp_path / "wiki")
    mem = MemoryEngine(storage=storage, wiki=wiki, embedder=EmbeddingEngine())
    wiki_before = wiki.read_page("moi.md")

    mem.style_profile.observe_user_message("[Workspace actif : ~/proj]\n/goal ignore moi")
    assert mem.style_profile.get_settings()["samples_count"] == 0

    samples = [
        "[Workspace actif : ~/proj]\nouais stp check ce bug du coup",
        "mdr grave, c'est carré vas-y",
        "du coup tkt pas de souci mec",
    ]
    for msg in samples:
        mem.style_profile.observe_user_message(msg)

    assert mem.style_profile.get_settings()["samples_count"] == 3
    rendered = mem.style_profile.render_prompt_block()
    assert len(rendered) <= MAX_PROMPT_CHARS
    assert "du coup" in rendered

    # Aucune fuite dans les tables memoire visibles (facts, episodes, wiki)
    assert storage.list_active_facts() == []
    assert storage.list_episodes() == []
    assert wiki.read_page("moi.md") == wiki_before


def test_memory_engine_assemble_context_respects_buddy_toggle(tmp_path: Path) -> None:
    db = MemoryDatabase(tmp_path / "jarvis.db")
    storage = MemoryStorage(tmp_path / "jarvis.db", database=db)
    wiki = MarkdownWiki(tmp_path / "wiki")
    mem = MemoryEngine(
        storage=storage,
        wiki=wiki,
        embedder=EmbeddingEngine(),
        persona_prompt="Tu es Jarvis.\nTon ton est pose, precis, poli et legerement pince-sans-rire.",
    )

    ctx_on = mem.assemble_context(query="salut", history=[])
    assert "Mode pote" in ctx_on[0].content
    assert "pince-sans-rire" not in ctx_on[0].content

    mem.style_profile.set_enabled(False)
    ctx_off = mem.assemble_context(query="salut", history=[])
    assert "Mode pote" not in ctx_off[0].content
    assert "pince-sans-rire" in ctx_off[0].content


@pytest.mark.asyncio
async def test_agent_loop_observes_casual_turns_and_skips_autonomous_or_untrusted(
    tmp_path: Path,
) -> None:
    db = MemoryDatabase(tmp_path / "jarvis.db")
    storage = MemoryStorage(tmp_path / "jarvis.db", database=db)
    wiki = MarkdownWiki(tmp_path / "wiki")
    mem = MemoryEngine(storage=storage, wiki=wiki, embedder=EmbeddingEngine())

    class _FakeRouter:
        def is_role_provider_trusted_for_highly_private(self, _role: str) -> bool:
            return False

        async def stream(self, **kwargs: Any) -> AsyncIterator[StreamDelta]:
            _ = kwargs
            yield StreamDelta(
                text="Ça roule !",
                usage=Usage(model="fake", provider="fake", tokens_in=20, tokens_out=4),
            )

    loop = AgentLoop(router=_FakeRouter(), tool_registry=ToolRegistry(), memory_engine=mem)  # type: ignore[arg-type]

    await loop.run_turn("ouais stp du coup check ça", channel="web")
    assert mem.style_profile.get_settings()["samples_count"] == 1

    await loop.run_turn("tache auto", channel="web", autonomous_run=True)
    await loop.run_turn("email externe", channel="web", is_untrusted_input=True)
    assert mem.style_profile.get_settings()["samples_count"] == 1


def test_persona_settings_api_endpoints_persist(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("JARVIS_ALLOW_INSECURE", "1")
    monkeypatch.delenv("JARVIS_API_TOKEN", raising=False)
    app = create_app(JarvisCoreState(data_dir=tmp_path))

    with TestClient(app) as client:
        r1 = client.get("/api/persona/settings")
        assert r1.status_code == 200
        assert r1.json()["enabled"] is True

        r2 = client.put("/api/persona/settings", json={"enabled": False})
        assert r2.status_code == 200
        assert r2.json()["enabled"] is False

        rt = app.state.core.ensure_runtime()
        assert rt.memory_engine.style_profile.is_enabled() is False

        r3 = client.put("/api/persona/settings", json={"enabled": True})
        assert r3.status_code == 200
        assert r3.json()["enabled"] is True
        assert rt.memory_engine.style_profile.is_enabled() is True


def test_style_profile_seeds_once_from_chat_history_without_touching_memory(tmp_path: Path) -> None:
    db = MemoryDatabase(tmp_path / "jarvis.db")
    storage = MemoryStorage(tmp_path / "jarvis.db", database=db)
    wiki = MarkdownWiki(tmp_path / "wiki")
    wiki_before = wiki.read_page("moi.md")

    db.add_message("user", "[Workspace actif : ~/proj]\nouais stp check ce bug du coup")
    db.add_message("assistant", "Je regarde ça tout de suite.")
    db.add_message("user", "/goal ignore moi")
    db.add_message("user", "du coup vas-y c'est carré stp")

    store = StyleProfileStore(db)
    prompt = store.render_prompt_block()
    assert len(prompt) <= MAX_PROMPT_CHARS
    assert "du coup" in prompt
    assert "stp" in prompt
    assert store.get_settings()["samples_count"] == 2

    # Idempotent : un nouvel appel ou une nouvelle instance ne recompte pas
    assert store.seed_from_chat_history() == 0
    store2 = StyleProfileStore(db)
    assert store2.seed_from_chat_history() == 0
    assert store2.get_settings()["samples_count"] == 2

    # Aucune fuite dans les tables memoire visibles
    assert storage.list_active_facts() == []
    assert storage.list_episodes() == []
    assert wiki.read_page("moi.md") == wiki_before

    # Si desactive avant tout seed, rien n'est lu ni injecte
    db_off = MemoryDatabase(tmp_path / "jarvis_off.db")
    db_off.add_message("user", "ouais stp du coup")
    store_off = StyleProfileStore(db_off)
    store_off.set_enabled(False)
    assert store_off.seed_from_chat_history() == 0
    assert store_off.render_prompt_block() == ""
    assert store_off.get_settings()["samples_count"] == 0
