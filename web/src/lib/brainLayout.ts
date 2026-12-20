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

/** Normale sortante approximée par différences finies sur `brainDistance`. */
export function brainNormal(p: Vec3): Vec3 {
  const e = 0.012;
  const nx = brainDistance([p[0] + e, p[1], p[2]]) - brainDistance([p[0] - e, p[1], p[2]]);
  const ny = brainDistance([p[0], p[1] + e, p[2]]) - brainDistance([p[0], p[1] - e, p[2]]);
  const nz = brainDistance([p[0], p[1], p[2] + e]) - brainDistance([p[0], p[1], p[2] - e]);
  const len = Math.hypot(nx, ny, nz) || 1;
  return [nx / len, ny / len, nz / len];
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

export interface FractalNodeMeta {
  id: string;
  depth: 0 | 1 | 2;
  parentId: string | null;
  /** true si rattache par une arete reelle du graphe, false si regroupement de densite. */
  linkedToParent: boolean;
  childCount: number;
}

export interface FractalSpore {
  id: string;
  parentId: string;
  type: string;
  position: Vec3;
  radius: number;
}

export interface BrainLayoutResult {
  positions: Map<string, Vec3>;
  hierarchy: Map<string, FractalNodeMeta>;
  spores: FractalSpore[];
}

export function nodeRadius(
  node: Pick<MemoryGraphNode, "type" | "importance" | "fact_count" | "mention_count">,
  depth: 0 | 1 | 2 = 0,
): number {
  const base =
    node.type === "soi"
      ? 0.042
      : Math.min(
          0.011 +
            0.013 * node.importance +
            0.0032 * Math.log1p(node.fact_count + node.mention_count / 4),
          0.038,
        );
  if (depth === 1) return base * 0.65;
  if (depth === 2) return base * 0.48;
  return base;
}

export function fractalRevealFactor(depth: 0 | 1 | 2, worldDistance: number): number {
  if (depth === 0) return 1;
  const [far, near] = depth === 1 ? [2.65, 1.95] : [2.1, 1.45];
  if (worldDistance >= far) return 0;
  if (worldDistance <= near) return 1;
  const t = (far - worldDistance) / (far - near);
  return t * t * (3 - 2 * t);
}

function nodeStature(n: MemoryGraphNode, deg: number): number {
  return (
    (n.type === "soi" ? 1000 : 0) +
    deg * 2.4 +
    n.importance * 4 +
    Math.log1p(n.fact_count * 2 + n.mention_count)
  );
}

function validUndirectedEdges(
  graph: MemoryGraph,
  nodeIds: Set<string>,
): Array<[string, string]> {
  const out: Array<[string, string]> = [];
  for (const e of graph.edges) {
    if (e.source === e.target) continue;
    if (!nodeIds.has(e.source) || !nodeIds.has(e.target)) continue;
    out.push([e.source, e.target]);
  }
  return out;
}

export function buildBrainHierarchy(graph: MemoryGraph): Map<string, FractalNodeMeta> {
  const nodes = [...graph.nodes].sort((a, b) => a.id.localeCompare(b.id));
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const nodeIds = new Set(byId.keys());
  const adj = new Map<string, Set<string>>();
  for (const n of nodes) adj.set(n.id, new Set());
  for (const [a, b] of validUndirectedEdges(graph, nodeIds)) {
    adj.get(a)!.add(b);
    adj.get(b)!.add(a);
  }

  const score = new Map<string, number>();
  for (const n of nodes) {
    score.set(n.id, nodeStature(n, adj.get(n.id)!.size));
  }

  const parentOf = new Map<string, { parentId: string; linked: boolean }>();

  // Passe 1 : satellites relies.
  for (const u of nodes) {
    if (u.type === "soi") continue;
    const neighbors = [...adj.get(u.id)!].sort((a, b) => a.localeCompare(b));
    const uScore = score.get(u.id)!;

    if (neighbors.length === 1) {
      const p = byId.get(neighbors[0])!;
      const pScore = score.get(p.id)!;
      const eligible =
        pScore > uScore &&
        u.fact_count < 5 &&
        u.importance < 0.85 &&
        (p.type !== "soi" || u.type !== "projet" || u.fact_count === 0);
      if (eligible) {
        parentOf.set(u.id, { parentId: p.id, linked: true });
      }
    } else if (
      neighbors.length === 2 &&
      u.type !== "projet" &&
      u.fact_count === 0 &&
      u.importance <= 0.55
    ) {
      const nonSoiBest = neighbors
        .map((id) => byId.get(id)!)
        .filter((p) => p.type !== "soi" && score.get(p.id)! > uScore * 1.25)
        .sort((a, b) => score.get(b.id)! - score.get(a.id)! || a.id.localeCompare(b.id))[0];
      if (nonSoiBest) {
        parentOf.set(u.id, { parentId: nonSoiBest.id, linked: true });
      } else {
        const best = neighbors
          .map((id) => byId.get(id)!)
          .filter((p) => score.get(p.id)! >= uScore * 1.6)
          .sort((a, b) => score.get(b.id)! - score.get(a.id)! || a.id.localeCompare(b.id))[0];
        if (best) {
          parentOf.set(u.id, { parentId: best.id, linked: true });
        }
      }
    }
  }

  // Passe 2 : resolution des profondeurs 0/1/2 (plafond a depth <= 2).
  const depthOf = new Map<string, 0 | 1 | 2>();
  for (const n of nodes) {
    const chain: string[] = [n.id];
    const seen = new Set<string>([n.id]);
    let cur = parentOf.get(n.id)?.parentId;
    while (cur && !seen.has(cur)) {
      seen.add(cur);
      chain.push(cur);
      cur = parentOf.get(cur)?.parentId;
    }
    const rawDepth = chain.length - 1;
    if (rawDepth === 0) {
      depthOf.set(n.id, 0);
    } else if (rawDepth === 1) {
      depthOf.set(n.id, 1);
    } else {
      if (rawDepth > 2) {
        const ancestorDepth1 = chain[chain.length - 2];
        parentOf.set(n.id, {
          parentId: ancestorDepth1,
          linked: adj.get(n.id)!.has(ancestorDepth1),
        });
      }
      depthOf.set(n.id, 2);
    }
  }

  // Passe 3 : regroupement fractal des noeuds isoles en zone dense.
  const isolatedByType = new Map<string, MemoryGraphNode[]>();
  for (const n of nodes) {
    if (n.type === "soi") continue;
    if (adj.get(n.id)!.size === 0 && !parentOf.has(n.id)) {
      const list = isolatedByType.get(n.type) ?? [];
      list.push(n);
      isolatedByType.set(n.type, list);
    }
  }

  for (const [, list] of isolatedByType) {
    if (list.length <= 6) continue;
    const sorted = [...list].sort(
      (a, b) => score.get(b.id)! - score.get(a.id)! || a.id.localeCompare(b.id),
    );
    const headCount = Math.max(4, Math.min(12, Math.ceil(sorted.length / 7)));
    const hemi1 = sorted.filter((n) => (hashString(n.id) & 1) === 1);
    const hemi0 = sorted.filter((n) => (hashString(n.id) & 1) === 0);

    const heads: MemoryGraphNode[] = [];
    const headIds = new Set<string>();
    let i1 = 0;
    let i0 = 0;
    let turn = 1;
    while (heads.length < headCount && (i1 < hemi1.length || i0 < hemi0.length)) {
      if (turn === 1 && i1 < hemi1.length) {
        heads.push(hemi1[i1]);
        headIds.add(hemi1[i1].id);
        i1++;
      } else if (turn === 0 && i0 < hemi0.length) {
        heads.push(hemi0[i0]);
        headIds.add(hemi0[i0].id);
        i0++;
      } else if (i1 < hemi1.length) {
        heads.push(hemi1[i1]);
        headIds.add(hemi1[i1].id);
        i1++;
      } else if (i0 < hemi0.length) {
        heads.push(hemi0[i0]);
        headIds.add(hemi0[i0].id);
        i0++;
      }
      turn = 1 - turn;
    }

    const headsByHemi: [MemoryGraphNode[], MemoryGraphNode[]] = [
      heads.filter((h) => (hashString(h.id) & 1) === 0),
      heads.filter((h) => (hashString(h.id) & 1) === 1),
    ];
    const rrIndex: [number, number] = [0, 0];
    let rrAll = 0;

    for (const n of sorted) {
      if (headIds.has(n.id)) {
        depthOf.set(n.id, 0);
        continue;
      }
      const hemi = hashString(n.id) & 1;
      const pool = headsByHemi[hemi];
      let head: MemoryGraphNode;
      if (pool.length > 0) {
        head = pool[rrIndex[hemi] % pool.length];
        rrIndex[hemi]++;
      } else {
        head = heads[rrAll % heads.length];
        rrAll++;
      }
      parentOf.set(n.id, { parentId: head.id, linked: false });
      depthOf.set(n.id, 1);
    }
  }

  // Passe 4 : comptage des enfants directs.
  const childCount = new Map<string, number>();
  for (const [, rel] of parentOf) {
    childCount.set(rel.parentId, (childCount.get(rel.parentId) ?? 0) + 1);
  }

  const hierarchy = new Map<string, FractalNodeMeta>();
  for (const n of nodes) {
    const rel = parentOf.get(n.id);
    hierarchy.set(n.id, {
      id: n.id,
      depth: depthOf.get(n.id) ?? 0,
      parentId: rel ? rel.parentId : null,
      linkedToParent: rel ? rel.linked : false,
      childCount: childCount.get(n.id) ?? 0,
    });
  }
  return hierarchy;
}

const GOLDEN_ANGLE = Math.PI * (3 - Math.sqrt(5));

function fibonacciDirection(i: number, count: number, phaseOffset: number, bias?: Vec3): Vec3 {
  const y = count <= 1 ? 0 : 1 - (2 * (i + 0.5)) / count;
  const r = Math.sqrt(Math.max(0, 1 - y * y));
  const theta = phaseOffset + i * GOLDEN_ANGLE;
  let dir: Vec3 = [Math.cos(theta) * r, y, Math.sin(theta) * r];
  if (bias) {
    const bx = dir[0] + bias[0] * 0.65;
    const by = dir[1] + bias[1] * 0.65;
    const bz = dir[2] + bias[2] * 0.65;
    const len = Math.hypot(bx, by, bz) || 1;
    dir = [bx / len, by / len, bz / len];
  }
  return dir;
}

function roundVec3(v: Vec3): Vec3 {
  const round = (x: number) => Math.round(x * 1e5) / 1e5;
  return [round(v[0]), round(v[1]), round(v[2])];
}

/**
 * Place chaque fiche principale dans sa zone (ressorts/repulsion), puis deploie les
 * sous-noeuds en grappes fractales autour de leur parent ainsi que les micro-spores de faits.
 * Deterministe pour un graphe donne.
 */
export function layoutBrainGraphWithHierarchy(
  graph: MemoryGraph,
  iterations = 220,
): BrainLayoutResult {
  const nodes = [...graph.nodes].sort((a, b) => a.id.localeCompare(b.id));
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const hierarchy = buildBrainHierarchy(graph);

  const depth0Nodes = nodes.filter((n) => hierarchy.get(n.id)!.depth === 0);
  const d0Index = new Map(depth0Nodes.map((n, i) => [n.id, i]));
  const rng = mulberry32(hashString(nodes.map((n) => n.id).join("|")));

  const anchors: Vec3[] = depth0Nodes.map((n) =>
    regionAnchor(n.type, hashString(n.id) & 1 ? 1 : -1),
  );
  const d0Pos: Vec3[] = anchors.map((a, i) =>
    depth0Nodes[i].type === "soi"
      ? [a[0], a[1], a[2]]
      : constrain(
          [
            a[0] + (rng() - 0.5) * 0.3,
            a[1] + (rng() - 0.5) * 0.3,
            a[2] + (rng() - 0.5) * 0.3,
          ],
          0.9,
        ),
  );

  const rootAncestorOf = (id: string): string => {
    let cur = id;
    let guard = 0;
    while (guard < 4) {
      const p = hierarchy.get(cur)?.parentId;
      if (!p) break;
      cur = p;
      guard++;
    }
    return cur;
  };

  const seenProjected = new Set<string>();
  const projectedEdges: Array<readonly [number, number]> = [];
  for (const e of graph.edges) {
    if (!byId.has(e.source) || !byId.has(e.target)) continue;
    const ra = rootAncestorOf(e.source);
    const rb = rootAncestorOf(e.target);
    if (ra === rb) continue;
    const key = ra < rb ? `${ra}|${rb}` : `${rb}|${ra}`;
    if (seenProjected.has(key)) continue;
    seenProjected.add(key);
    const ia = d0Index.get(ra);
    const ib = d0Index.get(rb);
    if (ia !== undefined && ib !== undefined) {
      projectedEdges.push([ia, ib]);
    }
  }

  const n0 = depth0Nodes.length;
  for (let it = 0; it < iterations; it++) {
    const cooling = 1 - it / iterations;
    const force: Vec3[] = d0Pos.map(() => [0, 0, 0]);

    for (let i = 0; i < n0; i++) {
      for (let j = i + 1; j < n0; j++) {
        const dx = d0Pos[i][0] - d0Pos[j][0];
        const dy = d0Pos[i][1] - d0Pos[j][1];
        const dz = d0Pos[i][2] - d0Pos[j][2];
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
    for (const [a, b] of projectedEdges) {
      const dx = d0Pos[b][0] - d0Pos[a][0];
      const dy = d0Pos[b][1] - d0Pos[a][1];
      const dz = d0Pos[b][2] - d0Pos[a][2];
      const d = Math.max(Math.sqrt(dx * dx + dy * dy + dz * dz), 1e-4);
      const f = (d - 0.32) * 0.06;
      force[a][0] += (dx / d) * f;
      force[a][1] += (dy / d) * f;
      force[a][2] += (dz / d) * f;
      force[b][0] -= (dx / d) * f;
      force[b][1] -= (dy / d) * f;
      force[b][2] -= (dz / d) * f;
    }
    for (let i = 0; i < n0; i++) {
      if (depth0Nodes[i].type === "soi") continue;
      const step = 0.6 * cooling + 0.05;
      const next: Vec3 = [
        d0Pos[i][0] + (force[i][0] + (anchors[i][0] - d0Pos[i][0]) * 0.03) * step,
        d0Pos[i][1] + (force[i][1] + (anchors[i][1] - d0Pos[i][1]) * 0.03) * step,
        d0Pos[i][2] + (force[i][2] + (anchors[i][2] - d0Pos[i][2]) * 0.03) * step,
      ];
      d0Pos[i] = constrain(next, 0.9);
    }
  }

  const positions = new Map<string, Vec3>();
  for (let i = 0; i < n0; i++) {
    positions.set(depth0Nodes[i].id, roundVec3(d0Pos[i]));
  }

  const childrenByParent = new Map<string, MemoryGraphNode[]>();
  for (const node of nodes) {
    const meta = hierarchy.get(node.id)!;
    if (meta.parentId) {
      const list = childrenByParent.get(meta.parentId) ?? [];
      list.push(node);
      childrenByParent.set(meta.parentId, list);
    }
  }

  // Placement depth 1 autour de chaque parent depth 0.
  for (const parent of depth0Nodes) {
    const siblings = (childrenByParent.get(parent.id) ?? []).filter(
      (c) => hierarchy.get(c.id)!.depth === 1,
    );
    if (siblings.length === 0) continue;
    const pPos = positions.get(parent.id)!;
    const phase = (hashString(parent.id) % 360) * (Math.PI / 180);
    for (let i = 0; i < siblings.length; i++) {
      const child = siblings[i];
      const dir = fibonacciDirection(i, siblings.length, phase);
      const orbitR =
        nodeRadius(parent, 0) +
        nodeRadius(child, 1) +
        0.055 +
        0.011 * Math.min(siblings.length, 10);
      const raw: Vec3 = [
        pPos[0] + dir[0] * orbitR,
        pPos[1] + dir[1] * orbitR,
        pPos[2] + dir[2] * orbitR,
      ];
      positions.set(child.id, roundVec3(constrain(raw, 0.94)));
    }
  }

  // Placement depth 2 autour de chaque parent depth 1, oriente vers l'exterieur.
  const depth1Nodes = nodes.filter((n) => hierarchy.get(n.id)!.depth === 1);
  for (const parent of depth1Nodes) {
    const siblings = (childrenByParent.get(parent.id) ?? []).filter(
      (c) => hierarchy.get(c.id)!.depth === 2,
    );
    if (siblings.length === 0) continue;
    const pPos = positions.get(parent.id)!;
    const gpId = hierarchy.get(parent.id)!.parentId;
    const gpPos = gpId ? positions.get(gpId) : undefined;
    let bias: Vec3 | undefined;
    if (gpPos) {
      const dx = pPos[0] - gpPos[0];
      const dy = pPos[1] - gpPos[1];
      const dz = pPos[2] - gpPos[2];
      const len = Math.hypot(dx, dy, dz);
      if (len > 1e-4) bias = [dx / len, dy / len, dz / len];
    }
    const phase = (hashString(parent.id) % 360) * (Math.PI / 180);
    for (let i = 0; i < siblings.length; i++) {
      const child = siblings[i];
      const dir = fibonacciDirection(i, siblings.length, phase, bias);
      const orbitR =
        nodeRadius(parent, 1) +
        nodeRadius(child, 2) +
        0.036 +
        0.007 * Math.min(siblings.length, 8);
      const raw: Vec3 = [
        pPos[0] + dir[0] * orbitR,
        pPos[1] + dir[1] * orbitR,
        pPos[2] + dir[2] * orbitR,
      ];
      positions.set(child.id, roundVec3(constrain(raw, 0.95)));
    }
  }

  // Micro-spores de faits autour de chaque entite.
  const spores: FractalSpore[] = [];
  for (const node of nodes) {
    if (node.fact_count <= 0) continue;
    const pPos = positions.get(node.id);
    if (!pPos) continue;
    const meta = hierarchy.get(node.id)!;
    const count = Math.min(node.fact_count, 8);
    const phase = ((hashString(node.id) >>> 4) % 360) * (Math.PI / 180);
    const baseR = nodeRadius(node, meta.depth);
    for (let i = 0; i < count; i++) {
      const dir = fibonacciDirection(i, count, phase);
      const orbitR = baseR + 0.028 + 0.004 * (i % 3);
      const raw: Vec3 = [
        pPos[0] + dir[0] * orbitR,
        pPos[1] + dir[1] * orbitR,
        pPos[2] + dir[2] * orbitR,
      ];
      spores.push({
        id: `${node.id}:s${i}`,
        parentId: node.id,
        type: node.type,
        position: roundVec3(constrain(raw, 0.96)),
        radius: 0.0042 + 0.0005 * (i % 3),
      });
    }
  }

  return { positions, hierarchy, spores };
}

export function layoutBrainGraph(graph: MemoryGraph, iterations = 220): Map<string, Vec3> {
  return layoutBrainGraphWithHierarchy(graph, iterations).positions;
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
