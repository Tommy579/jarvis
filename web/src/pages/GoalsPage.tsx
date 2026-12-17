import { useEffect, useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { AnimatePresence, motion } from "motion/react";
import { apiClient } from "../api/client";
import { AgentMap, type AgentMapHandle } from "../components/agent-map/AgentMap";
import { FamilyBar } from "../components/agent-map/FamilyBar";
import { MissionDock } from "../components/agent-map/MissionDock";
import { AgentPanel, type AgentPanelTab } from "../components/agent-map/panel/AgentPanel";
import { Icon, type IconName } from "../components/Icon";
import { QueryErrorBanner } from "../components/QueryErrorBanner";
import { Skeleton } from "../components/ui";
import { computeDisplay, summarize, type AgentFamily, type QueryState } from "../lib/agentDisplay";
import { layoutAgents, type AgentLayout } from "../lib/agentLayout";
import {
  MAIN_AGENT_NODE_ID,
  TIKTOK_AGENT_NODE_ID,
  computeAgentScene,
} from "../lib/agentScene";
import { ACTIVE_STATUSES, GOAL_STATUS_META, pickDefaultGoal } from "../lib/missionComposer";
import { useJarvisStore } from "../store/useJarvisStore";
import { toast } from "../store/useToastStore";
import type { GoalRecord, VentureStudioConfigUpdate } from "../types/generated";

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

function queryStateOf(q: { isLoading: boolean; isError: boolean }): QueryState {
  if (q.isError) return "error";
  if (q.isLoading) return "loading";
  return "ready";
}

export function GoalsPage({ onOpenVault }: { onOpenVault?: () => void }) {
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

  const mapRef = useRef<AgentMapHandle | null>(null);
  const stageRef = useRef<HTMLDivElement | null>(null);
  const pendingFrameGoalRef = useRef<string | null>(null);

  const [selectedActiveId, setSelectedActiveId] = useState<string | null>(null);
  const [archivedGoalId, setArchivedGoalId] = useState<string | null>(null);

  // Retour de la connexion TikTok (?oauth=success&provider=tiktok) : ouvrir son panneau.
  const [returnedFromTikTok] = useState(
    () => new URLSearchParams(window.location.search).get("provider") === "tiktok"
  );
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(
    returnedFromTikTok ? TIKTOK_AGENT_NODE_ID : null
  );
  const [panelOpen, setPanelOpen] = useState<boolean>(returnedFromTikTok);

  useEffect(() => {
    if (returnedFromTikTok) {
      window.history.replaceState(null, "", window.location.pathname);
    }
  }, [returnedFromTikTok]);

  const [panelTab, setPanelTab] = useState<AgentPanelTab>("details");
  const [historyOpen, setHistoryOpen] = useState(false);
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

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key === "\\") {
        e.preventDefault();
        setPanelOpen((v) => !v);
        return;
      }
      if (e.key === "Escape" && historyOpen) {
        setHistoryOpen(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [historyOpen]);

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
    return pickDefaultGoal(activeGoals);
  }, [activeGoals, selectedActiveId]);

  const archivedGoal: GoalRecord | null = useMemo(() => {
    if (!archivedGoalId) return null;
    return finishedGoals.find((g) => g.id === archivedGoalId) ?? null;
  }, [archivedGoalId, finishedGoals]);

  const focusGoal = archivedGoal ?? currentGoal;
  const isArchivedReadOnly = Boolean(archivedGoal);

  const sceneInput = useMemo(
    () => ({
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

  const scene = useMemo(() => computeAgentScene(sceneInput), [sceneInput]);

  const display = useMemo(
    () =>
      computeDisplay(scene, {
        ...sceneInput,
        sources: {
          models: queryStateOf(roleModelsQuery),
          mcp: queryStateOf(mcpQuery),
          heartbeat: queryStateOf(heartbeatStatusQuery),
          trading: queryStateOf(tradingStatusQuery),
          tiktok: queryStateOf(tiktokStatusQuery),
          ventures: queryStateOf(venturesQuery),
        },
      }),
    [
      scene,
      sceneInput,
      roleModelsQuery.isLoading,
      roleModelsQuery.isError,
      mcpQuery.isLoading,
      mcpQuery.isError,
      heartbeatStatusQuery.isLoading,
      heartbeatStatusQuery.isError,
      tradingStatusQuery.isLoading,
      tradingStatusQuery.isError,
      tiktokStatusQuery.isLoading,
      tiktokStatusQuery.isError,
      venturesQuery.isLoading,
      venturesQuery.isError,
    ]
  );

  const structureKey = useMemo(
    () =>
      scene.nodes
        .map((n) => `${n.id}:${n.parentIds.join(",")}:${display[n.id]?.name ?? n.label}`)
        .join("|"),
    [scene.nodes, display]
  );

  const layoutCacheRef = useRef<{ key: string; layout: AgentLayout } | null>(null);
  const layout = useMemo(() => {
    if (layoutCacheRef.current && layoutCacheRef.current.key === structureKey) {
      return layoutCacheRef.current.layout;
    }
    const next = layoutAgents(scene, display);
    layoutCacheRef.current = { key: structureKey, layout: next };
    return next;
  }, [structureKey, scene, display]);

  const icons = useMemo(() => {
    const out: Record<string, IconName> = {};
    for (const n of scene.nodes) out[n.id] = n.icon;
    return out;
  }, [scene.nodes]);

  const families = useMemo(() => {
    const present = new Set<AgentFamily>();
    for (const n of scene.nodes) {
      const fam = display[n.id]?.family;
      if (fam && fam !== "jarvis") present.add(fam);
    }
    return Array.from(present);
  }, [scene.nodes, display]);

  const summary = useMemo(
    () =>
      summarize(
        scene,
        display,
        {
          ...sceneInput,
          sources: {
            models: queryStateOf(roleModelsQuery),
            mcp: queryStateOf(mcpQuery),
            heartbeat: queryStateOf(heartbeatStatusQuery),
            trading: queryStateOf(tradingStatusQuery),
            tiktok: queryStateOf(tiktokStatusQuery),
            ventures: queryStateOf(venturesQuery),
          },
        },
        nowMs
      ),
    [scene, display, sceneInput, nowMs]
  );

  const missionIds = useMemo(() => {
    if (!focusGoal) return [];
    const ids = scene.nodes
      .filter(
        (n) =>
          n.goalId === focusGoal.id ||
          n.id === "__orchestrator__" ||
          n.id === "__verifier__"
      )
      .map((n) => n.id);
    if (ids.length > 0 && !ids.includes(MAIN_AGENT_NODE_ID)) {
      ids.unshift(MAIN_AGENT_NODE_ID);
    }
    return ids;
  }, [scene.nodes, focusGoal]);

  // Fermer le panneau et rendre le focus à la carte si l'agent sélectionné disparaît.
  const seenSelectedRef = useRef<string | null>(null);
  useEffect(() => {
    if (!selectedNodeId) {
      seenSelectedRef.current = null;
      return;
    }
    if (scene.nodesById[selectedNodeId]) {
      seenSelectedRef.current = selectedNodeId;
      return;
    }
    if (seenSelectedRef.current === selectedNodeId) {
      seenSelectedRef.current = null;
      setSelectedNodeId(null);
      setPanelOpen(false);
      stageRef.current?.querySelector<HTMLElement>('[data-testid="agent-map"]')?.focus();
    }
  }, [selectedNodeId, scene.nodesById]);

  // Cadrer une mission nouvellement créée une fois qu'elle est dans la scène.
  useEffect(() => {
    const goalId = pendingFrameGoalRef.current;
    if (!goalId) return;
    const ids = scene.nodes.filter((n) => n.goalId === goalId).map((n) => n.id);
    if (ids.length > 0) {
      pendingFrameGoalRef.current = null;
      mapRef.current?.frame(ids);
    }
  }, [scene.nodes]);

  const selectedNode = selectedNodeId ? scene.nodesById[selectedNodeId] ?? null : null;

  const handleSelectNode = (nodeId: string | null) => {
    setSelectedNodeId(nodeId);
    if (nodeId) {
      const nodeGoalId = scene.nodesById[nodeId]?.goalId;
      if (nodeGoalId && !isArchivedReadOnly && activeGoals.some((g) => g.id === nodeGoalId)) {
        setSelectedActiveId(nodeGoalId);
      }
      setPanelTab("details");
      setPanelOpen(true);
    } else {
      setPanelOpen(false);
    }
  };

  const handleSelectAndFocus = (nodeId: string | null) => {
    handleSelectNode(nodeId);
    if (nodeId) {
      mapRef.current?.focusNode(nodeId);
    }
  };

  const handleClosePanel = () => {
    const prevId = selectedNodeId;
    setSelectedNodeId(null);
    setPanelOpen(false);
    window.setTimeout(() => {
      if (prevId) {
        const btn = stageRef.current?.querySelector<HTMLElement>(
          `[data-testid="dag-node-${CSS.escape(prevId)}"]`
        );
        if (btn) {
          btn.focus();
          return;
        }
      }
      stageRef.current?.querySelector<HTMLElement>('[data-testid="agent-map"]')?.focus();
    }, 0);
  };

  const handlePickFamily = (family: AgentFamily) => {
    const ids = scene.nodes
      .filter((n) => display[n.id]?.family === family)
      .map((n) => n.id);
    if (ids.length > 0) {
      mapRef.current?.frame(ids);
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
    setPanelOpen(true);
  }

  async function handleCreateGoal(text: string) {
    setActionBusy(true);
    try {
      const created = await apiClient.createGoal({
        goal: text,
        notify_on_finish: true,
      });
      upsertGoal(created);
      setArchivedGoalId(null);
      setSelectedActiveId(created.id);
      pendingFrameGoalRef.current = created.id;
      toast.ok("Mission confiée à Jarvis.");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Impossible de créer la mission.");
      throw err;
    } finally {
      setActionBusy(false);
    }
  }

  async function handleSteerGoal(goalId: string, text: string, extraBudgetUsd: number | null) {
    setActionBusy(true);
    try {
      const updated = await apiClient.steerGoal(goalId, {
        message: text || "Continue avec la rallonge budgétaire.",
        resume: true,
        extra_budget_usd: extraBudgetUsd,
      });
      upsertGoal(updated);
      toast.ok("Consigne transmise à l'orchestrateur.");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Erreur d'envoi.");
      throw err;
    } finally {
      setActionBusy(false);
    }
  }

  async function handlePauseGoal(goalId: string) {
    setActionBusy(true);
    try {
      const updated = await apiClient.pauseGoal(goalId);
      upsertGoal(updated);
      toast.info("Objectif mis en pause.");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Erreur lors de la mise en pause.");
    } finally {
      setActionBusy(false);
    }
  }

  async function handleResumeGoal(goalId: string) {
    setActionBusy(true);
    try {
      const updated = await apiClient.resumeGoal(goalId);
      upsertGoal(updated);
      toast.ok("Objectif relancé.");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Erreur lors de la reprise.");
    } finally {
      setActionBusy(false);
    }
  }

  async function handleCancelGoal(goalId: string) {
    setActionBusy(true);
    try {
      const updated = await apiClient.cancelGoal(goalId);
      upsertGoal(updated);
      void goalsQuery.refetch();
      toast.info("Objectif arrêté et archivé dans l'historique.");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Erreur lors de l'arrêt.");
    } finally {
      setActionBusy(false);
    }
  }

  async function handleRefreshGoal(goalId: string) {
    try {
      const full = await apiClient.getGoal(goalId);
      upsertGoal(full);
    } catch {
      // ignore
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

  async function handleToggleSpending() {
    const policy = spendingPolicyQuery.data;
    if (!policy) return;
    try {
      if (policy.frozen) {
        await apiClient.unfreezeSpending();
        toast.ok("Dépenses dégelées.");
      } else {
        await apiClient.freezeSpending();
        toast.info("Dépenses gelées.");
      }
      void spendingPolicyQuery.refetch();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Erreur gel dépenses.");
    }
  }

  const insets = useMemo(
    () => ({
      top: 120,
      right: panelOpen ? 360 : 24,
      bottom: 120,
      left: 24,
    }),
    [panelOpen]
  );

  const hasScene = scene.nodes.length > 0;
  const stageTestId = focusGoal ? "active-goal-stage" : "empty-goal-stage";

  return (
    <section className="page goals-page">
      <div className="agents-stage" ref={stageRef} data-testid={stageTestId}>
        {goalsQuery.isLoading && !goalsQuery.data && !hasScene ? (
          <div style={{ padding: "var(--sp-4)" }}>
            <Skeleton lines={5} />
          </div>
        ) : (
          <AgentMap
            ref={mapRef}
            layout={layout}
            display={display}
            icons={icons}
            selectedId={selectedNodeId}
            onSelect={handleSelectNode}
            missionIds={missionIds}
            insets={insets}
            live={wsConnected}
            ariaLabel={
              focusGoal
                ? `Carte d'agents de l'objectif ${focusGoal.title}`
                : "Carte de l'écosystème d'agents Jarvis"
            }
          />
        )}

        <header className="agents-top">
          <div className="agents-top__row">
            <div className="agents-top__heading">
              <h1 className="agents-top__title">Agents</h1>
              <p className="agents-top__summary">{summary}</p>
            </div>

            <div className="agents-top__actions">
              <button
                type="button"
                className="btn btn--sm"
                onClick={() => {
                  setSelectedNodeId(null);
                  setPanelTab("journal");
                  setPanelOpen(true);
                }}
              >
                <Icon name="layers" size={14} />
                Journal
              </button>
              <button
                type="button"
                className="btn btn--sm"
                data-testid="goal-history-button"
                aria-expanded={historyOpen}
                aria-controls="goal-history-drawer"
                onClick={() => setHistoryOpen(true)}
              >
                <Icon name="list" size={14} />
                Historique{finishedGoals.length > 0 ? ` (${finishedGoals.length})` : ""}
              </button>
            </div>
          </div>

          <FamilyBar families={families} onPick={handlePickFamily} />

          <div className="agents-banners">
            {goalsQuery.isError && (
              <div data-testid="goals-error-banner">
                <QueryErrorBanner
                  query={goalsQuery}
                  fallback="Impossible de charger les objectifs."
                />
              </div>
            )}

            {isArchivedReadOnly && archivedGoal && (
              <div className="goal-archive-banner" data-testid="archive-readonly-banner">
                <span>
                  Archive en lecture seule : <strong>{archivedGoal.title}</strong>
                </span>
                <button
                  type="button"
                  className="btn btn--sm"
                  onClick={() => {
                    setArchivedGoalId(null);
                    setSelectedNodeId(null);
                  }}
                >
                  Revenir au direct
                </button>
              </div>
            )}
          </div>
        </header>

        <MissionDock
          goal={focusGoal}
          goals={isArchivedReadOnly ? [] : activeGoals}
          readOnly={isArchivedReadOnly}
          busy={actionBusy}
          onSelectGoal={(id) => {
            setSelectedActiveId(id);
            pendingFrameGoalRef.current = id;
          }}
          onCreate={handleCreateGoal}
          onSteer={handleSteerGoal}
          onPause={handlePauseGoal}
          onResume={handleResumeGoal}
          onCancel={handleCancelGoal}
          onRefresh={handleRefreshGoal}
          onEmergencyStop={handleEmergencyStop}
          onOpenVault={() => onOpenVault?.()}
        />

        {panelOpen && (
          <AgentPanel
            tab={panelTab}
            onTabChange={setPanelTab}
            onClose={handleClosePanel}
            scene={scene}
            display={display}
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
            spending={spendingPolicyQuery.data ? { frozen: spendingPolicyQuery.data.frozen } : null}
            onToggleSpending={handleToggleSpending}
          />
        )}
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
