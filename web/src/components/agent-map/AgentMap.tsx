import { forwardRef, useEffect, useRef, useState, type CSSProperties } from "react";
import type { NodeDisplay } from "../../lib/agentDisplay";
import type { AgentLayout } from "../../lib/agentLayout";
import type { Viewport } from "../../lib/agentCamera";
import { useAgentMap, type AgentMapHandle } from "../../hooks/useAgentMap";
import { Icon, type IconName } from "../Icon";
import { MapNode } from "./MapNode";

export type { AgentMapHandle } from "../../hooks/useAgentMap";

export interface AgentMapProps {
  layout: AgentLayout;
  display: Record<string, NodeDisplay>;
  icons: Record<string, IconName>;
  selectedId: string | null;
  onSelect(id: string | null): void;
  missionIds: string[];
  insets: Viewport["insets"];
  live: boolean;
  ariaLabel: string;
}

/** États annoncés : démarrage, fin, échec, attente de Tom. */
const ANNOUNCED = new Set<NodeDisplay["state"]>(["run", "done", "blocked", "ask"]);
/** Les changements arrivés dans ce délai sont lus ensemble. */
const ANNOUNCE_DELAY_MS = 500;

const announceKey = (d: NodeDisplay) =>
  d.state === "ask" || d.state === "blocked" ? `${d.state}|${d.stateText}` : d.state;

/** Une seule annonce polie par groupe de changements importants, sans pourcentages. */
function useAnnouncement(display: Record<string, NodeDisplay>) {
  const previous = useRef<Record<string, NodeDisplay> | null>(null);
  const pending = useRef(new Map<string, string>());
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [said, setSaid] = useState<{ text: string; count: number } | null>(null);

  useEffect(() => {
    const before = previous.current;
    previous.current = display;
    if (!before || before === display) return;
    for (const [id, now] of Object.entries(display)) {
      const was = before[id];
      if (ANNOUNCED.has(now.state) && (!was || announceKey(was) !== announceKey(now))) {
        pending.current.set(id, `${now.fullName} : ${now.stateText}`);
      } else if (!ANNOUNCED.has(now.state)) {
        pending.current.delete(id);
      }
    }
    for (const id of pending.current.keys()) if (!display[id]) pending.current.delete(id);
    if (pending.current.size === 0 || timer.current) return;
    timer.current = setTimeout(() => {
      timer.current = null;
      const text = [...pending.current.values()].join(". ");
      pending.current.clear();
      if (text) setSaid((s) => ({ text, count: (s?.count ?? 0) + 1 }));
    }, ANNOUNCE_DELAY_MS);
  }, [display]);

  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current);
      timer.current = null;
    },
    []
  );
  return said;
}

export const AgentMap = forwardRef<AgentMapHandle, AgentMapProps>(function AgentMap(props, ref) {
  const { layout, display, icons, selectedId, insets, ariaLabel } = props;
  const map = useAgentMap(props, ref);
  const said = useAnnouncement(display);
  const zoomStyle = {
    "--amap-inset-right": `${insets.right}px`,
    "--amap-inset-bottom": `${insets.bottom}px`,
  } as CSSProperties;

  return (
    <section
      ref={map.stageRef}
      className="amap"
      data-testid="agent-map"
      aria-label={ariaLabel}
      tabIndex={-1}
    >
      <canvas ref={map.canvasRef} className="amap__links" aria-hidden="true" />
      <div className="amap__agents">
        {layout.nodes.map((node) => {
          const d = display[node.id];
          if (!d) return null;
          return (
            <MapNode
              key={node.id}
              id={node.id}
              display={d}
              icon={icons[node.id] ?? "cpu"}
              labelSide={node.labelSide}
              selected={node.id === selectedId}
              tabIndex={node.id === map.roverId ? 0 : -1}
              nodeRef={map.nodeRef(node.id)}
            />
          );
        })}
      </div>
      <div className="amap__zoom" role="group" aria-label="Zoom" data-map-ui="" style={zoomStyle}>
        <button type="button" aria-label="Dézoomer" onClick={map.zoomOut}>
          <Icon name="minus" size={18} />
        </button>
        <button type="button" onClick={map.fit}>
          Tout voir
        </button>
        <button type="button" aria-label="Zoomer" onClick={map.zoomIn}>
          <Icon name="plus" size={18} />
        </button>
      </div>
      <div className="sr-only" aria-live="polite" data-testid="agent-map-announcer">
        {said && <p key={said.count}>{said.text}</p>}
      </div>
    </section>
  );
});
