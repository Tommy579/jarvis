import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { apiClient, type UsageSummaryResponse } from "../api/client";
import { UsagePage } from "../pages/UsagePage";

const SAMPLE_SUMMARY: UsageSummaryResponse = {
  period: "week",
  start_date: "2026-11-27",
  end_date: "2026-12-03",
  active_provider: "all",
  summary_cards: {
    tokens_7d: 120_000_000,
    tokens_30d: 450_000_000,
    avg_daily_tokens: 18_000_000,
    total_calls: 2100,
    started_at: "2026-11-14",
    active_days: 20,
  },
  total_tokens: 120_000_000,
  input_tokens: 90_000_000,
  output_tokens: 30_000_000,
  cached_tokens: 45_000_000,
  total_cost_usd: 42.5,
  total_calls: 500,
  all_providers_models_count: 5,
  providers: [
    {
      id: "vertex",
      label: "Vertex",
      tokens: 90_000_000,
      pct: 75.0,
      models_count: 3,
      cost_usd: 35.0,
      calls: 400,
    },
    {
      id: "openrouter",
      label: "OpenRouter",
      tokens: 24_000_000,
      pct: 20.0,
      models_count: 1,
      cost_usd: 7.5,
      calls: 80,
    },
    {
      id: "ollama",
      label: "Ollama",
      tokens: 6_000_000,
      pct: 5.0,
      models_count: 1,
      cost_usd: 0.0,
      calls: 20,
    },
  ],
  top_models: [
    {
      model: "gemini-4-hydrogen",
      provider: "vertex",
      provider_label: "Vertex",
      total_tokens: 80_000_000,
      input_tokens: 60_000_000,
      output_tokens: 20_000_000,
      cached_tokens: 40_000_000,
      cost_usd: 30.0,
      calls: 350,
      pct: 66.7,
    },
  ],
  daily_breakdown: [
    {
      date: "2026-12-03",
      total_tokens: 25_000_000,
      input_tokens: 20_000_000,
      output_tokens: 5_000_000,
      cached_tokens: 12_000_000,
      cost_usd: 8.5,
      calls: 110,
    },
  ],
  model_breakdown: [
    {
      model: "gemini-4-hydrogen",
      provider: "vertex",
      provider_label: "Vertex",
      total_tokens: 80_000_000,
      input_tokens: 60_000_000,
      output_tokens: 20_000_000,
      cached_tokens: 40_000_000,
      cost_usd: 30.0,
      calls: 350,
      pct: 66.7,
    },
  ],
  heatmap: Array.from({ length: 14 }, (_, i) => ({
    date: `2026-11-${String(20 + i).padStart(2, "0")}`,
    tokens: 1_000_000,
    calls: 10,
    level: 2 as const,
  })),
};

describe("UsagePage", () => {
  it("affiche les fournisseurs dynamiques (Vertex, OpenRouter, Ollama) et les filtres de période", async () => {
    const spy = vi.spyOn(apiClient, "getUsageSummary").mockResolvedValue(SAMPLE_SUMMARY);
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });

    render(
      <QueryClientProvider client={qc}>
        <UsagePage />
      </QueryClientProvider>
    );

    expect(await screen.findByText("Vertex")).toBeDefined();
    expect(screen.getByTestId("usage-total-tokens").textContent).toBe("120\u00a0M");
    expect(screen.getByText("OpenRouter")).toBeDefined();
    expect(screen.getByText("Ollama")).toBeDefined();

    fireEvent.click(screen.getByRole("tab", { name: "Période" }));
    expect(screen.getByText("Du")).toBeDefined();
    expect(screen.getByText("Au")).toBeDefined();

    fireEvent.click(screen.getByRole("button", { name: "Par modèle" }));
    expect(screen.getByText("Fournisseur")).toBeDefined();

    spy.mockRestore();
  });

  it("précharge day, week, month et total au montage et n'affiche pas 0 pendant le chargement initial", async () => {
    let resolveWeek!: (value: UsageSummaryResponse) => void;
    const weekPending = new Promise<UsageSummaryResponse>((resolve) => {
      resolveWeek = resolve;
    });

    const spy = vi.spyOn(apiClient, "getUsageSummary").mockImplementation(({ period }) => {
      if (period === "week") return weekPending;
      return Promise.resolve({
        ...SAMPLE_SUMMARY,
        period,
        total_tokens: period === "day" ? 5_000_000 : period === "month" ? 450_000_000 : 900_000_000,
      });
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });

    render(
      <QueryClientProvider client={qc}>
        <UsagePage />
      </QueryClientProvider>
    );

    // Pendant le chargement initial, on n'affiche pas un faux "0"
    expect(screen.getByTestId("usage-total-tokens").textContent).toBe("—");
    expect(screen.getByTestId("usage-page").getAttribute("aria-busy")).toBe("true");

    // Les autres périodes prédéfinies (day, month, total) ont été préchargées
    const requestedPeriods = spy.mock.calls.map(([arg]) => arg.period);
    expect(requestedPeriods).toEqual(expect.arrayContaining(["day", "week", "month", "total"]));

    // Une fois la requête initiale résolue, les scores apparaissent
    resolveWeek(SAMPLE_SUMMARY);
    expect(await screen.findByText("Vertex")).toBeDefined();
    expect(screen.getByTestId("usage-total-tokens").textContent).toBe("120\u00a0M");

    // Le passage sur Day / Month / Total affiche immédiatement les scores préchargés sans flash à 0
    const callsBeforeSwitch = spy.mock.calls.length;
    fireEvent.click(screen.getByRole("tab", { name: "Jour" }));
    expect(screen.getByTestId("usage-total-tokens").textContent).toBe("5\u00a0M");

    fireEvent.click(screen.getByRole("tab", { name: "Mois" }));
    expect(screen.getByTestId("usage-total-tokens").textContent).toBe("450\u00a0M");

    fireEvent.click(screen.getByRole("tab", { name: "Total" }));
    expect(screen.getByTestId("usage-total-tokens").textContent).toBe("900\u00a0M");

    // Aucun nouvel appel réseau inutile lors du changement d'onglet
    expect(spy.mock.calls.length).toBe(callsBeforeSwitch);

    spy.mockRestore();
  });

  it("affiche une subdivision horaire sur 24h dans la tendance en vue Jour", async () => {
    const hourly = Array.from({ length: 24 }, (_, h) => ({
      hour: h,
      label: `${String(h).padStart(2, "0")}h`,
      total_tokens: h === 9 ? 2_500_000 : h === 18 ? 1_000_000 : 0,
      input_tokens: h === 9 ? 2_000_000 : h === 18 ? 800_000 : 0,
      output_tokens: h === 9 ? 500_000 : h === 18 ? 200_000 : 0,
      cached_tokens: 0,
      cost_usd: h === 9 ? 1.5 : h === 18 ? 0.6 : 0,
      calls: h === 9 ? 4 : h === 18 ? 2 : 0,
    }));

    const spy = vi.spyOn(apiClient, "getUsageSummary").mockImplementation(({ period }) => {
      if (period === "day") {
        return Promise.resolve({
          ...SAMPLE_SUMMARY,
          period: "day",
          start_date: "2026-12-07",
          end_date: "2026-12-07",
          hourly_breakdown: hourly,
        });
      }
      return Promise.resolve({ ...SAMPLE_SUMMARY, period });
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <UsagePage />
      </QueryClientProvider>
    );

    expect(await screen.findByText("Vertex")).toBeDefined();
    fireEvent.click(screen.getByRole("tab", { name: "Jour" }));

    const barsWrap = await screen.findByTestId("usage-trend-bars");
    expect(barsWrap.className).toContain("usage-trend-bars--hourly");
    const bars = barsWrap.querySelectorAll(".usage-trend-bar");
    expect(bars.length).toBe(24);
    expect(bars[9].getAttribute("title")).toContain("09h · 2,5\u00a0M jetons ($1.50) · 4 appels");
    expect(bars[0].getAttribute("data-empty")).toBe("true");
    expect(screen.getByText("24 h, heure UTC")).toBeDefined();
    expect(screen.getByText("0 h")).toBeDefined();
    expect(screen.getByText("12 h")).toBeDefined();
    expect(screen.getByText("23 h")).toBeDefined();

    spy.mockRestore();
  });
});
