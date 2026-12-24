import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { apiClient } from "../api/client";
import { GoalTrackerCard } from "../components/GoalTrackerCard";
import {
  CEO_ORCHESTRATOR_NODE_ID,
  GENERAL_SUBAGENT_NODE_ID,
  HEARTBEAT_ORCHESTRATOR_NODE_ID,
  MAIN_AGENT_NODE_ID,
  TRADING_ORCHESTRATOR_NODE_ID,
  computeAgentScene,
} from "../lib/agentScene";
import {
  ORCHESTRATOR_NODE_ID,
  VERIFIER_NODE_ID,
  buildCubicBezierPath,
  computeGoalTopology,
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
    wake_at: null,
    sleep_reason: null,
    pivot_count: 0,
    autonomy_scope: null,
    revenue_oracle: null,
    mission_config: null,
    pending_secret_request: null,
    notify_on_finish: true,
    subtasks: [
      {
        id: "sub_a",
        goal_id: goalId,
        title: "Analyser le buffer PCM",
        description: "Audit complet des tailles de trames PCM.",
        instructions: "Inspecter les tailles de trames PCM 20ms.",
        done_when: "",
        role_profile: "research",
        assigned_model: "gemini-4-argon",
        depends_on: [],
        status: "completed",
        attempt: 1,
        max_attempts: 3,
        result: "Trames 20ms optimales identifiées.",
        handoff: null,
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
        done_when: "",
        role_profile: "coder",
        assigned_model: "deepseek/deepseek-v4.1-flash-1017",
        depends_on: [],
        status: "running",
        attempt: 2,
        max_attempts: 3,
        result: "",
        handoff: null,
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
        done_when: "",
        role_profile: "verifier",
        assigned_model: "gemini-4-argon",
        depends_on: ["sub_a", "sub_b"],
        status: "pending",
        attempt: 0,
        max_attempts: 2,
        result: "",
        handoff: null,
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

  it("génère des chemins SVG Bézier cubiques et la géométrie unifiée agentScene", () => {
    const horiz = buildCubicBezierPath({ x: 10, y: 20 }, { x: 110, y: 80 }, "horizontal");
    const vert = buildCubicBezierPath({ x: 50, y: 10 }, { x: 90, y: 130 }, "vertical");
    expect(horiz.startsWith("M 10 20 C ")).toBe(true);
    expect(vert.startsWith("M 50 10 C ")).toBe(true);

    const scene = computeAgentScene({
      models: [],
      sensors: [],
      sphereState: "idle",
      wsConnected: true,
      voiceMode: "off",
      thinkingMode: "auto",
      pendingTools: {},
      alerts: [],
      focusGoal: buildSampleGoal(),
      liveSubagents: {},
      mcpServers: [],
      autonomyPolicy: null,
    });
    expect(scene.nodesById[MAIN_AGENT_NODE_ID]).toBeDefined();
    expect(scene.nodesById[ORCHESTRATOR_NODE_ID]).toBeDefined();
    expect(scene.nodesById[VERIFIER_NODE_ID]).toBeDefined();
  });

  it("affiche la carte unifiée sur GoalsPage, ouvre le détail dans SidePanel et permet de naviguer", async () => {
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
    vi.spyOn(apiClient, "getGoals").mockResolvedValue([goal]);

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <GoalsPage />
      </QueryClientProvider>
    );

    const map = await screen.findByTestId("agent-map");
    expect(map).toBeDefined();

    const subBPoint = await screen.findByTestId("dag-node-sub_b");
    fireEvent.click(subBPoint);
    const inspector = await screen.findByTestId("goal-node-inspector");
    expect(inspector.textContent).toContain("cargo_check");
    expect(inspector.textContent).toContain(
      "Implémentation sans allocation dynamique sur le thread temps réel."
    );
    expect(inspector.textContent).toContain("Vérification");

    const downstreamChip = within(inspector).getByRole("button", {
      name: /Vérification/i,
    });
    fireEvent.click(downstreamChip);
    await waitFor(() => {
      expect(screen.getByTestId("goal-node-inspector").textContent).toContain(
        "Mesure du jitter bout en bout après intégration."
      );
    });
    vi.restoreAllMocks();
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

  it("affiche uniquement l'objectif actif sur GoalsPage et ouvre l'historique en lecture seule", async () => {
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

    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });

    render(
      <QueryClientProvider client={queryClient}>
        <GoalsPage />
      </QueryClientProvider>
    );

    await waitFor(() => {
      expect(screen.getByTestId("active-goal-stage")).toBeDefined();
    });
    expect(screen.queryByText("Migrer les schémas SQLite")).toBeNull();

    const historyBtn = screen.getByTestId("goal-history-button");
    expect(historyBtn.textContent).toContain("Historique");
    expect(historyBtn.textContent).toContain("1");
    fireEvent.click(historyBtn);

    const drawer = await screen.findByTestId("goal-history-drawer");
    expect(within(drawer).getByText("Migrer les schémas SQLite")).toBeDefined();

    fireEvent.click(screen.getByTestId("history-open-goal_archived_past"));
    const archiveBanner = await screen.findByTestId("archive-readonly-banner");
    expect(archiveBanner.textContent).toContain("Archive en lecture seule");
    expect(screen.queryByPlaceholderText(/Envoyer une consigne/i)).toBeNull();

    fireEvent.click(within(archiveBanner).getByRole("button", { name: /Revenir au direct/i }));
    await waitFor(() => {
      expect(screen.queryByTestId("archive-readonly-banner")).toBeNull();
    });
    vi.restoreAllMocks();
  });

  it("affiche le noeud HOCS (gemini-4-neon) sur la carte unifiée et ouvre son inspecteur", async () => {
    expect(getAgentRoleMeta("hocs")).toEqual({ key: "hocs", label: "HOCS", icon: "shield" });
    expect(formatModelLabel("gemini-4-neon")).toBe("Gemini 4 Neon");

    const goal = buildSampleGoal({
      status: "verifying",
      current_phase: "Contrôle HOCS (gemini-4-neon)",
    });
    vi.spyOn(apiClient, "getGoals").mockResolvedValue([goal]);
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <GoalsPage />
      </QueryClientProvider>
    );

    const verifierNode = await screen.findByTestId("dag-node-__verifier__");
    expect(verifierNode.textContent).toContain("Vérification");

    fireEvent.click(verifierNode);
    const inspector = await screen.findByTestId("goal-node-inspector");
    expect(inspector.textContent).toContain("Contrôle le résultat avant de te le rendre.");
    expect(inspector.textContent).toContain("Gemini 4 Neon");
    vi.restoreAllMocks();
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
    const goalsLink = await screen.findByRole("link", { name: /Agents/i });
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

  it("construit la scène unifiée centrée sur l'agent principal avec états actifs, en veille colorés et inactifs grisés", () => {
    const scene = computeAgentScene({
      models: [
        {
          role: "agent",
          model: "gemini-4-hydrogen",
          provider: "gemini",
          fallback: [],
          thinking_mode: "auto",
          supports_vision: true,
          supports_tools: true,
        },
        {
          role: "orchestrator",
          model: "gemini-4-argon",
          provider: "gemini",
          fallback: [],
          thinking_mode: "auto",
          supports_vision: false,
          supports_tools: true,
        },
        {
          role: "memory",
          model: "deepseek/deepseek-v4.1-flash-1017",
          provider: "openrouter",
          fallback: [],
          thinking_mode: "auto",
          supports_vision: false,
          supports_tools: false,
        },
        {
          role: "vision",
          model: "gemini-4-carbon",
          provider: "gemini",
          fallback: [],
          thinking_mode: "auto",
          supports_vision: true,
          supports_tools: false,
        },
      ],
      sensors: [
        { sensor: "screen", active: true, paused: false, detail: "Capture à la demande" },
        { sensor: "mic", active: false, paused: true, detail: "Micro en pause" },
        { sensor: "camera", active: false, paused: true, detail: "Caméra en pause" },
      ],
      sphereState: "idle",
      wsConnected: true,
      voiceMode: "off",
      thinkingMode: "auto",
      pendingTools: {},
      alerts: [],
      focusGoal: null,
      liveSubagents: {},
      mcpServers: [],
      autonomyPolicy: null,
    });

    expect(scene.nodesById[MAIN_AGENT_NODE_ID].availability).toBe("potential");
    expect(scene.nodesById["agent:memory"].availability).toBe("potential");
    expect(scene.nodesById["agent:vision"].availability).toBe("potential");
    expect(scene.nodesById["agent:voice"].availability).toBe("inactive");
    expect(scene.nodesById["agent:mcp"].availability).toBe("inactive");
    expect(scene.nodesById[ORCHESTRATOR_NODE_ID].availability).toBe("potential");
    expect(scene.nodesById["subrole:research"].availability).toBe("potential");

    expect(
      scene.edges.some((e) => e.fromId === MAIN_AGENT_NODE_ID && e.toId === ORCHESTRATOR_NODE_ID)
    ).toBe(true);
    expect(
      scene.edges.some((e) => e.fromId === ORCHESTRATOR_NODE_ID && e.toId === "subrole:coder")
    ).toBe(true);
  });

  it("affiche la carte unifiée sur la page de base de GoalsPage et ouvre l'inspecteur dans SidePanel", async () => {
    vi.spyOn(apiClient, "getGoals").mockResolvedValue([]);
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
      {
        role: "orchestrator",
        model: "gemini-4-argon",
        provider: "gemini",
        fallback: [],
        thinking_mode: "auto",
        supports_vision: false,
        supports_tools: true,
      },
      {
        role: "memory",
        model: "deepseek/deepseek-v4.1-flash-1017",
        provider: "openrouter",
        fallback: [],
        thinking_mode: "auto",
        supports_vision: false,
        supports_tools: false,
      },
    ]);
    vi.spyOn(apiClient, "getMcpServers").mockResolvedValue([]);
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

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <GoalsPage />
      </QueryClientProvider>
    );

    const map = await screen.findByTestId("agent-map");
    expect(map).toBeDefined();
    expect(screen.queryByRole("button", { name: /Nouvel objectif|Lancer/i })).toBeNull();

    const mainNode = screen.getByTestId(`dag-node-${MAIN_AGENT_NODE_ID}`);
    const memoryNode = screen.getByTestId("dag-node-agent:memory");
    const mcpNode = screen.getByTestId("dag-node-agent:mcp");

    expect(mainNode.getAttribute("data-state")).toBe("ready");
    await waitFor(() => {
      expect(memoryNode.getAttribute("data-state")).toBe("ready");
    });
    expect(mcpNode.getAttribute("data-state")).toBe("unconfigured");

    fireEvent.click(memoryNode);
    const inspector = await screen.findByTestId("goal-node-inspector");
    expect(inspector.textContent).toContain("Mémoire");
    expect(inspector.textContent).toContain("Prêt");

    vi.restoreAllMocks();
  });

  it("affiche tous les orchestrateurs actifs au milieu en mode direct et une seule session en mode historique", () => {
    const g1 = buildSampleGoal({
      id: "goal_multi_1",
      title: "Objectif Alpha",
      status: "running",
      subtasks: [
        {
          id: "sub_1",
          goal_id: "goal_multi_1",
          title: "Recherche Alpha",
          role_profile: "research",
          description: "",
          instructions: "",
          done_when: "",
          depends_on: [],
          status: "running",
          assigned_model: "gemini-4-argon",
          attempt: 1,
          max_attempts: 2,
          result: "",
          handoff: null,
          error: null,
          runs: [],
          created_at: "2026-12-02T10:00:00Z",
          updated_at: "2026-12-02T10:00:00Z",
        },
      ],
    });
    const g2 = buildSampleGoal({
      id: "goal_multi_2",
      title: "Objectif Beta",
      status: "running",
      subtasks: [
        {
          id: "sub_2",
          goal_id: "goal_multi_2",
          title: "Code Beta",
          role_profile: "coder",
          description: "",
          instructions: "",
          done_when: "",
          depends_on: [],
          status: "running",
          assigned_model: "gemini-4-argon",
          attempt: 1,
          max_attempts: 2,
          result: "",
          handoff: null,
          error: null,
          runs: [],
          created_at: "2026-12-02T10:00:00Z",
          updated_at: "2026-12-02T10:00:00Z",
        },
      ],
    });

    const multiScene = computeAgentScene({
      models: [],
      sensors: [],
      sphereState: "idle",
      wsConnected: true,
      voiceMode: "off",
      thinkingMode: "auto",
      pendingTools: {},
      alerts: [],
      focusGoal: g1,
      activeGoals: [g1, g2],
      liveSubagents: {},
      mcpServers: [],
      autonomyPolicy: null,
    });
    const orchNodes = multiScene.nodes.filter((n) => n.kind === "orchestrator");
    expect(orchNodes.length).toBe(6);
    const activeGoalOrchs = orchNodes.filter(
      (n) =>
        n.id !== CEO_ORCHESTRATOR_NODE_ID &&
        n.id !== HEARTBEAT_ORCHESTRATOR_NODE_ID &&
        n.id !== TRADING_ORCHESTRATOR_NODE_ID &&
        n.id !== GENERAL_SUBAGENT_NODE_ID
    );
    expect(activeGoalOrchs.length).toBe(2);

    // En mode historique (pas d'activeGoals passé), une seule session objectif est affichée (+ Heartbeat & TraderBot)
    const historyScene = computeAgentScene({
      models: [],
      sensors: [],
      sphereState: "idle",
      wsConnected: true,
      voiceMode: "off",
      thinkingMode: "auto",
      pendingTools: {},
      alerts: [],
      focusGoal: g1,
      liveSubagents: {},
      mcpServers: [],
      autonomyPolicy: null,
    });
    const historyGoalOrchs = historyScene.nodes.filter(
      (n) =>
        n.kind === "orchestrator" &&
        n.id !== CEO_ORCHESTRATOR_NODE_ID &&
        n.id !== HEARTBEAT_ORCHESTRATOR_NODE_ID &&
        n.id !== TRADING_ORCHESTRATOR_NODE_ID &&
        n.id !== GENERAL_SUBAGENT_NODE_ID
    );
    expect(historyGoalOrchs.length).toBe(1);
    expect(historyScene.nodesById[CEO_ORCHESTRATOR_NODE_ID]).toBeDefined();
    expect(historyScene.nodesById[HEARTBEAT_ORCHESTRATOR_NODE_ID]).toBeDefined();
    expect(historyScene.nodesById[TRADING_ORCHESTRATOR_NODE_ID]).toBeDefined();
    expect(historyScene.nodesById[GENERAL_SUBAGENT_NODE_ID]).toBeDefined();
  });

  it("garde un objectif récemment terminé (< 5 min) grisé puis le masque après expiration", async () => {
    const justFinishedGoal = buildSampleGoal({
      id: "goal_just_finished",
      title: "Audit Heartbeat terminé",
      status: "completed",
      progress_pct: 100,
      finished_at: new Date().toISOString(),
    });
    const completedScene = computeAgentScene({
      models: [],
      sensors: [],
      sphereState: "idle",
      wsConnected: true,
      voiceMode: "off",
      thinkingMode: "auto",
      pendingTools: {},
      alerts: [],
      focusGoal: justFinishedGoal,
      activeGoals: [justFinishedGoal],
      liveSubagents: {},
      mcpServers: [],
      autonomyPolicy: null,
    });
    expect(completedScene.nodesById[ORCHESTRATOR_NODE_ID].availability).toBe("inactive");

    vi.spyOn(apiClient, "getGoals").mockResolvedValue([justFinishedGoal]);

    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });

    render(
      <QueryClientProvider client={queryClient}>
        <GoalsPage />
      </QueryClientProvider>
    );

    const stage = await screen.findByTestId("active-goal-stage");
    expect(stage.textContent).toContain("Audit Heartbeat terminé");
    expect(stage.textContent).toContain("Accompli");
    expect(screen.queryByPlaceholderText(/Envoyer une consigne/i)).toBeNull();
    vi.restoreAllMocks();
  });

  it("donne au CEO un orchestrateur dédié sans le relier à l'orchestrateur principal", () => {
    const ceoVentureGoal = buildSampleGoal({
      id: "goal_ceo_venture",
      title: "Micro-SaaS Venture",
      goal: "[VENTURE STUDIO - BRIEF CEO]\nProjet : Micro-SaaS Venture",
      status: "running",
      progress_pct: 40,
    });

    const scene = computeAgentScene({
      models: [
        {
          role: "orchestrator",
          model: "gemini-4-argon",
          provider: "gemini",
          fallback: [],
          thinking_mode: "low",
          supports_vision: false,
          supports_tools: true,
        },
      ],
      sensors: [],
      sphereState: "idle",
      wsConnected: true,
      voiceMode: "off",
      thinkingMode: "auto",
      pendingTools: {},
      alerts: [],
      focusGoal: ceoVentureGoal,
      activeGoals: [ceoVentureGoal],
      liveSubagents: {},
      mcpServers: [],
      autonomyPolicy: null,
    });

    const dedicatedCeoOrchId = `${ceoVentureGoal.id}::${ORCHESTRATOR_NODE_ID}`;
    expect(scene.nodesById[dedicatedCeoOrchId]).toBeDefined();
    expect(scene.nodesById[dedicatedCeoOrchId].label).toBe("Orchestrateur CEO");
    expect(scene.nodesById[ORCHESTRATOR_NODE_ID]).toBeDefined();
    expect(scene.nodesById[ORCHESTRATOR_NODE_ID].availability).toBe("potential");

    expect(
      scene.edges.some(
        (e) => e.fromId === CEO_ORCHESTRATOR_NODE_ID && e.toId === dedicatedCeoOrchId
      )
    ).toBe(true);
    expect(
      scene.edges.some(
        (e) => e.fromId === CEO_ORCHESTRATOR_NODE_ID && e.toId === ORCHESTRATOR_NODE_ID
      )
    ).toBe(false);
  });
});
