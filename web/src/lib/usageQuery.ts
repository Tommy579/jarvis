import type { QueryClient } from "@tanstack/react-query";
import { apiClient } from "../api/client";

export type UsagePeriod = "day" | "week" | "month" | "total" | "custom";

export const PRESET_USAGE_PERIODS: readonly UsagePeriod[] = ["day", "week", "month", "total"];

export const USAGE_SUMMARY_STALE_TIME = 15_000;

export function getUsageSummaryQueryOptions(params: {
  period: UsagePeriod;
  customStart?: string;
  customEnd?: string;
  provider?: string;
}) {
  const { period, customStart = "", customEnd = "", provider = "all" } = params;
  const startDate = period === "custom" ? customStart : undefined;
  const endDate = period === "custom" ? customEnd : undefined;

  return {
    queryKey: ["usage-summary", period, startDate ?? "", endDate ?? "", provider] as const,
    queryFn: () =>
      apiClient.getUsageSummary({
        period,
        startDate,
        endDate,
        provider,
      }),
    staleTime: USAGE_SUMMARY_STALE_TIME,
  };
}

export function prefetchPresetUsageSummaries(
  queryClient: QueryClient,
  options?: { provider?: string; excludePeriod?: UsagePeriod }
): void {
  const provider = options?.provider ?? "all";
  for (const period of PRESET_USAGE_PERIODS) {
    if (period === options?.excludePeriod) continue;
    void queryClient.prefetchQuery(getUsageSummaryQueryOptions({ period, provider }));
  }
}
