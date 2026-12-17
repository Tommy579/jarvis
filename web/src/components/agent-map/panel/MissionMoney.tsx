import { isSafeHttpUrl } from "../../../lib/safeUrl";
import type { GoalRecord } from "../../../types/generated";

export interface MissionMoneyProps {
  goal: GoalRecord;
  spending: { frozen: boolean } | null;
  onToggleSpending: () => void;
}

export function hasMissionMoney(goal: GoalRecord | null): boolean {
  if (!goal?.mission_config) return false;
  return (
    goal.mission_config.kind === "earn" ||
    (goal.mission_config.offers?.length ?? 0) > 0 ||
    (goal.mission_config.deployments?.length ?? 0) > 0 ||
    Boolean(goal.mission_config.last_funnel_metrics)
  );
}

export function MissionMoney({ goal, spending, onToggleSpending }: MissionMoneyProps) {
  if (!hasMissionMoney(goal)) return null;

  const fm = goal.mission_config?.last_funnel_metrics as
    | {
        traffic?: { visitors?: number } | string;
        payments?: { paid_orders?: number; revenue_eur?: number } | string;
      }
    | null
    | undefined;
  const visitors =
    fm && typeof fm.traffic === "object" && fm.traffic !== null
      ? (fm.traffic.visitors ?? "—")
      : "—";
  const orders =
    fm && typeof fm.payments === "object" && fm.payments !== null
      ? (fm.payments.paid_orders ?? 0)
      : 0;
  const eur =
    fm && typeof fm.payments === "object" && fm.payments !== null
      ? Number(fm.payments.revenue_eur ?? goal.revenue_oracle?.last_observed_eur ?? 0)
      : Number(goal.revenue_oracle?.last_observed_eur ?? 0);

  const deployments = goal.mission_config?.deployments ?? [];
  const offers = goal.mission_config?.offers ?? [];

  return (
    <section className="agent-panel__section" data-testid="mission-monetization-card">
      <h4 className="agent-panel__label">Ventes et déploiements</h4>
      <p className="agent-panel__mono">
        {visitors} visiteurs → {orders} ventes → {eur.toFixed(2)} €
      </p>

      {deployments.length > 0 && (
        <ul className="agent-panel__list">
          {deployments.map((dep, idx) => (
            <li key={`${dep.project_name}-${idx}`} className="agent-panel__list-row">
              <span
                className={`badge ${dep.healthy ? "badge--ok" : "badge--danger"}`}
                title={`HTTP ${dep.status_code}`}
              >
                {dep.healthy ? "OK" : `HTTP ${dep.status_code || "ERR"}`}
              </span>
              {isSafeHttpUrl(dep.url) ? (
                <a
                  href={dep.url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="agent-panel__link mono"
                >
                  {dep.project_name}
                </a>
              ) : (
                <span className="mono">{dep.project_name}</span>
              )}
            </li>
          ))}
        </ul>
      )}

      {offers.length > 0 && (
        <ul className="agent-panel__list">
          {offers.map((offer, idx) => (
            <li key={`${offer.product_id}-${idx}`} className="agent-panel__list-row">
              <span className="badge badge--info">
                {offer.price_eur.toFixed(2)} € · {offer.provider}
              </span>
              {isSafeHttpUrl(offer.checkout_url) ? (
                <a
                  href={offer.checkout_url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="agent-panel__link"
                >
                  {offer.name || "Lien paiement"}
                </a>
              ) : (
                <span>{offer.name || "Lien paiement"}</span>
              )}
            </li>
          ))}
        </ul>
      )}

      <div className="agent-panel__money-foot">
        <span className="agent-panel__mono">
          Dépensé : {(goal.autonomy_scope?.spent_eur ?? 0).toFixed(2)} € /{" "}
          {(goal.autonomy_scope?.max_spend_eur ?? 0).toFixed(2)} €
        </span>
        {spending && (
          <button
            type="button"
            className={`btn btn--sm ${spending.frozen ? "" : "btn--danger"}`}
            onClick={onToggleSpending}
          >
            {spending.frozen ? "Dégeler dépenses" : "Geler dépenses"}
          </button>
        )}
      </div>
    </section>
  );
}
