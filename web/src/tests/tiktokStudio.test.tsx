import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { TikTokProject } from "../types/generated";
import { makeProject, makeRun } from "./fixtures/tiktokProjects";

const api = vi.hoisted(() => ({
  getTikTokProjects: vi.fn(),
  createTikTokVideo: vi.fn(),
  setTikTokSchedule: vi.fn(),
  answerTikTokCatchup: vi.fn(),
  tiktokRunAction: vi.fn(),
  tiktokRunVideoUrl: (id: string) => `/api/tiktok/runs/${id}/video`,
}));
vi.mock("../api/client", () => ({ apiClient: api }));

import { TikTokProjectPanel } from "../components/agent-map/panel/TikTokProjectPanel";
import { TikTokStudioPanel } from "../components/agent-map/panel/TikTokStudioPanel";

function renderProject(project: TikTokProject) {
  api.getTikTokProjects.mockResolvedValue([project]);
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <TikTokProjectPanel project={project} />
    </QueryClientProvider>
  );
}

const button = (name: string | RegExp) => screen.getByRole("button", { name }) as HTMLButtonElement;

beforeEach(() => {
  vi.clearAllMocks();
  api.createTikTokVideo.mockResolvedValue(makeRun({ status: "queued" }));
  api.setTikTokSchedule.mockResolvedValue(makeProject().schedule);
  api.answerTikTokCatchup.mockResolvedValue(makeProject());
  api.tiktokRunAction.mockResolvedValue(makeRun());
});

describe("panneau d'un projet TikTok", () => {
  it("lance une seule création, même avec un double clic", async () => {
    let finish: (value: unknown) => void = () => {};
    api.createTikTokVideo.mockReturnValue(new Promise((resolve) => (finish = resolve)));
    renderProject(makeProject());
    const create = button("Créer la vidéo suivante");
    fireEvent.click(create);
    fireEvent.click(create);
    await waitFor(() => expect(create.disabled).toBe(true));
    expect(api.createTikTokVideo).toHaveBeenCalledTimes(1);
    expect(api.createTikTokVideo).toHaveBeenCalledWith("blocky-studio");
    finish(makeRun());
  });

  it("montre l'étape en cours et permet d'arrêter", async () => {
    const run = makeRun({ status: "reviewing", delivered_path: null, finished_at: null });
    renderProject(makeProject({ active_run: run, recent_runs: [run] }));
    expect(button("Créer la vidéo suivante").disabled).toBe(true);
    expect(screen.getByText(/Contrôle · depuis/)).toBeDefined();
    fireEvent.click(button("Arrêter"));
    await waitFor(() => expect(api.tiktokRunAction).toHaveBeenCalledWith("run1", "stop"));
  });

  it("affiche l'erreur de l'API en clair", async () => {
    api.createTikTokVideo.mockRejectedValue(new Error("Une vidéo est déjà en cours."));
    renderProject(makeProject());
    fireEvent.click(button("Créer la vidéo suivante"));
    expect((await screen.findByRole("alert")).textContent).toBe("Une vidéo est déjà en cours.");
  });

  it.each([
    ["Créer", true],
    ["Ignorer", false],
  ])("répond %s à la vidéo manquée", async (name, accept) => {
    const schedule = {
      ...makeProject().schedule,
      enabled: true,
      pending_catchup: "2026-12-19T17:00:00+00:00",
    };
    renderProject(makeProject({ schedule }));
    expect(screen.getByText(/n'a pas été créée/)).toBeDefined();
    fireEvent.click(button(name));
    await waitFor(() =>
      expect(api.answerTikTokCatchup).toHaveBeenCalledWith("blocky-studio", accept)
    );
  });

  it("enregistre l'activation, l'heure et les jours", async () => {
    renderProject(makeProject());
    fireEvent.click(screen.getByRole("switch", { name: "Création automatique" }));
    await waitFor(() =>
      expect(api.setTikTokSchedule).toHaveBeenLastCalledWith("blocky-studio", {
        enabled: true,
        time: "18:00",
        days: [0, 1, 2, 3, 4, 5, 6],
      })
    );
  });

  it("enregistre la nouvelle heure en quittant le champ", async () => {
    renderProject(makeProject());
    const time = screen.getByLabelText("Heure de création");
    fireEvent.change(time, { target: { value: "07:30" } });
    expect(api.setTikTokSchedule).not.toHaveBeenCalled();
    fireEvent.blur(time);
    await waitFor(() => expect(api.setTikTokSchedule.mock.calls[0][1].time).toBe("07:30"));
  });

  it("change les jours, sans pouvoir retirer le dernier", async () => {
    const { unmount } = renderProject(makeProject());
    fireEvent.click(button("mardi"));
    await waitFor(() =>
      expect(api.setTikTokSchedule.mock.calls[0][1].days).toEqual([0, 2, 3, 4, 5, 6])
    );
    unmount();
    renderProject(makeProject({ schedule: { ...makeProject().schedule, days: [2] } }));
    expect(button("mercredi").disabled).toBe(true);
  });

  it("liste les défauts d'une vidéo refusée et permet de la valider", async () => {
    const run = makeRun({
      status: "refused",
      delivered_path: null,
      source_path: "/data/controle/v.mp4",
      defects: [{ timestamp: "0:12", severity: "grave", description: "Texture rose" }],
    });
    renderProject(makeProject({ recent_runs: [run] }));
    expect(screen.getByText(/0:12.*Texture rose/)).toBeDefined();
    fireEvent.click(button("Valider quand même"));
    await waitFor(() => expect(api.tiktokRunAction).toHaveBeenCalledWith("run1", "accept"));
  });

  it.each([
    ["interrupted", "Reprendre", "resume"],
    ["failed", "Reprendre", "resume"],
    ["stopped", "Reprendre", "resume"],
    ["review_unavailable", "Relancer le contrôle", "retry-review"],
  ] as const)("propose la suite d'une création %s", async (status, name, action) => {
    renderProject(makeProject({ recent_runs: [makeRun({ status, error: "Détail" })] }));
    expect(screen.getByText("Détail")).toBeDefined();
    fireEvent.click(button(name));
    await waitFor(() => expect(api.tiktokRunAction).toHaveBeenCalledWith("run1", action));
  });

  it("permet de voir la vidéo et de copier sa légende", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    const { container } = renderProject(makeProject({ recent_runs: [makeRun()] }));
    expect(container.querySelector("video")).toBeNull();
    fireEvent.click(button("Voir"));
    expect(container.querySelector("video")?.getAttribute("src")).toBe(
      "/api/tiktok/runs/run1/video"
    );
    fireEvent.click(button("Copier la légende"));
    expect(writeText).toHaveBeenCalledWith("Légende #a");
    expect(await screen.findByText("Copiée ✓")).toBeDefined();
  });

  it("ne parle plus de compte ni de publication", () => {
    const { container } = renderProject(makeProject({ recent_runs: [makeRun()] }));
    expect(container.textContent).not.toMatch(/Connecter|Publier/);
  });
});

describe("panneau de l'orchestrateur TikTok", () => {
  it("liste les projets et ouvre celui choisi", () => {
    const onSelect = vi.fn();
    const run = makeRun({ status: "creating" });
    render(
      <TikTokStudioPanel
        projects={[makeProject({ active_run: run }), makeProject({ id: "b", name: "Autre" })]}
        onSelect={onSelect}
      />
    );
    expect(button(/Blocky Studio.*Création/)).toBeDefined();
    fireEvent.click(button(/Autre/));
    expect(onSelect).toHaveBeenCalledWith("b");
  });

  it("explique où ajouter un projet quand il n'y en a pas", () => {
    render(<TikTokStudioPanel projects={[]} onSelect={() => {}} />);
    expect(screen.getByText(/Documents\/projets\/tiktok/)).toBeDefined();
  });
});
