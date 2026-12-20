"""Tri complet de la memoire : conservation de l'utile, archivage du bruit/errone, confidentialite et elagage."""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any

from jarvis_shared.models import Fact, Message, Role, Sensitivity

from .gardener import MemoryGardener
from .schema import utc_now_iso
from .vault import VaultWriter

_PROTECTED_SOURCES: frozenset[str] = frozenset({"onboarding", "tool_memory_save", "librefm"})


def _parse_decisions_json(raw_text: str) -> dict[str, str]:
    match = re.search(r"\{.*\}", raw_text or "", re.DOTALL)
    if not match:
        return {}
    try:
        parsed = json.loads(match.group(0))
    except json.JSONDecodeError:
        return {}
    if not isinstance(parsed, dict):
        return {}
    raw_map = parsed.get("decisions") if isinstance(parsed.get("decisions"), dict) else parsed
    if not isinstance(raw_map, dict):
        return {}
    out: dict[str, str] = {}
    for fid, verdict in raw_map.items():
        if isinstance(fid, str) and isinstance(verdict, str):
            v = verdict.strip().lower()
            if v in {"keep", "bruit", "errone", "tres_prive"}:
                out[fid] = v
    return out


async def _triage_batch(
    batch: list[Fact],
    router: Any,
    sem: asyncio.Semaphore,
) -> dict[str, str]:
    lines = [
        f"- {f.id} | entite={f.subject} | pred={f.predicate} | conf={f.confidence:.2f} | sens={f.sensitivity.value} : {f.text}"
        for f in batch
    ]
    prompt = (
        "Tu fais le tri strict de la memoire de Tom (assistant personnel Jarvis).\n"
        "Pour chaque fait ci-dessous, renvoie exactement une decision parmi :\n"
        "- 'keep' : fait durable, fiable, utile (identite, etudes, projets, habitudes stables, gouts reels, proches importants, lieux/outils recurrents).\n"
        "- 'bruit' : anecdote ponctuelle (une soiree, un trajet en bus, un repas), blague/taquinerie prise au premier degre, micro-detail sans interet sur un tiers, ou doublon.\n"
        "- 'errone' : confusion d'homonyme, entite mal typee, phrase absurde, speculation ou information manifestement fausse.\n"
        "- 'tres_prive' : fait utile a garder mais sensible (sante, allergies, finances, conflits intimes/sentimentaux, secrets).\n\n"
        "Faits :\n"
        + "\n".join(lines)
        + '\n\nReponds UNIQUEMENT en JSON : {"decisions": {"fact_...": "keep|bruit|errone|tres_prive"}}'
    )
    async with sem:
        try:
            delta = await router.complete(
                role="memory",
                messages=[Message(role=Role.USER, content=prompt)],
                temperature=0.0,
            )
            return _parse_decisions_json(delta.text)
        except Exception:
            return {}


async def triage_memory(
    engine: Any,
    router: Any,
    *,
    backup_dir: Path | None = None,
    batch_size: int = 40,
    concurrency: int = 5,
) -> dict[str, int]:
    """Trie les faits actifs, fusionne les doublons, elague les orphelins et regenere Obsidian."""
    if backup_dir is not None and engine.storage.db.db_path.is_file():
        from jarvis_core.backup import backup_database

        await asyncio.to_thread(backup_database, engine.storage.db.db_path, backup_dir)

    active_facts = [f for f, _, _ in engine.storage.list_active_facts()]
    facts_before = len(active_facts)
    entities_before = len(engine.entities.list_active())

    to_review = [f for f in active_facts if f.source not in _PROTECTED_SOURCES]
    valid_ids = {f.id: f for f in to_review}

    all_decisions: dict[str, str] = {}
    if router is not None and to_review:
        sem = asyncio.Semaphore(max(1, concurrency))
        batches = [to_review[i : i + batch_size] for i in range(0, len(to_review), batch_size)]
        results = await asyncio.gather(*(_triage_batch(b, router, sem) for b in batches))
        for res in results:
            all_decisions.update(res)

    archived_bruit = 0
    archived_errone = 0
    upgraded_tres_prive = 0
    now = utc_now_iso()

    for fid, verdict in all_decisions.items():
        fact = valid_ids.get(fid)
        if fact is None:
            continue
        if verdict == "bruit":
            engine.entities.archive_fact(fid, "bruit")
            archived_bruit += 1
        elif verdict == "errone":
            engine.entities.archive_fact(fid, "bruit")
            archived_errone += 1
        elif verdict == "tres_prive" and fact.sensitivity != Sensitivity.HIGHLY_PRIVATE:
            engine.storage._exec(
                "UPDATE facts SET sensitivity = 'tres_prive', updated_at = ? WHERE id = ?",
                (now, fid),
            )
            upgraded_tres_prive += 1

    # Fusionner d'eventuels doublons d'entites restants
    merged_entities = 0
    if router is not None:
        merged_entities = await MemoryGardener(engine)._maybe_merge_entities(router, None, False)

    # Elaguer les entites orphelines (hors soi) qui n'ont plus aucun fait actif
    orphans_pruned = 0
    for ent, _ in engine.entities.list_active():
        if ent.type == "soi":
            continue
        if not engine.entities.facts_for(ent.id):
            engine.storage._exec(
                "UPDATE entity_links SET archived_at = ? "
                "WHERE (src_entity_id = ? OR dst_entity_id = ?) AND archived_at IS NULL",
                (now, ent.id, ent.id),
            )
            engine.storage._exec(
                "UPDATE entities SET merged_into = '__archived_orphan__', updated_at = ? WHERE id = ?",
                (now, ent.id),
            )
            orphans_pruned += 1

    facts_after = len(engine.storage.list_active_facts())
    entities_after = len(engine.entities.list_active())
    links_after = len(engine.entities.list_links(include_archived=False))

    journal_entry = (
        f"- Tri complet de la mémoire : {facts_before} → {facts_after} faits actifs\n"
        f"- Bruit archivé : {archived_bruit}, erreurs archivées : {archived_errone}\n"
        f"- Passés en très privé : {upgraded_tres_prive}\n"
        f"- Entités fusionnées : {merged_entities}, orphelines élaguées : {orphans_pruned}"
    )
    await asyncio.to_thread(
        VaultWriter(engine.wiki, engine.entities).write_all, journal_entry=journal_entry
    )
    engine.wiki.commit_changes("Tri complet de la mémoire", force=True)

    return {
        "facts_before": facts_before,
        "facts_after": facts_after,
        "archived_bruit": archived_bruit,
        "archived_errone": archived_errone,
        "upgraded_tres_prive": upgraded_tres_prive,
        "merged_entities": merged_entities,
        "entities_before": entities_before,
        "entities_after": entities_after,
        "orphans_pruned": orphans_pruned,
        "links_after": links_after,
    }
