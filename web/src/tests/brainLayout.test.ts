import { describe, expect, it } from "vitest";
import {
  brainDistance,
  buildBrainHierarchy,
  fractalRevealFactor,
  layoutBrainGraph,
  layoutBrainGraphWithHierarchy,
  nodeRadius,
  sampleBrainShell,
  type Vec3,
} from "../lib/brainLayout";
import type { MemoryGraph } from "../types/generated";

function graph(): MemoryGraph {
  const node = (id: string, type: string, importance = 0.5) => ({
    id,
    name: id,
    type,
    importance,
    mention_count: 1,
    fact_count: 2,
  });
  return {
    generated_at: "2026-12-16T00:00:00Z",
    nodes: [
      node("tom", "soi", 1),
      node("jarvis", "projet"),
      node("heartbeat", "projet"),
      node("traderbot", "projet"),
      node("cle", "personne"),
      node("maman", "personne"),
      node("python", "outil"),
      node("astro", "outil"),
      node("docker", "outil"),
      node("paris", "lieu"),
      node("lyon", "lieu"),
      node("divers", "sujet"),
    ],
    edges: [
      { source: "tom", target: "jarvis", relation: "travaille_sur", weight: 1 },
      { source: "tom", target: "heartbeat", relation: "travaille_sur", weight: 1 },
      { source: "jarvis", target: "python", relation: "utilise", weight: 1 },
      { source: "heartbeat", target: "astro", relation: "utilise", weight: 1 },
      { source: "heartbeat", target: "docker", relation: "utilise", weight: 1 },
      { source: "tom", target: "cle", relation: "en_couple_avec", weight: 1 },
    ],
  };
}

const dist = (a: Vec3, b: Vec3) => Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);

describe("brainLayout", () => {
  it("place chaque fiche à l'intérieur du cerveau", () => {
    const pos = layoutBrainGraph(graph());
    expect(pos.size).toBe(12);
    for (const p of pos.values()) {
      expect(brainDistance(p)).toBeLessThanOrEqual(1.0001);
    }
  });

  it("donne toujours le même résultat pour les mêmes données", () => {
    const a = layoutBrainGraph(graph());
    const b = layoutBrainGraph(graph());
    for (const [id, p] of a) expect(b.get(id)).toEqual(p);
  });

  it("met Tom au cœur, les projets à l'avant et les lieux à l'arrière", () => {
    const pos = layoutBrainGraph(graph());
    const tom = pos.get("tom")!;
    expect(Math.hypot(...tom)).toBeLessThan(0.2);
    const meanZ = (ids: string[]) => ids.reduce((s, id) => s + pos.get(id)![2], 0) / ids.length;
    expect(meanZ(["jarvis", "heartbeat", "traderbot"])).toBeGreaterThan(0.2);
    expect(meanZ(["paris", "lyon"])).toBeLessThan(-0.2);
  });

  it("rapproche les fiches reliées", () => {
    const g = graph();
    const pos = layoutBrainGraph(g);
    const linked = new Set(g.edges.map((e) => [e.source, e.target].sort().join("|")));
    const ids = g.nodes.map((n) => n.id).filter((id) => id !== "tom");
    let linkedSum = 0;
    let linkedN = 0;
    let otherSum = 0;
    let otherN = 0;
    for (let i = 0; i < ids.length; i++) {
      for (let j = i + 1; j < ids.length; j++) {
        const d = dist(pos.get(ids[i])!, pos.get(ids[j])!);
        if (linked.has([ids[i], ids[j]].sort().join("|"))) {
          linkedSum += d;
          linkedN++;
        } else {
          otherSum += d;
          otherN++;
        }
      }
    }
    expect(linkedSum / linkedN).toBeLessThan(otherSum / otherN);
  });

  it("ignore les liens vers des fiches absentes", () => {
    const g = graph();
    g.edges.push({ source: "tom", target: "fantome", relation: "x", weight: 1 });
    expect(() => layoutBrainGraph(g)).not.toThrow();
  });

  it("dessine l'écorce sur la surface du cerveau", () => {
    const shell = sampleBrainShell(600);
    expect(shell.length).toBe(600 * 3);
    for (let i = 0; i < shell.length; i += 3) {
      const d = brainDistance([shell[i], shell[i + 1], shell[i + 2]]);
      expect(d).toBeGreaterThan(0.85);
      expect(d).toBeLessThan(1.12);
    }
  });

  it("grossit les fiches importantes, et Tom plus que tout le monde", () => {
    const small = nodeRadius({ type: "sujet", importance: 0.2, fact_count: 0, mention_count: 0 });
    const big = nodeRadius({ type: "projet", importance: 0.9, fact_count: 6, mention_count: 40 });
    const self = nodeRadius({ type: "soi", importance: 1, fact_count: 16, mention_count: 0 });
    expect(big).toBeGreaterThan(small);
    expect(self).toBeGreaterThanOrEqual(big);
  });

  it("forme une scissure interhémisphérique et un cervelet distinct", () => {
    // Sur le dessus du cortex, x=0 est creusé par la scissure par rapport aux deux hémisphères.
    expect(brainDistance([0, 0.72, 0.1])).toBeGreaterThan(brainDistance([0.32, 0.72, 0.1]));
    // Le cervelet bilobé est bien à l'intérieur sous le lobe occipital.
    expect(brainDistance([0.24, -0.4, -0.58])).toBeLessThan(1);
    expect(brainDistance([-0.24, -0.4, -0.58])).toBeLessThan(1);
  });

  it("réduit la taille des points et diminue le rayon avec la profondeur fractale", () => {
    const sample = { type: "projet", importance: 0.9, fact_count: 6, mention_count: 40 };
    const self = nodeRadius({ type: "soi", importance: 1, fact_count: 16, mention_count: 0 });
    const d0 = nodeRadius(sample, 0);
    const d1 = nodeRadius(sample, 1);
    const d2 = nodeRadius(sample, 2);
    expect(self).toBeLessThanOrEqual(0.05);
    expect(d0).toBeLessThanOrEqual(0.04);
    expect(d2).toBeLessThan(d1);
    expect(d1).toBeLessThan(d0);
  });

  it("rattache les feuilles reliées en sous-nœuds sous leur parent principal", () => {
    const hierarchy = buildBrainHierarchy(graph());
    expect(hierarchy.get("tom")?.depth).toBe(0);
    expect(hierarchy.get("jarvis")?.depth).toBe(0);
    expect(hierarchy.get("heartbeat")?.depth).toBe(0);
    expect(hierarchy.get("python")).toMatchObject({
      depth: 1,
      parentId: "jarvis",
      linkedToParent: true,
    });
    expect(hierarchy.get("astro")).toMatchObject({
      depth: 1,
      parentId: "heartbeat",
      linkedToParent: true,
    });
    expect(hierarchy.get("docker")).toMatchObject({
      depth: 1,
      parentId: "heartbeat",
      linkedToParent: true,
    });
  });

  it("regroupe une zone dense de fiches isolées en grappes fractales dans le cerveau", () => {
    const isolatedNodes = Array.from({ length: 25 }, (_, i) => ({
      id: `p_${String(i).padStart(2, "0")}`,
      name: `Personne ${i}`,
      type: "personne",
      importance: i === 0 ? 0.8 : 0.5,
      mention_count: 1,
      fact_count: i === 0 ? 2 : 0,
    }));
    const denseGraph: MemoryGraph = {
      generated_at: "2026-12-16T00:00:00Z",
      nodes: isolatedNodes,
      edges: [],
    };
    const result = layoutBrainGraphWithHierarchy(denseGraph);
    const heads = [...result.hierarchy.values()].filter((m) => m.depth === 0);
    const children = [...result.hierarchy.values()].filter((m) => m.depth === 1);
    expect(heads.length).toBeGreaterThanOrEqual(4);
    expect(heads.length).toBeLessThanOrEqual(12);
    expect(children.length).toBe(25 - heads.length);
    for (const child of children) {
      expect(child.linkedToParent).toBe(false);
      expect(child.parentId).toBeTruthy();
      const cPos = result.positions.get(child.id)!;
      const pPos = result.positions.get(child.parentId!)!;
      expect(brainDistance(cPos)).toBeLessThanOrEqual(1.0001);
      expect(dist(cPos, pPos)).toBeLessThan(0.28);
    }
  });

  it("génère au plus 8 micro-spores de faits par entité, proches du parent et dans le cerveau", () => {
    const g: MemoryGraph = {
      generated_at: "2026-12-16T00:00:00Z",
      nodes: [
        { id: "hub", name: "Hub", type: "projet", importance: 0.9, mention_count: 5, fact_count: 12 },
      ],
      edges: [],
    };
    const result = layoutBrainGraphWithHierarchy(g);
    expect(result.spores.length).toBe(8);
    const hubPos = result.positions.get("hub")!;
    for (const spore of result.spores) {
      expect(spore.parentId).toBe("hub");
      expect(brainDistance(spore.position)).toBeLessThanOrEqual(1.0001);
      expect(dist(spore.position, hubPos)).toBeLessThan(0.12);
    }
  });

  it("déploie progressivement les sous-nœuds selon la distance de zoom", () => {
    expect(fractalRevealFactor(0, 5.5)).toBe(1);
    expect(fractalRevealFactor(0, 1.2)).toBe(1);
    expect(fractalRevealFactor(1, 3.6)).toBe(0);
    expect(fractalRevealFactor(2, 3.6)).toBe(0);
    expect(fractalRevealFactor(1, 1.2)).toBe(1);
    expect(fractalRevealFactor(2, 1.2)).toBe(1);
    expect(fractalRevealFactor(1, 2.2)).toBeGreaterThan(fractalRevealFactor(2, 2.2));
  });
});
