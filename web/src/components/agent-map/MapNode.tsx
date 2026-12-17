import { memo, type CSSProperties } from "react";
import { FAMILIES, type NodeDisplay } from "../../lib/agentDisplay";
import type { PlacedNode } from "../../lib/agentLayout";
import { Icon, type IconName } from "../Icon";

interface MapNodeProps {
  id: string;
  display: NodeDisplay;
  icon: IconName;
  labelSide: PlacedNode["labelSide"];
  selected: boolean;
  tabIndex: 0 | -1;
  nodeRef(el: HTMLButtonElement | null): () => void;
}

/**
 * Un agent. Sa position et sa taille à l'écran (`transform`, `--r`) sont écrites
 * par la boucle d'animation, jamais par React.
 */
export const MapNode = memo(function MapNode({
  id,
  display,
  icon,
  labelSide,
  selected,
  tabIndex,
  nodeRef,
}: MapNodeProps) {
  const progress =
    display.state === "run" && display.progress !== undefined
      ? Math.round(Math.min(100, Math.max(0, display.progress)))
      : null;
  const style = { "--hue": FAMILIES[display.family].hue } as CSSProperties;

  return (
    <button
      ref={nodeRef}
      type="button"
      className="amap-node"
      data-node-id={id}
      data-testid={`dag-node-${id}`}
      data-level={display.level}
      data-state={display.state}
      data-label={labelSide}
      data-ringed={progress !== null ? "" : undefined}
      aria-label={`${display.fullName}, ${display.stateText}`}
      aria-pressed={selected}
      title={display.name !== display.fullName ? display.fullName : undefined}
      tabIndex={tabIndex}
      style={style}
    >
      <svg className="amap-node__disc" viewBox="-50 -50 100 100" aria-hidden="true" focusable="false">
        <circle className="amap-node__focus" r="50" />
        <circle className="amap-node__face" r="50" />
        {progress !== null && (
          <>
            <circle className="amap-node__track" r="50" />
            <circle
              className="amap-node__arc"
              r="50"
              pathLength={100}
              strokeDasharray="100"
              strokeDashoffset={100 - progress}
              transform="rotate(-90)"
            />
          </>
        )}
        <Icon name={icon} className="amap-node__icon" x={-25} y={-25} size={50} />
      </svg>
      <span className="amap-node__badge" aria-hidden="true">
        {display.state === "done" && <Icon name="check" size={11} />}
      </span>
      <span className="amap-node__label" aria-hidden="true">
        <span className="amap-node__name">{display.name}</span>
        <span className="amap-node__status">{display.stateText}</span>
      </span>
    </button>
  );
});
