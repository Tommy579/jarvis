import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { apiClient } from "../api/client";
import { GoalTrackerCard } from "../components/GoalTrackerCard";
import {
  ORCHESTRATOR_NODE_ID,
  VERIFIER_NODE_ID,
  buildCubicBezierPath,
  computeGoalTopology,
  computeSpiderLayout,
  getAgentRoleMeta,
} from "../lib/goalTopology";
import { formatModelLabel } from "../lib/modelLabels";
import { ConfigPage } from "../pages/ConfigPage";
import { GoalsPage } from "../pages/GoalsPage";
import { useJarvisStore } from "../store/useJarvisStore";
import type { GoalRecord, SubagentStatusPayload } from "../types/generated";

function buildSampleGoal(overrides: Partial<GoalRecord> = {}): GoalRecord {
  const now = "2026-11-30T12:00:00.000Z";
  const goalId = "goal_test_1";
  return {
    id: goalId,
    title: "Refactoriser le pipeline audio",
    goal: "Refactoriser le pipeline audio avec zéro perte de paquets et tests verts.",
    status: "running",
    success_criteria: ["Tests audio verts", "Latence < 40ms"],
    verified_criteria: ["Tests audio verts"],
    orchestrator_model: "gemini-4-argon",
    allowed_models: ["gemini-4-argon", "deepseek/deepseek-v4.1-flash-1017"],
    tokens_used: 12400,
    cost_usd: 0.0215,
    max_cost_usd: 1.5,
    progress_pct: 55,
    current_phase: "Exécution parallèle — Vague 1/2",
    final_summary: "",
    pause_reason: null,
    notify_on_finish: true,
    subtasks: [
      {
        id: "sub_a",
        goal_id: goalId,
        title: "Analyser le buffer PCM",
        description: "Audit complet des tailles de trames PCM.",
        instructions: "Inspecter les tailles de trames PCM 20ms.",
        role_profile: "research",
        assigned_model: "gemini-4-argon",
        depends_on: [],
        status: "completed",
        attempt: 1,
        max_attempts: 3,
        result: "Trames 20ms optimales identifiées.",
        error: null,
        runs: [],
        created_at: now,
        updated_at: now,
      },
      {
        id: "sub_b",
        goal_id: goalId,
        title: "Réécrire le ring-buffer",
        description: "Implémentation sans allocation dynamique.",
        instructions: "Implémentation sans allocation dynamique sur le thread temps réel.",
        role_profile: "coder",
        assigned_model: "deepseek/deepseek-v4.1-flash-1017",
        depends_on: [],
        status: "running",
        attempt: 2,
        max_attempts: 3,
        result: "",
        error: null,
        runs: [
          {
            id: "run_1",
            goal_id: goalId,
            subtask_id: "sub_b",
            model: "gemini-4-hydrogen",
            provider: "gemini",
            role_profile: "coder",
            status: "failed",
            iterations: 2,
            max_iterations: 8,
            tokens_in: 1800,
            tokens_out: 400,
            cost_usd: 0.002,
            last_tool: "pytest",
            last_heartbeat_at: now,
            error: "Échec d'assertion sur le débordement.",
            result_summary: "",
            started_at: now,
            finished_at: now,
          },
          {
            id: "run_2",
            goal_id: goalId,
            subtask_id: "sub_b",
            model: "deepseek/deepseek-v4.1-flash-1017",
            provider: "openrouter",
            role_profile: "coder",
            status: "running",
            iterations: 4,
            max_iterations: 8,
            tokens_in: 4100,
            tokens_out: 1200,
            cost_usd: 0.012,
            last_tool: "cargo_check",
            last_heartbeat_at: now,
            error: null,
            result_summary: "",
            started_at: now,
            finished_at: null,
          },
        ],
        created_at: now,
        updated_at: now,
      },
      {
        id: "sub_c",
        goal_id: goalId,
        title: "Valider les benchmarks temps réel",
        description: "Mesure du jitter bout en bout après intégration.",
        instructions: "Mesure du jitter bout en bout après intégration.",
        role_profile: "verifier",
        assigned_model: "gemini-4-argon",
        depends_on: ["sub_a", "sub_b"],
        status: "pending",
        attempt: 0,
        max_attempts: 2,
        result: "",
        error: null,
        runs: [],
        created_at: now,
        updated_at: now,
      },
    ],
    events: [
      {
        id: "ev_1",
        goal_id: goalId,
        ts: now,
        kind: "switch_model",
        subtask_id: "sub_b",
        run_id: "run_2",
        message: "Escalade vers DeepSeek V4.1 Flash sur le ring-buffer.",
        metadata: {},
      },
    ],
    created_at: now,
    updated_at: now,
    finished_at: null,
    ...overrides,
  };
}

describe("Topologie DAG & interface visuelle du Mode Objectif", () => {
  beforeEach(() => {
    useJarvisStore.setState({
      goals: {},
      liveSubagents: {},
      goalMode: false,
    });
  });

  it("calcule les vagues parallèles, les arêtes DAG, l'escalade modèle et le flux live", () => {
    const goal = buildSampleGoal();
    const live: Record<string, SubagentStatusPayload> = {
      run_live_1: {
        goal_id: goal.id,
        subtask_id: "sub_b",
        run_id: "run_live_1",
        title: "Réécrire le ring-buffer",
        model: "deepseek/deepseek-v4.1-flash-1017",
        role_profile: "coder",
        status: "running",
        iterations: 5,
        max_iterations: 8,
        cost_usd: 0.015,
        last_tool: "run_pytest",
        error: null,
      },
    };

    const topo = computeGoalTopology(goal, live);

    expect(topo.waves).toHaveLength(2);
    expect(topo.waves[0].isParallel).toBe(true);
    expect(topo.waves[0].nodes.map((n) => n.subtask.id)).toEqual(["sub_a", "sub_b"]);
    expect(topo.waves[1].nodes.map((n) => n.subtask.id)).toEqual(["sub_c"]);

    expect(topo.nodesById.sub_b.escalatedFrom).toBe("gemini-4-hydrogen");
    expect(topo.nodesById.sub_b.lastTool).toBe("run_pytest");
    expect(topo.activeWorkersCount).toBe(1);
    expect(topo.orchestrator.completedSubtasksCount).toBe(1);

    expect(
      topo.edges.some(
        (e) =>
          e.fromId === ORCHESTRATOR_NODE_ID && e.toId === "sub_a" && e.state === "completed"
      )
    ).toBe(true);
    expect(
      topo.edges.some(
        (e) => e.fromId === ORCHESTRATOR_NODE_ID && e.toId === "sub_b" && e.state === "active"
      )
    ).toBe(true);
    expect(topo.edges.some((e) => e.fromId === "sub_b" && e.toId === "sub_c")).toBe(true);
    expect(topo.edges.some((e) => e.fromId === "sub_c" && e.toId === VERIFIER_NODE_ID)).toBe(true);
  });

  it("résiste aux cycles accidentels dans depends_on sans boucle infinie", () => {
    const base = buildSampleGoal();
    const goal = buildSampleGoal({
      subtasks: [
        { ...base.subtasks[0], id: "cyc_1", depends_on: ["cyc_2"] },
        { ...base.subtasks[1], id: "cyc_2", depends_on: ["cyc_1"] },
      ],
    });
    const topo = computeGoalTopology(goal, {});
    expect(topo.orchestrator.totalSubtasksCount).toBe(2);
    expect(topo.waves.length).toBeGreaterThanOrEqual(1);
  });

  it("génère des chemins SVG Bézier cubiques et une géométrie polaire de graphe araignée", () => {
    const horiz = buildCubicBezierPath({ x: 10, y: 20 }, { x: 110, y: 80 }, "horizontal");
    const vert = buildCubicBezierPath({ x: 50, y: 10 }, { x: 90, y: 130 }, "vertical");
    expect(horiz.startsWith("M 10 20 C ")).toBe(true);
    expect(vert.startsWith("M 50 10 C ")).toBe(true);

    const topo = computeGoalTopology(buildSampleGoal(), {});
    const spider = computeSpiderLayout(topo, 960, 560);
    expect(spider.pointsById[ORCHESTRATOR_NODE_ID].x).toBe(spider.cx);
    expect(spider.pointsById[ORCHESTRATOR_NODE_ID].y).toBe(spider.cy);
    expect(spider.pointsById[VERIFIER_NODE_ID].angleRad).toBeCloseTo(-Math.PI / 2, 4);
    expect(spider.rings.length).toBe(3);
    expect(spider.spokes.length).toBeGreaterThanOrEqual(12);
    expect(spider.pointsById.sub_c.radiusRatio).toBeGreaterThan(
      spider.pointsById.sub_a.radiusRatio
    );
    expect(spider.edges.every((edge) => edge.d.startsWith("M "))).toBe(true);
  });

  it("affiche le graphe araignée à points sans cartes, ouvre le détail au clic et bascule en vue Liste", async () => {
    const goal = buildSampleGoal();
    useJarvisStore.setState({
      liveSubagents: {
        run_2: {
          goal_id: goal.id,
          subtask_id: "sub_b",
          run_id: "run_2",
          title: "Réécrire le ring-buffer",
          model: "deepseek/deepseek-v4.1-flash-1017",
          role_profile: "coder",
          status: "running",
          iterations: 4,
          max_iterations: 8,
          cost_usd: 0.012,
          last_tool: "cargo_check",
          error: null,
        },
      },
    });

    render(<GoalTrackerCard goal={goal} />);

    const dag = screen.getByTestId(`goal-dag-${goal.id}`);
    expect(dag.className).toContain("goal-dag--spider");
    expect(screen.getAllByTestId("spider-web-ring")).toHaveLength(3);

    const subBPoint = screen.getByTestId("dag-node-sub_b");
    expect(subBPoint.className).toContain("goal-node--point");
    // Aucun détail lourd (comme cargo_check ou les instructions) n'encombre le point avant clic
    expect(screen.queryByTestId("goal-node-inspector")).toBeNull();

    // Clic sur le point sub_b -> ouvre l'inspecteur détaillé avec l'outil actif et la mission
    fireEvent.click(subBPoint);
    const inspector = screen.getByTestId("goal-node-inspector");
    expect(inspector.textContent).toContain("cargo_check");
    expect(inspector.textContent).toContain(
      "Implémentation sans allocation dynamique sur le thread temps réel."
    );
    expect(inspector.textContent).toContain("Valider les benchmarks temps réel");

    // Navigation directe vers le sous-agent aval depuis la puce de dépendance
    const downstreamChip = within(inspector).getByRole("button", {
      name: /Valider les benchmarks temps réel/i,
    });
    fireEvent.click(downstreamChip);
    await waitFor(() => {
      expect(screen.getByTestId("goal-node-inspector").textContent).toContain(
        "Mesure du jitter bout en bout après intégration."
      );
    });

    // Bascule vers la vue Liste structurée par vagues
    fireEvent.click(screen.getByRole("button", { name: /Liste/i }));
    expect(screen.getByTestId("goal-waves-list")).toBeDefined();
  });

  it("affiche la mini-constellation en mode compact et nettoie liveSubagents à la complétion", () => {
    const goal = buildSampleGoal();
    act(() => {
      useJarvisStore.getState().upsertGoal(goal);
      useJarvisStore.getState().handleServerEvent({
        type: "goal.subagent",
        payload: {
          goal_id: goal.id,
          subtask_id: "sub_b",
          run_id: "sa_cleanup",
          title: "Réécrire le ring-buffer",
          model: "deepseek/deepseek-v4.1-flash-1017",
          role_profile: "coder",
          status: "running",
          iterations: 2,
          max_iterations: 8,
          cost_usd: 0.005,
          last_tool: "pytest",
          error: null,
        },
      });
    });
    expect(Object.keys(useJarvisStore.getState().liveSubagents)).toContain("sa_cleanup");

    render(<GoalTrackerCard goal={goal} compact />);
    expect(screen.getByLabelText("Constellation des sous-agents")).toBeDefined();

    act(() => {
      useJarvisStore.getState().handleServerEvent({
        type: "goal.updated",
        payload: {
          goal_id: goal.id,
          title: goal.title,
          status: "completed",
          progress_pct: 100,
          current_phase: "Terminé",
          cost_usd: 0.025,
          max_cost_usd: 1.5,
          orchestrator_model: "gemini-4-argon",
          pause_reason: null,
          final_summary: "Pipeline audio validé.",
        },
      });
    });
    expect(useJarvisStore.getState().liveSubagents.sa_cleanup).toBeUndefined();
  });

  it("affiche uniquement le graphe plein écran de l'objectif actif sur GoalsPage et cache les graphes de l'historique derrière un menu déroulant", async () => {
    const activeGoal = buildSampleGoal({
      id: "goal_active_main",
      title: "Optimiser le moteur WebGL",
      status: "running",
      created_at: "2026-11-30T14:00:00.000Z",
    });
    const archivedGoal = buildSampleGoal({
      id: "goal_archived_past",
      title: "Migrer les schémas SQLite",
      status: "completed",
      progress_pct: 100,
      final_summary: "Schémas migrés sans coupure.",
      created_at: "2026-11-29T10:00:00.000Z",
      finished_at: "2026-11-29T10:12:00.000Z",
    });

    vi.spyOn(apiClient, "getGoals").mockResolvedValue([activeGoal, archivedGoal]);
    vi.spyOn(apiClient, "getGoalModels").mockResolvedValue([]);

    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });

    render(
      <QueryClientProvider client={queryClient}>
        <GoalsPage />
      </QueryClientProvider>
    );

    // Seul le graphe de l'objectif en cours est affiché sur l'écran principal
    await waitFor(() => {
      expect(screen.getByTestId("active-goal-stage")).toBeDefined();
    });
    const activeDag = screen.getByTestId("goal-dag-goal_active_main");
    expect(activeDag.className).toContain("goal-dag--fullscreen");
    expect(screen.queryByTestId("goal-dag-goal_archived_past")).toBeNull();
    expect(screen.queryByText("Migrer les schémas SQLite")).toBeNull();

    // Clic sur le bouton Historique -> tiroir ouvert, graphe ancien caché par défaut
    const historyBtn = screen.getByTestId("goal-history-button");
    expect(historyBtn.textContent).toContain("Historique");
    expect(historyBtn.textContent).toContain("1");
    fireEvent.click(historyBtn);

    const drawer = await screen.findByTestId("goal-history-drawer");
    expect(within(drawer).getByText("Migrer les schémas SQLite")).toBeDefined();
    expect(screen.queryByTestId("goal-dag-goal_archived_past")).toBeNull();

    const dropdownBtn = screen.getByTestId("history-dropdown-goal_archived_past");
    expect(dropdownBtn.getAttribute("aria-expanded")).toBe("false");
    expect(dropdownBtn.textContent).toContain("Afficher le graphe");

    // Clic sur le menu déroulant -> le graphe de l'historique se déplie
    fireEvent.click(dropdownBtn);
    await waitFor(() => {
      expect(screen.getByTestId("goal-dag-goal_archived_past")).toBeDefined();
    });
    expect(dropdownBtn.getAttribute("aria-expanded")).toBe("true");
    expect(dropdownBtn.textContent).toContain("Masquer le graphe");

    // Re-clic -> le graphe se referme
    fireEvent.click(dropdownBtn);
    await waitFor(() => {
      expect(screen.queryByTestId("goal-dag-goal_archived_past")).toBeNull();
    });
    vi.restoreAllMocks();
  });

  it("affiche le noeud HOCS (gemini-4-neon) et ouvre son inspecteur dédié", () => {
    expect(getAgentRoleMeta("hocs")).toEqual({ key: "hocs", label: "HOCS", icon: "shield" });
    expect(formatModelLabel("gemini-4-neon")).toBe("Gemini 4 Neon");

    const goal = buildSampleGoal({
      status: "verifying",
      current_phase: "Contrôle HOCS (gemini-4-neon)",
    });
    render(<GoalTrackerCard goal={goal} />);

    expect(screen.getAllByText("Audit HOCS").length).toBeGreaterThanOrEqual(1);
    const verifierNode = screen.getByTestId("dag-node-__verifier__");
    expect(verifierNode.textContent).toContain("HOCS");

    fireEvent.click(verifierNode);
    const inspector = screen.getByTestId("goal-node-inspector");
    expect(inspector.textContent).toContain("Head of Common Sense");
    expect(inspector.textContent).toContain("gemini-4-neon");
  });

  it("filtre les entrées goal_* hors des tâches legacy de ConfigPage et affiche un lien vers /goals", async () => {
    window.location.hash = "#autonomie";
    vi.spyOn(apiClient, "getAutonomyPolicy").mockResolvedValue({
      mode: "supervised",
      max_auto_risk: 2,
      allowed_domains: [],
      blocked_domains: [],
      allow_browser_in_untrusted: false,
      block_shell_in_untrusted: true,
      max_steps: 20,
      max_cost_usd: 1.0,
      emergency_stop: false,
    });
    const tasksSpy = vi.spyOn(apiClient, "getAutonomousTasks").mockResolvedValue([
      {
        id: "goal_unified_1",
        goal: "Objectif supervisé unifié",
        status: "running",
        iterations: 2,
        max_iterations: 0,
        tokens_used: 500,
        cost_usd: 0.002,
        current_step: "Audit HOCS",
        result_summary: "",
        error: null,
        notify_on_finish: true,
        created_at: "2026-11-30T12:00:00.000Z",
        started_at: "2026-11-30T12:00:00.000Z",
        finished_at: null,
      },
    ]);

    const qc1 = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const { unmount } = render(
      <QueryClientProvider client={qc1}>
        <ConfigPage />
      </QueryClientProvider>
    );

    await waitFor(() => {
      expect(tasksSpy).toHaveBeenCalled();
    });
    const goalsLink = await screen.findByRole("link", { name: /Objectifs/i });
    expect(goalsLink.getAttribute("href")).toBe("/goals");
    expect(screen.queryByText(/Objectif supervisé unifié/)).toBeNull();
    unmount();

    tasksSpy.mockResolvedValue([
      {
        id: "goal_unified_1",
        goal: "Objectif supervisé unifié",
        status: "running",
        iterations: 2,
        max_iterations: 0,
        tokens_used: 500,
        cost_usd: 0.002,
        current_step: "Audit HOCS",
        result_summary: "",
        error: null,
        notify_on_finish: true,
        created_at: "2026-11-30T12:00:00.000Z",
        started_at: "2026-11-30T12:00:00.000Z",
        finished_at: null,
      },
      {
        id: "task_legacy_9",
        goal: "Ancienne routine legacy",
        status: "completed",
        iterations: 3,
        max_iterations: 10,
        tokens_used: 800,
        cost_usd: 0.004,
        current_step: "Terminé",
        result_summary: "OK",
        error: null,
        notify_on_finish: true,
        created_at: "2026-11-29T12:00:00.000Z",
        started_at: "2026-11-29T12:00:00.000Z",
        finished_at: "2026-11-29T12:01:00.000Z",
      },
    ]);

    const qc2 = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc2}>
        <ConfigPage />
      </QueryClientProvider>
    );

    expect(await screen.findByText(/Ancienne routine legacy/)).toBeDefined();
    expect(screen.queryByText(/Objectif supervisé unifié/)).toBeNull();

    window.location.hash = "";
    vi.restoreAllMocks();
  });
});
