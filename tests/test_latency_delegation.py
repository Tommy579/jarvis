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
            arguments={"tasks": ["alpha", "beta", "gamma"], "role": "deep"},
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
            arguments={"tasks": ["bon", "boom"], "role": "deep"},
        )
    )
    assert result.output["ok"] is True
    by_task = {item["task"]: item for item in result.output["results"]}
    assert by_task["bon"]["ok"] is True
    assert by_task["boom"]["ok"] is False
    assert "echec simule" in by_task["boom"]["error"]
