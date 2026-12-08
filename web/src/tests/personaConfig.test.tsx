import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { apiClient } from "../api/client";
import { ConfigPage } from "../pages/ConfigPage";

describe("ConfigPage — personnalité mode pote", () => {
  beforeEach(() => {
    window.location.hash = "";
    vi.restoreAllMocks();
    vi.spyOn(apiClient, "getAutostart").mockResolvedValue({
      enabled: false,
      supported: false,
      detail: "test",
      desktop_file: "",
    });
    vi.spyOn(apiClient, "getVersion").mockResolvedValue({
      version: "2.0.2",
      schema_version: 1,
      python: "3.12",
      platform: "linux",
      data_dir: "/tmp",
      started_at: "2026-12-06T22:00:00Z",
      uptime_seconds: 10,
    });
    vi.spyOn(apiClient, "getBackups").mockResolvedValue({
      directory: "/tmp/backups",
      keep: 7,
      backups: [],
      last_backup_at: null,
    });
  });

  it("affiche le bouton Mode pote adaptatif et appelle PUT /api/persona/settings", async () => {
    vi.spyOn(apiClient, "getPersonaSettings").mockResolvedValue({
      enabled: true,
      samples_count: 4,
    });
    const updateSpy = vi.spyOn(apiClient, "updatePersonaSettings").mockResolvedValue({
      enabled: false,
      samples_count: 4,
    });

    const qc = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });

    render(
      <QueryClientProvider client={qc}>
        <ConfigPage />
      </QueryClientProvider>
    );

    expect(await screen.findByText("Mode pote adaptatif")).toBeDefined();

    const group = screen.getByRole("radiogroup", { name: "Mode pote adaptatif" });
    const offBtn = group.querySelectorAll("button")[1];
    expect(offBtn?.textContent).toContain("Désactivé");
    fireEvent.click(offBtn!);

    await waitFor(() => {
      expect(updateSpy).toHaveBeenCalledWith({ enabled: false });
    });
  });
});
