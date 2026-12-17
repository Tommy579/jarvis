import type { IconName } from "../components/Icon";
import type { WorldBounds } from "../hooks/useGraphPanZoom";
import type { ThinkingMode, VoiceListenMode } from "../store/useJarvisStore";
import type {
  AlertRecord,
  AutonomyPolicyConfig,
  GoalRecord,
  MCPServerStatus,
  RoleModelConfig,
  SensorState,
  SphereState,
  SubagentRunRecord,
  SubagentStatusPayload,
  TikTokAccountStatus,
  ToolCallRecord,
  VentureStudioOverview,
} from "../types/generated";
import {
  ORCHESTRATOR_NODE_ID,
  SUBTASK_STATUS_META,
  VERIFIER_NODE_ID,
  buildCubicBezierPath,
  computeGoalTopology,
  type AgentVisualStatus,
  type EdgeSignalState,
} from "./goalTopology";

export const MAIN_AGENT_NODE_ID = "__main_agent__";
export const TIKTOK_AGENT_NODE_ID = "agent:tiktok";
export const HEARTBEAT_ORCHESTRATOR_NODE_ID = "orchestrator:heartbeat";
export const TRADING_ORCHESTRATOR_NODE_ID = "orchestrator:trading";
export const GENERAL_SUBAGENT_NODE_ID = "orchestrator:general_subagent";
export const CEO_ORCHESTRATOR_NODE_ID = "orchestrator:ceo";
export const CEO_PORTFOLIO_NODE_ID = "subrole:ceo_portfolio";
export const CEO_VENTURE_NODE_PREFIX = "ceo:venture:";

export interface TradingBotStatus {
  ok: boolean;
  configured: boolean;
  webhook_configured: boolean;
  state_dir: string;
  error?: string | null;
  state?: Record<string, unknown> | null;
  latest_cycle?: Record<string, unknown> | null;
  latest_active_cycle?: Record<string, unknown> | null;
}

export interface HeartbeatOrchestratorStatus {
  ok: boolean;
  default_env: "prod" | "local";
  watch_enabled: boolean;
  repo_path: string;
  domains: Array<"ops" | "business" | "engineering" | "growth_support" | "full_audit">;
  environments: {
    prod: { configured: boolean; has_web: boolean; has_supabase: boolean; url: string | null };
    local: { configured: boolean; has_web: boolean; has_supabase: boolean; url: string | null };
  };
}

export type EcosystemAvailability = "active" | "potential" | "inactive";
export type SceneNodeKind = "main" | "system" | "orchestrator" | "worker" | "verifier";
export type SceneNodeSize = "main" | "orchestrator" | "system" | "worker";
export type EcosystemTone =
  | "accent"
  | "indigo"
  | "cyan"
  | "emerald"
  | "violet"
  | "amber"
  | "mint"
  | "rose"
  | "sky";

export interface SceneNodeDetail {
  roleLabel: string;
  statusLabel: string;
  statusBadgeClass: string;
  model: string;
  thinkingMode?: ThinkingMode | string;
  reason: string;
  instructions?: string;
  result?: string;
  error?: string | null;
  lastTool?: string;
  escalatedFrom?: string | null;
  stats: Array<{ label: string; value: string }>;
  runs?: SubagentRunRecord[];
  allowedModels?: string[];
  criteria?: Array<{ label: string; verified: boolean }>;
  activeTasks?: Array<{
    id: string;
    title: string;
    status: string;
    model?: string;
    lastTool?: string;
    error?: string | null;
  }>;
}

export interface SceneNode {
  id: string;
  kind: SceneNodeKind;
  size: SceneNodeSize;
  label: string;
  subtitle: string;
  icon: IconName;
  availability: EcosystemAvailability;
  status: AgentVisualStatus;
  tone: EcosystemTone;
  /** Progression 0..100 pour l'anneau discret (ex: itérations ou critères HOCS). */
  progress?: number;
  badgeText?: string;
  waveIndex?: number;
  goalId?: string;
  subtaskId?: string;
  roleProfile?: string;
  ventureId?: string;
  parentIds: string[];
  detail: SceneNodeDetail;
}

export interface SceneEdge {
  id: string;
  fromId: string;
  toId: string;
  availability: EcosystemAvailability;
  state: EdgeSignalState;
  tone: EcosystemTone;
}

export interface AgentSceneInput {
  models: RoleModelConfig[];
  sensors: SensorState[];
  sphereState: SphereState;
  wsConnected: boolean;
  voiceMode: VoiceListenMode;
  thinkingMode: ThinkingMode;
  pendingTools: Record<string, ToolCallRecord>;
  alerts: AlertRecord[];
  focusGoal: GoalRecord | null;
  activeGoals?: GoalRecord[];
  liveSubagents: Record<string, SubagentStatusPayload>;
  mcpServers: MCPServerStatus[];
  autonomyPolicy: AutonomyPolicyConfig | null;
  heartbeatStatus?: HeartbeatOrchestratorStatus | null;
  tradingStatus?: TradingBotStatus | null;
  ventureOverview?: VentureStudioOverview | null;
  tiktokStatus?: TikTokAccountStatus | null;
}

export interface AgentScene {
  nodes: SceneNode[];
  nodesById: Record<string, SceneNode>;
  edges: SceneEdge[];
  focusGoal: GoalRecord | null;
  counts: {
    active: number;
    potential: number;
    inactive: number;
  };
}

export interface PositionedSceneNode {
  node: SceneNode;
  x: number;
  y: number;
  weight: number;
  labelAlign: "top" | "bottom" | "left" | "right";
}

export interface PositionedSceneEdge {
  edge: SceneEdge;
  d: string;
}

export interface LaidOutScene {
  scene: AgentScene;
  nodes: PositionedSceneNode[];
  positionsById: Record<string, PositionedSceneNode>;
  edges: PositionedSceneEdge[];
  bounds: WorldBounds;
}

const SPHERE_STATE_LABELS: Record<SphereState, string> = {
  idle: "En veille · Prêt",
  listening: "Écoute vocale",
  thinking: "Réflexion en cours",
  speaking: "Synthèse vocale",
  alert: "Alerte active",
  offline: "Hors ligne",
};

const STANDBY_SUBAGENT_PROFILES: Array<{
  role: string;
  label: string;
  subtitle: string;
  icon: IconName;
  tone: EcosystemTone;
  description: string;
}> = [
  {
    role: "research",
    label: "Recherche",
    subtitle: "Exploration & veille",
    icon: "search",
    tone: "cyan",
    description: "Analyse codebase, docs et sources web sur délégation.",
  },
  {
    role: "coder",
    label: "Codeur",
    subtitle: "Implémentation & tests",
    icon: "code",
    tone: "sky",
    description: "Édition de code, correctifs et exécution de suites de tests.",
  },
  {
    role: "browser",
    label: "Navigateur",
    subtitle: "Web autonome",
    icon: "globe",
    tone: "indigo",
    description: "Navigation web contrôlée selon la politique d'autonomie.",
  },
  {
    role: "writer",
    label: "Rédacteur",
    subtitle: "Synthèse & rapports",
    icon: "edit",
    tone: "emerald",
    description: "Rédaction structurée, comptes-rendus et documentation.",
  },
  {
    role: "cli_agent",
    label: "Agent CLI",
    subtitle: "Commandes système",
    icon: "terminal",
    tone: "amber",
    description: "Exécution d'outils terminal et scripts supervisés.",
  },
];

function round1(value: number): number {
  return Math.round(value * 10) / 10;
}

function hasPendingToolMatching(
  pendingTools: Record<string, ToolCallRecord>,
  keywords: string[]
): boolean {
  return Object.values(pendingTools).some((tool) => {
    const name = (tool.name || "").toLowerCase();
    return keywords.some((kw) => name.includes(kw));
  });
}

function availabilityMeta(avail: EcosystemAvailability): { label: string; badgeClass: string } {
  if (avail === "active") return { label: "Actif", badgeClass: "badge badge--info" };
  if (avail === "potential") return { label: "En veille · Prêt", badgeClass: "badge badge--ok" };
  return { label: "Inactif", badgeClass: "badge" };
}

function statusToAvailability(status: AgentVisualStatus, emergencyStop: boolean): EcosystemAvailability {
  if (emergencyStop) return "inactive";
  if (status === "running" || status === "retrying" || status === "stalled") return "active";
  if (status === "completed" || status === "failed" || status === "skipped") return "inactive";
  return "potential";
}

function statusToEdgeState(avail: EcosystemAvailability, status?: AgentVisualStatus): EdgeSignalState {
  if (status === "failed") return "failed";
  if (status === "stalled" || status === "retrying") return "warning";
  if (status === "completed") return "completed";
  if (avail === "active") return "active";
  return "idle";
}

export function isHeartbeatGoalRecord(g: GoalRecord): boolean {
  return (g.goal || "").includes("[ORCHESTRATEUR SAAS HEARTBEAT");
}

export function isCeoGoalRecord(
  g: GoalRecord,
  ventureOverview?: VentureStudioOverview | null
): boolean {
  const ceoGoalIds = new Set(
    (ventureOverview?.ventures ?? [])
      .map((v) => v.goal_id)
      .filter((id): id is string => Boolean(id))
  );
  return ceoGoalIds.has(g.id) || (g.goal || "").includes("[VENTURE STUDIO - BRIEF CEO]");
}

/**
 * Construit la scène unifiée du Mode Objectif :
 * - Agent principal toujours au centre (0, 0)
 * - Agents système sur l'arc gauche
 * - Orchestrateur -> vagues de sous-agents -> HOCS sur la branche droite
 */
export function computeAgentScene(input: AgentSceneInput): AgentScene {
  const roleByName = new Map<string, RoleModelConfig>();
  for (const r of input.models) {
    roleByName.set(r.role, r);
  }
  const sensorByName = new Map<string, SensorState>();
  for (const s of input.sensors) {
    sensorByName.set(s.sensor, s);
  }

  const agentRole = roleByName.get("agent");
  const browserRole = roleByName.get("browser");
  const orchRole = roleByName.get("orchestrator");
  const memoryRole = roleByName.get("memory");
  const visionRole = roleByName.get("vision");
  const triageRole = roleByName.get("triage");
  const deepRole = roleByName.get("deep");
  const hocsRole = roleByName.get("hocs");

  const resolveEffectiveThinking = (roleCfg?: RoleModelConfig | null): string => {
    if (roleCfg?.thinking_mode && roleCfg.thinking_mode !== "auto") {
      return roleCfg.thinking_mode;
    }
    return roleCfg?.thinking_mode ?? input.thinkingMode;
  };
  const mainThinking =
    agentRole?.thinking_mode && agentRole.thinking_mode !== "auto"
      ? agentRole.thinking_mode
      : input.thinkingMode;

  const emergencyStop = Boolean(input.autonomyPolicy?.emergency_stop);
  const activeToolCount = Object.keys(input.pendingTools).length;
  const liveWorkers = Object.values(input.liveSubagents);
  const goal = input.focusGoal;

  const nodes: SceneNode[] = [];
  const edges: SceneEdge[] = [];

  // 1. Agent Principal (Conversationnel) — toujours au centre
  const mainAvail: EcosystemAvailability =
    input.sphereState === "offline"
      ? "inactive"
      : input.sphereState !== "idle" || activeToolCount > 0
        ? "active"
        : input.wsConnected || Boolean(agentRole)
          ? "potential"
          : "inactive";
  const mainMeta = availabilityMeta(mainAvail);

  nodes.push({
    id: MAIN_AGENT_NODE_ID,
    kind: "main",
    size: "main",
    label: "Agent principal",
    subtitle: "Conversationnel",
    icon: "chat",
    availability: mainAvail,
    status: mainAvail === "active" ? "running" : "pending",
    tone: "accent",
    parentIds: [],
    detail: {
      roleLabel: "Agent conversationnel",
      statusLabel: SPHERE_STATE_LABELS[input.sphereState] ?? mainMeta.label,
      statusBadgeClass: mainMeta.badgeClass,
      model: agentRole?.model ?? "",
      thinkingMode: mainThinking,
      reason:
        mainAvail === "inactive"
          ? "WebSocket déconnecté et aucun modèle principal configuré."
          : SPHERE_STATE_LABELS[input.sphereState] ?? "Prêt à converser.",
      stats: [
        { label: "État", value: SPHERE_STATE_LABELS[input.sphereState] ?? input.sphereState },
        { label: "Raisonnement", value: input.thinkingMode },
        { label: "Outils en cours", value: String(activeToolCount) },
      ],
    },
  });

  // 2. Agents système reliés depuis l'Agent Principal
  const memoryBusy = hasPendingToolMatching(input.pendingTools, ["memory", "fact", "wiki", "person"]);
  const memoryAvail: EcosystemAvailability = !memoryRole
    ? "inactive"
    : memoryBusy
      ? "active"
      : "potential";

  const screenSensor = sensorByName.get("screen");
  const cameraSensor = sensorByName.get("camera");
  const screenReady = Boolean(screenSensor && !screenSensor.paused);
  const cameraReady = Boolean(cameraSensor && !cameraSensor.paused);
  const visionBusy =
    hasPendingToolMatching(input.pendingTools, ["vision", "screen", "camera", "image"]) ||
    Boolean(cameraSensor?.active);
  const visionAvail: EcosystemAvailability = !visionRole
    ? "inactive"
    : visionBusy
      ? "active"
      : screenReady || cameraReady || Boolean(agentRole?.supports_vision)
        ? "potential"
        : "inactive";

  const unackedAlerts = input.alerts.filter((a) => a.status === "sent").length;
  const triageAvail: EcosystemAvailability = !triageRole
    ? "inactive"
    : unackedAlerts > 0
      ? "active"
      : "potential";

  const deepBusy =
    (input.sphereState === "thinking" && input.thinkingMode === "high") ||
    Boolean(goal && goal.status === "running" && deepRole?.model && goal.orchestrator_model === deepRole.model);
  const deepAvail: EcosystemAvailability = !deepRole
    ? "inactive"
    : deepBusy
      ? "active"
      : "potential";

  const micSensor = sensorByName.get("mic");
  const micReady = Boolean(micSensor && !micSensor.paused);
  const voiceBusy = input.sphereState === "listening" || input.sphereState === "speaking";
  const voiceAvail: EcosystemAvailability = voiceBusy
    ? "active"
    : input.voiceMode !== "off" || micReady
      ? "potential"
      : "inactive";

  const connectedMcp = input.mcpServers.filter((s) => s.connected);
  const mcpBusy = hasPendingToolMatching(input.pendingTools, ["mcp"]);
  const mcpAvail: EcosystemAvailability =
    connectedMcp.length === 0 ? "inactive" : mcpBusy ? "active" : "potential";

  const systemCandidates: Array<{
    id: string;
    label: string;
    subtitle: string;
    icon: IconName;
    availability: EcosystemAvailability;
    tone: EcosystemTone;
    model: string;
    thinkingMode?: string;
    reason: string;
    stats: Array<{ label: string; value: string }>;
  }> = [
    {
      id: "agent:memory",
      label: "Mémoire",
      subtitle: "Faits & Wiki",
      icon: "memory",
      availability: memoryAvail,
      tone: "emerald",
      model: memoryRole?.model ?? "",
      thinkingMode: resolveEffectiveThinking(memoryRole),
      reason:
        memoryAvail === "inactive"
          ? "Rôle mémoire non configuré."
          : memoryBusy
            ? "Lecture ou mémorisation active."
            : "En veille : indexe les faits et le wiki après chaque échange.",
      stats: [{ label: "Fournisseur", value: memoryRole?.provider || "—" }],
    },
    {
      id: "agent:vision",
      label: "Vision",
      subtitle: "Écran & Caméra",
      icon: "camera",
      availability: visionAvail,
      tone: "violet",
      model: visionRole?.model ?? "",
      thinkingMode: resolveEffectiveThinking(visionRole),
      reason:
        visionAvail === "inactive"
          ? "Capteurs visuels en pause et modèle vision indisponible."
          : visionBusy
            ? "Analyse visuelle en cours."
            : "En veille : prêt pour la capture d'écran, la caméra ou les images du chat.",
      stats: [
        { label: "Écran", value: screenReady ? "Prêt" : "En pause" },
        { label: "Caméra", value: cameraReady ? "Active" : "En pause" },
      ],
    },
    {
      id: "agent:triage",
      label: "Triage",
      subtitle: "Alertes & Veille",
      icon: "bell",
      availability: triageAvail,
      tone: "cyan",
      model: triageRole?.model ?? "",
      thinkingMode: resolveEffectiveThinking(triageRole),
      reason:
        triageAvail === "inactive"
          ? "Rôle triage non configuré."
          : unackedAlerts > 0
            ? `${unackedAlerts} alerte(s) active(s) en traitement.`
            : "En veille : filtre les notifications et événements entrants.",
      stats: [{ label: "Alertes en attente", value: String(unackedAlerts) }],
    },
    {
      id: "agent:deep",
      label: "Raisonnement",
      subtitle: "Analyse profonde",
      icon: "sparkles",
      availability: deepAvail,
      tone: "amber",
      model: deepRole?.model ?? "",
      thinkingMode: resolveEffectiveThinking(deepRole),
      reason:
        deepAvail === "inactive"
          ? "Rôle raisonnement profond non configuré."
          : deepBusy
            ? "Calcul de raisonnement approfondi actif."
            : "En veille : mobilisable à la demande pour les déblocages complexes.",
      stats: [{ label: "Mode actuel", value: input.thinkingMode }],
    },
    {
      id: "agent:voice",
      label: "Voix & Audio",
      subtitle: "Micro & Synthèse",
      icon: "waveform",
      availability: voiceAvail,
      tone: "rose",
      model: "",
      reason:
        voiceAvail === "inactive"
          ? "Mode vocal coupé et microphone en pause."
          : voiceBusy
            ? "Canal vocal actif en temps réel."
            : `En veille : écoute (${input.voiceMode}) prête pour le conversationnel.`,
      stats: [
        { label: "Mode vocal", value: input.voiceMode },
        { label: "Micro", value: micReady ? "Prêt" : "En pause" },
      ],
    },
    {
      id: "agent:mcp",
      label: "Serveurs MCP",
      subtitle: "Outils externes",
      icon: "plug",
      availability: mcpAvail,
      tone: "sky",
      model: "",
      reason:
        mcpAvail === "inactive"
          ? "Aucun serveur MCP connecté actuellement."
          : `${connectedMcp.length} serveur(s) MCP connecté(s) et appelables.`,
      stats: [
        {
          label: "Connectés",
          value: connectedMcp.length > 0 ? connectedMcp.map((s) => s.name).join(", ") : "Aucun",
        },
      ],
    },
  ];

  if (input.tiktokStatus) {
    const tiktok = input.tiktokStatus;
    const tiktokAvail: EcosystemAvailability = tiktok.client_configured ? "potential" : "inactive";
    systemCandidates.push({
      id: TIKTOK_AGENT_NODE_ID,
      label: "TikTok",
      subtitle: "Publication",
      icon: "video",
      availability: tiktokAvail,
      tone: "rose",
      model: "",
      reason: !tiktok.client_configured
        ? "Clés de l'app TikTok absentes (Config > Intégrations)."
        : tiktok.connected
          ? "Prêt : publie les vidéos de jarvis-data/tiktok/pretes/ sur votre clic."
          : "Compte TikTok non connecté.",
      stats: [
        {
          label: "Compte",
          value: tiktok.connected ? tiktok.display_name || "Connecté" : "Non connecté",
        },
      ],
    });
  }

  // Sans objectif focalisé, HOCS apparaît aussi dans les agents système de veille
  if (!goal) {
    const hocsAvail: EcosystemAvailability =
      !hocsRole || emergencyStop ? "inactive" : "potential";
    systemCandidates.splice(4, 0, {
      id: "agent:hocs",
      label: "Audit HOCS",
      subtitle: "Validation critique",
      icon: "shield",
      availability: hocsAvail,
      tone: "mint",
      model: hocsRole?.model ?? "",
      thinkingMode: resolveEffectiveThinking(hocsRole),
      reason:
        hocsAvail === "inactive"
          ? emergencyStop
            ? "Désactivé par l'arrêt d'urgence."
            : "Rôle HOCS non configuré."
          : "En veille : vérifie les critères finaux avant validation.",
      stats: [{ label: "Arrêt d'urgence", value: emergencyStop ? "Activé" : "Non" }],
    });
  }

  for (const sys of systemCandidates) {
    const meta = availabilityMeta(sys.availability);
    nodes.push({
      id: sys.id,
      kind: "system",
      size: "system",
      label: sys.label,
      subtitle: sys.subtitle,
      icon: sys.icon,
      availability: sys.availability,
      status: sys.availability === "active" ? "running" : "pending",
      tone: sys.tone,
      parentIds: [MAIN_AGENT_NODE_ID],
      detail: {
        roleLabel: sys.subtitle,
        statusLabel: meta.label,
        statusBadgeClass: meta.badgeClass,
        model: sys.model,
        thinkingMode: sys.thinkingMode,
        reason: sys.reason,
        stats: sys.stats,
      },
    });
    edges.push({
      id: `${MAIN_AGENT_NODE_ID}->${sys.id}`,
      fromId: MAIN_AGENT_NODE_ID,
      toId: sys.id,
      availability: sys.availability,
      state: statusToEdgeState(sys.availability),
      tone: sys.tone,
    });
  }

  // 3. Branche(s) Orchestrateur -> Sous-agents -> HOCS
  const displayGoals =
    input.activeGoals && input.activeGoals.length > 0
      ? input.activeGoals
      : goal
        ? [goal]
        : [];
  const multiGoal = displayGoals.length > 1;
  const isCeoGoalRecordHere = (g: GoalRecord) => isCeoGoalRecord(g, input.ventureOverview);
  const hasActiveGeneralGoal = displayGoals.some(
    (g) => !isHeartbeatGoalRecord(g) && !isCeoGoalRecordHere(g)
  );
  const hasActiveHeartbeatGoal = displayGoals.some((g) => isHeartbeatGoalRecord(g));
  const ceoGoalsCount = displayGoals.filter(isCeoGoalRecordHere).length;

  for (const currentGoal of displayGoals) {
    const isHeartbeatGoal = isHeartbeatGoalRecord(currentGoal);
    const isCeoGoal = !isHeartbeatGoal && isCeoGoalRecordHere(currentGoal);
    const scopeId = (rawId: string) =>
      multiGoal || isHeartbeatGoal || isCeoGoal ? `${currentGoal.id}::${rawId}` : rawId;
    const orchId = scopeId(ORCHESTRATOR_NODE_ID);
    const verifierId = scopeId(VERIFIER_NODE_ID);
    const topo = computeGoalTopology(currentGoal, input.liveSubagents);
    const orchStatus = topo.orchestrator.visualStatus;
    const orchAvail = statusToAvailability(orchStatus, emergencyStop);
    const orchStatusMeta = SUBTASK_STATUS_META[orchStatus];
    const orchTone: EcosystemTone = isHeartbeatGoal
      ? "rose"
      : isCeoGoal
        ? "violet"
        : "indigo";

      nodes.push({
        id: orchId,
        kind: "orchestrator",
        size: "orchestrator",
        label: isHeartbeatGoal
          ? "Orchestrateur Heartbeat"
          : isCeoGoal
            ? ceoGoalsCount > 1
              ? currentGoal.title
              : "Orchestrateur CEO"
            : multiGoal
              ? currentGoal.title
              : "Orchestrateur",
        subtitle:
          currentGoal.current_phase ||
          (isHeartbeatGoal ? "SaaS Heartbeat" : isCeoGoal ? "Venture Studio" : "Supervision"),
        icon: "workflow",
        availability: orchAvail,
        status: orchStatus,
        tone: orchTone,
        progress: currentGoal.progress_pct,
        goalId: currentGoal.id,
        parentIds: [isCeoGoal ? CEO_ORCHESTRATOR_NODE_ID : MAIN_AGENT_NODE_ID],
        detail: {
          roleLabel: isHeartbeatGoal
            ? "Orchestrateur SaaS Heartbeat"
            : isCeoGoal
              ? "Orchestrateur dédié CEO"
              : "Orchestrateur central",
          statusLabel: currentGoal.status === "planning" ? "Planification" : orchStatusMeta.label,
          statusBadgeClass: orchStatusMeta.badgeClass,
          model: currentGoal.orchestrator_model || orchRole?.model || "",
          thinkingMode: orchRole?.thinking_mode ?? "auto",
          reason: currentGoal.goal || currentGoal.title,
          allowedModels: currentGoal.allowed_models,
          stats: [
            { label: "Phase active", value: currentGoal.current_phase || "Supervision" },
            {
              label: "Sous-agents",
              value: `${topo.orchestrator.completedSubtasksCount}/${topo.orchestrator.totalSubtasksCount} validés`,
            },
            { label: "Jetons", value: currentGoal.tokens_used.toLocaleString("fr-FR") },
            {
              label: "Budget",
              value: `$${currentGoal.cost_usd.toFixed(4)} / $${currentGoal.max_cost_usd.toFixed(2)}`,
            },
          ],
        },
      });
      edges.push({
        id: `${isCeoGoal ? CEO_ORCHESTRATOR_NODE_ID : MAIN_AGENT_NODE_ID}->${orchId}`,
        fromId: isCeoGoal ? CEO_ORCHESTRATOR_NODE_ID : MAIN_AGENT_NODE_ID,
        toId: orchId,
        availability: orchAvail,
        state: statusToEdgeState(orchAvail, orchStatus),
        tone: orchTone,
      });

      const allSubNodes = topo.waves.flatMap((w) => w.nodes);
      if (allSubNodes.length > 0) {
        for (const sub of allSubNodes) {
          const subAvail = statusToAvailability(sub.visualStatus, emergencyStop);
          const subMeta = SUBTASK_STATUS_META[sub.visualStatus];
          const iterPct =
            sub.maxIterations > 0
              ? Math.min(100, Math.round((sub.iterations / sub.maxIterations) * 100))
              : undefined;
          const parentIds =
            sub.dependsOnIds.length > 0 ? sub.dependsOnIds.map(scopeId) : [orchId];

          nodes.push({
            id: scopeId(sub.id),
            kind: "worker",
            size: "worker",
            label: sub.subtask.title,
            subtitle: sub.roleMeta.label,
            icon: sub.roleMeta.icon,
            availability: subAvail,
            status: sub.visualStatus,
            tone: "cyan",
            progress: sub.visualStatus === "running" ? iterPct : undefined,
            waveIndex: sub.waveIndex,
            goalId: currentGoal.id,
            subtaskId: sub.id,
            roleProfile: sub.subtask.role_profile,
            parentIds,
            detail: {
              roleLabel: `${sub.roleMeta.label} · Vague ${sub.waveIndex + 1}`,
              statusLabel: subMeta.label,
              statusBadgeClass: subMeta.badgeClass,
              model: sub.effectiveModel,
              thinkingMode:
                sub.subtask.role_profile === "browser"
                  ? (browserRole?.thinking_mode ?? "medium")
                  : mainThinking,
              reason: sub.subtask.description || sub.subtask.instructions || subMeta.label,
              instructions: sub.subtask.instructions,
              result: sub.subtask.result,
              error: sub.subtask.error,
              lastTool: sub.lastTool,
              escalatedFrom: sub.escalatedFrom,
              runs: sub.subtask.runs,
              stats: [
                { label: "Tentative", value: `${sub.subtask.attempt}/${sub.subtask.max_attempts}` },
                {
                  label: "Itérations",
                  value: sub.maxIterations > 0 ? `${sub.iterations}/${sub.maxIterations}` : String(sub.iterations),
                },
                { label: "Jetons", value: sub.tokensTotal.toLocaleString("fr-FR") },
                { label: "Coût", value: `$${sub.costUsd.toFixed(4)}` },
              ],
            },
          });
        }

        for (const edge of topo.edges) {
          const fromId = scopeId(edge.fromId);
          const toId = scopeId(edge.toId);
          const toNode = nodes.find((n) => n.id === toId);
          const avail: EcosystemAvailability =
            edge.state === "active" || edge.state === "warning"
              ? "active"
              : edge.state === "failed"
                ? "inactive"
                : toNode?.availability ?? "potential";
          edges.push({
            id: `${fromId}->${toId}`,
            fromId,
            toId,
            availability: avail,
            state: edge.state,
            tone: edge.toId === VERIFIER_NODE_ID ? "mint" : "cyan",
          });
        }
      } else {
        for (const profile of STANDBY_SUBAGENT_PROFILES) {
          const subId = scopeId(`subrole:${profile.role}`);
          const subAvail: EcosystemAvailability =
            orchAvail === "inactive" ? "inactive" : "potential";
          const meta = availabilityMeta(subAvail);
          nodes.push({
            id: subId,
            kind: "worker",
            size: "worker",
            label: profile.label,
            subtitle: profile.subtitle,
            icon: profile.icon,
            availability: subAvail,
            status: "pending",
            tone: profile.tone,
            waveIndex: 0,
            goalId: currentGoal.id,
            roleProfile: profile.role,
            parentIds: [orchId],
            detail: {
              roleLabel: profile.subtitle,
              statusLabel: meta.label,
              statusBadgeClass: meta.badgeClass,
              model: "",
              reason: profile.description,
              stats: [{ label: "État", value: "Tissage du plan…" }],
            },
          });
          edges.push({
            id: `${orchId}->${subId}`,
            fromId: orchId,
            toId: subId,
            availability: subAvail,
            state: "idle",
            tone: profile.tone,
          });
        }
        edges.push({
          id: `${orchId}->${verifierId}`,
          fromId: orchId,
          toId: verifierId,
          availability: statusToAvailability(topo.verifier.visualStatus, emergencyStop),
          state: statusToEdgeState(statusToAvailability(topo.verifier.visualStatus, emergencyStop), topo.verifier.visualStatus),
          tone: "mint",
        });
      }

      // Nœud HOCS en bout de chaîne
      const verifStatus = topo.verifier.visualStatus;
      const verifAvail = statusToAvailability(verifStatus, emergencyStop);
      const verifMeta = SUBTASK_STATUS_META[verifStatus];
      const verifLabel =
        verifStatus === "completed"
          ? "Certifié HOCS"
          : verifStatus === "running"
            ? "Audit HOCS"
            : verifMeta.label;
      const lastWaveNodes = topo.waves[topo.waves.length - 1]?.nodes ?? [];
      const hocsParents =
        lastWaveNodes.length > 0 ? lastWaveNodes.map((n) => scopeId(n.id)) : [orchId];
      const criteriaTotal = topo.verifier.totalCriteriaCount;
      const criteriaVerified = topo.verifier.verifiedCount;

      const allCriteria = [
        ...currentGoal.success_criteria,
        ...currentGoal.verified_criteria.filter((c) => !currentGoal.success_criteria.includes(c)),
      ];
      const criteriaList = allCriteria.map((c) => ({
        label: c,
        verified: currentGoal.verified_criteria.includes(c),
      }));

      nodes.push({
        id: verifierId,
        kind: "verifier",
        size: "system",
        label: "HOCS",
        subtitle: verifLabel,
        icon: "shield",
        availability: verifAvail,
        status: verifStatus,
        tone: "mint",
        badgeText: criteriaTotal > 0 ? `${criteriaVerified}/${criteriaTotal}` : undefined,
        goalId: currentGoal.id,
        parentIds: hocsParents,
        detail: {
          roleLabel: "Head of Common Sense · Contrôle final",
          statusLabel: verifLabel,
          statusBadgeClass: verifMeta.badgeClass,
          model: hocsRole?.model || "gemini-4-neon",
          thinkingMode: hocsRole?.thinking_mode ?? "auto",
          reason: topo.verifier.summary,
          result: currentGoal.final_summary || undefined,
          criteria: criteriaList,
          stats: [{ label: "Statut", value: verifLabel }],
        },
      });
    }
  if (!hasActiveGeneralGoal) {
    // Orchestrateur central en veille + profils en veille (toujours visible même si seul Heartbeat tourne)
    const orchAvail: EcosystemAvailability =
      emergencyStop || !orchRole
        ? "inactive"
        : liveWorkers.length > 0
          ? "active"
          : "potential";
    const orchMeta = availabilityMeta(orchAvail);

    nodes.push({
      id: ORCHESTRATOR_NODE_ID,
      kind: "orchestrator",
      size: "orchestrator",
      label: "Orchestrateur",
      subtitle: "Planification & DAG",
      icon: "workflow",
      availability: orchAvail,
      status: orchAvail === "active" ? "running" : "pending",
      tone: "indigo",
      parentIds: [MAIN_AGENT_NODE_ID],
      detail: {
        roleLabel: "Orchestrateur autonome",
        statusLabel: orchMeta.label,
        statusBadgeClass: orchMeta.badgeClass,
        model: orchRole?.model ?? "gemini-4-argon",
        thinkingMode: orchRole?.thinking_mode ?? "auto",
        reason:
          orchAvail === "inactive"
            ? emergencyStop
              ? "Arrêt d'urgence actif."
              : "Rôle orchestrateur non configuré."
            : "En veille : prêt à décomposer un objectif lancé via /goal.",
        stats: [
          { label: "Politique", value: input.autonomyPolicy?.mode || "supervised" },
        ],
      },
    });
    edges.push({
      id: `${MAIN_AGENT_NODE_ID}->${ORCHESTRATOR_NODE_ID}`,
      fromId: MAIN_AGENT_NODE_ID,
      toId: ORCHESTRATOR_NODE_ID,
      availability: orchAvail,
      state: statusToEdgeState(orchAvail),
      tone: "indigo",
    });

    for (const profile of STANDBY_SUBAGENT_PROFILES) {
      const matchingLive = liveWorkers.find((w) => w.role_profile === profile.role);
      const isLive =
        matchingLive && (matchingLive.status === "running" || matchingLive.status === "retrying");
      const subAvail: EcosystemAvailability =
        orchAvail === "inactive" ? "inactive" : isLive ? "active" : "potential";
      const subMeta = availabilityMeta(subAvail);
      const subId = `subrole:${profile.role}`;

      nodes.push({
        id: subId,
        kind: "worker",
        size: "worker",
        label: profile.label,
        subtitle: profile.subtitle,
        icon: profile.icon,
        availability: subAvail,
        status: isLive ? "running" : "pending",
        tone: profile.tone,
        waveIndex: 0,
        goalId: ORCHESTRATOR_NODE_ID,
        roleProfile: profile.role,
        parentIds: [ORCHESTRATOR_NODE_ID],
        detail: {
          roleLabel: `Sous-agent · ${profile.subtitle}`,
          statusLabel: subMeta.label,
          statusBadgeClass: subMeta.badgeClass,
          model: matchingLive?.model || "",
          thinkingMode:
            profile.role === "browser"
              ? (browserRole?.thinking_mode ?? "medium")
              : mainThinking,
          reason: subAvail === "inactive" ? "Orchestrateur inactif." : profile.description,
          stats: [{ label: "Profil", value: profile.role }],
        },
      });
      edges.push({
        id: `${ORCHESTRATOR_NODE_ID}->${subId}`,
        fromId: ORCHESTRATOR_NODE_ID,
        toId: subId,
        availability: subAvail,
        state: statusToEdgeState(subAvail),
        tone: profile.tone,
      });
    }
  }

  if (!hasActiveHeartbeatGoal) {
    // Orchestrateur dédié SaaS Heartbeat (toujours visible sur la carte Agents, même en mode Goal)
    const hbStatus = input.heartbeatStatus ?? null;
    const hbProdOk = Boolean(hbStatus?.environments.prod.configured);
    const hbLocalOk = Boolean(hbStatus?.environments.local.configured);
    const hbConfigured = hbProdOk || hbLocalOk;
    const hbRunningTool = hasPendingToolMatching(input.pendingTools, ["heartbeat"]);
    const hbLiveWorker = liveWorkers.find((w) => w.role_profile === "heartbeat_ops");
    const hbIsLive =
      hbRunningTool ||
      Boolean(hbLiveWorker && (hbLiveWorker.status === "running" || hbLiveWorker.status === "retrying"));
    const hbAvail: EcosystemAvailability =
      emergencyStop || !orchRole
        ? "inactive"
        : hbIsLive
          ? "active"
          : "potential";
    const hbMeta = availabilityMeta(hbAvail);
    const hbEnvSummary = [
      hbProdOk ? "prod" : null,
      hbLocalOk ? "local" : null,
    ]
      .filter(Boolean)
      .join(" · ");

    nodes.push({
      id: HEARTBEAT_ORCHESTRATOR_NODE_ID,
      kind: "orchestrator",
      size: "orchestrator",
      label: "Orchestrateur Heartbeat",
      subtitle: hbConfigured ? `SaaS · ${hbEnvSummary}` : "SaaS Heartbeat · À configurer",
      icon: "workflow",
      availability: hbAvail,
      status: hbIsLive ? "running" : "pending",
      tone: "rose",
      goalId: HEARTBEAT_ORCHESTRATOR_NODE_ID,
      parentIds: [MAIN_AGENT_NODE_ID],
      detail: {
        roleLabel: "Orchestrateur SaaS Heartbeat",
        statusLabel: hbMeta.label,
        statusBadgeClass: hbMeta.badgeClass,
        model: orchRole?.model ?? "gemini-4-argon",
        thinkingMode: orchRole?.thinking_mode ?? "auto",
        reason: hbConfigured
          ? "Pilote Ops, Business/Stripe, Engineering et Support de Heartbeat. Clique pour lancer une mission."
          : "Prêt à orchestrer Heartbeat. Configure HEARTBEAT_PROD_* ou HEARTBEAT_LOCAL_* dans .env pour activer les sondes Supabase.",
        stats: [
          { label: "Env. par défaut", value: hbStatus?.default_env ?? "prod" },
          { label: "Prod", value: hbProdOk ? "Configuré" : "Non configuré" },
          { label: "Local", value: hbLocalOk ? "Configuré" : "Non configuré" },
          { label: "Watchdog 5m", value: hbStatus?.watch_enabled ? "Actif" : "Opt-in (off)" },
        ],
      },
    });
    edges.push({
      id: `${MAIN_AGENT_NODE_ID}->${HEARTBEAT_ORCHESTRATOR_NODE_ID}`,
      fromId: MAIN_AGENT_NODE_ID,
      toId: HEARTBEAT_ORCHESTRATOR_NODE_ID,
      availability: hbAvail,
      state: statusToEdgeState(hbAvail),
      tone: "rose",
    });

    const hbSubId = "subrole:heartbeat_ops";
    const hbSubAvail: EcosystemAvailability =
      hbAvail === "inactive" ? "inactive" : hbIsLive ? "active" : "potential";
    const hbSubMeta = availabilityMeta(hbSubAvail);
    nodes.push({
      id: hbSubId,
      kind: "worker",
      size: "worker",
      label: "Heartbeat Ops",
      subtitle: "Santé, incidents & KPIs",
      icon: "zap",
      availability: hbSubAvail,
      status: hbIsLive ? "running" : "pending",
      tone: "rose",
      waveIndex: 0,
      goalId: HEARTBEAT_ORCHESTRATOR_NODE_ID,
      roleProfile: "heartbeat_ops",
      parentIds: [HEARTBEAT_ORCHESTRATOR_NODE_ID],
      detail: {
        roleLabel: "Sous-agent · Heartbeat Ops & Business",
        statusLabel: hbSubMeta.label,
        statusBadgeClass: hbSubMeta.badgeClass,
        model: hbLiveWorker?.model || "",
        thinkingMode: mainThinking,
        reason:
          "Diagnostic autonome (santé, incidents, outbox, KPIs Stripe) ; toute action d'écriture exige une approbation.",
        stats: [{ label: "Profil", value: "heartbeat_ops" }],
      },
    });
    edges.push({
      id: `${HEARTBEAT_ORCHESTRATOR_NODE_ID}->${hbSubId}`,
      fromId: HEARTBEAT_ORCHESTRATOR_NODE_ID,
      toId: hbSubId,
      availability: hbSubAvail,
      state: statusToEdgeState(hbSubAvail),
      tone: "rose",
    });
  }

  // Agent dédié au Bot de Trading (toujours visible sur la carte Agents, comme Heartbeat)
  const trStatus = input.tradingStatus ?? null;
  const trConfigured = Boolean(trStatus?.configured);
  const trWebhookOk = Boolean(trStatus?.webhook_configured);
  const trRunningTool = hasPendingToolMatching(input.pendingTools, ["trading"]);
  const trAlertActive = input.alerts.some(
    (a) =>
      a.status === "sent" &&
      (`${a.reason} ${a.message}`).toLowerCase().includes("traderbot")
  );
  const trIsLive = trRunningTool || trAlertActive;
  const trAvail: EcosystemAvailability = emergencyStop
    ? "inactive"
    : trIsLive
      ? "active"
      : "potential";
  const trMeta = availabilityMeta(trAvail);
  const trLatestCycle = trStatus?.latest_active_cycle ?? trStatus?.latest_cycle ?? null;
  const trSessionDate =
    typeof trLatestCycle?.session_date === "string" ? trLatestCycle.session_date : "";
  const trOrdersCount = Array.isArray(trLatestCycle?.orders) ? trLatestCycle.orders.length : 0;
  const trHaltsCount = Array.isArray(trLatestCycle?.halts) ? trLatestCycle.halts.length : 0;
  const trEquityRaw =
    trStatus?.state && typeof trStatus.state.equity === "number"
      ? trStatus.state.equity
      : typeof trLatestCycle?.equity === "number"
        ? trLatestCycle.equity
        : null;

  nodes.push({
    id: TRADING_ORCHESTRATOR_NODE_ID,
    kind: "orchestrator",
    size: "orchestrator",
    label: "Agent TraderBot",
    subtitle: trConfigured
      ? trSessionDate
        ? `Cycle · ${trSessionDate}`
        : "Résultats & cycles"
      : "Bot trading · En veille",
    icon: "zap",
    availability: trAvail,
    status: trIsLive ? "running" : "pending",
    tone: "amber",
    goalId: TRADING_ORCHESTRATOR_NODE_ID,
    parentIds: [MAIN_AGENT_NODE_ID],
    detail: {
      roleLabel: "Agent Bot de Trading",
      statusLabel: trMeta.label,
      statusBadgeClass: trMeta.badgeClass,
      model: orchRole?.model ?? "gemini-4-argon",
      thinkingMode: orchRole?.thinking_mode ?? "auto",
      reason: trConfigured
        ? "Suit les cycles, positions, PnL, ordres et alertes du TraderBot local et remonte les résultats à Jarvis."
        : "Prêt à suivre le TraderBot local (webhook /api/webhooks/trading et état TRADER_STATE_DIR).",
      stats: [
        { label: "État local", value: trConfigured ? "Connecté" : "En attente" },
        { label: "Webhook", value: trWebhookOk ? "Actif" : "Non configuré" },
        ...(trEquityRaw !== null
          ? [{ label: "Équité", value: `${trEquityRaw.toLocaleString("fr-FR")} $` }]
          : []),
        ...(trSessionDate
          ? [{ label: "Dernier cycle", value: `${trSessionDate} (${trOrdersCount} ordre(s))` }]
          : []),
        ...(trHaltsCount > 0 ? [{ label: "Halts", value: String(trHaltsCount) }] : []),
      ],
    },
  });
  edges.push({
    id: `${MAIN_AGENT_NODE_ID}->${TRADING_ORCHESTRATOR_NODE_ID}`,
    fromId: MAIN_AGENT_NODE_ID,
    toId: TRADING_ORCHESTRATOR_NODE_ID,
    availability: trAvail,
    state: statusToEdgeState(trAvail),
    tone: "amber",
  });

  const trSubId = "subrole:trading_reports";
  const trSubAvail: EcosystemAvailability =
    trAvail === "inactive" ? "inactive" : trIsLive ? "active" : "potential";
  const trSubMeta = availabilityMeta(trSubAvail);
  nodes.push({
    id: trSubId,
    kind: "worker",
    size: "worker",
    label: "Résultats & Alertes",
    subtitle: "Cycles, ordres & PnL",
    icon: "bell",
    availability: trSubAvail,
    status: trIsLive ? "running" : "pending",
    tone: "amber",
    waveIndex: 0,
    goalId: TRADING_ORCHESTRATOR_NODE_ID,
    roleProfile: "trading_reports",
    parentIds: [TRADING_ORCHESTRATOR_NODE_ID],
    detail: {
      roleLabel: "Sous-agent · Communication TraderBot",
      statusLabel: trSubMeta.label,
      statusBadgeClass: trSubMeta.badgeClass,
      model: "",
      reason:
        "Reçoit les webhooks trading (cycles, ordres, halts), lit l'état du portefeuille via trading_status et synthétise les résultats.",
      stats: [
        { label: "Outil", value: "trading_status" },
        { label: "Webhook", value: "/api/webhooks/trading" },
      ],
    },
  });
  edges.push({
    id: `${TRADING_ORCHESTRATOR_NODE_ID}->${trSubId}`,
    fromId: TRADING_ORCHESTRATOR_NODE_ID,
    toId: trSubId,
    availability: trSubAvail,
    state: statusToEdgeState(trSubAvail),
    tone: "amber",
  });

  // Sous-agent Général du modèle conversationnel (même niveau que les orchestrateurs autour de Jarvis)
  const genSubRole = deepRole ?? orchRole;
  const genSubLives = liveWorkers.filter(
    (w) =>
      w.role_profile === "general_subagent" &&
      (w.status === "running" || w.status === "retrying")
  );
  const genSubBusy =
    genSubLives.length > 0 ||
    hasPendingToolMatching(input.pendingTools, [
      "delegate_subagent",
      "delegate_subagents",
    ]);
  const genSubAvail: EcosystemAvailability =
    emergencyStop || !genSubRole ? "inactive" : genSubBusy ? "active" : "potential";
  const genSubMeta = availabilityMeta(genSubAvail);

  nodes.push({
    id: GENERAL_SUBAGENT_NODE_ID,
    kind: "orchestrator",
    size: "orchestrator",
    label: "Sous-agent Général",
    subtitle:
      genSubLives.length > 1
        ? `${genSubLives.length} tâches en parallèle`
        : genSubLives[0]
          ? genSubLives[0].title
          : "Tâches intermédiaires",
    icon: "zap",
    availability: genSubAvail,
    status: genSubBusy ? "running" : "pending",
    tone: "emerald",
    goalId: GENERAL_SUBAGENT_NODE_ID,
    roleProfile: "general_subagent",
    parentIds: [MAIN_AGENT_NODE_ID],
    detail: {
      roleLabel: "Sous-agent Général (délégation directe)",
      statusLabel: genSubMeta.label,
      statusBadgeClass: genSubMeta.badgeClass,
      model: genSubRole?.model ?? "gemini-4-hydrogen",
      thinkingMode: genSubRole?.thinking_mode ?? input.thinkingMode,
      reason:
        "Exécute les tâches intermédiaires déléguées par l'agent principal (delegate_subagent / delegate_subagents), trop légères pour un orchestrateur complet mais trop lourdes pour un tour direct.",
      activeTasks: genSubLives.map((ls) => ({
        id: ls.run_id,
        title: ls.title,
        status: ls.status,
        model: ls.model || undefined,
        lastTool: ls.last_tool || undefined,
        error: ls.error,
      })),
      stats: [
        { label: "Outils", value: "delegate_subagent(s)" },
        { label: "Rôle", value: genSubRole?.role ?? "deep" },
        ...(genSubLives.length > 0
          ? [{ label: "Actifs", value: String(genSubLives.length) }]
          : []),
      ],
    },
  });
  edges.push({
    id: `${MAIN_AGENT_NODE_ID}->${GENERAL_SUBAGENT_NODE_ID}`,
    fromId: MAIN_AGENT_NODE_ID,
    toId: GENERAL_SUBAGENT_NODE_ID,
    availability: genSubAvail,
    state: statusToEdgeState(genSubAvail),
    tone: "emerald",
  });

  // Agent CEO (Venture Studio) intégré directement sur la map d'agents
  const ceoOv = input.ventureOverview ?? null;
  const ceoStatus = ceoOv?.ceo_status ?? "idle";
  const ceoActiveCount = ceoOv?.active_ventures_count ?? 0;
  const ceoMaxVentures = ceoOv?.config?.max_active_ventures ?? 3;
  const ceoTotalRev = ceoOv?.total_revenue_eur ?? 0;
  const ceoTotalCost = ceoOv?.total_llm_cost_usd ?? 0;
  const ceoStopLoss = ceoOv?.config?.portfolio_stop_loss_usd ?? 25;
  const ceoAllVentures = ceoOv?.ventures ?? [];
  const ceoActiveVentures = ceoAllVentures.filter(
    (v) => v.status !== "killed" && v.status !== "paused"
  );
  const ceoIsRunning = ceoStatus === "active" || ceoActiveVentures.length > 0;
  const ceoAvail: EcosystemAvailability = emergencyStop
    ? "inactive"
    : ceoStatus === "active"
      ? "active"
      : ceoStatus === "paused"
        ? "inactive"
        : "potential";
  const ceoStatusText =
    ceoStatus === "active" ? "Actif" : ceoStatus === "paused" ? "En pause" : "En veille";
  const ceoBadgeClass =
    ceoStatus === "active"
      ? "badge badge--ok"
      : ceoStatus === "paused"
        ? "badge badge--warn"
        : "badge badge--info";

  const ceoParents = [MAIN_AGENT_NODE_ID];
  nodes.push({
    id: CEO_ORCHESTRATOR_NODE_ID,
    kind: "orchestrator",
    size: "orchestrator",
    label: "Agent CEO",
    subtitle: `${ceoActiveCount}/${ceoMaxVentures} ventures · ${ceoTotalRev.toFixed(2)} €`,
    icon: "crown",
    availability: ceoAvail,
    status: ceoIsRunning ? "running" : "pending",
    tone: "violet",
    badgeText: ceoStatusText,
    goalId: CEO_ORCHESTRATOR_NODE_ID,
    parentIds: ceoParents,
    detail: {
      roleLabel: `Venture Studio · ${ceoStatusText}`,
      statusLabel: ceoStatusText,
      statusBadgeClass: ceoBadgeClass,
      model: ceoOv?.ceo_model || orchRole?.model || "gemini-4-argon",
      thinkingMode: orchRole?.thinking_mode ?? "auto",
      reason:
        ceoOv?.pause_reason ||
        "Supervise les ventures autonomes (spawn, pivot, kill, scale) selon les seuils Python-first.",
      stats: [
        { label: "Ventures", value: `${ceoActiveCount} / ${ceoMaxVentures}` },
        { label: "Revenu", value: `${ceoTotalRev.toFixed(2)} €` },
        { label: "Coût LLM", value: `$${ceoTotalCost.toFixed(2)} / $${ceoStopLoss.toFixed(2)}` },
      ],
    },
  });
  edges.push({
    id: `${MAIN_AGENT_NODE_ID}->${CEO_ORCHESTRATOR_NODE_ID}`,
    fromId: MAIN_AGENT_NODE_ID,
    toId: CEO_ORCHESTRATOR_NODE_ID,
    availability: ceoAvail,
    state: statusToEdgeState(ceoAvail, ceoIsRunning ? "running" : "pending"),
    tone: "violet",
  });

  if (ceoActiveVentures.length > 0) {
    for (const v of ceoActiveVentures) {
      const vNodeId = `${CEO_VENTURE_NODE_PREFIX}${v.id}`;
      const vAvail: EcosystemAvailability = emergencyStop
        ? "inactive"
        : v.status === "scaling" || v.status === "building" || v.status === "measuring"
          ? "active"
          : "potential";
      const vVisualStatus: AgentVisualStatus =
        v.status === "scaling" || v.status === "building" || v.status === "measuring"
          ? "running"
          : "pending";
      nodes.push({
        id: vNodeId,
        kind: "worker",
        size: "worker",
        label: v.name,
        subtitle: `${v.status} · ${v.revenue_eur.toFixed(2)} €`,
        icon: "target",
        availability: vAvail,
        status: vVisualStatus,
        tone: v.status === "scaling" ? "emerald" : "violet",
        waveIndex: 0,
        goalId: CEO_ORCHESTRATOR_NODE_ID,
        ventureId: v.id,
        parentIds: [CEO_ORCHESTRATOR_NODE_ID],
        detail: {
          roleLabel: `Venture · ${v.venture_type}`,
          statusLabel: v.status,
          statusBadgeClass: v.status === "scaling" ? "badge badge--ok" : "badge badge--info",
          model: ceoOv?.ceo_model || "",
          reason: v.thesis || "Venture autonome pilotée par le CEO.",
          stats: [
            { label: "Visiteurs", value: String(v.visitors) },
            { label: "Ventes", value: String(v.paid_orders) },
            { label: "Revenu", value: `${v.revenue_eur.toFixed(2)} €` },
            {
              label: "Coût LLM",
              value: `$${v.llm_cost_usd.toFixed(2)} / $${v.allocated_llm_budget_usd.toFixed(2)}`,
            },
          ],
        },
      });
      edges.push({
        id: `${CEO_ORCHESTRATOR_NODE_ID}->${vNodeId}`,
        fromId: CEO_ORCHESTRATOR_NODE_ID,
        toId: vNodeId,
        availability: vAvail,
        state: statusToEdgeState(vAvail, vVisualStatus),
        tone: v.status === "scaling" ? "emerald" : "violet",
      });
    }
  } else {
    const portAvail: EcosystemAvailability =
      ceoAvail === "inactive" ? "inactive" : ceoIsRunning ? "active" : "potential";
    const portMeta = availabilityMeta(portAvail);
    nodes.push({
      id: CEO_PORTFOLIO_NODE_ID,
      kind: "worker",
      size: "worker",
      label: "Portefeuille & Décisions",
      subtitle: "0 venture active",
      icon: "layers",
      availability: portAvail,
      status: ceoIsRunning ? "running" : "pending",
      tone: "violet",
      waveIndex: 0,
      goalId: CEO_ORCHESTRATOR_NODE_ID,
      roleProfile: "ceo_portfolio",
      parentIds: [CEO_ORCHESTRATOR_NODE_ID],
      detail: {
        roleLabel: "Portefeuille Venture Studio",
        statusLabel: portMeta.label,
        statusBadgeClass: portMeta.badgeClass,
        model: "",
        reason: "Affiche les ventures actives, plafonds du studio et décisions récentes du CEO.",
        stats: [
          { label: "Ventures actives", value: "0" },
          { label: "Décisions", value: String(ceoOv?.recent_decisions?.length ?? 0) },
        ],
      },
    });
    edges.push({
      id: `${CEO_ORCHESTRATOR_NODE_ID}->${CEO_PORTFOLIO_NODE_ID}`,
      fromId: CEO_ORCHESTRATOR_NODE_ID,
      toId: CEO_PORTFOLIO_NODE_ID,
      availability: portAvail,
      state: statusToEdgeState(portAvail),
      tone: "violet",
    });
  }

  const nodesById: Record<string, SceneNode> = {};
  const counts = { active: 0, potential: 0, inactive: 0 };
  for (const node of nodes) {
    nodesById[node.id] = node;
    counts[node.availability] += 1;
  }

  return { nodes, nodesById, edges, focusGoal: goal, counts };
}

/**
 * Calcule la géométrie circulaire (en graphes radiaux) en coordonnées monde :
 * - Agent principal au centre exact (0, 0)
 * - Agents système répartis tout autour (360°) dans les secteurs libres
 * - Orchestrateurs répartis en cercle autour du centre, chacun au cœur de son propre
 *   graphe circulaire de sous-agents (anneaux concentriques par vague) + HOCS en périphérie
 */
export function layoutAgentScene(scene: AgentScene): LaidOutScene {
  const positionsById: Record<string, PositionedSceneNode> = {};
  const positioned: PositionedSceneNode[] = [];

  const alignFromAngle = (angle: number): PositionedSceneNode["labelAlign"] => {
    const sin = Math.sin(angle);
    const cos = Math.cos(angle);
    if (Math.abs(sin) > 0.72) return sin < 0 ? "top" : "bottom";
    return cos < 0 ? "left" : "right";
  };

  const place = (
    node: SceneNode,
    x: number,
    y: number,
    weight: number,
    labelAlign: PositionedSceneNode["labelAlign"]
  ) => {
    const item: PositionedSceneNode = {
      node,
      x: round1(x),
      y: round1(y),
      weight,
      labelAlign,
    };
    positionsById[node.id] = item;
    positioned.push(item);
  };

  // 1. Agent principal au centre exact (0, 0)
  const mainNode = scene.nodesById[MAIN_AGENT_NODE_ID];
  if (mainNode) {
    place(mainNode, 0, 0, 0.15, "bottom");
  }

  // 2. Préparation des clusters circulaires par orchestrateur
  const systemNodes = scene.nodes.filter((n) => n.kind === "system");
  const orchestratorNodes = scene.nodes.filter((n) => n.kind === "orchestrator");
  const workerNodes = scene.nodes.filter((n) => n.kind === "worker");
  const verifierNodes = scene.nodes.filter((n) => n.kind === "verifier");

  const baseWaveRadius = 96;
  const waveStep = 98;

  const orchCount = orchestratorNodes.length;
  const sectorAngle = orchCount > 0 ? (Math.PI * 2) / orchCount : Math.PI * 2;
  const sysRadius = 152;
  const orchRingRadius = orchCount >= 5 ? 365 : orchCount >= 4 ? 340 : 305;

  const clusters = orchestratorNodes.map((orch) => {
    const gid = orch.goalId ?? orch.id;
    const clusterWorkers =
      orchestratorNodes.length <= 1
        ? workerNodes
        : workerNodes.filter((w) => w.goalId === gid);
    const clusterVerifier =
      orchestratorNodes.length <= 1
        ? verifierNodes[0]
        : verifierNodes.find((v) => v.goalId === gid);

    const waveMap = new Map<number, SceneNode[]>();
    for (const w of clusterWorkers) {
      const idx = w.waveIndex ?? 0;
      const list = waveMap.get(idx) ?? [];
      list.push(w);
      waveMap.set(idx, list);
    }
    const sortedWaveIndices = Array.from(waveMap.keys()).sort((a, b) => a - b);
    const totalClusterWorkers = clusterWorkers.length;
    const isLargeCluster =
      totalClusterWorkers > 6 || sortedWaveIndices.length > 1 || Boolean(clusterVerifier);

    // Pour un petit groupe en veille (<= 5 nœuds), on peut entourer l'orchestrateur sur 250°
    // sans sortir de son disque local. Pour un objectif actif dense, on reste strictement
    // dans son secteur angulaire vers l'extérieur afin de ne jamais croiser les voisins ni Jarvis.
    const maxSafeArc =
      orchCount >= 2 ? Math.min(Math.PI * 0.92, sectorAngle * 0.86) : Math.PI * 1.4;
    const maxNodesPerRing = isLargeCluster ? 4 : 6;

    const rings: Array<{ nodes: SceneNode[]; radius: number; arcSpan: number }> = [];
    let currentRadius = baseWaveRadius;
    for (const waveIdx of sortedWaveIndices) {
      const group = [...(waveMap.get(waveIdx) ?? [])];
      for (let start = 0; start < group.length; start += maxNodesPerRing) {
        const chunk = group.slice(start, start + maxNodesPerRing);
        const arcSpan = isLargeCluster ? maxSafeArc : Math.PI * 1.38;
        const minLabelRadius =
          chunk.length > 1 ? ((chunk.length - 1) * 118) / arcSpan : baseWaveRadius;
        const r = Math.max(currentRadius, minLabelRadius);
        rings.push({ nodes: chunk, radius: r, arcSpan });
        currentRadius = r + waveStep;
      }
    }

    const verifRadius = clusterVerifier
      ? rings.length > 0
        ? rings[rings.length - 1].radius + waveStep
        : baseWaveRadius
      : 0;

    return {
      orch,
      rings,
      clusterVerifier,
      verifRadius,
    };
  });

  // 3. Placement des orchestrateurs sur un cercle proche de (0, 0) :
  //    chaque orchestrateur reste près de Jarvis et ses sous-agents s'organisent en anneaux sans chevauchement.
  clusters.forEach((cluster, orchIdx) => {
    const orchAngle = orchCount > 0 ? (orchIdx / orchCount) * Math.PI * 2 : 0;
    const ox = Math.cos(orchAngle) * orchRingRadius;
    const oy = Math.sin(orchAngle) * orchRingRadius;
    const orchSin = Math.sin(orchAngle);
    const orchAlign: PositionedSceneNode["labelAlign"] =
      Math.abs(orchSin) > 0.7 ? (orchSin < 0 ? "bottom" : "top") : "bottom";
    place(cluster.orch, ox, oy, 0.35, orchAlign);

    cluster.rings.forEach((ring, ringIdx) => {
      const count = ring.nodes.length;
      if (count === 1) {
        const a = orchAngle;
        place(
          ring.nodes[0],
          ox + Math.cos(a) * ring.radius,
          oy + Math.sin(a) * ring.radius,
          1.0,
          alignFromAngle(a)
        );
        return;
      }
      const halfSpan = ring.arcSpan / 2;
      const stagger =
        ringIdx % 2 === 1 && count > 2 ? (ring.arcSpan / (count - 1)) * 0.16 : 0;
      ring.nodes.forEach((node, k) => {
        const t = k / (count - 1);
        const a = orchAngle - halfSpan + t * ring.arcSpan + stagger;
        const wx = ox + Math.cos(a) * ring.radius;
        const wy = oy + Math.sin(a) * ring.radius;
        place(node, wx, wy, 1.0, alignFromAngle(a));
      });
    });

    if (cluster.clusterVerifier) {
      const vx = ox + Math.cos(orchAngle) * cluster.verifRadius;
      const vy = oy + Math.sin(orchAngle) * cluster.verifRadius;
      place(cluster.clusterVerifier, vx, vy, 0.45, alignFromAngle(orchAngle));
    }
  });

  // 4. Agents système répartis tout autour du centre dans les secteurs entre orchestrateurs
  if (systemNodes.length > 0) {
    if (orchCount === 0) {
      systemNodes.forEach((node, idx) => {
        const angle = (idx / systemNodes.length) * Math.PI * 2;
        place(
          node,
          Math.cos(angle) * sysRadius,
          Math.sin(angle) * sysRadius,
          0.55,
          alignFromAngle(angle)
        );
      });
    } else {
      const sectorSpan = (Math.PI * 2) / orchCount;
      const buckets: SceneNode[][] = Array.from({ length: orchCount }, () => []);
      systemNodes.forEach((node, idx) => {
        buckets[idx % orchCount].push(node);
      });

      buckets.forEach((bucket, sectorIdx) => {
        if (bucket.length === 0) return;
        const sectorStart = sectorIdx * sectorSpan;
        const sectorEnd = (sectorIdx + 1) * sectorSpan;
        const margin = Math.min(sectorSpan * 0.28, 0.48);
        const usableStart = sectorStart + margin;
        const usableEnd = sectorEnd - margin;

        bucket.forEach((node, j) => {
          const angle =
            bucket.length === 1
              ? (usableStart + usableEnd) / 2
              : usableStart + (j / (bucket.length - 1)) * (usableEnd - usableStart);
          place(
            node,
            Math.cos(angle) * sysRadius,
            Math.sin(angle) * sysRadius,
            0.55,
            alignFromAngle(angle)
          );
        });
      });
    }
  }

  // 5. Passe anti-chevauchement sur les travailleurs/HOCS (nœud + libellé 152×36)
  const adjustable = positioned.filter(
    (p) => p.node.kind === "worker" || p.node.kind === "verifier"
  );
  const estimateBox = (p: PositionedSceneNode) => {
    const r = p.node.size === "orchestrator" ? 37 : 20;
    const lw = 156;
    const lh = 36;
    let l = p.x - r;
    let right = p.x + r;
    let t = p.y - r;
    let b = p.y + r;
    if (p.labelAlign === "top") {
      l = Math.min(l, p.x - lw / 2);
      right = Math.max(right, p.x + lw / 2);
      t = Math.min(t, p.y - r - 6 - lh);
    } else if (p.labelAlign === "bottom") {
      l = Math.min(l, p.x - lw / 2);
      right = Math.max(right, p.x + lw / 2);
      b = Math.max(b, p.y + r + 6 + lh);
    } else if (p.labelAlign === "left") {
      l = Math.min(l, p.x - r - 8 - lw);
      t = Math.min(t, p.y - lh / 2);
      b = Math.max(b, p.y + lh / 2);
    } else {
      right = Math.max(right, p.x + r + 8 + lw);
      t = Math.min(t, p.y - lh / 2);
      b = Math.max(b, p.y + lh / 2);
    }
    return { l, r: right, t, b };
  };
  for (let pass = 0; pass < 6; pass++) {
    let moved = false;
    for (let i = 0; i < adjustable.length; i++) {
      for (let j = i + 1; j < adjustable.length; j++) {
        const a = adjustable[i];
        const b = adjustable[j];
        const ba = estimateBox(a);
        const bb = estimateBox(b);
        const ox = Math.min(ba.r, bb.r) - Math.max(ba.l, bb.l);
        const oy = Math.min(ba.b, bb.b) - Math.max(ba.t, bb.t);
        if (ox > 4 && oy > 4) {
          const push = (Math.min(ox, oy) + 10) * 0.55;
          const dx = b.x - a.x;
          const dy = b.y - a.y;
          const dist = Math.hypot(dx, dy) || 1;
          const stepX = (dx / dist) * push;
          const stepY = (dy / dist) * push;
          // Évite de repousser un nœud vers l'intérieur (sur son orchestrateur ou sur Jarvis)
          const rA = Math.hypot(a.x, a.y);
          const rANew = Math.hypot(a.x - stepX, a.y - stepY);
          if (rANew >= rA) {
            a.x = round1(a.x - stepX);
            a.y = round1(a.y - stepY);
            b.x = round1(b.x + stepX);
            b.y = round1(b.y + stepY);
          } else {
            b.x = round1(b.x + stepX * 1.6);
            b.y = round1(b.y + stepY * 1.6);
          }
          moved = true;
        }
      }
    }
    if (!moved) break;
  }

  // 6. Arêtes Bézier radiales (dans toutes les directions autour des cercles)
  const edges: PositionedSceneEdge[] = [];
  for (const edge of scene.edges) {
    const fromPt = positionsById[edge.fromId];
    const toPt = positionsById[edge.toId];
    if (!fromPt || !toPt) continue;
    edges.push({
      edge,
      d: buildCubicBezierPath({ x: fromPt.x, y: fromPt.y }, { x: toPt.x, y: toPt.y }, "radial"),
    });
  }

  // 7. Boîte englobante pour fitToContent
  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  for (const p of positioned) {
    if (p.x < minX) minX = p.x;
    if (p.y < minY) minY = p.y;
    if (p.x > maxX) maxX = p.x;
    if (p.y > maxY) maxY = p.y;
  }
  if (!Number.isFinite(minX)) {
    minX = -200;
    minY = -200;
    maxX = 200;
    maxY = 200;
  }

  return {
    scene,
    nodes: positioned,
    positionsById,
    edges,
    bounds: {
      minX: minX - 110,
      minY: minY - 84,
      maxX: maxX + 120,
      maxY: maxY + 96,
    },
  };
}
