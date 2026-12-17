import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { GraphCanvas } from "../components/agent-map/GraphCanvas";
import { SidePanel } from "../components/agent-map/SidePanel";
import {
  GENERAL_SUBAGENT_NODE_ID,
  HEARTBEAT_ORCHESTRATOR_NODE_ID,
  MAIN_AGENT_NODE_ID,
  TIKTOK_AGENT_NODE_ID,
  TRADING_ORCHESTRATOR_NODE_ID,
  computeAgentScene,
  layoutAgentScene,
} from "../lib/agentScene";
import { ORCHESTRATOR_NODE_ID, VERIFIER_NODE_ID } from "../lib/goalTopology";
import { useJarvisStore } from "../store/useJarvisStore";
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

  it("tronque les consignes longues à 5 lignes avec Voir plus et affiche le taux de raisonnement à droite du modèle", () => {
    const longGoalText = [
      "Ligne 1 : inspecter le dépôt.",
      "Ligne 2 : corriger les routes API.",
      "Ligne 3 : ajouter les tests unitaires.",
      "Ligne 4 : compiler le frontend Vite.",
      "Ligne 5 : vérifier les logs uvicorn.",
      "Ligne 6 : déployer en production.",
    ].join("\n");

    const goal = makeGoal({
      goal: longGoalText,
      orchestrator_model: "gemini-4-argon",
    });

    const models: RoleModelConfig[] = [
      ...SAMPLE_MODELS.filter((m) => m.role !== "orchestrator"),
      {
        role: "orchestrator",
        model: "gemini-4-argon",
        provider: "gemini",
        fallback: [],
        thinking_mode: "low",
        supports_vision: true,
        supports_tools: true,
      },
    ];

    const scene = computeAgentScene({
      models,
      sensors: [],
      sphereState: "idle",
      wsConnected: true,
      voiceMode: "off",
      thinkingMode: "high",
      pendingTools: {},
      alerts: [],
      focusGoal: goal,
      liveSubagents: {},
      mcpServers: [],
      autonomyPolicy: null,
    });

    const orchNode = scene.nodesById["__orchestrator__"];
    render(
      <SidePanel
        open
        tab="details"
        onTabChange={() => {}}
        onToggleOpen={() => {}}
        scene={scene}
        selectedNode={orchNode}
        focusGoal={goal}
        onSelectAndFocus={() => {}}
      />
    );

    const thinkingTag = screen.getByTestId("agent-detail-thinking");
    expect(thinkingTag.textContent).toContain("Raisonnement · Léger");

    const reasonEl = screen.getByTestId("agent-detail-reason");
    expect(reasonEl.className).toContain("agent-detail__text--clamped");

    const moreBtn = screen.getByRole("button", { name: "Voir plus" });
    fireEvent.click(moreBtn);
    expect(reasonEl.className).not.toContain("agent-detail__text--clamped");
    expect(screen.getByRole("button", { name: "Voir moins" })).toBeDefined();
  });

  it("affiche pour HOCS la liste détaillée des critères avec leur statut Validé ou Non validé", () => {
    const goal = makeGoal({
      status: "verifying",
      success_criteria: ["Tests unitaires verts", "Build frontend sans erreur"],
      verified_criteria: ["Tests unitaires verts"],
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

    const hocsNode = scene.nodesById["__verifier__"];
    render(
      <SidePanel
        open
        tab="details"
        onTabChange={() => {}}
        onToggleOpen={() => {}}
        scene={scene}
        selectedNode={hocsNode}
        focusGoal={goal}
        onSelectAndFocus={() => {}}
      />
    );

    const criteriaBlock = screen.getByTestId("hocs-criteria-list");
    expect(criteriaBlock.textContent).toContain("Critères de validation (1/2)");
    expect(criteriaBlock.textContent).toContain("Tests unitaires verts");
    expect(criteriaBlock.textContent).toContain("Build frontend sans erreur");
    expect(criteriaBlock.textContent).toContain("Validé");
    expect(criteriaBlock.textContent).toContain("Non validé");
    expect(screen.queryByText("Critères validés")).toBeNull();
  });

  it("affiche toutes les tâches parallèles du Sous-agent Général dans Journal et Détails", () => {
    const liveSubagents = {
      sub_a: {
        goal_id: GENERAL_SUBAGENT_NODE_ID,
        subtask_id: "sub_a",
        run_id: "sub_a",
        title: "Audit des routes API",
        model: "deepseek/deepseek-v4.1-flash-1017",
        role_profile: "general_subagent",
        status: "running",
        iterations: 2,
        max_iterations: 10,
        cost_usd: 0.001,
        last_tool: "grep_files",
        error: null,
      },
      sub_b: {
        goal_id: GENERAL_SUBAGENT_NODE_ID,
        subtask_id: "sub_b",
        run_id: "sub_b",
        title: "Vérification du build mobile",
        model: "gemini-4-hydrogen",
        role_profile: "general_subagent",
        status: "running",
        iterations: 1,
        max_iterations: 10,
        cost_usd: 0.002,
        last_tool: "run_command",
        error: null,
      },
    };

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
      liveSubagents,
      mcpServers: [],
      autonomyPolicy: null,
    });

    const genNode = scene.nodesById[GENERAL_SUBAGENT_NODE_ID];
    expect(genNode).toBeDefined();
    expect(genNode.subtitle).toBe("2 tâches en parallèle");
    expect(genNode.detail.activeTasks).toHaveLength(2);

    const { rerender } = render(
      <SidePanel
        open
        tab="journal"
        onTabChange={() => {}}
        onToggleOpen={() => {}}
        scene={scene}
        selectedNode={genNode}
        focusGoal={null}
        liveSubagents={liveSubagents}
        onSelectAndFocus={() => {}}
      />
    );

    const currentBox = screen.getByTestId("subagent-current-task");
    expect(currentBox.textContent).toContain("Tâches actuelles (2)");
    expect(currentBox.textContent).toContain("Audit des routes API");
    expect(currentBox.textContent).toContain("grep_files");
    expect(currentBox.textContent).toContain("Vérification du build mobile");
    expect(currentBox.textContent).toContain("run_command");

    const journalList = screen.getByTestId("goal-journal-list");
    expect(journalList.textContent).toContain("Audit des routes API");
    expect(journalList.textContent).toContain("Vérification du build mobile");
    expect(journalList.textContent).not.toContain("Invalid Date");

    rerender(
      <SidePanel
        open
        tab="details"
        onTabChange={() => {}}
        onToggleOpen={() => {}}
        scene={scene}
        selectedNode={genNode}
        focusGoal={null}
        liveSubagents={liveSubagents}
        onSelectAndFocus={() => {}}
      />
    );

    const detailsTasks = screen.getByTestId("agent-active-tasks");
    expect(detailsTasks.textContent).toContain("Tâches en cours (2)");
    expect(detailsTasks.textContent).toContain("Audit des routes API");
    expect(detailsTasks.textContent).toContain("Vérification du build mobile");
  });

  it("anime la grille et le spotlight via transform GPU sans variables CSS héritées et déduplique setGoals", () => {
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

    const { container } = render(
      <GraphCanvas laidOut={laidOut} selectedId={null} onSelect={() => {}} />
    );

    const viewport = container.querySelector<HTMLElement>(".agent-map__viewport")!;
    const grid = container.querySelector<HTMLElement>(".agent-map__grid")!;
    const spotlight = container.querySelector<HTMLElement>(".agent-map__spotlight")!;
    Object.defineProperty(viewport, "getBoundingClientRect", {
      value: () => ({ left: 0, top: 0, width: 800, height: 600, right: 800, bottom: 600 }),
    });

    fireEvent.wheel(viewport, { ctrlKey: true, deltaY: -120, clientX: 400, clientY: 300 });
    expect(grid.style.transform).toContain("translate3d(");
    expect(viewport.style.getPropertyValue("--grid-x")).toBe("");
    expect(viewport.style.getPropertyValue("--grid-y")).toBe("");

    fireEvent(
      viewport,
      new MouseEvent("pointermove", { bubbles: true, clientX: 420, clientY: 310 })
    );
    expect(spotlight.style.transform).toContain("translate3d(160.0px, 50.0px, 0)");
    expect(viewport.style.getPropertyValue("--mouse-x")).toBe("");
    expect(viewport.style.getPropertyValue("--mouse-y")).toBe("");

    useJarvisStore.getState().setGoals([goal]);
    const goalsRef1 = useJarvisStore.getState().goals;
    const liveRef1 = useJarvisStore.getState().liveSubagents;
    useJarvisStore.getState().setGoals([makeGoal()]);
    expect(useJarvisStore.getState().goals).toBe(goalsRef1);
    expect(useJarvisStore.getState().liveSubagents).toBe(liveRef1);
  });
});

describe("nœud TikTok", () => {
  const base = {
    models: SAMPLE_MODELS,
    sensors: [],
    sphereState: "idle" as const,
    wsConnected: true,
    voiceMode: "off" as const,
    thinkingMode: "auto" as const,
    pendingTools: {},
    alerts: [],
    focusGoal: null,
    liveSubagents: {},
    mcpServers: [],
    autonomyPolicy: null,
  };

  it("apparaît avec le compte connecté quand les clés TikTok sont configurées", () => {
    const scene = computeAgentScene({
      ...base,
      tiktokStatus: {
        connected: true,
        open_id: "oid",
        display_name: "Noopie",
        client_configured: true,
        revoke_error: null,
      },
    });
    const node = scene.nodesById[TIKTOK_AGENT_NODE_ID];
    expect(node.label).toBe("TikTok");
    expect(node.availability).toBe("potential");
    expect(node.detail?.stats).toContainEqual({ label: "Compte", value: "Noopie" });
  });

  it("est inactif sans clé client TikTok", () => {
    const scene = computeAgentScene({
      ...base,
      tiktokStatus: {
        connected: false,
        open_id: null,
        display_name: null,
        client_configured: false,
        revoke_error: null,
      },
    });
    expect(scene.nodesById[TIKTOK_AGENT_NODE_ID].availability).toBe("inactive");
    expect(scene.nodesById[TIKTOK_AGENT_NODE_ID].detail?.stats).toContainEqual({
      label: "Compte",
      value: "Non connecté",
    });
  });
});
