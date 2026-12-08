"""Tests pour VentureStudioManager."""

import pytest


@pytest.mark.asyncio
async def test_venture_creation():
    from jarvis_core.agent.venture_studio import VentureStudioManager

    manager = VentureStudioManager(db_path=":memory:")
    venture = await manager.create_venture(
        name="MicroSaaS PDF Converter", strategy="SaaS", target_revenue_cents=1000
    )
    assert venture.id is not None
    assert venture.name == "MicroSaaS PDF Converter"
    assert venture.strategy == "SaaS"
    assert venture.target_revenue_cents == 1000
    assert venture.state == "planning"

    retrieved = await manager.get_venture(venture.id)
    assert retrieved is not None
    assert retrieved.name == "MicroSaaS PDF Converter"
    assert retrieved.target_revenue_cents == 1000
    assert retrieved.state == "planning"


@pytest.mark.asyncio
async def test_venture_state_update():
    from jarvis_core.agent.venture_studio import VentureStudioManager

    manager = VentureStudioManager(db_path=":memory:")
    venture = await manager.create_venture(
        name="Test Venture", strategy="Freelance", target_revenue_cents=500
    )

    await manager.update_venture_state(venture.id, "running")
    retrieved = await manager.get_venture(venture.id)
    assert retrieved is not None
    assert retrieved.state == "running"

    await manager.update_venture_state(venture.id, "completed")
    retrieved = await manager.get_venture(venture.id)
    assert retrieved is not None
    assert retrieved.state == "completed"
