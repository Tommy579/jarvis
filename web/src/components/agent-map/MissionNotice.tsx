interface MissionNoticeProps {
  message: string;
  /** Texte gardé, affiché tel quel pour que Tom puisse le relire ou le copier. */
  text: string;
  action: { label: string; run(): void } | null;
  dismissLabel: string;
  onDismiss(): void;
}

/** Un texte non envoyé dont le champ n'est plus à l'écran. */
export function MissionNotice({
  message,
  text,
  action,
  dismissLabel,
  onDismiss,
}: MissionNoticeProps) {
  return (
    <div className="mission-dock__notice">
      <p className="mission-dock__notice-message">{message}</p>
      {text && <blockquote className="mission-dock__notice-text">{text}</blockquote>}
      <div className="mission-dock__notice-actions">
        {action && (
          <button type="button" className="btn" onClick={action.run}>
            {action.label}
          </button>
        )}
        <button type="button" className="btn btn--ghost" onClick={onDismiss}>
          {dismissLabel}
        </button>
      </div>
    </div>
  );
}
