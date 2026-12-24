/* eslint-disable */
// Fichier genere automatiquement depuis packages/shared/jarvis_shared/. Ne pas modifier a la main.

export type SphereState = "idle" | "listening" | "thinking" | "speaking" | "alert" | "offline";
export type SensorName = "screen" | "mic" | "camera";
export type RiskLevel = 0 | 1 | 2 | 3;
export type HighRiskLevel = 2 | 3;
export type UrgencyLevel = 0 | 1 | 2 | 3 | 4;
export type SensitivityLevel = "normal" | "privé" | "très privé";

export interface UserTextPayload {
  text: string;
  voice: boolean | null;
}

export interface UserTextEvent {
  type: "user.text";
  payload: UserTextPayload;
}

export interface UserAudioPayload {
  chunk: string;
}

export interface UserAudioEvent {
  type: "user.audio";
  payload: UserAudioPayload;
}

export interface ActionApprovePayload {
  id: string;
  approved: boolean;
}

export interface ActionApproveEvent {
  type: "action.approve";
  payload: ActionApprovePayload;
}

export interface AlertAckPayload {
  id: string;
}

export interface AlertAckEvent {
  type: "alert.ack";
  payload: AlertAckPayload;
}

export interface SettingsModelPayload {
  role: string;
  model: string;
  provider: string | null;
  thinking_mode: "auto" | "off" | "low" | "medium" | "high" | null;
}

export interface SettingsModelEvent {
  type: "settings.model";
  payload: SettingsModelPayload;
}

export interface SensorsTogglePayload {
  sensor: "screen" | "mic" | "camera";
  paused: boolean;
}

export interface SensorsToggleEvent {
  type: "sensors.toggle";
  payload: SensorsTogglePayload;
}

export interface UserInterruptPayload {
  reason: string;
}

export interface UserInterruptEvent {
  type: "user.interrupt";
  payload: UserInterruptPayload;
}

export interface StatePayload {
  value: "idle" | "listening" | "thinking" | "speaking" | "alert" | "offline";
}

export interface StateEvent {
  type: "state";
  payload: StatePayload;
}

export interface TurnQueuedPayload {
  text: string;
  position: number;
}

export interface TurnQueuedEvent {
  type: "turn.queued";
  payload: TurnQueuedPayload;
}

export interface TranscriptPayload {
  text: string;
  speaker: "user";
}

export interface TranscriptPartialEvent {
  type: "transcript.partial";
  payload: TranscriptPayload;
}

export interface TranscriptFinalEvent {
  type: "transcript.final";
  payload: TranscriptPayload;
}

export interface AssistantDeltaPayload {
  text: string;
  message_id: string;
}

export interface AssistantDeltaEvent {
  type: "assistant.delta";
  payload: AssistantDeltaPayload;
}

export interface UsageStats {
  model: string;
  tokens_in: number;
  tokens_out: number;
  cost: number;
}

export interface AssistantDonePayload {
  message_id: string;
  usage: UsageStats;
  tts_streamed: boolean;
}

export interface AssistantDoneEvent {
  type: "assistant.done";
  payload: AssistantDonePayload;
}

export interface ToolCallPayload {
  id: string;
  name: string;
  args: Record<string, unknown>;
  risk: 0 | 1 | 2 | 3;
}

export interface ToolCallEvent {
  type: "tool.call";
  payload: ToolCallPayload;
}

export interface ToolResultPayload {
  id: string;
  ok: boolean;
  summary: string;
}

export interface ToolResultEvent {
  type: "tool.result";
  payload: ToolResultPayload;
}

export interface TtsChunkPayload {
  audio: string;
  seq: number;
  is_last: boolean;
}

export interface TtsChunkEvent {
  type: "tts.chunk";
  payload: TtsChunkPayload;
}

export interface MicLevelPayload {
  value: number;
}

export interface MicLevelEvent {
  type: "mic.level";
  payload: MicLevelPayload;
}

export interface ApprovalRequestPayload {
  id: string;
  description: string;
  risk: 2 | 3;
  expires_at: string;
}

export interface ApprovalRequestEvent {
  type: "approval.request";
  payload: ApprovalRequestPayload;
}

export interface AlertPayload {
  id: string;
  urgency: 0 | 1 | 2 | 3 | 4;
  message: string;
  reason: string;
}

export interface AlertEvent {
  type: "alert";
  payload: AlertPayload;
}

export interface GoalUpdatedPayload {
  goal_id: string;
  title: string;
  status: string;
  progress_pct: number;
  current_phase: string;
  cost_usd: number;
  max_cost_usd: number;
  orchestrator_model: string;
  pause_reason: string | null;
  final_summary: string;
}

export interface GoalUpdatedEvent {
  type: "goal.updated";
  payload: GoalUpdatedPayload;
}

export interface SubagentStatusPayload {
  goal_id: string;
  subtask_id: string;
  run_id: string;
  title: string;
  model: string;
  role_profile: string;
  status: string;
  iterations: number;
  max_iterations: number;
  cost_usd: number;
  last_tool: string;
  error: string | null;
}

export interface SubagentStatusEvent {
  type: "goal.subagent";
  payload: SubagentStatusPayload;
}

export interface SupervisorInterventionPayload {
  goal_id: string;
  subtask_id: string | null;
  run_id: string | null;
  kind: string;
  message: string;
  ts: string;
}

export interface SupervisorInterventionEvent {
  type: "goal.intervention";
  payload: SupervisorInterventionPayload;
}

export interface VisualElementPayload {
  id: string;
  kind: "board" | "chip" | "led" | "resistor" | "sensor" | "button" | "wire" | "node" | "box" | "cylinder" | "sphere" | "arrow" | "label" | "svg_path";
  model: string | null;
  label: string;
  sublabel: string | null;
  color: string;
  x: number;
  y: number;
  z: number;
  width: number;
  height: number;
  from_id: string | null;
  to_id: string | null;
  from_pin: string | null;
  to_pin: string | null;
  svg_path: string | null;
}

export interface VisualStepPayload {
  index: number;
  title: string;
  spoken_text: string;
  annotation: string;
  reveal_elements: string[];
  highlight_elements: string[];
  active_connections: string[];
}

export interface VisualArtifactPayload {
  id: string;
  title: string;
  subtitle: string;
  mode: "2d" | "3d";
  category: "hardware" | "architecture" | "algorithm" | "physics" | "custom";
  elements: VisualElementPayload[];
  steps: VisualStepPayload[];
  auto_play: boolean;
}

export interface VisualArtifactEvent {
  type: "visual.artifact";
  payload: VisualArtifactPayload;
}

export interface VisualArtifactClosePayload {
  reason: string;
}

export interface VisualArtifactCloseEvent {
  type: "visual.artifact.close";
  payload: VisualArtifactClosePayload;
}

export interface CeoStatusUpdatedPayload {
  ceo_status: "active" | "idle" | "paused";
  ceo_model: string;
  active_ventures_count: number;
  total_revenue_eur: number;
  total_llm_cost_usd: number;
  next_cycle_at: string | null;
  last_cycle_at: string | null;
  pause_reason: string | null;
}

export interface CeoStatusUpdatedEvent {
  type: "ceo_status_updated";
  payload: CeoStatusUpdatedPayload;
}

export interface VentureUpdatedPayload {
  venture_id: string;
  name: string;
  venture_type: string;
  status: string;
  goal_id: string | null;
  revenue_eur: number;
  llm_cost_usd: number;
  visitors: number;
  paid_orders: number;
  pivot_count: number;
}

export interface VentureUpdatedEvent {
  type: "venture_updated";
  payload: VentureUpdatedPayload;
}

export interface CeoDecisionLoggedPayload {
  id: string;
  venture_id: string | null;
  action: string;
  rationale: string;
  metrics_snapshot: Record<string, unknown>;
  created_at: string;
}

export interface CeoDecisionLoggedEvent {
  type: "ceo_decision_logged";
  payload: CeoDecisionLoggedPayload;
}

export interface ToolCallRecord {
  id: string;
  name: string;
  args: Record<string, unknown>;
  risk: 0 | 1 | 2 | 3;
  ok: boolean;
  summary: string;
  ts: string;
}

export interface ChatMessage {
  id: string;
  role: "user" | "assistant" | "system";
  content: string;
  created_at: string;
  usage: UsageStats | null;
  tools: ToolCallRecord[];
}

export interface FactRecord {
  id: string;
  subject: string;
  predicate: string;
  object: string;
  text: string;
  category: string;
  confidence: number;
  source: string;
  sensitivity: "normal" | "privé" | "très privé";
  created_at: string;
  updated_at: string;
  last_used_at: string | null;
  superseded_by: string | null;
}

export interface FactCreate {
  subject: string;
  predicate: string;
  object: string;
  text: string;
  category: string;
  confidence: number;
  source: string;
  sensitivity: "normal" | "privé" | "très privé";
}

export interface FactUpdate {
  text: string | null;
  category: string | null;
  confidence: number | null;
  sensitivity: "normal" | "privé" | "très privé" | null;
  superseded_by: string | null;
}

export interface WikiPage {
  slug: string;
  title: string;
  content: string;
  updated_at: string;
}

export interface WikiUpdate {
  content: string;
  title: string | null;
}

export interface PersonRecord {
  id: string;
  name: string;
  relation: string;
  birthday: string | null;
  contact_ref: string | null;
  notes: string;
}

export interface MemoryExport {
  exported_at: string;
  facts: FactRecord[];
  people: PersonRecord[];
  wiki_pages: WikiPage[];
  markdown_bundle: string;
}

export interface OnboardingQuestion {
  id: string;
  prompt: string;
  field_key: string;
  category: string;
  sensitivity: "normal" | "privé" | "très privé";
  placeholder: string;
  already_known: boolean;
  known_value: string | null;
}

export interface OnboardingModuleStatus {
  id: string;
  title: string;
  description: string;
  completed: boolean;
  answered_count: number;
  total_count: number;
  skipped_count: number;
  questions: OnboardingQuestion[];
}

export interface OnboardingStatus {
  completed_modules: number;
  total_modules: number;
  daily_question: OnboardingQuestion | null;
  quarterly_check_due: boolean;
  modules: OnboardingModuleStatus[];
}

export interface OnboardingAnswerRequest {
  answers: Record<string, string>;
}

export interface RoleModelConfig {
  role: string;
  model: string;
  provider: string;
  fallback: string[];
  thinking_mode: "auto" | "off" | "low" | "medium" | "high";
  supports_vision: boolean;
  supports_tools: boolean;
}

export interface UpdateRoleModelRequest {
  role: string;
  model: string;
  provider: string | null;
  fallback: string[] | null;
  thinking_mode: "auto" | "off" | "low" | "medium" | "high" | null;
}

export interface DailyUsageItem {
  date: string;
  model: string;
  calls: number;
  tokens_in: number;
  tokens_out: number;
  cost: number;
}

export interface EvalScenarioResult {
  id: string;
  title: string;
  model: string;
  passed: boolean;
  latency_ms: number;
  score: number;
  notes: string;
  metrics: Record<string, unknown> | null;
  retries: number;
  expected: string;
  actual: string;
}

export interface EvalSuiteResult {
  run_at: string;
  total: number;
  passed: number;
  scenarios: EvalScenarioResult[];
}

export interface EvalRunRecord {
  id: string;
  run_at: string;
  total: number;
  passed: number;
  failed: number;
  duration_ms: number;
  git_commit: string;
  scenarios: EvalScenarioResult[];
}

export interface HumanEditRecord {
  id: string;
  ts: string;
  goal_id: string | null;
  subtask_id: string | null;
  role_profile: string;
  artifact_path: string;
  before_text: string;
  after_text: string;
  diff_summary: string;
  note: string;
}

export interface AuditProposalRecord {
  id: string;
  cycle_id: string;
  created_at: string;
  title: string;
  evidence: string;
  target_files: string[];
  risk: "low" | "medium" | "high";
  diff_hint: string;
  status: "pending" | "adopted" | "skipped" | "later" | "reverted";
  decided_at: string | null;
  backup_ref: string | null;
  eval_run_id: string | null;
}

export interface AlertRecord {
  id: string;
  ts: string;
  channel: string;
  urgency: 0 | 1 | 2 | 3 | 4;
  message: string;
  reason: string;
  status: "sent" | "acked" | "too_noisy";
  acked_at: string | null;
}

export interface VipContact {
  name: string;
  identifiers: string[];
  default_urgency: 0 | 1 | 2 | 3 | 4;
}

export interface AttentionRules {
  quiet_start: string;
  quiet_end: string;
  timezone: string;
  max_calls_per_day: number;
  vip_contacts: VipContact[];
  min_urgency_for_call: 0 | 1 | 2 | 3 | 4;
}

export interface ApprovalItem {
  id: string;
  tool_name: string;
  description: string;
  args: Record<string, unknown>;
  risk: 2 | 3;
  created_at: string;
  expires_at: string;
  status: "pending" | "approved" | "denied" | "expired";
  task_id: string | null;
  target: string;
  artifact_ref: string;
  review_score: number | null;
  reversible: boolean;
  decided_at: string | null;
}

export interface ApprovalDecisionRequest {
  approved: boolean;
}

export interface IntegrationInfo {
  id: string;
  name: string;
  priority: 1 | 2 | 3;
  enabled: boolean;
  connected: boolean;
  last_sync: string | null;
  description: string;
  tools: string[];
  auth_type: "oauth" | "api_key" | "url" | "csv";
  oauth_provider: string | null;
  authorize_url: string | null;
  oauth_client_configured: boolean;
}

export interface SensorState {
  sensor: "screen" | "mic" | "camera";
  active: boolean;
  paused: boolean;
  detail: string;
}

export interface BlacklistConfig {
  apps: string[];
  global_paused: boolean;
  sensors: SensorState[];
}

export interface SystemAutostartConfig {
  enabled: boolean;
  supported: boolean;
  desktop_file: string;
  detail: string;
}

export interface SystemAutostartUpdate {
  enabled: boolean;
}

export interface AutonomyPolicyConfig {
  mode: "supervised" | "autonomous";
  max_auto_risk: 0 | 1 | 2 | 3;
  allowed_domains: string[];
  blocked_domains: string[];
  allow_browser_in_untrusted: boolean;
  block_shell_in_untrusted: boolean;
  max_steps: number;
  max_cost_usd: number;
  emergency_stop: boolean;
}

export interface AutonomyPolicyUpdate {
  mode: "supervised" | "autonomous" | null;
  max_auto_risk: 0 | 1 | 2 | 3 | null;
  allowed_domains: string[] | null;
  blocked_domains: string[] | null;
  allow_browser_in_untrusted: boolean | null;
  block_shell_in_untrusted: boolean | null;
  max_steps: number | null;
  max_cost_usd: number | null;
  emergency_stop: boolean | null;
}

export interface AutonomousTaskCreate {
  goal: string;
  max_steps: number | null;
  max_cost_usd: number | null;
  notify_on_finish: boolean;
  role: string;
}

export interface AutonomousTaskRecord {
  id: string;
  goal: string;
  status: "queued" | "running" | "completed" | "failed" | "cancelled";
  iterations: number;
  max_iterations: number;
  tokens_used: number;
  cost_usd: number;
  current_step: string;
  result_summary: string;
  error: string | null;
  notify_on_finish: boolean;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface AutonomyAuditEntry {
  id: string;
  ts: string;
  task_id: string | null;
  tool_name: string;
  risk: 0 | 1 | 2 | 3;
  status: string;
  target: string;
  summary: string;
  error: string | null;
}

export interface MCPServerStatus {
  name: string;
  enabled: boolean;
  transport: string;
  connected: boolean;
  tools_count: number;
  tools: string[];
  error: string | null;
}

export interface VaultSecretMetadata {
  key: string;
  category: "password" | "iban" | "totp" | "api_key" | "card" | "note";
  label: string;
  domain: string;
  created_at: string;
  updated_at: string;
}

export interface VaultSecretCreate {
  key: string;
  value: string;
  category: "password" | "iban" | "totp" | "api_key" | "card" | "note";
  label: string;
  domain: string;
}

export interface PendingSecretRequest {
  key: string;
  category: "password" | "iban" | "totp" | "api_key" | "card" | "note";
  reason: string;
  domain: string;
  requested_at: string;
}

export interface GoalSecretSubmitRequest {
  key: string;
  value: string;
  category: "password" | "iban" | "totp" | "api_key" | "card" | "note";
  label: string;
  domain: string;
  resume: boolean;
}

export interface GoalAutonomyScope {
  extra_allowed_domains: string[];
  unblock_domains: string[];
  extra_auto_approve_tools: string[];
  max_spend_eur: number;
  spent_eur: number;
}

export interface RevenueOracleConfig {
  target_eur: number;
  currency: string;
  providers: ("stripe" | "polar" | "manual_ledger")[];
  baseline_eur: number;
  since: string | null;
  self_emails: string[];
  self_card_fingerprints: string[];
  require_payout: boolean;
  last_observed_eur: number;
  last_checked_at: string | null;
  achieved: boolean;
}

export interface RevenueEventCreate {
  amount_eur: number;
  source: string;
  reference: string;
  goal_id: string | null;
}

export interface GoalWakeRequest {
  reason: string;
  event_payload: string;
}

export interface MissionOfferRecord {
  provider: "polar" | "stripe";
  product_id: string;
  checkout_url: string;
  name: string;
  price_eur: number;
  billing_type: "one_time" | "recurring_monthly";
  created_at: string;
}

export interface MissionDeploymentRecord {
  provider: "cloudflare_pages" | "cloudflare_workers" | "vercel";
  project_name: string;
  url: string;
  deployment_id: string;
  status_code: number;
  healthy: boolean;
  checked_at: string;
}

export interface SandboxStatusResponse {
  status: "ready" | "building" | "docker_unavailable" | "error";
  sandbox_ready: boolean;
  sandbox_url: string;
  image: string;
  container_name: string;
  detail: string;
}

export interface MissionConfig {
  kind: "general" | "earn";
  persistent: boolean;
  user_paused: boolean;
  stop_loss_usd: number | null;
  max_wall_days: number | null;
  lessons: string[];
  offers: MissionOfferRecord[];
  deployments: MissionDeploymentRecord[];
  domains: Record<string, unknown>[];
  last_funnel_metrics: Record<string, unknown> | null;
}

export interface SpendingPolicyConfig {
  mode: "ledger_only" | "prepaid_api" | "virtual_card";
  frozen: boolean;
  per_tx_max_eur: number;
  daily_max_eur: number;
  global_monthly_max_eur: number;
  allowed_merchants: string[];
}

export interface SpendingPolicyUpdate {
  mode: "ledger_only" | "prepaid_api" | "virtual_card" | null;
  frozen: boolean | null;
  per_tx_max_eur: number | null;
  daily_max_eur: number | null;
  global_monthly_max_eur: number | null;
  allowed_merchants: string[] | null;
}

export interface SpendingLedgerEntry {
  reference: string;
  idempotency_key: string;
  amount_eur: number;
  merchant: string;
  purpose: string;
  goal_id: string | null;
  provider: string;
  status: string;
  requires_human_payment: boolean;
  reason: string;
  recorded_at: string;
  confirmed_at: string | null;
  rejected_at: string | null;
}

export interface SpendingLedgerResponse {
  entries: SpendingLedgerEntry[];
  total: number;
  limit: number;
  offset: number;
  daily_spent_eur: number;
  monthly_spent_eur: number;
  policy: SpendingPolicyConfig;
}

export interface VirtualCardCreate {
  number: string;
  exp: string;
  cvc: string;
  holder: string;
}

export interface VirtualCardStatus {
  configured: boolean;
  last4: string;
  exp: string;
}

export interface EarnMissionCreate {
  max_spend_eur: number;
  stop_loss_usd: number | null;
  max_wall_days: number | null;
  target_eur: number;
  tools: string[] | null;
  allow_shell: boolean;
  unblock_domains: string[] | null;
  self_emails: string[];
  self_card_fingerprints: string[];
  require_payout: boolean;
  extra_instructions: string;
  orchestrator_model: string | null;
  notify_on_finish: boolean;
}

export interface GoalCreate {
  goal: string;
  max_cost_usd: number;
  orchestrator_model: string | null;
  allowed_models: string[] | null;
  notify_on_finish: boolean;
  autonomy_scope: GoalAutonomyScope | null;
  revenue_oracle: RevenueOracleConfig | null;
  mission_config: MissionConfig | null;
}

export interface GoalSteerRequest {
  message: string;
  resume: boolean;
  extra_budget_usd: number | null;
}

export interface SubagentRunRecord {
  id: string;
  goal_id: string;
  subtask_id: string;
  model: string;
  provider: string;
  role_profile: string;
  status: "pending" | "running" | "stalled" | "retrying" | "completed" | "failed" | "blocked" | "skipped";
  iterations: number;
  max_iterations: number;
  tokens_in: number;
  tokens_out: number;
  cost_usd: number;
  last_tool: string;
  last_heartbeat_at: string;
  error: string | null;
  result_summary: string;
  started_at: string;
  finished_at: string | null;
}

export interface HandoffDoneCheck {
  status: "pass" | "fail";
  reason: string;
}

export interface SubtaskHandoff {
  task_id: string;
  from_role: string;
  to_role: string;
  status: "ready" | "blocked" | "needs_decision";
  output: string;
  evidence: string[];
  done_check: HandoffDoneCheck;
  open_questions: string[];
}

export interface SubtaskRecord {
  id: string;
  goal_id: string;
  title: string;
  description: string;
  instructions: string;
  done_when: string;
  role_profile: string;
  assigned_model: string;
  depends_on: string[];
  status: "pending" | "running" | "stalled" | "retrying" | "completed" | "failed" | "blocked" | "skipped";
  attempt: number;
  max_attempts: number;
  result: string;
  handoff: SubtaskHandoff | null;
  error: string | null;
  runs: SubagentRunRecord[];
  created_at: string;
  updated_at: string;
}

export interface GoalEventRecord {
  id: string;
  goal_id: string;
  ts: string;
  kind: "plan" | "spawn" | "watchdog" | "steer" | "switch_model" | "split" | "verify" | "pause" | "resume" | "sleep" | "wake" | "pivot" | "revenue_check" | "secret_request" | "complete" | "error";
  subtask_id: string | null;
  run_id: string | null;
  message: string;
  metadata: Record<string, unknown>;
}

export interface GoalRecord {
  id: string;
  title: string;
  goal: string;
  status: "planning" | "running" | "verifying" | "waiting_user" | "waiting_approval" | "sleeping" | "paused" | "paused_budget" | "completed" | "failed" | "abandoned" | "cancelled";
  success_criteria: string[];
  verified_criteria: string[];
  orchestrator_model: string;
  allowed_models: string[];
  tokens_used: number;
  cost_usd: number;
  max_cost_usd: number;
  progress_pct: number;
  current_phase: string;
  final_summary: string;
  pause_reason: string | null;
  wake_at: string | null;
  sleep_reason: string | null;
  pivot_count: number;
  autonomy_scope: GoalAutonomyScope | null;
  revenue_oracle: RevenueOracleConfig | null;
  mission_config: MissionConfig | null;
  pending_secret_request: PendingSecretRequest | null;
  notify_on_finish: boolean;
  subtasks: SubtaskRecord[];
  events: GoalEventRecord[];
  created_at: string;
  updated_at: string;
  finished_at: string | null;
}

export interface VoiceProfileRecord {
  id: string;
  name: string;
  role: string;
  sample_count: number;
  duration_sec: number;
  created_at: string;
  updated_at: string;
}

export interface VoiceProfilesConfig {
  enabled: boolean;
  threshold: number;
  profiles: VoiceProfileRecord[];
}

export interface VoiceVerifyResult {
  accepted: boolean;
  matched_name: string | null;
  matched_id: string | null;
  score: number;
  threshold: number;
  reason: string;
}

export interface TtsSettings {
  speed: number;
}

export interface TtsSettingsUpdate {
  speed: number | null;
}

export interface VersionInfo {
  version: string;
  schema_version: number;
  python: string;
  platform: string;
  data_dir: string;
  started_at: string;
  uptime_seconds: number;
}

export interface UpdateStatus {
  current_version: string;
  latest_version: string | null;
  update_available: boolean;
  release_url: string | null;
  published_at: string | null;
  checked_at: string;
  detail: string;
}

export interface BackupRecord {
  name: string;
  size_bytes: number;
  created_at: string;
}

export interface BackupConfig {
  directory: string;
  keep: number;
  last_backup_at: string | null;
  backups: BackupRecord[];
}

export interface VentureStudioConfig {
  enabled: boolean;
  max_active_ventures: number;
  review_interval_minutes: number;
  portfolio_stop_loss_usd: number;
  default_venture_llm_budget_usd: number;
  default_venture_spend_eur: number;
  kill_after_days_no_traction: number;
  min_hours_before_pivot: number;
  min_hours_between_pivots: number;
  require_idea_approval: boolean;
  idea_approval_timeout_seconds: number;
  allowed_venture_types: ("micro_saas" | "dev_tool" | "tiktok_channel" | "digital_product")[];
}

export interface VentureStudioConfigUpdate {
  enabled: boolean | null;
  max_active_ventures: number | null;
  review_interval_minutes: number | null;
  portfolio_stop_loss_usd: number | null;
  default_venture_llm_budget_usd: number | null;
  default_venture_spend_eur: number | null;
  kill_after_days_no_traction: number | null;
  min_hours_before_pivot: number | null;
  min_hours_between_pivots: number | null;
  require_idea_approval: boolean | null;
  idea_approval_timeout_seconds: number | null;
  allowed_venture_types: ("micro_saas" | "dev_tool" | "tiktok_channel" | "digital_product")[] | null;
}

export interface VentureRecord {
  id: string;
  name: string;
  venture_type: "micro_saas" | "dev_tool" | "tiktok_channel" | "digital_product";
  status: "ideating" | "building" | "launching" | "measuring" | "scaling" | "paused" | "killed";
  goal_id: string | null;
  thesis: string;
  allocated_llm_budget_usd: number;
  allocated_spend_eur: number;
  llm_cost_usd: number;
  revenue_eur: number;
  visitors: number;
  paid_orders: number;
  pivot_count: number;
  last_pivoted_at: string | null;
  kill_reason: string | null;
  created_at: string;
  updated_at: string;
  last_evaluated_at: string | null;
}

export interface CeoDecisionRecord {
  id: string;
  venture_id: string | null;
  action: "spawn" | "pivot" | "kill" | "scale" | "pause" | "hold";
  rationale: string;
  metrics_snapshot: Record<string, unknown>;
  created_at: string;
}

export interface VentureStudioOverview {
  ceo_status: "active" | "idle" | "paused";
  ceo_model: string;
  next_cycle_at: string | null;
  last_cycle_at: string | null;
  pause_reason: string | null;
  config: VentureStudioConfig;
  active_ventures_count: number;
  total_revenue_eur: number;
  total_llm_cost_usd: number;
  total_spend_eur: number;
  ventures: VentureRecord[];
  recent_decisions: CeoDecisionRecord[];
}

export interface MemoryGraphNode {
  id: string;
  name: string;
  type: string;
  importance: number;
  mention_count: number;
  fact_count: number;
}

export interface MemoryGraphEdge {
  source: string;
  target: string;
  relation: string;
  weight: number;
}

export interface MemoryCardFact {
  id: string;
  text: string;
  category: string;
  updated_at: string;
}

export interface MemoryCardLink {
  relation: string;
  direction: "out" | "in";
  entity_id: string;
  name: string;
  type: string;
}

export interface MemoryEntityCard {
  id: string;
  name: string;
  type: string;
  aliases: string[];
  summary: string;
  facts: MemoryCardFact[];
  links: MemoryCardLink[];
}

export interface MemoryGraph {
  nodes: MemoryGraphNode[];
  edges: MemoryGraphEdge[];
  generated_at: string;
}

export interface MemoryArchiveImportRequest {
  filename: string | null;
  content_base64: string | null;
  local_path: string | null;
  source: "auto" | "instagram" | "whatsapp" | "imessage" | "chatgpt" | "claude" | "notes";
  owner: string;
  max_chunks: number;
  use_llm: boolean;
  dry_run: boolean;
}

export interface MemoryArchiveImportResult {
  cancelled: boolean;
  dry_run: boolean;
  messages_loaded: number;
  owner_messages: number;
  conversations: number;
  chunks_planned: number;
  chunks_processed: number;
  style_samples: number;
  facts_created: number;
  entities: number;
  links: number;
}

export interface MemoryArchiveImportJobStatus {
  job_id: string;
  status: "running" | "completed" | "cancelled" | "failed";
  phase: string;
  progress_pct: number;
  chunks_processed: number;
  chunks_total: number;
  elapsed_seconds: number;
  eta_seconds: number | null;
  messages_loaded: number;
  owner_messages: number;
  conversations: number;
  style_samples: number;
  facts_created: number;
  entities: number;
  links: number;
  error: string | null;
  result: MemoryArchiveImportResult | null;
}

export interface TikTokDefect {
  timestamp: string;
  severity: "grave" | "mineur";
  description: string;
}

export interface TikTokRun {
  id: string;
  project_id: string;
  status: "queued" | "creating" | "reviewing" | "correcting" | "ready" | "refused" | "failed" | "stopped" | "interrupted" | "review_unavailable";
  trigger: "manual" | "agent" | "schedule" | "catchup";
  session_id: string;
  session_started: boolean;
  fresh_after: string | null;
  corrections: number;
  defects: TikTokDefect[];
  source_path: string | null;
  delivered_path: string | null;
  caption: string;
  pinned_comment: string;
  error: string | null;
  forced: boolean;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface TikTokScheduleRequest {
  enabled: boolean;
  time: string;
  days: number[];
}

export interface TikTokSchedule {
  enabled: boolean;
  time: string;
  days: number[];
  handled_until: string | null;
  pending_catchup: string | null;
}

export interface TikTokProject {
  id: string;
  name: string;
  schedule: TikTokSchedule;
  active_run: TikTokRun | null;
  recent_runs: TikTokRun[];
}

export interface TikTokCatchupRequest {
  accept: boolean;
}

export type ClientWsEvent = UserTextEvent | UserAudioEvent | ActionApproveEvent | AlertAckEvent | SettingsModelEvent | SensorsToggleEvent | UserInterruptEvent;
export type ServerWsEvent = StateEvent | TurnQueuedEvent | TranscriptPartialEvent | TranscriptFinalEvent | AssistantDeltaEvent | AssistantDoneEvent | ToolCallEvent | ToolResultEvent | TtsChunkEvent | MicLevelEvent | ApprovalRequestEvent | AlertEvent | GoalUpdatedEvent | SubagentStatusEvent | SupervisorInterventionEvent | VisualArtifactEvent | VisualArtifactCloseEvent | CeoStatusUpdatedEvent | VentureUpdatedEvent | CeoDecisionLoggedEvent;
