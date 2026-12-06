import { Icon } from "../Icon";

interface MapControlsProps {
  zoomPct: number;
  isModified: boolean;
  onZoomIn: () => void;
  onZoomOut: () => void;
  onFit: () => void;
}

export function MapControls({
  zoomPct,
  isModified,
  onZoomIn,
  onZoomOut,
  onFit,
}: MapControlsProps) {
  return (
    <div className="agent-map__controls" aria-label="Contrôles de la carte">
      <button
        type="button"
        className="agent-map__ctrl-btn"
        onClick={onZoomOut}
        aria-label="Dézoomer"
        title="Dézoomer (-)"
      >
        <Icon name="minus" size={13} />
      </button>
      <button
        type="button"
        className="agent-map__zoom mono"
        onClick={onFit}
        title="Ajuster à la vue (0 ou F)"
        aria-label={`Zoom ${zoomPct}%, cliquer pour ajuster à la vue`}
      >
        {zoomPct}%
      </button>
      <button
        type="button"
        className="agent-map__ctrl-btn"
        onClick={onZoomIn}
        aria-label="Zoomer"
        title="Zoomer (+)"
      >
        <Icon name="plus" size={13} />
      </button>
      {isModified && (
        <button
          type="button"
          className="agent-map__ctrl-btn"
          onClick={onFit}
          aria-label="Ajuster à la vue"
          title="Ajuster à la vue (F)"
        >
          <Icon name="target" size={13} />
        </button>
      )}
    </div>
  );
}
