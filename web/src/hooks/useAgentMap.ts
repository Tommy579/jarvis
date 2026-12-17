import { useCallback, useImperativeHandle, useLayoutEffect, useRef, useState, type Ref } from "react";
import { FAMILIES, type NodeDisplay } from "../lib/agentDisplay";
import { RADIUS, type AgentLayout } from "../lib/agentLayout";
import {
  ZOOM,
  frameNodes,
  initialCamera,
  toScreen,
  toWorld,
  zoomAt,
  type Camera,
  type Viewport,
} from "../lib/agentCamera";
import { GLIDE, HOVER, createMotion, type Motion } from "../lib/agentMotion";
import {
  BURST,
  paintMap,
  readPalette,
  type Palette,
  type PaintBurst,
  type PaintLink,
  type PaintNode,
  type PaintPulse,
} from "../lib/agentMapPaint";
import { useColorScheme } from "../lib/colorScheme";

// ---------------------------------------------------------------------------
// Réglages
// ---------------------------------------------------------------------------

/** Un geste plus court est un clic. */
const DRAG_START_PX = 5;
/** Rayon minimal à l'écran, par niveau. */
const MIN_SCREEN_RADIUS = [18, 18, 14] as const;
/** Vitesse d'approche de la caméra, par seconde. */
const CAMERA_EASE = 7.5;
/** Zoom après un clic sur un agent, comme dans la maquette. */
const FOCUS_ZOOM = { min: 0.85, max: 1.4 };
const ZOOM_STEP = { button: 1.35, key: 1.25 };
/** Un relâché plus tardif que ce délai après le dernier mouvement ne glisse pas. */
const GLIDE_WINDOW_MS = 90;
const GLIDE_STOP = 4;
/** Un clic de souris qui suit un relâché de moins de ce délai est déjà traité. */
const CLICK_AFTER_UP_MS = 600;
/** Pendant ce délai après un cadrage demandé, de nouvelles marges le refont. */
const AIM_FOLLOW_MS = 900;
/** Marge en px qui déclenche le suivi d'un agent atteint au clavier. */
const FOLLOW_MARGIN = { x: 60, y: 40 };
const PULSE_SEC = 1 / HOVER.pulsePerSec;

const clamp = (v: number, min: number, max: number) => Math.min(max, Math.max(min, v));

export interface MapInput {
  layout: AgentLayout;
  display: Record<string, NodeDisplay>;
  selectedId: string | null;
  missionIds: string[];
  insets: Viewport["insets"];
  live: boolean;
}

export interface MapCallbacks {
  onSelect(id: string | null): void;
  /** Un agent a reçu le focus : il devient celui que Tab atteint. */
  onRove(id: string): void;
  /** Rend le focus à l'agent atteignable par Tab. */
  focusRover(): void;
}

interface Shown extends PaintNode {
  id: string;
  level: 0 | 1 | 2;
  transform: string;
  radius: string;
  lit: boolean;
  emph: boolean;
}

interface Drag {
  /** Agent tenu, ou null pour le fond. */
  id: string | null;
  startX: number;
  startY: number;
  x: number;
  y: number;
  moved: boolean;
  /** L'agent tenu a disparu : le geste ne fait plus rien. */
  dead: boolean;
  offsetX: number;
  offsetY: number;
  time: number;
  vx: number;
  vy: number;
}

type Flight = { to: Camera; kind: "aim" | "zoom" };

export interface MapController {
  update(input: MapInput): void;
  focusNode(id: string): void;
  frame(ids: string[]): void;
  fit(): void;
  zoomBy(factor: number): void;
  setLight(light: boolean): void;
  destroy(): void;
}

const nodeIdOf = (target: EventTarget | null): string | null =>
  target instanceof Element
    ? (target.closest<HTMLElement>("[data-node-id]")?.dataset.nodeId ?? null)
    : null;

const isMapUi = (target: EventTarget | null) =>
  target instanceof Element && target.closest("[data-map-ui]") !== null;

function phaseOf(id: string): number {
  let hash = 0;
  for (let i = 0; i < id.length; i++) hash = (hash * 31 + id.charCodeAt(i)) | 0;
  return (Math.abs(hash) % 1000) / 1000;
}

function sameInsets(a: Viewport["insets"], b: Viewport["insets"]) {
  return a.top === b.top && a.right === b.right && a.bottom === b.bottom && a.left === b.left;
}

function prefersReducedMotion(): MediaQueryList | null {
  return typeof window.matchMedia === "function"
    ? window.matchMedia("(prefers-reduced-motion: reduce)")
    : null;
}

export function createMapController(
  stage: HTMLElement,
  canvas: HTMLCanvasElement,
  elements: ReadonlyMap<string, HTMLElement>,
  callbacks: MapCallbacks,
  light: boolean
): MapController {
  const events = new AbortController();
  const listen = { signal: events.signal };
  let ctx: CanvasRenderingContext2D | null = null;
  try {
    ctx = canvas.getContext("2d");
  } catch {
    ctx = null;
  }
  let palette: Palette = readPalette(canvas, light);
  let isLight = light;

  const reducedQuery = prefersReducedMotion();
  let reduced = reducedQuery?.matches ?? false;
  let motion: Motion = createMotion({ reduced });

  let input: MapInput | null = null;
  let width = 0;
  let height = 0;
  let dpr = 1;
  let insets: Viewport["insets"] = { top: 0, right: 0, bottom: 0, left: 0 };
  let framed = false;

  let cam: Camera = { x: 0, y: 0, zoom: 1 };
  let pushed: Camera | null = null;
  let flight: Flight | null = null;
  let glide: { vx: number; vy: number } | null = null;
  let lastAim: Camera | null = null;
  let followUntil = 0;

  const shown = new Map<string, Shown>();
  let links: PaintLink[] = [];
  let shimmer = false;
  let pulses: { link: PaintLink; start: number; reverse: boolean }[] = [];
  let bursts: { id: string; start: number }[] = [];
  let clock = 0;
  let zoomBand = "";

  const pointers = new Map<number, { x: number; y: number }>();
  let origin = { left: 0, top: 0 };
  let drag: Drag | null = null;
  let holdDirty = false;
  let pinch: { distance: number; x: number; y: number } | null = null;
  let lastUp = -Infinity;

  let pointerHover: string | null = null;
  let keyHover: string | null = null;
  let emph: string | null = null;
  let lastFocusId: string | null = null;

  let raf = 0;
  let prev: number | null = null;
  let destroyed = false;

  const viewport = (): Viewport => ({ width, height, insets });
  const now = () => performance.now();
  const sized = () => width > 0 && height > 0;

  // -------------------------------------------------------------------------
  // Boucle
  // -------------------------------------------------------------------------

  function wake() {
    if (raf || destroyed || document.hidden || !sized()) return;
    raf = requestAnimationFrame(loop);
  }

  function sleep() {
    if (raf) cancelAnimationFrame(raf);
    raf = 0;
    prev = null;
  }

  function loop(ms: number) {
    raf = 0;
    const dt = prev === null ? 1 / 60 : clamp((ms - prev) / 1000, 0, 0.1);
    prev = ms;
    clock += dt;
    moveCamera(dt);
    pushToMotion();
    if (holdDirty && drag?.id && !drag.dead) {
      const [wx, wy] = toWorld(cam, viewport(), drag.x, drag.y);
      motion.hold(drag.id, wx + drag.offsetX, wy + drag.offsetY);
    }
    holdDirty = false;
    const moving = motion.step(dt);
    pulses = pulses.filter((p) => clock - p.start < PULSE_SEC);
    bursts = bursts.filter((b) => clock - b.start < BURST.durationSec);
    paint();
    if (moving || flight || glide || pulses.length || bursts.length || shimmer) wake();
    else prev = null;
  }

  function moveCamera(dt: number) {
    if (glide && !drag) {
      cam = { ...cam, x: cam.x + glide.vx * dt, y: cam.y + glide.vy * dt };
      const f = Math.exp(-dt * GLIDE.friction);
      glide = { vx: glide.vx * f, vy: glide.vy * f };
      if (Math.hypot(glide.vx, glide.vy) < GLIDE_STOP) glide = null;
    }
    if (!flight) return;
    const { to } = flight;
    const k = reduced ? 1 : 1 - Math.exp(-dt * CAMERA_EASE);
    // x et 1/zoom avancent ensemble : le point visé reste sous le pointeur.
    const inverse = 1 / cam.zoom + (1 / to.zoom - 1 / cam.zoom) * k;
    cam = { x: cam.x + (to.x - cam.x) * k, y: cam.y + (to.y - cam.y) * k, zoom: 1 / inverse };
    const near =
      Math.abs(cam.x - to.x) * cam.zoom < 0.05 &&
      Math.abs(cam.y - to.y) * cam.zoom < 0.05 &&
      Math.abs(cam.zoom - to.zoom) < to.zoom * 0.0005;
    if (near) {
      cam = { ...to };
      flight = null;
    }
  }

  function pushToMotion() {
    const last = pushed;
    pushed = { ...cam };
    if (!last) return motion.pushCamera(0, 0, cam.zoom, "auto");
    const panning = drag !== null && drag.id === null && drag.moved && !pinch;
    const source = panning || glide ? "gesture" : "auto";
    // Le zoom ne crée aucun retard ; seule la translation d'un cadrage ou d'un geste en crée.
    if (pinch || flight?.kind === "zoom") return motion.pushCamera(0, 0, cam.zoom, source);
    const dx = cam.x - last.x;
    const dy = cam.y - last.y;
    if (dx || dy || cam.zoom !== last.zoom) motion.pushCamera(dx, dy, cam.zoom, source);
  }

  // -------------------------------------------------------------------------
  // Dessin et placement
  // -------------------------------------------------------------------------

  function paint() {
    if (!input || !sized()) return;
    const v = viewport();
    const band = cam.zoom < ZOOM.hideSmallNames ? "far" : cam.zoom > ZOOM.showAllStatus ? "near" : "mid";
    if (band !== zoomBand) stage.dataset.zoom = zoomBand = band;

    for (const node of shown.values()) {
      const body = motion.bodies.get(node.id);
      if (!body) continue;
      const [sx, sy] = toScreen(cam, v, body.x, body.y);
      const base = Math.max(RADIUS[node.level] * cam.zoom, MIN_SCREEN_RADIUS[node.level]);
      node.x = sx;
      node.y = sy;
      node.r = base * body.scale;
      const el = elements.get(node.id);
      if (!el) continue;
      const transform = `translate(${sx.toFixed(2)}px, ${sy.toFixed(2)}px)`;
      if (transform !== node.transform) el.style.transform = node.transform = transform;
      const radius = node.r.toFixed(2);
      if (radius !== node.radius) el.style.setProperty("--r", (node.radius = radius));
    }
    if (!ctx) return;

    const [originX, originY] = toScreen(cam, v, 0, 0);
    const paintPulses: PaintPulse[] = pulses.map((p) => ({
      link: p.link,
      reverse: p.reverse,
      progress: clamp((clock - p.start) / PULSE_SEC, 0, 1),
    }));
    const paintBursts: PaintBurst[] = [];
    for (const b of bursts) {
      const node = shown.get(b.id);
      const progress = (clock - b.start) / BURST.durationSec;
      if (node && progress >= 0 && progress < 1) paintBursts.push({ node, progress });
    }
    const halos: { node: PaintNode; alpha: number }[] = [];
    for (const node of shown.values()) {
      const scale = motion.bodies.get(node.id)?.scale ?? 1;
      if (node.id !== input.selectedId && scale > 1.003) {
        halos.push({ node, alpha: Math.min(1, (scale - 1) / (HOVER.scale - 1)) });
      }
    }
    paintMap(
      ctx,
      {
        width,
        height,
        dpr,
        zoom: cam.zoom,
        originX,
        originY,
        clock,
        shimmer,
        links,
        pulses: paintPulses,
        halos,
        bursts: paintBursts,
      },
      palette
    );
  }

  /** Recalcule les agents montrés et leurs liens, sans toucher aux positions. */
  function rebuild(next: MapInput) {
    const { layout, display } = next;
    const kept = new Set<string>();
    for (const placed of layout.nodes) {
      const d = display[placed.id];
      const hue = FAMILIES[d?.family ?? "mission"].hue;
      const ringed = d?.state === "run" || d?.state === "done";
      let node = shown.get(placed.id);
      if (!node) {
        node = { id: placed.id, level: placed.level, x: 0, y: 0, r: 0, hue, ringed, transform: "", radius: "", lit: false, emph: false };
        shown.set(placed.id, node);
      }
      node.level = placed.level;
      node.hue = hue;
      node.ringed = ringed;
      kept.add(placed.id);
    }
    for (const id of [...shown.keys()]) if (!kept.has(id)) shown.delete(id);
    // Les éléments recréés par React n'ont pas encore de position : la forcer.
    for (const node of shown.values()) {
      const el = elements.get(node.id);
      if (el && !el.style.transform) node.transform = node.radius = "";
    }

    links = [];
    for (const edge of layout.edges) {
      const from = shown.get(edge.fromId);
      const to = shown.get(edge.toId);
      if (!from || !to) continue;
      links.push({
        from,
        to,
        style: display[edge.toId]?.link ?? "plain",
        hue: to.hue,
        phase: phaseOf(edge.id),
        emphasis: 0,
      });
    }
    shimmer = next.live && !reduced && links.some((l) => l.style === "active");
    pulses = pulses.filter((p) => links.includes(p.link));
  }

  // -------------------------------------------------------------------------
  // Survol et mise en avant
  // -------------------------------------------------------------------------

  function idOfShown(id: string | null) {
    return id !== null && shown.has(id) ? id : null;
  }

  function applyEmphasis() {
    const next = idOfShown(pointerHover) ?? idOfShown(keyHover);
    const changed = next !== emph;
    emph = next;
    motion.setHover(emph);
    const neighbours = new Set<string>();
    if (emph) {
      neighbours.add(emph);
      for (const l of links) {
        if (l.from.id === emph) neighbours.add(l.to.id);
        if (l.to.id === emph) neighbours.add(l.from.id);
      }
    }
    for (const l of links) {
      l.emphasis = !emph ? 0 : l.from.id === emph || l.to.id === emph ? 1 : -1;
    }
    if (emph) stage.dataset.dim = "";
    else delete stage.dataset.dim;
    for (const node of shown.values()) {
      const el = elements.get(node.id);
      const lit = neighbours.has(node.id);
      const isEmph = node.id === emph;
      if (el && (lit !== node.lit || el.hasAttribute("data-lit") !== lit)) {
        node.lit = lit;
        el.toggleAttribute("data-lit", lit);
      }
      if (el && (isEmph !== node.emph || el.hasAttribute("data-emph") !== isEmph)) {
        node.emph = isEmph;
        el.toggleAttribute("data-emph", isEmph);
      }
    }
    if (changed && emph && !reduced) {
      for (const l of links) {
        if (l.from.id === emph || l.to.id === emph) {
          pulses.push({ link: l, start: clock, reverse: l.to.id === emph });
        }
      }
    }
    if (changed) wake();
  }

  // -------------------------------------------------------------------------
  // Caméra
  // -------------------------------------------------------------------------

  function fly(to: Camera, kind: Flight["kind"]) {
    glide = null;
    if (kind === "aim") {
      lastAim = to;
      followUntil = now() + AIM_FOLLOW_MS;
    } else {
      followUntil = 0;
    }
    if (reduced) {
      cam = { ...to };
      flight = null;
      paint();
    } else {
      flight = { to, kind };
    }
    wake();
  }

  const target = () => flight?.to ?? cam;

  function centreOn(id: string) {
    const home = input?.layout.byId[id];
    if (!home || !sized()) return;
    const zoom = clamp(Math.max(target().zoom, FOCUS_ZOOM.min), FOCUS_ZOOM.min, FOCUS_ZOOM.max);
    fly({ x: home.x, y: home.y, zoom }, "aim");
  }

  function zoomAround(factor: number, sx: number, sy: number) {
    if (!sized()) return;
    const next = zoomAt(target(), viewport(), factor, sx, sy);
    if (next.zoom === target().zoom) return;
    fly(next, "zoom");
  }

  function zoomCentre(factor: number) {
    const v = viewport();
    const [cx, cy] = toScreen(target(), v, target().x, target().y);
    zoomAround(factor, cx, cy);
  }

  /** Une marge change : l'image reste en place, sauf juste après un cadrage demandé. */
  function setInsets(next: Viewport["insets"]) {
    if (sameInsets(next, insets)) return;
    const unit: Camera = { x: 0, y: 0, zoom: 1 };
    const [ox, oy] = toScreen(unit, viewport(), 0, 0);
    insets = { ...next };
    const [nx, ny] = toScreen(unit, viewport(), 0, 0);
    if (!framed) return;
    const shiftX = nx - ox;
    const shiftY = ny - oy;
    const move = (c: Camera): Camera => ({ ...c, x: c.x + shiftX / c.zoom, y: c.y + shiftY / c.zoom });
    cam = move(cam);
    if (pushed) pushed = move(pushed);
    if (lastAim && now() < followUntil) {
      if (reduced) cam = { ...lastAim };
      else flight = { to: lastAim, kind: "aim" };
    } else if (flight) {
      flight = { ...flight, to: move(flight.to) };
    }
    wake();
  }

  function frameOnce() {
    if (framed || !input || !sized() || input.layout.nodes.length === 0) return;
    framed = true;
    cam = initialCamera(input.layout, viewport(), input.missionIds);
    pushed = null;
  }

  function followFocus(id: string) {
    const home = input?.layout.byId[id];
    if (!home || !sized()) return;
    const goal = target();
    const [x, y] = toScreen(goal, viewport(), home.x, home.y);
    const hidden =
      x < insets.left + FOLLOW_MARGIN.x ||
      x > width - insets.right - FOLLOW_MARGIN.x ||
      y < insets.top + FOLLOW_MARGIN.y ||
      y > height - insets.bottom - FOLLOW_MARGIN.y;
    if (hidden) fly({ x: home.x, y: home.y, zoom: goal.zoom }, "aim");
  }

  // -------------------------------------------------------------------------
  // Sélection
  // -------------------------------------------------------------------------

  function toggle(id: string) {
    if (!input || !shown.has(id)) return;
    if (id === input.selectedId) {
      callbacks.onSelect(null);
      return;
    }
    centreOn(id);
    if (!reduced) bursts.push({ id, start: clock });
    wake();
    callbacks.onSelect(id);
  }

  // -------------------------------------------------------------------------
  // Gestes
  // -------------------------------------------------------------------------

  function local(e: { clientX: number; clientY: number }): [number, number] {
    return [e.clientX - origin.left, e.clientY - origin.top];
  }

  function readOrigin() {
    const rect = stage.getBoundingClientRect();
    origin = { left: rect.left, top: rect.top };
  }

  function startPinch() {
    const [a, b] = [...pointers.values()];
    pinch = { distance: Math.max(1, Math.hypot(a.x - b.x, a.y - b.y)), x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
  }

  function onPointerDown(e: PointerEvent) {
    if ((e.pointerType === "mouse" && e.button !== 0) || isMapUi(e.target) || !input) return;
    readOrigin();
    const [x, y] = local(e);
    pointers.set(e.pointerId, { x, y });
    try {
      stage.setPointerCapture(e.pointerId);
    } catch {
      // Pointeur synthétique ou déjà relâché : le geste continue sans capture.
    }
    flight = null;
    glide = null;
    if (pointers.size === 2) {
      if (drag?.id && !drag.dead) motion.release();
      drag = drag ? { ...drag, id: null, moved: true } : null;
      startPinch();
      wake();
      return;
    }
    if (pointers.size > 2) return;
    const id = idOfShown(nodeIdOf(e.target));
    let offsetX = 0;
    let offsetY = 0;
    if (id) {
      const body = motion.bodies.get(id);
      const [wx, wy] = toWorld(cam, viewport(), x, y);
      if (body) {
        offsetX = body.x - wx;
        offsetY = body.y - wy;
      }
    }
    drag = { id, startX: x, startY: y, x, y, moved: false, dead: false, offsetX, offsetY, time: e.timeStamp, vx: 0, vy: 0 };
    wake();
  }

  function onPointerMove(e: PointerEvent) {
    const point = pointers.get(e.pointerId);
    if (!point) return;
    const [x, y] = local(e);
    point.x = x;
    point.y = y;
    if (pinch && pointers.size === 2) {
      const [a, b] = [...pointers.values()];
      const distance = Math.max(1, Math.hypot(a.x - b.x, a.y - b.y));
      const mx = (a.x + b.x) / 2;
      const my = (a.y + b.y) / 2;
      const zoomed = zoomAt(cam, viewport(), distance / pinch.distance, mx, my);
      cam = { ...zoomed, x: zoomed.x - (mx - pinch.x) / zoomed.zoom, y: zoomed.y - (my - pinch.y) / zoomed.zoom };
      pinch = { distance, x: mx, y: my };
      wake();
      return;
    }
    if (!drag) return;
    if (!drag.moved) {
      if (Math.hypot(x - drag.startX, y - drag.startY) < DRAG_START_PX) return;
      drag.moved = true;
      stage.dataset.grabbing = "";
    }
    if (drag.dead) return;
    if (drag.id) {
      drag.x = x;
      drag.y = y;
      holdDirty = true;
      wake();
      return;
    }
    const dx = (x - drag.x) / cam.zoom;
    const dy = (y - drag.y) / cam.zoom;
    cam = { ...cam, x: cam.x - dx, y: cam.y - dy };
    const dt = Math.max(8, e.timeStamp - drag.time) / 1000;
    let vx = drag.vx + (-dx / dt - drag.vx) * 0.5;
    let vy = drag.vy + (-dy / dt - drag.vy) * 0.5;
    const limit = GLIDE.maxPxPerSec / cam.zoom;
    const speed = Math.hypot(vx, vy);
    if (speed > limit) {
      vx *= limit / speed;
      vy *= limit / speed;
    }
    Object.assign(drag, { x, y, vx, vy, time: e.timeStamp });
    wake();
  }

  function onPointerEnd(e: PointerEvent) {
    if (!pointers.delete(e.pointerId)) return;
    lastUp = e.timeStamp;
    if (pointers.size >= 1) {
      // Un doigt reste : il continue de déplacer la carte.
      pinch = null;
      if (pointers.size === 1) {
        const [rest] = pointers.values();
        drag = { id: null, startX: rest.x, startY: rest.y, x: rest.x, y: rest.y, moved: true, dead: false, offsetX: 0, offsetY: 0, time: e.timeStamp, vx: 0, vy: 0 };
      }
      return;
    }
    pinch = null;
    const done = drag;
    drag = null;
    delete stage.dataset.grabbing;
    if (done?.id && !done.dead) motion.release();
    if (done && !done.moved && e.type === "pointerup") {
      if (done.id && !done.dead) toggle(done.id);
      else if (!done.id && input?.selectedId) callbacks.onSelect(null);
    }
    if (done && !done.id && done.moved && !reduced && e.timeStamp - done.time <= GLIDE_WINDOW_MS) {
      if (done.vx || done.vy) glide = { vx: done.vx, vy: done.vy };
    }
    if (e.pointerType === "touch") {
      pointerHover = null;
      applyEmphasis();
    }
    wake();
  }

  function onClick(e: MouseEvent) {
    const id = nodeIdOf(e.target);
    if (!id) return;
    // Un clic de souris suit son relâché, déjà traité ; detail vaut 0 au clavier.
    if (e.detail !== 0 && e.timeStamp - lastUp < CLICK_AFTER_UP_MS) return;
    toggle(id);
  }

  function onPointerOver(e: PointerEvent) {
    if (drag?.moved && drag.id === null) return;
    pointerHover = nodeIdOf(e.target);
    applyEmphasis();
  }

  function onPointerLeave() {
    if (pointerHover === null) return;
    pointerHover = null;
    applyEmphasis();
  }

  function onWheel(e: WheelEvent) {
    e.preventDefault();
    readOrigin();
    const [x, y] = local(e);
    const unit = e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? height : 1;
    const delta = e.deltaY * unit;
    // Pincement d'un pavé tactile : Ctrl et de petits pas, à amplifier.
    const sensitivity = e.ctrlKey && Math.abs(delta) < 50 ? 0.01 : 0.0022;
    zoomAround(Math.exp(-clamp(delta, -120, 120) * sensitivity), x, y);
  }

  const ARROWS: Record<string, [number, number]> = {
    ArrowLeft: [-1, 0],
    ArrowRight: [1, 0],
    ArrowUp: [0, -1],
    ArrowDown: [0, 1],
  };

  function nearestInDirection(id: string, [dx, dy]: [number, number]): string | null {
    const from = input?.layout.byId[id];
    if (!from || !input) return null;
    let best: string | null = null;
    let bestScore = Infinity;
    for (const other of input.layout.nodes) {
      const x = other.x - from.x;
      const y = other.y - from.y;
      const ahead = x * dx + y * dy;
      const aside = Math.abs(x * dy) + Math.abs(y * dx);
      const score = ahead + aside * 1.7;
      if (ahead > 20 && score < bestScore) {
        bestScore = score;
        best = other.id;
      }
    }
    return best;
  }

  function onKeyDown(e: KeyboardEvent) {
    if (e.ctrlKey || e.metaKey || e.altKey || !input) return;
    const id = idOfShown(nodeIdOf(e.target));
    if (e.key === "Escape") {
      if (input.selectedId) callbacks.onSelect(null);
      return;
    }
    const arrow = ARROWS[e.key];
    if (arrow && (id || e.target === stage)) {
      e.preventDefault();
      if (!id) return callbacks.focusRover();
      const next = nearestInDirection(id, arrow);
      if (next) elements.get(next)?.focus({ preventScroll: true });
      return;
    }
    if (e.key === "+" || e.key === "=") zoomCentre(ZOOM_STEP.key);
    else if (e.key === "-" || e.key === "_") zoomCentre(1 / ZOOM_STEP.key);
    else if (e.key === "0") api.fit();
    else return;
    e.preventDefault();
  }

  function onFocusIn(e: FocusEvent) {
    const id = idOfShown(nodeIdOf(e.target));
    if (!id) return;
    callbacks.onRove(id);
    let visible = false;
    try {
      visible = (e.target as Element).matches(":focus-visible");
    } catch {
      visible = false;
    }
    if (visible) {
      keyHover = id;
      applyEmphasis();
      // Un focus rendu par React après un réordonnancement ne déplace pas la caméra.
      if (id !== lastFocusId) followFocus(id);
    }
    lastFocusId = id;
  }

  function onFocusOut(e: FocusEvent) {
    const id = nodeIdOf(e.target);
    if (e.relatedTarget) lastFocusId = null;
    if (id !== null && id === keyHover) {
      keyHover = null;
      applyEmphasis();
    }
  }

  // -------------------------------------------------------------------------
  // Taille, thème, mouvement réduit, visibilité
  // -------------------------------------------------------------------------

  function measure() {
    const w = stage.clientWidth;
    const h = stage.clientHeight;
    const ratio = Math.min(2, window.devicePixelRatio || 1);
    if (w === width && h === height && ratio === dpr) return;
    width = w;
    height = h;
    dpr = ratio;
    canvas.width = Math.round(w * ratio);
    canvas.height = Math.round(h * ratio);
    frameOnce();
    paint();
    wake();
  }

  let resolution: MediaQueryList | null = null;
  function watchResolution() {
    resolution?.removeEventListener("change", onResolution);
    if (typeof window.matchMedia !== "function") return;
    resolution = window.matchMedia(`(resolution: ${window.devicePixelRatio || 1}dppx)`);
    resolution.addEventListener("change", onResolution);
  }
  function onResolution() {
    measure();
    watchResolution();
  }

  function refreshPalette() {
    palette = readPalette(canvas, isLight);
    paint();
  }

  function onReducedChange() {
    reduced = reducedQuery?.matches ?? false;
    motion = createMotion({ reduced });
    if (input) {
      motion.sync(input.layout.nodes);
      motion.setSelected(input.selectedId);
      rebuild(input);
    }
    motion.setHover(emph);
    pushed = null;
    glide = null;
    if (reduced && flight) {
      cam = { ...flight.to };
      flight = null;
    }
    paint();
    wake();
  }

  function onVisibility() {
    if (document.hidden) sleep();
    else wake();
  }

  stage.addEventListener("pointerdown", onPointerDown, listen);
  stage.addEventListener("pointermove", onPointerMove, listen);
  stage.addEventListener("pointerup", onPointerEnd, listen);
  stage.addEventListener("pointercancel", onPointerEnd, listen);
  stage.addEventListener("lostpointercapture", onPointerEnd, listen);
  stage.addEventListener("pointerover", onPointerOver, listen);
  stage.addEventListener("pointerleave", onPointerLeave, listen);
  stage.addEventListener("click", onClick, listen);
  stage.addEventListener("wheel", onWheel, { passive: false, signal: events.signal });
  stage.addEventListener("keydown", onKeyDown, listen);
  stage.addEventListener("focusin", onFocusIn, listen);
  stage.addEventListener("focusout", onFocusOut, listen);
  document.addEventListener("visibilitychange", onVisibility, listen);
  reducedQuery?.addEventListener("change", onReducedChange, listen);

  let resizeObserver: ResizeObserver | null = null;
  if (typeof ResizeObserver === "function") {
    resizeObserver = new ResizeObserver(measure);
    resizeObserver.observe(stage);
  } else {
    window.addEventListener("resize", measure, listen);
  }
  watchResolution();

  // Thème de couleur ou accent changé ailleurs dans l'application.
  const themeObserver = new MutationObserver(refreshPalette);
  themeObserver.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme", "class", "style"] });
  const metaScheme = document.querySelector('meta[name="color-scheme"]');
  if (metaScheme) themeObserver.observe(metaScheme, { attributes: true, attributeFilter: ["content"] });

  measure();

  const api: MapController = {
    update(next) {
      const before = input;
      input = next;
      if (!before || before.layout !== next.layout) {
        motion.sync(next.layout.nodes);
        if (drag?.id && !next.layout.byId[drag.id]) drag.dead = true;
      }
      if (!before || before.selectedId !== next.selectedId || before.layout !== next.layout) {
        motion.setSelected(next.selectedId);
      }
      if (!before || before.layout !== next.layout || before.display !== next.display || before.live !== next.live) {
        rebuild(next);
        if (before && before.display !== next.display && next.live && !reduced) {
          for (const id of Object.keys(next.display)) {
            const was = before.display[id]?.state;
            const is = next.display[id].state;
            if (was && was !== is && (is === "run" || is === "done") && shown.has(id)) {
              bursts.push({ id, start: clock });
            }
          }
        }
        applyEmphasis();
      }
      setInsets(next.insets);
      frameOnce();
      paint();
      wake();
    },
    focusNode(id) {
      centreOn(id);
    },
    frame(ids) {
      if (!input || !sized()) return;
      fly(frameNodes(input.layout, ids, viewport()), "aim");
      if (!reduced) {
        const known = ids.filter((id) => shown.has(id));
        const gap = Math.min(0.07, 0.5 / Math.max(1, known.length));
        known.forEach((id, i) => bursts.push({ id, start: clock + i * gap }));
      }
    },
    fit() {
      if (!input || !sized()) return;
      fly(frameNodes(input.layout, [], viewport()), "aim");
    },
    zoomBy(factor) {
      zoomCentre(factor);
    },
    setLight(next) {
      if (next === isLight) return;
      isLight = next;
      refreshPalette();
    },
    destroy() {
      destroyed = true;
      sleep();
      events.abort();
      resizeObserver?.disconnect();
      resolution?.removeEventListener("change", onResolution);
      themeObserver.disconnect();
      if (drag?.id) motion.release();
      pointers.clear();
    },
  };
  return api;
}

// ---------------------------------------------------------------------------
// Hook React
// ---------------------------------------------------------------------------

export interface AgentMapHandle {
  focusNode(id: string): void;
  frame(ids: string[]): void;
  fit(): void;
}

export interface UseAgentMapOptions extends MapInput {
  onSelect(id: string | null): void;
}

export function useAgentMap(options: UseAgentMapOptions, handleRef: Ref<AgentMapHandle>) {
  const stageRef = useRef<HTMLElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const elements = useRef(new Map<string, HTMLElement>()).current;
  const controller = useRef<MapController | null>(null);
  const onSelectRef = useRef(options.onSelect);
  const lostFocus = useRef(false);
  const [rover, setRover] = useState<string | null>(null);
  const { resolved } = useColorScheme();
  const light = resolved === "light";
  const lightRef = useRef(light);

  const { layout } = options;
  const roverId =
    rover !== null && layout.byId[rover]
      ? rover
      : (layout.nodes.find((n) => n.level === 0) ?? layout.nodes[0])?.id ?? null;
  const roverRef = useRef(roverId);

  useLayoutEffect(() => {
    onSelectRef.current = options.onSelect;
    roverRef.current = roverId;
    lightRef.current = light;
  });

  useLayoutEffect(() => {
    const stage = stageRef.current;
    const canvas = canvasRef.current;
    if (!stage || !canvas) return;
    lostFocus.current = false;
    const map = createMapController(
      stage,
      canvas,
      elements,
      {
        onSelect: (id) => onSelectRef.current(id),
        onRove: setRover,
        focusRover: () => {
          const id = roverRef.current;
          if (id) elements.get(id)?.focus({ preventScroll: true });
        },
      },
      lightRef.current
    );
    controller.current = map;
    return () => {
      map.destroy();
      controller.current = null;
    };
  }, [elements]);

  const { display, selectedId, missionIds, insets, live } = options;
  useLayoutEffect(() => {
    controller.current?.update({ layout, display, selectedId, missionIds, insets, live });
    if (lostFocus.current) {
      lostFocus.current = false;
      const active = document.activeElement;
      if (!active || active === document.body) stageRef.current?.focus({ preventScroll: true });
    }
  }, [layout, display, selectedId, missionIds, insets, live]);

  useLayoutEffect(() => {
    controller.current?.setLight(light);
  }, [light]);

  useImperativeHandle(
    handleRef,
    () => ({
      focusNode: (id) => controller.current?.focusNode(id),
      frame: (ids) => controller.current?.frame(ids),
      fit: () => controller.current?.fit(),
    }),
    []
  );

  const refs = useRef(new Map<string, (el: HTMLElement | null) => () => void>()).current;
  /** Référence stable par agent. Le nettoyage voit si l'agent retiré avait le focus. */
  const nodeRef = useCallback(
    (id: string) => {
      let ref = refs.get(id);
      if (!ref) {
        ref = (el: HTMLElement | null) => {
          if (el) elements.set(id, el);
          return () => {
            if (el && document.activeElement === el) lostFocus.current = true;
            if (elements.get(id) === el) elements.delete(id);
            refs.delete(id);
          };
        };
        refs.set(id, ref);
      }
      return ref;
    },
    [elements, refs]
  );

  const zoomIn = useCallback(() => controller.current?.zoomBy(ZOOM_STEP.button), []);
  const zoomOut = useCallback(() => controller.current?.zoomBy(1 / ZOOM_STEP.button), []);
  const fit = useCallback(() => controller.current?.fit(), []);

  return { stageRef, canvasRef, nodeRef, roverId, zoomIn, zoomOut, fit };
}
