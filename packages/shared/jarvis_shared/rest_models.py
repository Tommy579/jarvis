"""Schemas Pydantic v2 des endpoints REST de jarvis-core (section 1.2)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from .ws_protocol import HighRiskLiteral, RiskLevelLiteral, SensorName, UrgencyLiteral, UsageStats

SensitivityLevel = Literal["normal", "privé", "très privé"]


# === Conversation ===


class ToolCallRecord(BaseModel):
    id: str
    name: str
    args: dict[str, Any] = Field(default_factory=dict)
    risk: RiskLevelLiteral = 0
    ok: bool = True
    summary: str = ""
    ts: str


class ChatMessage(BaseModel):
    id: str
    role: Literal["user", "assistant", "system"]
    content: str
    created_at: str
    usage: UsageStats | None = None
    tools: list[ToolCallRecord] = Field(default_factory=list)


# === Memoire ===


class FactRecord(BaseModel):
    id: str
    subject: str = "Tom"
    predicate: str
    object: str
    text: str
    category: str = "general"
    confidence: float = 0.9
    source: str = "conversation"
    sensitivity: SensitivityLevel = "normal"
    created_at: str
    updated_at: str
    last_used_at: str | None = None
    superseded_by: str | None = None


class FactCreate(BaseModel):
    subject: str = "Tom"
    predicate: str
    object: str
    text: str
    category: str = "general"
    confidence: float = Field(default=0.95, ge=0.0, le=1.0)
    source: str = "manual"
    sensitivity: SensitivityLevel = "normal"


class FactUpdate(BaseModel):
    text: str | None = None
    category: str | None = None
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    sensitivity: SensitivityLevel | None = None
    superseded_by: str | None = None


class WikiPage(BaseModel):
    slug: str
    title: str
    content: str
    updated_at: str


class WikiUpdate(BaseModel):
    content: str
    title: str | None = None


class PersonRecord(BaseModel):
    id: str
    name: str
    relation: str
    birthday: str | None = None
    contact_ref: str | None = None
    notes: str = ""


class MemoryExport(BaseModel):
    exported_at: str
    facts: list[FactRecord]
    people: list[PersonRecord]
    wiki_pages: list[WikiPage]
    markdown_bundle: str


# === Onboarding ===


class OnboardingQuestion(BaseModel):
    id: str
    prompt: str
    field_key: str
    category: str
    sensitivity: SensitivityLevel = "normal"
    placeholder: str = ""
    already_known: bool = False
    known_value: str | None = None


class OnboardingModuleStatus(BaseModel):
    id: str
    title: str
    description: str
    completed: bool
    answered_count: int
    total_count: int
    skipped_count: int
    questions: list[OnboardingQuestion] = Field(default_factory=list)


class OnboardingStatus(BaseModel):
    completed_modules: int
    total_modules: int
    daily_question: OnboardingQuestion | None = None
    quarterly_check_due: bool = False
    modules: list[OnboardingModuleStatus]


class OnboardingAnswerRequest(BaseModel):
    answers: dict[str, str]


# === Modeles & Couts ===


ThinkingModeLiteral = Literal["auto", "off", "low", "medium", "high"]


class RoleModelConfig(BaseModel):
    role: str
    model: str
    provider: str
    fallback: list[str] = Field(default_factory=list)
    thinking_mode: ThinkingModeLiteral = "auto"
    supports_vision: bool = False
    supports_tools: bool = True


class UpdateRoleModelRequest(BaseModel):
    role: str
    model: str
    provider: str | None = None
    fallback: list[str] | None = None
    thinking_mode: ThinkingModeLiteral | None = None


class DailyUsageItem(BaseModel):
    date: str
    model: str
    calls: int
    tokens_in: int
    tokens_out: int
    cost: float


class EvalScenarioResult(BaseModel):
    id: str
    title: str
    model: str
    passed: bool
    latency_ms: float
    score: float
    notes: str = ""
    metrics: dict[str, Any] | None = None
    retries: int = 0
    expected: str = ""
    actual: str = ""


class EvalSuiteResult(BaseModel):
    run_at: str
    total: int
    passed: int
    scenarios: list[EvalScenarioResult]


class EvalRunRecord(BaseModel):
    id: str
    run_at: str
    total: int
    passed: int
    failed: int
    duration_ms: float = 0.0
    git_commit: str = ""
    scenarios: list[EvalScenarioResult] = Field(default_factory=list)


class HumanEditRecord(BaseModel):
    id: str
    ts: str
    goal_id: str | None = None
    subtask_id: str | None = None
    role_profile: str = ""
    artifact_path: str = ""
    before_text: str = ""
    after_text: str = ""
    diff_summary: str = ""
    note: str = ""


class AuditProposalRecord(BaseModel):
    id: str
    cycle_id: str
    created_at: str
    title: str
    evidence: str
    target_files: list[str] = Field(default_factory=list)
    risk: Literal["low", "medium", "high"] = "low"
    diff_hint: str = ""
    status: Literal["pending", "adopted", "skipped", "later", "reverted"] = "pending"
    decided_at: str | None = None
    backup_ref: str | None = None
    eval_run_id: str | None = None


# === Attention & Alertes ===


class AlertRecord(BaseModel):
    id: str
    ts: str
    channel: str
    urgency: UrgencyLiteral
    message: str
    reason: str
    status: Literal["sent", "acked", "too_noisy"]
    acked_at: str | None = None


class VipContact(BaseModel):
    name: str
    identifiers: list[str] = Field(default_factory=list)
    default_urgency: UrgencyLiteral = 2


class AttentionRules(BaseModel):
    quiet_start: str = "23:00"
    quiet_end: str = "08:00"
    timezone: str = "Europe/Paris"
    max_calls_per_day: int = 3
    vip_contacts: list[VipContact] = Field(default_factory=list)
    min_urgency_for_call: UrgencyLiteral = 3


# === Approbations ===


class ApprovalItem(BaseModel):
    id: str
    tool_name: str
    description: str
    args: dict[str, Any] = Field(default_factory=dict)
    risk: HighRiskLiteral
    created_at: str
    expires_at: str
    status: Literal["pending", "approved", "denied", "expired"] = "pending"
    task_id: str | None = None
    target: str = ""
    artifact_ref: str = ""
    review_score: int | None = None
    reversible: bool = True
    decided_at: str | None = None


class ApprovalDecisionRequest(BaseModel):
    approved: bool


# === Integrations & Capteurs ===


class IntegrationInfo(BaseModel):
    id: str
    name: str
    priority: Literal[1, 2, 3]
    enabled: bool
    connected: bool
    last_sync: str | None = None
    description: str
    tools: list[str] = Field(default_factory=list)
    auth_type: Literal["oauth", "api_key", "url", "csv"] = "api_key"
    oauth_provider: str | None = None
    authorize_url: str | None = None
    oauth_client_configured: bool = False


class SensorState(BaseModel):
    sensor: SensorName
    active: bool
    paused: bool
    detail: str = ""


class BlacklistConfig(BaseModel):
    apps: list[str] = Field(default_factory=list)
    global_paused: bool = False
    sensors: list[SensorState] = Field(default_factory=list)


# === Systeme ===


class SystemAutostartConfig(BaseModel):
    enabled: bool
    supported: bool = True
    desktop_file: str = ""
    detail: str = ""


class SystemAutostartUpdate(BaseModel):
    enabled: bool


# === Autonomie & Taches de fond ===


AutonomyModeLiteral = Literal["supervised", "autonomous"]
AutonomousTaskStatus = Literal["queued", "running", "completed", "failed", "cancelled"]


class AutonomyPolicyConfig(BaseModel):
    mode: AutonomyModeLiteral = "supervised"
    max_auto_risk: RiskLevelLiteral = 2
    allowed_domains: list[str] = Field(default_factory=list)
    blocked_domains: list[str] = Field(
        default_factory=lambda: ["paypal.com", "stripe.com", "impots.gouv.fr"]
    )
    allow_browser_in_untrusted: bool = True
    block_shell_in_untrusted: bool = True
    max_steps: int = Field(default=0, ge=0, le=1000)
    max_cost_usd: float = Field(default=10.0, ge=0.01, le=100.0)
    emergency_stop: bool = False


class AutonomyPolicyUpdate(BaseModel):
    mode: AutonomyModeLiteral | None = None
    max_auto_risk: RiskLevelLiteral | None = None
    allowed_domains: list[str] | None = None
    blocked_domains: list[str] | None = None
    allow_browser_in_untrusted: bool | None = None
    block_shell_in_untrusted: bool | None = None
    max_steps: int | None = Field(default=None, ge=0, le=1000)
    max_cost_usd: float | None = Field(default=None, ge=0.01, le=100.0)
    emergency_stop: bool | None = None


class AutonomousTaskCreate(BaseModel):
    goal: str = Field(min_length=1, max_length=4000)
    max_steps: int | None = Field(default=None, ge=1, le=1000)
    max_cost_usd: float | None = Field(default=None, ge=0.01, le=100.0)
    notify_on_finish: bool = True
    role: str = "agent"


class AutonomousTaskRecord(BaseModel):
    id: str
    goal: str
    status: AutonomousTaskStatus = "queued"
    iterations: int = 0
    max_iterations: int = 0
    tokens_used: int = 0
    cost_usd: float = 0.0
    current_step: str = ""
    result_summary: str = ""
    error: str | None = None
    notify_on_finish: bool = True
    created_at: str
    started_at: str | None = None
    finished_at: str | None = None


class AutonomyAuditEntry(BaseModel):
    id: str
    ts: str
    task_id: str | None = None
    tool_name: str
    risk: RiskLevelLiteral = 0
    status: str
    target: str = ""
    summary: str = ""
    error: str | None = None


class MCPServerStatus(BaseModel):
    name: str
    enabled: bool
    transport: str
    connected: bool
    tools_count: int = 0
    tools: list[str] = Field(default_factory=list)
    error: str | None = None


# === Orchestration par objectifs & sous-agents ===


GoalStatus = Literal[
    "planning",
    "running",
    "verifying",
    "waiting_user",
    "waiting_approval",
    "sleeping",
    "paused",
    "paused_budget",
    "completed",
    "failed",
    "abandoned",
    "cancelled",
]
SubtaskStatus = Literal[
    "pending",
    "running",
    "stalled",
    "retrying",
    "completed",
    "failed",
    "blocked",
    "skipped",
]
GoalEventKind = Literal[
    "plan",
    "spawn",
    "watchdog",
    "steer",
    "switch_model",
    "split",
    "verify",
    "pause",
    "resume",
    "sleep",
    "wake",
    "pivot",
    "revenue_check",
    "secret_request",
    "complete",
    "error",
]


SecretCategory = Literal["password", "iban", "totp", "api_key", "card", "note"]


class VaultSecretMetadata(BaseModel):
    key: str
    category: SecretCategory = "password"
    label: str = ""
    domain: str = ""
    created_at: str
    updated_at: str


class VaultSecretCreate(BaseModel):
    key: str = Field(min_length=1, max_length=120)
    value: str = Field(min_length=1, max_length=4096)
    category: SecretCategory = "password"
    label: str = ""
    domain: str = ""


class PendingSecretRequest(BaseModel):
    key: str
    category: SecretCategory = "password"
    reason: str
    domain: str = ""
    requested_at: str


class GoalSecretSubmitRequest(BaseModel):
    key: str = Field(min_length=1, max_length=120)
    value: str = Field(min_length=1, max_length=4096)
    category: SecretCategory = "password"
    label: str = ""
    domain: str = ""
    resume: bool = True


class GoalAutonomyScope(BaseModel):
    extra_allowed_domains: list[str] = Field(default_factory=list)
    unblock_domains: list[str] = Field(default_factory=list)
    extra_auto_approve_tools: list[str] = Field(default_factory=list)
    max_spend_eur: float = Field(default=0.0, ge=0.0, le=10000.0)
    spent_eur: float = Field(default=0.0, ge=0.0)


RevenueProviderLiteral = Literal["stripe", "polar", "manual_ledger"]


def _default_revenue_providers() -> list[RevenueProviderLiteral]:
    return ["manual_ledger"]


class RevenueOracleConfig(BaseModel):
    target_eur: float = Field(default=1.0, gt=0.0)
    currency: str = "EUR"
    providers: list[RevenueProviderLiteral] = Field(default_factory=_default_revenue_providers)
    baseline_eur: float = 0.0
    since: str | None = None
    self_emails: list[str] = Field(default_factory=list)
    self_card_fingerprints: list[str] = Field(default_factory=list)
    require_payout: bool = False
    last_observed_eur: float = 0.0
    last_checked_at: str | None = None
    achieved: bool = False


class RevenueEventCreate(BaseModel):
    amount_eur: float = Field(gt=0.0)
    source: str = "manual"
    reference: str = ""
    goal_id: str | None = None


class GoalWakeRequest(BaseModel):
    reason: str = ""
    event_payload: str = ""


class MissionOfferRecord(BaseModel):
    provider: Literal["polar", "stripe"]
    product_id: str
    checkout_url: str
    name: str = ""
    price_eur: float
    billing_type: Literal["one_time", "recurring_monthly"] = "one_time"
    created_at: str


class MissionDeploymentRecord(BaseModel):
    provider: Literal["cloudflare_pages", "cloudflare_workers", "vercel"]
    project_name: str
    url: str
    deployment_id: str = ""
    status_code: int = 0
    healthy: bool = False
    checked_at: str


class SandboxStatusResponse(BaseModel):
    status: Literal["ready", "building", "docker_unavailable", "error"]
    sandbox_ready: bool = False
    sandbox_url: str = ""
    image: str = "jarvis-mission-sandbox:2.0.0"
    container_name: str = ""
    detail: str = ""


class MissionConfig(BaseModel):
    kind: Literal["general", "earn"] = "general"
    persistent: bool = False
    user_paused: bool = False
    stop_loss_usd: float | None = Field(default=None, gt=0.0, le=500.0)
    max_wall_days: int | None = Field(default=None, ge=1, le=365)
    lessons: list[str] = Field(default_factory=list)
    offers: list[MissionOfferRecord] = Field(default_factory=list)
    deployments: list[MissionDeploymentRecord] = Field(default_factory=list)
    domains: list[dict[str, Any]] = Field(default_factory=list)
    last_funnel_metrics: dict[str, Any] | None = None


SpendingModeLiteral = Literal["ledger_only", "prepaid_api", "virtual_card"]


def _default_allowed_merchants() -> list[str]:
    return ["porkbun.com", "cloudflare.com", "stripe.com"]


class SpendingPolicyConfig(BaseModel):
    mode: SpendingModeLiteral = "ledger_only"
    frozen: bool = False
    per_tx_max_eur: float = Field(default=5.0, ge=0.0, le=10000.0)
    daily_max_eur: float = Field(default=10.0, ge=0.0, le=50000.0)
    global_monthly_max_eur: float = Field(default=30.0, ge=0.0, le=100000.0)
    allowed_merchants: list[str] = Field(default_factory=_default_allowed_merchants)


class SpendingPolicyUpdate(BaseModel):
    mode: SpendingModeLiteral | None = None
    frozen: bool | None = None
    per_tx_max_eur: float | None = Field(default=None, ge=0.0, le=10000.0)
    daily_max_eur: float | None = Field(default=None, ge=0.0, le=50000.0)
    global_monthly_max_eur: float | None = Field(default=None, ge=0.0, le=100000.0)
    allowed_merchants: list[str] | None = None


class SpendingLedgerEntry(BaseModel):
    reference: str
    idempotency_key: str = ""
    amount_eur: float
    merchant: str
    purpose: str
    goal_id: str | None = None
    provider: str = "ledger_only"
    status: str = "pending"
    requires_human_payment: bool = True
    reason: str = ""
    recorded_at: str
    confirmed_at: str | None = None
    rejected_at: str | None = None


class SpendingLedgerResponse(BaseModel):
    entries: list[SpendingLedgerEntry] = Field(default_factory=list)
    total: int = 0
    limit: int = 25
    offset: int = 0
    daily_spent_eur: float = 0.0
    monthly_spent_eur: float = 0.0
    policy: SpendingPolicyConfig = Field(default_factory=SpendingPolicyConfig)


class VirtualCardCreate(BaseModel):
    number: str = Field(min_length=12, max_length=25)
    exp: str = Field(min_length=4, max_length=7)
    cvc: str = Field(min_length=3, max_length=4)
    holder: str = Field(min_length=1, max_length=120)


class VirtualCardStatus(BaseModel):
    configured: bool = False
    last4: str = ""
    exp: str = ""


class EarnMissionCreate(BaseModel):
    max_spend_eur: float = Field(default=0.0, ge=0.0, le=10000.0)
    stop_loss_usd: float | None = Field(default=15.0, gt=0.0, le=500.0)
    max_wall_days: int | None = Field(default=7, ge=1, le=365)
    target_eur: float = Field(default=1.0, gt=0.0, le=100000.0)
    tools: list[str] | None = None
    allow_shell: bool = False
    unblock_domains: list[str] | None = None
    self_emails: list[str] = Field(default_factory=list)
    self_card_fingerprints: list[str] = Field(default_factory=list)
    require_payout: bool = False
    extra_instructions: str = Field(default="", max_length=2000)
    orchestrator_model: str | None = None
    notify_on_finish: bool = True


class GoalCreate(BaseModel):
    goal: str = Field(min_length=1, max_length=8000)
    max_cost_usd: float = Field(default=0.0, ge=0.0, le=100.0)
    orchestrator_model: str | None = None
    allowed_models: list[str] | None = None
    notify_on_finish: bool = True
    autonomy_scope: GoalAutonomyScope | None = None
    revenue_oracle: RevenueOracleConfig | None = None
    mission_config: MissionConfig | None = None


class GoalSteerRequest(BaseModel):
    message: str = Field(default="", max_length=4000)
    resume: bool = True
    extra_budget_usd: float | None = Field(default=None, ge=0.05, le=100.0)


class SubagentRunRecord(BaseModel):
    id: str
    goal_id: str
    subtask_id: str
    model: str
    provider: str = ""
    role_profile: str = "general"
    status: SubtaskStatus = "running"
    iterations: int = 0
    max_iterations: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    last_tool: str = ""
    last_heartbeat_at: str = ""
    error: str | None = None
    result_summary: str = ""
    started_at: str = ""
    finished_at: str | None = None


class HandoffDoneCheck(BaseModel):
    status: Literal["pass", "fail"]
    reason: str = ""


class SubtaskHandoff(BaseModel):
    task_id: str
    from_role: str
    to_role: str = "orchestrator"
    status: Literal["ready", "blocked", "needs_decision"]
    output: str
    evidence: list[str] = Field(default_factory=list)
    done_check: HandoffDoneCheck
    open_questions: list[str] = Field(default_factory=list)


class SubtaskRecord(BaseModel):
    id: str
    goal_id: str
    title: str
    description: str = ""
    instructions: str = ""
    done_when: str = ""
    role_profile: str = "general"
    assigned_model: str = "deepseek/deepseek-v4.1-flash-1017"
    depends_on: list[str] = Field(default_factory=list)
    status: SubtaskStatus = "pending"
    attempt: int = 0
    max_attempts: int = 2
    result: str = ""
    handoff: SubtaskHandoff | None = None
    error: str | None = None
    runs: list[SubagentRunRecord] = Field(default_factory=list)
    created_at: str = ""
    updated_at: str = ""


class GoalEventRecord(BaseModel):
    id: str
    goal_id: str
    ts: str
    kind: GoalEventKind
    subtask_id: str | None = None
    run_id: str | None = None
    message: str
    metadata: dict[str, Any] = Field(default_factory=dict)


class GoalRecord(BaseModel):
    id: str
    title: str
    goal: str
    status: GoalStatus = "planning"
    success_criteria: list[str] = Field(default_factory=list)
    verified_criteria: list[str] = Field(default_factory=list)
    orchestrator_model: str = "gemini-4-argon"
    allowed_models: list[str] = Field(default_factory=list)
    tokens_used: int = 0
    cost_usd: float = 0.0
    max_cost_usd: float = 1.5
    progress_pct: int = 0
    current_phase: str = "Planification"
    final_summary: str = ""
    pause_reason: str | None = None
    wake_at: str | None = None
    sleep_reason: str | None = None
    pivot_count: int = 0
    autonomy_scope: GoalAutonomyScope | None = None
    revenue_oracle: RevenueOracleConfig | None = None
    mission_config: MissionConfig | None = None
    pending_secret_request: PendingSecretRequest | None = None
    notify_on_finish: bool = True
    subtasks: list[SubtaskRecord] = Field(default_factory=list)
    events: list[GoalEventRecord] = Field(default_factory=list)
    created_at: str
    updated_at: str
    finished_at: str | None = None


# === Profils vocaux (verification du locuteur) ===


class VoiceProfileRecord(BaseModel):
    id: str
    name: str
    role: str = "ami"
    sample_count: int = 1
    duration_sec: float = 0.0
    created_at: str
    updated_at: str


class VoiceProfilesConfig(BaseModel):
    enabled: bool = False
    threshold: float = 0.48
    profiles: list[VoiceProfileRecord] = Field(default_factory=list)


class VoiceVerifyResult(BaseModel):
    accepted: bool
    matched_name: str | None = None
    matched_id: str | None = None
    score: float = 0.0
    threshold: float = 0.48
    reason: str = ""


class TtsSettings(BaseModel):
    """Reglages de synthese vocale (vitesse de lecture appliquee a la voix)."""

    speed: float = Field(default=1.4, ge=0.5, le=2.0)


class TtsSettingsUpdate(BaseModel):
    speed: float | None = Field(default=None, ge=0.5, le=2.0)


# === Systeme, version et sauvegardes ===


class VersionInfo(BaseModel):
    version: str
    schema_version: int
    python: str
    platform: str
    data_dir: str
    started_at: str
    uptime_seconds: int


class UpdateStatus(BaseModel):
    current_version: str
    latest_version: str | None = None
    update_available: bool = False
    release_url: str | None = None
    published_at: str | None = None
    checked_at: str
    detail: str = ""


class BackupRecord(BaseModel):
    name: str
    size_bytes: int
    created_at: str


class BackupConfig(BaseModel):
    directory: str
    keep: int
    last_backup_at: str | None = None
    backups: list[BackupRecord] = Field(default_factory=list)


# === Venture Studio (Couche CEO multi-projets) ===


VentureType = Literal["micro_saas", "dev_tool", "tiktok_channel", "digital_product"]
VentureStatus = Literal[
    "ideating",
    "building",
    "launching",
    "measuring",
    "scaling",
    "paused",
    "killed",
]
CeoDecisionAction = Literal["spawn", "pivot", "kill", "scale", "pause", "hold"]
CeoStatusLiteral = Literal["active", "idle", "paused"]


def _default_venture_types() -> list[VentureType]:
    return ["micro_saas", "digital_product", "tiktok_channel"]


class VentureStudioConfig(BaseModel):
    enabled: bool = False
    max_active_ventures: int = Field(default=3, ge=1, le=5)
    review_interval_minutes: int = Field(default=60, ge=5, le=1440)
    portfolio_stop_loss_usd: float = Field(default=25.0, ge=1.0, le=500.0)
    default_venture_llm_budget_usd: float = Field(default=5.0, ge=0.5, le=100.0)
    default_venture_spend_eur: float = Field(default=0.0, ge=0.0, le=100.0)
    kill_after_days_no_traction: int = Field(default=4, ge=1, le=60)
    min_hours_before_pivot: float = Field(default=12.0, ge=0.0, le=168.0)
    min_hours_between_pivots: float = Field(default=12.0, ge=0.0, le=168.0)
    require_idea_approval: bool = True
    idea_approval_timeout_seconds: int = Field(default=300, ge=10, le=86400)
    allowed_venture_types: list[VentureType] = Field(default_factory=_default_venture_types)


class VentureStudioConfigUpdate(BaseModel):
    enabled: bool | None = None
    max_active_ventures: int | None = Field(default=None, ge=1, le=5)
    review_interval_minutes: int | None = Field(default=None, ge=5, le=1440)
    portfolio_stop_loss_usd: float | None = Field(default=None, ge=1.0, le=500.0)
    default_venture_llm_budget_usd: float | None = Field(default=None, ge=0.5, le=100.0)
    default_venture_spend_eur: float | None = Field(default=None, ge=0.0, le=100.0)
    kill_after_days_no_traction: int | None = Field(default=None, ge=1, le=60)
    min_hours_before_pivot: float | None = Field(default=None, ge=0.0, le=168.0)
    min_hours_between_pivots: float | None = Field(default=None, ge=0.0, le=168.0)
    require_idea_approval: bool | None = None
    idea_approval_timeout_seconds: int | None = Field(default=None, ge=10, le=86400)
    allowed_venture_types: list[VentureType] | None = None


class VentureRecord(BaseModel):
    id: str
    name: str
    venture_type: VentureType = "micro_saas"
    status: VentureStatus = "ideating"
    goal_id: str | None = None
    thesis: str = ""
    allocated_llm_budget_usd: float = 5.0
    allocated_spend_eur: float = 0.0
    llm_cost_usd: float = 0.0
    revenue_eur: float = 0.0
    visitors: int = 0
    paid_orders: int = 0
    pivot_count: int = 0
    last_pivoted_at: str | None = None
    kill_reason: str | None = None
    created_at: str
    updated_at: str
    last_evaluated_at: str | None = None


class CeoDecisionRecord(BaseModel):
    id: str
    venture_id: str | None = None
    action: CeoDecisionAction
    rationale: str
    metrics_snapshot: dict[str, Any] = Field(default_factory=dict)
    created_at: str


class VentureStudioOverview(BaseModel):
    ceo_status: CeoStatusLiteral = "idle"
    ceo_model: str = ""
    next_cycle_at: str | None = None
    last_cycle_at: str | None = None
    pause_reason: str | None = None
    config: VentureStudioConfig = Field(default_factory=VentureStudioConfig)
    active_ventures_count: int = 0
    total_revenue_eur: float = 0.0
    total_llm_cost_usd: float = 0.0
    total_spend_eur: float = 0.0
    ventures: list[VentureRecord] = Field(default_factory=list)
    recent_decisions: list[CeoDecisionRecord] = Field(default_factory=list)


class MemoryGraphNode(BaseModel):
    id: str
    name: str
    type: str
    importance: float = 0.5
    mention_count: int = 0
    fact_count: int = 0


class MemoryGraphEdge(BaseModel):
    source: str
    target: str
    relation: str
    weight: float = 1.0


class MemoryCardFact(BaseModel):
    id: str
    text: str
    category: str = "general"
    updated_at: str


class MemoryCardLink(BaseModel):
    relation: str
    direction: Literal["out", "in"]
    entity_id: str
    name: str
    type: str


class MemoryEntityCard(BaseModel):
    id: str
    name: str
    type: str
    aliases: list[str] = Field(default_factory=list)
    summary: str = ""
    facts: list[MemoryCardFact] = Field(default_factory=list)
    links: list[MemoryCardLink] = Field(default_factory=list)


class MemoryGraph(BaseModel):
    nodes: list[MemoryGraphNode] = Field(default_factory=list)
    edges: list[MemoryGraphEdge] = Field(default_factory=list)
    generated_at: str


class MemoryArchiveImportRequest(BaseModel):
    filename: str | None = None
    content_base64: str | None = None
    local_path: str | None = None
    source: Literal["auto", "instagram", "whatsapp", "imessage", "chatgpt", "claude", "notes"] = (
        "auto"
    )
    owner: str = "Tom"
    max_chunks: int = Field(default=40, ge=1, le=200)
    use_llm: bool = True
    dry_run: bool = False


class MemoryArchiveImportResult(BaseModel):
    cancelled: bool = False
    dry_run: bool = False
    messages_loaded: int = 0
    owner_messages: int = 0
    conversations: int = 0
    chunks_planned: int = 0
    chunks_processed: int = 0
    style_samples: int = 0
    facts_created: int = 0
    entities: int = 0
    links: int = 0


class MemoryArchiveImportJobStatus(BaseModel):
    job_id: str
    status: Literal["running", "completed", "cancelled", "failed"] = "running"
    phase: str = "extraction"
    progress_pct: int = 0
    chunks_processed: int = 0
    chunks_total: int = 0
    elapsed_seconds: float = 0.0
    eta_seconds: float | None = None
    messages_loaded: int = 0
    owner_messages: int = 0
    conversations: int = 0
    style_samples: int = 0
    facts_created: int = 0
    entities: int = 0
    links: int = 0
    error: str | None = None
    result: MemoryArchiveImportResult | None = None


# === Studio TikTok : un sous-agent par projet ===

TikTokRunStatus = Literal[
    "queued",
    "creating",
    "reviewing",
    "correcting",
    "ready",
    "refused",
    "failed",
    "stopped",
    "interrupted",
    "review_unavailable",
]


class TikTokDefect(BaseModel):
    timestamp: str
    severity: Literal["grave", "mineur"]
    description: str


class TikTokRun(BaseModel):
    id: str
    project_id: str
    status: TikTokRunStatus
    trigger: Literal["manual", "agent", "schedule", "catchup"]
    session_id: str
    session_started: bool = False
    # Un fichier plus ancien n'est pas le résultat attendu : début de la création ou correction.
    fresh_after: str | None = None
    corrections: int = 0
    defects: list[TikTokDefect] = Field(default_factory=list)
    source_path: str | None = None
    delivered_path: str | None = None
    caption: str = ""
    pinned_comment: str = ""
    error: str | None = None
    forced: bool = False
    created_at: str
    started_at: str | None = None
    finished_at: str | None = None


class TikTokScheduleRequest(BaseModel):
    enabled: bool = False
    time: str = Field(default="18:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    days: list[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4, 5, 6])

    @field_validator("days")
    @classmethod
    def _valid_days(cls, days: list[int]) -> list[int]:
        if not days or len(set(days)) != len(days) or any(d not in range(7) for d in days):
            raise ValueError("Choisis au moins un jour, de 0 (lundi) à 6 (dimanche).")
        return sorted(days)


class TikTokSchedule(TikTokScheduleRequest):
    handled_until: str | None = None
    pending_catchup: str | None = None


class TikTokProject(BaseModel):
    id: str
    name: str
    schedule: TikTokSchedule
    active_run: TikTokRun | None = None
    recent_runs: list[TikTokRun] = Field(default_factory=list)


class TikTokCatchupRequest(BaseModel):
    accept: bool
