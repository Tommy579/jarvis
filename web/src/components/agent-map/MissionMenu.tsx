import { useEffect, useRef, useState, type FocusEvent, type KeyboardEvent } from "react";
import { Icon } from "../Icon";
import { ConfirmButton } from "../ui";

export function MissionMenu({
  busy,
  canStop,
  canEmergencyStop,
  showNewMission,
  newMissionDisabled,
  onNewMission,
  onRefresh,
  onCancel,
  onEmergencyStop,
}: {
  busy: boolean;
  canStop: boolean;
  canEmergencyStop: boolean;
  showNewMission: boolean;
  newMissionDisabled: boolean;
  onNewMission(): void;
  onRefresh(): void;
  onCancel(): void;
  onEmergencyStop(): void;
}) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);

  const menuItems = () =>
    Array.from(menuRef.current?.querySelectorAll<HTMLButtonElement>("button:not(:disabled)") ?? []);

  useEffect(() => {
    if (!open) return;
    menuItems()[0]?.focus();
    const onDown = (e: MouseEvent) => {
      if (!rootRef.current?.contains(e.target as Node)) setOpen(false);
    };
    window.addEventListener("mousedown", onDown);
    return () => window.removeEventListener("mousedown", onDown);
  }, [open]);

  function handleKeyDown(e: KeyboardEvent) {
    if (!open) return;
    if (e.key === "Escape") {
      // Échap ferme le menu seul, pas aussi le panneau ouvert derrière.
      e.stopPropagation();
      close();
      return;
    }
    const items = menuItems();
    const index = items.indexOf(document.activeElement as HTMLButtonElement);
    const targets: Record<string, number> = {
      ArrowDown: (index + 1) % items.length,
      ArrowUp: (index <= 0 ? items.length : index) - 1,
      Home: 0,
      End: items.length - 1,
    };
    if (!(e.key in targets)) return;
    e.preventDefault();
    e.stopPropagation();
    items[targets[e.key]]?.focus();
  }

  function handleBlur(e: FocusEvent) {
    if (e.relatedTarget && !rootRef.current?.contains(e.relatedTarget)) setOpen(false);
  }

  function close() {
    setOpen(false);
    triggerRef.current?.focus();
  }

  function choose(action: () => void) {
    close();
    action();
  }

  return (
    <div
      className="mission-dock__more"
      ref={rootRef}
      onKeyDown={handleKeyDown}
      onBlur={handleBlur}
    >
      <button
        ref={triggerRef}
        type="button"
        className="icon-btn"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label="Plus d'actions"
        onClick={() => setOpen((v) => !v)}
      >
        <Icon name="sliders" size={16} />
      </button>
      {open && (
        <div className="mission-dock__menu" role="menu" aria-label="Plus d'actions" ref={menuRef}>
          {showNewMission && (
            <button
              type="button"
              role="menuitem"
              disabled={newMissionDisabled}
              onClick={() => choose(onNewMission)}
            >
              <Icon name="plus" size={14} />
              Nouvelle mission
            </button>
          )}
          <button type="button" role="menuitem" onClick={() => choose(onRefresh)}>
            <Icon name="refresh" size={14} />
            Actualiser
          </button>
          {canStop && (
            <button
              type="button"
              role="menuitem"
              className="is-danger"
              disabled={busy}
              onClick={() => choose(onCancel)}
            >
              <Icon name="stop" size={14} />
              Arrêter l'objectif
            </button>
          )}
          {canEmergencyStop && (
            <ConfirmButton
              onConfirm={() => choose(onEmergencyStop)}
              label="Arrêt d'urgence"
              confirmLabel="Confirmer"
              className="btn btn--danger"
            />
          )}
        </div>
      )}
    </div>
  );
}
