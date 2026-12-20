import {
  CEO_ORCHESTRATOR_NODE_ID,
  CEO_PORTFOLIO_NODE_ID,
  GENERAL_SUBAGENT_NODE_ID,
  HEARTBEAT_ORCHESTRATOR_NODE_ID,
  MAIN_AGENT_NODE_ID,
  TIKTOK_AGENT_NODE_ID,
  TRADING_ORCHESTRATOR_NODE_ID,
  type AgentScene,
  type AgentSceneInput,
  isCeoGoalRecord,
  isHeartbeatGoalRecord,
  type SceneNode,
} from "./agentScene";
import { ORCHESTRATOR_NODE_ID, getAgentRoleMeta } from "./goalTopology";
import type { GoalRecord, TikTokProject } from "../types/generated";
import { MISSED_LABEL, RUN_LABELS } from "./tiktokStudio";

export type AgentFamily =
  | "jarvis"
  | "cap"
  | "mission"
  | "business"
  | "video"
  | "heartbeat"
  | "trading";
export type DisplayState =
  | "run"
  | "ask"
  | "blocked"
  | "done"
  | "wait"
  | "skipped"
  | "ready"
  | "unconfigured"
  | "paused"
  | "checking"
  | "unknown";
export type LinkStyle = "plain" | "dashed" | "active" | "done";
export type QueryState = "loading" | "error" | "ready";

export interface DisplayInput extends AgentSceneInput {
  sources: Record<"models" | "mcp" | "heartbeat" | "trading" | "tiktok" | "ventures", QueryState>;
}

export interface NodeDisplay {
  name: string;
  fullName: string;
  role: string;
  family: AgentFamily;
  level: 0 | 1 | 2;
  state: DisplayState;
  stateText: string;
  link: LinkStyle;
  progress?: number; // 0..100
}

export const FAMILIES: Record<AgentFamily, { label: string; hue: number }> = {
  jarvis: { label: "Jarvis", hue: 228 },
  cap: { label: "Capacités", hue: 178 },
  mission: { label: "Mission", hue: 258 },
  business: { label: "Business", hue: 305 },
  video: { label: "Vidéo", hue: 350 },
  heartbeat: { label: "Heartbeat", hue: 48 },
  trading: { label: "Trading", hue: 98 },
};

const MAX_NAME_LENGTH = 24;
const RECENT_FINISH_MS = 5 * 60_000;
const WAITING_STATUSES = new Set<GoalRecord["status"]>([
  "waiting_user",
  "waiting_approval",
  "paused_budget",
]);
const ACTIVE_STATUSES = new Set<GoalRecord["status"]>(["planning", "running", "verifying"]);

interface Identity {
  name: string;
  family: AgentFamily;
  level: 0 | 1 | 2;
  role: string;
}

const FIXED: Record<string, Identity> = {
  [MAIN_AGENT_NODE_ID]: {
    name: "Jarvis",
    family: "jarvis",
    level: 0,
    role: "Il te parle, répartit le travail et te rend le résultat.",
  },
  "agent:memory": {
    name: "Mémoire",
    family: "cap",
    level: 2,
    role: "Retient ce que tu lui confies et le retrouve au bon moment.",
  },
  "agent:vision": {
    name: "Vision",
    family: "cap",
    level: 2,
    role: "Regarde ton écran ou ta caméra quand tu le demandes.",
  },
  "agent:voice": {
    name: "Voix",
    family: "cap",
    level: 2,
    role: "T'écoute et te répond à voix haute.",
  },
  "agent:triage": {
    name: "Alertes",
    family: "cap",
    level: 2,
    role: "Trie les notifications et garde l'important.",
  },
  "agent:deep": {
    name: "Réflexion",
    family: "cap",
    level: 2,
    role: "Prend plus de temps sur les questions difficiles.",
  },
  "agent:mcp": {
    name: "Outils connectés",
    family: "cap",
    level: 2,
    role: "Donne accès à des services externes.",
  },
  "agent:hocs": {
    name: "Vérification",
    family: "mission",
    level: 2,
    role: "Contrôle le résultat avant de te le rendre.",
  },
  [ORCHESTRATOR_NODE_ID]: {
    name: "Chef de mission",
    family: "mission",
    level: 1,
    role: "Découpe ta demande en étapes et les confie aux bons agents.",
  },
  [GENERAL_SUBAGENT_NODE_ID]: {
    name: "Renfort",
    family: "mission",
    level: 2,
    role: "Aide sur les petites tâches.",
  },
  [CEO_ORCHESTRATOR_NODE_ID]: {
    name: "Projets business",
    family: "business",
    level: 1,
    role: "Lance et suit des projets qui doivent rapporter.",
  },
  [CEO_PORTFOLIO_NODE_ID]: {
    name: "Portefeuille",
    family: "business",
    level: 2,
    role: "Résume les projets suivis par l'agent business.",
  },
  [TIKTOK_AGENT_NODE_ID]: {
    name: "TikTok",
    family: "video",
    level: 1,
    role: "Fait créer et contrôler les vidéos de tes projets.",
  },
  [HEARTBEAT_ORCHESTRATOR_NODE_ID]: {
    name: "Heartbeat",
    family: "heartbeat",
    level: 1,
    role: "Surveille ton service Heartbeat.",
  },
  "subrole:heartbeat_ops": {
    name: "Santé du service",
    family: "heartbeat",
    level: 2,
    role: "Contrôle incidents et chiffres clés.",
  },
  [TRADING_ORCHESTRATOR_NODE_ID]: {
    name: "Trading",
    family: "trading",
    level: 1,
    role: "Suit ton robot de trading.",
  },
  "subrole:trading_reports": {
    name: "Résultats",
    family: "trading",
    level: 2,
    role: "Résume les ordres et les gains.",
  },
};

const ROLE_IDENTITIES: Record<string, { name: string; role: string }> = {
  research: { name: "Recherche", role: "Cherche et compare des informations sur le web." },
  browser: { name: "Navigateur", role: "Ouvre des pages et y agit avec ton accord." },
  coder: { name: "Codeur", role: "Écrit et corrige du code." },
  writer: { name: "Rédaction", role: "Met les résultats en forme dans un texte clair." },
  cli_agent: { name: "Terminal", role: "Lance des commandes sur ton ordinateur." },
  verifier: { name: "Vérification", role: "Contrôle le résultat avant de te le rendre." },
  hocs: { name: "Vérification", role: "Contrôle le résultat avant de te le rendre." },
};

const UNKNOWN_STEP_ROLE = "Étape de la mission.";
const TIKTOK_PROJECT_ROLE = "Crée les vidéos de ce projet avec Claude, puis les fait contrôler.";
const VENTURE_ROLE = "Projet suivi par l'agent business.";

interface StateInfo {
  state: DisplayState;
  text: string;
  progress?: number;
}

function truncateName(name: string): string {
  return name.length <= MAX_NAME_LENGTH ? name : `${name.slice(0, MAX_NAME_LENGTH - 1)}…`;
}

function linkFor(state: DisplayState): LinkStyle {
  if (state === "run") return "active";
  if (state === "done") return "done";
  if (state === "unconfigured" || state === "paused" || state === "unknown") return "dashed";
  return "plain";
}

function gate(source: QueryState): StateInfo | null {
  if (source === "loading") return { state: "checking", text: "Vérification…" };
  if (source === "error") return { state: "unknown", text: "État inconnu" };
  return null;
}

const UNCONFIGURED: StateInfo = { state: "unconfigured", text: "Non configuré" };
const READY: StateInfo = { state: "ready", text: "Prêt" };
const UNKNOWN: StateInfo = { state: "unknown", text: "État inconnu" };
const WORKING: StateInfo = { state: "run", text: "Au travail" };

function tiktokProjectState(project: TikTokProject): StateInfo {
  if (project.active_run) {
    const { status } = project.active_run;
    return { state: status === "queued" ? "wait" : "run", text: RUN_LABELS[status] };
  }
  if (project.schedule.pending_catchup) return { state: "ask", text: MISSED_LABEL };
  const last = project.recent_runs[0]?.status;
  if (!last || last === "stopped") return READY;
  return { state: last === "ready" ? "done" : "blocked", text: RUN_LABELS[last] };
}

function stepState(node: SceneNode): StateInfo {
  switch (node.status) {
    case "running": {
      const tool = node.detail.lastTool;
      return {
        state: "run",
        text: tool ? `Utilise ${tool}` : "Au travail",
        progress: node.progress,
      };
    }
    case "retrying":
      return { state: "run", text: "Nouvel essai", progress: node.progress };
    case "stalled":
      return { state: "blocked", text: "Bloqué" };
    case "failed":
      return { state: "blocked", text: "Échec" };
    case "completed":
      return { state: "done", text: "Terminé" };
    case "skipped":
      return { state: "skipped", text: "Ignoré" };
    default:
      return { state: "wait", text: "À venir" };
  }
}

function missionChiefState(goal: GoalRecord, node: SceneNode): StateInfo {
  switch (goal.status) {
    case "planning":
      return { state: "run", text: "Prépare le plan", progress: node.progress };
    case "running":
      return { state: "run", text: "Répartit le travail", progress: node.progress };
    case "verifying":
      return { state: "run", text: "Vérifie le résultat", progress: node.progress };
    case "waiting_user":
    case "waiting_approval":
    case "paused_budget":
      return { state: "wait", text: "En attente de toi" };
    case "paused":
      return { state: "paused", text: "En pause" };
    case "sleeping":
      return { state: "paused", text: "En veille" };
    case "completed":
      return { state: "done", text: "Terminé" };
    case "failed":
      return { state: "blocked", text: "Échec" };
    default:
      return { state: "skipped", text: "Abandonné" };
  }
}

function jarvisState(node: SceneNode, goals: GoalRecord[], input: DisplayInput): StateInfo {
  const waiting = goals.find((g) => WAITING_STATUSES.has(g.status));
  if (waiting) {
    const text =
      waiting.status === "waiting_user"
        ? "Attend ta réponse"
        : waiting.status === "waiting_approval"
          ? "Attend ton accord"
          : "Budget atteint";
    return { state: "ask", text };
  }
  if (input.sphereState === "offline") return { state: "unknown", text: "Hors ligne" };
  return node.availability === "active" ? WORKING : READY;
}

function displayedGoals(input: AgentSceneInput): GoalRecord[] {
  if (input.activeGoals && input.activeGoals.length > 0) return input.activeGoals;
  return input.focusGoal ? [input.focusGoal] : [];
}

function goalFamily(goal: GoalRecord, input: AgentSceneInput): AgentFamily {
  if (isHeartbeatGoalRecord(goal)) return "heartbeat";
  if (isCeoGoalRecord(goal, input.ventureOverview)) return "business";
  return "mission";
}

export function computeDisplay(
  scene: AgentScene,
  input: DisplayInput
): Record<string, NodeDisplay> {
  const goals = displayedGoals(input);
  const goalsById = new Map(goals.map((g) => [g.id, g]));
  const emergencyStop = Boolean(input.autonomyPolicy?.emergency_stop);
  const hasRole = (role: string) => input.models.some((m) => m.role === role);
  const heartbeatOk =
    Boolean(input.heartbeatStatus?.environments.prod.configured) ||
    Boolean(input.heartbeatStatus?.environments.local.configured);
  const tradingOk = Boolean(input.tradingStatus?.configured);

  const roleCounts = new Map<string, number>();
  const stepKey = (node: SceneNode) =>
    `${node.goalId}|${(node.roleProfile ?? "").trim().toLowerCase()}`;
  for (const node of scene.nodes) {
    if (node.subtaskId) roleCounts.set(stepKey(node), (roleCounts.get(stepKey(node)) ?? 0) + 1);
  }

  // Les capacités qui dépendent d'un rôle de modèle, puis des capteurs ou d'un outil.
  const modelBased = (role: string, node: SceneNode): StateInfo => {
    const pending = gate(input.sources.models);
    if (pending) return pending;
    if (!hasRole(role)) return UNCONFIGURED;
    return node.availability === "active" ? WORKING : READY;
  };
  const sourceBased = (
    source: QueryState,
    status: unknown,
    configured: boolean,
    node: SceneNode
  ): StateInfo => {
    const pending = gate(source);
    if (pending) return pending;
    if (!status) return UNKNOWN;
    if (!configured) return UNCONFIGURED;
    return node.status === "running" ? WORKING : READY;
  };

  const out: Record<string, NodeDisplay> = {};

  for (const node of scene.nodes) {
    const goal = node.goalId ? goalsById.get(node.goalId) : undefined;
    // Avec une seule mission, son chef garde l'identifiant du chef de veille.
    const fixed = goal && node.kind === "orchestrator" ? undefined : FIXED[node.id];
    let identity: Identity;
    let info: StateInfo;

    if (fixed) {
      identity = fixed;
      switch (node.id) {
        case MAIN_AGENT_NODE_ID:
          info = jarvisState(node, goals, input);
          break;
        case "agent:memory":
        case "agent:vision":
        case "agent:triage":
        case "agent:deep":
        case "agent:hocs": {
          const role = node.id.slice("agent:".length);
          info = modelBased(role, node);
          if (info.state === "ready" && node.id === "agent:vision" && node.availability === "inactive") {
            info = { state: "paused", text: "En pause" };
          }
          break;
        }
        case "agent:voice":
          info =
            node.availability === "active"
              ? WORKING
              : node.availability === "inactive"
                ? { state: "paused", text: "En pause" }
                : READY;
          break;
        case "agent:mcp":
          info = sourceBased(
            input.sources.mcp,
            input.mcpServers,
            input.mcpServers.some((s) => s.connected),
            node
          );
          if (info.state === "ready" && node.availability === "active") info = WORKING;
          break;
        case TIKTOK_AGENT_NODE_ID: {
          const pending = gate(input.sources.tiktok);
          const projects = input.tiktokProjects;
          info =
            pending ??
            (!projects
              ? UNKNOWN
              : projects.length === 0
                ? { state: "unconfigured", text: "Aucun projet" }
                : projects.some((p) => !p.active_run && p.schedule.pending_catchup)
                  ? { state: "ask", text: MISSED_LABEL }
                  : READY);
          break;
        }
        case ORCHESTRATOR_NODE_ID:
          info = modelBased("orchestrator", node);
          break;
        case GENERAL_SUBAGENT_NODE_ID: {
          const pending = gate(input.sources.models);
          info =
            pending ??
            (!hasRole("deep") && !hasRole("orchestrator")
              ? UNCONFIGURED
              : node.availability === "active"
                ? WORKING
                : READY);
          break;
        }
        case CEO_ORCHESTRATOR_NODE_ID:
        case CEO_PORTFOLIO_NODE_ID: {
          const pending = gate(input.sources.ventures);
          info =
            pending ??
            (!input.ventureOverview
              ? UNKNOWN
              : input.ventureOverview.ceo_status === "paused"
              ? { state: "paused", text: "En pause" }
              : node.status === "running"
                ? WORKING
                : READY);
          break;
        }
        case HEARTBEAT_ORCHESTRATOR_NODE_ID:
        case "subrole:heartbeat_ops":
          info = sourceBased(input.sources.heartbeat, input.heartbeatStatus, heartbeatOk, node);
          break;
        default:
          info = sourceBased(input.sources.trading, input.tradingStatus, tradingOk, node);
      }
    } else if (node.ventureId) {
      identity = {
        name: node.label,
        family: "business",
        level: 2,
        role: VENTURE_ROLE,
      };
      info = node.status === "running" ? WORKING : READY;
    } else if (node.projectId) {
      const project = input.tiktokProjects?.find((p) => p.id === node.projectId);
      identity = { name: node.label, family: "video", level: 2, role: TIKTOK_PROJECT_ROLE };
      info = project ? tiktokProjectState(project) : UNKNOWN;
    } else if (goal && node.kind === "orchestrator") {
      identity = {
        name: goals.length > 1 ? goal.title : "Chef de mission",
        family: goalFamily(goal, input),
        level: 1,
        role: FIXED[ORCHESTRATOR_NODE_ID].role,
      };
      info = missionChiefState(goal, node);
    } else if (goal && node.kind === "verifier") {
      identity = {
        ...FIXED["agent:hocs"],
        family: goalFamily(goal, input),
      };
      info = stepState(node);
    } else if (node.subtaskId) {
      const roleKey = (node.roleProfile ?? "").trim().toLowerCase();
      const known = ROLE_IDENTITIES[roleKey];
      const shared = (roleCounts.get(stepKey(node)) ?? 0) > 1;
      identity = {
        name: known && !shared ? known.name : node.label,
        family: goal ? goalFamily(goal, input) : "mission",
        level: 2,
        role: known?.role ?? UNKNOWN_STEP_ROLE,
      };
      info = stepState(node);
    } else if (node.kind === "worker" && node.roleProfile) {
      // Profils en veille : pas d'étape, juste un rôle disponible.
      const known = getAgentRoleMeta(node.roleProfile);
      const identityForRole = ROLE_IDENTITIES[node.roleProfile];
      identity = {
        name: identityForRole?.name ?? known.label,
        family: goal ? goalFamily(goal, input) : "mission",
        level: 2,
        role: identityForRole?.role ?? UNKNOWN_STEP_ROLE,
      };
      if (goal) {
        info = { state: "wait", text: "À venir" };
      } else {
        const pending = gate(input.sources.models);
        info =
          pending ??
          (node.status === "running"
            ? WORKING
            : !hasRole("orchestrator")
              ? UNCONFIGURED
              : READY);
      }
    } else {
      identity = {
        name: node.label,
        family: "mission",
        level: 2,
        role: UNKNOWN_STEP_ROLE,
      };
      info = stepState(node);
    }

    if (
      emergencyStop &&
      node.id !== MAIN_AGENT_NODE_ID &&
      info.state !== "done" &&
      info.state !== "skipped"
    ) {
      info = { state: "paused", text: "Arrêté" };
    }

    const fullName = identity.name;
    out[node.id] = {
      name: truncateName(fullName),
      fullName,
      role: identity.role,
      family: identity.family,
      level: identity.level,
      state: info.state,
      stateText: info.text,
      link: linkFor(info.state),
      ...(info.progress !== undefined ? { progress: info.progress } : {}),
    };
  }

  return out;
}

export function summarize(
  scene: AgentScene,
  display: Record<string, NodeDisplay>,
  input: DisplayInput,
  nowMs: number
): string {
  if (input.autonomyPolicy?.emergency_stop) {
    return "Arrêt d'urgence actif. Tous les agents sont arrêtés.";
  }
  if (!input.wsConnected) {
    return "Connexion perdue. La carte montre le dernier état connu.";
  }

  const goals = displayedGoals(input);
  const goalIds = new Set(goals.map((g) => g.id));

  const waiting = goals.filter((g) => WAITING_STATUSES.has(g.status)).length;
  if (waiting === 1) return "Jarvis a besoin de toi pour continuer.";
  if (waiting > 1) return `${waiting} missions attendent ta réponse.`;

  if (goals.some((g) => g.status === "paused")) return "La mission est en pause.";

  const isMissionChief = (node: SceneNode) =>
    node.kind === "orchestrator" &&
    (node.id === ORCHESTRATOR_NODE_ID || (node.goalId !== undefined && goalIds.has(node.goalId)));
  const working = scene.nodes.filter(
    (node) =>
      node.id !== MAIN_AGENT_NODE_ID &&
      !isMissionChief(node) &&
      display[node.id]?.state === "run"
  ).length;
  if (working === 1) return "1 agent travaille pour toi.";
  if (working > 1) return `${working} agents travaillent pour toi.`;

  if (goals.some((g) => ACTIVE_STATUSES.has(g.status))) return "Jarvis prépare la mission.";

  const finishedRecently = goals.some((g) => {
    if (g.status !== "completed" || !g.finished_at) return false;
    const age = nowMs - Date.parse(g.finished_at);
    return age >= 0 && age < RECENT_FINISH_MS;
  });
  if (finishedRecently) return "Mission terminée.";

  if (display[TIKTOK_AGENT_NODE_ID]?.state === "ask") {
    return "Tout est calme. Une vidéo TikTok manquée attend ta réponse.";
  }
  return "Tout est calme.";
}
