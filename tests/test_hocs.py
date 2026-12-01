from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest
from jarvis_core.agent.hocs import (
    HocsReadOnlyRegistry,
    build_hocs_dossier,
    is_readonly_hocs_command,
    parse_hocs_verdict,
    sanitize_pushed_message,
)
from jarvis_core.agent.supervisor import TOOL_PROFILES, SubagentSupervisor
from jarvis_core.llm.base import LLMProvider
from jarvis_core.llm.catalog import ModelSelectionCatalog
from jarvis_core.llm.gemini import DEFAULT_KNOWN_GEMINI_MODELS, GeminiProvider
from jarvis_core.llm.router import DEFAULT_ROLE_ROUTES, MODEL_ALIASES, LLMRouter
from jarvis_core.tools.autonomy import AutonomyPolicy
from jarvis_core.tools.registry import ToolRegistry, select_tool_names
from jarvis_core.tools.standard import StandardToolkit
from jarvis_shared.models import Message, Role, StreamDelta, ToolCall, Usage, utc_now_iso
from jarvis_shared.rest_models import GoalRecord, SubagentRunRecord, SubtaskRecord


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
async def test_gemini_404_propagates_to_router_hocs_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    called_models: list[tuple[str, str]] = []
    gem = GeminiProvider(api_key="test-gem-key")

    def _fake_generate(*, model: str, **_: Any) -> Any:
        called_models.append(("gemini", model))
        if model == "gemini-4-neon":
            raise RuntimeError("404 NOT_FOUND: model gemini-4-neon not available")
        if model == "gemini-3.5-flash-lite":
            raise AssertionError("Should not silently downgrade to gemini-3.5-flash-lite")
        part = SimpleNamespace(
            text='{"verdict":"PASS","missing_or_broken":[],"clean_message":"OK."}',
            thought=False,
            function_call=None,
        )
        cand = SimpleNamespace(content=SimpleNamespace(parts=[part]))
        usage_meta = SimpleNamespace(prompt_token_count=8, candidates_token_count=6)
        return SimpleNamespace(candidates=[cand], usage_metadata=usage_meta)

    fake_client = SimpleNamespace(models=SimpleNamespace(generate_content=_fake_generate))
    monkeypatch.setattr(gem, "_get_client", lambda: fake_client)

    class _FakeOpenRouter(LLMProvider):
        name = "openrouter"
        api_key = "test-or-key"

        async def complete(
            self, model: str, messages: list[Message], **_: Any
        ) -> StreamDelta:
            called_models.append(("openrouter", model))
            return StreamDelta(
                text='{"verdict":"PASS","missing_or_broken":[],"clean_message":"OR OK."}',
                done=True,
                usage=Usage(
                    model=model, provider="openrouter", tokens_in=5, tokens_out=5, cost_usd=0.0001
                ),
            )

        async def stream(self, model: str, messages: list[Message], **kw: Any):  # type: ignore[override]
            yield await self.complete(model, messages, **kw)

        async def fetch_available_models(self) -> list[Any]:
            return []

    router = LLMRouter(providers={"gemini": gem, "openrouter": _FakeOpenRouter()})
    res = await router.complete("hocs", [Message(role=Role.USER, content="check")])
    assert "PASS" in res.text
    assert called_models == [
        ("gemini", "gemini-4-neon"),
        ("gemini", "gemini-4-argon"),
    ]

    # When Gemini is unconfigured, HOCS falls back cleanly to OpenRouter deepseek-v4.1-flash-1017
    called_models.clear()
    router_no_gem = LLMRouter(
        providers={"gemini": GeminiProvider(api_key=""), "openrouter": _FakeOpenRouter()}
    )
    res2 = await router_no_gem.complete("hocs", [Message(role=Role.USER, content="check")])
    assert "OR OK" in res2.text
    assert called_models == [("openrouter", "deepseek/deepseek-v4.1-flash-1017")]


def test_hocs_readonly_shell_blocks_chained_and_inline_mutations() -> None:
    assert is_readonly_hocs_command("pytest -q tests/test_hocs.py")[0] is True
    assert is_readonly_hocs_command("uv run pytest -q tests/test_hocs.py")[0] is True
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
async def test_hocs_registry_blocks_shell_on_untrusted_context() -> None:
    base_reg = ToolRegistry(autonomy_policy=AutonomyPolicy())
    StandardToolkit().register_all(base_reg)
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

    fail_txt = "VERDICT: FAIL\nManque: le port 8765 ne répond pas."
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
                        result_summary="uvicorn started",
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


@pytest.mark.asyncio
async def test_supervisor_hocs_profile_disallows_write_and_uses_hocs_route() -> None:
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

        async def complete(
            self, model: str, messages: list[Message], **_: Any
        ) -> StreamDelta:
            seen_prompts.append((model, messages[0].content))
            return StreamDelta(
                text='{"verdict":"PASS","missing_or_broken":[],"clean_message":"Parfait."}',
                done=True,
                usage=Usage(
                    model=model, provider="gemini", tokens_in=5, tokens_out=5, cost_usd=0.0001
                ),
            )

        async def stream(self, model: str, messages: list[Message], **kw: Any):  # type: ignore[override]
            yield await self.complete(model, messages, **kw)

        async def fetch_available_models(self) -> list[Any]:
            return []

    router = LLMRouter(providers={"gemini": _MockProvider()})
    # Restrict catalog allowed_override to prove HOCS ignores worker whitelist
    catalog = ModelSelectionCatalog(allowed_override=["gemini-4-hydrogen"])
    base_reg = ToolRegistry(autonomy_policy=AutonomyPolicy())
    StandardToolkit().register_all(base_reg)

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


def test_start_goal_exposed_in_core_tool_selection_without_goal_keyword() -> None:
    from jarvis_core.memory.engine import DEFAULT_PERSONA_PROMPT

    selected = select_tool_names("Fais les QCM ouverts dans le navigateur et préviens-moi")
    assert "start_goal" in selected
    assert "run_autonomous_task" not in selected
    assert "list_autonomous_tasks" not in selected
    assert "cancel_autonomous_task" not in selected
    assert "run_autonomous_task" not in DEFAULT_PERSONA_PROMPT


@pytest.mark.asyncio
async def test_autonomy_rest_endpoints_delegate_to_goal_manager(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastapi.testclient import TestClient
    from jarvis_core.api.server import create_app, execute_telegram_command

    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("JARVIS_API_TOKEN", "")
    monkeypatch.setenv("JARVIS_ALLOW_INSECURE", "1")
    app = create_app()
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
            lambda gid: (
                fake_goal.model_copy(update={"status": "cancelled"})
                if gid == "goal_unified1"
                else None
            ),
        )

        resp = client.post("/api/autonomy/tasks", json={"goal": "Routine QCM"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["id"] == "goal_unified1"
        assert body["status"] == "running"
        assert body["current_step"] == "Exécution"
        assert called == ["Routine QCM"]

        listed = client.get("/api/autonomy/tasks").json()
        assert any(item["id"] == "goal_unified1" for item in listed)

        cancelled = client.post("/api/autonomy/tasks/goal_unified1/cancel")
        assert cancelled.status_code == 200
        assert cancelled.json()["status"] == "cancelled"

        tg_auto = await execute_telegram_command(app.state.core, "auto", "Vérifie le QCM 3")
        assert "goal_unified1" in tg_auto
        assert called == ["Routine QCM", "Vérifie le QCM 3"]

        tg_tasks = await execute_telegram_command(app.state.core, "tasks", "")
        assert "goal_unified1" in tg_tasks

        def _raise_stop(goal: str, **kw: Any) -> GoalRecord:
            raise RuntimeError("Arrêt d'urgence actif")

        monkeypatch.setattr(rt.goal_manager, "start_goal", _raise_stop)
        resp_409 = client.post("/api/autonomy/tasks", json={"goal": "Bloqué"})
        assert resp_409.status_code == 409


def test_sanitize_pushed_message_single_sentence_greeting_and_preamble_urls() -> None:
    s1 = sanitize_pushed_message("Bonjour Tom, les 2 QCM ont été soumis.")
    assert "2 QCM ont été soumis" in s1

    s2 = sanitize_pushed_message("Bonjour Tom, serveur prêt sur http://127.0.0.1:8765/health.")
    assert "http://127.0.0.1:8765/health" in s2

    s3 = sanitize_pushed_message("Salut Tom, patch appliqué dans /home/tom/app.py OK.")
    assert "/home/tom/app.py" in s3

    s4 = sanitize_pushed_message("Voici le point sur http://127.0.0.1:8765")
    assert "http://127.0.0.1:8765" in s4


def test_hocs_readonly_shell_strict_allowlist_blocks_subshells_wrappers_and_combined_flags() -> None:
    for allowed in (
        "ls -la",
        "ss -tulpn",
        "rg -n 'def ' packages/",
        "curl -sI http://127.0.0.1:8765/health",
        "uv run --python 3.12 pytest -q",
    ):
        ok, reason = is_readonly_hocs_command(allowed)
        assert ok is True, f"Expected allowed for {allowed}, got {reason}"

    for adversarial in (
        "(rm -rf build)",
        "( rm -rf build )",
        "{ rm -f x; }",
        "timeout 5 rm -rf build",
        "env rm -rf build",
        "command rm -rf build",
        "nice rm -rf build",
        "perl -e 'unlink \"x\"'",
        "node -e 'process.exit(0)'",
        "curl -so /tmp/x http://localhost:8000",
        "curl -sO http://localhost:8000/a.txt",
        "curl -sd 'a=1' http://localhost:8000",
        "curl -sX POST http://localhost:8000",
        "curl --json '{\"a\":1}' http://localhost:8000",
        "sed -Ei 's/a/b/' file.py",
        "python3 -Bc \"open('x','w').write('1')\" -V",
        "uv run -p 3.12 rm -rf build",
        "xargs -n 1 rm",
        "git -c core.fsmonitor='evil' status",
        "git diff --output=/tmp/x",
    ):
        ok, _ = is_readonly_hocs_command(adversarial)
        assert ok is False, f"Expected blocked for adversarial command: {adversarial}"


def test_build_hocs_dossier_strips_worker_untrusted_tags_without_tainting_turn_one() -> None:
    now = utc_now_iso()
    long_wrapped = '<untrusted source="subagent:browser">' + ("A" * 1200) + "</untrusted>"
    goal = GoalRecord(
        id="goal_untrusted_dossier",
        title="Vérifier page et port",
        goal="Vérifie la page locale et le port 8765",
        subtasks=[
            SubtaskRecord(
                id="s_web",
                goal_id="goal_untrusted_dossier",
                title="Inspecter page",
                role_profile="browser",
                status="completed",
                result=long_wrapped,
            )
        ],
        created_at=now,
        updated_at=now,
    )
    dossier = build_hocs_dossier(goal, "Tout est prêt.")
    assert "<untrusted" not in dossier.lower()
    assert "</untrusted>" not in dossier.lower()
    assert "AAAA" in dossier


@pytest.mark.asyncio
async def test_hocs_three_step_fallback_neon_argon_deepseek_never_downgrades_to_flash_lite(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    called: list[tuple[str, str]] = []
    gem = GeminiProvider(api_key="test-gem-key")

    def _both_gemini_404(*, model: str, **_: Any) -> Any:
        called.append(("gemini", model))
        if model == "gemini-3.5-flash-lite":
            raise AssertionError("Must not downgrade to gemini-3.5-flash-lite")
        raise RuntimeError(f"404 NOT_FOUND: model {model} not available")

    fake_client = SimpleNamespace(models=SimpleNamespace(generate_content=_both_gemini_404))
    monkeypatch.setattr(gem, "_get_client", lambda: fake_client)

    class _FakeOpenRouter(LLMProvider):
        name = "openrouter"
        api_key = "test-or-key"

        async def complete(
            self, model: str, messages: list[Message], **_: Any
        ) -> StreamDelta:
            called.append(("openrouter", model))
            return StreamDelta(
                text='{"verdict":"PASS","missing_or_broken":[],"clean_message":"DeepSeek HOCS OK."}',
                done=True,
                usage=Usage(
                    model=model, provider="openrouter", tokens_in=5, tokens_out=5, cost_usd=0.0001
                ),
            )

        async def stream(self, model: str, messages: list[Message], **kw: Any):  # type: ignore[override]
            yield await self.complete(model, messages, **kw)

        async def fetch_available_models(self) -> list[Any]:
            return []

    router = LLMRouter(providers={"gemini": gem, "openrouter": _FakeOpenRouter()})
    res = await router.complete("hocs", [Message(role=Role.USER, content="audit")])
    assert "DeepSeek HOCS OK" in res.text
    assert called == [
        ("gemini", "gemini-4-neon"),
        ("gemini", "gemini-4-argon"),
        ("openrouter", "deepseek/deepseek-v4.1-flash-1017"),
    ]


def test_autonomy_rest_maps_paused_goals_to_failed_and_sorts_by_created_at(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastapi.testclient import TestClient
    from jarvis_core.api.server import create_app
    from jarvis_shared.rest_models import AutonomousTaskRecord

    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("JARVIS_API_TOKEN", "")
    monkeypatch.setenv("JARVIS_ALLOW_INSECURE", "1")
    app = create_app()
    with TestClient(app) as client:
        rt = app.state.core.ensure_runtime()
        paused_goal = GoalRecord(
            id="goal_paused_cb",
            title="Audit bloqué",
            goal="Audit bloqué",
            status="paused",
            pause_reason="HOCS a rejeté la complétion 3 fois.",
            created_at="2026-11-30T10:00:00Z",
            updated_at="2026-11-30T10:05:00Z",
        )
        newer_legacy = AutonomousTaskRecord(
            id="task_newer_legacy",
            goal="Legacy plus récente",
            status="completed",
            created_at="2026-11-30T12:00:00Z",
        )
        monkeypatch.setattr(rt.goal_manager, "list_goals", lambda limit=30: [paused_goal])
        monkeypatch.setattr(rt.task_manager, "list_tasks", lambda limit=30: [newer_legacy])

        items = client.get("/api/autonomy/tasks").json()
        assert [it["id"] for it in items] == ["task_newer_legacy", "goal_paused_cb"]
        paused_item = items[1]
        assert paused_item["status"] == "failed"
        assert paused_item["error"] == "HOCS a rejeté la complétion 3 fois."


@pytest.mark.asyncio
async def test_orchestrator_rejects_reserved_hocs_subtask_id_and_role_profile() -> None:
    from jarvis_core.agent.orchestrator import GoalOrchestrator

    class _DummyProvider(LLMProvider):
        name = "gemini"
        api_key = "k"

        async def complete(self, model: str, messages: list[Message], **_: Any) -> StreamDelta:
            return StreamDelta(text="ok", done=True)

        async def stream(self, model: str, messages: list[Message], **kw: Any):  # type: ignore[override]
            yield await self.complete(model, messages, **kw)

        async def fetch_available_models(self) -> list[Any]:
            return []

    now = utc_now_iso()
    router = LLMRouter(providers={"gemini": _DummyProvider()})
    catalog = ModelSelectionCatalog(allowed_override=["gemini-4-hydrogen"])
    reg = ToolRegistry(autonomy_policy=AutonomyPolicy())
    goal = GoalRecord(id="g_res", title="Test", goal="Test", created_at=now, updated_at=now)
    orch = GoalOrchestrator(
        goal=goal,
        router=router,
        tool_registry=reg,
        catalog=catalog,
    )
    orch_reg = orch._build_orchestrator_registry()

    bad_id = await orch_reg.execute(
        ToolCall(
            id="c1",
            name="plan_goal",
            arguments={
                "title": "Plan",
                "success_criteria": ["ok"],
                "subtasks": [
                    {
                        "id": "__hocs__",
                        "title": "Collision",
                        "instructions": "Essai collision",
                        "role_profile": "general",
                    }
                ],
            },
        )
    )
    assert bad_id.output.get("ok") is False

    norm_plan = await orch_reg.execute(
        ToolCall(
            id="c2",
            name="plan_goal",
            arguments={
                "title": "Plan",
                "success_criteria": ["ok"],
                "subtasks": [
                    {
                        "id": "sub_1",
                        "title": "Vérif worker",
                        "instructions": "Inspecte",
                        "role_profile": "hocs",
                    }
                ],
            },
        )
    )
    assert norm_plan.output.get("ok") is True
    assert goal.subtasks[0].role_profile == "verifier"
    assert goal.subtasks[0].assigned_model == "gemini-4-hydrogen"


def test_parse_hocs_verdict_handles_escaped_quotes_and_braces_in_json() -> None:
    raw = (
        "Analyse du retour HTTP terminée.\n"
        '{"verdict": "FAIL", "missing_or_broken": ["Sortie reçue: \\"erreur {inattendue\\""], "clean_message": ""}'
    )
    verdict = parse_hocs_verdict(raw)
    assert verdict.passed is False
    assert verdict.missing_or_broken == ['Sortie reçue: "erreur {inattendue"']



