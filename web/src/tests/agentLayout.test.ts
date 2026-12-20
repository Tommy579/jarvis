import { describe, expect, it } from "vitest";
import { computeAgentScene, type AgentScene } from "../lib/agentScene";
import { computeDisplay, type DisplayInput } from "../lib/agentDisplay";
import { RADIUS, findConflicts, labelBox, layoutAgents, type PlacedNode } from "../lib/agentLayout";
import type {
  GoalRecord,
  SubtaskRecord,
  VentureRecord,
  VentureStudioOverview,
} from "../types/generated";
import { baseInput, makeGoal } from "./fixtures/agentScene";
import { makeProject } from "./fixtures/tiktokProjects";

const CHIEF = "__orchestrator__";
const VERIFIER = "__verifier__";
const HEARTBEAT_TEXT = "[ORCHESTRATEUR SAAS HEARTBEAT] Vérifier le service";
const CEO_TEXT = "[VENTURE STUDIO - BRIEF CEO] Lancer le projet";
const [TEMPLATE] = makeGoal().subtasks;

type Deps = Record<string, string[]>;

function goalWithDeps(
  deps: Deps,
  overrides: Partial<GoalRecord> = {},
  status: SubtaskRecord["status"] = "pending"
): GoalRecord {
  const id = overrides.id ?? "goal_a";
  return makeGoal({
    id,
    ...overrides,
    // Même rôle partout : chaque étape affiche son titre, coupé à 24 caractères.
    subtasks: Object.entries(deps).map(([stepId, depends_on]) => ({
      ...TEMPLATE,
      id: stepId,
      goal_id: id,
      title: `Étape au nom vraiment long ${stepId}`,
      depends_on,
      status,
    })),
  });
}

const stepIds = (n: number) => Array.from({ length: n }, (_, i) => `s${i + 1}`);
const SHAPES: Record<string, (n: number) => Deps> = {
  indépendantes: (n) => Object.fromEntries(stepIds(n).map((id) => [id, []])),
  "en chaîne": (n) =>
    Object.fromEntries(stepIds(n).map((id, i) => [id, i === 0 ? [] : [`s${i}`]])),
  "en éventail": (n) => Object.fromEntries(stepIds(n).map((id, i) => [id, i === 0 ? [] : ["s1"]])),
  "en losange": (n) =>
    Object.fromEntries(
      stepIds(n).map((id, i) => [
        id,
        i === 0 ? [] : i === n - 1 && n > 2 ? stepIds(n).slice(1, -1) : ["s1"],
      ])
    ),
};

const goalWith = (
  n: number,
  status: SubtaskRecord["status"] = "pending",
  overrides: Partial<GoalRecord> = {}
) => goalWithDeps(SHAPES.indépendantes(n), overrides, status);

function ventures(n: number, goalIds: string[] = []): VentureStudioOverview {
  return {
    ceo_status: "active",
    ventures: Array.from({ length: n }, (_, i) => ({
      id: `v${i}`,
      name: `Projet au nom vraiment long ${i}`,
      venture_type: "micro_saas",
      status: "building",
      goal_id: goalIds[i] ?? null,
      thesis: "",
      revenue_eur: 0,
      llm_cost_usd: 0,
      allocated_llm_budget_usd: 1,
      visitors: 0,
      paid_orders: 0,
    })) as unknown as VentureRecord[],
    recent_decisions: [],
  } as unknown as VentureStudioOverview;
}

function build(goals: GoalRecord[], overrides: Partial<DisplayInput> = {}) {
  const input: DisplayInput = {
    ...baseInput,
    focusGoal: goals[0] ?? null,
    activeGoals: goals,
    tiktokProjects: [],
    ...overrides,
    sources: {
      models: "ready",
      mcp: "ready",
      heartbeat: "ready",
      trading: "ready",
      tiktok: "ready",
      ventures: "ready",
    },
  };
  const scene = computeAgentScene(input);
  return { scene, display: computeDisplay(scene, input) };
}

function place(goals: GoalRecord[], overrides: Partial<DisplayInput> = {}) {
  const { scene, display } = build(goals, overrides);
  const layout = layoutAgents(scene, display);
  const names = Object.fromEntries(Object.entries(display).map(([id, d]) => [id, d.name]));
  expect(layout.nodes.map((n) => n.id).sort()).toEqual(scene.nodes.map((n) => n.id).sort());
  return { scene, layout, names };
}

function positions(goal: GoalRecord) {
  return place([goal]).layout.nodes;
}

const node = (id: string, x: number, y: number, overrides: Partial<PlacedNode> = {}) => ({
  id,
  x,
  y,
  level: 2 as const,
  parentIds: [],
  labelSide: "down" as const,
  ...overrides,
});

function layoutOf(nodes: PlacedNode[], links: Array<[string, string]> = []) {
  return {
    nodes,
    byId: Object.fromEntries(nodes.map((n) => [n.id, n])),
    edges: links.map(([fromId, toId]) => ({ id: `${fromId}->${toId}`, fromId, toId })),
    bounds: { minX: 0, minY: 0, maxX: 0, maxY: 0 },
  };
}

describe("findConflicts", () => {
  const names = { a: "Voix", b: "Vision", c: "Codeur" };

  it("estime la place d'un nom au zoom 0,5", () => {
    const box = labelBox(node("a", 100, 0), "Voix");
    expect(box.right - box.left).toBeCloseTo((4 * 7.4 + 8) / 0.5);
    expect(box.bottom - box.top).toBeCloseTo(72);
    expect(box.top).toBeGreaterThan(RADIUS[2]);
    expect(labelBox(node("a", 100, 0, { labelSide: "up" }), "Voix").bottom).toBe(-box.top);
  });

  it("signale les disques, les noms et les liens traversants", () => {
    expect(findConflicts(layoutOf([node("a", 0, 0), node("b", 50, 0)]), names)).not.toEqual([]);
    expect(findConflicts(layoutOf([node("a", 0, 0), node("b", 70, 0)]), names)).toHaveLength(1);
    expect(findConflicts(layoutOf([node("a", 0, 0), node("b", 0, 100)]), names)).not.toEqual([]);
    const far = [node("a", 0, 0), node("b", 600, 0)];
    const link: Array<[string, string]> = [["a", "b"]];
    expect(findConflicts(layoutOf([...far, node("c", 300, 35)], link), names)).toHaveLength(1);
    expect(findConflicts(layoutOf([...far, node("c", 300, 37)], link), names)).toEqual([]);
  });
});

describe("layoutAgents", () => {
  it.each([1, 5, 12, 25])("place %i étapes sans conflit", (n) => {
    const { layout, names } = place([goalWith(n)]);
    expect(findConflicts(layout, names)).toEqual([]);
  });

  it.each(Object.keys(SHAPES))("place des étapes %s sans conflit", (shape) => {
    for (const n of [2, 3, 7, 11, 18, 25]) {
      const { layout, names } = place([goalWithDeps(SHAPES[shape](n))]);
      expect(findConflicts(layout, names), `${n} étapes`).toEqual([]);
    }
  });

  it("place 3 missions de 12 étapes sans conflit", () => {
    const goals = ["a", "b", "c"].map((id) => goalWith(12, "pending", { id, title: `Mission ${id}` }));
    const { layout, names } = place(goals);
    expect(findConflicts(layout, names)).toEqual([]);
    const chiefs = goals.map((g) => layout.byId[`${g.id}::${CHIEF}`]);
    expect(new Set(chiefs.map((c) => c.x)).size).toBe(1);
    expect(chiefs[0].y).toBeLessThan(chiefs[1].y);
    expect(chiefs[1].y).toBeLessThan(chiefs[2].y);
  });

  it("place 10 projets business sans conflit", () => {
    for (const goals of [[], [goalWith(25)]]) {
      const { layout, names } = place(goals, { ventureOverview: ventures(10) });
      expect(findConflicts(layout, names)).toEqual([]);
    }
  });

  it("place la carte sans mission, ou avec une mission sans plan, sans conflit", () => {
    for (const goals of [[], [makeGoal({ subtasks: [] })]]) {
      const { layout, names } = place(goals);
      expect(findConflicts(layout, names)).toEqual([]);
    }
  });

  it("sépare les missions business, Heartbeat et générales", () => {
    const general = goalWith(12, "pending", { id: "gen" });
    const business = goalWith(12, "pending", { id: "biz", goal: CEO_TEXT });
    const heartbeat = goalWith(12, "pending", { id: "hb", goal: HEARTBEAT_TEXT });
    const all = place([general, business, heartbeat], { ventureOverview: ventures(3) });
    expect(findConflicts(all.layout, all.names)).toEqual([]);
    const bizChief = all.layout.byId[`biz::${CHIEF}`];
    expect(bizChief.parentIds).toEqual(["orchestrator:ceo"]);
    expect(bizChief.y).toBeLessThan(all.layout.byId[`gen::${CHIEF}`].y);
    expect(all.layout.byId[`hb::${CHIEF}`].y).toBeGreaterThan(all.layout.byId[`gen::${CHIEF}`].y);

    for (const goal of [business, heartbeat]) {
      const alone = place([goal]);
      expect(findConflicts(alone.layout, alone.names)).toEqual([]);
    }
  });

  it("fait partir les missions Heartbeat de Heartbeat", () => {
    const heartbeat = goalWith(12, "pending", { id: "hb", goal: HEARTBEAT_TEXT });
    const others = [
      goalWith(12, "pending", { id: "gen" }),
      goalWith(12, "pending", { id: "biz", goal: CEO_TEXT }),
    ];
    for (const goals of [[heartbeat], [...others, heartbeat]]) {
      const { layout, names } = place(goals);
      expect(layout.byId[`hb::${CHIEF}`].parentIds).toEqual(["orchestrator:heartbeat"]);
      expect(layout.byId["orchestrator:heartbeat"].parentIds).toEqual(["__main_agent__"]);
      expect(layout.byId["subrole:heartbeat_ops"]).toBeDefined();
      expect(findConflicts(layout, names)).toEqual([]);
    }
  });

  it.each([
    ["business", CEO_TEXT, "orchestrator:ceo"],
    ["Heartbeat", HEARTBEAT_TEXT, "orchestrator:heartbeat"],
  ])("garde une mission %s seule près de son responsable", (_label, goal, headId) => {
    for (const n of [1, 12]) {
      const { layout, names } = place([goalWith(n, "pending", { id: "seule", goal })]);
      const head = layout.byId[headId];
      const chief = layout.byId[`seule::${CHIEF}`];
      expect(Math.hypot(chief.x - head.x, chief.y - head.y), `${n} étapes`).toBeLessThan(560);
      expect(layout.byId[CHIEF]).toMatchObject({ x: 430, y: 0 });
      expect(findConflicts(layout, names)).toEqual([]);
    }
  });

  it.each([
    ["business", CEO_TEXT],
    ["Heartbeat", HEARTBEAT_TEXT],
  ])("centre 3 missions %s de 12 étapes sur Jarvis", (_label, goal) => {
    const goals = ["a", "b", "c"].map((id) => goalWith(12, "pending", { id, goal }));
    const { layout, names } = place(goals);
    expect(findConflicts(layout, names)).toEqual([]);
    const { minY, maxY } = layout.bounds;
    expect(Math.abs(minY + maxY)).toBeLessThan(200);
    expect(maxY - minY).toBeLessThan(4700);
  });

  it("garde les positions quand seuls les statuts changent", () => {
    expect(positions(goalWith(12, "pending"))).toEqual(positions(goalWith(12, "running")));
    expect(positions(goalWith(12, "pending"))).toEqual(
      positions(goalWith(12, "completed", { status: "verifying", progress_pct: 90 }))
    );
  });

  it("ne dépend ni de l'ordre de display ni de celui des missions", () => {
    const goals = ["a", "b"].map((id) => goalWith(7, "pending", { id }));
    const { scene, display } = build(goals);
    const reversed = Object.fromEntries(Object.entries(display).reverse());
    const reference = layoutAgents(scene, display);
    expect(layoutAgents(scene, reversed)).toEqual(reference);
    expect(place([...goals].reverse()).layout.byId).toEqual(reference.byId);
  });

  it("met Jarvis à l'origine et la mission de gauche à droite", () => {
    const { layout, scene } = place([
      goalWithDeps({ s1: [], s2: [], s3: ["s1", "s2"], s4: ["s3"], s5: ["s3"] }),
    ]);
    const { byId } = layout;
    expect(byId.__main_agent__).toMatchObject({ x: 0, y: 0, level: 0 });
    expect(byId[CHIEF]).toMatchObject({ x: 430, y: 0, level: 1 });
    const waves = [0, 1, 2].map((wave) =>
      scene.nodes.filter((n) => n.subtaskId && n.waveIndex === wave).map((n) => byId[n.id].x)
    );
    expect(byId[CHIEF].x).toBeLessThan(Math.min(...waves[0]));
    expect(Math.max(...waves[0])).toBeLessThan(Math.min(...waves[1]));
    expect(Math.max(...waves[1])).toBeLessThan(Math.min(...waves[2]));
    expect(byId[VERIFIER].x).toBeGreaterThan(Math.max(...waves[2]));
  });

  it("limite une colonne à 5 étapes", () => {
    const { layout } = place([goalWith(12)]);
    const columns = new Map<number, number>();
    for (const id of stepIds(12)) {
      const { x } = layout.byId[id];
      columns.set(x, (columns.get(x) ?? 0) + 1);
    }
    expect([...columns.values()]).toEqual([5, 5, 2]);
  });

  it("place la vérification au bout de la branche Mission sans mission", () => {
    const { byId } = place([]).layout;
    const standby = ["research", "browser", "coder", "writer", "cli_agent"].map(
      (role) => `subrole:${role}`
    );
    expect(byId["agent:hocs"].x).toBeGreaterThan(Math.max(...standby.map((id) => byId[id].x)));
    expect([...byId["agent:hocs"].parentIds].sort()).toEqual([...standby].sort());
  });

  it("reprend les positions de la maquette autour de Jarvis", () => {
    const { byId } = place([]).layout;
    const expected: Record<string, [number, number]> = {
      "agent:memory": [-143, 350],
      "agent:voice": [178, 340],
      "agent:tiktok": [-106, 400],
      "orchestrator:ceo": [-57, 400],
      "orchestrator:trading": [98, 400],
    };
    for (const [id, [angle, radius]] of Object.entries(expected)) {
      const rad = (angle * Math.PI) / 180;
      expect(byId[id].x).toBeCloseTo(Math.cos(rad) * radius * 1.12, 0);
      expect(byId[id].y).toBeCloseTo(Math.sin(rad) * radius * 0.9, 0);
    }
  });

  it.each([1, 2, 5])("place %i projets TikTok sans recouvrement", (count) => {
    const tiktokProjects = Array.from({ length: count }, (_, i) =>
      makeProject({ id: `p${i}`, name: `Projet vidéo ${i}` })
    );
    for (const goals of [[], [goalWith(5)]]) {
      const { layout, names } = place(goals, { tiktokProjects });
      expect(findConflicts(layout, names)).toEqual([]);
    }
  });

  it("retire les liens redondants", () => {
    const { layout } = place([goalWithDeps({ a: [], b: ["a"], c: ["a", "b"] })]);
    expect(layout.byId.c.parentIds).toEqual(["b"]);
    expect(layout.edges.map((e) => e.id)).not.toContain("a->c");
  });

  it.each([
    ["absente", ["nope"]],
    ["en boucle", ["s2"]],
  ])("supporte une dépendance %s", (_label, deps) => {
    const { layout } = place([goalWithDeps({ s1: deps, s2: ["s1"] })]);
    expect(layout.byId.s1).toBeDefined();
    expect(layout.edges.every((e) => layout.byId[e.fromId] && layout.byId[e.toId])).toBe(true);
  });

  it("accepte des agents absents de display et des parents absents de la scène", () => {
    const { scene } = build([goalWith(5)]);
    const broken: AgentScene = {
      ...scene,
      // Le responsable business disparaît, mais pas son sous-agent.
      nodes: scene.nodes
        .filter((n) => n.id !== "orchestrator:ceo")
        .map((n) => (n.id === "s2" ? { ...n, parentIds: ["fantome"] } : n)),
    };
    const layout = layoutAgents(broken, {});
    expect(layout.nodes).toHaveLength(broken.nodes.length);
    expect(layout.nodes.every((n) => Number.isFinite(n.x) && Number.isFinite(n.y))).toBe(true);
    expect(layout.byId.s2.parentIds).not.toContain("fantome");
    expect(layout.byId["subrole:ceo_portfolio"]).toBeDefined();
    expect(layout.edges.every((e) => layout.byId[e.fromId] && layout.byId[e.toId])).toBe(true);
  });

  it("place 3 missions de 25 étapes sans conflit en moins de 50 ms", () => {
    const { scene, display } = build(
      ["a", "b", "c"].map((id) => goalWith(25, "pending", { id, title: `Mission ${id}` }))
    );
    const names = Object.fromEntries(Object.entries(display).map(([id, d]) => [id, d.name]));
    expect(findConflicts(layoutAgents(scene, display), names)).toEqual([]);
    // Après un premier appel, le meilleur de plusieurs essais ignore les pauses de la machine.
    const times = Array.from({ length: 5 }, () => {
      const start = performance.now();
      layoutAgents(scene, display);
      return performance.now() - start;
    });
    expect(Math.min(...times)).toBeLessThan(50);
  });
});
