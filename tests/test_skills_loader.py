"""Tests pour le module de skills de Jarvis (chargement, validation et inventaire)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "packages" / "core"))

from jarvis_core.skills import (  # noqa: E402
    Skill,
    SkillValidationError,
    discover_skills,
    get_default_skills_dir,
    load_skill,
    load_skills,
    validate_skills_dir,
)

# Inventaire exact et vérifié des 77 skills Antigravity (~/.gemini) + ~/.agents/skills
EXPECTED_SKILL_DIRS: frozenset[str] = frozenset(
    {
        "agy-customizations",
        "antigravity_guide",
        "apple-liquid-glass",
        "ascii-ansi-colorizer",
        "ascii-art",
        "ascii-cli-logo-banner",
        "ascii-cli-logo-banner-figletjs",
        "ascii-cli-logo-banner-python",
        "ascii-diagram-boxflow",
        "ascii-image-to-ascii",
        "ascii-mini-charts",
        "ascii-motd-profile-banner",
        "ascii-progress-and-spinner",
        "ascii-table-renderer",
        "ascii-terminal-animation-pack",
        "ascii-text-art-library",
        "ascii-video",
        "automation",
        "banner-design",
        "best-practices",
        "brand",
        "chrome-extensions",
        "cli-ascii-logo",
        "color-theory-site",
        "computer-use",
        "conformite-legale-france",
        "conversations",
        "design",
        "design-system",
        "design-taste-frontend",
        "find-skills",
        "gdocs",
        "gdrive",
        "generative_ui",
        "gmail",
        "humanizer",
        "impeccable",
        "mcp-app-development",
        "migrate-agent-settings",
        "migrate-workflows",
        "modern-web-guidance",
        "motion",
        "native_swarm",
        "noia",
        "notion-database-designer",
        "notion-knowledge-capture",
        "notion-meeting-intelligence",
        "notion-research-documentation",
        "notion-setup",
        "notion-spec-to-implementation",
        "notion-weekly-project-digest",
        "openspec-apply-change",
        "openspec-archive-change",
        "openspec-explore",
        "openspec-propose",
        "permissioned-github",
        "plain-writing",
        "plugin",
        "ponytail",
        "ponytail-audit",
        "ponytail-debt",
        "ponytail-gain",
        "ponytail-help",
        "ponytail-review",
        "redesign-screen",
        "reverse-skill",
        "run-workflow",
        "search",
        "slides",
        "supabase",
        "supabase-postgres-best-practices",
        "swarm_monitor",
        "swarm_narrator",
        "swarm_pane",
        "ui-plugin-navigation",
        "ui-styling",
        "ui-ux-pro-max",
        "unslop",
        "web-design",
    }
)

# Exemples de skills hors-scope (issus d'autres agents comme Hermes) qui ne doivent pas être présents
OUT_OF_SCOPE_SKILLS: frozenset[str] = frozenset(
    {
        "agent-browser-control",
        "airtable",
        "apple-notes",
        "apple-reminders",
        "architecture-diagram",
        "arxiv",
        "baoyu-infographic",
        "blocked-page-recovery",
        "blogwatcher",
        "box",
    }
)


def _walk_skill_dir_names(root: Path) -> set[str]:
    names: set[str] = set()
    if not root.exists():
        return names
    for cur_root, _dirs, files in os.walk(root, followlinks=True):
        if "SKILL.md" in files:
            names.add(Path(cur_root).name)
    return names


def test_get_default_skills_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("JARVIS_SKILLS_DIR", raising=False)
    default_dir = get_default_skills_dir()
    assert isinstance(default_dir, Path)
    assert default_dir == (REPO_ROOT / "skills").resolve()
    assert default_dir.is_dir()

    custom_dir = tmp_path / "custom_skills"
    custom_dir.mkdir()
    monkeypatch.setenv("JARVIS_SKILLS_DIR", str(custom_dir))
    assert get_default_skills_dir() == custom_dir.resolve()


def test_load_valid_skill(tmp_path: Path) -> None:
    skill_dir = tmp_path / "my-skill"
    skill_dir.mkdir()
    skill_file = skill_dir / "SKILL.md"
    skill_file.write_text(
        "---\nname: my-skill\ndescription: >-\n  A test skill description\n  spanning two lines.\n---\n\n# Body content",
        encoding="utf-8",
    )

    skill = load_skill(skill_dir)
    assert isinstance(skill, Skill)
    assert skill.name == "my-skill"
    assert skill.description == "A test skill description spanning two lines."
    assert not skill.description.startswith(">-")
    assert skill.path == skill_dir.resolve()
    assert "Body content" in skill.content


def test_load_invalid_skill_missing_fields(tmp_path: Path) -> None:
    skill_dir = tmp_path / "bad-skill"
    skill_dir.mkdir()
    skill_file = skill_dir / "SKILL.md"
    skill_file.write_text("---\nname: only-name\n---\n\nBody", encoding="utf-8")

    with pytest.raises(SkillValidationError):
        load_skill(skill_dir)


def test_load_and_discover_skills(tmp_path: Path) -> None:
    skills_dir = tmp_path / "skills"
    skills_dir.mkdir()

    s1 = skills_dir / "skill-one"
    s1.mkdir()
    (s1 / "SKILL.md").write_text("---\nname: s1\ndescription: desc1\n---", encoding="utf-8")

    s2 = skills_dir / "skill-two"
    s2.mkdir()
    (s2 / "SKILL.md").write_text("---\nname: s2\ndescription: desc2\n---", encoding="utf-8")

    loaded = load_skills(skills_dir)
    discovered = discover_skills(skills_dir)
    assert len(loaded) == 2
    assert {s.name for s in loaded} == {"s1", "s2"}
    assert [s.name for s in discovered] == [s.name for s in loaded]


def test_validate_skills_dir_rejects_missing_skill_md_and_duplicates(tmp_path: Path) -> None:
    skills_dir = tmp_path / "skills"
    skills_dir.mkdir()
    (skills_dir / "orphan-dir").mkdir()

    with pytest.raises(SkillValidationError):
        validate_skills_dir(skills_dir)

    (skills_dir / "orphan-dir" / "SKILL.md").write_text(
        "---\nname: dup-skill\ndescription: first\n---", encoding="utf-8"
    )
    second = skills_dir / "second-dir"
    second.mkdir()
    (second / "SKILL.md").write_text(
        "---\nname: dup-skill\ndescription: second\n---", encoding="utf-8"
    )

    with pytest.raises(SkillValidationError, match="dupliqué"):
        validate_skills_dir(skills_dir)


def test_load_and_validate_skills_dir_real_repo(monkeypatch: pytest.MonkeyPatch) -> None:
    """Vérifie que load_skills() et validate_skills_dir() chargent et valident 100% des 77 skills sans erreur."""
    monkeypatch.delenv("JARVIS_SKILLS_DIR", raising=False)
    repo_skills = get_default_skills_dir()
    assert repo_skills == (REPO_ROOT / "skills").resolve()

    loaded = load_skills()
    validated = validate_skills_dir()

    assert len(loaded) == len(EXPECTED_SKILL_DIRS) == 79
    assert len(validated) == len(EXPECTED_SKILL_DIRS) == 79
    assert {s.path.name for s in loaded} == EXPECTED_SKILL_DIRS
    assert {s.path.name for s in validated} == EXPECTED_SKILL_DIRS

    for skill in validated:
        assert skill.name.strip()
        assert skill.description.strip()
        assert not skill.description.startswith(">-")
        assert (skill.path / "SKILL.md").is_file()


def test_external_skills_presence() -> None:
    """Vérifie que l'inventaire jarvis/skills correspond exactement aux skills Antigravity (~/.gemini) et ~/.agents/skills."""
    repo_skills = REPO_ROOT / "skills"
    actual_dirs = {d.name for d in repo_skills.iterdir() if d.is_dir()}
    assert actual_dirs == EXPECTED_SKILL_DIRS

    agents_skills = _walk_skill_dir_names(Path.home() / ".agents" / "skills")
    for name in agents_skills:
        assert (repo_skills / name / "SKILL.md").is_file(), (
            f"Skill externe ~/.agents/skills/{name} manquant dans jarvis/skills"
        )

    antigravity_skills = _walk_skill_dir_names(Path.home() / ".gemini")
    for name in antigravity_skills:
        assert (repo_skills / name / "SKILL.md").is_file(), (
            f"Skill Antigravity {name} manquant dans jarvis/skills"
        )

    if agents_skills or antigravity_skills:
        assert actual_dirs == (agents_skills | antigravity_skills)


def test_no_out_of_scope_skills() -> None:
    """Vérifie l'absence de skills hors-scope dans jarvis/skills."""
    repo_skills = REPO_ROOT / "skills"
    actual_dirs = {d.name for d in repo_skills.iterdir() if d.is_dir()}

    leaked_known = actual_dirs & OUT_OF_SCOPE_SKILLS
    assert not leaked_known, f"Skills hors-scope détectés : {sorted(leaked_known)}"

    hermes_skills = _walk_skill_dir_names(Path.home() / ".hermes" / "skills")
    if hermes_skills:
        in_scope = _walk_skill_dir_names(
            Path.home() / ".agents" / "skills"
        ) | _walk_skill_dir_names(Path.home() / ".gemini")
        hermes_only = hermes_skills - in_scope
        leaked_hermes = actual_dirs & hermes_only
        assert not leaked_hermes, (
            f"Skills exclusivement Hermes présents dans jarvis/skills : {sorted(leaked_hermes)}"
        )


@pytest.mark.parametrize(
    "bad_content",
    [
        "---\nname: only-name\n---\nBody",
        "---\ndescription: only-desc\n---\nBody",
        "No frontmatter at all",
        "---\nname: \ndescription: empty name\n---\nBody",
    ],
)
def test_load_invalid_skill_variants(tmp_path: Path, bad_content: str) -> None:
    skill_dir = tmp_path / "bad-skill"
    skill_dir.mkdir()
    (skill_dir / "SKILL.md").write_text(bad_content, encoding="utf-8")

    with pytest.raises(SkillValidationError):
        load_skill(skill_dir)


def test_runtime_and_telegram_skills_wiring(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Vérifie le branchement du chargeur de skills dans JarvisRuntime et _tg_format_skills."""
    from jarvis_core.api.server import JarvisCoreState, _tg_format_skills

    monkeypatch.delenv("JARVIS_SKILLS_DIR", raising=False)
    state = JarvisCoreState(data_dir=tmp_path)
    rt = state.ensure_runtime()

    assert rt.skills_dir == (REPO_ROOT / "skills").resolve()
    assert len(rt.skills) == len(EXPECTED_SKILL_DIRS) == 79

    summary = _tg_format_skills(state)
    assert "Skills et outils" in summary
    assert "79 skill(s)" in summary

    filtered = _tg_format_skills(state, query="notion")
    assert "notion-setup" in filtered
