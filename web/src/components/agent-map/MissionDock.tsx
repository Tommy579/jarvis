import {
  useEffect,
  useId,
  useRef,
  useState,
  type FocusEvent,
  type FormEvent,
  type KeyboardEvent,
} from "react";
import { describeApiError } from "../../lib/apiErrors";
import {
  ACTIVE_STATUSES,
  GOAL_STATUS_META,
  getComposerMode,
  type ComposerMode,
} from "../../lib/missionComposer";
import type { GoalRecord } from "../../types/generated";
import { Icon } from "../Icon";
import { ConfirmButton } from "../ui";

export interface MissionDockProps {
  goal: GoalRecord | null;
  goals: GoalRecord[];
  readOnly: boolean;
  busy: boolean;
  onSelectGoal(id: string): void;
  onCreate(text: string): Promise<void>;
  onSteer(goalId: string, text: string, extraBudgetUsd: number | null): Promise<void>;
  onPause(id: string): void;
  onResume(id: string): void;
  onCancel(id: string): void;
  onRefresh(id: string): void;
  onEmergencyStop(): void;
  onOpenVault(): void;
}

const PLACEHOLDERS: Record<Exclude<ComposerMode, "secret" | "hidden">, string> = {
  create: "Confier une mission à Jarvis…",
  steer: "Ajouter une consigne…",
  answer: "Ta réponse…",
  budget: "Consigne facultative",
};

const MIN_BUDGET_USD = 0.1;
const MAX_BUDGET_USD = 20;

const PAUSABLE_STATUSES = new Set<GoalRecord["status"]>([
  "planning",
  "running",
  "verifying",
  "waiting_approval",
]);
const RESUMABLE_STATUSES = new Set<GoalRecord["status"]>([
  "paused",
  "paused_budget",
  "waiting_user",
]);

interface Draft {
  text: string;
  budget: string;
}

const EMPTY_DRAFT: Draft = { text: "", budget: "0.50" };
const NEW_MISSION_KEY = "new";

function parseBudget(value: string): number | null {
  const amount = Number.parseFloat(value);
  return amount >= MIN_BUDGET_USD && amount <= MAX_BUDGET_USD ? amount : null;
}

function missionReason(goal: GoalRecord, mode: ComposerMode): string | null {
  if (mode === "secret") {
    return goal.pause_reason?.trim() || goal.pending_secret_request?.reason || goal.current_phase;
  }
  if (goal.status === "completed" || goal.status === "cancelled") return null;
  return goal.pause_reason;
}

export function MissionDock(props: MissionDockProps) {
  const { goal, goals, readOnly, busy } = props;
  const reasonId = useId();
  const inputRef = useRef<HTMLInputElement>(null);

  const [creating, setCreating] = useState(false);
  // Un brouillon par mission, en mémoire seulement : le texte peut être sensible.
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [sending, setSending] = useState<ReadonlySet<string>>(new Set());
  // Copies lues par l'envoi : deux Entrée peuvent arriver avant le rendu suivant.
  const draftsRef = useRef(drafts);
  const sendingRef = useRef(sending);

  const goalMode = getComposerMode(goal, readOnly);
  // Un secret demandé passe avant tout, même pendant la saisie d'une nouvelle mission.
  const canCreateBeside = goalMode === "steer" || goalMode === "answer" || goalMode === "budget";
  const creatingBeside = creating && canCreateBeside;
  const mode = creatingBeside ? "create" : goalMode;

  const draftKey = mode === "create" || !goal ? NEW_MISSION_KEY : `goal:${goal.id}`;
  const draft = drafts[draftKey] ?? EMPTY_DRAFT;
  const budget = parseBudget(draft.budget);
  const isSending = sending.has(draftKey);
  const isComplete = mode === "budget" ? budget !== null : draft.text.trim() !== "";
  const canSend = !busy && !isSending && isComplete;
  const reason = goal && !readOnly && !creatingBeside ? missionReason(goal, mode) : null;

  function writeDraft(key: string, next: Draft) {
    draftsRef.current = { ...draftsRef.current, [key]: next };
    setDrafts(draftsRef.current);
  }

  function editDraft(patch: Partial<Draft>) {
    writeDraft(draftKey, { ...(draftsRef.current[draftKey] ?? EMPTY_DRAFT), ...patch });
    setError(draftKey, "");
  }

  function setError(key: string, message: string) {
    setErrors((prev) => ((prev[key] ?? "") === message ? prev : { ...prev, [key]: message }));
  }

  function markSending(key: string, active: boolean) {
    const next = new Set(sendingRef.current);
    if (active) next.add(key);
    else next.delete(key);
    sendingRef.current = next;
    setSending(next);
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    // `mode` vient de la mission affichée maintenant, pas de celle du début de la frappe.
    if (mode === "secret" || mode === "hidden") return;
    if (busy || sendingRef.current.has(draftKey)) return;
    const sent = draftsRef.current[draftKey] ?? EMPTY_DRAFT;
    const text = sent.text.trim();
    const extraBudget = mode === "budget" ? parseBudget(sent.budget) : null;
    if (mode === "budget" ? extraBudget === null : !text) return;

    markSending(draftKey, true);
    setError(draftKey, "");
    try {
      if (mode === "create") {
        await props.onCreate(text);
        setCreating(false);
      } else if (goal) {
        await props.onSteer(goal.id, text, extraBudget);
      }
      if ((draftsRef.current[draftKey] ?? EMPTY_DRAFT) === sent) writeDraft(draftKey, EMPTY_DRAFT);
    } catch (err) {
      setError(draftKey, describeApiError(err, "Envoi impossible, ton texte est conservé."));
    } finally {
      markSending(draftKey, false);
    }
  }

  function startCreating() {
    setCreating(true);
    inputRef.current?.focus();
  }

  if (!goal && mode === "hidden") return null;

  return (
    <div className="mission-dock" data-testid="active-goal-hud">
      {goal && (
        <div className="mission-dock__mission">
          <MissionHeading
            goal={goal}
            goals={readOnly ? [] : goals}
            onSelectGoal={(id) => {
              setCreating(false);
              props.onSelectGoal(id);
            }}
          />
          {!readOnly && (
            <div className="mission-dock__actions">
              {mode !== "secret" && PAUSABLE_STATUSES.has(goal.status) && (
                <button
                  type="button"
                  className="btn"
                  disabled={busy}
                  onClick={() => props.onPause(goal.id)}
                >
                  <Icon name="pause" size={14} />
                  Pause
                </button>
              )}
              {(mode === "secret" || RESUMABLE_STATUSES.has(goal.status)) && (
                <button
                  type="button"
                  className="btn"
                  disabled={busy}
                  onClick={() => props.onResume(goal.id)}
                >
                  <Icon name="play" size={14} />
                  Reprendre
                </button>
              )}
              {/* `key` : un menu ouvert ne doit pas viser une autre mission. */}
              <MissionMenu
                key={goal.id}
                busy={busy}
                canStop={ACTIVE_STATUSES.has(goal.status)}
                canEmergencyStop={[goal, ...goals].some((g) => ACTIVE_STATUSES.has(g.status))}
                showNewMission={goalMode !== "create" && !creatingBeside}
                newMissionDisabled={!canCreateBeside}
                onNewMission={startCreating}
                onRefresh={() => props.onRefresh(goal.id)}
                onCancel={() => props.onCancel(goal.id)}
                onEmergencyStop={props.onEmergencyStop}
              />
            </div>
          )}
        </div>
      )}

      {reason && (
        <p
          id={reasonId}
          className={`mission-dock__reason${mode === "secret" || mode === "answer" ? " is-ask" : ""}`}
          role="status"
        >
          {reason}
        </p>
      )}

      {errors[draftKey] && mode !== "hidden" && (
        <p className="mission-dock__error" role="alert">
          {errors[draftKey]}
        </p>
      )}

      {mode === "secret" && (
        <button
          type="button"
          className="btn btn--primary mission-dock__vault"
          onClick={props.onOpenVault}
        >
          <Icon name="shield" size={14} />
          Ouvrir le coffre
        </button>
      )}

      {mode !== "secret" && mode !== "hidden" && (
        <form className="mission-dock__form" onSubmit={handleSubmit} noValidate>
          {creatingBeside && (
            <button type="button" className="btn mission-dock__back" onClick={() => setCreating(false)}>
              Revenir à la mission
            </button>
          )}
          <input
            ref={inputRef}
            type="text"
            className="mission-dock__input"
            aria-label="Message à Jarvis"
            aria-describedby={reason ? reasonId : undefined}
            autoComplete="off"
            placeholder={PLACEHOLDERS[mode]}
            value={draft.text}
            readOnly={isSending}
            onChange={(e) => editDraft({ text: e.target.value })}
          />
          {mode === "budget" && (
            <label className="mission-dock__budget">
              <span>Montant à ajouter (0,10 à 20 $)</span>
              <input
                type="number"
                className="mission-dock__amount"
                step="0.05"
                min={MIN_BUDGET_USD}
                max={MAX_BUDGET_USD}
                value={draft.budget}
                readOnly={isSending}
                onChange={(e) => editDraft({ budget: e.target.value })}
              />
            </label>
          )}
          <button type="submit" className="btn btn--primary mission-dock__send" disabled={!canSend}>
            {mode === "budget" ? "Ajouter et reprendre" : "Envoyer"}
          </button>
        </form>
      )}
    </div>
  );
}

function MissionHeading({
  goal,
  goals,
  onSelectGoal,
}: {
  goal: GoalRecord;
  goals: GoalRecord[];
  onSelectGoal(id: string): void;
}) {
  const meta = GOAL_STATUS_META[goal.status] ?? { label: goal.status, cls: "badge" };
  const progress = Math.round(Math.min(100, Math.max(0, goal.progress_pct || 0)));

  return (
    <div className="mission-dock__heading">
      {goals.length > 1 ? (
        <select
          className="select mission-dock__switcher"
          aria-label="Mission affichée"
          value={goal.id}
          onChange={(e) => onSelectGoal(e.target.value)}
        >
          {goals.map((g) => (
            <option key={g.id} value={g.id}>
              {g.title}
            </option>
          ))}
        </select>
      ) : (
        <strong className="mission-dock__title" title={goal.title}>
          {goal.title}
        </strong>
      )}
      <span className={meta.cls}>{meta.label}</span>
      <span
        className="mission-dock__progress"
        role="progressbar"
        aria-label="Avancement de la mission"
        aria-valuenow={progress}
        aria-valuemin={0}
        aria-valuemax={100}
      >
        {progress} %
      </span>
    </div>
  );
}

function MissionMenu({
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
