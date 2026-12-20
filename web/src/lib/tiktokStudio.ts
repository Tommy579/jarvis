import type { TikTokProject, TikTokRun } from "../types/generated";

export const RUN_LABELS: Record<TikTokRun["status"], string> = {
  queued: "En attente",
  creating: "Création",
  reviewing: "Contrôle",
  correcting: "Correction",
  ready: "Prête",
  refused: "Refusée",
  failed: "Échec",
  stopped: "Arrêtée",
  interrupted: "Interrompue",
  review_unavailable: "Contrôle impossible",
};

export const MISSED_LABEL = "Vidéo manquée";

/** Où en est un projet, en deux mots. */
export function projectStatusLabel(project: TikTokProject): string {
  if (project.active_run) return RUN_LABELS[project.active_run.status];
  if (project.schedule.pending_catchup) return MISSED_LABEL;
  const last = project.recent_runs[0];
  return last ? RUN_LABELS[last.status] : "Prêt";
}
