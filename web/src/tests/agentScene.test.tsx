import { describe, expect, it } from "vitest";
import {
  GENERAL_SUBAGENT_NODE_ID,
  HEARTBEAT_ORCHESTRATOR_NODE_ID,
  MAIN_AGENT_NODE_ID,
  TIKTOK_AGENT_NODE_ID,
  TRADING_ORCHESTRATOR_NODE_ID,
  computeAgentScene,
} from "../lib/agentScene";
import { ORCHESTRATOR_NODE_ID } from "../lib/goalTopology";
import { useJarvisStore } from "../store/useJarvisStore";
import { baseInput, makeGoal } from "./fixtures/agentScene";
import { makeProject, makeRun } from "./fixtures/tiktokProjects";

describe("agentScene unifié", () => {
  it("calcule les disponibilités des capteurs, MCP et mémoire", () => {
    const scene = computeAgentScene({
      ...baseInput,
      sensors: [{ sensor: "mic", active: false, paused: true, detail: "Pause" }],
      focusGoal: makeGoal(),
    });

    expect(scene.nodesById["agent:voice"].availability).toBe("inactive");
    expect(scene.nodesById["agent:mcp"].availability).toBe("inactive");
    expect(scene.nodesById["agent:memory"].availability).toBe("potential");
  });

  it("affiche l'Orchestrateur Heartbeat en veille sur la carte Agents", () => {
    const scene = computeAgentScene({
      ...baseInput,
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
  });

  it("garde l'Orchestrateur Heartbeat visible même quand un objectif général est actif", () => {
    const goal = makeGoal();
    const scene = computeAgentScene({
      ...baseInput,
      focusGoal: goal,
      activeGoals: [goal],
    });

    expect(scene.nodesById[ORCHESTRATOR_NODE_ID]).toBeDefined();
    expect(scene.nodesById[HEARTBEAT_ORCHESTRATOR_NODE_ID]).toBeDefined();
    expect(scene.nodesById[HEARTBEAT_ORCHESTRATOR_NODE_ID].label).toBe("Orchestrateur Heartbeat");
    expect(scene.nodesById["subrole:heartbeat_ops"]).toBeDefined();

    const orchNodes = scene.nodes.filter((n) => n.kind === "orchestrator");
    for (const orch of orchNodes) {
      expect(
        scene.edges.some((e) => e.fromId === MAIN_AGENT_NODE_ID && e.toId === orch.id)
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
      ...baseInput,
      focusGoal: hbGoal,
      activeGoals: [hbGoal],
    });

    const hbOrchId = `${hbGoal.id}::${ORCHESTRATOR_NODE_ID}`;
    expect(scene.nodesById[hbOrchId]).toBeDefined();
    expect(scene.nodesById[hbOrchId].label).toBe("Orchestrateur Heartbeat");
    expect(scene.nodesById[hbOrchId].parentIds).toEqual([HEARTBEAT_ORCHESTRATOR_NODE_ID]);
    expect(scene.edges.filter((e) => e.toId === hbOrchId).map((e) => e.fromId)).toEqual([
      HEARTBEAT_ORCHESTRATOR_NODE_ID,
    ]);
    expect(scene.nodesById[HEARTBEAT_ORCHESTRATOR_NODE_ID]).toBeDefined();
    expect(scene.nodesById["subrole:heartbeat_ops"]).toBeDefined();
    expect(scene.nodesById[ORCHESTRATOR_NODE_ID]).toBeDefined();
    expect(scene.nodesById[ORCHESTRATOR_NODE_ID].label).toBe("Orchestrateur");
    expect(scene.nodesById["subrole:coder"]).toBeDefined();
  });

  it("affiche l'Agent TraderBot et son sous-agent Résultats & Alertes sur la carte Agents", () => {
    const scene = computeAgentScene({
      ...baseInput,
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
    expect(
      scene.edges.some(
        (e) => e.fromId === MAIN_AGENT_NODE_ID && e.toId === TRADING_ORCHESTRATOR_NODE_ID
      )
    ).toBe(true);
    expect(scene.nodesById[GENERAL_SUBAGENT_NODE_ID]).toBeDefined();
    expect(scene.nodesById[GENERAL_SUBAGENT_NODE_ID].label).toBe("Sous-agent Général");
    expect(
      scene.edges.some(
        (e) => e.fromId === MAIN_AGENT_NODE_ID && e.toId === GENERAL_SUBAGENT_NODE_ID
      )
    ).toBe(true);
  });

  it("déduplique setGoals dans le store Zustand", () => {
    const goal = makeGoal();
    useJarvisStore.getState().setGoals([goal]);
    const goalsRef1 = useJarvisStore.getState().goals;
    const liveRef1 = useJarvisStore.getState().liveSubagents;
    useJarvisStore.getState().setGoals([makeGoal()]);
    expect(useJarvisStore.getState().goals).toBe(goalsRef1);
    expect(useJarvisStore.getState().liveSubagents).toBe(liveRef1);
  });
});

describe("nœuds TikTok", () => {
  it("relie un sous-agent par projet à l'orchestrateur", () => {
    const run = makeRun({ status: "creating" });
    const scene = computeAgentScene({
      ...baseInput,
      tiktokProjects: [makeProject({ active_run: run }), makeProject({ id: "b", name: "Autre" })],
    });
    const studio = scene.nodesById[TIKTOK_AGENT_NODE_ID];
    const project = scene.nodesById["tiktok:project:blocky-studio"];
    expect(studio.availability).toBe("active");
    expect(project).toMatchObject({
      label: "Blocky Studio",
      projectId: "blocky-studio",
      status: "running",
      parentIds: [TIKTOK_AGENT_NODE_ID],
    });
    expect(scene.nodesById["tiktok:project:b"].status).toBe("pending");
    expect(scene.edges.map((e) => e.id)).toContain(`${TIKTOK_AGENT_NODE_ID}->${project.id}`);
  });

  it("reste visible sans projet, et absent tant que rien n'est chargé", () => {
    const empty = computeAgentScene({ ...baseInput, tiktokProjects: [] });
    expect(empty.nodesById[TIKTOK_AGENT_NODE_ID].availability).toBe("potential");
    const loading = computeAgentScene({ ...baseInput, tiktokProjects: null });
    expect(loading.nodesById[TIKTOK_AGENT_NODE_ID]).toBeUndefined();
  });
});
