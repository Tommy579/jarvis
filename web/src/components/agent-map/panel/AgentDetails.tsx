import { useEffect, useRef, useState } from "react";
import type { NodeDisplay } from "../../../lib/agentDisplay";
import {
  CEO_ORCHESTRATOR_NODE_ID,
  CEO_PORTFOLIO_NODE_ID,
  HEARTBEAT_ORCHESTRATOR_NODE_ID,
  TIKTOK_AGENT_NODE_ID,
  tiktokProjectNodeId,
  type AgentScene,
  type HeartbeatOrchestratorStatus,
  type SceneNode,
} from "../../../lib/agentScene";
import { formatModelLabel } from "../../../lib/modelLabels";
import type {
  GoalRecord,
  TikTokProject,
  VentureStudioConfigUpdate,
  VentureStudioOverview,
} from "../../../types/generated";
import { Icon } from "../../Icon";
import {
  CeoSidePanelSection,
  VentureDetailSidePanelSection,
} from "../../VentureStudioPanel";
import { HeartbeatLauncher, type HeartbeatDomain } from "./HeartbeatLauncher";
import { MissionMoney, hasMissionMoney } from "./MissionMoney";
import { TikTokProjectPanel } from "./TikTokProjectPanel";
import { TikTokStudioPanel } from "./TikTokStudioPanel";

const THINKING_MODE_LABELS: Record<string, string> = {
  auto: "Auto",
  off: "Off",
  low: "Léger",
  medium: "Moyen",
  high: "Profond",
};

function ExpandableText({
  text,
  className,
  resetKey,
  testId,
}: {
  text: string;
  className: string;
  resetKey: string;
  testId?: string;
}) {
  const [expanded, setExpanded] = useState(false);
  const [overflows, setOverflows] = useState(false);
  const ref = useRef<HTMLParagraphElement | null>(null);

  useEffect(() => {
    setExpanded(false);
  }, [resetKey, text]);

  const heuristicLong = text.split(/\r?\n/).length > 5 || text.length > 260;

  useEffect(() => {
    const el = ref.current;
    if (!el || expanded) return;
    setOverflows(el.scrollHeight > el.clientHeight + 1);
  }, [text, expanded]);

  const isLong = heuristicLong || overflows;

  return (
    <div className="agent-panel__expandable">
      <p
        ref={ref}
        data-testid={testId}
        className={`${className}${!expanded && isLong ? " agent-panel__text--clamped" : ""}`}
      >
        {text}
      </p>
      {isLong && (
        <button
          type="button"
          className="agent-panel__more-btn"
          aria-expanded={expanded}
          onClick={() => setExpanded((v) => !v)}
        >
          {expanded ? "Voir moins" : "Voir plus"}
        </button>
      )}
    </div>
  );
}

export interface AgentDetailsProps {
  scene: AgentScene;
  display: Record<string, NodeDisplay>;
  selectedNode: SceneNode;
  focusGoal: GoalRecord | null;
  effectiveGoals: GoalRecord[];
  connectedNodes: SceneNode[];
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

export function AgentDetails({
  display,
  selectedNode,
  focusGoal,
  effectiveGoals,
  connectedNodes,
  onSelectAndFocus,
  heartbeatStatus,
  onLaunchHeartbeat,
  actionBusy = false,
  tiktokProjects = [],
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
}: AgentDetailsProps) {
  const nodeDisplay = display[selectedNode.id];
  const title = nodeDisplay?.fullName ?? selectedNode.label;
  const statusText = nodeDisplay?.stateText ?? selectedNode.detail.statusLabel;
  const stateKey = nodeDisplay?.state ?? selectedNode.status;
  const roleSentence = nodeDisplay?.role ?? selectedNode.detail.roleLabel;

  const isHocsNode = selectedNode.kind === "verifier" || selectedNode.id === "agent:hocs";
  const criteria = selectedNode.detail.criteria ?? [];
  const verifiedCount = criteria.filter((c) => c.verified).length;

  const hasNowContent =
    Boolean(selectedNode.detail.reason) ||
    Boolean(
      selectedNode.detail.instructions &&
        selectedNode.detail.instructions !== selectedNode.detail.reason
    ) ||
    Boolean(selectedNode.detail.result) ||
    Boolean(selectedNode.detail.error) ||
    Boolean(selectedNode.detail.activeTasks?.length) ||
    isHocsNode ||
    criteria.length > 0;

  const hasTechnicalDetails =
    Boolean(selectedNode.detail.model) ||
    Boolean(selectedNode.detail.escalatedFrom) ||
    Boolean(selectedNode.detail.lastTool) ||
    selectedNode.detail.stats.length > 0 ||
    Boolean(selectedNode.detail.allowedModels?.length) ||
    Boolean(selectedNode.detail.runs?.length);

  const showMissionMoney =
    selectedNode.kind === "orchestrator" &&
    selectedNode.id !== HEARTBEAT_ORCHESTRATOR_NODE_ID &&
    selectedNode.id !== CEO_ORCHESTRATOR_NODE_ID &&
    focusGoal !== null &&
    hasMissionMoney(focusGoal);

  const tiktokProject = tiktokProjects.find((p) => p.id === selectedNode.projectId);

  const targetVenture =
    selectedNode.ventureId && ventureOverview
      ? ventureOverview.ventures.find((v) => v.id === selectedNode.ventureId) ?? null
      : null;
  const linkedVentureGoal =
    targetVenture?.goal_id
      ? effectiveGoals.find((g) => g.id === targetVenture.goal_id) ?? null
      : null;

  return (
    <div className="agent-panel__details" data-testid="goal-node-inspector">
      {/* 1. Nom et statut */}
      <header className="agent-panel__head-block">
        <div className="agent-panel__title-row">
          <h3 className="agent-panel__title">{title}</h3>
          <span className="agent-panel__state" data-state={stateKey}>
            {statusText}
          </span>
        </div>
        {/* 2. Phrase de rôle */}
        {roleSentence && <p className="agent-panel__role">{roleSentence}</p>}
      </header>

      {/* 3. Action principale (si applicable) */}
      {selectedNode.id === TIKTOK_AGENT_NODE_ID && (
        <TikTokStudioPanel
          projects={tiktokProjects}
          onSelect={(projectId) => onSelectAndFocus(tiktokProjectNodeId(projectId))}
        />
      )}
      {tiktokProject && <TikTokProjectPanel key={tiktokProject.id} project={tiktokProject} />}

      {selectedNode.id === HEARTBEAT_ORCHESTRATOR_NODE_ID && onLaunchHeartbeat && (
        <HeartbeatLauncher
          heartbeatStatus={heartbeatStatus}
          actionBusy={actionBusy}
          onLaunchHeartbeat={onLaunchHeartbeat}
        />
      )}

      {(selectedNode.id === CEO_ORCHESTRATOR_NODE_ID ||
        selectedNode.id === CEO_PORTFOLIO_NODE_ID) &&
        ventureOverview &&
        onStartCeo &&
        onPauseCeo &&
        onTickCeo &&
        onUpdateVentureConfig &&
        onPauseVenture &&
        onResumeVenture &&
        onKillVenture &&
        onScaleVenture &&
        onInspectVentureGoal && (
          <CeoSidePanelSection
            overview={ventureOverview}
            busy={ceoBusy}
            onStartCeo={onStartCeo}
            onPauseCeo={onPauseCeo}
            onTickCeo={onTickCeo}
            onUpdateConfig={onUpdateVentureConfig}
            onPauseVenture={onPauseVenture}
            onResumeVenture={onResumeVenture}
            onKillVenture={onKillVenture}
            onScaleVenture={onScaleVenture}
            onInspectGoal={onInspectVentureGoal}
          />
        )}

      {targetVenture &&
        onPauseVenture &&
        onResumeVenture &&
        onKillVenture &&
        onScaleVenture &&
        onInspectVentureGoal && (
          <VentureDetailSidePanelSection
            venture={targetVenture}
            linkedGoal={linkedVentureGoal}
            busy={ceoBusy}
            onPauseVenture={onPauseVenture}
            onResumeVenture={onResumeVenture}
            onKillVenture={onKillVenture}
            onScaleVenture={onScaleVenture}
            onInspectGoal={onInspectVentureGoal}
          />
        )}

      {showMissionMoney && focusGoal && (
        <MissionMoney
          goal={focusGoal}
          spending={spending}
          onToggleSpending={onToggleSpending}
        />
      )}

      {/* 4. En ce moment */}
      {hasNowContent && (
        <section className="agent-panel__section" aria-label="En ce moment">
          <h4 className="agent-panel__label">En ce moment</h4>

          {selectedNode.detail.reason && (
            <ExpandableText
              text={selectedNode.detail.reason}
              className="agent-panel__text"
              resetKey={selectedNode.id}
              testId="agent-detail-reason"
            />
          )}

          {selectedNode.detail.instructions &&
            selectedNode.detail.instructions !== selectedNode.detail.reason && (
              <div className="agent-panel__subblock">
                <span className="agent-panel__sublabel">Consigne</span>
                <ExpandableText
                  text={selectedNode.detail.instructions}
                  className="agent-panel__text"
                  resetKey={`${selectedNode.id}:instructions`}
                  testId="agent-detail-instructions"
                />
              </div>
            )}

          {selectedNode.detail.activeTasks && selectedNode.detail.activeTasks.length > 0 && (
            <div className="agent-panel__subblock" data-testid="agent-active-tasks">
              <span className="agent-panel__sublabel">
                {selectedNode.detail.activeTasks.length > 1
                  ? `Tâches en cours (${selectedNode.detail.activeTasks.length})`
                  : "Tâche en cours"}
              </span>
              <ul className="agent-journal__current-list">
                {selectedNode.detail.activeTasks.map((task) => (
                  <li key={task.id} className="agent-journal__current-item">
                    <div className="agent-journal__current-item-head">
                      <span className="agent-journal__current-title">{task.title}</span>
                    </div>
                    {task.lastTool && (
                      <span className="agent-journal__current-tool mono">
                        Outil : {task.lastTool}
                      </span>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          )}

          {(isHocsNode || criteria.length > 0) && (
            <div className="agent-panel__subblock" data-testid="hocs-criteria-list">
              <span className="agent-panel__sublabel">
                Critères de validation
                {criteria.length > 0 ? ` (${verifiedCount}/${criteria.length})` : ""}
              </span>
              {criteria.length > 0 ? (
                <ul className="agent-panel__criteria">
                  {criteria.map((c) => (
                    <li key={c.label} data-verified={c.verified ? "true" : "false"}>
                      <span className="agent-panel__criterion-main">
                        <Icon name={c.verified ? "check" : "x"} size={12} />
                        <span>{c.label}</span>
                      </span>
                      <span
                        className={`badge ${c.verified ? "badge--ok" : ""}`}
                      >
                        {c.verified ? "Validé" : "Non validé"}
                      </span>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="agent-panel__muted">Aucun critère déclaré pour cet objectif.</p>
              )}
            </div>
          )}

          {selectedNode.detail.result && (
            <div className="agent-panel__subblock">
              <span className="agent-panel__sublabel">Résultat</span>
              <p className="agent-panel__text">{selectedNode.detail.result}</p>
            </div>
          )}

          {selectedNode.detail.error && (
            <div className="agent-panel__subblock">
              <span className="agent-panel__sublabel">Erreur</span>
              <p className="agent-panel__error">{selectedNode.detail.error}</p>
            </div>
          )}
        </section>
      )}

      {/* 5. Relié à */}
      {connectedNodes.length > 0 && (
        <section className="agent-panel__section" aria-label="Relié à">
          <h4 className="agent-panel__label">Relié à</h4>
          <div className="agent-panel__chips">
            {connectedNodes.map((n) => (
              <button
                key={n.id}
                type="button"
                className="agent-panel__chip"
                onClick={() => onSelectAndFocus(n.id)}
              >
                <Icon name={n.icon} size={12} />
                {display[n.id]?.name ?? n.label}
              </button>
            ))}
          </div>
        </section>
      )}

      {/* 6. Détails techniques (replié par défaut) */}
      {hasTechnicalDetails && (
        <details className="agent-panel__tech">
          <summary className="agent-panel__tech-summary">Détails techniques</summary>
          <div className="agent-panel__tech-body">
            {(selectedNode.detail.model ||
              selectedNode.detail.escalatedFrom ||
              selectedNode.detail.lastTool) && (
              <div className="agent-panel__chips">
                {selectedNode.detail.model && (
                  <span className="tag" title={selectedNode.detail.model}>
                    {formatModelLabel(selectedNode.detail.model)}
                  </span>
                )}
                {selectedNode.detail.model && selectedNode.detail.thinkingMode && (
                  <span
                    className="tag"
                    data-testid="agent-detail-thinking"
                    title={`Taux de raisonnement : ${
                      THINKING_MODE_LABELS[selectedNode.detail.thinkingMode] ??
                      selectedNode.detail.thinkingMode
                    }`}
                  >
                    Raisonnement ·{" "}
                    {THINKING_MODE_LABELS[selectedNode.detail.thinkingMode] ??
                      selectedNode.detail.thinkingMode}
                  </span>
                )}
                {selectedNode.detail.escalatedFrom && (
                  <span className="badge badge--warn">
                    Escalade depuis {formatModelLabel(selectedNode.detail.escalatedFrom)}
                  </span>
                )}
                {selectedNode.detail.lastTool && (
                  <span className="tag mono">{selectedNode.detail.lastTool}</span>
                )}
              </div>
            )}

            {selectedNode.detail.stats.length > 0 && (
              <div className="agent-panel__stats">
                {selectedNode.detail.stats.map((st) => (
                  <div key={st.label} className="agent-panel__stat">
                    <span>{st.label}</span>
                    <strong>{st.value}</strong>
                  </div>
                ))}
              </div>
            )}

            {selectedNode.detail.allowedModels &&
              selectedNode.detail.allowedModels.length > 0 && (
                <div className="agent-panel__subblock">
                  <span className="agent-panel__sublabel">Modèles autorisés</span>
                  <div className="agent-panel__chips">
                    {selectedNode.detail.allowedModels.map((m) => (
                      <span key={m} className="tag" title={m}>
                        {formatModelLabel(m)}
                      </span>
                    ))}
                  </div>
                </div>
              )}

            {selectedNode.detail.runs && selectedNode.detail.runs.length > 0 && (
              <div className="agent-panel__subblock">
                <span className="agent-panel__sublabel">
                  Tentatives ({selectedNode.detail.runs.length})
                </span>
                <ul className="agent-panel__runs">
                  {selectedNode.detail.runs.map((run) => (
                    <li key={run.id} className="agent-panel__run">
                      <div className="agent-panel__run-top">
                        <span>{formatModelLabel(run.model)}</span>
                        <span className="mono">
                          {run.status} · ${run.cost_usd.toFixed(4)}
                        </span>
                      </div>
                      {run.last_tool && (
                        <span className="agent-panel__run-tool mono">{run.last_tool}</span>
                      )}
                      {run.error && <span className="agent-panel__run-err">{run.error}</span>}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        </details>
      )}
    </div>
  );
}
