import type { ActivitySnapshot } from "../api/client";
import type { SphereState } from "../types/generated";

export const STATE_LABELS: Record<SphereState, string> = {
  idle: "En veille",
  listening: "J'écoute",
  thinking: "Réflexion",
  speaking: "Réponse en cours",
  alert: "Alerte",
  offline: "Hors ligne",
};

/**
 * Libelle du badge d'etat.
 *
 * Le tour WebSocket pousse "thinking" quand l'utilisateur parle, mais un objectif
 * ou une tache autonome tourne sans evenement "state" : sans l'activite serveur,
 * le badge afficherait « En veille » alors que Jarvis travaille.
 */
export function spherePillLabel(
  sphereState: SphereState,
  voiceMode: string,
  activity: ActivitySnapshot | null,
  hasActiveSubagent = false
): string {
  if (hasActiveSubagent && (sphereState === "idle" || sphereState === "thinking")) {
    return "Sous-agent actif";
  }
  if (sphereState === "idle" && activity?.working) return "Travaille";
  if (sphereState === "idle" && voiceMode === "standby") return "Attente « Jarvis »";
  return STATE_LABELS[sphereState] ?? sphereState;
}
