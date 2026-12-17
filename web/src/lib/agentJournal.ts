import {
  GENERAL_SUBAGENT_NODE_ID,
  HEARTBEAT_ORCHESTRATOR_NODE_ID,
  type SceneNode,
} from "./agentScene";
import type {
  GoalEventRecord,
  GoalRecord,
  SubagentStatusPayload,
} from "../types/generated";

export const JOURNAL_FILTERS: Array<{
  id: string;
  label: string;
  kinds?: GoalEventRecord["kind"][];
}> = [
  { id: "all", label: "Tous" },
  { id: "spawn", label: "Délégation", kinds: ["plan", "spawn", "split"] },
  { id: "switch_model", label: "Escalade", kinds: ["switch_model", "watchdog"] },
  { id: "verify", label: "Audit", kinds: ["verify", "complete"] },
  { id: "error", label: "Erreur", kinds: ["error", "pause"] },
];

export type CurrentTaskItem = {
  id: string;
  title: string;
  description: string | null;
  lastTool: string | null;
  model?: string | null;
  statusLabel: string;
  badgeClass: string;
  goalTitle: string | null;
};

export type CurrentTasksState = {
  active: boolean;
  statusLabel: string;
  badgeClass: string;
  items: CurrentTaskItem[];
};

export type JournalEventItem = GoalEventRecord & { goalTitle?: string };

const ACTIVE_TASK_STATUSES = new Set([
  "running",
  "retrying",
  "stalled",
  "planning",
  "verifying",
  "waiting_user",
  "waiting_approval",
]);

export function extractRoleProfile(node: SceneNode | null): string | null {
  if (!node) return null;
  if (node.roleProfile) return node.roleProfile;
  if (node.id.includes("subrole:")) {
    return node.id.split("subrole:")[1] ?? null;
  }
  return node.detail.runs?.[0]?.role_profile ?? null;
}

export function isHeartbeatGoalRecord(goal: GoalRecord): boolean {
  return (
    goal.title.toLowerCase().includes("heartbeat") ||
    goal.goal.toLowerCase().includes("heartbeat") ||
    goal.subtasks.some((s) => s.role_profile === "heartbeat_ops")
  );
}

export function formatRelativeTime(iso: string): string {
  const ts = Date.parse(iso);
  if (!Number.isFinite(ts)) return "";
  const diffSec = Math.max(0, Math.round((Date.now() - ts) / 1000));
  if (diffSec < 45) return "à l'instant";
  if (diffSec < 3600) return `il y a ${Math.round(diffSec / 60)} min`;
  if (diffSec < 86400) return `il y a ${Math.round(diffSec / 3600)} h`;
  return new Date(ts).toLocaleDateString("fr-FR", { day: "2-digit", month: "short" });
}

export function formatMinuteBucket(iso: string): string {
  if (!iso) return "";
  try {
    const d = new Date(iso);
    if (!Number.isFinite(d.getTime())) return "";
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

export function computeEffectiveGoals(
  allGoals?: GoalRecord[],
  focusGoal?: GoalRecord | null
): GoalRecord[] {
  const byId = new Map<string, GoalRecord>();
  for (const g of allGoals ?? []) {
    byId.set(g.id, g);
  }
  if (focusGoal) {
    byId.set(focusGoal.id, focusGoal);
  }
  return Array.from(byId.values());
}

export function computeCurrentTasks(
  selectedNode: SceneNode | null,
  focusGoal: GoalRecord | null,
  effectiveGoals: GoalRecord[],
  liveSubagents?: Record<string, SubagentStatusPayload>
): CurrentTasksState | null {
  if (!selectedNode) return null;
  const roleProfile = extractRoleProfile(selectedNode);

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
          statusLabel: selectedNode.detail.statusLabel,
          badgeClass: selectedNode.detail.statusBadgeClass,
          items: [
            {
              id: sub.id,
              title: sub.title,
              description: sub.description || sub.instructions || null,
              lastTool: selectedNode.detail.lastTool ?? null,
              model: selectedNode.detail.model || null,
              statusLabel: selectedNode.detail.statusLabel,
              badgeClass: selectedNode.detail.statusBadgeClass,
              goalTitle: focusGoal.title,
            },
          ],
        };
      }
    }

    if (roleProfile && liveSubagents) {
      const lives = Object.values(liveSubagents).filter(
        (ls) => ls.role_profile === roleProfile && ACTIVE_TASK_STATUSES.has(ls.status)
      );
      if (lives.length > 0) {
        return {
          active: true,
          statusLabel: lives.length > 1 ? `${lives.length} en cours` : "En cours",
          badgeClass: "badge--accent",
          items: lives.map((live) => ({
            id: live.run_id,
            title: live.title,
            description: null,
            lastTool: live.last_tool || null,
            model: live.model || null,
            statusLabel: live.status === "retrying" ? "Nouvelle tentative" : "En cours",
            badgeClass: "badge--accent",
            goalTitle: null,
          })),
        };
      }
    }

    if (roleProfile) {
      const items: CurrentTaskItem[] = [];
      for (const g of effectiveGoals) {
        if (!ACTIVE_TASK_STATUSES.has(g.status)) continue;
        for (const activeSub of g.subtasks) {
          if (
            activeSub.role_profile === roleProfile &&
            ACTIVE_TASK_STATUSES.has(activeSub.status)
          ) {
            const activeRun = activeSub.runs[activeSub.runs.length - 1];
            items.push({
              id: activeSub.id,
              title: activeSub.title,
              description: activeSub.description || activeSub.instructions || null,
              lastTool: activeRun?.last_tool || null,
              model: activeRun?.model || null,
              statusLabel: "En cours",
              badgeClass: "badge--accent",
              goalTitle: g.title,
            });
          }
        }
      }
      if (items.length > 0) {
        return {
          active: true,
          statusLabel: items.length > 1 ? `${items.length} en cours` : "En cours",
          badgeClass: "badge--accent",
          items,
        };
      }
    }

    if (ACTIVE_TASK_STATUSES.has(selectedNode.status)) {
      return {
        active: true,
        statusLabel: selectedNode.detail.statusLabel,
        badgeClass: selectedNode.detail.statusBadgeClass,
        items: [
          {
            id: selectedNode.id,
            title: selectedNode.label,
            description: selectedNode.detail.reason || null,
            lastTool: selectedNode.detail.lastTool ?? null,
            model: selectedNode.detail.model || null,
            statusLabel: selectedNode.detail.statusLabel,
            badgeClass: selectedNode.detail.statusBadgeClass,
            goalTitle: null,
          },
        ],
      };
    }

    return {
      active: false,
      statusLabel: selectedNode.detail.statusLabel,
      badgeClass: selectedNode.detail.statusBadgeClass,
      items: [],
    };
  }

  if (selectedNode.id === HEARTBEAT_ORCHESTRATOR_NODE_ID) {
    const activeHb = effectiveGoals.find(
      (g) => isHeartbeatGoalRecord(g) && ACTIVE_TASK_STATUSES.has(g.status)
    );
    if (activeHb) {
      return {
        active: true,
        statusLabel: "En cours",
        badgeClass: "badge--accent",
        items: [
          {
            id: activeHb.id,
            title: activeHb.title,
            description: activeHb.current_phase || activeHb.goal,
            lastTool: null,
            statusLabel: "En cours",
            badgeClass: "badge--accent",
            goalTitle: null,
          },
        ],
      };
    }
  } else if (roleProfile && liveSubagents) {
    const lives = Object.values(liveSubagents).filter(
      (ls) => ls.role_profile === roleProfile && ACTIVE_TASK_STATUSES.has(ls.status)
    );
    if (lives.length > 0) {
      return {
        active: true,
        statusLabel: lives.length > 1 ? `${lives.length} en cours` : "En cours",
        badgeClass: "badge--accent",
        items: lives.map((live) => ({
          id: live.run_id,
          title: live.title,
          description: null,
          lastTool: live.last_tool || null,
          model: live.model || null,
          statusLabel: live.status === "retrying" ? "Nouvelle tentative" : "En cours",
          badgeClass: "badge--accent",
          goalTitle: null,
        })),
      };
    }
  } else if (
    (selectedNode.kind === "orchestrator" || selectedNode.kind === "verifier") &&
    focusGoal &&
    ACTIVE_TASK_STATUSES.has(focusGoal.status)
  ) {
    return {
      active: true,
      statusLabel: selectedNode.detail.statusLabel,
      badgeClass: selectedNode.detail.statusBadgeClass,
      items: [
        {
          id: focusGoal.id,
          title: focusGoal.title,
          description: focusGoal.current_phase || focusGoal.goal,
          lastTool: null,
          statusLabel: selectedNode.detail.statusLabel,
          badgeClass: selectedNode.detail.statusBadgeClass,
          goalTitle: null,
        },
      ],
    };
  }

  if (ACTIVE_TASK_STATUSES.has(selectedNode.status)) {
    return {
      active: true,
      statusLabel: selectedNode.detail.statusLabel,
      badgeClass: selectedNode.detail.statusBadgeClass,
      items: [
        {
          id: selectedNode.id,
          title: selectedNode.label,
          description: selectedNode.detail.reason || null,
          lastTool: selectedNode.detail.lastTool ?? null,
          model: selectedNode.detail.model || null,
          statusLabel: selectedNode.detail.statusLabel,
          badgeClass: selectedNode.detail.statusBadgeClass,
          goalTitle: null,
        },
      ],
    };
  }

  return {
    active: false,
    statusLabel: selectedNode.detail.statusLabel,
    badgeClass: selectedNode.detail.statusBadgeClass,
    items: [],
  };
}

export function computeJournalEvents(
  selectedNode: SceneNode | null,
  focusGoal: GoalRecord | null,
  effectiveGoals: GoalRecord[],
  liveSubagents?: Record<string, SubagentStatusPayload>
): JournalEventItem[] {
  if (selectedNode?.kind === "system") return [];

  if (selectedNode?.id === GENERAL_SUBAGENT_NODE_ID) {
    return Object.values(liveSubagents ?? {})
      .filter((ls) => ls.role_profile === "general_subagent")
      .reverse()
      .map<JournalEventItem>((ls) => ({
        id: ls.run_id,
        goal_id: GENERAL_SUBAGENT_NODE_ID,
        subtask_id: ls.subtask_id,
        run_id: ls.run_id,
        ts: "",
        kind:
          ls.status === "failed"
            ? "error"
            : ls.status === "completed"
              ? "complete"
              : "spawn",
        message: ls.error ? `${ls.title} — ${ls.error}` : ls.title,
        metadata: {},
      }));
  }

  const roleProfile = extractRoleProfile(selectedNode);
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
}

export function filterJournalEvents(
  events: JournalEventItem[],
  filterId: string
): JournalEventItem[] {
  const activeFilter = JOURNAL_FILTERS.find((f) => f.id === filterId);
  if (!activeFilter?.kinds) return events;
  const kindSet = new Set(activeFilter.kinds);
  return events.filter((ev) => kindSet.has(ev.kind));
}

export function groupJournalEvents(
  events: JournalEventItem[]
): Array<{ minute: string; items: JournalEventItem[] }> {
  const groups: Array<{ minute: string; items: JournalEventItem[] }> = [];
  for (const ev of events) {
    const minute = formatMinuteBucket(ev.ts) || "Session";
    const last = groups[groups.length - 1];
    if (last && last.minute === minute) {
      last.items.push(ev);
    } else {
      groups.push({ minute, items: [ev] });
    }
  }
  return groups;
}
