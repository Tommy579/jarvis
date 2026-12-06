import { useMemo, useState, type FormEvent } from "react";
import {
  HEARTBEAT_ORCHESTRATOR_NODE_ID,
  type AgentScene,
  type HeartbeatOrchestratorStatus,
  type SceneNode,
} from "../../lib/agentScene";
import { EVENT_KIND_LABELS } from "../../lib/goalTopology";
import { formatModelLabel } from "../../lib/modelLabels";
import type { GoalEventRecord, GoalRecord, SubagentStatusPayload } from "../../types/generated";
import { Icon, type IconName } from "../Icon";

export type SidePanelTab = "details" | "journal";

interface SidePanelProps {
  open: boolean;
  tab: SidePanelTab;
  onTabChange: (tab: SidePanelTab) => void;
  onToggleOpen: () => void;
  scene: AgentScene;
  selectedNode: SceneNode | null;
  focusGoal: GoalRecord | null;
  allGoals?: GoalRecord[];
  liveSubagents?: Record<string, SubagentStatusPayload>;
  onSelectAndFocus: (nodeId: string | null) => void;
  heartbeatStatus?: HeartbeatOrchestratorStatus | null;
  onLaunchHeartbeat?: (payload: {
    mission: string;
    domain: "ops" | "business" | "engineering" | "growth_support" | "full_audit";
    env: "prod" | "local";
  }) => Promise<void>;
  actionBusy?: boolean;
}

const EVENT_ICON: Record<GoalEventRecord["kind"], IconName> = {
  plan: "layers",
  spawn: "gitBranch",
  watchdog: "alert",
  steer: "send",
  switch_model: "zap",
  split: "workflow",
  verify: "shield",
  pause: "pause",
  resume: "play",
  complete: "check",
  error: "x",
};

const JOURNAL_FILTERS: Array<{ id: string; label: string; kinds?: GoalEventRecord["kind"][] }> = [
  { id: "all", label: "Tous" },
  { id: "spawn", label: "Délégation", kinds: ["plan", "spawn", "split"] },
  { id: "switch_model", label: "Escalade", kinds: ["switch_model", "watchdog"] },
  { id: "verify", label: "Audit", kinds: ["verify", "complete"] },
  { id: "error", label: "Erreur", kinds: ["error", "pause"] },
];

function formatRelativeTime(iso: string): string {
  const ts = Date.parse(iso);
  if (!Number.isFinite(ts)) return "";
  const diffSec = Math.max(0, Math.round((Date.now() - ts) / 1000));
  if (diffSec < 45) return "à l'instant";
  if (diffSec < 3600) return `il y a ${Math.round(diffSec / 60)} min`;
  if (diffSec < 86400) return `il y a ${Math.round(diffSec / 3600)} h`;
  return new Date(ts).toLocaleDateString("fr-FR", { day: "2-digit", month: "short" });
}

function formatMinuteBucket(iso: string): string {
  try {
    const d = new Date(iso);
    const now = new Date();
    const isToday =
      d.getFullYear() === now.getFullYear() &&
      d.getMonth() === now.getMonth() &&
      d.getDate() === now.getDate();
    const time = d.toLocaleTimeString("fr-FR", {
      hour: "2-digit",
      minute: "2-digit",
    });
    if (isToday) return time;
    const day = d.toLocaleDateString("fr-FR", { day: "2-digit", month: "short" });
    return `${day} · ${time}`;
  } catch {
    return "";
  }
}

type JournalEventItem = GoalEventRecord & { goalTitle?: string };

const ACTIVE_TASK_STATUSES = new Set([
  "running",
  "retrying",
  "stalled",
  "planning",
  "verifying",
  "waiting_user",
  "waiting_approval",
]);

function extractRoleProfile(node: SceneNode | null): string | null {
  if (!node) return null;
  if (node.roleProfile) return node.roleProfile;
  if (node.id.includes("subrole:")) {
    return node.id.split("subrole:")[1] ?? null;
  }
  return node.detail.runs?.[0]?.role_profile ?? null;
}

function isHeartbeatGoalRecord(goal: GoalRecord): boolean {
  return (
    goal.title.toLowerCase().includes("heartbeat") ||
    goal.goal.toLowerCase().includes("heartbeat") ||
    goal.subtasks.some((s) => s.role_profile === "heartbeat_ops")
  );
}

export function SidePanel({
  open,
  tab,
  onTabChange,
  onToggleOpen,
  scene,
  selectedNode,
  focusGoal,
  allGoals,
  liveSubagents,
  onSelectAndFocus,
  heartbeatStatus,
  onLaunchHeartbeat,
  actionBusy = false,
}: SidePanelProps) {
  const [filterId, setFilterId] = useState("all");
  const [hbDomain, setHbDomain] = useState<
    "ops" | "business" | "engineering" | "growth_support" | "full_audit"
  >("ops");
  const [hbEnv, setHbEnv] = useState<"prod" | "local">(heartbeatStatus?.default_env ?? "prod");
  const [hbMission, setHbMission] = useState("");

  const handleLaunchHeartbeatSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!onLaunchHeartbeat) return;
    const text =
      hbMission.trim() ||
      (hbDomain === "ops"
        ? "Vérifier la santé web/worker, les incidents ouverts et les notifications en échec."
        : hbDomain === "business"
          ? "Faire un bilan des KPIs SaaS, comptes Pro/past_due et événements Stripe."
          : hbDomain === "engineering"
            ? "Vérifier l'état du repo Heartbeat (typecheck et tests Vitest/PGlite)."
            : hbDomain === "growth_support"
              ? "Trier les demandes support récentes et préparer les brouillons."
              : "Lancer un audit complet 360° du SaaS Heartbeat.");
    await onLaunchHeartbeat({ mission: text, domain: hbDomain, env: hbEnv });
    setHbMission("");
  };

  const effectiveGoals = useMemo(() => {
    const byId = new Map<string, GoalRecord>();
    for (const g of allGoals ?? []) {
      byId.set(g.id, g);
    }
    if (focusGoal) {
      byId.set(focusGoal.id, focusGoal);
    }
    return Array.from(byId.values());
  }, [allGoals, focusGoal]);

  const roleProfile = useMemo(() => extractRoleProfile(selectedNode), [selectedNode]);

  const currentTask = useMemo(() => {
    if (!selectedNode) return null;

    if (selectedNode.kind === "worker") {
      if (selectedNode.subtaskId && focusGoal) {
        const sub = focusGoal.subtasks.find((s) => s.id === selectedNode.subtaskId);
        if (
          sub &&
          (ACTIVE_TASK_STATUSES.has(sub.status) ||
            (sub.status === "pending" && ACTIVE_TASK_STATUSES.has(focusGoal.status)))
        ) {
          return {
            active: true,
            title: sub.title,
            description: sub.description || sub.instructions || null,
            lastTool: selectedNode.detail.lastTool ?? null,
            statusLabel: selectedNode.detail.statusLabel,
            badgeClass: selectedNode.detail.statusBadgeClass,
            goalTitle: focusGoal.title,
          };
        }
      }

      if (roleProfile && liveSubagents) {
        const live = Object.values(liveSubagents).find(
          (ls) => ls.role_profile === roleProfile && ACTIVE_TASK_STATUSES.has(ls.status)
        );
        if (live) {
          return {
            active: true,
            title: live.title,
            description: null,
            lastTool: live.last_tool || null,
            statusLabel: "En cours",
            badgeClass: "badge--accent",
            goalTitle: null,
          };
        }
      }

      if (roleProfile) {
        for (const g of effectiveGoals) {
          if (!ACTIVE_TASK_STATUSES.has(g.status)) continue;
          const activeSub = g.subtasks.find(
            (s) => s.role_profile === roleProfile && ACTIVE_TASK_STATUSES.has(s.status)
          );
          if (activeSub) {
            const activeRun = activeSub.runs[activeSub.runs.length - 1];
            return {
              active: true,
              title: activeSub.title,
              description: activeSub.description || activeSub.instructions || null,
              lastTool: activeRun?.last_tool || null,
              statusLabel: "En cours",
              badgeClass: "badge--accent",
              goalTitle: g.title,
            };
          }
        }
      }

      if (ACTIVE_TASK_STATUSES.has(selectedNode.status)) {
        return {
          active: true,
          title: selectedNode.label,
          description: selectedNode.detail.reason || null,
          lastTool: selectedNode.detail.lastTool ?? null,
          statusLabel: selectedNode.detail.statusLabel,
          badgeClass: selectedNode.detail.statusBadgeClass,
          goalTitle: null,
        };
      }

      return {
        active: false,
        title: "Aucune tâche en cours",
        description: null,
        lastTool: null,
        statusLabel: selectedNode.detail.statusLabel,
        badgeClass: selectedNode.detail.statusBadgeClass,
        goalTitle: null,
      };
    }

    if (selectedNode.id === HEARTBEAT_ORCHESTRATOR_NODE_ID) {
      const activeHb = effectiveGoals.find(
        (g) => isHeartbeatGoalRecord(g) && ACTIVE_TASK_STATUSES.has(g.status)
      );
      if (activeHb) {
        return {
          active: true,
          title: activeHb.title,
          description: activeHb.current_phase || activeHb.goal,
          lastTool: null,
          statusLabel: "En cours",
          badgeClass: "badge--accent",
          goalTitle: null,
        };
      }
    } else if (roleProfile && liveSubagents) {
      const live = Object.values(liveSubagents).find(
        (ls) => ls.role_profile === roleProfile && ACTIVE_TASK_STATUSES.has(ls.status)
      );
      if (live) {
        return {
          active: true,
          title: live.title,
          description: null,
          lastTool: live.last_tool || null,
          statusLabel: "En cours",
          badgeClass: "badge--accent",
          goalTitle: null,
        };
      }
    } else if (
      (selectedNode.kind === "orchestrator" || selectedNode.kind === "verifier") &&
      focusGoal &&
      ACTIVE_TASK_STATUSES.has(focusGoal.status)
    ) {
      return {
        active: true,
        title: focusGoal.title,
        description: focusGoal.current_phase || focusGoal.goal,
        lastTool: null,
        statusLabel: selectedNode.detail.statusLabel,
        badgeClass: selectedNode.detail.statusBadgeClass,
        goalTitle: null,
      };
    }

    if (ACTIVE_TASK_STATUSES.has(selectedNode.status)) {
      return {
        active: true,
        title: selectedNode.label,
        description: selectedNode.detail.reason || null,
        lastTool: selectedNode.detail.lastTool ?? null,
        statusLabel: selectedNode.detail.statusLabel,
        badgeClass: selectedNode.detail.statusBadgeClass,
        goalTitle: null,
      };
    }

    return {
      active: false,
      title: "Aucune tâche en cours",
      description: null,
      lastTool: null,
      statusLabel: selectedNode.detail.statusLabel,
      badgeClass: selectedNode.detail.statusBadgeClass,
      goalTitle: null,
    };
  }, [selectedNode, focusGoal, roleProfile, liveSubagents, effectiveGoals]);

  const events = useMemo(() => {
    if (selectedNode?.kind === "system") return [];

    const collected: JournalEventItem[] = [];
    const seenEventIds = new Set<string>();
    const focusRunIds = new Set((selectedNode?.detail.runs ?? []).map((r) => r.id));

    for (const goal of effectiveGoals) {
      const subtaskRoleMap = new Map<string, string>();
      const runRoleMap = new Map<string, string>();
      for (const sub of goal.subtasks) {
        subtaskRoleMap.set(sub.id, sub.role_profile);
        for (const run of sub.runs) {
          runRoleMap.set(run.id, run.role_profile || sub.role_profile);
        }
      }
      const isHbGoal = isHeartbeatGoalRecord(goal);

      for (const ev of goal.events) {
        if (seenEventIds.has(ev.id)) continue;

        let include = false;
        if (!selectedNode) {
          include = true;
        } else if (selectedNode.kind === "worker") {
          if (selectedNode.subtaskId && focusGoal && goal.id === focusGoal.id) {
            include =
              ev.subtask_id === selectedNode.subtaskId ||
              (ev.run_id !== null && focusRunIds.has(ev.run_id));
          } else if (roleProfile) {
            const evSubRole = ev.subtask_id ? subtaskRoleMap.get(ev.subtask_id) : undefined;
            const evRunRole = ev.run_id ? runRoleMap.get(ev.run_id) : undefined;
            include =
              evSubRole === roleProfile ||
              evRunRole === roleProfile ||
              (roleProfile === "heartbeat_ops" && isHbGoal && ev.subtask_id === null);
          }
        } else if (selectedNode.kind === "verifier" || selectedNode.id === "agent:hocs") {
          include = ev.kind === "verify" || ev.kind === "complete";
        } else if (selectedNode.id === HEARTBEAT_ORCHESTRATOR_NODE_ID) {
          include = isHbGoal;
        } else {
          include = true;
        }

        if (include) {
          seenEventIds.add(ev.id);
          collected.push({ ...ev, goalTitle: goal.title });
        }
      }
    }

    collected.sort((a, b) => Date.parse(b.ts) - Date.parse(a.ts));
    return collected;
  }, [effectiveGoals, focusGoal, selectedNode, roleProfile]);
  const filteredEvents = useMemo(() => {
    const activeFilter = JOURNAL_FILTERS.find((f) => f.id === filterId);
    if (!activeFilter?.kinds) return events;
    const kindSet = new Set(activeFilter.kinds);
    return events.filter((ev) => kindSet.has(ev.kind));
  }, [events, filterId]);

  const groupedEvents = useMemo(() => {
    const groups: Array<{ minute: string; items: JournalEventItem[] }> = [];
    for (const ev of filteredEvents) {
      const minute = formatMinuteBucket(ev.ts) || "—";
      const last = groups[groups.length - 1];
      if (last && last.minute === minute) {
        last.items.push(ev);
      } else {
        groups.push({ minute, items: [ev] });
      }
    }
    return groups;
  }, [filteredEvents]);

  const connectedNodes = useMemo(() => {
    if (!selectedNode) return [];
    const seen = new Set<string>();
    const list: SceneNode[] = [];
    for (const pid of selectedNode.parentIds) {
      const n = scene.nodesById[pid];
      if (n && !seen.has(n.id)) {
        seen.add(n.id);
        list.push(n);
      }
    }
    for (const n of scene.nodes) {
      if (n.parentIds.includes(selectedNode.id) && !seen.has(n.id)) {
        seen.add(n.id);
        list.push(n);
      }
    }
    return list;
  }, [scene.nodes, scene.nodesById, selectedNode]);

  if (!open) {
    return null;
  }

  return (
    <aside
      className="agent-sidepanel"
      data-testid="goal-side-panel"
      aria-label="Panneau d'inspection et journal"
    >
      <div className="agent-sidepanel__head">
        <div className="segmented" role="tablist" aria-label="Onglets du panneau">
          <button
            type="button"
            role="tab"
            className="segmented__item"
            aria-selected={tab === "details"}
            onClick={() => onTabChange("details")}
          >
            Détails
          </button>
          <button
            type="button"
            role="tab"
            className="segmented__item"
            aria-selected={tab === "journal"}
            onClick={() => onTabChange("journal")}
          >
            Journal {events.length > 0 ? `(${events.length})` : ""}
          </button>
        </div>

        <button
          type="button"
          className="icon-btn icon-btn--sm"
          aria-label="Replier le panneau"
          title="Replier le panneau (⌘\)"
          onClick={onToggleOpen}
        >
          <Icon name="x" size={14} />
        </button>
      </div>

      <div className="agent-sidepanel__body">
        {tab === "details" && (
          <div className="agent-sidepanel__details" data-testid="goal-node-inspector">
            {selectedNode ? (
              <>
                <header className="agent-detail__head">
                  <div className="agent-detail__meta">
                    <span className="goal-node__role">
                      <Icon name={selectedNode.icon} size={14} />
                      {selectedNode.detail.roleLabel}
                    </span>
                    <span className={selectedNode.detail.statusBadgeClass}>
                      {selectedNode.detail.statusLabel}
                    </span>
                  </div>
                  <h3 className="agent-detail__title">{selectedNode.label}</h3>
                  <div className="agent-detail__tags">
                    {selectedNode.detail.model && (
                      <span className="tag" title={selectedNode.detail.model}>
                        {formatModelLabel(selectedNode.detail.model)}
                      </span>
                    )}
                    {selectedNode.detail.escalatedFrom && (
                      <span className="badge badge--warn">
                        Escalade depuis {formatModelLabel(selectedNode.detail.escalatedFrom)}
                      </span>
                    )}
                    {selectedNode.detail.lastTool && (
                      <span className="tag mono">{selectedNode.detail.lastTool}</span>
                    )}
                  </div>
                </header>

                {selectedNode.detail.reason && (
                  <p className="agent-detail__text">{selectedNode.detail.reason}</p>
                )}

                {selectedNode.detail.stats.length > 0 && (
                  <div className="goal-inspector__stats">
                    {selectedNode.detail.stats.map((st) => (
                      <div key={st.label} className="goal-inspector__stat">
                        <span>{st.label}</span>
                        <strong>{st.value}</strong>
                      </div>
                    ))}
                  </div>
                )}

                {selectedNode.detail.instructions &&
                  selectedNode.detail.instructions !== selectedNode.detail.reason && (
                    <div className="goal-inspector__block">
                      <span className="goal-inspector__label">Mission</span>
                      <p className="goal-inspector__text">{selectedNode.detail.instructions}</p>
                    </div>
                  )}

                {selectedNode.detail.result && (
                  <div className="goal-inspector__block">
                    <span className="goal-inspector__label">Résultat</span>
                    <p className="goal-inspector__text">{selectedNode.detail.result}</p>
                  </div>
                )}

                {selectedNode.detail.error && (
                  <div className="goal-inspector__block">
                    <span className="goal-inspector__label">Erreur</span>
                    <p className="goal-inspector__error">{selectedNode.detail.error}</p>
                  </div>
                )}

                {selectedNode.detail.criteria && selectedNode.detail.criteria.length > 0 && (
                  <div className="goal-inspector__block">
                    <span className="goal-inspector__label">Critères de validation</span>
                    <ul className="agent-detail__criteria">
                      {selectedNode.detail.criteria.map((c) => (
                        <li key={c.label} data-verified={c.verified ? "true" : "false"}>
                          <Icon name={c.verified ? "check" : "minus"} size={12} />
                          <span>{c.label}</span>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}

                {selectedNode.detail.allowedModels &&
                  selectedNode.detail.allowedModels.length > 0 && (
                    <div className="goal-inspector__block">
                      <span className="goal-inspector__label">Modèles autorisés</span>
                      <div className="cluster">
                        {selectedNode.detail.allowedModels.map((m) => (
                          <span key={m} className="tag" title={m}>
                            {formatModelLabel(m)}
                          </span>
                        ))}
                      </div>
                    </div>
                  )}

                {selectedNode.detail.runs && selectedNode.detail.runs.length > 0 && (
                  <div className="goal-inspector__block">
                    <span className="goal-inspector__label">
                      Tentatives ({selectedNode.detail.runs.length})
                    </span>
                    <ul className="agent-detail__runs">
                      {selectedNode.detail.runs.map((run) => (
                        <li key={run.id} className="agent-detail__run">
                          <div className="agent-detail__run-top">
                            <span>{formatModelLabel(run.model)}</span>
                            <span className="mono">
                              {run.status} · ${run.cost_usd.toFixed(4)}
                            </span>
                          </div>
                          {run.last_tool && (
                            <span className="agent-detail__run-tool mono">{run.last_tool}</span>
                          )}
                          {run.error && (
                            <span className="agent-detail__run-err">{run.error}</span>
                          )}
                        </li>
                      ))}
                    </ul>
                  </div>
                )}

                {selectedNode.id === HEARTBEAT_ORCHESTRATOR_NODE_ID && onLaunchHeartbeat && (
                  <form className="goal-inspector__block" onSubmit={handleLaunchHeartbeatSubmit}>
                    <span className="goal-inspector__label">Piloter Heartbeat</span>
                    <div className="cluster" style={{ marginBottom: "0.5rem" }}>
                      <select
                        className="select"
                        aria-label="Domaine Heartbeat"
                        value={hbDomain}
                        onChange={(e) =>
                          setHbDomain(
                            e.target.value as
                              | "ops"
                              | "business"
                              | "engineering"
                              | "growth_support"
                              | "full_audit"
                          )
                        }
                        disabled={actionBusy}
                      >
                        <option value="ops">Ops &amp; Monitoring</option>
                        <option value="business">Business &amp; Billing</option>
                        <option value="engineering">Engineering</option>
                        <option value="growth_support">Support &amp; Croissance</option>
                        <option value="full_audit">Audit 360°</option>
                      </select>
                      <select
                        className="select"
                        aria-label="Environnement Heartbeat"
                        value={hbEnv}
                        onChange={(e) => setHbEnv(e.target.value as "prod" | "local")}
                        disabled={actionBusy}
                      >
                        <option value="prod">Prod</option>
                        <option value="local">Local</option>
                      </select>
                    </div>
                    <input
                      type="text"
                      className="input"
                      placeholder="Mission Heartbeat (optionnel, défaut selon le domaine)…"
                      value={hbMission}
                      onChange={(e) => setHbMission(e.target.value)}
                      disabled={actionBusy}
                      style={{ marginBottom: "0.5rem", width: "100%" }}
                    />
                    <button
                      type="submit"
                      className="btn btn--primary btn--sm"
                      disabled={actionBusy}
                    >
                      <Icon name="play" size={13} />
                      Lancer Heartbeat
                    </button>
                  </form>
                )}

                {connectedNodes.length > 0 && (
                  <div className="goal-inspector__block">
                    <span className="goal-inspector__label">Connexions</span>
                    <div className="cluster">
                      {connectedNodes.map((n) => (
                        <button
                          key={n.id}
                          type="button"
                          className="goal-inspector__dep-chip"
                          onClick={() => onSelectAndFocus(n.id)}
                        >
                          <Icon name={n.icon} size={12} />
                          {n.label}
                        </button>
                      ))}
                    </div>
                  </div>
                )}
              </>
            ) : (
              <div className="agent-sidepanel__empty">
                <p>
                  Sélectionne un agent sur la carte pour inspecter son état, son modèle et ses
                  exécutions.
                </p>
                <div className="cluster">
                  {scene.nodes.slice(0, 4).map((n) => (
                    <button
                      key={n.id}
                      type="button"
                      className="goal-inspector__dep-chip"
                      onClick={() => onSelectAndFocus(n.id)}
                    >
                      <Icon name={n.icon} size={12} />
                      {n.label}
                    </button>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}

        {tab === "journal" && (
          <div className="agent-sidepanel__journal" data-testid="goal-journal-list">
            {selectedNode && (
              <div className="agent-journal__current" data-testid="subagent-current-task">
                <div className="agent-journal__current-head">
                  <span className="goal-inspector__label">Tâche actuelle</span>
                  {currentTask && (
                    <span className={`badge ${currentTask.badgeClass}`}>
                      {currentTask.statusLabel}
                    </span>
                  )}
                </div>
                {currentTask?.active ? (
                  <div className="agent-journal__current-body">
                    <div className="agent-journal__current-title">{currentTask.title}</div>
                    {currentTask.description && (
                      <p className="agent-journal__current-desc">{currentTask.description}</p>
                    )}
                    {currentTask.lastTool && (
                      <div className="agent-journal__current-tool mono">
                        Outil : {currentTask.lastTool}
                      </div>
                    )}
                  </div>
                ) : (
                  <p className="agent-journal__current-idle">
                    Aucune tâche en cours pour {selectedNode.label}.
                  </p>
                )}
              </div>
            )}
            <div className="goal-inspector__block" style={{ marginBottom: "0.25rem" }}>
              <span className="goal-inspector__label">
                {selectedNode
                  ? `Historique · ${selectedNode.label}`
                  : "Historique global"}
              </span>
            </div>
            <div className="agent-journal__filters" role="group" aria-label="Filtrer le journal">
              {JOURNAL_FILTERS.map((f) => (
                <button
                  key={f.id}
                  type="button"
                  className="agent-journal__chip"
                  aria-pressed={filterId === f.id}
                  onClick={() => setFilterId(f.id)}
                >
                  {f.label}
                </button>
              ))}
            </div>

            {groupedEvents.length === 0 ? (
              <p className="agent-sidepanel__empty">
                {selectedNode
                  ? `Aucun événement enregistré pour ${selectedNode.label}.`
                  : focusGoal
                    ? "Aucun événement pour ce filtre."
                    : "Lance un objectif depuis la conversation (/goal) pour suivre sa chronologie ici."}
              </p>
            ) : (
              <div className="agent-journal__groups">
                {groupedEvents.map((group) => (
                  <div key={group.minute} className="agent-journal__group">
                    <span className="agent-journal__minute mono">{group.minute}</span>
                    <ul className="agent-journal__list">
                      {group.items.map((ev) => {
                        const targetNodeId =
                          ev.subtask_id && scene.nodesById[ev.subtask_id] ? ev.subtask_id : null;
                        return (
                          <li key={ev.id} className="agent-journal__item">
                            {targetNodeId ? (
                              <button
                                type="button"
                                className="agent-journal__btn"
                                onClick={() => onSelectAndFocus(targetNodeId)}
                              >
                                <span className="agent-journal__icon">
                                  <Icon name={EVENT_ICON[ev.kind] ?? "zap"} size={13} />
                                </span>
                                <span className="agent-journal__content">
                                  <span className="agent-journal__row">
                                    <span className="badge">
                                      {EVENT_KIND_LABELS[ev.kind] ?? ev.kind}
                                    </span>
                                    <span className="agent-journal__rel">
                                      {formatRelativeTime(ev.ts)}
                                    </span>
                                  </span>
                                  <span className="agent-journal__msg">{ev.message}</span>
                                  {ev.goalTitle && effectiveGoals.length > 1 && (
                                    <span className="agent-journal__goal">{ev.goalTitle}</span>
                                  )}
                                </span>
                              </button>
                            ) : (
                              <div className="agent-journal__row-box">
                                <span className="agent-journal__icon">
                                  <Icon name={EVENT_ICON[ev.kind] ?? "zap"} size={13} />
                                </span>
                                <span className="agent-journal__content">
                                  <span className="agent-journal__row">
                                    <span className="badge">
                                      {EVENT_KIND_LABELS[ev.kind] ?? ev.kind}
                                    </span>
                                    <span className="agent-journal__rel">
                                      {formatRelativeTime(ev.ts)}
                                    </span>
                                  </span>
                                  <span className="agent-journal__msg">{ev.message}</span>
                                  {ev.goalTitle && effectiveGoals.length > 1 && (
                                    <span className="agent-journal__goal">{ev.goalTitle}</span>
                                  )}
                                </span>
                              </div>
                            )}
                          </li>
                        );
                      })}
                    </ul>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
      </div>
    </aside>
  );
}
