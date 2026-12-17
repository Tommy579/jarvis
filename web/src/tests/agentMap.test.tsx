import { StrictMode, createRef } from "react";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AgentMap, type AgentMapHandle, type AgentMapProps } from "../components/agent-map/AgentMap";
import { FamilyBar } from "../components/agent-map/FamilyBar";
import type { AgentFamily, NodeDisplay } from "../lib/agentDisplay";
import type { AgentLayout, PlacedNode } from "../lib/agentLayout";

// ---------------------------------------------------------------------------
// Environnement : jsdom n'a ni canvas, ni PointerEvent, ni taille d'élément.
// ---------------------------------------------------------------------------

const WIDTH = 1200;
const HEIGHT = 800;

class FakePointerEvent extends MouseEvent {
  pointerId: number;
  pointerType: string;
  constructor(type: string, init: PointerEventInit = {}) {
    super(type, init);
    this.pointerId = init.pointerId ?? 1;
    this.pointerType = init.pointerType ?? "mouse";
  }
}

class FakeResizeObserver {
  static live = new Set<FakeResizeObserver>();
  constructor(private callback: () => void) {}
  observe() {
    FakeResizeObserver.live.add(this);
  }
  disconnect() {
    FakeResizeObserver.live.delete(this);
  }
  unobserve() {}
  static fire() {
    act(() => FakeResizeObserver.live.forEach((o) => o.callback()));
  }
}

let frames = new Map<number, FrameRequestCallback>();
let nextFrame = 1;
let now = 0;

/** Avance d'une image de 16 ms ; renvoie le nombre de rappels exécutés. */
function tick(count = 1): void {
  for (let i = 0; i < count; i++) {
    now += 16;
    const due = [...frames.values()];
    frames = new Map();
    act(() => due.forEach((cb) => cb(now)));
  }
}

/** Fait tourner la boucle jusqu'au repos, 8 s au plus. */
function settle(): void {
  for (let i = 0; i < 500 && frames.size > 0; i++) tick();
}

beforeEach(() => {
  frames = new Map();
  nextFrame = 1;
  now = 1000;
  vi.stubGlobal("requestAnimationFrame", (cb: FrameRequestCallback) => {
    const id = nextFrame++;
    frames.set(id, cb);
    return id;
  });
  vi.stubGlobal("cancelAnimationFrame", (id: number) => {
    frames.delete(id);
  });
  vi.stubGlobal("PointerEvent", FakePointerEvent);
  FakeResizeObserver.live.clear();
  vi.stubGlobal("ResizeObserver", FakeResizeObserver);
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(null);
  vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockImplementation(function (this: HTMLElement) {
    return this.dataset.testid === "agent-map" ? WIDTH : 0;
  });
  vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockImplementation(function (this: HTMLElement) {
    return this.dataset.testid === "agent-map" ? HEIGHT : 0;
  });
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
    const w = this.dataset.testid === "agent-map" ? WIDTH : 0;
    const h = this.dataset.testid === "agent-map" ? HEIGHT : 0;
    return { x: 0, y: 0, left: 0, top: 0, right: w, bottom: h, width: w, height: h, toJSON: () => ({}) };
  });
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

// ---------------------------------------------------------------------------
// Données
// ---------------------------------------------------------------------------

const JARVIS = "__main_agent__";

function placed(id: string, level: 0 | 1 | 2, x: number, y: number, parentIds: string[] = []): PlacedNode {
  return { id, level, x, y, parentIds, labelSide: "down" };
}

function makeLayout(nodes: PlacedNode[]): AgentLayout {
  const byId = Object.fromEntries(nodes.map((n) => [n.id, n]));
  const edges = nodes.flatMap((n) =>
    n.parentIds.map((p) => ({ id: `${p}->${n.id}`, fromId: p, toId: n.id }))
  );
  const xs = nodes.map((n) => n.x);
  const ys = nodes.map((n) => n.y);
  return {
    nodes,
    byId,
    edges,
    bounds: { minX: Math.min(...xs), minY: Math.min(...ys), maxX: Math.max(...xs), maxY: Math.max(...ys) },
  };
}

const NODES = [
  placed(JARVIS, 0, 0, 0),
  placed("agent:memory", 2, -380, -200, [JARVIS]),
  placed("agent:voice", 2, -400, 120, [JARVIS]),
  placed("__orchestrator__", 1, 430, 0, [JARVIS]),
  placed("s1", 2, 700, -150, ["__orchestrator__"]),
  placed("s2", 2, 700, 150, ["__orchestrator__"]),
];
const LAYOUT = makeLayout(NODES);

function show(
  name: string,
  family: AgentFamily,
  level: 0 | 1 | 2,
  state: NodeDisplay["state"] = "ready",
  stateText = "Prêt",
  progress?: number
): NodeDisplay {
  return {
    name,
    fullName: name,
    role: "",
    family,
    level,
    state,
    stateText,
    link: state === "run" ? "active" : state === "done" ? "done" : "plain",
    ...(progress !== undefined ? { progress } : {}),
  };
}

const DISPLAY: Record<string, NodeDisplay> = {
  [JARVIS]: show("Jarvis", "jarvis", 0),
  "agent:memory": show("Mémoire", "cap", 2),
  "agent:voice": show("Voix", "cap", 2),
  __orchestrator__: show("Chef de mission", "mission", 1),
  s1: show("Recherche", "mission", 2, "wait", "À venir"),
  s2: show("Codeur", "mission", 2, "wait", "À venir"),
};

const ICONS = {
  [JARVIS]: "chat",
  "agent:memory": "memory",
  "agent:voice": "waveform",
  __orchestrator__: "workflow",
  s1: "search",
  s2: "code",
} as const;

const NO_INSETS = { top: 0, right: 0, bottom: 0, left: 0 };

function props(overrides: Partial<AgentMapProps> = {}): AgentMapProps {
  return {
    layout: LAYOUT,
    display: DISPLAY,
    icons: { ...ICONS },
    selectedId: null,
    onSelect: vi.fn(),
    missionIds: [],
    insets: NO_INSETS,
    live: true,
    ariaLabel: "Carte des agents",
    ...overrides,
  };
}

function setup(overrides: Partial<AgentMapProps> = {}, strict = false) {
  const ref = createRef<AgentMapHandle>();
  let current = props(overrides);
  const ui = (p: AgentMapProps) =>
    strict ? (
      <StrictMode>
        <AgentMap ref={ref} {...p} />
      </StrictMode>
    ) : (
      <AgentMap ref={ref} {...p} />
    );
  const result = render(ui(current));
  const rerender = (next: Partial<AgentMapProps>) => {
    current = { ...current, ...next };
    result.rerender(ui(current));
  };
  return { ref, rerender, onSelect: current.onSelect as ReturnType<typeof vi.fn>, map: screen.getByTestId("agent-map") };
}

const node = (id: string) => screen.getByTestId(`dag-node-${id}`);

/** Position à l'écran d'un agent, lue dans son style. */
function screenPos(id: string): [number, number] {
  const match = /translate\(([-\d.]+)px,\s*([-\d.]+)px\)/.exec(node(id).style.transform);
  if (!match) throw new Error(`pas de position pour ${id} : « ${node(id).style.transform} »`);
  return [Number(match[1]), Number(match[2])];
}

function pointer(target: Element, type: string, x: number, y: number, extra: PointerEventInit = {}) {
  const init = { clientX: x, clientY: y, button: 0, buttons: 1, pointerId: 1, pointerType: "mouse", bubbles: true, ...extra };
  if (type === "down") fireEvent.pointerDown(target, init);
  else if (type === "move") fireEvent.pointerMove(target, init);
  else fireEvent.pointerUp(target, { ...init, buttons: 0 });
}

/** Glisse de (x, y) de `dx` px, en plusieurs pas, puis relâche. */
function drag(target: Element, map: Element, x: number, y: number, dx: number, dy = 0, steps = 4) {
  pointer(target, "down", x, y);
  for (let i = 1; i <= steps; i++) pointer(map, "move", x + (dx * i) / steps, y + (dy * i) / steps);
  pointer(map, "up", x + dx, y + dy);
}

// ---------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------

describe("AgentMap : agents", () => {
  it("rend chaque agent comme un bouton nommé par son nom et son statut", () => {
    setup();
    const memory = screen.getByRole("button", { name: "Mémoire, Prêt" });
    expect(memory).toBe(node("agent:memory"));
    expect(screen.getByRole("button", { name: "Recherche, À venir" })).toBe(node("s1"));
    expect(screen.getByTestId("agent-map")).toBeTruthy();
  });

  it("place les agents dès le premier rendu, sans attendre une image", () => {
    setup();
    const [jx, jy] = screenPos(JARVIS);
    const [cx] = screenPos("__orchestrator__");
    expect(Number.isFinite(jx) && Number.isFinite(jy)).toBe(true);
    expect(cx).toBeGreaterThan(jx);
  });

  it("n'utilise pas le canvas quand il est indisponible", () => {
    expect(() => setup()).not.toThrow();
    settle();
  });
});

describe("AgentMap : sélection", () => {
  it("un clic appelle onSelect(id), un second clic onSelect(null)", () => {
    const { onSelect, rerender } = setup();
    fireEvent.click(node("agent:memory"));
    expect(onSelect).toHaveBeenLastCalledWith("agent:memory");
    rerender({ selectedId: "agent:memory" });
    expect(node("agent:memory").getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(node("agent:memory"));
    expect(onSelect).toHaveBeenLastCalledWith(null);
  });

  it("un clic au pointeur passe par pointerdown/pointerup sans double appel", () => {
    const { onSelect, map } = setup();
    const target = node("agent:voice");
    pointer(target, "down", 300, 400);
    pointer(map, "up", 300, 400);
    fireEvent.click(target, { detail: 1 });
    expect(onSelect).toHaveBeenCalledTimes(1);
    expect(onSelect).toHaveBeenCalledWith("agent:voice");
  });

  it("le fond et Échap ferment la sélection", () => {
    const { onSelect, map } = setup({ selectedId: "agent:memory" });
    pointer(map, "down", 10, 10);
    pointer(map, "up", 10, 10);
    expect(onSelect).toHaveBeenLastCalledWith(null);
    onSelect.mockClear();
    fireEvent.keyDown(node("agent:voice"), { key: "Escape" });
    expect(onSelect).toHaveBeenCalledWith(null);
  });

  it("glisser un agent de plus de 5 px ne le sélectionne pas ; 4 px, si", () => {
    const { onSelect, map } = setup();
    drag(node("s1"), map, 500, 300, 6, 0);
    expect(onSelect).not.toHaveBeenCalled();
    drag(node("s1"), map, 500, 300, 4, 0, 1);
    expect(onSelect).toHaveBeenCalledWith("s1");
  });

  it("sélectionner un agent centre la caméra sur lui", () => {
    setup();
    fireEvent.click(node("s2"));
    settle();
    const [x, y] = screenPos("s2");
    expect(x).toBeCloseTo(WIDTH / 2, 0);
    expect(y).toBeCloseTo(HEIGHT / 2, 0);
  });

  it("une sélection venue de la page ne déplace pas la caméra", () => {
    const { rerender } = setup();
    settle();
    const before = screenPos("s2");
    rerender({ selectedId: "s2" });
    settle();
    expect(screenPos("s2")).toEqual(before);
  });
});

describe("AgentMap : caméra et gestes", () => {
  it("glisser le fond déplace la carte", () => {
    const { map } = setup();
    settle();
    const [x0, y0] = screenPos(JARVIS);
    drag(map, map, 600, 400, 120, 40);
    settle();
    const [x1, y1] = screenPos(JARVIS);
    expect(x1 - x0).toBeGreaterThan(110);
    expect(y1 - y0).toBeGreaterThan(30);
  });

  it("la molette zoome sans Ctrl et avec Ctrl, vers le pointeur", () => {
    const { map } = setup();
    settle();
    const gap = () => screenPos("__orchestrator__")[0] - screenPos(JARVIS)[0];
    const start = gap();
    fireEvent.wheel(map, { deltaY: -100, clientX: 600, clientY: 400 });
    settle();
    const afterWheel = gap();
    expect(afterWheel).toBeGreaterThan(start * 1.1);
    fireEvent.wheel(map, { deltaY: -100, clientX: 600, clientY: 400, ctrlKey: true });
    settle();
    expect(gap()).toBeGreaterThan(afterWheel * 1.1);
  });

  it("garde fixe le point sous le pointeur pendant le zoom", () => {
    const { map } = setup();
    settle();
    const [jx, jy] = screenPos(JARVIS);
    fireEvent.wheel(map, { deltaY: 100, clientX: jx, clientY: jy });
    settle();
    const [kx, ky] = screenPos(JARVIS);
    expect(kx).toBeCloseTo(jx, 0);
    expect(ky).toBeCloseTo(jy, 0);
  });

  it("les boutons de zoom ont un nom et agissent", () => {
    setup();
    settle();
    const gap = () => screenPos("__orchestrator__")[0] - screenPos(JARVIS)[0];
    const start = gap();
    fireEvent.click(screen.getByRole("button", { name: "Zoomer" }));
    settle();
    expect(gap()).toBeGreaterThan(start);
    fireEvent.click(screen.getByRole("button", { name: "Dézoomer" }));
    fireEvent.click(screen.getByRole("button", { name: "Dézoomer" }));
    settle();
    expect(gap()).toBeLessThan(start);
    fireEvent.click(screen.getByRole("button", { name: "Tout voir" }));
    settle();
    expect(gap()).toBeCloseTo(start, 0);
  });

  it("place les boutons de zoom hors des marges", () => {
    setup({ insets: { top: 100, right: 300, bottom: 120, left: 0 } });
    const group = screen.getByRole("group", { name: "Zoom" });
    expect(group.style.getPropertyValue("--amap-inset-right")).toBe("300px");
    expect(group.style.getPropertyValue("--amap-inset-bottom")).toBe("120px");
  });

  it("+, - et 0 zooment, dézooment et cadrent tout", () => {
    setup();
    settle();
    const gap = () => screenPos("__orchestrator__")[0] - screenPos(JARVIS)[0];
    const start = gap();
    fireEvent.keyDown(node(JARVIS), { key: "+" });
    settle();
    const zoomed = gap();
    expect(zoomed).toBeGreaterThan(start);
    fireEvent.keyDown(node(JARVIS), { key: "-" });
    fireEvent.keyDown(node(JARVIS), { key: "-" });
    settle();
    expect(gap()).toBeLessThan(zoomed);
    fireEvent.keyDown(node(JARVIS), { key: "0" });
    settle();
    expect(gap()).toBeCloseTo(start, 0);
  });

  it("garde le point central au redimensionnement, sans recadrer", () => {
    const { map } = setup();
    settle();
    drag(map, map, 600, 400, 200, 0);
    settle();
    const [x0] = screenPos(JARVIS);
    const gap0 = screenPos("__orchestrator__")[0] - x0;
    vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockImplementation(function (this: HTMLElement) {
      return this.dataset.testid === "agent-map" ? WIDTH + 200 : 0;
    });
    FakeResizeObserver.fire();
    settle();
    const [x1] = screenPos(JARVIS);
    expect(x1 - x0).toBeCloseTo(100, 0);
    expect(screenPos("__orchestrator__")[0] - x1).toBeCloseTo(gap0, 1);
  });
});

describe("AgentMap : clavier", () => {
  it("un seul agent est dans l'ordre de tabulation", () => {
    setup();
    const all = NODES.map((n) => node(n.id));
    expect(all.filter((el) => el.tabIndex === 0)).toHaveLength(1);
    expect(all.filter((el) => el.tabIndex === -1)).toHaveLength(NODES.length - 1);
    expect(node(JARVIS).tabIndex).toBe(0);
  });

  it("flèche droite depuis Jarvis va vers un agent plus à droite", () => {
    setup();
    node(JARVIS).focus();
    fireEvent.keyDown(node(JARVIS), { key: "ArrowRight" });
    const focused = document.activeElement as HTMLElement;
    expect(focused).not.toBe(node(JARVIS));
    const id = focused.dataset.testid!.replace("dag-node-", "");
    expect(LAYOUT.byId[id].x).toBeGreaterThan(0);
    expect(focused.tabIndex).toBe(0);
    expect(node(JARVIS).tabIndex).toBe(-1);
  });

  it("Entrée sélectionne l'agent qui a le focus", () => {
    const { onSelect } = setup();
    fireEvent.click(node("agent:voice"), { detail: 0 });
    expect(onSelect).toHaveBeenCalledWith("agent:voice");
  });
});

describe("AgentMap : données qui changent", () => {
  it("de nouvelles données pendant un glissement ne lâchent pas l'agent et ne bougent pas la caméra", () => {
    const { map, rerender, onSelect } = setup();
    settle();
    const [jx, jy] = screenPos(JARVIS);
    const [sx, sy] = screenPos("s1");
    pointer(node("s1"), "down", sx, sy);
    pointer(map, "move", sx + 30, sy + 30);
    tick(2);
    // Même positions, nouveaux objets, comme au rafraîchissement toutes les 4 s.
    rerender({
      layout: makeLayout(NODES.map((n) => ({ ...n }))),
      display: { ...DISPLAY, s2: show("Codeur", "mission", 2, "run", "Au travail") },
      missionIds: ["__orchestrator__", "s1", "s2"],
    });
    pointer(map, "move", sx + 60, sy + 60);
    tick(3);
    const [hx, hy] = screenPos("s1");
    expect(hx).toBeCloseTo(sx + 60, 0);
    expect(hy).toBeCloseTo(sy + 60, 0);
    pointer(map, "up", sx + 60, sy + 60);
    settle();
    expect(onSelect).not.toHaveBeenCalled();
    expect(screenPos(JARVIS)[0]).toBeCloseTo(jx, 1);
    expect(screenPos(JARVIS)[1]).toBeCloseTo(jy, 1);
    expect(screenPos("s1")[0]).toBeCloseTo(sx, 1);
  });

  it("d'autres statuts ne bougent pas la caméra", () => {
    const { rerender } = setup();
    settle();
    const before = NODES.map((n) => screenPos(n.id));
    rerender({
      display: {
        ...DISPLAY,
        s1: show("Recherche", "mission", 2, "done", "Terminé"),
        s2: show("Codeur", "mission", 2, "run", "Au travail", 40),
      },
      missionIds: ["s1", "s2"],
      insets: { top: 0, right: 0, bottom: 0, left: 0 },
    });
    settle();
    expect(NODES.map((n) => screenPos(n.id))).toEqual(before);
  });

  it("de nouvelles marges ne déplacent pas la carte à l'écran", () => {
    const { rerender } = setup();
    settle();
    const before = screenPos("s2");
    rerender({ insets: { top: 0, right: 360, bottom: 100, left: 0 } });
    settle();
    const after = screenPos("s2");
    expect(after[0]).toBeCloseTo(before[0], 1);
    expect(after[1]).toBeCloseTo(before[1], 1);
  });

  it("focusNode sur un identifiant absent ne lève pas ; frame et fit répondent", () => {
    const { ref } = setup();
    expect(() => act(() => ref.current!.focusNode("absent"))).not.toThrow();
    act(() => ref.current!.focusNode("s2"));
    settle();
    expect(screenPos("s2")[0]).toBeCloseTo(WIDTH / 2, 0);
    act(() => ref.current!.frame(["agent:memory", "agent:voice"]));
    settle();
    const memoryX = screenPos("agent:memory")[0];
    expect(Math.abs(memoryX - WIDTH / 2)).toBeLessThan(WIDTH / 2);
    act(() => ref.current!.fit());
    settle();
    for (const n of NODES) {
      const [x, y] = screenPos(n.id);
      expect(x).toBeGreaterThan(0);
      expect(x).toBeLessThan(WIDTH);
      expect(y).toBeGreaterThan(0);
      expect(y).toBeLessThan(HEIGHT);
    }
  });

  it("un agent retiré pendant qu'on le tient, le survole et le sélectionne ne bloque rien", () => {
    const { map, rerender, onSelect } = setup({ selectedId: "s1" });
    settle();
    const [sx, sy] = screenPos("s1");
    node("s1").focus();
    fireEvent.pointerOver(node("s1"));
    pointer(node("s1"), "down", sx, sy);
    pointer(map, "move", sx + 20, sy);
    const without = NODES.filter((n) => n.id !== "s1");
    const display = { ...DISPLAY };
    delete display.s1;
    expect(() =>
      rerender({ layout: makeLayout(without), display, selectedId: null })
    ).not.toThrow();
    expect(document.activeElement).toBe(map);
    pointer(map, "move", sx + 60, sy);
    pointer(map, "up", sx + 60, sy);
    settle();
    expect(onSelect).not.toHaveBeenCalled();
    expect(frames.size).toBe(0);
    // La carte répond encore.
    fireEvent.click(node("s2"));
    expect(onSelect).toHaveBeenCalledWith("s2");
  });
});

describe("AgentMap : boucle d'animation", () => {
  it("au repos, plus aucune image en attente ; ni après démontage", () => {
    const { unmount } = render(<AgentMap {...props()} />);
    settle();
    expect(frames.size).toBe(0);
    fireEvent.pointerOver(node("s1"));
    expect(frames.size).toBe(1);
    unmount();
    expect(frames.size).toBe(0);
  });

  it("libère tout au démontage, même en StrictMode", () => {
    const add = vi.spyOn(window, "addEventListener");
    const remove = vi.spyOn(window, "removeEventListener");
    const { map } = setup({}, true);
    fireEvent.wheel(map, { deltaY: -100, clientX: 600, clientY: 400 });
    cleanup();
    expect(frames.size).toBe(0);
    expect(FakeResizeObserver.live.size).toBe(0);
    const added = add.mock.calls.map((c) => c[0]);
    const removed = remove.mock.calls.map((c) => c[0]);
    for (const type of new Set(added)) {
      expect(removed.filter((t) => t === type).length).toBeGreaterThanOrEqual(
        added.filter((t) => t === type).length
      );
    }
  });

  it("un lien actif anime la carte en direct, pas quand la connexion est perdue", () => {
    const active = { ...DISPLAY, s1: show("Recherche", "mission", 2, "run", "Au travail") };
    const { rerender } = setup({ display: active, live: true });
    for (let i = 0; i < 200; i++) tick();
    expect(frames.size).toBe(1);
    rerender({ live: false });
    settle();
    expect(frames.size).toBe(0);
  });

  it("live={false} : aucune animation d'activité, même quand un agent démarre", () => {
    const { rerender } = setup({ live: false });
    settle();
    rerender({
      display: { ...DISPLAY, s1: show("Recherche", "mission", 2, "run", "Au travail") },
    });
    settle();
    expect(frames.size).toBe(0);
  });

  it("s'arrête quand l'onglet est caché et reprend ensuite", () => {
    const active = { ...DISPLAY, s1: show("Recherche", "mission", 2, "run", "Au travail") };
    setup({ display: active });
    tick();
    expect(frames.size).toBe(1);
    const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(true);
    act(() => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    expect(frames.size).toBe(0);
    hidden.mockReturnValue(false);
    act(() => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    expect(frames.size).toBe(1);
  });
});

describe("AgentMap : mouvement réduit", () => {
  function reduceMotion() {
    vi.stubGlobal("matchMedia", (query: string) => ({
      matches: query.includes("prefers-reduced-motion"),
      media: query,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    }));
  }

  it("va droit au but : cadrage immédiat, ni glissade ni impulsion", () => {
    reduceMotion();
    const { map } = setup();
    settle();
    fireEvent.click(node("s2"));
    // Sans attendre d'image : la caméra est déjà arrivée.
    expect(screenPos("s2")[0]).toBeCloseTo(WIDTH / 2, 0);
    settle();
    fireEvent.pointerOver(node("s1"));
    tick();
    expect(frames.size).toBe(0);
    const [x0] = screenPos(JARVIS);
    drag(map, map, 600, 400, 120, 0);
    settle();
    // Pas de glissade après le relâché : la carte a bougé du geste, pas plus.
    expect(screenPos(JARVIS)[0] - x0).toBeCloseTo(120, 0);
  });
});

describe("AgentMap : niveaux de zoom", () => {
  it("cache les noms des petits agents de loin, sauf les actifs", () => {
    const active = { ...DISPLAY, s1: show("Recherche", "mission", 2, "run", "Au travail") };
    const { map } = setup({ display: active });
    for (let i = 0; i < 8; i++) fireEvent.wheel(map, { deltaY: 120, clientX: 600, clientY: 400 });
    settle();
    expect(map.dataset.zoom).toBe("far");
    for (let i = 0; i < 16; i++) fireEvent.wheel(map, { deltaY: -120, clientX: 600, clientY: 400 });
    settle();
    expect(map.dataset.zoom).toBe("near");
  });
});

describe("AgentMap : annonces", () => {
  it("trois changements de statut donnent une seule annonce, un pourcentage aucune", () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const { rerender } = setup({
      display: { ...DISPLAY, s2: show("Codeur", "mission", 2, "run", "Au travail", 10) },
    });
    const live = screen.getByTestId("agent-map-announcer");
    const observer = new MutationObserver(() => undefined);
    observer.observe(live, { childList: true, subtree: true, characterData: true });

    rerender({ display: { ...DISPLAY, s2: show("Codeur", "mission", 2, "run", "Au travail", 60) } });
    act(() => {
      vi.advanceTimersByTime(2000);
    });
    expect(live.textContent).toBe("");
    expect(observer.takeRecords()).toHaveLength(0);

    rerender({
      display: {
        ...DISPLAY,
        [JARVIS]: show("Jarvis", "jarvis", 0, "ask", "Attend ta réponse"),
        s1: show("Recherche", "mission", 2, "run", "Au travail"),
        s2: show("Codeur", "mission", 2, "done", "Terminé"),
      },
    });
    act(() => {
      vi.advanceTimersByTime(2000);
    });
    const records = observer.takeRecords();
    observer.disconnect();
    expect(records).toHaveLength(1);
    expect(live.textContent).toContain("Jarvis : Attend ta réponse");
    expect(live.textContent).toContain("Recherche : Au travail");
    expect(live.textContent).toContain("Codeur : Terminé");
    expect(live.textContent).not.toMatch(/%/);
    expect(live.getAttribute("aria-live") ?? live.closest("[aria-live]")?.getAttribute("aria-live")).toBe("polite");
  });
});

describe("FamilyBar", () => {
  it("un bouton par famille présente, un clic appelle onPick", () => {
    const onPick = vi.fn();
    render(<FamilyBar families={["cap", "mission", "trading"]} onPick={onPick} />);
    const group = screen.getByRole("group", { name: "Aller à une famille d'agents" });
    const buttons = group.querySelectorAll("button");
    expect([...buttons].map((b) => b.textContent)).toEqual(["Capacités", "Mission", "Trading"]);
    fireEvent.click(screen.getByRole("button", { name: "Mission" }));
    expect(onPick).toHaveBeenCalledWith("mission");
  });
});
