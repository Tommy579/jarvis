export interface HeartbeatIndicatorProps {
  status?: "online" | "offline" | "busy" | "standby" | "alert";
  label?: string;
  detail?: string;
  size?: "sm" | "md" | "lg";
  showLabel?: boolean;
  pulseSpeed?: string;
  className?: string;
  testId?: string;
}

export function HeartbeatIndicator({
  status = "online",
  label,
  detail,
  size = "md",
  showLabel = true,
  pulseSpeed = "1.8s",
  className = "",
  testId = "heartbeat-indicator",
}: HeartbeatIndicatorProps) {
  const defaultLabels: Record<NonNullable<HeartbeatIndicatorProps["status"]>, string> = {
    online: "Système actif",
    offline: "Hors ligne",
    busy: "Traitement en cours",
    standby: "En veille vocale",
    alert: "Alerte système",
  };

  const currentLabel = label ?? defaultLabels[status];
  const isAnimated = ["online", "busy", "standby", "alert"].includes(status);

  return (
    <div
      className={`heartbeat-indicator heartbeat-indicator--${size} heartbeat-indicator--${status} ${className}`.trim()}
      data-status={status}
      data-animated={isAnimated}
      data-testid={testId}
      title={detail || currentLabel}
    >
      <div className="heartbeat-indicator__beacon" aria-hidden="true" style={{ animationDuration: pulseSpeed }}>
        <span className="heartbeat-indicator__ping" style={{ animationDuration: pulseSpeed }} />
        <span className="heartbeat-indicator__dot" />
      </div>
      {showLabel && (
        <div className="heartbeat-indicator__text">
          <span className="heartbeat-indicator__label">{currentLabel}</span>
          {detail && <span className="heartbeat-indicator__detail">{detail}</span>}
        </div>
      )}
    </div>
  );
}
