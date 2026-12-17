import { describe, expect, it } from "vitest";
import type { PlacedNode } from "../lib/agentLayout";
import { FLOW, GLIDE, HOVER, RETURN, createMotion, type Body, type Motion } from "../lib/agentMotion";

const FRAME = 1 / 60;

function node(
  id: string,
  level: PlacedNode["level"],
  x: number,
  y: number,
  parentIds: string[] = []
): PlacedNode {
  return { id, level, x, y, parentIds, labelSide: "down" };
}

/** Quatre générations : Jarvis, chef, deux étapes, vérification. */
const NODES = [
  node("main", 0, 0, 0),
  node("chief", 1, 430, 0, ["main"]),
  node("s1", 2, 700, -250, ["chief"]),
  node("s2", 2, 700, 250, ["chief"]),
  node("check", 2, 1060, 0, ["s1", "s2"]),
];

function body(motion: Motion, id: string): Body {
  const found = motion.bodies.get(id);
  if (!found) throw new Error(`agent absent : ${id}`);
  return found;
}

function start({ reduced = false, nodes = NODES } = {}): Motion {
  const motion = createMotion({ reduced });
  motion.sync(nodes);
  return motion;
}

function run(motion: Motion, seconds: number, dt = FRAME): boolean {
  let moving = true;
  for (let i = 0; i < Math.round(seconds / dt); i++) moving = motion.step(dt);
  return moving;
}

interface PanOptions {
  reduced?: boolean;
  zoom?: number;
  source?: "gesture" | "auto";
  dt?: number;
  frames?: number;
}

/** Applique `frames` images de `speed` px, puis renvoie le retard maximal à l'écran par niveau. */
function panMotion(motion: Motion, speed: number, options: PanOptions = {}): number[] {
  const { zoom = 1, source = "gesture", dt = FRAME, frames = 12 } = options;
  const peaks = [0, 0, 0];
  for (let i = 0; i < frames; i++) {
    motion.pushCamera(speed / zoom, 0, zoom, source);
    motion.step(dt);
    for (const { id, level } of NODES) {
      const { lagX, lagY } = body(motion, id);
      peaks[level] = Math.max(peaks[level], Math.hypot(lagX, lagY) * zoom);
    }
  }
  return peaks;
}

const pan = (speed: number, options: PanOptions = {}) =>
  panMotion(start({ reduced: options.reduced }), speed, options);

function expectHome(motion: Motion, nodes = NODES) {
  for (const { id, x, y } of nodes) {
    expect(body(motion, id)).toMatchObject({ id, x, y, lagX: 0, lagY: 0, scale: 1 });
  }
}

describe("inertie de la carte", () => {
  it("retarde davantage les petits agents", () => {
    const [a, b, c] = pan(14);
    expect(a).toBeGreaterThan(0);
    expect(a).toBeLessThan(b);
    expect(b).toBeLessThan(c);
  });

  it("retarde davantage quand le geste est fort", () => {
    expect(pan(4)[2]).toBeLessThan(pan(14)[2]);
    expect(pan(14)[2]).toBeLessThan(pan(42)[2]);
  });

  it.each([0.3, 1, 2.2])("respecte les plafonds à l'écran au zoom %s", (zoom) => {
    const peaks = pan(400, { zoom });
    [5, 26, 78].forEach((max, i) => {
      expect(peaks[i]).toBeLessThanOrEqual(max);
      expect(peaks[i]).toBeGreaterThan(max * 0.8);
    });
  });

  it("laisse l'agent derrière le geste, retard compris dans sa position", () => {
    const motion = start();
    // Glisser vers la droite : la caméra part vers la gauche.
    motion.pushCamera(-30, 0, 1, "gesture");
    motion.step(FRAME);
    const { x, lagX, lagY } = body(motion, "s1");
    expect(lagX).toBeLessThan(0);
    expect(lagY).toBe(0);
    expect(x).toBe(700 + lagX);
  });

  it.each([4, 14, 42, 400])("revient exactement en place en 2 s (%s px par image)", (speed) => {
    const motion = start();
    panMotion(motion, speed);
    expect(run(motion, 2)).toBe(false);
    expectHome(motion);
    expect(motion.step(FRAME)).toBe(false);
  });

  it.each([14, 42, 400])("se cale sans saut visible (%s px par image)", (speed) => {
    const motion = start();
    panMotion(motion, speed);
    let before = NODES.map(() => 0);
    let moving = true;
    while (moving) {
      before = NODES.map(({ id }) => Math.abs(body(motion, id).lagX));
      moving = motion.step(FRAME);
    }
    expect(Math.max(...before)).toBeLessThan(0.1);
  });

  it("ne bouge pas en mouvement réduit", () => {
    expect(pan(42, { reduced: true })).toEqual([0, 0, 0]);
  });

  it("un déplacement automatique donne 30 % de l'effet", () => {
    // Geste faible : l'adoucissement vers le plafond est négligeable.
    const gesture = pan(0.5);
    const auto = pan(0.5, { source: "auto" });
    gesture.forEach((lag, i) => expect(auto[i] / lag).toBeCloseTo(0.3, 2));
  });

  it("un déplacement nul ne réveille rien", () => {
    const motion = start();
    motion.step(FRAME);
    motion.pushCamera(0, 0, 1, "gesture");
    expect(motion.step(FRAME)).toBe(false);
    expectHome(motion);
  });

  it("reste stable avec dt = 0,1 s", () => {
    const motion = start();
    const peaks = panMotion(motion, 400, { dt: 0.1, frames: 40 });
    [5, 26, 78].forEach((max, i) => expect(peaks[i]).toBeLessThanOrEqual(max));
    for (const { x, y, scale, lagX, lagY } of motion.bodies.values()) {
      expect([x, y, scale, lagX, lagY].every(Number.isFinite)).toBe(true);
    }
    expect(run(motion, 2, 0.1)).toBe(false);
    expectHome(motion);
  });

  it("reste stable quand les liens forment une boucle", () => {
    const loop = [
      node("a", 1, 100, 0, ["c", "a", "absent"]),
      node("b", 2, 200, 0, ["a"]),
      node("c", 2, 300, 0, ["b"]),
    ];
    const motion = start({ nodes: loop });
    motion.pushCamera(300, 0, 1, "gesture");
    motion.hold("b", 260, 80);
    run(motion, 1);
    motion.release();
    expect(run(motion, 2)).toBe(false);
    expectHome(motion, loop);
  });
});

describe("réglages", () => {
  it("reprend les valeurs de la maquette", () => {
    expect(FLOW).toEqual([
      { share: 0.05, stiffness: 170, damping: 24, maxLagPx: 5 },
      { share: 0.22, stiffness: 90, damping: 13, maxLagPx: 26 },
      { share: 0.62, stiffness: 40, damping: 7.2, maxLagPx: 78 },
    ]);
    expect(HOVER).toEqual({
      scale: 1.14, selectedScale: 1.1, stiffness: 260, damping: 17, pulsePerSec: 1.7, dimOpacity: 0.38,
    });
    expect(RETURN).toEqual({ stiffness: 130, damping: 21 });
    expect(GLIDE).toEqual({ maxPxPerSec: 900, friction: 4, cameraShare: 0.3 });
  });

  const DT = 0.01;
  const { share, stiffness, maxLagPx } = FLOW[2];
  /** Retard avant adoucissement d'un agent de niveau 2, au zoom 1. */
  const rawLag = (motion: Motion, id: string) =>
    maxLagPx * Math.atanh(body(motion, id).lagX / maxLagPx);

  it.each([
    [0, 1.2],
    [530, 0.975],
    [1060, 0.75],
    [3000, 0.75],
  ])("à %s de Jarvis, la raideur est multipliée par %s", (distance, factor) => {
    const motion = start({ nodes: [node("a", 2, 0, distance)] });
    motion.pushCamera(10, 0, 1, "gesture");
    motion.step(DT);
    const pushed = 10 * share;
    const measured = (pushed - rawLag(motion, "a")) / (pushed * DT * DT);
    expect(measured / stiffness).toBeCloseTo(factor, 5);
  });

  it("un agent lointain revient plus lentement qu'un proche de même niveau", () => {
    const motion = start({ nodes: [node("near", 2, 100, 0), node("far", 2, 1060, 0)] });
    motion.pushCamera(60, 0, 1, "gesture");
    run(motion, 0.15);
    expect(body(motion, "far").lagX).toBeGreaterThan(body(motion, "near").lagX * 1.1);
  });

  it("un enfant vise la moitié du retard moyen de ses parents", () => {
    const motion = start({
      nodes: [
        node("p0", 0, 0, 0),
        node("p1", 1, 400, 0),
        node("child", 2, 0, 1060, ["p0", "p1"]),
        node("orphan", 2, 0, 1060),
      ],
    });
    motion.pushCamera(20, 0, 1, "gesture");
    motion.step(DT);
    const pull = (rawLag(motion, "child") - rawLag(motion, "orphan")) / (stiffness * 0.75 * DT * DT);
    const parentsMean = (body(motion, "p0").lagX + body(motion, "p1").lagX) / 2;
    expect(pull / parentsMean).toBeCloseTo(0.5, 5);
  });
});

describe("zoom pendant l'inertie", () => {
  const screenLags = (motion: Motion, zoom: number) =>
    NODES.map(({ id }) => body(motion, id).lagX * zoom);

  function expectSameOnScreen(a: Motion, zoomA: number, b: Motion, zoomB: number) {
    const lagsB = screenLags(b, zoomB);
    screenLags(a, zoomA).forEach((lag, i) => expect(lag).toBeCloseTo(lagsB[i], 8));
  }

  it.each([
    [0.3, 1],
    [0.3, 2.2],
    [2.2, 0.3],
  ])("passer de %s à %s ne change pas le retard à l'écran", (from, to) => {
    const zoomed = start();
    const plain = start();
    for (const motion of [zoomed, plain]) panMotion(motion, 60, { zoom: from, frames: 22 });

    zoomed.pushCamera(0, 0, to, "gesture");
    expectSameOnScreen(zoomed, to, plain, from);
    for (const { id, x } of NODES) expect(body(zoomed, id).x).toBe(x + body(zoomed, id).lagX);

    for (let i = 0; i < 120; i++) {
      expect(zoomed.step(FRAME)).toBe(plain.step(FRAME));
      expectSameOnScreen(zoomed, to, plain, from);
    }
    expectHome(zoomed);
  });

  it.each([
    [0.3, 2.2],
    [2.2, 0.3],
  ])("un zoom de %s à %s reçu avec un déplacement garde le même retard", (from, to) => {
    const zoomed = start();
    const plain = start();
    for (const motion of [zoomed, plain]) panMotion(motion, 60, { zoom: from });
    zoomed.pushCamera(60 / to, 0, to, "gesture");
    plain.pushCamera(60 / from, 0, from, "gesture");
    for (let i = 0; i < 30; i++) {
      zoomed.step(FRAME);
      plain.step(FRAME);
      expectSameOnScreen(zoomed, to, plain, from);
    }
  });

  it.each([0.3, 2.2])("le premier zoom reçu, %s, donne le même effet à l'écran", (zoom) => {
    const expected = pan(14);
    pan(14, { zoom }).forEach((lag, i) => expect(lag).toBeCloseTo(expected[i], 8));
  });

  it.each([0, -1, NaN, Infinity])("ignore un zoom invalide (%s)", (invalid) => {
    const motion = start();
    const plain = start();
    for (const m of [motion, plain]) panMotion(m, 14);
    motion.pushCamera(0, 0, invalid, "gesture");
    motion.step(FRAME);
    plain.step(FRAME);
    expectSameOnScreen(motion, 1, plain, 1);
    expect(run(motion, 2)).toBe(false);
    expectHome(motion);
  });
});

describe("fin du retard", () => {
  it.each<[string, number, (motion: Motion, count: number) => void]>([
    ["des données identiques", 20, (motion) => motion.sync(NODES)],
    ["des données identiques", 60, (motion) => motion.sync(NODES)],
    ["le survol", 20, (motion, count) => motion.setHover(count % 2 ? null : "s1")],
    ["la sélection", 20, (motion, count) => motion.setSelected(count % 2 ? null : "s1")],
    ["un agent tenu", 1, (motion, count) => motion.hold("s1", 700 + count, 0)],
  ])("%s toutes les %s images ne retarde pas le retour", (_, every, act) => {
    const motion = start();
    panMotion(motion, 42);
    let before = 0;
    for (let i = 0; i < 120; i++) {
      if (i % every === 0) act(motion, i / every);
      const lag = Math.max(...NODES.map(({ id }) => Math.abs(body(motion, id).lagX)));
      if (lag > 0) before = lag;
      motion.step(FRAME);
    }
    for (const { id } of NODES) expect(body(motion, id)).toMatchObject({ lagX: 0, lagY: 0 });
    // Et sans saut au moment du calage.
    expect(before).toBeLessThan(0.1);
  });

  it("des données identiques laissent step() s'arrêter en 2 s", () => {
    const motion = start();
    panMotion(motion, 42);
    let moving = true;
    for (let i = 0; i < 120; i++) {
      if (i % 20 === 0) motion.sync(NODES);
      moving = motion.step(FRAME);
    }
    expect(moving).toBe(false);
    expectHome(motion);
  });

  it("un survol pendant le retour garde son propre ressort", () => {
    const motion = start();
    panMotion(motion, 42);
    run(motion, 1.8);
    motion.setHover("s1");
    expect(run(motion, 0.2)).toBe(true);
    expect(body(motion, "s1").scale).toBeGreaterThan(1);
    expect(body(motion, "s1").lagX).toBe(0);
    expect(run(motion, 2)).toBe(false);
    expect(body(motion, "s1").scale).toBe(HOVER.scale);
  });
});

describe("agent déplacé", () => {
  it("les enfants suivent à moitié un parent tenu, puis tout revient", () => {
    const motion = start();
    motion.hold("chief", 530, 60);
    expect(motion.step(FRAME)).toBe(true);
    expect(body(motion, "s1").x).toBeGreaterThan(700);
    expect(body(motion, "s1").x).toBeLessThan(750);

    expect(run(motion, 2)).toBe(false);
    expect(body(motion, "chief")).toMatchObject({ x: 530, y: 60 });
    expect(body(motion, "s1")).toMatchObject({ x: 750, y: -220 });
    // Deux parents décalés de (50, 30) : la moitié de leur moyenne.
    expect(body(motion, "check")).toMatchObject({ x: 1085, y: 15 });
    // Le parent de l'agent tenu est à peine tiré vers lui, comme dans la maquette.
    expect(body(motion, "main").x).toBeCloseTo(16);

    motion.release();
    expect(motion.step(FRAME)).toBe(true);
    expect(run(motion, 2)).toBe(false);
    expectHome(motion);
  });

  it("revient sans rebond visible", () => {
    const motion = start();
    motion.hold("s1", 900, -250);
    motion.step(FRAME);
    motion.release();
    let lowest = Infinity;
    for (let i = 0; i < 120; i++) {
      motion.step(FRAME);
      lowest = Math.min(lowest, body(motion, "s1").x);
    }
    expect(lowest).toBeGreaterThan(699.5);
  });

  it("l'agent tenu ignore l'inertie", () => {
    const motion = start();
    motion.pushCamera(60, 0, 1, "gesture");
    motion.step(FRAME);
    motion.hold("s1", 10, 20);
    motion.pushCamera(60, 0, 1, "gesture");
    motion.step(FRAME);
    expect(body(motion, "s1")).toMatchObject({ x: 10, y: 20, lagX: 0, lagY: 0 });
  });

  it("en mouvement réduit, seul l'agent tenu bouge", () => {
    const motion = start({ reduced: true });
    motion.hold("chief", 530, 60);
    expect(motion.step(FRAME)).toBe(false);
    expect(body(motion, "chief")).toMatchObject({ x: 530, y: 60 });
    for (const id of ["main", "s1", "check"]) {
      const { x, y } = NODES.find((n) => n.id === id)!;
      expect(body(motion, id)).toMatchObject({ x, y });
    }
    motion.release();
    expect(motion.step(FRAME)).toBe(false);
    expectHome(motion);
  });
});

describe("synchronisation", () => {
  it("sync pendant hold garde l'agent tenu sous le pointeur", () => {
    const motion = start();
    motion.hold("chief", 530, 60);
    motion.step(FRAME);
    motion.sync(NODES.map((n) => ({ ...n, x: n.x + 40 })));
    expect(body(motion, "chief")).toMatchObject({ x: 530, y: 60 });
    run(motion, 0.5);
    expect(body(motion, "chief")).toMatchObject({ x: 530, y: 60 });
    motion.release();
    run(motion, 2);
    expect(body(motion, "chief")).toMatchObject({ x: 470, y: 0 });
  });

  it("un nouvel agent part de la position de son parent", () => {
    const motion = start({ nodes: NODES.slice(0, 2) });
    motion.hold("chief", 530, 60);
    // L'enfant est listé avant son parent, nouveau lui aussi.
    motion.sync([NODES[4], ...NODES.slice(0, 4)]);
    expect(body(motion, "s1")).toMatchObject({ x: 530, y: 60 });
    expect(body(motion, "check")).toMatchObject({ x: 530, y: 60 });
    motion.release();
    expect(motion.step(FRAME)).toBe(true);
    expect(run(motion, 2)).toBe(false);
    expectHome(motion);
  });

  it("au premier affichage, chacun est déjà à sa place", () => {
    const motion = start();
    expectHome(motion);
    expect(motion.step(FRAME)).toBe(false);
  });

  it("un agent existant glisse de sa position vers la nouvelle", () => {
    const motion = start();
    const before = body(motion, "s1");
    motion.sync(NODES.map((n) => (n.id === "s1" ? { ...n, y: -350 } : n)));
    expect(body(motion, "s1")).toBe(before);
    expect(before.y).toBe(-250);
    motion.step(FRAME);
    expect(before.y).toBeLessThan(-250);
    expect(before.y).toBeGreaterThan(-350);
    run(motion, 2);
    expect(before.y).toBe(-350);
  });

  it("des données identiques n'interrompent pas le mouvement en cours", () => {
    const plain = start();
    const synced = start();
    panMotion(plain, 14);
    panMotion(synced, 14);
    synced.sync(NODES);
    run(plain, 0.2);
    run(synced, 0.2);
    expect(body(synced, "s1")).toEqual(body(plain, "s1"));
  });

  it("retirer un agent tenu, survolé ou choisi efface cet état", () => {
    const motion = start();
    motion.hold("s1", 0, 0);
    motion.setHover("s1");
    motion.setSelected("s1");
    run(motion, 0.5);
    const without = NODES.filter((n) => n.id !== "s1");
    motion.sync(without);
    expect(motion.bodies.has("s1")).toBe(false);
    run(motion, 2);
    expectHome(motion, without);
    motion.sync(NODES);
    expect(run(motion, 2)).toBe(false);
    expectHome(motion);
  });

  it("en mouvement réduit, place tout de suite les agents", () => {
    const motion = start({ reduced: true, nodes: NODES.slice(0, 2) });
    motion.sync(NODES);
    expect(motion.step(FRAME)).toBe(false);
    expectHome(motion);
  });
});

describe("survol et sélection", () => {
  it("grossit l'agent survolé avec un léger dépassement, puis le choisi", () => {
    const motion = start();
    motion.setSelected("s1");
    motion.setHover("s1");
    let peak = 0;
    for (let i = 0; i < 120; i++) {
      motion.step(FRAME);
      peak = Math.max(peak, body(motion, "s1").scale);
    }
    expect(peak).toBeGreaterThan(HOVER.scale);
    expect(body(motion, "s1").scale).toBe(HOVER.scale);
    expect(body(motion, "s2").scale).toBe(1);

    motion.setHover(null);
    expect(run(motion, 2)).toBe(false);
    expect(body(motion, "s1").scale).toBe(HOVER.selectedScale);

    motion.setSelected(null);
    expect(run(motion, 2)).toBe(false);
    expectHome(motion);
  });

  it("change d'échelle d'un coup en mouvement réduit", () => {
    const motion = start({ reduced: true });
    motion.setHover("s1");
    expect(motion.step(FRAME)).toBe(false);
    expect(body(motion, "s1").scale).toBe(HOVER.scale);
  });

  it("ignore les identifiants inconnus", () => {
    const motion = start();
    expect(() => {
      motion.setHover("absent");
      motion.setSelected("absent");
      motion.hold("absent", 5, 5);
      motion.release();
    }).not.toThrow();
    run(motion, 0.1);
    expectHome(motion);
  });
});
