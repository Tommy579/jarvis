import type { IconName } from "../components/Icon";
import type {
  GoalEventRecord,
  GoalRecord,
  SubagentRunRecord,
  SubagentStatusPayload,
  SubtaskRecord,
} from "../types/generated";

export const ORCHESTRATOR_NODE_ID = "__orchestrator__";
export const VERIFIER_NODE_ID = "__verifier__";

export type AgentVisualStatus =
  | "pending"
  | "running"
  | "stalled"
  | "retrying"
  | "completed"
  | "failed"
  | "skipped";

export type EdgeSignalState = "idle" | "active" | "completed" | "warning" | "failed";

export interface AgentRoleMeta {
  key: string;
  label: string;
  icon: IconName;
}

export interface TopologyOrchestratorNode {
  id: typeof ORCHESTRATOR_NODE_ID;
  model: string;
  visualStatus: AgentVisualStatus;
  currentPhase: string;
  activeWorkersCount: number;
  completedSubtasksCount: number;
  totalSubtasksCount: number;
  eventsCount: number;
}

export interface TopologySubtaskNode {
  id: string;
  subtask: SubtaskRecord;
  waveIndex: number;
  roleMeta: AgentRoleMeta;
  visualStatus: AgentVisualStatus;
  effectiveModel: string;
  escalatedFrom: string | null;
  iterations: number;
  maxIterations: number;
  lastTool: string;
  costUsd: number;
  tokensTotal: number;
  dependsOnIds: string[];
  dependentIds: string[];
  liveRun: SubagentStatusPayload | null;
  latestRun: SubagentRunRecord | null;
}

export interface TopologyWave {
  index: number;
  label: string;
  isParallel: boolean;
  nodes: TopologySubtaskNode[];
}

export interface TopologyVerifierNode {
  id: typeof VERIFIER_NODE_ID;
  visualStatus: AgentVisualStatus;
  verifiedCount: number;
  totalCriteriaCount: number;
  summary: string;
}

export interface TopologyEdge {
  id: string;
  fromId: string;
  toId: string;
  state: EdgeSignalState;
}

export interface GoalTopology {
  orchestrator: TopologyOrchestratorNode;
  waves: TopologyWave[];
  nodesById: Record<string, TopologySubtaskNode>;
  verifier: TopologyVerifierNode;
  edges: TopologyEdge[];
  activeWorkersCount: number;
}

const ROLE_META_MAP: Record<string, AgentRoleMeta> = {
  orchestrator: { key: "orchestrator", label: "Orchestrateur", icon: "cpu" },
  research: { key: "research", label: "Recherche", icon: "search" },
  coder: { key: "coder", label: "Codeur", icon: "code" },
  browser: { key: "browser", label: "Navigateur", icon: "globe" },
  writer: { key: "writer", label: "Rédacteur", icon: "edit" },
  verifier: { key: "verifier", label: "Vérificateur", icon: "shield" },
  hocs: { key: "hocs", label: "HOCS", icon: "shield" },
  system: { key: "system", label: "Système", icon: "sliders" },
  cli_agent: { key: "cli_agent", label: "Agent CLI", icon: "terminal" },
  general: { key: "general", label: "Généraliste", icon: "zap" },
};

export function getAgentRoleMeta(roleProfile: string | null | undefined): AgentRoleMeta {
  const normalized = (roleProfile || "general").trim().toLowerCase();
  return (
    ROLE_META_MAP[normalized] ?? {
      key: normalized || "general",
      label: normalized ? normalized[0].toUpperCase() + normalized.slice(1) : "Généraliste",
      icon: "zap",
    }
  );
}

export const SUBTASK_STATUS_META: Record<
  AgentVisualStatus,
  { label: string; badgeClass: string }
> = {
  pending: { label: "En attente", badgeClass: "badge" },
  running: { label: "Actif", badgeClass: "badge badge--info" },
  stalled: { label: "Watchdog", badgeClass: "badge badge--warn" },
  retrying: { label: "Relance", badgeClass: "badge badge--warn" },
  completed: { label: "Validé", badgeClass: "badge badge--ok" },
  failed: { label: "Échec", badgeClass: "badge badge--danger" },
  skipped: { label: "Ignoré", badgeClass: "badge" },
};

export const EVENT_KIND_LABELS: Record<GoalEventRecord["kind"], string> = {
  plan: "Plan",
  spawn: "Délégation",
  watchdog: "Watchdog",
  steer: "Consigne",
  switch_model: "Escalade modèle",
  split: "Découpage",
  verify: "Audit",
  pause: "Pause",
  resume: "Reprise",
  sleep: "Veille",
  wake: "Réveil",
  pivot: "Pivot",
  revenue_check: "Oracle financier",
  secret_request: "Secret requis",
  complete: "Succès",
  error: "Erreur",
};

const TERMINAL_GOAL_STATUSES = new Set<GoalRecord["status"]>([
  "completed",
  "failed",
  "cancelled",
]);

function normalizeSubtaskStatus(raw: string | undefined): AgentVisualStatus {
  if (
    raw === "pending" ||
    raw === "running" ||
    raw === "stalled" ||
    raw === "retrying" ||
    raw === "completed" ||
    raw === "failed" ||
    raw === "skipped"
  ) {
    return raw;
  }
  if (raw === "blocked") {
    return "failed";
  }
  return "pending";
}

export function resolveLiveSubagent(
  subtask: SubtaskRecord,
  liveSubagents: Record<string, SubagentStatusPayload>,
  goalStatus?: GoalRecord["status"]
): SubagentStatusPayload | null {
  if (goalStatus && TERMINAL_GOAL_STATUSES.has(goalStatus)) {
    return null;
  }
  const candidates = Object.values(liveSubagents).filter(
    (run) => run.goal_id === subtask.goal_id && run.subtask_id === subtask.id
  );
  if (candidates.length === 0) return null;
  const active = candidates.find(
    (run) => run.status === "running" || run.status === "retrying" || run.status === "stalled"
  );
  return active ?? candidates[candidates.length - 1] ?? null;
}

export function detectModelEscalation(
  subtask: SubtaskRecord,
  liveRun: SubagentStatusPayload | null
): string | null {
  const modelsSeen: string[] = [];
  for (const run of subtask.runs) {
    if (run.model && modelsSeen[modelsSeen.length - 1] !== run.model) {
      modelsSeen.push(run.model);
    }
  }
  const current = liveRun?.model || subtask.assigned_model;
  if (current && modelsSeen.length > 0 && modelsSeen[modelsSeen.length - 1] !== current) {
    modelsSeen.push(current);
  }
  if (modelsSeen.length >= 2) {
    return modelsSeen[0];
  }
  return null;
}

function deriveOrchestratorStatus(goal: GoalRecord): AgentVisualStatus {
  switch (goal.status) {
    case "planning":
    case "running":
    case "verifying":
      return "running";
    case "waiting_user":
    case "waiting_approval":
    case "paused_budget":
      return "stalled";
    case "completed":
      return "completed";
    case "failed":
      return "failed";
    case "cancelled":
      return "skipped";
    case "paused":
    default:
      return "pending";
  }
}

function deriveVerifierStatus(goal: GoalRecord, subtasks: SubtaskRecord[]): AgentVisualStatus {
  if (goal.status === "completed") return "completed";
  if (goal.status === "verifying") return "running";
  if (goal.status === "cancelled") return "skipped";
  if (goal.status === "failed") {
    const allSubsDone =
      subtasks.length > 0 &&
      subtasks.every((s) => s.status === "completed" || s.status === "skipped");
    return allSubsDone ? "failed" : "pending";
  }
  return "pending";
}

function deriveIncomingEdgeState(targetStatus: AgentVisualStatus): EdgeSignalState {
  switch (targetStatus) {
    case "running":
      return "active";
    case "stalled":
    case "retrying":
      return "warning";
    case "failed":
      return "failed";
    case "completed":
      return "completed";
    case "pending":
    case "skipped":
    default:
      return "idle";
  }
}

export function computeGoalTopology(
  goal: GoalRecord,
  liveSubagents: Record<string, SubagentStatusPayload> = {}
): GoalTopology {
  const subtasks = goal.subtasks ?? [];
  const validIds = new Set(subtasks.map((s) => s.id));
  const subById = new Map(subtasks.map((s) => [s.id, s]));

  // Calcul de la profondeur topologique avec garde anti-cycle
  const depthMemo = new Map<string, number>();
  const visiting = new Set<string>();

  function getDepth(id: string): number {
    const cached = depthMemo.get(id);
    if (cached !== undefined) return cached;
    if (visiting.has(id)) return 0;

    visiting.add(id);
    const sub = subById.get(id);
    let maxParentDepth = -1;
    if (sub) {
      for (const depId of sub.depends_on) {
        if (depId !== id && validIds.has(depId)) {
          maxParentDepth = Math.max(maxParentDepth, getDepth(depId));
        }
      }
    }
    visiting.delete(id);

    const depth = maxParentDepth + 1;
    depthMemo.set(id, depth);
    return depth;
  }

  const dependentsMap = new Map<string, string[]>();
  for (const sub of subtasks) {
    dependentsMap.set(sub.id, []);
  }
  for (const sub of subtasks) {
    for (const depId of sub.depends_on) {
      if (depId !== sub.id && validIds.has(depId)) {
        dependentsMap.get(depId)?.push(sub.id);
      }
    }
  }

  const nodesById: Record<string, TopologySubtaskNode> = {};
  const waveBuckets = new Map<number, TopologySubtaskNode[]>();

  for (const sub of subtasks) {
    const rawWave = getDepth(sub.id);
    const liveRun = resolveLiveSubagent(sub, liveSubagents, goal.status);
    const latestRun = sub.runs.length > 0 ? sub.runs[sub.runs.length - 1] : null;

    let visualStatus: AgentVisualStatus = normalizeSubtaskStatus(sub.status);
    if (
      !TERMINAL_GOAL_STATUSES.has(goal.status) &&
      liveRun &&
      (liveRun.status === "running" ||
        liveRun.status === "retrying" ||
        liveRun.status === "stalled") &&
      visualStatus !== "completed" &&
      visualStatus !== "failed"
    ) {
      visualStatus = normalizeSubtaskStatus(liveRun.status);
    }

    const runsCost = sub.runs.reduce((acc, r) => acc + (r.cost_usd || 0), 0);
    const costUsd = liveRun ? Math.max(runsCost, liveRun.cost_usd || 0) : runsCost;
    const tokensTotal = sub.runs.reduce(
      (acc, r) => acc + (r.tokens_in || 0) + (r.tokens_out || 0),
      0
    );
    const dependsOnIds = sub.depends_on.filter((depId) => depId !== sub.id && validIds.has(depId));

    const node: TopologySubtaskNode = {
      id: sub.id,
      subtask: sub,
      waveIndex: rawWave,
      roleMeta: getAgentRoleMeta(liveRun?.role_profile || sub.role_profile),
      visualStatus,
      effectiveModel: liveRun?.model || sub.assigned_model || "auto",
      escalatedFrom: detectModelEscalation(sub, liveRun),
      iterations: liveRun?.iterations ?? latestRun?.iterations ?? 0,
      maxIterations: liveRun?.max_iterations ?? latestRun?.max_iterations ?? 0,
      lastTool: liveRun?.last_tool || latestRun?.last_tool || "",
      costUsd,
      tokensTotal,
      dependsOnIds,
      dependentIds: dependentsMap.get(sub.id) ?? [],
      liveRun,
      latestRun,
    };

    nodesById[sub.id] = node;
    const bucket = waveBuckets.get(rawWave) ?? [];
    bucket.push(node);
    waveBuckets.set(rawWave, bucket);
  }

  const sortedWaveKeys = Array.from(waveBuckets.keys()).sort((a, b) => a - b);
  const waves: TopologyWave[] = sortedWaveKeys.map((waveKey, idx) => {
    const nodes = waveBuckets.get(waveKey) ?? [];
    for (const n of nodes) {
      n.waveIndex = idx;
    }
    return {
      index: idx,
      label: `Vague ${idx + 1}`,
      isParallel: nodes.length > 1,
      nodes,
    };
  });

  const allNodes = Object.values(nodesById);
  const activeSubtaskWorkers = allNodes.filter(
    (n) => n.visualStatus === "running" || n.visualStatus === "retrying"
  ).length;
  const rawLiveWorkers = TERMINAL_GOAL_STATUSES.has(goal.status)
    ? 0
    : Object.values(liveSubagents).filter(
        (r) => r.goal_id === goal.id && r.status === "running"
      ).length;
  const activeWorkersCount = Math.max(activeSubtaskWorkers, rawLiveWorkers);
  const completedSubtasksCount = allNodes.filter((n) => n.visualStatus === "completed").length;

  const orchestrator: TopologyOrchestratorNode = {
    id: ORCHESTRATOR_NODE_ID,
    model: goal.orchestrator_model,
    visualStatus: deriveOrchestratorStatus(goal),
    currentPhase: goal.current_phase || "Supervision autonome",
    activeWorkersCount,
    completedSubtasksCount,
    totalSubtasksCount: subtasks.length,
    eventsCount: goal.events.length,
  };

  const verifier: TopologyVerifierNode = {
    id: VERIFIER_NODE_ID,
    visualStatus: deriveVerifierStatus(goal, subtasks),
    verifiedCount: goal.verified_criteria.length,
    totalCriteriaCount: goal.success_criteria.length,
    summary: goal.final_summary,
  };

  const edges: TopologyEdge[] = [];
  if (allNodes.length === 0) {
    let directState: EdgeSignalState = "idle";
    if (goal.status === "planning" || goal.status === "running" || goal.status === "verifying") {
      directState = "active";
    } else if (goal.status === "completed") {
      directState = "completed";
    } else if (goal.status === "failed") {
      directState = "failed";
    } else if (
      goal.status === "waiting_user" ||
      goal.status === "waiting_approval" ||
      goal.status === "paused_budget"
    ) {
      directState = "warning";
    }
    edges.push({
      id: `${ORCHESTRATOR_NODE_ID}->${VERIFIER_NODE_ID}`,
      fromId: ORCHESTRATOR_NODE_ID,
      toId: VERIFIER_NODE_ID,
      state: directState,
    });
  } else {
    for (const node of allNodes) {
      if (node.dependsOnIds.length === 0) {
        edges.push({
          id: `${ORCHESTRATOR_NODE_ID}->${node.id}`,
          fromId: ORCHESTRATOR_NODE_ID,
          toId: node.id,
          state: deriveIncomingEdgeState(node.visualStatus),
        });
      } else {
        for (const depId of node.dependsOnIds) {
          const parent = nodesById[depId];
          let edgeState = deriveIncomingEdgeState(node.visualStatus);
          if (edgeState === "idle" && parent?.visualStatus === "failed") {
            edgeState = "failed";
          }
          edges.push({
            id: `${depId}->${node.id}`,
            fromId: depId,
            toId: node.id,
            state: edgeState,
          });
        }
      }

      if (node.dependentIds.length === 0) {
        let leafState: EdgeSignalState = "idle";
        if (goal.status === "completed" && node.visualStatus === "completed") {
          leafState = "completed";
        } else if (goal.status === "verifying" && node.visualStatus === "completed") {
          leafState = "active";
        } else if (node.visualStatus === "completed") {
          leafState = "completed";
        } else if (node.visualStatus === "failed") {
          leafState = "failed";
        } else if (node.visualStatus === "stalled" || node.visualStatus === "retrying") {
          leafState = "warning";
        }
        edges.push({
          id: `${node.id}->${VERIFIER_NODE_ID}`,
          fromId: node.id,
          toId: VERIFIER_NODE_ID,
          state: leafState,
        });
      }
    }
  }

  return {
    orchestrator,
    waves,
    nodesById,
    verifier,
    edges,
    activeWorkersCount,
  };
}

export function buildCubicBezierPath(
  from: { x: number; y: number },
  to: { x: number; y: number },
  orientation: "horizontal" | "vertical" | "radial" = "horizontal"
): string {
  const x1 = Math.round(from.x * 10) / 10;
  const y1 = Math.round(from.y * 10) / 10;
  const x2 = Math.round(to.x * 10) / 10;
  const y2 = Math.round(to.y * 10) / 10;

  if (orientation === "radial") {
    const dx = x2 - x1;
    const dy = y2 - y1;
    if (Math.hypot(dx, dy) < 1) {
      return `M ${x1} ${y1} L ${x2} ${y2}`;
    }
    const bend = 0.06;
    const cx1 = Math.round((x1 + dx * 0.35 - dy * bend) * 10) / 10;
    const cy1 = Math.round((y1 + dy * 0.35 + dx * bend) * 10) / 10;
    const cx2 = Math.round((x2 - dx * 0.35 - dy * bend) * 10) / 10;
    const cy2 = Math.round((y2 - dy * 0.35 + dx * bend) * 10) / 10;
    return `M ${x1} ${y1} C ${cx1} ${cy1}, ${cx2} ${cy2}, ${x2} ${y2}`;
  }

  if (orientation === "vertical") {
    const dy = Math.max(22, Math.abs(y2 - y1) * 0.48);
    const cy1 = Math.round((y1 + dy) * 10) / 10;
    const cy2 = Math.round((y2 - dy) * 10) / 10;
    return `M ${x1} ${y1} C ${x1} ${cy1}, ${x2} ${cy2}, ${x2} ${y2}`;
  }

  const dx = Math.max(28, Math.abs(x2 - x1) * 0.48);
  const cx1 = Math.round((x1 + dx) * 10) / 10;
  const cx2 = Math.round((x2 - dx) * 10) / 10;
  return `M ${x1} ${y1} C ${cx1} ${y1}, ${cx2} ${y2}, ${x2} ${y2}`;
}
