# Venture Studio Manager (Autonomous AI CEO) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implémenter un CEO Artificiel (`VentureStudioManager`) capable d'inventer des stratégies de monétisation, de piloter plusieurs entreprises en parallèle via des `GoalOrchestrator`, d'allouer dynamiquement les ressources (budget LLM, workers), et d'ajuster ou tuer les projets en fonction du retour sur investissement réel (`RevenueOracle`).

**Architecture:** Le système s'appuie sur le `GoalOrchestrator` existant et ajoute une couche supérieure proactive (le CEO) qui tourne en arrière-plan par pulsations (heartbeats). Le CEO scanne les opportunités, génère des entités de projets, supervise leur exécution, gère l'allocation budgétaire et déclenche des pivots stratégiques.

**Tech Stack:** Python 3.10+, asyncio, SQLAlchemy / SQLite (état persistant), LLM Router, RevenueOracle, FastAPI / WebSocket pour le reporting.

**Spec:** Spécification interne Jarvis Autonomous Venture Studio (ce document).

## Global Constraints
- **Zero Human Intervention** : Le système ne doit jamais bloquer en attendant une décision humaine sauf pour les verrous légaux / d'identité critiques (IBAN, KYC).
- **Multi-Venture Isolation** : Chaque entreprise/projet géré doit avoir ses propres répertoires, ses propres clés API sécurisées via le `SecretVault` et son propre état de trésorerie.
- **Budget Control** : Respect strict des limites de coût quotidien (plafond global et par projet).

## Review Focus
1. **Goroutine/Task Leak** : Assurer que les tâches en arrière-plan du CEO (génération et surveillance) ne fuite pas en mémoire lors de la destruction ou du pivot d'un projet. (Vérifié dans Task 2).
2. **Race Conditions sur les budgets partagés** : Verrous sur l'allocation des tokens LLM entre plusieurs ventures concurrents. (Vérifié dans Task 1).
3. **Pivots destructeurs** : S'assurer qu'un projet en cours de déploiement ne soit pas brusquement supprimé par erreur lors d'un calcul de ROI. (Vérifié dans Task 3).
4. **Gestion des erreurs API externes** : Robustesse face aux pannes des APIs de paiement ou des LLM lors de l'évaluation stratégique. (Vérifié dans Task 1 & 3).
5. **Intégrité de la base de données** : Sauvegarde atomique de l'état des ventures et de leur trésorerie. (Vérifié dans Task 1).

---

## Task 1: `VentureStudioManager` Core & State Persistence

**Files:**
- Create: `packages/core/jarvis_core/agent/venture_studio.py`
- Test: `tests/test_venture_studio.py`

**Interfaces:**
- Consumes: `GoalOrchestrator`, `RevenueOracle`, `SecretVault`, `LLMRouter`
- Produces: `VentureStudioManager`, `VentureEntity`, `VentureState`

- [ ] **Step 1: Write the failing test for venture creation and state persistence**

```python
import pytest
from jarvis_core.agent.venture_studio import VentureStudioManager, VentureEntity

@pytest.mark.asyncio
async def test_venture_creation():
    manager = VentureStudioManager(db_path=":memory:")
    venture = await manager.create_venture(
        name="MicroSaaS PDF Converter",
        strategy="SaaS",
        target_revenue_cents=1000
    )
    assert venture.id is not None
    assert venture.state == "planning"
    
    retrieved = await manager.get_venture(venture.id)
    assert retrieved.name == "MicroSaaS PDF Converter"
    assert retrieved.target_revenue_cents == 1000
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_venture_studio.py -v`
Expected: FAIL with `ModuleNotFoundError` or `ImportError`

- [ ] **Step 3: Implement `VentureStudioManager` in `packages/core/jarvis_core/agent/venture_studio.py`**

Define `VentureEntity` dataclass and `VentureStudioManager` handling SQLite persistence, venture creation, state management, and budget allocation locks.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_venture_studio.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add packages/core/jarvis_core/agent/venture_studio.py tests/test_venture_studio.py
git commit -m "feat(venture): add VentureStudioManager core and persistence"
```

---

## Task 2: Autonomous Ideation & Strategy Generator (`StrategicIdeator`)

**Files:**
- Create: `packages/core/jarvis_core/agent/ideator.py`
- Modify: `packages/core/jarvis_core/agent/venture_studio.py`
- Test: `tests/test_ideator.py`

**Interfaces:**
- Consumes: `LLMRouter`, `VentureStudioManager`
- Produces: `StrategicIdeator.generate_new_ventures()`, `VentureProposal`

- [ ] **Step 1: Write the failing test for ideation**

```python
import pytest
from unittest.mock import AsyncMock, patch
from jarvis_core.agent.ideator import StrategicIdeator

@pytest.mark.asyncio
async def test_ideator_generation():
    ideator = StrategicIdeator(router=AsyncMock())
    with patch.object(ideator, "_call_llm", return_value='[{"name": "Bot TikTok", "strategy": "content", "target_revenue_cents": 500}]'):
        proposals = await ideator.generate_ideas(max_ideas=1)
        assert len(proposals) == 1
        assert proposals[0]["name"] == "Bot TikTok"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_ideator.py -v`
Expected: FAIL

- [ ] **Step 3: Implement `StrategicIdeator` in `packages/core/jarvis_core/agent/ideator.py`**

Create the ideator class using the LLM router (role: `deep` or `orchestrator`) to generate viable, low-friction micro-business concepts.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_ideator.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add packages/core/jarvis_core/agent/ideator.py tests/test_ideator.py packages/core/jarvis_core/agent/venture_studio.py
git commit -m "feat(venture): add StrategicIdeator for autonomous business concept generation"
```

---

## Task 3: Autonomous Portfolio Loop & ROI Pivot Engine

**Files:**
- Modify: `packages/core/jarvis_core/agent/venture_studio.py`
- Test: `tests/test_venture_loop.py`

**Interfaces:**
- Consumes: `VentureStudioManager`, `StrategicIdeator`, `GoalOrchestrator`, `RevenueOracle`
- Produces: `VentureStudioManager.run_autonomous_portfolio_tick()`

- [ ] **Step 1: Write the failing test for portfolio evaluation and pivoting**

```python
import pytest
from unittest.mock import AsyncMock
from jarvis_core.agent.venture_studio import VentureStudioManager

@pytest.mark.asyncio
async def test_portfolio_tick_pivot():
    manager = VentureStudioManager(db_path=":memory:")
    manager.revenue_oracle = AsyncMock()
    manager.revenue_oracle.get_revenue.return_value = 0 # 0 revenue after timeout
    
    venture = await manager.create_venture("Failed SaaS", "SaaS", 1000)
    venture.days_active = 10 # past threshold
    await manager.update_venture_status(venture.id, "running")
    
    await manager.evaluate_and_pivot()
    updated = await manager.get_venture(venture.id)
    assert updated.state in ("failed", "pivoted", "paused")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_venture_loop.py -v`
Expected: FAIL

- [ ] **Step 3: Implement portfolio loop and pivot logic in `packages/core/jarvis_core/agent/venture_studio.py`**

Add background tick evaluation, revenue checking via `RevenueOracle`, resource reallocation, and project termination/pivot rules.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_venture_loop.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add packages/core/jarvis_core/agent/venture_studio.py tests/test_venture_loop.py
git commit -m "feat(venture): implement portfolio evaluation, resource reallocation and autonomous pivoting"
```

---

## Task 4: Runtime Integration & CLI/API exposure

**Files:**
- Modify: `packages/core/jarvis_core/runtime.py`
- Modify: `packages/core/jarvis_core/api/server.py`
- Test: `tests/test_venture_runtime.py`

**Interfaces:**
- Consumes: `VentureStudioManager`, `JarvisRuntime`
- Produces: `JarvisRuntime.venture_manager`, API endpoints `/api/ventures`

- [ ] **Step 1: Write the failing test for runtime integration**

```python
import pytest
from jarvis_core.runtime import JarvisRuntime

def test_runtime_has_venture_manager():
    runtime = JarvisRuntime()
    assert hasattr(runtime, "venture_manager")
    assert runtime.venture_manager is not None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_venture_runtime.py -v`
Expected: FAIL

- [ ] **Step 3: Wire `VentureStudioManager` into `JarvisRuntime` in `packages/core/jarvis_core/runtime.py` and API in `server.py`**

Instantiate `VentureStudioManager` inside `build_runtime()` and expose status endpoints for the conversation layer/UI.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_venture_runtime.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add packages/core/jarvis_core/runtime.py packages/core/jarvis_core/api/server.py tests/test_venture_runtime.py
git commit -m "feat(venture): wire VentureStudioManager into JarvisRuntime and FastAPI server"
```
