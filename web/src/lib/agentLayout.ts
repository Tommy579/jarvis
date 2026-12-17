import type { NodeDisplay } from "./agentDisplay";
import {
  CEO_ORCHESTRATOR_NODE_ID,
  GENERAL_SUBAGENT_NODE_ID,
  HEARTBEAT_ORCHESTRATOR_NODE_ID,
  MAIN_AGENT_NODE_ID,
  TIKTOK_AGENT_NODE_ID,
  TRADING_ORCHESTRATOR_NODE_ID,
  type AgentScene,
  type SceneNode,
} from "./agentScene";
import { ORCHESTRATOR_NODE_ID } from "./goalTopology";

export const RADIUS = [58, 40, 30] as const;
/** Zoom auquel la lisibilité est garantie. */
export const LABEL_ZOOM = 0.5;

export interface PlacedNode {
  id: string;
  x: number;
  y: number;
  level: 0 | 1 | 2;
  parentIds: string[];
  labelSide: "up" | "down";
}

export interface PlacedEdge {
  id: string;
  fromId: string;
  toId: string;
}

export interface AgentLayout {
  nodes: PlacedNode[];
  byId: Record<string, PlacedNode>;
  edges: PlacedEdge[];
  /** Étendue des disques, noms non compris. */
  bounds: { minX: number; minY: number; maxX: number; maxY: number };
}

// ---------------------------------------------------------------------------
// Lisibilité
// ---------------------------------------------------------------------------

const CHAR_WIDTH = 7.4;
const LABEL_PADDING = 8;
const LABEL_HEIGHT = 2 * 18;
const LABEL_GAP = 11;
/** Distance minimale entre le bord d'un agent et un lien qui ne le concerne pas. */
const LINK_CLEARANCE = 6;

interface Point {
  x: number;
  y: number;
}

interface Box {
  left: number;
  right: number;
  top: number;
  bottom: number;
}

function labelWidth(name: string): number {
  return (name.length * CHAR_WIDTH + LABEL_PADDING) / LABEL_ZOOM;
}

/** Place occupée par le nom et le statut, en unités de la carte, au zoom `LABEL_ZOOM`. */
export function labelBox(node: PlacedNode, name: string): Box {
  const half = labelWidth(name) / 2;
  const near = RADIUS[node.level] + LABEL_GAP / LABEL_ZOOM;
  const far = near + LABEL_HEIGHT / LABEL_ZOOM;
  return {
    left: node.x - half,
    right: node.x + half,
    top: node.labelSide === "up" ? node.y - far : node.y + near,
    bottom: node.labelSide === "up" ? node.y - near : node.y + far,
  };
}

function distanceToSegment(p: Point, a: Point, b: Point): number {
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const length2 = dx * dx + dy * dy;
  const t =
    length2 === 0
      ? 0
      : Math.max(0, Math.min(1, ((p.x - a.x) * dx + (p.y - a.y) * dy) / length2));
  const ex = p.x - a.x - t * dx;
  const ey = p.y - a.y - t * dy;
  return Math.sqrt(ex * ex + ey * ey);
}

function boxesOverlap(a: Box, b: Box): boolean {
  return a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom;
}

function discHitsBox(node: PlacedNode, box: Box): boolean {
  const dx = node.x - Math.max(box.left, Math.min(node.x, box.right));
  const dy = node.y - Math.max(box.top, Math.min(node.y, box.bottom));
  return dx * dx + dy * dy < RADIUS[node.level] ** 2;
}

function discsOverlap(a: PlacedNode, b: PlacedNode): boolean {
  const reach = RADIUS[a.level] + RADIUS[b.level];
  return (a.x - b.x) ** 2 + (a.y - b.y) ** 2 < reach * reach;
}

function linkHitsNode(node: PlacedNode, from: Point, to: Point): boolean {
  return distanceToSegment(node, from, to) < RADIUS[node.level] + LINK_CLEARANCE;
}

/** Une ligne par recouvrement (disque ou nom) et par lien qui frôle un agent non relié. */
export function findConflicts(layout: AgentLayout, names: Record<string, string>): string[] {
  const conflicts: string[] = [];
  const boxes = layout.nodes.map((node) => labelBox(node, names[node.id] ?? node.id));
  layout.nodes.forEach((a, i) => {
    for (let j = i + 1; j < layout.nodes.length; j += 1) {
      const b = layout.nodes[j];
      if (discsOverlap(a, b)) conflicts.push(`${a.id} recouvre ${b.id}`);
      if (discHitsBox(a, boxes[j])) conflicts.push(`${a.id} recouvre le nom de ${b.id}`);
      if (discHitsBox(b, boxes[i])) conflicts.push(`${b.id} recouvre le nom de ${a.id}`);
      if (boxesOverlap(boxes[i], boxes[j])) {
        conflicts.push(`le nom de ${a.id} recouvre celui de ${b.id}`);
      }
    }
  });
  for (const edge of layout.edges) {
    const from = layout.byId[edge.fromId];
    const to = layout.byId[edge.toId];
    for (const node of layout.nodes) {
      if (node !== from && node !== to && linkHitsNode(node, from, to)) {
        conflicts.push(`le lien ${edge.id} traverse ${node.id}`);
      }
    }
  }
  return conflicts;
}

// ---------------------------------------------------------------------------
// Liens
// ---------------------------------------------------------------------------

/** Parents présents dans la scène, sans les liens déjà couverts par un chemin plus long. */
function resolveParents(scene: AgentScene): Map<string, string[]> {
  const parents = new Map<string, Set<string>>(scene.nodes.map((n) => [n.id, new Set()]));
  const link = (from: string, to: string) => {
    if (from !== to && parents.has(from)) parents.get(to)?.add(from);
  };
  for (const node of scene.nodes) for (const id of node.parentIds) link(id, node.id);
  // Les étapes sans suite vont aussi à la vérification, ce que parentIds ne dit pas.
  for (const edge of scene.edges) link(edge.fromId, edge.toId);

  // Sans mission, la vérification suit les agents en veille plutôt que Jarvis.
  const standby = scene.nodes.filter(
    (n) => n.goalId === ORCHESTRATOR_NODE_ID && n.kind === "worker"
  );
  if (parents.has(IDLE_VERIFIER_ID) && standby.length > 0) {
    parents.set(IDLE_VERIFIER_ID, new Set(standby.map((n) => n.id)));
  }

  const reaches = (from: string, to: string): boolean => {
    const seen = new Set<string>();
    const queue = [to];
    while (queue.length > 0) {
      for (const id of parents.get(queue.pop()!)!) {
        if (id === from) return true;
        if (!seen.has(id)) {
          seen.add(id);
          queue.push(id);
        }
      }
    }
    return false;
  };
  for (const [id, set] of parents) {
    if (set.size < 2) continue;
    for (const parent of [...set]) {
      set.delete(parent);
      if (!reaches(parent, id)) set.add(parent);
    }
  }
  return new Map([...parents].map(([id, set]) => [id, [...set]]));
}

// ---------------------------------------------------------------------------
// Rangées : les étapes d'une mission, ou les projets business
// ---------------------------------------------------------------------------

const MAX_PER_LAYER = 5;
const MAX_MOVES = 120;
const MAX_STRETCHES = 6;
const STRETCH = 1.15;
const TABU_MOVES = 6;

/** `along` suit la progression de la branche, `across` est l'axe où l'agent peut glisser. */
interface LayerItem {
  id: string;
  layer: number;
  along: number;
  across: number;
  radius: number;
  fixed: boolean;
}

interface LayerOptions {
  /** Écart voulu, puis écart minimal, entre deux agents d'une même rangée. */
  step: number;
  minGap: number;
}

/**
 * Fait glisser les agents dans leur rangée jusqu'à ce qu'aucun lien n'en traverse un autre.
 * Étirer les rangées finit par ouvrir un passage à chaque lien.
 */
function untangle(
  start: LayerItem[],
  links: Array<[number, number]>,
  { step, minGap }: LayerOptions
): LayerItem[] {
  const count = start.length;
  const clear = start.map((item) => item.radius + LINK_CLEARANCE + 1);
  const linksOf = start.map((_, i) => links.filter(([a, b]) => a === i || b === i));
  const otherLinks = start.map((_, i) => links.filter(([a, b]) => a !== i && b !== i));
  const pos: Point[] = start.map((item) => ({ x: item.along, y: item.across }));

  // Appelé des centaines de milliers de fois : ni racine carrée ni objet intermédiaire.
  const blocked = (k: number, link: [number, number]) => {
    const p = pos[k];
    const a = pos[link[0]];
    const b = pos[link[1]];
    const margin = clear[k];
    if (p.x < a.x - margin && p.x < b.x - margin) return false;
    if (p.x > a.x + margin && p.x > b.x + margin) return false;
    const dx = b.x - a.x;
    const dy = b.y - a.y;
    const px = p.x - a.x;
    const py = p.y - a.y;
    const length2 = dx * dx + dy * dy;
    const cross = px * dy - py * dx;
    if (cross * cross >= margin * margin * length2) return false;
    const dot = px * dx + py * dy;
    if (dot <= 0) return px * px + py * py < margin * margin;
    if (dot >= length2) return (p.x - b.x) ** 2 + (p.y - b.y) ** 2 < margin * margin;
    return true;
  };
  const tooClose = (i: number, k: number) =>
    k !== i && start[k].layer === start[i].layer && Math.abs(pos[k].y - pos[i].y) < minGap;
  const conflictsOf = (i: number, limit: number) => {
    let total = 0;
    for (let k = 0; k < count; k += 1) if (tooClose(i, k)) total += 2;
    for (const link of otherLinks[i]) {
      if (total > limit) return total;
      if (blocked(i, link)) total += 1;
    }
    for (const link of linksOf[i]) {
      if (total > limit) return total;
      for (let k = 0; k < count; k += 1) {
        if (k !== link[0] && k !== link[1] && blocked(k, link)) total += 1;
      }
    }
    return total;
  };

  const scores = start.map(() => 0);
  /** Ajoute aux scores, ou en retire, les conflits où l'agent `i` intervient. */
  const tally = (i: number, sign: 1 | -1) => {
    for (let k = 0; k < count; k += 1) {
      if (tooClose(i, k)) {
        scores[i] += 2 * sign;
        scores[k] += 2 * sign;
      }
    }
    const add = (k: number, link: [number, number]) => {
      if (!blocked(k, link)) return;
      scores[k] += sign;
      scores[link[0]] += sign;
      scores[link[1]] += sign;
    };
    for (const link of otherLinks[i]) add(i, link);
    for (const link of linksOf[i]) {
      for (let k = 0; k < count; k += 1) if (k !== link[0] && k !== link[1]) add(k, link);
    }
  };

  let best = start;
  let bestTotal = Infinity;
  for (let stretch = 0, scale = 1; stretch <= MAX_STRETCHES; stretch += 1, scale *= STRETCH) {
    start.forEach((item, i) => (pos[i].y = item.across * scale));
    const home = pos.map((p) => p.y);
    const reach = Math.max(...home.map(Math.abs)) + step * scale;
    const tabuUntil = start.map(() => 0);
    start.forEach((_, i) => (scores[i] = conflictsOf(i, Infinity)));

    for (let move = 1; move <= MAX_MOVES; move += 1) {
      const total = scores.reduce((sum, score) => sum + score, 0);
      if (total < bestTotal) {
        bestTotal = total;
        best = start.map((item, i) => ({ ...item, across: pos[i].y }));
      }
      if (total === 0) return best;

      let worst = -1;
      scores.forEach((score, i) => {
        if (score === 0 || start[i].fixed || tabuUntil[i] >= move) return;
        if (worst < 0 || score > scores[worst]) worst = i;
      });
      if (worst < 0) continue;

      tally(worst, -1);
      const from = pos[worst].y;
      const shift = start[worst].radius + 12;
      let target = from;
      let targetScore = Infinity;
      for (let k = 1; k * shift <= 2 * reach; k += 1) {
        for (const y of [from - k * shift, from + k * shift]) {
          if (Math.abs(y) > reach) continue;
          pos[worst].y = y;
          const score = conflictsOf(worst, targetScore);
          const closer = Math.abs(y - home[worst]) < Math.abs(target - home[worst]);
          if (score < targetScore || (score === targetScore && closer)) {
            target = y;
            targetScore = score;
          }
        }
      }
      pos[worst].y = target;
      tally(worst, 1);
      tabuUntil[worst] = move + TABU_MOVES;
    }
  }
  return best;
}

/** Découpe une vague en rangées de taille maximale donnée. */
function chunk<T>(items: T[], size: number): T[][] {
  const out: T[][] = [];
  for (let i = 0; i < items.length; i += size) out.push(items.slice(i, i + size));
  return out;
}

/** Répartit une rangée autour de 0 ; une sur deux est décalée d'un demi-pas. */
function spread(index: number, count: number, step: number, shifted: boolean): number {
  return (index - (count - 1) / 2 + (shifted ? 0.5 : 0)) * step;
}

// ---------------------------------------------------------------------------
// Placement
// ---------------------------------------------------------------------------

const IDLE_VERIFIER_ID = "agent:hocs";
const STEP_X = 270;
const STEP_Y = 180;
/** Écart à partir duquel deux noms placés du même côté ne touchent pas l'agent voisin. */
const MIN_GAP_Y = 160;
const NAME_MARGIN = 24;
const MISSION_X = 430;
/** Les missions parties de Projets business ou de Heartbeat commencent à leur droite. */
const SECTOR_MISSION_X = 680;
const MISSION_GAP = 60;
/** Largeur des tranches qui décrivent le contour d'une branche. */
const SLICE = 20;
const CHILDREN_PER_ROW = 4;
const CHILD_ROW_STEP = 205;
const CHILDREN_SHIFT_X = 94;

/** Angle en degrés (0 à droite, sens horaire) et rayon, repris de la maquette. */
const SECTORS: Array<{ id: string; angle: number; radius: number }> = [
  { id: CEO_ORCHESTRATOR_NODE_ID, angle: -57, radius: 400 },
  { id: TIKTOK_AGENT_NODE_ID, angle: -106, radius: 400 },
  { id: HEARTBEAT_ORCHESTRATOR_NODE_ID, angle: 49, radius: 440 },
  { id: TRADING_ORCHESTRATOR_NODE_ID, angle: 98, radius: 400 },
  { id: GENERAL_SUBAGENT_NODE_ID, angle: 72, radius: 300 },
  { id: "agent:memory", angle: -143, radius: 350 },
  { id: "agent:vision", angle: -163, radius: 480 },
  { id: "agent:voice", angle: 178, radius: 340 },
  { id: "agent:triage", angle: 161, radius: 490 },
  { id: "agent:deep", angle: 142, radius: 355 },
  { id: "agent:mcp", angle: 124, radius: 490 },
];
const UNKNOWN_SECTOR = { angle: -125, radius: 560 };

/** Place du sous-agent par rapport à son responsable. */
const CHILD_OFFSETS: Record<string, Point> = {
  [HEARTBEAT_ORCHESTRATOR_NODE_ID]: { x: 197, y: 141 },
  [TRADING_ORCHESTRATOR_NODE_ID]: { x: 192, y: 114 },
};

function polar(angle: number, radius: number): Point {
  const rad = (angle * Math.PI) / 180;
  return { x: Math.cos(rad) * radius * 1.12, y: Math.sin(rad) * radius * 0.9 };
}

/**
 * Places possibles d'un secteur, de la plus proche de la maquette à la plus éloignée :
 * d'abord vers l'extérieur le long de son angle, puis en tournant autour de Jarvis.
 */
const SECTOR_MOVES = (() => {
  const moves: Array<{ stretch: number; turn: number; cost: number }> = [];
  for (let i = 0; i <= 80; i += 1) {
    const stretch = i * 0.1;
    for (let turn = -90; turn <= 90; turn += 5) {
      moves.push({ stretch, turn, cost: stretch + Math.abs(turn) / 30 });
    }
  }
  return moves.sort((a, b) => a.cost - b.cost || Math.abs(a.turn) - Math.abs(b.turn));
})();

/** Au-delà de cet écart vertical, ni les disques ni les noms ne peuvent se toucher. */
const FAR_APART = 2 * (RADIUS[0] + (LABEL_GAP + LABEL_HEIGHT) / LABEL_ZOOM);

class Placer {
  readonly placed: PlacedNode[] = [];
  private readonly byId = new Map<string, PlacedNode>();
  private readonly boxes = new Map<PlacedNode, Box>();
  private readonly links: Array<[PlacedNode, PlacedNode]> = [];

  constructor(
    private readonly parents: Map<string, string[]>,
    private readonly nameOf: (id: string) => string,
    private readonly levelOf: (id: string) => 0 | 1 | 2
  ) {}

  node(id: string, at: Point): PlacedNode {
    return {
      id,
      x: Math.round(at.x * 10) / 10,
      y: Math.round(at.y * 10) / 10,
      level: this.levelOf(id),
      parentIds: this.parentsOf(id),
      labelSide: "down",
    };
  }

  parentsOf(id: string): string[] {
    return this.parents.get(id) ?? [];
  }

  width(id: string): number {
    return labelWidth(this.nameOf(id));
  }

  box(node: PlacedNode): Box {
    return labelBox(node, this.nameOf(node.id));
  }

  add(group: PlacedNode[]): void {
    this.links.push(...this.linksWith(group));
    for (const node of group) {
      this.placed.push(node);
      this.byId.set(node.id, node);
      this.boxes.set(node, this.box(node));
    }
  }

  /** Liens internes au groupe, ou entre le groupe et les agents déjà posés. */
  private linksWith(group: PlacedNode[]): Array<[PlacedNode, PlacedNode]> {
    const own = new Map(group.map((n) => [n.id, n]));
    const links: Array<[PlacedNode, PlacedNode]> = [];
    for (const node of group) {
      for (const id of node.parentIds) {
        const parent = own.get(id) ?? this.byId.get(id);
        if (parent) links.push([parent, node]);
      }
    }
    for (const child of this.placed) {
      for (const id of child.parentIds) {
        const parent = own.get(id);
        if (parent) links.push([parent, child]);
      }
    }
    return links;
  }

  /** Nombre de conflits qu'ajouterait le groupe ; s'arrête dès que `limit` est atteint. */
  conflicts(group: PlacedNode[], limit: number): number {
    let total = 0;
    for (const node of group) {
      const box = this.box(node);
      for (const other of this.placed) {
        if (Math.abs(other.y - node.y) > FAR_APART) continue;
        const otherBox = this.boxes.get(other)!;
        if (
          discsOverlap(node, other) ||
          discHitsBox(node, otherBox) ||
          discHitsBox(other, box) ||
          boxesOverlap(box, otherBox)
        ) {
          total += 1;
        }
      }
      for (const [from, to] of this.links) if (linkHitsNode(node, from, to)) total += 1;
      if (total >= limit) return total;
    }
    for (const [from, to] of this.linksWith(group)) {
      for (const node of this.placed) {
        if (node !== from && node !== to && linkHitsNode(node, from, to)) total += 1;
      }
      for (const node of group) {
        if (node !== from && node !== to && linkHitsNode(node, from, to)) total += 1;
      }
      if (total >= limit) return total;
    }
    return total;
  }

  /** Met chaque nom du côté que le moins de liens traversent, sans créer de recouvrement. */
  chooseLabelSides(): void {
    for (const node of this.placed) {
      const current = this.boxes.get(node)!;
      const crossings = this.crossings(current);
      if (crossings === 0) continue;
      const flipped: PlacedNode = { ...node, labelSide: node.labelSide === "up" ? "down" : "up" };
      const box = this.box(flipped);
      const free = this.placed.every(
        (other) =>
          other === node || !(discHitsBox(other, box) || boxesOverlap(box, this.boxes.get(other)!))
      );
      if (free && this.crossings(box) < crossings) {
        node.labelSide = flipped.labelSide;
        this.boxes.set(node, box);
      }
    }
  }

  private crossings(box: Box): number {
    return this.links.filter(([a, b]) => segmentHitsBox(a, b, box)).length;
  }
}

function segmentHitsBox(a: Point, b: Point, box: Box): boolean {
  let enter = 0;
  let leave = 1;
  for (const [start, delta, low, high] of [
    [a.x, b.x - a.x, box.left, box.right],
    [a.y, b.y - a.y, box.top, box.bottom],
  ]) {
    if (delta === 0) {
      if (start < low || start > high) return false;
      continue;
    }
    const t1 = (low - start) / delta;
    const t2 = (high - start) / delta;
    enter = Math.max(enter, Math.min(t1, t2));
    leave = Math.min(leave, Math.max(t1, t2));
  }
  return enter <= leave;
}

/** Une mission autour de son chef, posé en (0, 0) : une colonne par vague, de gauche à droite. */
function layoutMission(chiefId: string, members: SceneNode[], placer: Placer): LayerItem[] {
  const byWave = new Map<number, SceneNode[]>();
  const closing: SceneNode[] = [];
  for (const node of members) {
    if (node.waveIndex === undefined) closing.push(node);
    else byWave.set(node.waveIndex, [...(byWave.get(node.waveIndex) ?? []), node]);
  }
  const waves = [...byWave.keys()].sort((a, b) => a - b).map((wave) => byWave.get(wave)!);
  if (closing.length > 0) waves.push(closing);

  const items: LayerItem[] = [
    { id: chiefId, layer: 0, along: 0, across: 0, radius: RADIUS[1], fixed: true },
  ];
  const indexOf = new Map([[chiefId, 0]]);
  let previousHalf = placer.width(chiefId) / 2;
  let x = 0;
  let layer = 0;
  for (const wave of waves) {
    // Chaque étape se met à la hauteur de celles dont elle dépend.
    const heights = new Map(
      wave.map((node) => {
        const known = placer
          .parentsOf(node.id)
          .flatMap((id) => (indexOf.has(id) ? [items[indexOf.get(id)!].across] : []));
        return [node.id, known.reduce((sum, y) => sum + y, 0) / Math.max(1, known.length)];
      })
    );
    const ordered = [...wave].sort((a, b) => heights.get(a.id)! - heights.get(b.id)!);
    chunk(ordered, MAX_PER_LAYER).forEach((column, columnIndex) => {
      const half = Math.max(...column.map((node) => placer.width(node.id))) / 2;
      x += Math.max(STEP_X, previousHalf + half + NAME_MARGIN);
      previousHalf = half;
      layer += 1;
      column.forEach((node, i) => {
        indexOf.set(node.id, items.length);
        items.push({
          id: node.id,
          layer,
          along: x,
          across: spread(i, column.length, STEP_Y, columnIndex % 2 === 1),
          radius: RADIUS[2],
          // La vérification reste en face du chef ; ce sont les étapes qui s'écartent.
          fixed: node.waveIndex === undefined,
        });
      });
    });
  }
  return untangle(items, linksBetween(items, placer), { step: STEP_Y, minGap: MIN_GAP_Y });
}

function linksBetween(items: LayerItem[], placer: Placer): Array<[number, number]> {
  const indexOf = new Map(items.map((item, i) => [item.id, i]));
  return items.flatMap((item, i) =>
    placer.parentsOf(item.id).flatMap((id): Array<[number, number]> => {
      const parent = indexOf.get(id);
      return parent === undefined ? [] : [[parent, i]];
    })
  );
}

/** Un nombre variable d'enfants (les projets business), en rangées au-dessus du responsable. */
function layoutChildren(
  headId: string,
  children: SceneNode[],
  placer: Placer
): Array<{ id: string; at: Point }> {
  const widest = Math.max(...children.map((node) => placer.width(node.id)));
  const step = Math.max(180, widest + NAME_MARGIN);
  const items: LayerItem[] = [
    { id: headId, layer: 0, along: 0, across: 0, radius: RADIUS[1], fixed: true },
  ];
  chunk(children, CHILDREN_PER_ROW).forEach((row, rowIndex) => {
    row.forEach((node, i) => {
      items.push({
        id: node.id,
        layer: rowIndex + 1,
        along: (rowIndex + 1) * CHILD_ROW_STEP,
        across: spread(i, row.length, step, rowIndex % 2 === 1) + CHILDREN_SHIFT_X,
        radius: RADIUS[2],
        fixed: false,
      });
    });
  });
  return untangle(items, linksBetween(items, placer), { step, minGap: step })
    .slice(1)
    .map((item) => ({ id: item.id, at: { x: item.across, y: -item.along } }));
}

const BUSINESS_ZONE = 0;
const GENERAL_ZONE = 1;
const HEARTBEAT_ZONE = 2;

function zoneOf(chief: SceneNode): number {
  if (chief.parentIds.includes(CEO_ORCHESTRATOR_NODE_ID)) return BUSINESS_ZONE;
  if (chief.parentIds.includes(HEARTBEAT_ORCHESTRATOR_NODE_ID)) return HEARTBEAT_ZONE;
  return GENERAL_ZONE;
}

/**
 * Empile les branches de haut en bas, au plus près : chacune descend jusqu'à toucher le
 * contour de celles du dessus, au lieu de réserver un rectangle entier.
 */
function stackBranches(
  branches: Array<{ x: number; items: LayerItem[] }>,
  placer: Placer
): { chiefs: number[]; top: number; bottom: number } {
  const chiefs: number[] = [];
  const floor = new Map<number, number>();
  let top = Infinity;
  let bottom = -Infinity;
  for (const { x, items } of branches) {
    const outline = outlineOf(x, items, placer);
    let chiefY = chiefs.length === 0 ? 0 : -Infinity;
    for (const [slice, span] of outline) {
      const above = floor.get(slice);
      if (above !== undefined) chiefY = Math.max(chiefY, above + MISSION_GAP - span.top);
    }
    chiefs.push(chiefY);
    for (const [slice, span] of outline) {
      floor.set(slice, Math.max(floor.get(slice) ?? -Infinity, chiefY + span.bottom));
      top = Math.min(top, chiefY + span.top);
      bottom = Math.max(bottom, chiefY + span.bottom);
    }
  }
  return { chiefs, top, bottom };
}

/** Hauteurs occupées par une branche (agents, noms, liens), par tranche verticale. */
function outlineOf(
  x: number,
  items: LayerItem[],
  placer: Placer
): Map<number, { top: number; bottom: number }> {
  const outline = new Map<number, { top: number; bottom: number }>();
  const cover = (left: number, right: number, spanAt: (x: number) => [number, number]) => {
    for (let slice = Math.floor(left / SLICE); slice <= Math.ceil(right / SLICE); slice += 1) {
      const [top, bottom] = spanAt(Math.max(left, Math.min(right, slice * SLICE)));
      const known = outline.get(slice);
      outline.set(slice, {
        top: Math.min(known?.top ?? Infinity, top),
        bottom: Math.max(known?.bottom ?? -Infinity, bottom),
      });
    }
  };
  for (const item of items) {
    const node = placer.node(item.id, { x: x + item.along, y: item.across });
    const box = placer.box(node);
    const half = item.radius + NAME_MARGIN;
    cover(node.x - half, node.x + half, () => [node.y - item.radius, node.y + item.radius]);
    cover(box.left, box.right, () => [box.top, box.bottom]);
  }
  for (const [from, to] of linksBetween(items, placer)) {
    const [a, b] = [items[from], items[to]].sort((p, q) => p.along - q.along);
    const slope = (b.across - a.across) / Math.max(1, b.along - a.along);
    cover(x + a.along, x + b.along, (at) => {
      const y = a.across + (at - x - a.along) * slope;
      return [y, y];
    });
  }
  return outline;
}

const byText = (a: string, b: string) => (a < b ? -1 : a > b ? 1 : 0);

/**
 * Donne à chaque agent une place fixe. Seuls la structure de la scène et les noms comptent :
 * ni le statut, ni l'avancement, ni l'ordre d'arrivée des missions ne déplacent un agent.
 */
export function layoutAgents(
  scene: AgentScene,
  display: Record<string, NodeDisplay>
): AgentLayout {
  const sceneById = new Map(scene.nodes.map((node) => [node.id, node]));
  const nameOf = (id: string) => display[id]?.name ?? sceneById.get(id)?.label ?? id;
  const levelOf = (id: string): 0 | 1 | 2 => {
    const known = display[id]?.level;
    if (known !== undefined) return known;
    if (id === MAIN_AGENT_NODE_ID) return 0;
    return sceneById.get(id)?.kind === "orchestrator" && id !== GENERAL_SUBAGENT_NODE_ID ? 1 : 2;
  };
  const placer = new Placer(resolveParents(scene), nameOf, levelOf);

  // Les membres de chaque branche, missions comprises, sont regroupés sous leur responsable.
  const sectorIds = new Set(SECTORS.map((sector) => sector.id));
  const chiefs = scene.nodes.filter((n) => n.kind === "orchestrator" && !sectorIds.has(n.id));
  const missionKey = (node: SceneNode) =>
    node.id === IDLE_VERIFIER_ID ? ORCHESTRATOR_NODE_ID : node.goalId;
  const membersOf = (key: string) =>
    scene.nodes.filter((n) => n.kind !== "orchestrator" && missionKey(n) === key);

  if (sceneById.has(MAIN_AGENT_NODE_ID)) {
    placer.add([placer.node(MAIN_AGENT_NODE_ID, { x: 0, y: 0 })]);
  }

  // Missions : business en haut, générales au milieu, Heartbeat en bas.
  const branches = chiefs
    .map((chief) => ({ chief, key: chief.goalId ?? chief.id, zone: zoneOf(chief) }))
    .sort((a, b) => a.zone - b.zone || byText(a.key, b.key))
    .map(({ chief, key, zone }) => ({
      zone,
      idle: chief.goalId === undefined,
      x: zone === GENERAL_ZONE ? MISSION_X : SECTOR_MISSION_X,
      items: layoutMission(chief.id, membersOf(key), placer),
    }));
  const stack = stackBranches(branches, placer);
  // Une mission seule reste près de son responsable, la branche générale face à Jarvis.
  const middle = branches.findIndex((branch) => branch.zone === GENERAL_ZONE);
  const alone = branches.filter((branch) => !branch.idle).length <= 1;
  const center = alone && middle >= 0 ? stack.chiefs[middle] : (stack.top + stack.bottom) / 2;
  branches.forEach(({ x, items }, i) => {
    const chiefY = stack.chiefs[i] - center;
    placer.add(
      items.map((item) => placer.node(item.id, { x: x + item.along, y: chiefY + item.across }))
    );
  });

  // Secteurs fixes, repoussés seulement si une mission occupe leur place.
  const done = new Set(placer.placed.map((node) => node.id));
  const hasSector = (id = "") => sectorIds.has(id) && sceneById.has(id);
  const others = scene.nodes
    .filter((n) => !done.has(n.id) && !sectorIds.has(n.id) && !hasSector(n.goalId))
    .map((n) => ({ id: n.id, ...UNKNOWN_SECTOR }));
  for (const { id, angle, radius } of [...SECTORS, ...others]) {
    if (!sceneById.has(id)) continue;
    const children = membersOf(id).sort((a, b) => byText(a.id, b.id));
    const offset = CHILD_OFFSETS[id];
    const relative =
      children.length === 0
        ? []
        : offset
          ? children.map((n, i) => ({ id: n.id, at: { x: offset.x, y: offset.y + i * STEP_Y } }))
          : layoutChildren(id, children, placer);
    const groupAt = (at: Point) => {
      const group = [
        placer.node(id, at),
        ...relative.map((r) => placer.node(r.id, { x: at.x + r.at.x, y: at.y + r.at.y })),
      ];
      for (const node of group) node.labelSide = node.y < 0 ? "up" : "down";
      return group;
    };
    let best = groupAt(polar(angle, radius));
    let fewest = placer.conflicts(best, Infinity);
    for (const move of SECTOR_MOVES) {
      if (fewest === 0) break;
      const group = groupAt(polar(angle + move.turn, radius * (1 + move.stretch)));
      const count = placer.conflicts(group, fewest);
      if (count < fewest) {
        best = group;
        fewest = count;
      }
    }
    placer.add(best);
  }
  placer.chooseLabelSides();

  const placedById = new Map(placer.placed.map((node) => [node.id, node]));
  const nodes = scene.nodes.map((node) => placedById.get(node.id)!);
  return {
    nodes,
    byId: Object.fromEntries(nodes.map((node) => [node.id, node])),
    edges: nodes.flatMap((node) =>
      node.parentIds.map((fromId) => ({ id: `${fromId}->${node.id}`, fromId, toId: node.id }))
    ),
    bounds: {
      minX: Math.min(...nodes.map((n) => n.x - RADIUS[n.level])),
      minY: Math.min(...nodes.map((n) => n.y - RADIUS[n.level])),
      maxX: Math.max(...nodes.map((n) => n.x + RADIUS[n.level])),
      maxY: Math.max(...nodes.map((n) => n.y + RADIUS[n.level])),
    },
  };
}
