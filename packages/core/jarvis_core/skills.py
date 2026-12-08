"""Module de chargement et validation des skills pour Jarvis.

Permet de découvrir, parser et valider les skills situés dans un dossier de skills
(par défaut <repo_root>/skills, surchargeable via JARVIS_SKILLS_DIR).
"""

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml


class SkillValidationError(ValueError):
    """Levée lorsqu'un skill ne respecte pas les critères de validation requis."""

    pass


@dataclass
class Skill:
    """Représente un skill Jarvis chargé et validé."""

    name: str
    description: str
    path: Path
    metadata: Dict[str, Any] = field(default_factory=dict)
    content: str = ""


def _parse_frontmatter_fallback(fm_raw: str) -> Dict[str, Any]:
    """Parseur de secours ligne par ligne si le YAML du frontmatter est non standard."""
    metadata: Dict[str, Any] = {}
    current_key: Optional[str] = None
    current_val_lines: List[str] = []

    def flush_current() -> None:
        nonlocal current_key, current_val_lines
        if current_key:
            val = "\n".join(current_val_lines).strip()
            if (val.startswith('"') and val.endswith('"')) or (
                val.startswith("'") and val.endswith("'")
            ):
                val = val[1:-1]
            metadata[current_key] = val
            current_key = None
            current_val_lines = []

    for line in fm_raw.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            if current_key and current_val_lines:
                current_val_lines.append("")
            continue

        if ":" in line and not line.startswith(" ") and not line.startswith("\t"):
            flush_current()
            key, val = line.split(":", 1)
            current_key = key.strip()
            rem = val.strip()
            current_val_lines = [rem] if rem else []
        elif current_key:
            current_val_lines.append(stripped)

    flush_current()
    return metadata


def _parse_frontmatter(text: str) -> tuple[Dict[str, Any], str]:
    """Parse le frontmatter YAML d'un fichier Markdown délimité par '---'."""
    text = text.lstrip()
    if not text.startswith("---"):
        return {}, text

    parts = text.split("---", 2)
    if len(parts) < 3:
        return {}, text

    fm_raw = parts[1]
    body = parts[2].strip()

    try:
        parsed = yaml.safe_load(fm_raw)
        if isinstance(parsed, dict):
            metadata = {str(k): v for k, v in parsed.items()}
            return metadata, body
        if parsed is None:
            return {}, body
    except yaml.YAMLError:
        pass

    return _parse_frontmatter_fallback(fm_raw), body


def get_default_skills_dir() -> Path:
    """Détermine le dossier par défaut des skills (<repo_root>/skills)."""
    env_dir = os.getenv("JARVIS_SKILLS_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()

    try:
        from jarvis_core.resources import candidate_roots

        for cand in candidate_roots():
            skills_cand = cand / "skills"
            if skills_cand.is_dir():
                return skills_cand
    except Exception:
        pass

    # packages/core/jarvis_core/skills.py -> parents[3] correspond à la racine <repo_root>
    current = Path(__file__).resolve()
    if len(current.parents) > 3:
        repo_candidate = current.parents[3] / "skills"
        if repo_candidate.is_dir():
            return repo_candidate

    for parent in current.parents:
        candidate = parent / "skills"
        if candidate.is_dir():
            return candidate

    if len(current.parents) > 3:
        return current.parents[3] / "skills"
    return Path.cwd() / "skills"


def load_skill(skill_dir: Path) -> Skill:
    """Charge et valide un skill depuis son dossier."""
    skill_file = skill_dir / "SKILL.md"
    if not skill_file.is_file():
        raise SkillValidationError(f"Fichier SKILL.md introuvable dans {skill_dir}")

    try:
        raw_text = skill_file.read_text(encoding="utf-8")
    except Exception as e:
        raise SkillValidationError(f"Impossible de lire {skill_file}: {e}")

    metadata, body = _parse_frontmatter(raw_text)

    # Récupérer name et description depuis le frontmatter ou les métadonnées
    name = metadata.get("name") or metadata.get("title")
    description = metadata.get("description")

    if not name or not isinstance(name, str) or not name.strip():
        raise SkillValidationError(
            f"Le skill dans {skill_dir} n'a pas de champ 'name' valide dans son frontmatter."
        )

    if not description or not isinstance(description, str) or not description.strip():
        raise SkillValidationError(
            f"Le skill dans {skill_dir} n'a pas de champ 'description' valide dans son frontmatter."
        )

    return Skill(
        name=name.strip(),
        description=description.strip(),
        path=skill_dir.resolve(),
        metadata=metadata,
        content=body,
    )


def _iter_skill_subdirs(target_dir: Path) -> List[Path]:
    """Retourne les sous-dossiers candidats triés (hors dossiers cachés/techniques)."""
    return [
        item
        for item in sorted(target_dir.iterdir())
        if item.is_dir() and not item.name.startswith(".") and item.name != "__pycache__"
    ]


def load_skills(skills_dir: Optional[Path] = None) -> List[Skill]:
    """Charge tous les skills valides depuis le dossier de skills (par défaut <repo_root>/skills)."""
    target_dir = skills_dir or get_default_skills_dir()
    if not target_dir.is_dir():
        return []

    skills: List[Skill] = []
    for item in _iter_skill_subdirs(target_dir):
        if (item / "SKILL.md").is_file():
            skills.append(load_skill(item))
    return skills


def discover_skills(skills_dir: Optional[Path] = None) -> List[Skill]:
    """Découvre tous les sous-dossiers contenant SKILL.md dans le dossier des skills."""
    return load_skills(skills_dir)


def validate_skills_dir(skills_dir: Optional[Path] = None) -> List[Skill]:
    """Valide strictement l'ensemble des skills du dossier et retourne la liste des skills chargés."""
    target_dir = skills_dir or get_default_skills_dir()
    if not target_dir.is_dir():
        raise SkillValidationError(f"Dossier de skills introuvable : {target_dir}")

    skills: List[Skill] = []
    seen_names: Dict[str, Path] = {}
    errors: List[str] = []

    for item in _iter_skill_subdirs(target_dir):
        try:
            skill = load_skill(item)
        except SkillValidationError as exc:
            errors.append(str(exc))
            continue

        if skill.name in seen_names:
            errors.append(
                f"Nom de skill dupliqué '{skill.name}' dans {item} et {seen_names[skill.name]}"
            )
            continue

        seen_names[skill.name] = item
        skills.append(skill)

    if errors:
        raise SkillValidationError(
            f"{len(errors)} erreur(s) de validation dans {target_dir}:\n- " + "\n- ".join(errors)
        )

    return skills
