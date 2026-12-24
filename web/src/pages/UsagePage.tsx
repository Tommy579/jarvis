import { useEffect, useMemo, useState } from "react";
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { Icon } from "../components/Icon";
import { QueryErrorBanner } from "../components/QueryErrorBanner";
import { PageHeader } from "../components/ui";
import { formatModelLabel } from "../lib/modelLabels";
import {
  getUsageSummaryQueryOptions,
  prefetchPresetUsageSummaries,
  type UsagePeriod,
} from "../lib/usageQuery";
import { toast } from "../store/useToastStore";

type BreakdownTab = "daily" | "models";

const PERIOD_TABS: Array<{ id: UsagePeriod; label: string }> = [
  { id: "day", label: "Jour" },
  { id: "week", label: "Semaine" },
  { id: "month", label: "Mois" },
  { id: "total", label: "Total" },
  { id: "custom", label: "Période" },
];

const PROVIDER_COLORS: Record<string, string> = {
  vertex: "var(--series-1)",
  openrouter: "var(--series-2)",
  ollama: "var(--series-3)",
  anthropic: "var(--series-4)",
  openai: "var(--series-5)",
};

const FALLBACK_PALETTE = [1, 2, 3, 4, 5].map((n) => `var(--series-${n})`);

function getProviderColor(providerId: string, index: number): string {
  return PROVIDER_COLORS[providerId] ?? FALLBACK_PALETTE[index % FALLBACK_PALETTE.length];
}

const compactNumber = new Intl.NumberFormat("fr-FR", {
  notation: "compact",
  maximumFractionDigits: 1,
});

function formatCompactTokens(n: number): string {
  if (!Number.isFinite(n) || n <= 0) return "0";
  return compactNumber.format(n);
}

function formatPercent(pct: number): string {
  return `${pct.toLocaleString("fr-FR", { maximumFractionDigits: 1 })} %`;
}

/** Date du jour en UTC : le serveur agrège les appels par jour UTC. */
function utcDay(offsetDays = 0): string {
  return new Date(Date.now() - offsetDays * 86_400_000).toISOString().slice(0, 10);
}

function formatShortDate(iso: string): string {
  if (!iso) return "";
  const parts = iso.split("-");
  if (parts.length !== 3) return iso;
  const d = new Date(Date.UTC(Number(parts[0]), Number(parts[1]) - 1, Number(parts[2])));
  return d.toLocaleDateString("fr-FR", { month: "short", day: "numeric", timeZone: "UTC" });
}

function modelsLabel(count: number): string {
  return `${count} modèle${count > 1 ? "s" : ""}`;
}

export function UsagePage() {
  const [period, setPeriod] = useState<UsagePeriod>("week");
  const [providerFilter, setProviderFilter] = useState<string>("all");
  const [customStart, setCustomStart] = useState<string>(() => utcDay(6));
  const [customEnd, setCustomEnd] = useState<string>(() => utcDay());
  const [breakdownTab, setBreakdownTab] = useState<BreakdownTab>("daily");
  const queryClient = useQueryClient();

  const summaryQuery = useQuery({
    ...getUsageSummaryQueryOptions({
      period,
      customStart,
      customEnd,
      provider: providerFilter,
    }),
    placeholderData: keepPreviousData,
  });

  // Précharge toutes les périodes prédéfinies (day, week, month, total) pour éviter
  // un flash à 0 lors du premier changement d'onglet.
  useEffect(() => {
    prefetchPresetUsageSummaries(queryClient, {
      provider: providerFilter,
      excludePeriod: period,
    });
  }, [queryClient, providerFilter, period]);

  const data = summaryQuery.data;
  const isInitialLoading = summaryQuery.isPending && !data;

  const isHourlyTrend = Boolean(
    data?.hourly_breakdown &&
      data.hourly_breakdown.length > 0 &&
      (period === "day" || data.start_date === data.end_date)
  );

  const trendBars = useMemo(() => {
    if (isHourlyTrend) {
      const hourly = data?.hourly_breakdown ?? [];
      const maxTok = Math.max(1, ...hourly.map((h) => h.total_tokens));
      return hourly.map((h) => {
        const isEmpty = h.total_tokens <= 0;
        return {
          key: h.label,
          label: h.label,
          total_tokens: h.total_tokens,
          cost_usd: h.cost_usd,
          calls: h.calls,
          isEmpty,
          heightPct: isEmpty ? 0 : Math.max(6, Math.round((h.total_tokens / maxTok) * 100)),
        };
      });
    }
    const daily = data?.daily_breakdown ?? [];
    const asc = [...daily].reverse().slice(-14);
    const maxTok = Math.max(1, ...asc.map((d) => d.total_tokens));
    return asc.map((d) => {
      const isEmpty = d.total_tokens <= 0;
      return {
        key: d.date,
        label: d.date,
        total_tokens: d.total_tokens,
        cost_usd: d.cost_usd,
        calls: d.calls,
        isEmpty,
        heightPct: Math.max(4, Math.round((d.total_tokens / maxTok) * 100)),
      };
    });
  }, [data?.daily_breakdown, data?.hourly_breakdown, isHourlyTrend]);

  const heatmapWeeks = useMemo(() => {
    const cells = data?.heatmap ?? [];
    const weeks: typeof cells[] = [];
    for (let i = 0; i < cells.length; i += 7) {
      weeks.push(cells.slice(i, i + 7));
    }
    return weeks;
  }, [data?.heatmap]);

  const handleShare = async () => {
    if (!data) return;
    const summaryText = `Utilisation de Jarvis du ${formatShortDate(data.start_date)} au ${formatShortDate(data.end_date)} : ${formatCompactTokens(data.total_tokens)} jetons ($${data.total_cost_usd.toFixed(2)})`;
    try {
      await navigator.clipboard.writeText(summaryText);
      toast.ok("Résumé copié.");
    } catch {
      toast.info(summaryText);
    }
  };

  return (
    <div
      className="page usage-tracker"
      data-testid="usage-page"
      aria-busy={isInitialLoading || undefined}
    >
      <PageHeader
        title="Utilisation"
        description="Jetons consommés et coût par fournisseur et par modèle."
        actions={
          <>
            <button type="button" className="btn" onClick={handleShare} disabled={!data}>
              <Icon name="copy" size={16} />
              Copier le résumé
            </button>
            <button
              type="button"
              className="btn"
              onClick={() => void summaryQuery.refetch()}
              disabled={summaryQuery.isFetching}
            >
              <Icon name="refresh" size={16} />
              Actualiser
            </button>
          </>
        }
      />

      <QueryErrorBanner
        query={summaryQuery}
        fallback="Impossible de charger les statistiques d'utilisation."
      />

      <div className="usage-tracker__grid">
        {/* Colonne gauche */}
        <aside className="usage-tracker__left">
          <section className="usage-card">
            <div className="usage-mini-grid">
              <div className="usage-mini-stat">
                <span className="usage-mini-stat__val">
                  {isInitialLoading ? "—" : formatCompactTokens(data?.summary_cards.tokens_7d ?? 0)}
                </span>
                <span className="usage-mini-stat__lbl">7 jours</span>
              </div>
              <div className="usage-mini-stat">
                <span className="usage-mini-stat__val">
                  {isInitialLoading ? "—" : formatCompactTokens(data?.summary_cards.tokens_30d ?? 0)}
                </span>
                <span className="usage-mini-stat__lbl">30 jours</span>
              </div>
              <div className="usage-mini-stat">
                <span className="usage-mini-stat__val">
                  {isInitialLoading
                    ? "—"
                    : formatCompactTokens(data?.summary_cards.avg_daily_tokens ?? 0)}
                </span>
                <span className="usage-mini-stat__lbl">Moyenne par jour</span>
              </div>
              <div className="usage-mini-stat">
                <span className="usage-mini-stat__val">
                  {isInitialLoading
                    ? "—"
                    : formatCompactTokens(data?.summary_cards.total_calls ?? 0)}
                </span>
                <span className="usage-mini-stat__lbl">Appels</span>
              </div>
            </div>

            <div className="usage-top-models">
              {isInitialLoading ? (
                <p className="usage-empty">Chargement…</p>
              ) : (data?.top_models ?? []).length === 0 ? (
                <p className="usage-empty">Aucun appel enregistré sur cette période.</p>
              ) : (
                (data?.top_models ?? []).map((m, idx) => (
                  <div key={`${m.provider}-${m.model}`} className="usage-top-model">
                    <span className="usage-top-model__rank">{idx + 1}</span>
                    <span className="usage-top-model__name" title={m.model}>
                      {formatModelLabel(m.model)}
                    </span>
                    <span className="usage-top-model__pct">{formatPercent(m.pct)}</span>
                  </div>
                ))
              )}
            </div>

            <div className="usage-card__meta-foot">
              <span>
                Depuis le{" "}
                <strong>{formatShortDate(data?.summary_cards.started_at ?? "") || "—"}</strong>
              </span>
              <span>
                Jours actifs{" "}
                <strong>
                  {isInitialLoading ? "—" : data?.summary_cards.active_days ?? 0}
                </strong>
              </span>
            </div>
          </section>

          <section className="usage-card">
            <div className="usage-card__head">
              <h2 className="usage-card__title">Tendance</h2>
              {isHourlyTrend && <span className="usage-card__sub">24 h, heure UTC</span>}
            </div>
            <div
              className={`usage-trend-bars${isHourlyTrend ? " usage-trend-bars--hourly" : ""}`}
              data-testid="usage-trend-bars"
              role="img"
              aria-label={isHourlyTrend ? "Tendance d'utilisation par heure" : "Tendance d'utilisation"}
            >
              {isInitialLoading ? (
                <p className="usage-empty">Chargement…</p>
              ) : trendBars.length === 0 ? (
                <p className="usage-empty">Pas de données</p>
              ) : (
                trendBars.map((bar) => (
                  <div
                    key={bar.key}
                    className="usage-trend-bar"
                    data-empty={bar.isEmpty ? "true" : undefined}
                    style={bar.isEmpty ? undefined : { height: `${bar.heightPct}%` }}
                    title={
                      isHourlyTrend
                        ? `${bar.label} · ${formatCompactTokens(bar.total_tokens)} jetons ($${bar.cost_usd.toFixed(2)}) · ${bar.calls} appels`
                        : `${bar.label} · ${formatCompactTokens(bar.total_tokens)} jetons ($${bar.cost_usd.toFixed(2)})`
                    }
                  />
                ))
              )}
            </div>
            <div className="usage-card__meta-foot">
              {isHourlyTrend ? (
                <>
                  <span>0 h</span>
                  <span>6 h</span>
                  <span>12 h</span>
                  <span>18 h</span>
                  <span>23 h</span>
                </>
              ) : (
                <>
                  <span>{formatShortDate(data?.start_date ?? "")}</span>
                  <span>{formatShortDate(data?.end_date ?? "")}</span>
                </>
              )}
            </div>
          </section>

          <section className="usage-card">
            <div className="usage-card__head">
              <h2 className="usage-card__title">Activité</h2>
              <span className="usage-card__sub">16 semaines</span>
            </div>
            <div className="usage-heatmap" role="img" aria-label="Carte thermique d'activité">
              {heatmapWeeks.map((week, wIdx) => (
                <div key={wIdx} className="usage-heatmap__col">
                  {week.map((cell) => (
                    <span
                      key={cell.date}
                      className="usage-heatmap__cell"
                      data-level={cell.level}
                      title={`${cell.date} : ${formatCompactTokens(cell.tokens)} jetons (${cell.calls} appels)`}
                    />
                  ))}
                </div>
              ))}
            </div>
          </section>
        </aside>

        {/* Colonne droite */}
        <div className="usage-tracker__main">
          <section className="usage-card usage-hero">
            <div className="usage-hero__toolbar">
              <div className="usage-period-tabs" role="tablist" aria-label="Période d'utilisation">
                {PERIOD_TABS.map((tab) => (
                  <button
                    key={tab.id}
                    type="button"
                    role="tab"
                    aria-selected={period === tab.id}
                    className={`usage-period-tab ${period === tab.id ? "is-active" : ""}`}
                    onClick={() => setPeriod(tab.id)}
                  >
                    {tab.label}
                  </button>
                ))}
              </div>
            </div>

            {period === "custom" && (
              <div className="usage-custom-dates">
                <label className="usage-date-field">
                  <span>Du</span>
                  <input
                    type="date"
                    className="input"
                    value={customStart}
                    onChange={(e) => setCustomStart(e.target.value)}
                  />
                </label>
                <label className="usage-date-field">
                  <span>Au</span>
                  <input
                    type="date"
                    className="input"
                    value={customEnd}
                    onChange={(e) => setCustomEnd(e.target.value)}
                  />
                </label>
              </div>
            )}

            <div className="usage-hero__center">
              <div className="usage-hero__label">Jetons consommés</div>
              <div className="usage-hero__total" data-testid="usage-total-tokens">
                {isInitialLoading ? "—" : formatCompactTokens(data?.total_tokens ?? 0)}
              </div>
              <div className="usage-hero__cost">
                {isInitialLoading ? "—" : `$${(data?.total_cost_usd ?? 0).toFixed(2)}`}
              </div>
              <div className="usage-hero__range">
                {data
                  ? `Du ${formatShortDate(data.start_date)} au ${formatShortDate(data.end_date)}`
                  : "—"}
              </div>
            </div>

            <div className="usage-provider-bar" role="img" aria-label="Répartition par fournisseur">
              {(data?.providers ?? []).map((p, idx) => (
                <div
                  key={p.id}
                  className="usage-provider-bar__seg"
                  style={{
                    width: `${Math.max(2, p.pct)}%`,
                    backgroundColor: getProviderColor(p.id, idx),
                  }}
                  title={`${p.label} : ${formatPercent(p.pct)}`}
                />
              ))}
            </div>

            <div className="usage-provider-cards">
              <button
                type="button"
                aria-pressed={providerFilter === "all"}
                className={`usage-provider-card ${providerFilter === "all" ? "is-active" : ""}`}
                onClick={() => setProviderFilter("all")}
              >
                <div className="usage-provider-card__head">
                  <span>Tous</span>
                </div>
                <div className="usage-provider-card__pct">100 %</div>
                <div className="usage-provider-card__meta">
                  {isInitialLoading ? "—" : modelsLabel(data?.all_providers_models_count ?? 0)}
                </div>
              </button>

              {(data?.providers ?? []).map((p, idx) => (
                <button
                  key={p.id}
                  type="button"
                  aria-pressed={providerFilter === p.id}
                  className={`usage-provider-card ${providerFilter === p.id ? "is-active" : ""}`}
                  onClick={() => setProviderFilter(providerFilter === p.id ? "all" : p.id)}
                >
                  <div className="usage-provider-card__head">
                    <span
                      className="usage-provider-dot"
                      style={{ backgroundColor: getProviderColor(p.id, idx) }}
                    />
                    <span>{p.label}</span>
                  </div>
                  <div className="usage-provider-card__pct">{formatPercent(p.pct)}</div>
                  <div className="usage-provider-card__meta">{modelsLabel(p.models_count)}</div>
                </button>
              ))}
            </div>
          </section>

          <section className="usage-card">
            <div className="usage-breakdown-tabs">
              <button
                type="button"
                aria-pressed={breakdownTab === "daily"}
                className={`usage-period-tab ${breakdownTab === "daily" ? "is-active" : ""}`}
                onClick={() => setBreakdownTab("daily")}
              >
                Par jour
              </button>
              <button
                type="button"
                aria-pressed={breakdownTab === "models"}
                className={`usage-period-tab ${breakdownTab === "models" ? "is-active" : ""}`}
                onClick={() => setBreakdownTab("models")}
              >
                Par modèle
              </button>
            </div>

            <div className="usage-table-wrap">
              {(breakdownTab === "daily" ? data?.daily_breakdown : data?.model_breakdown)
                ?.length ? null : (
                <p className="usage-empty">
                  {isInitialLoading ? "Chargement…" : "Aucun appel sur cette période."}
                </p>
              )}
              {breakdownTab === "daily" ? (
                <table className="usage-table">
                  <thead>
                    <tr>
                      <th>Date</th>
                      <th>Total</th>
                      <th>Entrée</th>
                      <th>Sortie</th>
                      <th>Cache</th>
                      <th>Coût</th>
                      <th>Appels</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(data?.daily_breakdown ?? []).map((row) => (
                      <tr key={row.date}>
                        <td>{formatShortDate(row.date)}</td>
                        <td>
                          <strong>{formatCompactTokens(row.total_tokens)}</strong>
                        </td>
                        <td>{formatCompactTokens(row.input_tokens)}</td>
                        <td>{formatCompactTokens(row.output_tokens)}</td>
                        <td>{formatCompactTokens(row.cached_tokens)}</td>
                        <td>${row.cost_usd.toFixed(2)}</td>
                        <td>{row.calls}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              ) : (
                <table className="usage-table">
                  <thead>
                    <tr>
                      <th>Modèle</th>
                      <th className="usage-table__text">Fournisseur</th>
                      <th>Total</th>
                      <th>Entrée</th>
                      <th>Sortie</th>
                      <th>Cache</th>
                      <th>Coût</th>
                      <th>Appels</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(data?.model_breakdown ?? []).map((row) => (
                      <tr key={`${row.provider}-${row.model}`}>
                        <td>
                          <strong>{formatModelLabel(row.model)}</strong>
                        </td>
                        <td className="usage-table__text">{row.provider_label}</td>
                        <td>
                          <strong>{formatCompactTokens(row.total_tokens)}</strong>
                        </td>
                        <td>{formatCompactTokens(row.input_tokens)}</td>
                        <td>{formatCompactTokens(row.output_tokens)}</td>
                        <td>{formatCompactTokens(row.cached_tokens)}</td>
                        <td>${row.cost_usd.toFixed(2)}</td>
                        <td>{row.calls}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          </section>
        </div>
      </div>
    </div>
  );
}
