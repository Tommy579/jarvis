import { memo, type FocusEventHandler, type MouseEventHandler } from "react";
import { motion } from "motion/react";
import type { PositionedSceneNode } from "../../lib/agentScene";
import { formatModelLabel } from "../../lib/modelLabels";
import { Icon } from "../Icon";

interface AgentNodeProps {
  item: PositionedSceneNode;
  selected: boolean;
  dimmed: boolean;
  tabIndex: number;
  staggerIndex: number;
  registerRef: (el: HTMLElement | null) => void;
  onSelect: () => void;
  onHoverChange: (hovered: boolean) => void;
}

const ICON_SIZES = {
  main: 42,
  orchestrator: 24,
  system: 18,
  worker: 13,
} as const;

export const AgentNode = memo(function AgentNode({
  item,
  selected,
  dimmed,
  tabIndex,
  staggerIndex,
  registerRef,
  onSelect,
  onHoverChange,
}: AgentNodeProps) {
  const { node, x, y, labelAlign } = item;
  const iconSize = ICON_SIZES[node.size];
  const showProgressRing = typeof node.progress === "number" && node.progress > 0;
  const statusBadge =
    node.status === "completed"
      ? "completed"
      : node.status === "failed"
        ? "failed"
        : null;

  const handleClick: MouseEventHandler<HTMLButtonElement> = (e) => {
    e.stopPropagation();
    onSelect();
  };

  const handleFocus: FocusEventHandler<HTMLButtonElement> = () => {
    onHoverChange(true);
  };

  const handleBlur: FocusEventHandler<HTMLButtonElement> = () => {
    onHoverChange(false);
  };

  return (
    <button
      ref={registerRef}
      type="button"
      className="agent-node"
      data-size={node.size}
      data-kind={node.kind}
      data-availability={node.availability}
      data-status={node.status}
      data-tone={node.tone}
      data-label-align={labelAlign}
      data-selected={selected ? "true" : undefined}
      data-dimmed={dimmed ? "true" : undefined}
      tabIndex={tabIndex}
      style={{
        left: `${x}px`,
        top: `${y}px`,
      }}
      aria-label={`${node.label} · ${node.detail.roleLabel} · ${node.detail.statusLabel}`}
      aria-pressed={selected}
      data-testid={`dag-node-${node.id}`}
      onClick={handleClick}
      onMouseEnter={() => onHoverChange(true)}
      onMouseLeave={() => onHoverChange(false)}
      onFocus={handleFocus}
      onBlur={handleBlur}
    >
      <motion.span
        className="agent-node__body"
        initial={{ opacity: 0, scale: 0.9 }}
        animate={{ opacity: 1, scale: 1 }}
        transition={{
          duration: 0.24,
          delay: Math.min(0.28, staggerIndex * 0.03),
          ease: [0.22, 1, 0.36, 1],
        }}
      >
        <span className="agent-node__halo" aria-hidden="true" />

        {showProgressRing && (
          <svg className="agent-node__ring" viewBox="0 0 44 44" aria-hidden="true">
            <circle
              className="agent-node__ring-track"
              cx="22"
              cy="22"
              r="20"
              pathLength={100}
            />
            <circle
              className="agent-node__ring-fill"
              cx="22"
              cy="22"
              r="20"
              pathLength={100}
              style={{
                strokeDasharray: `${Math.min(100, Math.max(0, node.progress ?? 0))} 100`,
              }}
            />
          </svg>
        )}

        <span className="agent-node__glass" aria-hidden="true">
          <Icon name={node.icon} size={iconSize} />
        </span>

        {statusBadge && (
          <span className="agent-node__badge" data-badge={statusBadge} aria-hidden="true">
            {statusBadge === "completed" ? (
              <Icon name="check" size={9} />
            ) : (
              <Icon name="x" size={9} />
            )}
          </span>
        )}

        {!statusBadge && node.badgeText && (
          <span className="agent-node__counter mono" aria-hidden="true">
            {node.badgeText}
          </span>
        )}
      </motion.span>

      <span className="agent-node__label">
        <span className="agent-node__title">{node.label}</span>
        <span className="agent-node__sub">{node.subtitle}</span>
        {node.detail.model && (
          <span className="agent-node__model">{formatModelLabel(node.detail.model)}</span>
        )}
      </span>
    </button>
  );
});
