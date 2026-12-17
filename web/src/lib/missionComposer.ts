import type { GoalRecord } from "../types/generated";

type GoalStatus = GoalRecord["status"];

export const GOAL_STATUS_META: Record<GoalStatus, { label: string; cls: string }> = {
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

export const ACTIVE_STATUSES = new Set<GoalStatus>([
  "planning",
  "running",
  "verifying",
  "waiting_user",
  "waiting_approval",
  "paused",
  "paused_budget",
]);

const FINISHED_STATUSES = new Set<GoalStatus>(["completed", "failed", "abandoned", "cancelled"]);
const WAITING_STATUSES = new Set<GoalStatus>(["waiting_user", "waiting_approval", "paused_budget"]);

/**
 * Statuts que l'orchestrateur n'atteint qu'après avoir repris. Le backend n'efface pas
 * `pending_secret_request` à la reprise : sans cette liste, le champ resterait masqué
 * jusqu'à la fin de la mission.
 */
const RESUMED_STATUSES = new Set<GoalStatus>(["planning", "running", "verifying", "paused_budget"]);

export type ComposerMode = "create" | "steer" | "answer" | "budget" | "secret" | "hidden";

/**
 * Jarvis attend un secret. `goal.updated` ne transporte pas `pending_secret_request` :
 * jusqu'au rafraîchissement suivant, seuls les deux textes écrits par `request_secret`
 * (orchestrator.py) l'annoncent.
 */
function isSecretRequested(goal: GoalRecord): boolean {
  return (
    Boolean(goal.pause_reason?.startsWith("Secret requis (")) ||
    Boolean(goal.current_phase?.startsWith("En attente du secret '")) ||
    (Boolean(goal.pending_secret_request) && !RESUMED_STATUSES.has(goal.status))
  );
}

export function getComposerMode(goal: GoalRecord | null, readOnly: boolean): ComposerMode {
  if (readOnly) return "hidden";
  if (!goal || FINISHED_STATUSES.has(goal.status)) return "create";
  if (isSecretRequested(goal)) return "secret";
  if (goal.status === "waiting_user") return "answer";
  if (goal.status === "paused_budget") return "budget";
  return ACTIVE_STATUSES.has(goal.status) ? "steer" : "create";
}

/** La plus ancienne mission en attente de Tom, sinon la plus récente. */
export function pickDefaultGoal(active: GoalRecord[]): GoalRecord | null {
  const byAge = [...active].sort((a, b) => a.created_at.localeCompare(b.created_at));
  return byAge.find((g) => WAITING_STATUSES.has(g.status)) ?? byAge.at(-1) ?? null;
}
