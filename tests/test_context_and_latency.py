"""Tests de latence (streaming Gemini + compaction intra-tour) et des commandes /context, /compact, /clear."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from jarvis_core.agent.loop import AgentLoop
from jarvis_core.api.server import JarvisCoreState, create_app
from jarvis_core.llm.gemini import GeminiProvider
from jarvis_core.memory.embeddings import EmbeddingEngine
from jarvis_core.memory.engine import MemoryEngine
from jarvis_core.memory.storage import MemoryStorage
from jarvis_core.memory.wiki import MarkdownWiki
from jarvis_core.tools.registry import ToolRegistry
from jarvis_shared.models import Message, Role, StreamDelta, ToolCall, ToolResult, Usage


@pytest.mark.asyncio
async def test_gemini_provider_streams_incrementally_and_bounds_auto_thinking() -> None:
    captured_configs: list[dict[str, Any]] = []

    class _FakeStreamModels:
        def generate_content_stream(
            self, *, model: str, contents: list[Any], config: dict[str, Any]
        ):
            _ = (model, contents)
            captured_configs.append(config)
            yield SimpleNamespace(
                candidates=[
                    SimpleNamespace(
                        content=SimpleNamespace(parts=[SimpleNamespace(text="Bonjour ")])
                    )
                ],
                usage_metadata=None,
            )
            yield SimpleNamespace(
                candidates=[
                    SimpleNamespace(
                        content=SimpleNamespace(
                            parts=[
                                SimpleNamespace(text="Tom."),
                                SimpleNamespace(
                                    function_call=SimpleNamespace(name="get_time", args={}),
                                    thought_signature=b"sig-stream-1",
                                ),
                            ]
                        )
                    )
                ],
                usage_metadata=SimpleNamespace(
                    prompt_token_count=120,
                    candidates_token_count=18,
                    cached_content_token_count=40,
                ),
            )

    provider = GeminiProvider(api_key="test-key")
    provider._client = SimpleNamespace(models=_FakeStreamModels())  # type: ignore[assignment]

    chunks: list[StreamDelta] = []
    async for delta in provider.stream(
        model="gemini-4-hydrogen",
        messages=[Message(role=Role.USER, content="Salut")],
        thinking_mode="auto",
    ):
        chunks.append(delta)

    assert captured_configs[0]["thinking_config"] == {"thinking_budget": 1024}
    assert [c.text for c in chunks if c.text] == ["Bonjour ", "Tom."]
    final = chunks[-1]
    assert final.finish_reason == "stop"
    assert len(final.tool_calls) == 1
    assert final.tool_calls[0].name == "get_time"
    assert provider._thought_signatures[final.tool_calls[0].id] == b"sig-stream-1"
    assert final.usage is not None
    assert final.usage.tokens_in == 120
    assert final.usage.tokens_out == 18


def test_clear_context_and_compact_endpoints_and_history(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("JARVIS_ALLOW_INSECURE", "1")
    monkeypatch.delenv("JARVIS_API_TOKEN", raising=False)
    app = create_app(JarvisCoreState(data_dir=tmp_path))

    with TestClient(app) as client:
        core = app.state.core
        rt = core.ensure_runtime()

        # Ajouter des messages en SQLite et dans AgentLoop.history
        core.db.add_message("user", "Bonjour Jarvis")
        core.db.add_message("assistant", "Bonjour Tom")
        big_out = "x" * 2500
        rt.agent.history = [
            Message(role=Role.USER, content="Analyse le projet"),
            Message(
                role=Role.ASSISTANT,
                content="",
                tool_calls=[ToolCall(id="tc1", name="run_command", arguments={"cmd": "ls"})],
            ),
            Message(
                role=Role.TOOL,
                tool_results=[ToolResult(tool_call_id="tc1", name="run_command", output=big_out)],
            ),
            Message(role=Role.ASSISTANT, content="Premier tour fini"),
            Message(role=Role.USER, content="Et ensuite ?"),
            Message(role=Role.ASSISTANT, content="Deuxième tour fini"),
            Message(role=Role.USER, content="Dernière question"),
            Message(role=Role.ASSISTANT, content="Réponse finale"),
        ]

        # GET /api/context
        ctx_res = client.get("/api/context")
        assert ctx_res.status_code == 200
        ctx = ctx_res.json()
        assert ctx["history_count"] == 8
        assert ctx["total_tokens"] > 0
        section_ids = [s["id"] for s in ctx["sections"]]
        assert section_ids == [
            "system_persona",
            "wiki_profile",
            "memory_recall",
            "tools_schema",
            "history_messages",
            "history_tools",
        ]

        # POST /api/messages/compact
        cmp_res = client.post("/api/messages/compact")
        assert cmp_res.status_code == 200
        cmp_data = cmp_res.json()
        assert cmp_data["ok"] is True
        assert cmp_data["messages_before"] == 8
        assert cmp_data["messages_after"] < 8
        assert cmp_data["tokens_after"] < cmp_data["tokens_before"]
        assert cmp_data["tokens_saved"] > 0

        # POST /api/messages/clear vide SQLite ET runtime.agent.history
        clr_res = client.post("/api/messages/clear")
        assert clr_res.status_code == 200
        clr_data = clr_res.json()
        assert clr_data["cleared"] == 2
        assert clr_data["context_cleared"] == cmp_data["messages_after"]
        assert rt.agent.history == []
        assert core.db.list_messages() == []


@pytest.mark.asyncio
async def test_intraturn_compaction_shrinks_previous_tool_outputs(tmp_path: Path) -> None:
    storage = MemoryStorage(tmp_path / "m.db")
    wiki = MarkdownWiki(tmp_path / "wiki")
    mem = MemoryEngine(storage=storage, wiki=wiki, embedder=EmbeddingEngine())
    reg = ToolRegistry()

    from jarvis_core.tools.registry import ToolSpec
    from jarvis_shared.models import RiskLevel
    from pydantic import BaseModel

    class _Args(BaseModel):
        idx: int

    reg.register(
        ToolSpec(
            name="big_tool",
            description="Retourne une grosse sortie",
            handler=lambda idx: {"data": f"item_{idx}_" + ("Z" * 1800)},
            args_model=_Args,
            risk=RiskLevel.READ_ONLY,
        )
    )

    seen_tool_lengths: list[list[int]] = []

    class _FakeRouter:
        def is_role_provider_trusted_for_highly_private(self, _role: str) -> bool:
            return False

        async def stream(
            self, *, role: str, messages: list[Message], **kwargs: Any
        ) -> AsyncIterator[StreamDelta]:
            _ = (role, kwargs)
            lengths = [
                len(str(tr.output))
                for m in messages
                if m.role == Role.TOOL
                for tr in m.tool_results
            ]
            seen_tool_lengths.append(lengths)
            step = len(seen_tool_lengths)
            if step <= 2:
                yield StreamDelta(
                    text="",
                    tool_calls=[
                        ToolCall(id=f"tc_{step}", name="big_tool", arguments={"idx": step})
                    ],
                    usage=Usage(model="fake", provider="fake", tokens_in=500, tokens_out=10),
                )
            else:
                yield StreamDelta(
                    text="Terminé.",
                    usage=Usage(model="fake", provider="fake", tokens_in=600, tokens_out=5),
                )

    loop = AgentLoop(router=_FakeRouter(), tool_registry=reg, memory_engine=mem)  # type: ignore[arg-type]
    res = await loop.run_turn("Fais deux appels")
    assert res.text == "Terminé."
    assert len(seen_tool_lengths) == 3
    # Au 3e appel LLM, le 1er resultat outil (index 0) est compacte (<= ~520 chars) tandis que le 2e reste intact.
    assert seen_tool_lengths[2][0] <= 550
    assert seen_tool_lengths[2][1] > 1500
    assert loop._last_tokens_in == 600
