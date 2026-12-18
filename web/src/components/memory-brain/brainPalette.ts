import type { ResolvedScheme } from "../../lib/colorScheme";

/** Types de fiches, dans l'ordre d'affichage des filtres et de la liste. */
export const ENTITY_TYPES = [
  "soi",
  "projet",
  "personne",
  "outil",
  "organisation",
  "lieu",
  "sujet",
] as const;

export const TYPE_LABELS: Record<string, { one: string; many: string; region: string }> = {
  soi: { one: "Toi", many: "Toi", region: "au centre" },
  projet: { one: "Projet", many: "Projets", region: "à l'avant" },
  personne: { one: "Personne", many: "Personnes", region: "sur les côtés" },
  outil: { one: "Outil", many: "Outils", region: "sur le dessus" },
  organisation: { one: "Organisation", many: "Organisations", region: "en haut à l'arrière" },
  lieu: { one: "Lieu", many: "Lieux", region: "à l'arrière" },
  sujet: { one: "Sujet", many: "Sujets", region: "dans le cervelet" },
};

export function typeLabel(type: string): string {
  return TYPE_LABELS[type]?.one ?? type;
}

/**
 * Une teinte par zone du cerveau. Three.js ne lit pas oklch : valeurs hex calees sur les
 * tokens du theme, une variante par schema pour garder le contraste.
 */
const DARK: Record<string, string> = {
  soi: "#eaf6ff",
  projet: "#f1b45a",
  personne: "#ef86a6",
  outil: "#62c6ea",
  organisation: "#b49cf2",
  lieu: "#86cf86",
  sujet: "#a3afbd",
};

const LIGHT: Record<string, string> = {
  soi: "#14324a",
  projet: "#b86f0b",
  personne: "#c23d68",
  outil: "#0f7fab",
  organisation: "#6b4fc8",
  lieu: "#2f8a3a",
  sujet: "#5d6a78",
};

export function typeColor(type: string, scheme: ResolvedScheme): string {
  const table = scheme === "dark" ? DARK : LIGHT;
  return table[type] ?? table.sujet;
}

export interface ScenePalette {
  shell: string;
  shellSulcus: string;
  shellOpacity: number;
  edge: string;
  edgeActive: string;
}

export function scenePalette(scheme: ResolvedScheme): ScenePalette {
  return scheme === "dark"
    ? {
        shell: "#8aa1bb",
        shellSulcus: "#3d5066",
        shellOpacity: 0.55,
        edge: "#8ea2b8",
        edgeActive: "#9fe0ff",
      }
    : {
        shell: "#5f7590",
        shellSulcus: "#93a5ba",
        shellOpacity: 0.6,
        edge: "#7d8ea3",
        edgeActive: "#1673b8",
      };
}
