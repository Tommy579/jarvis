import { memo, type CSSProperties, type FocusEventHandler, type MouseEventHandler } from "react";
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
  onSelect: (id: string) => void;
  onHoverChange: (id: string, hovered: boolean) => void;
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
    onSelect(node.id);
  };

  const handleFocus: FocusEventHandler<HTMLButtonElement> = () => {
    onHoverChange(node.id, true);
  };

  const handleBlur: FocusEventHandler<HTMLButtonElement> = () => {
    onHoverChange(node.id, false);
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
      onMouseEnter={() => onHoverChange(node.id, true)}
      onMouseLeave={() => onHoverChange(node.id, false)}
      onFocus={handleFocus}
      onBlur={handleBlur}
    >
      <span
        className="agent-node__body"
        style={{ "--stagger-delay": `${Math.min(280, staggerIndex * 30)}ms` } as CSSProperties}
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
      </span>

      <span className="agent-node__label">
        <span className="agent-node__title">{node.label}</span>
        <span className="agent-node__sub">{node.subtitle}</span>
        {node.detail.model && (
          <span className="agent-node__model">{formatModelLabel(node.detail.model)}</span>
        )}
      </span>
    </button>
  );
}, (prev, next) =>
  prev.item.x === next.item.x &&
  prev.item.y === next.item.y &&
  prev.item.labelAlign === next.item.labelAlign &&
  prev.item.node.id === next.item.node.id &&
  prev.item.node.size === next.item.node.size &&
  prev.item.node.kind === next.item.node.kind &&
  prev.item.node.availability === next.item.node.availability &&
  prev.item.node.status === next.item.node.status &&
  prev.item.node.tone === next.item.node.tone &&
  prev.item.node.progress === next.item.node.progress &&
  prev.item.node.badgeText === next.item.node.badgeText &&
  prev.item.node.label === next.item.node.label &&
  prev.item.node.subtitle === next.item.node.subtitle &&
  prev.item.node.icon === next.item.node.icon &&
  prev.item.node.detail.model === next.item.node.detail.model &&
  prev.item.node.detail.statusLabel === next.item.node.detail.statusLabel &&
  prev.item.node.detail.roleLabel === next.item.node.detail.roleLabel &&
  prev.selected === next.selected &&
  prev.dimmed === next.dimmed &&
  prev.tabIndex === next.tabIndex &&
  prev.staggerIndex === next.staggerIndex &&
  prev.registerRef === next.registerRef
);
