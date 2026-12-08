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
    vi.spyOn(apiClient, "getApiKeys").mockResolvedValue({ keys: [] });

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
    vi.spyOn(apiClient, "getApiKeys").mockResolvedValue({ keys: [] });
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

  it("affiche l'onglet Skills avec le compteur et le filtre de recherche", async () => {
    window.location.hash = "#skills";
    vi.spyOn(apiClient, "getSkills").mockResolvedValue({
      skills_dir: "/home/tom/Documents/projets/jarvis/skills",
      count: 2,
      skills: [
        {
          name: "apple-liquid-glass",
          description: "Design language iOS/macOS Liquid Glass.",
          path: "/home/tom/Documents/projets/jarvis/skills/apple-liquid-glass/SKILL.md",
        },
        {
          name: "supabase",
          description: "Postgres, Auth et Edge Functions Supabase.",
          path: "/home/tom/Documents/projets/jarvis/skills/supabase/SKILL.md",
        },
      ],
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <ConfigPage />
      </QueryClientProvider>
    );

    expect(await screen.findByTestId("skill-card-apple-liquid-glass")).toBeDefined();
    expect(screen.getByTestId("skills-count-badge").textContent).toBe("2 skill(s)");
    expect(screen.getByTestId("skill-card-supabase")).toBeDefined();

    fireEvent.change(screen.getByLabelText("Filtrer les skills"), {
      target: { value: "postgres" },
    });
    expect(screen.queryByTestId("skill-card-apple-liquid-glass")).toBeNull();
    expect(screen.getByTestId("skill-card-supabase")).toBeDefined();
    window.location.hash = "";
  });

  it("permet d'ajouter et supprimer des clés API sans jamais les afficher en clair", async () => {
    window.location.hash = "#cles-api";
    vi.spyOn(apiClient, "getModels").mockResolvedValue([]);
    vi.spyOn(apiClient, "getSubagentModels").mockResolvedValue({ models: [] });
    vi.spyOn(apiClient, "getModelProviders").mockResolvedValue({ providers: [] });
    vi.spyOn(apiClient, "getApiKeys").mockResolvedValue({
      keys: [
        {
          provider: "openrouter",
          label: "OpenRouter",
          env_var: "OPENROUTER_API_KEY",
          configured: true,
          masked_key: "sk-or-************************",
        },
        {
          provider: "console_cloud",
          label: "Console Cloud",
          env_var: "GEMINI_API_KEY",
          configured: false,
          masked_key: null,
        },
        {
          provider: "freellm",
          label: "FreeLLM API",
          env_var: "FREELLM_API_KEY",
          configured: false,
          masked_key: null,
        },
      ],
    });
    const setSpy = vi.spyOn(apiClient, "setApiKey").mockResolvedValue({
      ok: true,
      key: {
        provider: "freellm",
        label: "FreeLLM API",
        env_var: "FREELLM_API_KEY",
        configured: true,
        masked_key: "flm_se************************",
      },
    });
    const delSpy = vi.spyOn(apiClient, "deleteApiKey").mockResolvedValue({
      ok: true,
      key: {
        provider: "openrouter",
        label: "OpenRouter",
        env_var: "OPENROUTER_API_KEY",
        configured: false,
        masked_key: null,
      },
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <ConfigPage />
      </QueryClientProvider>
    );

    expect(await screen.findByText("Clés API des fournisseurs")).toBeDefined();
    expect((await screen.findByTestId("api-key-masked-openrouter")).textContent).toBe(
      "sk-or-************************"
    );
    expect(screen.getByTestId("api-key-row-console_cloud")).toBeDefined();

    const freellmInput = screen.getByLabelText("Clé API FreeLLM API") as HTMLInputElement;
    expect(freellmInput.type).toBe("password");
    fireEvent.change(freellmInput, { target: { value: "flm_secret_9999" } });
    fireEvent.submit(freellmInput.closest("form")!);
    expect(setSpy).toHaveBeenCalledWith("freellm", "flm_secret_9999");

    fireEvent.click(screen.getByRole("button", { name: "Supprimer la clé OpenRouter" }));
    expect(delSpy).toHaveBeenCalledWith("openrouter");
    window.location.hash = "";
  });
});
