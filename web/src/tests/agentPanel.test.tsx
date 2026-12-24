import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { AgentPanel } from "../components/agent-map/panel/AgentPanel";
import { computeDisplay } from "../lib/agentDisplay";
import {
  CEO_ORCHESTRATOR_NODE_ID,
  GENERAL_SUBAGENT_NODE_ID,
  HEARTBEAT_ORCHESTRATOR_NODE_ID,
  TIKTOK_AGENT_NODE_ID,
  computeAgentScene,
} from "../lib/agentScene";
import type { RoleModelConfig, VentureStudioOverview } from "../types/generated";
import { SAMPLE_MODELS, baseInput, makeGoal } from "./fixtures/agentScene";
import { makeProject } from "./fixtures/tiktokProjects";

function makeInput(overrides = {}) {
  return { ...baseInput, ...overrides };
}

function buildDisplay(scene: ReturnType<typeof computeAgentScene>, overrides = {}) {
  const input = makeInput(overrides);
  return computeDisplay(scene, {
    ...input,
    sources: {
      models: "ready",
      mcp: "ready",
      heartbeat: "ready",
      trading: "ready",
      tiktok: "ready",
      ventures: "ready",
    },
  });
}

function renderPanel(ui: React.ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>);
}

describe("AgentPanel", () => {
  it("place le focus sur Fermer à l'ouverture et affiche le journal global si selectedNode est null", () => {
    const goal = makeGoal();
    const scene = computeAgentScene(makeInput({ focusGoal: goal }));
    const display = buildDisplay(scene, { focusGoal: goal });

    renderPanel(
      <AgentPanel
        tab="details"
        onTabChange={() => {}}
        onClose={() => {}}
        scene={scene}
        display={display}
        selectedNode={null}
        focusGoal={goal}
        onSelectAndFocus={() => {}}
        spending={null}
        onToggleSpending={() => {}}
      />
    );

    const closeBtn = screen.getByRole("button", { name: "Fermer" });
    expect(document.activeElement).toBe(closeBtn);
    expect(screen.getByTestId("goal-journal-list")).toBeDefined();
    expect(screen.getByText("Historique global")).toBeDefined();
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
    const scene = computeAgentScene(makeInput({ focusGoal: goal }));
    const display = buildDisplay(scene, { focusGoal: goal });

    renderPanel(
      <AgentPanel
        tab="journal"
        onTabChange={() => {}}
        onClose={() => {}}
        scene={scene}
        display={display}
        selectedNode={scene.nodesById.sub_1}
        focusGoal={goal}
        onSelectAndFocus={() => {}}
        spending={null}
        onToggleSpending={() => {}}
      />
    );

    expect(screen.getByText("Analyse PCM lancée.")).toBeDefined();
    expect(screen.queryByText("Benchmarks lancés.")).toBeNull();
  });

  it("affiche tâche actuelle et historique pour un sous-agent même sans mission focalisée", () => {
    const now = "2026-12-02T12:00:00.000Z";
    const activeGoal = makeGoal({
      id: "g_act",
      title: "Veille active",
      status: "running",
      subtasks: [
        {
          id: "s_res",
          goal_id: "g_act",
          title: "Exploration temps réel",
          description: "Cherche des sources",
          instructions: "",
          done_when: "",
          role_profile: "research",
          depends_on: [],
          status: "running",
          assigned_model: "gemini-4-hydrogen",
          attempt: 1,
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
          id: "ev_act",
          goal_id: "g_act",
          ts: now,
          kind: "spawn",
          subtask_id: "s_res",
          run_id: null,
          message: "Exploration temps réel lancée.",
          metadata: {},
        },
      ],
    });
    const oldGoal = makeGoal({
      id: "g_old",
      title: "Ancienne veille",
      status: "completed",
      subtasks: [
        {
          id: "s_old_res",
          goal_id: "g_old",
          title: "Veille historique",
          description: "",
          instructions: "",
          done_when: "",
          role_profile: "research",
          depends_on: [],
          status: "completed",
          assigned_model: "gemini-4-argon",
          attempt: 1,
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
          id: "ev_old_res",
          goal_id: "g_old",
          ts: now,
          kind: "complete",
          subtask_id: "s_old_res",
          run_id: null,
          message: "Veille historique terminée.",
          metadata: {},
        },
        {
          id: "ev_old_code",
          goal_id: "g_old",
          ts: now,
          kind: "complete",
          subtask_id: "s_other",
          run_id: null,
          message: "Patch ancien terminé.",
          metadata: {},
        },
      ],
    });
    const standbyScene = computeAgentScene(makeInput({ focusGoal: null }));
    const display = buildDisplay(standbyScene, { focusGoal: null });

    renderPanel(
      <AgentPanel
        tab="journal"
        onTabChange={() => {}}
        onClose={() => {}}
        scene={standbyScene}
        display={display}
        selectedNode={standbyScene.nodesById["subrole:research"]}
        focusGoal={null}
        allGoals={[activeGoal, oldGoal]}
        onSelectAndFocus={() => {}}
        spending={null}
        onToggleSpending={() => {}}
      />
    );

    const currentTaskBox = screen.getByTestId("subagent-current-task");
    expect(currentTaskBox.textContent).toContain("Exploration temps réel");
    expect(screen.getByText("Exploration temps réel lancée.")).toBeDefined();
    expect(screen.getByText("Veille historique terminée.")).toBeDefined();
    expect(screen.queryByText("Patch ancien terminé.")).toBeNull();
  });

  it("tronque les consignes longues à 5 lignes avec Voir plus et met les détails techniques dans un accordéon replié", () => {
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

    const scene = computeAgentScene(makeInput({ models, focusGoal: goal, thinkingMode: "high" }));
    const display = buildDisplay(scene, { models, focusGoal: goal, thinkingMode: "high" });
    const orchNode = scene.nodesById["__orchestrator__"];

    const { container } = renderPanel(
      <AgentPanel
        tab="details"
        onTabChange={() => {}}
        onClose={() => {}}
        scene={scene}
        display={display}
        selectedNode={orchNode}
        focusGoal={goal}
        onSelectAndFocus={() => {}}
        spending={null}
        onToggleSpending={() => {}}
      />
    );

    // Ordre des sections : nom + statut, phrase de rôle, En ce moment, Relié à, Détails techniques
    const inspector = screen.getByTestId("goal-node-inspector");
    const htmlOrder = inspector.innerHTML;
    expect(htmlOrder.indexOf("En ce moment")).toBeLessThan(htmlOrder.indexOf("Relié à"));
    expect(htmlOrder.indexOf("Relié à")).toBeLessThan(htmlOrder.indexOf("Détails techniques"));

    // Consigne tronquée puis dépliée
    const reasonEl = screen.getByTestId("agent-detail-reason");
    expect(reasonEl.className).toContain("agent-panel__text--clamped");
    fireEvent.click(screen.getByRole("button", { name: "Voir plus" }));
    expect(reasonEl.className).not.toContain("agent-panel__text--clamped");
    expect(screen.getByRole("button", { name: "Voir moins" })).toBeDefined();

    // Détails techniques repliés par défaut
    const detailsEl = container.querySelector("details.agent-panel__tech") as HTMLDetailsElement;
    expect(detailsEl).not.toBeNull();
    expect(detailsEl.open).toBe(false);
    expect(screen.getByTestId("agent-detail-thinking").textContent).toContain("Raisonnement · Léger");
  });

  it("affiche pour Vérification les critères Validé / Non validé et rend erreurs/résultats visibles sans déplier", () => {
    const goal = makeGoal({
      status: "verifying",
      success_criteria: ["Tests unitaires verts", "Build frontend sans erreur"],
      verified_criteria: ["Tests unitaires verts"],
    });
    const scene = computeAgentScene(makeInput({ focusGoal: goal }));
    const display = buildDisplay(scene, { focusGoal: goal });

    const { rerender } = renderPanel(
      <AgentPanel
        tab="details"
        onTabChange={() => {}}
        onClose={() => {}}
        scene={scene}
        display={display}
        selectedNode={scene.nodesById["__verifier__"]}
        focusGoal={goal}
        onSelectAndFocus={() => {}}
        spending={null}
        onToggleSpending={() => {}}
      />
    );

    const criteriaBlock = screen.getByTestId("hocs-criteria-list");
    expect(criteriaBlock.textContent).toContain("Critères de validation (1/2)");
    expect(criteriaBlock.textContent).toContain("Validé");
    expect(criteriaBlock.textContent).toContain("Non validé");

    // Erreur et résultat sur un worker visibles sans déplier
    const errNode = {
      ...scene.nodesById.sub_1,
      detail: {
        ...scene.nodesById.sub_1.detail,
        result: "Rapport partiel généré",
        error: "Délai dépassé sur le serveur",
      },
    };
    rerender(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <AgentPanel
          tab="details"
          onTabChange={() => {}}
          onClose={() => {}}
          scene={scene}
          display={display}
          selectedNode={errNode}
          focusGoal={goal}
          onSelectAndFocus={() => {}}
          spending={null}
          onToggleSpending={() => {}}
        />
      </QueryClientProvider>
    );

    expect(screen.getByText("Rapport partiel généré")).toBeDefined();
    expect(screen.getByText("Délai dépassé sur le serveur")).toBeDefined();
  });

  it("affiche toutes les tâches parallèles de Renfort et Relié à appelle onSelectAndFocus", () => {
    const liveSubagents = {
      sub_a: {
        goal_id: GENERAL_SUBAGENT_NODE_ID,
        subtask_id: "sub_a",
        run_id: "sub_a",
        title: "Audit des routes API",
        model: "deepseek/deepseek-v4.1-flash-1017",
        role_profile: "general_subagent",
        status: "running" as const,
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
        status: "running" as const,
        iterations: 1,
        max_iterations: 10,
        cost_usd: 0.002,
        last_tool: "run_command",
        error: null,
      },
    };

    const scene = computeAgentScene(makeInput({ liveSubagents }));
    const display = buildDisplay(scene, { liveSubagents });
    const genNode = scene.nodesById[GENERAL_SUBAGENT_NODE_ID];
    const onSelectAndFocus = vi.fn();

    renderPanel(
      <AgentPanel
        tab="details"
        onTabChange={() => {}}
        onClose={() => {}}
        scene={scene}
        display={display}
        selectedNode={genNode}
        focusGoal={null}
        liveSubagents={liveSubagents}
        onSelectAndFocus={onSelectAndFocus}
        spending={null}
        onToggleSpending={() => {}}
      />
    );

    const detailsTasks = screen.getByTestId("agent-active-tasks");
    expect(detailsTasks.textContent).toContain("Tâches en cours (2)");
    expect(detailsTasks.textContent).toContain("Audit des routes API");
    expect(detailsTasks.textContent).toContain("Vérification du build mobile");

    fireEvent.click(screen.getByRole("button", { name: /Jarvis/ }));
    expect(onSelectAndFocus).toHaveBeenCalledWith("__main_agent__");
  });

  it("affiche ventes, déploiements, offres, gel des dépenses et neutralise les liens non http(s)", () => {
    const earnGoal = makeGoal({
      mission_config: {
        kind: "earn",
        persistent: false,
        user_paused: false,
        stop_loss_usd: 10,
        max_wall_days: 7,
        lessons: [],
        domains: [],
        last_funnel_metrics: {
          traffic: { visitors: 120 },
          payments: { paid_orders: 3, revenue_eur: 87 },
        },
        deployments: [
          {
            provider: "vercel",
            deployment_id: "dep_1",
            project_name: "landing-ok",
            url: "https://example.com",
            healthy: true,
            status_code: 200,
            checked_at: "2026-12-16T12:00:00Z",
          },
          {
            provider: "vercel",
            deployment_id: "dep_2",
            project_name: "bad-proto",
            url: "javascript:alert(1)",
            healthy: false,
            status_code: 500,
            checked_at: "2026-12-16T12:00:00Z",
          },
        ],
        offers: [
          {
            product_id: "p1",
            name: "Pack Pro",
            price_eur: 29,
            billing_type: "one_time",
            provider: "stripe",
            checkout_url: "https://buy.stripe.com/test",
            created_at: "2026-12-16T12:00:00Z",
          },
        ],
      },
      autonomy_scope: {
        spent_eur: 1.5,
        max_spend_eur: 10,
      } as unknown as NonNullable<ReturnType<typeof makeGoal>["autonomy_scope"]>,
    });

    const scene = computeAgentScene(makeInput({ focusGoal: earnGoal }));
    const display = buildDisplay(scene, { focusGoal: earnGoal });
    const onToggleSpending = vi.fn();

    renderPanel(
      <AgentPanel
        tab="details"
        onTabChange={() => {}}
        onClose={() => {}}
        scene={scene}
        display={display}
        selectedNode={scene.nodesById["__orchestrator__"]}
        focusGoal={earnGoal}
        onSelectAndFocus={() => {}}
        spending={{ frozen: false }}
        onToggleSpending={onToggleSpending}
      />
    );

    const card = screen.getByTestId("mission-monetization-card");
    expect(card.textContent).toContain("120 visiteurs → 3 ventes → 87.00 €");
    expect(screen.getByRole("link", { name: "landing-ok" })).toBeDefined();
    expect(screen.queryByRole("link", { name: "bad-proto" })).toBeNull();
    expect(screen.getByText("bad-proto")).toBeDefined();
    expect(screen.getByRole("link", { name: "Pack Pro" })).toBeDefined();

    fireEvent.click(screen.getByRole("button", { name: "Geler dépenses" }));
    expect(onToggleSpending).toHaveBeenCalledTimes(1);
  });

  it("rend les sections TikTok, Heartbeat et CEO avec leurs actions", async () => {
    const onLaunchHeartbeat = vi.fn().mockResolvedValue(undefined);
    const onStartCeo = vi.fn().mockResolvedValue(undefined);
    const ventureOverview: VentureStudioOverview = {
      ceo_status: "idle",
      ceo_model: "gemini-4-argon",
      next_cycle_at: null,
      last_cycle_at: null,
      pause_reason: null,
      config: {
        enabled: true,
        max_active_ventures: 3,
        review_interval_minutes: 60,
        portfolio_stop_loss_usd: 25,
        default_venture_llm_budget_usd: 5,
        default_venture_spend_eur: 0,
        kill_after_days_no_traction: 4,
        min_hours_before_pivot: 12,
        min_hours_between_pivots: 12,
        require_idea_approval: true,
        idea_approval_timeout_seconds: 300,
        allowed_venture_types: ["dev_tool"],
      },
      active_ventures_count: 0,
      total_revenue_eur: 0,
      total_llm_cost_usd: 0,
      total_spend_eur: 0,
      ventures: [],
      recent_decisions: [],
    };

    const scene = computeAgentScene(
      makeInput({
        heartbeatStatus: {
          ok: true,
          default_env: "prod",
          watch_enabled: true,
          repo_path: "/tmp/hb",
          domains: ["ops"],
          environments: {
            prod: { configured: true, has_web: true, has_supabase: true, url: null },
            local: { configured: false, has_web: false, has_supabase: false, url: null },
          },
        },
        ventureOverview,
        tiktokProjects: [makeProject()],
      })
    );
    const display = buildDisplay(scene);

    const { rerender } = renderPanel(
      <AgentPanel
        tab="details"
        onTabChange={() => {}}
        onClose={() => {}}
        scene={scene}
        display={display}
        selectedNode={scene.nodesById[HEARTBEAT_ORCHESTRATOR_NODE_ID]}
        focusGoal={null}
        onSelectAndFocus={() => {}}
        onLaunchHeartbeat={onLaunchHeartbeat}
        spending={null}
        onToggleSpending={() => {}}
      />
    );

    fireEvent.click(screen.getByRole("button", { name: "Lancer Heartbeat" }));
    expect(onLaunchHeartbeat).toHaveBeenCalledWith({
      mission: "Vérifier la santé web/worker, les incidents ouverts et les notifications en échec.",
      domain: "ops",
      env: "prod",
    });

    rerender(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <AgentPanel
          tab="details"
          onTabChange={() => {}}
          onClose={() => {}}
          scene={scene}
          display={display}
          selectedNode={scene.nodesById[CEO_ORCHESTRATOR_NODE_ID]}
          focusGoal={null}
          onSelectAndFocus={() => {}}
          ventureOverview={ventureOverview}
          onStartCeo={onStartCeo}
          onPauseCeo={vi.fn()}
          onTickCeo={vi.fn()}
          onUpdateVentureConfig={vi.fn()}
          onPauseVenture={vi.fn()}
          onResumeVenture={vi.fn()}
          onKillVenture={vi.fn()}
          onScaleVenture={vi.fn()}
          onInspectVentureGoal={vi.fn()}
          spending={null}
          onToggleSpending={() => {}}
        />
      </QueryClientProvider>
    );
    fireEvent.click(screen.getByTestId("ceo-start-btn"));
    expect(onStartCeo).toHaveBeenCalledTimes(1);

    rerender(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <AgentPanel
          tab="details"
          onTabChange={() => {}}
          onClose={() => {}}
          scene={scene}
          display={display}
          selectedNode={scene.nodesById[TIKTOK_AGENT_NODE_ID]}
          tiktokProjects={[makeProject()]}
          focusGoal={null}
          onSelectAndFocus={() => {}}
          spending={null}
          onToggleSpending={() => {}}
        />
      </QueryClientProvider>
    );
    expect(screen.getByRole("button", { name: /Blocky Studio.*Prêt/ })).toBeDefined();
  });
});
