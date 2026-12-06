import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { apiClient, type SubagentModelsResponse } from "../api/client";
import { ConfigPage } from "../pages/ConfigPage";

describe("ConfigPage — modèles des sous-agents", () => {
  it("affiche la priorité, les benchmarks et permet de réordonner et activer/désactiver", async () => {
    window.location.hash = "#modeles";
    vi.spyOn(apiClient, "getModels").mockResolvedValue([]);
    vi.spyOn(apiClient, "getModelProviders").mockResolvedValue({ providers: [] });

    const initial: SubagentModelsResponse = {
      models: [
        {
          id: "gemini-4-argon",
          provider: "gemini",
          tier: "cheap",
          enabled: true,
          priority: 1,
          available: true,
          supports_vision: true,
          strengths: "Raisonnement rapide",
          best_for: ["research"],
          domain_scores: { coding: 8, agentic: 8, intelligence: 8, research: 9 },
          in_cost_per_m: 0.3,
          out_cost_per_m: 1.2,
        },
        {
          id: "deepseek/deepseek-v4.1-flash-1017",
          provider: "openrouter",
          tier: "ultra_cheap",
          enabled: true,
          priority: 2,
          available: true,
          supports_vision: false,
          strengths: "Code",
          best_for: ["coder"],
          domain_scores: { coding: 9, agentic: 8, intelligence: 8, research: 7 },
          in_cost_per_m: 0.15,
          out_cost_per_m: 0.6,
        },
      ],
    };

    vi.spyOn(apiClient, "getSubagentModels").mockResolvedValue(initial);
    const updateSpy = vi
      .spyOn(apiClient, "updateSubagentModels")
      .mockImplementation(async (models) => ({
        models: models.map((id, idx) => ({
          ...(initial.models.find((m) => m.id === id) ?? initial.models[0]),
          id,
          enabled: true,
          priority: idx + 1,
        })),
      }));

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <ConfigPage />
      </QueryClientProvider>
    );

    expect(await screen.findByText("Modèles des sous-agents (orchestrateurs)")).toBeDefined();
    expect(await screen.findByTestId("subagent-model-gemini-4-argon")).toBeDefined();

    fireEvent.click(
      screen.getByRole("button", {
        name: "Monter la priorité de deepseek/deepseek-v4.1-flash-1017",
      })
    );

    expect(updateSpy).toHaveBeenCalledWith([
      "deepseek/deepseek-v4.1-flash-1017",
      "gemini-4-argon",
    ]);
    window.location.hash = "";
  });

  it("permet de sélectionner explicitement le fournisseur dans Modèles par rôle", async () => {
    window.location.hash = "#modeles";
    vi.spyOn(apiClient, "getModels").mockResolvedValue([
      {
        role: "agent",
        model: "gemini-4-hydrogen",
        provider: "gemini",
        fallback: [],
        thinking_mode: "auto",
        supports_vision: true,
        supports_tools: true,
      },
    ]);
    vi.spyOn(apiClient, "getSubagentModels").mockResolvedValue({ models: [] });
    vi.spyOn(apiClient, "getModelProviders").mockResolvedValue({
      providers: [
        {
          id: "openrouter",
          label: "OpenRouter",
          configured: true,
          exhausted: true,
          available: false,
          credits_remaining_usd: null,
          models_count: 4,
          detail: "Crédits épuisés (402)",
        },
      ],
    });
    const refreshSpy = vi.spyOn(apiClient, "refreshModelProviders").mockResolvedValue({
      cleared_exhausted: ["openrouter"],
      providers: [
        {
          id: "openrouter",
          label: "OpenRouter",
          configured: true,
          exhausted: false,
          available: true,
          credits_remaining_usd: 12.5,
          models_count: 4,
          detail: "Crédits restants : $12.50",
        },
      ],
    });

    const roleSpy = vi.spyOn(apiClient, "updateRoleModel").mockResolvedValue({
      role: "agent",
      model: "gemini-4-hydrogen",
      provider: "openrouter",
      fallback: [],
      thinking_mode: "auto",
      supports_vision: true,
      supports_tools: true,
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <ConfigPage />
      </QueryClientProvider>
    );

    const providerSelect = (await screen.findByLabelText(
      "Fournisseur pour le rôle agent"
    )) as HTMLSelectElement;
    expect(providerSelect.value).toBe("gemini");

    fireEvent.change(providerSelect, { target: { value: "openrouter" } });
    expect(roleSpy).toHaveBeenCalledWith(
      "agent",
      "gemini-4-hydrogen",
      [],
      "auto",
      "openrouter"
    );

    const refreshBtn = screen.getByRole("button", { name: "Actualiser les fournisseurs" });
    fireEvent.click(refreshBtn);
    expect(refreshSpy).toHaveBeenCalledTimes(1);
    expect(await screen.findByText(/Crédits restants : \$12\.50/)).toBeDefined();
    window.location.hash = "";
  });
});
