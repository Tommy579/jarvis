import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { apiClient } from "../../../api/client";
import { RUN_LABELS } from "../../../lib/tiktokStudio";
import type { TikTokProject, TikTokRun, TikTokScheduleRequest } from "../../../types/generated";

const DAYS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"];
const PROJECTS_KEY = ["tiktok-projects"];
const WATCHABLE = new Set<TikTokRun["status"]>(["ready", "refused", "review_unavailable"]);
const RESUMABLE = new Set<TikTokRun["status"]>(["interrupted", "failed", "stopped"]);

const messageOf = (err: unknown) =>
  err instanceof Error ? err.message : "Action impossible pour le moment.";

const formatDate = (iso: string) =>
  new Date(iso).toLocaleString("fr-FR", {
    weekday: "short",
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });

function formatElapsed(since: string, nowMs: number): string {
  const minutes = Math.max(0, Math.floor((nowMs - Date.parse(since)) / 60_000));
  if (minutes < 1) return "moins d'une minute";
  if (minutes < 60) return `${minutes} min`;
  return `${Math.floor(minutes / 60)} h ${String(minutes % 60).padStart(2, "0")}`;
}

export function TikTokProjectPanel({ project }: { project: TikTokProject }) {
  const queryClient = useQueryClient();
  const busyRef = useRef(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const act = async (action: () => Promise<unknown>) => {
    // Le bouton n'est grisé qu'au rendu suivant : la ref arrête un double clic.
    if (busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (err) {
      setError(messageOf(err));
    } finally {
      await queryClient.invalidateQueries({ queryKey: PROJECTS_KEY });
      busyRef.current = false;
      setBusy(false);
    }
  };

  const active = project.active_run;
  const missed = project.schedule.pending_catchup;
  const finished = project.recent_runs.filter((run) => run.id !== active?.id);

  return (
    <div className="tiktok-studio">
      <section className="agent-panel__section">
        {active && <ActiveRun run={active} />}
        <div className="tiktok-studio__row">
          <button
            type="button"
            className="btn btn--primary btn--sm"
            disabled={busy || active !== null}
            onClick={() => act(() => apiClient.createTikTokVideo(project.id))}
          >
            Créer la vidéo suivante
          </button>
          {active && (
            <button
              type="button"
              className="btn btn--ghost btn--sm"
              disabled={busy}
              onClick={() => act(() => apiClient.tiktokRunAction(active.id, "stop"))}
            >
              Arrêter
            </button>
          )}
        </div>
        {error && (
          <p className="tiktok-studio__error" role="alert">
            {error}
          </p>
        )}
      </section>

      {missed && (
        <section className="agent-panel__section">
          <p className="agent-panel__text">
            La vidéo prévue {formatDate(missed)} n'a pas été créée. La créer maintenant ?
          </p>
          <div className="tiktok-studio__row">
            <button
              type="button"
              className="btn btn--primary btn--sm"
              disabled={busy}
              onClick={() => act(() => apiClient.answerTikTokCatchup(project.id, true))}
            >
              Créer
            </button>
            <button
              type="button"
              className="btn btn--ghost btn--sm"
              disabled={busy}
              onClick={() => act(() => apiClient.answerTikTokCatchup(project.id, false))}
            >
              Ignorer
            </button>
          </div>
        </section>
      )}

      <ScheduleForm project={project} />

      {finished.length > 0 && (
        <section className="agent-panel__section">
          <h4 className="agent-panel__label">Dernières vidéos</h4>
          {finished.map((run) => (
            <RunCard
              key={run.id}
              run={run}
              disabled={busy || active !== null}
              onAction={(action) => act(() => apiClient.tiktokRunAction(run.id, action))}
            />
          ))}
        </section>
      )}
    </div>
  );
}

function ActiveRun({ run }: { run: TikTokRun }) {
  const [nowMs, setNowMs] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNowMs(Date.now()), 15_000);
    return () => window.clearInterval(timer);
  }, []);
  const since = run.status === "queued" ? null : run.started_at;
  return (
    <p className="agent-panel__text" aria-live="polite">
      {RUN_LABELS[run.status]}
      {since && ` · depuis ${formatElapsed(since, nowMs)}`}
    </p>
  );
}

function ScheduleForm({ project }: { project: TikTokProject }) {
  const queryClient = useQueryClient();
  const { enabled, time, days } = project.schedule;
  const saved: TikTokScheduleRequest = { enabled, time, days };
  const savedKey = JSON.stringify(saved);
  const [draft, setDraft] = useState(saved);

  const save = useMutation({
    // Même portée : deux réglages rapprochés partent l'un après l'autre, dans l'ordre.
    scope: { id: `tiktok-schedule-${project.id}` },
    mutationFn: (next: TikTokScheduleRequest) => apiClient.setTikTokSchedule(project.id, next),
    onError: () => setDraft(saved),
    onSettled: () => queryClient.invalidateQueries({ queryKey: PROJECTS_KEY }),
  });

  useEffect(() => {
    setDraft(JSON.parse(savedKey) as TikTokScheduleRequest);
  }, [savedKey]);

  const submit = (next: TikTokScheduleRequest) => {
    setDraft(next);
    save.mutate(next);
  };
  const saveTime = () => {
    if (!draft.time) setDraft({ ...draft, time });
    else if (draft.time !== time) submit(draft);
  };
  const toggleDay = (day: number) =>
    submit({
      ...draft,
      days: draft.days.includes(day)
        ? draft.days.filter((d) => d !== day)
        : [...draft.days, day].sort((a, b) => a - b),
    });

  return (
    <section className="agent-panel__section">
      <label className="tiktok-studio__row tiktok-studio__row--spread">
        <span className="agent-panel__label">Création automatique</span>
        <input
          type="checkbox"
          role="switch"
          className="switch"
          aria-label="Création automatique"
          checked={draft.enabled}
          onChange={(e) => submit({ ...draft, time: draft.time || time, enabled: e.target.checked })}
        />
      </label>
      <div className="tiktok-studio__row">
        <input
          type="time"
          className="input input--sm tiktok-studio__time"
          aria-label="Heure de création"
          value={draft.time}
          onChange={(e) => setDraft({ ...draft, time: e.target.value })}
          onBlur={saveTime}
        />
        <div className="tiktok-studio__days" role="group" aria-label="Jours de création">
          {DAYS.map((name, day) => {
            const selected = draft.days.includes(day);
            return (
              <button
                key={name}
                type="button"
                className="tiktok-studio__day"
                aria-label={name}
                aria-pressed={selected}
                disabled={selected && draft.days.length === 1}
                onClick={() => toggleDay(day)}
              >
                {name[0].toUpperCase()}
              </button>
            );
          })}
        </div>
      </div>
      {save.isError && (
        <p className="tiktok-studio__error" role="alert">
          {messageOf(save.error)}
        </p>
      )}
    </section>
  );
}

function RunCard({
  run,
  disabled,
  onAction,
}: {
  run: TikTokRun;
  disabled: boolean;
  onAction: (action: "resume" | "retry-review" | "accept") => void;
}) {
  const [watching, setWatching] = useState(false);
  const [copyState, setCopyState] = useState<"idle" | "done" | "failed">("idle");
  const watchable = WATCHABLE.has(run.status) && Boolean(run.delivered_path || run.source_path);

  const copyCaption = async () => {
    try {
      await navigator.clipboard.writeText(run.caption);
      setCopyState("done");
    } catch {
      setCopyState("failed");
    }
  };
  const action = (label: string, name: "resume" | "retry-review" | "accept") => (
    <button
      type="button"
      className="btn btn--ghost btn--sm"
      disabled={disabled}
      onClick={() => onAction(name)}
    >
      {label}
    </button>
  );

  return (
    <article className="tiktok-studio__run">
      <div className="tiktok-studio__row tiktok-studio__row--spread">
        <span>
          {RUN_LABELS[run.status]}
          {run.forced && " (validée par toi)"}
        </span>
        <span className="tiktok-studio__muted">{formatDate(run.finished_at ?? run.created_at)}</span>
      </div>
      {run.error && <p className="tiktok-studio__error">{run.error}</p>}
      {run.defects.length > 0 && (
        <ul className="tiktok-studio__defects">
          {run.defects.map((defect, i) => (
            <li key={i}>
              {defect.timestamp} · {defect.description}
              {defect.severity === "mineur" && " (mineur)"}
            </li>
          ))}
        </ul>
      )}
      {watching && (
        <video
          className="tiktok-studio__video"
          src={apiClient.tiktokRunVideoUrl(run.id)}
          controls
          playsInline
          preload="metadata"
        />
      )}
      {run.status === "ready" && run.pinned_comment && (
        <p className="tiktok-studio__muted">Commentaire à épingler : {run.pinned_comment}</p>
      )}
      <div className="tiktok-studio__row">
        {watchable && (
          <button
            type="button"
            className="btn btn--ghost btn--sm"
            onClick={() => setWatching((v) => !v)}
          >
            {watching ? "Fermer la vidéo" : "Voir"}
          </button>
        )}
        {run.status === "ready" && run.caption && (
          <button type="button" className="btn btn--ghost btn--sm" onClick={copyCaption}>
            Copier la légende
          </button>
        )}
        {run.status === "refused" && action("Valider quand même", "accept")}
        {RESUMABLE.has(run.status) && action("Reprendre", "resume")}
        {run.status === "review_unavailable" && action("Relancer le contrôle", "retry-review")}
        {copyState === "done" && <span className="tiktok-studio__muted">Copiée ✓</span>}
        {copyState === "failed" && <span className="tiktok-studio__muted">Copie impossible</span>}
      </div>
    </article>
  );
}
