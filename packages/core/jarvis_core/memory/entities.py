"""Acces aux entites canoniques et aux liens entre entites dans SQLite."""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from typing import Any

from jarvis_shared.models import Entity, EntityLink, Fact, Sensitivity

from .schema import _pack_vector, _unpack_vector, utc_now_iso
from .storage import MemoryStorage, _row_to_fact

_SENS_MAP = {"privé": "prive", "très privé": "tres_prive"}
_NON_ALNUM_RE = re.compile(r"[^\w]+", re.UNICODE)


def normalize_name(s: str) -> str:
    """Normalise un nom d'entite (sans accents, minuscules, ponctuation reduite)."""
    if not s:
        return ""
    decomposed = unicodedata.normalize("NFKD", str(s))
    no_accents = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    lowered = no_accents.lower().replace("_", " ")
    collapsed = _NON_ALNUM_RE.sub(" ", lowered)
    return " ".join(collapsed.split())


def provider_trusted_for_memory(router: Any) -> bool:
    """Vrai si le fournisseur du role 'memory' peut recevoir des donnees tres privees."""
    check = getattr(router, "is_role_provider_trusted_for_highly_private", None)
    if check is None:
        return False
    try:
        return bool(check("memory"))
    except Exception:
        return False


def _decode_entity_embedding(row: sqlite3.Row) -> list[float]:
    raw_json = row["embedding_json"] if "embedding_json" in row.keys() else "[]"
    emb = json.loads(raw_json or "[]")
    return _unpack_vector(row["embedding"]) if not emb and row["embedding"] else emb


def _row_to_entity(row: sqlite3.Row) -> Entity:
    raw_sens = str(row["sensitivity"] or "normal")
    raw_aliases = row["aliases_json"] if "aliases_json" in row.keys() else "[]"
    try:
        aliases = [str(a) for a in json.loads(raw_aliases or "[]") if str(a).strip()]
    except (TypeError, ValueError):
        aliases = []
    return Entity(
        id=str(row["id"]),
        name=str(row["name"]),
        type=str(row["type"] or "sujet"),  # type: ignore[arg-type]
        aliases=aliases,
        summary=str(row["summary"] or ""),
        sensitivity=Sensitivity(_SENS_MAP.get(raw_sens, raw_sens)),
        importance=float(row["importance"] if row["importance"] is not None else 0.5),
        mention_count=int(row["mention_count"] or 0),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
        last_seen_at=row["last_seen_at"],
        merged_into=row["merged_into"],
    )


def _row_to_link(row: sqlite3.Row) -> EntityLink:
    return EntityLink(
        id=str(row["id"]),
        src_entity_id=str(row["src_entity_id"]),
        dst_entity_id=str(row["dst_entity_id"]),
        relation=str(row["relation"]),
        weight=float(row["weight"] if row["weight"] is not None else 1.0),
        fact_id=row["fact_id"],
        created_at=str(row["created_at"]),
        archived_at=row["archived_at"],
    )


class EntityStore:
    """Gestionnaire CRUD pour les entites canoniques et leurs liens."""

    def __init__(self, storage: MemoryStorage) -> None:
        self.storage = storage

    def upsert(self, entity: Entity, embedding: list[float]) -> Entity:
        blob = _pack_vector(embedding) if embedding else None
        aliases_clean = list(dict.fromkeys(a.strip() for a in entity.aliases if a and a.strip()))
        entity.aliases = aliases_clean
        sql = (
            "INSERT INTO entities (id, name, type, aliases_json, summary, sensitivity, "
            "importance, mention_count, created_at, updated_at, last_seen_at, merged_into, "
            "embedding_json, embedding) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET name = excluded.name, type = excluded.type, "
            "aliases_json = excluded.aliases_json, summary = excluded.summary, "
            "sensitivity = excluded.sensitivity, importance = excluded.importance, "
            "mention_count = excluded.mention_count, updated_at = excluded.updated_at, "
            "last_seen_at = COALESCE(excluded.last_seen_at, entities.last_seen_at), "
            "merged_into = excluded.merged_into, "
            "embedding_json = excluded.embedding_json, embedding = excluded.embedding"
        )
        self.storage._exec(
            sql,
            (
                entity.id,
                entity.name,
                entity.type,
                json.dumps(aliases_clean, ensure_ascii=False),
                entity.summary,
                entity.sensitivity.value,
                float(entity.importance),
                int(entity.mention_count),
                entity.created_at,
                entity.updated_at,
                entity.last_seen_at,
                entity.merged_into,
                json.dumps(embedding),
                blob,
            ),
        )
        return entity

    def list_visible(self, include_highly_private: bool = False) -> list[Entity]:
        """Fiches a montrer (dossier Obsidian, graphe) : soi, ou au moins un fait ou un lien."""

        def allowed(sens: Sensitivity) -> bool:
            return include_highly_private or sens != Sensitivity.HIGHLY_PRIVATE

        active = {e.id: e for e, _ in self.list_active() if allowed(e.sensitivity)}
        keep: set[str] = {eid for eid, e in active.items() if e.type == "soi"}
        for row in self.storage._fetchall(
            "SELECT entity_id, sensitivity FROM facts "
            "WHERE superseded_by IS NULL AND entity_id IS NOT NULL"
        ):
            sens = str(row["sensitivity"] or "normal")
            if row["entity_id"] in active and allowed(Sensitivity(_SENS_MAP.get(sens, sens))):
                keep.add(str(row["entity_id"]))
        for link in self.list_links():
            if link.src_entity_id in active and link.dst_entity_id in active:
                keep.update((link.src_entity_id, link.dst_entity_id))
        return [e for eid, e in active.items() if eid in keep]

    def get(self, entity_id: str) -> Entity | None:
        rows = self.storage._fetchall("SELECT * FROM entities WHERE id = ?", (entity_id,))
        return _row_to_entity(rows[0]) if rows else None

    def list_active(self) -> list[tuple[Entity, list[float]]]:
        rows = self.storage._fetchall(
            "SELECT * FROM entities WHERE merged_into IS NULL ORDER BY updated_at DESC"
        )
        return [(_row_to_entity(r), _decode_entity_embedding(r)) for r in rows]

    def find_by_normalized_name(self, norm: str) -> list[Entity]:
        target = normalize_name(norm)
        if not target:
            return []
        matches: list[Entity] = []
        for entity, _ in self.list_active():
            names = [entity.name, *entity.aliases]
            if any(normalize_name(n) == target for n in names):
                matches.append(entity)
        return matches

    def touch(self, entity_id: str) -> None:
        now = utc_now_iso()
        self.storage._exec(
            "UPDATE entities SET mention_count = mention_count + 1, last_seen_at = ?, updated_at = ? "
            "WHERE id = ?",
            (now, now, entity_id),
        )

    def add_link(self, link: EntityLink) -> EntityLink:
        if link.src_entity_id == link.dst_entity_id:
            return link
        rel_norm = normalize_name(link.relation)
        rows = self.storage._fetchall(
            "SELECT * FROM entity_links WHERE src_entity_id = ? AND dst_entity_id = ? AND archived_at IS NULL",
            (link.src_entity_id, link.dst_entity_id),
        )
        for row in rows:
            existing = _row_to_link(row)
            if normalize_name(existing.relation) == rel_norm:
                new_weight = existing.weight + float(link.weight)
                self.storage._exec(
                    "UPDATE entity_links SET weight = ?, fact_id = COALESCE(fact_id, ?) WHERE id = ?",
                    (new_weight, link.fact_id, existing.id),
                )
                existing.weight = new_weight
                if existing.fact_id is None:
                    existing.fact_id = link.fact_id
                return existing

        self.storage._exec(
            "INSERT INTO entity_links (id, src_entity_id, dst_entity_id, relation, weight, fact_id, created_at, archived_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                link.id,
                link.src_entity_id,
                link.dst_entity_id,
                link.relation.strip(),
                float(link.weight),
                link.fact_id,
                link.created_at,
                link.archived_at,
            ),
        )
        return link

    def list_links(
        self, entity_id: str | None = None, include_archived: bool = False
    ) -> list[EntityLink]:
        clauses: list[str] = []
        params: list[str] = []
        if not include_archived:
            clauses.append("archived_at IS NULL")
        if entity_id is not None:
            clauses.append("(src_entity_id = ? OR dst_entity_id = ?)")
            params.extend([entity_id, entity_id])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self.storage._fetchall(
            f"SELECT * FROM entity_links {where} ORDER BY weight DESC, created_at DESC",
            tuple(params),
        )
        return [_row_to_link(r) for r in rows]

    def archive_fact(self, fact_id: str, reason: str, replaced_by: str | None = None) -> None:
        now = utc_now_iso()
        self.storage._exec(
            "UPDATE facts SET superseded_by = ?, archived_reason = ?, updated_at = ? WHERE id = ?",
            (replaced_by or reason, reason, now, fact_id),
        )

    def facts_for(self, entity_id: str) -> list[Fact]:
        rows = self.storage._fetchall(
            "SELECT * FROM facts WHERE entity_id = ? AND superseded_by IS NULL "
            "ORDER BY importance DESC, updated_at DESC",
            (entity_id,),
        )
        return [_row_to_fact(r) for r in rows]

    def merge(self, keep_id: str, drop_id: str) -> None:
        if keep_id == drop_id:
            return
        keep_rows = self.storage._fetchall("SELECT * FROM entities WHERE id = ?", (keep_id,))
        drop_rows = self.storage._fetchall("SELECT * FROM entities WHERE id = ?", (drop_id,))
        if not keep_rows or not drop_rows:
            return
        keep = _row_to_entity(keep_rows[0])
        keep_emb = _decode_entity_embedding(keep_rows[0])
        drop = _row_to_entity(drop_rows[0])
        now = utc_now_iso()

        with self.storage.db._connect() as conn:
            conn.execute(
                "UPDATE facts SET entity_id = ?, subject = ?, updated_at = ? WHERE entity_id = ?",
                (keep_id, keep.name, now, drop_id),
            )
            conn.execute(
                "UPDATE people SET entity_id = ? WHERE entity_id = ?",
                (keep_id, drop_id),
            )
            conn.execute(
                "UPDATE entity_links SET src_entity_id = ? WHERE src_entity_id = ?",
                (keep_id, drop_id),
            )
            conn.execute(
                "UPDATE entity_links SET dst_entity_id = ? WHERE dst_entity_id = ?",
                (keep_id, drop_id),
            )
            # Archiver tout auto-lien resultant de la fusion
            conn.execute(
                "UPDATE entity_links SET archived_at = ? "
                "WHERE src_entity_id = dst_entity_id AND archived_at IS NULL",
                (now,),
            )
            # Dedoublonner les liens actifs (src, dst, relation)
            link_rows = conn.execute(
                "SELECT * FROM entity_links WHERE archived_at IS NULL AND (src_entity_id = ? OR dst_entity_id = ?) "
                "ORDER BY created_at ASC",
                (keep_id, keep_id),
            ).fetchall()
            seen_links: dict[tuple[str, str, str], EntityLink] = {}
            for row in link_rows:
                lnk = _row_to_link(row)
                key = (lnk.src_entity_id, lnk.dst_entity_id, normalize_name(lnk.relation))
                if key in seen_links:
                    primary = seen_links[key]
                    primary.weight += lnk.weight
                    conn.execute(
                        "UPDATE entity_links SET weight = ? WHERE id = ?",
                        (primary.weight, primary.id),
                    )
                    conn.execute(
                        "UPDATE entity_links SET archived_at = ? WHERE id = ?",
                        (now, lnk.id),
                    )
                else:
                    seen_links[key] = lnk

            keep_norm = normalize_name(keep.name)
            merged_aliases: list[str] = []
            seen_norms = {keep_norm}
            for candidate in [*keep.aliases, drop.name, *drop.aliases]:
                c_clean = candidate.strip()
                c_norm = normalize_name(c_clean)
                if c_clean and c_norm and c_norm not in seen_norms:
                    seen_norms.add(c_norm)
                    merged_aliases.append(c_clean)

            new_mentions = keep.mention_count + drop.mention_count
            conn.execute(
                "UPDATE entities SET aliases_json = ?, mention_count = ?, updated_at = ? WHERE id = ?",
                (json.dumps(merged_aliases, ensure_ascii=False), new_mentions, now, keep_id),
            )
            conn.execute(
                "UPDATE entities SET merged_into = ?, updated_at = ? WHERE id = ?",
                (keep_id, now, drop_id),
            )
            conn.commit()
        if not keep_emb:
            return

    def modified_since(self, iso: str | None) -> list[Entity]:
        if iso is None:
            return [entity for entity, _ in self.list_active()]
        rows = self.storage._fetchall(
            """
            SELECT DISTINCT e.* FROM entities e
            LEFT JOIN facts f ON f.entity_id = e.id AND f.superseded_by IS NULL
            WHERE e.merged_into IS NULL
              AND (e.updated_at > ? OR (f.updated_at IS NOT NULL AND f.updated_at > ?))
            ORDER BY e.updated_at DESC
            """,
            (iso, iso),
        )
        return [_row_to_entity(r) for r in rows]
