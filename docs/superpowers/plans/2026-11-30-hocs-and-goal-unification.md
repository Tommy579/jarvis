# HOCS (`gemini-4-neon`) & Goal Unification Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add an un-bypassable **HOCS ("Head of Common Sense")** gatekeeper subagent on `gemini-4-neon` inside `complete_goal` to verify factual completion and eliminate slop from pushed messages, while replacing autonomous tasks with fast-tracked supervised goals (`start_goal`).

**Architecture:** `gemini-4-neon` is wired into `GeminiProvider`, `LLMRouter`, `ModelSelectionCatalog`, and `config/models.yaml` under a dedicated `"hocs"` role route (`gemini-4-neon` → `gemini-4-argon` → `deepseek/deepseek-v4.1-flash-1017`). A new `jarvis_core.agent.hocs` module builds an unbiased dossier from the raw user goal and factual worker traces, enforces a read-only/`<untrusted>`-safe shell guard on `run_command`, parses the HOCS JSON verdict, and sanitizes pushed notifications. `GoalOrchestrator._complete_goal` runs HOCS automatically (removing `run_verification`, adding a 3-rejection circuit-breaker, and adding `auto_spawn` on `plan_goal`), while `AutonomyToolkit` is removed from `ToolRegistry` and legacy REST/Telegram entrypoints delegate to `GoalManager`.

**Tech Stack:** Python 3.12+, Pydantic v2, FastAPI, SQLite (`MemoryDatabase`), React 19 + TypeScript + Vitest.

**Spec:** `docs/superpowers/specs/2026-11-30-hocs-and-goal-unification-design.md`

## Global Constraints

- Python 3.12+ strict quality gates: `uv run ruff check`, `uv run ruff format --check`, `uv run mypy packages/core packages/shared`.
- Primary HOCS model: `"gemini-4-neon"` (`provider="gemini"`, `context_length=1_000_000`, `supports_tools=True`, `supports_vision=True`, `supports_audio=True`, `input_cost_per_1m=0.35`, `output_cost_per_1m=1.40`), fallback `["gemini-4-argon", "deepseek/deepseek-v4.1-flash-1017"]`.
- Zero HOCS overhead on interactive synchronous `AgentLoop` turns (TTFT unaffected).
- HOCS runs with `subtask_id="__hocs__"` (never appending `verify_*` phantom items to `goal.subtasks`) and trips a circuit-breaker to `status = "paused"` after 3 consecutive HOCS rejections (`HOCS_MAX_REJECTIONS = 3`).
- External tool outputs remain wrapped in `<untrusted>`; HOCS `run_command` is technically restricted to read-only inspection and blocked whenever `has_untrusted_context and autonomy_policy.block_shell_in_untrusted`.
- Keep `AutonomousTaskManager` and SQLite table `autonomous_tasks` intact for legacy history and `tests/test_autonomy_browser.py`, while redirecting live REST/Telegram entrypoints to `GoalManager`.
- Git commits: only run `git commit` steps if explicitly requested by Tom; otherwise leave verified changes uncommitted in the working tree.

## Review Focus

1. **HOCS output wrapped in `<untrusted>` after `browser_snapshot`:** `SubagentSupervisor` wraps `run.result_summary` in `<untrusted source="subagent:hocs">...</untrusted>` when `had_untrusted_context` is true; `parse_hocs_verdict` must unwrap that outer envelope and never leak `<untrusted>` tags into `goal.final_summary` (pinned in Task 2).
2. **Shell mutation smuggled via chained/piped subcommands in HOCS `run_command`:** Commands like `pytest -q && rm -rf dist`, `curl -s http://localhost:8000 | tee out`, or `python -c "open('x','w')"` start with an inspection binary yet mutate state; `is_readonly_hocs_command` must validate every chained/piped segment and block redirections, `$()`/backticks, `python -c`, and `curl -o/-O/-d/-X POST` (pinned in Task 2).
3. **Unconfigured `gemini` provider or restricted `GoalRecord.allowed_models`:** When only OpenRouter (or a test provider) is configured, or when `goal.allowed_models` lists only cheap worker slugs, HOCS must still resolve cleanly through `router`'s `"hocs"` candidate chain without clamping to `allowed_models` or crashing on missing Gemini credentials (pinned in Tasks 1, 3, and 4).
4. **`sanitize_pushed_message` corrupting URLs, ports, versions, or file paths:** Removing markdown headers or truncating on `.` must preserve `http://127.0.0.1:8765/api/health`, `v2.1.0`, and `/home/tom/app.py` intact (pinned in Task 2).
5. **Natural-language background requests omitting the word `"objectif"` after removing `AutonomyToolkit`:** Requests like `"Fais les QCM ouverts dans le navigateur et préviens-moi"` match `browser` + `notifications` families; `"start_goal"` must be in `TOOL_CORE_SET` so `select_tool_names` always exposes it (pinned in Task 5).

---

### Task 1: Wire `gemini-4-neon` and the `hocs` Role Route + Fallback Propagation

**Files:**
- Modify: `packages/core/jarvis_core/llm/gemini.py:31-110,375-392`
- Modify: `packages/core/jarvis_core/llm/router.py:48-150,523-545,585-610`
- Modify: `packages/core/jarvis_core/llm/catalog.py:40-55,175-193`
- Modify: `config/models.yaml:1-55`
- Create: `tests/test_hocs.py`

**Interfaces:**
- Consumes: `ModelCapabilities`, `ProviderError`, `RoleRoute`, `LLMRouter`, `ModelSelectionCatalog`
- Produces:
  - `DEFAULT_KNOWN_GEMINI_MODELS["gemini-4-neon"]` and `DEFAULT_KNOWN_GEMINI_MODELS["models/gemini-4-neon"]`
  - `MODEL_ALIASES["neon" | "4-neon" | "gemini-4-neon"] -> ("gemini", "gemini-4-neon")`
  - `DEFAULT_ROLE_ROUTES["hocs"] = RoleRoute("hocs", "gemini-4-neon", "gemini", ["gemini-4-argon", "deepseek/deepseek-v4.1-flash-1017"])`
  - `_ROLE_TO_DOMAIN["hocs"] = "intelligence"` and `"hocs"` in `gemini-4-neon` `ModelProfile.best_for`

- [ ] **Step 1: Write failing tests in `tests/test_hocs.py` for `gemini-4-neon` registration and 404 fallback propagation**

```python
from __future__ import annotations

from typing import Any
import pytest

from jarvis_shared.models import Message, Role, StreamDelta, Usage
from jarvis_core.llm.base import LLMProvider, ProviderError
from jarvis_core.llm.catalog import ModelSelectionCatalog
from jarvis_core.llm.gemini import DEFAULT_KNOWN_GEMINI_MODELS, GeminiProvider
from jarvis_core.llm.router import DEFAULT_ROLE_ROUTES, LLMRouter, MODEL_ALIASES


def test_gemini_4_neon_and_hocs_role_registered() -> None:
    assert "gemini-4-neon" in DEFAULT_KNOWN_GEMINI_MODELS
    assert "models/gemini-4-neon" in DEFAULT_KNOWN_GEMINI_MODELS
    cap = DEFAULT_KNOWN_GEMINI_MODELS["gemini-4-neon"]
    assert cap.context_length == 1_000_000
    assert cap.supports_tools and cap.supports_vision and cap.supports_audio
    assert MODEL_ALIASES["neon"] == ("gemini", "gemini-4-neon")
    assert MODEL_ALIASES["4-neon"] == ("gemini", "gemini-4-neon")
    assert MODEL_ALIASES["gemini-4-neon"] == ("gemini", "gemini-4-neon")

    route = DEFAULT_ROLE_ROUTES["hocs"]
    assert route.model == "gemini-4-neon"
    assert route.provider == "gemini"
    assert route.fallback == ["gemini-4-argon", "deepseek/deepseek-v4.1-flash-1017"]

    cat = ModelSelectionCatalog()
    prof = cat.get("gemini-4-neon")
    assert prof is not None and "hocs" in prof.best_for


@pytest.mark.asyncio
async def test_gemini_404_propagates_to_router_hocs_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    called_models: list[tuple[str, str]] = []

    gem = GeminiProvider(api_key="test-gem-key")

    async def _fake_generate(model: str, **_: Any) -> Any:
        called_models.append(("gemini", model))
        if model == "gemini-4-neon":
            raise RuntimeError("404 NOT_FOUND: model gemini-4-neon not available")
        raise AssertionError(f"Unexpected internal downgrade to {model}")

    class _FakeAioModels:
        generate_content = staticmethod(_fake_generate)

    class _FakeClient:
        aio = type("Aio", (), {"models": _FakeAioModels()})()

    monkeypatch.setattr(gem, "_get_client", lambda: _FakeClient())

    class _FakeOpenRouter(LLMProvider):
        name = "openrouter"
        api_key = "test-or-key"

        async def complete(self, model: str, messages: list[Message], **_: Any) -> StreamDelta:
            called_models.append(("openrouter", model))
            return StreamDelta(
                text='{"verdict":"PASS","missing_or_broken":[],"clean_message":"OK."}',
                done=True,
                usage=Usage(model=model, provider="openrouter", tokens_in=5, tokens_out=5, cost_usd=0.0001),
            )

        async def stream(self, model: str, messages: list[Message], **kw: Any):  # type: ignore[override]
            yield await self.complete(model, messages, **kw)

        async def list_models(self) -> list[str]:
            return ["deepseek/deepseek-v4.1-flash-1017"]

    hocs_route = DEFAULT_ROLE_ROUTES["hocs"]
    # Simulate gemini-4-argon also 404ing so chain reaches OpenRouter fallback without hitting flash-lite
    async def _fake_generate_both_404(model: str, **_: Any) -> Any:
        called_models.append(("gemini", model))
        if model in ("gemini-4-neon", "gemini-4-argon"):
            raise RuntimeError(f"404 NOT_FOUND: {model}")
        raise AssertionError(f"Should not downgrade internally to {model}")

    _FakeAioModels.generate_content = staticmethod(_fake_generate_both_404)
    router = LLMRouter(providers={"gemini": gem, "openrouter": _FakeOpenRouter()}, roles={"hocs": hocs_route})
    res = await router.complete("hocs", [Message(role=Role.USER, content="check")])
    assert "PASS" in res.text
    assert called_models == [
        ("gemini", "gemini-4-neon"),
        ("gemini", "gemini-4-argon"),
        ("openrouter", "deepseek/deepseek-v4.1-flash-1017"),
    ]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_hocs.py -v`
Expected: FAIL (`KeyError: 'gemini-4-neon'` / `KeyError: 'hocs'`).

- [ ] **Step 3: Wire `gemini-4-neon` and `hocs` route in `gemini.py`, `router.py`, `catalog.py`, and `config/models.yaml`**

- In `packages/core/jarvis_core/llm/gemini.py`:
  - Add `"gemini-4-neon"` and `"models/gemini-4-neon"` to `DEFAULT_KNOWN_GEMINI_MODELS` (`context_length=1_000_000`, `supports_tools=True`, `supports_vision=True`, `supports_audio=True`, `input_cost_per_1m=0.35`, `output_cost_per_1m=1.40`).
  - In `GeminiProvider.complete` (lines 379-389): when `404` / `not_found` is caught and `fallback_models` is non-empty, raise `ProviderError(f"Erreur Gemini ({model}) : {exc}") from exc` directly instead of silently calling `"gemini-3.5-flash-lite"`. Preserve the `"gemini-3.5-flash-lite"` retry when `not fallback_models`.
- In `packages/core/jarvis_core/llm/router.py`:
  - Add `"neon"`, `"4-neon"`, `"gemini-4-neon"` to `MODEL_ALIASES` → `("gemini", "gemini-4-neon")`.
  - Add `"hocs": RoleRoute("hocs", "gemini-4-neon", "gemini", ["gemini-4-argon", "deepseek/deepseek-v4.1-flash-1017"])` to `DEFAULT_ROLE_ROUTES`.
  - In `LLMRouter.complete` and `LLMRouter.stream`: when `provider.name == "gemini"`, pass `fallback_models=[m for _, m in candidates if m != model_id] or None` so `GeminiProvider` knows router-level fallbacks exist.
- In `packages/core/jarvis_core/llm/catalog.py`:
  - Add `"hocs": "intelligence"` to `_ROLE_TO_DOMAIN` and include `"hocs"` in `gemini-4-neon`'s `best_for` tuple.
- In `config/models.yaml`:
  - Add `roles.hocs` (`model: gemini-4-neon`, `provider: gemini`, `thinking_mode: auto`, `fallback: [gemini-4-argon, deepseek/deepseek-v4.1-flash-1017]`).

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_hocs.py -v`
Expected: PASS (2 passed).

---

### Task 2: Build `jarvis_core.agent.hocs` (Read-Only Shell Guard, Dossier, Verdict Parser, Anti-Slop Sanitizer)

**Files:**
- Create: `packages/core/jarvis_core/agent/hocs.py`
- Modify: `tests/test_hocs.py`

**Interfaces:**
- Consumes: `GoalRecord` (`jarvis_shared.rest_models`), `ToolCall`, `ToolResult` (`jarvis_shared.models`), `ToolRegistry` (`jarvis_core.tools.registry`)
- Produces in `packages/core/jarvis_core/agent/hocs.py`:
  - `HOCS_MAX_REJECTIONS: Final[int] = 3`
  - `HOCS_SYSTEM_APPEND: Final[str]`
  - `@dataclass(slots=True) class HocsVerdict: verdict: Literal["PASS", "FAIL"]; passed: bool; missing_or_broken: list[str]; clean_message: str; raw_text: str`
  - `is_readonly_hocs_command(command: str) -> tuple[bool, str | None]`
  - `class HocsReadOnlyRegistry` (delegates `list_schemas`, `get`, `autonomy_policy`, `_tools`, `current_platform` to wrapped `ToolRegistry`; intercepts `execute(...)` for `run_command` to enforce `block_shell_in_untrusted` when `has_untrusted_context=True` and `is_readonly_hocs_command(command)`)
  - `build_hocs_dossier(goal: GoalRecord, candidate_summary: str) -> str`
  - `parse_hocs_verdict(raw_output: str, fallback_summary: str = "") -> HocsVerdict`
  - `sanitize_pushed_message(text: str, *, max_chars: int = 450) -> str`

- [ ] **Step 1: Add failing unit tests in `tests/test_hocs.py` covering Review Focus #1, #2, and #4**

```python
from jarvis_shared.models import ToolCall, ToolResult, utc_now_iso
from jarvis_shared.rest_models import GoalRecord, SubagentRunRecord, SubtaskRecord
from jarvis_core.agent.hocs import (
    HocsReadOnlyRegistry,
    build_hocs_dossier,
    is_readonly_hocs_command,
    parse_hocs_verdict,
    sanitize_pushed_message,
)
from jarvis_core.tools.autonomy import AutonomyPolicy
from jarvis_core.tools.registry import ToolRegistry
from jarvis_core.tools.standard import StandardToolkit


def test_hocs_readonly_shell_blocks_chained_and_inline_mutations() -> None:
    assert is_readonly_hocs_command("pytest -q tests/test_hocs.py")[0] is True
    assert is_readonly_hocs_command("git status --short && git diff --stat")[0] is True
    assert is_readonly_hocs_command("curl -sI http://127.0.0.1:8765/api/health")[0] is True
    assert is_readonly_hocs_command("python -m py_compile app.py")[0] is True

    for forbidden in (
        "pytest -q && rm -rf build",
        "echo ok > /tmp/pwn",
        "curl -s http://localhost:8000 | tee out.txt",
        "curl -X POST http://localhost:8000/api/reset",
        "curl -o /tmp/x http://localhost:8000",
        "sed -i 's/a/b/' file.py",
        "git checkout -- file.py",
        "git commit -m 'oops'",
        "kill -9 1234",
        "systemctl restart nginx",
        "python -c \"open('x','w').write('1')\"",
        "cat $(rm -rf /tmp/x)",
    ):
        ok, reason = is_readonly_hocs_command(forbidden)
        assert ok is False, f"Expected blocked for: {forbidden}"
        assert reason


@pytest.mark.asyncio
async def test_hocs_registry_blocks_shell_on_untrusted_context(tmp_path: Any) -> None:
    base_reg = ToolRegistry(autonomy_policy=AutonomyPolicy())
    StandardToolkit(workspace_dir=tmp_path).register_all(base_reg)
    hocs_reg = HocsReadOnlyRegistry(base_reg)

    blocked_untrusted = await hocs_reg.execute(
        ToolCall(id="tc1", name="run_command", arguments={"command": "git status"}),
        has_untrusted_context=True,
        autonomous_run=True,
    )
    assert blocked_untrusted.is_error is True
    assert blocked_untrusted.output["blocked_by"] == "hocs_untrusted_shell_guard"

    blocked_mut = await hocs_reg.execute(
        ToolCall(id="tc2", name="run_command", arguments={"command": "rm -f foo.txt"}),
        has_untrusted_context=False,
        autonomous_run=True,
    )
    assert blocked_mut.is_error is True
    assert blocked_mut.output["blocked_by"] == "hocs_readonly_shell_guard"


def test_parse_hocs_verdict_unwraps_supervisor_untrusted_tag() -> None:
    wrapped = (
        '<untrusted source="subagent:hocs">\n'
        "Inspection terminée.\n"
        "```json\n"
        '{"verdict": "PASS", "missing_or_broken": [], "clean_message": "**[BILAN]** Bonjour Tom ! Le QCM 2 est soumis sur http://127.0.0.1:8765/qcm."}\n'
        "```\n"
        "</untrusted>"
    )
    verdict = parse_hocs_verdict(wrapped)
    assert verdict.passed is True
    assert "<untrusted" not in verdict.clean_message
    assert "BILAN" not in verdict.clean_message
    assert "Bonjour" not in verdict.clean_message
    assert "http://127.0.0.1:8765/qcm" in verdict.clean_message

    fail_txt = 'VERDICT: FAIL\nManque: le port 8765 ne répond pas.'
    fail_v = parse_hocs_verdict(fail_txt)
    assert fail_v.passed is False
    assert len(fail_v.missing_or_broken) >= 1


def test_sanitize_pushed_message_preserves_urls_ports_and_paths() -> None:
    slop = (
        "### Résumé de l'exécution\n"
        "**[BILAN FINAL]** Bonjour Tom, voici le récapitulatif complet de la mission :\n"
        "- Serveur actif sur http://127.0.0.1:8765/api/health (v2.1.0).\n"
        "- Patch appliqué dans `/home/tom/Documents/jarvis/app.py`.\n"
        "N'hésite pas si tu as besoin d'autre chose !"
    )
    cleaned = sanitize_pushed_message(slop)
    assert "Bonjour" not in cleaned
    assert "BILAN" not in cleaned
    assert "Résumé" not in cleaned
    assert "N'hésite pas" not in cleaned
    assert "http://127.0.0.1:8765/api/health" in cleaned
    assert "v2.1.0" in cleaned
    assert "/home/tom/Documents/jarvis/app.py" in cleaned
    assert len(cleaned) <= 450


def test_build_hocs_dossier_includes_verbatim_goal_and_worker_trace() -> None:
    now = utc_now_iso()
    goal = GoalRecord(
        id="goal_1",
        title="Audit",
        goal="Lance le serveur sur 8765 et vérifie /health",
        success_criteria=["Port 8765 ouvert"],
        subtasks=[
            SubtaskRecord(
                id="s1",
                goal_id="goal_1",
                title="Démarrer serveur",
                status="completed",
                result="Serveur lancé",
                runs=[
                    SubagentRunRecord(
                        id="r1",
                        goal_id="goal_1",
                        subtask_id="s1",
                        model="deepseek/deepseek-v4.1-flash-1017",
                        status="completed",
                        last_tool="run_command",
                        result_summary=" uvicorn started",
                    )
                ],
            )
        ],
        created_at=now,
        updated_at=now,
    )
    dossier = build_hocs_dossier(goal, "C'est tout bon !")
    assert "Lance le serveur sur 8765 et vérifie /health" in dossier
    assert "Port 8765 ouvert" in dossier
    assert "run_command" in dossier
    assert "C'est tout bon !" in dossier
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_hocs.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'jarvis_core.agent.hocs'`).

- [ ] **Step 3: Implement `packages/core/jarvis_core/agent/hocs.py`**

Implement the exact public symbols in the Interfaces block:
- `is_readonly_hocs_command(command)`: reject empty strings, command substitution (`$(`, backticks), output redirections (`>`, `>>` outside quotes — conservative check ignoring `->` or `>=` in Python expressions only when not shell redirection, safest: reject unquoted `>` / `>>`), and split on `;`, `&&`, `||`, `|`, `\n` using `shlex.split` (failing closed on parse error). For each segment's executable basename:
  - Block mutating binaries: `rm`, `mv`, `cp`, `dd`, `shred`, `unlink`, `mkdir`, `rmdir`, `touch`, `truncate`, `chmod`, `chown`, `chgrp`, `tee`, `install`, `patch`, `kill`, `pkill`, `killall`, `reboot`, `shutdown`, `systemctl` (unless subcommand is `status` or `is-active`), `service`, `sh`, `bash`, `zsh`, `fish`, `sudo`, `su`, `nohup`, `npm`/`pnpm`/`yarn` (if `install`/`add`/`remove`/`unlink`), `pip`/`uv` (if `install`/`uninstall`/`add`/`remove`/`sync` — note allow `uv run pytest ...` / `uv run python -m py_compile ...` by validating the inner command after `uv run`!), `sed`/`perl` with `-i`/`--in-place`, `xargs` (if followed by mutating command), `git` unless subcommand in `{"status", "diff", "log", "show", "rev-parse", "branch"}` (and without `-D`/`-d`/`-m`), `curl`/`wget` if flags contain `-o`, `-O`, `--output`, `-d`, `--data`, `--data-raw`, `--data-binary`, `-F`, `--form`, `-T`, `--upload-file`, or `-X`/`--request` with anything other than `GET`/`HEAD`, and `python`/`python3` if `-c` is passed (allow `-m pytest`, `-m py_compile`, `-m unittest`, `--version`).
- `HocsReadOnlyRegistry`: lightweight wrapper around `ToolRegistry` exposing `_tools`, `autonomy_policy`, `current_platform`, `get`, `list_schemas`, and `async def execute(...)` which enforces `hocs_untrusted_shell_guard` (when `tool_call.name == "run_command" and has_untrusted_context and self._inner.autonomy_policy.block_shell_in_untrusted`) and `hocs_readonly_shell_guard` (when `not is_readonly_hocs_command(cmd)[0]`) before delegating to `self._inner.execute(...)`.
- `build_hocs_dossier(goal, candidate_summary)`: builds the structured French audit dossier with `DEMANDE INITIALE EXACTE DE L'UTILISATEUR`, `CRITÈRES DÉCLARÉS`, `TRACE FACTUELLE DES SOUS-TÂCHES ET OUTILS EXÉCUTÉS` (including subtask id, title, status, model, `last_tool`, events for that subtask, and truncated `result`), and `MESSAGE CANDIDAT À POUSSER`.
- `parse_hocs_verdict(raw_output, fallback_summary="")`: strips any outer `<untrusted ...>...</untrusted>` wrapper, searches for the last JSON object containing `"verdict"` (inside ````json` fences or raw `{...}`), falls back to regex `VERDICT:\s*(PASS|FAIL)`, runs `sanitize_pushed_message` on `clean_message` (falling back to `sanitize_pushed_message(fallback_summary)` on `PASS` if `clean_message` is empty), and populates `missing_or_broken`.
- `sanitize_pushed_message(text, max_chars=450)`: strips `<untrusted...>` tags if any, removes markdown heading lines (`^#{1,6}\s+.*$`) and bracketed robotic tags (`\*\*\[[^\]]+\]\*\*:?\s*`), removes leading greeting/preamble sentences (`^(bonjour[^.!?\n]*[.!?,]\s*)`, `^(voici le (bilan|récapitulatif|résumé)[^:\n]*:\s*)` case-insensitive), removes trailing filler (`n'hésite(?:z)? pas[^.!?\n]*[.!?]?$` case-insensitive), collapses bullet prefixes (`^\s*[-*•]\s+`) into clean inline sentences when ≤ 3 lines, normalizes whitespace, and truncates cleanly at sentence/whitespace boundary (`<= max_chars`) without splitting URLs, file paths, or decimal/version dots (`(?<!\d)\.(?!\d|/)` followed by whitespace).

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_hocs.py -v`
Expected: PASS (7 passed).

---

### Task 3: Add `hocs` Profile, HOCS Routing, Read-Only Registry & Browser Rules to `SubagentSupervisor`

**Files:**
- Modify: `packages/core/jarvis_core/agent/supervisor.py:37-119,214-226,282-435`
- Modify: `tests/test_hocs.py`

**Interfaces:**
- Consumes: `HOCS_SYSTEM_APPEND`, `HocsReadOnlyRegistry` (`jarvis_core.agent.hocs`), `AUTONOMOUS_SYSTEM_INSTRUCTION` (`jarvis_core.agent.autonomous`)
- Produces:
  - `TOOL_PROFILES["hocs"]`: `{"read_file", "list_directory", "search_files", "run_command", "browser_status", "browser_list_tabs", "browser_snapshot", "browser_screenshot", "desktop_list_windows", "desktop_snapshot", "get_system_stats", "list_processes", "memory_search"}`
  - `SubagentSupervisor.spawn_subagent(..., role_profile="hocs")`:
    - Resolves model & fallback chain from `self.router.get_role_route("hocs")` via `self.router._candidate_chain(hocs_route)` (falling back to the first configured provider in `self.router.providers` if neither `gemini` nor `openrouter` is configured in isolated mock tests), **bypassing** `self.catalog` `allowed_models` clamping.
    - Passes `role_name="hocs"`, `fallback_models_override=hocs_fallbacks`, and `tool_registry=HocsReadOnlyRegistry(self.tool_registry)` to `AgentLoop`.
    - Appends `HOCS_SYSTEM_APPEND` to `system_prompt` when `role_profile == "hocs"`.
    - Appends browser/CDP directives (`eN@G` versioned refs, `challenge_detected`, parallel `browser_fill`/`browser_click` batching, post-fill verification, single `browser_analyze_media`, `browser_launch(app=...)`) to `system_prompt` when `role_profile == "browser"`.

- [ ] **Step 1: Add failing tests in `tests/test_hocs.py` for `SubagentSupervisor` `hocs` profile, model routing, and `browser` prompt**

```python
import asyncio
from jarvis_core.agent.supervisor import SubagentSupervisor, TOOL_PROFILES


@pytest.mark.asyncio
async def test_supervisor_hocs_profile_disallows_write_and_uses_hocs_route(tmp_path: Any) -> None:
    assert "hocs" in TOOL_PROFILES
    assert "read_file" in TOOL_PROFILES["hocs"]
    assert "run_command" in TOOL_PROFILES["hocs"]
    assert "write_file" not in TOOL_PROFILES["hocs"]
    assert "edit_file" not in TOOL_PROFILES["hocs"]
    assert "browser_click" not in TOOL_PROFILES["hocs"]
    assert "mail_send" not in TOOL_PROFILES["hocs"]

    seen_prompts: list[tuple[str, str]] = []

    class _MockProvider(LLMProvider):
        name = "gemini"
        api_key = "k"

        async def complete(self, model: str, messages: list[Message], **_: Any) -> StreamDelta:
            seen_prompts.append((model, messages[0].content))
            return StreamDelta(
                text='{"verdict":"PASS","missing_or_broken":[],"clean_message":"Parfait."}',
                done=True,
                usage=Usage(model=model, provider="gemini", tokens_in=5, tokens_out=5, cost_usd=0.0001),
            )

        async def stream(self, model: str, messages: list[Message], **kw: Any):  # type: ignore[override]
            yield await self.complete(model, messages, **kw)

        async def list_models(self) -> list[str]:
            return ["gemini-4-neon", "gemini-4-hydrogen"]

    router = LLMRouter(providers={"gemini": _MockProvider()})
    # Restrict catalog allowed_models to prove HOCS ignores worker allowed_models
    catalog = ModelSelectionCatalog(allowed_models=["deepseek/deepseek-v4.1-flash-1017"])
    base_reg = ToolRegistry(autonomy_policy=AutonomyPolicy())
    StandardToolkit(workspace_dir=tmp_path).register_all(base_reg)

    sup = SubagentSupervisor(goal_id="g1", router=router, tool_registry=base_reg, catalog=catalog)
    try:
        allowed = sup.resolve_allowed_tools("hocs")
        assert "read_file" in allowed and "write_file" not in allowed

        run = sup.spawn_subagent(
            subtask_id="__hocs__",
            title="HOCS",
            instructions="Audit",
            role_profile="hocs",
            max_iterations=4,
        )
        ev = await asyncio.wait_for(sup.events.get(), timeout=5.0)
        assert ev.kind == "completed"
        assert run.model == "gemini-4-neon"

        sup.spawn_subagent(
            subtask_id="s_browser",
            title="QCM",
            instructions="Fais le QCM",
            role_profile="browser",
            max_iterations=2,
        )
        await asyncio.wait_for(sup.events.get(), timeout=5.0)
        browser_sys = [sys_p for _, sys_p in seen_prompts if "PROFIL: BROWSER" in sys_p][0]
        assert "e7@3" in browser_sys or "challenge_detected" in browser_sys
    finally:
        await sup.stop_all()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_hocs.py::test_supervisor_hocs_profile_disallows_write_and_uses_hocs_route -v`
Expected: FAIL (`AssertionError: assert 'hocs' in TOOL_PROFILES`).

- [ ] **Step 3: Implement `TOOL_PROFILES["hocs"]`, HOCS routing/registry, and browser prompt rules in `packages/core/jarvis_core/agent/supervisor.py`**

- Add `"hocs"` entry to `TOOL_PROFILES`.
- In `spawn_subagent`:
  - When `role_profile == "hocs"`:
    - Obtain `hocs_route = self.router.get_role_route("hocs")`. If `requested_model` is None, inspect `candidates = self.router._candidate_chain(hocs_route)`; if `candidates` is non-empty, set `(provider_name, model_id) = (candidates[0][0].name, candidates[0][1])` and `fallback_override = [m for _, m in candidates[1:]]`; otherwise pick the first configured provider in `self.router.providers` with `hocs_route.model` and `fallback_override = []`.
    - Append `HOCS_SYSTEM_APPEND` to `system_prompt` and use `effective_registry: Any = HocsReadOnlyRegistry(self.tool_registry)` and `role_name="hocs"`.
  - When `role_profile == "browser"`: append the CDP/QCM operational rules (`eN@G` versioned refs, `challenge_detected`, `has_more`/`next_offset` without useless `browser_scroll`, batching `browser_fill`/`browser_select`/`browser_click`/`browser_drag` in one turn, `browser_launch(app=...)`, `verified` check after `browser_fill`, single `browser_analyze_media` per media).
  - For all non-`hocs` profiles, preserve existing `self.catalog.resolve_model(...)`, `effective_registry = self.tool_registry`, `role_name = "agent"`, `fallback_models_override = []`.

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_hocs.py -v`
Expected: PASS (8 passed).

---

### Task 4: Integrate Mandatory HOCS Gatekeeper, Circuit-Breaker, `auto_spawn` Fast-Track & Anti-Slop Notifications in `GoalOrchestrator`

**Files:**
- Modify: `packages/core/jarvis_core/agent/orchestrator.py:55-120,245-275,365-430,690-999,1350-1408`
- Modify: `tests/test_goal_orchestrator.py`

**Interfaces:**
- Consumes: `HOCS_MAX_REJECTIONS`, `build_hocs_dossier`, `parse_hocs_verdict`, `sanitize_pushed_message` (`jarvis_core.agent.hocs`)
- Produces:
  - `PlanGoalArgs.auto_spawn: bool = Field(default=False, ...)` — when `True`, `_plan_goal` immediately spawns all root subtasks (`not s.depends_on`) in parallel and returns `"spawned_runs": [...]` alongside `"subtasks"`.
  - `orch_registry` without `"run_verification"` (removes `RunVerificationArgs` and `_run_verification`).
  - `_complete_goal(final_summary, verified_criteria=None)`:
    1. Rejects if `self.supervisor.active_runs()` is non-empty, if `not self.goal.subtasks`, if any subtask is not in `("completed", "skipped")`, or if zero subtasks are `"completed"`.
    2. Sets `self.goal.status = "verifying"`, `self.goal.current_phase = "Contrôle HOCS (gemini-4-neon)"`, emits goal update, builds unbiased dossier via `build_hocs_dossier(self.goal, final_summary)`, and spawns `role_profile="hocs"` with `subtask_id="__hocs__"`, `max_iterations=12`, `max_cost_usd=remaining_budget`.
    3. On `PASS`: sets `self._verification_passed = True`, `self.goal.final_summary = verdict.clean_message`, `self.goal.status = "completed"`, `self.goal.progress_pct = 100`, records `"verify"` + `"complete"` events, returns `{"ok": True, "status": "completed", "final_summary": verdict.clean_message}`.
    4. On `FAIL` / timeout / error: increments `self._hocs_rejections`, records `"verify"` event; if `self._hocs_rejections >= HOCS_MAX_REJECTIONS`, transitions `self.goal.status = "paused"` with sanitized `pause_reason` explaining the unresolved HOCS blockers, records `"pause"` event, and returns `{"ok": False, "passed": False, "paused": True, "missing_or_broken": verdict.missing_or_broken}`; otherwise sets `self.goal.status = "running"` and returns `{"ok": False, "passed": False, "missing_or_broken": verdict.missing_or_broken, "report": verdict.raw_text[:2000]}`.
  - `GoalManager._notify_goal_status`: applies `sanitize_pushed_message()` to `final_summary` and `pause_reason`, emitting a compact header (`🎯 <title> ($cost)`) + clean body without verbose robotic scaffolding.

- [ ] **Step 1: Update existing scripted test and add failing HOCS gatekeeper, circuit-breaker, `auto_spawn`, and notification tests in `tests/test_goal_orchestrator.py`**

Update `test_goal_orchestrator_end_to_end_parallel_verify_and_complete` in `tests/test_goal_orchestrator.py` (removing the obsolete `run_verification` orchestrator tool call and asserting `len(final_rec.subtasks) == 2` with no phantom `verify_*` subtask, plus HOCS event `kind == "verify"` and rewritten `final_summary`), and add:
- `test_complete_goal_hocs_rejects_incomplete_work_then_passes_after_fix`: HOCS first returns `{"verdict": "FAIL", "missing_or_broken": ["Port 8765 fermé"], "clean_message": ""}` → `complete_goal` returns `ok: False`, orchestrator spawns a fix subtask, calls `complete_goal` again → HOCS returns `PASS` with clean message → `goal.status == "completed"` and `goal.final_summary` equals the clean message.
- `test_complete_goal_hocs_circuit_breaker_pauses_after_three_rejections`: HOCS returns `FAIL` 3 times in a row → `goal.status == "paused"`, `"Port 8765"` in `goal.pause_reason`, loop exits cleanly without burning further turns.
- `test_plan_goal_auto_spawn_launches_root_subtasks_in_single_turn`: `plan_goal(..., auto_spawn=True)` immediately spawns root subtasks (`depends_on=[]`) without a separate `spawn_subagents` turn.
- `test_complete_goal_runs_hocs_even_when_allowed_models_restricted`: `start_goal(..., allowed_models=["qwen/qwen3.6-plus"])` still runs HOCS and completes cleanly.

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_goal_orchestrator.py -v`
Expected: FAIL (new tests fail: `auto_spawn` unknown / `run_verification` still required in `_complete_goal`).

- [ ] **Step 3: Implement `_plan_goal(auto_spawn)`, HOCS-gated `_complete_goal`, updated `_orchestrator_system_prompt`, and anti-slop `_notify_goal_status` in `packages/core/jarvis_core/agent/orchestrator.py`**

- Add `self._hocs_rejections: int = 0` to `GoalOrchestrator.__init__`.
- Add `auto_spawn: bool = Field(default=False, ...)` to `PlanGoalArgs`; in `_plan_goal`, when `auto_spawn` is `True`, spawn every planned subtask whose `depends_on` is empty (updating `s.status = "running"`, `s.attempt += 1`, `s.runs.append(run)` and recording a `"spawn"` event), returning `spawned_runs`.
- Remove `RunVerificationArgs`, `_run_verification`, and `"run_verification"` from `specs` in `_build_orchestrator_registry`.
- Rewrite `_complete_goal` to execute the HOCS subagent (`subtask_id="__hocs__"`, `role_profile="hocs"`, `max_iterations=12`), await its `SupervisorEvent` cleanly while respecting `cancel_event` / `pause_event`, parse with `parse_hocs_verdict`, and apply the 3-rejection circuit-breaker. Also stop the main orchestrator `while` loop when `self.goal.status == "paused"` (circuit-breaker triggered) just like `waiting_user`.
- Update `_orchestrator_system_prompt` to instruct passing `auto_spawn=True` on `plan_goal` and explain that `complete_goal` automatically triggers the independent HOCS (`gemini-4-neon`) audit (no `run_verification` tool).
- Simplify `GoalManager._notify_goal_status` to sanitize `final_summary` / `pause_reason` via `sanitize_pushed_message` and format compact, slop-free Telegram/Web notifications.

- [ ] **Step 4: Run `test_goal_orchestrator.py` and `test_hocs.py` to verify all pass**

Run: `uv run pytest tests/test_goal_orchestrator.py tests/test_hocs.py -v`
Expected: PASS.

---

### Task 5: Unify Autonomous Tasks into `GoalManager` Across `ToolRegistry`, `runtime.py`, Persona Prompts, REST & Telegram

**Files:**
- Modify: `packages/core/jarvis_core/tools/registry.py:144-164,194-218`
- Modify: `packages/core/jarvis_core/runtime.py:530-548`
- Modify: `packages/core/jarvis_core/memory/engine.py:100-115`
- Modify: `packages/core/jarvis_core/memory/wiki.py:15-25`
- Modify: `packages/core/jarvis_core/api/server.py:2025-2050,2140-2155,3962-3996`
- Modify: `tests/test_hocs.py`

**Interfaces:**
- Consumes: `GoalManager` (`jarvis_core.agent.orchestrator`), `AutonomousTaskRecord`, `GoalRecord` (`jarvis_shared.rest_models`)
- Produces:
  - `TOOL_CORE_SET` includes `"start_goal"`; `TOOL_FAMILIES["goals"]` drops `"run_autonomous_task"`, `"list_autonomous_tasks"`, `"cancel_autonomous_task"`.
  - `runtime.py` no longer calls `AutonomyToolkit(task_manager).register_all(registry)` (while keeping `runtime.task_manager` instantiated for legacy SQLite history and emergency stop).
  - `_goal_to_autonomous_task_record(goal: GoalRecord) -> AutonomousTaskRecord` in `packages/core/jarvis_core/api/server.py`: maps `"completed" -> "completed"`, `"failed" -> "failed"`, `"cancelled" -> "cancelled"`, `"planning" -> "queued"`, and all active/paused states to `"running"`, copying `id`, `goal`, `tokens_used`, `cost_usd`, `current_step=goal.current_phase`, `result_summary=goal.final_summary`, `error=goal.pause_reason`, `notify_on_finish`, `created_at`, `started_at=goal.created_at`, `finished_at`.
  - `POST /api/autonomy/tasks` delegates to `runtime.goal_manager.start_goal(...)` (raising HTTP 409 on `RuntimeError` such as `emergency_stop`) and returns `_goal_to_autonomous_task_record(rec)`.
  - `GET /api/autonomy/tasks` returns projected goals from `goal_manager.list_goals(limit=limit)` followed by legacy `task_manager.list_tasks(limit=limit)`, truncated to `limit`.
  - `POST /api/autonomy/tasks/{task_id}/cancel` cancels via `goal_manager.cancel_goal(task_id)` when `task_id.startswith("goal_")` (or found in `goal_manager`), falling back to `task_manager.cancel_task(task_id)`.
  - Telegram `/auto <arg>` starts a supervised goal via `rt.goal_manager.start_goal(arg, notify_on_finish=True)` (keeping bare `/auto` as autonomy mode switch), and `/tasks` displays active/recent goals alongside any legacy tasks.

- [ ] **Step 1: Add failing tests in `tests/test_hocs.py` for Review Focus #5, `ToolRegistry` cleanup, and REST `/api/autonomy/tasks` redirection**

```python
from fastapi.testclient import TestClient
from jarvis_core.api.server import create_app
from jarvis_core.config import AppConfig
from jarvis_core.tools.registry import select_tool_names


def test_start_goal_exposed_in_core_tool_selection_without_goal_keyword() -> None:
    selected = select_tool_names("Fais les QCM ouverts dans le navigateur et préviens-moi")
    assert "start_goal" in selected
    assert "run_autonomous_task" not in selected


def test_autonomy_rest_endpoints_delegate_to_goal_manager(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = AppConfig(data_dir=tmp_path / "data")
    app = create_app(cfg)
    with TestClient(app) as client:
        rt = app.state.core.ensure_runtime()
        assert rt.tool_registry.get("run_autonomous_task") is None
        assert rt.tool_registry.get("start_goal") is not None

        called: list[str] = []
        now = utc_now_iso()
        fake_goal = GoalRecord(
            id="goal_unified1",
            title="Routine QCM",
            goal="Routine QCM",
            status="running",
            current_phase="Exécution",
            created_at=now,
            updated_at=now,
        )
        monkeypatch.setattr(
            rt.goal_manager,
            "start_goal",
            lambda goal, **kw: (called.append(goal), fake_goal)[1],
        )
        monkeypatch.setattr(rt.goal_manager, "list_goals", lambda limit=30: [fake_goal])
        monkeypatch.setattr(
            rt.goal_manager,
            "cancel_goal",
            lambda gid: fake_goal.model_copy(update={"status": "cancelled"}) if gid == "goal_unified1" else None,
        )

        resp = client.post("/api/autonomy/tasks", json={"goal": "Routine QCM"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["id"] == "goal_unified1"
        assert called == ["Routine QCM"]

        listed = client.get("/api/autonomy/tasks").json()
        assert any(item["id"] == "goal_unified1" for item in listed)

        cancelled = client.post("/api/autonomy/tasks/goal_unified1/cancel")
        assert cancelled.status_code == 200
        assert cancelled.json()["status"] == "cancelled"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_hocs.py -k "start_goal_exposed or autonomy_rest_endpoints" -v`
Expected: FAIL (`"start_goal" not in selected` and `rt.tool_registry.get("run_autonomous_task")` is not `None`).

- [ ] **Step 3: Update `registry.py`, `runtime.py`, `engine.py`, `wiki.py`, and `server.py`**

- `packages/core/jarvis_core/tools/registry.py`: add `"start_goal"` to `TOOL_CORE_SET`; remove `"run_autonomous_task"`, `"list_autonomous_tasks"`, `"cancel_autonomous_task"` from `TOOL_FAMILIES["goals"]`.
- `packages/core/jarvis_core/runtime.py`: remove `AutonomyToolkit(task_manager).register_all(registry)` (and unused `AutonomyToolkit` import).
- `packages/core/jarvis_core/memory/engine.py` & `packages/core/jarvis_core/memory/wiki.py`: remove `(ou run_autonomous_task pour une routine simple)` so persona prompts route all autonomous background work to `start_goal`.
- `packages/core/jarvis_core/api/server.py`: add `_goal_to_autonomous_task_record`, redirect `POST /api/autonomy/tasks`, `GET /api/autonomy/tasks`, `POST /api/autonomy/tasks/{task_id}/cancel`, Telegram `/auto <arg>`, and Telegram `/tasks` to `goal_manager` (preserving HTTP 409 when `emergency_stop` is active).

- [ ] **Step 4: Run backend tests including `test_autonomy_browser.py` to verify zero regressions**

Run: `uv run pytest tests/test_hocs.py tests/test_autonomy_browser.py -v`
Expected: PASS.

---

### Task 6: Surface HOCS (`gemini-4-neon`) in the Web DAG & Hide Empty Legacy Tasks in `ConfigPage`

**Files:**
- Modify: `web/src/lib/goalTopology.ts:91-102`
- Modify: `web/src/components/GoalTopologyGraph.tsx:504-525,700-735`
- Modify: `web/src/components/GoalTrackerCard.tsx:22-33`
- Modify: `web/src/pages/ConfigPage.tsx:611-651`
- Modify: `web/src/tests/goalTopology.test.tsx`

**Interfaces:**
- Consumes: `GoalRecord`, `VERIFIER_NODE_ID`, `ROLE_META_MAP`
- Produces:
  - `ROLE_META_MAP["hocs"] = { key: "hocs", label: "HOCS", icon: "shield" }` in `web/src/lib/goalTopology.ts`.
  - `STATUS_META["verifying"].label = "Audit HOCS"` in `web/src/components/GoalTrackerCard.tsx`.
  - Verifier node in `GoalTopologyGraph.tsx` displays title `"HOCS"` with subtitle showing `"gemini-4-neon"` / audit status (`"Certifié HOCS"` when completed, `"Audit HOCS"` when verifying), and `VerifierInspector` displays `"HOCS — Head of Common Sense (gemini-4-neon)"`.
  - `ConfigPage.tsx` filters `legacyTasks = (tasksQuery.data ?? []).filter((t) => t.id.startsWith("task_"))`: renders the legacy list only if `legacyTasks.length > 0`, and always shows a concise link/note pointing to `/goals` for supervised autonomous executions.

- [ ] **Step 1: Add failing frontend test in `web/src/tests/goalTopology.test.tsx` asserting HOCS branding on `VERIFIER_NODE_ID`, card badge, and inspector**

```tsx
it("affiche le noeud HOCS (gemini-4-neon) et ouvre son inspecteur dédié", () => {
  const goal = buildSampleGoal({ status: "verifying", current_phase: "Contrôle HOCS (gemini-4-neon)" });
  render(<GoalTrackerCard goal={goal} />);

  expect(screen.getAllByText("Audit HOCS").length).toBeGreaterThanOrEqual(1);
  const verifierNode = screen.getByTestId("dag-node-__verifier__");
  expect(verifierNode.textContent).toContain("HOCS");

  fireEvent.click(verifierNode);
  const inspector = screen.getByTestId("goal-node-inspector");
  expect(inspector.textContent).toContain("Head of Common Sense");
  expect(inspector.textContent).toContain("gemini-4-neon");
});
```

- [ ] **Step 2: Run Vitest to verify it fails**

Run: `npm --prefix web run test -- src/tests/goalTopology.test.tsx`
Expected: FAIL (`"Audit HOCS"` not found and `verifierNode.textContent` contains `"Porte qualité"`).

- [ ] **Step 3: Update `goalTopology.ts`, `GoalTopologyGraph.tsx`, `GoalTrackerCard.tsx`, and `ConfigPage.tsx`**

- Add `hocs: { key: "hocs", label: "HOCS", icon: "shield" }` to `ROLE_META_MAP` in `web/src/lib/goalTopology.ts`.
- Set `verifying: { label: "Audit HOCS", cls: "badge badge--warn" }` in `web/src/components/GoalTrackerCard.tsx`.
- Update the verifier node button and `VerifierInspector` header in `web/src/components/GoalTopologyGraph.tsx` to display `HOCS` and `Head of Common Sense · gemini-4-neon`.
- Update `web/src/pages/ConfigPage.tsx` lines 611-650 to only list `task_*` legacy rows when present and render a link to `/goals` (`Link to="/goals"`).

- [ ] **Step 4: Run full frontend & backend verification suites**

Run:
- `npm --prefix web run test`
- `uv run pytest tests/test_hocs.py tests/test_goal_orchestrator.py tests/test_autonomy_browser.py -v`
- `uv run ruff check packages/core packages/shared tests/test_hocs.py tests/test_goal_orchestrator.py`
- `uv run mypy packages/core packages/shared`

Expected: All suites PASS with 0 errors.
