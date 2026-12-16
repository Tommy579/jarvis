"""Generation du dossier Obsidian (une page par entite, index, journal) depuis SQLite."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

from jarvis_shared.models import Entity, EntityLink, Fact, Sensitivity

from .entities import EntityStore
from .wiki import MANUAL_PAGES, MarkdownWiki

TYPE_FOLDERS: dict[str, str] = {
    "soi": "",
    "personne": "Personnes",
    "projet": "Projets",
    "lieu": "Lieux",
    "organisation": "Organisations",
    "outil": "Outils",
    "sujet": "Sujets",
}

GENERATED_BANNER = "> Page générée par Jarvis — ne pas éditer"
_UNSAFE_CHARS_RE = re.compile(r'[/\\:*?"<>|#^[\]]')


def wikilink(target: str, name: str) -> str:
    """Lien Obsidian vers le fichier `target` (sans .md), affiche sous `name`."""
    return f"[[{target}]]" if target == name else f"[[{target}|{name}]]"


def safe_filename(name: str) -> str:
    """Assainit un nom d'entite pour obtenir un nom de fichier sur."""
    cleaned = _UNSAFE_CHARS_RE.sub(" ", name or "")
    cleaned = " ".join(cleaned.split()).strip(" .")
    if len(cleaned) > 120:
        cleaned = cleaned[:120].strip(" .")
    return cleaned or "sans-nom"


class VaultWriter:
    """Genere les fiches Markdown Obsidian a partir de EntityStore."""

    def __init__(self, wiki: MarkdownWiki, store: EntityStore) -> None:
        self.wiki = wiki
        self.store = store

    @staticmethod
    def _is_generated_file(path: Path) -> bool:
        try:
            head = path.read_text(encoding="utf-8")[:400]
        except OSError:
            return False
        return "generated: jarvis" in head

    @staticmethod
    def render_entity(
        entity: Entity,
        facts: list[Fact],
        links: list[EntityLink],
        names_by_id: dict[str, str],
        link_targets: dict[str, str] | None = None,
    ) -> str:
        aliases_json = json.dumps(entity.aliases, ensure_ascii=False)
        lines: list[str] = [
            "---",
            f"id: {entity.id}",
            f"type: {entity.type}",
            f"aliases: {aliases_json}",
            f"updated: {entity.updated_at}",
            "generated: jarvis",
            "---",
            "",
            GENERATED_BANNER,
            "",
            f"# {entity.name}",
            "",
        ]
        if entity.summary.strip():
            lines.extend([entity.summary.strip(), ""])

        visible_facts = [f for f in facts if f.sensitivity != Sensitivity.HIGHLY_PRIVATE]
        lines.append("## Faits")
        if visible_facts:
            for fact in visible_facts:
                lines.append(f"- {fact.text}")
        else:
            lines.append("- Aucun fait actif.")
        lines.append("")

        link_lines: list[str] = []
        seen_links: set[tuple[str, str]] = set()  # (relation, id de la fiche cible)
        for lnk in links:
            other_id = lnk.dst_entity_id if lnk.src_entity_id == entity.id else lnk.src_entity_id
            target_name = names_by_id.get(other_id)
            if not target_name:
                continue
            key = (lnk.relation, other_id)
            if key in seen_links:
                continue
            seen_links.add(key)
            target = (link_targets or {}).get(other_id, target_name)
            if lnk.src_entity_id == entity.id:
                link_lines.append(f"- {lnk.relation} → {wikilink(target, target_name)}")
            else:
                link_lines.append(f"- ← {wikilink(target, target_name)} ({lnk.relation})")

        lines.append("## Liens")
        if link_lines:
            lines.extend(link_lines)
        else:
            lines.append("- Aucun lien.")
        lines.append("")
        return "\n".join(lines)

    def _allocate_path(self, entity: Entity, used_rel_paths: set[str]) -> Path:
        root = self.wiki.root_dir.resolve()
        folder = TYPE_FOLDERS.get(entity.type, "Sujets")
        base_name = "Tom" if entity.type == "soi" else safe_filename(entity.name)

        candidates = [
            base_name,
            f"{base_name} ({entity.type})",
            f"{base_name} ({entity.id[:8]})",
        ]
        for cand in candidates:
            rel = f"{folder}/{cand}.md" if folder else f"{cand}.md"
            if rel.lower() not in used_rel_paths:
                target = (root / rel).resolve()
                if target.is_relative_to(root):
                    used_rel_paths.add(rel.lower())
                    return target

        fallback_rel = (
            f"{folder}/{base_name}-{entity.id}.md" if folder else f"{base_name}-{entity.id}.md"
        )
        used_rel_paths.add(fallback_rel.lower())
        return (root / fallback_rel).resolve()

    def write_all(self, journal_entry: str | None = None) -> dict[str, int]:
        root = self.wiki.root_dir.resolve()
        root.mkdir(parents=True, exist_ok=True)

        active = self.store.list_visible()
        names_by_id = {e.id: e.name for e in active}

        used_rel_paths: set[str] = {"index.md", "journal.md", *(m.lower() for m in MANUAL_PAGES)}
        written_files: set[Path] = set()
        written_count = 0

        ordered = sorted(active, key=lambda e: (e.type, e.name.lower(), e.id))
        paths = {e.id: self._allocate_path(e, used_rel_paths) for e in ordered}
        # Lien par nom de fichier seul si unique dans le dossier, sinon par chemin relatif.
        stem_counts: dict[str, int] = {}
        for path in paths.values():
            stem_counts[path.stem.lower()] = stem_counts.get(path.stem.lower(), 0) + 1
        link_targets = {
            eid: (
                path.stem
                if stem_counts[path.stem.lower()] == 1
                else path.relative_to(root).with_suffix("").as_posix()
            )
            for eid, path in paths.items()
        }

        by_type: dict[str, list[tuple[Entity, str]]] = {}
        for entity in ordered:
            target = paths[entity.id]
            target.parent.mkdir(parents=True, exist_ok=True)
            facts = self.store.facts_for(entity.id)
            links = self.store.list_links(entity.id)
            content = self.render_entity(entity, facts, links, names_by_id, link_targets)
            target.write_text(content, encoding="utf-8")
            written_files.add(target)
            written_count += 1
            rel_str = target.relative_to(root).as_posix()
            by_type.setdefault(entity.type, []).append((entity, rel_str))

        # Index
        index_lines = [
            "---",
            "generated: jarvis",
            f"updated: {datetime.now(timezone.utc).isoformat()}",
            "---",
            "",
            GENERATED_BANNER,
            "",
            "# Index de la mémoire",
            "",
        ]
        for etype, items in sorted(by_type.items()):
            index_lines.append(f"## {TYPE_FOLDERS.get(etype) or 'Profil'}")
            for ent, rel_str in items:
                index_lines.append(f"- {wikilink(link_targets[ent.id], ent.name)}")
            index_lines.append("")
        index_path = root / "index.md"
        index_path.write_text("\n".join(index_lines), encoding="utf-8")
        written_files.add(index_path)

        # Journal
        if journal_entry is not None and journal_entry.strip():
            journal_path = root / "journal.md"
            today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            header = f"## {today_str}\n\n{journal_entry.strip()}\n\n"
            if journal_path.exists():
                existing = journal_path.read_text(encoding="utf-8")
                if existing.startswith("# Journal"):
                    rest = existing.split("\n", 1)[1].lstrip("\n")
                    journal_path.write_text(
                        f"# Journal mémoire\n\n{header}{rest}", encoding="utf-8"
                    )
                else:
                    journal_path.write_text(
                        f"# Journal mémoire\n\n{header}{existing}", encoding="utf-8"
                    )
            else:
                journal_path.write_text(f"# Journal mémoire\n\n{header}", encoding="utf-8")
            written_files.add(journal_path)

        # Supprimer les anciennes pages generees qui ne correspondent plus a une entite active
        removed_count = 0
        for md_file in root.rglob("*.md"):
            resolved = md_file.resolve()
            rel_str = resolved.relative_to(root).as_posix()
            if rel_str in MANUAL_PAGES or rel_str.startswith("_archive/"):
                continue
            if resolved in written_files or resolved.name in {"index.md", "journal.md"}:
                continue
            if self._is_generated_file(resolved):
                resolved.unlink()
                removed_count += 1

        return {"written": written_count, "removed": removed_count}
