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
  orientation: "horizontal" | "vertical" = "horizontal"
): string {
  const x1 = Math.round(from.x * 10) / 10;
  const y1 = Math.round(from.y * 10) / 10;
  const x2 = Math.round(to.x * 10) / 10;
  const y2 = Math.round(to.y * 10) / 10;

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

export interface SpiderPointPosition {
  id: string;
  kind: "orchestrator" | "subagent" | "verifier";
  x: number;
  y: number;
  angleRad: number;
  radiusRatio: number;
  ringIndex: number;
  labelAlign: "top" | "bottom" | "left" | "right";
}

export interface SpiderRingPolygon {
  index: number;
  radiusRatio: number;
  pointsAttr: string;
  label: string;
  labelX: number;
  labelY: number;
  isActive: boolean;
}

export interface SpiderSpokeLine {
  index: number;
  angleRad: number;
  x1: number;
  y1: number;
  x2: number;
  y2: number;
}

export interface SpiderEdgeGeometry {
  id: string;
  fromId: string;
  toId: string;
  d: string;
  fromX: number;
  fromY: number;
  toX: number;
  toY: number;
  state: EdgeSignalState;
}

export interface SpiderWebLayout {
  width: number;
  height: number;
  cx: number;
  cy: number;
  rx: number;
  ry: number;
  spokes: SpiderSpokeLine[];
  rings: SpiderRingPolygon[];
  pointsById: Record<string, SpiderPointPosition>;
  edges: SpiderEdgeGeometry[];
}

function round1(v: number): number {
  return Math.round(v * 10) / 10;
}

function normalizeAngleSigned(rad: number): number {
  let a = rad;
  while (a <= -Math.PI) a += Math.PI * 2;
  while (a > Math.PI) a -= Math.PI * 2;
  return a;
}

function deriveLabelAlign(angleRad: number, isCenter: boolean): SpiderPointPosition["labelAlign"] {
  if (isCenter) return "bottom";
  const cos = Math.cos(angleRad);
  const sin = Math.sin(angleRad);
  if (Math.abs(sin) > 0.72) {
    return sin < 0 ? "top" : "bottom";
  }
  return cos >= 0 ? "right" : "left";
}

export function buildSpiderEdgePath(
  from: { x: number; y: number },
  to: { x: number; y: number },
  web: { cx: number; cy: number; rx: number; ry: number }
): string {
  const x1 = round1(from.x);
  const y1 = round1(from.y);
  const x2 = round1(to.x);
  const y2 = round1(to.y);

  const rx = Math.max(1, web.rx);
  const ry = Math.max(1, web.ry);
  const nx1 = (from.x - web.cx) / rx;
  const ny1 = (from.y - web.cy) / ry;
  const nx2 = (to.x - web.cx) / rx;
  const ny2 = (to.y - web.cy) / ry;

  const t1 = Math.hypot(nx1, ny1);
  const t2 = Math.hypot(nx2, ny2);

  // Fil radial depuis le cœur central (Orchestrateur) : légère tension organique de soie
  if (t1 < 0.04 || t2 < 0.04) {
    const dx = to.x - from.x;
    const dy = to.y - from.y;
    const dist = Math.hypot(dx, dy) || 1;
    const sag = Math.min(10, dist * 0.05);
    const px = (-dy / dist) * sag;
    const py = (dx / dist) * sag;
    const cx1 = round1(from.x + dx * 0.36 + px);
    const cy1 = round1(from.y + dy * 0.36 + py);
    const cx2 = round1(from.x + dx * 0.7 + px * 0.5);
    const cy2 = round1(from.y + dy * 0.7 + py * 0.5);
    return `M ${x1} ${y1} C ${cx1} ${cy1}, ${cx2} ${cy2}, ${x2} ${y2}`;
  }

  const a1 = Math.atan2(ny1, nx1);
  const a2 = Math.atan2(ny2, nx2);
  let delta = normalizeAngleSigned(a2 - a1);
  // Évite de couper par le centre lorsque deux points sont diamétralement opposés
  if (Math.abs(Math.abs(delta) - Math.PI) < 0.12) {
    delta = -Math.PI + 0.001;
  }

  const absDelta = Math.abs(delta);
  const arcBoost = absDelta > 1.3 ? (absDelta / Math.PI) * 0.16 : 0;
  const tc1 = t1 + (t2 - t1) * 0.34 + arcBoost;
  const tc2 = t1 + (t2 - t1) * 0.68 + arcBoost;
  const ac1 = a1 + delta * 0.34;
  const ac2 = a1 + delta * 0.68;

  const cx1 = round1(web.cx + Math.cos(ac1) * rx * tc1);
  const cy1 = round1(web.cy + Math.sin(ac1) * ry * tc1);
  const cx2 = round1(web.cx + Math.cos(ac2) * rx * tc2);
  const cy2 = round1(web.cy + Math.sin(ac2) * ry * tc2);

  return `M ${x1} ${y1} C ${cx1} ${cy1}, ${cx2} ${cy2}, ${x2} ${y2}`;
}

export function computeSpiderLayout(
  topology: GoalTopology,
  rawWidth: number,
  rawHeight: number
): SpiderWebLayout {
  const width = rawWidth > 80 ? Math.round(rawWidth) : 880;
  const height = rawHeight > 80 ? Math.round(rawHeight) : 520;
  const cx = round1(width / 2);
  const cy = round1(height / 2);

  const isCompact = width < 560 || height < 380;
  const padX = isCompact ? Math.max(78, width * 0.19) : Math.min(144, Math.max(96, width * 0.12));
  const padY = isCompact ? Math.max(46, height * 0.13) : Math.min(68, Math.max(50, height * 0.12));

  const maxRx = Math.max(68, width / 2 - padX);
  const maxRy = Math.max(68, height / 2 - padY);
  const rx = round1(Math.min(maxRx, maxRy * 1.18));
  const ry = round1(Math.min(maxRy, maxRx * 1.15));

  const waveCount = topology.waves.length;
  const totalRings = Math.max(3, waveCount + 1);
  const maxWaveNodes = topology.waves.reduce((m, w) => Math.max(m, w.nodes.length), 0);
  const spokeCount = Math.max(12, maxWaveNodes > 6 ? maxWaveNodes * 2 : 12);

  const spokes: SpiderSpokeLine[] = [];
  for (let s = 0; s < spokeCount; s += 1) {
    const angleRad = -Math.PI / 2 + (s * Math.PI * 2) / spokeCount;
    spokes.push({
      index: s,
      angleRad,
      x1: cx,
      y1: cy,
      x2: round1(cx + Math.cos(angleRad) * rx),
      y2: round1(cy + Math.sin(angleRad) * ry),
    });
  }

  const ringRatios: number[] = [];
  const minInner = waveCount >= 2 ? 0.4 : 0.34;
  const maxOuter = 0.95;
  for (let r = 1; r <= totalRings; r += 1) {
    const ratio =
      totalRings === 1
        ? maxOuter
        : minInner + ((r - 1) / (totalRings - 1)) * (maxOuter - minInner);
    ringRatios.push(ratio);
  }

  // Correspondance exacte anneau <-> vague : si 1 seule vague, elle occupe l'anneau médian (index 1)
  const waveRingIdxOffset = waveCount === 1 ? 1 : 0;

  const labelAngle = -Math.PI / 2 - Math.PI / spokeCount;
  const rings: SpiderRingPolygon[] = ringRatios.map((ratio, idx) => {
    const verts: string[] = [];
    for (let s = 0; s < spokeCount; s += 1) {
      const a = -Math.PI / 2 + (s * Math.PI * 2) / spokeCount;
      verts.push(`${round1(cx + Math.cos(a) * rx * ratio)},${round1(cy + Math.sin(a) * ry * ratio)}`);
    }
    const waveIdx = idx - waveRingIdxOffset;
    const matchingWave =
      waveCount > 0 && waveIdx >= 0 && waveIdx < waveCount ? topology.waves[waveIdx] : null;
    const isOuterVerifierRing = idx === totalRings - 1;
    const isActive = matchingWave
      ? matchingWave.nodes.some(
          (n) => n.visualStatus === "running" || n.visualStatus === "retrying"
        )
      : isOuterVerifierRing && topology.verifier.visualStatus === "running";

    const ringLabel = matchingWave
      ? `V${waveIdx + 1}`
      : isOuterVerifierRing
        ? "HOCS"
        : "";

    return {
      index: idx + 1,
      radiusRatio: ratio,
      pointsAttr: verts.join(" "),
      label: ringLabel,
      labelX: round1(cx + Math.cos(labelAngle) * rx * ratio),
      labelY: round1(cy + Math.sin(labelAngle) * ry * ratio),
      isActive,
    };
  });

  const pointsById: Record<string, SpiderPointPosition> = {};

  // Cœur de la toile : Orchestrateur au centre (0, 0), libellé dans le cône nord dégagé
  pointsById[ORCHESTRATOR_NODE_ID] = {
    id: ORCHESTRATOR_NODE_ID,
    kind: "orchestrator",
    x: cx,
    y: cy,
    angleRad: -Math.PI / 2,
    radiusRatio: 0,
    ringIndex: 0,
    labelAlign: "top",
  };

  // Sommet nord de l'anneau externe : HOCS (Vérificateur)
  const verifierAngle = -Math.PI / 2;
  const verifierRatio = ringRatios[ringRatios.length - 1] ?? 1;
  pointsById[VERIFIER_NODE_ID] = {
    id: VERIFIER_NODE_ID,
    kind: "verifier",
    x: round1(cx + Math.cos(verifierAngle) * rx * verifierRatio),
    y: round1(cy + Math.sin(verifierAngle) * ry * verifierRatio),
    angleRad: verifierAngle,
    radiusRatio: verifierRatio,
    ringIndex: totalRings,
    labelAlign: "top",
  };

  // Répartition angulaire des vagues de sous-agents autour de la toile (hors cône nord réservé à HOCS)
  const arcMargin = 0.72; // ~41° de part et d'autre du sommet nord (-π/2)
  const arcStart = -Math.PI / 2 + arcMargin;
  const arcEnd = (Math.PI * 3) / 2 - arcMargin;
  const arcSpan = arcEnd - arcStart;

  let prevWaveAngles: number[] = [];

  topology.waves.forEach((wave, waveIdx) => {
    const count = wave.nodes.length;
    if (count === 0) return;

    const ringIdx = Math.min(waveIdx + waveRingIdxOffset, ringRatios.length - 2);
    const ringRatio = ringRatios[ringIdx] ?? 0.58;

    // Tri par angle moyen des parents pour minimiser les croisements de fils entre vagues
    const orderedNodes = [...wave.nodes];
    if (waveIdx > 0) {
      orderedNodes.sort((a, b) => {
        const avgParentAngle = (n: TopologySubtaskNode) => {
          const parentAngles = n.dependsOnIds
            .map((pid) => pointsById[pid]?.angleRad)
            .filter((v): v is number => v !== undefined);
          if (parentAngles.length === 0) return Math.PI / 2;
          let sinSum = 0;
          let cosSum = 0;
          for (const pa of parentAngles) {
            sinSum += Math.sin(pa);
            cosSum += Math.cos(pa);
          }
          let mean = Math.atan2(sinSum / parentAngles.length, cosSum / parentAngles.length);
          if (mean < arcStart - 0.2) mean += Math.PI * 2;
          return mean;
        };
        return avgParentAngle(a) - avgParentAngle(b);
      });
    }

    const currentWaveAngles: number[] = [];

    orderedNodes.forEach((node, i) => {
      const slotAngle =
        count === 1
          ? Math.PI / 2
          : arcStart + ((i + 0.5) / count) * arcSpan;

      let finalAngle = slotAngle;
      if (waveIdx > 0 && count === 1 && node.dependsOnIds.length > 0) {
        const parentAngles = node.dependsOnIds
          .map((pid) => pointsById[pid]?.angleRad)
          .filter((v): v is number => v !== undefined);
        if (parentAngles.length > 0) {
          let sinSum = 0;
          let cosSum = 0;
          for (const pa of parentAngles) {
            sinSum += Math.sin(pa);
            cosSum += Math.cos(pa);
          }
          let mean = Math.atan2(sinSum, cosSum);
          if (mean < -Math.PI / 2) mean += Math.PI * 2;
          finalAngle = Math.min(arcEnd, Math.max(arcStart, mean));
        }
      }

      // Décale légèrement l'angle si un point de la vague précédente est aligné sur le même rayon
      if (
        prevWaveAngles.some((pa) => Math.abs(normalizeAngleSigned(finalAngle - pa)) < 0.34)
      ) {
        const candidatePlus = finalAngle + 0.48;
        const candidateMinus = finalAngle - 0.48;
        if (candidatePlus <= arcEnd) {
          finalAngle = candidatePlus;
        } else if (candidateMinus >= arcStart) {
          finalAngle = candidateMinus;
        }
      }

      currentWaveAngles.push(finalAngle);

      const px = round1(cx + Math.cos(finalAngle) * rx * ringRatio);
      const py = round1(cy + Math.sin(finalAngle) * ry * ringRatio);

      pointsById[node.id] = {
        id: node.id,
        kind: "subagent",
        x: px,
        y: py,
        angleRad: finalAngle,
        radiusRatio: ringRatio,
        ringIndex: waveIdx + 1,
        labelAlign: deriveLabelAlign(finalAngle, false),
      };
    });

    prevWaveAngles = currentWaveAngles;
  });

  const webBox = { cx, cy, rx, ry };
  const edges: SpiderEdgeGeometry[] = [];
  for (const edge of topology.edges) {
    const fromPt = pointsById[edge.fromId];
    const toPt = pointsById[edge.toId];
    if (!fromPt || !toPt) continue;
    edges.push({
      id: edge.id,
      fromId: edge.fromId,
      toId: edge.toId,
      d: buildSpiderEdgePath(fromPt, toPt, webBox),
      fromX: fromPt.x,
      fromY: fromPt.y,
      toX: toPt.x,
      toY: toPt.y,
      state: edge.state,
    });
  }

  return {
    width,
    height,
    cx,
    cy,
    rx,
    ry,
    spokes,
    rings,
    pointsById,
    edges,
  };
}
