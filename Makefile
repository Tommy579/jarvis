# Makefile pour JARVIS 2.0 (Open Mind Interface)

.PHONY: install install-full run dev-core dev-web test test-cov test-e2e test-browser lint typecheck security format codegen-types release clean mission-init mission-preflight mission-launch

ifeq ($(OS),Windows_NT)
VENV_BIN := .venv\Scripts
PYTHON := $(VENV_BIN)\python.exe
RM := rmdir /s /q
else
VENV_BIN := .venv/bin
PYTHON := $(VENV_BIN)/python
RM := rm -rf
endif

# uv n'est pas toujours dans le PATH des shells non interactifs.
UV := $(shell command -v uv 2>/dev/null || echo $(HOME)/.local/bin/uv)

install:
	@echo "Synchronisation du workspace uv (Python 3.12)..."
	$(UV) sync --python 3.12
	@if [ -d web ] && [ -f web/package.json ]; then cd web && npm install; fi

# Extras optionnels : transcription locale (faster-whisper, onnxruntime) et
# recherche semantique dense (fastembed, sqlite-vec).
install-full:
	@echo "Synchronisation du workspace uv avec les extras voice et memory..."
	$(UV) sync --python 3.12 --all-extras
	@if [ -d web ] && [ -f web/package.json ]; then cd web && npm install; fi

run:
	@echo "Demarrage de JARVIS 2.0..."
	bash scripts/launch_jarvis_v2.sh

dev-core:
	@echo "Demarrage du service jarvis-core sur 127.0.0.1:8765..."
	PYTHONPATH=packages/shared:packages/core:packages/desktop:. $(PYTHON) -m uvicorn jarvis_core.api.server:app --host 127.0.0.1 --port 8765 --reload

dev-web:
	@echo "Demarrage de l'interface web React..."
	cd web && npm run dev

codegen-types:
	@echo "Generation des types TypeScript depuis jarvis_shared..."
	PYTHONPATH=packages/shared:. $(PYTHON) -m jarvis_shared.codegen --out web/src/types/generated.ts

test:
	@echo "Lancement des tests Python..."
	PYTHONPATH=packages/shared:packages/core:packages/desktop:. $(PYTHON) -m pytest tests
	@if [ -d web ] && [ -f web/package.json ]; then echo "Lancement des tests Vitest..." && cd web && npm test; fi

test-cov:
	@echo "Tests Python avec mesure de couverture (plancher 65 %)..."
	PYTHONPATH=packages/shared:packages/core:packages/desktop:. $(PYTHON) -m pytest tests -q \
		--cov=jarvis_core --cov=jarvis_shared --cov=jarvis_desktop \
		--cov-report=term --cov-fail-under=65

test-e2e:
	@echo "Tests bout-en-bout Playwright (mock + jarvis-core reel)..."
	cd web && npx playwright test

test-browser:
	@echo "Test bout-en-bout du pilotage navigateur (Chromium requis)..."
	JARVIS_BROWSER_E2E=1 PYTHONPATH=packages/shared:packages/core:packages/desktop:. $(PYTHON) -m pytest tests/test_browser_cdp_e2e.py -q

release:
	@echo "Construction de l'archive de distribution Linux..."
	bash packaging/build_release.sh

lint:
	@echo "Verification ruff sur packages/, tests/ et evals/..."
	$(PYTHON) -m ruff check packages tests evals packaging
	$(PYTHON) -m ruff format --check packages tests evals packaging

typecheck:
	@echo "Verification mypy (perimetre progressif)..."
	PYTHONPATH=packages/shared:packages/core:packages/desktop:. $(PYTHON) -m mypy

security:
	@echo "Analyse statique Python (bandit, moyenne et plus)..."
	$(PYTHON) -m bandit -q -ll -r packages -x tests
	@echo "Audit des dependances Python et frontend..."
	$(PYTHON) -m pip_audit
	cd web && npm audit --omit=dev --audit-level=high --package-lock-only

format:
	@echo "Formate le code Python (et applique les corrections sures de ruff)..."
	$(PYTHON) -m ruff check packages tests evals packaging --fix
	$(PYTHON) -m ruff format packages tests evals packaging

clean:
	@echo "Nettoyage des dossiers de build..."
	$(RM) build dist web/dist packages/*/build packages/*/*.egg-info

mission-init:
	@echo "Initialisation de l'environnement Mission Sandbox..."
	PYTHONPATH=packages/shared:packages/core:packages/desktop:. $(PYTHON) -m jarvis_core.cli mission init-sandbox

mission-preflight:
	@echo "Verification bout-en-bout Docker Mission Sandbox..."
	PYTHONPATH=packages/shared:packages/core:packages/desktop:. $(PYTHON) -m jarvis_core.cli mission preflight

mission-launch:
	@echo "Lancement de la mission autonome isolee (preflight + earn)..."
	PYTHONPATH=packages/shared:packages/core:packages/desktop:. $(PYTHON) -m jarvis_core.cli mission launch --strategy-file config/mission_earn_default.txt
