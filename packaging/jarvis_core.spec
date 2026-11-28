# -*- mode: python ; coding: utf-8 -*-
"""Specification PyInstaller du binaire JARVIS 2.0 (Windows / Linux), livraison en dossier.

Produit ``dist/JARVIS/`` contenant ``jarvis.exe`` (ou ``jarvis``), avec ``config/`` et
``web/dist/`` embarques ; ``scripts/build_windows.ps1`` les recopie aussi a cote du binaire
pour qu'ils restent modifiables sans rebuild.

Construction :
    pyinstaller packaging/jarvis_core.spec --noconfirm --clean

La liste des imports caches, des `datas` et des binaires Rust vit dans
``packaging/spec_common.py`` (partagee avec ``jarvis.spec`` a la racine).
"""

import sys
from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent  # noqa: F821 - fourni par PyInstaller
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
        onefile=False,
    )
)
