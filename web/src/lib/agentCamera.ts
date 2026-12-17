import { RADIUS, type AgentLayout } from "./agentLayout";

export const ZOOM = {
  min: 0.3,
  max: 2.2,
  fitMax: 1.15,
  overviewMin: 0.5,
  hideSmallNames: 0.46,
  showAllStatus: 0.8,
};

/** `x` et `y` : point de la carte affiché au centre de la zone utile, c'est-à-dire de la fenêtre moins ses marges. */
export interface Camera {
  x: number;
  y: number;
  zoom: number;
}

export interface Viewport {
  width: number;
  height: number;
  insets: { top: number; right: number; bottom: number; left: number };
}

/** Marge en pixels écran autour des disques cadrés. */
const PAD_X = 48;
/** Deux lignes de nom de 18 px, au-dessus ou en dessous du disque, plus un espace. */
const PAD_Y = 24 + 2 * 18 + 11;

const clampZoom = (zoom: number) =>
  Number.isFinite(zoom) ? Math.min(ZOOM.max, Math.max(ZOOM.min, zoom)) : 1;

const finite = (value: number) => (Number.isFinite(value) ? value : 0);

/** Zone utile : au moins 1 px, même si les marges dépassent la fenêtre. */
function usable(v: Viewport) {
  const { top, right, bottom, left } = v.insets;
  const width = Math.max(1, finite(v.width) - left - right);
  const height = Math.max(1, finite(v.height) - top - bottom);
  return { width, height, cx: left + width / 2, cy: top + height / 2 };
}

export function toScreen(
  c: Camera,
  v: Viewport,
  x: number,
  y: number,
): [number, number] {
  const u = usable(v);
  return [u.cx + (x - c.x) * c.zoom, u.cy + (y - c.y) * c.zoom];
}

export function toWorld(
  c: Camera,
  v: Viewport,
  sx: number,
  sy: number,
): [number, number] {
  const u = usable(v);
  return [c.x + (sx - u.cx) / c.zoom, c.y + (sy - u.cy) / c.zoom];
}

/** Change le zoom en gardant fixe le point de la carte situé sous (sx, sy). */
export function zoomAt(
  c: Camera,
  v: Viewport,
  factor: number,
  sx: number,
  sy: number,
): Camera {
  const zoom = clampZoom(
    c.zoom * (Number.isFinite(factor) && factor > 0 ? factor : 1),
  );
  const [wx, wy] = toWorld(c, v, sx, sy);
  const u = usable(v);
  return { zoom, x: wx - (sx - u.cx) / zoom, y: wy - (sy - u.cy) / zoom };
}

/** Cadre les disques des agents demandés ; `ids` vide ou inconnus : tout. */
export function frameNodes(
  layout: AgentLayout,
  ids: string[],
  v: Viewport,
): Camera {
  const wanted = ids
    .map((id) => layout.byId[id])
    .filter((n) => n !== undefined);
  const nodes = wanted.length > 0 ? wanted : layout.nodes;
  if (nodes.length === 0) return { x: 0, y: 0, zoom: 1 };

  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  for (const n of nodes) {
    const r = RADIUS[n.level];
    minX = Math.min(minX, n.x - r);
    maxX = Math.max(maxX, n.x + r);
    minY = Math.min(minY, n.y - r);
    maxY = Math.max(maxY, n.y + r);
  }

  const u = usable(v);
  const fitX = Math.max(1, u.width - 2 * PAD_X) / (maxX - minX);
  const fitY = Math.max(1, u.height - 2 * PAD_Y) / (maxY - minY);
  const zoom = clampZoom(Math.min(fitX, fitY, ZOOM.fitMax));
  return { x: (minX + maxX) / 2, y: (minY + maxY) / 2, zoom };
}

/** Vue à l'ouverture : tout, sinon la mission, sinon Jarvis et ses capacités. */
export function initialCamera(
  layout: AgentLayout,
  v: Viewport,
  missionIds: string[],
): Camera {
  const all = frameNodes(layout, [], v);
  if (all.zoom > ZOOM.overviewMin) return all;

  const mission = missionIds.filter((id) => layout.byId[id] !== undefined);
  if (mission.length > 0) return frameNodes(layout, mission, v);

  const jarvis = layout.nodes.find((n) => n.level === 0);
  if (!jarvis) return all;
  const capabilities = layout.nodes
    .filter((n) => n.level === 2 && n.parentIds.includes(jarvis.id))
    .map((n) => n.id);
  return frameNodes(layout, [jarvis.id, ...capabilities], v);
}
