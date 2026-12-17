import { useMemo, useState } from "react";
import {
  JOURNAL_FILTERS,
  filterJournalEvents,
  formatRelativeTime,
  groupJournalEvents,
  type CurrentTasksState,
  type JournalEventItem,
} from "../../../lib/agentJournal";
import type { AgentScene, SceneNode } from "../../../lib/agentScene";
import { EVENT_KIND_LABELS } from "../../../lib/goalTopology";
import { formatModelLabel } from "../../../lib/modelLabels";
import type { GoalEventRecord, GoalRecord } from "../../../types/generated";
import { Icon, type IconName } from "../../Icon";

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
  sleep: "pause",
  wake: "play",
  pivot: "workflow",
  revenue_check: "shield",
  secret_request: "alert",
  complete: "check",
  error: "x",
};

export interface AgentJournalProps {
  scene: AgentScene;
  selectedNode: SceneNode | null;
  focusGoal: GoalRecord | null;
  effectiveGoalsCount: number;
  currentTasks: CurrentTasksState | null;
  events: JournalEventItem[];
  onSelectAndFocus: (nodeId: string | null) => void;
}

export function AgentJournal({
  scene,
  selectedNode,
  focusGoal,
  effectiveGoalsCount,
  currentTasks,
  events,
  onSelectAndFocus,
}: AgentJournalProps) {
  const [filterId, setFilterId] = useState("all");

  const filteredEvents = useMemo(
    () => filterJournalEvents(events, filterId),
    [events, filterId]
  );
  const groupedEvents = useMemo(
    () => groupJournalEvents(filteredEvents),
    [filteredEvents]
  );

  return (
    <div className="agent-panel__journal" data-testid="goal-journal-list">
      {selectedNode && (
        <div className="agent-journal__current" data-testid="subagent-current-task">
          <div className="agent-journal__current-head">
            <span className="agent-panel__label">
              {currentTasks && currentTasks.items.length > 1
                ? `Tâches actuelles (${currentTasks.items.length})`
                : "Tâche actuelle"}
            </span>
            {currentTasks && (
              <span className={`badge ${currentTasks.badgeClass}`}>
                {currentTasks.statusLabel}
              </span>
            )}
          </div>
          {currentTasks?.active ? (
            <ul className="agent-journal__current-list">
              {currentTasks.items.map((item) => (
                <li key={item.id} className="agent-journal__current-item">
                  <div className="agent-journal__current-item-head">
                    <span className="agent-journal__current-title">{item.title}</span>
                    {item.model && (
                      <span className="tag" title={item.model}>
                        {formatModelLabel(item.model)}
                      </span>
                    )}
                  </div>
                  {item.description && (
                    <p className="agent-journal__current-desc">{item.description}</p>
                  )}
                  {item.lastTool && (
                    <div className="agent-journal__current-tool mono">
                      Outil : {item.lastTool}
                    </div>
                  )}
                </li>
              ))}
            </ul>
          ) : (
            <p className="agent-journal__current-idle">
              Aucune tâche en cours pour {selectedNode.label}.
            </p>
          )}
        </div>
      )}

      <div className="agent-panel__journal-title">
        <span className="agent-panel__label">
          {selectedNode ? `Historique · ${selectedNode.label}` : "Historique global"}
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
        <p className="agent-panel__empty">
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
                  const body = (
                    <>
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
                        {ev.goalTitle && effectiveGoalsCount > 1 && (
                          <span className="agent-journal__goal">{ev.goalTitle}</span>
                        )}
                      </span>
                    </>
                  );
                  return (
                    <li key={ev.id} className="agent-journal__item">
                      {targetNodeId ? (
                        <button
                          type="button"
                          className="agent-journal__btn"
                          onClick={() => onSelectAndFocus(targetNodeId)}
                        >
                          {body}
                        </button>
                      ) : (
                        <div className="agent-journal__row-box">{body}</div>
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
  );
}
