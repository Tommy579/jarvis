/**
 * Geometrie du « cerveau » de la memoire : forme (deux hemispheres + cervelet),
 * placement deterministe des fiches par zone selon leur type, et echantillonnage
 * de l'ecorce en nuage de points. Aucune dependance a Three.js : tout est testable.
 *
 * Reperes : x = gauche/droite, y = haut, z = avant (front).
 */
import type { MemoryGraph, MemoryGraphNode } from "../types/generated";

export type Vec3 = [number, number, number];

interface Part {
  center: Vec3;
  radii: Vec3;
  /** Base aplatie : en dessous de ce y, on est hors de la partie. */
  floorY?: number;
}

const HEMI_X = 0.56;
const HEMI_RADII: Vec3 = [0.6, 0.74, 1.12];
const HEMI_FLOOR = -0.45;

const PARTS: Part[] = [
  { center: [-HEMI_X, 0.08, 0], radii: HEMI_RADII, floorY: HEMI_FLOOR },
  { center: [HEMI_X, 0.08, 0], radii: HEMI_RADII, floorY: HEMI_FLOOR },
  { center: [0, -0.58, -0.72], radii: [0.62, 0.3, 0.4] },
];

function partValue(p: Vec3, part: Part): number {
  const dx = (p[0] - part.center[0]) / part.radii[0];
  const dy = (p[1] - part.center[1]) / part.radii[1];
  const dz = (p[2] - part.center[2]) / part.radii[2];
  const e = Math.sqrt(dx * dx + dy * dy + dz * dz);
  if (part.floorY !== undefined && p[1] < part.floorY) {
    return Math.max(e, 1 + (part.floorY - p[1]) * 4);
  }
  return e;
}

/** ≤ 1 a l'interieur du cerveau, 1 sur l'ecorce, > 1 dehors. */
export function brainDistance(p: Vec3): number {
  let best = Infinity;
  for (const part of PARTS) best = Math.min(best, partValue(p, part));
  return best;
}

/** Zone de chaque type : (x relatif a l'hemisphere, y, z). Tom est au coeur. */
const REGION_ANCHORS: Record<string, Vec3> = {
  soi: [0, 0.05, 0],
  projet: [0.5, 0.25, 0.72], // lobe frontal
  personne: [0.78, -0.25, 0.22], // lobes temporaux
  outil: [0.45, 0.52, -0.28], // lobe parietal
  organisation: [0.7, 0.18, -0.48],
  lieu: [0.42, 0.08, -0.86], // lobe occipital
  sujet: [0.3, -0.58, -0.72], // cervelet
};

export function regionAnchor(type: string, hemisphere: 1 | -1): Vec3 {
  const a = REGION_ANCHORS[type] ?? REGION_ANCHORS.sujet;
  return [a[0] * hemisphere, a[1], a[2]];
}

function hashString(s: string): number {
  let h = 2166136261;
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return h >>> 0;
}

function mulberry32(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** Ramene un point dans le cerveau, legerement sous l'ecorce. */
function constrain(p: Vec3, limit = 0.92): Vec3 {
  if (brainDistance(p) <= limit) return p;
  let bestPart = PARTS[0];
  let bestValue = Infinity;
  for (const part of PARTS) {
    const v = partValue(p, part);
    if (v < bestValue) {
      bestValue = v;
      bestPart = part;
    }
  }
  const c = bestPart.center;
  let q: Vec3 = [p[0], p[1], p[2]];
  if (bestPart.floorY !== undefined && q[1] < bestPart.floorY + 0.04) {
    q[1] = bestPart.floorY + 0.04;
  }
  const v = partValue(q, bestPart);
  if (v > limit) {
    const k = limit / v;
    q = [c[0] + (q[0] - c[0]) * k, c[1] + (q[1] - c[1]) * k, c[2] + (q[2] - c[2]) * k];
  }
  return q;
}

export function nodeRadius(
  node: Pick<MemoryGraphNode, "type" | "importance" | "fact_count" | "mention_count">,
): number {
  if (node.type === "soi") return 0.085;
  const r =
    0.02 + 0.026 * node.importance + 0.006 * Math.log1p(node.fact_count + node.mention_count / 4);
  return Math.min(r, 0.075);
}

/**
 * Place chaque fiche dans sa zone puis laisse les liens la rapprocher de ses voisines
 * (ressorts), tout en repoussant les fiches trop proches. Deterministe pour un graphe donne.
 */
export function layoutBrainGraph(graph: MemoryGraph, iterations = 220): Map<string, Vec3> {
  const nodes = [...graph.nodes].sort((a, b) => a.id.localeCompare(b.id));
  const index = new Map(nodes.map((n, i) => [n.id, i]));
  const rng = mulberry32(hashString(nodes.map((n) => n.id).join("|")));

  const anchors: Vec3[] = nodes.map((n) =>
    regionAnchor(n.type, hashString(n.id) & 1 ? 1 : -1),
  );
  const pos: Vec3[] = anchors.map((a, i) =>
    nodes[i].type === "soi"
      ? [a[0], a[1], a[2]]
      : constrain([a[0] + (rng() - 0.5) * 0.3, a[1] + (rng() - 0.5) * 0.3, a[2] + (rng() - 0.5) * 0.3]),
  );
  const edges = graph.edges
    .map((e) => [index.get(e.source), index.get(e.target)] as const)
    .filter((e): e is readonly [number, number] => e[0] !== undefined && e[1] !== undefined);

  const n = nodes.length;
  for (let it = 0; it < iterations; it++) {
    const cooling = 1 - it / iterations;
    const force: Vec3[] = pos.map(() => [0, 0, 0]);

    for (let i = 0; i < n; i++) {
      for (let j = i + 1; j < n; j++) {
        const dx = pos[i][0] - pos[j][0];
        const dy = pos[i][1] - pos[j][1];
        const dz = pos[i][2] - pos[j][2];
        const d2 = Math.max(dx * dx + dy * dy + dz * dz, 0.0025);
        const f = 0.0016 / d2;
        const d = Math.sqrt(d2);
        force[i][0] += (dx / d) * f;
        force[i][1] += (dy / d) * f;
        force[i][2] += (dz / d) * f;
        force[j][0] -= (dx / d) * f;
        force[j][1] -= (dy / d) * f;
        force[j][2] -= (dz / d) * f;
      }
    }
    for (const [a, b] of edges) {
      const dx = pos[b][0] - pos[a][0];
      const dy = pos[b][1] - pos[a][1];
      const dz = pos[b][2] - pos[a][2];
      const d = Math.max(Math.sqrt(dx * dx + dy * dy + dz * dz), 1e-4);
      const f = (d - 0.32) * 0.06;
      force[a][0] += (dx / d) * f;
      force[a][1] += (dy / d) * f;
      force[a][2] += (dz / d) * f;
      force[b][0] -= (dx / d) * f;
      force[b][1] -= (dy / d) * f;
      force[b][2] -= (dz / d) * f;
    }
    for (let i = 0; i < n; i++) {
      if (nodes[i].type === "soi") continue;
      const step = 0.6 * cooling + 0.05;
      const next: Vec3 = [
        pos[i][0] + (force[i][0] + (anchors[i][0] - pos[i][0]) * 0.03) * step,
        pos[i][1] + (force[i][1] + (anchors[i][1] - pos[i][1]) * 0.03) * step,
        pos[i][2] + (force[i][2] + (anchors[i][2] - pos[i][2]) * 0.03) * step,
      ];
      pos[i] = constrain(next);
    }
  }

  const round = (v: number) => Math.round(v * 1e5) / 1e5;
  return new Map(nodes.map((node, i) => [node.id, pos[i].map(round) as Vec3]));
}

/** Points sur l'ecorce, avec des circonvolutions, pour dessiner la silhouette du cerveau. */
export function sampleBrainShell(count: number, seed = 7): Float32Array {
  const rng = mulberry32(seed);
  const out = new Float32Array(count * 3);
  let filled = 0;
  let guard = 0;
  while (filled < count && guard < count * 40) {
    guard++;
    const r = rng();
    const part = r < 0.43 ? PARTS[0] : r < 0.86 ? PARTS[1] : PARTS[2];
    const u = rng() * 2 - 1;
    const theta = rng() * Math.PI * 2;
    const s = Math.sqrt(1 - u * u);
    const dir: Vec3 = [s * Math.cos(theta), u, s * Math.sin(theta)];
    const gyri =
      1 + 0.03 * Math.sin(dir[0] * 11 + dir[2] * 7) * Math.sin(dir[1] * 9 - dir[2] * 5);
    const depth = 0.975 + rng() * 0.025;
    const p: Vec3 = [
      part.center[0] + dir[0] * part.radii[0] * gyri * depth,
      part.center[1] + dir[1] * part.radii[1] * gyri * depth,
      part.center[2] + dir[2] * part.radii[2] * gyri * depth,
    ];
    if (part.floorY !== undefined && p[1] < part.floorY) continue;
    // Garder la scissure entre les hemispheres et ne pas dessiner les surfaces internes.
    if (part !== PARTS[2] && Math.abs(p[0]) < 0.05) continue;
    const others = PARTS.filter((q) => q !== part);
    if (others.some((q) => partValue(p, q) < 0.97)) continue;
    out.set(p, filled * 3);
    filled++;
  }
  return filled === count ? out : out.slice(0, filled * 3);
}
