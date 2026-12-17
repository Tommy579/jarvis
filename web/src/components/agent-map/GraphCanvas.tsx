import {
  forwardRef,
  useCallback,
  useEffect,
  useImperativeHandle,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
} from "react";
import { useGraphPanZoom } from "../../hooks/useGraphPanZoom";
import {
  usePointerReactiveGraph,
  type ReactiveGraphEdge,
  type ReactiveGraphNode,
} from "../../hooks/usePointerReactiveGraph";
import {
  CEO_ORCHESTRATOR_NODE_ID,
  GENERAL_SUBAGENT_NODE_ID,
  HEARTBEAT_ORCHESTRATOR_NODE_ID,
  MAIN_AGENT_NODE_ID,
  TRADING_ORCHESTRATOR_NODE_ID,
  type LaidOutScene,
  type PositionedSceneNode,
} from "../../lib/agentScene";
import { buildCubicBezierPath } from "../../lib/goalTopology";
import { formatModelLabel } from "../../lib/modelLabels";
import { AgentEdge, AgentEdgeParticle } from "./AgentEdge";
import { AgentNode } from "./AgentNode";
import { MapControls } from "./MapControls";

const PERMANENT_ORCHESTRATOR_IDS = new Set([
  CEO_ORCHESTRATOR_NODE_ID,
  HEARTBEAT_ORCHESTRATOR_NODE_ID,
  TRADING_ORCHESTRATOR_NODE_ID,
  GENERAL_SUBAGENT_NODE_ID,
]);

export interface GraphCanvasHandle {
  focusNode: (nodeId: string) => void;
  fit: () => void;
}

interface GraphCanvasProps {
  laidOut: LaidOutScene;
  selectedId: string | null;
  onSelect: (nodeId: string | null) => void;
  readOnly?: boolean;
  ariaLabel?: string;
}

function findSpatialNeighbor(
  current: PositionedSceneNode,
  candidates: PositionedSceneNode[],
  dir: "ArrowLeft" | "ArrowRight" | "ArrowUp" | "ArrowDown"
): PositionedSceneNode | null {
  let best: PositionedSceneNode | null = null;
  let bestScore = Infinity;

  for (const cand of candidates) {
    if (cand.node.id === current.node.id) continue;
    const dx = cand.x - current.x;
    const dy = cand.y - current.y;

    if (dir === "ArrowRight" && dx <= 16) continue;
    if (dir === "ArrowLeft" && dx >= -16) continue;
    if (dir === "ArrowDown" && dy <= 16) continue;
    if (dir === "ArrowUp" && dy >= -16) continue;

    const primary = dir === "ArrowLeft" || dir === "ArrowRight" ? Math.abs(dx) : Math.abs(dy);
    const ortho = dir === "ArrowLeft" || dir === "ArrowRight" ? Math.abs(dy) : Math.abs(dx);
    const score = primary + ortho * 1.65;
    if (score < bestScore) {
      bestScore = score;
      best = cand;
    }
  }
  return best;
}

export const GraphCanvas = forwardRef<GraphCanvasHandle, GraphCanvasProps>(function GraphCanvas(
  { laidOut, selectedId, onSelect, ariaLabel = "Carte des agents Jarvis" },
  ref
) {
  const viewportRef = useRef<HTMLDivElement | null>(null);
  const worldRef = useRef<HTMLDivElement | null>(null);
  const gridRef = useRef<HTMLDivElement | null>(null);
  const spotlightRef = useRef<HTMLDivElement | null>(null);
  const nodeButtonRefs = useRef<Map<string, HTMLElement>>(new Map());
  const combinedNodeRefs = useRef<Map<string, (el: HTMLElement | null) => void>>(new Map());
  const selectedIdRef = useRef(selectedId);
  selectedIdRef.current = selectedId;

  const [hoveredId, setHoveredId] = useState<string | null>(null);
  const [focusedId, setFocusedId] = useState<string>(MAIN_AGENT_NODE_ID);
  const [viewportSize, setViewportSize] = useState({ width: 0, height: 0 });
  const [liveAnnouncement, setLiveAnnouncement] = useState("");
  const prevStatusesRef = useRef<Map<string, string>>(new Map());

  const { scene, nodes, positionsById, edges, bounds } = laidOut;

  // Annonce vocale/lecteur d'écran sur changement de statut significatif
  useEffect(() => {
    const prev = prevStatusesRef.current;
    const next = new Map<string, string>();
    const changes: string[] = [];

    for (const item of nodes) {
      const key = item.node.id;
      const sig = `${item.node.availability}:${item.node.status}`;
      next.set(key, sig);
      const oldSig = prev.get(key);
      if (oldSig && oldSig !== sig) {
        changes.push(`${item.node.label} : ${item.node.detail.statusLabel}`);
      }
    }
    prevStatusesRef.current = next;
    if (changes.length > 0) {
      setLiveAnnouncement(changes.slice(0, 2).join(" · "));
    }
  }, [nodes]);

  const measureViewport = useCallback(() => {
    const el = viewportRef.current;
    if (!el) return;
    const width = el.clientWidth;
    const height = el.clientHeight;
    if (width === 0 || height === 0) return;
    setViewportSize((prev) =>
      prev.width === width && prev.height === height ? prev : { width, height }
    );
  }, []);

  useLayoutEffect(() => {
    measureViewport();
  }, [measureViewport]);

  useEffect(() => {
    const el = viewportRef.current;
    if (!el) return;
    let rafId: number | null = null;
    const schedule = () => {
      if (rafId !== null) return;
      rafId = window.requestAnimationFrame(() => {
        rafId = null;
        measureViewport();
      });
    };
    const ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(schedule) : null;
    ro?.observe(el);
    window.addEventListener("resize", schedule);
    return () => {
      if (rafId !== null) window.cancelAnimationFrame(rafId);
      ro?.disconnect();
      window.removeEventListener("resize", schedule);
    };
  }, [measureViewport]);

  const defaultCenter = useMemo(() => {
    const runningOrchs = nodes.filter(
      (item) =>
        item.node.kind === "orchestrator" &&
        !PERMANENT_ORCHESTRATOR_IDS.has(item.node.id) &&
        item.node.status === "running"
    );
    const targetOrch =
      (scene.focusGoal
        ? runningOrchs.find((item) => item.node.goalId === scene.focusGoal?.id)
        : undefined) ?? runningOrchs[0];
    return targetOrch ? { x: targetOrch.x, y: targetOrch.y } : { x: 0, y: 0 };
  }, [nodes, scene.focusGoal]);

  const { transformRef, zoomPct, isModified, zoomIn, zoomOut, fitView, focusPoint } =
    useGraphPanZoom({
      viewportRef,
      worldRef,
      gridRef,
      viewportWidth: viewportSize.width,
      viewportHeight: viewportSize.height,
      bounds,
      defaultCenter,
    });

  useImperativeHandle(
    ref,
    () => ({
      focusNode: (nodeId: string) => {
        const pt = positionsById[nodeId];
        if (pt) {
          focusPoint(pt.x, pt.y);
          setFocusedId(nodeId);
        }
      },
      fit: () => {
        fitView();
      },
    }),
    [positionsById, focusPoint, fitView]
  );

  const reactiveNodes = useMemo<ReactiveGraphNode[]>(
    () =>
      nodes.map((item) => ({
        id: item.node.id,
        x: item.x,
        y: item.y,
        weight: item.weight,
      })),
    [nodes]
  );

  const reactiveEdges = useMemo<ReactiveGraphEdge[]>(
    () =>
      edges.map((item) => ({
        id: item.edge.id,
        fromId: item.edge.fromId,
        toId: item.edge.toId,
        buildPath: (from, to) => buildCubicBezierPath(from, to, "radial"),
      })),
    [edges]
  );

  const { registerNodeRef, registerEdgeGroupRef, registerParticleRef } = usePointerReactiveGraph({
    planeRef: viewportRef,
    worldRef,
    spotlightRef,
    transformRef,
    nodes: reactiveNodes,
    edges: reactiveEdges,
    width: bounds.maxX - bounds.minX,
    height: bounds.maxY - bounds.minY,
    maxDisplacement: 6,
  });

  const handleNodeSelect = useCallback(
    (id: string) => {
      setFocusedId(id);
      onSelect(selectedIdRef.current === id ? null : id);
    },
    [onSelect]
  );

  const handleNodeHoverChange = useCallback((id: string, hovered: boolean) => {
    setHoveredId((prev) => (hovered ? id : prev === id ? null : prev));
  }, []);

  const getCombinedNodeRef = useCallback(
    (id: string) => {
      let cb = combinedNodeRefs.current.get(id);
      if (!cb) {
        const regReactive = registerNodeRef(id);
        cb = (el: HTMLElement | null) => {
          if (el) nodeButtonRefs.current.set(id, el);
          else nodeButtonRefs.current.delete(id);
          regReactive(el);
        };
        combinedNodeRefs.current.set(id, cb);
      }
      return cb;
    },
    [registerNodeRef]
  );

  const activeFocusId = hoveredId ?? selectedId;
  const connectedNodeIds = useMemo(() => {
    if (!activeFocusId) return null;
    const set = new Set<string>([activeFocusId]);
    for (const item of edges) {
      if (item.edge.fromId === activeFocusId) set.add(item.edge.toId);
      if (item.edge.toId === activeFocusId) set.add(item.edge.fromId);
    }
    return set;
  }, [activeFocusId, edges]);

  const hoveredNode =
    hoveredId && hoveredId !== selectedId ? positionsById[hoveredId]?.node ?? null : null;

  const activeTabNodeId = positionsById[focusedId] ? focusedId : nodes[0]?.node.id ?? MAIN_AGENT_NODE_ID;

  const handleKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key === "Escape") {
      onSelect(null);
      return;
    }
    if (e.key === "f" || e.key === "F" || e.key === "0") {
      e.preventDefault();
      fitView();
      return;
    }
    if (e.key === "+" || e.key === "=") {
      e.preventDefault();
      zoomIn();
      return;
    }
    if (e.key === "-") {
      e.preventDefault();
      zoomOut();
      return;
    }
    if (
      e.key === "ArrowLeft" ||
      e.key === "ArrowRight" ||
      e.key === "ArrowUp" ||
      e.key === "ArrowDown"
    ) {
      const current = positionsById[activeTabNodeId];
      if (!current) return;
      const neighbor = findSpatialNeighbor(current, nodes, e.key);
      if (neighbor) {
        e.preventDefault();
        setFocusedId(neighbor.node.id);
        nodeButtonRefs.current.get(neighbor.node.id)?.focus();
      }
    }
  };

  return (
    <div className="agent-map" data-testid="agent-map">
      <div className="agent-map__legend" aria-label="Légende de la carte d'agents">
        <span className="agent-map__legend-item">
          <span className="agent-map__legend-dot" data-state="active" aria-hidden="true" />
          Actif
        </span>
        <span className="agent-map__legend-item">
          <span className="agent-map__legend-dot" data-state="potential" aria-hidden="true" />
          Prêt
        </span>
        <span className="agent-map__legend-item">
          <span className="agent-map__legend-dot" data-state="inactive" aria-hidden="true" />
          Inactif
        </span>
        <span className="agent-map__legend-counts mono">
          {scene.counts.active} actif{scene.counts.active > 1 ? "s" : ""} ·{" "}
          {scene.counts.potential} prêt{scene.counts.potential > 1 ? "s" : ""} ·{" "}
          {scene.counts.inactive} inactif{scene.counts.inactive > 1 ? "s" : ""}
        </span>
        <span className="agent-map__legend-hint">
          Glisser · Ctrl+Molette · Flèches · F ajuster
        </span>
      </div>

      <div
        ref={viewportRef}
        className="agent-map__viewport"
        role="application"
        aria-label={ariaLabel}
        onKeyDown={handleKeyDown}
        onClick={(e) => {
          if (e.target === e.currentTarget || e.target === worldRef.current) {
            onSelect(null);
          }
        }}
      >
        <div ref={gridRef} className="agent-map__grid" aria-hidden="true" />
        <div ref={spotlightRef} className="agent-map__spotlight" aria-hidden="true" />

        <div ref={worldRef} className="agent-map__world" data-zoom-level="mid">
          <svg className="agent-map__svg" aria-hidden="true">
            {edges.map((item) => {
              const isConnected =
                activeFocusId !== null &&
                (item.edge.fromId === activeFocusId || item.edge.toId === activeFocusId);
              const isDimmed = activeFocusId !== null && !isConnected;
              return (
                <AgentEdge
                  key={item.edge.id}
                  item={item}
                  connected={isConnected}
                  dimmed={isDimmed}
                  registerRef={registerEdgeGroupRef(item.edge.id)}
                />
              );
            })}
          </svg>

          <div className="agent-map__particles" aria-hidden="true">
            {edges.map((item) => {
              const isActive =
                item.edge.availability === "active" || item.edge.state === "active";
              if (!isActive) return null;
              const isConnected =
                activeFocusId !== null &&
                (item.edge.fromId === activeFocusId || item.edge.toId === activeFocusId);
              const isDimmed = activeFocusId !== null && !isConnected;
              return (
                <AgentEdgeParticle
                  key={item.edge.id}
                  item={item}
                  connected={isConnected}
                  dimmed={isDimmed}
                  registerRef={registerParticleRef(item.edge.id)}
                />
              );
            })}
          </div>

          {nodes.map((item, idx) => {
            const id = item.node.id;
            const isSelected = selectedId === id;
            const isDimmed = connectedNodeIds !== null && !connectedNodeIds.has(id);
            const stagger =
              item.node.kind === "main"
                ? 0
                : item.node.kind === "system" || item.node.kind === "orchestrator"
                  ? 1 + (idx % 4)
                  : 2 + (item.node.waveIndex ?? 0) * 2;

            return (
              <AgentNode
                key={id}
                item={item}
                selected={isSelected}
                dimmed={isDimmed}
                tabIndex={id === activeTabNodeId ? 0 : -1}
                staggerIndex={stagger}
                registerRef={getCombinedNodeRef(id)}
                onSelect={handleNodeSelect}
                onHoverChange={handleNodeHoverChange}
              />
            );
          })}
        </div>

        <MapControls
          zoomPct={zoomPct}
          isModified={isModified}
          onZoomIn={zoomIn}
          onZoomOut={zoomOut}
          onFit={fitView}
        />

        {hoveredNode && (
          <div className="agent-map__hover-tip" role="status" aria-live="polite">
            <span className="agent-map__hover-title">{hoveredNode.label}</span>
            <span className="agent-map__hover-meta">
              {hoveredNode.detail.statusLabel}
              {hoveredNode.detail.model ? ` · ${formatModelLabel(hoveredNode.detail.model)}` : ""}
              {hoveredNode.detail.lastTool ? ` · ${hoveredNode.detail.lastTool}` : ""}
            </span>
          </div>
        )}

        <div className="sr-only" aria-live="polite">
          {liveAnnouncement}
        </div>
      </div>
    </div>
  );
});
