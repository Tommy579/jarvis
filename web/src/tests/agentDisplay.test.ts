import { describe, expect, it } from "vitest";
import { computeAgentScene } from "../lib/agentScene";
import {
  computeDisplay,
  summarize,
  type DisplayInput,
  type DisplayState,
} from "../lib/agentDisplay";
import type { GoalRecord, SubagentRunRecord, SubtaskRecord } from "../types/generated";
import { SAMPLE_MODELS, baseInput, makeGoal } from "./fixtures/agentScene";
import { makeProject, makeRun as makeVideoRun } from "./fixtures/tiktokProjects";

const NOW = Date.parse("2026-12-17T12:00:00.000Z");

type Overrides = Partial<Omit<DisplayInput, "sources">> & {
  sources?: Partial<DisplayInput["sources"]>;
};

function makeInput(overrides: Overrides = {}): DisplayInput {
  const { sources, ...rest } = overrides;
  return {
    ...baseInput,
    ...rest,
    sources: {
      models: "ready",
      mcp: "ready",
      heartbeat: "ready",
      trading: "ready",
      tiktok: "ready",
      ventures: "ready",
      ...sources,
    },
  };
}

function display(overrides: Overrides = {}) {
  const input = makeInput(overrides);
  return computeDisplay(computeAgentScene(input), input);
}

function summary(overrides: Overrides = {}, now = NOW) {
  const input = makeInput(overrides);
  const scene = computeAgentScene(input);
  return summarize(scene, computeDisplay(scene, input), input, now);
}

function makeSubtask(id: string, overrides: Partial<SubtaskRecord> = {}): SubtaskRecord {
  return {
    id,
    goal_id: "goal_scene_1",
    title: `Étape ${id}`,
    description: "",
    instructions: "",
    done_when: "",
    role_profile: "research",
    assigned_model: "gemini-4-argon",
    depends_on: [],
    status: "pending",
    attempt: 1,
    max_attempts: 2,
    result: "",
    handoff: null,
    error: null,
    runs: [],
    created_at: "2026-12-02T12:00:00.000Z",
    updated_at: "2026-12-02T12:00:00.000Z",
    ...overrides,
  };
}

function goalWith(subtasks: SubtaskRecord[], overrides: Partial<GoalRecord> = {}) {
  return makeGoal({ subtasks, ...overrides });
}

function withGoal(goal: GoalRecord, extra: Overrides = {}): Overrides {
  return { focusGoal: goal, activeGoals: [goal], ...extra };
}

const GOAL_ORCH = "__orchestrator__";

const CATCHUP = makeProject({
  schedule: { ...makeProject().schedule, pending_catchup: "2026-12-19T17:00:00+00:00" },
});

const HEARTBEAT_CONFIGURED = {
  ok: true,
  default_env: "prod" as const,
  watch_enabled: false,
  repo_path: "",
  domains: [],
  environments: {
    prod: { configured: true, has_web: true, has_supabase: true, url: null },
    local: { configured: false, has_web: false, has_supabase: false, url: null },
  },
};

const HEARTBEAT_EMPTY = {
  ...HEARTBEAT_CONFIGURED,
  environments: {
    prod: { configured: false, has_web: false, has_supabase: false, url: null },
    local: { configured: false, has_web: false, has_supabase: false, url: null },
  },
};

const TRADING = (configured: boolean) => ({
  ok: true,
  configured,
  webhook_configured: false,
  state_dir: "",
});

function stepState(status: SubtaskRecord["status"], extra: Partial<SubtaskRecord> = {}) {
  const goal = goalWith([makeSubtask("sub_1", { status, ...extra })]);
  const d = display(withGoal(goal));
  return d.sub_1;
}

describe("agentDisplay : noms, familles, niveaux", () => {
  it.each([
    ["__main_agent__", "Jarvis", "jarvis", 0],
    ["agent:triage", "Alertes", "cap", 2],
    ["agent:mcp", "Outils connectés", "cap", 2],
    ["agent:hocs", "Vérification", "mission", 2],
    ["orchestrator:general_subagent", "Renfort", "mission", 2],
    ["orchestrator:ceo", "Projets business", "business", 1],
    ["orchestrator:heartbeat", "Heartbeat", "heartbeat", 1],
    ["orchestrator:trading", "Trading", "trading", 1],
    ["subrole:cli_agent", "Terminal", "mission", 2],
  ])("%s s'affiche %s", (id, name, family, level) => {
    expect(display()[id]).toMatchObject({ name, family, level });
  });

  it("nomme les autres capacités, TikTok et les sous-agents fixes", () => {
    const d = display({ tiktokProjects: [makeProject()] });
    expect(d["agent:memory"]).toMatchObject({ name: "Mémoire", family: "cap" });
    expect(d["agent:vision"].name).toBe("Vision");
    expect(d["agent:voice"].name).toBe("Voix");
    expect(d["agent:deep"].name).toBe("Réflexion");
    expect(d["agent:tiktok"]).toMatchObject({ name: "TikTok", family: "video", level: 1 });
    expect(d["subrole:heartbeat_ops"]).toMatchObject({
      name: "Santé du service",
      family: "heartbeat",
      level: 2,
    });
    expect(d["subrole:trading_reports"]).toMatchObject({
      name: "Résultats",
      family: "trading",
      level: 2,
    });
    expect(d["subrole:ceo_portfolio"]).toMatchObject({ name: "Portefeuille", family: "business" });
    expect(d[GOAL_ORCH]).toMatchObject({ name: "Chef de mission", family: "mission", level: 1 });
  });

  it("donne une phrase de rôle à chaque agent connu", () => {
    const d = display();
    expect(d["__main_agent__"].role).toBe("Il te parle, répartit le travail et te rend le résultat.");
    expect(d["agent:triage"].role).toBe("Trie les notifications et garde l'important.");
    expect(d["agent:hocs"].role).toBe("Contrôle le résultat avant de te le rendre.");
  });

  it("une étape affiche le nom de son rôle, avec famille mission", () => {
    const goal = goalWith([makeSubtask("sub_1", { role_profile: "writer" })]);
    expect(display(withGoal(goal)).sub_1).toMatchObject({
      name: "Rédaction",
      family: "mission",
      level: 2,
    });
  });

  it("deux étapes de même rôle affichent leur titre, une seule affiche le rôle", () => {
    const two = goalWith([
      makeSubtask("a", { title: "Comparer les prix" }),
      makeSubtask("b", { title: "Lire les avis" }),
    ]);
    const d2 = display(withGoal(two));
    expect(d2.a.name).toBe("Comparer les prix");
    expect(d2.b.name).toBe("Lire les avis");
    const one = goalWith([makeSubtask("a", { title: "Comparer les prix" })]);
    expect(display(withGoal(one)).a.name).toBe("Recherche");
  });

  it("un rôle inconnu prend le titre de l'étape et ne lève rien", () => {
    const goal = goalWith([makeSubtask("a", { role_profile: "foo_bar", title: "Faire un truc" })]);
    const d = display(withGoal(goal));
    expect(d.a.name).toBe("Faire un truc");
    expect(d.a.family).toBe("mission");
  });

  it("coupe le nom à 24 caractères mais garde le nom complet", () => {
    const title = "T".repeat(80);
    const goal = goalWith([makeSubtask("a", { role_profile: "foo_bar", title })]);
    const d = display(withGoal(goal));
    expect(d.a.name.length).toBeLessThanOrEqual(24);
    expect(d.a.name.endsWith("…")).toBe(true);
    expect(d.a.fullName).toBe(title);
  });

  it("tolère une dépendance vers une étape absente ou en boucle", () => {
    const goal = goalWith([
      makeSubtask("a", { depends_on: ["ghost", "b"] }),
      makeSubtask("b", { depends_on: ["a"], role_profile: "coder" }),
    ]);
    const d = display(withGoal(goal));
    expect(d.a).toBeDefined();
    expect(d.b.name).toBe("Codeur");
  });

  it("deux missions actives : chaque chef porte le titre de la sienne", () => {
    const g1 = makeGoal({ id: "g1", title: "Comparer des hébergeurs" });
    const g2 = makeGoal({ id: "g2", title: "Préparer le devis", subtasks: [] });
    const d = display({ focusGoal: g1, activeGoals: [g1, g2] });
    expect(d[`g1::${GOAL_ORCH}`].name).toBe("Comparer des hébergeurs");
    expect(d[`g2::${GOAL_ORCH}`].name).toBe("Préparer le devis");
  });

  it("les nœuds d'une mission Heartbeat ou CEO prennent leur famille", () => {
    const hb = makeGoal({
      id: "hb1",
      title: "Audit",
      goal: "[ORCHESTRATEUR SAAS HEARTBEAT] Vérifier la prod.",
    });
    const ceo = makeGoal({
      id: "ceo1",
      title: "Brief",
      goal: "[VENTURE STUDIO - BRIEF CEO] Lancer.",
    });
    const d = display({ focusGoal: hb, activeGoals: [hb, ceo] });
    expect(d[`hb1::${GOAL_ORCH}`].family).toBe("heartbeat");
    expect(d["hb1::sub_1"].family).toBe("heartbeat");
    expect(d[`ceo1::${GOAL_ORCH}`].family).toBe("business");
    expect(d[`ceo1::__verifier__`].family).toBe("business");
  });

  it.each([
    ["configuré", HEARTBEAT_CONFIGURED, "ready", "Prêt"],
    ["non configuré", HEARTBEAT_EMPTY, "unconfigured", "Non configuré"],
  ])("Heartbeat %s reste affiché pendant sa mission", (_label, heartbeatStatus, state, text) => {
    const goal = makeGoal({ id: "hb1", goal: "[ORCHESTRATEUR SAAS HEARTBEAT] Vérifier la prod." });
    const d = display(withGoal(goal, { heartbeatStatus }));
    expect(d["orchestrator:heartbeat"]).toMatchObject({
      name: "Heartbeat",
      family: "heartbeat",
      level: 1,
      state,
      stateText: text,
    });
    expect(d["subrole:heartbeat_ops"]).toMatchObject({ name: "Santé du service", state });
    expect(d[`hb1::${GOAL_ORCH}`]).toMatchObject({
      name: "Chef de mission",
      family: "heartbeat",
      level: 1,
      state: "run",
      stateText: "Répartit le travail",
    });
  });
});

describe("agentDisplay : états", () => {
  const cases: Array<[string, Overrides, string, DisplayState, string]> = [
    ["agent:tiktok", { tiktokProjects: [makeProject()] }, "TikTok au repos", "ready", "Prêt"],
    ["agent:tiktok", { tiktokProjects: [] }, "TikTok sans projet", "unconfigured", "Aucun projet"],
    ["agent:tiktok", { tiktokProjects: [CATCHUP] }, "TikTok, vidéo manquée", "ask", "Vidéo manquée"],
    [
      "tiktok:project:blocky-studio",
      { tiktokProjects: [makeProject({ active_run: makeVideoRun({ status: "reviewing" }) })] },
      "projet en contrôle",
      "run",
      "Contrôle",
    ],
    [
      "tiktok:project:blocky-studio",
      { tiktokProjects: [makeProject({ active_run: makeVideoRun({ status: "queued" }) })] },
      "projet en attente",
      "wait",
      "En attente",
    ],
    [
      "tiktok:project:blocky-studio",
      { tiktokProjects: [makeProject({ recent_runs: [makeVideoRun({ status: "refused" })] })] },
      "projet refusé",
      "blocked",
      "Refusée",
    ],
    [
      "tiktok:project:blocky-studio",
      { tiktokProjects: [makeProject({ recent_runs: [makeVideoRun()] })] },
      "projet avec vidéo prête",
      "done",
      "Prête",
    ],
    ["tiktok:project:blocky-studio", { tiktokProjects: [CATCHUP] }, "manquée", "ask", "Vidéo manquée"],
    [
      "orchestrator:heartbeat",
      { heartbeatStatus: HEARTBEAT_EMPTY },
      "Heartbeat sans prod ni local",
      "unconfigured",
      "Non configuré",
    ],
    [
      "orchestrator:heartbeat",
      { heartbeatStatus: HEARTBEAT_CONFIGURED },
      "Heartbeat configuré",
      "ready",
      "Prêt",
    ],
    [
      "orchestrator:trading",
      { tradingStatus: TRADING(false) },
      "Trading non configuré",
      "unconfigured",
      "Non configuré",
    ],
    [
      "orchestrator:heartbeat",
      {
        heartbeatStatus: HEARTBEAT_CONFIGURED,
        autonomyPolicy: {
          mode: "supervised",
          max_auto_risk: 1,
          allowed_domains: [],
          blocked_domains: [],
          allow_browser_in_untrusted: false,
          block_shell_in_untrusted: true,
          max_steps: 10,
          max_cost_usd: 1,
          emergency_stop: true,
        },
      },
      "arrêt d'urgence",
      "paused",
      "Arrêté",
    ],
    [
      "orchestrator:heartbeat",
      { heartbeatStatus: HEARTBEAT_CONFIGURED, sources: { heartbeat: "loading" } },
      "Heartbeat en chargement",
      "checking",
      "Vérification…",
    ],
    [
      "orchestrator:heartbeat",
      { sources: { heartbeat: "error" } },
      "Heartbeat en erreur",
      "unknown",
      "État inconnu",
    ],
    [
      "orchestrator:trading",
      { sources: { trading: "loading" } },
      "Trading en chargement",
      "checking",
      "Vérification…",
    ],
    [
      "agent:mcp",
      { sources: { mcp: "error" } },
      "MCP en erreur",
      "unknown",
      "État inconnu",
    ],
    ["agent:mcp", {}, "MCP sans serveur connecté", "unconfigured", "Non configuré"],
    [
      "agent:vision",
      { models: SAMPLE_MODELS.filter((m) => m.role !== "memory"), sources: { models: "loading" } },
      "modèles en chargement",
      "checking",
      "Vérification…",
    ],
    ["agent:triage", {}, "rôle triage absent", "unconfigured", "Non configuré"],
    ["agent:memory", {}, "rôle mémoire présent", "ready", "Prêt"],
  ];

  it.each(cases)("%s : %s", (id, overrides, _label, state, text) => {
    expect(display(overrides)[id]).toMatchObject({ state, stateText: text });
  });

  it("source prête mais statut absent : « État inconnu », jamais « Non configuré »", () => {
    const d = display({ heartbeatStatus: null, tradingStatus: null, ventureOverview: null });
    for (const id of [
      "orchestrator:heartbeat",
      "subrole:heartbeat_ops",
      "orchestrator:trading",
      "subrole:trading_reports",
      "orchestrator:ceo",
      "subrole:ceo_portfolio",
    ]) {
      expect(d[id]).toMatchObject({ state: "unknown", stateText: "État inconnu" });
    }
  });

  it("ne marque pas « Non configuré » un nœud dont la source est en chargement", () => {
    const d = display({ sources: { models: "loading", mcp: "loading", trading: "loading" } });
    for (const id of ["agent:memory", "agent:triage", "agent:mcp", "orchestrator:trading"]) {
      expect(d[id].state).toBe("checking");
    }
    // Les nœuds qui ne dépendent pas de ces sources ne changent pas.
    expect(d["agent:voice"].state).not.toBe("checking");
  });

  it.each([
    ["pending", "wait", "À venir"],
    ["running", "run", "Au travail"],
    ["retrying", "run", "Nouvel essai"],
    ["stalled", "blocked", "Bloqué"],
    ["failed", "blocked", "Échec"],
    ["completed", "done", "Terminé"],
    ["skipped", "skipped", "Ignoré"],
  ] as const)("étape %s", (status, state, text) => {
    expect(stepState(status)).toMatchObject({ state, stateText: text });
  });

  const makeRun = (overrides: Partial<SubagentRunRecord>): SubagentRunRecord => ({
    id: "run_1",
    goal_id: "goal_scene_1",
    subtask_id: "sub_1",
    model: "gemini-4-argon",
    provider: "gemini",
    role_profile: "research",
    status: "running",
    iterations: 0,
    max_iterations: 0,
    tokens_in: 0,
    tokens_out: 0,
    cost_usd: 0,
    last_tool: "",
    last_heartbeat_at: "2026-12-02T12:00:00.000Z",
    error: null,
    result_summary: "",
    started_at: "2026-12-02T12:00:00.000Z",
    finished_at: null,
    ...overrides,
  });

  it("une étape qui travaille avec un outil dit lequel", () => {
    const d = stepState("running", { runs: [makeRun({ last_tool: "web_search" })] });
    expect(d.stateText).toBe("Utilise web_search");
    expect(d.state).toBe("run");
  });

  it("une étape qui travaille expose sa progression", () => {
    const d = stepState("running", { runs: [makeRun({ iterations: 2, max_iterations: 8 })] });
    expect(d.progress).toBe(25);
  });

  it.each([
    ["waiting_user", "ask", "Attend ta réponse"],
    ["waiting_approval", "ask", "Attend ton accord"],
    ["paused_budget", "ask", "Budget atteint"],
  ] as const)("Jarvis quand la mission est %s", (status, state, text) => {
    const goal = goalWith([], { status });
    expect(display(withGoal(goal))["__main_agent__"]).toMatchObject({ state, stateText: text });
  });

  it.each([
    ["paused", "En pause"],
    ["sleeping", "En veille"],
  ] as const)("chef de mission quand la mission est %s", (status, text) => {
    const goal = goalWith([], { status });
    expect(display(withGoal(goal))[GOAL_ORCH]).toMatchObject({ state: "paused", stateText: text });
  });

  it("le chef de mission qui travaille porte la progression de la mission", () => {
    const goal = goalWith([makeSubtask("a")], { status: "running", progress_pct: 40 });
    expect(display(withGoal(goal))[GOAL_ORCH]).toMatchObject({ state: "run", progress: 40 });
  });

  it("le lien suit l'état : actif, terminé, pointillé, sinon plein", () => {
    const goal = goalWith([
      makeSubtask("a", { status: "running" }),
      makeSubtask("b", { status: "completed", role_profile: "coder" }),
      makeSubtask("c", { status: "pending", role_profile: "writer" }),
    ]);
    const d = display(withGoal(goal));
    expect(d.a.link).toBe("active");
    expect(d.b.link).toBe("done");
    expect(d.c.link).toBe("plain");
    expect(display()["agent:mcp"].link).toBe("dashed");
    expect(display()["agent:memory"].link).toBe("plain");
  });
});

describe("agentDisplay : résumé", () => {
  const stop = {
    mode: "supervised" as const,
    max_auto_risk: 1 as const,
    allowed_domains: [],
    blocked_domains: [],
    allow_browser_in_untrusted: false,
    block_shell_in_untrusted: true,
    max_steps: 10,
    max_cost_usd: 1,
    emergency_stop: true,
  };

  it("arrêt d'urgence en premier", () => {
    expect(summary({ autonomyPolicy: stop, wsConnected: false })).toBe(
      "Arrêt d'urgence actif. Tous les agents sont arrêtés."
    );
  });

  it("connexion perdue", () => {
    expect(summary({ wsConnected: false })).toBe(
      "Connexion perdue. La carte montre le dernier état connu."
    );
  });

  it("une mission attend Tom", () => {
    const goal = goalWith([], { status: "waiting_user" });
    expect(summary(withGoal(goal))).toBe("Jarvis a besoin de toi pour continuer.");
  });

  it("plusieurs missions attendent Tom", () => {
    const g1 = makeGoal({ id: "g1", status: "waiting_user", subtasks: [] });
    const g2 = makeGoal({ id: "g2", status: "waiting_approval", subtasks: [] });
    expect(summary({ focusGoal: g1, activeGoals: [g1, g2] })).toBe(
      "2 missions attendent ta réponse."
    );
  });

  it("mission en pause", () => {
    expect(summary(withGoal(goalWith([], { status: "paused" })))).toBe("La mission est en pause.");
  });

  it("compte les agents au travail sans Jarvis ni le chef de mission", () => {
    const one = goalWith([makeSubtask("a", { status: "running" })]);
    expect(summary(withGoal(one))).toBe("1 agent travaille pour toi.");
    const three = goalWith([
      makeSubtask("a", { status: "running" }),
      makeSubtask("b", { status: "running", role_profile: "coder" }),
      makeSubtask("c", { status: "running", role_profile: "writer" }),
    ]);
    expect(summary(withGoal(three))).toBe("3 agents travaillent pour toi.");
  });

  it("Jarvis prépare la mission quand personne ne travaille encore", () => {
    const goal = goalWith([], { status: "planning" });
    expect(summary(withGoal(goal))).toBe("Jarvis prépare la mission.");
  });

  it("mission terminée depuis moins de 5 minutes", () => {
    const recent = goalWith([], {
      status: "completed",
      finished_at: new Date(NOW - 2 * 60_000).toISOString(),
    });
    expect(summary(withGoal(recent))).toBe("Mission terminée.");
    const old = goalWith([], {
      status: "completed",
      finished_at: new Date(NOW - 10 * 60_000).toISOString(),
    });
    expect(summary(withGoal(old))).toBe("Tout est calme.");
  });

  it("calme, avec la remarque TikTok quand une vidéo a été manquée", () => {
    expect(summary({ tiktokProjects: [CATCHUP] })).toBe(
      "Tout est calme. Une vidéo TikTok manquée attend ta réponse."
    );
    expect(summary()).toBe("Tout est calme.");
  });

  it("compte une création TikTok comme un agent au travail", () => {
    const active_run = makeVideoRun({ status: "creating" });
    expect(summary({ tiktokProjects: [makeProject({ active_run })] })).toBe(
      "1 agent travaille pour toi."
    );
  });
});
