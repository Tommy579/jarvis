"""Tests pour la boucle de portfolio et le moteur de pivot."""

import pytest
from unittest.mock import AsyncMock, patch, MagicMock


@pytest.mark.asyncio
async def test_portfolio_tick_evaluation():
    """Teste l'évaluation de portfolio et le pivot automatique."""
    from jarvis_core.agent.venture_studio import VentureStudioManager

    manager = VentureStudioManager(db_path=":memory:")

    # Simuler une venture qui tourne depuis 10 jours sans revenus
    venture = await manager.create_venture(
        name="Test Venture Pivot", strategy="SaaS", target_revenue_cents=1000
    )
    venture_extra = type("obj", (object,), {"days_active": 10})()
    # On ne peut pas directement modifier days_active via l'API publique pour l'instant,
    # mais on peut tester le mécanisme d'évaluation

    # Mock du revenue oracle
    manager.revenue_oracle = MagicMock()
    manager.revenue_oracle.get_revenue.return_value = 0  # Aucun revenu

    # Lancer l'évaluation et le pivot
    result = await manager.evaluate_and_pivot()

    # La venture devrait être marquée comme failed ou pivoted
    updated = await manager.get_venture(venture.id)
    assert updated is not None
    assert updated.state in ("failed", "pivoted", "paused")


@pytest.mark.asyncio
async def test_portfolio_tick_positive_roi():
    """Teste que la venture continue si elle rapporte des revenus."""
    from jarvis_core.agent.venture_studio import VentureStudioManager

    manager = VentureStudioManager(db_path=":memory:")

    venture = await manager.create_venture(
        name="Successful Venture", strategy="SaaS", target_revenue_cents=1000
    )

    # Mock du revenue oracle avec des revenus positifs
    manager.revenue_oracle = MagicMock()
    manager.revenue_oracle.get_revenue.return_value = 500  # 5€ de revenus

    # Lancer l'évaluation
    result = await manager.evaluate_and_pivot()

    # La venture devrait rester running ou completed
    updated = await manager.get_venture(venture.id)
    assert updated is not None
    # L'état devrait indiquer que ça fonctionne
    assert updated.state in ("running", "completed")