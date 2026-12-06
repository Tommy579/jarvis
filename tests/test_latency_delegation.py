"""Tests de la delegation parallele : le tour dure le plus long, pas la somme."""

from __future__ import annotations

import asyncio
import time

from jarvis_core.agent.loop import AgentLoop, AgentTurnResult
from jarvis_core.tools.registry import ToolRegistry
from jarvis_shared.models import ToolCall


def _make_loop() -> AgentLoop:
    registry = ToolRegistry()
    loop = AgentLoop(router=None, tool_registry=registry)  # type: ignore[arg-type]
    return loop


def _patch_delegate(loop: AgentLoop, delay: float) -> list[str]:
    seen: list[str] = []

    async def fake_delegate(task: str, **kwargs: object) -> AgentTurnResult:
        _ = kwargs
        seen.append(task)
        await asyncio.sleep(delay)
        return AgentTurnResult(text=f"fini:{task}")

    loop.delegate = fake_delegate  # type: ignore[assignment]
    return seen


async def test_delegate_subagents_runs_in_parallel() -> None:
    loop = _make_loop()
    _patch_delegate(loop, delay=0.25)

    started = time.perf_counter()
    result = await loop.tool_registry.execute(
        ToolCall(
            id="tc_1",
            name="delegate_subagents",
            arguments={"tasks": ["alpha", "beta", "gamma"], "role": "deep", "wait": True},
        )
    )
    elapsed = time.perf_counter() - started

    assert result.output["ok"] is True
    assert result.output["count"] == 3
    # Sequentially this would take 0.75 s; in parallel it should be close to 0.25 s.
    assert elapsed < 0.6, f"delegation non parallele : {elapsed:.2f}s"
    assert [item["result"] for item in result.output["results"]] == [
        "fini:alpha",
        "fini:beta",
        "fini:gamma",
    ]


async def test_delegate_subagents_requires_two_tasks() -> None:
    loop = _make_loop()
    _patch_delegate(loop, delay=0.0)
    result = await loop.tool_registry.execute(
        ToolCall(id="tc_2", name="delegate_subagents", arguments={"tasks": ["seule"]})
    )
    assert result.is_error is True
    assert "error" in result.output


async def test_delegate_subagents_reports_failures_without_aborting() -> None:
    loop = _make_loop()

    async def flaky(task: str, **kwargs: object) -> AgentTurnResult:
        _ = kwargs
        if task == "boom":
            raise RuntimeError("echec simule")
        return AgentTurnResult(text=f"ok:{task}")

    loop.delegate = flaky  # type: ignore[assignment]
    result = await loop.tool_registry.execute(
        ToolCall(
            id="tc_3",
            name="delegate_subagents",
            arguments={"tasks": ["bon", "boom"], "role": "deep", "wait": True},
        )
    )
    assert result.output["ok"] is True
    by_task = {item["task"]: item for item in result.output["results"]}
    assert by_task["bon"]["ok"] is True
    assert by_task["boom"]["ok"] is False
    assert "echec simule" in by_task["boom"]["error"]


async def test_delegate_subagent_is_non_blocking_by_default() -> None:
    events: list[tuple[str, dict]] = []

    def on_ws(event_type: str, payload: dict) -> None:
        events.append((event_type, payload))

    registry = ToolRegistry()
    loop = AgentLoop(router=None, tool_registry=registry, on_ws_event=on_ws)  # type: ignore[arg-type]
    _patch_delegate(loop, delay=0.25)

    started = time.perf_counter()
    result = await loop.tool_registry.execute(
        ToolCall(
            id="tc_bg",
            name="delegate_subagent",
            arguments={"task": "tache longue", "role": "deep"},
        )
    )
    elapsed = time.perf_counter() - started

    assert result.output["ok"] is True
    assert result.output["status"] == "started"
    assert result.output["background"] is True
    assert elapsed < 0.1, f"delegate_subagent a bloque l'agent principal : {elapsed:.2f}s"

    # Attend la fin de la tache en arriere-plan et verifie la completion
    await asyncio.sleep(0.35)
    assert len(loop._background_subagent_results) == 1
    assert loop._background_subagent_results[0]["ok"] is True
    assert "fini:tache longue" in loop._background_subagent_results[0]["result"]
    statuses = [p["status"] for _, p in events]
    assert statuses == ["running", "completed"]


async def test_delegate_subagent_ignores_wait_on_root_agent() -> None:
    registry = ToolRegistry()
    loop = AgentLoop(router=None, tool_registry=registry)  # type: ignore[arg-type]
    _patch_delegate(loop, delay=0.25)

    started = time.perf_counter()
    result = await loop.tool_registry.execute(
        ToolCall(
            id="tc_bg_wait",
            name="delegate_subagent",
            arguments={"task": "tache longue", "role": "deep", "wait": True},
        )
    )
    elapsed = time.perf_counter() - started

    assert result.output["ok"] is True
    assert result.output["status"] == "started"
    assert result.output["background"] is True
    assert elapsed < 0.1, f"wait=True a bloque l'agent principal : {elapsed:.2f}s"
    await asyncio.sleep(0.35)
    assert len(loop._background_subagent_results) == 1


async def test_delegate_subagent_spawns_second_concurrent_instance() -> None:
    events: list[tuple[str, dict]] = []
    registry = ToolRegistry()
    loop = AgentLoop(
        router=None,  # type: ignore[arg-type]
        tool_registry=registry,
        on_ws_event=lambda et, p: events.append((et, p)),
    )
    _patch_delegate(loop, delay=0.2)

    r1 = await loop.tool_registry.execute(
        ToolCall(
            id="tc_sub_1",
            name="delegate_subagent",
            arguments={"task": "tache 1", "role": "deep"},
        )
    )
    r2 = await loop.tool_registry.execute(
        ToolCall(
            id="tc_sub_2",
            name="delegate_subagent",
            arguments={"task": "tache 2", "role": "deep"},
        )
    )

    assert r1.output["subagent_id"] != r2.output["subagent_id"]
    assert len(loop._background_subagent_tasks) == 2

    await asyncio.sleep(0.3)
    assert len(loop._background_subagent_results) == 2
    assert len(loop._background_subagent_tasks) == 0
    completed = [p for et, p in events if et == "goal.subagent" and p.get("status") == "completed"]
    assert len(completed) == 2


async def test_delegate_subagents_is_non_blocking_by_default() -> None:
    events: list[tuple[str, dict]] = []
    registry = ToolRegistry()
    loop = AgentLoop(
        router=None,  # type: ignore[arg-type]
        tool_registry=registry,
        on_ws_event=lambda et, p: events.append((et, p)),
    )
    _patch_delegate(loop, delay=0.25)

    started = time.perf_counter()
    result = await loop.tool_registry.execute(
        ToolCall(
            id="tc_bg_multi",
            name="delegate_subagents",
            arguments={"tasks": ["t1", "t2"], "role": "deep"},
        )
    )
    elapsed = time.perf_counter() - started

    assert result.output["ok"] is True
    assert result.output["status"] == "started"
    assert result.output["background"] is True
    assert result.output["count"] == 2
    assert len(set(result.output["subagent_ids"])) == 2
    assert elapsed < 0.1, f"delegate_subagents a bloque l'agent principal : {elapsed:.2f}s"

    await asyncio.sleep(0.35)
    assert len(loop._background_subagent_results) == 2
    assert len(loop._background_subagent_tasks) == 0
    running = [p for et, p in events if et == "goal.subagent" and p.get("status") == "running"]
    completed = [p for et, p in events if et == "goal.subagent" and p.get("status") == "completed"]
    assert len(running) == 2
    assert len(completed) == 2

