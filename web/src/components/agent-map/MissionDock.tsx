import { useCallback, useId, useLayoutEffect, useRef, useState, type FormEvent } from "react";
import { describeApiError } from "../../lib/apiErrors";
import {
  ACTIVE_STATUSES,
  GOAL_STATUS_META,
  getComposerMode,
  type ComposerMode,
} from "../../lib/missionComposer";
import type { GoalRecord } from "../../types/generated";
import { Icon } from "../Icon";
import { MissionMenu } from "./MissionMenu";
import { MissionNotice } from "./MissionNotice";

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
  /** Titre de la mission au moment de la frappe : elle peut ensuite quitter la liste. */
  title: string;
  /** Message du dernier envoi raté, vide sinon. */
  error: string;
}

const EMPTY_DRAFT: Draft = { text: "", budget: "0.50", title: "", error: "" };
const NEW_MISSION_KEY = "new";
const goalKey = (id: string) => `goal:${id}`;

function sendError(err: unknown, hasText: boolean): string {
  const base = hasText ? "Envoi impossible, ton texte est conservé." : "Envoi impossible.";
  // Sur un 401 ou un 403, describeApiError ne reprend pas le texte de base.
  const detail = describeApiError(err, base);
  return detail.startsWith(base) ? detail : `${base} ${detail}`;
}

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
  const inputRef = useRef<HTMLInputElement | null>(null);
  const vaultRef = useRef<HTMLButtonElement>(null);
  const fieldLostFocusRef = useRef(false);

  const [creating, setCreating] = useState(false);
  const [shownGoalId, setShownGoalId] = useState(goal?.id);
  if (shownGoalId !== goal?.id) {
    // Une autre mission s'affiche : son champ, pas celui d'une nouvelle mission.
    setShownGoalId(goal?.id);
    setCreating(false);
  }
  // Un brouillon par mission, en mémoire seulement : le texte peut être sensible.
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const [sending, setSending] = useState<ReadonlySet<string>>(new Set());
  // Copies lues par l'envoi : deux Entrée peuvent arriver avant le rendu suivant.
  const draftsRef = useRef(drafts);
  const sendingRef = useRef(sending);

  const goalMode = getComposerMode(goal, readOnly);
  // Un secret demandé passe avant tout, même pendant la saisie d'une nouvelle mission.
  const canCreateBeside = goalMode === "steer" || goalMode === "answer" || goalMode === "budget";
  const creatingBeside = creating && canCreateBeside;
  const mode = creatingBeside ? "create" : goalMode;

  const draftKey = mode === "create" || !goal ? NEW_MISSION_KEY : goalKey(goal.id);
  const draft = drafts[draftKey] ?? EMPTY_DRAFT;
  const budget = parseBudget(draft.budget);
  const isSending = sending.has(draftKey);
  const isComplete = mode === "budget" ? budget !== null : draft.text.trim() !== "";
  const canSend = !busy && !isSending && isComplete;
  const reason = goal && !readOnly && !creatingBeside ? missionReason(goal, mode) : null;

  // React appelle ce nettoyage juste avant de retirer le champ de la page.
  const attachInput = useCallback((el: HTMLInputElement | null) => {
    inputRef.current = el;
    return () => {
      fieldLostFocusRef.current = document.activeElement === el;
      inputRef.current = null;
    };
  }, []);

  useLayoutEffect(() => {
    if (mode === "secret" && fieldLostFocusRef.current) vaultRef.current?.focus();
    fieldLostFocusRef.current = false;
  }, [mode]);

  function readDraft(key: string): Draft {
    return draftsRef.current[key] ?? EMPTY_DRAFT;
  }

  function writeDraft(key: string, next: Draft) {
    draftsRef.current = { ...draftsRef.current, [key]: next };
    setDrafts(draftsRef.current);
  }

  function editDraft(patch: Partial<Draft>) {
    writeDraft(draftKey, {
      ...readDraft(draftKey),
      ...patch,
      title: goal?.title ?? "",
      error: "",
    });
  }

  function markSending(key: string, active: boolean) {
    const next = new Set(sendingRef.current);
    if (active) next.add(key);
    else next.delete(key);
    sendingRef.current = next;
    setSending(next);
  }

  async function send() {
    // `mode` vient de la mission affichée maintenant, pas de celle du début de la frappe.
    if (mode === "secret" || mode === "hidden") return;
    if (busy || sendingRef.current.has(draftKey)) return;
    const sent: Draft = { ...readDraft(draftKey), title: goal?.title ?? "", error: "" };
    const text = sent.text.trim();
    const extraBudget = mode === "budget" ? parseBudget(sent.budget) : null;
    if (mode === "budget" ? extraBudget === null : !text) return;

    markSending(draftKey, true);
    writeDraft(draftKey, sent);
    try {
      if (mode === "create") {
        await props.onCreate(text);
        setCreating(false);
      } else if (goal) {
        await props.onSteer(goal.id, text, extraBudget);
      }
      if (readDraft(draftKey) === sent) writeDraft(draftKey, EMPTY_DRAFT);
    } catch (err) {
      writeDraft(draftKey, { ...readDraft(draftKey), error: sendError(err, text !== "") });
    } finally {
      markSending(draftKey, false);
    }
  }

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    // Entrée dans un champ ne dépense rien : seul le bouton « Ajouter et reprendre » le fait.
    if (mode !== "budget") void send();
  }

  function startCreating() {
    setCreating(true);
    inputRef.current?.focus();
  }

  const listed = goal ? [goal, ...goals] : goals;
  const canRestore =
    !readOnly &&
    !sending.has(NEW_MISSION_KEY) &&
    !listed.some((g) => getComposerMode(g, false) === "secret");

  /** Le texte attend dans le champ « nouvelle mission » : Tom le relit et l'envoie lui-même. */
  function restoreAsNewMission(key: string) {
    if (!canRestore) return;
    if (key !== NEW_MISSION_KEY) {
      const pending = readDraft(NEW_MISSION_KEY);
      const text = [pending.text.trim(), readDraft(key).text.trim()].filter(Boolean).join(" ");
      writeDraft(NEW_MISSION_KEY, { ...pending, text, error: "" });
      writeDraft(key, EMPTY_DRAFT);
    }
    if (canCreateBeside) setCreating(true);
    inputRef.current?.focus();
  }

  function showMission(id: string) {
    setCreating(false);
    if (id !== goal?.id) props.onSelectGoal(id);
  }

  // Les textes non envoyés que le champ affiché ne montre pas : envoi raté, ou consigne
  // d'une mission qui n'est plus active.
  const notices = Object.entries(drafts).flatMap(([key, kept]) => {
    if (key === draftKey && mode !== "hidden") return [];
    if (sending.has(key)) return [];
    const isNew = key === NEW_MISSION_KEY;
    const target = listed.find((g) => goalKey(g.id) === key);
    const isGone =
      !readOnly && !isNew && (!target || getComposerMode(target, false) === "create");
    const text = kept.text.trim();
    if (!kept.error && !(isGone && text)) return [];

    let action: { label: string; run(): void } | null = null;
    if (isNew || isGone) {
      if (canRestore && text) {
        action = {
          label: isNew ? "Reprendre ce texte" : "Reprendre dans une nouvelle mission",
          run: () => restoreAsNewMission(key),
        };
      }
    } else if (target && !readOnly) {
      action = { label: "Voir cette mission", run: () => showMission(target.id) };
    }
    const origin = isNew ? "Nouvelle mission." : `Mission « ${kept.title} ».`;
    return [
      <MissionNotice
        key={key}
        message={
          kept.error
            ? `${origin} ${kept.error}`
            : `Ta consigne pour « ${kept.title} » n'a pas été envoyée : la mission n'est plus active.`
        }
        text={text}
        action={action}
        dismissLabel={isGone && text ? "Effacer ce texte" : "Ignorer"}
        onDismiss={() => {
          writeDraft(key, isGone ? EMPTY_DRAFT : { ...readDraft(key), error: "" });
          inputRef.current?.focus();
        }}
      />,
    ];
  });

  if (!goal && mode === "hidden" && notices.length === 0) return null;

  return (
    <div className="mission-dock" data-testid="active-goal-hud">
      {goal && (
        <div className="mission-dock__mission">
          <MissionHeading
            goal={goal}
            goals={readOnly ? [] : goals}
            onSelectGoal={props.onSelectGoal}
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
                canEmergencyStop={listed.some((g) => ACTIVE_STATUSES.has(g.status))}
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

      {/* Toujours en place, même vide : un lecteur d'écran n'annonce que ce qui y change. */}
      <p
        id={reasonId}
        className={`mission-dock__reason${mode === "secret" || mode === "answer" ? " is-ask" : ""}`}
        role="status"
      >
        {reason}
      </p>

      {draft.error && mode !== "hidden" && (
        <p className="mission-dock__error" role="alert">
          {draft.error}
        </p>
      )}

      <div className="mission-dock__notices" aria-live="polite">
        {notices}
      </div>

      {mode === "secret" && (
        <button
          ref={vaultRef}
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
            ref={attachInput}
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
          {/* Deux `key` : un clic commencé sur « Envoyer » ne doit pas ajouter de budget. */}
          {mode === "budget" ? (
            <button
              key="budget"
              type="button"
              className="btn btn--primary mission-dock__send"
              disabled={!canSend}
              onClick={() => void send()}
            >
              Ajouter et reprendre
            </button>
          ) : (
            <button
              key="send"
              type="submit"
              className="btn btn--primary mission-dock__send"
              disabled={!canSend}
            >
              Envoyer
            </button>
          )}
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
