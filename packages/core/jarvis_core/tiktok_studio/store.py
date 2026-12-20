"""Créations et programmations du studio TikTok, en base SQLite."""

from __future__ import annotations

from jarvis_shared.rest_models import TikTokRun, TikTokSchedule

from ..memory.schema import MemoryDatabase


class TikTokStudioStore:
    def __init__(self, db: MemoryDatabase) -> None:
        self._db = db

    def save_run(self, run: TikTokRun) -> None:
        with self._db._connect() as conn:
            conn.execute(
                "INSERT INTO tiktok_runs (id, project_id, status, created_at, data_json) "
                "VALUES (?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET "
                "status = excluded.status, data_json = excluded.data_json",
                (run.id, run.project_id, run.status, run.created_at, run.model_dump_json()),
            )
            conn.commit()

    def get_run(self, run_id: str) -> TikTokRun | None:
        with self._db._connect() as conn:
            row = conn.execute(
                "SELECT data_json FROM tiktok_runs WHERE id = ?", (run_id,)
            ).fetchone()
        return TikTokRun.model_validate_json(row["data_json"]) if row else None

    def list_runs(self, project_id: str | None = None, limit: int = 20) -> list[TikTokRun]:
        with self._db._connect() as conn:
            rows = conn.execute(
                "SELECT data_json FROM tiktok_runs WHERE (? IS NULL OR project_id = ?) "
                "ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (project_id, project_id, limit),
            ).fetchall()
        return [TikTokRun.model_validate_json(r["data_json"]) for r in rows]

    def get_schedule(self, project_id: str) -> TikTokSchedule:
        with self._db._connect() as conn:
            row = conn.execute(
                "SELECT data_json FROM tiktok_schedules WHERE project_id = ?", (project_id,)
            ).fetchone()
        return TikTokSchedule.model_validate_json(row["data_json"]) if row else TikTokSchedule()

    def save_schedule(self, project_id: str, schedule: TikTokSchedule) -> None:
        with self._db._connect() as conn:
            conn.execute(
                "INSERT INTO tiktok_schedules (project_id, data_json) VALUES (?, ?) "
                "ON CONFLICT(project_id) DO UPDATE SET data_json = excluded.data_json",
                (project_id, schedule.model_dump_json()),
            )
            conn.commit()
