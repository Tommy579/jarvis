import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { useQuery } from "@tanstack/react-query";
import { AnimatePresence, motion } from "motion/react";
import { apiClient } from "../api/client";
import { GraphCanvas, type GraphCanvasHandle } from "../components/agent-map/GraphCanvas";
import { SidePanel, type SidePanelTab } from "../components/agent-map/SidePanel";
import { Icon } from "../components/Icon";
import { QueryErrorBanner } from "../components/QueryErrorBanner";
import { ConfirmButton, Skeleton } from "../components/ui";
import { TIKTOK_AGENT_NODE_ID, computeAgentScene, layoutAgentScene } from "../lib/agentScene";
import { isSafeHttpUrl } from "../lib/safeUrl";
import { useJarvisStore } from "../store/useJarvisStore";
import { toast } from "../store/useToastStore";
import type { GoalRecord, VentureStudioConfigUpdate } from "../types/generated";

const GOAL_STATUS_META: Record<GoalRecord["status"], { label: string; cls: string }> = {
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

const ACTIVE_STATUSES = new Set<GoalRecord["status"]>([
  "planning",
  "running",
  "verifying",
  "waiting_user",
  "waiting_approval",
  "paused",
  "paused_budget",
]);

const RECENT_FINISH_GRACE_MS = 5 * 60_000;

function getGoalFinishTimestamp(goal: GoalRecord): number | null {
  if (ACTIVE_STATUSES.has(goal.status)) return null;
  const raw = goal.finished_at || goal.updated_at;
  if (!raw) return null;
  const ts = Date.parse(raw);
  return Number.isFinite(ts) ? ts : null;
}

function isRecentlyFinished(goal: GoalRecord, nowMs: number): boolean {
  const ts = getGoalFinishTimestamp(goal);
  if (ts === null) return false;
  return nowMs - ts < RECENT_FINISH_GRACE_MS;
}

const PANEL_STORAGE_KEY = "jarvis_goals_panel_open";

function readInitialPanelOpen(): boolean {
  if (typeof window === "undefined") return true;
  try {
    const raw = window.localStorage.getItem(PANEL_STORAGE_KEY);
    return raw === null ? true : raw === "1";
  } catch {
    return true;
  }
}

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
  const sensors = useJarvisStore((s) => s.sensors);
  const sphereState = useJarvisStore((s) => s.sphereState);
  const wsConnected = useJarvisStore((s) => s.wsConnected);
  const voiceMode = useJarvisStore((s) => s.voiceMode);
  const thinkingMode = useJarvisStore((s) => s.thinkingMode);
  const pendingTools = useJarvisStore((s) => s.pendingTools);
  const alerts = useJarvisStore((s) => s.alerts);
  const ventureSyncSeq = useJarvisStore((s) => s.ventureSyncSeq);
  const setGoals = useJarvisStore((s) => s.setGoals);
  const upsertGoal = useJarvisStore((s) => s.upsertGoal);

  const canvasRef = useRef<GraphCanvasHandle | null>(null);
  const [selectedActiveId, setSelectedActiveId] = useState<string | null>(null);
  const [archivedGoalId, setArchivedGoalId] = useState<string | null>(null);
  // Retour de la connexion TikTok (?oauth=success&provider=tiktok) : ouvrir son panneau.
  const [returnedFromTikTok] = useState(
    () => new URLSearchParams(window.location.search).get("provider") === "tiktok"
  );
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(
    returnedFromTikTok ? TIKTOK_AGENT_NODE_ID : null
  );
  const [panelOpen, setPanelOpen] = useState<boolean>(
    () => returnedFromTikTok || readInitialPanelOpen()
  );
  useEffect(() => {
    if (returnedFromTikTok) {
      window.history.replaceState(null, "", window.location.pathname);
    }
  }, [returnedFromTikTok]);
  const [panelTab, setPanelTab] = useState<SidePanelTab>("details");
  const [historyOpen, setHistoryOpen] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);

  const [steerText, setSteerText] = useState("");
  const [extraBudget, setExtraBudget] = useState("0.50");
  const [actionBusy, setActionBusy] = useState(false);
  const [ceoBusy, setCeoBusy] = useState(false);
  const [nowMs, setNowMs] = useState(() => Date.now());

  const goalsQuery = useQuery({
    queryKey: ["goals"],
    queryFn: () => apiClient.getGoals(100),
    refetchInterval: 4000,
  });

  const roleModelsQuery = useQuery({
    queryKey: ["models"],
    queryFn: apiClient.getModels,
    retry: false,
    staleTime: 15_000,
  });

  const tiktokStatusQuery = useQuery({
    queryKey: ["tiktok-status"],
    queryFn: apiClient.getTikTokStatus,
    retry: false,
    staleTime: 30_000,
  });
  const mcpQuery = useQuery({
    queryKey: ["mcp-servers"],
    queryFn: apiClient.getMcpServers,
    retry: false,
    staleTime: 15_000,
  });

  const policyQuery = useQuery({
    queryKey: ["autonomy-policy"],
    queryFn: apiClient.getAutonomyPolicy,
    retry: false,
    staleTime: 15_000,
  });

  const heartbeatStatusQuery = useQuery({
    queryKey: ["heartbeat-status"],
    queryFn: apiClient.getHeartbeatStatus,
    retry: false,
    staleTime: 15_000,
  });

  const tradingStatusQuery = useQuery({
    queryKey: ["trading-status"],
    queryFn: apiClient.getTradingStatus,
    retry: false,
    staleTime: 15_000,
  });

  const spendingPolicyQuery = useQuery({
    queryKey: ["spending-policy"],
    queryFn: apiClient.getSpendingPolicy,
    retry: false,
    staleTime: 10_000,
  });

  const venturesQuery = useQuery({
    queryKey: ["ventures-overview"],
    queryFn: apiClient.getVenturesOverview,
    retry: false,
    refetchInterval: 10_000,
  });

  useEffect(() => {
    if (ventureSyncSeq > 0) {
      void venturesQuery.refetch();
    }
  }, [ventureSyncSeq]);

  useEffect(() => {
    if (goalsQuery.data) {
      setGoals(goalsQuery.data);
    }
  }, [goalsQuery.data, setGoals]);

  const togglePanel = () => {
    setPanelOpen((prev) => {
      const next = !prev;
      try {
        window.localStorage.setItem(PANEL_STORAGE_KEY, next ? "1" : "0");
      } catch {
        // ignore
      }
      return next;
    });
  };

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key === "\\") {
        e.preventDefault();
        togglePanel();
        return;
      }
      if (e.key === "Escape") {
        if (historyOpen) setHistoryOpen(false);
        else if (menuOpen) setMenuOpen(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [historyOpen, menuOpen]);

  const goals = useMemo(
    () => Object.values(goalsMap).sort((a, b) => b.created_at.localeCompare(a.created_at)),
    [goalsMap]
  );

  useEffect(() => {
    const now = Date.now();
    let nextExpiryMs: number | null = null;
    for (const g of goals) {
      const ts = getGoalFinishTimestamp(g);
      if (ts === null) continue;
      const remaining = RECENT_FINISH_GRACE_MS - (now - ts);
      if (remaining > 0 && (nextExpiryMs === null || remaining < nextExpiryMs)) {
        nextExpiryMs = remaining;
      }
    }
    if (nextExpiryMs === null) return;
    const timer = window.setTimeout(() => setNowMs(Date.now()), nextExpiryMs + 50);
    return () => window.clearTimeout(timer);
  }, [goals, nowMs]);

  const activeGoals = useMemo(
    () => goals.filter((g) => ACTIVE_STATUSES.has(g.status) || isRecentlyFinished(g, nowMs)),
    [goals, nowMs]
  );
  const finishedGoals = useMemo(
    () =>
      goals.filter(
        (g) =>
          (g.status === "completed" || g.status === "failed" || g.status === "cancelled") &&
          !isRecentlyFinished(g, nowMs)
      ),
    [goals, nowMs]
  );

  const currentGoal: GoalRecord | null = useMemo(() => {
    if (activeGoals.length === 0) return null;
    if (selectedActiveId) {
      const match = activeGoals.find((g) => g.id === selectedActiveId);
      if (match) return match;
    }
    return activeGoals[0];
  }, [activeGoals, selectedActiveId]);

  const archivedGoal: GoalRecord | null = useMemo(() => {
    if (!archivedGoalId) return null;
    return finishedGoals.find((g) => g.id === archivedGoalId) ?? null;
  }, [archivedGoalId, finishedGoals]);

  const focusGoal = archivedGoal ?? currentGoal;
  const isArchivedReadOnly = Boolean(archivedGoal);

  const scene = useMemo(
    () =>
      computeAgentScene({
        models: roleModelsQuery.data ?? [],
        sensors,
        sphereState,
        wsConnected,
        voiceMode,
        thinkingMode,
        pendingTools,
        alerts,
        focusGoal,
        activeGoals: isArchivedReadOnly ? undefined : activeGoals,
        liveSubagents: isArchivedReadOnly ? {} : liveSubagents,
        mcpServers: mcpQuery.data ?? [],
        autonomyPolicy: policyQuery.data ?? null,
        heartbeatStatus: heartbeatStatusQuery.data ?? null,
        tradingStatus: tradingStatusQuery.data ?? null,
        ventureOverview: venturesQuery.data ?? null,
        tiktokStatus: tiktokStatusQuery.data ?? null,
      }),
    [
      roleModelsQuery.data,
      sensors,
      sphereState,
      wsConnected,
      voiceMode,
      thinkingMode,
      pendingTools,
      alerts,
      focusGoal,
      activeGoals,
      isArchivedReadOnly,
      liveSubagents,
      mcpQuery.data,
      tiktokStatusQuery.data,
      policyQuery.data,
      heartbeatStatusQuery.data,
      tradingStatusQuery.data,
      venturesQuery.data,
    ]
  );

  const laidOut = useMemo(() => layoutAgentScene(scene), [scene]);

  useEffect(() => {
    if (selectedNodeId && !scene.nodesById[selectedNodeId]) {
      setSelectedNodeId(null);
    }
  }, [selectedNodeId, scene.nodesById]);

  const selectedNode = selectedNodeId ? scene.nodesById[selectedNodeId] ?? null : null;

  const handleSelectNode = (nodeId: string | null) => {
    setSelectedNodeId(nodeId);
    if (nodeId) {
      const nodeGoalId = scene.nodesById[nodeId]?.goalId;
      if (nodeGoalId && !isArchivedReadOnly && activeGoals.some((g) => g.id === nodeGoalId)) {
        setSelectedActiveId(nodeGoalId);
      }
      setPanelTab("details");
      if (!panelOpen) {
        setPanelOpen(true);
      }
    }
  };

  const handleSelectAndFocus = (nodeId: string | null) => {
    handleSelectNode(nodeId);
    if (nodeId) {
      canvasRef.current?.focusNode(nodeId);
    }
  };

  async function runCeoAction(fn: () => Promise<unknown>, okMsg: string) {
    setCeoBusy(true);
    try {
      await fn();
      await Promise.all([venturesQuery.refetch(), goalsQuery.refetch()]);
      if (okMsg) toast.ok(okMsg);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Erreur Venture Studio.");
    } finally {
      setCeoBusy(false);
    }
  }

  function handleInspectVentureGoal(goalId: string) {
    const isFinished = finishedGoals.some((g) => g.id === goalId);
    if (isFinished) {
      setArchivedGoalId(goalId);
    } else {
      setArchivedGoalId(null);
      setSelectedActiveId(goalId);
    }
    setSelectedNodeId(null);
    setPanelTab("details");
    if (!panelOpen) {
      setPanelOpen(true);
    }
  }

  async function handleEmergencyStop() {
    setMenuOpen(false);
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
    setMenuOpen(false);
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
    setMenuOpen(false);
    if (!focusGoal) return;
    try {
      const full = await apiClient.getGoal(focusGoal.id);
      upsertGoal(full);
    } catch {
      // ignore
    }
  }

  async function handleSteerSubmit(e: FormEvent) {
    e.preventDefault();
    const targetGoal = steerableGoal;
    if (!targetGoal || isArchivedReadOnly) return;
    if (!steerText.trim() && targetGoal.status !== "paused_budget") return;
    setActionBusy(true);
    try {
      const parsedBudget =
        targetGoal.status === "paused_budget" ? Number.parseFloat(extraBudget) || 0.5 : null;
      const updated = await apiClient.steerGoal(targetGoal.id, {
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

  const steerableGoals = useMemo(
    () => activeGoals.filter((g) => ACTIVE_STATUSES.has(g.status)),
    [activeGoals]
  );
  const steerableGoal: GoalRecord | null = useMemo(() => {
    if (steerableGoals.length === 0) return null;
    if (selectedActiveId) {
      const match = steerableGoals.find((g) => g.id === selectedActiveId);
      if (match) return match;
    }
    return steerableGoals[0];
  }, [steerableGoals, selectedActiveId]);

  const focusMeta = focusGoal
    ? GOAL_STATUS_META[focusGoal.status] ?? { label: focusGoal.status, cls: "badge" }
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
  const progressRatio = focusGoal ? clamp01(focusGoal.progress_pct / 100) : 0;

  return (
    <section className="page goals-page">
      {/* Bandeau compact */}
      <header className="goal-hud">
        <div className="goal-hud__left">
          <h1 className="goal-hud__heading">Agents</h1>

          {focusGoal && focusMeta && (
            <div className="goal-hud__active" data-testid="active-goal-hud">
              <span className={focusMeta.cls}>{focusMeta.label}</span>

              {!isArchivedReadOnly && activeGoals.length > 1 ? (
                <select
                  className="select goal-hud__switcher"
                  aria-label="Objectif en cours affiché"
                  value={focusGoal.id}
                  onChange={(e) => setSelectedActiveId(e.target.value)}
                >
                  {activeGoals.map((g) => (
                    <option key={g.id} value={g.id}>
                      {g.title} ({g.progress_pct}%)
                    </option>
                  ))}
                </select>
              ) : (
                <span className="goal-hud__goal-title" title={focusGoal.title}>
                  {focusGoal.title}
                </span>
              )}

              <div className="goal-hud__telemetry">
                <div
                  className="goal-hud__progress"
                  role="progressbar"
                  aria-label="Avancement de l'objectif"
                  aria-valuenow={focusGoal.progress_pct}
                  aria-valuemin={0}
                  aria-valuemax={100}
                >
                  <div
                    className="goal-hud__progress-fill"
                    style={{ transform: `scaleX(${progressRatio})` }}
                  />
                </div>
                <span className="goal-hud__pct mono">{focusGoal.progress_pct}%</span>
                <span className="goal-hud__metric mono" title="Coût consommé / Plafond">
                  ${focusGoal.cost_usd.toFixed(2)} / ${focusGoal.max_cost_usd.toFixed(2)}
                </span>
              </div>
            </div>
          )}
        </div>

        <div className="goal-hud__right">
          {currentGoal && !isArchivedReadOnly && (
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

              <div className="goal-hud__more">
                <button
                  type="button"
                  className="icon-btn icon-btn--sm"
                  aria-expanded={menuOpen}
                  aria-label="Plus d'actions"
                  onClick={() => setMenuOpen((v) => !v)}
                >
                  <Icon name="sliders" size={14} />
                </button>
                {menuOpen && (
                  <div className="goal-hud__menu" role="menu">
                    <button type="button" role="menuitem" onClick={handleRefreshCurrent}>
                      <Icon name="refresh" size={13} />
                      Actualiser
                    </button>
                    <button
                      type="button"
                      role="menuitem"
                      className="is-danger"
                      onClick={handleCancelCurrent}
                      disabled={actionBusy}
                    >
                      <Icon name="stop" size={13} />
                      Arrêter l'objectif
                    </button>
                    {activeGoals.length > 1 && (
                      <ConfirmButton
                        onConfirm={handleEmergencyStop}
                        label="Arrêt d'urgence"
                        confirmLabel="Confirmer"
                        className="btn btn--danger btn--sm"
                      />
                    )}
                  </div>
                )}
              </div>
            </>
          )}

          <button
            type="button"
            className="btn btn--sm"
            aria-pressed={panelOpen}
            onClick={togglePanel}
            title="Afficher ou masquer le panneau (⌘\)"
          >
            <Icon name="panelLeft" size={14} />
            <span>Panneau</span>
          </button>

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
      </header>

      <QueryErrorBanner
        query={goalsQuery}
        fallback="Impossible de charger les objectifs autonomes."
        testId="goals-error-banner"
      />

      <div className="goal-workspace">
        {goalsQuery.isLoading && goals.length === 0 ? (
          <div className="goal-empty-stage">
            <div className="goal-empty-stage__skeleton">
              <Skeleton lines={4} />
            </div>
          </div>
        ) : !goalsQuery.isError ? (
          <div
            className="goal-stage"
            data-testid={focusGoal ? "active-goal-stage" : "empty-goal-stage"}
          >
            {isArchivedReadOnly && archivedGoal && (
              <div className="goal-stage__archive-banner" data-testid="archive-readonly-banner">
                <span>
                  Objectif terminé ·{" "}
                  {formatHistoryDate(
                    archivedGoal.finished_at || archivedGoal.updated_at || archivedGoal.created_at
                  )}
                </span>
                <button
                  type="button"
                  className="btn btn--sm"
                  onClick={() => setArchivedGoalId(null)}
                >
                  Revenir au direct
                </button>
              </div>
            )}

            {focusGoal?.pause_reason && !isArchivedReadOnly && (
              <div className="goal-stage__alert" role="status">
                <Icon name="alert" size={15} />
                <span>{focusGoal.pause_reason}</span>
              </div>
            )}

            {focusGoal &&
              (focusGoal.mission_config?.kind === "earn" ||
                (focusGoal.mission_config?.offers?.length ?? 0) > 0 ||
                (focusGoal.mission_config?.deployments?.length ?? 0) > 0 ||
                Boolean(focusGoal.mission_config?.last_funnel_metrics)) && (
                <div
                  className="card"
                  data-testid="mission-monetization-card"
                  style={{
                    margin: "0.5rem 0.75rem",
                    padding: "0.65rem 0.85rem",
                    display: "flex",
                    flexWrap: "wrap",
                    gap: "1rem",
                    alignItems: "center",
                    justifyContent: "space-between",
                  }}
                >
                  <div className="cluster" style={{ gap: "0.75rem", flexWrap: "wrap" }}>
                    <span className="mono" style={{ fontSize: "var(--fs-xs)" }}>
                      <strong>Funnel :</strong>{" "}
                      {(() => {
                        const fm = focusGoal.mission_config?.last_funnel_metrics as
                          | {
                              traffic?: { visitors?: number } | string;
                              payments?: { paid_orders?: number; revenue_eur?: number } | string;
                              diagnosis?: string;
                            }
                          | null
                          | undefined;
                        const visitors =
                          fm && typeof fm.traffic === "object" && fm.traffic !== null
                            ? (fm.traffic.visitors ?? "—")
                            : "—";
                        const orders =
                          fm && typeof fm.payments === "object" && fm.payments !== null
                            ? (fm.payments.paid_orders ?? 0)
                            : 0;
                        const eur =
                          fm && typeof fm.payments === "object" && fm.payments !== null
                            ? Number(
                                fm.payments.revenue_eur ??
                                  focusGoal.revenue_oracle?.last_observed_eur ??
                                  0
                              )
                            : Number(focusGoal.revenue_oracle?.last_observed_eur ?? 0);
                        return `${visitors} visiteurs → ${orders} ventes → ${eur.toFixed(2)} €`;
                      })()}
                    </span>

                    {(focusGoal.mission_config?.deployments ?? []).map((dep, idx) => (
                      <span key={`${dep.project_name}-${idx}`} className="cluster" style={{ gap: "0.35rem" }}>
                        <span
                          className={`badge ${dep.healthy ? "badge--ok" : "badge--danger"}`}
                          title={`HTTP ${dep.status_code}`}
                        >
                          {dep.healthy ? "OK" : `HTTP ${dep.status_code || "ERR"}`}
                        </span>
                        {isSafeHttpUrl(dep.url) ? (
                          <a
                            href={dep.url}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="mono"
                            style={{ fontSize: "var(--fs-xs)" }}
                          >
                            {dep.project_name}
                          </a>
                        ) : (
                          <span className="mono" style={{ fontSize: "var(--fs-xs)" }}>
                            {dep.project_name}
                          </span>
                        )}
                      </span>
                    ))}

                    {(focusGoal.mission_config?.offers ?? []).map((offer, idx) => (
                      <span key={`${offer.product_id}-${idx}`} className="cluster" style={{ gap: "0.35rem" }}>
                        <span className="badge badge--info">
                          {offer.price_eur.toFixed(2)} € · {offer.provider}
                        </span>
                        {isSafeHttpUrl(offer.checkout_url) ? (
                          <a
                            href={offer.checkout_url}
                            target="_blank"
                            rel="noopener noreferrer"
                            style={{ fontSize: "var(--fs-xs)" }}
                          >
                            {offer.name || "Lien paiement"}
                          </a>
                        ) : (
                          <span style={{ fontSize: "var(--fs-xs)" }}>
                            {offer.name || "Lien paiement"}
                          </span>
                        )}
                      </span>
                    ))}
                  </div>

                  <div className="cluster" style={{ gap: "0.5rem" }}>
                    <span className="mono" style={{ fontSize: "var(--fs-xs)" }}>
                      <strong>Dépensé :</strong>{" "}
                      {(focusGoal.autonomy_scope?.spent_eur ?? 0).toFixed(2)} € /{" "}
                      {(focusGoal.autonomy_scope?.max_spend_eur ?? 0).toFixed(2)} €
                    </span>
                    {spendingPolicyQuery.data && (
                      <button
                        type="button"
                        className={`btn btn--sm ${
                          spendingPolicyQuery.data.frozen ? "" : "btn--danger"
                        }`}
                        onClick={async () => {
                          try {
                            if (spendingPolicyQuery.data.frozen) {
                              await apiClient.unfreezeSpending();
                              toast.ok("Dépenses dégelées.");
                            } else {
                              await apiClient.freezeSpending();
                              toast.info("Dépenses gelées.");
                            }
                            void spendingPolicyQuery.refetch();
                          } catch (err) {
                            toast.error(
                              err instanceof Error ? err.message : "Erreur gel dépenses."
                            );
                          }
                        }}
                      >
                        {spendingPolicyQuery.data.frozen ? "Dégeler dépenses" : "Geler dépenses"}
                      </button>
                    )}
                  </div>
                </div>
              )}

            <div className="goal-stage__split">
              <div className="goal-stage__canvas">
                <GraphCanvas
                  ref={canvasRef}
                  laidOut={laidOut}
                  selectedId={selectedNodeId}
                  onSelect={handleSelectNode}
                  readOnly={isArchivedReadOnly}
                  ariaLabel={
                    focusGoal
                      ? `Carte d'agents de l'objectif ${focusGoal.title}`
                      : "Carte de l'écosystème d'agents Jarvis"
                  }
                />

                {!focusGoal && (
                  <div className="goal-stage__hint">
                    Lance un objectif depuis la conversation avec <code>/goal</code>
                  </div>
                )}

                {steerableGoal && !isArchivedReadOnly && (
                  <div className="goal-stage-dock">
                    <form className="goal-stage-dock__steer" onSubmit={handleSteerSubmit}>
                      <select
                        className="goal-stage-dock__select"
                        aria-label="Choisir l'orchestrateur"
                        title={steerableGoal.title}
                        value={steerableGoal.id}
                        onChange={(e) => setSelectedActiveId(e.target.value)}
                        disabled={actionBusy}
                      >
                        {steerableGoals.map((g) => (
                          <option key={g.id} value={g.id}>
                            {g.title}
                          </option>
                        ))}
                      </select>
                      <input
                        type="text"
                        className="goal-stage-dock__input"
                        placeholder={
                          steerableGoal.status === "waiting_user"
                            ? "Répondre à Jarvis pour débloquer l'objectif…"
                            : "Envoyer une consigne directe à l'orchestrateur…"
                        }
                        value={steerText}
                        onChange={(e) => setSteerText(e.target.value)}
                        disabled={actionBusy}
                      />
                      {steerableGoal.status === "paused_budget" && (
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
                        disabled={
                          actionBusy || (!steerText.trim() && steerableGoal.status !== "paused_budget")
                        }
                      >
                        Envoyer
                      </button>
                    </form>
                  </div>
                )}
              </div>

              <SidePanel
                open={panelOpen}
                tab={panelTab}
                onTabChange={setPanelTab}
                onToggleOpen={togglePanel}
                scene={scene}
                selectedNode={selectedNode}
                focusGoal={focusGoal}
                allGoals={goals}
                liveSubagents={liveSubagents}
                onSelectAndFocus={handleSelectAndFocus}
                heartbeatStatus={heartbeatStatusQuery.data ?? null}
                onLaunchHeartbeat={async (payload) => {
                  setActionBusy(true);
                  try {
                    const created = await apiClient.launchHeartbeatOrchestrator(payload);
                    upsertGoal(created);
                    setArchivedGoalId(null);
                    setSelectedActiveId(created.id);
                    toast.ok("Orchestrateur Heartbeat lancé.");
                  } catch (err) {
                    toast.error(
                      err instanceof Error
                        ? err.message
                        : "Impossible de lancer l'orchestrateur Heartbeat."
                    );
                  } finally {
                    setActionBusy(false);
                  }
                }}
                actionBusy={actionBusy}
                ventureOverview={venturesQuery.data ?? null}
                ceoBusy={ceoBusy}
                onStartCeo={() => runCeoAction(apiClient.startVenturesCeo, "Agent CEO démarré.")}
                onPauseCeo={() => runCeoAction(apiClient.pauseVenturesCeo, "Agent CEO mis en pause.")}
                onTickCeo={() => runCeoAction(apiClient.tickVenturesCeo, "Cycle CEO exécuté.")}
                onUpdateVentureConfig={(patch: Partial<VentureStudioConfigUpdate>) =>
                  runCeoAction(
                    () => apiClient.updateVenturesConfig(patch),
                    "Plafonds Studio enregistrés."
                  )
                }
                onPauseVenture={(id) =>
                  runCeoAction(() => apiClient.pauseVenture(id), "Venture mise en pause.")
                }
                onResumeVenture={(id) =>
                  runCeoAction(() => apiClient.resumeVenture(id), "Venture relancée.")
                }
                onKillVenture={(id) =>
                  runCeoAction(() => apiClient.killVenture(id), "Venture arrêtée.")
                }
                onScaleVenture={(id) =>
                  runCeoAction(() => apiClient.scaleVenture(id), "Venture priorisée pour scaling.")
                }
                onInspectVentureGoal={handleInspectVentureGoal}
              />
            </div>
          </div>
        ) : null}
      </div>

      {/* Tiroir Historique : liste simple ouvrant l'objectif dans la carte principale en lecture seule */}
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
                    Ouvre un objectif terminé pour consulter sa carte et son journal en lecture
                    seule.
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
                    {finishedGoals.map((g) => {
                      const statusMeta = GOAL_STATUS_META[g.status] ?? {
                        label: g.status,
                        cls: "badge",
                      };
                      const totalSubtasks = g.subtasks?.length ?? 0;
                      const completedSubtasks =
                        g.subtasks?.filter((s) => s.status === "completed").length ?? 0;
                      const isOpened = archivedGoalId === g.id;
                      return (
                        <article
                          key={g.id}
                          className="goal-history-item"
                          data-open={isOpened ? "true" : "false"}
                          data-testid={`history-item-${g.id}`}
                        >
                          <div className="goal-history-item__bar">
                            <div className="goal-history-item__info">
                              <div className="goal-history-item__title-row">
                                <span className={statusMeta.cls}>{statusMeta.label}</span>
                                <h3 className="goal-history-item__title">{g.title}</h3>
                              </div>
                              <div className="goal-history-item__meta">
                                <span>
                                  {formatHistoryDate(g.finished_at || g.updated_at || g.created_at)}
                                </span>
                                <span aria-hidden="true">·</span>
                                <span>
                                  {completedSubtasks}/{totalSubtasks} sous-agents
                                </span>
                                <span aria-hidden="true">·</span>
                                <span className="mono">${g.cost_usd.toFixed(4)}</span>
                              </div>
                              {g.final_summary && (
                                <p className="goal-history-item__summary">{g.final_summary}</p>
                              )}
                            </div>

                            <button
                              type="button"
                              className="goal-history-item__dropdown"
                              data-testid={`history-open-${g.id}`}
                              onClick={() => {
                                setArchivedGoalId(g.id);
                                setSelectedNodeId(null);
                                setHistoryOpen(false);
                              }}
                            >
                              <Icon name="maximize" size={13} />
                              <span>Ouvrir</span>
                            </button>
                          </div>
                        </article>
                      );
                    })}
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
