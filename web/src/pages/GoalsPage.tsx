import { useEffect, useMemo, useState, type FormEvent } from "react";
import { useQuery } from "@tanstack/react-query";
import { AnimatePresence, motion } from "motion/react";
import { apiClient } from "../api/client";
import { GoalTopologyGraph } from "../components/GoalTopologyGraph";
import { Icon } from "../components/Icon";
import { QueryErrorBanner } from "../components/QueryErrorBanner";
import { ConfirmButton, Skeleton } from "../components/ui";
import { EVENT_KIND_LABELS, computeGoalTopology } from "../lib/goalTopology";
import { formatModelLabel } from "../lib/modelLabels";
import { useJarvisStore } from "../store/useJarvisStore";
import { toast } from "../store/useToastStore";
import type { GoalRecord, SubagentStatusPayload } from "../types/generated";

type GoalModelItem = Awaited<ReturnType<typeof apiClient.getGoalModels>>[number];

const GOAL_STATUS_META: Record<GoalRecord["status"], { label: string; cls: string }> = {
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

const ACTIVE_STATUSES = new Set<GoalRecord["status"]>([
  "planning",
  "running",
  "verifying",
  "waiting_user",
  "waiting_approval",
  "paused",
  "paused_budget",
]);

function clamp01(value: number): number {
  if (!Number.isFinite(value)) return 0;
  return Math.min(1, Math.max(0, value));
}

function formatHistoryDate(iso: string | null | undefined): string {
  if (!iso) return "";
  try {
    return new Date(iso).toLocaleString("fr-FR", {
      day: "2-digit",
      month: "short",
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return "";
  }
}

export function GoalsPage() {
  const goalsMap = useJarvisStore((s) => s.goals);
  const liveSubagents = useJarvisStore((s) => s.liveSubagents);
  const setGoals = useJarvisStore((s) => s.setGoals);
  const upsertGoal = useJarvisStore((s) => s.upsertGoal);

  const [goalPrompt, setGoalPrompt] = useState("");
  const [maxCostUsd, setMaxCostUsd] = useState("1.50");
  const [orchestratorModel, setOrchestratorModel] = useState("gemini-4-argon");
  const [submitting, setSubmitting] = useState(false);

  const [selectedActiveId, setSelectedActiveId] = useState<string | null>(null);
  const [composerOpen, setComposerOpen] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [openHistoryGraphs, setOpenHistoryGraphs] = useState<Record<string, boolean>>({});

  const [steerText, setSteerText] = useState("");
  const [extraBudget, setExtraBudget] = useState("0.50");
  const [actionBusy, setActionBusy] = useState(false);

  const goalsQuery = useQuery({
    queryKey: ["goals"],
    queryFn: () => apiClient.getGoals(30),
    refetchInterval: 4000,
  });

  const modelsQuery = useQuery({
    queryKey: ["goal-models"],
    queryFn: apiClient.getGoalModels,
  });

  useEffect(() => {
    if (goalsQuery.data) {
      setGoals(goalsQuery.data);
    }
  }, [goalsQuery.data, setGoals]);

  useEffect(() => {
    if (!historyOpen && !composerOpen) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        if (historyOpen) setHistoryOpen(false);
        else if (composerOpen) setComposerOpen(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [historyOpen, composerOpen]);

  const goals = useMemo(
    () => Object.values(goalsMap).sort((a, b) => b.created_at.localeCompare(a.created_at)),
    [goalsMap]
  );

  const activeGoals = useMemo(
    () => goals.filter((g) => ACTIVE_STATUSES.has(g.status)),
    [goals]
  );
  const finishedGoals = useMemo(
    () =>
      goals.filter(
        (g) => g.status === "completed" || g.status === "failed" || g.status === "cancelled"
      ),
    [goals]
  );

  const currentGoal: GoalRecord | null = useMemo(() => {
    if (activeGoals.length === 0) return null;
    if (selectedActiveId) {
      const match = activeGoals.find((g) => g.id === selectedActiveId);
      if (match) return match;
    }
    return activeGoals[0];
  }, [activeGoals, selectedActiveId]);

  const currentTopology = useMemo(
    () => (currentGoal ? computeGoalTopology(currentGoal, liveSubagents) : null),
    [currentGoal, liveSubagents]
  );

  async function handleLaunch(e: FormEvent) {
    e.preventDefault();
    const cleaned = goalPrompt.trim();
    if (!cleaned) return;
    setSubmitting(true);
    try {
      const budget = Number.parseFloat(maxCostUsd) || 1.5;
      const created = await apiClient.createGoal({
        goal: cleaned,
        max_cost_usd: budget,
        orchestrator_model: orchestratorModel || null,
        allowed_models: null,
        notify_on_finish: true,
      });
      upsertGoal(created);
      setSelectedActiveId(created.id);
      setGoalPrompt("");
      setComposerOpen(false);
      void goalsQuery.refetch();
      toast.ok(`Objectif ${created.id} lancé en supervision autonome.`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Impossible de lancer l'objectif.");
    } finally {
      setSubmitting(false);
    }
  }

  async function handleEmergencyStop() {
    try {
      await apiClient.triggerEmergencyStop();
      await goalsQuery.refetch();
      toast.info("Arrêt d'urgence activé pour tous les objectifs.");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Échec arrêt d'urgence.");
    }
  }

  async function handlePauseCurrent() {
    if (!currentGoal) return;
    setActionBusy(true);
    try {
      const updated = await apiClient.pauseGoal(currentGoal.id);
      upsertGoal(updated);
      toast.info("Objectif mis en pause.");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Erreur lors de la mise en pause.");
    } finally {
      setActionBusy(false);
    }
  }

  async function handleResumeCurrent() {
    if (!currentGoal) return;
    setActionBusy(true);
    try {
      const updated = await apiClient.resumeGoal(currentGoal.id);
      upsertGoal(updated);
      toast.ok("Objectif relancé.");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Erreur lors de la reprise.");
    } finally {
      setActionBusy(false);
    }
  }

  async function handleCancelCurrent() {
    if (!currentGoal) return;
    setActionBusy(true);
    try {
      const updated = await apiClient.cancelGoal(currentGoal.id);
      upsertGoal(updated);
      void goalsQuery.refetch();
      toast.info("Objectif arrêté et archivé dans l'historique.");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Erreur lors de l'arrêt.");
    } finally {
      setActionBusy(false);
    }
  }

  async function handleRefreshCurrent() {
    if (!currentGoal) return;
    try {
      const full = await apiClient.getGoal(currentGoal.id);
      upsertGoal(full);
    } catch {
      // ignore
    }
  }

  async function handleSteerSubmit(e: FormEvent) {
    e.preventDefault();
    if (!currentGoal) return;
    if (!steerText.trim() && currentGoal.status !== "paused_budget") return;
    setActionBusy(true);
    try {
      const parsedBudget =
        currentGoal.status === "paused_budget" ? Number.parseFloat(extraBudget) || 0.5 : null;
      const updated = await apiClient.steerGoal(currentGoal.id, {
        message: steerText.trim() || "Continue avec la rallonge budgétaire.",
        resume: true,
        extra_budget_usd: parsedBudget,
      });
      upsertGoal(updated);
      setSteerText("");
      toast.ok("Consigne transmise à l'orchestrateur.");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Erreur d'envoi.");
    } finally {
      setActionBusy(false);
    }
  }

  const toggleHistoryGraph = (goalId: string) => {
    setOpenHistoryGraphs((prev) => ({
      ...prev,
      [goalId]: !prev[goalId],
    }));
  };

  const currentMeta = currentGoal
    ? GOAL_STATUS_META[currentGoal.status] ?? { label: currentGoal.status, cls: "badge" }
    : null;
  const isCurrentRunning =
    currentGoal !== null &&
    (currentGoal.status === "planning" ||
      currentGoal.status === "running" ||
      currentGoal.status === "verifying" ||
      currentGoal.status === "waiting_approval");
  const isCurrentPaused =
    currentGoal !== null &&
    (currentGoal.status === "paused" ||
      currentGoal.status === "paused_budget" ||
      currentGoal.status === "waiting_user");
  const progressRatio = currentGoal ? clamp01(currentGoal.progress_pct / 100) : 0;
  const latestEvent = currentGoal?.events[0] ?? null;

  return (
    <section className="page goals-page">
      {/* Barre HUD compacte en tête de l'espace graphe plein écran */}
      <header className="goal-hud">
        <div className="goal-hud__left">
          <h1 className="goal-hud__heading">Objectifs autonomes</h1>

          {currentGoal && currentTopology && currentMeta && (
            <div className="goal-hud__active" data-testid="active-goal-hud">
              <span className={currentMeta.cls}>{currentMeta.label}</span>

              {activeGoals.length > 1 ? (
                <select
                  className="select goal-hud__switcher"
                  aria-label="Objectif en cours affiché"
                  value={currentGoal.id}
                  onChange={(e) => setSelectedActiveId(e.target.value)}
                >
                  {activeGoals.map((g) => (
                    <option key={g.id} value={g.id}>
                      {g.title} ({g.progress_pct}%)
                    </option>
                  ))}
                </select>
              ) : (
                <span className="goal-hud__goal-title" title={currentGoal.title}>
                  {currentGoal.title}
                </span>
              )}

              <div className="goal-hud__telemetry">
                <div
                  className="goal-hud__progress"
                  role="progressbar"
                  aria-label="Avancement de l'objectif"
                  aria-valuenow={currentGoal.progress_pct}
                  aria-valuemin={0}
                  aria-valuemax={100}
                >
                  <div
                    className="goal-hud__progress-fill"
                    style={{ transform: `scaleX(${progressRatio})` }}
                  />
                </div>
                <span className="goal-hud__pct mono">{currentGoal.progress_pct}%</span>
                <span className="goal-hud__metric mono" title="Coût consommé / Plafond">
                  ${currentGoal.cost_usd.toFixed(4)} / ${currentGoal.max_cost_usd.toFixed(2)}
                </span>
                {currentTopology.activeWorkersCount > 0 && (
                  <span className="goal-hud__workers">
                    <span className="dot" aria-hidden="true" />
                    {currentTopology.activeWorkersCount} actif
                    {currentTopology.activeWorkersCount > 1 ? "s" : ""}
                  </span>
                )}
              </div>
            </div>
          )}
        </div>

        <div className="goal-hud__right">
          {currentGoal && (
            <>
              {isCurrentRunning && (
                <button
                  type="button"
                  className="btn btn--sm"
                  onClick={handlePauseCurrent}
                  disabled={actionBusy}
                >
                  <Icon name="pause" size={13} />
                  Pause
                </button>
              )}
              {isCurrentPaused && (
                <button
                  type="button"
                  className="btn btn--primary btn--sm"
                  onClick={handleResumeCurrent}
                  disabled={actionBusy}
                >
                  <Icon name="play" size={13} />
                  Reprendre
                </button>
              )}
              <button
                type="button"
                className="btn btn--danger btn--sm"
                onClick={handleCancelCurrent}
                disabled={actionBusy}
              >
                Arrêter
              </button>
              <button
                type="button"
                className="icon-btn icon-btn--sm"
                onClick={handleRefreshCurrent}
                title="Actualiser le graphe"
                aria-label="Actualiser le graphe"
              >
                <Icon name="refresh" size={14} />
              </button>

              {activeGoals.length > 1 && (
                <ConfirmButton
                  onConfirm={handleEmergencyStop}
                  label="Arrêt d'urgence"
                  confirmLabel="Confirmer"
                  className="btn btn--danger btn--sm"
                />
              )}

              <button
                type="button"
                className="btn btn--sm"
                aria-expanded={composerOpen}
                onClick={() => setComposerOpen((v) => !v)}
              >
                <Icon name="plus" size={14} />
                Nouvel objectif
              </button>
            </>
          )}

          <button
            type="button"
            className="btn btn--sm goal-hud__history-btn"
            data-testid="goal-history-button"
            aria-expanded={historyOpen}
            aria-controls="goal-history-drawer"
            onClick={() => setHistoryOpen((v) => !v)}
          >
            <Icon name="layers" size={14} />
            <span>Historique</span>
            <span className="goal-hud__count">{finishedGoals.length}</span>
          </button>
        </div>

        {/* Popover léger de lancement lorsqu'un graphe est déjà affiché en plein écran */}
        <AnimatePresence initial={false}>
          {currentGoal && composerOpen && (
            <motion.div
              className="goal-launch-popover"
              role="dialog"
              aria-label="Nouvel objectif autonome"
              initial={{ opacity: 0, y: -6 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -4 }}
              transition={{ duration: 0.16, ease: [0.22, 1, 0.36, 1] }}
            >
              <GoalLaunchForm
                idPrefix="popover-goal"
                goalPrompt={goalPrompt}
                setGoalPrompt={setGoalPrompt}
                orchestratorModel={orchestratorModel}
                setOrchestratorModel={setOrchestratorModel}
                maxCostUsd={maxCostUsd}
                setMaxCostUsd={setMaxCostUsd}
                models={modelsQuery.data}
                submitting={submitting}
                onSubmit={handleLaunch}
                onCancel={() => setComposerOpen(false)}
              />
            </motion.div>
          )}
        </AnimatePresence>
      </header>

      <QueryErrorBanner
        query={goalsQuery}
        fallback="Impossible de charger les objectifs autonomes."
        testId="goals-error-banner"
      />
      <QueryErrorBanner
        query={modelsQuery}
        fallback="Impossible de charger la liste des modèles disponibles."
        testId="goal-models-error-banner"
      />

      {/* Scène principale plein écran : uniquement le graphe de l'objectif en cours */}
      <div className="goal-workspace">
        {goalsQuery.isLoading && goals.length === 0 && (
          <div className="goal-empty-stage">
            <div className="goal-empty-stage__skeleton">
              <Skeleton lines={4} />
            </div>
          </div>
        )}

        {currentGoal && currentTopology && (
          <div className="goal-stage" data-testid="active-goal-stage">
            {currentGoal.pause_reason && (
              <div className="goal-stage__alert" role="status">
                <Icon name="alert" size={15} />
                <span>{currentGoal.pause_reason}</span>
              </div>
            )}

            <GoalTopologyGraph goal={currentGoal} topology={currentTopology} fullScreen />

            {/* Barre de commande et journal léger en pied de canevas */}
            <div className="goal-stage-dock">
              {latestEvent && (
                <div className="goal-stage-dock__ticker">
                  <span className="badge">
                    {EVENT_KIND_LABELS[latestEvent.kind] ?? latestEvent.kind}
                  </span>
                  <span className="goal-stage-dock__msg">{latestEvent.message}</span>
                  {currentGoal.events.length > 1 && (
                    <details className="goal-stage-dock__log">
                      <summary>Journal ({currentGoal.events.length})</summary>
                      <ul className="goal-stage-dock__log-list">
                        {currentGoal.events.slice(0, 16).map((ev) => (
                          <li key={ev.id}>
                            <span className="badge">
                              {EVENT_KIND_LABELS[ev.kind] ?? ev.kind}
                            </span>
                            <span>{ev.message}</span>
                          </li>
                        ))}
                      </ul>
                    </details>
                  )}
                </div>
              )}

              <form className="goal-stage-dock__steer" onSubmit={handleSteerSubmit}>
                <input
                  type="text"
                  className="input goal-stage-dock__input"
                  placeholder={
                    currentGoal.status === "waiting_user"
                      ? "Répondre à Jarvis pour débloquer l'objectif…"
                      : "Envoyer une consigne directe à l'orchestrateur…"
                  }
                  value={steerText}
                  onChange={(e) => setSteerText(e.target.value)}
                  disabled={actionBusy}
                />
                {currentGoal.status === "paused_budget" && (
                  <label className="goal-steer__budget">
                    <span>+$</span>
                    <input
                      type="number"
                      step="0.05"
                      min="0.10"
                      max="20"
                      value={extraBudget}
                      onChange={(e) => setExtraBudget(e.target.value)}
                      disabled={actionBusy}
                    />
                  </label>
                )}
                <button
                  type="submit"
                  className="btn btn--primary btn--sm"
                  disabled={actionBusy || (!steerText.trim() && currentGoal.status !== "paused_budget")}
                >
                  Envoyer
                </button>
              </form>
            </div>
          </div>
        )}

        {!goalsQuery.isLoading && !goalsQuery.isError && !currentGoal && (
          <div className="goal-empty-stage" data-testid="empty-goal-stage">
            <div className="goal-empty-stage__schematic" aria-hidden="true">
              <span className="goal-empty-stage__orb">
                <Icon name="cpu" size={16} />
                Orchestrateur
              </span>
              <span className="goal-empty-stage__edge" />
              <span className="goal-empty-stage__orb">
                <Icon name="gitBranch" size={16} />
                Sous-agents
              </span>
              <span className="goal-empty-stage__edge" />
              <span className="goal-empty-stage__orb">
                <Icon name="shield" size={16} />
                Validation
              </span>
            </div>

            <div className="goal-empty-stage__copy">
              <h2 className="goal-empty-stage__title">Aucun objectif en cours</h2>
              <p className="goal-empty-stage__desc">
                Décris un objectif ci-dessous pour déployer son graphe d'agents en plein écran.
                {finishedGoals.length > 0 && (
                  <>
                    {" "}
                    <button
                      type="button"
                      className="goal-empty-stage__history-link"
                      onClick={() => setHistoryOpen(true)}
                    >
                      Consulter les {finishedGoals.length} objectif
                      {finishedGoals.length > 1 ? "s" : ""} dans l'historique
                    </button>
                  </>
                )}
              </p>
            </div>

            <div className="goal-empty-stage__launcher">
              <GoalLaunchForm
                idPrefix="empty-goal"
                goalPrompt={goalPrompt}
                setGoalPrompt={setGoalPrompt}
                orchestratorModel={orchestratorModel}
                setOrchestratorModel={setOrchestratorModel}
                maxCostUsd={maxCostUsd}
                setMaxCostUsd={setMaxCostUsd}
                models={modelsQuery.data}
                submitting={submitting}
                onSubmit={handleLaunch}
              />
            </div>
          </div>
        )}
      </div>

      {/* Tiroir Historique : chaque graphe d'ancien objectif est caché derrière un menu déroulant */}
      <AnimatePresence initial={false}>
        {historyOpen && (
          <>
            <motion.div
              className="goal-history-backdrop"
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              transition={{ duration: 0.18 }}
              onClick={() => setHistoryOpen(false)}
              aria-hidden="true"
            />
            <motion.aside
              id="goal-history-drawer"
              className="goal-history-drawer"
              data-testid="goal-history-drawer"
              role="dialog"
              aria-modal="true"
              aria-label="Historique des objectifs"
              initial={{ opacity: 0, x: 28 }}
              animate={{ opacity: 1, x: 0 }}
              exit={{ opacity: 0, x: 24 }}
              transition={{ duration: 0.2, ease: [0.22, 1, 0.36, 1] }}
            >
              <header className="goal-history-drawer__head">
                <div>
                  <h2 className="goal-history-drawer__title">Historique des objectifs</h2>
                  <p className="goal-history-drawer__sub">
                    Déplie le menu déroulant d'un objectif terminé pour consulter son graphe.
                  </p>
                </div>
                <button
                  type="button"
                  className="icon-btn"
                  aria-label="Fermer l'historique"
                  onClick={() => setHistoryOpen(false)}
                >
                  <Icon name="x" size={16} />
                </button>
              </header>

              <div className="goal-history-drawer__body">
                {finishedGoals.length === 0 ? (
                  <p className="goal-history-drawer__empty">
                    Aucun objectif terminé dans l'historique pour le moment.
                  </p>
                ) : (
                  <div className="goal-history-list" data-testid="goal-history-list">
                    {finishedGoals.map((g) => (
                      <GoalHistoryDropdownItem
                        key={g.id}
                        goal={g}
                        liveSubagents={liveSubagents}
                        isGraphOpen={Boolean(openHistoryGraphs[g.id])}
                        onToggleGraph={() => toggleHistoryGraph(g.id)}
                      />
                    ))}
                  </div>
                )}
              </div>
            </motion.aside>
          </>
        )}
      </AnimatePresence>
    </section>
  );
}

interface GoalLaunchFormProps {
  idPrefix: string;
  goalPrompt: string;
  setGoalPrompt: (v: string) => void;
  orchestratorModel: string;
  setOrchestratorModel: (v: string) => void;
  maxCostUsd: string;
  setMaxCostUsd: (v: string) => void;
  models: GoalModelItem[] | undefined;
  submitting: boolean;
  onSubmit: (e: FormEvent) => void;
  onCancel?: () => void;
}

function GoalLaunchForm({
  idPrefix,
  goalPrompt,
  setGoalPrompt,
  orchestratorModel,
  setOrchestratorModel,
  maxCostUsd,
  setMaxCostUsd,
  models,
  submitting,
  onSubmit,
  onCancel,
}: GoalLaunchFormProps) {
  const inputId = `${idPrefix}-input`;
  return (
    <form className="goal-launch-form" onSubmit={onSubmit}>
      <div className="goal-launch-form__top">
        <label htmlFor={inputId} className="goal-launch-form__label">
          Nouvel objectif autonome
        </label>
        {onCancel && (
          <button
            type="button"
            className="icon-btn icon-btn--sm"
            aria-label="Fermer"
            onClick={onCancel}
          >
            <Icon name="x" size={14} />
          </button>
        )}
      </div>

      <textarea
        id={inputId}
        rows={2}
        className="input goal-launch-form__textarea"
        placeholder="Décris l'objectif à déléguer et les critères de réussite…"
        value={goalPrompt}
        onChange={(e) => setGoalPrompt(e.target.value)}
        disabled={submitting}
      />

      <div className="goal-launch-form__controls">
        <label className="goal-launch-form__field">
          <span>Orchestrateur</span>
          <select
            className="select"
            value={orchestratorModel}
            onChange={(e) => setOrchestratorModel(e.target.value)}
            disabled={submitting}
          >
            {(models ?? []).map((m) => (
              <option key={m.id} value={m.id}>
                {formatModelLabel(m.id)} (${m.in_cost_per_m}/${m.out_cost_per_m} /1M)
              </option>
            ))}
            {(!models || models.length === 0) && (
              <>
                <option value="gemini-4-argon">Gemini 4 Argon</option>
                <option value="gemini-4-hydrogen">Gemini 4 Hydrogen</option>
                <option value="gemini-4-carbon">Gemini 4 Carbon</option>
                <option value="deepseek/deepseek-v4.1-flash-1017">DeepSeek V4.1 Flash</option>
                <option value="z-ai/glm-5.3">GLM 5.3</option>
                <option value="minimax/minimax-m3">MiniMax M3</option>
                <option value="moonshotai/kimi-k3">Kimi K3</option>
              </>
            )}
          </select>
        </label>

        <label className="goal-launch-form__field goal-launch-form__field--budget">
          <span>Plafond (USD)</span>
          <input
            type="number"
            className="input"
            step="0.05"
            min="0.10"
            max="25"
            value={maxCostUsd}
            onChange={(e) => setMaxCostUsd(e.target.value)}
            disabled={submitting}
          />
        </label>

        <button
          type="submit"
          className="btn btn--primary"
          disabled={submitting || !goalPrompt.trim()}
        >
          <Icon name="target" size={15} />
          Lancer l'objectif
        </button>
      </div>
    </form>
  );
}

function GoalHistoryDropdownItem({
  goal,
  liveSubagents,
  isGraphOpen,
  onToggleGraph,
}: {
  goal: GoalRecord;
  liveSubagents: Record<string, SubagentStatusPayload>;
  isGraphOpen: boolean;
  onToggleGraph: () => void;
}) {
  const statusMeta = GOAL_STATUS_META[goal.status] ?? { label: goal.status, cls: "badge" };
  const totalSubtasks = goal.subtasks?.length ?? 0;
  const completedSubtasks =
    goal.subtasks?.filter((s) => s.status === "completed").length ?? 0;

  const topology = useMemo(
    () => (isGraphOpen ? computeGoalTopology(goal, liveSubagents) : null),
    [isGraphOpen, goal, liveSubagents]
  );

  const panelId = `history-graph-panel-${goal.id}`;

  return (
    <article
      className="goal-history-item"
      data-open={isGraphOpen ? "true" : "false"}
      data-testid={`history-item-${goal.id}`}
    >
      <div className="goal-history-item__bar">
        <div className="goal-history-item__info">
          <div className="goal-history-item__title-row">
            <span className={statusMeta.cls}>{statusMeta.label}</span>
            <h3 className="goal-history-item__title">{goal.title}</h3>
          </div>
          <div className="goal-history-item__meta">
            <span>{formatHistoryDate(goal.finished_at || goal.updated_at || goal.created_at)}</span>
            <span aria-hidden="true">·</span>
            <span>
              {completedSubtasks}/{totalSubtasks} sous-agents
            </span>
            <span aria-hidden="true">·</span>
            <span className="mono">${goal.cost_usd.toFixed(4)}</span>
          </div>
          {goal.final_summary && (
            <p className="goal-history-item__summary">{goal.final_summary}</p>
          )}
        </div>

        <button
          type="button"
          className="goal-history-item__dropdown"
          data-testid={`history-dropdown-${goal.id}`}
          aria-expanded={isGraphOpen}
          aria-controls={panelId}
          onClick={onToggleGraph}
        >
          <Icon name="gitBranch" size={13} />
          <span>{isGraphOpen ? "Masquer le graphe" : "Afficher le graphe"}</span>
          <Icon name="chevron" size={14} className="goal-history-item__chevron" />
        </button>
      </div>

      <AnimatePresence initial={false}>
        {isGraphOpen && topology && (
          <motion.div
            id={panelId}
            className="goal-history-item__graph"
            data-testid={`history-graph-${goal.id}`}
            initial={{ opacity: 0, y: -6 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -4 }}
            transition={{ duration: 0.18, ease: [0.22, 1, 0.36, 1] }}
          >
            <GoalTopologyGraph goal={goal} topology={topology} />
          </motion.div>
        )}
      </AnimatePresence>
    </article>
  );
}
