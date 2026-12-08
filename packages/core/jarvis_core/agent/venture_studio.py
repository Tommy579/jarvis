"""Venture Studio Manager - Gestionnaire autonome de portefeuille d'entreprises."""

from __future__ import annotations

import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Optional


class VentureState(str, Enum):
    """États possibles d'une venture."""
    planning = "planning"
    running = "running"
    completed = "completed"
    failed = "failed"
    pivoted = "pivoted"


@dataclass
class VentureEntity:
    """Représente une entreprise gérée par le VentureStudioManager."""
    id: str
    name: str
    strategy: str
    target_revenue_cents: int
    state: VentureState
    created_at: float
    updated_at: float


class VentureStudioManager:
    """Gestionnaire de portefeuille d'entreprises autonomes.

    Utilise SQLite pour la persistance des états de venture.
    Chaque venture est isolée avec ses propres ressources et budget.
    """

    def __init__(self, db_path: str = ":memory:"):
        self.db_path = db_path
        # Pour :memory:, on garde une connexion partagée
        self._conn: sqlite3.Connection | None = None
        self._init_db()

    def _get_conn(self) -> sqlite3.Connection:
        """Retourne la connexion SQLite, la créant si nécessaire."""
        if self._conn is None:
            # check_same_thread=False permet l'utilisation across threads pour aiosqlite futur
            # Pour :memory:, on utilise uri=file:memory:?cache=shared pour partager entre connexions
            if self.db_path == ":memory:":
                self._conn = sqlite3.connect("file:memory:?cache=shared", uri=True, check_same_thread=False)
            else:
                self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
            # Activer les clés étrangères
            self._conn.execute("PRAGMA foreign_keys = ON")
        return self._conn

    def _init_db(self) -> None:
        """Initialise la base de données SQLite."""
        conn = self._get_conn()
        cursor = conn.cursor()
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS ventures (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                strategy TEXT NOT NULL,
                target_revenue_cents INTEGER NOT NULL,
                state TEXT NOT NULL,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
        """)
        conn.commit()

    async def create_venture(
        self,
        name: str,
        strategy: str,
        target_revenue_cents: int,
    ) -> VentureEntity:
        """Crée une nouvelle venture et la persiste en base."""
        venture_id = str(uuid.uuid4())
        now = datetime.now(timezone.utc).timestamp()
        state = VentureState.planning

        conn = self._get_conn()
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO ventures (id, name, strategy, target_revenue_cents, state, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (venture_id, name, strategy, target_revenue_cents, state.value, now, now),
        )
        conn.commit()

        return VentureEntity(
            id=venture_id,
            name=name,
            strategy=strategy,
            target_revenue_cents=target_revenue_cents,
            state=state,
            created_at=now,
            updated_at=now,
        )

    async def get_venture(self, venture_id: str) -> Optional[VentureEntity]:
        """Récupère une venture par son ID."""
        conn = self._get_conn()
        cursor = conn.cursor()
        cursor.execute(
            "SELECT id, name, strategy, target_revenue_cents, state, created_at, updated_at FROM ventures WHERE id = ?",
            (venture_id,),
        )
        row = cursor.fetchone()

        if row is None:
            return None

        return VentureEntity(
            id=row[0],
            name=row[1],
            strategy=row[2],
            target_revenue_cents=row[3],
            state=VentureState(row[4]),
            created_at=row[5],
            updated_at=row[6],
        )

    async def update_venture_state(self, venture_id: str, new_state: str | VentureState) -> None:
        """Met à jour l'état d'une venture."""
        if isinstance(new_state, str):
            state_enum = VentureState(new_state)
        elif isinstance(new_state, VentureState):
            state_enum = new_state
        else:
            raise ValueError(f"Invalid state type: {type(new_state)}")

        now = datetime.now(timezone.utc).timestamp()
        conn = self._get_conn()
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE ventures SET state = ?, updated_at = ? WHERE id = ?",
            (state_enum.value, now, venture_id),
        )
        conn.commit()