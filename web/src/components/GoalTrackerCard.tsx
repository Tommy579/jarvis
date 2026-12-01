import { useMemo, useState, type FormEvent } from "react";
import { apiClient } from "../api/client";
import {
  EVENT_KIND_LABELS,
  SUBTASK_STATUS_META,
  computeGoalTopology,
  type GoalTopology,
} from "../lib/goalTopology";
import { formatModelLabel } from "../lib/modelLabels";
import { useJarvisStore } from "../store/useJarvisStore";
import { toast } from "../store/useToastStore";
import type { GoalRecord } from "../types/generated";
import { GoalTopologyGraph } from "./GoalTopologyGraph";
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
  paused: { label: "En pause", cls: "badge" },
  paused_budget: { label: "Budget atteint", cls: "badge badge--danger" },
  completed: { label: "Accompli", cls: "badge badge--ok" },
  failed: { label: "Échec", cls: "badge badge--danger" },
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
  const [viewMode, setViewMode] = useState<"graph" | "list">("graph");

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
  const budgetRatio =
    goal.max_cost_usd > 0 ? clamp01(goal.cost_usd / goal.max_cost_usd) : 0;
  const latestEvent = goal.events[0] ?? null;

  async function refreshFull() {
    try {
      const full = await apiClient.getGoal(goal.id);
      upsertGoal(full);
    } catch {
      // ignore
    }
  }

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
            <Icon name="cpu" size={12} />
            {formatModelLabel(goal.orchestrator_model)}
          </span>
          <span className="goal-card__cost" title="Coût consommé / Plafond autorisé">
            ${goal.cost_usd.toFixed(4)} / ${goal.max_cost_usd.toFixed(2)}
          </span>
          <span className="goal-card__pct">{goal.progress_pct}%</span>

          {!compact && (
            <div className="goal-view-switch" role="group" aria-label="Mode d'affichage de l'objectif">
              <button
                type="button"
                className="goal-view-switch__btn"
                aria-pressed={viewMode === "graph"}
                onClick={() => setViewMode("graph")}
                title="Vue graphe d'orchestration"
              >
                <Icon name="gitBranch" size={13} />
                <span>Graphe</span>
              </button>
              <button
                type="button"
                className="goal-view-switch__btn"
                aria-pressed={viewMode === "list"}
                onClick={() => setViewMode("list")}
                title="Vue liste détaillée"
              >
                <Icon name="list" size={13} />
                <span>Liste</span>
              </button>
            </div>
          )}
        </div>
      </div>

      {/* Jauges GPU 60fps compositées via transform: scaleX() uniquement */}
      <div className="goal-telemetry-bars">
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
        {!compact && goal.max_cost_usd > 0 && (
          <div
            className="goal-budget-meter"
            title={`Budget consommé : ${Math.round(budgetRatio * 100)}%`}
          >
            <span className="goal-budget-meter__label">Budget</span>
            <div className="goal-meter goal-meter--xs" aria-hidden="true">
              <div
                className="goal-meter__fill"
                data-warn={budgetRatio >= 0.85 ? "true" : undefined}
                style={{ transform: `scaleX(${budgetRatio})` }}
              />
            </div>
          </div>
        )}
      </div>

      <div className="goal-card__phase">
        <span className="goal-card__phase-main">
          <span className="goal-card__phase-dot" data-active={isActive ? "true" : "false"} aria-hidden="true" />
          <span>{goal.current_phase || "Supervision active"}</span>
        </span>
        <div className="goal-card__phase-badges">
          {topology.waves.length > 0 && (
            <span className="goal-card__stat-pill">
              {topology.orchestrator.completedSubtasksCount}/
              {topology.orchestrator.totalSubtasksCount} agents validés · {topology.waves.length} vague
              {topology.waves.length > 1 ? "s" : ""}
            </span>
          )}
          {topology.activeWorkersCount > 0 && (
            <span className="goal-card__workers">
              {topology.activeWorkersCount}{" "}
              {topology.activeWorkersCount > 1 ? "sous-agents actifs" : "sous-agent actif"}
            </span>
          )}
        </div>
      </div>

      {goal.pause_reason && (
        <div className="goal-card__notice" role="status">
          <Icon name="alert" size={15} />
          <span>{goal.pause_reason}</span>
        </div>
      )}

      {goal.final_summary && goal.status === "completed" && (
        <p className="goal-card__summary">{goal.final_summary}</p>
      )}

      {/* Mode compact (Accueil & Conversation) : Mini-constellation en direct */}
      {compact && <GoalMiniConstellation topology={topology} />}

      {/* Mode complet : Graphe DAG interactif ou Liste structurée par vagues */}
      {!compact && viewMode === "graph" && (
        <GoalTopologyGraph goal={goal} topology={topology} />
      )}

      {!compact && viewMode === "list" && (
        <GoalWavesListView topology={topology} />
      )}

      {/* Bandeau d'activité temps réel du superviseur + journal repliable */}
      {!compact && goal.events.length > 0 && (
        <div className="goal-supervision-feed">
          {latestEvent && (
            <div className="goal-supervision-ticker">
              <span className="badge">
                {EVENT_KIND_LABELS[latestEvent.kind] ?? latestEvent.kind}
              </span>
              <span className="goal-supervision-ticker__msg">{latestEvent.message}</span>
            </div>
          )}
          <details className="goal-events">
            <summary>Journal complet de supervision ({goal.events.length})</summary>
            <ul>
              {goal.events.slice(0, 20).map((ev) => (
                <li key={ev.id}>
                  <span className="badge">{EVENT_KIND_LABELS[ev.kind] ?? ev.kind}</span>
                  <span>{ev.message}</span>
                </li>
              ))}
            </ul>
          </details>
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
        {compact && onOpenGoals && (
          <button type="button" className="btn btn--sm" onClick={onOpenGoals}>
            <Icon name="gitBranch" size={13} />
            Détails
          </button>
        )}
        {!compact && (
          <button type="button" className="btn btn--sm" onClick={refreshFull} title="Actualiser">
            <Icon name="refresh" size={14} />
          </button>
        )}
      </div>

      {!compact && (isActive || isResumable) && (
        <form className="goal-steer" onSubmit={handleSteerSubmit}>
          <input
            type="text"
            className="input"
            placeholder={
              goal.status === "waiting_user"
                ? "Répondre à Jarvis pour débloquer l'objectif…"
                : "Envoyer une consigne de réorientation à l'orchestrateur…"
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

function GoalMiniConstellation({ topology }: { topology: GoalTopology }) {
  const allSubtasks = topology.waves.flatMap((w) => w.nodes);
  if (allSubtasks.length === 0) {
    return (
      <div className="goal-constellation goal-constellation--empty">
        <span className="goal-constellation__node" data-status={topology.orchestrator.visualStatus}>
          <Icon name="cpu" size={12} />
          <span>Orchestrateur</span>
        </span>
        <span className="goal-constellation__wire" aria-hidden="true" />
        <span className="goal-constellation__hint">Planification des sous-agents…</span>
      </div>
    );
  }

  return (
    <div className="goal-constellation" aria-label="Constellation des sous-agents">
      {topology.waves.map((wave, idx) => (
        <div key={wave.index} className="goal-constellation__wave">
          {idx > 0 && <span className="goal-constellation__arrow" aria-hidden="true">→</span>}
          <span className="goal-constellation__wave-tag">V{wave.index + 1}</span>
          <div className="goal-constellation__chips">
            {wave.nodes.map((node) => {
              const statusMeta = SUBTASK_STATUS_META[node.visualStatus];
              return (
                <span
                  key={node.id}
                  className="goal-constellation__node"
                  data-status={node.visualStatus}
                  title={`${node.roleMeta.label} · ${node.subtask.title} (${statusMeta.label})`}
                >
                  <span className="goal-constellation__dot" aria-hidden="true" />
                  <Icon name={node.roleMeta.icon} size={12} />
                  <span className="goal-constellation__title">{node.subtask.title}</span>
                  {node.lastTool && node.visualStatus === "running" && (
                    <code className="goal-constellation__tool">{node.lastTool}</code>
                  )}
                </span>
              );
            })}
          </div>
        </div>
      ))}
    </div>
  );
}

function GoalWavesListView({ topology }: { topology: GoalTopology }) {
  if (topology.waves.length === 0) {
    return (
      <div className="goal-list-empty">
        Aucun sous-agent délégué pour l'instant — l'orchestrateur prépare le plan d'exécution.
      </div>
    );
  }

  return (
    <div className="goal-subtasks" data-testid="goal-waves-list">
      {topology.waves.map((wave) => (
        <div key={wave.index} className="goal-wave-group">
          <div className="goal-wave-group__head">
            <span className="goal-wave-group__title">{wave.label}</span>
            {wave.isParallel && (
              <span className="goal-dag__parallel-pill">
                Exécution parallèle ×{wave.nodes.length}
              </span>
            )}
          </div>
          <div className="goal-wave-group__items">
            {wave.nodes.map((node) => {
              const { subtask } = node;
              const statusMeta = SUBTASK_STATUS_META[node.visualStatus];
              const iterRatio =
                node.maxIterations > 0
                  ? clamp01(node.iterations / node.maxIterations)
                  : node.visualStatus === "completed"
                    ? 1
                    : 0;

              return (
                <div
                  key={node.id}
                  className={`goal-subtask goal-subtask--${node.visualStatus}`}
                >
                  <div className="goal-subtask__top">
                    <span className="goal-node__role">
                      <Icon name={node.roleMeta.icon} size={13} />
                      {node.roleMeta.label}
                    </span>
                    <strong>{subtask.title}</strong>
                    <span className="tag" title={node.effectiveModel}>
                      {formatModelLabel(node.effectiveModel)}
                    </span>
                    {node.escalatedFrom && (
                      <span className="goal-node__escalation">
                        Escalade ({formatModelLabel(node.escalatedFrom)} →{" "}
                        {formatModelLabel(node.effectiveModel)})
                      </span>
                    )}
                    <span className={statusMeta.badgeClass}>{statusMeta.label}</span>
                  </div>

                  <div className="goal-subtask__meta">
                    <span>
                      Tentative {subtask.attempt}/{subtask.max_attempts}
                    </span>
                    {node.dependsOnIds.length > 0 && (
                      <span>
                        Après :{" "}
                        {node.dependsOnIds
                          .map((id) => topology.nodesById[id]?.subtask.title ?? id)
                          .join(", ")}
                      </span>
                    )}
                    {node.iterations > 0 && (
                      <span>
                        Itération{" "}
                        {node.maxIterations > 0
                          ? `${node.iterations}/${node.maxIterations}`
                          : node.iterations}
                        {node.lastTool ? ` · outil : ${node.lastTool}` : ""}
                      </span>
                    )}
                    {node.costUsd > 0 && <span className="mono">${node.costUsd.toFixed(4)}</span>}
                  </div>

                  {iterRatio > 0 && (
                    <div className="goal-meter goal-meter--xs" aria-hidden="true">
                      <div
                        className="goal-meter__fill"
                        style={{ transform: `scaleX(${iterRatio})` }}
                      />
                    </div>
                  )}

                  {subtask.error && <div className="goal-subtask__err">{subtask.error}</div>}
                  {subtask.result && node.visualStatus === "completed" && (
                    <div className="goal-subtask__res">{subtask.result.slice(0, 260)}</div>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      ))}
    </div>
  );
}
