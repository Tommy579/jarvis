"""Point d'entree de l'application Windows empaquetee (PyInstaller).

Le binaire demarre jarvis-core sur la boucle locale, attend que /api/health reponde,
puis ouvre l'interface dans une fenetre Chrome/Edge en mode application. Aucune
installation de Python n'est requise sur la machine cible.
"""

from __future__ import annotations

import os
import secrets
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path


def app_root() -> Path:
    """Repertoire de travail de l'application (a cote de l'exe, ou dossier du bundle)."""
    try:
        from jarvis_core.resources import resolve_base_root

        return resolve_base_root()
    except ImportError:
        pass
    override = os.environ.get("JARVIS_APP_ROOT", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def resource_root() -> Path:
    """Racine des ressources embarquees (web/dist, config) : bundle ou depot."""
    try:
        from jarvis_core.resources import resolve_resource_root

        return resolve_resource_root(app_root())
    except ImportError:
        pass
    root = app_root()
    if (root / "web" / "dist" / "index.html").is_file():
        return root
    bundled = getattr(sys, "_MEIPASS", None)
    if bundled:
        return Path(bundled)
    return root


def free_port(preferred: int = 8765) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind(("127.0.0.1", preferred))
            return preferred
        except OSError:
            pass
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


INSTALLER_SYNC_KEYS: tuple[str, ...] = (
    "OPENROUTER_API_KEY",
    "GEMINI_API_KEY",
    "FREELLM_API_KEY",
    "OLLAMA_BASE_URL",
    "FREELLM_BASE_URL",
)
PLACEHOLDER_API_VALUES: frozenset[str] = frozenset(
    {"", "votre_cle_openrouter_ici", "votre_cle_gemini_ici"}
)


def _is_program_files_path(path: Path) -> bool:
    """Vrai si `path` se trouve sous Program Files sous Windows."""
    if os.name != "nt":
        return False
    resolved = os.path.normcase(os.path.realpath(str(path))).lower()
    for env_key in ("ProgramFiles", "ProgramFiles(x86)"):
        base = os.environ.get(env_key, "").strip()
        if not base:
            continue
        norm_base = os.path.normcase(os.path.realpath(base)).lower().rstrip("\\/")
        if resolved == norm_base or resolved.startswith(norm_base + os.sep):
            return True
    return False


def _parse_installer_env_keys(path: Path) -> dict[str, str]:
    """Extrait les cles principales non vides/non placeholders d'un fichier .env."""
    updates: dict[str, str] = {}
    allowed = set(INSTALLER_SYNC_KEYS)
    for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, raw_val = line.split("=", 1)
        key = key.strip()
        if key not in allowed:
            continue
        val = raw_val.strip().strip('"').strip("'")
        if val.lower() not in PLACEHOLDER_API_VALUES:
            updates[key] = val
    return updates


def _merge_env_keys(content: str, updates: dict[str, str]) -> str:
    """Met a jour ou ajoute les cles `updates` dans le texte .env sans toucher au reste."""
    lines = content.splitlines()
    seen: set[str] = set()
    merged: list[str] = []
    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key = stripped.split("=", 1)[0].strip()
            if key in updates:
                merged.append(f"{key}={updates[key]}")
                seen.add(key)
                continue
        merged.append(line)
    for key, val in updates.items():
        if key not in seen:
            merged.append(f"{key}={val}")
    return "\n".join(merged) + "\n"


def resolve_state_dir(root: Path) -> Path:
    """Retourne un dossier inscriptible pour .env, journaux et jarvis-data (AppData si Program Files)."""
    data_override = os.environ.get("JARVIS_DATA_DIR", "").strip()
    if data_override:
        cand = Path(data_override).expanduser().resolve().parent
        try:
            cand.mkdir(parents=True, exist_ok=True)
            probe = cand / ".write-test"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink(missing_ok=True)
            return cand
        except OSError:
            pass

    if _is_program_files_path(root):
        base = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
        state_dir = base / "JARVIS"
        state_dir.mkdir(parents=True, exist_ok=True)
        return state_dir

    try:
        root.mkdir(parents=True, exist_ok=True)
        probe = root / ".write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return root
    except OSError:
        pass

    if os.name == "nt":
        base = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
        state_dir = base / "JARVIS"
    else:
        state_dir = Path.home() / ".local" / "share" / "jarvis"
    state_dir.mkdir(parents=True, exist_ok=True)
    return state_dir


def ensure_env_file(root: Path, state_dir: Path | None = None) -> Path:
    """Cree .env a partir du modele (ou du .env installe) et garantit un JARVIS_API_TOKEN."""
    env_dir = state_dir or root
    env_path = env_dir / ".env"
    root_env = root / ".env"
    example = root / ".env.example"
    if not env_path.exists():
        if env_dir != root and root_env.is_file():
            env_path.write_text(root_env.read_text(encoding="utf-8-sig"), encoding="utf-8")
        elif example.is_file():
            env_path.write_text(example.read_text(encoding="utf-8-sig"), encoding="utf-8")
        else:
            env_path.write_text(
                "OPENROUTER_API_KEY=\nGEMINI_API_KEY=\nJARVIS_ALLOW_INSECURE=0\n", encoding="utf-8"
            )
    elif (
        env_dir != root
        and root_env.is_file()
        and root_env.stat().st_mtime > env_path.stat().st_mtime
    ):
        updates = _parse_installer_env_keys(root_env)
        if updates:
            existing = env_path.read_text(encoding="utf-8-sig")
            env_path.write_text(_merge_env_keys(existing, updates), encoding="utf-8")

    content = env_path.read_text(encoding="utf-8-sig")
    current = ""
    for line in content.splitlines():
        if line.startswith("JARVIS_API_TOKEN="):
            current = line.split("=", 1)[1].strip().strip('"').strip("'")
            break
    if current and current not in {"changez_ce_jeton_secret", "change-me-local-token"}:
        return env_path

    token = secrets.token_urlsafe(32)
    lines = [
        f"JARVIS_API_TOKEN={token}" if line.startswith("JARVIS_API_TOKEN=") else line
        for line in content.splitlines()
    ]
    if not any(line.startswith("JARVIS_API_TOKEN=") for line in lines):
        lines.append(f"JARVIS_API_TOKEN={token}")
    env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return env_path


def read_token(env_path: Path) -> str:
    for line in env_path.read_text(encoding="utf-8-sig").splitlines():
        if line.startswith("JARVIS_API_TOKEN="):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


def wait_health(url: str, timeout_s: float = 90.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"{url}/api/health", timeout=2) as resp:
                if resp.status == 200:
                    return True
        except (urllib.error.URLError, OSError, TimeoutError):
            time.sleep(0.3)
    return False


def open_window(url: str, state_dir: Path | None = None) -> None:
    profile_dir = (state_dir or app_root()) / "browser-profile"
    profile_dir.mkdir(parents=True, exist_ok=True)
    candidates = [
        Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        / "Google/Chrome/Application/chrome.exe",
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
        / "Google/Chrome/Application/chrome.exe",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        / "Microsoft/Edge/Application/msedge.exe",
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
        / "Microsoft/Edge/Application/msedge.exe",
    ]
    for browser in candidates:
        if browser.is_file():
            subprocess.Popen(
                [
                    str(browser),
                    f"--user-data-dir={profile_dir}",
                    "--disable-popup-blocking",
                    f"--app={url}",
                    "--window-size=1307,824",
                ]
            )
            return
    webbrowser.open(url)


def setup_logging(root: Path) -> Path:
    """Redirige stdout/stderr vers jarvis.log : un binaire fenetre n'a pas de console."""
    log_path = root / "jarvis.log"
    try:
        handle = open(log_path, "a", buffering=1, encoding="utf-8")  # noqa: SIM115
    except OSError:
        return log_path
    sys.stdout = handle
    sys.stderr = handle
    return log_path


def main() -> int:
    root = app_root()
    resources = resource_root()
    state_dir = resolve_state_dir(root)
    log_path = setup_logging(state_dir)
    print(f"\n=== Demarrage JARVIS 2.0 ({time.strftime('%Y-%m-%d %H:%M:%S')}) ===")

    env_path = ensure_env_file(root, state_dir)
    token = read_token(env_path)
    port = int(os.environ.get("JARVIS_PORT") or free_port())
    base_url = f"http://127.0.0.1:{port}"

    os.environ.setdefault("JARVIS_APP_ROOT", str(root))
    os.environ.setdefault("JARVIS_DATA_DIR", str(state_dir / "jarvis-data"))
    os.environ.setdefault("JARVIS_ENV_PATH", str(env_path))
    os.environ.setdefault("JARVIS_API_TOKEN", token)
    os.environ.setdefault("JARVIS_HOST", "127.0.0.1")
    os.environ.setdefault("JARVIS_PORT", str(port))
    # `config/` peut vivre a cote de l'exe (modifiable) ou dans le bundle : on ne force la
    # variable que si le dossier existe reellement, sinon server.py applique sa resolution.
    for candidate in (resources / "config", root / "config"):
        if candidate.is_dir():
            os.environ["JARVIS_CONFIG_DIR"] = str(candidate)
            break

    print(f"racine={root} ressources={resources} port={port}")

    import uvicorn
    from jarvis_core.api.server import create_app

    app = create_app()
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="info", access_log=False)
    )
    thread = threading.Thread(target=server.run, name="jarvis-core", daemon=True)
    thread.start()

    if not wait_health(base_url):
        print(
            f"Echec : jarvis-core ne repond pas sur {base_url}/api/health. "
            f"Journal complet : {log_path}",
            file=sys.stderr,
        )
        return 1

    print(f"JARVIS 2.0 pret : {base_url}")
    if os.environ.get("JARVIS_NO_BROWSER", "").strip() != "1":
        open_window(f"{base_url}/?token={token}", state_dir)

    try:
        while thread.is_alive():
            thread.join(timeout=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.should_exit = True
        thread.join(timeout=10)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except BaseException:  # noqa: BLE001 - dernier filet : on ecrit la trace sur disque
        import traceback

        traceback.print_exc()
        try:
            (app_root() / "jarvis-startup.log").write_text(traceback.format_exc(), encoding="utf-8")
        except OSError:
            pass
        sys.exit(1)
