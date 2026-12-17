import { RADIUS, type PlacedNode } from "./agentLayout";

// ---------------------------------------------------------------------------
// Réglages, repris de la maquette validée
// ---------------------------------------------------------------------------

/** Inertie de la carte, par niveau. `share` : part du mouvement de caméra reçue. */
export const FLOW: readonly {
  share: number;
  stiffness: number;
  damping: number;
  maxLagPx: number;
}[] = [
  { share: 0.04, stiffness: 170, damping: 24, maxLagPx: 5 },
  { share: 0.34, stiffness: 68, damping: 14, maxLagPx: 26 },
  { share: 0.86, stiffness: 30, damping: 8.2, maxLagPx: 78 },
];
export const HOVER = {
  scale: 1.14,
  selectedScale: 1.1,
  stiffness: 260,
  damping: 17,
  pulsePerSec: 1.7,
  dimOpacity: 0.38,
};
export const RETURN = { stiffness: 130, damping: 21 };
export const GLIDE = { maxPxPerSec: 900, friction: 4, cameraShare: 0.3 };

/** Part du retard ou du déplacement d'un parent transmise à ses enfants. */
const FOLLOW = 0.5;
/** Part du déplacement d'un agent tenu transmise à ses parents. */
const TUG = 0.16;
/** La raideur baisse jusqu'à cette distance de Jarvis, placé à l'origine. */
const SOFT_DISTANCE = 1060;
const MAX_STEP_SEC = 0.012;
/** Seuil de repos, en px et en px/s à l'écran. */
const REST_PX = 0.05;
/**
 * Le retard est effacé ce délai après la dernière poussée de caméra, quoi qu'il
 * arrive entre-temps, et tout est calé ce délai après la dernière action : le
 * retour prend 2 s au plus. Le ressort du niveau 2 seul serait plus lent.
 */
const SETTLE_SEC = 1.9;
/** Le reste du retard s'efface sur cette durée avant le calage, pour éviter un saut. */
const FADE_SEC = 0.5;

// ---------------------------------------------------------------------------
// Mouvement
// ---------------------------------------------------------------------------

/** `x`, `y` : position à dessiner, retard compris. Tout est en unités monde. */
export interface Body {
  id: string;
  x: number;
  y: number;
  scale: number;
  lagX: number;
  lagY: number;
}

export interface Motion {
  bodies: ReadonlyMap<string, Body>;
  sync(nodes: PlacedNode[]): void;
  /** Déplacement de la caméra en unités monde. Nul, il ne fait que transmettre le zoom. */
  pushCamera(dx: number, dy: number, zoom: number, source: "gesture" | "auto"): void;
  hold(id: string, x: number, y: number): void;
  release(): void;
  setHover(id: string | null): void;
  setSelected(id: string | null): void;
  /** Renvoie false quand tout est au repos : toute autre méthode peut relancer le mouvement. */
  step(dtSec: number): boolean;
}

interface MovingBody extends Body {
  level: PlacedNode["level"];
  homeX: number;
  homeY: number;
  flowStiffness: number;
  parents: MovingBody[];
  /** Position sans le retard, ramenée vers la place de l'agent. */
  baseX: number;
  baseY: number;
  baseVx: number;
  baseVy: number;
  /** Retard avant adoucissement vers le plafond. */
  rawX: number;
  rawY: number;
  rawVx: number;
  rawVy: number;
  scaleV: number;
}

function createBody(id: string): MovingBody {
  return {
    id, x: 0, y: 0, scale: 1, lagX: 0, lagY: 0,
    level: 2, homeX: 0, homeY: 0, flowStiffness: 0, parents: [],
    baseX: 0, baseY: 0, baseVx: 0, baseVy: 0,
    rawX: 0, rawY: 0, rawVx: 0, rawVy: 0, scaleV: 0,
  };
}

function clearLag(body: MovingBody) {
  body.rawX = body.rawY = body.rawVx = body.rawVy = body.lagX = body.lagY = 0;
}

/** Ancêtre le plus proche déjà à l'écran. Une boucle de parents s'arrête d'elle-même. */
function shownAncestor(body: MovingBody, arriving: Set<MovingBody>): MovingBody | undefined {
  const queue = new Set(body.parents);
  for (const ancestor of queue) {
    if (!arriving.has(ancestor)) return ancestor;
    for (const parent of ancestor.parents) queue.add(parent);
  }
  return undefined;
}

export function createMotion({ reduced }: { reduced: boolean }): Motion {
  const bodies = new Map<string, MovingBody>();
  /** Mêmes agents que `bodies`, en tableau pour parcourir sans allouer. */
  let list: MovingBody[] = [];
  let held: MovingBody | null = null;
  let hovered: MovingBody | null = null;
  let selected: MovingBody | null = null;
  let zoom = 1;
  let resting = true;
  /** Temps écoulé depuis la dernière action, puis depuis la dernière poussée de caméra. */
  let idleSec = 0;
  let lagIdleSec = 0;
  /** Position visée par le dernier agent passé à `aim`. */
  let aimX = 0;
  let aimY = 0;

  const find = (id: string | null) => (id === null ? null : (bodies.get(id) ?? null));

  function scaleTarget(body: MovingBody): number {
    if (body === hovered) return HOVER.scale;
    return body === selected ? HOVER.selectedScale : 1;
  }

  function aim(body: MovingBody) {
    aimX = body.homeX;
    aimY = body.homeY;
    if (reduced) return;
    const { parents } = body;
    for (let i = 0; i < parents.length; i++) {
      const parent = parents[i];
      aimX += ((parent.baseX - parent.homeX) * FOLLOW) / parents.length;
      aimY += ((parent.baseY - parent.homeY) * FOLLOW) / parents.length;
    }
    if (held?.parents.includes(body)) {
      aimX += (held.baseX - held.homeX) * TUG;
      aimY += (held.baseY - held.homeY) * TUG;
    }
  }

  function place(body: MovingBody) {
    body.x = body.baseX + body.lagX;
    body.y = body.baseY + body.lagY;
  }

  /** Cale chaque agent sur sa valeur finale exacte. */
  function settle() {
    for (const body of list) {
      clearLag(body);
      body.baseVx = body.baseVy = body.scaleV = 0;
      body.scale = scaleTarget(body);
      if (body === held) continue;
      body.baseX = body.homeX;
      body.baseY = body.homeY;
    }
    // Autour d'un agent tenu, chaque passage réduit l'écart de moitié au moins.
    for (let pass = 0, changed = held !== null && !reduced; changed && pass < 60; pass++) {
      changed = false;
      for (const body of list) {
        if (body === held) continue;
        aim(body);
        if (aimX === body.baseX && aimY === body.baseY) continue;
        body.baseX = aimX;
        body.baseY = aimY;
        changed = true;
      }
    }
    list.forEach(place);
    resting = true;
  }

  function wake() {
    if (reduced) return settle();
    resting = false;
    idleSec = 0;
  }

  function swayBody(body: MovingBody, dt: number) {
    const { damping, maxLagPx } = FLOW[body.level];
    const { parents, flowStiffness } = body;
    let targetX = 0;
    let targetY = 0;
    for (let i = 0; i < parents.length; i++) {
      targetX += (parents[i].lagX * FOLLOW) / parents.length;
      targetY += (parents[i].lagY * FOLLOW) / parents.length;
    }
    body.rawVx += ((targetX - body.rawX) * flowStiffness - body.rawVx * damping) * dt;
    body.rawVy += ((targetY - body.rawY) * flowStiffness - body.rawVy * damping) * dt;
    body.rawX += body.rawVx * dt;
    body.rawY += body.rawVy * dt;
    const max = maxLagPx / zoom;
    const raw = Math.hypot(body.rawX, body.rawY);
    const soften = raw > 0 ? (max * Math.tanh(raw / max)) / raw : 0;
    body.lagX = body.rawX * soften;
    body.lagY = body.rawY * soften;
  }

  function scaleLag(factor: number) {
    for (let i = 0; i < list.length; i++) {
      const body = list[i];
      body.rawX *= factor;
      body.rawY *= factor;
      body.rawVx *= factor;
      body.rawVy *= factor;
      body.lagX *= factor;
      body.lagY *= factor;
      place(body);
    }
  }

  /** Le retard est en unités monde : le convertir garde le même retard à l'écran. */
  function setZoom(next: number) {
    if (next === zoom || !(next > 0 && Number.isFinite(next))) return;
    scaleLag(zoom / next);
    zoom = next;
  }

  function fadeLag(dt: number) {
    const left = SETTLE_SEC - lagIdleSec;
    if (left <= 0) list.forEach(clearLag);
    else if (left < FADE_SEC) scaleLag(left / (left + dt));
  }

  function integrate(dt: number) {
    for (let i = 0; i < list.length; i++) {
      const body = list[i];
      body.scaleV +=
        ((scaleTarget(body) - body.scale) * HOVER.stiffness - body.scaleV * HOVER.damping) * dt;
      body.scale += body.scaleV * dt;
      if (body === held) continue;
      swayBody(body, dt);
      aim(body);
      body.baseVx += ((aimX - body.baseX) * RETURN.stiffness - body.baseVx * RETURN.damping) * dt;
      body.baseVy += ((aimY - body.baseY) * RETURN.stiffness - body.baseVy * RETURN.damping) * dt;
      body.baseX += body.baseVx * dt;
      body.baseY += body.baseVy * dt;
      place(body);
    }
  }

  function isQuiet(body: MovingBody): boolean {
    const rest = REST_PX / zoom;
    const radius = RADIUS[body.level];
    if (Math.abs(scaleTarget(body) - body.scale) * radius >= rest) return false;
    if (Math.abs(body.scaleV) * radius >= rest) return false;
    if (body === held) return true;
    aim(body);
    return (
      Math.hypot(body.rawX, body.rawY) < rest &&
      Math.hypot(body.rawVx, body.rawVy) < rest &&
      Math.hypot(aimX - body.baseX, aimY - body.baseY) < rest &&
      Math.hypot(body.baseVx, body.baseVy) < rest
    );
  }

  return {
    bodies,

    sync(nodes) {
      const arriving = new Set<MovingBody>();
      const kept = new Set<string>();
      for (const { id, x, y, level } of nodes) {
        let body = bodies.get(id);
        if (!body) {
          body = createBody(id);
          bodies.set(id, body);
          arriving.add(body);
        }
        kept.add(id);
        body.level = level;
        body.homeX = x;
        body.homeY = y;
        body.flowStiffness =
          FLOW[level].stiffness * (1.2 - 0.45 * Math.min(1, Math.hypot(x, y) / SOFT_DISTANCE));
      }
      for (const [id, body] of bodies) {
        if (kept.has(id)) continue;
        bodies.delete(id);
        if (body === held) held = null;
        if (body === hovered) hovered = null;
        if (body === selected) selected = null;
      }
      for (const { id, parentIds } of nodes) {
        bodies.get(id)!.parents = parentIds.flatMap((parentId) =>
          parentId === id ? [] : (bodies.get(parentId) ?? [])
        );
      }
      // Sans ancêtre à l'écran, comme au premier affichage, l'agent est déjà à sa place.
      for (const body of arriving) {
        const from = shownAncestor(body, arriving);
        body.baseX = from ? from.x : body.homeX;
        body.baseY = from ? from.y : body.homeY;
        place(body);
      }
      list = [...bodies.values()];
      wake();
    },

    pushCamera(dx, dy, nextZoom, source) {
      setZoom(nextZoom);
      if (reduced || (dx === 0 && dy === 0)) return;
      const strength = source === "auto" ? GLIDE.cameraShare : 1;
      for (const body of list) {
        if (body === held) continue;
        const { share, maxLagPx } = FLOW[body.level];
        // Même signe que la caméra : elle part à l'opposé du geste, l'agent traîne donc derrière lui.
        body.rawX += dx * share * strength;
        body.rawY += dy * share * strength;
        const raw = Math.hypot(body.rawX, body.rawY);
        const limit = (3 * maxLagPx) / zoom;
        if (raw > limit) {
          body.rawX *= limit / raw;
          body.rawY *= limit / raw;
        }
      }
      lagIdleSec = 0;
      wake();
    },

    hold(id, x, y) {
      const body = find(id);
      if (!body) return;
      held = body;
      clearLag(body);
      body.baseX = x;
      body.baseY = y;
      body.baseVx = body.baseVy = 0;
      place(body);
      wake();
    },

    release() {
      if (!held) return;
      held = null;
      wake();
    },

    setHover(id) {
      const next = find(id);
      if (next === hovered) return;
      hovered = next;
      wake();
    },

    setSelected(id) {
      const next = find(id);
      if (next === selected) return;
      selected = next;
      wake();
    },

    step(dtSec) {
      if (resting) return false;
      idleSec += dtSec;
      lagIdleSec += dtSec;
      if (idleSec < SETTLE_SEC) {
        fadeLag(dtSec);
        for (let left = dtSec; left > 0; left -= MAX_STEP_SEC) {
          integrate(Math.min(left, MAX_STEP_SEC));
        }
        for (let i = 0; i < list.length; i++) if (!isQuiet(list[i])) return true;
      }
      settle();
      return false;
    },
  };
}
