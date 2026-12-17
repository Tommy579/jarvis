import { describe, expect, it } from "vitest";
import { computeAgentScene } from "../lib/agentScene";
import { computeDisplay, type DisplayInput } from "../lib/agentDisplay";
import { RADIUS, layoutAgents, type AgentLayout } from "../lib/agentLayout";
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
import type { GoalRecord } from "../types/generated";
import { baseInput, makeGoal } from "./fixtures/agentScene";

const [TEMPLATE] = makeGoal().subtasks;

function goalWith(n: number, id = "goal_a"): GoalRecord {
  return makeGoal({
    id,
    subtasks: Array.from({ length: n }, (_, i) => ({
      ...TEMPLATE,
      id: `${id}_s${i + 1}`,
      goal_id: id,
      title: `Étape ${i + 1}`,
      depends_on: i === 0 ? [] : [`${id}_s${i}`],
      status: "pending" as const,
    })),
  });
}

function scene(goals: GoalRecord[]) {
  const input: DisplayInput = {
    ...baseInput,
    focusGoal: goals[0] ?? null,
    activeGoals: goals,
    sources: {
      models: "ready",
      mcp: "ready",
      heartbeat: "ready",
      trading: "ready",
      tiktok: "ready",
      ventures: "ready",
    },
  };
  const s = computeAgentScene(input);
  const layout = layoutAgents(s, computeDisplay(s, input));
  const missionIds = layout.nodes
    .filter((n) =>
      goals.some((g) => g.subtasks.some((t) => n.id.includes(t.id))),
    )
    .map((n) => n.id);
  return { layout, missionIds };
}

const view = (
  width: number,
  height: number,
  insets = { top: 0, right: 0, bottom: 0, left: 0 },
) => ({ width, height, insets }) as Viewport;

const DESKTOP = view(1440, 900, { top: 64, right: 24, bottom: 120, left: 80 });
const PHONE = view(390, 844, { top: 56, right: 8, bottom: 140, left: 8 });

/** Les disques tiennent dans la zone utile, ou, au zoom minimum, le contenu est centré. */
function expectFramed(
  layout: AgentLayout,
  ids: string[],
  cam: Camera,
  v: Viewport,
) {
  if (cam.zoom <= ZOOM.min) {
    const xs = ids.flatMap((id) => [
      layout.byId[id].x - RADIUS[layout.byId[id].level],
      layout.byId[id].x + RADIUS[layout.byId[id].level],
    ]);
    expect(cam.x).toBeCloseTo((Math.min(...xs) + Math.max(...xs)) / 2);
    return;
  }
  expectDiscsInside(layout, ids, cam, v);
}

function expectDiscsInside(
  layout: AgentLayout,
  ids: string[],
  cam: Camera,
  v: Viewport,
) {
  for (const id of ids) {
    const n = layout.byId[id];
    const [sx, sy] = toScreen(cam, v, n.x, n.y);
    const r = RADIUS[n.level] * cam.zoom;
    expect(sx - r).toBeGreaterThanOrEqual(v.insets.left - 0.5);
    expect(sx + r).toBeLessThanOrEqual(v.width - v.insets.right + 0.5);
    expect(sy - r).toBeGreaterThanOrEqual(v.insets.top - 0.5);
    expect(sy + r).toBeLessThanOrEqual(v.height - v.insets.bottom + 0.5);
  }
}

const finiteCamera = (c: Camera) => {
  expect(Number.isFinite(c.x)).toBe(true);
  expect(Number.isFinite(c.y)).toBe(true);
  expect(Number.isFinite(c.zoom)).toBe(true);
  expect(c.zoom).toBeGreaterThanOrEqual(ZOOM.min);
  expect(c.zoom).toBeLessThanOrEqual(ZOOM.max);
};

describe("toScreen / toWorld", () => {
  it("se compensent avec des marges asymétriques", () => {
    const cam = { x: 120, y: -40, zoom: 0.7 };
    for (const [x, y] of [
      [0, 0],
      [300, -250],
      [-80, 410],
    ]) {
      const [sx, sy] = toScreen(cam, DESKTOP, x, y);
      const [wx, wy] = toWorld(cam, DESKTOP, sx, sy);
      expect(wx).toBeCloseTo(x);
      expect(wy).toBeCloseTo(y);
    }
  });

  it("place le centre de la caméra au centre de la zone utile", () => {
    const [sx, sy] = toScreen({ x: 5, y: 7, zoom: 2 }, DESKTOP, 5, 7);
    expect(sx).toBeCloseTo(80 + (1440 - 80 - 24) / 2);
    expect(sy).toBeCloseTo(64 + (900 - 64 - 120) / 2);
  });
});

describe("zoomAt", () => {
  it("garde fixe le point sous le pointeur", () => {
    const cam = { x: 10, y: 20, zoom: 0.8 };
    const next = zoomAt(cam, DESKTOP, 1.5, 700, 300);
    expect(next.zoom).toBeCloseTo(1.2);
    const before = toWorld(cam, DESKTOP, 700, 300);
    const after = toWorld(next, DESKTOP, 700, 300);
    expect(after[0]).toBeCloseTo(before[0]);
    expect(after[1]).toBeCloseTo(before[1]);
  });

  it("reste entre 0,3 et 2,2", () => {
    let cam: Camera = { x: 0, y: 0, zoom: 1 };
    for (let i = 0; i < 20; i++) cam = zoomAt(cam, DESKTOP, 2, 500, 400);
    expect(cam.zoom).toBe(ZOOM.max);
    for (let i = 0; i < 40; i++) cam = zoomAt(cam, DESKTOP, 0.5, 500, 400);
    expect(cam.zoom).toBe(ZOOM.min);
  });

  it("ignore un facteur invalide", () => {
    const cam = { x: 1, y: 2, zoom: 1 };
    expect(zoomAt(cam, DESKTOP, Number.NaN, 10, 10)).toEqual(cam);
  });
});

describe("frameNodes", () => {
  const { layout } = scene([goalWith(12)]);

  it("fait tenir tous les disques demandés hors des marges", () => {
    const some = layout.nodes.slice(0, 5).map((n) => n.id);
    for (const v of [DESKTOP, PHONE]) {
      const cam = frameNodes(layout, some, v);
      expectDiscsInside(layout, some, cam, v);
    }
    const all = layout.nodes.map((n) => n.id);
    expectFramed(layout, all, frameNodes(layout, all, DESKTOP), DESKTOP);
  });

  it("laisse la place des noms sous et sur les disques", () => {
    const all = layout.nodes.map((n) => n.id);
    const cam = frameNodes(layout, all, DESKTOP);
    for (const n of layout.nodes) {
      const [, sy] = toScreen(cam, DESKTOP, n.x, n.y);
      const r = RADIUS[n.level] * cam.zoom;
      expect(sy - r).toBeGreaterThanOrEqual(DESKTOP.insets.top + 36);
      expect(sy + r).toBeLessThanOrEqual(
        DESKTOP.height - DESKTOP.insets.bottom - 36,
      );
    }
  });

  it("ne dépasse pas ZOOM.fitMax pour un seul agent", () => {
    const cam = frameNodes(layout, [layout.nodes[0].id], DESKTOP);
    expect(cam.zoom).toBe(ZOOM.fitMax);
    expect(cam.x).toBe(layout.nodes[0].x);
    expect(cam.y).toBe(layout.nodes[0].y);
  });

  it("cadre tout quand ids est vide ou inconnu", () => {
    const all = frameNodes(
      layout,
      layout.nodes.map((n) => n.id),
      DESKTOP,
    );
    expect(frameNodes(layout, [], DESKTOP)).toEqual(all);
    expect(frameNodes(layout, ["inconnu"], DESKTOP)).toEqual(all);
  });

  it("centre le contenu quand même ZOOM.min ne suffit pas", () => {
    const wide = {
      ...layout,
      nodes: [
        { ...layout.nodes[0], level: 2 as const, x: -10000, y: 0 },
        { ...layout.nodes[1], level: 2 as const, x: 10000, y: 0 },
      ],
    };
    const cam = frameNodes(wide as AgentLayout, [], view(400, 300));
    expect(cam.zoom).toBe(ZOOM.min);
    expect(cam.x).toBeCloseTo(0);
  });

  it("reste fini avec une fenêtre nulle, des marges trop grandes ou une carte vide", () => {
    const empty: AgentLayout = {
      nodes: [],
      byId: {},
      edges: [],
      bounds: { minX: 0, minY: 0, maxX: 0, maxY: 0 },
    };
    const tiny = view(100, 100, { top: 80, right: 80, bottom: 80, left: 80 });
    for (const v of [view(0, 0), tiny, DESKTOP]) {
      finiteCamera(frameNodes(layout, [], v));
      finiteCamera(frameNodes(empty, [], v));
      finiteCamera(initialCamera(empty, v, ["x"]));
      finiteCamera(initialCamera(layout, v, []));
    }
  });
});

describe("initialCamera", () => {
  it("voit tout à 1440 × 900", () => {
    const { layout } = scene([]);
    const v = view(1440, 900, { top: 64, right: 24, bottom: 24, left: 24 });
    const cam = initialCamera(layout, v, []);
    expect(cam).toEqual(frameNodes(layout, [], v));
    expect(cam.zoom).toBeGreaterThan(ZOOM.overviewMin);
    expectDiscsInside(
      layout,
      layout.nodes.map((n) => n.id),
      cam,
      v,
    );
  });

  it("cadre la mission sur un téléphone", () => {
    const { layout, missionIds } = scene([goalWith(12)]);
    expect(missionIds.length).toBeGreaterThan(0);
    expect(frameNodes(layout, [], PHONE).zoom).toBeLessThanOrEqual(
      ZOOM.overviewMin,
    );
    const cam = initialCamera(layout, PHONE, missionIds);
    expect(cam).toEqual(frameNodes(layout, missionIds, PHONE));
    expectFramed(layout, missionIds, cam, PHONE);
  });

  it("cadre Jarvis et ses capacités sans mission", () => {
    const { layout } = scene([]);
    const cam = initialCamera(layout, PHONE, []);
    const jarvis = layout.nodes.find((n) => n.level === 0)!;
    const caps = layout.nodes.filter(
      (n) => n.level === 2 && n.parentIds.includes(jarvis.id),
    );
    expect(caps.length).toBeGreaterThan(0);
    expect(cam).toEqual(
      frameNodes(layout, [jarvis.id, ...caps.map((n) => n.id)], PHONE),
    );
  });

  it("ignore une mission absente de la carte", () => {
    const { layout } = scene([]);
    expect(initialCamera(layout, PHONE, ["absent"])).toEqual(
      initialCamera(layout, PHONE, []),
    );
  });
});
