import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { apiClient } from "../api/client";
import { BrainView } from "../components/memory-brain/BrainView";
import type { MemoryEntityCard, MemoryGraph } from "../types/generated";

const GRAPH: MemoryGraph = {
  generated_at: "2026-12-16T00:00:00Z",
  nodes: [
    { id: "e_tom", name: "Tom", type: "soi", importance: 1, mention_count: 0, fact_count: 16 },
    { id: "e_hb", name: "Heartbeat", type: "projet", importance: 0.8, mention_count: 3, fact_count: 4 },
    { id: "e_sup", name: "Supabase", type: "outil", importance: 0.5, mention_count: 1, fact_count: 1 },
    { id: "e_cle", name: "Cléa", type: "personne", importance: 0.9, mention_count: 2, fact_count: 2 },
  ],
  edges: [
    { source: "e_hb", target: "e_sup", relation: "utilise", weight: 1 },
    { source: "e_tom", target: "e_hb", relation: "travaille_sur", weight: 1 },
  ],
};

const CARDS: Record<string, MemoryEntityCard> = {
  e_hb: {
    id: "e_hb",
    name: "Heartbeat",
    type: "projet",
    aliases: ["Heartbeat Monitoring"],
    summary: "SaaS de monitoring.",
    facts: [{ id: "f1", text: "Heartbeat tourne sur le port 4321", category: "travail", updated_at: "2026-12-16" }],
    links: [
      { relation: "utilise", direction: "out", entity_id: "e_sup", name: "Supabase", type: "outil" },
      { relation: "travaille_sur", direction: "in", entity_id: "e_tom", name: "Tom", type: "soi" },
    ],
  },
  e_sup: {
    id: "e_sup",
    name: "Supabase",
    type: "outil",
    aliases: [],
    summary: "",
    facts: [],
    links: [{ relation: "utilise", direction: "in", entity_id: "e_hb", name: "Heartbeat", type: "projet" }],
  },
};

function renderView() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <BrainView />
    </QueryClientProvider>,
  );
}

afterEach(() => vi.restoreAllMocks());

describe("BrainView (sans WebGL)", () => {
  it("liste les fiches par type et filtre par recherche sans tenir compte des accents", async () => {
    vi.spyOn(apiClient, "getMemoryGraph").mockResolvedValue(GRAPH);
    renderView();
    expect(await screen.findByText(/vue 3D n'est pas disponible/)).toBeTruthy();
    const list = screen.getByRole("complementary", { name: "Liste des fiches" });
    expect(within(list).getByRole("button", { name: "Heartbeat" })).toBeTruthy();
    expect(within(list).getByRole("region", { name: "Projets" })).toBeTruthy();

    fireEvent.change(screen.getByLabelText("Chercher une fiche"), { target: { value: "clea" } });
    expect(within(list).getByRole("button", { name: "Cléa" })).toBeTruthy();
    expect(within(list).queryByRole("button", { name: "Heartbeat" })).toBeNull();
  });

  it("masque un type quand on désactive son filtre", async () => {
    vi.spyOn(apiClient, "getMemoryGraph").mockResolvedValue(GRAPH);
    renderView();
    const chip = await screen.findByRole("button", { name: "Outils" });
    expect(chip.getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(chip);
    expect(chip.getAttribute("aria-pressed")).toBe("false");
    expect(screen.queryByRole("button", { name: "Supabase" })).toBeNull();
  });

  it("ouvre une fiche avec ses faits et ses liens, puis suit un lien", async () => {
    vi.spyOn(apiClient, "getMemoryGraph").mockResolvedValue(GRAPH);
    const getEntity = vi
      .spyOn(apiClient, "getMemoryEntity")
      .mockImplementation(async (id: string) => CARDS[id]);
    renderView();
    fireEvent.click(await screen.findByRole("button", { name: "Heartbeat" }));

    expect(await screen.findByRole("heading", { name: "Heartbeat" })).toBeTruthy();
    expect(screen.getByText("Heartbeat tourne sur le port 4321")).toBeTruthy();
    expect(screen.getByText(/aussi appelé Heartbeat Monitoring/)).toBeTruthy();
    expect(screen.getByText("travaille sur cette fiche")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Supabase" }));
    expect(await screen.findByRole("heading", { name: "Supabase" })).toBeTruthy();
    expect(screen.getByText("Aucun fait sur cette fiche pour l'instant.")).toBeTruthy();
    expect(getEntity).toHaveBeenCalledWith("e_sup");

    fireEvent.click(screen.getByRole("button", { name: /Toutes les fiches/ }));
    expect(await screen.findByRole("complementary", { name: "Liste des fiches" })).toBeTruthy();
  });

  it("invite à parler à Jarvis quand le cerveau est vide", async () => {
    vi.spyOn(apiClient, "getMemoryGraph").mockResolvedValue({ ...GRAPH, nodes: [], edges: [] });
    renderView();
    expect(await screen.findByText("Le cerveau est encore vide")).toBeTruthy();
  });
});
