import { useEffect, useMemo, useRef } from "react";
import type { NodeDisplay } from "../../../lib/agentDisplay";
import {
  computeCurrentTasks,
  computeEffectiveGoals,
  computeJournalEvents,
} from "../../../lib/agentJournal";
import type {
  AgentScene,
  HeartbeatOrchestratorStatus,
  SceneNode,
} from "../../../lib/agentScene";
import type {
  GoalRecord,
  TikTokProject,
  SubagentStatusPayload,
  VentureStudioConfigUpdate,
  VentureStudioOverview,
} from "../../../types/generated";
import { Icon } from "../../Icon";
import { AgentDetails } from "./AgentDetails";
import { AgentJournal } from "./AgentJournal";
import type { HeartbeatDomain } from "./HeartbeatLauncher";

export type AgentPanelTab = "details" | "journal";

export interface AgentPanelProps {
  tab: AgentPanelTab;
  onTabChange: (tab: AgentPanelTab) => void;
  onClose: () => void;
  scene: AgentScene;
  display: Record<string, NodeDisplay>;
  selectedNode: SceneNode | null;
  focusGoal: GoalRecord | null;
  allGoals?: GoalRecord[];
  liveSubagents?: Record<string, SubagentStatusPayload>;
  onSelectAndFocus: (nodeId: string | null) => void;
  heartbeatStatus?: HeartbeatOrchestratorStatus | null;
  onLaunchHeartbeat?: (payload: {
    mission: string;
    domain: HeartbeatDomain;
    env: "prod" | "local";
  }) => Promise<void>;
  actionBusy?: boolean;
  tiktokProjects?: TikTokProject[];
  ventureOverview?: VentureStudioOverview | null;
  ceoBusy?: boolean;
  onStartCeo?: () => Promise<void> | void;
  onPauseCeo?: () => Promise<void> | void;
  onTickCeo?: () => Promise<void> | void;
  onUpdateVentureConfig?: (patch: Partial<VentureStudioConfigUpdate>) => Promise<void> | void;
  onPauseVenture?: (ventureId: string) => Promise<void> | void;
  onResumeVenture?: (ventureId: string) => Promise<void> | void;
  onKillVenture?: (ventureId: string) => Promise<void> | void;
  onScaleVenture?: (ventureId: string) => Promise<void> | void;
  onInspectVentureGoal?: (goalId: string) => void;
  spending: { frozen: boolean } | null;
  onToggleSpending: () => void;
}

export function AgentPanel({
  tab,
  onTabChange,
  onClose,
  scene,
  display,
  selectedNode,
  focusGoal,
  allGoals,
  liveSubagents,
  onSelectAndFocus,
  heartbeatStatus,
  onLaunchHeartbeat,
  actionBusy = false,
  tiktokProjects,
  ventureOverview = null,
  ceoBusy = false,
  onStartCeo,
  onPauseCeo,
  onTickCeo,
  onUpdateVentureConfig,
  onPauseVenture,
  onResumeVenture,
  onKillVenture,
  onScaleVenture,
  onInspectVentureGoal,
  spending,
  onToggleSpending,
}: AgentPanelProps) {
  const closeBtnRef = useRef<HTMLButtonElement | null>(null);

  useEffect(() => {
    closeBtnRef.current?.focus();
  }, []);

  const effectiveGoals = useMemo(
    () => computeEffectiveGoals(allGoals, focusGoal),
    [allGoals, focusGoal]
  );

  const currentTasks = useMemo(
    () => computeCurrentTasks(selectedNode, focusGoal, effectiveGoals, liveSubagents),
    [selectedNode, focusGoal, effectiveGoals, liveSubagents]
  );

  const events = useMemo(
    () => computeJournalEvents(selectedNode, focusGoal, effectiveGoals, liveSubagents),
    [selectedNode, focusGoal, effectiveGoals, liveSubagents]
  );

  const connectedNodes = useMemo(() => {
    if (!selectedNode) return [];
    const seen = new Set<string>();
    const list: SceneNode[] = [];
    for (const pid of selectedNode.parentIds) {
      const n = scene.nodesById[pid];
      if (n && !seen.has(n.id)) {
        seen.add(n.id);
        list.push(n);
      }
    }
    for (const n of scene.nodes) {
      if (n.parentIds.includes(selectedNode.id) && !seen.has(n.id)) {
        seen.add(n.id);
        list.push(n);
      }
    }
    return list;
  }, [scene.nodes, scene.nodesById, selectedNode]);

  const activeTab: AgentPanelTab = selectedNode ? tab : "journal";

  return (
    <aside
      className="agent-panel"
      data-testid="goal-side-panel"
      aria-label="Panneau d'inspection et journal"
    >
      <div className="agent-panel__head">
        {selectedNode ? (
          <div className="segmented" role="tablist" aria-label="Onglets du panneau">
            <button
              type="button"
              role="tab"
              className="segmented__item"
              aria-selected={activeTab === "details"}
              onClick={() => onTabChange("details")}
            >
              Détails
            </button>
            <button
              type="button"
              role="tab"
              className="segmented__item"
              aria-selected={activeTab === "journal"}
              onClick={() => onTabChange("journal")}
            >
              Journal {events.length > 0 ? `(${events.length})` : ""}
            </button>
          </div>
        ) : (
          <span className="agent-panel__head-title">
            Journal {events.length > 0 ? `(${events.length})` : ""}
          </span>
        )}

        <button
          ref={closeBtnRef}
          type="button"
          className="icon-btn icon-btn--sm"
          aria-label="Fermer"
          title="Fermer (Échap)"
          onClick={onClose}
        >
          <Icon name="x" size={14} />
        </button>
      </div>

      <div className="agent-panel__body">
        {activeTab === "details" && selectedNode && (
          <AgentDetails
            scene={scene}
            display={display}
            selectedNode={selectedNode}
            focusGoal={focusGoal}
            effectiveGoals={effectiveGoals}
            connectedNodes={connectedNodes}
            onSelectAndFocus={onSelectAndFocus}
            heartbeatStatus={heartbeatStatus}
            onLaunchHeartbeat={onLaunchHeartbeat}
            actionBusy={actionBusy}
            tiktokProjects={tiktokProjects}
            ventureOverview={ventureOverview}
            ceoBusy={ceoBusy}
            onStartCeo={onStartCeo}
            onPauseCeo={onPauseCeo}
            onTickCeo={onTickCeo}
            onUpdateVentureConfig={onUpdateVentureConfig}
            onPauseVenture={onPauseVenture}
            onResumeVenture={onResumeVenture}
            onKillVenture={onKillVenture}
            onScaleVenture={onScaleVenture}
            onInspectVentureGoal={onInspectVentureGoal}
            spending={spending}
            onToggleSpending={onToggleSpending}
          />
        )}

        {activeTab === "journal" && (
          <AgentJournal
            scene={scene}
            selectedNode={selectedNode}
            focusGoal={focusGoal}
            effectiveGoalsCount={effectiveGoals.length}
            currentTasks={currentTasks}
            events={events}
            onSelectAndFocus={onSelectAndFocus}
          />
        )}
      </div>
    </aside>
  );
}
