"""Resolution centralisee des chemins et ressources pour JARVIS 2.0 (source, Docker, PyInstaller).

Lorsque l'application est empaquetee par PyInstaller (`getattr(sys, 'frozen', False)`),
les ressources embarquees (`web/dist`, `config/`, binaire Rust `jarvis_rust_core`) sont
extraites dans `sys._MEIPASS`, tandis que les fichiers utilisateur (`.env`, `jarvis-data/`,
ou une surcharge locale de `config/` et `web/dist/`) vivent a cote de l'executable.
En mode developpement ou Docker, tous ces chemins pointent vers la racine du depot.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

RUST_LIB_FILENAMES: tuple[str, ...] = (
    "jarvis_rust_core.dll",
    "jarvis_rust_core.pyd",
    "libjarvis_rust_core.so",
    "libjarvis_rust_core.dylib",
)

RUST_SOURCE_REL_PATHS: tuple[str, ...] = (
    # Cibles Windows explicites (cargo build --release --target x86_64-pc-windows-msvc)
    "src-rust/target/x86_64-pc-windows-msvc/release/jarvis_rust_core.dll",
    "src-rust/target/x86_64-pc-windows-msvc/release/jarvis_rust_core.pyd",
    "src-rust/target/x86_64-pc-windows-gnu/release/jarvis_rust_core.dll",
    # Cibles par defaut (release puis debug)
    "src-rust/target/release/jarvis_rust_core.dll",
    "src-rust/target/release/jarvis_rust_core.pyd",
    "src-rust/target/release/libjarvis_rust_core.so",
    "src-rust/target/release/libjarvis_rust_core.dylib",
    "src-rust/target/debug/jarvis_rust_core.dll",
    "src-rust/target/debug/jarvis_rust_core.pyd",
    "src-rust/target/debug/libjarvis_rust_core.so",
    "src-rust/target/debug/libjarvis_rust_core.dylib",
)


def is_frozen() -> bool:
    """Vrai si l'application s'execute depuis un bundle PyInstaller gele."""
    return bool(getattr(sys, "frozen", False))


def resolve_bundled_root() -> Path | None:
    """Dossier d'extraction du bundle PyInstaller (`sys._MEIPASS`), ou None hors binaire gele."""
    if not is_frozen():
        return None
    bundled = getattr(sys, "_MEIPASS", None)
    return Path(bundled).resolve() if bundled else None


def resolve_base_root() -> Path:
    """Racine applicative : `JARVIS_APP_ROOT`, dossier de l'exe (si gele) ou racine du depot."""
    override = os.environ.get("JARVIS_APP_ROOT", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[3]


def candidate_roots(base_root: Path | None = None) -> list[Path]:
    """Racines candidates pour les ressources : dossier de l'exe/depot puis `sys._MEIPASS`."""
    roots: list[Path] = []
    for root in (base_root or resolve_base_root(), resolve_bundled_root()):
        if root is not None and root not in roots:
            roots.append(root)
    return roots


def resolve_resource_root(base_root: Path | None = None) -> Path:
    """Racine principale des ressources embarquees (`web/dist`, `config`)."""
    override = os.environ.get("JARVIS_RESOURCE_ROOT", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    roots = candidate_roots(base_root)
    for root in roots:
        if (root / "web" / "dist" / "index.html").is_file() or (root / "config").is_dir():
            return root
    return roots[0]


def resolve_config_dir(base_root: Path | None = None) -> Path:
    """Repertoire `config/` : `JARVIS_CONFIG_DIR`, a cote de l'exe, ou dans `sys._MEIPASS`."""
    override = os.environ.get("JARVIS_CONFIG_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    roots = candidate_roots(base_root)
    for root in roots:
        candidate = root / "config"
        if candidate.is_dir():
            return candidate
    return roots[0] / "config"


def resolve_web_dist(base_root: Path | None = None) -> Path:
    """Repertoire du frontend compile (`web/dist`) : a cote de l'exe ou dans `sys._MEIPASS`."""
    override = os.environ.get("JARVIS_WEB_DIST", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    roots = candidate_roots(base_root)
    for root in roots:
        candidate = root / "web" / "dist"
        if (candidate / "index.html").is_file():
            return candidate
    return roots[0] / "web" / "dist"


def resolve_rust_binary(base_root: Path | None = None) -> Path | None:
    """Chemin vers la bibliotheque native Rust (`jarvis_rust_core`), ou None si absente.

    Cherche dans l'ordre :
    1. `JARVIS_RUST_LIB` si defini explicitement ;
    2. `sys._MEIPASS` et le dossier de l'exe (racine ou sous-dossier `_internal`) en mode gele ;
    3. `src-rust/target/<triple>/release/` et `src-rust/target/{release,debug}/` en dev.
    """
    override = os.environ.get("JARVIS_RUST_LIB", "").strip()
    if override:
        candidate = Path(override).expanduser().resolve()
        return candidate if candidate.is_file() else None

    # En mode gele, priorite a sys._MEIPASS (ou PyInstaller place les `binaries`), puis base_root.
    bundled = resolve_bundled_root()
    base = base_root or resolve_base_root()
    search_roots: list[Path] = []
    for r in (bundled, base, base / "_internal"):
        if r is not None and r not in search_roots:
            search_roots.append(r)

    for root in search_roots:
        for filename in RUST_LIB_FILENAMES:
            direct = root / filename
            if direct.is_file():
                return direct.resolve()
        for rel in RUST_SOURCE_REL_PATHS:
            nested = root / rel
            if nested.is_file():
                return nested.resolve()

    return None
