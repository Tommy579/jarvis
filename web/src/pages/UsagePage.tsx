import { useEffect, useMemo, useState } from "react";
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { Icon } from "../components/Icon";
import { QueryErrorBanner } from "../components/QueryErrorBanner";
import { formatModelLabel } from "../lib/modelLabels";
import {
  getUsageSummaryQueryOptions,
  prefetchPresetUsageSummaries,
  type UsagePeriod,
} from "../lib/usageQuery";
import { toast } from "../store/useToastStore";

type BreakdownTab = "daily" | "models";

const PERIOD_TABS: Array<{ id: UsagePeriod; label: string }> = [
  { id: "day", label: "Day" },
  { id: "week", label: "Week" },
  { id: "month", label: "Month" },
  { id: "total", label: "Total" },
  { id: "custom", label: "Custom" },
];

const PROVIDER_COLORS: Record<string, string> = {
  vertex: "#10b981",
  openrouter: "#e07a5f",
  ollama: "#3b82f6",
  anthropic: "#d97706",
  openai: "#6366f1",
};

const FALLBACK_PALETTE = ["#10b981", "#e07a5f", "#3b82f6", "#8b5cf6", "#ec4899", "#14b8a6"];

function getProviderColor(providerId: string, index: number): string {
  return PROVIDER_COLORS[providerId] ?? FALLBACK_PALETTE[index % FALLBACK_PALETTE.length];
}

function formatCompactTokens(n: number): string {
  if (!Number.isFinite(n) || n <= 0) return "0";
  if (n >= 1_000_000_000) return `${(n / 1_000_000_000).toFixed(1).replace(/\.0$/, "")}B`;
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1).replace(/\.0$/, "")}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1).replace(/\.0$/, "")}K`;
  return String(Math.round(n));
}

function formatShortDate(iso: string): string {
  if (!iso) return "";
  const parts = iso.split("-");
  if (parts.length !== 3) return iso;
  const d = new Date(Date.UTC(Number(parts[0]), Number(parts[1]) - 1, Number(parts[2])));
  return d.toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: "UTC" });
}

export function UsagePage() {
  const [period, setPeriod] = useState<UsagePeriod>("week");
  const [providerFilter, setProviderFilter] = useState<string>("all");
  const [customStart, setCustomStart] = useState<string>(() => {
    const d = new Date(Date.now() - 6 * 86_400_000);
    return d.toISOString().slice(0, 10);
  });
  const [customEnd, setCustomEnd] = useState<string>(() => new Date().toISOString().slice(0, 10));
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
    const summaryText = `JARVIS Utilisation (${data.start_date} → ${data.end_date}) : ${formatCompactTokens(data.total_tokens)} tokens ($${data.total_cost_usd.toFixed(2)})`;
    try {
      await navigator.clipboard.writeText(summaryText);
      toast.ok("Résumé copié dans le presse-papiers.");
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
                <span className="usage-mini-stat__lbl">7d</span>
              </div>
              <div className="usage-mini-stat">
                <span className="usage-mini-stat__val">
                  {isInitialLoading ? "—" : formatCompactTokens(data?.summary_cards.tokens_30d ?? 0)}
                </span>
                <span className="usage-mini-stat__lbl">30d</span>
              </div>
              <div className="usage-mini-stat">
                <span className="usage-mini-stat__val">
                  {isInitialLoading
                    ? "—"
                    : formatCompactTokens(data?.summary_cards.avg_daily_tokens ?? 0)}
                </span>
                <span className="usage-mini-stat__lbl">avg</span>
              </div>
              <div className="usage-mini-stat">
                <span className="usage-mini-stat__val">
                  {isInitialLoading
                    ? "—"
                    : formatCompactTokens(data?.summary_cards.total_calls ?? 0)}
                </span>
                <span className="usage-mini-stat__lbl">calls</span>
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
                    <span className="usage-top-model__pct mono">{m.pct.toFixed(1)}%</span>
                  </div>
                ))
              )}
            </div>

            <div className="usage-card__meta-foot">
              <span>
                Started <strong className="mono">{data?.summary_cards.started_at ?? "—"}</strong>
              </span>
              <span>
                Active days{" "}
                <strong className="mono">
                  {isInitialLoading ? "—" : `${data?.summary_cards.active_days ?? 0} DAY`}
                </strong>
              </span>
            </div>
          </section>

          <section className="usage-card">
            <div className="usage-card__head">
              <span className="usage-card__kicker">USAGE TREND</span>
              {isHourlyTrend && <span className="usage-card__sub">24h</span>}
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
                        ? `${bar.label} · ${formatCompactTokens(bar.total_tokens)} tokens ($${bar.cost_usd.toFixed(2)}) · ${bar.calls} appels`
                        : `${bar.label} · ${formatCompactTokens(bar.total_tokens)} tokens ($${bar.cost_usd.toFixed(2)})`
                    }
                  />
                ))
              )}
            </div>
            <div className="usage-card__meta-foot">
              {isHourlyTrend ? (
                <>
                  <span>00h</span>
                  <span>06h</span>
                  <span>12h</span>
                  <span>18h</span>
                  <span>23h</span>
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
              <span className="usage-card__kicker">ACTIVITY HEATMAP</span>
              <span className="usage-card__sub">16w</span>
            </div>
            <div className="usage-heatmap" aria-label="Carte thermique d'activité">
              {heatmapWeeks.map((week, wIdx) => (
                <div key={wIdx} className="usage-heatmap__col">
                  {week.map((cell) => (
                    <span
                      key={cell.date}
                      className="usage-heatmap__cell"
                      data-level={cell.level}
                      title={`${cell.date} : ${formatCompactTokens(cell.tokens)} tokens (${cell.calls} appels)`}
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

              <div className="usage-hero__actions">
                <button type="button" className="btn btn--sm" onClick={handleShare}>
                  <Icon name="send" size={13} /> Share
                </button>
                <button
                  type="button"
                  className="btn btn--sm"
                  aria-label="Rafraîchir"
                  onClick={() => void summaryQuery.refetch()}
                >
                  <Icon name="refresh" size={13} />
                </button>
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
              <div className="usage-hero__kicker">TOTAL TOKENS</div>
              <div className="usage-hero__total" data-testid="usage-total-tokens">
                {isInitialLoading ? "—" : formatCompactTokens(data?.total_tokens ?? 0)}
              </div>
              <div className="usage-hero__cost">
                {isInitialLoading ? "—" : `$${(data?.total_cost_usd ?? 0).toFixed(2)}`}
              </div>
              <div className="usage-hero__range">
                {data
                  ? `${formatShortDate(data.start_date)} — ${formatShortDate(data.end_date)}`
                  : "—"}
              </div>
            </div>

            <div className="usage-provider-bar" aria-label="Répartition par fournisseur">
              {(data?.providers ?? []).map((p, idx) => (
                <div
                  key={p.id}
                  className="usage-provider-bar__seg"
                  style={{
                    width: `${Math.max(2, p.pct)}%`,
                    backgroundColor: getProviderColor(p.id, idx),
                  }}
                  title={`${p.label} : ${p.pct.toFixed(2)}%`}
                />
              ))}
            </div>

            <div className="usage-provider-cards">
              <button
                type="button"
                className={`usage-provider-card ${providerFilter === "all" ? "is-active" : ""}`}
                onClick={() => setProviderFilter("all")}
              >
                <div className="usage-provider-card__head">
                  <span className="usage-provider-dot" style={{ backgroundColor: "#10b981" }} />
                  <span>All</span>
                </div>
                <div className="usage-provider-card__pct">100.00%</div>
                <div className="usage-provider-card__meta">
                  {isInitialLoading ? "—" : `${data?.all_providers_models_count ?? 0} models`}
                </div>
              </button>

              {(data?.providers ?? []).map((p, idx) => (
                <button
                  key={p.id}
                  type="button"
                  className={`usage-provider-card ${providerFilter === p.id ? "is-active" : ""}`}
                  onClick={() => setProviderFilter(providerFilter === p.id ? "all" : p.id)}
                >
                  <div className="usage-provider-card__head">
                    <span
                      className="usage-provider-dot"
                      style={{ backgroundColor: getProviderColor(p.id, idx) }}
                    />
                    <span>{p.label.toUpperCase()}</span>
                  </div>
                  <div className="usage-provider-card__pct">{p.pct.toFixed(2)}%</div>
                  <div className="usage-provider-card__meta">{p.models_count} models</div>
                </button>
              ))}
            </div>
          </section>

          <section className="usage-card">
            <div className="usage-breakdown-tabs">
              <button
                type="button"
                className={`usage-period-tab ${breakdownTab === "daily" ? "is-active" : ""}`}
                onClick={() => setBreakdownTab("daily")}
              >
                Daily Breakdown
              </button>
              <button
                type="button"
                className={`usage-period-tab ${breakdownTab === "models" ? "is-active" : ""}`}
                onClick={() => setBreakdownTab("models")}
              >
                Model Usage
              </button>
            </div>

            <div className="usage-table-wrap">
              {breakdownTab === "daily" ? (
                <table className="usage-table">
                  <thead>
                    <tr>
                      <th>Date</th>
                      <th>Total</th>
                      <th>Input</th>
                      <th>Output</th>
                      <th>Cached</th>
                      <th>Cost</th>
                      <th>Calls</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(data?.daily_breakdown ?? []).map((row) => (
                      <tr key={row.date}>
                        <td className="mono">{row.date}</td>
                        <td className="mono">
                          <strong>{formatCompactTokens(row.total_tokens)}</strong>
                        </td>
                        <td className="mono">{formatCompactTokens(row.input_tokens)}</td>
                        <td className="mono">{formatCompactTokens(row.output_tokens)}</td>
                        <td className="mono">{formatCompactTokens(row.cached_tokens)}</td>
                        <td className="mono">${row.cost_usd.toFixed(2)}</td>
                        <td className="mono">{row.calls}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              ) : (
                <table className="usage-table">
                  <thead>
                    <tr>
                      <th>Model</th>
                      <th>Provider</th>
                      <th>Total</th>
                      <th>Input</th>
                      <th>Output</th>
                      <th>Cached</th>
                      <th>Cost</th>
                      <th>Calls</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(data?.model_breakdown ?? []).map((row) => (
                      <tr key={`${row.provider}-${row.model}`}>
                        <td>
                          <strong>{formatModelLabel(row.model)}</strong>
                        </td>
                        <td className="mono">{row.provider_label}</td>
                        <td className="mono">
                          <strong>{formatCompactTokens(row.total_tokens)}</strong>
                        </td>
                        <td className="mono">{formatCompactTokens(row.input_tokens)}</td>
                        <td className="mono">{formatCompactTokens(row.output_tokens)}</td>
                        <td className="mono">{formatCompactTokens(row.cached_tokens)}</td>
                        <td className="mono">${row.cost_usd.toFixed(2)}</td>
                        <td className="mono">{row.calls}</td>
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
