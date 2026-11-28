# -*- mode: python ; coding: utf-8 -*-
"""Specification PyInstaller « un seul fichier » de JARVIS 2.0 (``dist/jarvis.exe``).

Variante portable : tout est embarque dans l'executable et extrait au demarrage dans
``sys._MEIPASS`` — ``jarvis_core.api.server`` resout ``web/dist`` et ``config/`` depuis ce
dossier quand ils ne sont pas poses a cote du binaire.

Construction :
    pyinstaller jarvis.spec --noconfirm --clean

Pour la livraison officielle (dossier ``dist/JARVIS/`` + ZIP), utiliser
``packaging/jarvis_core.spec`` via ``scripts/build_windows.ps1``.
"""

import sys
from pathlib import Path

ROOT = Path(SPECPATH).resolve()  # noqa: F821 - fourni par PyInstaller
if str(ROOT / "packaging") not in sys.path:
    sys.path.insert(0, str(ROOT / "packaging"))

from spec_common import build_bundle  # noqa: E402

globals().update(
    build_bundle(
        ROOT,
        Analysis=Analysis,  # noqa: F821
        PYZ=PYZ,  # noqa: F821
        EXE=EXE,  # noqa: F821
        COLLECT=COLLECT,  # noqa: F821
        onefile=True,
    )
)
