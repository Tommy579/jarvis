import { memo, useMemo } from "react";
import type { PositionedSceneEdge } from "../../lib/agentScene";

interface AgentEdgeProps {
  item: PositionedSceneEdge;
  connected: boolean;
  dimmed: boolean;
  registerRef: (el: SVGGElement | null) => void;
}

export const AgentEdge = memo(
  function AgentEdge({ item, connected, dimmed, registerRef }: AgentEdgeProps) {
    const { edge, d } = item;

    return (
      <g
        ref={registerRef}
        className="agent-edge"
        data-availability={edge.availability}
        data-state={edge.state}
        data-tone={edge.tone}
        data-connected={connected ? "true" : undefined}
        data-dimmed={dimmed ? "true" : undefined}
      >
        <path className="agent-edge__base" d={d} />
      </g>
    );
  },
  (prev, next) =>
    prev.item.d === next.item.d &&
    prev.item.edge.id === next.item.edge.id &&
    prev.item.edge.availability === next.item.edge.availability &&
    prev.item.edge.state === next.item.edge.state &&
    prev.item.edge.tone === next.item.edge.tone &&
    prev.connected === next.connected &&
    prev.dimmed === next.dimmed &&
    prev.registerRef === next.registerRef
);

interface AgentEdgeParticleProps {
  item: PositionedSceneEdge;
  connected: boolean;
  dimmed: boolean;
  registerRef: (el: HTMLElement | null) => void;
}

export const AgentEdgeParticle = memo(
  function AgentEdgeParticle({ item, connected, dimmed, registerRef }: AgentEdgeParticleProps) {
    const { edge, d } = item;
    const style = useMemo(() => ({ offsetPath: `path("${d}")` }), [d]);

    return (
      <span
        ref={registerRef}
        className="agent-edge__particle"
        data-tone={edge.tone}
        data-connected={connected ? "true" : undefined}
        data-dimmed={dimmed ? "true" : undefined}
        style={style}
      />
    );
  },
  (prev, next) =>
    prev.item.d === next.item.d &&
    prev.item.edge.id === next.item.edge.id &&
    prev.item.edge.tone === next.item.edge.tone &&
    prev.connected === next.connected &&
    prev.dimmed === next.dimmed &&
    prev.registerRef === next.registerRef
);
