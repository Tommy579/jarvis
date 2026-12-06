# -*- mode: python ; coding: utf-8 -*-
"""Logique commune des specifications PyInstaller de JARVIS 2.0.

Deux specs s'appuient dessus :

* ``packaging/jarvis_core.spec`` : livraison en dossier (``dist/JARVIS/``), utilisee par
  ``scripts/build_windows.ps1`` et la CI de release.
* ``jarvis.spec`` (racine) : variante « un seul fichier » (``dist/jarvis.exe``), pratique
  pour un test rapide ; les ressources sont alors extraites dans ``sys._MEIPASS``.

Le module ne construit rien lui-meme : PyInstaller fournit ``Analysis``, ``PYZ``, ``EXE``
et ``COLLECT`` dans l'espace de noms du spec, et ``build_bundle`` les utilise.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

# Paquets du workspace : tous leurs sous-modules sont charges dynamiquement (registre
# d'outils, canaux, connecteurs) et doivent donc etre embarques explicitement.
APP_PACKAGES = ("jarvis_core", "jarvis_shared", "jarvis_desktop")

# Imports charges par chaine de caracteres (uvicorn, apscheduler, aiogram, plugins de
# pydantic) : PyInstaller ne les voit pas en analysant les `import` statiques.
EXPLICIT_HIDDENIMPORTS = (
    # Service HTTP
    "uvicorn",
    "uvicorn.config",
    "uvicorn.logging",
    "uvicorn.main",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.loops.asyncio",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.http.h11_impl",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.protocols.websockets.websockets_impl",
    "uvicorn.protocols.websockets.wsproto_impl",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "uvicorn.lifespan.off",
    "fastapi",
    "fastapi.middleware",
    "fastapi.middleware.cors",
    "fastapi.responses",
    "fastapi.staticfiles",
    "starlette",
    "starlette.middleware",
    "starlette.middleware.cors",
    "starlette.responses",
    "starlette.staticfiles",
    "websockets",
    "websockets.legacy",
    "websockets.legacy.server",
    "pydantic",
    "pydantic_settings",
    # Persistance et serialisation
    "sqlite3",
    "sqlite3.dbapi2",
    "json",
    "yaml",
    "dotenv",
    "httpx",
    "httpcore",
    # Planification, canaux, securite
    "apscheduler.triggers.cron",
    "apscheduler.triggers.interval",
    "apscheduler.schedulers.asyncio",
    "aiogram",
    "aiogram.client.session.aiohttp",
    "aiohttp",
    "google.genai",
    "google.genai.types",
    "google.auth",
    "google.oauth2",
    "keyring",
    "keyring.backends.SecretService",
    "keyring.backends.Windows",
    "keyring.backends.macOS",
    "defusedxml.ElementTree",
    # Systeme
    "psutil",
    "jarvis_shared.codegen",
)

# Bibliotheques natives optionnelles (extras `voice` / `memory`) : embarquees si elles
# sont installees, ignorees sinon. Elles ne doivent jamais faire echouer le build.
OPTIONAL_HIDDENIMPORTS = (
    "faster_whisper",
    "faster_whisper.vad",
    "onnxruntime",
    "av",
    "sqlite_vec",
    "fastembed",
    "sounddevice",
    "_sounddevice_data",
    "cv2",
)

# Modules inutiles au binaire (UI Qt/Tk, suites de test, notebooks) : les exclure reduit
# fortement la taille du livrable.
EXCLUDES = (
    "tkinter",
    "matplotlib",
    "PyQt5",
    "PyQt6",
    "PySide2",
    "PySide6",
    "IPython",
    "jupyter",
    "notebook",
    "pytest",
    "tests",
)

# Module Rust (src-rust/) : compile en bibliotheque partagee (crate-type = ["cdylib", "rlib"]),
# PyInstaller l'embarque dans le bundle (`sys._MEIPASS` / dossier du binaire).
RUST_BINARY_GLOBS = (
    "src-rust/target/*/release/jarvis_rust_core.dll",
    "src-rust/target/*/release/jarvis_rust_core.pyd",
    "src-rust/target/*/release/libjarvis_rust_core.so",
    "src-rust/target/*/release/libjarvis_rust_core.dylib",
    "src-rust/target/release/jarvis_rust_core.dll",
    "src-rust/target/release/libjarvis_rust_core.so",
    "src-rust/target/release/libjarvis_rust_core.dylib",
    "src-rust/target/release/jarvis_rust_core.pyd",
    "src-rust/target/debug/jarvis_rust_core.dll",
    "src-rust/target/debug/libjarvis_rust_core.so",
    "src-rust/target/debug/libjarvis_rust_core.dylib",
    "src-rust/target/debug/jarvis_rust_core.pyd",
)


def _module_available(name: str) -> bool:
    """Vrai si le module est importable dans l'environnement de build."""
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def collect_hiddenimports() -> list[str]:
    """Sous-modules des paquets du workspace + imports dynamiques reellement installes."""
    hiddenimports: list[str] = []
    for package in APP_PACKAGES:
        if _module_available(package):
            hiddenimports += collect_submodules(package)
    for name in EXPLICIT_HIDDENIMPORTS:
        if _module_available(name):
            hiddenimports.append(name)
    for name in OPTIONAL_HIDDENIMPORTS:
        if _module_available(name):
            hiddenimports.append(name)
    # Deduplication en conservant l'ordre (lisibilite des journaux PyInstaller).
    return list(dict.fromkeys(hiddenimports))


def collect_datas(root: Path) -> list[tuple[str, str]]:
    """Ressources embarquees : interface compilee, configuration et fichiers de paquets."""
    datas: list[tuple[str, str]] = []

    web_dist = root / "web" / "dist"
    if (web_dist / "index.html").is_file():
        datas.append((str(web_dist), "web/dist"))

    config_dir = root / "config"
    if config_dir.is_dir():
        datas.append((str(config_dir), "config"))

    skills_dir = root / "skills"
    if skills_dir.is_dir():
        datas.append((str(skills_dir), "skills"))

    for extra in (
        ".env.example",
        "README.md",
        "CHANGELOG.md",
        "LICENSE",
        "jarvis_icon.ico",
        "jarvis_icon.png",
    ):
        path = root / extra
        if path.is_file():
            datas.append((str(path), "."))

    # Donnees non-Python des paquets (onboarding/modules.yaml, prompts, gabarits) : elles
    # sont lues via Path(__file__).parent et disparaissent sans cette collecte.
    for package in APP_PACKAGES:
        if _module_available(package):
            datas += collect_data_files(package)

    return datas


def collect_binaries(root: Path) -> list[tuple[str, str]]:
    """Bibliotheques natives du module Rust, si elles ont ete compilees."""
    binaries: list[tuple[str, str]] = []
    seen_names: set[str] = set()
    for pattern in RUST_BINARY_GLOBS:
        for path in sorted(root.glob(pattern)):
            if path.is_file() and path.name not in seen_names:
                seen_names.add(path.name)
                binaries.append((str(path), "."))
    return binaries


def build_bundle(
    root: Path,
    *,
    Analysis: Any,
    PYZ: Any,
    EXE: Any,
    COLLECT: Any,
    onefile: bool = False,
) -> dict[str, Any]:
    """Construit l'analyse et les cibles PyInstaller pour JARVIS 2.0.

    ``onefile=True`` produit un exe unique (ressources extraites dans ``sys._MEIPASS``),
    sinon un dossier ``dist/JARVIS/`` ou ``config/`` et ``web/dist/`` restent modifiables.
    """
    hiddenimports = collect_hiddenimports()
    datas = collect_datas(root)
    binaries = collect_binaries(root)

    icon_file = root / "jarvis_icon.ico"
    icon = str(icon_file) if icon_file.is_file() else None

    analysis = Analysis(
        [str(root / "packaging" / "launcher.py")],
        pathex=[
            str(root),
            str(root / "packages" / "shared"),
            str(root / "packages" / "core"),
            str(root / "packages" / "desktop"),
        ],
        binaries=binaries,
        datas=datas,
        hiddenimports=hiddenimports,
        hookspath=[],
        hooksconfig={},
        runtime_hooks=[],
        excludes=list(EXCLUDES),
        noarchive=False,
    )

    pyz = PYZ(analysis.pure)

    exe_kwargs: dict[str, Any] = {
        "name": "jarvis",
        "debug": False,
        "bootloader_ignore_signals": False,
        "strip": False,
        "upx": False,
        "console": False,
        "disable_windowed_traceback": False,
        "icon": icon,
    }

    if onefile:
        exe = EXE(
            pyz,
            analysis.scripts,
            analysis.binaries,
            analysis.datas,
            [],
            exclude_binaries=False,
            **exe_kwargs,
        )
        return {"pyz": pyz, "exe": exe}

    exe = EXE(pyz, analysis.scripts, [], exclude_binaries=True, **exe_kwargs)
    coll = COLLECT(
        exe,
        analysis.binaries,
        analysis.datas,
        strip=False,
        upx=False,
        name="JARVIS",
    )
    return {"pyz": pyz, "exe": exe, "coll": coll}
