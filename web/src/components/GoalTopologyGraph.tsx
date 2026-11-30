import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import { formatModelLabel } from "../lib/modelLabels";
import {
  EVENT_KIND_LABELS,
  ORCHESTRATOR_NODE_ID,
  SUBTASK_STATUS_META,
  VERIFIER_NODE_ID,
  buildCubicBezierPath,
  type AgentVisualStatus,
  type GoalTopology,
  type TopologyEdge,
  type TopologySubtaskNode,
} from "../lib/goalTopology";
import type { GoalRecord } from "../types/generated";
import { Icon } from "./Icon";

interface GoalTopologyGraphProps {
  goal: GoalRecord;
  topology: GoalTopology;
}

interface MeasuredEdge extends TopologyEdge {
  d: string;
  fromX: number;
  fromY: number;
  toX: number;
  toY: number;
}

function clamp01(value: number): number {
  if (!Number.isFinite(value)) return 0;
  return Math.min(1, Math.max(0, value));
}

function formatShortTime(iso: string): string {
  if (!iso) return "";
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return "";
  return parsed.toLocaleTimeString("fr-FR", {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

export function GoalTopologyGraph({ goal, topology }: GoalTopologyGraphProps) {
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [hoveredNodeId, setHoveredNodeId] = useState<string | null>(null);
  const [measuredEdges, setMeasuredEdges] = useState<MeasuredEdge[]>([]);
  const [planeSize, setPlaneSize] = useState<{ width: number; height: number }>({
    width: 0,
    height: 0,
  });

  const planeRef = useRef<HTMLDivElement | null>(null);
  const nodeRefs = useRef<Map<string, HTMLElement>>(new Map());
  const rafRef = useRef<number | null>(null);

  const registerNodeRef = useCallback(
    (nodeId: string) => (el: HTMLElement | null) => {
      if (el) {
        nodeRefs.current.set(nodeId, el);
      } else {
        nodeRefs.current.delete(nodeId);
      }
    },
    []
  );

  // Si un sous-agent sélectionné disparaît après une replanification, referme proprement
  useEffect(() => {
    if (
      selectedNodeId &&
      selectedNodeId !== ORCHESTRATOR_NODE_ID &&
      selectedNodeId !== VERIFIER_NODE_ID &&
      !topology.nodesById[selectedNodeId]
    ) {
      setSelectedNodeId(null);
    }
  }, [selectedNodeId, topology.nodesById]);

  const measureConduits = useCallback(() => {
    const plane = planeRef.current;
    if (!plane) return;
    const planeRect = plane.getBoundingClientRect();
    if (planeRect.width === 0 && planeRect.height === 0) {
      return;
    }

    const isVertical =
      typeof window !== "undefined" && window.matchMedia?.("(max-width: 760px)")?.matches;
    const orientation = isVertical ? "vertical" : "horizontal";

    const nextWidth = Math.max(plane.scrollWidth, Math.round(planeRect.width));
    const nextHeight = Math.max(plane.scrollHeight, Math.round(planeRect.height));
    setPlaneSize((prev) =>
      prev.width === nextWidth && prev.height === nextHeight
        ? prev
        : { width: nextWidth, height: nextHeight }
    );

    const nextEdges: MeasuredEdge[] = [];
    for (const edge of topology.edges) {
      const fromEl = nodeRefs.current.get(edge.fromId);
      const toEl = nodeRefs.current.get(edge.toId);
      if (!fromEl || !toEl) continue;

      const fromRect = fromEl.getBoundingClientRect();
      const toRect = toEl.getBoundingClientRect();
      if (fromRect.width === 0 && toRect.width === 0) continue;

      const fromPoint =
        orientation === "vertical"
          ? {
              x: fromRect.left - planeRect.left + fromRect.width / 2,
              y: fromRect.bottom - planeRect.top,
            }
          : {
              x: fromRect.right - planeRect.left,
              y: fromRect.top - planeRect.top + fromRect.height / 2,
            };

      const toPoint =
        orientation === "vertical"
          ? {
              x: toRect.left - planeRect.left + toRect.width / 2,
              y: toRect.top - planeRect.top,
            }
          : {
              x: toRect.left - planeRect.left,
              y: toRect.top - planeRect.top + toRect.height / 2,
            };

      nextEdges.push({
        ...edge,
        d: buildCubicBezierPath(fromPoint, toPoint, orientation),
        fromX: Math.round(fromPoint.x * 10) / 10,
        fromY: Math.round(fromPoint.y * 10) / 10,
        toX: Math.round(toPoint.x * 10) / 10,
        toY: Math.round(toPoint.y * 10) / 10,
      });
    }
    setMeasuredEdges(nextEdges);
  }, [topology.edges]);

  const scheduleMeasure = useCallback(() => {
    if (typeof window === "undefined") return;
    if (rafRef.current !== null) {
      window.cancelAnimationFrame(rafRef.current);
    }
    rafRef.current = window.requestAnimationFrame(() => {
      rafRef.current = null;
      measureConduits();
    });
  }, [measureConduits]);

  useLayoutEffect(() => {
    measureConduits();
  }, [measureConduits, topology.waves.length, goal.status]);

  useEffect(() => {
    const plane = planeRef.current;
    if (!plane) return;

    let ro: ResizeObserver | null = null;
    if (typeof ResizeObserver !== "undefined") {
      ro = new ResizeObserver(() => {
        scheduleMeasure();
      });
      ro.observe(plane);
      for (const el of nodeRefs.current.values()) {
        ro.observe(el);
      }
    }

    const onResize = () => scheduleMeasure();
    window.addEventListener("resize", onResize, { passive: true });

    return () => {
      ro?.disconnect();
      window.removeEventListener("resize", onResize);
      if (rafRef.current !== null) {
        window.cancelAnimationFrame(rafRef.current);
        rafRef.current = null;
      }
    };
  }, [scheduleMeasure, topology.waves]);

  const focusedNodeId = hoveredNodeId ?? selectedNodeId;

  const connectedNodeIds = useMemo(() => {
    if (!focusedNodeId) return null;
    const set = new Set<string>([focusedNodeId]);
    for (const edge of topology.edges) {
      if (edge.fromId === focusedNodeId) set.add(edge.toId);
      if (edge.toId === focusedNodeId) set.add(edge.fromId);
    }
    return set;
  }, [focusedNodeId, topology.edges]);

  const toggleSelect = (nodeId: string) => {
    setSelectedNodeId((prev) => (prev === nodeId ? null : nodeId));
  };

  const selectedSubtaskNode: TopologySubtaskNode | null =
    selectedNodeId &&
    selectedNodeId !== ORCHESTRATOR_NODE_ID &&
    selectedNodeId !== VERIFIER_NODE_ID
      ? (topology.nodesById[selectedNodeId] ?? null)
      : null;

  const orchStatusMeta = SUBTASK_STATUS_META[topology.orchestrator.visualStatus];
  const verifStatusMeta = SUBTASK_STATUS_META[topology.verifier.visualStatus];

  return (
    <div className="goal-dag" data-testid={`goal-dag-${goal.id}`}>
      <div className="goal-dag__legend" aria-label="Légende de topologie">
        <span className="goal-dag__legend-item">
          <span className="goal-dag__legend-dot" data-state="running" aria-hidden="true" />
          Flux actif
        </span>
        <span className="goal-dag__legend-item">
          <span className="goal-dag__legend-dot" data-state="completed" aria-hidden="true" />
          Validé
        </span>
        <span className="goal-dag__legend-item">
          <span className="goal-dag__legend-dot" data-state="stalled" aria-hidden="true" />
          Watchdog / Relance
        </span>
        <span className="goal-dag__legend-hint">
          Cliquer sur un nœud pour inspecter l'agent
        </span>
      </div>

      <div className="goal-dag__viewport">
        <div className="goal-dag__plane" ref={planeRef}>
          {measuredEdges.length > 0 && planeSize.width > 0 && planeSize.height > 0 && (
            <svg
              className="goal-dag__svg"
              width={planeSize.width}
              height={planeSize.height}
              viewBox={`0 0 ${planeSize.width} ${planeSize.height}`}
              aria-hidden="true"
            >
              {measuredEdges.map((edge) => {
                const isConnected =
                  focusedNodeId !== null &&
                  (edge.fromId === focusedNodeId || edge.toId === focusedNodeId);
                const isDimmed = focusedNodeId !== null && !isConnected;
                return (
                  <g
                    key={edge.id}
                    className="goal-dag__edge-group"
                    data-state={edge.state}
                    data-connected={isConnected ? "true" : undefined}
                    data-dimmed={isDimmed ? "true" : undefined}
                  >
                    <path className="goal-dag__edge-base" d={edge.d} />
                    {edge.state === "active" && (
                      <path className="goal-dag__edge-pulse" d={edge.d} pathLength={100} />
                    )}
                    <circle
                      className="goal-dag__edge-port"
                      cx={edge.fromX}
                      cy={edge.fromY}
                      r={2.6}
                    />
                    <circle
                      className="goal-dag__edge-port"
                      cx={edge.toX}
                      cy={edge.toY}
                      r={2.8}
                    />
                  </g>
                );
              })}
            </svg>
          )}

          {/* Colonne 0 : Orchestrateur racine */}
          <div className="goal-dag__col goal-dag__col--endpoint">
            <div className="goal-dag__col-head">
              <span className="goal-dag__col-label">Pilotage</span>
            </div>
            <button
              ref={registerNodeRef(ORCHESTRATOR_NODE_ID)}
              type="button"
              className="goal-node goal-node--orchestrator"
              data-status={topology.orchestrator.visualStatus}
              data-selected={selectedNodeId === ORCHESTRATOR_NODE_ID ? "true" : undefined}
              data-dimmed={
                connectedNodeIds && !connectedNodeIds.has(ORCHESTRATOR_NODE_ID)
                  ? "true"
                  : undefined
              }
              aria-pressed={selectedNodeId === ORCHESTRATOR_NODE_ID}
              data-testid={`dag-node-${ORCHESTRATOR_NODE_ID}`}
              onClick={() => toggleSelect(ORCHESTRATOR_NODE_ID)}
              onMouseEnter={() => setHoveredNodeId(ORCHESTRATOR_NODE_ID)}
              onMouseLeave={() => setHoveredNodeId(null)}
            >
              <div className="goal-node__top">
                <span className="goal-node__role">
                  <Icon name="cpu" size={14} />
                  Orchestrateur
                </span>
                <span className={orchStatusMeta.badgeClass}>
                  {goal.status === "planning" ? "Plan" : orchStatusMeta.label}
                </span>
              </div>
              <div className="goal-node__title">
                {formatModelLabel(topology.orchestrator.model) || "Auto"}
              </div>
              <div className="goal-node__phase">{topology.orchestrator.currentPhase}</div>
              <div className="goal-node__foot">
                <span>
                  {topology.orchestrator.completedSubtasksCount}/
                  {topology.orchestrator.totalSubtasksCount} sous-tâches
                </span>
                {topology.orchestrator.activeWorkersCount > 0 && (
                  <span className="goal-node__live-tag">
                    <span className="dot" aria-hidden="true" />
                    {topology.orchestrator.activeWorkersCount} actif
                    {topology.orchestrator.activeWorkersCount > 1 ? "s" : ""}
                  </span>
                )}
              </div>
            </button>
          </div>

          {/* Colonnes intermédiaires : Vagues topologiques de sous-agents */}
          {topology.waves.length === 0 ? (
            <div className="goal-dag__col goal-dag__col--wave">
              <div className="goal-dag__col-head">
                <span className="goal-dag__col-label">Sous-agents</span>
              </div>
              <div className="goal-dag__placeholder" data-active={goal.status === "planning" ? "true" : "false"}>
                <Icon name="layers" size={16} />
                <span>
                  {goal.status === "planning"
                    ? "Découpage de l'objectif en vagues de sous-agents…"
                    : "Aucune sous-tâche déléguée"}
                </span>
              </div>
            </div>
          ) : (
            topology.waves.map((wave) => (
              <div key={wave.index} className="goal-dag__col goal-dag__col--wave">
                <div className="goal-dag__col-head">
                  <span className="goal-dag__col-label">{wave.label}</span>
                  {wave.isParallel && (
                    <span className="goal-dag__parallel-pill" title="Exécution parallèle">
                      Parallèle ×{wave.nodes.length}
                    </span>
                  )}
                </div>
                <div className="goal-dag__wave-stack">
                  {wave.nodes.map((node) => {
                    const statusMeta = SUBTASK_STATUS_META[node.visualStatus];
                    const iterRatio =
                      node.maxIterations > 0
                        ? clamp01(node.iterations / node.maxIterations)
                        : node.visualStatus === "completed"
                          ? 1
                          : node.iterations > 0
                            ? clamp01(node.iterations / 12)
                            : 0;
                    const isSelected = selectedNodeId === node.id;
                    const isDimmed =
                      connectedNodeIds !== null && !connectedNodeIds.has(node.id);

                    return (
                      <button
                        key={node.id}
                        ref={registerNodeRef(node.id)}
                        type="button"
                        className="goal-node goal-node--subagent"
                        data-status={node.visualStatus}
                        data-selected={isSelected ? "true" : undefined}
                        data-dimmed={isDimmed ? "true" : undefined}
                        aria-pressed={isSelected}
                        data-testid={`dag-node-${node.id}`}
                        onClick={() => toggleSelect(node.id)}
                        onMouseEnter={() => setHoveredNodeId(node.id)}
                        onMouseLeave={() => setHoveredNodeId(null)}
                      >
                        <div className="goal-node__top">
                          <span className="goal-node__role">
                            <Icon name={node.roleMeta.icon} size={13} />
                            {node.roleMeta.label}
                          </span>
                          <span className={statusMeta.badgeClass}>{statusMeta.label}</span>
                        </div>

                        <div className="goal-node__title">{node.subtask.title}</div>

                        <div className="goal-node__chips">
                          <span className="goal-node__model" title={node.effectiveModel}>
                            {formatModelLabel(node.effectiveModel)}
                          </span>
                          {node.escalatedFrom && (
                            <span
                              className="goal-node__escalation"
                              title={`Escalade depuis ${formatModelLabel(node.escalatedFrom)}`}
                            >
                              Escalade
                            </span>
                          )}
                          {(node.subtask.attempt > 1 ||
                            node.visualStatus === "stalled" ||
                            node.visualStatus === "retrying" ||
                            node.visualStatus === "failed") && (
                            <span className="goal-node__attempt">
                              Essai {node.subtask.attempt}/{node.subtask.max_attempts}
                            </span>
                          )}
                        </div>

                        {(node.lastTool || node.iterations > 0) && (
                          <div className="goal-node__telemetry">
                            <div className="goal-node__telemetry-row">
                              {node.lastTool ? (
                                <span className="goal-node__tool" title={`Outil : ${node.lastTool}`}>
                                  <Icon name="zap" size={11} />
                                  <code>{node.lastTool}</code>
                                </span>
                              ) : (
                                <span className="goal-node__iter-label"> Progression agent</span>
                              )}
                              {node.iterations > 0 && (
                                <span className="goal-node__iter-count">
                                  {node.maxIterations > 0
                                    ? `${node.iterations}/${node.maxIterations}`
                                    : `${node.iterations} itér.`}
                                </span>
                              )}
                            </div>
                            {iterRatio > 0 && (
                              <div className="goal-meter goal-meter--xs" aria-hidden="true">
                                <div
                                  className="goal-meter__fill"
                                  style={{ transform: `scaleX(${iterRatio})` }}
                                />
                              </div>
                            )}
                          </div>
                        )}

                        {node.subtask.error && (
                          <div className="goal-node__snippet goal-node__snippet--err">
                            {node.subtask.error}
                          </div>
                        )}
                        {!node.subtask.error &&
                          node.visualStatus === "completed" &&
                          node.subtask.result && (
                            <div className="goal-node__snippet">
                              {node.subtask.result}
                            </div>
                          )}
                      </button>
                    );
                  })}
                </div>
              </div>
            ))
          )}

          {/* Colonne finale : Porte de vérification */}
          <div className="goal-dag__col goal-dag__col--endpoint">
            <div className="goal-dag__col-head">
              <span className="goal-dag__col-label">Validation</span>
            </div>
            <button
              ref={registerNodeRef(VERIFIER_NODE_ID)}
              type="button"
              className="goal-node goal-node--verifier"
              data-status={topology.verifier.visualStatus}
              data-selected={selectedNodeId === VERIFIER_NODE_ID ? "true" : undefined}
              data-dimmed={
                connectedNodeIds && !connectedNodeIds.has(VERIFIER_NODE_ID) ? "true" : undefined
              }
              aria-pressed={selectedNodeId === VERIFIER_NODE_ID}
              data-testid={`dag-node-${VERIFIER_NODE_ID}`}
              onClick={() => toggleSelect(VERIFIER_NODE_ID)}
              onMouseEnter={() => setHoveredNodeId(VERIFIER_NODE_ID)}
              onMouseLeave={() => setHoveredNodeId(null)}
            >
              <div className="goal-node__top">
                <span className="goal-node__role">
                  <Icon name="shield" size={14} />
                  Vérification
                </span>
                <span className={verifStatusMeta.badgeClass}>
                  {topology.verifier.visualStatus === "completed"
                    ? "Certifié"
                    : topology.verifier.visualStatus === "running"
                      ? "Audit"
                      : verifStatusMeta.label}
                </span>
              </div>
              <div className="goal-node__title">Porte qualité</div>
              <div className="goal-node__phase">
                {topology.verifier.totalCriteriaCount > 0
                  ? `${topology.verifier.verifiedCount}/${topology.verifier.totalCriteriaCount} critères validés`
                  : goal.status === "completed"
                    ? "Objectif validé de bout en bout"
                    : "Contrôle final des résultats"}
              </div>
              {topology.verifier.totalCriteriaCount > 0 && (
                <div className="goal-node__criteria-dots" aria-hidden="true">
                  {goal.success_criteria.map((criterion, i) => {
                    const isVerified =
                      goal.status === "completed" ||
                      goal.verified_criteria.includes(criterion);
                    return (
                      <span
                        key={`${i}-${criterion.slice(0, 12)}`}
                        className="goal-node__criteria-tick"
                        data-verified={isVerified ? "true" : "false"}
                      />
                    );
                  })}
                </div>
              )}
            </button>
          </div>
        </div>
      </div>

      {/* Panneau d'inspection contextuel animé à 60fps (transform + opacity uniquement) */}
      <AnimatePresence initial={false} mode="wait">
        {selectedNodeId && (
          <motion.section
            key={selectedNodeId}
            className="goal-inspector"
            data-testid="goal-node-inspector"
            aria-label="Inspecteur d'agent"
            initial={{ opacity: 0, y: -6 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -4 }}
            transition={{ duration: 0.18, ease: [0.22, 1, 0.36, 1] }}
          >
            {selectedNodeId === ORCHESTRATOR_NODE_ID && (
              <OrchestratorInspector
                goal={goal}
                topology={topology}
                onClose={() => setSelectedNodeId(null)}
                onSelectNode={setSelectedNodeId}
              />
            )}

            {selectedNodeId === VERIFIER_NODE_ID && (
              <VerifierInspector
                goal={goal}
                visualStatus={topology.verifier.visualStatus}
                onClose={() => setSelectedNodeId(null)}
              />
            )}

            {selectedSubtaskNode && (
              <SubagentInspector
                goal={goal}
                node={selectedSubtaskNode}
                topology={topology}
                onClose={() => setSelectedNodeId(null)}
                onSelectNode={setSelectedNodeId}
              />
            )}
          </motion.section>
        )}
      </AnimatePresence>
    </div>
  );
}

function OrchestratorInspector({
  goal,
  topology,
  onClose,
  onSelectNode,
}: {
  goal: GoalRecord;
  topology: GoalTopology;
  onClose: () => void;
  onSelectNode: (id: string) => void;
}) {
  const supervisorEvents = goal.events.slice(0, 10);

  return (
    <div className="goal-inspector__inner">
      <header className="goal-inspector__head">
        <div className="goal-inspector__title-group">
          <span className="goal-node__role">
            <Icon name="cpu" size={14} />
            Orchestrateur principal
          </span>
          <h4 className="goal-inspector__title">
            {formatModelLabel(goal.orchestrator_model) || "Modèle auto"}
          </h4>
        </div>
        <button
          type="button"
          className="icon-btn icon-btn--sm"
          aria-label="Fermer l'inspecteur"
          onClick={onClose}
        >
          <Icon name="x" size={15} />
        </button>
      </header>

      <div className="goal-inspector__stats">
        <div className="goal-inspector__stat">
          <span>Phase active</span>
          <strong>{goal.current_phase || "Supervision"}</strong>
        </div>
        <div className="goal-inspector__stat">
          <span>Sous-agents</span>
          <strong>
            {topology.orchestrator.completedSubtasksCount}/
            {topology.orchestrator.totalSubtasksCount} validés
          </strong>
        </div>
        <div className="goal-inspector__stat">
          <span>Jetons cumulés</span>
          <strong className="mono">{goal.tokens_used.toLocaleString("fr-FR")}</strong>
        </div>
        <div className="goal-inspector__stat">
          <span>Budget consommé</span>
          <strong className="mono">
            ${goal.cost_usd.toFixed(4)} / ${goal.max_cost_usd.toFixed(2)}
          </strong>
        </div>
      </div>

      {goal.goal && goal.goal !== goal.title && (
        <div className="goal-inspector__block">
          <span className="goal-inspector__label">Consigne initiale</span>
          <p className="goal-inspector__text">{goal.goal}</p>
        </div>
      )}

      {goal.allowed_models.length > 0 && (
        <div className="goal-inspector__block">
          <span className="goal-inspector__label">Pool de modèles autorisés</span>
          <div className="cluster">
            {goal.allowed_models.map((m) => (
              <span key={m} className="tag" title={m}>
                {formatModelLabel(m)}
              </span>
            ))}
          </div>
        </div>
      )}

      {supervisorEvents.length > 0 && (
        <div className="goal-inspector__block">
          <span className="goal-inspector__label">
            Décisions récentes du superviseur ({goal.events.length})
          </span>
          <ul className="goal-inspector__events">
            {supervisorEvents.map((ev) => (
              <li key={ev.id} className="goal-inspector__event">
                <span className="badge">{EVENT_KIND_LABELS[ev.kind] ?? ev.kind}</span>
                <span className="goal-inspector__event-msg">{ev.message}</span>
                {ev.subtask_id && topology.nodesById[ev.subtask_id] && (
                  <button
                    type="button"
                    className="goal-inspector__jump"
                    onClick={() => onSelectNode(ev.subtask_id as string)}
                  >
                    Voir l'agent
                  </button>
                )}
                {ev.ts && <time className="goal-inspector__time">{formatShortTime(ev.ts)}</time>}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

function VerifierInspector({
  goal,
  visualStatus,
  onClose,
}: {
  goal: GoalRecord;
  visualStatus: AgentVisualStatus;
  onClose: () => void;
}) {
  const statusMeta = SUBTASK_STATUS_META[visualStatus];

  return (
    <div className="goal-inspector__inner">
      <header className="goal-inspector__head">
        <div className="goal-inspector__title-group">
          <span className="goal-node__role">
            <Icon name="shield" size={14} />
            Porte de vérification finale
          </span>
          <h4 className="goal-inspector__title">Contrôle des critères de réussite</h4>
          <span className={statusMeta.badgeClass}>{statusMeta.label}</span>
        </div>
        <button
          type="button"
          className="icon-btn icon-btn--sm"
          aria-label="Fermer l'inspecteur"
          onClick={onClose}
        >
          <Icon name="x" size={15} />
        </button>
      </header>

      {goal.success_criteria.length > 0 ? (
        <div className="goal-inspector__block">
          <span className="goal-inspector__label">
            Critères vérifiés ({goal.verified_criteria.length}/{goal.success_criteria.length})
          </span>
          <ul className="goal-inspector__criteria">
            {goal.success_criteria.map((criterion, idx) => {
              const verified =
                goal.status === "completed" || goal.verified_criteria.includes(criterion);
              return (
                <li
                  key={`${idx}-${criterion.slice(0, 16)}`}
                  className="goal-inspector__criterion"
                  data-verified={verified ? "true" : "false"}
                >
                  <Icon name={verified ? "check" : "target"} size={14} />
                  <span>{criterion}</span>
                </li>
              );
            })}
          </ul>
        </div>
      ) : (
        <p className="goal-inspector__text">
          L'orchestrateur valide la cohérence globale des livrables des sous-agents avant clôture.
        </p>
      )}

      {goal.final_summary && (
        <div className="goal-inspector__block">
          <span className="goal-inspector__label">Synthèse finale</span>
          <div className="goal-inspector__output">{goal.final_summary}</div>
        </div>
      )}
    </div>
  );
}

function SubagentInspector({
  goal,
  node,
  topology,
  onClose,
  onSelectNode,
}: {
  goal: GoalRecord;
  node: TopologySubtaskNode;
  topology: GoalTopology;
  onClose: () => void;
  onSelectNode: (id: string) => void;
}) {
  const { subtask } = node;
  const statusMeta = SUBTASK_STATUS_META[node.visualStatus];
  const subtaskEvents = goal.events.filter((ev) => ev.subtask_id === subtask.id);
  const instructionsText = subtask.instructions || subtask.description;

  return (
    <div className="goal-inspector__inner">
      <header className="goal-inspector__head">
        <div className="goal-inspector__title-group">
          <span className="goal-node__role">
            <Icon name={node.roleMeta.icon} size={14} />
            {node.roleMeta.label} · Vague {node.waveIndex + 1}
          </span>
          <h4 className="goal-inspector__title">{subtask.title}</h4>
          <span className={statusMeta.badgeClass}>{statusMeta.label}</span>
        </div>
        <button
          type="button"
          className="icon-btn icon-btn--sm"
          aria-label="Fermer l'inspecteur"
          onClick={onClose}
        >
          <Icon name="x" size={15} />
        </button>
      </header>

      <div className="goal-inspector__stats">
        <div className="goal-inspector__stat">
          <span>Modèle assigné</span>
          <strong title={node.effectiveModel}>
            { node.escalatedFrom
              ? `${formatModelLabel(node.escalatedFrom)} → ${formatModelLabel(node.effectiveModel)}`
              : formatModelLabel(node.effectiveModel) }
          </strong>
        </div>
        <div className="goal-inspector__stat">
          <span>Tentatives</span>
          <strong className="mono">
            {subtask.attempt}/{subtask.max_attempts}
          </strong>
        </div>
        <div className="goal-inspector__stat">
          <span>Itérations</span>
          <strong className="mono">
            {node.maxIterations > 0
              ? `${node.iterations}/${node.maxIterations}`
              : node.iterations}
          </strong>
        </div>
        <div className="goal-inspector__stat">
          <span>Coût sous-agent</span>
          <strong className="mono">${node.costUsd.toFixed(4)}</strong>
        </div>
      </div>

      {(node.dependsOnIds.length > 0 || node.dependentIds.length > 0) && (
        <div className="goal-inspector__deps">
          {node.dependsOnIds.length > 0 && (
            <div className="goal-inspector__dep-group">
              <span className="goal-inspector__label">Dépend de</span>
              <div className="cluster">
                {node.dependsOnIds.map((depId) => {
                  const dep = topology.nodesById[depId];
                  if (!dep) return null;
                  return (
                    <button
                      key={depId}
                      type="button"
                      className="goal-inspector__dep-chip"
                      onClick={() => onSelectNode(depId)}
                    >
                      <Icon name={dep.roleMeta.icon} size={12} />
                      {dep.subtask.title}
                    </button>
                  );
                })}
              </div>
            </div>
          )}

          {node.dependentIds.length > 0 && (
            <div className="goal-inspector__dep-group">
              <span className="goal-inspector__label">Débloque ensuite</span>
              <div className="cluster">
                {node.dependentIds.map((nextId) => {
                  const next = topology.nodesById[nextId];
                  if (!next) return null;
                  return (
                    <button
                      key={nextId}
                      type="button"
                      className="goal-inspector__dep-chip"
                      onClick={() => onSelectNode(nextId)}
                    >
                      <Icon name={next.roleMeta.icon} size={12} />
                      {next.subtask.title}
                    </button>
                  );
                })}
              </div>
            </div>
          )}
        </div>
      )}

      {instructionsText && (
        <div className="goal-inspector__block">
          <span className="goal-inspector__label">Mission déléguée</span>
          <p className="goal-inspector__text">{instructionsText}</p>
        </div>
      )}

      {node.lastTool && node.visualStatus === "running" && (
        <div className="goal-inspector__live-box">
          <Icon name="zap" size={14} />
          <span>
            Exécution en direct de l'outil <code>{node.lastTool}</code>
          </span>
        </div>
      )}

      {subtask.error && (
        <div className="goal-inspector__block">
          <span className="goal-inspector__label">Diagnostic d'erreur</span>
          <div className="goal-inspector__output goal-inspector__output--err">
            {subtask.error}
          </div>
        </div>
      )}

      {subtask.result && (
        <div className="goal-inspector__block">
          <span className="goal-inspector__label">Livrable produit</span>
          <div className="goal-inspector__output">{subtask.result}</div>
        </div>
      )}

      {subtask.runs.length > 0 && (
        <div className="goal-inspector__block">
          <span className="goal-inspector__label">
            Exécutions enregistrées ({subtask.runs.length})
          </span>
          <div className="goal-inspector__runs">
            {subtask.runs.map((run, idx) => {
              const runMeta =
                SUBTASK_STATUS_META[run.status as AgentVisualStatus] ??
                SUBTASK_STATUS_META.pending;
              return (
                <div key={run.id} className="goal-inspector__run">
                  <div className="goal-inspector__run-top">
                    <span className="mono">Run #{idx + 1}</span>
                    <span className="tag" title={run.model}>
                      {formatModelLabel(run.model)}
                    </span>
                    <span className={runMeta.badgeClass}>{runMeta.label}</span>
                    <span className="mono goal-inspector__run-cost">
                      {run.iterations} itér. · {run.tokens_in}→{run.tokens_out} tok · $
                      {run.cost_usd.toFixed(4)}
                    </span>
                  </div>
                  {run.last_tool && (
                    <div className="goal-inspector__run-tool">
                      Dernier outil : <code>{run.last_tool}</code>
                    </div>
                  )}
                  {run.error && <div className="goal-subtask__err">{run.error}</div>}
                </div>
              );
            })}
          </div>
        </div>
      )}

      {subtaskEvents.length > 0 && (
        <div className="goal-inspector__block">
          <span className="goal-inspector__label">
            Interventions superviseur sur cet agent ({subtaskEvents.length})
          </span>
          <ul className="goal-inspector__events">
            {subtaskEvents.map((ev) => (
              <li key={ev.id} className="goal-inspector__event">
                <span className="badge">{EVENT_KIND_LABELS[ev.kind] ?? ev.kind}</span>
                <span className="goal-inspector__event-msg">{ev.message}</span>
                {ev.ts && <time className="goal-inspector__time">{formatShortTime(ev.ts)}</time>}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
