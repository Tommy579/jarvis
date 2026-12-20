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
 * tokens du theme, une variante par schema pour garder le contraste holographique.
 */
const DARK: Record<string, string> = {
  soi: "#f0f8ff",
  projet: "#f5b85c",
  personne: "#f487aa",
  outil: "#56ccf2",
  organisation: "#b89ff6",
  lieu: "#7fd685",
  sujet: "#9fb0c4",
};

const LIGHT: Record<string, string> = {
  soi: "#122e46",
  projet: "#c26d06",
  personne: "#c43868",
  outil: "#0277a8",
  organisation: "#6847c4",
  lieu: "#248035",
  sujet: "#4f5f72",
};

export function typeColor(type: string, scheme: ResolvedScheme): string {
  const table = scheme === "dark" ? DARK : LIGHT;
  return table[type] ?? table.sujet;
}

export interface ScenePalette {
  shell: string;
  shellSulcus: string;
  shellOpacity: number;
  shellPointScale: number;
  edgeBaseOpacity: number;
  edgeDimOpacity: number;
  edgeActiveOpacity: number;
  edgePulseStrength: number;
  branchEdge: string;
  branchActive: string;
  isDark: boolean;
}

export function scenePalette(scheme: ResolvedScheme): ScenePalette {
  return scheme === "dark"
    ? {
        shell: "#9cb0c7",
        shellSulcus: "#4a586b",
        shellOpacity: 0.42,
        shellPointScale: 18.0,
        edgeBaseOpacity: 0.28,
        edgeDimOpacity: 0.08,
        edgeActiveOpacity: 0.92,
        edgePulseStrength: 0.85,
        branchEdge: "#8ea2b8",
        branchActive: "#9fe0ff",
        isDark: true,
      }
    : {
        shell: "#44576e",
        shellSulcus: "#9aa8ba",
        shellOpacity: 0.34,
        shellPointScale: 18.0,
        edgeBaseOpacity: 0.22,
        edgeDimOpacity: 0.07,
        edgeActiveOpacity: 0.85,
        edgePulseStrength: 0.55,
        branchEdge: "#6e8299",
        branchActive: "#0277a8",
        isDark: false,
      };
}
