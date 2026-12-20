import { getAuthToken } from "../lib/authToken";
import type { ThinkingMode } from "../store/useJarvisStore";
import type {
  TikTokAccountStatus,
  TikTokPublishRequest,
  TikTokPublishResponse,
  TikTokPublishStatus,
  TikTokReadyVideo,
  AlertRecord,
  ApprovalItem,
  AttentionRules,
  AutonomousTaskRecord,
  AutonomyPolicyConfig,
  AutonomyPolicyUpdate,
  BackupConfig,
  BlacklistConfig,
  ChatMessage,
  DailyUsageItem,
  EvalSuiteResult,
  FactCreate,
  FactRecord,
  FactUpdate,
  GoalCreate,
  GoalRecord,
  GoalSteerRequest,
  IntegrationInfo,
  MCPServerStatus,
  MemoryArchiveImportJobStatus,
  MemoryArchiveImportRequest,
  MemoryArchiveImportResult,
  MemoryEntityCard,
  MemoryExport,
  MemoryGraph,
  OnboardingStatus,
  PersonRecord,
  RoleModelConfig,
  SandboxStatusResponse,
  SpendingLedgerResponse,
  SpendingPolicyConfig,
  SpendingPolicyUpdate,
  SystemAutostartConfig,
  TtsSettings,
  UpdateStatus,
  VaultSecretCreate,
  VaultSecretMetadata,
  VentureRecord,
  VentureStudioConfigUpdate,
  VentureStudioOverview,
  VersionInfo,
  VirtualCardCreate,
  VirtualCardStatus,
  VisualArtifactPayload,
  VoiceProfilesConfig,
  VoiceVerifyResult,
  WikiPage,
} from "../types/generated";

const API_BASE = (import.meta.env.VITE_API_BASE as string | undefined) ?? "";

/** Erreur HTTP typée : permet a l'interface de distinguer un 401 (jeton) d'une autre panne. */
export class HttpError extends Error {
  readonly status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "HttpError";
    this.status = status;
  }
}

export interface PersonaSettings {
  enabled: boolean;
  samples_count: number;
}

export interface DoctorCheck {
  name: string;
  status: "ok" | "warn" | "fail";
  detail: string;
}

export interface UsageProviderSummary {
  id: string;
  label: string;
  tokens: number;
  pct: number;
  models_count: number;
  cost_usd: number;
  calls: number;
}

export interface UsageDailyBreakdownItem {
  date: string;
  total_tokens: number;
  input_tokens: number;
  output_tokens: number;
  cached_tokens: number;
  cost_usd: number;
  calls: number;
}

export interface UsageModelBreakdownItem {
  model: string;
  provider: string;
  provider_label: string;
  total_tokens: number;
  input_tokens: number;
  output_tokens: number;
  cached_tokens: number;
  cost_usd: number;
  calls: number;
  pct: number;
}

export interface UsageHeatmapCell {
  date: string;
  tokens: number;
  calls: number;
  level: 0 | 1 | 2 | 3 | 4;
}

export interface UsageHourlyBreakdownItem {
  hour: number;
  label: string;
  total_tokens: number;
  input_tokens: number;
  output_tokens: number;
  cached_tokens: number;
  cost_usd: number;
  calls: number;
}

export interface UsageSummaryResponse {
  period: "day" | "week" | "month" | "total" | "custom";
  start_date: string;
  end_date: string;
  active_provider: string;
  summary_cards: {
    tokens_7d: number;
    tokens_30d: number;
    avg_daily_tokens: number;
    total_calls: number;
    started_at: string;
    active_days: number;
  };
  total_tokens: number;
  input_tokens: number;
  output_tokens: number;
  cached_tokens: number;
  total_cost_usd: number;
  total_calls: number;
  all_providers_models_count: number;
  providers: UsageProviderSummary[];
  top_models: UsageModelBreakdownItem[];
  daily_breakdown: UsageDailyBreakdownItem[];
  hourly_breakdown?: UsageHourlyBreakdownItem[];
  model_breakdown: UsageModelBreakdownItem[];
  heatmap: UsageHeatmapCell[];
}

export interface DoctorReport {
  status: "ok" | "warn" | "fail";
  report: string;
  checks: DoctorCheck[];
}

export interface SubagentCatalogModel {
  id: string;
  provider: string;
  tier: string;
  enabled: boolean;
  priority: number;
  available: boolean;
  supports_vision: boolean;
  strengths: string;
  best_for: string[];
  domain_scores: Record<string, number>;
  in_cost_per_m: number;
  out_cost_per_m: number;
}

export interface SubagentModelsResponse {
  models: SubagentCatalogModel[];
}

/** Réponse brute de TikTok creator_info (champs utilisés par la carte de publication). */
export interface TikTokCreatorInfo {
  creator_nickname?: string;
  creator_username?: string;
  privacy_level_options?: TikTokPublishRequest["privacy_level"][];
  comment_disabled?: boolean;
  duet_disabled?: boolean;
  stitch_disabled?: boolean;
  max_video_post_duration_sec?: number;
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  if (!path.startsWith("/") || path.startsWith("//")) {
    throw new Error("Chemin API invalide.");
  }
  const token = getAuthToken();
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(init?.headers as Record<string, string> | undefined),
  };
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }
  const resp = await fetch(`${API_BASE}${path}`, { ...init, headers });
  if (!resp.ok) {
    const errBody = await resp.text();
    let message = errBody || `Erreur HTTP ${resp.status}`;
    try {
      const parsed = JSON.parse(errBody) as { detail?: string };
      if (parsed && typeof parsed.detail === "string" && parsed.detail) {
        message = parsed.detail;
      }
    } catch {
      // Garde errBody tel quel si ce n'est pas du JSON.
    }
    throw new HttpError(message, resp.status);
  }
  return (await resp.json()) as T;
}

export interface ActivitySnapshot {
  working: boolean;
  goals: number;
  tasks: number;
  label: string;
}

export interface ContextSection {
  id: string;
  label: string;
  tokens: number;
  chars: number;
  items: number;
}

export interface ContextBreakdown {
  model: string;
  thinking_mode: string;
  context_window: number;
  total_tokens: number;
  usage_pct: number;
  history_count: number;
  history_budget: number;
  last_prompt_tokens: number;
  sections: ContextSection[];
}

export interface CompactContextResult {
  ok: boolean;
  messages_before: number;
  messages_after: number;
  tokens_before: number;
  tokens_after: number;
  tokens_saved: number;
  summary: string;
}

export interface ModelProviderStatus {
  id: string;
  label: string;
  configured: boolean;
  exhausted: boolean;
  available: boolean;
  credits_remaining_usd: number | null;
  models_count: number;
  detail: string;
}

export interface ModelProvidersResponse {
  refreshed_at?: string;
  cleared_exhausted?: string[];
  providers: ModelProviderStatus[];
}

export interface ManualApiKeyItem {
  provider: string;
  label: string;
  env_var: string;
  configured: boolean;
  masked_key: string | null;
}

export interface ManualApiKeysResponse {
  keys: ManualApiKeyItem[];
}

export interface SkillInfo {
  name: string;
  description: string;
  path: string;
}

export interface SkillsResponse {
  skills_dir: string;
  count: number;
  skills: SkillInfo[];
}

export const apiClient = {
  getHealth: () => requestJson<{ status: string; service: string; version?: string }>("/api/health"),
  getActivity: () => requestJson<ActivitySnapshot>("/api/activity"),
  getVersion: () => requestJson<VersionInfo>("/api/version"),
  checkUpdates: () => requestJson<UpdateStatus>("/api/updates/check"),
  getBackups: () => requestJson<BackupConfig>("/api/backups"),
  createBackup: () => requestJson<BackupConfig>("/api/backups", { method: "POST" }),
  getDoctor: () => requestJson<DoctorReport>("/api/doctor"),
  resolveWorkspace: (path: string) =>
    requestJson<{ found: boolean; path: string | null; display: string | null }>(
      "/api/workspace/resolve",
      {
        method: "POST",
        body: JSON.stringify({ path }),
      }
    ),
  getMessages: () => requestJson<ChatMessage[]>("/api/messages"),
  clearMessages: () =>
    requestJson<{ cleared: number; context_cleared?: number }>("/api/messages/clear", {
      method: "POST",
    }),
  getContextBreakdown: () => requestJson<ContextBreakdown>("/api/context"),
  compactContext: () =>
    requestJson<CompactContextResult>("/api/messages/compact", {
      method: "POST",
    }),
  getActiveVisualArtifact: () =>
    requestJson<{ artifact: VisualArtifactPayload | null }>("/api/visual-artifact"),
  closeVisualArtifact: (opts?: { keepalive?: boolean }) =>
    requestJson<{ closed: boolean }>("/api/visual-artifact", {
      method: "DELETE",
      ...(opts?.keepalive ? { keepalive: true } : {}),
    }),
  openVisualArtifactWindow: () =>
    requestJson<{ opened: boolean }>("/api/visual-artifact/window/open", {
      method: "POST",
    }),
  sendMessage: (text: string) =>
    requestJson<ChatMessage>("/api/messages/send", {
      method: "POST",
      body: JSON.stringify({ text }),
    }),
  transcribeVoice: (audio_base64: string, mime_type = "audio/wav") =>
    requestJson<{ text: string }>("/api/voice/transcribe", {
      method: "POST",
      body: JSON.stringify({ audio_base64, mime_type }),
    }),
  wakeCheckVoice: (audio_base64: string, mime_type = "audio/wav", wake_threshold?: number) =>
    requestJson<{ text: string }>("/api/voice/wake-check", {
      method: "POST",
      body: JSON.stringify({
        audio_base64,
        mime_type,
        ...(wake_threshold !== undefined ? { wake_threshold } : {}),
      }),
    }),
  speakVoice: (text: string, signal?: AbortSignal) =>
    requestJson<{ audio_base64: string; sample_rate: number }>("/api/voice/speak", {
      method: "POST",
      body: JSON.stringify({ text }),
      ...(signal ? { signal } : {}),
    }),
  setAudioDucking: (active: boolean, ratio = 0.22, opts?: { keepalive?: boolean }) =>
    requestJson<{ active: boolean }>("/api/voice/ducking", {
      method: "POST",
      body: JSON.stringify({ active, ratio }),
      ...(opts?.keepalive ? { keepalive: true } : {}),
    }),
  fetchCameraFrameBlob: async (signal?: AbortSignal): Promise<Blob> => {
    const token = getAuthToken();
    const headers: Record<string, string> = {};
    if (token) {
      headers.Authorization = `Bearer ${token}`;
    }
    const resp = await fetch(`${API_BASE}/api/sensors/camera/frame?t=${Date.now()}`, {
      headers,
      cache: "no-store",
      ...(signal ? { signal } : {}),
    });
    if (!resp.ok) {
      throw new HttpError(`Erreur camera HTTP ${resp.status}`, resp.status);
    }
    return await resp.blob();
  },
  openCameraStream: async (signal?: AbortSignal): Promise<Response> => {
    const token = getAuthToken();
    const headers: Record<string, string> = {};
    if (token) {
      headers.Authorization = `Bearer ${token}`;
    }
    const resp = await fetch(`${API_BASE}/api/sensors/camera/stream`, {
      headers,
      cache: "no-store",
      ...(signal ? { signal } : {}),
    });
    if (!resp.ok) {
      throw new HttpError(`Erreur flux camera HTTP ${resp.status}`, resp.status);
    }
    return resp;
  },
  getVoiceProfiles: () => requestJson<VoiceProfilesConfig>("/api/voice/profiles"),
  getTtsSettings: () => requestJson<TtsSettings>("/api/voice/settings"),
  updateTtsSettings: (payload: { speed?: number }) =>
    requestJson<TtsSettings>("/api/voice/settings", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  getPersonaSettings: () => requestJson<PersonaSettings>("/api/persona/settings"),
  updatePersonaSettings: (payload: { enabled: boolean }) =>
    requestJson<PersonaSettings>("/api/persona/settings", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  updateVoiceProfileSettings: (payload: { enabled?: boolean; threshold?: number }) =>
    requestJson<VoiceProfilesConfig>("/api/voice/profiles/settings", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  enrollVoiceProfile: (payload: {
    name: string;
    role: string;
    audio_base64: string;
    mime_type?: string;
  }) =>
    requestJson<VoiceProfilesConfig>("/api/voice/profiles", {
      method: "POST",
      body: JSON.stringify({ mime_type: "audio/wav", ...payload }),
    }),
  addVoiceProfileSample: (profileId: string, audio_base64: string, mime_type = "audio/wav") =>
    requestJson<VoiceProfilesConfig>(`/api/voice/profiles/${profileId}/samples`, {
      method: "POST",
      body: JSON.stringify({ audio_base64, mime_type }),
    }),
  deleteVoiceProfile: (profileId: string) =>
    requestJson<VoiceProfilesConfig>(`/api/voice/profiles/${profileId}`, {
      method: "DELETE",
    }),
  verifyVoiceSample: (audio_base64: string, mime_type = "audio/wav") =>
    requestJson<VoiceVerifyResult>("/api/voice/profiles/verify", {
      method: "POST",
      body: JSON.stringify({ audio_base64, mime_type }),
    }),
  getFacts: (params?: { q?: string; category?: string; sensitivity?: string }) => {
    const sp = new URLSearchParams();
    if (params?.q) sp.set("q", params.q);
    if (params?.category) sp.set("category", params.category);
    if (params?.sensitivity) sp.set("sensitivity", params.sensitivity);
    const qs = sp.toString();
    return requestJson<FactRecord[]>(`/api/facts${qs ? `?${qs}` : ""}`);
  },
  getWeeklyReviewFacts: () => requestJson<FactRecord[]>("/api/facts/review"),
  createFact: (body: FactCreate) =>
    requestJson<FactRecord>("/api/facts", { method: "POST", body: JSON.stringify(body) }),
  updateFact: (id: string, body: Partial<FactUpdate>) =>
    requestJson<FactRecord>(`/api/facts/${id}`, { method: "PATCH", body: JSON.stringify(body) }),
  deleteFact: (id: string) =>
    requestJson<{ deleted: boolean }>(`/api/facts/${id}`, { method: "DELETE" }),
  listWiki: () => requestJson<WikiPage[]>("/api/wiki"),
  putWiki: (slug: string, content: string) =>
    requestJson<WikiPage>(`/api/wiki/${slug}`, { method: "PUT", body: JSON.stringify({ content }) }),
  getPeople: () => requestJson<PersonRecord[]>("/api/people"),
  createPerson: (payload: {
    name: string;
    relation: string;
    birthday?: string | null;
    contact_ref?: string | null;
    notes?: string;
  }) =>
    requestJson<PersonRecord>("/api/people", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  deletePerson: (id: string) =>
    requestJson<{ deleted: boolean; id: string }>(`/api/people/${id}`, { method: "DELETE" }),
  exportMemory: () => requestJson<MemoryExport>("/api/memory/export"),
  getMemoryGraph: () => requestJson<MemoryGraph>("/api/memory/graph"),
  importMemoryArchive: (payload: MemoryArchiveImportRequest) =>
    requestJson<MemoryArchiveImportResult>("/api/memory/import-archive", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  startMemoryArchiveImport: (payload: MemoryArchiveImportRequest) =>
    requestJson<MemoryArchiveImportJobStatus>("/api/memory/import-archive/start", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getMemoryArchiveImportStatus: (jobId: string) =>
    requestJson<MemoryArchiveImportJobStatus>(
      `/api/memory/import-archive/status/${encodeURIComponent(jobId)}`
    ),
  cancelMemoryArchiveImport: (jobId: string) =>
    requestJson<MemoryArchiveImportJobStatus>(
      `/api/memory/import-archive/cancel/${encodeURIComponent(jobId)}`,
      { method: "POST" }
    ),
  getMemoryEntity: (id: string) =>
    requestJson<MemoryEntityCard>(`/api/memory/entities/${encodeURIComponent(id)}`),
  getOnboardingStatus: () => requestJson<OnboardingStatus>("/api/onboarding/status"),
  answerOnboarding: (moduleId: string, answers: Record<string, string>) =>
    requestJson<OnboardingStatus>(`/api/onboarding/${moduleId}/answer`, {
      method: "POST",
      body: JSON.stringify({ answers }),
    }),
  getModels: () => requestJson<RoleModelConfig[]>("/api/models"),
  updateThinkingMode: (mode: string) =>
    requestJson<{ mode: string }>("/api/models/thinking", {
      method: "PUT",
      body: JSON.stringify({ mode }),
    }),
  updateRoleModel: (
    role: string,
    model: string,
    fallback?: string[],
    thinking_mode?: ThinkingMode,
    provider?: string
  ) =>
    requestJson<RoleModelConfig>("/api/models/role", {
      method: "PUT",
      body: JSON.stringify({ role, model, fallback, thinking_mode, provider }),
    }),
  getSubagentModels: () => requestJson<SubagentModelsResponse>("/api/models/subagents"),
  updateSubagentModels: (models: string[]) =>
    requestJson<SubagentModelsResponse>("/api/models/subagents", {
      method: "PUT",
      body: JSON.stringify({ models }),
    }),
  resetSubagentModels: () =>
    requestJson<SubagentModelsResponse>("/api/models/subagents", {
      method: "DELETE",
    }),
  getModelProviders: () => requestJson<ModelProvidersResponse>("/api/models/providers"),
  refreshModelProviders: () =>
    requestJson<ModelProvidersResponse>("/api/models/providers/refresh", {
      method: "POST",
    }),
  getApiKeys: () => requestJson<ManualApiKeysResponse>("/api/config/api-keys"),
  setApiKey: (provider: string, apiKey: string) =>
    requestJson<{ ok: boolean; key: ManualApiKeyItem }>(
      `/api/config/api-keys/${encodeURIComponent(provider)}`,
      {
        method: "PUT",
        body: JSON.stringify({ api_key: apiKey }),
      }
    ),
  deleteApiKey: (provider: string) =>
    requestJson<{ ok: boolean; key: ManualApiKeyItem }>(
      `/api/config/api-keys/${encodeURIComponent(provider)}`,
      {
        method: "DELETE",
      }
    ),
  getSkills: () => requestJson<SkillsResponse>("/api/skills"),
  getDailyUsage: () => requestJson<DailyUsageItem[]>("/api/usage/daily"),
  getUsageSummary: (params: {
    period: "day" | "week" | "month" | "total" | "custom";
    startDate?: string;
    endDate?: string;
    provider?: string;
  }) => {
    const qs = new URLSearchParams({ period: params.period });
    if (params.startDate) qs.set("start_date", params.startDate);
    if (params.endDate) qs.set("end_date", params.endDate);
    if (params.provider && params.provider !== "all") qs.set("provider", params.provider);
    return requestJson<UsageSummaryResponse>(`/api/usage/summary?${qs.toString()}`);
  },
  getDailyBudget: () => requestJson<{ daily_budget_usd: number }>("/api/usage/budget"),
  updateDailyBudget: (daily_budget_usd: number) =>
    requestJson<{ daily_budget_usd: number }>("/api/usage/budget", {
      method: "PUT",
      body: JSON.stringify({ daily_budget_usd }),
    }),
  getLatestEvals: () => requestJson<EvalSuiteResult>("/api/evals/latest"),
  runEvals: () => requestJson<EvalSuiteResult>("/api/evals/run", { method: "POST" }),
  getAlerts: () => requestJson<AlertRecord[]>("/api/alerts"),
  ackAlert: (id: string) => requestJson<AlertRecord>(`/api/alerts/${id}/ack`, { method: "POST" }),
  markAlertTooNoisy: (id: string) =>
    requestJson<AlertRecord>(`/api/alerts/${id}/too-noisy`, { method: "POST" }),
  getRules: () => requestJson<AttentionRules>("/api/rules"),
  updateRules: (rules: AttentionRules) =>
    requestJson<AttentionRules>("/api/rules", { method: "PUT", body: JSON.stringify(rules) }),
  getApprovals: () => requestJson<ApprovalItem[]>("/api/approvals"),
  decideApproval: (id: string, approved: boolean) =>
    requestJson<ApprovalItem>(`/api/approvals/${id}`, {
      method: "POST",
      body: JSON.stringify({ approved }),
    }),
  getIntegrations: () => requestJson<IntegrationInfo[]>("/api/integrations"),
  toggleIntegration: (id: string) =>
    requestJson<IntegrationInfo>(`/api/integrations/${id}/toggle`, { method: "POST" }),
  syncIntegration: (id: string) =>
    requestJson<IntegrationInfo>(`/api/integrations/${id}/sync`, { method: "POST" }),
  configureIntegration: (
    id: string,
    payload: {
      token?: string;
      url?: string;
      csv_text?: string;
      client_id?: string;
      client_secret?: string;
    }
  ) =>
    requestJson<IntegrationInfo>(`/api/integrations/${id}/configure`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getIntegrationOAuthUrl: (id: string, returnTo?: string) =>
    requestJson<{ url: string; mode: string; redirect_uri?: string }>(
      `/api/integrations/${id}/oauth/url${
        returnTo ? `?return_to=${encodeURIComponent(returnTo)}` : ""
      }`
    ),
  getTikTokStatus: () => requestJson<TikTokAccountStatus>("/api/tiktok/status"),
  disconnectTikTok: () =>
    requestJson<TikTokAccountStatus>("/api/tiktok/disconnect", { method: "POST" }),
  getTikTokVideos: () => requestJson<TikTokReadyVideo[]>("/api/tiktok/videos"),
  getTikTokCreatorInfo: () => requestJson<TikTokCreatorInfo>("/api/tiktok/creator-info"),
  publishTikTok: (payload: TikTokPublishRequest) =>
    requestJson<TikTokPublishResponse>("/api/tiktok/publish", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getTikTokPublishStatus: (publishId: string) =>
    requestJson<TikTokPublishStatus>(`/api/tiktok/publish/${encodeURIComponent(publishId)}`),
  tiktokVideoUrl: (name: string) =>
    `${API_BASE}/api/tiktok/videos/${encodeURIComponent(name)}/file`,
  getSensorsBlacklist: () => requestJson<BlacklistConfig>("/api/sensors/blacklist"),
  toggleSensor: (sensor: string, paused: boolean) =>
    requestJson<BlacklistConfig>(`/api/sensors/${sensor}/toggle`, {
      method: "POST",
      body: JSON.stringify({ paused }),
    }),
  updateSensorsBlacklist: (cfg: BlacklistConfig) =>
    requestJson<BlacklistConfig>("/api/sensors/blacklist", {
      method: "PUT",
      body: JSON.stringify(cfg),
    }),
  getNotificationPolicy: () =>
    requestJson<{
      enabled: boolean;
      quiet_start: string;
      quiet_end: string;
      quiet_allow_urgency: number;
      allow_calls: boolean;
      allow_emergency_calls: boolean;
      call_min_urgency: number;
      call_require_pin: boolean;
      max_calls_per_day: number;
      min_seconds_between_calls: number;
      channel_ladder: string[];
      escalation_seconds: Record<string, number>;
      approval_ttl_seconds: number;
      snooze_until: string | null;
    }>("/api/notifications/policy"),
  updateNotificationPolicy: (payload: Record<string, unknown>) =>
    requestJson<Record<string, unknown>>("/api/notifications/policy", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  getNotificationOrders: (activeOnly = true) =>
    requestJson<
      Array<{
        id: string;
        created_at: string;
        source_glob: string;
        event_type_glob: string;
        text_match: string | null;
        min_urgency: number;
        expires_at: string | null;
        max_fires: number | null;
        fired_count: number;
        active: boolean;
        note: string;
      }>
    >(`/api/notifications/orders?active_only=${activeOnly}`),
  deleteNotificationOrder: (orderId: string) =>
    requestJson<{ ok: boolean; revoked: string }>(`/api/notifications/orders/${orderId}`, {
      method: "DELETE",
    }),
  getAutostart: () => requestJson<SystemAutostartConfig>("/api/system/autostart"),
  updateAutostart: (enabled: boolean) =>
    requestJson<SystemAutostartConfig>("/api/system/autostart", {
      method: "PUT",
      body: JSON.stringify({ enabled }),
    }),
  getAutonomyPolicy: () => requestJson<AutonomyPolicyConfig>("/api/autonomy/policy"),
  updateAutonomyPolicy: (patch: Partial<AutonomyPolicyUpdate>) =>
    requestJson<AutonomyPolicyConfig>("/api/autonomy/policy", {
      method: "PUT",
      body: JSON.stringify(patch),
    }),
  getAutonomousTasks: (limit = 20) =>
    requestJson<AutonomousTaskRecord[]>(`/api/autonomy/tasks?limit=${limit}`),
  cancelAutonomousTask: (taskId: string) =>
    requestJson<AutonomousTaskRecord>(`/api/autonomy/tasks/${taskId}/cancel`, {
      method: "POST",
    }),
  getMcpServers: () => requestJson<MCPServerStatus[]>("/api/mcp/servers"),
  getGoalModels: () =>
    requestJson<
      Array<{
        id: string;
        provider: string;
        label: string;
        tier: string;
        strengths: string;
        in_cost_per_m: number;
        out_cost_per_m: number;
        supports_vision: boolean;
        best_for?: string[];
      }>
    >("/api/goals/models"),
  getGoals: (limit = 30) => requestJson<GoalRecord[]>(`/api/goals?limit=${limit}`),
  createGoal: (payload: Partial<GoalCreate> & { goal: string }) =>
    requestJson<GoalRecord>("/api/goals", {
      method: "POST",
      body: JSON.stringify({
        max_cost_usd: 1.5,
        orchestrator_model: null,
        allowed_models: null,
        notify_on_finish: true,
        ...payload,
      }),
    }),
  getGoal: (goalId: string) => requestJson<GoalRecord>(`/api/goals/${goalId}`),
  steerGoal: (goalId: string, payload: Partial<GoalSteerRequest> & { message: string }) =>
    requestJson<GoalRecord>(`/api/goals/${goalId}/steer`, {
      method: "POST",
      body: JSON.stringify({
        resume: true,
        extra_budget_usd: null,
        ...payload,
      }),
    }),
  pauseGoal: (goalId: string) =>
    requestJson<GoalRecord>(`/api/goals/${goalId}/pause`, {
      method: "POST",
    }),
  resumeGoal: (goalId: string) =>
    requestJson<GoalRecord>(`/api/goals/${goalId}/resume`, {
      method: "POST",
    }),
  cancelGoal: (goalId: string) =>
    requestJson<GoalRecord>(`/api/goals/${goalId}/cancel`, {
      method: "POST",
    }),
  getTradingStatus: () =>
    requestJson<{
      ok: boolean;
      configured: boolean;
      webhook_configured: boolean;
      state_dir: string;
      error?: string | null;
      state?: Record<string, unknown> | null;
      latest_cycle?: Record<string, unknown> | null;
      latest_active_cycle?: Record<string, unknown> | null;
    }>("/api/trading/status"),
  getHeartbeatStatus: () =>
    requestJson<{
      ok: boolean;
      default_env: "prod" | "local";
      watch_enabled: boolean;
      repo_path: string;
      domains: Array<"ops" | "business" | "engineering" | "growth_support" | "full_audit">;
      environments: {
        prod: { configured: boolean; has_web: boolean; has_supabase: boolean; url: string | null };
        local: { configured: boolean; has_web: boolean; has_supabase: boolean; url: string | null };
      };
    }>("/api/heartbeat/status"),
  launchHeartbeatOrchestrator: (payload: {
    mission: string;
    domain: "ops" | "business" | "engineering" | "growth_support" | "full_audit";
    env?: "prod" | "local";
    max_cost_usd?: number;
  }) =>
    requestJson<GoalRecord>("/api/heartbeat/orchestrate", {
      method: "POST",
      body: JSON.stringify({
        max_cost_usd: 1.5,
        notify_on_finish: true,
        ...payload,
      }),
    }),
  triggerEmergencyStop: () =>
    requestJson<{ ok: boolean; emergency_stop: boolean; cancelled_tasks: string[] }>(
      "/api/autonomy/emergency-stop",
      { method: "POST" }
    ),
  getVaultSecrets: () => requestJson<VaultSecretMetadata[]>("/api/vault/secrets"),
  putVaultSecret: (payload: Partial<VaultSecretCreate> & { key: string; value: string }) =>
    requestJson<VaultSecretMetadata>("/api/vault/secrets", {
      method: "POST",
      body: JSON.stringify({
        category: "api_key",
        label: "",
        domain: "",
        ...payload,
      }),
    }),
  deleteVaultSecret: (key: string) =>
    requestJson<{ ok: boolean }>(`/api/vault/secrets/${encodeURIComponent(key)}`, {
      method: "DELETE",
    }),
  verifyVaultProvider: (provider: string) =>
    requestJson<{ ok: boolean; provider: string; detail: string }>(
      `/api/vault/verify/${encodeURIComponent(provider)}`,
      { method: "POST" }
    ),
  getSandboxStatus: () => requestJson<SandboxStatusResponse>("/api/sandbox/status"),
  rebuildSandbox: () =>
    requestJson<SandboxStatusResponse>("/api/sandbox/rebuild", { method: "POST" }),
  getBrowserProfiles: () =>
    requestJson<{
      ok: boolean;
      root: string;
      profiles: Array<{
        name: string;
        exists: boolean;
        path: string;
        modified_at: string | null;
      }>;
    }>("/api/browser/profiles"),
  openBrowserProfile: (profileName: string) =>
    requestJson<{ ok: boolean; profile_name: string; profile_dir: string; detail: string }>(
      `/api/browser/profiles/${encodeURIComponent(profileName)}/open`,
      { method: "POST" }
    ),
  resetBrowserProfile: (profileName: string) =>
    requestJson<{ ok: boolean; profile_name: string; profile_dir: string }>(
      `/api/browser/profiles/${encodeURIComponent(profileName)}/reset`,
      { method: "POST" }
    ),
  getMailOtpStatus: () =>
    requestJson<{ configured: boolean; provider: "gmail" | "outlook" | null }>(
      "/api/mail/otp/status"
    ),
  testMailOtp: () =>
    requestJson<{ ok: boolean; provider: string | null; detail: string }>(
      "/api/mail/otp/test",
      { method: "POST" }
    ),
  getSpendingPolicy: () => requestJson<SpendingPolicyConfig>("/api/spending/policy"),
  updateSpendingPolicy: (patch: Partial<SpendingPolicyUpdate>) =>
    requestJson<SpendingPolicyConfig>("/api/spending/policy", {
      method: "PUT",
      body: JSON.stringify(patch),
    }),
  freezeSpending: () =>
    requestJson<SpendingPolicyConfig>("/api/spending/freeze", { method: "POST" }),
  unfreezeSpending: () =>
    requestJson<SpendingPolicyConfig>("/api/spending/unfreeze", { method: "POST" }),
  getSpendingLedger: (opts?: {
    limit?: number;
    offset?: number;
    goal_id?: string;
    status?: string;
  }) => {
    const params = new URLSearchParams();
    if (opts?.limit !== undefined) params.set("limit", String(opts.limit));
    if (opts?.offset !== undefined) params.set("offset", String(opts.offset));
    if (opts?.goal_id) params.set("goal_id", opts.goal_id);
    if (opts?.status) params.set("status", opts.status);
    const qs = params.toString();
    return requestJson<SpendingLedgerResponse>(
      `/api/spending/ledger${qs ? `?${qs}` : ""}`
    );
  },
  approvePendingSpend: (txId: string) =>
    requestJson<{ ok: boolean; entry: Record<string, unknown> }>(
      `/api/spending/pending/${encodeURIComponent(txId)}/approve`,
      { method: "POST" }
    ),
  rejectPendingSpend: (txId: string) =>
    requestJson<{ ok: boolean; entry: Record<string, unknown> }>(
      `/api/spending/pending/${encodeURIComponent(txId)}/reject`,
      { method: "POST" }
    ),
  getVirtualCardStatus: () => requestJson<VirtualCardStatus>("/api/vault/virtual-card"),
  saveVirtualCard: (payload: VirtualCardCreate) =>
    requestJson<VirtualCardStatus>("/api/vault/virtual-card", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  deleteVirtualCard: () =>
    requestJson<VirtualCardStatus>("/api/vault/virtual-card", { method: "DELETE" }),
  getVenturesOverview: () => requestJson<VentureStudioOverview>("/api/ventures/overview"),
  updateVenturesConfig: (patch: Partial<VentureStudioConfigUpdate>) =>
    requestJson<VentureStudioOverview>("/api/ventures/config", {
      method: "PUT",
      body: JSON.stringify(patch),
    }),
  startVenturesCeo: () =>
    requestJson<VentureStudioOverview>("/api/ventures/ceo/start", { method: "POST" }),
  pauseVenturesCeo: () =>
    requestJson<VentureStudioOverview>("/api/ventures/ceo/pause", { method: "POST" }),
  tickVenturesCeo: () =>
    requestJson<Record<string, unknown>>("/api/ventures/ceo/tick", { method: "POST" }),
  pauseVenture: (ventureId: string) =>
    requestJson<VentureRecord>(`/api/ventures/${encodeURIComponent(ventureId)}/pause`, {
      method: "POST",
    }),
  resumeVenture: (ventureId: string) =>
    requestJson<VentureRecord>(`/api/ventures/${encodeURIComponent(ventureId)}/resume`, {
      method: "POST",
    }),
  killVenture: (ventureId: string) =>
    requestJson<VentureRecord>(`/api/ventures/${encodeURIComponent(ventureId)}/kill`, {
      method: "POST",
    }),
  scaleVenture: (ventureId: string) =>
    requestJson<VentureRecord>(`/api/ventures/${encodeURIComponent(ventureId)}/scale`, {
      method: "POST",
    }),
};
