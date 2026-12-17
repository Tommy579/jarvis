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

/** Statuts que l'orchestrateur n'atteint qu'après avoir repris : voir `isSecretRequested`. */
const RESUMED_STATUSES = new Set<GoalStatus>(["planning", "running", "verifying", "paused_budget"]);

export type ComposerMode = "create" | "steer" | "answer" | "budget" | "secret" | "hidden";

/**
 * Jarvis attend-il un secret ? `request_secret` (orchestrator.py) écrit ensemble la raison,
 * la phase et `pending_secret_request`.
 * - Les deux textes suffisent : `goal.updated` ne transporte pas `pending_secret_request`,
 *   qui n'arrive qu'au rafraîchissement suivant.
 * - `pending_secret_request` seul ne suffit pas : le backend ne l'efface pas à la reprise.
 *   C'est un reste si la mission a repris, ou si la pause a depuis une autre raison
 *   (question, budget, pause demandée). Sans raison écrite, on masque par prudence.
 */
function isSecretRequested(goal: GoalRecord): boolean {
  if (goal.pause_reason?.startsWith("Secret requis (")) return true;
  if (goal.current_phase?.startsWith("En attente du secret '")) return true;
  return (
    Boolean(goal.pending_secret_request) &&
    !goal.pause_reason?.trim() &&
    !RESUMED_STATUSES.has(goal.status)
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
