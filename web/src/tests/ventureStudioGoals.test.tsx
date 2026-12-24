import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { apiClient } from "../api/client";
import { GoalsPage } from "../pages/GoalsPage";
import type { VentureStudioOverview } from "../types/generated";

const SAMPLE_OVERVIEW: VentureStudioOverview = {
  ceo_status: "idle",
  ceo_model: "gemini-4-argon",
  next_cycle_at: null,
  last_cycle_at: "2026-12-13T17:00:00Z",
  pause_reason: null,
  config: {
    enabled: false,
    max_active_ventures: 3,
    review_interval_minutes: 60,
    portfolio_stop_loss_usd: 25.0,
    default_venture_llm_budget_usd: 5.0,
    default_venture_spend_eur: 0.0,
    kill_after_days_no_traction: 4,
    min_hours_before_pivot: 12,
    min_hours_between_pivots: 12,
    require_idea_approval: true,
    idea_approval_timeout_seconds: 300,
    allowed_venture_types: ["micro_saas", "dev_tool", "tiktok_channel"],
  },
  active_ventures_count: 1,
  total_revenue_eur: 12.0,
  total_llm_cost_usd: 1.25,
  total_spend_eur: 0.0,
  ventures: [
    {
      id: "ven_1",
      name: "Webhook Inspector Pro",
      venture_type: "dev_tool",
      status: "measuring",
      goal_id: "goal_ven_1",
      thesis: "Outil debug webhook a 12 EUR",
      allocated_llm_budget_usd: 5.0,
      allocated_spend_eur: 0.0,
      llm_cost_usd: 1.25,
      revenue_eur: 12.0,
      visitors: 64,
      paid_orders: 1,
      pivot_count: 0,
      last_pivoted_at: null,
      kill_reason: null,
      created_at: "2026-12-12T10:00:00Z",
      updated_at: "2026-12-13T17:00:00Z",
      last_evaluated_at: "2026-12-13T17:00:00Z",
    },
  ],
  recent_decisions: [
    {
      id: "cdec_1",
      venture_id: "ven_1",
      action: "spawn",
      rationale: "Lancement Webhook Inspector Pro (offre 12.00 EUR).",
      metrics_snapshot: { visitors: 0, revenue_eur: 0 },
      created_at: "2026-12-12T10:00:00Z",
    },
  ],
};

function renderGoalsPage() {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <GoalsPage />
    </QueryClientProvider>
  );
}

describe("GoalsPage — Agent CEO sur la map d'agents", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("supprime la banniere superieure, affiche Agent CEO + venture sur la map et ouvre les controles dans SidePanel", async () => {
    let overviewState: VentureStudioOverview = structuredClone(SAMPLE_OVERVIEW);

    vi.spyOn(apiClient, "getGoals").mockResolvedValue([]);
    vi.spyOn(apiClient, "getModels").mockResolvedValue([]);
    vi.spyOn(apiClient, "getMcpServers").mockResolvedValue([]);
    vi.spyOn(apiClient, "getAutonomyPolicy").mockResolvedValue({
      mode: "autonomous",
      max_auto_risk: 1,
      allowed_domains: [],
      blocked_domains: [],
      allow_browser_in_untrusted: false,
      block_shell_in_untrusted: true,
      max_steps: 50,
      max_cost_usd: 5.0,
      emergency_stop: false,
    });
    vi.spyOn(apiClient, "getHeartbeatStatus").mockResolvedValue({
      ok: true,
      default_env: "local",
      watch_enabled: false,
      repo_path: ".",
      domains: ["ops"],
      environments: {
        prod: { configured: false, has_web: false, has_supabase: false, url: null },
        local: { configured: false, has_web: false, has_supabase: false, url: null },
      },
    });
    vi.spyOn(apiClient, "getTradingStatus").mockResolvedValue({
      ok: false,
      configured: false,
      webhook_configured: false,
      state_dir: "",
    });
    vi.spyOn(apiClient, "getSpendingPolicy").mockResolvedValue({
      mode: "ledger_only",
      frozen: false,
      per_tx_max_eur: 5,
      daily_max_eur: 10,
      global_monthly_max_eur: 30,
      allowed_merchants: [],
    });

    const getOverviewSpy = vi
      .spyOn(apiClient, "getVenturesOverview")
      .mockImplementation(async () => overviewState);

    const startSpy = vi.spyOn(apiClient, "startVenturesCeo").mockImplementation(async () => {
      overviewState = { ...overviewState, ceo_status: "active" };
      return overviewState;
    });
    const pauseSpy = vi.spyOn(apiClient, "pauseVenturesCeo").mockImplementation(async () => {
      overviewState = { ...overviewState, ceo_status: "paused" };
      return overviewState;
    });
    const killSpy = vi.spyOn(apiClient, "killVenture").mockImplementation(async (id) => {
      const target = overviewState.ventures[0];
      return { ...target, id, status: "killed" };
    });

    renderGoalsPage();

    // 1. La banniere superieure n'existe plus ; le noeud Agent CEO et sa venture satellite sont sur la map
    const ceoNode = await screen.findByTestId("dag-node-orchestrator:ceo");
    expect(ceoNode).toBeTruthy();
    expect(screen.queryByTestId("ceo-studio-panel")).toBeNull();
    const ventureNode = await screen.findByTestId("dag-node-ceo:venture:ven_1");
    expect(ventureNode).toBeTruthy();

    // 2. Cliquer sur Agent CEO ouvre SidePanel avec ses controles complets
    fireEvent.click(ceoNode);
    expect(await screen.findByTestId("ceo-sidepanel-controls")).toBeTruthy();
    expect(screen.getByTestId("ceo-kpi-revenue").textContent).toContain("12.00 €");
    expect(screen.getByTestId("ceo-ventures-list")).toBeTruthy();
    expect(screen.getByTestId("ceo-decisions-feed")).toBeTruthy();
    expect(
      screen.getByText("Lancement Webhook Inspector Pro (offre 12.00 EUR).")
    ).toBeTruthy();

    // Demarrer le CEO depuis le SidePanel
    fireEvent.click(screen.getByTestId("ceo-start-btn"));
    await waitFor(() => expect(startSpy).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(getOverviewSpy.mock.calls.length).toBeGreaterThanOrEqual(2));

    // Mettre en pause le CEO depuis le SidePanel
    const pauseBtn = await screen.findByTestId("ceo-pause-btn");
    fireEvent.click(pauseBtn);
    await waitFor(() => expect(pauseSpy).toHaveBeenCalledTimes(1));

    // Tuer une venture (ConfirmButton : 1er clic -> "Confirmer", 2e clic -> action)
    fireEvent.click(screen.getByRole("button", { name: "Tuer" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirmer" }));
    await waitFor(() => expect(killSpy).toHaveBeenCalledWith("ven_1"));

    // 3. Cliquer sur le noeud satellite de venture ouvre le detail mini-funnel dans SidePanel
    fireEvent.click(ventureNode);
    expect(await screen.findByTestId("venture-sidepanel-detail")).toBeTruthy();
    expect(screen.getByTestId("venture-funnel-summary").textContent).toContain(
      "64 visiteurs → 1 ventes → 12.00 €"
    );
  });
});
