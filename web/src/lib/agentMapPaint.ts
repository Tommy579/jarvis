import type { LinkStyle } from "./agentDisplay";

// ---------------------------------------------------------------------------
// Réglages du dessin, repris de la maquette validée
// ---------------------------------------------------------------------------

export const LINK = {
  width: 1.15,
  activeWidth: 1.6,
  hoverWidth: 2.4,
  dash: [3, 5],
  /** Écart entre le bord du disque et le bout du lien, plus large autour d'un anneau. */
  gap: 2,
  ringGap: 5,
  dimAlpha: 0.3,
};
export const SHIMMER = { tripsPerSec: 0.38, length: 0.25, width: 2.2, slices: 14 };
export const PULSE = { trail: 7, spacing: 0.018, dotRadius: 3.2 };
export const BURST = { durationSec: 0.9, growth: 0.55, width: 1.25, alpha: 0.7 };
export const HALO = { reach: 2.1, alpha: 0.5 };
const GRID = { step: 28, dot: 2 };

// ---------------------------------------------------------------------------
// Couleurs
// ---------------------------------------------------------------------------

export interface Palette {
  light: boolean;
  /** Bleu accent du thème, résolu par le navigateur. */
  accent: string;
  grid: string;
  gridAlpha: number;
  /** Point lumineux des impulsions. */
  spark: (hue: number) => string;
  idle: (hue: number) => string;
  vivid: (hue: number) => string;
  halo: (hue: number) => HTMLCanvasElement | null;
}

/**
 * Lit les couleurs du thème sur un élément dont `color` vaut l'accent et
 * `border-color` la couleur des points de la grille (voir agent-map.css).
 * Les teintes des familles suivent les formules de la maquette.
 */
export function readPalette(probe: Element | null, light: boolean): Palette {
  const style = probe ? getComputedStyle(probe) : null;
  const accent = style?.color || (light ? "oklch(0.48 0.16 244)" : "oklch(0.79 0.13 222)");
  const grid = style?.borderTopColor || (light ? "oklch(0.5 0.02 245)" : "oklch(0.8 0.02 245)");
  const cache = new Map<string, string>();
  const memo = (key: string, make: () => string) => {
    let value = cache.get(key);
    if (value === undefined) cache.set(key, (value = make()));
    return value;
  };
  const vivid = (hue: number, boost = 0, alpha = 1) =>
    light
      ? `oklch(${0.57 - boost * 0.05} 0.15 ${hue} / ${alpha})`
      : `oklch(${0.7 + boost * 0.16} 0.13 ${hue} / ${alpha})`;
  const sprites = new Map<number, HTMLCanvasElement | null>();

  return {
    light,
    accent,
    grid,
    gridAlpha: light ? 0.18 : 0.16,
    spark: (hue) => memo(`s${hue}`, () => (light ? vivid(hue, 1) : "oklch(1 0 0)")),
    idle: (hue) => memo(`i${hue}`, () => `oklch(${light ? 0.6 : 0.62} 0.04 ${hue})`),
    vivid: (hue) => memo(`v${hue}`, () => vivid(hue, 0.8)),
    halo(hue) {
      if (!sprites.has(hue)) {
        const canvas = document.createElement("canvas");
        canvas.width = canvas.height = 128;
        const ctx = canvas.getContext("2d");
        if (ctx) {
          const gradient = ctx.createRadialGradient(64, 64, 0, 64, 64, 64);
          gradient.addColorStop(0, vivid(hue, 1, 0.9));
          gradient.addColorStop(0.35, vivid(hue, 0.5, 0.28));
          gradient.addColorStop(1, vivid(hue, 0, 0));
          ctx.fillStyle = gradient;
          ctx.fillRect(0, 0, 128, 128);
        }
        sprites.set(hue, ctx ? canvas : null);
      }
      return sprites.get(hue) ?? null;
    },
  };
}

// ---------------------------------------------------------------------------
// Scène à dessiner, en pixels écran
// ---------------------------------------------------------------------------

export interface PaintNode {
  id: string;
  x: number;
  y: number;
  /** Rayon à l'écran, grossissement du survol compris. */
  r: number;
  hue: number;
  /** Agent au travail ou terminé : un anneau l'entoure. */
  ringed: boolean;
}

export interface PaintLink {
  from: PaintNode;
  to: PaintNode;
  style: LinkStyle;
  hue: number;
  /** Décalage du reflet, pour que les liens ne battent pas ensemble. */
  phase: number;
  /** 1 : relié à l'agent survolé, -1 : estompé, 0 : normal. */
  emphasis: -1 | 0 | 1;
}

export interface PaintPulse {
  link: PaintLink;
  /** Part du trajet, de 0 à 1. */
  progress: number;
  /** Vrai quand l'impulsion part de l'enfant vers le parent. */
  reverse: boolean;
}

export interface PaintBurst {
  node: PaintNode;
  /** Part de l'onde écoulée, de 0 à 1. */
  progress: number;
}

export interface PaintScene {
  width: number;
  height: number;
  dpr: number;
  zoom: number;
  /** Position à l'écran du point (0, 0) de la carte, pour caler la grille. */
  originX: number;
  originY: number;
  clock: number;
  shimmer: boolean;
  links: readonly PaintLink[];
  pulses: readonly PaintPulse[];
  halos: readonly { node: PaintNode; alpha: number }[];
  bursts: readonly PaintBurst[];
}

const clamp = (value: number, min: number, max: number) => Math.min(max, Math.max(min, value));

/** Bouts du lien, arrêtés au bord des disques. Écrit dans `out` pour ne rien allouer. */
function trim(link: PaintLink, out: number[]): boolean {
  const { from, to } = link;
  const dx = to.x - from.x;
  const dy = to.y - from.y;
  const length = Math.hypot(dx, dy);
  const gap = (n: PaintNode) => n.r + (n.ringed ? LINK.ringGap : LINK.gap);
  const start = gap(from);
  const end = length - gap(to);
  if (end <= start) return false;
  const ux = dx / length;
  const uy = dy / length;
  out[0] = from.x + ux * start;
  out[1] = from.y + uy * start;
  out[2] = from.x + ux * end;
  out[3] = from.y + uy * end;
  return true;
}

const ends = [0, 0, 0, 0];

function segment(ctx: CanvasRenderingContext2D, a: number, b: number) {
  const [x0, y0, x1, y1] = ends;
  ctx.beginPath();
  ctx.moveTo(x0 + (x1 - x0) * a, y0 + (y1 - y0) * a);
  ctx.lineTo(x0 + (x1 - x0) * b, y0 + (y1 - y0) * b);
  ctx.stroke();
}

function paintGrid(ctx: CanvasRenderingContext2D, scene: PaintScene, palette: Palette) {
  const { zoom, width, height } = scene;
  let step = GRID.step * zoom;
  if (step <= 0) return;
  while (step < 14) step *= 2;
  const startX = ((scene.originX % step) + step) % step;
  const startY = ((scene.originY % step) + step) % step;
  const half = GRID.dot / 2;
  ctx.globalAlpha = palette.gridAlpha;
  ctx.fillStyle = palette.grid;
  for (let x = startX; x < width; x += step) {
    for (let y = startY; y < height; y += step) ctx.fillRect(x - half, y - half, GRID.dot, GRID.dot);
  }
  ctx.globalAlpha = 1;
}

function paintLink(ctx: CanvasRenderingContext2D, link: PaintLink, scene: PaintScene, palette: Palette) {
  if (!trim(link, ends)) return;
  const k = clamp(scene.zoom, 0.8, 1.25);
  const dim = link.emphasis === -1 ? LINK.dimAlpha : 1;
  const lit = link.emphasis === 1;
  const { style } = link;

  if (style === "active" || style === "done") {
    ctx.strokeStyle = palette.accent;
    ctx.globalAlpha = (style === "active" && scene.shimmer ? 0.42 : 0.7) * dim;
    ctx.lineWidth = (lit ? LINK.hoverWidth : LINK.activeWidth) * k;
  } else if (lit) {
    ctx.strokeStyle = palette.vivid(link.hue);
    ctx.globalAlpha = 0.95;
    ctx.lineWidth = LINK.hoverWidth * k;
  } else {
    ctx.strokeStyle = palette.idle(link.hue);
    ctx.globalAlpha = (style === "dashed" ? 0.55 : 0.8) * dim;
    ctx.lineWidth = (style === "dashed" ? 1 : LINK.width) * k;
  }
  if (style === "dashed") ctx.setLineDash(LINK.dash);
  segment(ctx, 0, 1);
  if (style === "dashed") ctx.setLineDash([]);

  if (style === "active" && scene.shimmer) {
    // Un court reflet parcourt le lien du parent vers l'enfant.
    const head = ((scene.clock * SHIMMER.tripsPerSec + link.phase) % 1) * (1 + SHIMMER.length);
    const n = SHIMMER.slices;
    ctx.strokeStyle = palette.accent;
    ctx.lineWidth = SHIMMER.width * k;
    for (let i = 0; i < n; i++) {
      const a = head - SHIMMER.length * (1 - i / n);
      const b = head - SHIMMER.length * (1 - (i + 1) / n);
      if (b < 0 || a > 1) continue;
      ctx.globalAlpha = ((i + 1) / n) * dim;
      segment(ctx, Math.max(0, a), Math.min(1, b));
    }
  }
  ctx.globalAlpha = 1;
}

function paintHalo(
  ctx: CanvasRenderingContext2D,
  palette: Palette,
  hue: number,
  x: number,
  y: number,
  r: number,
  alpha: number
) {
  const sprite = palette.halo(hue);
  if (!sprite || alpha <= 0) return;
  ctx.globalAlpha = Math.min(1, alpha);
  ctx.drawImage(sprite, x - r, y - r, r * 2, r * 2);
  ctx.globalAlpha = 1;
}

function paintPulse(ctx: CanvasRenderingContext2D, pulse: PaintPulse, scene: PaintScene, palette: Palette) {
  const { link } = pulse;
  if (!trim(link, ends)) return;
  const [x0, y0, x1, y1] = ends;
  const at = (t: number): [number, number] => [x0 + (x1 - x0) * t, y0 + (y1 - y0) * t];
  const p = pulse.reverse ? 1 - pulse.progress : pulse.progress;
  const dir = pulse.reverse ? -1 : 1;
  const size = clamp(scene.zoom, 0.6, 1.3) * 1.3;
  for (let i = 0; i < PULSE.trail; i++) {
    const q = p - dir * i * PULSE.spacing;
    if (q < 0 || q > 1) continue;
    const [x, y] = at(q);
    paintHalo(ctx, palette, link.hue, x, y, (13 - i * 1.3) * size, 1 - i / PULSE.trail);
  }
  const [x, y] = at(clamp(p, 0, 1));
  ctx.fillStyle = palette.spark(link.hue);
  ctx.beginPath();
  ctx.arc(x, y, PULSE.dotRadius, 0, Math.PI * 2);
  ctx.fill();
}

/** Dessine une image complète. Les coordonnées sont en pixels CSS. */
export function paintMap(ctx: CanvasRenderingContext2D, scene: PaintScene, palette: Palette): void {
  ctx.setTransform(scene.dpr, 0, 0, scene.dpr, 0, 0);
  ctx.clearRect(0, 0, scene.width, scene.height);
  paintGrid(ctx, scene, palette);
  ctx.lineCap = "round";
  for (const link of scene.links) paintLink(ctx, link, scene, palette);
  for (const pulse of scene.pulses) paintPulse(ctx, pulse, scene, palette);
  for (const { node, alpha } of scene.halos) {
    paintHalo(ctx, palette, node.hue, node.x, node.y, node.r * HALO.reach, alpha * HALO.alpha);
  }
  ctx.strokeStyle = palette.accent;
  ctx.lineWidth = BURST.width;
  for (const { node, progress } of scene.bursts) {
    const grow = 1 - (1 - progress) ** 3;
    ctx.globalAlpha = (1 - progress) * BURST.alpha;
    ctx.beginPath();
    ctx.arc(node.x, node.y, node.r * (1 + grow * BURST.growth), 0, Math.PI * 2);
    ctx.stroke();
  }
  ctx.globalAlpha = 1;
}
