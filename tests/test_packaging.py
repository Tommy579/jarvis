"""Verifie que toute dependance tierce importee est declaree dans le pyproject du paquet.

Un installer propre (``uv sync`` / ``pip install ./packages/core``) ne resout que les
dependances declarees : un import non declare casse le demarrage du service sur une
machine neuve, sans que rien ne le signale en developpement (le venv de dev a souvent
la dependance par effet de bord).
"""

from __future__ import annotations

import ast
import importlib.util
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

PACKAGE_DIRS: dict[str, Path] = {
    "jarvis-shared": ROOT / "packages" / "shared",
    "jarvis-core": ROOT / "packages" / "core",
    "jarvis-desktop": ROOT / "packages" / "desktop",
}

# Module importe -> nom de distribution PyPI.
IMPORT_TO_DIST: dict[str, str] = {
    "cv2": "opencv-python",
    "dotenv": "python-dotenv",
    "faster_whisper": "faster-whisper",
    "google": "google-genai",
    "huggingface_hub": "huggingface-hub",
    "PIL": "pillow",
    "pystray": "pystray",
    "pyperclip": "pyperclip",
    "rapidocr_onnxruntime": "rapidocr-onnxruntime",
    "sqlite_vec": "sqlite-vec",
    "win10toast_persist": "win10toast-persist",
    "yaml": "pyyaml",
}

# Fournis par le systeme d'exploitation ou strictement optionnels a l'execution :
# leur absence ne doit jamais empecher le service de demarrer.
SYSTEM_PROVIDED = {"gi", "sqlcipher3"}
# Imports optionnels : proteges par try/except ImportError dans le code (rendu PNG des
# artefacts visuels, icone de la zone de notification). Leur absence degrade une fonction
# sans casser l'installation, ils ne sont donc pas des dependances obligatoires.
OPTIONAL_IMPORTS = {"PIL"}

LOCAL_MODULES = {"jarvis_shared", "jarvis_core", "jarvis_desktop", "evals", "tests"}


def _normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name.strip().lower())


def _declared_distributions(package_dir: Path) -> set[str]:
    data = tomllib.loads((package_dir / "pyproject.toml").read_text(encoding="utf-8"))
    project = data.get("project") or {}
    raw: list[str] = list(project.get("dependencies") or [])
    for group in (project.get("optional-dependencies") or {}).values():
        raw.extend(group)
    declared = set()
    for spec in raw:
        name = re.split(r"[<>=!~\[; ]", spec, maxsplit=1)[0]
        if name:
            declared.add(_normalize(name))
    return declared


def _imported_roots(package_dir: Path) -> set[str]:
    roots: set[str] = set()
    for py_file in sorted(package_dir.rglob("*.py")):
        if "build" in py_file.parts or "node_modules" in py_file.parts:
            continue
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    roots.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom):
                if node.level or not node.module:
                    continue
                roots.add(node.module.split(".")[0])
    return roots


def test_toutes_les_dependances_tierces_sont_declarees() -> None:
    stdlib = set(sys.stdlib_module_names)
    manquantes: dict[str, list[str]] = {}

    for distribution, package_dir in PACKAGE_DIRS.items():
        declared = _declared_distributions(package_dir)
        for root in sorted(_imported_roots(package_dir)):
            if root in stdlib or root in LOCAL_MODULES or root in SYSTEM_PROVIDED:
                continue
            if root in OPTIONAL_IMPORTS:
                continue
            needed = _normalize(IMPORT_TO_DIST.get(root, root))
            if needed not in declared:
                manquantes.setdefault(distribution, []).append(f"{root} -> {needed}")

    assert not manquantes, (
        "Imports tiers non declares dans le pyproject du paquet (l'installation propre "
        f"echouera) : {manquantes}"
    )


def test_aucun_artefact_de_build_versionne() -> None:
    """Un dossier build/ ou un egg-info commite duplique le source dans le depot."""
    tracked = subprocess.run(
        ["git", "ls-files", "packages"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    ).stdout.splitlines()
    residus = [path for path in tracked if "/build/" in path or ".egg-info/" in path]
    assert not residus, f"Artefacts de build versionnes : {residus[:5]}"


def test_racine_de_l_app_surchargeable_pour_le_binaire(tmp_path, monkeypatch) -> None:
    """Le binaire PyInstaller doit ecrire .env, config/ et donnees a cote de l'exe."""
    from jarvis_core.api.server import JarvisCoreState

    monkeypatch.setenv("JARVIS_APP_ROOT", str(tmp_path))
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("JARVIS_CONFIG_DIR", raising=False)
    state = JarvisCoreState(legacy_profile_path=tmp_path / "missing.json")

    assert state.base_root == tmp_path.resolve()
    assert state.env_file == tmp_path.resolve() / ".env"
    assert state.config_dir == tmp_path.resolve() / "config"
    assert state.data_dir == tmp_path / "data"


def test_resolution_meipass_quand_binaire_gele(tmp_path, monkeypatch) -> None:
    """En mode gele (sys.frozen + sys._MEIPASS), web/dist et config retombent sur le bundle."""
    import sys

    from jarvis_core.api.server import _resolve_base_root, _resolve_config_dir, _resolve_web_dist
    from jarvis_core.resources import resolve_rust_binary

    exe_dir = tmp_path / "app"
    exe_dir.mkdir()
    fake_exe = exe_dir / "jarvis.exe"
    fake_exe.write_text("", encoding="utf-8")

    meipass = tmp_path / "meipass"
    (meipass / "config").mkdir(parents=True)
    (meipass / "web" / "dist").mkdir(parents=True)
    (meipass / "web" / "dist" / "index.html").write_text("<html></html>", encoding="utf-8")
    rust_dll = meipass / "jarvis_rust_core.dll"
    rust_dll.write_bytes(b"MZ")

    monkeypatch.delenv("JARVIS_APP_ROOT", raising=False)
    monkeypatch.delenv("JARVIS_CONFIG_DIR", raising=False)
    monkeypatch.delenv("JARVIS_WEB_DIST", raising=False)
    monkeypatch.delenv("JARVIS_RUST_LIB", raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(fake_exe))
    monkeypatch.setattr(sys, "_MEIPASS", str(meipass), raising=False)

    base = _resolve_base_root()
    assert base == exe_dir.resolve()
    assert _resolve_config_dir(base) == (meipass / "config").resolve()
    assert _resolve_web_dist(base) == (meipass / "web" / "dist").resolve()
    assert resolve_rust_binary(base) == rust_dll.resolve()

    # Si l'utilisateur depose config/ ou web/dist/ a cote de l'exe, ils sont prioritaires.
    (exe_dir / "config").mkdir()
    (exe_dir / "web" / "dist").mkdir(parents=True)
    (exe_dir / "web" / "dist" / "index.html").write_text("<html>override</html>", encoding="utf-8")
    assert _resolve_config_dir(base) == (exe_dir / "config").resolve()
    assert _resolve_web_dist(base) == (exe_dir / "web" / "dist").resolve()


def test_resolution_rust_binary_en_mode_dev(tmp_path, monkeypatch) -> None:
    """Hors mode gele, resolve_rust_binary trouve la bibliotheque dans src-rust/target/."""
    from jarvis_core.resources import resolve_rust_binary

    monkeypatch.delenv("JARVIS_RUST_LIB", raising=False)
    monkeypatch.setattr(sys, "frozen", False, raising=False)

    target_dir = tmp_path / "src-rust" / "target" / "x86_64-pc-windows-msvc" / "release"
    target_dir.mkdir(parents=True)
    dll_path = target_dir / "jarvis_rust_core.dll"
    dll_path.write_bytes(b"MZ")

    assert resolve_rust_binary(tmp_path) == dll_path.resolve()


def test_specs_pyinstaller_embarquent_ressources_et_imports_caches() -> None:
    """Les specs doivent embarquer config/, web/dist et les imports charges dynamiquement."""
    pytest.importorskip("PyInstaller", reason="PyInstaller n'est installe que pour le build")

    sys.path.insert(0, str(ROOT / "packaging"))
    try:
        import spec_common
    finally:
        sys.path.pop(0)

    destinations = {dest for _, dest in spec_common.collect_datas(ROOT)}
    assert "config" in destinations
    if (ROOT / "web" / "dist" / "index.html").is_file():
        assert "web/dist" in destinations

    hidden = set(spec_common.collect_hiddenimports())
    assert {
        "uvicorn",
        "uvicorn.protocols.http.h11_impl",
        "uvicorn.lifespan.on",
        "fastapi",
        "starlette.staticfiles",
        "sqlite3",
        "jarvis_core.api.server",
        "jarvis_shared.rest_models",
    } <= hidden
    # Aucun import cache ne doit pointer un module absent : PyInstaller echouerait.
    for name in hidden:
        assert importlib.util.find_spec(name) is not None, name


def test_launcher_sync_installer_env_keys_on_upgrade(tmp_path: Path) -> None:
    """Lors d'une mise a jour, les cles ecrites par l'installateur sont fusionnees sans ecraser le reste."""
    import os

    sys.path.insert(0, str(ROOT / "packaging"))
    try:
        import launcher
    finally:
        sys.path.pop(0)

    root = tmp_path / "app"
    state = tmp_path / "state"
    root.mkdir()
    state.mkdir()

    state_env = state / ".env"
    state_env.write_text(
        "JARVIS_API_TOKEN=keep-this-token\n"
        "TELEGRAM_BOT_TOKEN=tg-secret\n"
        "OPENROUTER_API_KEY=old-or-key\n",
        encoding="utf-8",
    )
    root_env = root / ".env"
    root_env.write_text(
        "# genere par Inno Setup\n"
        "OPENROUTER_API_KEY=new-or-key\n"
        "FREELLM_API_KEY=flm-key-123\n"
        "GEMINI_API_KEY=votre_cle_gemini_ici\n",
        encoding="utf-8-sig",
    )
    base_ts = state_env.stat().st_mtime
    os.utime(root_env, (base_ts + 10, base_ts + 10))

    result = launcher.ensure_env_file(root, state)
    assert result == state_env
    content = state_env.read_text(encoding="utf-8")
    assert "JARVIS_API_TOKEN=keep-this-token" in content
    assert "TELEGRAM_BOT_TOKEN=tg-secret" in content
    assert "OPENROUTER_API_KEY=new-or-key" in content
    assert "FREELLM_API_KEY=flm-key-123" in content
    assert "votre_cle_gemini_ici" not in content

    # Si le .env utilisateur est plus recent, il n'est pas ecrase par l'ancien .env d'installation.
    state_env.write_text(
        "JARVIS_API_TOKEN=keep-this-token\nOPENROUTER_API_KEY=user-edited-key\n",
        encoding="utf-8",
    )
    os.utime(state_env, (base_ts + 30, base_ts + 30))
    launcher.ensure_env_file(root, state)
    assert "OPENROUTER_API_KEY=user-edited-key" in state_env.read_text(encoding="utf-8")


def test_launcher_program_files_forces_appdata(tmp_path: Path, monkeypatch) -> None:
    """Sous Windows Program Files, resolve_state_dir choisit toujours %APPDATA%\\JARVIS."""
    import os

    sys.path.insert(0, str(ROOT / "packaging"))
    try:
        import launcher
    finally:
        sys.path.pop(0)

    program_files = tmp_path / "Program Files"
    app_dir = program_files / "JARVIS"
    appdata = tmp_path / "AppData" / "Roaming"
    app_dir.mkdir(parents=True)
    appdata.mkdir(parents=True)

    monkeypatch.delenv("JARVIS_DATA_DIR", raising=False)
    monkeypatch.setenv("ProgramFiles", str(program_files))
    monkeypatch.setenv("ProgramFiles(x86)", str(tmp_path / "Program Files (x86)"))
    monkeypatch.setenv("APPDATA", str(appdata))

    with monkeypatch.context() as m:
        m.setattr(os, "name", "nt")
        assert launcher._is_program_files_path(app_dir) is True
        assert launcher._is_program_files_path(tmp_path / "Custom" / "JARVIS") is False

    monkeypatch.setattr(launcher, "_is_program_files_path", lambda _p: True)
    state_dir = launcher.resolve_state_dir(app_dir)
    assert state_dir == appdata / "JARVIS"
    assert state_dir.is_dir()


def test_installer_iss_permanent_and_api_keys() -> None:
    """Verifie les invariants critiques de l'installateur permanent Windows (installer.iss)."""
    iss_path = ROOT / "installer.iss"
    assert iss_path.is_file()
    raw = iss_path.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf"), "installer.iss doit etre encode en UTF-8 avec BOM"
    text = raw.decode("utf-8-sig")

    for required in (
        "DisableDirPage=no",
        "runasoriginaluser",
        "OPENROUTER_API_KEY",
        "GEMINI_API_KEY",
        "FREELLM_API_KEY",
        "OLLAMA_BASE_URL",
        "SaveStringsToUTF8FileWithoutBOM",
    ):
        assert required in text, f"Directive ou cle manquante dans installer.iss : {required}"

    code_section = text.split("[Code]", 1)[1]
    for lineno, line in enumerate(code_section.splitlines(), start=1):
        assert not line.lstrip().startswith(";"), (
            f"Commentaire ';' interdit en Pascal Script (ligne {lineno} de [Code]) : {line}"
        )

    cur_page_block = code_section.split("procedure CurPageChanged", 1)[1].split(
        "function NextButtonClick", 1
    )[0]
    assert "ExpandConstant('{app}')" not in cur_page_block
