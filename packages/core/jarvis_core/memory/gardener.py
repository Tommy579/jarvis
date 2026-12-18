"""Jardinier nocturne : fusion d'entites, revue des faits, archivage du bruit et resumes."""

from __future__ import annotations

import asyncio
import json
import os
import re
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any

from jarvis_shared.models import Entity, Message, Role, Sensitivity

from .engine import MEMORY_LLM_TIMEOUT_S
from .entities import normalize_name, provider_trusted_for_memory
from .schema import utc_now_iso

if TYPE_CHECKING:
    from .engine import MemoryEngine


class MemoryGardener:
    """Consolide la memoire par entite lors du menage nocturne ou de la migration."""

    LAST_GARDEN_KEY = "memory.last_garden_at"
    # Fiches non relues (plafond atteint ou echec) : reprises en priorite au passage suivant.
    PENDING_KEY = "memory.garden_pending"
    # Paires que le modele a jugees distinctes : on ne les redemande plus.
    REJECTED_KEY = "memory.merge_rejected"

    def __init__(self, engine: MemoryEngine, max_entities: int | None = None) -> None:
        self.engine = engine
        if max_entities is None:
            raw_max = os.environ.get("JARVIS_MEMORY_GARDEN_MAX", "30")
            try:
                max_entities = max(1, int(raw_max))
            except ValueError:
                max_entities = 30
        self.max_entities = max_entities

    def _load_list(self, key: str) -> list[str]:
        raw = self.engine.storage.db.get_setting(key)
        if not raw:
            return []
        try:
            data = json.loads(raw) if isinstance(raw, str) else raw
        except (TypeError, ValueError):
            return []
        return [str(x) for x in data] if isinstance(data, list) else []

    def _save_list(self, key: str, values: list[str]) -> None:
        self.engine.storage.db.set_setting(key, json.dumps(values))

    @staticmethod
    def _pair_key(a: str, b: str) -> str:
        return "|".join(sorted((a, b)))

    @staticmethod
    def _parse_json_object(raw_text: str) -> dict[str, Any] | None:
        match = re.search(r"\{.*\}", raw_text or "", re.DOTALL)
        if not match:
            return None
        try:
            parsed = json.loads(match.group(0))
        except json.JSONDecodeError:
            return None
        return parsed if isinstance(parsed, dict) else None

    async def _maybe_merge_entities(
        self, router: Any, changed_ids: set[str] | None, trusted: bool
    ) -> int:
        """Propose au modele les paires de fiches proches ; changed_ids=None compare tout."""
        if router is None:
            return 0
        active = [
            (e, emb)
            for e, emb in self.engine.entities.list_active()
            if e.type != "soi" and (trusted or e.sensitivity != Sensitivity.HIGHLY_PRIVATE)
        ]
        rejected = set(self._load_list(self.REJECTED_KEY))
        merged_count = 0
        calls = 0
        retired_ids: set[str] = set()

        for i, (e1, emb1) in enumerate(active):
            if e1.id in retired_ids:
                continue
            tokens1 = set(normalize_name(e1.name).split())
            for e2, emb2 in active[i + 1 :]:
                if e2.id in retired_ids or e2.type != e1.type:
                    continue
                if (
                    changed_ids is not None
                    and e1.id not in changed_ids
                    and e2.id not in changed_ids
                ):
                    continue
                key = self._pair_key(e1.id, e2.id)
                if key in rejected:
                    continue
                tokens2 = set(normalize_name(e2.name).split())
                # Inclusion par mots entiers : « Heartbeat » ⊂ « Heartbeat App », pas « app » ⊂ « whatsapp ».
                name_contained = bool(tokens1 and tokens2) and (
                    tokens1 <= tokens2 or tokens2 <= tokens1
                )
                sim = self.engine.embedder.cosine_similarity(emb1, emb2) if emb1 and emb2 else 0.0
                if sim < 0.92 and not name_contained:
                    continue
                if calls >= self.max_entities:
                    self._save_list(self.REJECTED_KEY, sorted(rejected))
                    return merged_count

                prompt = (
                    "Ces deux fiches designent-elles la meme entite ?\n"
                    f"1) {e1.name} (type={e1.type}, aliases={e1.aliases})\n"
                    f"2) {e2.name} (type={e2.type}, aliases={e2.aliases})\n"
                    'Reponds uniquement en JSON : {"meme_entite": true} ou {"meme_entite": false}.'
                )
                calls += 1
                try:
                    delta = await asyncio.wait_for(
                        router.complete(
                            role="memory",
                            messages=[Message(role=Role.USER, content=prompt)],
                            temperature=0.0,
                        ),
                        timeout=MEMORY_LLM_TIMEOUT_S,
                    )
                    parsed = self._parse_json_object(delta.text)
                except Exception:
                    continue
                if parsed is None:
                    continue
                if not parsed.get("meme_entite"):
                    rejected.add(key)
                    continue

                keep, drop = (e1, e2) if e1.mention_count >= e2.mention_count else (e2, e1)
                self.engine.entities.merge(keep.id, drop.id)
                retired_ids.add(drop.id)
                merged_count += 1
                if drop.id == e1.id:
                    break

        self._save_list(self.REJECTED_KEY, sorted(rejected))
        return merged_count

    async def _review_entity(
        self, entity: Entity, router: Any, trusted: bool = False
    ) -> dict[str, int]:
        if entity.sensitivity == Sensitivity.HIGHLY_PRIVATE and not trusted:
            return {"duplicates": 0, "contradictions": 0, "summary": 0}
        facts = [
            f
            for f in self.engine.entities.facts_for(entity.id)
            if trusted or f.sensitivity != Sensitivity.HIGHLY_PRIVATE
        ]
        if not facts:
            return {"duplicates": 0, "contradictions": 0, "summary": 0}

        valid_ids = {f.id for f in facts}
        facts_lines = "\n".join(f"- {f.id} ({f.created_at}): {f.text}" for f in facts)
        prompt = (
            f"Revue de la fiche '{entity.name}' (type={entity.type}).\n"
            "Faits actifs :\n"
            f"{facts_lines}\n\n"
            "Identifie :\n"
            "1. Les doublons stricts ou redondants a archiver.\n"
            "2. Les contradictions (garde le fait le plus recent/exact, archive les autres).\n"
            "3. Un resume concis en 3 a 5 lignes en francais.\n"
            "Format JSON strict :\n"
            '{"doublons":["fact_..."],"contradictions":[{"garder":"fact_...","archiver":["fact_..."]}],"resume":"..."}'
        )
        delta = await asyncio.wait_for(
            router.complete(
                role="memory",
                messages=[Message(role=Role.USER, content=prompt)],
                temperature=0.0,
            ),
            timeout=MEMORY_LLM_TIMEOUT_S,
        )
        parsed = self._parse_json_object(delta.text)
        if parsed is None:
            raise ValueError("JSON de revue invalide")

        dup_count = 0
        for fid in parsed.get("doublons") or []:
            if isinstance(fid, str) and fid in valid_ids:
                self.engine.entities.archive_fact(fid, "fusion")
                dup_count += 1

        contra_count = 0
        for item in parsed.get("contradictions") or []:
            if not isinstance(item, dict):
                continue
            keep_id = item.get("garder")
            if not isinstance(keep_id, str) or keep_id not in valid_ids:
                continue
            for old_id in item.get("archiver") or []:
                if isinstance(old_id, str) and old_id in valid_ids and old_id != keep_id:
                    self.engine.entities.archive_fact(old_id, "remplace", keep_id)
                    contra_count += 1

        summary_count = 0
        new_summary = parsed.get("resume")
        if isinstance(new_summary, str) and new_summary.strip():
            fresh = self.engine.entities.get(entity.id) or entity
            fresh.summary = new_summary.strip()
            fresh.updated_at = utc_now_iso()
            emb = self.engine.embedder.embed(" ".join([fresh.name, *fresh.aliases]))
            self.engine.entities.upsert(fresh, emb)
            summary_count = 1

        return {
            "duplicates": dup_count,
            "contradictions": contra_count,
            "summary": summary_count,
        }

    def archive_noise(self, now: datetime | None = None) -> int:
        ref_now = now or datetime.now(timezone.utc)
        cutoff = (ref_now - timedelta(days=60)).isoformat()
        archived = 0
        for fact, _, use_count in self.engine.storage.list_active_facts():
            if fact.importance < 0.3 and use_count == 0 and fact.created_at < cutoff:
                self.engine.entities.archive_fact(fact.id, "bruit")
                archived += 1
        return archived

    async def run(
        self,
        router: Any,
        now: datetime | None = None,
        full: bool = False,
        on_done: Callable[[dict[str, int]], None] | None = None,
    ) -> dict[str, int]:
        ref_now = now or datetime.now(timezone.utc)
        last_garden = None if full else self.engine.storage.db.get_setting(self.LAST_GARDEN_KEY)
        pending = [] if full else self._load_list(self.PENDING_KEY)
        trusted = provider_trusted_for_memory(router)

        modified = self.engine.entities.modified_since(last_garden)
        changed_ids = None if last_garden is None else {e.id for e in modified}
        merged_entities = await self._maybe_merge_entities(router, changed_ids, trusted)

        # File de revue : d'abord les fiches restees en attente, puis les fiches modifiees.
        active_by_id = {e.id: e for e, _ in self.engine.entities.list_active()}
        queue: list[str] = []
        for eid in [*pending, *(e.id for e in modified)]:
            if eid in active_by_id and eid not in queue:
                queue.append(eid)

        archived_duplicates = 0
        archived_contradictions = 0
        summaries_rewritten = 0
        skipped_entities = 0
        still_pending: list[str] = list(queue)

        if router is not None:
            to_review, still_pending = queue[: self.max_entities], queue[self.max_entities :]
            for eid in to_review:
                try:
                    stats = await self._review_entity(active_by_id[eid], router, trusted)
                    archived_duplicates += stats["duplicates"]
                    archived_contradictions += stats["contradictions"]
                    summaries_rewritten += stats["summary"]
                except Exception:
                    skipped_entities += 1
                    still_pending.append(eid)
        self._save_list(self.PENDING_KEY, still_pending)

        archived_noise = self.archive_noise(now=ref_now)
        cutoff_90d = (ref_now - timedelta(days=90)).isoformat()
        purged_episodes = self.engine.storage.purge_old_raw_episodes(cutoff_90d)

        self.engine.storage.db.set_setting(
            self.LAST_GARDEN_KEY, max(ref_now.isoformat(), utc_now_iso())
        )

        result: dict[str, int] = {
            "merged_entities": merged_entities,
            "archived_duplicates": archived_duplicates,
            "archived_contradictions": archived_contradictions,
            "archived_noise": archived_noise,
            "summaries_rewritten": summaries_rewritten,
            "skipped_entities": skipped_entities,
            "purged_episodes": purged_episodes,
        }
        if on_done is not None:
            on_done(result)
        return result
