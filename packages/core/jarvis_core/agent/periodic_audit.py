"""Audit periodique pilote par les retouches humaines, rejets HOCS, approbations et evals."""

from __future__ import annotations

import difflib
import json
import shutil
import uuid
from collections import Counter
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal

from jarvis_shared.models import utc_now_iso
from jarvis_shared.rest_models import AuditProposalRecord, HumanEditRecord

MAX_PROPOSALS_PER_CYCLE = 3


def compute_diff_summary(before_text: str, after_text: str, *, max_chars: int = 1200) -> str:
    """Genere un diff unifie compact entre le livrable agent et la version retouchee."""
    lines = list(
        difflib.unified_diff(
            (before_text or "").splitlines(),
            (after_text or "").splitlines(),
            fromfile="agent",
            tofile="human",
            lineterm="",
            n=2,
        )
    )
    diff_txt = "\n".join(lines).strip()
    if len(diff_txt) > max_chars:
        return diff_txt[:max_chars].rstrip() + "\n..."
    return diff_txt


def capture_human_edit(
    db: Any,
    *,
    before_text: str,
    after_text: str,
    artifact_path: str = "",
    goal_id: str | None = None,
    subtask_id: str | None = None,
    role_profile: str = "",
    note: str = "",
) -> HumanEditRecord:
    """Enregistre une retouche humaine manuelle dans SQLite (`human_edits`)."""
    record = HumanEditRecord(
        id=f"hed_{uuid.uuid4().hex[:10]}",
        ts=utc_now_iso(),
        goal_id=goal_id,
        subtask_id=subtask_id,
        role_profile=role_profile.strip(),
        artifact_path=artifact_path.strip(),
        before_text=before_text,
        after_text=after_text,
        diff_summary=compute_diff_summary(before_text, after_text),
        note=note.strip(),
    )
    return db.record_human_edit(record)


class PeriodicAuditService:
    """Analyse les signaux d'echec/retouches et propose jusqu'a 3 correctifs soumis a validation."""

    def __init__(
        self,
        db: Any,
        data_dir: Path,
        *,
        eval_harness_factory: Callable[[], Any] | None = None,
    ) -> None:
        self.db = db
        self.data_dir = Path(data_dir)
        self._eval_harness_factory = eval_harness_factory
        self.backups_dir = self.data_dir / "audit_backups"
        self.changelog_path = self.data_dir / "audit_changelog.jsonl"

    def _get_harness(self) -> Any:
        if self._eval_harness_factory is not None:
            return self._eval_harness_factory()
        from evals.harness import EvalHarness

        return EvalHarness()

    def _append_changelog(self, entry: dict[str, Any]) -> None:
        self.changelog_path.parent.mkdir(parents=True, exist_ok=True)
        with self.changelog_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def run_cycle(self, window_days: int = 14) -> list[AuditProposalRecord]:
        """Croise goals, runs, rejets HOCS, approbations, retouches et evals (max 3 propositions)."""
        since_dt = datetime.now(timezone.utc) - timedelta(days=max(1, int(window_days)))
        since_iso = since_dt.isoformat()
        cycle_id = f"cyc_{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()

        candidates: list[tuple[int, AuditProposalRecord]] = []

        # 1. Retouches humaines recurrentes par profil / artefact
        edits = self.db.list_human_edits(since=since_iso, limit=200)
        if edits:
            by_profile: Counter[str] = Counter(e.role_profile or "general" for e in edits)
            top_profile, edit_count = by_profile.most_common(1)[0]
            sample_paths = sorted({e.artifact_path for e in edits if e.artifact_path})[:3]
            sample_ids = [e.id for e in edits[:4]]
            candidates.append(
                (
                    edit_count * 10 + 5,
                    AuditProposalRecord(
                        id=f"prop_{uuid.uuid4().hex[:10]}",
                        cycle_id=cycle_id,
                        created_at=now,
                        title=f"Durcir les consignes et le critere done_when du profil '{top_profile}'",
                        evidence=f"{edit_count} retouche(s) humaine(s) sur '{top_profile}' (ids={sample_ids}, artefacts={sample_paths or ['non renseigne']}).",
                        target_files=[
                            "packages/core/jarvis_core/agent/supervisor.py",
                            "packages/core/jarvis_core/agent/hocs.py",
                        ],
                        risk="low",
                        diff_hint=(
                            f"Ajouter les regles tirees des diffs de {sample_ids} au prompt '{top_profile}' "
                            "et a la rubrique HOCS."
                        ),
                    ),
                )
            )

        # 2. Echecs / blocages / retries excessifs de sous-taches et rejets HOCS
        goals = self.db.list_goals(limit=100) if hasattr(self.db, "list_goals") else []
        blocked_subs: list[str] = []
        high_retry_subs: list[str] = []
        hocs_rejects = 0
        handoff_fails = 0
        for g in goals:
            for s in g.subtasks:
                if s.status in ("blocked", "failed", "stalled"):
                    blocked_subs.append(f"{g.id}:{s.id}({s.status})")
                if s.attempt >= 2:
                    high_retry_subs.append(f"{g.id}:{s.id}({s.attempt}/{s.max_attempts})")
            for ev in g.events:
                if ev.ts < since_iso:
                    continue
                if ev.kind == "verify" and ev.metadata.get("verdict") == "FAIL":
                    hocs_rejects += 1
                if ev.kind == "error" and "handoff" in ev.message.lower():
                    handoff_fails += 1

        if hocs_rejects > 0 or handoff_fails > 0:
            score = hocs_rejects * 8 + handoff_fails * 9
            candidates.append(
                (
                    score,
                    AuditProposalRecord(
                        id=f"prop_{uuid.uuid4().hex[:10]}",
                        cycle_id=cycle_id,
                        created_at=now,
                        title="Renforcer le contrat de handoff et la pre-validation avant HOCS",
                        evidence=f"{hocs_rejects} rejet(s) HOCS et {handoff_fails} erreur(s) de contrat handoff sur {window_days}j.",
                        target_files=[
                            "packages/core/jarvis_core/agent/handoff.py",
                            "packages/core/jarvis_core/agent/orchestrator.py",
                        ],
                        risk="medium",
                        diff_hint="Clarifier les exemples de preuves attendues et verifier le format handoff avant escalation HOCS.",
                    ),
                )
            )

        if blocked_subs or high_retry_subs:
            score = len(blocked_subs) * 7 + len(high_retry_subs) * 4
            candidates.append(
                (
                    score,
                    AuditProposalRecord(
                        id=f"prop_{uuid.uuid4().hex[:10]}",
                        cycle_id=cycle_id,
                        created_at=now,
                        title="Reduire les retries et blocages recurrents sur les sous-taches",
                        evidence=(
                            f"{len(blocked_subs)} sous-tache(s) bloquee(s)/en echec {blocked_subs[:4]}, "
                            f"{len(high_retry_subs)} avec >=2 tentatives {high_retry_subs[:4]}."
                        ),
                        target_files=[
                            "packages/core/jarvis_core/agent/orchestrator.py",
                            "config/models.yaml",
                        ],
                        risk="medium",
                        diff_hint="Decouper plus tot les taches ambigues et ajuster la chaine d'escalade de modeles.",
                    ),
                )
            )

        # 3. Approbations refusees ou expirees
        approvals = self.db.list_approvals(limit=200)
        denied_or_exp = [
            a for a in approvals if a.status in ("denied", "expired") and a.created_at >= since_iso
        ]
        if denied_or_exp:
            by_tool: Counter[str] = Counter(a.tool_name for a in denied_or_exp)
            top_tool, cnt = by_tool.most_common(1)[0]
            candidates.append(
                (
                    cnt * 6,
                    AuditProposalRecord(
                        id=f"prop_{uuid.uuid4().hex[:10]}",
                        cycle_id=cycle_id,
                        created_at=now,
                        title=f"Revoir les demandes d'approbation sur '{top_tool}'",
                        evidence=f"{cnt} demande(s) refusee(s)/expiree(s) pour '{top_tool}' (total={len(denied_or_exp)} sur {window_days}j).",
                        target_files=[
                            "packages/core/jarvis_core/tools/autonomy.py",
                            "packages/core/jarvis_core/tools/registry.py",
                        ],
                        risk="high",
                        diff_hint="Clarifier la description/cible envoyee a l'utilisateur ou restreindre les appels automatiques en amont.",
                    ),
                )
            )

        # 4. Echecs dans la derniere suite d'evals
        eval_runs = self.db.list_eval_runs(limit=5)
        if eval_runs and eval_runs[0].failed > 0:
            latest = eval_runs[0]
            failing_ids = [s.id for s in latest.scenarios if not s.passed][:5]
            candidates.append(
                (
                    latest.failed * 15,
                    AuditProposalRecord(
                        id=f"prop_{uuid.uuid4().hex[:10]}",
                        cycle_id=cycle_id,
                        created_at=now,
                        title="Corriger les regressions detectees par la suite d'evals",
                        evidence=f"Run eval {latest.id} : {latest.failed}/{latest.total} scenario(s) en echec ({failing_ids}).",
                        target_files=[
                            "evals/scenarios.json",
                            "evals/harness.py",
                        ],
                        risk="high",
                        diff_hint=f"Reproduire et corriger en priorite {failing_ids} avant toute nouvelle adoption.",
                    ),
                )
            )

        candidates.sort(key=lambda pair: pair[0], reverse=True)
        selected = [prop for _, prop in candidates[:MAX_PROPOSALS_PER_CYCLE]]
        for prop in selected:
            self.db.save_audit_proposal(prop)
        return selected

    def _backup_target_files(self, proposal: AuditProposalRecord) -> Path:
        backup_dir = self.backups_dir / proposal.id
        backup_dir.mkdir(parents=True, exist_ok=True)
        manifest: list[dict[str, str]] = []
        for idx, raw_path in enumerate(proposal.target_files):
            src = Path(raw_path)
            if src.is_file():
                dst = backup_dir / f"{idx}_{src.name}"
                shutil.copy2(src, dst)
                manifest.append({"src": str(src.resolve()), "backup": str(dst.resolve())})
        (backup_dir / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return backup_dir

    @staticmethod
    def _restore_backup(backup_dir: Path) -> None:
        manifest_path = backup_dir / "manifest.json"
        if not manifest_path.is_file():
            return
        try:
            items = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            return
        for item in items:
            src = Path(item["src"])
            bak = Path(item["backup"])
            if bak.is_file():
                src.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(bak, src)

    async def decide_proposal(
        self,
        proposal_id: str,
        decision: Literal["adopt", "skip", "later"],
        *,
        apply_fn: Callable[[AuditProposalRecord], Any] | None = None,
        run_evals: bool = True,
    ) -> dict[str, Any]:
        """Traite la decision humaine (adopt/skip/later) avec sauvegarde, evals completes et rollback."""
        proposal = self.db.get_audit_proposal(proposal_id)
        if proposal is None:
            raise KeyError(f"Proposition d'audit '{proposal_id}' introuvable.")

        if decision in ("skip", "later"):
            next_status = "skipped" if decision == "skip" else "later"
            updated = self.db.update_audit_proposal(proposal_id, status=next_status)
            self._append_changelog(
                {
                    "ts": utc_now_iso(),
                    "proposal_id": proposal_id,
                    "title": proposal.title,
                    "decision": next_status,
                }
            )
            return {"ok": True, "proposal": updated.model_dump() if updated else None}

        # decision == "adopt" : sauvegarde -> application -> re-run complet des evals -> rollback si echec
        backup_dir = self._backup_target_files(proposal)
        if apply_fn is not None:
            apply_fn(proposal)

        eval_run_id: str | None = None
        all_passed = True
        passed_count = 0
        total_count = 0
        if run_evals:
            harness = self._get_harness()
            results = await harness.run_all()
            total_count = len(results)
            passed_count = sum(1 for r in results if r.passed)
            all_passed = total_count > 0 and passed_count == total_count
            from jarvis_shared.rest_models import EvalScenarioResult as ApiEvalResult

            eval_rec = self.db.record_eval_run(
                run_at=utc_now_iso(),
                total=total_count,
                passed=passed_count,
                scenarios=[
                    ApiEvalResult(
                        id=r.scenario_id,
                        title=f"{r.category}: {r.scenario_id}",
                        model="eval-harness",
                        passed=r.passed,
                        latency_ms=float(getattr(r, "latency_ms", 0.0)),
                        score=1.0 if r.passed else 0.0,
                        notes=r.details,
                        metrics=r.metrics,
                        retries=int(getattr(r, "retries", 0)),
                        expected=str(getattr(r, "expected", "")),
                        actual=str(getattr(r, "actual", "")),
                    )
                    for r in results
                ],
            )
            eval_run_id = eval_rec.id

        if not all_passed:
            self._restore_backup(backup_dir)
            updated = self.db.update_audit_proposal(
                proposal_id,
                status="reverted",
                backup_ref=str(backup_dir),
                eval_run_id=eval_run_id,
            )
            self._append_changelog(
                {
                    "ts": utc_now_iso(),
                    "proposal_id": proposal_id,
                    "title": proposal.title,
                    "decision": "reverted",
                    "eval_run_id": eval_run_id,
                    "passed": passed_count,
                    "total": total_count,
                }
            )
            return {
                "ok": False,
                "reverted": True,
                "passed": passed_count,
                "total": total_count,
                "eval_run_id": eval_run_id,
                "proposal": updated.model_dump() if updated else None,
            }

        updated = self.db.update_audit_proposal(
            proposal_id,
            status="adopted",
            backup_ref=str(backup_dir),
            eval_run_id=eval_run_id,
        )
        self._append_changelog(
            {
                "ts": utc_now_iso(),
                "proposal_id": proposal_id,
                "title": proposal.title,
                "decision": "adopted",
                "eval_run_id": eval_run_id,
                "passed": passed_count,
                "total": total_count,
            }
        )
        return {
            "ok": True,
            "reverted": False,
            "passed": passed_count,
            "total": total_count,
            "eval_run_id": eval_run_id,
            "proposal": updated.model_dump() if updated else None,
        }
