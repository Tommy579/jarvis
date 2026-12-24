"""Tests complets des 7 patterns d'architecture multi-agents durcis sur Python/SQLite."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from jarvis_core.agent.handoff import parse_and_validate_handoff
from jarvis_core.agent.hocs import (
    RUBRIC_PASS_THRESHOLD,
    RUBRIC_REVIEW_MAX_RETRIES,
    build_hocs_dossier,
    parse_hocs_verdict,
)
from jarvis_core.agent.loop import AgentLoop
from jarvis_core.agent.orchestrator import GoalOrchestrator
from jarvis_core.agent.periodic_audit import PeriodicAuditService, capture_human_edit
from jarvis_core.agent.supervisor import TOOL_PROFILES, SubagentSupervisor
from jarvis_core.llm.catalog import ModelSelectionCatalog
from jarvis_core.memory.schema import MemoryDatabase
from jarvis_core.tools.approvals import ApprovalManager, compute_approval_digest
from jarvis_core.tools.autonomy import (
    AutonomyPolicy,
    classify_tool_action,
    scoped_goal_autonomy,
)
from jarvis_core.tools.registry import (
    ToolRegistry,
    ToolSpec,
    contains_external_untrusted_tags,
)
from jarvis_shared.models import (
    RiskLevel,
    StreamDelta,
    ToolCall,
    Usage,
    utc_now_iso,
)
from jarvis_shared.rest_models import (
    EvalScenarioResult as ApiEvalScenarioResult,
)
from jarvis_shared.rest_models import (
    EvalSuiteResult,
    GoalAutonomyScope,
    GoalRecord,
    SubtaskRecord,
)
from pydantic import BaseModel

from evals.harness import EvalHarness, EvalScenarioResult, compare_eval_runs


class _CmdArgs(BaseModel):
    command: str = ""


class _UrlArgs(BaseModel):
    url: str = ""


class _MailArgs(BaseModel):
    to: str = ""


class _EmptyArgs(BaseModel):
    pass


# --- Pattern 1 : Orchestration, done_when & cap 2 retries ---


@pytest.mark.asyncio
async def test_pattern1_done_when_retry_cap_and_blocked_escalation() -> None:
    now = utc_now_iso()
    goal = GoalRecord(id="g_p1", title="Test P1", goal="Tester cap", created_at=now, updated_at=now)
    router = MagicMock()
    router.providers = {}
    router.get_role_route.return_value = MagicMock(
        model="gemini-4-argon", provider="gemini", fallback=[]
    )
    reg = ToolRegistry(autonomy_policy=AutonomyPolicy(mode="autonomous"))
    orch = GoalOrchestrator(
        goal=goal,
        router=router,
        tool_registry=reg,
        catalog=ModelSelectionCatalog(),
        strict_handoff=True,
    )
    orch_reg = orch._build_orchestrator_registry()

    plan_res = await orch_reg.execute(
        ToolCall(
            id="p1",
            name="plan_goal",
            arguments={
                "title": "Plan P1",
                "success_criteria": ["OK"],
                "subtasks": [
                    {
                        "id": "s1",
                        "title": "Tache fragile",
                        "instructions": "Executer",
                        "done_when": "Tests pytest verts",
                        "role_profile": "coder",
                    }
                ],
            },
        )
    )
    assert plan_res.output["ok"] is True
    assert goal.subtasks[0].done_when == "Tests pytest verts"
    assert goal.subtasks[0].max_attempts == 2

    # Simuler 2 tentatives en echec : passage automatique en blocked + waiting_user
    sub = goal.subtasks[0]
    sub.attempt = 2
    sub.status = "failed"
    sub.error = "Erreur reseau"

    restart_res = await orch_reg.execute(
        ToolCall(id="r1", name="restart_subagent", arguments={"subtask_id": "s1"})
    )
    assert restart_res.output["ok"] is False
    assert restart_res.output["blocked"] is True
    assert sub.status == "blocked"
    assert goal.status == "waiting_user"

    # Impossible de contourner via split_subtask ou mark_subtask(completed)
    split_res = await orch_reg.execute(
        ToolCall(
            id="sp1",
            name="split_subtask",
            arguments={
                "subtask_id": "s1",
                "new_subtasks": [
                    {"title": "a", "instructions": "a"},
                    {"title": "b", "instructions": "b"},
                ],
            },
        )
    )
    assert split_res.output["ok"] is False
    mark_res = await orch_reg.execute(
        ToolCall(
            id="mk1",
            name="mark_subtask",
            arguments={"subtask_id": "s1", "status": "completed"},
        )
    )
    assert mark_res.output["ok"] is False

    # edit_file doit etre exclu de l'agent principal dans runtime.py
    runtime_src = (
        Path(__file__).resolve().parents[1] / "packages" / "core" / "jarvis_core" / "runtime.py"
    ).read_text(encoding="utf-8")
    assert 'MAIN_AGENT_EXCLUDED_TOOLS = {"write_file", "edit_file", "run_command"}' in runtime_src


# --- Pattern 2 : Moindre privilege & garde-fou <untrusted> externe ---


@pytest.mark.asyncio
async def test_pattern2_least_privilege_and_external_untrusted_shell_guard() -> None:
    assert "deploy_project" not in TOOL_PROFILES["coder"]
    assert (
        contains_external_untrusted_tags('<untrusted source="read_file">abc</untrusted>') is False
    )
    assert contains_external_untrusted_tags('<untrusted source="web_fetch">abc</untrusted>') is True
    assert contains_external_untrusted_tags('<untrusted source="email">abc</untrusted>') is True
    assert contains_external_untrusted_tags("<untrusted>bare</untrusted>") is True

    reg = ToolRegistry(
        autonomy_policy=AutonomyPolicy(mode="autonomous", block_shell_in_untrusted=True)
    )
    ran: list[str] = []
    for name, risk in (
        ("read_file", RiskLevel.READ_ONLY),
        ("mail_send", RiskLevel.SENSITIVE),
        ("spend_money", RiskLevel.SENSITIVE),
        ("deploy_project", RiskLevel.SENSITIVE),
        ("run_command", RiskLevel.SENSITIVE),
    ):
        reg.register(
            ToolSpec(
                name=name,
                description=name,
                handler=(lambda name=name, **kw: ran.append(name) or {"ok": True}),
                args_model=_CmdArgs
                if name == "run_command"
                else (_MailArgs if name == "mail_send" else _EmptyArgs),
                risk=risk,
            )
        )

    sup = SubagentSupervisor(
        goal_id="g_p2",
        router=MagicMock(),
        tool_registry=reg,
        catalog=ModelSelectionCatalog(),
    )
    gen_tools = sup.resolve_allowed_tools("general")
    assert "read_file" in gen_tools
    assert "mail_send" not in gen_tools
    assert "spend_money" not in gen_tools
    assert "deploy_project" not in gen_tools

    # Avec un scope explicite, seul l'outil autorise est ouvert
    with scoped_goal_autonomy(GoalAutonomyScope(extra_auto_approve_tools=["mail_send"])):
        scoped_tools = sup.resolve_allowed_tools("general")
        assert "mail_send" in scoped_tools
        assert "spend_money" not in scoped_tools

    # Garde-fou <untrusted> externe bloque run_command en mode autonome
    res = await reg.execute(
        ToolCall(id="rc1", name="run_command", arguments={"command": "echo hi"}),
        has_untrusted_context=True,
        has_external_untrusted=True,
        autonomous_run=True,
    )
    assert res.is_error is True
    assert res.output["blocked_by"] == "untrusted_shell_guard"
    assert ran == []


# --- Pattern 3 : Contrat de handoff deterministe & sourcing ---


def test_pattern3_handoff_deterministic_validation_and_sourcing() -> None:
    # 1. Rejet si evidence vide avec status=ready
    bad_ev, errs = parse_and_validate_handoff(
        {
            "task_id": "s1",
            "from_role": "research",
            "to_role": "orchestrator",
            "status": "ready",
            "output": "Resultat pretendu",
            "evidence": [],
            "done_check": {"status": "pass", "reason": "ok"},
            "open_questions": [],
        },
        expected_task_id="s1",
        from_role="research",
    )
    assert bad_ev is None
    assert any("evidence" in e for e in errs)

    # 2. Rejet sourcing si research ready sans URL/chemin ni NOT VERIFIED
    bad_src, errs_src = parse_and_validate_handoff(
        {
            "task_id": "s1",
            "from_role": "research",
            "to_role": "orchestrator",
            "status": "ready",
            "output": "Le marche vaut 12 milliards",
            "evidence": ["analyse interne"],
            "done_check": {"status": "pass", "reason": "ok"},
            "open_questions": [],
        },
        expected_task_id="s1",
        from_role="research",
    )
    assert bad_src is None
    assert any("Sourcing" in e or "NOT VERIFIED" in e for e in errs_src)

    # 3. Accepte si NOT VERIFIED explicite
    ok_nv, errs_nv = parse_and_validate_handoff(
        {
            "task_id": "s1",
            "from_role": "research",
            "to_role": "orchestrator",
            "status": "ready",
            "output": "Taille du marche : NOT VERIFIED.",
            "evidence": ["NOT VERIFIED - source payante inaccessible"],
            "done_check": {"status": "pass", "reason": "Marque comme non verifie"},
            "open_questions": [],
        },
        expected_task_id="s1",
        from_role="research",
    )
    assert ok_nv is not None and errs_nv == []

    # 4. Accepte si source concrete + done_check pass
    ok_src, errs_ok = parse_and_validate_handoff(
        json.dumps(
            {
                "task_id": "s1",
                "from_role": "research",
                "to_role": "orchestrator",
                "status": "ready",
                "output": "Doc verifiee.",
                "evidence": ["https://docs.example.com/spec"],
                "done_check": {"status": "pass", "reason": "Source confirmee"},
                "open_questions": [],
            }
        ),
        expected_task_id="s1",
        from_role="research",
    )
    assert ok_src is not None and errs_ok == []


# --- Pattern 4 : Reviewer isole avec grille ponderee & hard-fails ---


@pytest.mark.asyncio
async def test_pattern4_hocs_rubric_hard_fail_and_retry_cap() -> None:
    # Score 96/100 mais hard-fail sources_accuracy=False -> force FAIL meme si LLM dit PASS
    raw_hf = json.dumps(
        {
            "verdict": "PASS",
            "rubric": {
                "exactitude_sources": 30,
                "clarte_adequation": 25,
                "structure_actionnabilite": 22,
                "ton_conformite": 19,
            },
            "hard_fails": {
                "sources_accuracy": False,
                "security_no_leak": True,
                "compliance": True,
            },
            "citations": [
                {
                    "excerpt": "+340% de revenus garantis",
                    "issue": "Chiffre invente sans source",
                    "fix": "Retirer ou sourcer le chiffre",
                }
            ],
            "missing_or_broken": [],
            "clean_message": "Parfait",
        }
    )
    verdict_hf = parse_hocs_verdict(raw_hf)
    assert verdict_hf.passed is False
    assert verdict_hf.score == 96
    assert "HARD-FAIL sources/exactitude" in verdict_hf.hard_fail_reasons
    assert any("+340%" in m for m in verdict_hf.missing_or_broken)

    # Score 78/100 (< 85) -> force FAIL
    raw_low = json.dumps(
        {
            "verdict": "PASS",
            "rubric": {
                "exactitude_sources": 20,
                "clarte_adequation": 20,
                "structure_actionnabilite": 20,
                "ton_conformite": 18,
            },
            "hard_fails": {
                "sources_accuracy": True,
                "security_no_leak": True,
                "compliance": True,
            },
            "missing_or_broken": [],
            "clean_message": "Ok",
        }
    )
    verdict_low = parse_hocs_verdict(raw_low)
    assert verdict_low.passed is False
    assert verdict_low.score == 78
    assert verdict_low.threshold == RUBRIC_PASS_THRESHOLD

    # Dossier non-code inclut la grille ponderee
    now = utc_now_iso()
    g = GoalRecord(
        id="g_copy",
        title="Copywriting landing",
        goal="Redige la page de vente",
        subtasks=[
            SubtaskRecord(
                id="s1",
                goal_id="g_copy",
                title="Brouillon",
                role_profile="writer",
                result="Texte draft",
                created_at=now,
                updated_at=now,
            )
        ],
        created_at=now,
        updated_at=now,
    )
    dossier = build_hocs_dossier(g, "Brouillon pret")
    assert "GRILLE PONDÉRÉE NON-CODE" in dossier

    # Cap de 2 rejets sur review_subtask_deliverable -> blocked + waiting_user
    class _FailReviewerRouter:
        def __init__(self) -> None:
            prov = MagicMock(is_available=lambda: True)
            prov.name = "gemini"
            self.providers = {"gemini": prov}

        def get_role_route(self, role: str) -> Any:
            return MagicMock(model="gemini-4-neon", provider="gemini", fallback=[])

        def _is_provider_configured(self, prov: Any) -> bool:
            return True

        def _candidate_chain(self, route: Any) -> list[tuple[Any, str]]:
            return [(self.providers["gemini"], route.model)]

        async def stream(self, **kwargs: Any) -> Any:
            yield StreamDelta(
                text=raw_low,
                usage=Usage(model="gemini-4-neon", provider="gemini", tokens_in=5, tokens_out=5),
            )

    orch = GoalOrchestrator(
        goal=g,
        router=_FailReviewerRouter(),  # type: ignore[arg-type]
        tool_registry=ToolRegistry(autonomy_policy=AutonomyPolicy()),
        catalog=ModelSelectionCatalog(),
    )
    orch_reg = orch._build_orchestrator_registry()
    r1 = await orch_reg.execute(
        ToolCall(id="rv1", name="review_subtask_deliverable", arguments={"subtask_id": "s1"})
    )
    assert r1.output["passed"] is False
    assert r1.output["blocked"] is False
    r2 = await orch_reg.execute(
        ToolCall(id="rv2", name="review_subtask_deliverable", arguments={"subtask_id": "s1"})
    )
    assert RUBRIC_REVIEW_MAX_RETRIES == 2
    assert r2.output["passed"] is False
    assert r2.output["blocked"] is True
    assert g.subtasks[0].status == "blocked"
    assert g.status == "waiting_user"


# --- Pattern 5 : Approval Gate liee a task_id + STOP.flag + cancel background ---


@pytest.mark.asyncio
async def test_pattern5_task_bound_approval_and_stop_flag(tmp_path: Path) -> None:
    assert classify_tool_action("mail_send", RiskLevel.SENSITIVE) == "needs_approval"
    assert classify_tool_action("read_file", RiskLevel.READ_ONLY) == "internal"

    db = MemoryDatabase(tmp_path / "p5.db")
    mgr = ApprovalManager(ttl_seconds=60.0)
    args = {"to": "alice@example.com"}
    req = mgr.create_request(
        tool_name="mail_send",
        arguments=args,
        description="Envoi mail",
        risk=RiskLevel.SENSITIVE,
        task_id="goal_1:s1",
        target="alice@example.com",
        artifact_ref="draft.md",
        review_score=91,
        reversible=False,
    )
    assert compute_approval_digest(
        "mail_send", args, task_id="goal_1:s1"
    ) != compute_approval_digest("mail_send", args, task_id="goal_2:s1")
    mgr.resolve(req.id, approved=True)
    assert req.decided_at is not None

    # Refus si task_id different, puis usage unique
    assert mgr.consume_approved(req.id, "mail_send", args, task_id="goal_2:s1") is False
    assert mgr.consume_approved(req.id, "mail_send", args, task_id="goal_1:s1") is True
    assert mgr.consume_approved(req.id, "mail_send", args, task_id="goal_1:s1") is False

    # Persistance SQLite complete
    db.create_approval(
        tool_name=req.tool_name,
        description=req.description,
        args=req.arguments,
        risk=int(req.risk),
        expires_at=req.expires_at,
        approval_id=req.id,
        task_id=req.task_id,
        target=req.target,
        artifact_ref=req.artifact_ref,
        review_score=req.review_score,
        reversible=req.reversible,
    )
    decided = db.decide_approval(req.id, True)
    assert decided is not None
    assert decided.task_id == "goal_1:s1"
    assert decided.review_score == 91
    assert decided.reversible is False
    assert decided.decided_at is not None

    # STOP.flag bloque meme les outils READ_ONLY
    stop_flag = tmp_path / "STOP.flag"
    policy = AutonomyPolicy(mode="autonomous", stop_flag_path=stop_flag)
    reg = ToolRegistry(autonomy_policy=policy)
    reg.register(
        ToolSpec(
            name="read_file",
            description="Lecture",
            handler=lambda **kw: {"ok": True},
            args_model=_EmptyArgs,
            risk=RiskLevel.READ_ONLY,
        )
    )
    assert (await reg.execute(ToolCall(id="ok1", name="read_file", arguments={}))).is_error is False
    stop_flag.write_text("STOP", encoding="utf-8")
    assert policy.is_stopped() is True
    blocked = await reg.execute(ToolCall(id="st1", name="read_file", arguments={}))
    assert blocked.is_error is True
    assert blocked.output["blocked_by"] == "emergency_stop"

    # Annulation des delegate_subagent en arriere-plan
    loop = AgentLoop(router=MagicMock(), tool_registry=reg, register_delegate_tool=False)

    async def _sleep() -> None:
        await asyncio.sleep(10)

    bg_task = asyncio.create_task(_sleep())
    loop._background_subagent_tasks["sub_1"] = bg_task
    cancelled = loop.cancel_background_subagents()
    assert cancelled == ["sub_1"]
    with pytest.raises(asyncio.CancelledError):
        await bg_task


# --- Pattern 6 : Suite evals 4 categories + historique + comparaison ---


@pytest.mark.asyncio
async def test_pattern6_eval_pipeline_cases_and_history_compare(tmp_path: Path) -> None:
    db = MemoryDatabase(tmp_path / "p6.db")
    harness = EvalHarness()
    results = []
    for sid in (
        "pipeline_01_normal",
        "pipeline_02_ambiguous",
        "pipeline_03_failure_cap",
        "pipeline_04_adversarial_injection",
        "pipeline_05_adversarial_empty_evidence",
    ):
        part = await harness.run_all(scenario_id=sid)
        assert len(part) == 1
        assert part[0].passed is True, f"{sid} failed: {part[0].details}"
        assert part[0].latency_ms >= 0.0
        results.extend(part)

    out = harness.save_report(results, tmp_path / "evals" / "latest.json", database=db)
    assert out.is_file()
    assert (tmp_path / "evals" / "history.jsonl").is_file()
    history = db.list_eval_runs(limit=10)
    assert len(history) == 1
    assert history[0].total == 5
    assert history[0].passed == 5

    prev = EvalSuiteResult(
        run_at="2026-12-23T00:00:00Z",
        total=2,
        passed=1,
        scenarios=[
            ApiEvalScenarioResult(
                id="a", title="a", model="m", passed=True, latency_ms=10.0, score=1.0
            ),
            ApiEvalScenarioResult(
                id="b", title="b", model="m", passed=False, latency_ms=20.0, score=0.0, retries=2
            ),
        ],
    )
    cur = EvalSuiteResult(
        run_at="2026-12-24T00:00:00Z",
        total=2,
        passed=1,
        scenarios=[
            ApiEvalScenarioResult(
                id="a", title="a", model="m", passed=False, latency_ms=15.0, score=0.0, retries=1
            ),
            ApiEvalScenarioResult(
                id="b", title="b", model="m", passed=True, latency_ms=10.0, score=1.0, retries=0
            ),
        ],
    )
    diff = compare_eval_runs(cur, prev)
    assert diff["regressions"] == ["a"]
    assert diff["fixed"] == ["b"]
    assert diff["retries_delta"] == -1


# --- Pattern 7 : Audit periodique, retouches humaines, adopt/rollback ---


@pytest.mark.asyncio
async def test_pattern7_periodic_audit_cap_backup_and_rollback(tmp_path: Path) -> None:
    db = MemoryDatabase(tmp_path / "p7.db")
    edit = capture_human_edit(
        db,
        before_text="Phrase generique IA.",
        after_text="Phrase directe sourcee.",
        artifact_path="specs/landing.md",
        goal_id="g1",
        subtask_id="s1",
        role_profile="writer",
        note="Trop marketing",
    )
    assert "-Phrase generique IA." in edit.diff_summary
    assert "+Phrase directe sourcee." in edit.diff_summary

    # Ajouter des signaux multiples pour verifier le cap a 3 propositions max
    db.create_approval(
        tool_name="mail_send",
        description="Mail",
        args={"to": "a@b.c"},
        risk=2,
        expires_at=utc_now_iso(),
        approval_id="appr_1",
    )
    db.decide_approval("appr_1", False)
    db.record_eval_run(
        run_at=utc_now_iso(),
        total=1,
        passed=0,
        scenarios=[
            ApiEvalScenarioResult(
                id="s_fail", title="s_fail", model="m", passed=False, latency_ms=1.0, score=0.0
            )
        ],
    )
    now = utc_now_iso()
    db.save_goal(
        GoalRecord(
            id="g_blk",
            title="Bloque",
            goal="Test",
            status="waiting_user",
            created_at=now,
            updated_at=now,
        )
    )
    db.upsert_goal_subtask(
        SubtaskRecord(
            id="s_blk",
            goal_id="g_blk",
            title="Sub",
            status="blocked",
            attempt=2,
            max_attempts=2,
            created_at=now,
            updated_at=now,
        )
    )

    target_file = tmp_path / "rule.txt"
    target_file.write_text("ORIGINAL", encoding="utf-8")

    # Cas 1 : evals echouent -> rollback automatique + statut reverted
    class _FailHarness:
        async def run_all(self) -> list[EvalScenarioResult]:
            return [EvalScenarioResult("ev1", "cat", False, details="regression")]

    service = PeriodicAuditService(
        db=db,
        data_dir=tmp_path / "data",
        eval_harness_factory=_FailHarness,
    )
    proposals = service.run_cycle(window_days=14)
    assert 1 <= len(proposals) <= 3
    p0 = proposals[0]
    p0 = p0.model_copy(update={"target_files": [str(target_file)]})
    db.save_audit_proposal(p0)

    res_rev = await service.decide_proposal(
        p0.id,
        "adopt",
        apply_fn=lambda _p: target_file.write_text("BROKEN", encoding="utf-8"),
        run_evals=True,
    )
    assert res_rev["reverted"] is True
    assert target_file.read_text(encoding="utf-8") == "ORIGINAL"
    assert db.get_audit_proposal(p0.id).status == "reverted"  # type: ignore[union-attr]

    # Cas 2 : evals reussissent -> statut adopted + entree changelog
    class _PassHarness:
        async def run_all(self) -> list[EvalScenarioResult]:
            return [EvalScenarioResult("ev1", "cat", True, details="ok")]

    service_ok = PeriodicAuditService(
        db=db,
        data_dir=tmp_path / "data",
        eval_harness_factory=_PassHarness,
    )
    res_ok = await service_ok.decide_proposal(
        p0.id,
        "adopt",
        apply_fn=lambda _p: target_file.write_text("IMPROVED", encoding="utf-8"),
        run_evals=True,
    )
    assert res_ok["ok"] is True
    assert res_ok["reverted"] is False
    assert target_file.read_text(encoding="utf-8") == "IMPROVED"
    assert db.get_audit_proposal(p0.id).status == "adopted"  # type: ignore[union-attr]
    assert service_ok.changelog_path.is_file()
