import { useEffect, useState, type FormEvent } from "react";
import { isSafeHttpUrl } from "../lib/safeUrl";
import type {
  CeoDecisionRecord,
  GoalRecord,
  VentureRecord,
  VentureStudioConfigUpdate,
  VentureStudioOverview,
} from "../types/generated";
import { Icon } from "./Icon";
import { ConfirmButton } from "./ui";

type CeoDecisionAction = CeoDecisionRecord["action"];
type VentureStatus = VentureRecord["status"];
type VentureType = VentureRecord["venture_type"];

const CEO_STATUS_META: Record<VentureStudioOverview["ceo_status"], { label: string; cls: string }> = {
  active: { label: "Actif", cls: "badge badge--ok" },
  idle: { label: "En veille", cls: "badge badge--info" },
  paused: { label: "En pause", cls: "badge badge--warn" },
};

const VENTURE_TYPE_LABELS: Record<VentureType, string> = {
  micro_saas: "Micro-SaaS",
  dev_tool: "Outil Dev",
  tiktok_channel: "TikTok",
  digital_product: "Produit",
};

const VENTURE_STATUS_META: Record<VentureStatus, { label: string; cls: string }> = {
  ideating: { label: "Idéation", cls: "badge badge--info" },
  building: { label: "Construction", cls: "badge badge--info" },
  launching: { label: "Lancement", cls: "badge badge--info" },
  measuring: { label: "Mesure", cls: "badge badge--warn" },
  scaling: { label: "Croissance", cls: "badge badge--ok" },
  paused: { label: "En pause", cls: "badge" },
  killed: { label: "Arrêtée", cls: "badge badge--danger" },
};

const DECISION_BADGE: Record<CeoDecisionAction, string> = {
  spawn: "badge badge--info",
  pivot: "badge badge--warn",
  kill: "badge badge--danger",
  scale: "badge badge--ok",
  pause: "badge",
  hold: "badge",
};

const ALL_VENTURE_TYPES: VentureType[] = [
  "micro_saas",
  "dev_tool",
  "tiktok_channel",
  "digital_product",
];

function formatShortTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  try {
    return new Date(iso).toLocaleTimeString("fr-FR", {
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return "—";
  }
}

export interface CeoSidePanelProps {
  overview: VentureStudioOverview;
  busy?: boolean;
  onStartCeo: () => Promise<void> | void;
  onPauseCeo: () => Promise<void> | void;
  onTickCeo: () => Promise<void> | void;
  onUpdateConfig: (patch: Partial<VentureStudioConfigUpdate>) => Promise<void> | void;
  onPauseVenture: (ventureId: string) => Promise<void> | void;
  onResumeVenture: (ventureId: string) => Promise<void> | void;
  onKillVenture: (ventureId: string) => Promise<void> | void;
  onScaleVenture: (ventureId: string) => Promise<void> | void;
  onInspectGoal: (goalId: string) => void;
}

export function CeoSidePanelSection({
  overview,
  busy = false,
  onStartCeo,
  onPauseCeo,
  onTickCeo,
  onUpdateConfig,
  onPauseVenture,
  onResumeVenture,
  onKillVenture,
  onScaleVenture,
  onInspectGoal,
}: CeoSidePanelProps) {
  const [configOpen, setConfigOpen] = useState(false);

  const cfg = overview.config;
  const [maxActive, setMaxActive] = useState(String(cfg.max_active_ventures));
  const [stopLoss, setStopLoss] = useState(String(cfg.portfolio_stop_loss_usd));
  const [killDays, setKillDays] = useState(String(cfg.kill_after_days_no_traction));
  const [intervalMin, setIntervalMin] = useState(String(cfg.review_interval_minutes));
  const [ventureLlmBudget, setVentureLlmBudget] = useState(
    String(cfg.default_venture_llm_budget_usd)
  );
  const [ventureSpendEur, setVentureSpendEur] = useState(String(cfg.default_venture_spend_eur));
  const [requireIdeaApproval, setRequireIdeaApproval] = useState(
    Boolean(cfg.require_idea_approval)
  );
  const [ideaApprovalTimeoutS, setIdeaApprovalTimeoutS] = useState(
    String(cfg.idea_approval_timeout_seconds)
  );
  const [allowedTypes, setAllowedTypes] = useState<VentureType[]>(cfg.allowed_venture_types);

  useEffect(() => {
    setMaxActive(String(cfg.max_active_ventures));
    setStopLoss(String(cfg.portfolio_stop_loss_usd));
    setKillDays(String(cfg.kill_after_days_no_traction));
    setIntervalMin(String(cfg.review_interval_minutes));
    setVentureLlmBudget(String(cfg.default_venture_llm_budget_usd));
    setVentureSpendEur(String(cfg.default_venture_spend_eur));
    setRequireIdeaApproval(Boolean(cfg.require_idea_approval));
    setIdeaApprovalTimeoutS(String(cfg.idea_approval_timeout_seconds));
    setAllowedTypes(cfg.allowed_venture_types);
  }, [cfg]);

  const ceoMeta = CEO_STATUS_META[overview.ceo_status] ?? CEO_STATUS_META.idle;
  const isCeoActive = overview.ceo_status === "active";

  const toggleAllowedType = (vt: VentureType) => {
    setAllowedTypes((prev) => {
      if (prev.includes(vt)) {
        return prev.length > 1 ? prev.filter((item) => item !== vt) : prev;
      }
      return [...prev, vt];
    });
  };

  const handleConfigSubmit = async (e: FormEvent) => {
    e.preventDefault();
    await onUpdateConfig({
      max_active_ventures: Math.min(5, Math.max(1, Number.parseInt(maxActive, 10) || 3)),
      portfolio_stop_loss_usd: Math.max(1, Number.parseFloat(stopLoss) || 25),
      kill_after_days_no_traction: Math.max(1, Number.parseInt(killDays, 10) || 4),
      review_interval_minutes: Math.max(5, Number.parseInt(intervalMin, 10) || 60),
      default_venture_llm_budget_usd: Math.max(0.5, Number.parseFloat(ventureLlmBudget) || 5),
      default_venture_spend_eur: Math.max(0, Number.parseFloat(ventureSpendEur) || 0),
      require_idea_approval: requireIdeaApproval,
      idea_approval_timeout_seconds: Math.min(
        86400,
        Math.max(10, Number.parseInt(ideaApprovalTimeoutS, 10) || 300)
      ),
      allowed_venture_types: allowedTypes,
    });
    setConfigOpen(false);
  };

  return (
    <div className="ceo-sidepanel" data-testid="ceo-sidepanel-controls">
      <div className="goal-inspector__block">
        <div className="ceo-sidepanel__status-row">
          <span className="goal-inspector__label">Pilotage CEO</span>
          <span className={ceoMeta.cls} data-testid="ceo-status-badge">
            {ceoMeta.label}
          </span>
        </div>

        <div className="ceo-sidepanel__kpis mono">
          <span data-testid="ceo-kpi-active">
            Ventures : <strong>{overview.active_ventures_count}</strong> /{" "}
            {cfg.max_active_ventures}
          </span>
          <span data-testid="ceo-kpi-revenue">
            Revenu : <strong>{overview.total_revenue_eur.toFixed(2)} €</strong>
          </span>
          <span data-testid="ceo-kpi-cost">
            LLM : <strong>${overview.total_llm_cost_usd.toFixed(2)}</strong> / $
            {cfg.portfolio_stop_loss_usd.toFixed(2)}
          </span>
          {overview.next_cycle_at && (
            <span>Prochain cycle : {formatShortTime(overview.next_cycle_at)}</span>
          )}
        </div>

        <div className="ceo-sidepanel__actions">
          {isCeoActive ? (
            <button
              type="button"
              className="btn btn--sm"
              data-testid="ceo-pause-btn"
              onClick={() => void onPauseCeo()}
              disabled={busy}
            >
              <Icon name="pause" size={13} />
              Pause CEO
            </button>
          ) : (
            <button
              type="button"
              className="btn btn--primary btn--sm"
              data-testid="ceo-start-btn"
              onClick={() => void onStartCeo()}
              disabled={busy}
            >
              <Icon name="play" size={13} />
              Démarrer CEO
            </button>
          )}
          <button
            type="button"
            className="btn btn--sm"
            data-testid="ceo-tick-btn"
            onClick={() => void onTickCeo()}
            disabled={busy}
          >
            <Icon name="zap" size={13} />
            Cycle maintenant
          </button>
          <button
            type="button"
            className="btn btn--sm"
            aria-expanded={configOpen}
            onClick={() => setConfigOpen((v) => !v)}
          >
            <Icon name="sliders" size={13} />
            Plafonds
          </button>
        </div>

        {configOpen && (
          <form className="ceo-sidepanel__config" onSubmit={handleConfigSubmit} data-testid="ceo-config-form">
            <label className="ceo-studio__field">
              <span>Max ventures (1–5)</span>
              <input
                className="input input--sm"
                type="number"
                min={1}
                max={5}
                value={maxActive}
                onChange={(e) => setMaxActive(e.target.value)}
              />
            </label>
            <label className="ceo-studio__field">
              <span>Stop-loss ($)</span>
              <input
                className="input input--sm"
                type="number"
                min={1}
                max={500}
                step="0.5"
                value={stopLoss}
                onChange={(e) => setStopLoss(e.target.value)}
              />
            </label>
            <label className="ceo-studio__field">
              <span>Kill sans traction (j)</span>
              <input
                className="input input--sm"
                type="number"
                min={1}
                max={60}
                value={killDays}
                onChange={(e) => setKillDays(e.target.value)}
              />
            </label>
            <label className="ceo-studio__field">
              <span>Cycle (min)</span>
              <input
                className="input input--sm"
                type="number"
                min={5}
                max={1440}
                value={intervalMin}
                onChange={(e) => setIntervalMin(e.target.value)}
              />
            </label>
            <label className="ceo-studio__field">
              <span>Budget LLM / venture ($)</span>
              <input
                className="input input--sm"
                type="number"
                min={0.5}
                max={100}
                step="0.5"
                value={ventureLlmBudget}
                onChange={(e) => setVentureLlmBudget(e.target.value)}
              />
            </label>
            <label className="ceo-studio__field">
              <span>Budget dépense / venture (€)</span>
              <input
                className="input input--sm"
                type="number"
                min={0}
                max={100}
                step="0.5"
                value={ventureSpendEur}
                onChange={(e) => setVentureSpendEur(e.target.value)}
              />
            </label>
            <label className="ceo-studio__type-check">
              <input
                type="checkbox"
                checked={requireIdeaApproval}
                onChange={(e) => setRequireIdeaApproval(e.target.checked)}
              />
              <span>Valider chaque nouvelle idée CEO par alerte (auto-acceptée après timeout)</span>
            </label>
            <label className="ceo-studio__field">
              <span>Timeout validation idée (s)</span>
              <input
                className="input input--sm"
                type="number"
                min={10}
                max={86400}
                step={10}
                value={ideaApprovalTimeoutS}
                onChange={(e) => setIdeaApprovalTimeoutS(e.target.value)}
              />
            </label>
            <div className="ceo-studio__types">
              {ALL_VENTURE_TYPES.map((vt) => (
                <label key={vt} className="ceo-studio__type-check">
                  <input
                    type="checkbox"
                    checked={allowedTypes.includes(vt)}
                    onChange={() => toggleAllowedType(vt)}
                  />
                  <span>{VENTURE_TYPE_LABELS[vt]}</span>
                </label>
              ))}
            </div>
            <button type="submit" className="btn btn--primary btn--sm" disabled={busy}>
              Enregistrer
            </button>
          </form>
        )}
      </div>

      <div className="goal-inspector__block" data-testid="ceo-ventures-list">
        <span className="goal-inspector__label">
          Ventures ({overview.ventures.length})
        </span>
        {overview.ventures.length === 0 ? (
          <p className="ceo-studio__empty">Aucune venture créée pour le moment.</p>
        ) : (
          <div className="ceo-sidepanel__ventures">
            {overview.ventures.map((v) => {
              const stMeta = VENTURE_STATUS_META[v.status] ?? { label: v.status, cls: "badge" };
              const typeLabel = VENTURE_TYPE_LABELS[v.venture_type] ?? v.venture_type;
              const isKilled = v.status === "killed";
              const isPaused = v.status === "paused";
              return (
                <article
                  key={v.id}
                  className="ceo-venture-card"
                  data-testid={`venture-card-${v.id}`}
                >
                  <div className="ceo-venture-card__head">
                    <div className="ceo-venture-card__title-wrap">
                      <span className="badge">{typeLabel}</span>
                      <strong className="ceo-venture-card__name" title={v.name}>
                        {v.name}
                      </strong>
                    </div>
                    <span className={stMeta.cls}>{stMeta.label}</span>
                  </div>
                  <div className="ceo-venture-card__metrics mono">
                    <span>
                      {v.visitors} vis. → {v.paid_orders} vte → {v.revenue_eur.toFixed(2)} €
                    </span>
                    <span>
                      API ${v.llm_cost_usd.toFixed(2)} / ${v.allocated_llm_budget_usd.toFixed(2)}
                    </span>
                  </div>
                  {v.kill_reason && <p className="ceo-venture-card__reason">{v.kill_reason}</p>}
                  <div className="ceo-venture-card__actions">
                    {v.goal_id && (
                      <button
                        type="button"
                        className="btn btn--sm"
                        onClick={() => onInspectGoal(v.goal_id!)}
                      >
                        Inspecter
                      </button>
                    )}
                    {!isKilled && (
                      <>
                        {isPaused ? (
                          <button
                            type="button"
                            className="btn btn--sm"
                            onClick={() => void onResumeVenture(v.id)}
                            disabled={busy}
                          >
                            Reprendre
                          </button>
                        ) : (
                          <button
                            type="button"
                            className="btn btn--sm"
                            onClick={() => void onPauseVenture(v.id)}
                            disabled={busy}
                          >
                            Pause
                          </button>
                        )}
                        <button
                          type="button"
                          className="btn btn--sm"
                          onClick={() => void onScaleVenture(v.id)}
                          disabled={busy}
                        >
                          Scaler
                        </button>
                        <ConfirmButton
                          onConfirm={() => void onKillVenture(v.id)}
                          label="Tuer"
                          confirmLabel="Confirmer"
                          className="btn btn--danger btn--sm"
                        />
                      </>
                    )}
                  </div>
                </article>
              );
            })}
          </div>
        )}
      </div>

      <div className="goal-inspector__block" data-testid="ceo-decisions-feed">
        <span className="goal-inspector__label">
          Décisions CEO ({overview.recent_decisions.length})
        </span>
        {overview.recent_decisions.length === 0 ? (
          <p className="ceo-studio__empty">Aucune décision enregistrée.</p>
        ) : (
          <ul className="ceo-decisions-list">
            {overview.recent_decisions.map((dec) => (
              <li key={dec.id} className="ceo-decision-item">
                <span className={DECISION_BADGE[dec.action] ?? "badge"}>
                  {dec.action.toUpperCase()}
                </span>
                <span className="ceo-decision-item__rationale" title={dec.rationale}>
                  {dec.rationale}
                </span>
                <span className="mono ceo-decision-item__time">
                  {formatShortTime(dec.created_at)}
                </span>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}

export interface VentureDetailSidePanelProps {
  venture: VentureRecord;
  linkedGoal?: GoalRecord | null;
  busy?: boolean;
  onPauseVenture: (ventureId: string) => Promise<void> | void;
  onResumeVenture: (ventureId: string) => Promise<void> | void;
  onKillVenture: (ventureId: string) => Promise<void> | void;
  onScaleVenture: (ventureId: string) => Promise<void> | void;
  onInspectGoal: (goalId: string) => void;
}

export function VentureDetailSidePanelSection({
  venture,
  linkedGoal,
  busy = false,
  onPauseVenture,
  onResumeVenture,
  onKillVenture,
  onScaleVenture,
  onInspectGoal,
}: VentureDetailSidePanelProps) {
  const isKilled = venture.status === "killed";
  const isPaused = venture.status === "paused";
  const rawDeployments = linkedGoal?.mission_config?.deployments ?? [];
  const deployments = Array.from(
    rawDeployments
      .reduce((acc, dep) => {
        const key = (dep.url || dep.project_name || "").trim().replace(/\/+$/, "").toLowerCase();
        acc.set(key, dep);
        return acc;
      }, new Map<string, (typeof rawDeployments)[number]>())
      .values()
  );
  const offers = linkedGoal?.mission_config?.offers ?? [];

  return (
    <div className="ceo-sidepanel" data-testid="venture-sidepanel-detail">
      <div className="goal-inspector__block">
        <span className="goal-inspector__label">Mini-funnel</span>
        <p className="mono ceo-venture-funnel" data-testid="venture-funnel-summary">
          {venture.visitors} visiteurs → {venture.paid_orders} ventes →{" "}
          {venture.revenue_eur.toFixed(2)} €
        </p>
      </div>

      {deployments.length > 0 && (
        <div className="goal-inspector__block" data-testid="venture-deployments-section">
          <span className="goal-inspector__label">Déploiements</span>
          <div className="cluster">
            {deployments.map((dep, idx) =>
              isSafeHttpUrl(dep.url) ? (
                <a
                  key={`${dep.url}-${idx}`}
                  href={dep.url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="goal-inspector__dep-chip"
                >
                  <Icon name="globe" size={12} />
                  <span>{dep.project_name}</span>
                  <span className={`badge ${dep.healthy ? "badge--ok" : "badge--danger"}`}>
                    {dep.healthy ? "OK" : `HTTP ${dep.status_code || "ERR"}`}
                  </span>
                </a>
              ) : (
                <span key={`${dep.project_name}-${idx}`} className="tag">
                  {dep.project_name}
                </span>
              )
            )}
          </div>
        </div>
      )}

      <div className="goal-inspector__block" data-testid="venture-offers-section">
        <span className="goal-inspector__label">Offres Polar / Stripe</span>
        {offers.length > 0 ? (
          <div className="cluster">
            {offers.map((offer, idx) =>
              isSafeHttpUrl(offer.checkout_url) ? (
                <a
                  key={`${offer.product_id}-${idx}`}
                  href={offer.checkout_url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="goal-inspector__dep-chip"
                >
                  <Icon name="zap" size={12} />
                  {offer.name || offer.provider} · {offer.price_eur.toFixed(2)} € ({offer.provider})
                </a>
              ) : (
                <span key={`${offer.product_id}-${idx}`} className="tag">
                  {offer.name || offer.provider} · {offer.price_eur.toFixed(2)} € ({offer.provider})
                </span>
              )
            )}
          </div>
        ) : (
          <div>
            <span className="badge badge--warn" data-testid="venture-no-offer-badge">
              Aucune offre créée
            </span>
          </div>
        )}
      </div>

      <div className="goal-inspector__block">
        <span className="goal-inspector__label">Actions Venture</span>
        <div className="ceo-sidepanel__actions">
          {venture.goal_id && (
            <button
              type="button"
              className="btn btn--primary btn--sm"
              onClick={() => onInspectGoal(venture.goal_id!)}
            >
              Inspecter les sous-agents
            </button>
          )}
          {!isKilled && (
            <>
              {isPaused ? (
                <button
                  type="button"
                  className="btn btn--sm"
                  onClick={() => void onResumeVenture(venture.id)}
                  disabled={busy}
                >
                  Reprendre
                </button>
              ) : (
                <button
                  type="button"
                  className="btn btn--sm"
                  onClick={() => void onPauseVenture(venture.id)}
                  disabled={busy}
                >
                  Pause
                </button>
              )}
              <button
                type="button"
                className="btn btn--sm"
                onClick={() => void onScaleVenture(venture.id)}
                disabled={busy}
              >
                Scaler
              </button>
              <ConfirmButton
                onConfirm={() => void onKillVenture(venture.id)}
                label="Tuer"
                confirmLabel="Confirmer"
                className="btn btn--danger btn--sm"
              />
            </>
          )}
        </div>
      </div>
    </div>
  );
}
