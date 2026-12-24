"""Automatisation CLI (cote hote) pour le deploiement, le preflight et le lancement de Mission Sandbox."""

from __future__ import annotations

import json
import os
import secrets
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import httpx

from jarvis_core.security import SecretStore, hash_api_token

DEFAULT_CLIENT_TOKEN_PATH = Path.home() / ".config" / "jarvis" / "mission_client_token"
DEFAULT_ENV_MISSION_FILENAME = ".env.mission"
DEFAULT_COMPOSE_FILE = "docker-compose.mission.yml"
DEFAULT_STRATEGY_FILE = "config/mission_earn_default.txt"
DEFAULT_API_URL = "http://127.0.0.1:8765"

SENSITIVE_ENV_TOKENS: tuple[str, ...] = (
    "TOKEN",
    "KEY",
    "SECRET",
    "STRIPE",
    "POLAR",
    "GEMINI",
    "OPENROUTER",
)

STANDARD_IMAGE_ENV_ALLOWLIST: frozenset[str] = frozenset({"GPG_KEY"})


@dataclass(frozen=True)
class PreflightCheck:
    """Resultat unitaire d'un controle preflight."""

    name: str
    status: Literal["PASS", "FAIL", "WARN"]
    detail: str


@dataclass
class PreflightReport:
    """Bilan agrege d'une execution de preflight Mission Sandbox."""

    checks: list[PreflightCheck] = field(default_factory=list)
    passed: bool = False
    oracle_live_ready: bool = False


def check_docker_available(
    run_fn: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> tuple[bool, str]:
    """Verifie que docker, docker compose et le daemon Docker sont operationnels."""
    checks = [
        (["docker", "--version"], "Binaire 'docker' introuvable ou inaccessible."),
        (["docker", "compose", "version"], "Plugin 'docker compose' introuvable."),
        (
            ["docker", "info", "--format", "{{.ServerVersion}}"],
            "Le daemon Docker ne repond pas (est-il démarré ?).",
        ),
    ]
    version_info = ""
    for cmd, err_hint in checks:
        try:
            proc = run_fn(
                cmd,
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
        except FileNotFoundError:
            return False, err_hint
        except Exception as exc:
            return False, f"{err_hint} ({exc})"
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip()
            return False, f"{err_hint}{f' : {detail}' if detail else ''}"
        if cmd[1] == "info":
            version_info = (proc.stdout or "").strip()
    return True, f"Docker opérationnel (serveur {version_info or 'OK'})."


def read_or_create_client_token(
    token_path: Path = DEFAULT_CLIENT_TOKEN_PATH,
) -> tuple[str, bool]:
    """Lit le jeton client local ou en genere un nouveau (0o600, jamais affiche)."""
    token_path = token_path.expanduser()
    token_path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(token_path.parent, 0o700)

    if token_path.is_file():
        existing = token_path.read_text(encoding="utf-8").strip()
        if existing:
            os.chmod(token_path, 0o600)
            return existing, False

    token = secrets.token_hex(32)
    fd = os.open(token_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, f"{token}\n".encode("utf-8"))
    finally:
        os.close(fd)
    os.chmod(token_path, 0o600)
    return token, True


def _parse_env_file(env_path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not env_path.is_file():
        return values
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        values[k.strip()] = v.strip().strip('"').strip("'")
    return values


def write_env_mission(env_path: Path, token_hash: str) -> None:
    """Ecrit ou met a jour JARVIS_API_TOKEN_HASH dans .env.mission sans jamais stocker le jeton en clair."""
    lines: list[str] = []
    if env_path.is_file():
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            stripped = raw_line.strip()
            if stripped.startswith("JARVIS_API_TOKEN="):
                continue
            if stripped.startswith("JARVIS_API_TOKEN_HASH="):
                continue
            lines.append(raw_line)
    else:
        lines.append("# Environnement Mission Sandbox (genere par jarvis mission init-sandbox)")
    lines.append(f"JARVIS_API_TOKEN_HASH={token_hash}")

    env_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(env_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, ("\n".join(lines) + "\n").encode("utf-8"))
    finally:
        os.close(fd)
    os.chmod(env_path, 0o600)


def check_live_oracle_prereqs(
    env_path: Path,
    *,
    env: dict[str, str] | None = None,
    secret_store: SecretStore | None = None,
    vault_keys: set[str] | None = None,
) -> dict[str, Any]:
    """Verifie la presence des prerequis live (self_emails + cle live Stripe ou Polar)."""
    env_map = dict(os.environ if env is None else env)
    file_vals = _parse_env_file(env_path)
    merged = {**file_vals, **env_map}

    raw_self = (
        merged.get("JARVIS_MISSION_SELF_EMAILS") or merged.get("JARVIS_SELF_EMAILS") or ""
    ).strip()
    self_emails = [e.strip() for e in raw_self.split(",") if e.strip()]

    store = secret_store or SecretStore()
    stripe_key = (merged.get("STRIPE_API_KEY") or store.get_secret("STRIPE_API_KEY") or "").strip()
    polar_key = (
        merged.get("POLAR_ACCESS_TOKEN")
        or merged.get("POLAR_API_KEY")
        or store.get_secret("POLAR_ACCESS_TOKEN")
        or store.get_secret("POLAR_API_KEY")
        or ""
    ).strip()

    has_live_stripe = stripe_key.startswith("sk_live_")
    has_polar = bool(polar_key)
    if vault_keys is not None:
        normalized = {k.lower() for k in vault_keys}
        if "polar_access_token" in normalized or "polar_api_key" in normalized:
            has_polar = True
        if "stripe_api_key" in normalized and not stripe_key:
            has_live_stripe = True

    missing_commands: list[str] = []
    if not self_emails:
        missing_commands.append(
            f'echo "JARVIS_MISSION_SELF_EMAILS=ton.email@exemple.com" >> {env_path.name}'
        )
    if not (has_live_stripe or has_polar):
        missing_commands.append(
            f"curl -sS -X POST http://127.0.0.1:8765/api/vault/secrets "
            f'-H "Authorization: Bearer $(cat {DEFAULT_CLIENT_TOKEN_PATH})" '
            f'-H "Content-Type: application/json" '
            f'-d \'{{"key":"stripe_api_key","value":"sk_live_...","category":"api_key"}}\''
        )

    return {
        "has_self_emails": bool(self_emails),
        "has_live_key": bool(has_live_stripe or has_polar),
        "ready": bool(self_emails and (has_live_stripe or has_polar)),
        "missing_commands": missing_commands,
    }


def _ensure_docker_secret_placeholders(secrets_dir: Path, env: dict[str, str]) -> list[str]:
    """Cree ./secrets/ (0o700) et les fichiers attendus par docker-compose.mission.yml (0o600)."""
    secrets_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(secrets_dir, 0o700)
    missing_llm: list[str] = []
    for name in ("OPENROUTER_API_KEY", "GEMINI_API_KEY"):
        fpath = secrets_dir / name
        if fpath.is_file() and fpath.read_text(encoding="utf-8").strip():
            os.chmod(fpath, 0o600)
            continue
        val = (env.get(name) or "").strip()
        fd = os.open(fpath, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, (f"{val}\n" if val else "").encode("utf-8"))
        finally:
            os.close(fd)
        os.chmod(fpath, 0o600)
        if not val:
            missing_llm.append(name)
    return missing_llm


def run_init_sandbox(
    *,
    project_root: Path | None = None,
    token_path: Path = DEFAULT_CLIENT_TOKEN_PATH,
    env_file: Path | None = None,
    skip_docker_check: bool = False,
    run_fn: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    secret_store: SecretStore | None = None,
) -> int:
    """Prepare l'environnement Docker isole de facon idempotente."""
    root = (project_root or Path.cwd()).resolve()
    env_path = env_file if env_file is not None else (root / DEFAULT_ENV_MISSION_FILENAME)

    if not skip_docker_check:
        ok, msg = check_docker_available(run_fn=run_fn)
        if not ok:
            print(f"[ERREUR] {msg}")
            return 1
        print(f"[OK] {msg}")

    token, created = read_or_create_client_token(token_path)
    token_hash = hash_api_token(token)
    write_env_mission(env_path, token_hash)

    state_txt = "genere" if created else "conserve"
    print(f"[OK] Jeton client {state_txt} dans {token_path} (permissions 0o600).")
    print(f"[OK] Condensat JARVIS_API_TOKEN_HASH ecrit dans {env_path} (permissions 0o600).")

    missing_llm = _ensure_docker_secret_placeholders(root / "secrets", dict(os.environ))
    if missing_llm:
        print(
            "[WARN] Fichiers Docker secrets vides dans ./secrets/ : "
            + ", ".join(missing_llm)
            + ". Remplis au moins une clé avant le lancement."
        )

    prereqs = check_live_oracle_prereqs(env_path, secret_store=secret_store)
    if not prereqs["ready"]:
        print("[WARN] Prérequis Oracle live incomplets :")
        for cmd in prereqs["missing_commands"]:
            print(f"  -> {cmd}")
    else:
        print("[OK] Prérequis Oracle live présents (self_emails + clé live).")

    return 0


def _compose_cmd(compose_file: Path, env_path: Path, *args: str) -> list[str]:
    return [
        "docker",
        "compose",
        "-f",
        str(compose_file),
        "--env-file",
        str(env_path),
        *args,
    ]


def _resolve_service_container_id(
    compose_path: Path,
    env_path: Path,
    service: str,
    *,
    run_fn: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> str:
    """Resout l'identifiant Docker du conteneur associe a un service Compose."""
    proc = run_fn(
        _compose_cmd(compose_path, env_path, "ps", "-q", service),
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if proc.returncode != 0:
        return ""
    for line in (proc.stdout or "").splitlines():
        cid = line.strip()
        if cid:
            return cid
    return ""


def _check_container_running(
    compose_path: Path,
    env_path: Path,
    service: str,
    *,
    run_fn: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> tuple[bool, str]:
    """Verifie que le conteneur Compose cible est bien a l'etat 'running'."""
    cid = _resolve_service_container_id(compose_path, env_path, service, run_fn=run_fn)
    if not cid:
        return False, f"conteneur '{service}' introuvable (ps -q vide)"
    proc = run_fn(
        ["docker", "inspect", "-f", "{{.State.Status}}", cid],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if proc.returncode != 0:
        return False, (proc.stderr or proc.stdout or "échec docker inspect").strip()
    status = (proc.stdout or "").strip()
    if status != "running":
        return False, f"conteneur '{service}' non actif (état={status or 'inconnu'})"
    return True, cid


def _wait_for_health(
    api_url: str,
    *,
    timeout_s: float = 60.0,
    http_get: Callable[..., httpx.Response] = httpx.get,
) -> tuple[bool, str]:
    deadline = time.monotonic() + timeout_s
    last_err = ""
    while time.monotonic() < deadline:
        try:
            resp = http_get(f"{api_url}/api/health", timeout=3.0)
            if resp.status_code == 200:
                return True, "jarvis-core healthy (200)"
            last_err = f"HTTP {resp.status_code}"
        except Exception as exc:
            last_err = str(exc)
        time.sleep(1.0)
    return False, last_err or "timeout"


def run_preflight(
    *,
    project_root: Path | None = None,
    compose_file: Path | None = None,
    env_file: Path | None = None,
    token_path: Path = DEFAULT_CLIENT_TOKEN_PATH,
    api_url: str = DEFAULT_API_URL,
    teardown: bool = False,
    health_timeout_s: float = 60.0,
    run_fn: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    http_get: Callable[..., httpx.Response] = httpx.get,
    secret_store: SecretStore | None = None,
) -> PreflightReport:
    """Execute la batterie de smoke tests Docker reels sur docker-compose.mission.yml."""
    root = (project_root or Path.cwd()).resolve()
    compose_path = compose_file or (root / DEFAULT_COMPOSE_FILE)
    env_path = env_file or (root / DEFAULT_ENV_MISSION_FILENAME)
    base_url = api_url.rstrip("/")

    checks: list[PreflightCheck] = []
    report = PreflightReport(checks=checks, passed=False, oracle_live_ready=False)

    ok_docker, docker_msg = check_docker_available(run_fn=run_fn)
    if not ok_docker:
        checks.append(PreflightCheck("docker", "FAIL", docker_msg))
        print(f"[FAIL] docker: {docker_msg}")
        return report

    if not env_path.is_file() or not token_path.expanduser().is_file():
        msg = "Environnement non initialisé. Lance d'abord 'jarvis mission init-sandbox'."
        checks.append(PreflightCheck("init", "FAIL", msg))
        print(f"[FAIL] init: {msg}")
        return report

    token = token_path.expanduser().read_text(encoding="utf-8").strip()
    if not token:
        msg = f"Jeton client vide dans {token_path}."
        checks.append(PreflightCheck("init", "FAIL", msg))
        print(f"[FAIL] init: {msg}")
        return report

    try:
        up_proc = run_fn(
            _compose_cmd(compose_path, env_path, "up", "-d", "--build"),
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
        if up_proc.returncode != 0:
            detail = (up_proc.stderr or up_proc.stdout or "échec docker compose up").strip()
            checks.append(PreflightCheck("compose_up", "FAIL", detail))
            print(f"[FAIL] compose_up: {detail}")
            return report

        running_before, state_detail = _check_container_running(
            compose_path, env_path, "jarvis-mission", run_fn=run_fn
        )
        if not running_before:
            logs_proc = run_fn(
                _compose_cmd(compose_path, env_path, "logs", "--tail=40"),
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            logs_tail = (logs_proc.stdout or logs_proc.stderr or "").strip()
            msg = f"jarvis-mission non actif ({state_detail}). Logs:\n{logs_tail}"
            checks.append(PreflightCheck("health", "FAIL", msg))
            print(f"[FAIL] health: {msg}")
            return report

        healthy, health_detail = _wait_for_health(
            base_url, timeout_s=health_timeout_s, http_get=http_get
        )
        if not healthy:
            logs_proc = run_fn(
                _compose_cmd(compose_path, env_path, "logs", "--tail=40"),
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            logs_tail = (logs_proc.stdout or logs_proc.stderr or "").strip()
            msg = f"jarvis-core non healthy ({health_detail}). Logs:\n{logs_tail}"
            checks.append(PreflightCheck("health", "FAIL", msg))
            print(f"[FAIL] health: {msg}")
            return report

        running_after, state_detail_after = _check_container_running(
            compose_path, env_path, "jarvis-mission", run_fn=run_fn
        )
        if not running_after:
            logs_proc = run_fn(
                _compose_cmd(compose_path, env_path, "logs", "--tail=40"),
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            logs_tail = (logs_proc.stdout or logs_proc.stderr or "").strip()
            msg = (
                f"jarvis-mission arrêté pendant le contrôle de santé ({state_detail_after}) "
                f"— port 8765 probablement occupe par un processus hote. Logs:\n{logs_tail}"
            )
            checks.append(PreflightCheck("health", "FAIL", msg))
            print(f"[FAIL] health: {msg}")
            return report

        # 1. Auth Hash
        try:
            r_unauth = http_get(f"{base_url}/api/goals", timeout=5.0)
            r_auth = http_get(
                f"{base_url}/api/goals",
                headers={"Authorization": f"Bearer {token}"},
                timeout=5.0,
            )
            if r_unauth.status_code == 401 and r_auth.status_code == 200:
                checks.append(
                    PreflightCheck("auth_hash", "PASS", "Sans jeton -> 401, avec jeton -> 200.")
                )
            else:
                checks.append(
                    PreflightCheck(
                        "auth_hash",
                        "FAIL",
                        f"Statuts inattendus: unauth={r_unauth.status_code}, auth={r_auth.status_code}",
                    )
                )
        except Exception as exc:
            checks.append(PreflightCheck("auth_hash", "FAIL", str(exc)))

        # 2. Execution deportee via socket Unix dans mission-sandbox
        sandbox_probe_py = (
            "import asyncio, json; "
            "from jarvis_core.sandbox_runner import execute_in_sandbox; "
            "res = asyncio.run(execute_in_sandbox("
            "'unix:///run/jarvis-sandbox/sandbox.sock', "
            "mission_id='preflight', "
            "command='id -u && pwd && touch /data/missions/.preflight_ok && rm /data/missions/.preflight_ok'"
            ")); "
            "print(json.dumps(res))"
        )
        exec_proc = run_fn(
            _compose_cmd(
                compose_path,
                env_path,
                "exec",
                "-T",
                "jarvis-mission",
                "python",
                "-c",
                sandbox_probe_py,
            ),
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if exec_proc.returncode == 0:
            try:
                payload = json.loads((exec_proc.stdout or "").strip().splitlines()[-1])
                lines = [
                    ln.strip() for ln in str(payload.get("stdout") or "").splitlines() if ln.strip()
                ]
                uid_val = int(lines[0]) if lines else 0
                if payload.get("ok") and payload.get("sandboxed") and uid_val != 0:
                    checks.append(
                        PreflightCheck(
                            "sandbox_exec",
                            "PASS",
                            f"Exécution Unix socket OK (uid={uid_val}, cwd={payload.get('cwd')}).",
                        )
                    )
                else:
                    checks.append(
                        PreflightCheck(
                            "sandbox_exec",
                            "FAIL",
                            f"Réponse sandbox invalide: ok={payload.get('ok')}, uid={uid_val}, err={payload.get('error')}",
                        )
                    )
            except Exception as exc:
                checks.append(PreflightCheck("sandbox_exec", "FAIL", f"Sortie illisible: {exc}"))
        else:
            checks.append(
                PreflightCheck(
                    "sandbox_exec",
                    "FAIL",
                    (exec_proc.stderr or exec_proc.stdout or "échec exec").strip(),
                )
            )

        # 3. Zero fuite de secrets dans mission-sandbox
        env_proc = run_fn(
            _compose_cmd(compose_path, env_path, "exec", "-T", "mission-sandbox", "env"),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if env_proc.returncode == 0:
            leaked_keys: list[str] = []
            for line in (env_proc.stdout or "").splitlines():
                if "=" not in line:
                    continue
                key = line.split("=", 1)[0].strip().upper()
                if key in STANDARD_IMAGE_ENV_ALLOWLIST:
                    continue
                if any(tok in key for tok in SENSITIVE_ENV_TOKENS):
                    leaked_keys.append(key)
            if not leaked_keys:
                checks.append(
                    PreflightCheck(
                        "zero_secrets", "PASS", "Aucune variable sensible dans mission-sandbox."
                    )
                )
            else:
                checks.append(
                    PreflightCheck(
                        "zero_secrets",
                        "FAIL",
                        f"Variables sensibles détectées: {', '.join(leaked_keys)}",
                    )
                )
        else:
            checks.append(
                PreflightCheck(
                    "zero_secrets",
                    "FAIL",
                    (env_proc.stderr or env_proc.stdout or "échec env").strip(),
                )
            )

        # 4. Isolation reseau vers jarvis-core / jarvis-mission depuis mission-sandbox
        net_probe_py = (
            "import urllib.request\n"
            "for target in ('http://jarvis-core:8765/api/health', 'http://jarvis-mission:8765/api/health', 'http://127.0.0.1:8765/api/health'):\n"
            "    try:\n"
            "        urllib.request.urlopen(target, timeout=2)\n"
            "        print('REACHABLE:' + target)\n"
            "        raise SystemExit(2)\n"
            "    except SystemExit:\n"
            "        raise\n"
            "    except Exception:\n"
            "        pass\n"
            "print('ISOLATED')\n"
        )
        net_proc = run_fn(
            _compose_cmd(
                compose_path,
                env_path,
                "exec",
                "-T",
                "mission-sandbox",
                "python",
                "-c",
                net_probe_py,
            ),
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        if net_proc.returncode == 0 and "ISOLATED" in (net_proc.stdout or ""):
            checks.append(
                PreflightCheck(
                    "network_isolation",
                    "PASS",
                    "Aucun accès HTTP vers jarvis-core:8765, jarvis-mission:8765 ni 127.0.0.1:8765.",
                )
            )
        else:
            checks.append(
                PreflightCheck(
                    "network_isolation",
                    "FAIL",
                    (net_proc.stdout or net_proc.stderr or "accès réseau non bloqué").strip(),
                )
            )

        # 5. Persistance du volume /data/missions (pas un tmpfs)
        sandbox_cid = _resolve_service_container_id(
            compose_path, env_path, "mission-sandbox", run_fn=run_fn
        )
        if not sandbox_cid:
            checks.append(
                PreflightCheck(
                    "volume_persistence",
                    "FAIL",
                    "Conteneur mission-sandbox introuvable (docker compose ps -q vide).",
                )
            )
        else:
            inspect_proc = run_fn(
                [
                    "docker",
                    "inspect",
                    "-f",
                    "{{json .Mounts}}",
                    sandbox_cid,
                ],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            if inspect_proc.returncode == 0:
                try:
                    mounts = json.loads((inspect_proc.stdout or "[]").strip())
                    mission_mount = next(
                        (m for m in mounts if m.get("Destination") == "/data/missions"), None
                    )
                    mtype = (mission_mount or {}).get("Type", "")
                    if mission_mount and mtype in ("volume", "bind"):
                        checks.append(
                            PreflightCheck(
                                "volume_persistence",
                                "PASS",
                                f"/data/missions monte en type '{mtype}' ({mission_mount.get('Name') or mission_mount.get('Source')}).",
                            )
                        )
                    else:
                        checks.append(
                            PreflightCheck(
                                "volume_persistence",
                                "FAIL",
                                f"Montage /data/missions non persistant (type={mtype!r}).",
                            )
                        )
                except Exception as exc:
                    checks.append(
                        PreflightCheck("volume_persistence", "FAIL", f"Inspect invalide: {exc}")
                    )
            else:
                checks.append(
                    PreflightCheck(
                        "volume_persistence",
                        "FAIL",
                        (inspect_proc.stderr or inspect_proc.stdout or "échec docker inspect").strip(),
                    )
                )

        # 6. Oracle financier live pret
        vault_keys: set[str] = set()
        try:
            r_vault = http_get(
                f"{base_url}/api/vault/secrets",
                headers={"Authorization": f"Bearer {token}"},
                timeout=5.0,
            )
            if r_vault.status_code == 200:
                vault_keys = {str(item.get("key") or "") for item in r_vault.json()}
        except Exception:
            pass

        prereqs = check_live_oracle_prereqs(
            env_path, secret_store=secret_store, vault_keys=vault_keys
        )
        if prereqs["ready"]:
            report.oracle_live_ready = True
            checks.append(PreflightCheck("oracle_live", "PASS", "RevenueOracle prêt en mode live."))
        else:
            report.oracle_live_ready = False
            checks.append(
                PreflightCheck(
                    "oracle_live",
                    "WARN",
                    "Mode live incomplet (self_emails ou clé Stripe/Polar live manquante).",
                )
            )
    finally:
        if teardown:
            run_fn(
                _compose_cmd(compose_path, env_path, "down"),
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )

    for chk in checks:
        print(f"[{chk.status}] {chk.name}: {chk.detail}")

    report.passed = all(chk.status != "FAIL" for chk in checks) and len(checks) >= 5
    return report


def run_launch(
    *,
    project_root: Path | None = None,
    strategy_file: Path | None = None,
    instructions: str | None = None,
    max_spend_eur: float = 0.0,
    stop_loss_usd: float = 5.0,
    target_eur: float = 1.0,
    max_wall_days: int = 7,
    self_emails: list[str] | None = None,
    allow_shell: bool = True,
    skip_preflight: bool = False,
    compose_file: Path | None = None,
    env_file: Path | None = None,
    token_path: Path = DEFAULT_CLIENT_TOKEN_PATH,
    api_url: str = DEFAULT_API_URL,
    run_fn: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    http_get: Callable[..., httpx.Response] = httpx.get,
    http_post: Callable[..., httpx.Response] = httpx.post,
    secret_store: SecretStore | None = None,
) -> int:
    """Lance une mission autonome isolee en 1 commande apres verification preflight."""
    root = (project_root or Path.cwd()).resolve()
    compose_path = compose_file or (root / DEFAULT_COMPOSE_FILE)
    env_path = env_file or (root / DEFAULT_ENV_MISSION_FILENAME)
    base_url = api_url.rstrip("/")

    if not skip_preflight:
        report = run_preflight(
            project_root=root,
            compose_file=compose_path,
            env_file=env_path,
            token_path=token_path,
            api_url=base_url,
            teardown=False,
            run_fn=run_fn,
            http_get=http_get,
            secret_store=secret_store,
        )
        if not report.passed:
            print("[ERREUR] Preflight en échec : lancement refusé.")
            return 1
        if not report.oracle_live_ready:
            print("[ERREUR] RevenueOracle non prêt en mode live : lancement refusé.")
            return 1

    tok_file = token_path.expanduser()
    if not tok_file.is_file():
        print(f"[ERREUR] Jeton client absent ({tok_file}). Lance 'jarvis mission init-sandbox'.")
        return 1
    token = tok_file.read_text(encoding="utf-8").strip()
    if not token:
        print(f"[ERREUR] Jeton client vide ({tok_file}).")
        return 1

    extra_instructions = (instructions or "").strip()
    if not extra_instructions:
        strat_path = strategy_file or (root / DEFAULT_STRATEGY_FILE)
        if strat_path.is_file():
            extra_instructions = strat_path.read_text(encoding="utf-8").strip()

    effective_self_emails = list(self_emails or [])
    if not effective_self_emails:
        env_vals = _parse_env_file(env_path)
        raw_self = (
            os.environ.get("JARVIS_MISSION_SELF_EMAILS")
            or env_vals.get("JARVIS_MISSION_SELF_EMAILS")
            or ""
        )
        effective_self_emails = [e.strip() for e in raw_self.split(",") if e.strip()]

    payload: dict[str, Any] = {
        "max_spend_eur": float(max_spend_eur),
        "stop_loss_usd": float(stop_loss_usd),
        "max_wall_days": int(max_wall_days),
        "target_eur": float(target_eur),
        "allow_shell": bool(allow_shell),
        "self_emails": effective_self_emails,
        "extra_instructions": extra_instructions or None,
    }
    try:
        resp = http_post(
            f"{base_url}/api/missions/earn",
            json=payload,
            headers={"Authorization": f"Bearer {token}"},
            timeout=20.0,
        )
        resp.raise_for_status()
        data = resp.json()
    except Exception as exc:
        print(f"[ERREUR] Échec appel /api/missions/earn : {exc}")
        return 1

    goal_id = data.get("id")
    print(f"[OK] Mission lancée : {goal_id} ({data.get('status')})")
    print(
        f"  Plafonds actifs : target={target_eur:.2f} EUR | "
        f"max_spend={max_spend_eur:.2f} EUR | stop_loss={stop_loss_usd:.2f} USD | "
        f"max_wall_days={max_wall_days}"
    )
    print("  Commandes de contrôle :")
    print(
        f"    Logs : docker compose -f {compose_path.name} --env-file {env_path.name} logs -f jarvis-mission"
    )
    print(
        f"    Pause : curl -sS -X POST {base_url}/api/goals/{goal_id}/pause "
        f'-H "Authorization: Bearer $(cat {tok_file})"'
    )
    print(
        f"    Arrêt d'urgence : curl -sS -X POST {base_url}/api/policy "
        f'-H "Authorization: Bearer $(cat {tok_file})" '
        '-H "Content-Type: application/json" -d \'{"emergency_stop":true}\''
    )
    return 0
