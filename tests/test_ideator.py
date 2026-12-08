"""Tests pour StrategicIdeator."""

import pytest
from unittest.mock import AsyncMock, patch


@pytest.mark.asyncio
async def test_ideator_generation():
    from jarvis_core.agent.ideator import StrategicIdeator

    ideator = StrategicIdeator()
    # Mock the LLM call to return a structured list of ideas
    ideator._call_llm = AsyncMock(
        return_value='[{"name": "Bot TikTok", "strategy": "content", "target_revenue_cents": 500}]'
    )
    proposals = await ideator.generate_ideas(max_ideas=1)
    assert len(proposals) == 1
    assert proposals[0]["name"] == "Bot TikTok"
    assert proposals[0]["strategy"] == "content"
    assert proposals[0]["target_revenue_cents"] == 500