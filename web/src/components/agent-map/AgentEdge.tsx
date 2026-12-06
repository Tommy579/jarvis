import { memo } from "react";
import type { PositionedSceneEdge } from "../../lib/agentScene";

interface AgentEdgeProps {
  item: PositionedSceneEdge;
  connected: boolean;
  dimmed: boolean;
  registerRef: (el: SVGGElement | null) => void;
}

export const AgentEdge = memo(function AgentEdge({ item, connected, dimmed, registerRef }: AgentEdgeProps) {
  const { edge, d } = item;
  const isActive = edge.availability === "active" || edge.state === "active";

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
      {isActive && (
        <circle className="agent-edge__particle" r={2.6} style={{ offsetPath: `path("${d}")` }} />
      )}
    </g>
  );
});
