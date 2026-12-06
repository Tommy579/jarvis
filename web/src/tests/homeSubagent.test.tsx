import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { apiClient } from "../api/client";
import { HomePage } from "../pages/HomePage";
import type { AudioEngine } from "../sphere/AudioEngine";
import { useJarvisStore } from "../store/useJarvisStore";

describe("HomePage avec sous-agent général actif", () => {
  it("conserve l'affichage de base et le bouton Envoyer quand le sous-agent tourne en arrière-plan", () => {
    vi.spyOn(apiClient, "getOnboardingStatus").mockResolvedValue({
      completed_modules: 0,
      total_modules: 0,
      daily_question: null,
      quarterly_check_due: false,
      modules: [],
    });

    useJarvisStore.setState({
      sphereState: "speaking",
      streamingText: "Je vérifie les comptes enregistrés hier dans Chromium.",
      streamingStepBoundary: true,
      liveSubagents: {
        sub_1: {
          goal_id: "orchestrator:general_subagent",
          subtask_id: "sub_1",
          run_id: "sub_1",
          title: "Vérification des comptes",
          model: "gemini-4-hydrogen",
          role_profile: "general_subagent",
          status: "running",
          iterations: 0,
          max_iterations: 0,
          cost_usd: 0,
          last_tool: "",
          error: null,
        },
      },
      pendingTools: {},
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const fakeAudio = {
      isPlaying: () => false,
      getMetrics: () => ({ amplitude: 0, low: 0, mid: 0, high: 0 }),
    } as unknown as AudioEngine;

    render(
      <QueryClientProvider client={qc}>
        <HomePage
          audioEngine={fakeAudio}
          onSendText={vi.fn()}
          onToggleSensor={vi.fn()}
          onSelectModel={vi.fn()}
          onSelectThinking={vi.fn()}
          onInterrupt={vi.fn()}
        />
      </QueryClientProvider>
    );

    expect(screen.getByTestId("sphere-state-badge").textContent).toContain("Sous-agent actif");
    expect(screen.getByTestId("live-subtitles").textContent).not.toContain(
      "Je vérifie les comptes enregistrés hier"
    );
    expect(screen.getByRole("button", { name: "Envoyer" })).toBeDefined();
    expect(screen.queryByRole("button", { name: "Annuler la réflexion" })).toBeNull();
  });
});
