import type { TikTokProject, TikTokRun } from "../../types/generated";

export function makeRun(overrides: Partial<TikTokRun> = {}): TikTokRun {
  return {
    id: "run1",
    project_id: "blocky-studio",
    status: "ready",
    trigger: "manual",
    session_id: "s",
    session_started: true,
    fresh_after: null,
    corrections: 0,
    defects: [],
    source_path: null,
    delivered_path: "/data/v.mp4",
    caption: "Légende #a",
    pinned_comment: "Et toi ?",
    error: null,
    forced: false,
    created_at: "2026-12-20T10:00:00+00:00",
    started_at: "2026-12-20T10:00:00+00:00",
    finished_at: "2026-12-20T11:00:00+00:00",
    ...overrides,
  };
}

export function makeProject(overrides: Partial<TikTokProject> = {}): TikTokProject {
  return {
    id: "blocky-studio",
    name: "Blocky Studio",
    schedule: {
      enabled: false,
      time: "18:00",
      days: [0, 1, 2, 3, 4, 5, 6],
      handled_until: null,
      pending_catchup: null,
    },
    active_run: null,
    recent_runs: [],
    ...overrides,
  };
}
