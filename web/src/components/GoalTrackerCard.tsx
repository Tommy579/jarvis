import { useMemo, useState, type FormEvent } from "react";
import { apiClient } from "../api/client";
import {
  EVENT_KIND_LABELS,
  SUBTASK_STATUS_META,
  computeGoalTopology,
} from "../lib/goalTopology";
import { formatModelLabel } from "../lib/modelLabels";
import { useJarvisStore } from "../store/useJarvisStore";
import { toast } from "../store/useToastStore";
import type { GoalRecord } from "../types/generated";
import { Icon } from "./Icon";

interface GoalTrackerCardProps {
  goal: GoalRecord;
  compact?: boolean;
  onOpenGoals?: () => void;
}

const STATUS_META: Record<GoalRecord["status"], { label: string; cls: string }> = {
  planning: { label: "Planification", cls: "badge badge--info" },
  running: { label: "En cours", cls: "badge badge--info" },
  verifying: { label: "Audit HOCS", cls: "badge badge--warn" },
  waiting_user: { label: "Attente réponse", cls: "badge badge--warn" },
  waiting_approval: { label: "Approbation requise", cls: "badge badge--warn" },
  sleeping: { label: "En veille", cls: "badge badge--info" },
  paused: { label: "En pause", cls: "badge" },
  paused_budget: { label: "Budget atteint", cls: "badge badge--danger" },
  completed: { label: "Accompli", cls: "badge badge--ok" },
  failed: { label: "Échec", cls: "badge badge--danger" },
  abandoned: { label: "Abandonné", cls: "badge badge--danger" },
  cancelled: { label: "Annulé", cls: "badge" },
};

function clamp01(value: number): number {
  if (!Number.isFinite(value)) return 0;
  return Math.min(1, Math.max(0, value));
}

export function GoalTrackerCard({ goal, compact = false, onOpenGoals }: GoalTrackerCardProps) {
  const upsertGoal = useJarvisStore((s) => s.upsertGoal);
  const liveSubagents = useJarvisStore((s) => s.liveSubagents);
  const [steerText, setSteerText] = useState("");
  const [extraBudget, setExtraBudget] = useState("0.50");
  const [busy, setBusy] = useState(false);

  const topology = useMemo(
    () => computeGoalTopology(goal, liveSubagents),
    [goal, liveSubagents]
  );

  const meta = STATUS_META[goal.status] ?? { label: goal.status, cls: "badge" };
  const isActive =
    goal.status === "planning" ||
    goal.status === "running" ||
    goal.status === "verifying" ||
    goal.status === "waiting_approval";
  const isResumable =
    goal.status === "paused" ||
    goal.status === "paused_budget" ||
    goal.status === "waiting_user" ||
    goal.status === "failed";

  const progressRatio = clamp01(goal.progress_pct / 100);
  const latestEvent = goal.events[0] ?? null;
  const allSubtasks = useMemo(
    () => topology.waves.flatMap((w) => w.nodes),
    [topology.waves]
  );

  async function handlePause() {
    setBusy(true);
    try {
      const updated = await apiClient.pauseGoal(goal.id);
      upsertGoal(updated);
      toast.info("Objectif mis en pause.");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Erreur pause");
    } finally {
      setBusy(false);
    }
  }

  async function handleResume() {
    setBusy(true);
    try {
      const updated = await apiClient.resumeGoal(goal.id);
      upsertGoal(updated);
      toast.ok("Objectif relancé.");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Erreur reprise");
    } finally {
      setBusy(false);
    }
  }

  async function handleCancel() {
    setBusy(true);
    try {
      const updated = await apiClient.cancelGoal(goal.id);
      upsertGoal(updated);
      toast.info("Objectif annulé.");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Erreur annulation");
    } finally {
      setBusy(false);
    }
  }

  async function handleSteerSubmit(e: FormEvent) {
    e.preventDefault();
    if (!steerText.trim() && goal.status !== "paused_budget") return;
    setBusy(true);
    try {
      const parsedBudget =
        goal.status === "paused_budget" ? Number.parseFloat(extraBudget) || 0.5 : null;
      const updated = await apiClient.steerGoal(goal.id, {
        message: steerText.trim() || "Continue avec la rallonge budgétaire.",
        resume: true,
        extra_budget_usd: parsedBudget,
      });
      upsertGoal(updated);
      setSteerText("");
      toast.ok("Consigne transmise à l'orchestrateur.");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Erreur d'envoi");
    } finally {
      setBusy(false);
    }
  }

  return (
    <article
      className={`card goal-card${compact ? " goal-card--compact" : ""}`}
      data-status={goal.status}
      aria-label={`Objectif ${goal.title}`}
    >
      <div className="goal-card__head">
        <div className="goal-card__title-wrap">
          <span className={meta.cls}>{meta.label}</span>
          <h3 className="goal-card__title">{goal.title}</h3>
        </div>

        <div className="goal-card__metrics">
          <span className="tag" title={`Orchestrateur : ${goal.orchestrator_model}`}>
            <Icon name="workflow" size={12} />
            {formatModelLabel(goal.orchestrator_model)}
          </span>
          <span className="goal-card__cost" title="Coût consommé / Plafond autorisé">
            ${goal.cost_usd.toFixed(2)} / ${goal.max_cost_usd.toFixed(2)}
          </span>
          <span className="goal-card__pct">{goal.progress_pct}%</span>
        </div>
      </div>

      <div
        className="goal-progress"
        role="progressbar"
        aria-label="Avancement de l'objectif"
        aria-valuenow={goal.progress_pct}
        aria-valuemin={0}
        aria-valuemax={100}
      >
        <div
          className="goal-progress__fill"
          data-status={goal.status}
          style={{ transform: `scaleX(${progressRatio})` }}
        />
      </div>

      {/* Rangée horizontale de mini-bulles vitrées alignées sur la carte d'agents */}
      <div className="goal-card__nodes" aria-label="Constellation des sous-agents">
        <span
          className="goal-mini-node"
          data-status={topology.orchestrator.visualStatus}
          title={`Orchestrateur · ${formatModelLabel(topology.orchestrator.model)}`}
        >
          <Icon name="workflow" size={11} />
        </span>

        {allSubtasks.length === 0 ? (
          <span className="goal-card__planning-hint">Planification des sous-agents…</span>
        ) : (
          allSubtasks.map((node) => {
            const statusMeta = SUBTASK_STATUS_META[node.visualStatus];
            return (
              <span
                key={node.id}
                className="goal-mini-node"
                data-status={node.visualStatus}
                title={`${node.roleMeta.label} · ${node.subtask.title} (${statusMeta.label})`}
              >
                <Icon name={node.roleMeta.icon} size={11} />
              </span>
            );
          })
        )}

        <span className="goal-card__nodes-count mono">
          {topology.orchestrator.completedSubtasksCount}/
          {topology.orchestrator.totalSubtasksCount}
        </span>
        {topology.activeWorkersCount > 0 && (
          <span className="goal-card__workers">
            {topology.activeWorkersCount}{" "}
            {topology.activeWorkersCount > 1 ? "sous-agents actifs" : "sous-agent actif"}
          </span>
        )}
      </div>

      {goal.pause_reason && (
        <div className="goal-card__notice" role="status">
          <Icon name="alert" size={15} />
          <span>{goal.pause_reason}</span>
        </div>
      )}

      {latestEvent && (
        <div className="goal-supervision-ticker">
          <span className="badge">{EVENT_KIND_LABELS[latestEvent.kind] ?? latestEvent.kind}</span>
          <span className="goal-supervision-ticker__msg">{latestEvent.message}</span>
        </div>
      )}

      <div className="goal-card__actions">
        {isActive && (
          <button type="button" className="btn btn--sm" onClick={handlePause} disabled={busy}>
            <Icon name="pause" size={13} />
            Pause
          </button>
        )}
        {isResumable && (
          <button
            type="button"
            className="btn btn--primary btn--sm"
            onClick={handleResume}
            disabled={busy}
          >
            <Icon name="play" size={13} />
            Reprendre
          </button>
        )}
        {(isActive || isResumable) && (
          <button
            type="button"
            className="btn btn--danger btn--sm"
            onClick={handleCancel}
            disabled={busy}
          >
            Arrêter
          </button>
        )}
        {onOpenGoals && (
          <button type="button" className="btn btn--sm" onClick={onOpenGoals}>
            <Icon name="maximize" size={13} />
            Ouvrir la carte
          </button>
        )}
      </div>

      {(isActive || isResumable) && (
        <form className="goal-steer" onSubmit={handleSteerSubmit}>
          <input
            type="text"
            className="input"
            placeholder={
              goal.status === "waiting_user"
                ? "Répondre à Jarvis pour débloquer l'objectif…"
                : "Envoyer une consigne à l'orchestrateur…"
            }
            value={steerText}
            onChange={(e) => setSteerText(e.target.value)}
            disabled={busy}
          />
          {goal.status === "paused_budget" && (
            <label className="goal-steer__budget">
              <span>+$</span>
              <input
                type="number"
                step="0.05"
                min="0.10"
                max="20"
                value={extraBudget}
                onChange={(e) => setExtraBudget(e.target.value)}
                disabled={busy}
              />
            </label>
          )}
          <button type="submit" className="btn btn--primary btn--sm" disabled={busy}>
            Envoyer
          </button>
        </form>
      )}
    </article>
  );
}
