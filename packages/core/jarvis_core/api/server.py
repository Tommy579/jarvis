"""Application FastAPI + WebSocket pour jarvis-core (section 1.1 et 1.2)."""

from __future__ import annotations

import asyncio
import atexit
import base64
import hashlib
import hmac
import html
import inspect
import json
import logging
import os
import platform
import re
import secrets
import shutil
import subprocess
import threading
import time
import uuid
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, AsyncIterator
from urllib.parse import quote

import httpx
import yaml
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from jarvis_shared.models import ImageAttachment, SystemEvent, ToolCall, ToolResult
from jarvis_shared.notifications import NotificationOrder
from jarvis_shared.rest_models import (
    AlertRecord,
    ApprovalDecisionRequest,
    ApprovalItem,
    AttentionRules,
    AuditProposalRecord,
    AutonomousTaskCreate,
    AutonomousTaskRecord,
    AutonomousTaskStatus,
    AutonomyAuditEntry,
    AutonomyPolicyConfig,
    AutonomyPolicyUpdate,
    BackupConfig,
    BackupRecord,
    BlacklistConfig,
    ChatMessage,
    DailyUsageItem,
    EarnMissionCreate,
    EvalRunRecord,
    EvalScenarioResult,
    EvalSuiteResult,
    FactCreate,
    FactRecord,
    FactUpdate,
    GoalCreate,
    GoalRecord,
    GoalSecretSubmitRequest,
    GoalSteerRequest,
    GoalWakeRequest,
    HumanEditRecord,
    IntegrationInfo,
    MCPServerStatus,
    MemoryArchiveImportJobStatus,
    MemoryArchiveImportRequest,
    MemoryArchiveImportResult,
    MemoryEntityCard,
    MemoryExport,
    MemoryGraph,
    OnboardingAnswerRequest,
    OnboardingStatus,
    PersonRecord,
    RevenueEventCreate,
    RoleModelConfig,
    SandboxStatusResponse,
    SensitivityLevel,
    SensorState,
    SpendingLedgerResponse,
    SpendingPolicyConfig,
    SpendingPolicyUpdate,
    SystemAutostartConfig,
    SystemAutostartUpdate,
    ToolCallRecord,
    TtsSettings,
    TtsSettingsUpdate,
    UpdateRoleModelRequest,
    UpdateStatus,
    VaultSecretCreate,
    VaultSecretMetadata,
    VentureRecord,
    VentureStudioConfigUpdate,
    VentureStudioOverview,
    VersionInfo,
    VipContact,
    VirtualCardCreate,
    VirtualCardStatus,
    VoiceProfilesConfig,
    VoiceVerifyResult,
    WikiPage,
    WikiUpdate,
)
from jarvis_shared.version import app_version
from jarvis_shared.ws_protocol import ClientWsEvent, SensorName
from pydantic import BaseModel, Field, TypeAdapter, ValidationError

from ..agent.heartbeat_orchestrator import HeartbeatDomain, HeartbeatOrchestrator
from ..audio_ducking import SystemAudioDucker
from ..autostart import get_autostart_status, set_autostart_enabled
from ..backup import (
    BackupError,
    backup_database,
    backup_dir_for,
    backup_keep,
    latest_backup,
    list_backups,
)
from ..doctor import collect_checks, format_report, worst_status
from ..integrations import (
    AppleCalendarIntegration,
    FinanceIntegration,
    GitHubProbesIntegration,
    GmailIntegration,
    GoogleCalendarIntegration,
    GoogleContactsIntegration,
    HealthIntegration,
    HomeAssistantIntegration,
    IntegrationRegistry,
    LibreFmIntegration,
    NotionIntegration,
    OutlookCalendarIntegration,
    OutlookMailIntegration,
    SpotifyIntegration,
    TikTokIntegration,
    WeatherTransportIntegration,
)
from ..integrations.base import (
    GoogleOAuthIntegration,
    MicrosoftOAuthIntegration,
    build_google_oauth_authorize_url,
    build_microsoft_oauth_authorize_url,
    build_spotify_oauth_authorize_url,
    build_tiktok_oauth_authorize_url,
    default_oauth_redirect_uri,
    delete_secret_env_0600,
    write_secret_env_0600,
)
from ..integrations.heartbeat import (
    HeartbeatConnector,
    HeartbeatEnv,
    default_heartbeat_env,
    format_heartbeat_webhook_event,
    resolve_heartbeat_env,
    verify_heartbeat_signature,
)
from ..integrations.heartbeat import (
    format_daily_digest as format_heartbeat_daily_digest,
)
from ..integrations.trading_bot import (
    format_trading_webhook_event,
    read_trading_status,
    resolve_trader_state_dir,
)
from ..llm.gemini import GeminiProvider
from ..llm.router import normalize_thinking_mode
from ..memory.import_legacy import import_legacy_profile
from ..memory.schema import MemoryDatabase, utc_now_iso
from ..memory.storage import MemoryStorage
from ..memory.style_profile import StyleProfileStore
from ..missions import EarnPreflightError, build_earn_mission
from ..notifications.policy import PolicyStore
from ..onboarding.service import OnboardingService
from ..resources import (
    resolve_base_root as _resolve_base_root,
)
from ..resources import (
    resolve_config_dir as _resolve_config_dir,
)
from ..resources import (
    resolve_web_dist as _resolve_web_dist,
)
from ..runtime import JarvisRuntime, build_runtime
from ..sandbox_runner import set_active_sandbox_manager
from ..scheduler.briefings import (
    agenda_from_events,
    build_evening_review,
    build_morning_briefing,
    select_important_week_events,
    split_agenda_today_and_week,
)
from ..scheduler.routines import RoutineScheduler
from ..security import (
    SecretStore,
    SlidingWindowRateLimiter,
    get_configured_api_auth,
    mask_api_key,
    redact_sensitive_text,
    sign_session_cookie,
    verify_action_token,
    verify_api_token,
    verify_session_cookie,
)
from ..skills import get_default_skills_dir, load_skills
from ..updates import check_for_update
from ..voice_profiles import VoiceProfileStore, decode_audio_to_16k
from .tiktok_routes import register_tiktok_routes

logger = logging.getLogger(__name__)


class UpdateSubagentModelsRequest(BaseModel):
    models: list[str]


class _SentenceTtsStreamer:
    """Synthese vocale par phrase pendant le streaming d'un tour.

    La voix demarre des la premiere phrase complete au lieu d'attendre `assistant.done` :
    sur une reponse de trois phrases, cela avance la lecture de plusieurs secondes.
    """

    MIN_CHARS = 12
    MAX_CHARS = 240
    _SENTENCE_END = re.compile(r"(?<=[.!?…])\s+|\n+")

    def __init__(
        self,
        synthesize: Any,
        send_chunk: Any,
        *,
        enabled: bool = True,
    ) -> None:
        self._synthesize = synthesize
        self._send_chunk = send_chunk
        self._buffer = ""
        self._pending = ""
        self._queue: asyncio.Queue[str | None] = asyncio.Queue()
        self._seq = 0
        self.enabled = enabled
        self._closed = False
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        if self.enabled and self._task is None:
            self._task = asyncio.create_task(self._run())

    def feed(self, chunk: str) -> None:
        """Appele pour chaque token du flux : met de cote les phrases completes."""
        if not self.enabled or self._closed or not chunk:
            return
        self._buffer += chunk
        for sentence in self._extract(final=False):
            self._queue.put_nowait(sentence)

    def flush(self) -> None:
        """Envoie le texte en attente avant un appel d'outil sans fermer le flux."""
        if not self.enabled or self._closed:
            return
        for sentence in self._extract(final=True):
            self._queue.put_nowait(sentence)

    def _extract(self, *, final: bool) -> list[str]:
        """Extrait les phrases completes ; les fragments trop courts sont fusionnes avec la suite."""
        sentences: list[str] = []
        while True:
            match = self._SENTENCE_END.search(self._buffer)
            if not match:
                break
            candidate = self._buffer[: match.start()].strip()
            self._buffer = self._buffer[match.end() :]
            if not candidate:
                continue
            merged = f"{self._pending} {candidate}".strip() if self._pending else candidate
            if len(merged) < self.MIN_CHARS:
                self._pending = merged
                continue
            self._pending = ""
            sentences.append(merged[: self.MAX_CHARS])
        if final:
            tail = f"{self._pending} {self._buffer}".strip()
            self._pending = ""
            self._buffer = ""
            if tail:
                sentences.append(tail[: self.MAX_CHARS])
        return sentences

    def close(self) -> None:
        if not self.enabled or self._closed:
            return
        self._closed = True
        for sentence in self._extract(final=True):
            self._queue.put_nowait(sentence)
        self._queue.put_nowait(None)

    def cancel(self) -> None:
        """Interrompt immediatement la synthese en cours (ex: barge-in utilisateur)."""
        self._closed = True
        self._buffer = ""
        self._pending = ""
        while not self._queue.empty():
            try:
                self._queue.get_nowait()
            except asyncio.QueueEmpty:
                break
        if self._task is not None and not self._task.done():
            self._task.cancel()

    async def _run(self) -> None:
        while True:
            sentence = await self._queue.get()
            if sentence is None:
                break
            try:
                audio, _sample_rate = await self._synthesize(sentence)
            except Exception:
                logger.debug("TTS phrase impossible", exc_info=True)
                continue
            if not audio:
                continue
            self._seq += 1
            try:
                await self._send_chunk(self._seq, audio)
            except Exception:
                return

    async def wait(self, timeout: float = 30.0) -> None:
        if self._task is None:
            return
        try:
            await asyncio.wait_for(self._task, timeout=timeout)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            self._task.cancel()


SLUG_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
CLIENT_WS_ADAPTER = TypeAdapter(ClientWsEvent)


class SendMessageRequest(BaseModel):
    text: str


class ApiKeyUpdateRequest(BaseModel):
    api_key: str = Field(min_length=1)


class SensorToggleRequest(BaseModel):
    paused: bool


class IntegrationConfigureRequest(BaseModel):
    token: str = ""
    url: str = ""
    csv_text: str = ""
    client_id: str = ""
    client_secret: str = ""


class PersonCreateRequest(BaseModel):
    name: str = Field(min_length=1)
    relation: str = "contact"
    birthday: str | None = None
    contact_ref: str | None = None
    notes: str = ""


class VoiceTranscribeRequest(BaseModel):
    audio_base64: str = Field(min_length=1)
    mime_type: str = "audio/wav"
    wake_threshold: float | None = Field(default=None, ge=0.15, le=0.75)


class VoiceSpeakRequest(BaseModel):
    text: str = Field(min_length=1)


class VoiceProfileCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    role: str = Field(default="ami", max_length=32)
    audio_base64: str = Field(min_length=1)
    mime_type: str = "audio/wav"


class VoiceProfileSampleRequest(BaseModel):
    audio_base64: str = Field(min_length=1)
    mime_type: str = "audio/wav"


class VoiceProfileSettingsRequest(BaseModel):
    enabled: bool | None = None
    threshold: float | None = Field(default=None, ge=0.25, le=0.85)


class VoiceDuckingRequest(BaseModel):
    active: bool
    ratio: float = Field(default=0.22, ge=0.05, le=0.8)


class CameraController:
    """Controleur materiel de la webcam (/dev/video0) via OpenCV.

    Capture a la frequence maximale de la camera pour l'affichage live (MJPEG),
    tout en conservant un instantane d'analyse mis a jour a 1 Hz maximum.
    """

    def __init__(self, device_index: int = 0, analysis_interval_seconds: float = 1.0) -> None:
        self.device_index = device_index
        self.analysis_interval_seconds = max(0.1, float(analysis_interval_seconds))
        self._lock = threading.Lock()
        self._frame_cond = threading.Condition()
        self._frame_seq = 0
        self._cap: Any = None
        self._running = False
        self._thread: threading.Thread | None = None
        self.latest_jpeg: bytes | None = None
        self.analysis_jpeg: bytes | None = None
        self._last_analysis_ts: float = 0.0
        self.fps: float = 0.0
        self.last_error: str | None = None

    @property
    def is_active(self) -> bool:
        return self._running and self._cap is not None

    def _store_frame(self, jpeg_bytes: bytes, now_mono: float | None = None) -> None:
        now = time.monotonic() if now_mono is None else now_mono
        self.latest_jpeg = jpeg_bytes
        if (
            self.analysis_jpeg is None
            or (now - self._last_analysis_ts) >= self.analysis_interval_seconds
        ):
            self.analysis_jpeg = jpeg_bytes
            self._last_analysis_ts = now
        with self._frame_cond:
            self._frame_seq += 1
            self._frame_cond.notify_all()

    def start(self) -> tuple[bool, str]:
        with self._lock:
            if self._running and self._cap is not None:
                return True, "Caméra active (/dev/video0)"
            try:
                import cv2

                cap = cv2.VideoCapture(self.device_index)
                if cap is None or not cap.isOpened():
                    if cap is not None:
                        cap.release()
                    self.last_error = "Caméra introuvable ou occupée (/dev/video0)."
                    return False, self.last_error
                try:
                    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                except Exception:
                    pass
                try:
                    raw_fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
                    self.fps = raw_fps if 1.0 <= raw_fps <= 240.0 else 0.0
                except Exception:
                    self.fps = 0.0
                ret, frame = cap.read()
                if ret and frame is not None:
                    ok_enc, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
                    if ok_enc:
                        self._store_frame(buf.tobytes())
                self._cap = cap
                self._running = True
                self.last_error = None
                self._thread = threading.Thread(target=self._capture_loop, daemon=True)
                self._thread.start()
                return True, "Caméra active (/dev/video0)"
            except Exception as exc:
                self.last_error = f"Erreur caméra : {exc}"
                return False, self.last_error

    def _capture_loop(self) -> None:
        import cv2

        while self._running:
            cap = self._cap
            if cap is None:
                break
            try:
                ret, frame = cap.read()
                if ret and frame is not None:
                    ok_enc, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
                    if ok_enc:
                        self._store_frame(buf.tobytes())
                else:
                    time.sleep(0.02)
            except Exception as exc:
                self.last_error = str(exc)
                time.sleep(0.02)

    def stop(self) -> None:
        with self._lock:
            self._running = False
            thread = self._thread
            self._thread = None
            cap = self._cap
            self._cap = None
            self.latest_jpeg = None
            self.analysis_jpeg = None
            self._last_analysis_ts = 0.0
            self.fps = 0.0
        with self._frame_cond:
            self._frame_cond.notify_all()
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.0)
        if cap is not None:
            try:
                cap.release()
            except Exception:
                pass

    def wait_next_frame(self, last_seq: int, timeout: float = 0.5) -> tuple[bytes | None, int]:
        with self._frame_cond:
            if self._frame_seq == last_seq and self._running:
                self._frame_cond.wait(timeout=timeout)
            return self.latest_jpeg, self._frame_seq

    def get_jpeg(self) -> bytes | None:
        return self.latest_jpeg

    def get_analysis_jpeg(self) -> bytes | None:
        return self.analysis_jpeg or self.latest_jpeg

    def get_base64(self) -> str | None:
        raw = self.get_analysis_jpeg()
        if not raw:
            return None
        return base64.b64encode(raw).decode("ascii")


class JarvisCoreState:
    def __init__(
        self,
        data_dir: Path | None = None,
        config_dir: Path | None = None,
        legacy_profile_path: Path | None = None,
    ) -> None:
        base_root = _resolve_base_root()
        self.base_root = base_root
        env_override = os.environ.get("JARVIS_ENV_PATH", "").strip()
        self.env_file = Path(env_override).expanduser() if env_override else (base_root / ".env")
        self._is_isolated_test = data_dir is not None
        self._custom_data_dir = data_dir is not None
        if (
            not self._is_isolated_test
            and not os.environ.get("PYTEST_CURRENT_TEST")
            and self.env_file.exists()
        ):
            load_dotenv(self.env_file, override=False)

        self.config_dir = config_dir or _resolve_config_dir(base_root)
        self.data_dir = (
            data_dir
            or Path(os.environ.get("JARVIS_DATA_DIR", str(base_root / "jarvis-data"))).expanduser()
        )
        self.data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.wiki_dir = self.data_dir / "wiki"
        self.secrets = SecretStore()
        self.db = MemoryDatabase(self.data_dir / "jarvis.db")
        self.runtime: JarvisRuntime | None = None
        self.scheduler: RoutineScheduler | None = None
        self.oauth_states: dict[str, dict[str, Any]] = {}
        self._wake_whisper_model: Any = None
        self._wake_whisper_failed: bool = False
        self.voice_profiles = VoiceProfileStore(self.db)
        # Reglages de voix (vitesse de lecture) : relus en base au demarrage et
        # appliques au module TTS, donc valables pour la GUI ET Telegram.
        from ..tts import TtsSettingsStore

        self.tts_settings = TtsSettingsStore(self.db)
        self.style_profile = StyleProfileStore(self.db)
        self.audio_ducker = SystemAudioDucker(enabled=not self._is_isolated_test)
        if not self._is_isolated_test:
            atexit.register(self.audio_ducker.restore)

        legacy_path = legacy_profile_path or (base_root / "jarvis_profile.json")
        if legacy_path.exists():
            import_legacy_profile(legacy_path, self.db, self.wiki_dir)
        else:
            self.wiki_dir.mkdir(parents=True, exist_ok=True)

        self.storage = MemoryStorage(self.data_dir / "jarvis.db", database=self.db)
        self.onboarding = OnboardingService(self.db, self.wiki_dir)
        self.started_at = datetime.now(timezone.utc)
        self.backup_dir = backup_dir_for(self.data_dir)
        self.ws_broadcast_queues: set[asyncio.Queue[tuple[str, dict[str, Any]]]] = set()
        self._ws_fanout_tasks: list[asyncio.Task[Any]] = []
        self._last_proactive_alert_ts: float = 0.0
        self.active_visual_artifact: dict[str, Any] | None = None
        self.pending_telegram_visual: dict[str, Any] | None = None
        self._visual_window_proc: Any | None = None
        self._consumed_action_tokens: OrderedDict[str, float] = OrderedDict()
        self._consumed_action_approvals: OrderedDict[str, float] = OrderedDict()
        self._consumed_oauth_codes: OrderedDict[str, float] = OrderedDict()
        self._action_rate_limiter = SlidingWindowRateLimiter(max_requests=20, window_seconds=60.0)
        self._auth_fail_limiter = SlidingWindowRateLimiter(max_requests=30, window_seconds=60.0)
        self._oauth_rate_limiter = SlidingWindowRateLimiter(max_requests=20, window_seconds=60.0)
        self._webhook_rate_limiter = SlidingWindowRateLimiter(max_requests=30, window_seconds=60.0)
        self.archive_import_jobs: dict[str, dict[str, Any]] = {}
        self.archive_import_cancels: dict[str, asyncio.Event] = {}
        self.integrations = IntegrationRegistry(
            [
                GoogleCalendarIntegration(),
                GmailIntegration(),
                GoogleContactsIntegration(),
                OutlookCalendarIntegration(),
                OutlookMailIntegration(),
                AppleCalendarIntegration(),
                HomeAssistantIntegration(),
                GitHubProbesIntegration(),
                NotionIntegration(),
                WeatherTransportIntegration(enabled=True),
                SpotifyIntegration(),
                LibreFmIntegration(),
                TikTokIntegration(),
                HealthIntegration(),
                FinanceIntegration(),
            ]
        )
        self._load_integrations_state()

        self.models: list[RoleModelConfig] = self._load_models_config()
        raw_roles = self.db.get_setting("role_models")
        if raw_roles:
            try:
                saved_roles = [
                    RoleModelConfig.model_validate(item)
                    for item in json.loads(raw_roles)
                    if isinstance(item, dict) and item.get("role") != "voice_realtime"
                ]
                for item in saved_roles:
                    if (
                        not item.provider
                        and "/" in item.model
                        and not item.model.startswith("models/")
                    ):
                        item.provider = "openrouter"
                by_role = {m.role: m for m in saved_roles}
                merged = [by_role.pop(m.role, m) for m in self.models]
                merged.extend(by_role.values())
                self.models = merged
            except (ValueError, TypeError):
                pass
        elif (
            not self._is_isolated_test
            and not os.environ.get("OPENROUTER_API_KEY", "").strip()
            and (
                os.environ.get("GEMINI_API_KEY", "").strip()
                or os.environ.get("GOOGLE_GENAI_USE_VERTEXAI", "").strip().lower()
                in ("1", "true", "yes")
            )
        ):
            for item in self.models:
                if item.role == "deep":
                    item.model = "gemini-4-hydrogen"
                    item.provider = "gemini"
                    item.supports_vision = True
                elif item.role in ("agent", "memory", "triage", "vision"):
                    item.model = "gemini-4-carbon"
                    item.provider = "gemini"
                    item.supports_vision = True

        self.camera = CameraController()

        raw_rules = self.db.get_setting("attention_rules")
        if raw_rules:
            try:
                self.rules = AttentionRules.model_validate_json(raw_rules)
            except ValueError:
                self.rules = self._load_attention_rules()
        else:
            self.rules = self._load_attention_rules()

        default_blacklist = BlacklistConfig(
            apps=["keepassxc", "bitwarden", "1password", "banking", "signal"],
            global_paused=False,
            sensors=[
                SensorState(
                    sensor="screen", active=True, paused=False, detail="Capture à la demande"
                ),
                SensorState(sensor="mic", active=False, paused=True, detail="Micro en pause"),
                SensorState(
                    sensor="camera", active=False, paused=True, detail="Présence locale désactivée"
                ),
            ],
        )
        raw_blacklist = self.db.get_setting("blacklist")
        if raw_blacklist:
            try:
                self.blacklist = BlacklistConfig.model_validate_json(raw_blacklist)
            except ValueError:
                self.blacklist = default_blacklist
        else:
            self.blacklist = default_blacklist

        if not self._is_isolated_test and not self.blacklist.global_paused:
            cam_sensor = next((s for s in self.blacklist.sensors if s.sensor == "camera"), None)
            if cam_sensor is not None and not cam_sensor.paused:
                ok, cam_detail = self.camera.start()
                if ok:
                    cam_sensor.active = True
                    cam_sensor.detail = cam_detail
                else:
                    cam_sensor.paused = True
                    cam_sensor.active = False
                    cam_sensor.detail = cam_detail
                    self.db.set_setting("blacklist", self.blacklist.model_dump_json())

    def _terminate_visual_window(self) -> None:
        proc = self._visual_window_proc
        self._visual_window_proc = None
        if proc is None:
            return
        try:
            if proc.poll() is None:
                proc.terminate()
        except Exception:
            pass

    def close_visual_artifact(self, reason: str = "topic_change") -> bool:
        """Ferme l'artefact visuel actif s'il n'a pas deja ete ferme par l'utilisateur."""
        has_proc = self._visual_window_proc is not None
        if self.active_visual_artifact is None and not has_proc:
            return False
        self.active_visual_artifact = None
        if self.runtime is not None and self.runtime.visual_artifact_toolkit is not None:
            self.runtime.visual_artifact_toolkit.active_artifact = None
        self._terminate_visual_window()
        self._broadcast_ws_event("visual.artifact.close", {"reason": reason})
        return True

    def _broadcast_ws_event(self, event_type: str, payload: dict[str, Any]) -> None:
        if event_type == "visual.artifact":
            self.active_visual_artifact = dict(payload)
        elif event_type == "visual.artifact.close":
            self.active_visual_artifact = None
            if self.runtime is not None and self.runtime.visual_artifact_toolkit is not None:
                self.runtime.visual_artifact_toolkit.active_artifact = None
            self._terminate_visual_window()
        for q in list(self.ws_broadcast_queues):
            if q.full():
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                q.put_nowait((event_type, payload))
            except asyncio.QueueFull:
                pass

    def ensure_ws_fanout(self, runtime: JarvisRuntime) -> None:
        """Demarre un distributeur unique (approbations + alertes) vers tous les clients WS."""
        self._ws_fanout_tasks = [t for t in self._ws_fanout_tasks if not t.done()]
        if self._ws_fanout_tasks:
            return

        async def _fanout_approvals() -> None:
            while True:
                req = await runtime.approval_queue.get()
                self._broadcast_ws_event(
                    "approval.request",
                    {
                        "id": req.id,
                        "description": req.description,
                        "risk": int(req.risk) if int(req.risk) in (2, 3) else 2,
                        "expires_at": req.expires_at,
                    },
                )

        async def _fanout_alerts() -> None:
            proactive_cooldown_seconds = 60.0
            while True:
                notif, decision = await runtime.alert_queue.get()
                policy = runtime.attention.current_policy
                if not policy.enabled:
                    continue
                urgency_val = int(notif.urgency) if int(notif.urgency) in (0, 1, 2, 3, 4) else 2
                if runtime.attention.presence.is_in_quiet_hours(datetime.now().hour) and not (
                    urgency_val >= 4 and policy.emergency_override
                ):
                    continue
                now_ts = time.monotonic()
                if (
                    self._last_proactive_alert_ts > 0.0
                    and (now_ts - self._last_proactive_alert_ts) < proactive_cooldown_seconds
                    and urgency_val < 4
                ):
                    continue
                self._last_proactive_alert_ts = now_ts
                self._broadcast_ws_event(
                    "alert",
                    {
                        "id": notif.id,
                        "urgency": urgency_val,
                        "message": notif.message,
                        "reason": decision.reason,
                    },
                )

        self._ws_fanout_tasks = [
            asyncio.create_task(_fanout_approvals()),
            asyncio.create_task(_fanout_alerts()),
        ]

    def stop_ws_fanout(self) -> None:
        for task in self._ws_fanout_tasks:
            task.cancel()
        self._ws_fanout_tasks.clear()

    def ensure_runtime(self) -> JarvisRuntime:
        if self.runtime is None:
            self.runtime = build_runtime(
                data_dir=self.data_dir,
                config_dir=self.config_dir,
                database=self.db,
                allow_offline=True,
                on_ws_event=self._broadcast_ws_event,
            )
            for cfg in self.models:
                self.runtime.router.set_role_model(
                    cfg.role,
                    cfg.model,
                    cfg.provider,
                    thinking_mode=cfg.thinking_mode,
                )
            raw_subagents = self.db.get_setting("subagent_models")
            if raw_subagents and self.runtime.goal_catalog is not None:
                try:
                    saved_ids = json.loads(raw_subagents)
                    if isinstance(saved_ids, list) and saved_ids:
                        self.runtime.goal_catalog.apply_user_selection([str(x) for x in saved_ids])
                except (ValueError, TypeError):
                    pass
            vips: set[str] = set()
            for vip in getattr(self.rules, "vip_contacts", []) or []:
                if vip.name:
                    vips.add(vip.name.strip().lower())
                for ident in vip.identifiers:
                    if ident.strip():
                        vips.add(ident.strip().lower())
            if vips:
                self.runtime.attention.vip_contacts = vips
        return self.runtime

    def update_role_model(
        self,
        role: str,
        model: str,
        *,
        provider: str | None = None,
        thinking_mode: str | None = None,
        fallback: list[str] | None = None,
    ) -> RoleModelConfig:
        """Met a jour le modele (et optionnellement le raisonnement) d'un role et le persiste."""
        norm_provider: str | None = None
        if provider is not None:
            cand = provider.strip().lower()
            if cand:
                if cand not in {"gemini", "openrouter", "ollama", "freellm"}:
                    raise HTTPException(
                        status_code=422,
                        detail="Fournisseur invalide (attendu : gemini, openrouter, ollama ou freellm).",
                    )
                norm_provider = cand
        runtime = self.ensure_runtime()
        route = runtime.router.set_role_model(
            role,
            model,
            provider=norm_provider,
            thinking_mode=thinking_mode,
        )
        if role == "agent" and thinking_mode is not None:
            runtime.router.thinking_mode = route.thinking_mode
        updated_cfg: RoleModelConfig | None = None
        for item in self.models:
            if item.role == role:
                item.model = route.model
                item.provider = route.provider
                item.thinking_mode = route.thinking_mode  # type: ignore[assignment]
                if fallback is not None:
                    item.fallback = fallback
                    route.fallback = list(fallback)
                updated_cfg = item
                break
        if updated_cfg is None:
            updated_cfg = RoleModelConfig(
                role=role,
                model=route.model,
                provider=route.provider,
                fallback=fallback or [],
                thinking_mode=route.thinking_mode,  # type: ignore[arg-type]
            )
            self.models.append(updated_cfg)
        self.db.set_setting(
            "role_models",
            json.dumps([m.model_dump() for m in self.models]),
        )
        return updated_cfg

    def get_agent_model(self) -> RoleModelConfig | None:
        """Retourne la configuration du role principal (agent)."""
        return next(
            (m for m in self.models if m.role == "agent"), self.models[0] if self.models else None
        )

    def set_sensor_paused(self, sensor: SensorName, paused: bool) -> BlacklistConfig:
        detail: str | None = None
        active = not paused

        if sensor == "camera" and not self._is_isolated_test:
            if not paused:
                ok, cam_detail = self.camera.start()
                if not ok:
                    for item in self.blacklist.sensors:
                        if item.sensor == "camera":
                            item.paused = True
                            item.active = False
                            item.detail = cam_detail
                    raise RuntimeError(cam_detail)
                active = True
                detail = cam_detail
            else:
                self.camera.stop()
                active = False
                detail = "Présence locale en pause"
        elif sensor == "mic" and not self._is_isolated_test:
            if not paused:
                try:
                    import sounddevice as sd

                    devices = sd.query_devices()
                    has_input = any(d.get("max_input_channels", 0) > 0 for d in devices)
                    active = has_input
                    detail = (
                        "Micro prêt (Espace ou Maintenir micro)"
                        if has_input
                        else "Aucun micro détecté"
                    )
                except ImportError:
                    active = True
                    detail = "Micro navigateur prêt (capture Web Audio)"
                except Exception as exc:
                    active = True
                    detail = f"Micro navigateur prêt ({exc})"
            else:
                active = False
                detail = "Micro en pause"
        elif sensor == "screen":
            detail = "Capture d'écran en pause" if paused else "Capture à la demande"

        for item in self.blacklist.sensors:
            if item.sensor == sensor:
                item.paused = paused
                item.active = active
                if detail is not None:
                    item.detail = detail
                break
        self.blacklist.global_paused = all(s.paused for s in self.blacklist.sensors)
        self.db.set_setting("blacklist", self.blacklist.model_dump_json())
        return self.blacklist

    def _build_usage_dict(self, usages: list[Any]) -> dict[str, Any]:
        default_model = self.models[0].model if self.models else "deepseek/deepseek-v4.1-flash-1017"
        if not usages:
            return {"model": default_model, "tokens_in": 0, "tokens_out": 0, "cost": 0.0}
        last_u = usages[-1]
        return {
            "model": last_u.model or default_model,
            "tokens_in": sum(u.tokens_in for u in usages),
            "tokens_out": sum(u.tokens_out for u in usages),
            "cost": round(sum(u.cost_usd for u in usages), 6),
        }

    def _summarize_tool_call(
        self,
        tc: ToolCall,
        tr: ToolResult | None,
        risk_val: int,
    ) -> dict[str, Any]:
        ok = True
        summary = "Execute"
        if tr is not None:
            out_ok = tr.output.get("ok", True) if isinstance(tr.output, dict) else True
            ok = (not tr.is_error) and bool(out_ok)
            summary = (
                json.dumps(tr.output, ensure_ascii=False)[:240]
                if not isinstance(tr.output, str)
                else tr.output[:240]
            )
        return {
            "id": tc.id,
            "name": tc.name,
            "args": tc.arguments,
            "risk": risk_val,
            "ok": ok,
            "summary": summary,
            "ts": utc_now_iso(),
        }

    def _load_integrations_state(self) -> None:
        raw = self.db.get_setting("integrations_state")
        if not raw:
            return
        try:
            saved = json.loads(raw)
        except (TypeError, ValueError):
            return
        if not isinstance(saved, dict):
            return
        for info in self.integrations.list_info():
            connector = self.integrations.get(info.id)
            if connector is None or info.id not in saved:
                continue
            entry = saved[info.id]
            if isinstance(entry, dict):
                want_enabled = bool(entry.get("enabled", connector.enabled))
                last_sync = entry.get("last_sync")
                if isinstance(last_sync, str) and last_sync:
                    connector.last_sync = last_sync
            else:
                want_enabled = bool(entry)
            if want_enabled and (self._is_isolated_test or connector.connected):
                connector.toggle(True)
            elif not want_enabled:
                connector.toggle(False)

    def save_integrations_state(self) -> None:
        payload: dict[str, dict[str, Any]] = {}
        for info in self.integrations.list_info():
            payload[info.id] = {
                "enabled": bool(info.enabled),
                "last_sync": info.last_sync,
            }
        self.db.set_setting("integrations_state", json.dumps(payload))

    async def run_chat_turn(
        self,
        text: str,
        *,
        channel: str = "web",
        preserve_full_output: bool = False,
        on_delta: Any | None = None,
        on_tool_call: Any | None = None,
        on_tool_result: Any | None = None,
        on_done: Any | None = None,
        on_sentence: Any | None = None,
    ) -> ChatMessage:
        runtime = self.ensure_runtime()
        if self.active_visual_artifact is not None:
            from jarvis_core.tools.visual_artifact import should_auto_close_visual_artifact

            if should_auto_close_visual_artifact(text, self.active_visual_artifact):
                self.close_visual_artifact(reason="topic_change")
        msg_id = f"msg_{uuid.uuid4().hex[:12]}"
        user_msg = self.db.add_message("user", text)

        images: list[ImageAttachment] = []
        cam_b64 = self.camera.get_base64() if self.camera.is_active else None
        if cam_b64:
            images.append(ImageAttachment(mime_type="image/jpeg", base64_data=cam_b64))

        calls_by_id: dict[str, tuple[ToolCall, int]] = {}
        tools_payload: list[dict[str, Any]] = []
        emitted_delta = False
        had_error = False
        presented_visual_in_turn = False

        async def _handle_delta(chunk: str) -> None:
            nonlocal emitted_delta
            if not chunk:
                return
            emitted_delta = True
            if on_delta is not None:
                await on_delta(msg_id, chunk)

        async def _handle_tool_call(tc: ToolCall) -> None:
            nonlocal presented_visual_in_turn
            if tc.name == "present_visual_artifact":
                presented_visual_in_turn = True
            elif self.active_visual_artifact is not None:
                self.close_visual_artifact(reason="topic_change")
            spec = runtime.tool_registry.get(tc.name)
            risk_val = int(spec.risk) if spec else 0
            calls_by_id[tc.id] = (tc, risk_val)
            if on_tool_call is not None:
                await on_tool_call(tc, risk_val)

        async def _handle_tool_result(tr: ToolResult) -> None:
            tc, risk_val = calls_by_id.get(
                tr.tool_call_id,
                (ToolCall(id=tr.tool_call_id, name="tool", arguments={}), 0),
            )
            record = self._summarize_tool_call(tc, tr, risk_val)
            tools_payload.append(record)
            if on_tool_result is not None:
                await on_tool_result(record)

        usages: list[Any] = []
        is_telegram = str(channel or "").strip().lower().startswith("telegram")
        try:
            turn_res = await runtime.agent.run_turn(
                user_input=text,
                channel=channel,
                role_name="agent",
                images=images,
                on_delta=_handle_delta,
                on_tool_call=_handle_tool_call,
                on_tool_result=_handle_tool_result,
                preserve_full_output=preserve_full_output or is_telegram,
                on_sentence_ready=on_sentence,
            )
            reply = turn_res.text.strip() or "Tâche exécutée."
            if is_telegram:
                from jarvis_core.channels.telegram import strip_telegram_continuation_markers

                reply = strip_telegram_continuation_markers(reply) or reply
                if presented_visual_in_turn and self.active_visual_artifact is not None:
                    from jarvis_core.tools.visual_artifact import (
                        format_visual_artifact_telegram_steps,
                    )

                    self.pending_telegram_visual = dict(self.active_visual_artifact)
                    reply = format_visual_artifact_telegram_steps(
                        self.active_visual_artifact, reply
                    )
            usages = list(turn_res.usages)
        except asyncio.CancelledError:
            self.db.delete_message(user_msg.id)
            raise
        except Exception as exc:
            logger.exception("Erreur run_chat_turn")
            had_error = True
            reply = f"Erreur lors de l'appel au modèle : {exc}"

        if (not emitted_delta or had_error) and on_delta is not None:
            await on_delta(msg_id, reply)
        if (not emitted_delta or had_error) and on_sentence is not None:
            sent_res = on_sentence(reply)
            if inspect.isawaitable(sent_res):
                await sent_res

        usage_dict = self._build_usage_dict(usages)
        saved_msg = self.db.add_message(
            "assistant",
            reply,
            usage=usage_dict,
            tools=tools_payload,
            message_id=msg_id,
        )
        if on_done is not None:
            await on_done(msg_id, usage_dict)
        return saved_msg

    @staticmethod
    def _decode_and_vad_wav(
        audio_bytes: bytes,
        mime_type: str,
        *,
        is_wake_check: bool = False,
        wake_threshold: float | None = None,
    ) -> tuple[bool, Any]:
        """Decode un WAV et verifie via Silero VAD qu'il contient de la vraie parole humaine."""
        if not (mime_type == "audio/wav" or audio_bytes.startswith(b"RIFF")):
            return True, None
        import io
        import wave

        try:
            import numpy as np

            with wave.open(io.BytesIO(audio_bytes), "rb") as wf:
                rate = wf.getframerate() or 16000
                n_frames = wf.getnframes()
                min_dur = 0.12 if is_wake_check else 0.15
                if n_frames / rate < min_dur:
                    return False, None
                channels = wf.getnchannels() or 1
                raw_pcm = wf.readframes(n_frames)
            samples = np.frombuffer(raw_pcm, dtype=np.int16).astype(np.float32) / 32768.0
            if channels > 1:
                samples = samples.reshape(-1, channels).mean(axis=1)
            rms_level = float(np.sqrt(np.mean(samples * samples)))
            wake_vad = (
                min(0.75, max(0.15, float(wake_threshold))) if wake_threshold is not None else 0.38
            )
            if is_wake_check:
                # 0.15 -> 0.0020, 0.38 -> 0.0045, 0.75 -> 0.0100
                min_rms = (
                    0.0020 + ((wake_vad - 0.15) / 0.23) * 0.0025
                    if wake_vad <= 0.38
                    else 0.0045 + ((wake_vad - 0.38) / 0.37) * 0.0055
                )
            else:
                min_rms = 0.008
            if rms_level < min_rms:
                return False, None
            if rate != 16000 and len(samples) > 0:
                idx = np.linspace(0, len(samples) - 1, int(len(samples) * 16000 / rate)).astype(int)
                samples_16k = samples[idx]
            else:
                samples_16k = samples
        except (wave.Error, EOFError):
            return False, None
        except Exception:
            return True, None

        try:
            from faster_whisper.vad import VadOptions, get_speech_timestamps

            vad_opts = (
                VadOptions(threshold=wake_vad, min_speech_duration_ms=140)
                if is_wake_check
                else VadOptions(threshold=0.52, min_speech_duration_ms=220)
            )
            speech_ts = get_speech_timestamps(samples_16k, vad_opts)
            if not speech_ts:
                return False, None
        except Exception as exc:
            logger.debug("Silero VAD indisponible (%s), poursuite sans filtre neuronal.", exc)
        return True, samples_16k

    async def _verify_speaker_if_active(
        self,
        audio_bytes: bytes,
        mime_type: str,
        samples_16k: Any = None,
        *,
        is_wake_check: bool = False,
    ) -> bool:
        """Retourne False si le filtre locuteur est actif et rejette cette voix."""
        if not self.voice_profiles.is_active():
            return True
        if samples_16k is None:
            try:
                samples_16k = await asyncio.to_thread(decode_audio_to_16k, audio_bytes, mime_type)
            except ValueError:
                return False
        verification = await asyncio.to_thread(
            self.voice_profiles.verify_samples,
            samples_16k,
            is_wake_check=is_wake_check,
        )
        if not verification.accepted:
            logger.info(
                "Voix ignoree par filtre locuteur (score=%.3f < %.3f, wake=%s).",
                verification.score,
                verification.threshold,
                is_wake_check,
            )
            return False
        return True

    async def transcribe_audio(
        self, audio_base64: str, mime_type: str = "audio/wav", *, verify_speaker: bool = True
    ) -> str:
        if self._is_isolated_test and not (verify_speaker and self.voice_profiles.is_active()):
            return "Bonjour Jarvis"
        try:
            audio_bytes = base64.b64decode(audio_base64)
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Audio base64 invalide.") from exc
        if not audio_bytes:
            return ""
        has_speech, samples_16k = await asyncio.to_thread(
            self._decode_and_vad_wav, audio_bytes, mime_type
        )
        if not has_speech:
            return ""
        if verify_speaker and not await self._verify_speaker_if_active(
            audio_bytes, mime_type, samples_16k, is_wake_check=False
        ):
            return ""
        if self._is_isolated_test:
            return "Bonjour Jarvis"
        runtime = self.ensure_runtime()
        prov = runtime.router.providers.get("gemini")
        gem = (
            prov
            if isinstance(prov, GeminiProvider)
            else GeminiProvider(api_key=os.environ.get("GEMINI_API_KEY", "").strip())
        )
        if not gem.api_key and not gem.vertexai:
            raise HTTPException(
                status_code=400,
                detail="Clé GEMINI_API_KEY manquante pour la transcription vocale.",
            )
        return await gem.transcribe_audio(audio_bytes, mime_type=mime_type)

    async def wake_check_audio(
        self,
        audio_base64: str,
        mime_type: str = "audio/wav",
        *,
        wake_threshold: float | None = None,
    ) -> str:
        """Transcrit rapidement en local (Silero VAD + faster-whisper tiny) pour le reveil vocal."""
        if self._is_isolated_test:
            return ""
        try:
            audio_bytes = base64.b64decode(audio_base64)
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Audio base64 invalide.") from exc
        if not audio_bytes:
            return ""

        has_speech, samples_16k = await asyncio.to_thread(
            lambda: self._decode_and_vad_wav(
                audio_bytes,
                mime_type,
                is_wake_check=True,
                wake_threshold=wake_threshold,
            )
        )
        if not has_speech:
            return ""

        if not await self._verify_speaker_if_active(
            audio_bytes, mime_type, samples_16k, is_wake_check=True
        ):
            return ""

        if not self._wake_whisper_failed:

            def _run_local_whisper() -> str | None:
                import io

                audio_input: Any = (
                    samples_16k if samples_16k is not None else io.BytesIO(audio_bytes)
                )
                try:
                    if self._wake_whisper_model is None:
                        from faster_whisper import WhisperModel

                        self._wake_whisper_model = WhisperModel(
                            "tiny", device="cpu", compute_type="int8"
                        )
                    segments, _ = self._wake_whisper_model.transcribe(
                        audio_input,
                        language="fr",
                        beam_size=1,
                        vad_filter=False,
                        no_speech_threshold=0.72,
                        log_prob_threshold=-1.35,
                        initial_prompt="Jarvis, Hey Jarvis, coupe le record.",
                    )
                    valid = [
                        seg.text.strip()
                        for seg in segments
                        if seg.text
                        and getattr(seg, "no_speech_prob", 0.0) < 0.78
                        and getattr(seg, "avg_logprob", 0.0) > -1.35
                    ]
                    return " ".join(valid).strip()
                except Exception as exc:
                    logger.warning("Wake check faster-whisper indisponible (%s), repli STT.", exc)
                    self._wake_whisper_failed = True
                    return None

            local_text = await asyncio.to_thread(_run_local_whisper)
            if local_text is not None:
                return local_text

        return await self.transcribe_audio(audio_base64, mime_type=mime_type)

    @staticmethod
    def _clean_text_for_tts(raw_text: str) -> str:
        cleaned = re.sub(r"<untrusted[^>]*>.*?</untrusted>", "", raw_text, flags=re.DOTALL)
        cleaned = re.sub(r"```.*?```", "", cleaned, flags=re.DOTALL)
        cleaned = re.sub(r"`([^`]+)`", r"\1", cleaned)
        cleaned = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", cleaned)
        cleaned = re.sub(r"[*_#~>|]+", " ", cleaned)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        return cleaned[:4000]

    @staticmethod
    def _split_tts_segments(text: str, max_len: int = 180) -> list[str]:
        parts = re.split(r"(?<=[.!?;:\n])\s+", text)
        segments: list[str] = []
        current = ""
        for part in parts:
            part = part.strip()
            if not part:
                continue
            if len(part) > max_len:
                if current:
                    segments.append(current)
                    current = ""
                words = part.split(" ")
                chunk = ""
                for w in words:
                    if len(chunk) + len(w) + 1 <= max_len:
                        chunk = f"{chunk} {w}".strip()
                    else:
                        if chunk:
                            segments.append(chunk)
                        chunk = w[:max_len]
                if chunk:
                    segments.append(chunk)
            elif len(current) + len(part) + 1 <= max_len:
                current = f"{current} {part}".strip()
            else:
                if current:
                    segments.append(current)
                current = part
        if current:
            segments.append(current)
        return segments[:40]

    async def synthesize_speech(self, text: str) -> tuple[str, int]:
        """Synthetise un texte en PCM16 16 kHz mono base64 pour la lecture vocale par Jarvis."""
        if self._is_isolated_test:
            return "", 16000
        cleaned = self._clean_text_for_tts(text)
        if not cleaned:
            return "", 16000

        def _synth_sync() -> bytes:
            if (
                not self._is_isolated_test
                and not os.environ.get("PYTEST_CURRENT_TEST")
                and self.env_file.exists()
            ):
                load_dotenv(self.env_file, override=True)
            from jarvis_core.tts import synthesize_gemini_tts_wav, wav_to_pcm16_16khz

            wav_bytes = synthesize_gemini_tts_wav(cleaned)
            if wav_bytes:
                pcm_bytes = wav_to_pcm16_16khz(wav_bytes)
                if pcm_bytes:
                    return pcm_bytes

            ffmpeg_bin = shutil.which("ffmpeg")
            if ffmpeg_bin:
                segments = self._split_tts_segments(cleaned)
                mp3_buffers: list[bytes] = []
                for seg in segments:
                    q = quote(seg, safe="")
                    url = (
                        "https://translate.googleapis.com/translate_tts"
                        f"?ie=UTF-8&client=tw-ob&tl=fr&q={q}"
                    )
                    try:
                        resp = httpx.get(
                            url,
                            headers={"User-Agent": "Mozilla/5.0"},
                            timeout=4.0,
                        )
                        if resp.status_code == 200 and resp.content:
                            mp3_buffers.append(resp.content)
                    except Exception:
                        break
                if mp3_buffers:
                    proc = subprocess.run(
                        [
                            ffmpeg_bin,
                            "-hide_banner",
                            "-loglevel",
                            "error",
                            "-i",
                            "pipe:0",
                            "-f",
                            "s16le",
                            "-acodec",
                            "pcm_s16le",
                            "-ac",
                            "1",
                            "-ar",
                            "16000",
                            "pipe:1",
                        ],
                        input=b"".join(mp3_buffers),
                        capture_output=True,
                        timeout=6.0,
                        check=False,
                    )
                    if proc.returncode == 0 and proc.stdout:
                        return proc.stdout

            for espeak_cmd in ("espeak-ng", "espeak"):
                espeak_bin = shutil.which(espeak_cmd)
                if espeak_bin and ffmpeg_bin:
                    wav_proc = subprocess.run(
                        [espeak_bin, "-v", "fr", "--stdout", cleaned],
                        capture_output=True,
                        timeout=5.0,
                        check=False,
                    )
                    if wav_proc.returncode == 0 and wav_proc.stdout:
                        pcm_proc = subprocess.run(
                            [
                                ffmpeg_bin,
                                "-hide_banner",
                                "-loglevel",
                                "error",
                                "-i",
                                "pipe:0",
                                "-f",
                                "s16le",
                                "-acodec",
                                "pcm_s16le",
                                "-ac",
                                "1",
                                "-ar",
                                "16000",
                                "pipe:1",
                            ],
                            input=wav_proc.stdout,
                            capture_output=True,
                            timeout=5.0,
                            check=False,
                        )
                        if pcm_proc.returncode == 0 and pcm_proc.stdout:
                            return pcm_proc.stdout
            return b""

        try:
            pcm_bytes = await asyncio.to_thread(_synth_sync)
            if not pcm_bytes:
                return "", 16000
            return base64.b64encode(pcm_bytes).decode("ascii"), 16000
        except Exception:
            return "", 16000

    def _load_models_config(self) -> list[RoleModelConfig]:
        models_file = self.config_dir / "models.yaml"
        if not models_file.exists():
            return [
                RoleModelConfig(
                    role="agent",
                    model="deepseek/deepseek-v4.1-flash-1017",
                    provider="openrouter",
                    fallback=["z-ai/glm-5.3", "minimax/minimax-m3", "gemini-3.5-flash-lite"],
                    supports_vision=False,
                    supports_tools=True,
                )
            ]
        raw = yaml.safe_load(models_file.read_text(encoding="utf-8")) or {}
        roles_raw = raw.get("roles", {})
        default_provider = str(raw.get("defaults", {}).get("provider", "openrouter"))
        items: list[RoleModelConfig] = []
        for role_name, cfg in roles_raw.items():
            if not isinstance(cfg, dict) or role_name == "voice_realtime":
                continue
            model_id = str(cfg.get("model", ""))
            provider = str(cfg.get("provider", default_provider))
            fallback = [str(f) for f in cfg.get("fallback", [])]
            supports_vision = role_name in ("vision", "browser") or "gemini" in model_id.lower()
            items.append(
                RoleModelConfig(
                    role=str(role_name),
                    model=model_id,
                    provider=provider,
                    fallback=fallback,
                    thinking_mode=normalize_thinking_mode(
                        cfg.get("thinking_mode") or cfg.get("reasoning")
                    ),  # type: ignore[arg-type]
                    supports_vision=supports_vision,
                    supports_tools=True,
                )
            )
        return items

    def _load_attention_rules(self) -> AttentionRules:
        att_file = self.config_dir / "attention.yaml"
        if not att_file.exists():
            return AttentionRules()
        raw = yaml.safe_load(att_file.read_text(encoding="utf-8")) or {}
        quiet = raw.get("quiet_hours", {})
        limits = raw.get("limits", {})
        vips = [
            VipContact(
                name=str(v.get("name", "VIP")),
                identifiers=[str(i) for i in v.get("identifiers", [])],
                default_urgency=int(v.get("default_urgency", 2)),  # type: ignore[arg-type]
            )
            for v in raw.get("vip_contacts", [])
            if isinstance(v, dict)
        ]
        return AttentionRules(
            quiet_start=str(quiet.get("start", "23:00")),
            quiet_end=str(quiet.get("end", "08:00")),
            timezone=str(quiet.get("timezone", "Europe/Paris")),
            max_calls_per_day=int(limits.get("max_calls_per_day", 3)),
            vip_contacts=vips,
            min_urgency_for_call=3,
        )


def _minutes_until(start: str, now: datetime | None = None) -> int | None:
    """Minutes avant un debut d'evenement ISO. Retourne None si la date n'est pas exploitable."""
    raw = (start or "").strip()
    if not raw or "T" not in raw:
        return None
    try:
        start_dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if start_dt.tzinfo is None:
        start_dt = start_dt.replace(tzinfo=timezone.utc)
    ref = now or datetime.now(timezone.utc)
    return int((start_dt - ref).total_seconds() // 60)


CALENDAR_CONNECTORS = frozenset({"google_calendar", "outlook_calendar", "apple_calendar"})


async def _sync_and_collect_events(
    state: "JarvisCoreState", only: frozenset[str] | None = None
) -> list[dict[str, Any]]:
    """Synchronise les connecteurs actifs et retourne les evenements qu'ils ont produits.

    `only` restreint la synchronisation a un sous-ensemble : la verification pre-reunion
    tourne toutes les 5 minutes et ne doit pas interroger la meteo ou Gmail a ce rythme.
    """
    events: list[dict[str, Any]] = []
    for info in state.integrations.list_info():
        if only is not None and info.id not in only:
            continue
        connector = state.integrations.get(info.id)
        if connector is None or not connector.enabled:
            continue
        try:
            await connector.sync(state.db)
        except Exception as exc:
            logger.debug("Synchronisation de %s impossible : %s", info.id, exc)
            continue
        try:
            events.extend(await connector.events())
        except Exception as exc:
            logger.debug("Lecture des evenements %s impossible : %s", info.id, exc)
    return events


async def _ingest_calendar_events(
    state: "JarvisCoreState", events: list[dict[str, Any]], window_minutes: int = 60
) -> int:
    """Pousse vers l'attention les evenements d'agenda qui commencent dans la fenetre."""
    runtime = state.ensure_runtime()
    ingested = 0
    for ev in events:
        if ev.get("type") != "calendar.upcoming":
            continue
        payload = ev.get("payload") or {}
        minutes = _minutes_until(str(payload.get("start") or ""))
        if minutes is None or minutes < 0 or minutes > window_minutes:
            continue
        await runtime.attention.ingest_event(
            SystemEvent(
                source=str(ev.get("source") or "calendar"),
                event_type="calendar.upcoming",
                payload={**payload, "minutes_before": minutes},
                dedup_key=f"calendar:{payload.get('summary', '')}:{payload.get('start', '')}",
            ),
            current_hour=datetime.now().hour,
        )
        ingested += 1
    return ingested


def _build_routine_scheduler(state: "JarvisCoreState") -> "RoutineScheduler":
    """Construit les routines chronologiques et les branche sur le runtime.

    Sans ce cablage, `MemoryEngine.consolidate_nightly` (deduplication des faits,
    regeneration de moi.md, purge des episodes > 90 j) et les briefings ne tournent
    jamais : le planificateur existait mais n'etait instancie nulle part.
    """
    timezone_name = "Europe/Paris"
    runtime_for_policy = state.runtime
    if runtime_for_policy is not None and runtime_for_policy.policy_store is not None:
        timezone_name = runtime_for_policy.policy_store.get().timezone or timezone_name
    scheduler = RoutineScheduler(timezone=timezone_name)

    async def _morning_briefing() -> None:
        runtime = state.ensure_runtime()
        events = await _sync_and_collect_events(state)
        await _ingest_calendar_events(state, events)
        agenda = agenda_from_events(events)
        _, week_events = split_agenda_today_and_week(agenda)
        important_week = await select_important_week_events(week_events, router=runtime.router)
        text = build_morning_briefing(state.db, agenda, important_week_events=important_week)
        today = datetime.now().strftime("%Y-%m-%d")
        await runtime.attention.ingest_event(
            SystemEvent(
                source="routine",
                event_type="routine.morning_briefing",
                payload={"message": text},
                dedup_key=f"routine:morning:{today}",
            ),
            current_hour=datetime.now().hour,
        )
        runtime.attention.drain_digest(current_hour=datetime.now().hour)

    async def _pre_meeting_check() -> None:
        events = await _sync_and_collect_events(state, only=CALENDAR_CONNECTORS)
        await _ingest_calendar_events(state, events)

    async def _evening_review() -> None:
        runtime = state.ensure_runtime()
        text = build_evening_review(state.db)
        today = datetime.now().strftime("%Y-%m-%d")
        await runtime.attention.ingest_event(
            SystemEvent(
                source="routine",
                event_type="routine.evening_review",
                payload={"message": text},
                dedup_key=f"routine:evening:{today}",
            ),
            current_hour=datetime.now().hour,
        )

    async def _nightly_consolidation() -> None:
        runtime = state.ensure_runtime()
        try:
            summary = await runtime.memory_engine.consolidate_nightly_async(runtime.router)
            logger.info("Consolidation nocturne : %s", summary)
        except Exception:
            logger.exception("Echec de la consolidation nocturne")

    async def _daily_backup() -> None:
        try:
            target = await asyncio.to_thread(backup_database, state.db.db_path, state.backup_dir)
            logger.info("Sauvegarde quotidienne : %s", target)
        except Exception:
            logger.exception("Echec de la sauvegarde quotidienne")

    heartbeat_watch_enabled = os.environ.get("HEARTBEAT_WATCH_ENABLED", "").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )
    heartbeat_cfg = resolve_heartbeat_env()

    async def _heartbeat_health_watch() -> None:
        runtime = state.ensure_runtime()
        connector = HeartbeatConnector()
        health = await connector.check_health()
        if not health.get("configured"):
            return
        env_name = health.get("env", "prod")
        bucket = datetime.now().strftime("%Y-%m-%d-%H")
        web = health.get("web") or {}
        worker = health.get("worker") or {}

        if web.get("checked") and not web.get("ok"):
            await runtime.attention.ingest_event(
                SystemEvent(
                    source="heartbeat",
                    event_type="heartbeat.service_unhealthy",
                    payload={
                        "message": f"Heartbeat ({env_name}) : endpoint /api/health KO ({web.get('error') or web.get('status_code')})",
                        "env": env_name,
                        "web": web,
                    },
                    dedup_key=f"heartbeat:web_ko:{env_name}:{bucket}",
                ),
                current_hour=datetime.now().hour,
            )
        if worker.get("checked") and worker.get("stalled"):
            await runtime.attention.ingest_event(
                SystemEvent(
                    source="heartbeat",
                    event_type="heartbeat.worker_stalled",
                    payload={
                        "message": f"Heartbeat ({env_name}) : worker bloqué ({worker.get('stuck_sending_count', 0)} notifications sending > 10 min)",
                        "env": env_name,
                        "worker": worker,
                    },
                    dedup_key=f"heartbeat:worker_stalled:{env_name}:{bucket}",
                ),
                current_hour=datetime.now().hour,
            )
        if worker.get("checked") and int(worker.get("failed_notifications_count", 0)) >= 5:
            await runtime.attention.ingest_event(
                SystemEvent(
                    source="heartbeat",
                    event_type="heartbeat.outbox_failed",
                    payload={
                        "message": f"Heartbeat ({env_name}) : {worker.get('failed_notifications_count')} notifications en échec dans l'outbox",
                        "env": env_name,
                        "worker": worker,
                    },
                    dedup_key=f"heartbeat:outbox_failed:{env_name}:{bucket}",
                ),
                current_hour=datetime.now().hour,
            )

    async def _heartbeat_daily_digest() -> None:
        runtime = state.ensure_runtime()
        connector = HeartbeatConnector()
        health, ops, kpis = await asyncio.gather(
            connector.check_health(),
            connector.get_ops_snapshot(hours=24),
            connector.get_business_kpis(days=7),
        )
        if not health.get("configured"):
            return
        summary = format_heartbeat_daily_digest(health, ops, kpis)
        today = datetime.now().strftime("%Y-%m-%d")
        await runtime.attention.ingest_event(
            SystemEvent(
                source="heartbeat",
                event_type="heartbeat.daily_briefing",
                payload={"message": summary, "env": health.get("env", "prod")},
                dedup_key=f"heartbeat:daily:{today}",
            ),
            current_hour=datetime.now().hour,
        )

    scheduler.configure_defaults(
        morning_briefing=_morning_briefing,
        pre_meeting_check=_pre_meeting_check,
        midday_check=None,
        evening_review=_evening_review,
        nightly_consolidation=_nightly_consolidation,
        daily_backup=_daily_backup,
        heartbeat_health_watch=(
            _heartbeat_health_watch
            if (heartbeat_watch_enabled and heartbeat_cfg.is_configured)
            else None
        ),
        heartbeat_daily_digest=(
            _heartbeat_daily_digest
            if (heartbeat_watch_enabled and heartbeat_cfg.is_configured)
            else None
        ),
    )
    return scheduler


_SESSION_COOKIE_NAME = "jarvis_session"
_SESSION_COOKIE_TTL_SECONDS = 43200
_OAUTH_RETURN_PATHS: frozenset[str] = frozenset({"/config", "/goals"})
_OAUTH_CALLBACK_PATH_RE = re.compile(r"^/api/oauth/[a-z0-9_-]{1,32}/callback$")
_LOOPBACK_PEERS: frozenset[str] = frozenset({"127.0.0.1", "::1", "localhost", "testclient"})
_TRUSTED_REDIRECT_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1", "testserver"})
_MAX_WEBHOOK_BODY_BYTES = 65_536
_MAX_OAUTH_STATES = 128


def _is_valid_api_token(expected: str, candidate: str | None) -> bool:
    if not expected:
        return True
    if not candidate:
        return False
    return hmac.compare_digest(candidate.strip(), expected)


def _check_token(request_token: str | None) -> None:
    plain, token_hash, _ = get_configured_api_auth()
    if not plain and not token_hash:
        return
    if not verify_api_token(request_token, plain_token=plain, token_hash=token_hash):
        raise HTTPException(status_code=401, detail="Jeton d'accès invalide ou manquant.")


def _backup_config(state: "JarvisCoreState") -> BackupConfig:
    """Etat des sauvegardes pour l'API et le CLI."""
    infos = list_backups(state.backup_dir)
    return BackupConfig(
        directory=str(state.backup_dir),
        keep=backup_keep(),
        last_backup_at=infos[0].created_at if infos else None,
        backups=[
            BackupRecord(
                name=info.path.name, size_bytes=info.size_bytes, created_at=info.created_at
            )
            for info in infos
        ],
    )


def _backup_is_stale(backup_dir: Path, max_age_hours: float = 24.0) -> bool:
    """Vrai si aucune sauvegarde recente n'existe (rattrapage au demarrage)."""
    latest = latest_backup(backup_dir)
    if latest is None:
        return True
    try:
        created = datetime.fromisoformat(latest.created_at)
    except ValueError:
        return True
    age_hours = (
        datetime.now(timezone.utc) - created.astimezone(timezone.utc)
    ).total_seconds() / 3600
    return age_hours >= max_age_hours


class DailyBudgetUpdate(BaseModel):
    daily_budget_usd: float = Field(ge=0.0, le=1000.0)


class UpdateThinkingModeRequest(BaseModel):
    mode: str = "auto"


class WorkspaceResolveRequest(BaseModel):
    path: str = Field(min_length=1)


def format_workspace_display(path: Path) -> str:
    """Formate un chemin de workspace avec ~ lorsqu'il se trouve sous HOME."""
    resolved = path.resolve()
    home = Path.home().resolve()
    if resolved == home:
        return "~"
    try:
        rel = resolved.relative_to(home)
        return f"~/{rel.as_posix()}"
    except ValueError:
        return str(resolved)


def resolve_workspace_directory(raw: str, base_root: Path | None = None) -> tuple[Path | None, str]:
    """Resout un nom ou chemin de dossier workspace et retourne (chemin_absolu, affichage)."""
    cleaned = raw.strip().strip("\"'")
    if not cleaned:
        return None, ""

    expanded = Path(cleaned).expanduser()
    if expanded.is_absolute():
        if expanded.is_dir():
            resolved = expanded.resolve()
            return resolved, format_workspace_display(resolved)
        return None, cleaned

    home = Path.home().resolve()
    candidates: list[Path] = [
        home / expanded,
        home / "Documents" / expanded,
        home / "Documents" / "projets" / expanded,
        home / "Documents" / "Projets" / expanded,
        home / "Documents" / "projects" / expanded,
        home / "Documents" / "Projects" / expanded,
        home / "Desktop" / expanded,
        home / "Bureau" / expanded,
        home / "Projects" / expanded,
        home / "Projets" / expanded,
    ]
    if base_root is not None:
        candidates.append(base_root / expanded)
    candidates.append(Path.cwd() / expanded)

    for candidate in candidates:
        if candidate.is_dir():
            resolved = candidate.resolve()
            return resolved, format_workspace_display(resolved)

    if "/" not in cleaned and "\\" not in cleaned:
        needle = cleaned.lower()
        skip_dirs = {
            "node_modules",
            ".git",
            ".venv",
            "venv",
            "__pycache__",
            "dist",
            "build",
            "target",
            ".cache",
            "jarvis-data",
        }
        search_roots = [
            home / "Documents" / "projets",
            home / "Documents" / "Projets",
            home / "Documents" / "projects",
            home / "Documents" / "Projects",
            home / "Documents",
            home / "Projects",
            home / "Projets",
            home / "Desktop",
            home / "Bureau",
            home,
        ]
        if base_root is not None:
            search_roots.insert(0, base_root)

        visited: set[Path] = set()
        partial_match: Path | None = None
        queue: list[tuple[Path, int]] = []
        for root in search_roots:
            if root.is_dir():
                try:
                    rr = root.resolve()
                except OSError:
                    continue
                if rr not in visited:
                    visited.add(rr)
                    queue.append((rr, 0))

        while queue:
            current, depth = queue.pop(0)
            if depth >= 3:
                continue
            try:
                entries = sorted(current.iterdir(), key=lambda p: p.name.lower())
            except OSError:
                continue
            for child in entries:
                if not child.is_dir() or child.name.startswith(".") or child.name in skip_dirs:
                    continue
                cname = child.name.lower()
                if cname == needle:
                    resolved = child.resolve()
                    return resolved, format_workspace_display(resolved)
                if partial_match is None and needle in cname:
                    partial_match = child.resolve()
                try:
                    cr = child.resolve()
                except OSError:
                    continue
                if cr not in visited:
                    visited.add(cr)
                    queue.append((cr, depth + 1))

        if partial_match is not None:
            return partial_match, format_workspace_display(partial_match)

    return None, cleaned


def _fmt_tokens(count: int) -> str:
    if count >= 1_000_000:
        return f"{count / 1_000_000:.1f}M"
    if count >= 1_000:
        return f"{count / 1_000:.1f}k"
    return str(count)


def _with_telegram_workspace(core_state: JarvisCoreState, text: str) -> str:
    ws = (core_state.db.get_setting("telegram_workspace") or "").strip()
    if not ws:
        return text
    return f"[Workspace actif : {ws}]\n{text}"


def _backup_telegram_auto_model(core_state: JarvisCoreState) -> None:
    agent_cfg = core_state.get_agent_model()
    if agent_cfg and agent_cfg.model not in ("qwen3.5:2b", "gemini-3.1-pro-preview"):
        core_state.db.set_setting("telegram_auto_model", agent_cfg.model)


def _default_auto_model(core_state: JarvisCoreState) -> str:
    saved = (core_state.db.get_setting("telegram_auto_model") or "").strip()
    if saved:
        return saved
    defaults = core_state._load_models_config()
    agent_def = next((m for m in defaults if m.role == "agent"), defaults[0] if defaults else None)
    return agent_def.model if agent_def else "deepseek/deepseek-v4.1-flash-1017"


async def execute_telegram_text(
    core_state: JarvisCoreState,
    text: str,
    on_status: Callable[[str], Awaitable[None]] | None = None,
) -> str:
    """Traite un message texte Telegram en conservant le workspace actif et le mode auto/ask.

    on_status recoit l'etat courant de la reflexion (outil appele, redaction) pour que
    le canal Telegram modifie un seul message au fil du tour au lieu d'en envoyer un
    par etape.
    """
    from jarvis_core.channels.telegram import strip_telegram_continuation_markers

    rt = core_state.runtime
    if rt and getattr(rt, "attention", None):
        rt.attention.presence.record_telegram_activity()

    async def _status(message: str) -> None:
        if on_status is None:
            return
        try:
            await on_status(message)
        except Exception as exc:  # noqa: BLE001 - un statut ne doit jamais casser le tour
            logger.debug("Statut Telegram ignore : %s", exc)

    async def _on_tool_call(tool_call: Any, *args: Any) -> None:
        _ = args
        name = getattr(tool_call, "name", "outil")
        await _status(f"{name} : en cours…")

    async def _on_delta(chunk: str, *args: Any) -> None:
        _ = (chunk, args)
        await _status("Rédaction de la réponse…")

    tg_mode = (core_state.db.get_setting("telegram_terminal_mode") or "auto").strip().lower()
    effective_text = (
        f"/ask {text}"
        if tg_mode == "ask" and not text.lstrip().lower().startswith("/ask")
        else text
    )
    payload = _with_telegram_workspace(core_state, effective_text)
    res = await core_state.run_chat_turn(
        payload,
        channel="telegram",
        preserve_full_output=True,
        on_tool_call=_on_tool_call if on_status is not None else None,
        on_delta=_on_delta if on_status is not None else None,
    )
    return strip_telegram_continuation_markers(res.content)


_ACTIVE_GOAL_STATUSES = frozenset({"planning", "running", "verifying", "waiting_approval"})
_ACTIVE_TASK_STATUSES = frozenset({"queued", "running"})
_STATUS_LABELS = {
    "planning": "planification",
    "running": "en cours",
    "verifying": "vérification",
    "waiting_approval": "en attente d'approbation",
    "queued": "en file d'attente",
}


def _current_activity(core_state: JarvisCoreState) -> dict[str, Any]:
    """Indique si Jarvis travaille en ce moment (objectif ou tache autonome).

    Un objectif en pause ou en attente de l'utilisateur n'est pas considere comme
    du travail en cours : il ne consomme rien tant que personne ne le relance.
    """
    rt = core_state.ensure_runtime()
    goals: list[Any] = []
    tasks: list[Any] = []
    goal_manager = getattr(rt, "goal_manager", None)
    if goal_manager is not None:
        try:
            goals = [
                g for g in goal_manager.list_goals(limit=20) if g.status in _ACTIVE_GOAL_STATUSES
            ]
        except Exception:  # noqa: BLE001 - un statut ne doit jamais casser la reponse
            goals = []
    task_manager = getattr(rt, "task_manager", None)
    if task_manager is not None:
        try:
            tasks = [
                t for t in task_manager.list_tasks(limit=20) if t.status in _ACTIVE_TASK_STATUSES
            ]
        except Exception:  # noqa: BLE001
            tasks = []
    bg_subagents = [
        t
        for t in (
            getattr(getattr(rt, "agent", None), "_background_subagent_tasks", {}) or {}
        ).values()
        if not t.done()
    ]
    parts: list[str] = []
    for g in goals[:2]:
        parts.append(
            f"{g.title[:60]} : {_STATUS_LABELS.get(g.status, g.status)}, {g.progress_pct} %"
        )
    for t in tasks[:2]:
        step = f" étape {t.iterations}"
        if t.max_iterations > 0:
            step += f"/{t.max_iterations}"
        parts.append(f"{t.goal[:60]} : {_STATUS_LABELS.get(t.status, t.status)},{step}")
    if bg_subagents:
        parts.append(f"{len(bg_subagents)} sous-agent(s) actif(s)")
    return {
        "working": bool(goals or tasks or bg_subagents),
        "goals": len(goals),
        "tasks": len(tasks),
        "label": " · ".join(parts) if parts else "au repos (aucune tâche en cours)",
    }


def _tg_format_status(core_state: JarvisCoreState) -> str:
    rt = core_state.ensure_runtime()
    pol = rt.policy_store.get() if getattr(rt, "policy_store", None) else None
    agent_cfg = core_state.get_agent_model()
    ws = (core_state.db.get_setting("telegram_workspace") or "").strip()
    sensors = ", ".join(
        f"{s.sensor} ({'pause' if s.paused else 'actif' if s.active else 'inactif'})"
        for s in core_state.blacklist.sensors
    )
    activity = _current_activity(core_state)
    return (
        f"Jarvis opérationnel.\n"
        f"- Présence PC : {'Oui' if rt.attention.presence.is_at_pc else 'Non'}\n"
        f"- Heures calmes : {pol.quiet_start if pol else '23:00'} - {pol.quiet_end if pol else '08:00'}\n"
        f"- Modèle actif : {agent_cfg.model if agent_cfg else 'défaut'}\n"
        f"- Raisonnement : {agent_cfg.thinking_mode if agent_cfg else 'auto'}\n"
        f"- Workspace : {ws or 'aucun'}\n"
        f"- Capteurs : {sensors or 'aucun'}\n"
        f"- Activité : {activity['label']}"
    )


def _tg_format_usage(core_state: JarvisCoreState) -> str:
    daily = core_state.db.daily_usage()
    raw_budget = core_state.db.get_setting("daily_budget_usd")
    budget = float(raw_budget) if raw_budget is not None else 10.0

    by_model: dict[str, dict[str, float | int]] = {}
    for item in daily:
        entry = by_model.setdefault(
            item.model,
            {"tokens_in": 0, "tokens_out": 0, "cost": 0.0},
        )
        entry["tokens_in"] = int(entry["tokens_in"]) + (item.tokens_in or 0)
        entry["tokens_out"] = int(entry["tokens_out"]) + (item.tokens_out or 0)
        entry["cost"] = float(entry["cost"]) + (item.cost or 0.0)

    ordered = sorted(
        by_model.items(),
        key=lambda kv: (float(kv[1]["cost"]), int(kv[1]["tokens_in"]) + int(kv[1]["tokens_out"])),
        reverse=True,
    )
    total_in = sum(int(v["tokens_in"]) for _, v in ordered)
    total_out = sum(int(v["tokens_out"]) for _, v in ordered)
    total_cost = sum(float(v["cost"]) for _, v in ordered)
    header = (
        f"Usage IA du jour\n"
        f"Total : {_fmt_tokens(total_in)} → {_fmt_tokens(total_out)} jetons · "
        f"${total_cost:.2f} / ${budget:.2f}"
    )
    if not ordered:
        return f"{header}\nAucune consommation enregistrée aujourd'hui."
    lines = [
        f"- {model} : {_fmt_tokens(int(v['tokens_in']))} → "
        f"{_fmt_tokens(int(v['tokens_out']))} (${float(v['cost']):.4f})"
        for model, v in ordered
    ]
    return header + "\n" + "\n".join(lines)


def _tg_format_skills(core_state: JarvisCoreState, query: str = "") -> str:
    rt = core_state.ensure_runtime()
    loaded_skills = getattr(rt, "skills", None)
    if loaded_skills is None:
        try:
            loaded_skills = load_skills()
        except Exception:
            loaded_skills = []
    skills_list = list(loaded_skills)

    q = (query or "").strip().lower()
    if q:
        matches = [s for s in skills_list if q in s.name.lower() or q in s.description.lower()]
        if not matches:
            return f"Skills et outils — aucun skill ne correspond à « {query.strip()} » ({len(skills_list)} skill(s) chargé(s))."
        shown = matches[:15]
        lines = [f"- {s.name} : {s.description.splitlines()[0][:90]}" for s in shown]
        extra = f"\n(+{len(matches) - len(shown)} autre(s))" if len(matches) > len(shown) else ""
        return (
            f"Skills et outils — {len(matches)} résultat(s) pour « {query.strip()} » :\n"
            + "\n".join(lines)
            + extra
        )

    mcps = rt.mcp_manager.status_summary() if getattr(rt, "mcp_manager", None) else []
    mcp_lines = (
        [f"- {m['name']} ({'connecté' if m.get('connected') else 'hors ligne'})" for m in mcps]
        if mcps
        else ["- aucun serveur MCP configuré"]
    )
    integrations = [
        f"{i.id} ({'actif' if i.enabled else 'inactif'})"
        for i in core_state.integrations.list_info()
    ]
    tools_count = len(rt.tool_registry.list_schemas())
    if skills_list:
        preview = ", ".join(s.name for s in skills_list[:10])
        suffix = f" (+{len(skills_list) - 10} autres)" if len(skills_list) > 10 else ""
        skills_summary = f"{len(skills_list)} chargé(s) : {preview}{suffix}"
    else:
        skills_summary = "aucun skill local chargé"
    return (
        f"Skills et outils ({len(skills_list)} skill(s), {tools_count} outil(s) actif(s))\n"
        f"Skills : {skills_summary}\n"
        f"Serveurs MCP :\n" + "\n".join(mcp_lines) + "\n"
        f"Intégrations : {', '.join(integrations) if integrations else 'aucune'}"
    )


def _tg_format_settings(core_state: JarvisCoreState) -> str:
    rt = core_state.ensure_runtime()
    pol = rt.policy_store.get() if getattr(rt, "policy_store", None) else None
    agent_cfg = core_state.get_agent_model()
    raw_budget = core_state.db.get_setting("daily_budget_usd")
    budget = float(raw_budget) if raw_budget is not None else 10.0
    ws = (core_state.db.get_setting("telegram_workspace") or "").strip()
    theme = (core_state.db.get_setting("ui_theme") or "jarvis-blue").strip()
    return (
        f"Paramètres actuels\n"
        f"- Modèle agent : {agent_cfg.model if agent_cfg else 'défaut'} "
        f"(raisonnement : {agent_cfg.thinking_mode if agent_cfg else 'auto'})\n"
        f"- Budget quotidien par fournisseur : ${budget:.2f}\n"
        f"- Heures calmes : {pol.quiet_start if pol else '23:00'} - {pol.quiet_end if pol else '08:00'}\n"
        f"- Workspace Telegram : {ws or 'aucun'}\n"
        f"- Thème UI : {theme}\n"
        f"Utilisez /model, /local, /council, /auto, /workspace ou /tint pour modifier."
    )


async def execute_telegram_command(core_state: JarvisCoreState, cmd: str, arg: str) -> str:
    """Execute une commande slash Telegram en s'alignant sur les commandes GUI et Bot."""
    from jarvis_core.channels.telegram import (
        TELEGRAM_HELP_TEXT,
        strip_telegram_continuation_markers,
    )

    rt = core_state.runtime
    if rt and getattr(rt, "attention", None):
        rt.attention.presence.record_telegram_activity()

    if cmd in ("start", "help"):
        return TELEGRAM_HELP_TEXT
    if cmd == "status":
        return _tg_format_status(core_state)
    if cmd in ("clear", "new"):
        cleared = core_state.db.clear_messages()
        if rt is not None and getattr(rt, "agent", None) is not None:
            rt.agent.clear_history()
        return f"Nouvelle conversation démarrée ({cleared} message(s) effacé(s) et contexte vidé)."
    if cmd in ("context", "ctx"):
        runtime = core_state.ensure_runtime()
        info = await asyncio.to_thread(runtime.agent.inspect_context, "telegram")
        lines = [
            f"Contexte actuel ({info['model']} · thinking={info['thinking_mode']})",
            f"Total estimé : {info['total_tokens']:,} / {info['context_window']:,} jetons ({info['usage_pct']}%) · {info['history_count']} msg en RAM",
        ]
        if info.get("last_prompt_tokens"):
            lines.append(f"Dernier appel LLM : {info['last_prompt_tokens']:,} tokens_in")
        for sec in info["sections"]:
            lines.append(f"- {sec['label']} : {sec['tokens']:,} jetons ({sec['items']} élém.)")
        return "\n".join(lines)
    if cmd == "compact":
        runtime = core_state.ensure_runtime()
        res = await runtime.agent.compact_history()
        return (
            f"Contexte compacté : {res['messages_before']} → {res['messages_after']} messages "
            f"({res['tokens_before']:,} → {res['tokens_after']:,} jetons, -{res['tokens_saved']:,} jetons)."
        )
    if cmd == "workspace":
        if not arg:
            ws = (core_state.db.get_setting("telegram_workspace") or "").strip()
            if ws:
                return (
                    f"Workspace actif : {ws}\n"
                    "Utilisez /workspace <dossier> pour changer ou /workspace reset pour désactiver."
                )
            return "Aucun workspace actif. Tapez /workspace <dossier> pour définir le dossier de travail."
        if arg.lower() in ("reset", "clear", "off"):
            core_state.db.set_setting("telegram_workspace", "")
            return "Workspace réinitialisé : mode standard actif."
        parts = arg.split(maxsplit=1)
        target_ws = parts[0].strip()
        prompt_after = parts[1].strip() if len(parts) > 1 else ""
        resolved_path, display_ws = resolve_workspace_directory(
            target_ws, base_root=core_state.base_root
        )
        if resolved_path is None:
            return (
                f"Dossier introuvable : {target_ws}. "
                "Indiquez un chemin existant (ex: ~/Documents/marges)."
            )
        core_state.db.set_setting("telegram_workspace", display_ws)
        if not prompt_after:
            return f"Workspace actif défini sur : {display_ws}"
        res = await core_state.run_chat_turn(
            f"[Workspace actif : {display_ws}]\n{prompt_after}",
            channel="telegram",
            preserve_full_output=True,
        )
        return strip_telegram_continuation_markers(res.content)
    if cmd == "ask":
        if not arg:
            core_state.db.set_setting("telegram_terminal_mode", "ask")
            return (
                "Mode Ask activé sur Telegram : approbation requise à partir du niveau 3. "
                "Tapez /auto pour revenir en mode Auto."
            )
        res = await core_state.run_chat_turn(
            _with_telegram_workspace(core_state, f"/ask {arg}"),
            channel="telegram",
            preserve_full_output=True,
        )
        return strip_telegram_continuation_markers(res.content)
    if cmd in ("local", "council", "moa"):
        target_model = "qwen3.5:2b" if cmd == "local" else "gemini-3.1-pro-preview"
        _backup_telegram_auto_model(core_state)
        core_state.update_role_model("agent", target_model)
        if arg:
            res = await core_state.run_chat_turn(
                _with_telegram_workspace(core_state, arg),
                channel="telegram",
                preserve_full_output=True,
            )
            return strip_telegram_continuation_markers(res.content)
        return (
            f"Modèle local activé ({target_model})."
            if cmd == "local"
            else f"Mode conseil avancé activé ({target_model})."
        )
    if cmd == "auto":
        if not arg:
            default_model = _default_auto_model(core_state)
            core_state.update_role_model("agent", default_model)
            core_state.db.set_setting("telegram_terminal_mode", "auto")
            return (
                f"Mode Auto activé (modèle : {default_model}, commandes terminal sans approbation)."
            )
        rt = core_state.ensure_runtime()
        if not rt.goal_manager:
            return "Orchestrateur d'objectifs indisponible."
        try:
            tg_mode = (
                (core_state.db.get_setting("telegram_terminal_mode") or "auto").strip().lower()
            )
            effective_goal = (
                f"/ask {arg}"
                if tg_mode == "ask" and not arg.lstrip().lower().startswith("/ask")
                else arg
            )
            g = rt.goal_manager.start_goal(effective_goal, notify_on_finish=True)
            budget_info = (
                f"budget max : ${g.max_cost_usd:.2f}"
                if g.max_cost_usd > 0
                else "plafond 10 $/jour/fournisseur"
            )
            return (
                f"Objectif {g.id} lancé (orchestrateur : {g.orchestrator_model}, "
                f"{budget_info}). Je supervise jusqu'à vérification HOCS."
            )
        except Exception as exc:
            return f"Impossible de lancer l'objectif : {exc}"
    if cmd in ("model", "models"):
        rt = core_state.ensure_runtime()
        if arg:
            _backup_telegram_auto_model(core_state)
            updated = core_state.update_role_model("agent", arg)
            return f"Modèle actif (agent) changé pour : {updated.model} ({updated.provider})."
        agent_cfg = core_state.get_agent_model()
        rows = "\n".join(f"- {m.role} : {m.model}" for m in core_state.models)
        thinking = agent_cfg.thinking_mode if agent_cfg else rt.router.thinking_mode
        return (
            f"Configuration des modèles\n"
            f"Modèle actif : {agent_cfg.model if agent_cfg else 'défaut'} · Raisonnement : {thinking}\n"
            f"{rows}"
        )
    if cmd in ("usage", "tokens"):
        return _tg_format_usage(core_state)
    if cmd in ("skills", "skill"):
        return _tg_format_skills(core_state, query=arg)
    if cmd in ("settings", "config"):
        return _tg_format_settings(core_state)
    if cmd in ("tint", "theme"):
        current_theme = (core_state.db.get_setting("ui_theme") or "jarvis-blue").strip()
        next_theme = "jarvis-blue" if current_theme == "amber" else "amber"
        core_state.db.set_setting("ui_theme", next_theme)
        return (
            "Accent laiton activé (préférence enregistrée)."
            if next_theme == "amber"
            else "Accent bleu Jarvis activé (préférence enregistrée)."
        )
    if cmd == "brief":
        res = await core_state.run_chat_turn(
            "Fais-moi un résumé concis des notifications et événements récents.",
            channel="telegram",
            preserve_full_output=True,
        )
        return strip_telegram_continuation_markers(res.content)
    if cmd == "remember":
        if not arg:
            return "Usage : /remember <fait à mémoriser>"
        res = await core_state.run_chat_turn(
            f"Mémorise ce fait : {arg}",
            channel="telegram",
            preserve_full_output=True,
        )
        return strip_telegram_continuation_markers(res.content)
    if cmd == "forget":
        if not arg:
            return "Usage : /forget <fait à oublier>"
        res = await core_state.run_chat_turn(
            f"Oublie ce fait : {arg}",
            channel="telegram",
            preserve_full_output=True,
        )
        return strip_telegram_continuation_markers(res.content)
    if cmd == "quiet":
        rt = core_state.ensure_runtime()
        if rt.policy_store is None:
            return "Politique de notifications indisponible."
        pol = rt.policy_store.get()
        if not arg and pol.snooze_until:
            rt.policy_store.update(snooze_until=None)
            return "Mode silencieux désactivé."
        hours = 2
        if arg:
            try:
                hours = max(1, min(24, int(arg.strip().rstrip("hH"))))
            except ValueError:
                return "Usage : /quiet [heures entre 1 et 24]"
        until = (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat()
        rt.policy_store.update(snooze_until=until)
        return f"Mode silencieux activé pour {hours}h."
    if cmd == "pause":
        rt = core_state.ensure_runtime()
        if rt.policy_store is None:
            return "Politique de notifications indisponible."
        pol = rt.policy_store.get()
        updated = rt.policy_store.update(enabled=not pol.enabled)
        return (
            "Notifications réactivées."
            if updated.enabled
            else "Notifications suspendues jusqu'au prochain /pause."
        )
    if cmd == "goal":
        if not arg:
            return "Usage : /goal <objectif complet à atteindre>"
        rt = core_state.ensure_runtime()
        if not rt.goal_manager:
            return "Orchestrateur d'objectifs indisponible."
        try:
            tg_mode = (
                (core_state.db.get_setting("telegram_terminal_mode") or "auto").strip().lower()
            )
            effective_goal = (
                f"/ask {arg}"
                if tg_mode == "ask" and not arg.lstrip().lower().startswith("/ask")
                else arg
            )
            g = rt.goal_manager.start_goal(goal_text=effective_goal, notify_on_finish=True)
            budget_info = (
                f"budget max : ${g.max_cost_usd:.2f}"
                if g.max_cost_usd > 0
                else "plafond 10 $/jour/fournisseur"
            )
            return (
                f"Objectif {g.id} lancé (orchestrateur : {g.orchestrator_model}, "
                f"{budget_info}). Je supervise jusqu'à vérification."
            )
        except Exception as exc:
            return f"Impossible de lancer l'objectif : {exc}"
    if cmd == "goals":
        rt = core_state.ensure_runtime()
        if not rt.goal_manager:
            return "Orchestrateur d'objectifs indisponible."
        goals = rt.goal_manager.list_goals(limit=5)
        if not goals:
            return "Aucun objectif enregistré."
        return "\n".join(
            f"- {g.id} [{g.status} {g.progress_pct}%] (${g.cost_usd:.3f}) : {g.title[:55]}"
            for g in goals
        )
    if cmd == "tasks":
        rt = core_state.ensure_runtime()
        lines: list[str] = []
        if rt.goal_manager:
            for g in rt.goal_manager.list_goals(limit=5):
                lines.append(
                    f"- {g.id} [{g.status} {g.progress_pct}%] (${g.cost_usd:.3f}) : {g.title[:55]}"
                )
        if rt.task_manager:
            for t in rt.task_manager.list_tasks(limit=5):
                lines.append(
                    f"- {t.id} [{t.status}] ({t.iterations}{f'/{t.max_iterations}' if t.max_iterations > 0 else ''}) : {t.goal[:60]}"
                )
        if not lines:
            return "Aucun objectif ou tâche autonome enregistré."
        return "\n".join(lines[:8])
    if cmd == "stop":
        rt = core_state.ensure_runtime()
        if rt.autonomy_policy:
            rt.autonomy_policy.activate_emergency_stop(core_state.db)
        cancelled: list[str] = []
        if rt.task_manager:
            cancelled.extend(rt.task_manager.emergency_stop_all())
        if rt.goal_manager:
            cancelled.extend(rt.goal_manager.emergency_stop_all())
        if rt.agent and hasattr(rt.agent, "cancel_background_subagents"):
            cancelled.extend(rt.agent.cancel_background_subagents())
        if rt.venture_manager:
            rt.venture_manager.emergency_stop()
        if rt.tiktok_studio:
            await rt.tiktok_studio.emergency_stop()
        return f"Arrêt d'urgence activé ({len(cancelled)} tâche(s)/objectif(s) annulé(s))."
    return f"Commande /{cmd} reçue."


class PersonaSettings(BaseModel):
    enabled: bool
    samples_count: int = 0


class PersonaSettingsUpdate(BaseModel):
    enabled: bool


def create_app(state: JarvisCoreState | None = None) -> FastAPI:
    if not os.environ.get("PYTEST_CURRENT_TEST"):
        load_dotenv(override=False)
    plain_tok, hash_tok, _ = get_configured_api_auth()
    if not plain_tok and not hash_tok:
        if os.environ.get("JARVIS_ALLOW_INSECURE") == "1":
            logger.warning(
                "JARVIS_API_TOKEN / JARVIS_API_TOKEN_HASH absent : mode non authentifie (loopback uniquement)."
            )
        else:
            raise RuntimeError(
                "JARVIS_API_TOKEN ou JARVIS_API_TOKEN_HASH manquant. Definissez-le dans .env, "
                "ou JARVIS_ALLOW_INSECURE=1 pour un usage local sans jeton."
            )

    core_state = state or JarvisCoreState()
    if core_state.runtime is None:
        core_state.ensure_runtime()
    elif core_state.db.get_setting("role_models"):
        for cfg in core_state.models:
            core_state.runtime.router.set_role_model(
                cfg.role,
                cfg.model,
                cfg.provider,
                thinking_mode=cfg.thinking_mode,
            )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        stop_event = asyncio.Event()

        async def _attention_tick_loop():
            while not stop_event.is_set():
                try:
                    await asyncio.sleep(30)
                    rt = core_state.runtime
                    if rt and getattr(rt, "attention", None):
                        now_ts = time.time()
                        rt.attention.check_escalations()
                        if int(now_ts) % 300 < 30:
                            await rt.attention.flush_triage_batch(current_hour=datetime.now().hour)
                    if rt and getattr(rt, "goal_manager", None):
                        await rt.goal_manager.tick_sleeping_goals()
                    if rt and getattr(rt, "venture_manager", None):
                        await rt.venture_manager.maybe_run_scheduled_cycle()
                except asyncio.CancelledError:
                    break
                except Exception as exc:
                    logger.debug("Attention tick: %s", exc)

        async def _tiktok_tick_loop() -> None:
            # Boucle à part : une tâche lente de l'autre ferait manquer l'heure prévue.
            while not stop_event.is_set():
                await asyncio.sleep(30)
                try:
                    if core_state.runtime and core_state.runtime.tiktok_studio:
                        core_state.runtime.tiktok_studio.tick()
                except Exception:
                    logger.exception("Programmation TikTok impossible")

        tick_task = asyncio.create_task(_attention_tick_loop())
        tiktok_tick_task = (
            None if core_state._is_isolated_test else asyncio.create_task(_tiktok_tick_loop())
        )

        telegram_task: asyncio.Task | None = None
        telegram_bot: Any = None
        telegram_dp: Any = None

        if not core_state._is_isolated_test:
            tg_token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
            tg_chat = os.environ.get("TELEGRAM_ALLOWED_CHAT_ID", "").strip()
            if tg_token and tg_chat:
                try:
                    from jarvis_core.channels.telegram import (
                        TelegramGateway,
                        strip_telegram_continuation_markers,
                    )

                    async def _tg_text(text: str) -> str:
                        return await execute_telegram_text(core_state, text)

                    async def _tg_text_progress(
                        text: str, update_status: Callable[[str], Awaitable[None]]
                    ) -> str:
                        return await execute_telegram_text(
                            core_state, text, on_status=update_status
                        )

                    async def _tg_voice(audio_bytes: bytes) -> tuple[str, bytes | None]:
                        rt = core_state.runtime
                        if rt and getattr(rt, "attention", None):
                            rt.attention.presence.record_telegram_activity()
                        b64 = base64.b64encode(audio_bytes).decode("ascii")
                        try:
                            transcript = await core_state.transcribe_audio(
                                b64, mime_type="audio/ogg", verify_speaker=False
                            )
                        except Exception as exc:
                            return (f"Impossible de transcrire le message vocal : {exc}", None)
                        if not transcript or transcript.strip().upper() == "SILENCE":
                            return ("Aucune parole distincte détectée dans ce message vocal.", None)
                        res = await core_state.run_chat_turn(
                            f"[Message vocal transcrit] : {transcript}",
                            channel="telegram",
                            preserve_full_output=True,
                        )
                        return (strip_telegram_continuation_markers(res.content), None)

                    async def _tg_photo(image_bytes: bytes, caption: str) -> str:
                        rt = core_state.runtime
                        if rt and getattr(rt, "attention", None):
                            rt.attention.presence.record_telegram_activity()
                        b64 = base64.b64encode(image_bytes).decode("ascii")
                        prompt = caption.strip() or "Que vois-tu sur cette image ?"
                        try:
                            turn_res = await rt.agent.run_turn(
                                user_input=prompt,
                                channel="telegram",
                                role_name="vision" if "vision" in rt.router.roles else "agent",
                                images=[ImageAttachment(mime_type="image/jpeg", base64_data=b64)],
                                preserve_full_output=True,
                            )
                            clean_text = strip_telegram_continuation_markers(turn_res.text)
                            core_state.db.add_message("user", f"[Photo envoyée] {prompt}")
                            core_state.db.add_message("assistant", clean_text)
                            return clean_text
                        except Exception as exc:
                            return f"Erreur analyse photo : {exc}"

                    async def _tg_approval(approval_id: str, approved: bool) -> str:
                        core_state.db.decide_approval(approval_id, approved)
                        rt = core_state.runtime
                        if rt and getattr(rt, "approvals", None):
                            try:
                                rt.approvals.resolve(approval_id, approved, channel="telegram")
                            except KeyError:
                                pass
                            except Exception as exc:
                                return f"Erreur approbation: {exc}"
                        for q in list(core_state.ws_broadcast_queues):
                            q.put_nowait(
                                (
                                    "approval.resolved",
                                    {
                                        "id": approval_id,
                                        "approved": approved,
                                        "status": "approved" if approved else "denied",
                                        "channel": "telegram",
                                    },
                                )
                            )
                        status = "approuvée" if approved else "refusée"
                        return f"Action {approval_id} {status}."

                    async def _tg_tiktok_catchup(key: str, accept: bool) -> str:
                        rt = core_state.runtime
                        if rt is None or rt.tiktok_studio is None:
                            return "Studio TikTok indisponible."
                        return rt.tiktok_studio.answer_catchup_key(key, accept)

                    async def _tg_alert_ack(alert_id: str, too_noisy: bool) -> str:
                        rt = core_state.runtime
                        core_state.db.ack_alert(alert_id, too_noisy=too_noisy)
                        if rt and getattr(rt, "attention", None):
                            if too_noisy:
                                rt.attention.mark_too_noisy(alert_id)
                            else:
                                rt.attention.acknowledge(alert_id)
                        return (
                            "Alerte marquée comme trop bruyante."
                            if too_noisy
                            else "Alerte acquittée."
                        )

                    async def _tg_cmd(cmd: str, arg: str) -> str:
                        return await execute_telegram_command(core_state, cmd, arg)

                    def _tg_pop_visual_media() -> tuple[bytes, str, str] | None:
                        art = core_state.pending_telegram_visual
                        core_state.pending_telegram_visual = None
                        if not art:
                            return None
                        from jarvis_core.tools.visual_artifact import render_visual_artifact_media

                        return render_visual_artifact_media(art)

                    tg_gateway = TelegramGateway(
                        bot_token=tg_token,
                        allowed_chat_id=tg_chat,
                        on_text=_tg_text,
                        on_text_progress=_tg_text_progress,
                        on_voice=_tg_voice,
                        on_photo=_tg_photo,
                        on_command=_tg_cmd,
                        on_approval=_tg_approval,
                        on_tiktok_catchup=_tg_tiktok_catchup,
                        on_alert_ack=_tg_alert_ack,
                        pop_visual_media=_tg_pop_visual_media,
                    )
                    telegram_bot, telegram_dp = tg_gateway.build_aiogram_dispatcher()

                    async def _run_tg():
                        from aiogram.types import BotCommand

                        from jarvis_core.channels.telegram import TELEGRAM_MENU_COMMANDS

                        logger.info("Bot Telegram démarré pour chat_id=%s", tg_chat)
                        try:
                            await telegram_bot.set_my_commands(
                                [
                                    BotCommand(command=cmd, description=desc)
                                    for cmd, desc in TELEGRAM_MENU_COMMANDS
                                ]
                            )
                        except Exception as exc:
                            logger.debug("Synchronisation menu commandes Telegram: %s", exc)
                        try:
                            await telegram_dp.start_polling(telegram_bot, handle_signals=False)
                        except asyncio.CancelledError:
                            pass
                        except Exception as exc:
                            logger.warning("Erreur polling Telegram: %s", exc)

                    telegram_task = asyncio.create_task(_run_tg())
                except Exception as exc:
                    logger.warning("Échec initialisation bot Telegram: %s", exc)

        if not core_state._is_isolated_test:
            rt_init = core_state.runtime
            if rt_init and rt_init.sandbox_manager:
                set_active_sandbox_manager(rt_init.sandbox_manager)
                try:
                    await rt_init.sandbox_manager.ensure_started(background_build=True)
                except Exception as exc:
                    logger.warning("Demarrage sandbox automatique: %s", exc)
            if rt_init and rt_init.mcp_manager:
                try:
                    await rt_init.mcp_manager.connect_enabled_servers()
                except Exception as exc:
                    logger.warning("Connexion MCP au demarrage: %s", exc)
            if rt_init and rt_init.venture_manager:
                try:
                    rt_init.venture_manager.auto_resume_on_boot(start_loop=True)
                except Exception as exc:
                    logger.warning("Auto-reprise Venture Studio au demarrage: %s", exc)

        core_state.scheduler = _build_routine_scheduler(core_state)
        if not core_state._is_isolated_test and core_state.scheduler is not None:
            core_state.scheduler.start()
            logger.info("Routines planifiees demarrees : %s", core_state.scheduler.registered_jobs)

        studio = core_state.runtime.tiktok_studio if core_state.runtime else None
        if not core_state._is_isolated_test and studio is not None:
            try:
                studio.recover_on_startup()
                studio.remind_catchups()
            except Exception:
                logger.exception("Reprise du studio TikTok impossible")

        # Rattrapage : si la derniere sauvegarde date de plus de 24 h (service arrete la
        # nuit, machine eteinte), on en cree une avant de servir des requetes.
        if not core_state._is_isolated_test and _backup_is_stale(core_state.backup_dir):
            try:
                target = await asyncio.to_thread(
                    backup_database, core_state.db.db_path, core_state.backup_dir
                )
                logger.info("Sauvegarde de demarrage : %s", target)
            except Exception:
                logger.exception("Sauvegarde de demarrage impossible")

        try:
            yield
        finally:
            stop_event.set()
            if tiktok_tick_task is not None:
                tiktok_tick_task.cancel()
            core_state.stop_ws_fanout()
            if core_state.runtime and core_state.runtime.tiktok_studio:
                try:
                    await core_state.runtime.tiktok_studio.shutdown()
                except Exception:
                    logger.exception("Arrêt du studio TikTok impossible")
            if core_state.scheduler is not None:
                core_state.scheduler.shutdown()
                core_state.scheduler = None
            if core_state.runtime and core_state.runtime.mcp_manager:
                try:
                    await core_state.runtime.mcp_manager.disconnect_all()
                except Exception:
                    pass
            if core_state.runtime and core_state.runtime.browser_toolkit:
                try:
                    await core_state.runtime.browser_toolkit.close()
                except Exception:
                    pass
            if core_state.runtime and core_state.runtime.venture_manager:
                try:
                    core_state.runtime.venture_manager.stop_background_loop()
                except Exception:
                    pass
            if core_state.runtime and core_state.runtime.sandbox_manager:
                try:
                    await core_state.runtime.sandbox_manager.stop()
                except Exception:
                    pass
                set_active_sandbox_manager(None)
            tick_task.cancel()
            if telegram_task:
                telegram_task.cancel()
                try:
                    await telegram_task
                except asyncio.CancelledError:
                    pass
            if telegram_bot:
                try:
                    await telegram_bot.session.close()
                except Exception:
                    pass
            try:
                await tick_task
            except asyncio.CancelledError:
                pass
            core_state.audio_ducker.restore()

    application = FastAPI(title="JARVIS 2.0 Core API", version="2.0.0", lifespan=lifespan)
    application.state.core = core_state

    application.add_middleware(
        CORSMiddleware,
        allow_origins=["http://127.0.0.1:5173", "http://localhost:5173", "http://127.0.0.1:8765"],
        allow_origin_regex=r"^https?://(127\.0\.0\.1|localhost)(:\d+)?$",
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @application.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> Response:
        logger.exception("Erreur interne non geree sur %s %s", request.method, request.url.path)
        return Response(
            content=json.dumps({"detail": "Erreur interne du serveur."}),
            status_code=500,
            media_type="application/json",
        )

    @application.middleware("http")
    async def security_headers_middleware(request: Request, call_next: Any) -> Response:
        path = request.url.path
        peer = request.client.host if request.client else "unknown"
        plain_api_tok, hash_api_tok, signing_key = get_configured_api_auth()
        auth_enabled = bool(plain_api_tok or hash_api_tok)
        is_public_health = path == "/api/health" and request.method in ("GET", "HEAD")
        is_oauth_callback = request.method == "GET" and bool(_OAUTH_CALLBACK_PATH_RE.match(path))
        is_trading_webhook = path == "/api/webhooks/trading"
        is_heartbeat_webhook = path == "/api/webhooks/heartbeat"
        used_query_token = False
        bootstrap_session_cookie = False

        if (
            path.startswith("/api/")
            and not is_public_health
            and not is_oauth_callback
            and not is_trading_webhook
            and not is_heartbeat_webhook
        ):
            if auth_enabled and core_state._auth_fail_limiter.is_limited(f"auth:{peer}"):
                return Response(
                    content=json.dumps(
                        {"detail": "Trop de tentatives d'authentification échouées."}
                    ),
                    status_code=429,
                    media_type="application/json",
                )
            auth = request.headers.get("Authorization", "")
            bearer_tok = auth[7:].strip() if auth.lower().startswith("bearer ") else None
            cookie_val = request.cookies.get(_SESSION_COOKIE_NAME)
            query_tok = (
                request.query_params.get("token") if request.method in ("GET", "HEAD") else None
            )

            authenticated = not auth_enabled
            if auth_enabled:
                if bearer_tok and verify_api_token(
                    bearer_tok, plain_token=plain_api_tok, token_hash=hash_api_tok
                ):
                    authenticated = True
                elif cookie_val and verify_session_cookie(signing_key, cookie_val):
                    authenticated = True
                elif query_tok and verify_api_token(
                    query_tok, plain_token=plain_api_tok, token_hash=hash_api_tok
                ):
                    authenticated = True
                    used_query_token = True
                    bootstrap_session_cookie = True

            if not authenticated:
                if auth_enabled:
                    core_state._auth_fail_limiter.allow(f"auth:{peer}")
                return Response(
                    content=json.dumps({"detail": "Jeton d'accès invalide ou manquant."}),
                    status_code=401,
                    media_type="application/json",
                )
        elif auth_enabled and request.method in ("GET", "HEAD") and "token" in request.query_params:
            nav_tok = request.query_params.get("token")
            if verify_api_token(nav_tok, plain_token=plain_api_tok, token_hash=hash_api_tok):
                used_query_token = True
                bootstrap_session_cookie = True

        try:
            response = await call_next(request)
        except Exception:
            logger.exception("Erreur interne non geree sur %s %s", request.method, path)
            response = Response(
                content=json.dumps({"detail": "Erreur interne du serveur."}),
                status_code=500,
                media_type="application/json",
            )
        if used_query_token:
            response.headers["Cache-Control"] = "no-store, private"
        if bootstrap_session_cookie and signing_key:
            response.set_cookie(
                key=_SESSION_COOKIE_NAME,
                value=sign_session_cookie(signing_key, ttl=_SESSION_COOKIE_TTL_SECONDS),
                max_age=_SESSION_COOKIE_TTL_SECONDS,
                httponly=True,
                samesite="strict",
                secure=request.url.scheme == "https",
                path="/",
            )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; object-src 'none'; base-uri 'self'; "
            "frame-ancestors 'none'; worker-src 'self' blob:; "
            "img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
            "font-src 'self'; connect-src 'self' ws: wss:;"
        )
        return response

    @application.post("/api/auth/session")
    def create_auth_session(request: Request, response: Response) -> dict[str, Any]:
        _, _, signing_key = get_configured_api_auth()
        if signing_key:
            cookie_val = sign_session_cookie(signing_key, ttl=_SESSION_COOKIE_TTL_SECONDS)
            response.set_cookie(
                key=_SESSION_COOKIE_NAME,
                value=cookie_val,
                max_age=_SESSION_COOKIE_TTL_SECONDS,
                httponly=True,
                samesite="strict",
                secure=request.url.scheme == "https",
                path="/",
            )
        response.headers["Cache-Control"] = "no-store, private"
        return {"ok": True, "ttl_seconds": _SESSION_COOKIE_TTL_SECONDS}

    @application.post("/api/auth/logout")
    def logout_auth_session(response: Response) -> dict[str, bool]:
        response.delete_cookie(key=_SESSION_COOKIE_NAME, path="/")
        response.headers["Cache-Control"] = "no-store, private"
        return {"ok": True}

    @application.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "service": "jarvis-core", "version": app_version()}

    @application.get("/api/activity")
    def get_activity() -> dict[str, Any]:
        """Etat de travail courant : objectif ou tache autonome en cours."""
        return _current_activity(core_state)

    @application.get("/api/version", response_model=VersionInfo)
    def get_version() -> VersionInfo:
        now = datetime.now(timezone.utc)
        return VersionInfo(
            version=app_version(),
            schema_version=core_state.db.schema_version,
            python=platform.python_version(),
            platform=platform.platform(),
            data_dir=str(core_state.data_dir),
            started_at=core_state.started_at.isoformat(),
            uptime_seconds=int((now - core_state.started_at).total_seconds()),
        )

    @application.get("/api/updates/check", response_model=UpdateStatus)
    async def get_update_status() -> UpdateStatus:
        return await check_for_update(app_version())

    @application.get("/api/backups", response_model=BackupConfig)
    def get_backups() -> BackupConfig:
        return _backup_config(core_state)

    @application.post("/api/backups", response_model=BackupConfig)
    def create_backup() -> BackupConfig:
        try:
            backup_database(core_state.db.db_path, core_state.backup_dir)
        except BackupError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        return _backup_config(core_state)

    @application.get("/api/doctor")
    def run_doctor() -> dict[str, Any]:
        checks = collect_checks(core_state.data_dir, core_state.base_root, core_state.env_file)
        return {
            "status": worst_status(checks),
            "report": format_report(checks),
            "checks": [
                {"name": check.name, "status": check.status, "detail": check.detail}
                for check in checks
            ],
        }

    @application.post("/api/workspace/resolve")
    def resolve_workspace_endpoint(payload: WorkspaceResolveRequest) -> dict[str, Any]:
        resolved_path, display_ws = resolve_workspace_directory(
            payload.path, base_root=core_state.base_root
        )
        if resolved_path is None:
            return {"found": False, "path": None, "display": None}
        return {"found": True, "path": str(resolved_path), "display": display_ws}

    # === Conversation ===

    @application.get("/api/messages", response_model=list[ChatMessage])
    def get_messages(limit: int = Query(default=100, ge=1, le=500)) -> list[ChatMessage]:
        return core_state.db.list_messages(limit=limit)

    @application.get("/api/messages/{message_id}/tools", response_model=list[ToolCallRecord])
    def get_message_tools(message_id: str) -> list[ToolCallRecord]:
        return core_state.db.get_message_tools(message_id)

    @application.post("/api/messages/send", response_model=ChatMessage)
    async def send_message(payload: SendMessageRequest) -> ChatMessage:
        return await core_state.run_chat_turn(payload.text, preserve_full_output=True)

    @application.post("/api/messages/clear")
    def clear_messages() -> dict[str, int]:
        core_state.close_visual_artifact(reason="conversation_cleared")
        context_cleared = 0
        if (
            core_state.runtime is not None
            and getattr(core_state.runtime, "agent", None) is not None
        ):
            context_cleared = core_state.runtime.agent.clear_history()
        return {"cleared": core_state.db.clear_messages(), "context_cleared": context_cleared}

    @application.get("/api/context")
    async def get_context_breakdown() -> dict[str, Any]:
        runtime = core_state.ensure_runtime()
        return await asyncio.to_thread(runtime.agent.inspect_context, "web")

    @application.post("/api/messages/compact")
    async def compact_messages_context() -> dict[str, Any]:
        runtime = core_state.ensure_runtime()
        return await runtime.agent.compact_history()

    # === Fenetre visuelle dediee ===

    @application.get("/api/visual-artifact")
    def get_active_visual_artifact() -> dict[str, Any]:
        return {"artifact": core_state.active_visual_artifact}

    @application.delete("/api/visual-artifact")
    def delete_active_visual_artifact() -> dict[str, bool]:
        closed = core_state.close_visual_artifact(reason="user_closed")
        return {"closed": closed}

    @application.post("/api/visual-artifact/window/open")
    def open_visual_artifact_window(request: Request) -> dict[str, bool]:
        if core_state._visual_window_proc is not None:
            try:
                if core_state._visual_window_proc.poll() is None:
                    return {"opened": True}
            except Exception:
                pass
            core_state._visual_window_proc = None

        browser_bin = (
            "/usr/lib/chromium/chromium"
            if Path("/usr/lib/chromium/chromium").is_file()
            else shutil.which("chromium")
            or shutil.which("chromium-browser")
            or shutil.which("google-chrome-stable")
        )
        if not browser_bin:
            return {"opened": False}

        config_home = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
        user_data_dir = Path(config_home).expanduser() / "chromium-jarvis"
        port = request.url.port or 8765
        host = (
            request.url.hostname
            if request.url.hostname in ("localhost", "127.0.0.1", "::1")
            else "localhost"
        )
        scheme = "https" if request.url.scheme == "https" else "http"
        visual_url = f"{scheme}://{host}:{port}/visual"
        plain_tok, _, signing_key = get_configured_api_auth()
        cookie_val = request.cookies.get(_SESSION_COOKIE_NAME)
        if plain_tok and not (cookie_val and verify_session_cookie(signing_key, cookie_val)):
            visual_url = f"{visual_url}?token={quote(plain_tok)}"

        try:
            proc = subprocess.Popen(
                [
                    browser_bin,
                    f"--user-data-dir={user_data_dir}",
                    "--disable-popup-blocking",
                    f"--app={visual_url}",
                    "--window-size=980,660",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            core_state._visual_window_proc = proc
            return {"opened": True}
        except OSError:
            logger.warning("Ouverture de la fenetre visuelle Chromium impossible")
            return {"opened": False}

    @application.post("/api/voice/transcribe")
    async def transcribe_voice(payload: VoiceTranscribeRequest) -> dict[str, str]:
        try:
            text = await core_state.transcribe_audio(
                payload.audio_base64, mime_type=payload.mime_type
            )
            return {"text": text}
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(
                status_code=502,
                detail=f"Erreur transcription : {redact_sensitive_text(str(exc))}",
            ) from exc

    @application.post("/api/voice/wake-check")
    async def wake_check_voice(payload: VoiceTranscribeRequest) -> dict[str, str]:
        try:
            text = await core_state.wake_check_audio(
                payload.audio_base64,
                mime_type=payload.mime_type,
                wake_threshold=payload.wake_threshold,
            )
            return {"text": text}
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(
                status_code=502,
                detail=f"Erreur wake-check : {redact_sensitive_text(str(exc))}",
            ) from exc

    @application.post("/api/voice/speak")
    async def speak_voice(payload: VoiceSpeakRequest) -> dict[str, Any]:
        audio_b64, sample_rate = await core_state.synthesize_speech(payload.text)
        return {"audio_base64": audio_b64, "sample_rate": sample_rate}

    @application.post("/api/voice/ducking")
    async def voice_ducking(payload: VoiceDuckingRequest) -> dict[str, Any]:
        if payload.active:
            return await asyncio.to_thread(core_state.audio_ducker.duck, payload.ratio)
        return await asyncio.to_thread(core_state.audio_ducker.restore)

    @application.get("/api/voice/settings", response_model=TtsSettings)
    def get_tts_settings() -> TtsSettings:
        return TtsSettings(**core_state.tts_settings.get_settings())

    @application.put("/api/voice/settings", response_model=TtsSettings)
    def update_tts_settings(payload: TtsSettingsUpdate) -> TtsSettings:
        return TtsSettings(**core_state.tts_settings.update_settings(speed=payload.speed))

    @application.get("/api/persona/settings", response_model=PersonaSettings)
    def get_persona_settings() -> PersonaSettings:
        return PersonaSettings(**core_state.style_profile.get_settings())

    @application.put("/api/persona/settings", response_model=PersonaSettings)
    def update_persona_settings(payload: PersonaSettingsUpdate) -> PersonaSettings:
        return PersonaSettings(**core_state.style_profile.set_enabled(payload.enabled))

    @application.get("/api/voice/profiles", response_model=VoiceProfilesConfig)
    def get_voice_profiles() -> VoiceProfilesConfig:
        return core_state.voice_profiles.get_config()

    @application.put("/api/voice/profiles/settings", response_model=VoiceProfilesConfig)
    def update_voice_profile_settings(
        payload: VoiceProfileSettingsRequest,
    ) -> VoiceProfilesConfig:
        return core_state.voice_profiles.update_settings(
            enabled=payload.enabled,
            threshold=payload.threshold,
        )

    @application.post("/api/voice/profiles", response_model=VoiceProfilesConfig)
    async def create_voice_profile(payload: VoiceProfileCreateRequest) -> VoiceProfilesConfig:
        try:
            audio_bytes = base64.b64decode(payload.audio_base64)
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Audio base64 invalide.") from exc
        try:
            return await asyncio.to_thread(
                core_state.voice_profiles.enroll_profile,
                name=payload.name,
                role=payload.role,
                audio_bytes=audio_bytes,
                mime_type=payload.mime_type,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @application.post(
        "/api/voice/profiles/{profile_id}/samples", response_model=VoiceProfilesConfig
    )
    async def add_voice_profile_sample(
        profile_id: str, payload: VoiceProfileSampleRequest
    ) -> VoiceProfilesConfig:
        try:
            audio_bytes = base64.b64decode(payload.audio_base64)
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Audio base64 invalide.") from exc
        try:
            return await asyncio.to_thread(
                core_state.voice_profiles.add_sample,
                profile_id,
                audio_bytes,
                payload.mime_type,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @application.delete("/api/voice/profiles/{profile_id}", response_model=VoiceProfilesConfig)
    def delete_voice_profile(profile_id: str) -> VoiceProfilesConfig:
        try:
            return core_state.voice_profiles.delete_profile(profile_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @application.post("/api/voice/profiles/verify", response_model=VoiceVerifyResult)
    async def verify_voice_profile(payload: VoiceProfileSampleRequest) -> VoiceVerifyResult:
        try:
            audio_bytes = base64.b64decode(payload.audio_base64)
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Audio base64 invalide.") from exc
        try:
            return await asyncio.to_thread(
                core_state.voice_profiles.verify_audio,
                audio_bytes,
                payload.mime_type,
                force=True,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # === Memoire ===

    @application.get("/api/memory/graph", response_model=MemoryGraph)
    def get_memory_graph() -> MemoryGraph:
        runtime = core_state.ensure_runtime()
        return runtime.memory_engine.graph_snapshot()

    @application.post("/api/memory/import-archive", response_model=MemoryArchiveImportResult)
    async def post_memory_import_archive(
        payload: MemoryArchiveImportRequest,
    ) -> MemoryArchiveImportResult:
        import base64
        import tempfile

        from ..memory.archive_import import import_personal_archive

        if not payload.content_base64 and not (payload.local_path or "").strip():
            raise HTTPException(
                status_code=400,
                detail="Fournir un fichier (content_base64) ou un chemin local (local_path).",
            )

        runtime = core_state.ensure_runtime()
        owner_names = [s.strip() for s in (payload.owner or "Tom").split(",") if s.strip()] or [
            "Tom"
        ]
        tmp_dir_ctx: tempfile.TemporaryDirectory[str] | None = None
        try:
            if payload.content_base64:
                try:
                    raw_bytes = base64.b64decode(payload.content_base64, validate=True)
                except Exception as exc:
                    raise HTTPException(status_code=400, detail="Contenu base64 invalide.") from exc
                if len(raw_bytes) > 50 * 1024 * 1024:
                    raise HTTPException(
                        status_code=413,
                        detail="Fichier trop volumineux (> 50 Mo). Utilise le chemin local pour les grosses archives.",
                    )
                safe_name = Path(payload.filename or "archive.txt").name
                if not safe_name or safe_name in (".", ".."):
                    safe_name = "archive.txt"
                tmp_dir_ctx = tempfile.TemporaryDirectory(prefix="jarvis_upload_")
                target_path = Path(tmp_dir_ctx.name) / safe_name
                target_path.write_bytes(raw_bytes)
            else:
                target_path = Path(str(payload.local_path)).expanduser().resolve()
                if any(
                    str(target_path).startswith(prefix)
                    for prefix in ("/etc", "/proc", "/sys", "/dev")
                ):
                    raise HTTPException(status_code=400, detail="Chemin système refusé.")
                if not target_path.exists():
                    raise HTTPException(
                        status_code=404, detail=f"Chemin introuvable : {target_path}"
                    )

            stats = await import_personal_archive(
                runtime.memory_engine,
                None if not payload.use_llm else runtime.router,
                target_path,
                source=payload.source,
                owner_names=owner_names,
                max_chunks=payload.max_chunks,
                use_llm=payload.use_llm,
                dry_run=payload.dry_run,
                backup_dir=None if payload.dry_run else core_state.backup_dir,
            )
            return MemoryArchiveImportResult(**stats)
        finally:
            if tmp_dir_ctx is not None:
                tmp_dir_ctx.cleanup()

    @application.post(
        "/api/memory/import-archive/start", response_model=MemoryArchiveImportJobStatus
    )
    async def post_memory_import_archive_start(
        payload: MemoryArchiveImportRequest,
    ) -> MemoryArchiveImportJobStatus:
        import base64
        import tempfile
        import uuid

        from ..memory.archive_import import import_personal_archive

        if not payload.content_base64 and not (payload.local_path or "").strip():
            raise HTTPException(
                status_code=400,
                detail="Fournir un fichier (content_base64) ou un chemin local (local_path).",
            )

        runtime = core_state.ensure_runtime()
        owner_names = [s.strip() for s in (payload.owner or "Tom").split(",") if s.strip()] or [
            "Tom"
        ]
        tmp_dir_ctx: tempfile.TemporaryDirectory[str] | None = None
        if payload.content_base64:
            try:
                raw_bytes = base64.b64decode(payload.content_base64, validate=True)
            except Exception as exc:
                raise HTTPException(status_code=400, detail="Contenu base64 invalide.") from exc
            if len(raw_bytes) > 50 * 1024 * 1024:
                raise HTTPException(
                    status_code=413,
                    detail="Fichier trop volumineux (> 50 Mo). Utilise le chemin local pour les grosses archives.",
                )
            safe_name = Path(payload.filename or "archive.txt").name
            if not safe_name or safe_name in (".", ".."):
                safe_name = "archive.txt"
            tmp_dir_ctx = tempfile.TemporaryDirectory(prefix="jarvis_upload_")
            target_path = Path(tmp_dir_ctx.name) / safe_name
            target_path.write_bytes(raw_bytes)
        else:
            target_path = Path(str(payload.local_path)).expanduser().resolve()
            if any(
                str(target_path).startswith(prefix) for prefix in ("/etc", "/proc", "/sys", "/dev")
            ):
                raise HTTPException(status_code=400, detail="Chemin système refusé.")
            if not target_path.exists():
                raise HTTPException(status_code=404, detail=f"Chemin introuvable : {target_path}")

        job_id = f"imp_{uuid.uuid4().hex[:12]}"
        cancel_event = asyncio.Event()
        core_state.archive_import_cancels[job_id] = cancel_event
        job_state: dict[str, Any] = {
            "job_id": job_id,
            "status": "running",
            "phase": "extraction",
            "progress_pct": 2,
            "chunks_processed": 0,
            "chunks_total": 0,
            "elapsed_seconds": 0.0,
            "eta_seconds": None,
            "messages_loaded": 0,
            "owner_messages": 0,
            "conversations": 0,
            "style_samples": 0,
            "facts_created": 0,
            "entities": 0,
            "links": 0,
            "error": None,
            "result": None,
        }
        core_state.archive_import_jobs[job_id] = job_state

        def _on_progress(update: dict[str, Any]) -> None:
            if job_state["status"] != "running":
                return
            job_state.update(update)

        async def _runner() -> None:
            try:
                stats = await import_personal_archive(
                    runtime.memory_engine,
                    None if not payload.use_llm else runtime.router,
                    target_path,
                    source=payload.source,
                    owner_names=owner_names,
                    max_chunks=payload.max_chunks,
                    use_llm=payload.use_llm,
                    dry_run=payload.dry_run,
                    backup_dir=None if payload.dry_run else core_state.backup_dir,
                    on_progress=_on_progress,
                    cancel_event=cancel_event,
                )
                res_obj = MemoryArchiveImportResult(**stats)
                job_state["result"] = res_obj
                job_state["entities"] = res_obj.entities
                job_state["links"] = res_obj.links
                job_state["facts_created"] = res_obj.facts_created
                job_state["style_samples"] = res_obj.style_samples
                if cancel_event.is_set() or stats.get("cancelled"):
                    job_state["status"] = "cancelled"
                    job_state["phase"] = "annule"
                    job_state["eta_seconds"] = 0.0
                else:
                    job_state["status"] = "completed"
                    job_state["phase"] = "termine"
                    job_state["progress_pct"] = 100
                    job_state["eta_seconds"] = 0.0
            except Exception as exc:
                job_state["status"] = "failed"
                job_state["phase"] = "erreur"
                job_state["error"] = str(exc)
            finally:
                if tmp_dir_ctx is not None:
                    tmp_dir_ctx.cleanup()

        asyncio.create_task(_runner())
        return MemoryArchiveImportJobStatus(**job_state)

    @application.get(
        "/api/memory/import-archive/status/{job_id}",
        response_model=MemoryArchiveImportJobStatus,
    )
    def get_memory_import_archive_status(job_id: str) -> MemoryArchiveImportJobStatus:
        job_state = core_state.archive_import_jobs.get(job_id)
        if not job_state:
            raise HTTPException(status_code=404, detail="Tâche d'import introuvable.")
        return MemoryArchiveImportJobStatus(**job_state)

    @application.post(
        "/api/memory/import-archive/cancel/{job_id}",
        response_model=MemoryArchiveImportJobStatus,
    )
    def post_memory_import_archive_cancel(job_id: str) -> MemoryArchiveImportJobStatus:
        job_state = core_state.archive_import_jobs.get(job_id)
        if not job_state:
            raise HTTPException(status_code=404, detail="Tâche d'import introuvable.")
        ev = core_state.archive_import_cancels.get(job_id)
        if ev is not None:
            ev.set()
        if job_state["status"] == "running":
            job_state["status"] = "cancelled"
            job_state["phase"] = "annule"
            job_state["eta_seconds"] = 0.0
        return MemoryArchiveImportJobStatus(**job_state)

    @application.get("/api/memory/entities/{entity_id}", response_model=MemoryEntityCard)
    def get_memory_entity(entity_id: str) -> MemoryEntityCard:
        runtime = core_state.ensure_runtime()
        card = runtime.memory_engine.entity_card(entity_id)
        if card is None:
            raise HTTPException(status_code=404, detail="Fiche introuvable.")
        return card

    @application.get("/api/facts", response_model=list[FactRecord])
    def get_facts(
        q: str | None = None,
        category: str | None = None,
        sensitivity: SensitivityLevel | None = None,
    ) -> list[FactRecord]:
        return core_state.db.list_facts(query=q, category=category, sensitivity=sensitivity)

    @application.get("/api/facts/review", response_model=list[FactRecord])
    def get_weekly_review() -> list[FactRecord]:
        return core_state.db.weakest_facts(limit=10)

    @application.post("/api/facts", response_model=FactRecord)
    def create_fact(payload: FactCreate) -> FactRecord:
        if core_state.runtime is not None:
            from jarvis_shared.models import Sensitivity as _Sens

            raw_sens = str(
                payload.sensitivity.value
                if hasattr(payload.sensitivity, "value")
                else payload.sensitivity
            ).lower()
            if raw_sens in ("tres_prive", "très privé", "tres prive"):
                sens = _Sens.HIGHLY_PRIVATE
            elif raw_sens in ("prive", "privé"):
                sens = _Sens.PRIVATE
            else:
                sens = _Sens.NORMAL
            fact = core_state.runtime.memory_engine.save_fact(
                subject=payload.subject,
                predicate=payload.predicate,
                obj=payload.object,
                text=payload.text,
                category=payload.category,
                confidence=payload.confidence,
                source=payload.source,
                sensitivity=sens,
            )
            return FactRecord(
                id=fact.id,
                subject=fact.subject,
                predicate=fact.predicate,
                object=fact.object,
                text=fact.text,
                category=fact.category,
                confidence=fact.confidence,
                source=fact.source,
                sensitivity=payload.sensitivity,
                created_at=fact.created_at,
                updated_at=fact.updated_at,
                last_used_at=fact.last_used_at,
                superseded_by=fact.superseded_by,
            )
        return core_state.db.create_fact(payload)

    @application.patch("/api/facts/{fact_id}", response_model=FactRecord)
    def patch_fact(fact_id: str, payload: FactUpdate) -> FactRecord:
        updated = core_state.db.update_fact(fact_id, payload)
        if not updated:
            raise HTTPException(status_code=404, detail="Fait introuvable.")
        return updated

    @application.delete("/api/facts/{fact_id}")
    def remove_fact(fact_id: str) -> dict[str, bool]:
        if core_state.runtime is not None:
            existing = core_state.runtime.memory_engine.storage.get_fact_by_id(fact_id)
            if existing is None or existing.superseded_by is not None:
                raise HTTPException(status_code=404, detail="Fait introuvable.")
            core_state.runtime.memory_engine.entities.archive_fact(fact_id, "oubli_utilisateur")
            return {"deleted": True}
        with core_state.db._connect() as conn:
            cur = conn.execute(
                "UPDATE facts SET superseded_by = 'oubli_utilisateur', archived_reason = 'oubli_utilisateur' "
                "WHERE id = ? AND superseded_by IS NULL",
                (fact_id,),
            )
            conn.commit()
            ok = cur.rowcount > 0
        if not ok:
            raise HTTPException(status_code=404, detail="Fait introuvable.")
        return {"deleted": True}

    @application.get("/api/wiki", response_model=list[WikiPage])
    def list_wiki() -> list[WikiPage]:
        return core_state.db.export_all(core_state.wiki_dir).wiki_pages

    def _resolve_wiki_path(raw_slug: str) -> tuple[str, Path]:
        clean = raw_slug.strip().strip("/")
        if clean.endswith(".md"):
            clean = clean[:-3]
        if not clean or ".." in clean.split("/"):
            raise HTTPException(status_code=400, detail="Identifiant de page invalide.")
        parts = [p for p in clean.split("/") if p]
        if not parts or any(p.startswith(".") or p == "_archive" for p in parts):
            raise HTTPException(status_code=400, detail="Identifiant de page invalide.")
        wiki_root = core_state.wiki_dir.resolve()
        target = (wiki_root / f"{'/'.join(parts)}.md").resolve()
        if not target.is_relative_to(wiki_root):
            raise HTTPException(status_code=400, detail="Identifiant de page invalide.")
        return "/".join(parts), target

    @application.get("/api/wiki/{slug:path}", response_model=WikiPage)
    def get_wiki_page(slug: str) -> WikiPage:
        norm_slug, path = _resolve_wiki_path(slug)
        if not path.exists():
            raise HTTPException(status_code=404, detail="Page wiki introuvable.")
        content = path.read_text(encoding="utf-8")
        title = path.stem
        lines = content.splitlines()
        idx = 0
        if lines and lines[0].strip() == "---":
            idx = 1
            while idx < len(lines) and lines[idx].strip() != "---":
                idx += 1
            idx += 1
        for line in lines[idx:]:
            stripped = line.strip()
            if stripped.startswith("#"):
                title = stripped.lstrip("# ").strip() or path.stem
                break
        return WikiPage(
            slug=norm_slug,
            title=title,
            content=content,
            updated_at=datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat(),
        )

    @application.put("/api/wiki/{slug:path}", response_model=WikiPage)
    def put_wiki_page(slug: str, payload: WikiUpdate) -> WikiPage:
        norm_slug, path = _resolve_wiki_path(slug)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(payload.content, encoding="utf-8")
        title = payload.title or (
            payload.content.splitlines()[0].lstrip("# ").strip() if payload.content else path.stem
        )
        return WikiPage(
            slug=norm_slug,
            title=title or path.stem,
            content=payload.content,
            updated_at=datetime.now(timezone.utc).isoformat(),
        )

    @application.get("/api/people", response_model=list[PersonRecord])
    def get_people() -> list[PersonRecord]:
        return core_state.db.list_people()

    @application.post("/api/people", response_model=PersonRecord)
    def create_person(payload: PersonCreateRequest) -> PersonRecord:
        return core_state.db.upsert_person(
            name=payload.name,
            relation=payload.relation,
            birthday=payload.birthday,
            contact_ref=payload.contact_ref,
            notes=payload.notes,
        )

    @application.delete("/api/people/{person_id}")
    def delete_person(person_id: str) -> dict[str, Any]:
        deleted = core_state.db.delete_person(person_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Personne introuvable.")
        return {"deleted": True, "id": person_id}

    @application.get("/api/memory/export", response_model=MemoryExport)
    def export_memory() -> MemoryExport:
        return core_state.db.export_all(core_state.wiki_dir)

    # === Onboarding ===

    @application.get("/api/onboarding/status", response_model=OnboardingStatus)
    def get_onboarding_status() -> OnboardingStatus:
        return core_state.onboarding.get_status()

    @application.post("/api/onboarding/{module_id}/answer", response_model=OnboardingStatus)
    def answer_onboarding(module_id: str, payload: OnboardingAnswerRequest) -> OnboardingStatus:
        try:
            return core_state.onboarding.submit_module_answers(module_id, payload.answers)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    # === Modeles & Couts ===

    @application.get("/api/models", response_model=list[RoleModelConfig])
    def get_models() -> list[RoleModelConfig]:
        return core_state.models

    @application.get("/api/models/thinking")
    def get_thinking_mode() -> dict[str, str]:
        runtime = core_state.ensure_runtime()
        agent_route = runtime.router.roles.get("agent")
        if agent_route and agent_route.thinking_mode != "auto":
            return {"mode": agent_route.thinking_mode}
        return {"mode": runtime.router.thinking_mode}

    @application.put("/api/models/thinking")
    def update_thinking_mode(payload: UpdateThinkingModeRequest) -> dict[str, str]:
        runtime = core_state.ensure_runtime()
        mode = runtime.router.set_thinking_mode(payload.mode)
        for item in core_state.models:
            if item.role == "agent":
                item.thinking_mode = mode  # type: ignore[assignment]
                core_state.db.set_setting(
                    "role_models",
                    json.dumps([m.model_dump() for m in core_state.models]),
                )
                break
        return {"mode": mode}

    @application.put("/api/models/role", response_model=RoleModelConfig)
    def update_role_model(payload: UpdateRoleModelRequest) -> RoleModelConfig:
        return core_state.update_role_model(
            payload.role,
            payload.model,
            provider=payload.provider,
            thinking_mode=payload.thinking_mode,
            fallback=payload.fallback,
        )

    @application.get("/api/models/subagents")
    def get_subagent_models() -> dict[str, Any]:
        runtime = core_state.ensure_runtime()
        assert runtime.goal_catalog is not None
        return {"models": runtime.goal_catalog.describe_catalog_for_ui(runtime.router)}

    @application.put("/api/models/subagents")
    def update_subagent_models(payload: UpdateSubagentModelsRequest) -> dict[str, Any]:
        runtime = core_state.ensure_runtime()
        assert runtime.goal_catalog is not None
        cleaned = [str(m).strip() for m in payload.models if str(m).strip()]
        if not cleaned:
            raise HTTPException(
                status_code=422,
                detail="Au moins un modèle doit rester autorisé pour les sous-agents.",
            )
        runtime.goal_catalog.apply_user_selection(cleaned)
        core_state.db.set_setting(
            "subagent_models",
            json.dumps(runtime.goal_catalog.allowed_models),
        )
        return {"models": runtime.goal_catalog.describe_catalog_for_ui(runtime.router)}

    @application.delete("/api/models/subagents")
    def reset_subagent_models() -> dict[str, Any]:
        runtime = core_state.ensure_runtime()
        assert runtime.goal_catalog is not None
        runtime.goal_catalog.reset_to_defaults()
        core_state.db.set_setting("subagent_models", "")
        return {"models": runtime.goal_catalog.describe_catalog_for_ui(runtime.router)}

    @application.get("/api/models/providers")
    def get_model_providers() -> dict[str, Any]:
        runtime = core_state.ensure_runtime()
        return {"providers": runtime.router.describe_providers()}

    @application.post("/api/models/providers/refresh")
    async def refresh_model_providers() -> dict[str, Any]:
        runtime = core_state.ensure_runtime()
        if not core_state._is_isolated_test:
            if core_state.env_file.is_file():
                load_dotenv(core_state.env_file, override=True)
            from ..llm.ollama import OllamaProvider
            from ..llm.openrouter import OpenRouterProvider

            or_key = core_state.secrets.get_secret("OPENROUTER_API_KEY")
            if or_key:
                existing_or = runtime.router.providers.get("openrouter")
                if isinstance(existing_or, OpenRouterProvider):
                    existing_or.api_key = or_key
                elif existing_or is None:
                    runtime.router.providers["openrouter"] = OpenRouterProvider(api_key=or_key)

            gem_key = core_state.secrets.get_secret("GEMINI_API_KEY")
            use_vertex = os.getenv("GOOGLE_GENAI_USE_VERTEXAI", "false").lower() in (
                "true",
                "1",
                "yes",
            )
            if use_vertex and not core_state.secrets.get_secret("GOOGLE_CLOUD_PROJECT"):
                use_vertex = False
            if gem_key or use_vertex:
                existing_gem = runtime.router.providers.get("gemini")
                if isinstance(existing_gem, GeminiProvider):
                    if gem_key:
                        existing_gem.api_key = gem_key
                elif existing_gem is None:
                    runtime.router.providers["gemini"] = GeminiProvider(api_key=gem_key or "")

            ollama_url = core_state.secrets.get_secret("OLLAMA_BASE_URL")
            if ollama_url:
                existing_ol = runtime.router.providers.get("ollama")
                if isinstance(existing_ol, OllamaProvider):
                    existing_ol.base_url = ollama_url.rstrip("/")
                elif existing_ol is None:
                    runtime.router.providers["ollama"] = OllamaProvider(base_url=ollama_url)

            from ..llm.freellm import FreeLLMProvider

            free_key = core_state.secrets.get_secret("FREELLM_API_KEY")
            if free_key:
                existing_free = runtime.router.providers.get("freellm")
                if isinstance(existing_free, FreeLLMProvider):
                    existing_free.api_key = free_key
                elif existing_free is None:
                    runtime.router.providers["freellm"] = FreeLLMProvider(api_key=free_key)

        cleared = runtime.router.reset_provider_health()
        providers_list = runtime.router.describe_providers()
        by_id = {p["id"]: p for p in providers_list}

        or_prov = runtime.router.providers.get("openrouter")
        if or_prov is not None and runtime.router._is_provider_configured(or_prov):
            fetch_credits = getattr(or_prov, "fetch_credits", None)
            if callable(fetch_credits):
                try:
                    credit_info = await asyncio.wait_for(fetch_credits(), timeout=5.0)
                    if (
                        isinstance(credit_info, dict)
                        and credit_info.get("remaining_usd") is not None
                    ):
                        rem = float(credit_info["remaining_usd"])
                        by_id["openrouter"]["credits_remaining_usd"] = rem
                        by_id["openrouter"]["detail"] = (
                            "Crédits OpenRouter à $0.00"
                            if rem <= 0.0
                            else f"Crédits restants : ${rem:.2f}"
                        )
                except Exception:
                    pass
            try:
                caps = await asyncio.wait_for(or_prov.fetch_available_models(), timeout=5.0)
                if isinstance(caps, dict) and caps:
                    runtime.router.capabilities.update(caps)
                    by_id["openrouter"]["models_count"] = sum(
                        1
                        for c in runtime.router.capabilities.values()
                        if c.provider == "openrouter"
                    )
            except Exception:
                pass

        gem_prov = runtime.router.providers.get("gemini")
        if gem_prov is not None and runtime.router._is_provider_configured(gem_prov):
            try:
                caps = await asyncio.wait_for(gem_prov.fetch_available_models(), timeout=5.0)
                if isinstance(caps, dict) and caps:
                    runtime.router.capabilities.update(caps)
                    by_id["gemini"]["models_count"] = sum(
                        1 for c in runtime.router.capabilities.values() if c.provider == "gemini"
                    )
            except Exception:
                pass

        ol_prov = runtime.router.providers.get("ollama")
        if ol_prov is not None and runtime.router._is_provider_configured(ol_prov):
            try:
                caps = await asyncio.wait_for(ol_prov.fetch_available_models(), timeout=3.0)
                if isinstance(caps, dict):
                    runtime.router.capabilities.update(caps)
                    by_id["ollama"]["models_count"] = len(caps)
                    by_id["ollama"]["detail"] = f"{len(caps)} modèle(s) détecté(s)"
            except Exception:
                by_id["ollama"]["available"] = False
                by_id["ollama"]["detail"] = "Ollama hors ligne"

        free_prov = runtime.router.providers.get("freellm")
        if (
            free_prov is not None
            and runtime.router._is_provider_configured(free_prov)
            and "freellm" in by_id
        ):
            try:
                caps = await asyncio.wait_for(free_prov.fetch_available_models(), timeout=5.0)
                if isinstance(caps, dict) and caps:
                    runtime.router.capabilities.update(caps)
                    by_id["freellm"]["models_count"] = sum(
                        1 for c in runtime.router.capabilities.values() if c.provider == "freellm"
                    )
            except Exception:
                pass

        return {
            "refreshed_at": datetime.now(timezone.utc).isoformat(),
            "cleared_exhausted": cleared,
            "providers": providers_list,
        }

    _MANUAL_API_KEY_PROVIDERS: tuple[tuple[str, str, str], ...] = (
        ("openrouter", "OpenRouter", "OPENROUTER_API_KEY"),
        ("console_cloud", "Console Cloud", "GEMINI_API_KEY"),
        ("freellm", "FreeLLM API", "FREELLM_API_KEY"),
    )
    _MANUAL_API_KEY_BY_ID: dict[str, tuple[str, str]] = {
        pid: (label, env_var) for pid, label, env_var in _MANUAL_API_KEY_PROVIDERS
    }

    def _read_manual_api_key(env_var: str) -> str:
        if core_state._is_isolated_test:
            return os.environ.get(env_var, "").strip()
        return core_state.secrets.get_secret(env_var).strip()

    def _build_api_key_item(provider_id: str, label: str, env_var: str) -> dict[str, Any]:
        raw = _read_manual_api_key(env_var)
        configured = bool(raw)
        return {
            "provider": provider_id,
            "label": label,
            "env_var": env_var,
            "configured": configured,
            "masked_key": mask_api_key(raw) if configured else None,
        }

    def _sync_router_api_key(provider_id: str, api_key: str) -> None:
        rt = core_state.runtime
        if rt is None:
            return
        if provider_id == "openrouter":
            from ..llm.openrouter import OpenRouterProvider

            existing_or = rt.router.providers.get("openrouter")
            if api_key:
                if isinstance(existing_or, OpenRouterProvider):
                    existing_or.api_key = api_key
                elif existing_or is None:
                    rt.router.providers["openrouter"] = OpenRouterProvider(api_key=api_key)
            elif isinstance(existing_or, OpenRouterProvider):
                existing_or.api_key = ""
        elif provider_id == "console_cloud":
            existing_gem = rt.router.providers.get("gemini")
            use_vertex = os.getenv("GOOGLE_GENAI_USE_VERTEXAI", "false").lower() in (
                "true",
                "1",
                "yes",
            )
            if use_vertex and not os.environ.get("GOOGLE_CLOUD_PROJECT", "").strip():
                use_vertex = False
            if api_key:
                if isinstance(existing_gem, GeminiProvider):
                    existing_gem.api_key = api_key
                    existing_gem.vertexai = use_vertex or api_key.startswith("AQ.")
                    existing_gem._client = None
                elif existing_gem is None:
                    rt.router.providers["gemini"] = GeminiProvider(api_key=api_key)
            elif isinstance(existing_gem, GeminiProvider):
                existing_gem.api_key = ""
                existing_gem.vertexai = use_vertex
                existing_gem._client = None
        elif provider_id == "freellm":
            from ..llm.freellm import FreeLLMProvider

            existing_free = rt.router.providers.get("freellm")
            if api_key:
                if isinstance(existing_free, FreeLLMProvider):
                    existing_free.api_key = api_key
                elif existing_free is None:
                    rt.router.providers["freellm"] = FreeLLMProvider(api_key=api_key)
            elif isinstance(existing_free, FreeLLMProvider):
                existing_free.api_key = ""
        rt.router.reset_provider_health()

    @application.get("/api/config/api-keys")
    def get_manual_api_keys() -> dict[str, Any]:
        return {
            "keys": [
                _build_api_key_item(pid, label, env_var)
                for pid, label, env_var in _MANUAL_API_KEY_PROVIDERS
            ]
        }

    @application.put("/api/config/api-keys/{provider}")
    def set_manual_api_key(provider: str, payload: ApiKeyUpdateRequest) -> dict[str, Any]:
        meta = _MANUAL_API_KEY_BY_ID.get(provider)
        if meta is None:
            raise HTTPException(status_code=404, detail="Fournisseur de clé API inconnu.")
        label, env_var = meta
        cleaned = (payload.api_key or "").strip()
        if not cleaned:
            raise HTTPException(status_code=400, detail="La clé API ne peut pas être vide.")
        if any(ch in cleaned for ch in ("\x00", "\n", "\r")):
            raise HTTPException(status_code=400, detail="Format de clé API invalide.")
        if len(cleaned) < 4:
            raise HTTPException(status_code=400, detail="La clé API est trop courte.")
        _persist_env(env_var, cleaned)
        _sync_router_api_key(provider, cleaned)
        return {"ok": True, "key": _build_api_key_item(provider, label, env_var)}

    @application.delete("/api/config/api-keys/{provider}")
    def delete_manual_api_key(provider: str) -> dict[str, Any]:
        meta = _MANUAL_API_KEY_BY_ID.get(provider)
        if meta is None:
            raise HTTPException(status_code=404, detail="Fournisseur de clé API inconnu.")
        label, env_var = meta
        os.environ.pop(env_var, None)
        if not core_state._is_isolated_test:
            delete_secret_env_0600(core_state.env_file, env_var)
            try:
                import keyring  # type: ignore

                keyring.delete_password(core_state.secrets.service_name, env_var)
            except Exception:
                pass
        _sync_router_api_key(provider, "")
        return {"ok": True, "key": _build_api_key_item(provider, label, env_var)}

    @application.get("/api/usage/daily", response_model=list[DailyUsageItem])
    def get_daily_usage(days: int = Query(default=14, ge=1, le=90)) -> list[DailyUsageItem]:
        return core_state.db.daily_usage(days=days)

    @application.get("/api/usage/summary")
    def get_usage_summary(
        period: str = Query(default="week"),
        start_date: str | None = Query(default=None),
        end_date: str | None = Query(default=None),
        provider: str | None = Query(default=None),
    ) -> dict[str, Any]:
        return core_state.db.usage_summary(
            period=period,
            start_date=start_date,
            end_date=end_date,
            provider_filter=provider,
        )

    @application.get("/api/usage/budget")
    def get_daily_budget() -> dict[str, float]:
        raw = core_state.db.get_setting("daily_budget_usd")
        return {"daily_budget_usd": float(raw) if raw is not None else 10.0}

    @application.put("/api/usage/budget")
    def update_daily_budget(payload: DailyBudgetUpdate) -> dict[str, float]:
        val = round(float(payload.daily_budget_usd), 4)
        core_state.db.set_setting("daily_budget_usd", str(val))
        if core_state.runtime is not None:
            core_state.runtime.router.daily_budget_usd = val
        return {"daily_budget_usd": val}

    @application.get("/api/evals/latest", response_model=EvalSuiteResult)
    def get_latest_evals() -> EvalSuiteResult:
        candidates = [core_state.data_dir / "evals" / "latest.json"]
        if not core_state._custom_data_dir:
            candidates.append(core_state.base_root / "evals" / "latest.json")
        for latest_file in candidates:
            if latest_file.exists():
                return EvalSuiteResult.model_validate_json(latest_file.read_text(encoding="utf-8"))
        raise HTTPException(
            status_code=404,
            detail="Aucune evaluation enregistrée. Lancez jarvis eval --save.",
        )

    @application.post("/api/evals/run", response_model=EvalSuiteResult)
    async def run_evals() -> EvalSuiteResult:
        from evals.harness import EvalHarness

        harness = EvalHarness()
        started = time.perf_counter()
        raw_results = await harness.run_all()
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 1)
        active_model = core_state.ensure_runtime().router.get_role_route("agent").model
        scenarios = [
            EvalScenarioResult(
                id=r.scenario_id,
                title=f"{r.category}: {r.scenario_id}",
                model=active_model,
                passed=r.passed,
                latency_ms=round(float(getattr(r, "latency_ms", 0.0)), 2)
                or round(elapsed_ms / max(len(raw_results), 1), 1),
                score=1.0 if r.passed else 0.0,
                notes=r.details or ("Reussi" if r.passed else "Echec"),
                metrics=r.metrics,
                retries=int(getattr(r, "retries", 0)),
                expected=str(getattr(r, "expected", "")),
                actual=str(getattr(r, "actual", "")),
            )
            for r in raw_results
        ]
        run_at = datetime.now(timezone.utc).isoformat()
        suite = EvalSuiteResult(
            run_at=run_at,
            total=len(scenarios),
            passed=sum(1 for s in scenarios if s.passed),
            scenarios=scenarios,
        )
        core_state.db.record_eval_run(
            run_at=run_at,
            total=suite.total,
            passed=suite.passed,
            scenarios=scenarios,
            duration_ms=elapsed_ms,
        )
        if not core_state._is_isolated_test:
            evals_dir = core_state.base_root / "evals"
            evals_dir.mkdir(parents=True, exist_ok=True)
            (evals_dir / "latest.json").write_text(
                suite.model_dump_json(indent=2),
                encoding="utf-8",
            )
        return suite

    @application.get("/api/evals/history", response_model=list[EvalRunRecord])
    def get_eval_history(limit: int = Query(default=20, ge=1, le=100)) -> list[EvalRunRecord]:
        return core_state.db.list_eval_runs(limit=limit)

    # === Audit periodique & retouches humaines ===

    class _HumanEditCreate(BaseModel):
        before_text: str = ""
        after_text: str = ""
        artifact_path: str = ""
        goal_id: str | None = None
        subtask_id: str | None = None
        role_profile: str = ""
        note: str = ""

    class _AuditProposalDecision(BaseModel):
        decision: str

    @application.post("/api/audit/human-edits", response_model=HumanEditRecord)
    def create_human_edit(payload: _HumanEditCreate) -> HumanEditRecord:
        from jarvis_core.agent.periodic_audit import capture_human_edit

        return capture_human_edit(
            core_state.db,
            before_text=payload.before_text,
            after_text=payload.after_text,
            artifact_path=payload.artifact_path,
            goal_id=payload.goal_id,
            subtask_id=payload.subtask_id,
            role_profile=payload.role_profile,
            note=payload.note,
        )

    @application.get("/api/audit/human-edits", response_model=list[HumanEditRecord])
    def list_human_edits(limit: int = Query(default=50, ge=1, le=200)) -> list[HumanEditRecord]:
        return core_state.db.list_human_edits(limit=limit)

    @application.post("/api/audit/run", response_model=list[AuditProposalRecord])
    def run_periodic_audit(
        days: int = Query(default=14, ge=1, le=365),
    ) -> list[AuditProposalRecord]:
        from jarvis_core.agent.periodic_audit import PeriodicAuditService

        service = PeriodicAuditService(db=core_state.db, data_dir=core_state.data_dir)
        return service.run_cycle(window_days=days)

    @application.get("/api/audit/proposals", response_model=list[AuditProposalRecord])
    def get_audit_proposals(
        status: str | None = Query(default=None),
        limit: int = Query(default=50, ge=1, le=200),
    ) -> list[AuditProposalRecord]:
        return core_state.db.list_audit_proposals(status=status, limit=limit)

    @application.post("/api/audit/proposals/{proposal_id}/decide")
    async def decide_audit_proposal(
        proposal_id: str, payload: _AuditProposalDecision
    ) -> dict[str, Any]:
        from jarvis_core.agent.periodic_audit import PeriodicAuditService

        if payload.decision not in ("adopt", "skip", "later"):
            raise HTTPException(
                status_code=422, detail="decision doit valoir 'adopt', 'skip' ou 'later'."
            )
        service = PeriodicAuditService(db=core_state.db, data_dir=core_state.data_dir)
        try:
            return await service.decide_proposal(
                proposal_id,
                payload.decision,  # type: ignore[arg-type]
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    # === Attention & Alertes ===

    @application.get("/api/alerts", response_model=list[AlertRecord])
    def get_alerts() -> list[AlertRecord]:
        return core_state.db.list_alerts()

    @application.post("/api/alerts/{alert_id}/ack", response_model=AlertRecord)
    def ack_alert(alert_id: str) -> AlertRecord:
        item = core_state.db.ack_alert(alert_id, too_noisy=False)
        if not item:
            raise HTTPException(status_code=404, detail="Alerte introuvable.")
        if core_state.runtime and core_state.runtime.attention:
            core_state.runtime.attention.acknowledge(alert_id)
        return item

    @application.post("/api/alerts/{alert_id}/too-noisy", response_model=AlertRecord)
    def mark_too_noisy(alert_id: str) -> AlertRecord:
        item = core_state.db.ack_alert(alert_id, too_noisy=True)
        if not item:
            raise HTTPException(status_code=404, detail="Alerte introuvable.")
        if core_state.runtime and core_state.runtime.attention:
            core_state.runtime.attention.mark_too_noisy(alert_id)
        return item

    @application.get("/api/rules", response_model=AttentionRules)
    def get_rules() -> AttentionRules:
        return core_state.rules

    @application.put("/api/rules", response_model=AttentionRules)
    def update_rules(payload: AttentionRules) -> AttentionRules:
        core_state.rules = payload
        core_state.db.set_setting("attention_rules", core_state.rules.model_dump_json())
        if core_state.runtime and core_state.runtime.attention:
            core_state.runtime.attention.apply_rules(payload)
        return core_state.rules

    # === Approbations ===

    def _broadcast_approval_resolved(approval_id: str, approved: bool, channel: str) -> None:
        payload = {
            "id": approval_id,
            "approved": approved,
            "status": "approved" if approved else "denied",
            "channel": channel,
        }
        core_state._broadcast_ws_event("approval.resolved", payload)

    @application.get("/api/approvals", response_model=list[ApprovalItem])
    def get_approvals() -> list[ApprovalItem]:
        return core_state.db.list_approvals()

    @application.post("/api/approvals/{approval_id}", response_model=ApprovalItem)
    async def decide_approval(approval_id: str, payload: ApprovalDecisionRequest) -> ApprovalItem:
        existing = next((a for a in core_state.db.list_approvals() if a.id == approval_id), None)
        runtime = core_state.ensure_runtime()
        mem_req = runtime.approvals.get_request(approval_id)
        if existing is None and mem_req is None:
            raise HTTPException(status_code=404, detail="Demande d'approbation introuvable.")

        current_status = mem_req.status if mem_req is not None else existing.status  # type: ignore[union-attr]
        if current_status != "pending":
            raise HTTPException(
                status_code=409,
                detail=f"Demande d'approbation déjà résolue ({current_status}).",
            )

        expires_raw = mem_req.expires_at if mem_req is not None else existing.expires_at  # type: ignore[union-attr]
        req_tool_name = mem_req.tool_name if mem_req is not None else existing.tool_name  # type: ignore[union-attr]
        is_auto_accept_idea = req_tool_name == "ceo_propose_venture"
        if datetime.now(timezone.utc) >= datetime.fromisoformat(expires_raw):
            if mem_req is not None:
                runtime.approvals.resolve(approval_id, is_auto_accept_idea)
            if is_auto_accept_idea:
                core_state.db.decide_approval(approval_id, True)
                _broadcast_approval_resolved(approval_id, True, "timeout_auto_accept")
                raise HTTPException(
                    status_code=410,
                    detail="Demande d'approbation expiree (idee acceptee automatiquement).",
                )
            core_state.db.decide_approval(approval_id, False)
            raise HTTPException(status_code=410, detail="Demande d'approbation expirée.")

        effective_approved = bool(payload.approved)
        if mem_req is not None:
            resolved_req = runtime.approvals.resolve(approval_id, effective_approved)
            if resolved_req.status == "expired":
                if is_auto_accept_idea:
                    core_state.db.decide_approval(approval_id, True)
                    _broadcast_approval_resolved(approval_id, True, "timeout_auto_accept")
                    raise HTTPException(
                        status_code=410,
                        detail="Demande d'approbation expiree (idee acceptee automatiquement).",
                    )
                core_state.db.decide_approval(approval_id, False)
                raise HTTPException(status_code=410, detail="Demande d'approbation expirée.")
            effective_approved = resolved_req.status == "approved"

        core_state._consumed_action_approvals[approval_id] = time.time()
        while len(core_state._consumed_action_approvals) > 1000:
            core_state._consumed_action_approvals.popitem(last=False)

        item = core_state.db.decide_approval(approval_id, effective_approved)
        if not item:
            raise HTTPException(status_code=404, detail="Demande d'approbation introuvable.")
        _broadcast_approval_resolved(approval_id, effective_approved, "web")
        return item

    # === Actions signees (SMS / Push ntfy) ===

    def _action_token_error_response() -> Response:
        html_err = (
            "<!DOCTYPE html><html><head><meta charset='utf-8'><title>Jarvis - Lien expiré</title>"
            "<meta name='viewport' content='width=device-width, initial-scale=1.0'>"
            "<style>body{font-family:-apple-system,sans-serif;background:#0f172a;color:#f8fafc;display:flex;align-items:center;justify-content:center;height:100vh;margin:0;padding:20px;text-align:center;} .card{background:#1e293b;padding:30px;border-radius:16px;max-width:400px;border:1px solid #334155;} h2{color:#f43f5e;margin-top:0;} p{color:#94a3b8;font-size:16px;}</style></head>"
            "<body><div class='card'><h2>Lien expiré ou invalide</h2><p>Ce jeton d'action est introuvable, expiré ou déjà utilisé.</p></div></body></html>"
        )
        return Response(
            content=html_err,
            status_code=400,
            media_type="text/html",
            headers={"Cache-Control": "no-store"},
        )

    def _get_action_token_secret() -> str:
        runtime = core_state.ensure_runtime()
        return runtime.action_token_secret or core_state.secrets.get_secret("ACTION_TOKEN_SECRET")

    def _is_approval_still_actionable(approval_id: str) -> bool:
        if approval_id in core_state._consumed_action_approvals:
            return False
        runtime = core_state.ensure_runtime()
        mem_req = runtime.approvals.get_request(approval_id)
        if mem_req is not None:
            if mem_req.status != "pending":
                return False
            if datetime.now(timezone.utc) >= datetime.fromisoformat(mem_req.expires_at):
                return False
        if core_state.db and hasattr(core_state.db, "list_approvals"):
            db_item = next((a for a in core_state.db.list_approvals() if a.id == approval_id), None)
            if db_item is not None:
                if db_item.status != "pending":
                    return False
                if datetime.now(timezone.utc) >= datetime.fromisoformat(db_item.expires_at):
                    return False
        return True

    @application.get("/actions/{token}", response_class=Response)
    async def confirm_action_token_page(token: str, request: Request) -> Response:
        peer = request.client.host if request.client else "unknown"
        if not core_state._action_rate_limiter.allow(f"action:{peer}"):
            raise HTTPException(
                status_code=429, detail="Trop de tentatives sur les liens d'action."
            )
        secret = _get_action_token_secret()
        if not secret or token in core_state._consumed_action_tokens:
            return _action_token_error_response()
        verified = verify_action_token(secret, token)
        if not verified:
            return _action_token_error_response()

        approval_id, action = verified
        if not _is_approval_still_actionable(approval_id):
            return _action_token_error_response()
        approved = action == "approve"
        label = "Approuver l'action" if approved else "Refuser l'action"
        btn_color = "#10b981" if approved else "#f43f5e"
        safe_token = html.escape(token, quote=True)
        html_confirm = (
            f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>Jarvis - Confirmation</title>"
            "<meta name='viewport' content='width=device-width, initial-scale=1.0'>"
            f"<style>body{{font-family:-apple-system,sans-serif;background:#0f172a;color:#f8fafc;display:flex;align-items:center;justify-content:center;height:100vh;margin:0;padding:20px;text-align:center;}} .card{{background:#1e293b;padding:30px;border-radius:16px;max-width:400px;border:1px solid #334155;}} button{{background:{btn_color};color:#fff;border:none;border-radius:10px;padding:12px 24px;font-size:16px;cursor:pointer;margin-top:16px;}}</style></head>"
            f"<body><div class='card'><h2>Confirmer la décision</h2>"
            f"<form method='post' action='/actions/{safe_token}'><button type='submit'>{label}</button></form>"
            "</div></body></html>"
        )
        return Response(
            content=html_confirm,
            status_code=200,
            media_type="text/html",
            headers={"Cache-Control": "no-store"},
        )

    @application.post("/actions/{token}", response_class=Response)
    async def handle_action_token(token: str, request: Request) -> Response:
        peer = request.client.host if request.client else "unknown"
        if not core_state._action_rate_limiter.allow(f"action:{peer}"):
            raise HTTPException(
                status_code=429, detail="Trop de tentatives sur les liens d'action."
            )
        secret = _get_action_token_secret()
        if not secret or token in core_state._consumed_action_tokens:
            return _action_token_error_response()
        verified = verify_action_token(secret, token)
        if not verified:
            return _action_token_error_response()

        approval_id, action = verified
        if not _is_approval_still_actionable(approval_id):
            return _action_token_error_response()

        core_state._consumed_action_tokens[token] = time.time()
        while len(core_state._consumed_action_tokens) > 1000:
            core_state._consumed_action_tokens.popitem(last=False)
        core_state._consumed_action_approvals[approval_id] = time.time()
        while len(core_state._consumed_action_approvals) > 1000:
            core_state._consumed_action_approvals.popitem(last=False)

        approved = action == "approve"
        if core_state.runtime and core_state.runtime.approvals:
            try:
                resolved_req = core_state.runtime.approvals.resolve(
                    request_id=approval_id,
                    approved=approved,
                    channel="action_link",
                )
                if resolved_req.status == "expired":
                    return _action_token_error_response()
                approved = resolved_req.status == "approved"
            except KeyError:
                pass

        if core_state.db and hasattr(core_state.db, "decide_approval"):
            core_state.db.decide_approval(approval_id, approved)
        _broadcast_approval_resolved(approval_id, approved, "action_link")

        title = "Action approuvée" if approved else "Action refusée"
        desc = (
            "C'est fait, Jarvis exécute l'action demandée."
            if approved
            else "L'action a été annulée et refusée."
        )
        color = "#10b981" if approved else "#f43f5e"
        html_ok = (
            f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>Jarvis - {title}</title>"
            "<meta name='viewport' content='width=device-width, initial-scale=1.0'>"
            f"<style>body{{font-family:-apple-system,sans-serif;background:#0f172a;color:#f8fafc;display:flex;align-items:center;justify-content:center;height:100vh;margin:0;padding:20px;text-align:center;}} .card{{background:#1e293b;padding:30px;border-radius:16px;max-width:400px;border:1px solid #334155;}} h2{{color:{color};margin-top:0;}} p{{color:#94a3b8;font-size:16px;}}</style></head>"
            f"<body><div class='card'><h2>{title}</h2><p>{desc}</p></div></body></html>"
        )
        return Response(
            content=html_ok,
            status_code=200,
            media_type="text/html",
            headers={"Cache-Control": "no-store"},
        )

    # === Politique & Ordres de notification ===

    @application.get("/api/notifications/policy")
    def get_notification_policy() -> dict[str, Any]:
        runtime = core_state.ensure_runtime()
        store = runtime.policy_store or PolicyStore(core_state.db)
        return store.get().model_dump()

    @application.put("/api/notifications/policy")
    def update_notification_policy(payload: dict[str, Any]) -> dict[str, Any]:
        runtime = core_state.ensure_runtime()
        store = runtime.policy_store or PolicyStore(core_state.db)
        try:
            updated = store.update(**payload)
        except (ValueError, ValidationError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return updated.model_dump()

    @application.get("/api/notifications/orders")
    def get_notification_orders(active_only: bool = True) -> list[dict[str, Any]]:
        return core_state.db.list_orders(active_only=active_only)

    @application.post("/api/notifications/orders")
    def create_notification_order(order: NotificationOrder) -> dict[str, Any]:
        core_state.db.upsert_order(order.model_dump())
        return order.model_dump()

    @application.delete("/api/notifications/orders/{order_id}")
    def delete_notification_order(order_id: str) -> dict[str, Any]:
        ok = core_state.db.revoke_order(order_id)
        if not ok:
            raise HTTPException(status_code=404, detail="Ordre introuvable.")
        return {"ok": True, "revoked": order_id}

    @application.get("/api/notifications/attempts")
    def get_notification_attempts(limit: int = 50) -> list[dict[str, Any]]:
        return core_state.db.list_attempts(limit=limit)

    @application.post("/api/webhooks/trading")
    async def receive_trading_webhook(request: Request) -> dict[str, Any]:
        peer = request.client.host if request.client else "unknown"
        if not core_state._webhook_rate_limiter.allow(f"webhook:{peer}"):
            raise HTTPException(status_code=429, detail="Trop de requêtes sur le webhook trading.")

        expected_token = os.environ.get("TRADER_WEBHOOK_TOKEN", "").strip()
        fallback_plain, fallback_hash, _ = get_configured_api_auth()
        allow_insecure = os.environ.get("JARVIS_ALLOW_INSECURE", "").strip() == "1"
        auth_header = request.headers.get("authorization", "")
        bearer_token = auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else ""

        if expected_token:
            if not bearer_token or not hmac.compare_digest(bearer_token, expected_token):
                core_state._auth_fail_limiter.allow(f"auth:{peer}")
                raise HTTPException(status_code=401, detail="Jeton webhook invalide.")
        elif fallback_plain or fallback_hash:
            if not verify_api_token(
                bearer_token, plain_token=fallback_plain, token_hash=fallback_hash
            ):
                core_state._auth_fail_limiter.allow(f"auth:{peer}")
                raise HTTPException(
                    status_code=401,
                    detail="Jeton Bearer requis (configurez TRADER_WEBHOOK_TOKEN).",
                )
        elif allow_insecure:
            if peer not in _LOOPBACK_PEERS:
                raise HTTPException(
                    status_code=403,
                    detail="TRADER_WEBHOOK_TOKEN requis hors boucle locale.",
                )
        else:
            raise HTTPException(
                status_code=503,
                detail="Webhook trading désactivé : configurez TRADER_WEBHOOK_TOKEN.",
            )

        raw_bytes = await request.body()
        if len(raw_bytes) > _MAX_WEBHOOK_BODY_BYTES:
            raise HTTPException(status_code=413, detail="Corps du webhook trop volumineux.")
        try:
            body = json.loads(raw_bytes.decode("utf-8"))
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Corps JSON invalide.") from exc
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="Un objet JSON est attendu.")

        event_name = str(body.get("event") or "cycle_trading")
        raw_payload = body.get("payload")
        payload = raw_payload if isinstance(raw_payload, dict) else body
        event_type, summary, dedup_key = format_trading_webhook_event(event_name, payload)

        rt = core_state.ensure_runtime()
        sys_event = SystemEvent(
            source="trading_bot",
            event_type=event_type,
            payload={"message": summary, **payload},
            dedup_key=dedup_key,
        )
        decision = await rt.attention.ingest_event(sys_event, current_hour=datetime.now().hour)
        return {
            "ok": True,
            "event_type": event_type,
            "message": summary,
            "dispatched": decision is not None,
        }

    @application.post("/api/webhooks/heartbeat")
    async def receive_heartbeat_webhook(request: Request) -> dict[str, Any]:
        peer = request.client.host if request.client else "unknown"
        if not core_state._webhook_rate_limiter.allow(f"webhook:{peer}"):
            raise HTTPException(
                status_code=429, detail="Trop de requêtes sur le webhook Heartbeat."
            )

        raw_bytes = await request.body()
        if len(raw_bytes) > _MAX_WEBHOOK_BODY_BYTES:
            raise HTTPException(status_code=413, detail="Corps du webhook trop volumineux.")

        webhook_secret = os.environ.get("HEARTBEAT_WEBHOOK_SECRET", "").strip()
        webhook_token = os.environ.get("HEARTBEAT_WEBHOOK_TOKEN", "").strip()
        allow_insecure = os.environ.get("JARVIS_ALLOW_INSECURE", "").strip() == "1"

        sig_header = request.headers.get("x-heartbeat-signature", "").strip()
        auth_header = request.headers.get("authorization", "")
        bearer_token = auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else ""

        if webhook_secret:
            sig_ok, reason = verify_heartbeat_signature(webhook_secret, sig_header, raw_bytes)
            if not sig_ok:
                core_state._auth_fail_limiter.allow(f"auth:{peer}")
                raise HTTPException(
                    status_code=401,
                    detail=f"Signature webhook Heartbeat invalide ({reason}).",
                )
        elif webhook_token:
            if not bearer_token or not hmac.compare_digest(bearer_token, webhook_token):
                core_state._auth_fail_limiter.allow(f"auth:{peer}")
                raise HTTPException(status_code=401, detail="Jeton webhook Heartbeat invalide.")
        elif allow_insecure:
            if peer not in _LOOPBACK_PEERS:
                raise HTTPException(
                    status_code=403,
                    detail="HEARTBEAT_WEBHOOK_SECRET requis hors boucle locale.",
                )
        else:
            raise HTTPException(
                status_code=503,
                detail="Webhook Heartbeat désactivé : configurez HEARTBEAT_WEBHOOK_SECRET.",
            )

        try:
            body = json.loads(raw_bytes.decode("utf-8"))
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Corps JSON invalide.") from exc
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="Un objet JSON est attendu.")

        event_kind = request.headers.get("x-heartbeat-event", "").strip() or str(
            body.get("event") or "down"
        )
        delivery_id = request.headers.get("x-heartbeat-delivery", "").strip() or None
        event_type, summary, dedup_key = format_heartbeat_webhook_event(
            event_kind, body, delivery_id=delivery_id
        )

        rt = core_state.ensure_runtime()
        sys_event = SystemEvent(
            source="heartbeat",
            event_type=event_type,
            payload={"message": summary, **body},
            dedup_key=dedup_key,
        )
        decision = await rt.attention.ingest_event(sys_event, current_hour=datetime.now().hour)
        return {
            "ok": True,
            "event_type": event_type,
            "message": summary,
            "dispatched": decision is not None,
        }

    # === Integrations & Capteurs ===

    def _persist_env(key: str, value: str) -> None:
        os.environ[key] = value
        if not core_state._is_isolated_test:
            write_secret_env_0600(core_state.env_file, key, value)

    async def _run_connector_sync(connector: Any) -> dict[str, Any]:
        try:
            res = await connector.sync(core_state.db)
        except Exception as exc:
            safe_detail = redact_sensitive_text(str(exc))
            raise HTTPException(
                status_code=502,
                detail=f"Échec de synchronisation {connector.name} : {safe_detail}",
            ) from exc
        if isinstance(res, dict) and res.get("error"):
            raise HTTPException(status_code=400, detail=str(res["error"]))
        return res if isinstance(res, dict) else {"ok": True}

    @application.get("/api/integrations", response_model=list[IntegrationInfo])
    def get_integrations() -> list[IntegrationInfo]:
        return core_state.integrations.list_info()

    @application.post("/api/integrations/{integration_id}/toggle", response_model=IntegrationInfo)
    async def toggle_integration(integration_id: str) -> IntegrationInfo:
        connector = core_state.integrations.get(integration_id)
        if not connector:
            raise HTTPException(status_code=404, detail="Intégration introuvable.")
        will_enable = not connector.enabled
        if will_enable and not core_state._is_isolated_test and not connector.connected:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Identifiants manquants pour {connector.name}. "
                    "Configurez d'abord le jeton ou l'URL."
                ),
            )
        updated = core_state.integrations.toggle(integration_id, enabled=will_enable)
        if not updated:
            raise HTTPException(status_code=404, detail="Intégration introuvable.")
        if will_enable and not core_state._is_isolated_test:
            try:
                await _run_connector_sync(connector)
            except HTTPException:
                connector.toggle(False)
                core_state.save_integrations_state()
                raise
        core_state.save_integrations_state()
        return connector.info()

    @application.post("/api/integrations/{integration_id}/sync", response_model=IntegrationInfo)
    async def sync_integration(integration_id: str) -> IntegrationInfo:
        connector = core_state.integrations.get(integration_id)
        if not connector:
            raise HTTPException(status_code=404, detail="Intégration introuvable.")
        if not core_state._is_isolated_test and not connector.connected:
            raise HTTPException(
                status_code=400,
                detail=f"{connector.name} n'est pas configuré.",
            )
        was_enabled = connector.enabled
        if not was_enabled:
            connector.toggle(True)
        try:
            if not core_state._is_isolated_test:
                await _run_connector_sync(connector)
            else:
                connector.mark_synced()
        except HTTPException:
            if not was_enabled:
                connector.toggle(False)
            core_state.save_integrations_state()
            raise
        core_state.save_integrations_state()
        return connector.info()

    def _apply_provider_tokens(
        env_prefix: str,
        connector_ids: tuple[str, ...],
        connector_cls: type,
        token: str,
        *,
        refresh_token: str = "",
        enable_all: bool = False,
        primary: Any | None = None,
    ) -> None:
        _persist_env(f"{env_prefix}_ACCESS_TOKEN", token)
        if refresh_token:
            _persist_env(f"{env_prefix}_REFRESH_TOKEN", refresh_token)
        for cid in connector_ids:
            peer = core_state.integrations.get(cid)
            if peer is None or not isinstance(peer, connector_cls):
                continue
            if enable_all or peer is primary or not peer.access_token:
                peer.access_token = token
                peer.connected = True
            if enable_all:
                peer.toggle(True)
        if enable_all:
            core_state.save_integrations_state()

    def _apply_google_token(
        token: str,
        *,
        refresh_token: str = "",
        enable_all: bool = False,
        primary: Any | None = None,
    ) -> None:
        _apply_provider_tokens(
            "GOOGLE_OAUTH",
            ("google_calendar", "gmail", "google_contacts"),
            GoogleOAuthIntegration,
            token,
            refresh_token=refresh_token,
            enable_all=enable_all,
            primary=primary,
        )

    def _apply_microsoft_token(
        token: str,
        *,
        refresh_token: str = "",
        enable_all: bool = False,
        primary: Any | None = None,
    ) -> None:
        _apply_provider_tokens(
            "MICROSOFT_OAUTH",
            ("outlook_calendar", "outlook_mail"),
            MicrosoftOAuthIntegration,
            token,
            refresh_token=refresh_token,
            enable_all=enable_all,
            primary=primary,
        )

    def _cleanup_expired_oauth_states() -> None:
        cutoff = time.time() - 900.0
        expired = [
            key
            for key, entry in core_state.oauth_states.items()
            if float(entry.get("created_at", 0.0)) < cutoff
        ]
        for key in expired:
            core_state.oauth_states.pop(key, None)
        while len(core_state.oauth_states) > _MAX_OAUTH_STATES:
            oldest_key = min(
                core_state.oauth_states.keys(),
                key=lambda k: float(core_state.oauth_states[k].get("created_at", 0.0)),
            )
            core_state.oauth_states.pop(oldest_key, None)

    def _build_oauth_redirect_uri(request: Request, provider: str) -> str:
        req_host = (request.base_url.hostname or "").strip().lower().strip(".")
        req_scheme = (request.base_url.scheme or "http").lower()
        if req_scheme in {"http", "https"} and req_host in _TRUSTED_REDIRECT_HOSTS:
            return f"{str(request.base_url).rstrip('/')}/api/oauth/{provider}/callback"
        return default_oauth_redirect_uri(provider)

    @application.post(
        "/api/integrations/{integration_id}/configure", response_model=IntegrationInfo
    )
    async def configure_integration(
        integration_id: str,
        payload: IntegrationConfigureRequest,
    ) -> IntegrationInfo:
        connector = core_state.integrations.get(integration_id)
        if not connector:
            raise HTTPException(status_code=404, detail="Intégration introuvable.")
        token = payload.token.strip()
        url = payload.url.strip()
        csv_text = payload.csv_text.strip()
        client_id = payload.client_id.strip()
        client_secret = payload.client_secret.strip()

        if isinstance(connector, GoogleOAuthIntegration):
            if client_id:
                _persist_env("GOOGLE_CLIENT_ID", client_id)
            if client_secret:
                _persist_env("GOOGLE_CLIENT_SECRET", client_secret)
            if not token:
                if client_id or client_secret:
                    return connector.info()
                raise HTTPException(status_code=400, detail="Jeton OAuth requis.")
            _apply_google_token(token, primary=connector)
        elif isinstance(connector, MicrosoftOAuthIntegration):
            if client_id:
                _persist_env("MICROSOFT_CLIENT_ID", client_id)
            if client_secret:
                _persist_env("MICROSOFT_CLIENT_SECRET", client_secret)
            if not token:
                if client_id or client_secret:
                    return connector.info()
                raise HTTPException(status_code=400, detail="Jeton OAuth requis.")
            _apply_microsoft_token(token, primary=connector)
        elif isinstance(connector, AppleCalendarIntegration):
            if not url:
                raise HTTPException(
                    status_code=400, detail="URL .ics / webcal:// Apple Calendar requise."
                )
            connector.ics_url = url
            connector.connected = True
            _persist_env("APPLE_CALENDAR_ICS_URL", url)
        elif isinstance(connector, HomeAssistantIntegration):
            if url:
                connector.base_url = url.rstrip("/")
                _persist_env("HOME_ASSISTANT_URL", connector.base_url)
            if token:
                connector.token = token
                _persist_env("HOME_ASSISTANT_TOKEN", token)
            connector.connected = bool(connector.base_url and connector.token)
            if not connector.connected:
                raise HTTPException(status_code=400, detail="URL et jeton Home Assistant requis.")
        elif isinstance(connector, GitHubProbesIntegration):
            raw_urls = url or token
            probe_urls = [u.strip() for u in raw_urls.split(",") if u.strip()]
            connector.probe_urls = probe_urls
            connector.connected = bool(probe_urls)
            _persist_env("GITHUB_PROBE_URLS", ",".join(probe_urls))
        elif isinstance(connector, NotionIntegration):
            if not token:
                raise HTTPException(status_code=400, detail="Clé NOTION_API_KEY requise.")
            connector.api_key = token
            connector.connected = True
            _persist_env("NOTION_API_KEY", token)
        elif isinstance(connector, WeatherTransportIntegration):
            if token:
                connector.navitia_token = token
                _persist_env("NAVITIA_API_KEY", token)
            connector.connected = True
        elif isinstance(connector, SpotifyIntegration):
            if client_id:
                _persist_env("SPOTIFY_CLIENT_ID", client_id)
            if client_secret:
                _persist_env("SPOTIFY_CLIENT_SECRET", client_secret)
            if token:
                connector.access_token = token
                connector.connected = True
                _persist_env("SPOTIFY_ACCESS_TOKEN", token)
            elif client_id or client_secret:
                connector.connected = bool(
                    connector.access_token or os.environ.get("SPOTIFY_CLIENT_ID", "").strip()
                )
                return connector.info()
            else:
                raise HTTPException(status_code=400, detail="Identifiant ou jeton Spotify requis.")
        elif isinstance(connector, LibreFmIntegration):
            raw_user = (client_id or url or "").strip()
            if raw_user.startswith(("http://", "https://")):
                raw_user = raw_user.rstrip("/").split("/")[-1]
            raw_user = raw_user.lstrip("@").strip()
            if not raw_user:
                raise HTTPException(
                    status_code=400,
                    detail="Nom d'utilisateur Libre.fm (LIBREFM_USERNAME) requis.",
                )
            connector.username = raw_user
            _persist_env("LIBREFM_USERNAME", raw_user)
            connector.connected = True
        elif isinstance(connector, TikTokIntegration):
            if client_id:
                _persist_env("TIKTOK_CLIENT_KEY", client_id)
            if client_secret:
                _persist_env("TIKTOK_CLIENT_SECRET", client_secret)
            if url:
                if not url.startswith(("http://", "https://")):
                    raise HTTPException(
                        status_code=400,
                        detail="Redirect URI TikTok invalide (http:// ou https:// attendu).",
                    )
                _persist_env("TIKTOK_REDIRECT_URI", url)
            if token:
                connector.access_token = token
                connector.connected = True
                _persist_env("TIKTOK_ACCESS_TOKEN", token)
            elif client_id or client_secret or url:
                return connector.info()
            else:
                raise HTTPException(
                    status_code=400, detail="Client Key/Secret ou jeton TikTok requis."
                )
        elif isinstance(connector, HealthIntegration):
            if url:
                _persist_env("HOME_ASSISTANT_URL", url.rstrip("/"))
            if token:
                _persist_env("HEALTH_WEBHOOK_SECRET", token)
            connector.connected = bool(url or token)
            if not connector.connected:
                raise HTTPException(status_code=400, detail="URL Home Assistant ou secret requis.")
        elif isinstance(connector, FinanceIntegration):
            if not csv_text:
                raise HTTPException(status_code=400, detail="Contenu CSV requis.")
            imported = connector.import_csv_text(csv_text, core_state.db)
            if imported == 0:
                raise HTTPException(
                    status_code=400,
                    detail="Aucune ligne CSV valide importee (colonnes label,amount,date).",
                )
            connector.connected = True

        connector.toggle(True)
        if not core_state._is_isolated_test:
            try:
                await _run_connector_sync(connector)
            except HTTPException:
                connector.toggle(False)
                core_state.save_integrations_state()
                raise
        core_state.save_integrations_state()
        return connector.info()

    @application.get("/api/integrations/{integration_id}/oauth/url")
    def get_integration_oauth_url(
        integration_id: str, request: Request, return_to: str = ""
    ) -> dict[str, Any]:
        connector = core_state.integrations.get(integration_id)
        if not connector:
            raise HTTPException(status_code=404, detail="Intégration introuvable.")
        _cleanup_expired_oauth_states()

        oauth_configs: list[tuple[type, str, str, Any]] = [
            (
                GoogleOAuthIntegration,
                "google",
                "GOOGLE_CLIENT_ID",
                build_google_oauth_authorize_url,
            ),
            (
                MicrosoftOAuthIntegration,
                "microsoft",
                "MICROSOFT_CLIENT_ID",
                build_microsoft_oauth_authorize_url,
            ),
            (
                SpotifyIntegration,
                "spotify",
                "SPOTIFY_CLIENT_ID",
                build_spotify_oauth_authorize_url,
            ),
        ]
        if isinstance(connector, TikTokIntegration):
            client_key = os.environ.get("TIKTOK_CLIENT_KEY", "").strip()
            if client_key:
                state_tok = secrets.token_urlsafe(24)
                code_verifier = secrets.token_urlsafe(48)
                code_challenge = (
                    base64.urlsafe_b64encode(hashlib.sha256(code_verifier.encode("ascii")).digest())
                    .rstrip(b"=")
                    .decode("ascii")
                )
                redirect_uri = os.environ.get("TIKTOK_REDIRECT_URI", "").strip()
                if not redirect_uri.startswith(("http://", "https://")):
                    redirect_uri = _build_oauth_redirect_uri(request, "tiktok")
                core_state.oauth_states[state_tok] = {
                    "provider": "tiktok",
                    "integration_id": integration_id,
                    "redirect_uri": redirect_uri,
                    "code_verifier": code_verifier,
                    "return_to": return_to if return_to in _OAUTH_RETURN_PATHS else "/config",
                    "created_at": time.time(),
                }
                _cleanup_expired_oauth_states()
                return {
                    "url": build_tiktok_oauth_authorize_url(
                        client_key,
                        redirect_uri,
                        state=state_tok,
                        code_challenge=code_challenge,
                    ),
                    "mode": "redirect",
                    "redirect_uri": redirect_uri,
                }
            ext_url = connector.get_authorize_url() or ""
            return {"url": ext_url, "mode": "external" if ext_url else "unconfigured"}
        for cls, provider, client_id_env, url_builder in oauth_configs:
            if isinstance(connector, cls):
                client_id = os.environ.get(client_id_env, "").strip()
                if client_id:
                    state_tok = secrets.token_urlsafe(24)
                    redirect_uri = _build_oauth_redirect_uri(request, provider)
                    core_state.oauth_states[state_tok] = {
                        "provider": provider,
                        "integration_id": integration_id,
                        "redirect_uri": redirect_uri,
                        "created_at": time.time(),
                    }
                    _cleanup_expired_oauth_states()
                    return {
                        "url": url_builder(client_id, redirect_uri, state=state_tok),
                        "mode": "redirect",
                        "redirect_uri": redirect_uri,
                    }
                ext_url = connector.get_authorize_url() or ""
                return {"url": ext_url, "mode": "external" if ext_url else "unconfigured"}

        auth_url = connector.get_authorize_url()
        if not auth_url:
            raise HTTPException(
                status_code=400, detail=f"{connector.name} n'utilise pas de lien OAuth."
            )
        return {"url": auth_url, "mode": "external"}

    @application.get("/api/oauth/{provider}/callback")
    async def oauth_callback(
        provider: str,
        request: Request,
        state: str = "",
        code: str = "",
        error: str = "",
    ) -> RedirectResponse:
        peer = request.client.host if request.client else "unknown"
        if not core_state._oauth_rate_limiter.allow(f"oauth:{peer}"):
            raise HTTPException(status_code=429, detail="Trop de tentatives OAuth.")

        oauth_endpoints = {
            "google": (
                "https://oauth2.googleapis.com/token",
                "GOOGLE_CLIENT_ID",
                "GOOGLE_CLIENT_SECRET",
            ),
            "microsoft": (
                "https://login.microsoftonline.com/common/oauth2/v2.0/token",
                "MICROSOFT_CLIENT_ID",
                "MICROSOFT_CLIENT_SECRET",
            ),
            "spotify": (
                "https://accounts.spotify.com/api/token",
                "SPOTIFY_CLIENT_ID",
                "SPOTIFY_CLIENT_SECRET",
            ),
            "tiktok": (
                "https://open.tiktokapis.com/v2/oauth/token/",
                "TIKTOK_CLIENT_KEY",
                "TIKTOK_CLIENT_SECRET",
            ),
        }
        if provider not in oauth_endpoints:
            raise HTTPException(status_code=404, detail="Fournisseur OAuth inconnu.")

        _cleanup_expired_oauth_states()
        state_entry = core_state.oauth_states.pop(state, None) if state else None
        if not state_entry or state_entry.get("provider") != provider:
            raise HTTPException(status_code=400, detail="Paramètre state OAuth invalide ou expiré.")
        if error:
            clean_err = re.sub(r"[^a-zA-Z0-9_.-]", "_", error)[:64]
            return RedirectResponse(
                f"/config?oauth=error&reason={quote(clean_err, safe='')}",
                status_code=302,
                headers={"Cache-Control": "no-store"},
            )
        clean_code = code.strip()
        if not clean_code or len(clean_code) > 2048:
            raise HTTPException(status_code=400, detail="Code d'autorisation OAuth manquant.")

        code_digest = hashlib.sha256(f"{provider}:{clean_code}".encode("utf-8")).hexdigest()
        if code_digest in core_state._consumed_oauth_codes:
            raise HTTPException(status_code=400, detail="Code d'autorisation OAuth déjà utilisé.")
        core_state._consumed_oauth_codes[code_digest] = time.time()
        while len(core_state._consumed_oauth_codes) > 512:
            core_state._consumed_oauth_codes.popitem(last=False)

        token_url, id_env, secret_env = oauth_endpoints[provider]
        client_id = os.environ.get(id_env, "").strip()
        client_secret = os.environ.get(secret_env, "").strip()
        if not client_id or not client_secret:
            raise HTTPException(
                status_code=400,
                detail="Identifiants OAuth client non configurés pour ce fournisseur.",
            )

        if provider == "tiktok":
            form_data = {
                "code": clean_code,
                "client_key": client_id,
                "client_secret": client_secret,
                "redirect_uri": str(state_entry["redirect_uri"]),
                "grant_type": "authorization_code",
            }
            if state_entry.get("code_verifier"):
                form_data["code_verifier"] = str(state_entry["code_verifier"])
            token_headers: dict[str, str] | None = {
                "Content-Type": "application/x-www-form-urlencoded",
                "Cache-Control": "no-cache",
            }
        else:
            form_data = {
                "code": clean_code,
                "client_id": client_id,
                "client_secret": client_secret,
                "redirect_uri": str(state_entry["redirect_uri"]),
                "grant_type": "authorization_code",
            }
            token_headers = None
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(token_url, data=form_data, headers=token_headers)
        except Exception as exc:
            logger.warning(
                "Erreur reseau echange OAuth %s: %s", provider, redact_sensitive_text(str(exc))
            )
            raise HTTPException(
                status_code=502,
                detail=f"Échec de connexion au fournisseur OAuth {provider}.",
            ) from None
        if resp.status_code >= 400:
            logger.warning("Rejet echange OAuth %s (HTTP %s)", provider, resp.status_code)
            raise HTTPException(
                status_code=502,
                detail=f"Échec échange OAuth {provider} ({resp.status_code}).",
            )

        try:
            token_data = resp.json()
        except Exception:
            raise HTTPException(
                status_code=502, detail=f"Réponse OAuth {provider} invalide."
            ) from None
        if not isinstance(token_data, dict):
            raise HTTPException(status_code=502, detail=f"Réponse OAuth {provider} invalide.")
        access_token = str(token_data.get("access_token", "")).strip()
        refresh_token = str(token_data.get("refresh_token", "")).strip()
        if not access_token:
            raise HTTPException(
                status_code=502, detail=f"Réponse OAuth {provider} sans access_token."
            )

        if provider == "google":
            _apply_google_token(access_token, refresh_token=refresh_token, enable_all=True)
        elif provider == "microsoft":
            _apply_microsoft_token(access_token, refresh_token=refresh_token, enable_all=True)
        elif provider == "spotify":
            _persist_env("SPOTIFY_ACCESS_TOKEN", access_token)
            if refresh_token:
                _persist_env("SPOTIFY_REFRESH_TOKEN", refresh_token)
            spot = core_state.integrations.get("spotify")
            if isinstance(spot, SpotifyIntegration):
                spot.access_token = access_token
                spot.connected = True
                spot.toggle(True)
                core_state.save_integrations_state()
        elif provider == "tiktok":
            _persist_env("TIKTOK_ACCESS_TOKEN", access_token)
            if refresh_token:
                _persist_env("TIKTOK_REFRESH_TOKEN", refresh_token)
            tt = core_state.integrations.get("tiktok")
            if isinstance(tt, TikTokIntegration):
                tt.access_token = access_token
                tt.connected = True
                tt.toggle(True)
                core_state.save_integrations_state()

        return_path = str(state_entry.get("return_to") or "/config")
        if return_path not in _OAUTH_RETURN_PATHS:
            return_path = "/config"
        return RedirectResponse(
            f"{return_path}?oauth=success&provider={provider}",
            status_code=302,
            headers={"Cache-Control": "no-store"},
        )

    @application.get("/api/sensors/blacklist", response_model=BlacklistConfig)
    def get_sensors_blacklist() -> BlacklistConfig:
        return core_state.blacklist

    @application.post("/api/sensors/{sensor_name}/toggle", response_model=BlacklistConfig)
    async def toggle_sensor_endpoint(
        sensor_name: SensorName,
        payload: SensorToggleRequest,
    ) -> BlacklistConfig:
        try:
            return await asyncio.to_thread(
                core_state.set_sensor_paused, sensor_name, payload.paused
            )
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @application.get("/api/sensors/camera/frame")
    async def get_camera_frame() -> Response:
        frame = await asyncio.to_thread(core_state.camera.get_jpeg)
        if not frame:
            raise HTTPException(
                status_code=503, detail="Caméra inactive ou aucune image disponible."
            )
        return Response(
            content=frame, media_type="image/jpeg", headers={"Cache-Control": "no-store"}
        )

    @application.get("/api/sensors/camera/stream")
    async def get_camera_stream() -> StreamingResponse:
        if not core_state.camera.is_active:
            raise HTTPException(
                status_code=503, detail="Caméra inactive ou aucune image disponible."
            )

        async def _mjpeg_generator() -> AsyncIterator[bytes]:
            last_seq = -1
            while core_state.camera.is_active:
                frame, seq = await asyncio.to_thread(
                    core_state.camera.wait_next_frame, last_seq, 0.5
                )
                if frame and seq != last_seq:
                    last_seq = seq
                    yield (
                        b"--frame\r\n"
                        b"Content-Type: image/jpeg\r\n"
                        b"Content-Length: "
                        + str(len(frame)).encode("ascii")
                        + b"\r\n\r\n"
                        + frame
                        + b"\r\n"
                    )

        headers = {"Cache-Control": "no-store"}
        if core_state.camera.fps > 0:
            headers["X-Camera-Fps"] = str(round(core_state.camera.fps))
        return StreamingResponse(
            _mjpeg_generator(),
            media_type="multipart/x-mixed-replace; boundary=frame",
            headers=headers,
        )

    @application.put("/api/sensors/blacklist", response_model=BlacklistConfig)
    async def update_sensors_blacklist(payload: BlacklistConfig) -> BlacklistConfig:
        for item in payload.sensors:
            if item.sensor == "camera":
                try:
                    await asyncio.to_thread(core_state.set_sensor_paused, "camera", item.paused)
                except RuntimeError as exc:
                    raise HTTPException(status_code=503, detail=str(exc)) from exc
        core_state.blacklist = payload
        core_state.db.set_setting("blacklist", core_state.blacklist.model_dump_json())
        return core_state.blacklist

    # === Systeme ===

    @application.get("/api/system/autostart", response_model=SystemAutostartConfig)
    def get_system_autostart() -> SystemAutostartConfig:
        return get_autostart_status()

    @application.put("/api/system/autostart", response_model=SystemAutostartConfig)
    def update_system_autostart(payload: SystemAutostartUpdate) -> SystemAutostartConfig:
        status = set_autostart_enabled(payload.enabled)
        core_state.db.set_setting("autostart_enabled", "1" if status.enabled else "0")
        return status

    # === Autonomie, Taches de fond & MCP ===

    @application.get("/api/autonomy/policy", response_model=AutonomyPolicyConfig)
    def get_autonomy_policy() -> AutonomyPolicyConfig:
        runtime = core_state.ensure_runtime()
        assert runtime.autonomy_policy is not None
        return runtime.autonomy_policy.to_config()

    @application.put("/api/autonomy/policy", response_model=AutonomyPolicyConfig)
    def update_autonomy_policy(payload: AutonomyPolicyUpdate) -> AutonomyPolicyConfig:
        runtime = core_state.ensure_runtime()
        assert runtime.autonomy_policy is not None
        updated = runtime.autonomy_policy.update(payload)
        runtime.autonomy_policy.save_to_db(core_state.db)
        return updated

    @application.post("/api/autonomy/emergency-stop")
    async def trigger_emergency_stop() -> dict[str, Any]:
        runtime = core_state.ensure_runtime()
        assert runtime.task_manager is not None
        if runtime.autonomy_policy is not None:
            runtime.autonomy_policy.activate_emergency_stop(core_state.db)
        cancelled = runtime.task_manager.emergency_stop_all()
        if runtime.goal_manager is not None:
            cancelled.extend(runtime.goal_manager.emergency_stop_all())
        if runtime.agent is not None and hasattr(runtime.agent, "cancel_background_subagents"):
            cancelled.extend(runtime.agent.cancel_background_subagents())
        if runtime.venture_manager is not None:
            runtime.venture_manager.emergency_stop()
        if runtime.tiktok_studio is not None:
            await runtime.tiktok_studio.emergency_stop()
        return {"ok": True, "emergency_stop": True, "cancelled_tasks": cancelled}

    def _goal_to_autonomous_task_record(goal: GoalRecord) -> AutonomousTaskRecord:
        if goal.status == "completed":
            mapped_status: AutonomousTaskStatus = "completed"
        elif goal.status == "cancelled":
            mapped_status = "cancelled"
        elif goal.status == "planning":
            mapped_status = "queued"
        elif goal.status in ("running", "verifying"):
            mapped_status = "running"
        else:
            mapped_status = "failed"
        return AutonomousTaskRecord(
            id=goal.id,
            goal=goal.goal,
            status=mapped_status,
            iterations=sum(len(s.runs) for s in goal.subtasks),
            max_iterations=0,
            tokens_used=goal.tokens_used,
            cost_usd=goal.cost_usd,
            current_step=goal.current_phase,
            result_summary=goal.final_summary,
            error=goal.pause_reason,
            notify_on_finish=goal.notify_on_finish,
            created_at=goal.created_at,
            started_at=goal.created_at,
            finished_at=goal.finished_at,
        )

    @application.get("/api/autonomy/tasks", response_model=list[AutonomousTaskRecord])
    def list_autonomous_tasks_endpoint(
        limit: int = Query(default=30, ge=1, le=100),
    ) -> list[AutonomousTaskRecord]:
        runtime = core_state.ensure_runtime()
        projected: list[AutonomousTaskRecord] = []
        if runtime.goal_manager is not None:
            projected.extend(
                _goal_to_autonomous_task_record(g)
                for g in runtime.goal_manager.list_goals(limit=limit)
            )
        if runtime.task_manager is not None:
            projected.extend(runtime.task_manager.list_tasks(limit=limit))
        projected.sort(key=lambda r: r.created_at or "", reverse=True)
        return projected[:limit]

    @application.post("/api/autonomy/tasks", response_model=AutonomousTaskRecord)
    async def create_autonomous_task_endpoint(
        payload: AutonomousTaskCreate,
    ) -> AutonomousTaskRecord:
        runtime = core_state.ensure_runtime()
        assert runtime.goal_manager is not None
        try:
            rec = runtime.goal_manager.start_goal(
                payload.goal,
                max_cost_usd=float(payload.max_cost_usd or 0.0),
                notify_on_finish=payload.notify_on_finish,
            )
            return _goal_to_autonomous_task_record(rec)
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @application.post("/api/autonomy/tasks/{task_id}/cancel", response_model=AutonomousTaskRecord)
    def cancel_autonomous_task_endpoint(task_id: str) -> AutonomousTaskRecord:
        runtime = core_state.ensure_runtime()
        if runtime.goal_manager is not None:
            cancelled_goal = runtime.goal_manager.cancel_goal(task_id)
            if cancelled_goal is not None:
                return _goal_to_autonomous_task_record(cancelled_goal)
        if runtime.task_manager is not None:
            rec = runtime.task_manager.cancel_task(task_id)
            if rec is not None:
                return rec
        raise HTTPException(status_code=404, detail="Tâche autonome introuvable.")

    @application.get("/api/autonomy/audit", response_model=list[AutonomyAuditEntry])
    def get_autonomy_audit(
        limit: int = Query(default=100, ge=1, le=500),
    ) -> list[AutonomyAuditEntry]:
        return core_state.db.list_autonomy_audit(limit=limit)

    @application.get("/api/goals/models")
    def list_goal_models() -> list[dict[str, Any]]:
        runtime = core_state.ensure_runtime()
        assert runtime.goal_catalog is not None
        return [
            {
                "id": p.model_id,
                "provider": p.provider,
                "label": p.model_id.split("/")[-1],
                "tier": p.tier,
                "strengths": p.strengths,
                "in_cost_per_m": p.input_cost_per_1m,
                "out_cost_per_m": p.output_cost_per_1m,
                "supports_vision": p.supports_vision,
                "best_for": list(p.best_for),
            }
            for p in runtime.goal_catalog.available_profiles(runtime.router)
        ]

    @application.get("/api/goals", response_model=list[GoalRecord])
    def list_goals_endpoint(limit: int = Query(default=30, ge=1, le=100)) -> list[GoalRecord]:
        runtime = core_state.ensure_runtime()
        assert runtime.goal_manager is not None
        return runtime.goal_manager.list_goals(limit=limit)

    @application.post("/api/goals", response_model=GoalRecord)
    async def create_goal_endpoint(payload: GoalCreate) -> GoalRecord:
        runtime = core_state.ensure_runtime()
        assert runtime.goal_manager is not None
        try:
            return runtime.goal_manager.start_goal(
                goal_text=payload.goal,
                max_cost_usd=payload.max_cost_usd,
                orchestrator_model=payload.orchestrator_model,
                allowed_models=payload.allowed_models,
                notify_on_finish=payload.notify_on_finish,
                autonomy_scope=payload.autonomy_scope,
                revenue_oracle=payload.revenue_oracle,
                mission_config=payload.mission_config,
            )
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @application.post("/api/missions/earn", response_model=GoalRecord)
    async def create_earn_mission_endpoint(payload: EarnMissionCreate) -> GoalRecord:
        runtime = core_state.ensure_runtime()
        assert runtime.goal_manager is not None
        if (
            payload.allow_shell
            and runtime.sandbox_manager is not None
            and not core_state._is_isolated_test
            and os.environ.get("JARVIS_SANDBOXED", "").strip() != "1"
            and not runtime.sandbox_manager.sandbox_ready
        ):
            set_active_sandbox_manager(runtime.sandbox_manager)
            await runtime.sandbox_manager.ensure_started(background_build=False)
        sandbox_ok = bool(
            runtime.sandbox_manager is not None and runtime.sandbox_manager.sandbox_ready
        )
        try:
            goal_req = await build_earn_mission(
                revenue_oracle=runtime.revenue_oracle,
                max_spend_eur=payload.max_spend_eur,
                stop_loss_usd=payload.stop_loss_usd,
                max_wall_days=payload.max_wall_days,
                target_eur=payload.target_eur,
                tools=payload.tools,
                allow_shell=payload.allow_shell,
                unblock_domains=payload.unblock_domains,
                self_emails=payload.self_emails,
                self_card_fingerprints=payload.self_card_fingerprints,
                require_payout=payload.require_payout,
                extra_instructions=payload.extra_instructions,
                orchestrator_model=payload.orchestrator_model,
                notify_on_finish=payload.notify_on_finish,
                sandbox_ready=sandbox_ok,
            )
            return runtime.goal_manager.start_goal(
                goal_text=goal_req.goal,
                max_cost_usd=goal_req.max_cost_usd,
                orchestrator_model=goal_req.orchestrator_model,
                allowed_models=goal_req.allowed_models,
                notify_on_finish=goal_req.notify_on_finish,
                autonomy_scope=goal_req.autonomy_scope,
                revenue_oracle=goal_req.revenue_oracle,
                mission_config=goal_req.mission_config,
            )
        except (EarnPreflightError, PermissionError, RuntimeError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @application.get("/api/goals/{goal_id}", response_model=GoalRecord)
    def get_goal_endpoint(goal_id: str) -> GoalRecord:
        runtime = core_state.ensure_runtime()
        assert runtime.goal_manager is not None
        rec = runtime.goal_manager.get_goal(goal_id)
        if not rec:
            raise HTTPException(status_code=404, detail="Objectif introuvable")
        return rec

    @application.post("/api/goals/{goal_id}/steer", response_model=GoalRecord)
    async def steer_goal_endpoint(goal_id: str, payload: GoalSteerRequest) -> GoalRecord:
        runtime = core_state.ensure_runtime()
        assert runtime.goal_manager is not None
        rec = runtime.goal_manager.steer_goal(
            goal_id,
            payload.message,
            resume=payload.resume,
            extra_budget_usd=payload.extra_budget_usd,
        )
        if not rec:
            raise HTTPException(status_code=404, detail="Objectif introuvable")
        return rec

    @application.post("/api/goals/{goal_id}/pause", response_model=GoalRecord)
    async def pause_goal_endpoint(goal_id: str) -> GoalRecord:
        runtime = core_state.ensure_runtime()
        assert runtime.goal_manager is not None
        rec = runtime.goal_manager.pause_goal(goal_id)
        if not rec:
            raise HTTPException(status_code=404, detail="Objectif introuvable")
        return rec

    @application.post("/api/goals/{goal_id}/resume", response_model=GoalRecord)
    async def resume_goal_endpoint(goal_id: str) -> GoalRecord:
        runtime = core_state.ensure_runtime()
        assert runtime.goal_manager is not None
        rec = runtime.goal_manager.resume_goal(goal_id)
        if not rec:
            raise HTTPException(status_code=404, detail="Objectif introuvable")
        return rec

    @application.post("/api/goals/{goal_id}/cancel", response_model=GoalRecord)
    async def cancel_goal_endpoint(goal_id: str) -> GoalRecord:
        runtime = core_state.ensure_runtime()
        assert runtime.goal_manager is not None
        rec = runtime.goal_manager.cancel_goal(goal_id)
        if not rec:
            raise HTTPException(status_code=404, detail="Objectif introuvable")
        return rec

    @application.post("/api/goals/{goal_id}/secret", response_model=GoalRecord)
    async def submit_goal_secret_endpoint(
        goal_id: str, payload: GoalSecretSubmitRequest
    ) -> GoalRecord:
        runtime = core_state.ensure_runtime()
        assert runtime.goal_manager is not None
        try:
            rec = runtime.goal_manager.submit_goal_secret(goal_id, payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not rec:
            raise HTTPException(status_code=404, detail="Objectif introuvable")
        return rec

    @application.post("/api/goals/{goal_id}/wake", response_model=GoalRecord)
    async def wake_goal_endpoint(goal_id: str, payload: GoalWakeRequest) -> GoalRecord:
        runtime = core_state.ensure_runtime()
        assert runtime.goal_manager is not None
        rec = runtime.goal_manager.wake_goal(
            goal_id, reason=payload.reason, event_payload=payload.event_payload
        )
        if not rec:
            raise HTTPException(status_code=404, detail="Objectif introuvable")
        return rec

    @application.get("/api/vault/secrets", response_model=list[VaultSecretMetadata])
    def list_vault_secrets_endpoint() -> list[VaultSecretMetadata]:
        runtime = core_state.ensure_runtime()
        assert runtime.secret_vault is not None
        return runtime.secret_vault.list_keys()

    @application.post("/api/vault/secrets", response_model=VaultSecretMetadata)
    def put_vault_secret_endpoint(payload: VaultSecretCreate) -> VaultSecretMetadata:
        from ..tools.integrations import is_test_payment_key

        runtime = core_state.ensure_runtime()
        assert runtime.secret_vault is not None
        if payload.key.strip().lower() == "stripe_api_key" and is_test_payment_key(
            "stripe", payload.value
        ):
            raise HTTPException(
                status_code=400,
                detail="Clé Stripe de test/sandbox (sk_test_/rk_test_) refusée : utilisez une clé live.",
            )
        try:
            return runtime.secret_vault.put_secret(
                payload.key,
                payload.value,
                category=payload.category,
                label=payload.label,
                domain=payload.domain,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @application.delete("/api/vault/secrets/{key}")
    def delete_vault_secret_endpoint(key: str) -> dict[str, bool]:
        runtime = core_state.ensure_runtime()
        assert runtime.secret_vault is not None
        try:
            deleted = runtime.secret_vault.delete_secret(key)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": deleted}

    @application.post("/api/vault/verify/{provider}")
    async def verify_vault_provider_endpoint(provider: str) -> dict[str, Any]:
        from ..tools.integrations import is_test_payment_key

        runtime = core_state.ensure_runtime()
        assert runtime.secret_vault is not None
        prov = (provider or "").strip().lower()

        def _get(vault_key: str, env_key: str) -> str:
            return (
                runtime.secret_vault.get_secret_value(vault_key)
                or runtime.secret_vault.get_secret_value(env_key)
                or runtime.secret_vault.secret_store.get_secret(env_key, default="")
                or ""
            ).strip()

        async with httpx.AsyncClient(timeout=10.0) as client:
            if prov == "stripe":
                key = _get("stripe_api_key", "STRIPE_API_KEY")
                if not key:
                    return {"ok": False, "provider": prov, "detail": "STRIPE_API_KEY manquant."}
                if is_test_payment_key("stripe", key):
                    return {
                        "ok": False,
                        "provider": prov,
                        "detail": "Clé de test (sk_test_/rk_test_) refusée.",
                    }
                try:
                    r = await client.get(
                        "https://api.stripe.com/v1/balance",
                        headers={"Authorization": f"Bearer {key}"},
                    )
                    if r.status_code == 200 and r.json().get("livemode") is not False:
                        return {"ok": True, "provider": prov, "detail": "Clé Stripe live valide."}
                    return {
                        "ok": False,
                        "provider": prov,
                        "detail": f"Stripe a repondu HTTP {r.status_code}.",
                    }
                except Exception as exc:
                    return {"ok": False, "provider": prov, "detail": str(exc).replace(key, "***")}

            if prov == "polar":
                tok = _get("polar_access_token", "POLAR_ACCESS_TOKEN")
                if not tok:
                    return {
                        "ok": False,
                        "provider": prov,
                        "detail": "POLAR_ACCESS_TOKEN manquant.",
                    }
                try:
                    r = await client.get(
                        "https://api.polar.sh/v1/orders/",
                        headers={"Authorization": f"Bearer {tok}"},
                        params={"limit": 1},
                    )
                    if r.status_code == 200:
                        return {"ok": True, "provider": prov, "detail": "Jeton Polar valide."}
                    return {
                        "ok": False,
                        "provider": prov,
                        "detail": f"Polar a repondu HTTP {r.status_code}.",
                    }
                except Exception as exc:
                    return {"ok": False, "provider": prov, "detail": str(exc).replace(tok, "***")}

            if prov == "cloudflare":
                tok = _get("cloudflare_api_token", "CLOUDFLARE_API_TOKEN")
                acc = _get("cloudflare_account_id", "CLOUDFLARE_ACCOUNT_ID")
                if not tok or not acc:
                    return {
                        "ok": False,
                        "provider": prov,
                        "detail": "CLOUDFLARE_API_TOKEN et CLOUDFLARE_ACCOUNT_ID requis.",
                    }
                try:
                    r = await client.get(
                        "https://api.cloudflare.com/client/v4/user/tokens/verify",
                        headers={"Authorization": f"Bearer {tok}"},
                    )
                    ok = r.status_code == 200 and bool((r.json() or {}).get("success"))
                    return {
                        "ok": ok,
                        "provider": prov,
                        "detail": "Token Cloudflare valide." if ok else f"HTTP {r.status_code}",
                    }
                except Exception as exc:
                    return {"ok": False, "provider": prov, "detail": str(exc).replace(tok, "***")}

            if prov == "vercel":
                tok = _get("vercel_token", "VERCEL_TOKEN")
                if not tok:
                    return {"ok": False, "provider": prov, "detail": "VERCEL_TOKEN manquant."}
                try:
                    r = await client.get(
                        "https://api.vercel.com/v2/user",
                        headers={"Authorization": f"Bearer {tok}"},
                    )
                    if r.status_code == 200:
                        return {"ok": True, "provider": prov, "detail": "Token Vercel valide."}
                    return {"ok": False, "provider": prov, "detail": f"HTTP {r.status_code}"}
                except Exception as exc:
                    return {"ok": False, "provider": prov, "detail": str(exc).replace(tok, "***")}

            if prov == "plausible":
                tok = _get("plausible_api_key", "PLAUSIBLE_API_KEY")
                site = _get("plausible_site_id", "PLAUSIBLE_SITE_ID")
                if not tok or not site:
                    return {
                        "ok": False,
                        "provider": prov,
                        "detail": "PLAUSIBLE_API_KEY et PLAUSIBLE_SITE_ID requis.",
                    }
                try:
                    r = await client.get(
                        "https://plausible.io/api/v1/stats/aggregate",
                        headers={"Authorization": f"Bearer {tok}"},
                        params={"site_id": site, "period": "day", "metrics": "visitors"},
                    )
                    if r.status_code == 200:
                        return {"ok": True, "provider": prov, "detail": "Plausible valide."}
                    return {"ok": False, "provider": prov, "detail": f"HTTP {r.status_code}"}
                except Exception as exc:
                    return {"ok": False, "provider": prov, "detail": str(exc).replace(tok, "***")}

            if prov == "cloudflare_analytics":
                tok = _get("cloudflare_analytics_token", "CLOUDFLARE_ANALYTICS_TOKEN")
                if not tok:
                    return {
                        "ok": False,
                        "provider": prov,
                        "detail": "CLOUDFLARE_ANALYTICS_TOKEN manquant.",
                    }
                try:
                    r = await client.get(
                        "https://api.cloudflare.com/client/v4/user/tokens/verify",
                        headers={"Authorization": f"Bearer {tok}"},
                    )
                    ok = r.status_code == 200 and bool((r.json() or {}).get("success"))
                    return {
                        "ok": ok,
                        "provider": prov,
                        "detail": "Token Cloudflare Analytics valide."
                        if ok
                        else f"HTTP {r.status_code}",
                    }
                except Exception as exc:
                    return {"ok": False, "provider": prov, "detail": str(exc).replace(tok, "***")}

            if prov == "porkbun":
                api_k = _get("porkbun_api_key", "PORKBUN_API_KEY")
                sec_k = _get("porkbun_secret_key", "PORKBUN_SECRET_KEY")
                if not api_k or not sec_k:
                    return {
                        "ok": False,
                        "provider": prov,
                        "detail": "PORKBUN_API_KEY et PORKBUN_SECRET_KEY requis.",
                    }
                try:
                    r = await client.post(
                        "https://api.porkbun.com/api/json/v3/ping",
                        json={"apikey": api_k, "secretapikey": sec_k},
                    )
                    ok = (
                        r.status_code == 200
                        and str((r.json() or {}).get("status") or "").upper() == "SUCCESS"
                    )
                    return {
                        "ok": ok,
                        "provider": prov,
                        "detail": "Clés Porkbun valides." if ok else f"HTTP {r.status_code}",
                    }
                except Exception as exc:
                    return {
                        "ok": False,
                        "provider": prov,
                        "detail": str(exc).replace(api_k, "***").replace(sec_k, "***"),
                    }

        raise HTTPException(status_code=404, detail=f"Fournisseur inconnu : {provider}")

    @application.get("/api/sandbox/status", response_model=SandboxStatusResponse)
    def get_sandbox_status_endpoint() -> SandboxStatusResponse:
        runtime = core_state.ensure_runtime()
        if runtime.sandbox_manager is None:
            return SandboxStatusResponse(
                status="docker_unavailable",
                sandbox_ready=False,
                detail="Gestionnaire sandbox non initialisé.",
            )
        return SandboxStatusResponse(**runtime.sandbox_manager.status_dict())

    @application.post("/api/sandbox/rebuild", response_model=SandboxStatusResponse)
    async def rebuild_sandbox_endpoint() -> SandboxStatusResponse:
        runtime = core_state.ensure_runtime()
        if runtime.sandbox_manager is None:
            return SandboxStatusResponse(
                status="docker_unavailable",
                sandbox_ready=False,
                detail="Gestionnaire sandbox non initialisé.",
            )
        set_active_sandbox_manager(runtime.sandbox_manager)
        info = await runtime.sandbox_manager.rebuild(background=True)
        return SandboxStatusResponse(**info)

    @application.get("/api/browser/profiles")
    def list_browser_profiles_endpoint() -> dict[str, Any]:
        from ..tools.browser import resolve_browser_profiles_root, validate_profile_name

        root = resolve_browser_profiles_root(data_dir=core_state.data_dir)
        profiles: list[dict[str, Any]] = []
        seen: set[str] = set()
        if root.is_dir():
            for child in sorted(root.iterdir(), key=lambda p: p.name.lower()):
                if not child.is_dir():
                    continue
                try:
                    name = validate_profile_name(child.name)
                except ValueError:
                    continue
                seen.add(name)
                profiles.append(
                    {
                        "name": name,
                        "exists": True,
                        "path": str(child),
                        "modified_at": datetime.fromtimestamp(
                            child.stat().st_mtime, tz=timezone.utc
                        ).isoformat(),
                    }
                )
        if "default" not in seen:
            profiles.insert(
                0,
                {
                    "name": "default",
                    "exists": False,
                    "path": str((root / "default").resolve()),
                    "modified_at": None,
                },
            )
        return {"ok": True, "root": str(root), "profiles": profiles}

    @application.post("/api/browser/profiles/{profile_name}/open")
    async def open_browser_profile_endpoint(profile_name: str) -> dict[str, Any]:
        from ..tools.browser import (
            BrowserLaunchArgs,
            BrowserToolkit,
            resolve_browser_profile_dir,
            validate_profile_name,
        )

        try:
            clean_name = validate_profile_name(profile_name)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        runtime = core_state.ensure_runtime()
        tk = runtime.browser_toolkit or BrowserToolkit(data_dir=core_state.data_dir)
        profile_dir = resolve_browser_profile_dir(
            clean_name, data_dir=core_state.data_dir, create=True
        )
        res = await tk.browser_launch(BrowserLaunchArgs(profile_name=clean_name, headless=False))
        return {
            "ok": bool(res.get("ok")),
            "profile_name": clean_name,
            "profile_dir": str(profile_dir),
            "detail": res.get("error") or "Navigateur ouvert en mode visible.",
        }

    @application.post("/api/browser/profiles/{profile_name}/reset")
    def reset_browser_profile_endpoint(profile_name: str) -> dict[str, Any]:
        import shutil

        from ..tools.browser import (
            resolve_browser_profile_dir,
            resolve_browser_profiles_root,
            validate_profile_name,
        )

        try:
            clean_name = validate_profile_name(profile_name)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        root = resolve_browser_profiles_root(data_dir=core_state.data_dir)
        target = resolve_browser_profile_dir(clean_name, data_dir=core_state.data_dir, create=False)
        if target.parent != root or not target.is_relative_to(root):
            raise HTTPException(status_code=400, detail="Chemin de profil invalide.")
        if target.exists():
            shutil.rmtree(target)
        target.mkdir(parents=True, exist_ok=True)
        return {"ok": True, "profile_name": clean_name, "profile_dir": str(target)}

    @application.get("/api/mail/otp/status")
    def mail_otp_status_endpoint() -> dict[str, Any]:
        g_tok = os.environ.get("GOOGLE_OAUTH_ACCESS_TOKEN", "").strip()
        m_tok = os.environ.get("MICROSOFT_OAUTH_ACCESS_TOKEN", "").strip()
        provider = "gmail" if g_tok else ("outlook" if m_tok else None)
        return {"configured": provider is not None, "provider": provider}

    @application.post("/api/mail/otp/test")
    async def mail_otp_test_endpoint() -> dict[str, Any]:
        g_tok = os.environ.get("GOOGLE_OAUTH_ACCESS_TOKEN", "").strip()
        m_tok = os.environ.get("MICROSOFT_OAUTH_ACCESS_TOKEN", "").strip()
        if not g_tok and not m_tok:
            return {
                "ok": False,
                "provider": None,
                "detail": "Aucun fournisseur mail OAuth configuré (Gmail ou Outlook).",
            }
        try:
            if g_tok:
                msgs = await GmailIntegration(access_token=g_tok, enabled=True).list_messages(
                    query="in:inbox", max_results=1
                )
                return {
                    "ok": True,
                    "provider": "gmail",
                    "detail": f"Connexion Gmail OK ({len(msgs)} message(s) recent(s) accessible(s)).",
                }
            msgs = await OutlookMailIntegration(access_token=m_tok, enabled=True).list_messages(
                max_results=1
            )
            return {
                "ok": True,
                "provider": "outlook",
                "detail": f"Connexion Outlook OK ({len(msgs)} message(s) recent(s) accessible(s)).",
            }
        except Exception as exc:
            return {
                "ok": False,
                "provider": "gmail" if g_tok else "outlook",
                "detail": f"Erreur lecture mail : {exc}",
            }

    @application.post("/api/revenue/record")
    async def record_revenue_endpoint(payload: RevenueEventCreate) -> dict[str, Any]:
        runtime = core_state.ensure_runtime()
        assert runtime.revenue_oracle is not None
        entry = runtime.revenue_oracle.record_manual_payment(
            payload.amount_eur,
            source=payload.source,
            reference=payload.reference,
            goal_id=payload.goal_id,
        )
        woken: list[str] = []
        if runtime.goal_manager is not None:
            for g in runtime.goal_manager.list_goals(limit=30):
                if g.status == "sleeping" and g.revenue_oracle is not None:
                    res = await runtime.revenue_oracle.check(g.revenue_oracle, goal_id=g.id)
                    runtime.goal_manager._persist_goal(g)
                    if res.achieved:
                        runtime.goal_manager.wake_goal(
                            g.id,
                            reason=f"Paiement reçu ({payload.amount_eur:.2f} EUR via {payload.source})",
                        )
                        woken.append(g.id)
        return {"ok": True, "entry": entry, "woken_goals": woken}

    @application.get("/api/spending")
    def list_spending_endpoint(goal_id: str | None = None) -> list[dict[str, Any]]:
        runtime = core_state.ensure_runtime()
        assert runtime.spending_provider is not None
        return runtime.spending_provider.list_entries(goal_id=goal_id)

    @application.post("/api/spending/{reference}/confirm")
    def confirm_spending_endpoint(reference: str) -> dict[str, Any]:
        runtime = core_state.ensure_runtime()
        assert runtime.spending_provider is not None
        try:
            entry = runtime.spending_provider.confirm_entry(reference)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if entry is None:
            raise HTTPException(status_code=404, detail="Dépense introuvable")
        return {"ok": True, "entry": entry}

    @application.post("/api/spending/{reference}/reject")
    async def reject_spending_endpoint(reference: str) -> dict[str, Any]:
        runtime = core_state.ensure_runtime()
        assert runtime.spending_toolkit is not None
        try:
            entry = await runtime.spending_toolkit.reject_spend(
                reference, goal_manager=runtime.goal_manager
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if entry is None:
            raise HTTPException(status_code=404, detail="Dépense introuvable")
        return {"ok": True, "entry": entry}

    @application.get("/api/spending/policy", response_model=SpendingPolicyConfig)
    def get_spending_policy_endpoint() -> SpendingPolicyConfig:
        runtime = core_state.ensure_runtime()
        assert runtime.spending_provider is not None
        return runtime.spending_provider.get_policy()

    @application.put("/api/spending/policy", response_model=SpendingPolicyConfig)
    def update_spending_policy_endpoint(payload: SpendingPolicyUpdate) -> SpendingPolicyConfig:
        runtime = core_state.ensure_runtime()
        assert runtime.spending_provider is not None
        return runtime.spending_provider.update_policy(payload)

    @application.post("/api/spending/freeze", response_model=SpendingPolicyConfig)
    def freeze_spending_endpoint() -> SpendingPolicyConfig:
        runtime = core_state.ensure_runtime()
        assert runtime.spending_provider is not None
        return runtime.spending_provider.set_frozen(True)

    @application.post("/api/spending/unfreeze", response_model=SpendingPolicyConfig)
    def unfreeze_spending_endpoint() -> SpendingPolicyConfig:
        runtime = core_state.ensure_runtime()
        assert runtime.spending_provider is not None
        return runtime.spending_provider.set_frozen(False)

    @application.get("/api/spending/ledger", response_model=SpendingLedgerResponse)
    def get_spending_ledger_endpoint(
        limit: int = 25,
        offset: int = 0,
        goal_id: str | None = None,
        status: str | None = None,
    ) -> SpendingLedgerResponse:
        runtime = core_state.ensure_runtime()
        assert runtime.spending_provider is not None
        data = runtime.spending_provider.list_entries_paginated(
            limit=limit, offset=offset, goal_id=goal_id, status=status
        )
        return SpendingLedgerResponse.model_validate(data)

    @application.post("/api/spending/pending/{tx_id}/approve")
    def approve_pending_spending_endpoint(tx_id: str) -> dict[str, Any]:
        runtime = core_state.ensure_runtime()
        assert runtime.spending_provider is not None
        try:
            entry = runtime.spending_provider.confirm_entry(tx_id)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if entry is None:
            raise HTTPException(status_code=404, detail="Dépense introuvable")
        return {"ok": True, "entry": entry}

    @application.post("/api/spending/pending/{tx_id}/reject")
    async def reject_pending_spending_endpoint(tx_id: str) -> dict[str, Any]:
        runtime = core_state.ensure_runtime()
        assert runtime.spending_toolkit is not None
        try:
            entry = await runtime.spending_toolkit.reject_spend(
                tx_id, goal_manager=runtime.goal_manager
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if entry is None:
            raise HTTPException(status_code=404, detail="Dépense introuvable")
        return {"ok": True, "entry": entry}

    # === Venture Studio (Couche CEO multi-projets) ===

    @application.get("/api/ventures/overview", response_model=VentureStudioOverview)
    def get_ventures_overview_endpoint() -> VentureStudioOverview:
        runtime = core_state.ensure_runtime()
        if runtime.venture_manager is None:
            raise HTTPException(status_code=503, detail="Venture Studio indisponible")
        return runtime.venture_manager.get_overview()

    @application.put("/api/ventures/config", response_model=VentureStudioOverview)
    def update_ventures_config_endpoint(
        payload: VentureStudioConfigUpdate,
    ) -> VentureStudioOverview:
        runtime = core_state.ensure_runtime()
        if runtime.venture_manager is None:
            raise HTTPException(status_code=503, detail="Venture Studio indisponible")
        try:
            runtime.venture_manager.update_config(payload)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return runtime.venture_manager.get_overview()

    @application.post("/api/ventures/ceo/start", response_model=VentureStudioOverview)
    async def start_ventures_ceo_endpoint() -> VentureStudioOverview:
        runtime = core_state.ensure_runtime()
        if runtime.venture_manager is None:
            raise HTTPException(status_code=503, detail="Venture Studio indisponible")
        try:
            return runtime.venture_manager.start_ceo()
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @application.post("/api/ventures/ceo/pause", response_model=VentureStudioOverview)
    async def pause_ventures_ceo_endpoint() -> VentureStudioOverview:
        runtime = core_state.ensure_runtime()
        if runtime.venture_manager is None:
            raise HTTPException(status_code=503, detail="Venture Studio indisponible")
        return runtime.venture_manager.pause_ceo()

    @application.post("/api/ventures/ceo/tick")
    async def tick_ventures_ceo_endpoint() -> dict[str, Any]:
        runtime = core_state.ensure_runtime()
        if runtime.venture_manager is None:
            raise HTTPException(status_code=503, detail="Venture Studio indisponible")
        return await runtime.venture_manager.run_ceo_cycle(force=True)

    @application.post("/api/ventures/{venture_id}/pause", response_model=VentureRecord)
    async def pause_venture_endpoint(venture_id: str) -> VentureRecord:
        runtime = core_state.ensure_runtime()
        if runtime.venture_manager is None:
            raise HTTPException(status_code=503, detail="Venture Studio indisponible")
        rec = runtime.venture_manager.pause_venture(venture_id)
        if rec is None:
            raise HTTPException(status_code=404, detail="Venture introuvable")
        return rec

    @application.post("/api/ventures/{venture_id}/resume", response_model=VentureRecord)
    async def resume_venture_endpoint(venture_id: str) -> VentureRecord:
        runtime = core_state.ensure_runtime()
        if runtime.venture_manager is None:
            raise HTTPException(status_code=503, detail="Venture Studio indisponible")
        try:
            rec = runtime.venture_manager.resume_venture(venture_id)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if rec is None:
            raise HTTPException(status_code=404, detail="Venture introuvable")
        return rec

    @application.post("/api/ventures/{venture_id}/kill", response_model=VentureRecord)
    async def kill_venture_endpoint(venture_id: str) -> VentureRecord:
        runtime = core_state.ensure_runtime()
        if runtime.venture_manager is None:
            raise HTTPException(status_code=503, detail="Venture Studio indisponible")
        rec = runtime.venture_manager.kill_venture(venture_id)
        if rec is None:
            raise HTTPException(status_code=404, detail="Venture introuvable")
        return rec

    @application.post("/api/ventures/{venture_id}/scale", response_model=VentureRecord)
    async def scale_venture_endpoint(venture_id: str) -> VentureRecord:
        runtime = core_state.ensure_runtime()
        if runtime.venture_manager is None:
            raise HTTPException(status_code=503, detail="Venture Studio indisponible")
        try:
            rec = runtime.venture_manager.scale_venture(venture_id)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if rec is None:
            raise HTTPException(status_code=404, detail="Venture introuvable")
        return rec

    @application.get("/api/vault/virtual-card", response_model=VirtualCardStatus)
    def get_virtual_card_endpoint() -> VirtualCardStatus:
        from ..vault import get_virtual_card_status

        runtime = core_state.ensure_runtime()
        return get_virtual_card_status(runtime.secret_vault)

    @application.post("/api/vault/virtual-card", response_model=VirtualCardStatus)
    def save_virtual_card_endpoint(payload: VirtualCardCreate) -> VirtualCardStatus:
        from ..vault import save_virtual_card

        runtime = core_state.ensure_runtime()
        assert runtime.secret_vault is not None
        try:
            return save_virtual_card(
                runtime.secret_vault,
                number=payload.number,
                exp=payload.exp,
                cvc=payload.cvc,
                holder=payload.holder,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @application.delete("/api/vault/virtual-card", response_model=VirtualCardStatus)
    def delete_virtual_card_endpoint() -> VirtualCardStatus:
        from ..vault import delete_virtual_card

        runtime = core_state.ensure_runtime()
        if runtime.secret_vault is not None:
            delete_virtual_card(runtime.secret_vault)
        return VirtualCardStatus(configured=False, last4="", exp="")

    class HeartbeatOrchestrateRequest(BaseModel):
        mission: str = Field(min_length=1, max_length=4000)
        domain: HeartbeatDomain = "ops"
        env: HeartbeatEnv | None = None
        max_cost_usd: float = Field(default=1.5, ge=0.0, le=50.0)
        notify_on_finish: bool = True

    @application.get("/api/trading/status")
    def trading_status_endpoint() -> dict[str, Any]:
        raw = read_trading_status(history_limit=5, audit_limit=5)
        webhook_ok = bool(os.environ.get("TRADER_WEBHOOK_TOKEN", "").strip())
        return {
            "ok": bool(raw.get("ok")),
            "configured": bool(raw.get("ok")),
            "webhook_configured": webhook_ok,
            "state_dir": raw.get("state_dir") or str(resolve_trader_state_dir()),
            "error": raw.get("error"),
            "state": raw.get("state"),
            "latest_cycle": raw.get("latest_cycle"),
            "latest_active_cycle": raw.get("latest_active_cycle"),
        }

    @application.get("/api/heartbeat/status")
    def heartbeat_status_endpoint() -> dict[str, Any]:
        prod = resolve_heartbeat_env("prod")
        local = resolve_heartbeat_env("local")
        watch_enabled = os.environ.get("HEARTBEAT_WATCH_ENABLED", "").strip().lower() in (
            "1",
            "true",
            "yes",
            "on",
        )
        return {
            "ok": True,
            "default_env": default_heartbeat_env(),
            "watch_enabled": watch_enabled,
            "repo_path": str(prod.repo_path),
            "domains": ["ops", "business", "engineering", "growth_support", "full_audit"],
            "environments": {
                "prod": {
                    "configured": prod.is_configured,
                    "has_web": prod.has_web,
                    "has_supabase": prod.has_supabase,
                    "has_railway": prod.has_railway,
                    "has_polar": prod.has_polar,
                    "url": prod.site_url or None,
                },
                "local": {
                    "configured": local.is_configured,
                    "has_web": local.has_web,
                    "has_supabase": local.has_supabase,
                    "url": local.site_url or None,
                },
            },
        }

    @application.post("/api/heartbeat/orchestrate", response_model=GoalRecord)
    async def heartbeat_orchestrate_endpoint(
        payload: HeartbeatOrchestrateRequest,
    ) -> GoalRecord:
        runtime = core_state.ensure_runtime()
        assert runtime.goal_manager is not None
        orch = HeartbeatOrchestrator(goal_manager=runtime.goal_manager)
        try:
            launched = orch.launch(
                mission=payload.mission,
                domain=payload.domain,
                env=payload.env,
                max_cost_usd=payload.max_cost_usd,
                notify_on_finish=payload.notify_on_finish,
            )
            rec = runtime.goal_manager.get_goal(str(launched["goal_id"]))
            if rec is None:
                raise HTTPException(status_code=500, detail="Objectif Heartbeat introuvable.")
            return rec
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @application.get("/api/mcp/servers", response_model=list[MCPServerStatus])
    def get_mcp_servers() -> list[MCPServerStatus]:
        runtime = core_state.ensure_runtime()
        assert runtime.mcp_manager is not None
        return [
            MCPServerStatus.model_validate(item) for item in runtime.mcp_manager.status_summary()
        ]

    @application.post("/api/mcp/connect")
    async def connect_mcp_servers() -> dict[str, Any]:
        runtime = core_state.ensure_runtime()
        assert runtime.mcp_manager is not None
        return await runtime.mcp_manager.connect_enabled_servers()

    @application.get("/api/antigravity/status")
    def get_antigravity_status_endpoint() -> dict[str, Any]:
        from ..tools.antigravity_status import get_antigravity_status

        return get_antigravity_status()

    @application.get("/api/skills")
    def get_skills_endpoint() -> dict[str, Any]:
        runtime = core_state.ensure_runtime()
        loaded = list(getattr(runtime, "skills", None) or [])
        resolved_dir = getattr(runtime, "skills_dir", None) or get_default_skills_dir()
        return {
            "skills_dir": str(resolved_dir),
            "count": len(loaded),
            "skills": [
                {
                    "name": s.name,
                    "description": s.description,
                    "path": str(s.path),
                }
                for s in loaded
            ],
        }

    # === WebSocket ===

    @application.websocket("/ws")
    async def websocket_endpoint(websocket: WebSocket) -> None:
        peer = websocket.client.host if websocket.client else "unknown"
        plain_tok, hash_tok, signing_key = get_configured_api_auth()
        if plain_tok or hash_tok:
            if core_state._auth_fail_limiter.is_limited(f"auth:{peer}"):
                await websocket.close(code=4429)
                return
            ws_auth = websocket.headers.get("authorization", "")
            bearer_tok = ws_auth[7:].strip() if ws_auth.lower().startswith("bearer ") else None
            query_tok = websocket.query_params.get("token")
            cookie_val = websocket.cookies.get(_SESSION_COOKIE_NAME)
            ws_ok = (
                (
                    bearer_tok
                    and verify_api_token(bearer_tok, plain_token=plain_tok, token_hash=hash_tok)
                )
                or (cookie_val and verify_session_cookie(signing_key, cookie_val))
                or (
                    query_tok
                    and verify_api_token(query_tok, plain_token=plain_tok, token_hash=hash_tok)
                )
            )
            if not ws_ok:
                core_state._auth_fail_limiter.allow(f"auth:{peer}")
                await websocket.close(code=4401)
                return

        runtime = core_state.ensure_runtime()
        await websocket.accept()
        ws_send_lock = asyncio.Lock()

        async def _send_ws(event_type: str, payload: dict[str, Any]) -> None:
            async with ws_send_lock:
                await websocket.send_json({"type": event_type, "payload": payload})

        async def _run_user_turn(text: str, voice: bool = False) -> None:
            await _send_ws("state", {"value": "thinking"})
            # Voix : synthese par phrase pendant le flux, au lieu d'attendre la fin du tour.
            tts = _SentenceTtsStreamer(
                core_state.synthesize_speech,
                lambda seq, audio: _send_ws(
                    "tts.chunk", {"audio": audio, "seq": seq, "is_last": False}
                ),
                enabled=voice,
            )
            tts.start()
            cancelled = False
            try:

                async def _on_tool_call(tc: Any, risk_val: int) -> None:
                    if voice:
                        tts.flush()
                    await _send_ws(
                        "tool.call",
                        {
                            "id": tc.id,
                            "name": tc.name,
                            "args": tc.arguments,
                            "risk": risk_val if risk_val in (0, 1, 2, 3) else 0,
                        },
                    )

                async def _on_done(mid: str, usage_dict: dict[str, Any]) -> None:
                    if voice:
                        tts.close()
                    await _send_ws(
                        "assistant.done",
                        {
                            "message_id": mid,
                            "usage": usage_dict,
                            "tts_streamed": voice,
                        },
                    )

                await core_state.run_chat_turn(
                    text,
                    preserve_full_output=True,
                    on_delta=lambda mid, chunk: _send_ws(
                        "assistant.delta", {"text": chunk, "message_id": mid}
                    ),
                    on_tool_call=_on_tool_call,
                    on_tool_result=lambda rec: _send_ws(
                        "tool.result",
                        {"id": rec["id"], "ok": rec["ok"], "summary": rec["summary"]},
                    ),
                    on_done=_on_done,
                    on_sentence=tts.feed if voice else None,
                )
            except asyncio.CancelledError:
                cancelled = True
                tts.cancel()
                raise
            finally:
                if not cancelled:
                    tts.close()
                    await tts.wait()
                try:
                    await _send_ws("state", {"value": "idle"})
                except Exception:
                    pass

        broadcast_q: asyncio.Queue[tuple[str, dict[str, Any]]] = asyncio.Queue(maxsize=256)

        async def _pump_broadcast() -> None:
            while True:
                ev_type, ev_payload = await broadcast_q.get()
                try:
                    await _send_ws(ev_type, ev_payload)
                except Exception:
                    return

        # File d'attente des tours : un message recu pendant qu'un tour tourne est mis
        # en file au lieu d'annuler le travail en cours (le tour est perdu sinon).
        turn_queue: asyncio.Queue[tuple[str, bool]] = asyncio.Queue()
        current_turn: asyncio.Task[Any] | None = None

        async def _turn_worker() -> None:
            nonlocal current_turn
            while True:
                text, voice = await turn_queue.get()
                task = asyncio.create_task(_run_user_turn(text, voice))
                current_turn = task
                try:
                    await task
                except asyncio.CancelledError:
                    if not task.cancelled():
                        # Le worker lui-meme est annule (deconnexion) : on s'arrete.
                        raise
                    # Tour interrompu par l'utilisateur : la file n'a plus de sens.
                    while not turn_queue.empty():
                        turn_queue.get_nowait()
                        turn_queue.task_done()
                except Exception:
                    logger.exception("Erreur tour WebSocket")
                finally:
                    current_turn = None
                    turn_queue.task_done()

        await _send_ws("state", {"value": "idle"})
        core_state.ws_broadcast_queues.add(broadcast_q)
        broadcast_pump_task = asyncio.create_task(_pump_broadcast())
        turn_worker_task = asyncio.create_task(_turn_worker())
        core_state.ensure_ws_fanout(runtime)
        try:
            while True:
                raw_msg = await websocket.receive_json()
                event = CLIENT_WS_ADAPTER.validate_python(raw_msg)
                if event.type == "user.text":
                    busy = current_turn is not None and not current_turn.done()
                    position = turn_queue.qsize() + 1
                    turn_queue.put_nowait(
                        (event.payload.text, bool(getattr(event.payload, "voice", False)))
                    )
                    if busy:
                        await _send_ws(
                            "turn.queued",
                            {"text": event.payload.text[:200], "position": position},
                        )
                elif event.type == "user.interrupt":
                    if current_turn is not None and not current_turn.done():
                        current_turn.cancel()
                    await _send_ws("state", {"value": "idle"})
                elif event.type == "action.approve":
                    core_state.db.decide_approval(event.payload.id, event.payload.approved)
                    try:
                        runtime.approvals.resolve(event.payload.id, event.payload.approved)
                    except KeyError:
                        pass
                    _broadcast_approval_resolved(event.payload.id, event.payload.approved, "web")
                elif event.type == "alert.ack":
                    core_state.db.ack_alert(event.payload.id)
                    runtime.attention.acknowledge(event.payload.id)
                elif event.type == "settings.model":
                    update_role_model(
                        UpdateRoleModelRequest(
                            role=event.payload.role,
                            model=event.payload.model,
                            provider=getattr(event.payload, "provider", None),
                            thinking_mode=event.payload.thinking_mode,
                        )
                    )
                elif event.type == "sensors.toggle":
                    try:
                        await asyncio.to_thread(
                            core_state.set_sensor_paused,
                            event.payload.sensor,
                            event.payload.paused,
                        )
                    except RuntimeError as exc:
                        await _send_ws(
                            "assistant.delta",
                            {
                                "text": f"Erreur capteur {event.payload.sensor} : {exc}",
                                "message_id": f"msg_{uuid.uuid4().hex[:12]}",
                            },
                        )
        except WebSocketDisconnect:
            pass
        finally:
            core_state.ws_broadcast_queues.discard(broadcast_q)
            if not core_state.ws_broadcast_queues:
                core_state.stop_ws_fanout()
            broadcast_pump_task.cancel()
            turn_worker_task.cancel()
            if current_turn is not None and not current_turn.done():
                current_turn.cancel()

    register_tiktok_routes(application, core_state)

    web_dist = _resolve_web_dist(core_state.base_root)
    if (web_dist / "index.html").is_file():
        assets_dir = web_dist / "assets"
        if assets_dir.is_dir():
            application.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @application.get("/{full_path:path}", include_in_schema=False)
        def serve_spa(full_path: str) -> Response:
            if full_path == "api" or full_path.startswith("api/"):
                raise HTTPException(status_code=404, detail="Route API introuvable.")
            candidate = (web_dist / full_path).resolve()
            if full_path and candidate.is_file() and candidate.is_relative_to(web_dist.resolve()):
                return FileResponse(str(candidate))
            return FileResponse(str(web_dist / "index.html"))

    return application


_default_app: FastAPI | None = None


def __getattr__(name: str) -> Any:
    global _default_app
    if name == "app":
        if _default_app is None:
            _default_app = create_app()
        return _default_app
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
