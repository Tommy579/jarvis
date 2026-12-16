"""Migration ponctuelle des faits et pages wiki existants vers le cerveau d'entites."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

from jarvis_shared.models import EntityLink, EntityType, Fact, Message, Role, Sensitivity

from .entities import normalize_name, provider_trusted_for_memory
from .schema import utc_now_iso
from .vault import VaultWriter
from .wiki import MANUAL_PAGES

_VALID_TYPES: frozenset[str] = frozenset(
    {"soi", "personne", "projet", "lieu", "organisation", "outil", "sujet"}
)
_SELF_NAMES: frozenset[str] = frozenset({"tom", "utilisateur", "moi", "soi", "user"})


def _coerce_type(raw: Any) -> EntityType:
    val = str(raw or "sujet").strip().lower()
    if val in _VALID_TYPES:
        return val  # type: ignore[return-value]
    return "sujet"


def _parse_json_dict(raw_text: str) -> dict[str, Any]:
    match = re.search(r"\{.*\}", raw_text or "", re.DOTALL)
    if not match:
        return {}
    try:
        parsed = json.loads(match.group(0))
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


async def _classify_batch(batch: list[Fact], router: Any) -> dict[str, dict[str, Any]]:
    lines = [f'- {f.id} (sujet="{f.subject}"): {f.text}' for f in batch]
    prompt = (
        "Pour chacun des faits suivants, indique l'entite principale (nom canonique) et son type "
        "parmi soi|personne|projet|lieu|organisation|outil|sujet.\n"
        "Si un fait parle d'un projet, outil, organisation, lieu ou autre personne (meme si le sujet indique 'Tom'), "
        "rattache-le a cette entite plutot qu'a 'Tom'.\n"
        "Si le fait relie cette entite a d'autres entites (outil utilise, personne, lieu, organisation...), "
        "liste ces liens avec une relation courte (ex. utilise, travaille_sur, habite_a).\n"
        "Faits :\n"
        + "\n".join(lines)
        + '\n\nReponds uniquement en JSON : {"<fact_id>": {"entity": "...", "type": "...", '
        '"liens": [{"relation": "...", "cible": "...", "type": "..."}]}}'
    )
    try:
        delta = await router.complete(
            role="memory",
            messages=[Message(role=Role.USER, content=prompt)],
            temperature=0.0,
        )
        parsed = _parse_json_dict(delta.text)
    except Exception:
        return {}

    result: dict[str, dict[str, Any]] = {}
    for fid, info in parsed.items():
        if isinstance(info, dict) and info.get("entity"):
            raw_links = info.get("liens") or info.get("links") or []
            links: list[dict[str, str]] = []
            for lnk in raw_links if isinstance(raw_links, list) else []:
                if not isinstance(lnk, dict):
                    continue
                relation = str(lnk.get("relation") or "").strip()
                target = str(lnk.get("cible") or lnk.get("target") or "").strip()
                if relation and target:
                    links.append(
                        {"relation": relation, "target": target, "type": str(lnk.get("type") or "")}
                    )
            result[str(fid)] = {
                "entity": str(info["entity"]).strip(),
                "type": str(info.get("type") or "sujet").strip().lower(),
                "links": links,
            }
    return result


def _archive_legacy_wiki_pages(wiki_root: Path) -> int:
    root = wiki_root.resolve()
    if not root.exists():
        return 0
    archived = 0
    archive_dir = root / "_archive"
    for md_file in list(root.rglob("*.md")):
        resolved = md_file.resolve()
        rel = resolved.relative_to(root)
        rel_posix = rel.as_posix()
        if rel_posix in MANUAL_PAGES or rel_posix.startswith("_archive/"):
            continue
        if rel.name in {"index.md", "journal.md"}:
            continue
        if VaultWriter._is_generated_file(resolved):
            continue
        dest = (archive_dir / rel).resolve()
        if not dest.is_relative_to(archive_dir.resolve()):
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(resolved), str(dest))
        archived += 1

    # Nettoyer les sous-dossiers devenus vides (ex: projets/)
    for subdir in sorted(root.rglob("*"), reverse=True):
        if (
            subdir.is_dir()
            and subdir.name != "_archive"
            and not subdir.relative_to(root).as_posix().startswith(".git")
        ):
            try:
                if not any(subdir.iterdir()):
                    subdir.rmdir()
            except OSError:
                pass
    return archived


async def migrate_memory(
    engine: Any,
    router: Any,
    backup_dir: Path | None,
    *,
    use_llm: bool = True,
) -> dict[str, int]:
    """Migre les faits actifs, les personnes et les pages wiki vers le modele d'entites."""
    if backup_dir is not None and engine.storage.db.db_path.is_file():
        from jarvis_core.backup import backup_database

        backup_database(engine.storage.db.db_path, backup_dir)

    self_ent = engine.resolver.ensure_self()

    unattached = [
        fact for fact, _, _ in engine.storage.list_active_facts() if fact.entity_id is None
    ]

    llm_mapping: dict[str, dict[str, Any]] = {}
    trusted = provider_trusted_for_memory(router)
    sendable = [f for f in unattached if trusted or f.sensitivity != Sensitivity.HIGHLY_PRIVATE]
    if use_llm and router is not None and sendable:
        for i in range(0, len(sendable), 20):
            batch = sendable[i : i + 20]
            llm_mapping.update(await _classify_batch(batch, router))

    now = utc_now_iso()
    facts_attached = 0
    for fact in unattached:
        mapped = llm_mapping.get(fact.id)
        if mapped:
            ent_name = mapped["entity"]
            ent_type = _coerce_type(mapped.get("type"))
            if ent_type == "soi" or normalize_name(ent_name) in _SELF_NAMES:
                target = self_ent
            else:
                target = engine.resolver.resolve(
                    ent_name,
                    type=ent_type,
                    sensitivity=fact.sensitivity,
                    escalate_sensitivity=False,
                )
        else:
            if not fact.subject.strip() or normalize_name(fact.subject) in _SELF_NAMES:
                target = self_ent
            else:
                target = engine.resolver.resolve(fact.subject.strip(), sensitivity=fact.sensitivity)

        engine.storage._exec(
            "UPDATE facts SET entity_id = ?, subject = ?, updated_at = ? WHERE id = ?",
            (target.id, target.name, now, fact.id),
        )
        facts_attached += 1

        for link in (mapped or {}).get("links", []):
            dst_type = _coerce_type(link.get("type"))
            if dst_type == "soi" or normalize_name(link["target"]) in _SELF_NAMES:
                dst = self_ent
            else:
                dst = engine.resolver.resolve(
                    link["target"],
                    type=dst_type,
                    sensitivity=fact.sensitivity,
                    escalate_sensitivity=False,
                )
            engine.entities.add_link(
                EntityLink(
                    src_entity_id=target.id,
                    dst_entity_id=dst.id,
                    relation=link["relation"],
                    fact_id=fact.id,
                )
            )

    # Rattacher les lignes people sans entity_id
    people_rows = engine.storage._fetchall("SELECT id, name FROM people WHERE entity_id IS NULL")
    for prow in people_rows:
        pname = str(prow["name"] or "").strip()
        if not pname:
            continue
        pent = engine.resolver.resolve(pname, type="personne")
        engine.storage._exec(
            "UPDATE people SET entity_id = ? WHERE id = ?",
            (pent.id, str(prow["id"])),
        )

    if use_llm and router is not None:
        await engine.consolidate_nightly_async(router, full=True)

    pages_archived = _archive_legacy_wiki_pages(engine.wiki.root_dir)

    if not use_llm or router is None:
        VaultWriter(engine.wiki, engine.entities).write_all()

    entities_count = len(engine.entities.list_active())
    links_count = len(engine.entities.list_links(include_archived=False))
    return {
        "facts_attached": facts_attached,
        "entities": entities_count,
        "links": links_count,
        "pages_archived": pages_archived,
    }
