"""Schema SQL, migrations SQLite (+ sqlite-vec optionnel) et operations memoire."""

from __future__ import annotations

import json
import logging
import math
import os
import sqlite3
import struct
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from jarvis_shared.rest_models import (
    AlertRecord,
    ApprovalItem,
    AuditProposalRecord,
    AutonomousTaskRecord,
    AutonomyAuditEntry,
    CeoDecisionRecord,
    ChatMessage,
    DailyUsageItem,
    EvalRunRecord,
    EvalScenarioResult,
    FactCreate,
    FactRecord,
    FactUpdate,
    GoalAutonomyScope,
    GoalEventRecord,
    GoalRecord,
    HumanEditRecord,
    MemoryExport,
    MissionConfig,
    PendingSecretRequest,
    PersonRecord,
    RevenueOracleConfig,
    SensitivityLevel,
    SubagentRunRecord,
    SubtaskHandoff,
    SubtaskRecord,
    ToolCallRecord,
    VentureRecord,
    WikiPage,
)

from .embeddings import EmbeddingEngine

logger = logging.getLogger(__name__)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _pack_vector(vec: list[float]) -> bytes:
    return struct.pack(f"{len(vec)}f", *vec)


def _unpack_vector(blob: bytes) -> list[float]:
    count = len(blob) // 4
    return list(struct.unpack(f"{count}f", blob))


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def _deterministic_text_embedding(text: str, dims: int = 128) -> list[float]:
    """Produit un vecteur normalise local (128 dims, aligne avec EmbeddingEngine)."""
    return EmbeddingEngine._deterministic_ngram_embed(text, dim=dims)


MIGRATIONS: list[tuple[int, str]] = [
    (
        1,
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            applied_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS facts (
            id TEXT PRIMARY KEY,
            subject TEXT NOT NULL DEFAULT 'Tom',
            predicate TEXT NOT NULL,
            object TEXT NOT NULL,
            text TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'general',
            confidence REAL NOT NULL DEFAULT 0.9,
            source TEXT NOT NULL DEFAULT 'conversation',
            sensitivity TEXT NOT NULL DEFAULT 'normal',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            last_used_at TEXT,
            superseded_by TEXT,
            embedding BLOB
        );

        CREATE TABLE IF NOT EXISTS episodes (
            id TEXT PRIMARY KEY,
            ts TEXT NOT NULL,
            kind TEXT NOT NULL,
            channel TEXT NOT NULL,
            summary TEXT NOT NULL,
            raw_ref TEXT,
            embedding BLOB
        );

        CREATE TABLE IF NOT EXISTS people (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            relation TEXT NOT NULL,
            birthday TEXT,
            contact_ref TEXT,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS events (
            id TEXT PRIMARY KEY,
            ts TEXT NOT NULL,
            source TEXT NOT NULL,
            type TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            urgency INTEGER NOT NULL DEFAULT 0,
            handled INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS notifications (
            id TEXT PRIMARY KEY,
            ts TEXT NOT NULL,
            channel TEXT NOT NULL,
            urgency INTEGER NOT NULL,
            message TEXT NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'sent',
            acked_at TEXT,
            too_noisy INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS llm_calls (
            id TEXT PRIMARY KEY,
            ts TEXT NOT NULL,
            role TEXT NOT NULL,
            model TEXT NOT NULL,
            tokens_in INTEGER NOT NULL DEFAULT 0,
            tokens_out INTEGER NOT NULL DEFAULT 0,
            cost REAL NOT NULL DEFAULT 0.0,
            latency_ms REAL NOT NULL DEFAULT 0.0
        );

        CREATE TABLE IF NOT EXISTS chat_messages (
            id TEXT PRIMARY KEY,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            created_at TEXT NOT NULL,
            usage_json TEXT,
            tools_json TEXT NOT NULL DEFAULT '[]'
        );

        CREATE TABLE IF NOT EXISTS approvals (
            id TEXT PRIMARY KEY,
            tool_name TEXT NOT NULL,
            description TEXT NOT NULL,
            args_json TEXT NOT NULL DEFAULT '{}',
            risk INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending'
        );

        CREATE TABLE IF NOT EXISTS onboarding_answers (
            module_id TEXT NOT NULL,
            question_id TEXT NOT NULL,
            field_key TEXT NOT NULL,
            answer TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (module_id, question_id)
        );

        CREATE INDEX IF NOT EXISTS idx_facts_category ON facts(category);
        CREATE INDEX IF NOT EXISTS idx_facts_sensitivity ON facts(sensitivity);
        CREATE INDEX IF NOT EXISTS idx_facts_created_at ON facts(created_at);
        CREATE INDEX IF NOT EXISTS idx_facts_superseded ON facts(superseded_by);
        CREATE INDEX IF NOT EXISTS idx_episodes_ts ON episodes(ts);
        CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts);
        CREATE INDEX IF NOT EXISTS idx_events_handled ON events(handled);
        CREATE INDEX IF NOT EXISTS idx_notifications_ts ON notifications(ts);
        CREATE INDEX IF NOT EXISTS idx_llm_calls_ts ON llm_calls(ts);
        CREATE INDEX IF NOT EXISTS idx_chat_messages_ts ON chat_messages(created_at);
        """,
    ),
    (
        2,
        """
        ALTER TABLE facts ADD COLUMN use_count INTEGER NOT NULL DEFAULT 0;
        ALTER TABLE facts ADD COLUMN embedding_json TEXT NOT NULL DEFAULT '[]';
        ALTER TABLE episodes ADD COLUMN embedding_json TEXT NOT NULL DEFAULT '[]';
        ALTER TABLE people ADD COLUMN is_vip INTEGER NOT NULL DEFAULT 0;
        ALTER TABLE notifications ADD COLUMN dedup_key TEXT;
        ALTER TABLE events ADD COLUMN dedup_key TEXT;
        ALTER TABLE llm_calls ADD COLUMN provider TEXT NOT NULL DEFAULT '';
        ALTER TABLE llm_calls ADD COLUMN cached_tokens INTEGER NOT NULL DEFAULT 0;

        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value_json TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """,
    ),
    (
        3,
        """
        ALTER TABLE approvals ADD COLUMN delivered_channels TEXT NOT NULL DEFAULT '';
        ALTER TABLE approvals ADD COLUMN answered_via TEXT;

        CREATE TABLE IF NOT EXISTS notification_orders (
            id TEXT PRIMARY KEY,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            source_glob TEXT NOT NULL DEFAULT '*',
            event_type_glob TEXT NOT NULL DEFAULT '*',
            filter_json TEXT NOT NULL DEFAULT '{}',
            text_match TEXT,
            min_urgency INTEGER NOT NULL DEFAULT 1,
            channels_json TEXT NOT NULL DEFAULT '[]',
            message_template TEXT NOT NULL DEFAULT '{summary}',
            expires_at TEXT,
            max_fires INTEGER,
            fired_count INTEGER NOT NULL DEFAULT 0,
            last_fired_at TEXT,
            active INTEGER NOT NULL DEFAULT 1,
            origin TEXT NOT NULL DEFAULT 'user',
            note TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_orders_active ON notification_orders(active);

        CREATE TABLE IF NOT EXISTS notification_attempts (
            id TEXT PRIMARY KEY,
            notification_id TEXT NOT NULL,
            approval_id TEXT,
            order_id TEXT,
            channel TEXT NOT NULL,
            target TEXT NOT NULL,
            ts TEXT NOT NULL,
            status TEXT NOT NULL,
            error TEXT,
            external_id TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_attempts_notif ON notification_attempts(notification_id);
        CREATE INDEX IF NOT EXISTS idx_attempts_approval ON notification_attempts(approval_id);
        """,
    ),
    (
        4,
        """
        CREATE TABLE IF NOT EXISTS autonomous_tasks (
            id TEXT PRIMARY KEY,
            goal TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'queued',
            iterations INTEGER NOT NULL DEFAULT 0,
            max_iterations INTEGER NOT NULL DEFAULT 30,
            tokens_used INTEGER NOT NULL DEFAULT 0,
            cost_usd REAL NOT NULL DEFAULT 0.0,
            current_step TEXT NOT NULL DEFAULT '',
            result_summary TEXT NOT NULL DEFAULT '',
            error TEXT,
            notify_on_finish INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            started_at TEXT,
            finished_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_auto_tasks_status ON autonomous_tasks(status, created_at);

        CREATE TABLE IF NOT EXISTS autonomy_audit (
            id TEXT PRIMARY KEY,
            ts TEXT NOT NULL,
            task_id TEXT,
            tool_name TEXT NOT NULL,
            risk INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL,
            target TEXT NOT NULL DEFAULT '',
            summary TEXT NOT NULL DEFAULT '',
            error TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_auto_audit_ts ON autonomy_audit(ts DESC);
        """,
    ),
    (
        5,
        """
        CREATE TABLE IF NOT EXISTS goals (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            goal TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'planning',
            success_criteria_json TEXT NOT NULL DEFAULT '[]',
            verified_criteria_json TEXT NOT NULL DEFAULT '[]',
            orchestrator_model TEXT NOT NULL DEFAULT 'gemini-4-argon',
            allowed_models_json TEXT NOT NULL DEFAULT '[]',
            tokens_used INTEGER NOT NULL DEFAULT 0,
            cost_usd REAL NOT NULL DEFAULT 0.0,
            max_cost_usd REAL NOT NULL DEFAULT 1.5,
            progress_pct INTEGER NOT NULL DEFAULT 0,
            current_phase TEXT NOT NULL DEFAULT 'Planification',
            final_summary TEXT NOT NULL DEFAULT '',
            pause_reason TEXT,
            notify_on_finish INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            finished_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_goals_status_created ON goals(status, created_at DESC);

        CREATE TABLE IF NOT EXISTS goal_subtasks (
            id TEXT PRIMARY KEY,
            goal_id TEXT NOT NULL,
            title TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            instructions TEXT NOT NULL DEFAULT '',
            role_profile TEXT NOT NULL DEFAULT 'general',
            assigned_model TEXT NOT NULL DEFAULT 'deepseek/deepseek-v4.1-flash-1017',
            depends_on_json TEXT NOT NULL DEFAULT '[]',
            status TEXT NOT NULL DEFAULT 'pending',
            attempt INTEGER NOT NULL DEFAULT 0,
            max_attempts INTEGER NOT NULL DEFAULT 3,
            result TEXT NOT NULL DEFAULT '',
            error TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(goal_id) REFERENCES goals(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_goal_subtasks_goal ON goal_subtasks(goal_id, created_at);

        CREATE TABLE IF NOT EXISTS subagent_runs (
            id TEXT PRIMARY KEY,
            goal_id TEXT NOT NULL,
            subtask_id TEXT NOT NULL,
            model TEXT NOT NULL,
            provider TEXT NOT NULL DEFAULT '',
            role_profile TEXT NOT NULL DEFAULT 'general',
            status TEXT NOT NULL DEFAULT 'running',
            iterations INTEGER NOT NULL DEFAULT 0,
            max_iterations INTEGER NOT NULL DEFAULT 20,
            tokens_in INTEGER NOT NULL DEFAULT 0,
            tokens_out INTEGER NOT NULL DEFAULT 0,
            cost_usd REAL NOT NULL DEFAULT 0.0,
            last_tool TEXT NOT NULL DEFAULT '',
            last_heartbeat_at TEXT NOT NULL DEFAULT '',
            error TEXT,
            result_summary TEXT NOT NULL DEFAULT '',
            started_at TEXT NOT NULL,
            finished_at TEXT,
            FOREIGN KEY(goal_id) REFERENCES goals(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_subagent_runs_goal ON subagent_runs(goal_id, started_at);

        CREATE TABLE IF NOT EXISTS goal_events (
            id TEXT PRIMARY KEY,
            goal_id TEXT NOT NULL,
            ts TEXT NOT NULL,
            kind TEXT NOT NULL,
            subtask_id TEXT,
            run_id TEXT,
            message TEXT NOT NULL,
            metadata_json TEXT NOT NULL DEFAULT '{}',
            FOREIGN KEY(goal_id) REFERENCES goals(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_goal_events_goal_ts ON goal_events(goal_id, ts DESC);
        """,
    ),
    (
        6,
        """
        ALTER TABLE goals ADD COLUMN wake_at TEXT;
        ALTER TABLE goals ADD COLUMN sleep_reason TEXT;
        ALTER TABLE goals ADD COLUMN pivot_count INTEGER NOT NULL DEFAULT 0;
        ALTER TABLE goals ADD COLUMN autonomy_scope_json TEXT;
        ALTER TABLE goals ADD COLUMN revenue_oracle_json TEXT;
        ALTER TABLE goals ADD COLUMN pending_secret_request_json TEXT;
        """,
    ),
    (
        7,
        """
        ALTER TABLE goals ADD COLUMN mission_config_json TEXT;
        """,
    ),
    (
        8,
        """
        CREATE TABLE IF NOT EXISTS ventures (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            venture_type TEXT NOT NULL DEFAULT 'micro_saas',
            status TEXT NOT NULL DEFAULT 'ideating',
            goal_id TEXT,
            thesis TEXT NOT NULL DEFAULT '',
            allocated_llm_budget_usd REAL NOT NULL DEFAULT 5.0,
            allocated_spend_eur REAL NOT NULL DEFAULT 0.0,
            llm_cost_usd REAL NOT NULL DEFAULT 0.0,
            revenue_eur REAL NOT NULL DEFAULT 0.0,
            visitors INTEGER NOT NULL DEFAULT 0,
            paid_orders INTEGER NOT NULL DEFAULT 0,
            pivot_count INTEGER NOT NULL DEFAULT 0,
            kill_reason TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            last_evaluated_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_ventures_status ON ventures(status, updated_at DESC);
        CREATE INDEX IF NOT EXISTS idx_ventures_goal ON ventures(goal_id);

        CREATE TABLE IF NOT EXISTS ceo_decisions (
            id TEXT PRIMARY KEY,
            venture_id TEXT,
            action TEXT NOT NULL,
            rationale TEXT NOT NULL,
            metrics_snapshot_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_ceo_decisions_created ON ceo_decisions(created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_ceo_decisions_venture ON ceo_decisions(venture_id, created_at DESC);
        """,
    ),
    (
        9,
        """
        ALTER TABLE ventures ADD COLUMN last_pivoted_at TEXT;
        """,
    ),
    (
        10,
        """
        CREATE TABLE IF NOT EXISTS entities (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            type TEXT NOT NULL DEFAULT 'sujet',
            aliases_json TEXT NOT NULL DEFAULT '[]',
            summary TEXT NOT NULL DEFAULT '',
            sensitivity TEXT NOT NULL DEFAULT 'normal',
            importance REAL NOT NULL DEFAULT 0.5,
            mention_count INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            last_seen_at TEXT,
            merged_into TEXT,
            embedding BLOB,
            embedding_json TEXT NOT NULL DEFAULT '[]'
        );
        CREATE INDEX IF NOT EXISTS idx_entities_type ON entities(type);
        CREATE INDEX IF NOT EXISTS idx_entities_merged ON entities(merged_into);

        CREATE TABLE IF NOT EXISTS entity_links (
            id TEXT PRIMARY KEY,
            src_entity_id TEXT NOT NULL,
            dst_entity_id TEXT NOT NULL,
            relation TEXT NOT NULL,
            weight REAL NOT NULL DEFAULT 1.0,
            fact_id TEXT,
            created_at TEXT NOT NULL,
            archived_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_entity_links_src ON entity_links(src_entity_id);
        CREATE INDEX IF NOT EXISTS idx_entity_links_dst ON entity_links(dst_entity_id);

        ALTER TABLE facts ADD COLUMN entity_id TEXT;
        ALTER TABLE facts ADD COLUMN importance REAL NOT NULL DEFAULT 0.5;
        ALTER TABLE facts ADD COLUMN valid_from TEXT;
        ALTER TABLE facts ADD COLUMN archived_reason TEXT;
        CREATE INDEX IF NOT EXISTS idx_facts_entity ON facts(entity_id);

        ALTER TABLE people ADD COLUMN entity_id TEXT;
        """,
    ),
    (
        11,
        """
        CREATE TABLE IF NOT EXISTS tiktok_runs (
            id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            status TEXT NOT NULL,
            created_at TEXT NOT NULL,
            data_json TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_tiktok_runs_project
            ON tiktok_runs(project_id, created_at DESC);

        CREATE TABLE IF NOT EXISTS tiktok_schedules (
            project_id TEXT PRIMARY KEY,
            data_json TEXT NOT NULL
        );
        """,
    ),
    (
        12,
        """
        ALTER TABLE approvals ADD COLUMN task_id TEXT;
        ALTER TABLE approvals ADD COLUMN decided_at TEXT;
        ALTER TABLE approvals ADD COLUMN metadata_json TEXT NOT NULL DEFAULT '{}';

        ALTER TABLE goal_subtasks ADD COLUMN done_when TEXT NOT NULL DEFAULT '';
        ALTER TABLE goal_subtasks ADD COLUMN handoff_json TEXT;

        CREATE TABLE IF NOT EXISTS eval_runs (
            id TEXT PRIMARY KEY,
            run_at TEXT NOT NULL,
            total INTEGER NOT NULL,
            passed INTEGER NOT NULL,
            failed INTEGER NOT NULL,
            duration_ms REAL NOT NULL DEFAULT 0.0,
            git_commit TEXT NOT NULL DEFAULT '',
            report_json TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_eval_runs_at ON eval_runs(run_at DESC);

        CREATE TABLE IF NOT EXISTS human_edits (
            id TEXT PRIMARY KEY,
            ts TEXT NOT NULL,
            goal_id TEXT,
            subtask_id TEXT,
            role_profile TEXT NOT NULL DEFAULT '',
            artifact_path TEXT NOT NULL DEFAULT '',
            before_text TEXT NOT NULL DEFAULT '',
            after_text TEXT NOT NULL DEFAULT '',
            diff_summary TEXT NOT NULL DEFAULT '',
            note TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_human_edits_ts ON human_edits(ts DESC);

        CREATE TABLE IF NOT EXISTS audit_proposals (
            id TEXT PRIMARY KEY,
            cycle_id TEXT NOT NULL,
            created_at TEXT NOT NULL,
            title TEXT NOT NULL,
            evidence TEXT NOT NULL,
            target_files_json TEXT NOT NULL DEFAULT '[]',
            risk TEXT NOT NULL DEFAULT 'low',
            diff_hint TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending',
            decided_at TEXT,
            backup_ref TEXT,
            eval_run_id TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_audit_proposals_cycle
            ON audit_proposals(cycle_id, created_at DESC);
        """,
    ),
]


class MemoryDatabase:
    """Gestionnaire SQLite chiffre (optionnel) et migrations JARVIS 2.0."""

    def __init__(self, db_path: str | Path, encryption_key: str | None = None) -> None:
        self.db_path = Path(db_path)
        if not self.db_path.parent.exists():
            # Dossier de donnees cree par Jarvis : reserve au proprietaire.
            self.db_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.encryption_key = encryption_key
        self.vec_enabled = False
        self._vec_checked = False
        self._wal_initialized = False
        self._precreate_private_db()
        self.migrate()
        self.secure_file_permissions()

    def _precreate_private_db(self) -> None:
        """Cree la base vide en 0600 : SQLite reprend ces droits pour -wal et -shm."""
        if self.db_path.exists() or self.db_path.is_symlink():
            return
        try:
            fd = os.open(
                str(self.db_path),
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
                0o600,
            )
            os.close(fd)
        except OSError:
            # Course avec un autre processus ou dossier en lecture seule : SQLite tranchera.
            pass

    def secure_file_permissions(self) -> None:
        """Retire les droits groupe/autres sur la base et ses journaux (installations existantes)."""
        if os.name == "nt":
            return
        for suffix in ("", "-wal", "-shm"):
            path = self.db_path.with_name(self.db_path.name + suffix)
            try:
                if path.is_file() and not path.is_symlink():
                    if path.stat().st_mode & 0o077:
                        os.chmod(path, 0o600)
            except OSError:
                continue

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn: sqlite3.Connection | None = None
        if self.encryption_key:
            try:
                import sqlcipher3  # type: ignore[import-not-found]
            except ImportError as exc:
                # Echec ferme : ouvrir en clair une base censee etre chiffree creerait ou
                # modifierait une base lisible par quiconque accede au fichier.
                raise RuntimeError(
                    "Cle de chiffrement SQLite definie mais sqlcipher3 absent : "
                    "ouverture refusee (installe sqlcipher3 ou retire la cle)."
                ) from exc
            conn = sqlcipher3.connect(str(self.db_path), timeout=10.0)
            escaped_key = self.encryption_key.replace("'", "''")
            conn.execute(f"PRAGMA key = '{escaped_key}'")
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
        if conn is None:
            conn = sqlite3.connect(str(self.db_path), timeout=10.0)
            conn.row_factory = sqlite3.Row
            if not self._wal_initialized:
                conn.execute("PRAGMA journal_mode = WAL")
                self._wal_initialized = True
            conn.execute("PRAGMA foreign_keys = ON")
            if not self._vec_checked or self.vec_enabled:
                self._try_load_sqlite_vec(conn)
                self._vec_checked = True
        try:
            yield conn
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            raise
        finally:
            conn.close()

    def _try_load_sqlite_vec(self, conn: sqlite3.Connection) -> None:
        try:
            import sqlite_vec  # type: ignore[import-not-found]

            conn.enable_load_extension(True)
            sqlite_vec.load(conn)
            conn.enable_load_extension(False)
            self.vec_enabled = True
        except Exception:
            self.vec_enabled = False

    @staticmethod
    def _split_sql_statements(sql_script: str) -> list[str]:
        statements: list[str] = []
        buf: list[str] = []
        for line in sql_script.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("--"):
                continue
            buf.append(line)
            if stripped.endswith(";"):
                stmt = "\n".join(buf).strip()
                if stmt:
                    statements.append(stmt)
                buf = []
        tail = "\n".join(buf).strip()
        if tail:
            statements.append(tail)
        return statements

    def migrate(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    applied_at TEXT NOT NULL
                )
                """
            )
            rows = conn.execute("SELECT version FROM schema_migrations").fetchall()
            applied = {int(r["version"]) for r in rows}
            for version, sql_script in MIGRATIONS:
                if version not in applied:
                    for stmt in self._split_sql_statements(sql_script):
                        try:
                            conn.execute(stmt)
                        except sqlite3.OperationalError as exc:
                            # Rendre les ALTER TABLE ADD COLUMN idempotents en cas de reprise
                            if "duplicate column name" in str(exc).lower():
                                continue
                            raise
                    conn.execute(
                        "INSERT OR IGNORE INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                        (version, utc_now_iso()),
                    )
                    conn.commit()
            if self.vec_enabled:
                conn.execute(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS vec_facts USING vec0(fact_id TEXT PRIMARY KEY, embedding FLOAT[128])"
                )
                conn.execute(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS vec_episodes USING vec0(episode_id TEXT PRIMARY KEY, embedding FLOAT[128])"
                )
                conn.commit()

    def table_names(self) -> set[str]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')"
            ).fetchall()
        return {str(r["name"]) for r in rows}

    @property
    def schema_version(self) -> int:
        with self._connect() as conn:
            row = conn.execute("SELECT MAX(version) AS v FROM schema_migrations").fetchone()
            return int(row["v"] or 0) if row else 0

    def get_setting(self, key: str, default: str | None = None) -> str | None:
        with self._connect() as conn:
            row = conn.execute("SELECT value_json FROM settings WHERE key = ?", (key,)).fetchone()
        return str(row["value_json"]) if row else default

    def set_setting(self, key: str, value_json: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO settings (key, value_json, updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, "
                "updated_at = excluded.updated_at",
                (key, value_json, utc_now_iso()),
            )
            conn.commit()

    # === Facts ===

    def create_fact(self, payload: FactCreate, embedding: list[float] | None = None) -> FactRecord:
        now = utc_now_iso()
        fact_id = f"fact_{uuid.uuid4().hex[:12]}"
        vec = embedding or _deterministic_text_embedding(payload.text)
        blob = _pack_vector(vec)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO facts (
                    id, subject, predicate, object, text, category,
                    confidence, source, sensitivity, created_at, updated_at, embedding, embedding_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    fact_id,
                    payload.subject,
                    payload.predicate,
                    payload.object,
                    payload.text,
                    payload.category,
                    payload.confidence,
                    payload.source,
                    payload.sensitivity,
                    now,
                    now,
                    blob,
                    json.dumps(vec),
                ),
            )
            if self.vec_enabled:
                conn.execute(
                    "INSERT OR REPLACE INTO vec_facts (fact_id, embedding) VALUES (?, ?)",
                    (fact_id, json.dumps(vec)),
                )
            conn.commit()
        return self.get_fact(fact_id)  # type: ignore[return-value]

    def get_fact(self, fact_id: str) -> FactRecord | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM facts WHERE id = ?", (fact_id,)).fetchone()
        return self._row_to_fact(row) if row else None

    def list_facts(
        self,
        query: str | None = None,
        category: str | None = None,
        sensitivity: SensitivityLevel | None = None,
        include_superseded: bool = False,
        limit: int = 100,
    ) -> list[FactRecord]:
        clauses: list[str] = []
        params: list[Any] = []
        if not include_superseded:
            clauses.append("superseded_by IS NULL")
        if category:
            clauses.append("category = ?")
            params.append(category)
        if sensitivity:
            sens_variants = {
                "prive": ("prive", "privé"),
                "privé": ("prive", "privé"),
                "tres_prive": ("tres_prive", "très privé"),
                "très privé": ("tres_prive", "très privé"),
            }.get(str(sensitivity), (str(sensitivity),))
            placeholders = ", ".join("?" for _ in sens_variants)
            clauses.append(f"sensitivity IN ({placeholders})")
            params.extend(sens_variants)
        if query:
            clauses.append("(LOWER(text) LIKE ? OR LOWER(subject) LIKE ? OR LOWER(object) LIKE ?)")
            like = f"%{query.lower()}%"
            params.extend([like, like, like])
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM facts {where_sql} ORDER BY updated_at DESC LIMIT ?",  # nosec B608
                tuple(params),
            ).fetchall()
        return [self._row_to_fact(r) for r in rows]

    def search_facts_hybrid(
        self, query: str, limit: int = 10, *, include_highly_private: bool = False
    ) -> list[FactRecord]:
        """Combine correspondance textuelle et similarite cosinus sur les embeddings locaux."""
        query_vec = _deterministic_text_embedding(query)
        q_tokens = {tok for tok in query.lower().split() if len(tok) > 1}
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM facts WHERE superseded_by IS NULL").fetchall()
        scored: list[tuple[float, FactRecord]] = []
        for row in rows:
            fact = self._row_to_fact(row)
            if not include_highly_private and str(fact.sensitivity) in {"très privé", "tres_prive"}:
                continue
            text_lower = f"{fact.subject} {fact.predicate} {fact.object} {fact.text}".lower()
            lexical_hits = sum(1 for tok in q_tokens if tok in text_lower)
            lexical_score = lexical_hits / max(1, len(q_tokens))
            vec_score = 0.0
            if row["embedding"]:
                vec_score = _cosine_similarity(query_vec, _unpack_vector(row["embedding"]))
            total = (0.65 * lexical_score) + (0.35 * vec_score)
            if lexical_hits > 0 or vec_score > 0.35:
                scored.append((total, fact))
        scored.sort(key=lambda item: item[0], reverse=True)
        return [item[1] for item in scored[:limit]]

    def update_fact(self, fact_id: str, patch: FactUpdate) -> FactRecord | None:
        existing = self.get_fact(fact_id)
        if not existing:
            return None
        new_text = patch.text if patch.text is not None else existing.text
        new_cat = patch.category if patch.category is not None else existing.category
        new_conf = patch.confidence if patch.confidence is not None else existing.confidence
        new_sens = patch.sensitivity if patch.sensitivity is not None else existing.sensitivity
        new_sup = patch.superseded_by if patch.superseded_by is not None else existing.superseded_by
        now = utc_now_iso()
        vec = _deterministic_text_embedding(new_text)
        blob = _pack_vector(vec)
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE facts
                SET text = ?, category = ?, confidence = ?, sensitivity = ?,
                    superseded_by = ?, updated_at = ?, embedding = ?, embedding_json = ?
                WHERE id = ?
                """,
                (
                    new_text,
                    new_cat,
                    new_conf,
                    new_sens,
                    new_sup,
                    now,
                    blob,
                    json.dumps(vec),
                    fact_id,
                ),
            )
            conn.commit()
        return self.get_fact(fact_id)

    def delete_fact(self, fact_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM facts WHERE id = ?", (fact_id,))
            conn.commit()
            return cur.rowcount > 0

    def weakest_facts(self, limit: int = 10) -> list[FactRecord]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM facts
                WHERE superseded_by IS NULL
                ORDER BY confidence ASC, updated_at ASC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [self._row_to_fact(r) for r in rows]

    @staticmethod
    def _row_to_fact(row: sqlite3.Row) -> FactRecord:
        raw_sens = str(row["sensitivity"] or "normal")
        sens_map = {"prive": "privé", "tres_prive": "très privé"}
        sens_val = sens_map.get(raw_sens, raw_sens)
        return FactRecord(
            id=str(row["id"]),
            subject=str(row["subject"]),
            predicate=str(row["predicate"]),
            object=str(row["object"]),
            text=str(row["text"]),
            category=str(row["category"]),
            confidence=float(row["confidence"]),
            source=str(row["source"]),
            sensitivity=sens_val,  # type: ignore[arg-type]
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
            last_used_at=row["last_used_at"],
            superseded_by=row["superseded_by"],
        )

    # === Episodes ===

    def add_episode(self, kind: str, channel: str, summary: str, raw_ref: str | None = None) -> str:
        ep_id = f"ep_{uuid.uuid4().hex[:12]}"
        ts = utc_now_iso()
        vec = _deterministic_text_embedding(summary)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO episodes (id, ts, kind, channel, summary, raw_ref, embedding)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (ep_id, ts, kind, channel, summary, raw_ref, _pack_vector(vec)),
            )
            conn.commit()
        return ep_id

    # === People ===

    def upsert_person(
        self,
        name: str,
        relation: str,
        birthday: str | None = None,
        contact_ref: str | None = None,
        notes: str | None = None,
        person_id: str | None = None,
    ) -> PersonRecord:
        now = utc_now_iso()
        pid = person_id or f"pers_{uuid.uuid4().hex[:12]}"
        effective_notes = notes or ""
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT id, created_at, notes FROM people WHERE LOWER(name) = LOWER(?)", (name,)
            ).fetchone()
            if existing:
                pid = str(existing["id"])
                effective_notes = notes if notes is not None else str(existing["notes"] or "")
                conn.execute(
                    """
                    UPDATE people
                    SET relation = ?, birthday = COALESCE(?, birthday),
                        contact_ref = COALESCE(?, contact_ref), notes = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (relation, birthday, contact_ref, effective_notes, now, pid),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO people (id, name, relation, birthday, contact_ref, notes, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (pid, name, relation, birthday, contact_ref, effective_notes, now, now),
                )
            conn.commit()
        return PersonRecord(
            id=pid,
            name=name,
            relation=relation,
            birthday=birthday,
            contact_ref=contact_ref,
            notes=effective_notes,
        )

    def list_people(self) -> list[PersonRecord]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM people ORDER BY name ASC").fetchall()
        return [
            PersonRecord(
                id=str(r["id"]),
                name=str(r["name"]),
                relation=str(r["relation"]),
                birthday=r["birthday"],
                contact_ref=r["contact_ref"],
                notes=str(r["notes"]),
            )
            for r in rows
        ]

    def delete_person(self, person_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM people WHERE id = ?", (person_id,))
            conn.commit()
            return cur.rowcount > 0

    # === Events & Notifications ===

    def add_event(
        self, source: str, event_type: str, payload: dict[str, Any], urgency: int = 0
    ) -> str:
        evt_id = f"evt_{uuid.uuid4().hex[:12]}"
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO events (id, ts, source, type, payload_json, urgency, handled)
                VALUES (?, ?, ?, ?, ?, ?, 0)
                """,
                (evt_id, utc_now_iso(), source, event_type, json.dumps(payload), urgency),
            )
            conn.commit()
        return evt_id

    def add_notification(
        self, channel: str, urgency: int, message: str, reason: str = ""
    ) -> AlertRecord:
        nid = f"alert_{uuid.uuid4().hex[:12]}"
        ts = utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO notifications (id, ts, channel, urgency, message, reason, status)
                VALUES (?, ?, ?, ?, ?, ?, 'sent')
                """,
                (nid, ts, channel, urgency, message, reason),
            )
            conn.commit()
        return AlertRecord(
            id=nid,
            ts=ts,
            channel=channel,
            urgency=urgency,  # type: ignore[arg-type]
            message=message,
            reason=reason,
            status="sent",
            acked_at=None,
        )

    def insert_notification(self, record: Any) -> None:
        channel = getattr(record, "channel", "")
        urgency = int(getattr(record, "urgency", 0))
        message = str(getattr(record, "message", ""))
        reason = str(getattr(record, "reason", ""))
        raw_status = str(getattr(record, "status", "sent"))
        status = raw_status if raw_status in {"sent", "acked", "too_noisy"} else "sent"
        dedup_key = getattr(record, "dedup_key", None)
        acked_at = getattr(record, "acked_at", None)
        nid = getattr(record, "id", None) or f"alert_{uuid.uuid4().hex[:12]}"
        ts = getattr(record, "ts", None) or utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO notifications (id, ts, channel, urgency, message, reason, status, dedup_key, acked_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    channel = excluded.channel,
                    urgency = excluded.urgency,
                    message = excluded.message,
                    reason = excluded.reason,
                    status = excluded.status,
                    dedup_key = COALESCE(excluded.dedup_key, notifications.dedup_key),
                    acked_at = COALESCE(excluded.acked_at, notifications.acked_at)
                """,
                (nid, ts, channel, urgency, message, reason, status, dedup_key, acked_at),
            )
            conn.commit()

    def list_alerts(self, limit: int = 50) -> list[AlertRecord]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM notifications ORDER BY ts DESC LIMIT ?", (limit,)
            ).fetchall()
        return [
            AlertRecord(
                id=str(r["id"]),
                ts=str(r["ts"]),
                channel=str(r["channel"]),
                urgency=int(r["urgency"]),  # type: ignore[arg-type]
                message=str(r["message"]),
                reason=str(r["reason"]),
                status=r["status"] if r["status"] in {"sent", "acked", "too_noisy"} else "sent",
                acked_at=r["acked_at"],
            )
            for r in rows
        ]

    def ack_alert(self, alert_id: str, too_noisy: bool = False) -> AlertRecord | None:
        status = "too_noisy" if too_noisy else "acked"
        now = utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE notifications
                SET status = ?, acked_at = ?, too_noisy = ?
                WHERE id = ?
                """,
                (status, now, 1 if too_noisy else 0, alert_id),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM notifications WHERE id = ?", (alert_id,)).fetchone()
        if not row:
            return None
        return AlertRecord(
            id=str(row["id"]),
            ts=str(row["ts"]),
            channel=str(row["channel"]),
            urgency=int(row["urgency"]),  # type: ignore[arg-type]
            message=str(row["message"]),
            reason=str(row["reason"]),
            status=row["status"],
            acked_at=row["acked_at"],
        )

    # === LLM Calls & Usage ===

    def log_llm_call(
        self,
        role: str,
        model: str,
        tokens_in: int,
        tokens_out: int,
        cost: float,
        latency_ms: float = 0.0,
    ) -> str:
        cid = f"llm_{uuid.uuid4().hex[:12]}"
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO llm_calls (id, ts, role, model, tokens_in, tokens_out, cost, latency_ms)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (cid, utc_now_iso(), role, model, tokens_in, tokens_out, cost, latency_ms),
            )
            conn.commit()
        return cid

    def daily_usage(self, days: int = 14) -> list[DailyUsageItem]:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=max(1, int(days)))).isoformat()
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT substr(ts, 1, 10) AS day, model,
                       COUNT(*) AS calls,
                       COALESCE(SUM(tokens_in), 0) AS tokens_in,
                       COALESCE(SUM(tokens_out), 0) AS tokens_out,
                       COALESCE(SUM(cost), 0.0) AS cost
                FROM llm_calls
                WHERE ts >= ?
                GROUP BY day, model
                ORDER BY day DESC
                LIMIT ?
                """,
                (cutoff, max(1, int(days)) * 20),
            ).fetchall()
        return [
            DailyUsageItem(
                date=str(r["day"]),
                model=str(r["model"]),
                calls=int(r["calls"]),
                tokens_in=int(r["tokens_in"]),
                tokens_out=int(r["tokens_out"]),
                cost=float(r["cost"]),
            )
            for r in rows
        ]

    def usage_summary(
        self,
        *,
        period: str = "week",
        start_date: str | None = None,
        end_date: str | None = None,
        provider_filter: str | None = None,
    ) -> dict[str, Any]:
        """Agrège l'utilisation tokens/coûts sur day/week/month/total/custom par fournisseur et modèle."""
        now = datetime.now(timezone.utc)
        today = now.date()
        norm_period = (period or "week").strip().lower()

        if norm_period == "day":
            range_start = today
            range_end = today
        elif norm_period == "month":
            range_start = today.replace(day=1)
            range_end = today
        elif norm_period == "custom" and start_date:
            try:
                range_start = datetime.strptime(start_date[:10], "%Y-%m-%d").date()
            except ValueError:
                range_start = today - timedelta(days=6)
            try:
                range_end = (
                    datetime.strptime(end_date[:10], "%Y-%m-%d").date() if end_date else today
                )
            except ValueError:
                range_end = today
            if range_end < range_start:
                range_start, range_end = range_end, range_start
        elif norm_period == "total":
            range_start = None
            range_end = today
        else:
            norm_period = "week"
            range_start = today - timedelta(days=6)
            range_end = today

        def _norm_provider(raw_prov: str, model_name: str) -> str:
            p = (raw_prov or "").strip().lower()
            m = (model_name or "").strip().lower()
            if p in ("gemini", "vertex", "vertexai", "google") or (not p and "gemini" in m):
                return "vertex"
            if p == "openrouter" or (not p and "/" in m):
                return "openrouter"
            if p:
                return p
            return "ollama" if (":" in m or m.startswith("qwen")) else "vertex"

        def _provider_label(pid: str) -> str:
            labels = {
                "vertex": "Vertex",
                "openrouter": "OpenRouter",
                "ollama": "Ollama",
                "anthropic": "Anthropic",
                "openai": "OpenAI",
            }
            return labels.get(pid, pid.replace("_", " ").title())

        with self._connect() as conn:
            all_rows = conn.execute(
                """
                SELECT substr(ts, 1, 10) AS day, provider, model,
                       COUNT(*) AS calls,
                       COALESCE(SUM(tokens_in), 0) AS tokens_in,
                       COALESCE(SUM(tokens_out), 0) AS tokens_out,
                       COALESCE(SUM(cached_tokens), 0) AS cached_tokens,
                       COALESCE(SUM(cost), 0.0) AS cost
                FROM llm_calls
                GROUP BY day, provider, model
                ORDER BY day DESC
                """
            ).fetchall()

        all_days_set: set[str] = set()
        tokens_7d = 0
        tokens_30d = 0
        total_calls_all = 0
        total_tokens_all = 0
        cutoff_7d = (today - timedelta(days=6)).isoformat()
        cutoff_30d = (today - timedelta(days=29)).isoformat()
        heatmap_cutoff = (today - timedelta(days=111)).isoformat()
        heatmap_days: dict[str, dict[str, int]] = {}

        start_iso = range_start.isoformat() if range_start else None
        end_iso = range_end.isoformat() if range_end else None

        provider_acc: dict[str, dict[str, Any]] = {}
        daily_acc: dict[str, dict[str, Any]] = {}
        model_acc: dict[tuple[str, str], dict[str, Any]] = {}

        norm_filter = (provider_filter or "").strip().lower()
        if norm_filter in ("", "all"):
            norm_filter = ""

        for r in all_rows:
            day = str(r["day"])
            prov_id = _norm_provider(str(r["provider"] or ""), str(r["model"] or ""))
            model_id = str(r["model"] or "")
            calls = int(r["calls"] or 0)
            tin = int(r["tokens_in"] or 0)
            tout = int(r["tokens_out"] or 0)
            tcached = int(r["cached_tokens"] or 0)
            cost = float(r["cost"] or 0.0)
            tot = tin + tout

            all_days_set.add(day)
            total_calls_all += calls
            total_tokens_all += tot
            if day >= cutoff_7d:
                tokens_7d += tot
            if day >= cutoff_30d:
                tokens_30d += tot
            if day >= heatmap_cutoff:
                hm = heatmap_days.setdefault(day, {"tokens": 0, "calls": 0})
                hm["tokens"] += tot
                hm["calls"] += calls

            in_range = (start_iso is None or day >= start_iso) and (
                end_iso is None or day <= end_iso
            )
            if not in_range:
                continue

            p_entry = provider_acc.setdefault(
                prov_id,
                {
                    "id": prov_id,
                    "label": _provider_label(prov_id),
                    "tokens": 0,
                    "cost_usd": 0.0,
                    "calls": 0,
                    "models": set(),
                },
            )
            p_entry["tokens"] += tot
            p_entry["cost_usd"] += cost
            p_entry["calls"] += calls
            if model_id:
                p_entry["models"].add(model_id)

            if norm_filter and prov_id != norm_filter:
                continue

            d_entry = daily_acc.setdefault(
                day,
                {
                    "date": day,
                    "total_tokens": 0,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "cached_tokens": 0,
                    "cost_usd": 0.0,
                    "calls": 0,
                },
            )
            d_entry["total_tokens"] += tot
            d_entry["input_tokens"] += tin
            d_entry["output_tokens"] += tout
            d_entry["cached_tokens"] += tcached
            d_entry["cost_usd"] += cost
            d_entry["calls"] += calls

            m_entry = model_acc.setdefault(
                (prov_id, model_id),
                {
                    "model": model_id,
                    "provider": prov_id,
                    "provider_label": _provider_label(prov_id),
                    "total_tokens": 0,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "cached_tokens": 0,
                    "cost_usd": 0.0,
                    "calls": 0,
                },
            )
            m_entry["total_tokens"] += tot
            m_entry["input_tokens"] += tin
            m_entry["output_tokens"] += tout
            m_entry["cached_tokens"] += tcached
            m_entry["cost_usd"] += cost
            m_entry["calls"] += calls

        all_providers_tokens = sum(p["tokens"] for p in provider_acc.values())
        providers_list = sorted(
            [
                {
                    "id": p["id"],
                    "label": p["label"],
                    "tokens": p["tokens"],
                    "pct": round((p["tokens"] / all_providers_tokens) * 100, 2)
                    if all_providers_tokens > 0
                    else 0.0,
                    "models_count": len(p["models"]),
                    "cost_usd": round(p["cost_usd"], 4),
                    "calls": p["calls"],
                }
                for p in provider_acc.values()
            ],
            key=lambda x: x["tokens"],
            reverse=True,
        )

        daily_list = sorted(daily_acc.values(), key=lambda x: x["date"], reverse=True)
        for d in daily_list:
            d["cost_usd"] = round(d["cost_usd"], 4)

        filtered_total = sum(d["total_tokens"] for d in daily_list)
        filtered_in = sum(d["input_tokens"] for d in daily_list)
        filtered_out = sum(d["output_tokens"] for d in daily_list)
        filtered_cached = sum(d["cached_tokens"] for d in daily_list)
        filtered_cost = round(sum(d["cost_usd"] for d in daily_list), 2)
        filtered_calls = sum(d["calls"] for d in daily_list)

        models_list = sorted(model_acc.values(), key=lambda x: x["total_tokens"], reverse=True)
        for m in models_list:
            m["cost_usd"] = round(m["cost_usd"], 4)
            m["pct"] = (
                round((m["total_tokens"] / filtered_total) * 100, 1) if filtered_total > 0 else 0.0
            )

        # Grille heatmap sur les 16 dernières semaines (112 jours)
        max_hm_tokens = max((v["tokens"] for v in heatmap_days.values()), default=0)
        heatmap_grid: list[dict[str, Any]] = []
        for offset in range(111, -1, -1):
            d_iso = (today - timedelta(days=offset)).isoformat()
            info = heatmap_days.get(d_iso, {"tokens": 0, "calls": 0})
            tok = info["tokens"]
            if tok <= 0 or max_hm_tokens <= 0:
                lvl = 0
            else:
                ratio = tok / max_hm_tokens
                lvl = 1 if ratio < 0.2 else 2 if ratio < 0.45 else 3 if ratio < 0.75 else 4
            heatmap_grid.append(
                {"date": d_iso, "tokens": tok, "calls": info["calls"], "level": lvl}
            )

        sorted_days = sorted(all_days_set)
        started_at = sorted_days[0] if sorted_days else today.isoformat()
        active_days = len(sorted_days)
        avg_daily = round(total_tokens_all / active_days) if active_days > 0 else 0

        eff_start = start_iso or started_at
        eff_end = end_iso or today.isoformat()

        hourly_list: list[dict[str, Any]] = []
        if start_iso is not None and start_iso == end_iso:
            hourly_buckets: dict[int, dict[str, Any]] = {
                h: {
                    "hour": h,
                    "label": f"{h:02d}h",
                    "total_tokens": 0,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "cached_tokens": 0,
                    "cost_usd": 0.0,
                    "calls": 0,
                }
                for h in range(24)
            }
            with self._connect() as conn:
                hour_rows = conn.execute(
                    """
                    SELECT substr(ts, 12, 2) AS hour_str, provider, model,
                           COUNT(*) AS calls,
                           COALESCE(SUM(tokens_in), 0) AS tokens_in,
                           COALESCE(SUM(tokens_out), 0) AS tokens_out,
                           COALESCE(SUM(cached_tokens), 0) AS cached_tokens,
                           COALESCE(SUM(cost), 0.0) AS cost
                    FROM llm_calls
                    WHERE substr(ts, 1, 10) = ?
                    GROUP BY hour_str, provider, model
                    """,
                    (start_iso,),
                ).fetchall()
            for r in hour_rows:
                prov_id = _norm_provider(str(r["provider"] or ""), str(r["model"] or ""))
                if norm_filter and prov_id != norm_filter:
                    continue
                try:
                    h_val = int(str(r["hour_str"] or "").strip())
                except ValueError:
                    continue
                if not (0 <= h_val <= 23):
                    continue
                tin = int(r["tokens_in"] or 0)
                tout = int(r["tokens_out"] or 0)
                tcached = int(r["cached_tokens"] or 0)
                cost = float(r["cost"] or 0.0)
                calls = int(r["calls"] or 0)
                bucket = hourly_buckets[h_val]
                bucket["total_tokens"] += tin + tout
                bucket["input_tokens"] += tin
                bucket["output_tokens"] += tout
                bucket["cached_tokens"] += tcached
                bucket["cost_usd"] += cost
                bucket["calls"] += calls
            for h in range(24):
                bucket = hourly_buckets[h]
                bucket["cost_usd"] = round(bucket["cost_usd"], 4)
                hourly_list.append(bucket)

        return {
            "period": norm_period,
            "start_date": eff_start,
            "end_date": eff_end,
            "active_provider": norm_filter or "all",
            "summary_cards": {
                "tokens_7d": tokens_7d,
                "tokens_30d": tokens_30d,
                "avg_daily_tokens": avg_daily,
                "total_calls": total_calls_all,
                "started_at": started_at,
                "active_days": active_days,
            },
            "total_tokens": filtered_total,
            "input_tokens": filtered_in,
            "output_tokens": filtered_out,
            "cached_tokens": filtered_cached,
            "total_cost_usd": filtered_cost,
            "total_calls": filtered_calls,
            "all_providers_models_count": len(
                {m for p in provider_acc.values() for m in p["models"]}
            ),
            "providers": providers_list,
            "top_models": models_list[:3],
            "daily_breakdown": daily_list,
            "hourly_breakdown": hourly_list,
            "model_breakdown": models_list,
            "heatmap": heatmap_grid,
        }

    # === Chat Messages & Approvals ===

    def add_message(
        self,
        role: str,
        content: str,
        usage: dict[str, Any] | None = None,
        tools: list[dict[str, Any]] | None = None,
        message_id: str | None = None,
    ) -> ChatMessage:
        mid = message_id or f"msg_{uuid.uuid4().hex[:12]}"
        now = utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO chat_messages (id, role, content, created_at, usage_json, tools_json)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    mid,
                    role,
                    content,
                    now,
                    json.dumps(usage) if usage else None,
                    json.dumps(tools or []),
                ),
            )
            conn.commit()
        return ChatMessage(
            id=mid,
            role=role,  # type: ignore[arg-type]
            content=content,
            created_at=now,
            usage=usage,  # type: ignore[arg-type]
            tools=[ToolCallRecord(**t) for t in (tools or [])],
        )

    def delete_message(self, message_id: str) -> bool:
        with self._connect() as conn:
            cursor = conn.execute("DELETE FROM chat_messages WHERE id = ?", (message_id,))
            conn.commit()
            return cursor.rowcount > 0

    def list_messages(self, limit: int = 100) -> list[ChatMessage]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM chat_messages ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        items: list[ChatMessage] = []
        for r in reversed(rows):
            usage = json.loads(r["usage_json"]) if r["usage_json"] else None
            tools = [ToolCallRecord(**t) for t in json.loads(r["tools_json"] or "[]")]
            items.append(
                ChatMessage(
                    id=str(r["id"]),
                    role=r["role"],
                    content=str(r["content"]),
                    created_at=str(r["created_at"]),
                    usage=usage,
                    tools=tools,
                )
            )
        return items

    def clear_messages(self) -> int:
        """Supprime tout l'historique des messages de conversation."""
        with self._connect() as conn:
            cursor = conn.execute("DELETE FROM chat_messages")
            conn.commit()
            return cursor.rowcount

    def get_message_tools(self, message_id: str) -> list[ToolCallRecord]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT tools_json FROM chat_messages WHERE id = ?", (message_id,)
            ).fetchone()
        if not row:
            return []
        return [ToolCallRecord(**t) for t in json.loads(row["tools_json"] or "[]")]

    @staticmethod
    def _row_to_approval_item(r: sqlite3.Row) -> ApprovalItem:
        keys = set(r.keys())
        raw_meta = r["metadata_json"] if "metadata_json" in keys else "{}"
        try:
            meta = json.loads(raw_meta or "{}")
            if not isinstance(meta, dict):
                meta = {}
        except Exception:
            meta = {}
        return ApprovalItem(
            id=str(r["id"]),
            tool_name=str(r["tool_name"]),
            description=str(r["description"]),
            args=json.loads(r["args_json"] or "{}"),
            risk=int(r["risk"]),  # type: ignore[arg-type]
            created_at=str(r["created_at"]),
            expires_at=str(r["expires_at"]),
            status=r["status"],
            task_id=r["task_id"] if "task_id" in keys else None,
            target=str(meta.get("target") or ""),
            artifact_ref=str(meta.get("artifact_ref") or ""),
            review_score=(
                int(meta["review_score"]) if meta.get("review_score") is not None else None
            ),
            reversible=bool(meta.get("reversible", True)),
            decided_at=r["decided_at"] if "decided_at" in keys else None,
        )

    def create_approval(
        self,
        tool_name: str,
        description: str,
        args: dict[str, Any],
        risk: int,
        expires_at: str,
        approval_id: str | None = None,
        *,
        task_id: str | None = None,
        target: str = "",
        artifact_ref: str = "",
        review_score: int | None = None,
        reversible: bool = True,
    ) -> ApprovalItem:
        aid = approval_id or f"appr_{uuid.uuid4().hex[:12]}"
        now = utc_now_iso()
        meta = {
            "target": target,
            "artifact_ref": artifact_ref,
            "review_score": review_score,
            "reversible": bool(reversible),
        }
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO approvals (
                    id, tool_name, description, args_json, risk, created_at, expires_at,
                    status, task_id, metadata_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)
                """,
                (
                    aid,
                    tool_name,
                    description,
                    json.dumps(args),
                    risk,
                    now,
                    expires_at,
                    task_id,
                    json.dumps(meta, ensure_ascii=False),
                ),
            )
            conn.commit()
        return ApprovalItem(
            id=aid,
            tool_name=tool_name,
            description=description,
            args=args,
            risk=risk,  # type: ignore[arg-type]
            created_at=now,
            expires_at=expires_at,
            status="pending",
            task_id=task_id,
            target=target,
            artifact_ref=artifact_ref,
            review_score=review_score,
            reversible=bool(reversible),
            decided_at=None,
        )

    def list_approvals(self, limit: int = 100) -> list[ApprovalItem]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM approvals ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [self._row_to_approval_item(r) for r in rows]

    def decide_approval(self, approval_id: str, approved: bool) -> ApprovalItem | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
            if not row:
                return None
            if row["status"] == "pending":
                try:
                    exp = datetime.fromisoformat(str(row["expires_at"]))
                    if exp.tzinfo is None:
                        exp = exp.replace(tzinfo=timezone.utc)
                    expired = datetime.now(timezone.utc) >= exp
                except ValueError:
                    expired = True
                # Une demande expiree ne peut plus devenir 'approved' en base.
                status = "expired" if expired else ("approved" if approved else "denied")
                decided_at = utc_now_iso()
                conn.execute(
                    "UPDATE approvals SET status = ?, decided_at = ? WHERE id = ? AND status = 'pending'",
                    (status, decided_at, approval_id),
                )
                conn.commit()
                row = conn.execute(
                    "SELECT * FROM approvals WHERE id = ?", (approval_id,)
                ).fetchone()
        if not row:
            return None
        return self._row_to_approval_item(row)

    # === Onboarding Answers ===

    def save_onboarding_answer(
        self, module_id: str, question_id: str, field_key: str, answer: str
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO onboarding_answers (module_id, question_id, field_key, answer, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (module_id, question_id, field_key, answer, utc_now_iso()),
            )
            conn.commit()

    def get_onboarding_answers(self) -> dict[str, dict[str, str]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM onboarding_answers").fetchall()
        result: dict[str, dict[str, str]] = {}
        for r in rows:
            result.setdefault(str(r["module_id"]), {})[str(r["field_key"])] = str(r["answer"])
        return result

    # === Export ===

    def export_all(self, wiki_dir: Path | None = None) -> MemoryExport:
        facts = self.list_facts(include_superseded=True, limit=5000)
        people = self.list_people()
        wiki_pages: list[WikiPage] = []
        if wiki_dir and wiki_dir.exists():
            wiki_root = wiki_dir.resolve()
            for md_file in sorted(wiki_root.rglob("*.md")):
                rel = md_file.resolve().relative_to(wiki_root)
                if any(part.startswith(".") or part == "_archive" for part in rel.parts):
                    continue
                content = md_file.read_text(encoding="utf-8")
                title = md_file.stem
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
                        title = stripped.lstrip("# ").strip() or md_file.stem
                        break
                slug = rel.with_suffix("").as_posix()
                wiki_pages.append(
                    WikiPage(
                        slug=slug,
                        title=title,
                        content=content,
                        updated_at=datetime.fromtimestamp(
                            md_file.stat().st_mtime, tz=timezone.utc
                        ).isoformat(),
                    )
                )
        md_lines = ["# Export memoire JARVIS 2.0", "", "## Faits"]
        for f in facts:
            md_lines.append(f"- [{f.category} | {f.sensitivity}] {f.text}")
        md_lines.extend(["", "## Entourage"])
        for p in people:
            md_lines.append(f"- {p.name} ({p.relation})")
        return MemoryExport(
            exported_at=utc_now_iso(),
            facts=facts,
            people=people,
            wiki_pages=wiki_pages,
            markdown_bundle="\n".join(md_lines),
        )

    # === Notifications Policy & Orders ===

    def get_policy_json(self) -> str | None:
        return self.get_setting("notification_policy")

    def set_policy_json(self, policy_json: str) -> None:
        self.set_setting("notification_policy", policy_json)

    def list_orders(self, active_only: bool = True) -> list[dict[str, Any]]:
        query = "SELECT * FROM notification_orders"
        if active_only:
            query += " WHERE active = 1"
        query += " ORDER BY created_at DESC"
        with self._connect() as conn:
            rows = conn.execute(query).fetchall()
        return [dict(r) for r in rows]

    def get_order(self, order_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM notification_orders WHERE id = ?", (order_id,)
            ).fetchone()
        return dict(row) if row else None

    def upsert_order(self, order_data: dict[str, Any]) -> None:
        now = utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO notification_orders (
                    id, created_at, updated_at, source_glob, event_type_glob,
                    filter_json, text_match, min_urgency, channels_json,
                    message_template, expires_at, max_fires, fired_count,
                    last_fired_at, active, origin, note
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    updated_at = excluded.updated_at,
                    source_glob = excluded.source_glob,
                    event_type_glob = excluded.event_type_glob,
                    filter_json = excluded.filter_json,
                    text_match = excluded.text_match,
                    min_urgency = excluded.min_urgency,
                    channels_json = excluded.channels_json,
                    message_template = excluded.message_template,
                    expires_at = excluded.expires_at,
                    max_fires = excluded.max_fires,
                    fired_count = excluded.fired_count,
                    last_fired_at = excluded.last_fired_at,
                    active = excluded.active,
                    origin = excluded.origin,
                    note = excluded.note
                """,
                (
                    order_data["id"],
                    order_data.get("created_at") or now,
                    now,
                    order_data.get("source_glob", "*"),
                    order_data.get("event_type_glob", "*"),
                    order_data.get("filter_json", "{}"),
                    order_data.get("text_match"),
                    int(order_data.get("min_urgency", 1)),
                    order_data.get("channels_json", "[]"),
                    order_data.get("message_template", "{summary}"),
                    order_data.get("expires_at"),
                    order_data.get("max_fires"),
                    int(order_data.get("fired_count", 0)),
                    order_data.get("last_fired_at"),
                    1 if order_data.get("active", True) else 0,
                    order_data.get("origin", "user"),
                    order_data.get("note", ""),
                ),
            )
            conn.commit()

    def revoke_order(self, order_id: str) -> bool:
        with self._connect() as conn:
            cursor = conn.execute(
                "UPDATE notification_orders SET active = 0, updated_at = ? WHERE id = ?",
                (utc_now_iso(), order_id),
            )
            conn.commit()
            return cursor.rowcount > 0

    def insert_attempt(self, attempt_data: dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO notification_attempts (
                    id, notification_id, approval_id, order_id, channel, target, ts, status, error, external_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    attempt_data["id"],
                    attempt_data["notification_id"],
                    attempt_data.get("approval_id"),
                    attempt_data.get("order_id"),
                    attempt_data["channel"],
                    attempt_data.get("target", ""),
                    attempt_data.get("ts") or utc_now_iso(),
                    attempt_data.get("status", "queued"),
                    attempt_data.get("error"),
                    attempt_data.get("external_id"),
                ),
            )
            conn.commit()

    def update_attempt_status(
        self,
        attempt_id: str,
        status: str,
        external_id: str | None = None,
        error: str | None = None,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE notification_attempts
                SET status = ?,
                    external_id = COALESCE(?, external_id),
                    error = COALESCE(?, error)
                WHERE id = ?
                """,
                (status, external_id, error, attempt_id),
            )
            conn.commit()

    def list_attempts(
        self, notification_id: str | None = None, limit: int = 50
    ) -> list[dict[str, Any]]:
        query = "SELECT * FROM notification_attempts"
        params: list[Any] = []
        if notification_id:
            query += " WHERE notification_id = ?"
            params.append(notification_id)
        query += " ORDER BY ts DESC LIMIT ?"
        params.append(limit)
        with self._connect() as conn:
            rows = conn.execute(query, tuple(params)).fetchall()
        return [dict(r) for r in rows]

    def update_approval_delivery(
        self,
        approval_id: str,
        delivered_channels: str,
        answered_via: str | None = None,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE approvals
                SET delivered_channels = ?,
                    answered_via = COALESCE(?, answered_via)
                WHERE id = ?
                """,
                (delivered_channels, answered_via, approval_id),
            )
            conn.commit()

    # === Autonomie & Taches de fond ===

    def create_autonomous_task(
        self,
        goal: str,
        max_iterations: int = 30,
        notify_on_finish: bool = True,
        task_id: str | None = None,
    ) -> AutonomousTaskRecord:
        tid = task_id or f"task_{uuid.uuid4().hex[:12]}"
        now = utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO autonomous_tasks (
                    id, goal, status, iterations, max_iterations, tokens_used, cost_usd,
                    current_step, result_summary, error, notify_on_finish, created_at
                ) VALUES (?, ?, 'queued', 0, ?, 0, 0.0, '', '', NULL, ?, ?)
                """,
                (tid, goal, int(max_iterations), 1 if notify_on_finish else 0, now),
            )
            conn.commit()
        return AutonomousTaskRecord(
            id=tid,
            goal=goal,
            status="queued",
            max_iterations=int(max_iterations),
            notify_on_finish=notify_on_finish,
            created_at=now,
        )

    def update_autonomous_task(self, task_id: str, **fields: Any) -> AutonomousTaskRecord | None:
        allowed = {
            "status",
            "iterations",
            "tokens_used",
            "cost_usd",
            "current_step",
            "result_summary",
            "error",
            "started_at",
            "finished_at",
        }
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            return self.get_autonomous_task(task_id)
        set_clause = ", ".join(f"{k} = ?" for k in updates)
        params = [*updates.values(), task_id]
        with self._connect() as conn:
            conn.execute(
                f"UPDATE autonomous_tasks SET {set_clause} WHERE id = ?",  # nosec B608
                tuple(params),
            )
            conn.commit()
        return self.get_autonomous_task(task_id)

    @staticmethod
    def _row_to_autonomous_task(row: sqlite3.Row) -> AutonomousTaskRecord:
        return AutonomousTaskRecord(
            id=str(row["id"]),
            goal=str(row["goal"]),
            status=str(row["status"]),  # type: ignore[arg-type]
            iterations=int(row["iterations"] or 0),
            max_iterations=int(row["max_iterations"]) if row["max_iterations"] is not None else 0,
            tokens_used=int(row["tokens_used"] or 0),
            cost_usd=float(row["cost_usd"] or 0.0),
            current_step=str(row["current_step"] or ""),
            result_summary=str(row["result_summary"] or ""),
            error=row["error"],
            notify_on_finish=bool(row["notify_on_finish"]),
            created_at=str(row["created_at"]),
            started_at=row["started_at"],
            finished_at=row["finished_at"],
        )

    def get_autonomous_task(self, task_id: str) -> AutonomousTaskRecord | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM autonomous_tasks WHERE id = ?", (task_id,)).fetchone()
        return self._row_to_autonomous_task(row) if row else None

    def list_autonomous_tasks(self, limit: int = 50) -> list[AutonomousTaskRecord]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM autonomous_tasks ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [self._row_to_autonomous_task(r) for r in rows]

    def record_autonomy_audit(
        self,
        tool_name: str,
        risk: int,
        status: str,
        target: str = "",
        summary: str = "",
        task_id: str | None = None,
        error: str | None = None,
    ) -> AutonomyAuditEntry:
        eid = f"aud_{uuid.uuid4().hex[:12]}"
        ts = utc_now_iso()
        safe_risk = int(risk) if int(risk) in (0, 1, 2, 3) else 0
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO autonomy_audit (id, ts, task_id, tool_name, risk, status, target, summary, error)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    eid,
                    ts,
                    task_id,
                    tool_name,
                    safe_risk,
                    status,
                    target[:500],
                    summary[:1000],
                    error,
                ),
            )
            conn.commit()
        return AutonomyAuditEntry(
            id=eid,
            ts=ts,
            task_id=task_id,
            tool_name=tool_name,
            risk=safe_risk,  # type: ignore[arg-type]
            status=status,
            target=target[:500],
            summary=summary[:1000],
            error=error,
        )

    def list_autonomy_audit(self, limit: int = 100) -> list[AutonomyAuditEntry]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM autonomy_audit ORDER BY ts DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [
            AutonomyAuditEntry(
                id=str(r["id"]),
                ts=str(r["ts"]),
                task_id=r["task_id"],
                tool_name=str(r["tool_name"]),
                risk=int(r["risk"]) if int(r["risk"]) in (0, 1, 2, 3) else 0,  # type: ignore[arg-type]
                status=str(r["status"]),
                target=str(r["target"] or ""),
                summary=str(r["summary"] or ""),
                error=r["error"],
            )
            for r in rows
        ]

    # === Orchestration par objectifs ===

    def save_goal(self, goal: GoalRecord) -> GoalRecord:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO goals (
                    id, title, goal, status, success_criteria_json, verified_criteria_json,
                    orchestrator_model, allowed_models_json, tokens_used, cost_usd, max_cost_usd,
                    progress_pct, current_phase, final_summary, pause_reason, notify_on_finish,
                    wake_at, sleep_reason, pivot_count, autonomy_scope_json,
                    revenue_oracle_json, pending_secret_request_json, mission_config_json,
                    created_at, updated_at, finished_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    title = excluded.title,
                    status = excluded.status,
                    success_criteria_json = excluded.success_criteria_json,
                    verified_criteria_json = excluded.verified_criteria_json,
                    orchestrator_model = excluded.orchestrator_model,
                    allowed_models_json = excluded.allowed_models_json,
                    tokens_used = excluded.tokens_used,
                    cost_usd = excluded.cost_usd,
                    max_cost_usd = excluded.max_cost_usd,
                    progress_pct = excluded.progress_pct,
                    current_phase = excluded.current_phase,
                    final_summary = excluded.final_summary,
                    pause_reason = excluded.pause_reason,
                    notify_on_finish = excluded.notify_on_finish,
                    wake_at = excluded.wake_at,
                    sleep_reason = excluded.sleep_reason,
                    pivot_count = excluded.pivot_count,
                    autonomy_scope_json = excluded.autonomy_scope_json,
                    revenue_oracle_json = excluded.revenue_oracle_json,
                    pending_secret_request_json = excluded.pending_secret_request_json,
                    mission_config_json = excluded.mission_config_json,
                    updated_at = excluded.updated_at,
                    finished_at = excluded.finished_at
                """,
                (
                    goal.id,
                    goal.title,
                    goal.goal,
                    goal.status,
                    json.dumps(goal.success_criteria, ensure_ascii=False),
                    json.dumps(goal.verified_criteria, ensure_ascii=False),
                    goal.orchestrator_model,
                    json.dumps(goal.allowed_models, ensure_ascii=False),
                    int(goal.tokens_used),
                    float(goal.cost_usd),
                    float(goal.max_cost_usd),
                    int(goal.progress_pct),
                    goal.current_phase,
                    goal.final_summary,
                    goal.pause_reason,
                    1 if goal.notify_on_finish else 0,
                    goal.wake_at,
                    goal.sleep_reason,
                    int(goal.pivot_count),
                    goal.autonomy_scope.model_dump_json() if goal.autonomy_scope else None,
                    goal.revenue_oracle.model_dump_json() if goal.revenue_oracle else None,
                    (
                        goal.pending_secret_request.model_dump_json()
                        if goal.pending_secret_request
                        else None
                    ),
                    goal.mission_config.model_dump_json() if goal.mission_config else None,
                    goal.created_at,
                    goal.updated_at,
                    goal.finished_at,
                ),
            )
            conn.commit()
        return goal

    def upsert_goal_subtask(self, sub: SubtaskRecord) -> SubtaskRecord:
        now = utc_now_iso()
        created = sub.created_at or now
        updated = sub.updated_at or now
        handoff_json = sub.handoff.model_dump_json() if sub.handoff is not None else None
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO goal_subtasks (
                    id, goal_id, title, description, instructions, done_when, role_profile,
                    assigned_model, depends_on_json, status, attempt, max_attempts,
                    result, handoff_json, error, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    title = excluded.title,
                    description = excluded.description,
                    instructions = excluded.instructions,
                    done_when = excluded.done_when,
                    role_profile = excluded.role_profile,
                    assigned_model = excluded.assigned_model,
                    depends_on_json = excluded.depends_on_json,
                    status = excluded.status,
                    attempt = excluded.attempt,
                    max_attempts = excluded.max_attempts,
                    result = excluded.result,
                    handoff_json = excluded.handoff_json,
                    error = excluded.error,
                    updated_at = excluded.updated_at
                """,
                (
                    sub.id,
                    sub.goal_id,
                    sub.title,
                    sub.description,
                    sub.instructions,
                    sub.done_when,
                    sub.role_profile,
                    sub.assigned_model,
                    json.dumps(sub.depends_on, ensure_ascii=False),
                    sub.status,
                    int(sub.attempt),
                    int(sub.max_attempts),
                    sub.result,
                    handoff_json,
                    sub.error,
                    created,
                    updated,
                ),
            )
            conn.commit()
        return sub

    def upsert_subagent_run(self, run: SubagentRunRecord) -> SubagentRunRecord:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO subagent_runs (
                    id, goal_id, subtask_id, model, provider, role_profile, status,
                    iterations, max_iterations, tokens_in, tokens_out, cost_usd,
                    last_tool, last_heartbeat_at, error, result_summary, started_at, finished_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    model = excluded.model,
                    provider = excluded.provider,
                    status = excluded.status,
                    iterations = excluded.iterations,
                    tokens_in = excluded.tokens_in,
                    tokens_out = excluded.tokens_out,
                    cost_usd = excluded.cost_usd,
                    last_tool = excluded.last_tool,
                    last_heartbeat_at = excluded.last_heartbeat_at,
                    error = excluded.error,
                    result_summary = excluded.result_summary,
                    finished_at = excluded.finished_at
                """,
                (
                    run.id,
                    run.goal_id,
                    run.subtask_id,
                    run.model,
                    run.provider,
                    run.role_profile,
                    run.status,
                    int(run.iterations),
                    int(run.max_iterations),
                    int(run.tokens_in),
                    int(run.tokens_out),
                    float(run.cost_usd),
                    run.last_tool,
                    run.last_heartbeat_at,
                    run.error,
                    run.result_summary,
                    run.started_at,
                    run.finished_at,
                ),
            )
            conn.commit()
        return run

    def append_goal_event(self, event: GoalEventRecord) -> GoalEventRecord:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO goal_events (
                    id, goal_id, ts, kind, subtask_id, run_id, message, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event.id,
                    event.goal_id,
                    event.ts,
                    event.kind,
                    event.subtask_id,
                    event.run_id,
                    event.message,
                    json.dumps(event.metadata, ensure_ascii=False),
                ),
            )
            conn.commit()
        return event

    def _build_goal_record(
        self,
        row: sqlite3.Row,
        sub_rows: list[sqlite3.Row],
        run_rows: list[sqlite3.Row],
        ev_rows: list[sqlite3.Row],
    ) -> GoalRecord:
        gid = str(row["id"])
        runs_by_sub: dict[str, list[SubagentRunRecord]] = {}
        for rr in run_rows:
            rec = SubagentRunRecord(
                id=str(rr["id"]),
                goal_id=str(rr["goal_id"]),
                subtask_id=str(rr["subtask_id"]),
                model=str(rr["model"]),
                provider=str(rr["provider"] or ""),
                role_profile=str(rr["role_profile"] or "general"),
                status=str(rr["status"]),  # type: ignore[arg-type]
                iterations=int(rr["iterations"] or 0),
                max_iterations=int(rr["max_iterations"]) if rr["max_iterations"] is not None else 0,
                tokens_in=int(rr["tokens_in"] or 0),
                tokens_out=int(rr["tokens_out"] or 0),
                cost_usd=float(rr["cost_usd"] or 0.0),
                last_tool=str(rr["last_tool"] or ""),
                last_heartbeat_at=str(rr["last_heartbeat_at"] or ""),
                error=rr["error"],
                result_summary=str(rr["result_summary"] or ""),
                started_at=str(rr["started_at"] or ""),
                finished_at=rr["finished_at"],
            )
            runs_by_sub.setdefault(rec.subtask_id, []).append(rec)

        subtasks = []
        for sr in sub_rows:
            sr_keys = set(sr.keys())
            raw_handoff = sr["handoff_json"] if "handoff_json" in sr_keys else None
            handoff_obj: SubtaskHandoff | None = None
            if raw_handoff:
                try:
                    handoff_obj = SubtaskHandoff.model_validate_json(str(raw_handoff))
                except Exception:
                    handoff_obj = None
            subtasks.append(
                SubtaskRecord(
                    id=str(sr["id"]),
                    goal_id=str(sr["goal_id"]),
                    title=str(sr["title"]),
                    description=str(sr["description"] or ""),
                    instructions=str(sr["instructions"] or ""),
                    done_when=str(sr["done_when"] or "") if "done_when" in sr_keys else "",
                    role_profile=str(sr["role_profile"] or "general"),
                    assigned_model=str(sr["assigned_model"]),
                    depends_on=json.loads(sr["depends_on_json"] or "[]"),
                    status=str(sr["status"]),  # type: ignore[arg-type]
                    attempt=int(sr["attempt"] or 0),
                    max_attempts=int(sr["max_attempts"] or 2),
                    result=str(sr["result"] or ""),
                    handoff=handoff_obj,
                    error=sr["error"],
                    runs=runs_by_sub.get(str(sr["id"]), []),
                    created_at=str(sr["created_at"] or ""),
                    updated_at=str(sr["updated_at"] or ""),
                )
            )
        events = [
            GoalEventRecord(
                id=str(er["id"]),
                goal_id=str(er["goal_id"]),
                ts=str(er["ts"]),
                kind=str(er["kind"]),  # type: ignore[arg-type]
                subtask_id=er["subtask_id"],
                run_id=er["run_id"],
                message=str(er["message"]),
                metadata=json.loads(er["metadata_json"] or "{}"),
            )
            for er in ev_rows[:80]
        ]
        events.reverse()
        row_keys = set(row.keys())
        raw_scope = row["autonomy_scope_json"] if "autonomy_scope_json" in row_keys else None
        raw_oracle = row["revenue_oracle_json"] if "revenue_oracle_json" in row_keys else None
        raw_sec_req = (
            row["pending_secret_request_json"]
            if "pending_secret_request_json" in row_keys
            else None
        )
        raw_mission = row["mission_config_json"] if "mission_config_json" in row_keys else None
        return GoalRecord(
            id=gid,
            title=str(row["title"]),
            goal=str(row["goal"]),
            status=str(row["status"]),  # type: ignore[arg-type]
            success_criteria=json.loads(row["success_criteria_json"] or "[]"),
            verified_criteria=json.loads(row["verified_criteria_json"] or "[]"),
            orchestrator_model=str(row["orchestrator_model"]),
            allowed_models=json.loads(row["allowed_models_json"] or "[]"),
            tokens_used=int(row["tokens_used"] or 0),
            cost_usd=float(row["cost_usd"] or 0.0),
            max_cost_usd=float(row["max_cost_usd"]) if row["max_cost_usd"] is not None else 0.0,
            progress_pct=int(row["progress_pct"] or 0),
            current_phase=str(row["current_phase"] or ""),
            final_summary=str(row["final_summary"] or ""),
            pause_reason=row["pause_reason"],
            wake_at=row["wake_at"] if "wake_at" in row_keys else None,
            sleep_reason=row["sleep_reason"] if "sleep_reason" in row_keys else None,
            pivot_count=int(row["pivot_count"] or 0) if "pivot_count" in row_keys else 0,
            autonomy_scope=(
                GoalAutonomyScope.model_validate_json(raw_scope) if raw_scope else None
            ),
            revenue_oracle=(
                RevenueOracleConfig.model_validate_json(raw_oracle) if raw_oracle else None
            ),
            mission_config=(
                MissionConfig.model_validate_json(raw_mission) if raw_mission else None
            ),
            pending_secret_request=(
                PendingSecretRequest.model_validate_json(raw_sec_req) if raw_sec_req else None
            ),
            notify_on_finish=bool(row["notify_on_finish"]),
            subtasks=subtasks,
            events=events,
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
            finished_at=row["finished_at"],
        )

    def _hydrate_goal(self, conn: sqlite3.Connection, row: sqlite3.Row) -> GoalRecord:
        gid = str(row["id"])
        sub_rows = conn.execute(
            "SELECT * FROM goal_subtasks WHERE goal_id = ? ORDER BY created_at ASC", (gid,)
        ).fetchall()
        run_rows = conn.execute(
            "SELECT * FROM subagent_runs WHERE goal_id = ? ORDER BY started_at ASC", (gid,)
        ).fetchall()
        ev_rows = conn.execute(
            "SELECT * FROM goal_events WHERE goal_id = ? ORDER BY ts DESC LIMIT 80", (gid,)
        ).fetchall()
        return self._build_goal_record(row, sub_rows, run_rows, ev_rows)

    def get_goal(self, goal_id: str) -> GoalRecord | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM goals WHERE id = ?", (goal_id,)).fetchone()
            if not row:
                return None
            return self._hydrate_goal(conn, row)

    def list_goals(self, limit: int = 30) -> list[GoalRecord]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM goals ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
            if not rows:
                return []
            goal_ids = [str(r["id"]) for r in rows]
            placeholders = ", ".join("?" for _ in goal_ids)
            sub_all = conn.execute(
                f"SELECT * FROM goal_subtasks WHERE goal_id IN ({placeholders}) ORDER BY created_at ASC",  # nosec B608
                tuple(goal_ids),
            ).fetchall()
            run_all = conn.execute(
                f"SELECT * FROM subagent_runs WHERE goal_id IN ({placeholders}) ORDER BY started_at ASC",  # nosec B608
                tuple(goal_ids),
            ).fetchall()
            ev_all = conn.execute(
                f"SELECT * FROM goal_events WHERE goal_id IN ({placeholders}) ORDER BY ts DESC",  # nosec B608
                tuple(goal_ids),
            ).fetchall()
            subs_by_goal: dict[str, list[sqlite3.Row]] = {}
            for sr in sub_all:
                subs_by_goal.setdefault(str(sr["goal_id"]), []).append(sr)
            runs_by_goal: dict[str, list[sqlite3.Row]] = {}
            for rr in run_all:
                runs_by_goal.setdefault(str(rr["goal_id"]), []).append(rr)
            evs_by_goal: dict[str, list[sqlite3.Row]] = {}
            for er in ev_all:
                bucket = evs_by_goal.setdefault(str(er["goal_id"]), [])
                if len(bucket) < 80:
                    bucket.append(er)
            return [
                self._build_goal_record(
                    r,
                    subs_by_goal.get(str(r["id"]), []),
                    runs_by_goal.get(str(r["id"]), []),
                    evs_by_goal.get(str(r["id"]), []),
                )
                for r in rows
            ]

    # === Venture Studio ===

    @staticmethod
    def _row_to_venture(row: sqlite3.Row) -> VentureRecord:
        return VentureRecord(
            id=str(row["id"]),
            name=str(row["name"]),
            venture_type=str(row["venture_type"] or "micro_saas"),  # type: ignore[arg-type]
            status=str(row["status"] or "ideating"),  # type: ignore[arg-type]
            goal_id=row["goal_id"],
            thesis=str(row["thesis"] or ""),
            allocated_llm_budget_usd=float(row["allocated_llm_budget_usd"] or 0.0),
            allocated_spend_eur=float(row["allocated_spend_eur"] or 0.0),
            llm_cost_usd=float(row["llm_cost_usd"] or 0.0),
            revenue_eur=float(row["revenue_eur"] or 0.0),
            visitors=int(row["visitors"] or 0),
            paid_orders=int(row["paid_orders"] or 0),
            pivot_count=int(row["pivot_count"] or 0),
            last_pivoted_at=row["last_pivoted_at"] if "last_pivoted_at" in row.keys() else None,
            kill_reason=row["kill_reason"],
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
            last_evaluated_at=row["last_evaluated_at"],
        )

    def upsert_venture(self, record: VentureRecord) -> VentureRecord:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO ventures (
                    id, name, venture_type, status, goal_id, thesis,
                    allocated_llm_budget_usd, allocated_spend_eur, llm_cost_usd,
                    revenue_eur, visitors, paid_orders, pivot_count, last_pivoted_at, kill_reason,
                    created_at, updated_at, last_evaluated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name = excluded.name,
                    venture_type = excluded.venture_type,
                    status = excluded.status,
                    goal_id = excluded.goal_id,
                    thesis = excluded.thesis,
                    allocated_llm_budget_usd = excluded.allocated_llm_budget_usd,
                    allocated_spend_eur = excluded.allocated_spend_eur,
                    llm_cost_usd = excluded.llm_cost_usd,
                    revenue_eur = excluded.revenue_eur,
                    visitors = excluded.visitors,
                    paid_orders = excluded.paid_orders,
                    pivot_count = excluded.pivot_count,
                    last_pivoted_at = excluded.last_pivoted_at,
                    kill_reason = excluded.kill_reason,
                    updated_at = excluded.updated_at,
                    last_evaluated_at = excluded.last_evaluated_at
                """,
                (
                    record.id,
                    record.name,
                    record.venture_type,
                    record.status,
                    record.goal_id,
                    record.thesis,
                    float(record.allocated_llm_budget_usd),
                    float(record.allocated_spend_eur),
                    float(record.llm_cost_usd),
                    float(record.revenue_eur),
                    int(record.visitors),
                    int(record.paid_orders),
                    int(record.pivot_count),
                    record.last_pivoted_at,
                    record.kill_reason,
                    record.created_at,
                    record.updated_at,
                    record.last_evaluated_at,
                ),
            )
            conn.commit()
        return record

    def get_venture(self, venture_id: str) -> VentureRecord | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM ventures WHERE id = ?", (venture_id,)).fetchone()
        return self._row_to_venture(row) if row else None

    def list_ventures(self, status: str | None = None, limit: int = 100) -> list[VentureRecord]:
        with self._connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM ventures WHERE status = ? ORDER BY updated_at DESC LIMIT ?",
                    (status, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM ventures ORDER BY updated_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [self._row_to_venture(r) for r in rows]

    @staticmethod
    def _row_to_ceo_decision(row: sqlite3.Row) -> CeoDecisionRecord:
        try:
            snap = json.loads(row["metrics_snapshot_json"] or "{}")
            if not isinstance(snap, dict):
                snap = {}
        except Exception:
            snap = {}
        return CeoDecisionRecord(
            id=str(row["id"]),
            venture_id=row["venture_id"],
            action=str(row["action"]),  # type: ignore[arg-type]
            rationale=str(row["rationale"]),
            metrics_snapshot=snap,
            created_at=str(row["created_at"]),
        )

    def add_ceo_decision(self, decision: CeoDecisionRecord) -> CeoDecisionRecord:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO ceo_decisions (
                    id, venture_id, action, rationale, metrics_snapshot_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    decision.id,
                    decision.venture_id,
                    decision.action,
                    decision.rationale,
                    json.dumps(decision.metrics_snapshot, ensure_ascii=False, default=str),
                    decision.created_at,
                ),
            )
            conn.commit()
        return decision

    def list_ceo_decisions(
        self, venture_id: str | None = None, limit: int = 20
    ) -> list[CeoDecisionRecord]:
        with self._connect() as conn:
            if venture_id:
                rows = conn.execute(
                    "SELECT * FROM ceo_decisions WHERE venture_id = ? ORDER BY created_at DESC LIMIT ?",
                    (venture_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM ceo_decisions ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [self._row_to_ceo_decision(r) for r in rows]

    # === Historique des evals ===

    def record_eval_run(
        self,
        *,
        run_at: str,
        total: int,
        passed: int,
        scenarios: list[EvalScenarioResult],
        duration_ms: float = 0.0,
        git_commit: str = "",
        run_id: str | None = None,
    ) -> EvalRunRecord:
        rid = run_id or f"eval_{uuid.uuid4().hex[:12]}"
        failed = max(0, int(total) - int(passed))
        report_payload = [s.model_dump() for s in scenarios]
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO eval_runs (
                    id, run_at, total, passed, failed, duration_ms, git_commit, report_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rid,
                    run_at,
                    int(total),
                    int(passed),
                    failed,
                    float(duration_ms),
                    git_commit,
                    json.dumps(report_payload, ensure_ascii=False),
                ),
            )
            conn.commit()
        return EvalRunRecord(
            id=rid,
            run_at=run_at,
            total=int(total),
            passed=int(passed),
            failed=failed,
            duration_ms=float(duration_ms),
            git_commit=git_commit,
            scenarios=list(scenarios),
        )

    def list_eval_runs(self, limit: int = 30) -> list[EvalRunRecord]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM eval_runs ORDER BY run_at DESC LIMIT ?", (limit,)
            ).fetchall()
        out: list[EvalRunRecord] = []
        for r in rows:
            try:
                raw_scenarios = json.loads(r["report_json"] or "[]")
                scenarios = [EvalScenarioResult.model_validate(s) for s in raw_scenarios]
            except Exception:
                scenarios = []
            out.append(
                EvalRunRecord(
                    id=str(r["id"]),
                    run_at=str(r["run_at"]),
                    total=int(r["total"]),
                    passed=int(r["passed"]),
                    failed=int(r["failed"]),
                    duration_ms=float(r["duration_ms"] or 0.0),
                    git_commit=str(r["git_commit"] or ""),
                    scenarios=scenarios,
                )
            )
        return out

    # === Retouches humaines & propositions d'audit periodique ===

    def record_human_edit(self, record: HumanEditRecord) -> HumanEditRecord:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO human_edits (
                    id, ts, goal_id, subtask_id, role_profile, artifact_path,
                    before_text, after_text, diff_summary, note
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.id,
                    record.ts,
                    record.goal_id,
                    record.subtask_id,
                    record.role_profile,
                    record.artifact_path,
                    record.before_text,
                    record.after_text,
                    record.diff_summary,
                    record.note,
                ),
            )
            conn.commit()
        return record

    def list_human_edits(
        self, *, since: str | None = None, limit: int = 100
    ) -> list[HumanEditRecord]:
        with self._connect() as conn:
            if since:
                rows = conn.execute(
                    "SELECT * FROM human_edits WHERE ts >= ? ORDER BY ts DESC LIMIT ?",
                    (since, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM human_edits ORDER BY ts DESC LIMIT ?", (limit,)
                ).fetchall()
        return [
            HumanEditRecord(
                id=str(r["id"]),
                ts=str(r["ts"]),
                goal_id=r["goal_id"],
                subtask_id=r["subtask_id"],
                role_profile=str(r["role_profile"] or ""),
                artifact_path=str(r["artifact_path"] or ""),
                before_text=str(r["before_text"] or ""),
                after_text=str(r["after_text"] or ""),
                diff_summary=str(r["diff_summary"] or ""),
                note=str(r["note"] or ""),
            )
            for r in rows
        ]

    @staticmethod
    def _row_to_audit_proposal(r: sqlite3.Row) -> AuditProposalRecord:
        try:
            targets = json.loads(r["target_files_json"] or "[]")
            if not isinstance(targets, list):
                targets = []
        except Exception:
            targets = []
        return AuditProposalRecord(
            id=str(r["id"]),
            cycle_id=str(r["cycle_id"]),
            created_at=str(r["created_at"]),
            title=str(r["title"]),
            evidence=str(r["evidence"]),
            target_files=[str(t) for t in targets],
            risk=str(r["risk"] or "low"),  # type: ignore[arg-type]
            diff_hint=str(r["diff_hint"] or ""),
            status=str(r["status"] or "pending"),  # type: ignore[arg-type]
            decided_at=r["decided_at"],
            backup_ref=r["backup_ref"],
            eval_run_id=r["eval_run_id"],
        )

    def save_audit_proposal(self, proposal: AuditProposalRecord) -> AuditProposalRecord:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO audit_proposals (
                    id, cycle_id, created_at, title, evidence, target_files_json,
                    risk, diff_hint, status, decided_at, backup_ref, eval_run_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    proposal.id,
                    proposal.cycle_id,
                    proposal.created_at,
                    proposal.title,
                    proposal.evidence,
                    json.dumps(proposal.target_files, ensure_ascii=False),
                    proposal.risk,
                    proposal.diff_hint,
                    proposal.status,
                    proposal.decided_at,
                    proposal.backup_ref,
                    proposal.eval_run_id,
                ),
            )
            conn.commit()
        return proposal

    def list_audit_proposals(
        self, *, status: str | None = None, limit: int = 50
    ) -> list[AuditProposalRecord]:
        with self._connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM audit_proposals WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                    (status, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM audit_proposals ORDER BY created_at DESC LIMIT ?", (limit,)
                ).fetchall()
        return [self._row_to_audit_proposal(r) for r in rows]

    def get_audit_proposal(self, proposal_id: str) -> AuditProposalRecord | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM audit_proposals WHERE id = ?", (proposal_id,)
            ).fetchone()
        return self._row_to_audit_proposal(row) if row else None

    def update_audit_proposal(
        self,
        proposal_id: str,
        *,
        status: str,
        decided_at: str | None = None,
        backup_ref: str | None = None,
        eval_run_id: str | None = None,
    ) -> AuditProposalRecord | None:
        cur = self.get_audit_proposal(proposal_id)
        if cur is None:
            return None
        eff_decided = decided_at if decided_at is not None else utc_now_iso()
        eff_backup = backup_ref if backup_ref is not None else cur.backup_ref
        eff_eval = eval_run_id if eval_run_id is not None else cur.eval_run_id
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE audit_proposals
                SET status = ?, decided_at = ?, backup_ref = ?, eval_run_id = ?
                WHERE id = ?
                """,
                (status, eff_decided, eff_backup, eff_eval, proposal_id),
            )
            conn.commit()
        return self.get_audit_proposal(proposal_id)
