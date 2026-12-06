import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { GraphCanvas } from "../components/agent-map/GraphCanvas";
import { SidePanel } from "../components/agent-map/SidePanel";
import {
  GENERAL_SUBAGENT_NODE_ID,
  HEARTBEAT_ORCHESTRATOR_NODE_ID,
  MAIN_AGENT_NODE_ID,
  TRADING_ORCHESTRATOR_NODE_ID,
  computeAgentScene,
  layoutAgentScene,
} from "../lib/agentScene";
import { ORCHESTRATOR_NODE_ID, VERIFIER_NODE_ID } from "../lib/goalTopology";
import type { GoalRecord, RoleModelConfig } from "../types/generated";

const SAMPLE_MODELS: RoleModelConfig[] = [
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
    role: "hocs",
    model: "gemini-4-neon",
    provider: "gemini",
    fallback: [],
    thinking_mode: "auto",
    supports_vision: false,
    supports_tools: false,
  },
];

function makeGoal(overrides: Partial<GoalRecord> = {}): GoalRecord {
  const now = "2026-12-02T12:00:00.000Z";
  return {
    id: "goal_scene_1",
    title: "Pipeline audio",
    goal: "Optimiser le pipeline audio",
    status: "running",
    success_criteria: ["Latence < 40ms", "Tests verts"],
    verified_criteria: ["Latence < 40ms"],
    orchestrator_model: "gemini-4-argon",
    allowed_models: ["gemini-4-argon"],
    tokens_used: 4200,
    cost_usd: 0.012,
    max_cost_usd: 1.5,
    progress_pct: 50,
    current_phase: "Vague 1",
    final_summary: "",
    pause_reason: null,
    notify_on_finish: true,
    subtasks: [
      {
        id: "sub_1",
        goal_id: "goal_scene_1",
        title: "Analyser PCM",
        description: "Audit PCM",
        instructions: "Inspecter PCM",
        role_profile: "research",
        assigned_model: "gemini-4-argon",
        depends_on: [],
        status: "completed",
        attempt: 1,
        max_attempts: 2,
        result: "OK",
        error: null,
        runs: [],
        created_at: now,
        updated_at: now,
      },
      {
        id: "sub_2",
        goal_id: "goal_scene_1",
        title: "Benchmarks",
        description: "Mesurer jitter",
        instructions: "Lancer bench",
        role_profile: "verifier",
        assigned_model: "gemini-4-argon",
        depends_on: ["sub_1"],
        status: "running",
        attempt: 1,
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
        goal_id: "goal_scene_1",
        ts: now,
        kind: "spawn",
        subtask_id: "sub_2",
        run_id: null,
        message: "Délégation des benchmarks temps réel.",
        metadata: {},
      },
    ],
    created_at: now,
    updated_at: now,
    finished_at: null,
    ...overrides,
  };
}

describe("agentScene & GraphCanvas unifiés", () => {
  it("place l'agent principal en (0,0), les vagues en colonnes et HOCS en bout de chaîne", () => {
    const scene = computeAgentScene({
      models: SAMPLE_MODELS,
      sensors: [{ sensor: "mic", active: false, paused: true, detail: "Pause" }],
      sphereState: "idle",
      wsConnected: true,
      voiceMode: "off",
      thinkingMode: "auto",
      pendingTools: {},
      alerts: [],
      focusGoal: makeGoal(),
      liveSubagents: {},
      mcpServers: [],
      autonomyPolicy: null,
    });

    expect(scene.nodesById["agent:voice"].availability).toBe("inactive");
    expect(scene.nodesById["agent:mcp"].availability).toBe("inactive");
    expect(scene.nodesById["agent:memory"].availability).toBe("potential");

    const laidOut = layoutAgentScene(scene);
    expect(laidOut.positionsById[MAIN_AGENT_NODE_ID].x).toBe(0);
    expect(laidOut.positionsById[MAIN_AGENT_NODE_ID].y).toBe(0);

    const orchX = laidOut.positionsById[ORCHESTRATOR_NODE_ID].x;
    const sub1X = laidOut.positionsById.sub_1.x;
    const sub2X = laidOut.positionsById.sub_2.x;
    const hocsX = laidOut.positionsById[VERIFIER_NODE_ID].x;
    expect(orchX).toBeGreaterThan(0);
    expect(sub1X).toBeGreaterThan(orchX);
    expect(sub2X).toBeGreaterThan(sub1X);
    expect(hocsX).toBeGreaterThan(sub2X);
  });

  it("affiche les profils en veille quand un objectif est en planification sans sous-tâches", () => {
    const scene = computeAgentScene({
      models: SAMPLE_MODELS,
      sensors: [],
      sphereState: "idle",
      wsConnected: true,
      voiceMode: "off",
      thinkingMode: "auto",
      pendingTools: {},
      alerts: [],
      focusGoal: makeGoal({ status: "planning", subtasks: [] }),
      liveSubagents: {},
      mcpServers: [],
      autonomyPolicy: null,
    });
    expect(scene.nodes.some((n) => n.id === "subrole:research")).toBe(true);
    expect(scene.nodesById[VERIFIER_NODE_ID]).toBeDefined();
  });

  it("supporte le zoom Ctrl+Molette, le clavier et le clic sur événement du Journal", () => {
    const goal = makeGoal();
    const scene = computeAgentScene({
      models: SAMPLE_MODELS,
      sensors: [],
      sphereState: "idle",
      wsConnected: true,
      voiceMode: "off",
      thinkingMode: "auto",
      pendingTools: {},
      alerts: [],
      focusGoal: goal,
      liveSubagents: {},
      mcpServers: [],
      autonomyPolicy: null,
    });
    const laidOut = layoutAgentScene(scene);
    const selectedCalls: Array<string | null> = [];

    render(
      <div>
        <GraphCanvas
          laidOut={laidOut}
          selectedId={null}
          onSelect={(id) => selectedCalls.push(id)}
        />
        <SidePanel
          open
          tab="journal"
          onTabChange={() => {}}
          onToggleOpen={() => {}}
          scene={scene}
          selectedNode={null}
          focusGoal={goal}
          onSelectAndFocus={(id) => selectedCalls.push(id)}
        />
      </div>
    );

    const app = screen.getByRole("application");
    fireEvent.wheel(app, { ctrlKey: true, deltaY: -120 });
    expect(screen.getByRole("button", { name: /^Zoom \d+%/i }).textContent).not.toBe("100%");

    fireEvent.keyDown(app, { key: "ArrowRight" });
    const focusedTestId = document.activeElement?.getAttribute("data-testid");
    expect(focusedTestId).toMatch(/^dag-node-/);
    expect(focusedTestId).not.toBe(`dag-node-${MAIN_AGENT_NODE_ID}`);

    fireEvent.click(screen.getByText("Délégation des benchmarks temps réel."));
    expect(selectedCalls).toContain("sub_2");
  });

  it("affiche l'Orchestrateur Heartbeat en veille sur la carte Agents", () => {
    const scene = computeAgentScene({
      models: SAMPLE_MODELS,
      sensors: [],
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
      heartbeatStatus: {
        ok: true,
        default_env: "prod",
        watch_enabled: true,
        repo_path: "/home/tom/Documents/projets/heartbeat",
        domains: ["ops", "business", "engineering", "growth_support", "full_audit"],
        environments: {
          prod: { configured: true, has_web: true, has_supabase: true, url: "https://hb.example.com" },
          local: { configured: false, has_web: false, has_supabase: false, url: null },
        },
      },
    });
    expect(scene.nodesById[HEARTBEAT_ORCHESTRATOR_NODE_ID]).toBeDefined();
    expect(scene.nodesById[HEARTBEAT_ORCHESTRATOR_NODE_ID].label).toBe("Orchestrateur Heartbeat");
    expect(scene.nodesById["subrole:heartbeat_ops"]).toBeDefined();

    const laidOut = layoutAgentScene(scene);
    const hbPos = laidOut.positionsById[HEARTBEAT_ORCHESTRATOR_NODE_ID];
    const orchPos = laidOut.positionsById[ORCHESTRATOR_NODE_ID];
    expect(Math.hypot(hbPos.x, hbPos.y)).toBeGreaterThan(0);
    expect(Math.hypot(hbPos.x, hbPos.y)).toBeCloseTo(Math.hypot(orchPos.x, orchPos.y), 1);
    expect(hbPos.x !== orchPos.x || hbPos.y !== orchPos.y).toBe(true);
  });

  it("filtre le Journal sur le sous-agent sélectionné uniquement", () => {
    const now = "2026-12-02T12:00:00.000Z";
    const goal = makeGoal({
      events: [
        {
          id: "ev_sub1",
          goal_id: "goal_scene_1",
          ts: now,
          kind: "spawn",
          subtask_id: "sub_1",
          run_id: null,
          message: "Analyse PCM lancée.",
          metadata: {},
        },
        {
          id: "ev_sub2",
          goal_id: "goal_scene_1",
          ts: now,
          kind: "spawn",
          subtask_id: "sub_2",
          run_id: null,
          message: "Benchmarks lancés.",
          metadata: {},
        },
      ],
    });
    const scene = computeAgentScene({
      models: SAMPLE_MODELS,
      sensors: [],
      sphereState: "idle",
      wsConnected: true,
      voiceMode: "off",
      thinkingMode: "auto",
      pendingTools: {},
      alerts: [],
      focusGoal: goal,
      liveSubagents: {},
      mcpServers: [],
      autonomyPolicy: null,
    });

    render(
      <SidePanel
        open
        tab="journal"
        onTabChange={() => {}}
        onToggleOpen={() => {}}
        scene={scene}
        selectedNode={scene.nodesById.sub_1}
        focusGoal={goal}
        onSelectAndFocus={() => {}}
      />
    );

    expect(screen.getByText("Analyse PCM lancée.")).toBeDefined();
    expect(screen.queryByText("Benchmarks lancés.")).toBeNull();
  });

  it("garde l'Orchestrateur Heartbeat visible même quand un objectif général est actif", () => {
    const goal = makeGoal();
    const scene = computeAgentScene({
      models: SAMPLE_MODELS,
      sensors: [],
      sphereState: "idle",
      wsConnected: true,
      voiceMode: "off",
      thinkingMode: "auto",
      pendingTools: {},
      alerts: [],
      focusGoal: goal,
      activeGoals: [goal],
      liveSubagents: {},
      mcpServers: [],
      autonomyPolicy: null,
    });

    expect(scene.nodesById[ORCHESTRATOR_NODE_ID]).toBeDefined();
    expect(scene.nodesById[HEARTBEAT_ORCHESTRATOR_NODE_ID]).toBeDefined();
    expect(scene.nodesById[HEARTBEAT_ORCHESTRATOR_NODE_ID].label).toBe("Orchestrateur Heartbeat");
    expect(scene.nodesById["subrole:heartbeat_ops"]).toBeDefined();

    const laidOut = layoutAgentScene(scene);
    const orchPos = laidOut.positionsById[ORCHESTRATOR_NODE_ID];
    const hbPos = laidOut.positionsById[HEARTBEAT_ORCHESTRATOR_NODE_ID];
    expect(Math.hypot(orchPos.x, orchPos.y)).toBeGreaterThan(0);
    expect(Math.hypot(hbPos.x, hbPos.y)).toBeCloseTo(Math.hypot(orchPos.x, orchPos.y), 1);
    expect(hbPos.x !== orchPos.x || hbPos.y !== orchPos.y).toBe(true);

    // Tous les orchestrateurs sont bien liés à l'agent conversationnel principal
    const orchNodes = scene.nodes.filter((n) => n.kind === "orchestrator");
    for (const orch of orchNodes) {
      expect(
        laidOut.edges.some(
          (e) => e.edge.fromId === MAIN_AGENT_NODE_ID && e.edge.toId === orch.id
        )
      ).toBe(true);
    }
  });

  it("garde l'Orchestrateur central visible en veille quand seul un objectif Heartbeat est actif", () => {
    const hbGoal = makeGoal({
      id: "goal_hb_1",
      title: "Audit Heartbeat",
      goal: "[ORCHESTRATEUR SAAS HEARTBEAT] Vérifier la santé de prod.",
    });
    const scene = computeAgentScene({
      models: SAMPLE_MODELS,
      sensors: [],
      sphereState: "idle",
      wsConnected: true,
      voiceMode: "off",
      thinkingMode: "auto",
      pendingTools: {},
      alerts: [],
      focusGoal: hbGoal,
      activeGoals: [hbGoal],
      liveSubagents: {},
      mcpServers: [],
      autonomyPolicy: null,
    });

    const hbOrchId = `${hbGoal.id}::${ORCHESTRATOR_NODE_ID}`;
    expect(scene.nodesById[hbOrchId]).toBeDefined();
    expect(scene.nodesById[hbOrchId].label).toBe("Orchestrateur Heartbeat");
    expect(scene.nodesById[ORCHESTRATOR_NODE_ID]).toBeDefined();
    expect(scene.nodesById[ORCHESTRATOR_NODE_ID].label).toBe("Orchestrateur");
    expect(scene.nodesById["subrole:coder"]).toBeDefined();

    const laidOut = layoutAgentScene(scene);
    const hbOrchPos = laidOut.positionsById[hbOrchId];
    const orchPos = laidOut.positionsById[ORCHESTRATOR_NODE_ID];
    expect(hbOrchPos.x !== orchPos.x || hbOrchPos.y !== orchPos.y).toBe(true);
  });

  it("affiche l'Agent TraderBot et son sous-agent Résultats & Alertes sur la carte Agents", () => {
    const scene = computeAgentScene({
      models: SAMPLE_MODELS,
      sensors: [],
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
      tradingStatus: {
        ok: true,
        configured: true,
        webhook_configured: true,
        state_dir: "/home/tom/Documents/trader/state",
        state: { equity: 10450 },
        latest_active_cycle: { session_date: "2026-12-03", orders: [{ symbol: "AAPL" }] },
      },
    });

    expect(scene.nodesById[TRADING_ORCHESTRATOR_NODE_ID]).toBeDefined();
    expect(scene.nodesById[TRADING_ORCHESTRATOR_NODE_ID].label).toBe("Agent TraderBot");
    expect(scene.nodesById["subrole:trading_reports"]).toBeDefined();

    const laidOut = layoutAgentScene(scene);
    expect(
      laidOut.edges.some(
        (e) =>
          e.edge.fromId === MAIN_AGENT_NODE_ID && e.edge.toId === TRADING_ORCHESTRATOR_NODE_ID
      )
    ).toBe(true);
    expect(scene.nodesById[GENERAL_SUBAGENT_NODE_ID]).toBeDefined();
    expect(scene.nodesById[GENERAL_SUBAGENT_NODE_ID].label).toBe("Sous-agent Général");
    expect(
      laidOut.edges.some(
        (e) =>
          e.edge.fromId === MAIN_AGENT_NODE_ID && e.edge.toId === GENERAL_SUBAGENT_NODE_ID
      )
    ).toBe(true);
  });

  it("affiche la tâche actuelle en haut et l'historique all-time dans le Journal d'un sous-agent", () => {
    const oldGoal = makeGoal({
      id: "goal_old_1",
      title: "Audit précédent",
      status: "completed",
      subtasks: [
        {
          id: "old_sub_research",
          goal_id: "goal_old_1",
          title: "Veille historique",
          description: "Ancienne veille",
          instructions: "Chercher docs",
          role_profile: "research",
          assigned_model: "gemini-4-argon",
          depends_on: [],
          status: "completed",
          attempt: 1,
          max_attempts: 2,
          result: "OK",
          error: null,
          runs: [],
          created_at: "2026-12-01T10:00:00.000Z",
          updated_at: "2026-12-01T10:05:00.000Z",
        },
        {
          id: "old_sub_coder",
          goal_id: "goal_old_1",
          title: "Patch ancien",
          description: "Ancien patch",
          instructions: "Patcher",
          role_profile: "coder",
          assigned_model: "gemini-4-argon",
          depends_on: [],
          status: "completed",
          attempt: 1,
          max_attempts: 2,
          result: "OK",
          error: null,
          runs: [],
          created_at: "2026-12-01T10:00:00.000Z",
          updated_at: "2026-12-01T10:05:00.000Z",
        },
      ],
      events: [
        {
          id: "ev_old_research",
          goal_id: "goal_old_1",
          ts: "2026-12-01T10:01:00.000Z",
          kind: "complete",
          subtask_id: "old_sub_research",
          run_id: null,
          message: "Veille historique terminée.",
          metadata: {},
        },
        {
          id: "ev_old_coder",
          goal_id: "goal_old_1",
          ts: "2026-12-01T10:02:00.000Z",
          kind: "complete",
          subtask_id: "old_sub_coder",
          run_id: null,
          message: "Patch ancien terminé.",
          metadata: {},
        },
      ],
    });

    const activeGoal = makeGoal({
      id: "goal_active_1",
      title: "Mission en cours",
      status: "running",
      subtasks: [
        {
          id: "active_sub_research",
          goal_id: "goal_active_1",
          title: "Exploration temps réel",
          description: "Inspecte le module réseau.",
          instructions: "Lire server.py",
          role_profile: "research",
          assigned_model: "gemini-4-argon",
          depends_on: [],
          status: "running",
          attempt: 1,
          max_attempts: 2,
          result: "",
          error: null,
          runs: [],
          created_at: "2026-12-03T12:00:00.000Z",
          updated_at: "2026-12-03T12:01:00.000Z",
        },
      ],
      events: [
        {
          id: "ev_active_research",
          goal_id: "goal_active_1",
          ts: "2026-12-03T12:00:30.000Z",
          kind: "spawn",
          subtask_id: "active_sub_research",
          run_id: null,
          message: "Exploration temps réel lancée.",
          metadata: {},
        },
      ],
    });

    // Scénario 1 : sous-agent standby (subrole:research) avec une tâche active dans activeGoal + un historique dans oldGoal
    const standbyScene = computeAgentScene({
      models: SAMPLE_MODELS,
      sensors: [],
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

    render(
      <SidePanel
        open
        tab="journal"
        onTabChange={() => {}}
        onToggleOpen={() => {}}
        scene={standbyScene}
        selectedNode={standbyScene.nodesById["subrole:research"]}
        focusGoal={null}
        allGoals={[activeGoal, oldGoal]}
        onSelectAndFocus={() => {}}
      />
    );

    const currentTaskBox = screen.getByTestId("subagent-current-task");
    expect(currentTaskBox.textContent).toContain("Tâche actuelle");
    expect(currentTaskBox.textContent).toContain("Exploration temps réel");
    expect(screen.getByText("Exploration temps réel lancée.")).toBeDefined();
    expect(screen.getByText("Veille historique terminée.")).toBeDefined();
    expect(screen.queryByText("Patch ancien terminé.")).toBeNull();
  });
});
