import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { AnimatePresence, motion } from "motion/react";
import {
  EVENT_KIND_LABELS,
  ORCHESTRATOR_NODE_ID,
  SUBTASK_STATUS_META,
  VERIFIER_NODE_ID,
  computeSpiderLayout,
  type AgentVisualStatus,
  type GoalTopology,
  type TopologySubtaskNode,
} from "../lib/goalTopology";
import { formatModelLabel } from "../lib/modelLabels";
import type { GoalRecord } from "../types/generated";
import { Icon } from "./Icon";

interface GoalTopologyGraphProps {
  goal: GoalRecord;
  topology: GoalTopology;
  fullScreen?: boolean;
}

function formatShortTime(iso: string | null | undefined): string {
  if (!iso) return "";
  try {
    return new Date(iso).toLocaleTimeString("fr-FR", {
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    });
  } catch {
    return "";
  }
}

export function GoalTopologyGraph({
  goal,
  topology,
  fullScreen = false,
}: GoalTopologyGraphProps) {
  const planeRef = useRef<HTMLDivElement | null>(null);

  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [hoveredNodeId, setHoveredNodeId] = useState<string | null>(null);
  const [planeSize, setPlaneSize] = useState<{ width: number; height: number }>({
    width: 0,
    height: 0,
  });

  useEffect(() => {
    if (!selectedNodeId) return;
    if (selectedNodeId === ORCHESTRATOR_NODE_ID || selectedNodeId === VERIFIER_NODE_ID) return;
    if (!topology.nodesById[selectedNodeId]) {
      setSelectedNodeId(null);
    }
  }, [selectedNodeId, topology.nodesById]);

  useEffect(() => {
    if (!selectedNodeId) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setSelectedNodeId(null);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [selectedNodeId]);

  const measurePlane = useCallback(() => {
    const plane = planeRef.current;
    if (!plane) return;
    const width = plane.clientWidth;
    const height = plane.clientHeight;
    if (width === 0 || height === 0) return;
    setPlaneSize((prev) =>
      prev.width === width && prev.height === height ? prev : { width, height }
    );
  }, []);

  useLayoutEffect(() => {
    measurePlane();
  }, [measurePlane, topology]);

  useEffect(() => {
    const plane = planeRef.current;
    if (!plane) return;

    let rafId: number | null = null;
    const scheduleMeasure = () => {
      if (rafId !== null) return;
      rafId = window.requestAnimationFrame(() => {
        rafId = null;
        measurePlane();
      });
    };

    let ro: ResizeObserver | null = null;
    if (typeof ResizeObserver !== "undefined") {
      ro = new ResizeObserver(scheduleMeasure);
      ro.observe(plane);
    }
    window.addEventListener("resize", scheduleMeasure);
    return () => {
      if (rafId !== null) window.cancelAnimationFrame(rafId);
      ro?.disconnect();
      window.removeEventListener("resize", scheduleMeasure);
    };
  }, [measurePlane]);

  const layout = useMemo(
    () => computeSpiderLayout(topology, planeSize.width, planeSize.height),
    [topology, planeSize.width, planeSize.height]
  );

  const activeFocusId = hoveredNodeId ?? selectedNodeId;
  const connectedNodeIds = useMemo(() => {
    if (!activeFocusId) return null;
    const linked = new Set<string>([activeFocusId]);
    for (const edge of topology.edges) {
      if (edge.fromId === activeFocusId) linked.add(edge.toId);
      if (edge.toId === activeFocusId) linked.add(edge.fromId);
    }
    return linked;
  }, [activeFocusId, topology.edges]);

  const toggleSelect = (nodeId: string) => {
    setSelectedNodeId((prev) => (prev === nodeId ? null : nodeId));
  };

  const selectedSubtaskNode: TopologySubtaskNode | null =
    selectedNodeId &&
    selectedNodeId !== ORCHESTRATOR_NODE_ID &&
    selectedNodeId !== VERIFIER_NODE_ID
      ? topology.nodesById[selectedNodeId] ?? null
      : null;

  const orchStatusMeta = SUBTASK_STATUS_META[topology.orchestrator.visualStatus];
  const verifStatusMeta = SUBTASK_STATUS_META[topology.verifier.visualStatus];
  const verifShortStatus =
    topology.verifier.visualStatus === "completed"
      ? "Certifié HOCS"
      : topology.verifier.visualStatus === "running"
        ? "Audit HOCS"
        : verifStatusMeta.label;

  const allSubtaskNodes = useMemo(
    () => topology.waves.flatMap((w) => w.nodes),
    [topology.waves]
  );
  const denseWeb = allSubtaskNodes.length > 7;

  const hoveredSummary = useMemo(() => {
    if (!hoveredNodeId || hoveredNodeId === selectedNodeId) return null;
    if (hoveredNodeId === ORCHESTRATOR_NODE_ID) {
      return {
        title: "Orchestrateur central",
        meta: `${formatModelLabel(topology.orchestrator.model) || "Auto"} · ${topology.orchestrator.completedSubtasksCount}/${topology.orchestrator.totalSubtasksCount} validés`,
        status: goal.status === "planning" ? "Planification" : orchStatusMeta.label,
        tool: "",
      };
    }
    if (hoveredNodeId === VERIFIER_NODE_ID) {
      return {
        title: "HOCS — Contrôle final",
        meta: "gemini-4-neon",
        status: verifShortStatus,
        tool: "",
      };
    }
    const sub = topology.nodesById[hoveredNodeId];
    if (!sub) return null;
    return {
      title: sub.subtask.title,
      meta: `${sub.roleMeta.label} · Vague ${sub.waveIndex + 1} · ${formatModelLabel(sub.effectiveModel)}`,
      status: SUBTASK_STATUS_META[sub.visualStatus].label,
      tool: sub.lastTool,
    };
  }, [
    goal.status,
    hoveredNodeId,
    orchStatusMeta.label,
    selectedNodeId,
    topology.nodesById,
    topology.orchestrator.completedSubtasksCount,
    topology.orchestrator.model,
    topology.orchestrator.totalSubtasksCount,
    verifShortStatus,
  ]);

  const orchPoint = layout.pointsById[ORCHESTRATOR_NODE_ID];
  const verifPoint = layout.pointsById[VERIFIER_NODE_ID];

  return (
    <div
      className={`goal-dag goal-dag--spider${fullScreen ? " goal-dag--fullscreen" : ""}`}
      data-testid={`goal-dag-${goal.id}`}
    >
      {/* Légende minimaliste de la toile */}
      <div className="goal-dag__legend" aria-label="Légende du graphe araignée">
        <span className="goal-dag__legend-item">
          <span className="goal-dag__legend-dot" data-state="running" aria-hidden="true" />
          Actif
        </span>
        <span className="goal-dag__legend-item">
          <span className="goal-dag__legend-dot" data-state="completed" aria-hidden="true" />
          Validé
        </span>
        <span className="goal-dag__legend-item">
          <span className="goal-dag__legend-dot" data-state="stalled" aria-hidden="true" />
          Escalade
        </span>
        <span className="goal-dag__legend-item">
          <span className="goal-dag__legend-dot" data-state="pending" aria-hidden="true" />
          Attente
        </span>
        {topology.waves.length > 0 && (
          <span className="goal-dag__legend-topology mono">
            {topology.waves.length} {topology.waves.length > 1 ? "anneaux" : "anneau"} ·{" "}
            {allSubtaskNodes.length} {allSubtaskNodes.length > 1 ? "points" : "point"}
          </span>
        )}
        <span className="goal-dag__legend-hint">
          Clique sur un point pour ouvrir le détail
        </span>
      </div>

      <div className="goal-dag__viewport">
        <div
          ref={planeRef}
          className="goal-dag__plane goal-spider__plane"
          role="group"
          aria-label={`Graphe araignée de l'objectif ${goal.title}`}
          onClick={(e) => {
            if (e.target === e.currentTarget) {
              setSelectedNodeId(null);
            }
          }}
        >
          {/* Toile d'araignée radiale + fils de dépendance SVG */}
          <svg
            className="goal-dag__svg"
            viewBox={`0 0 ${layout.width} ${layout.height}`}
            preserveAspectRatio="none"
            aria-hidden="true"
          >
            {/* Rayons et anneaux polygonaux de la toile d'araignée */}
            <g className="goal-spider__web">
              {layout.spokes.map((spoke) => (
                <line
                  key={`spoke-${spoke.index}`}
                  className="goal-spider__spoke"
                  x1={spoke.x1}
                  y1={spoke.y1}
                  x2={spoke.x2}
                  y2={spoke.y2}
                />
              ))}
              {layout.rings.map((ring) => (
                <g key={`ring-${ring.index}`}>
                  <polygon
                    className="goal-spider__ring"
                    data-testid="spider-web-ring"
                    data-active={ring.isActive ? "true" : undefined}
                    points={ring.pointsAttr}
                  />
                  {ring.label && (
                    <text
                      className="goal-spider__ring-label"
                      x={ring.labelX}
                      y={ring.labelY}
                      textAnchor="middle"
                      dominantBaseline="central"
                    >
                      {ring.label}
                    </text>
                  )}
                </g>
              ))}
            </g>

            {/* Fils de délégation et de dépendance entre points */}
            <g className="goal-spider__edges">
              {layout.edges.map((edge) => {
                const isConnected =
                  activeFocusId !== null &&
                  (edge.fromId === activeFocusId || edge.toId === activeFocusId);
                const isDimmed = activeFocusId !== null && !isConnected;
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
                  </g>
                );
              })}
            </g>
          </svg>

          {/* Point central : Orchestrateur */}
          {orchPoint && (
            <button
              type="button"
              className="goal-node goal-node--point goal-node--orchestrator"
              data-point-kind="orchestrator"
              data-status={topology.orchestrator.visualStatus}
              data-label-align={orchPoint.labelAlign}
              data-selected={selectedNodeId === ORCHESTRATOR_NODE_ID ? "true" : undefined}
              data-dimmed={
                connectedNodeIds && !connectedNodeIds.has(ORCHESTRATOR_NODE_ID)
                  ? "true"
                  : undefined
              }
              style={{
                left: `${(orchPoint.x / layout.width) * 100}%`,
                top: `${(orchPoint.y / layout.height) * 100}%`,
              }}
              aria-label={`Orchestrateur · ${formatModelLabel(topology.orchestrator.model) || "Auto"} · ${
                goal.status === "planning" ? "Planification" : orchStatusMeta.label
              }`}
              aria-pressed={selectedNodeId === ORCHESTRATOR_NODE_ID}
              data-testid={`dag-node-${ORCHESTRATOR_NODE_ID}`}
              onClick={() => toggleSelect(ORCHESTRATOR_NODE_ID)}
              onMouseEnter={() => setHoveredNodeId(ORCHESTRATOR_NODE_ID)}
              onMouseLeave={() => setHoveredNodeId(null)}
              onFocus={() => setHoveredNodeId(ORCHESTRATOR_NODE_ID)}
              onBlur={() => setHoveredNodeId(null)}
            >
              <span className="goal-point__halo" aria-hidden="true" />
              <span className="goal-point__dot" aria-hidden="true">
                <span className="goal-point__nucleus" />
              </span>
              <span className="goal-point__label">Orchestrateur</span>
            </button>
          )}

          {/* Points radiaux : Sous-agents répartis sur les anneaux de la toile */}
          {allSubtaskNodes.map((node) => {
            const pt = layout.pointsById[node.id];
            if (!pt) return null;
            const statusMeta = SUBTASK_STATUS_META[node.visualStatus];
            const isSelected = selectedNodeId === node.id;
            const isHovered = hoveredNodeId === node.id;
            const isDimmed = connectedNodeIds !== null && !connectedNodeIds.has(node.id);

            return (
              <button
                key={node.id}
                type="button"
                className="goal-node goal-node--point goal-node--subagent"
                data-point-kind="subagent"
                data-status={node.visualStatus}
                data-label-align={pt.labelAlign}
                data-dense={denseWeb && !isSelected && !isHovered ? "true" : undefined}
                data-selected={isSelected ? "true" : undefined}
                data-dimmed={isDimmed ? "true" : undefined}
                style={{
                  left: `${(pt.x / layout.width) * 100}%`,
                  top: `${(pt.y / layout.height) * 100}%`,
                }}
                aria-label={`${node.subtask.title} · ${node.roleMeta.label} · ${statusMeta.label}`}
                aria-pressed={isSelected}
                data-testid={`dag-node-${node.id}`}
                onClick={() => toggleSelect(node.id)}
                onMouseEnter={() => setHoveredNodeId(node.id)}
                onMouseLeave={() => setHoveredNodeId(null)}
                onFocus={() => setHoveredNodeId(node.id)}
                onBlur={() => setHoveredNodeId(null)}
              >
                <span className="goal-point__halo" aria-hidden="true" />
                <span className="goal-point__dot" aria-hidden="true">
                  <span className="goal-point__nucleus" />
                </span>
                <span className="goal-point__label">{node.subtask.title}</span>
              </button>
            );
          })}

          {/* Point sommet : Contrôle HOCS */}
          {verifPoint && (
            <button
              type="button"
              className="goal-node goal-node--point goal-node--verifier"
              data-point-kind="verifier"
              data-status={topology.verifier.visualStatus}
              data-label-align={verifPoint.labelAlign}
              data-selected={selectedNodeId === VERIFIER_NODE_ID ? "true" : undefined}
              data-dimmed={
                connectedNodeIds && !connectedNodeIds.has(VERIFIER_NODE_ID) ? "true" : undefined
              }
              style={{
                left: `${(verifPoint.x / layout.width) * 100}%`,
                top: `${(verifPoint.y / layout.height) * 100}%`,
              }}
              aria-label={`HOCS · ${verifShortStatus} · gemini-4-neon`}
              aria-pressed={selectedNodeId === VERIFIER_NODE_ID}
              data-testid={`dag-node-${VERIFIER_NODE_ID}`}
              onClick={() => toggleSelect(VERIFIER_NODE_ID)}
              onMouseEnter={() => setHoveredNodeId(VERIFIER_NODE_ID)}
              onMouseLeave={() => setHoveredNodeId(null)}
              onFocus={() => setHoveredNodeId(VERIFIER_NODE_ID)}
              onBlur={() => setHoveredNodeId(null)}
            >
              <span className="goal-point__halo" aria-hidden="true" />
              <span className="goal-point__dot" aria-hidden="true">
                <span className="goal-point__nucleus" />
              </span>
              <span className="goal-point__label">HOCS</span>
            </button>
          )}

          {/* Aperçu léger au survol d'un point (sans carte permanente sur le graphe) */}
          {hoveredSummary && (
            <div className="goal-spider__hover-tip" role="status" aria-live="polite">
              <span className="goal-spider__hover-title">{hoveredSummary.title}</span>
              <span className="goal-spider__hover-meta">
                {hoveredSummary.meta} · {hoveredSummary.status}
                {hoveredSummary.tool ? ` · ${hoveredSummary.tool}` : ""}
              </span>
            </div>
          )}

          {/* Indication discrète pendant la phase de planification initiale */}
          {allSubtaskNodes.length === 0 && (
            <div
              className="goal-spider__empty-note"
              data-active={goal.status === "planning" ? "true" : "false"}
            >
              {goal.status === "planning"
                ? "Tissage du plan de sous-agents…"
                : "Aucun sous-agent délégué"}
            </div>
          )}
        </div>
      </div>

      {/* Panneau de détail au clic sur n'importe quel point (60fps transform + opacity) */}
      <AnimatePresence initial={false} mode="wait">
        {selectedNodeId && (
          <motion.section
            key={selectedNodeId}
            className={`goal-inspector${fullScreen ? " goal-inspector--floating" : ""}`}
            data-testid="goal-node-inspector"
            aria-label="Inspecteur d'agent"
            initial={{ opacity: 0, y: fullScreen ? 10 : -6 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: fullScreen ? 8 : -4 }}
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
                topology={topology}
                visualStatus={topology.verifier.visualStatus}
                onClose={() => setSelectedNodeId(null)}
                onSelectNode={setSelectedNodeId}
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
  const firstWaveNodes = topology.waves[0]?.nodes ?? [];

  return (
    <div className="goal-inspector__inner">
      <header className="goal-inspector__head">
        <div className="goal-inspector__title-group">
          <span className="goal-node__role">
            <Icon name="cpu" size={14} />
            Orchestrateur central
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

      {firstWaveNodes.length > 0 && (
        <div className="goal-inspector__block">
          <span className="goal-inspector__label">Points lancés depuis le centre</span>
          <div className="cluster">
            {firstWaveNodes.map((n) => (
              <button
                key={n.id}
                type="button"
                className="goal-inspector__dep-chip"
                onClick={() => onSelectNode(n.id)}
              >
                <Icon name={n.roleMeta.icon} size={12} />
                {n.subtask.title}
              </button>
            ))}
          </div>
        </div>
      )}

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
                    Voir le point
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
  topology,
  visualStatus,
  onClose,
  onSelectNode,
}: {
  goal: GoalRecord;
  topology: GoalTopology;
  visualStatus: AgentVisualStatus;
  onClose: () => void;
  onSelectNode: (id: string) => void;
}) {
  const statusMeta = SUBTASK_STATUS_META[visualStatus];
  const leafNodes = Object.values(topology.nodesById).filter(
    (n) => n.dependentIds.length === 0
  );

  return (
    <div className="goal-inspector__inner">
      <header className="goal-inspector__head">
        <div className="goal-inspector__title-group">
          <span className="goal-node__role">
            <Icon name="shield" size={14} />
            HOCS — Head of Common Sense
          </span>
          <h4 className="goal-inspector__title">Contrôle final (gemini-4-neon)</h4>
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

      {leafNodes.length > 0 && (
        <div className="goal-inspector__block">
          <span className="goal-inspector__label">Converge depuis</span>
          <div className="cluster">
            {leafNodes.map((leaf) => (
              <button
                key={leaf.id}
                type="button"
                className="goal-inspector__dep-chip"
                onClick={() => onSelectNode(leaf.id)}
              >
                <Icon name={leaf.roleMeta.icon} size={12} />
                {leaf.subtask.title}
              </button>
            ))}
          </div>
        </div>
      )}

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
          HOCS (gemini-4-neon) audite en lecture seule la réussite effective de l'objectif et reformule le livrable avant envoi.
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
            {node.escalatedFrom
              ? `${formatModelLabel(node.escalatedFrom)} → ${formatModelLabel(node.effectiveModel)}`
              : formatModelLabel(node.effectiveModel)}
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

      <div className="goal-inspector__deps">
        <div className="goal-inspector__dep-group">
          <span className="goal-inspector__label">Dépend de</span>
          <div className="cluster">
            {node.dependsOnIds.length === 0 ? (
              <button
                type="button"
                className="goal-inspector__dep-chip"
                onClick={() => onSelectNode(ORCHESTRATOR_NODE_ID)}
              >
                <Icon name="cpu" size={12} />
                Orchestrateur
              </button>
            ) : (
              node.dependsOnIds.map((depId) => {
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
              })
            )}
          </div>
        </div>

        <div className="goal-inspector__dep-group">
          <span className="goal-inspector__label">Débloque ensuite</span>
          <div className="cluster">
            {node.dependentIds.length === 0 ? (
              <button
                type="button"
                className="goal-inspector__dep-chip"
                onClick={() => onSelectNode(VERIFIER_NODE_ID)}
              >
                <Icon name="shield" size={12} />
                HOCS
              </button>
            ) : (
              node.dependentIds.map((nextId) => {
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
              })
            )}
          </div>
        </div>
      </div>

      {instructionsText && (
        <div className="goal-inspector__block">
          <span className="goal-inspector__label">Mission déléguée</span>
          <p className="goal-inspector__text">{instructionsText}</p>
        </div>
      )}

      {node.lastTool && (
        <div className="goal-inspector__live-box">
          <Icon name="zap" size={14} />
          <span>
            {node.visualStatus === "running"
              ? "Exécution en direct de l'outil "
              : "Dernier outil invoqué : "}
            <code>{node.lastTool}</code>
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
          <span className="goal-inspector__label">Journal superviseur lié</span>
          <ul className="goal-inspector__events">
            {subtaskEvents.slice(0, 6).map((ev) => (
              <li key={ev.id} className="goal-inspector__event">
                <span className="badge">{EVENT_KIND_LABELS[ev.kind] ?? ev.kind}</span>
                <span className="goal-inspector__event-msg">{ev.message}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
