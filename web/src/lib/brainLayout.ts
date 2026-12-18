/**
 * Geometrie anatomique du « cerveau » de la memoire : deux hemispheres avec
 * lobes frontaux/occipitaux effiles, lobes temporaux, scissure de Sylvius,
 * scissure interhemispherique, cervelet bilobe et tronc cerebral.
 * Aucune dependance a Three.js : tout est testable.
 *
 * Reperes : x = gauche/droite, y = haut, z = avant (front).
 */
import type { MemoryGraph, MemoryGraphNode } from "../types/generated";

export type Vec3 = [number, number, number];

function smin(a: number, b: number, k: number): number {
  const h = Math.max(k - Math.abs(a - b), 0) / k;
  return Math.min(a, b) - h * h * k * 0.25;
}

function smax(a: number, b: number, k: number): number {
  return -smin(-a, -b, k);
}

function hemisphereDistance(p: Vec3, side: 1 | -1): number {
  const [x, y, z] = p;
  const frontTaper = Math.max(0, z - 0.15);
  const backTaper = Math.max(0, -0.35 - z);
  const taperX = Math.max(0.58, 1 - 0.28 * frontTaper * frontTaper - 0.34 * backTaper * backTaper);

  const cx = side * 0.37 * taperX;
  const rx = 0.44 * taperX;
  const ry = 0.62;
  const rz = 1.04;
  const cy = 0.14 - 0.06 * z * z;

  let dCortex = Math.hypot((x - cx) / rx, (y - cy) / ry, z / rz);

  // Base ventrale courbee : arche orbitaire a l'avant, arche tentorielle a l'arriere.
  const orbitalFloor = -0.24 + 0.22 * Math.max(0, z - 0.20) ** 2;
  const tentorialFloor = -0.28 + 0.32 * Math.max(0, -0.25 - z) ** 2;
  const floor = Math.max(orbitalFloor, tentorialFloor, -0.32);
  if (y < floor + 0.1) {
    dCortex = smax(dCortex, 1 + (floor - y) * 2.5, 0.08);
  }

  // Lobe temporal legerement incline vers l'avant.
  const ly = y + 0.19 + 0.16 * (z - 0.04);
  const dTemp = Math.hypot((x - side * 0.50) / 0.30, ly / 0.25, (z - 0.04) / 0.50);
  let dHemi = smin(dCortex, dTemp, 0.16);

  // Scissure de Sylvius sur la face laterale.
  const absX = Math.abs(x);
  if (absX > 0.32) {
    const sideMask = Math.min(1, (absX - 0.32) / 0.22);
    const zMask = Math.exp(-((z - 0.08) * (z - 0.08)) / 0.20);
    const sylvianY = -0.03 - 0.18 * (z - 0.08);
    dHemi += 0.065 * sideMask * zMask * Math.exp(-((y - sylvianY) * (y - sylvianY)) / 0.008);
  }

  return dHemi;
}

/** ≤ 1 a l'interieur du cerveau, 1 sur l'ecorce, > 1 dehors. */
export function brainDistance(p: Vec3): number {
  const [x, y, z] = p;
  const dLeft = hemisphereDistance(p, -1);
  const dRight = hemisphereDistance(p, 1);
  let dBrain = smin(dLeft, dRight, 0.06);

  // Scissure interhemispherique sur l'ecorce externe (preserve le corps calleux au centre).
  const radial = Math.hypot(y - 0.05, z);
  if (radial > 0.30) {
    const outerMask = Math.min(1, (radial - 0.30) / 0.22);
    dBrain += 0.14 * outerMask * Math.exp(-(x * x) / 0.006);
  }

  // Cervelet bilobe niche sous le lobe occipital.
  const dCerL = Math.hypot((x + 0.24) / 0.30, (y + 0.40) / 0.21, (z + 0.58) / 0.27);
  const dCerR = Math.hypot((x - 0.24) / 0.30, (y + 0.40) / 0.21, (z + 0.58) / 0.27);
  const dCer = smin(dCerL, dCerR, 0.12);
  dBrain = smin(dBrain, dCer, 0.08);

  // Tronc cerebral discret.
  const stemZ = -0.22 - 0.25 * (y + 0.38);
  const dStem = Math.hypot(x / 0.13, (y + 0.54) / 0.26, (z - stemZ) / 0.14);
  dBrain = smin(dBrain, dStem, 0.10);

  return dBrain;
}

/** Facteur de relief cortical dans [0, 1] : 0 dans les sillons, 1 sur les gyri. */
export function brainGyriFactor(p: Vec3): number {
  const [x, y, z] = p;
  // Tronc cerebral lisse.
  if (y < -0.35 && z > -0.40 && Math.abs(x) < 0.22) {
    return 0.55;
  }
  // Cervelet : fines stries horizontales (folia).
  if (y < -0.24 && z < -0.34) {
    const folia = Math.sin(y * 56 + z * 10 + Math.sin(x * 8) * 0.6);
    return 0.35 + 0.55 * (0.5 + 0.5 * folia);
  }
  // Cortex : circonvolutions sinueuses (sillons fins, gyri bombes).
  const warpX = x + 0.12 * Math.sin(z * 5.2 + y * 4.1);
  const warpY = y + 0.12 * Math.sin(x * 5.7 - z * 3.8);
  const warpZ = z + 0.12 * Math.cos(x * 4.6 + y * 5.1);
  const w1 = Math.sin(warpX * 14.5 + warpZ * 9.5);
  const w2 = Math.sin(warpY * 13.0 - warpZ * 11.0 + warpX * 5.0);
  const wave = 0.55 * w1 + 0.45 * w2;
  const ridge = 1 - Math.abs(wave);
  return Math.max(0, Math.min(1, ridge * ridge));
}

/** Zone de chaque type : (x relatif a l'hemisphere, y, z). Tom est au coeur. */
const REGION_ANCHORS: Record<string, Vec3> = {
  soi: [0, 0.05, 0],
  projet: [0.38, 0.18, 0.62], // lobe frontal
  personne: [0.56, -0.18, 0.08], // lobes temporaux
  outil: [0.38, 0.44, -0.18], // lobe parietal
  organisation: [0.48, 0.12, -0.42],
  lieu: [0.32, 0.04, -0.72], // lobe occipital
  sujet: [0.24, -0.40, -0.58], // cervelet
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
  const center: Vec3 =
    p[1] < -0.25 && p[2] < -0.35
      ? [p[0] >= 0 ? 0.2 : -0.2, -0.4, -0.58]
      : [0, 0.05, 0];

  let lo = 0;
  let hi = 1;
  for (let i = 0; i < 10; i++) {
    const mid = (lo + hi) * 0.5;
    const q: Vec3 = [
      center[0] + (p[0] - center[0]) * mid,
      center[1] + (p[1] - center[1]) * mid,
      center[2] + (p[2] - center[2]) * mid,
    ];
    if (brainDistance(q) <= limit) lo = mid;
    else hi = mid;
  }
  return [
    center[0] + (p[0] - center[0]) * lo,
    center[1] + (p[1] - center[1]) * lo,
    center[2] + (p[2] - center[2]) * lo,
  ];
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
    let origin: Vec3;
    let hemiSide: -1 | 1 | 0;
    if (r < 0.42) {
      origin = [-0.36, 0.08, 0.02];
      hemiSide = -1;
    } else if (r < 0.84) {
      origin = [0.36, 0.08, 0.02];
      hemiSide = 1;
    } else if (r < 0.95) {
      origin = [rng() < 0.5 ? -0.22 : 0.22, -0.40, -0.58];
      hemiSide = 0;
    } else {
      origin = [0, -0.54, -0.22];
      hemiSide = 0;
    }

    const u = rng() * 2 - 1;
    const theta = rng() * Math.PI * 2;
    const s = Math.sqrt(1 - u * u);
    const dir: Vec3 = [s * Math.cos(theta), u, s * Math.sin(theta)];

    let lo = 0.05;
    let hi = 1.65;
    for (let i = 0; i < 9; i++) {
      const mid = (lo + hi) * 0.5;
      const test: Vec3 = [
        origin[0] + dir[0] * mid,
        origin[1] + dir[1] * mid,
        origin[2] + dir[2] * mid,
      ];
      if (brainDistance(test) <= 1) lo = mid;
      else hi = mid;
    }

    const t = (lo + hi) * 0.5;
    const q: Vec3 = [
      origin[0] + dir[0] * t,
      origin[1] + dir[1] * t,
      origin[2] + dir[2] * t,
    ];

    // Rejeter les rayons hemispheriques qui traversent le plan median.
    if (hemiSide !== 0 && q[0] * hemiSide < -0.03) continue;

    const relief = (brainGyriFactor(q) - 0.5) * 0.055;
    const p: Vec3 = [
      q[0] + dir[0] * relief,
      q[1] + dir[1] * relief,
      q[2] + dir[2] * relief,
    ];
    out.set(p, filled * 3);
    filled++;
  }
  return filled === count ? out : out.slice(0, filled * 3);
}
