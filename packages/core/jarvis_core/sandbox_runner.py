"""Daemon minimaliste d'execution de commandes dans un conteneur frere sans secrets."""

from __future__ import annotations

import asyncio
import json
import os
import re
import socket
import socketserver
import subprocess
import tempfile
from collections.abc import Awaitable, Callable
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any, Literal

_MISSION_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")
_MAX_TIMEOUT_S = 120
_DEFAULT_MAX_OUTPUT_BYTES = 65536
SANDBOX_IMAGE = "jarvis-mission-sandbox:2.0.0"
DEFAULT_SANDBOX_CONTAINER_NAME = "jarvis-mission-sandbox-gui"

_ACTIVE_SANDBOX_MANAGER: AutoSandboxManager | None = None


def set_active_sandbox_manager(manager: AutoSandboxManager | None) -> None:
    global _ACTIVE_SANDBOX_MANAGER
    _ACTIVE_SANDBOX_MANAGER = manager


def get_active_sandbox_manager() -> AutoSandboxManager | None:
    return _ACTIVE_SANDBOX_MANAGER


def get_active_sandbox_url() -> str:
    env_url = os.environ.get("JARVIS_SANDBOX_URL", "").strip()
    if env_url:
        return env_url
    mgr = _ACTIVE_SANDBOX_MANAGER
    if mgr is not None and mgr.sandbox_ready:
        return mgr.sandbox_url
    return ""


def is_sandbox_ready() -> bool:
    if os.environ.get("JARVIS_SANDBOXED", "").strip() == "1":
        return True
    mgr = _ACTIVE_SANDBOX_MANAGER
    return mgr is not None and mgr.sandbox_ready


def is_sandbox_enforced() -> bool:
    if os.environ.get("JARVIS_SANDBOX_URL", "").strip():
        return True
    if os.environ.get("JARVIS_SANDBOXED", "").strip() == "1":
        return True
    mgr = _ACTIVE_SANDBOX_MANAGER
    return mgr is not None and mgr.enforce_isolation


def _clean_sandbox_env(mission_home: Path | None = None) -> dict[str, str]:
    """Environnement minimal strictement depourvu de secrets."""
    fallback_home = str(mission_home) if mission_home is not None else tempfile.gettempdir()
    env: dict[str, str] = {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": os.environ.get("HOME") or fallback_home,
        "LANG": os.environ.get("LANG", "C.UTF-8"),
        "LC_ALL": os.environ.get("LC_ALL", "C.UTF-8"),
        "TERM": "xterm-256color",
    }
    return env


def execute_local_in_mission_dir(
    missions_root: Path,
    *,
    mission_id: str,
    command: str,
    cwd: str | None = None,
    timeout_seconds: int = 30,
    max_output_bytes: int = _DEFAULT_MAX_OUTPUT_BYTES,
) -> dict[str, Any]:
    """Execute une commande confinee dans <missions_root>/<mission_id>."""
    if not _MISSION_ID_RE.match(mission_id or ""):
        return {"ok": False, "error": f"Identifiant de mission invalide : {mission_id!r}"}

    root = (missions_root.resolve() / mission_id).resolve()
    if not root.is_relative_to(missions_root.resolve()):
        return {"ok": False, "error": "Évasion de répertoire mission refusée."}
    root.mkdir(parents=True, exist_ok=True)

    if cwd:
        cand = Path(cwd)
        target = (cand if cand.is_absolute() else (root / cand)).resolve()
    else:
        target = root

    if target != root and not target.is_relative_to(root):
        return {
            "ok": False,
            "error": f"Répertoire de travail refusé hors du dossier mission '{root}' : '{target}'.",
        }
    target.mkdir(parents=True, exist_ok=True)

    timeout = max(1, min(int(timeout_seconds), _MAX_TIMEOUT_S))
    cap = max(1024, min(int(max_output_bytes), 524288))
    try:
        proc = subprocess.run(
            ["/bin/sh", "-c", command],
            cwd=str(target),
            env=_clean_sandbox_env(target),
            capture_output=True,
            timeout=timeout,
            check=False,
        )
        stdout = (proc.stdout or b"")[:cap].decode("utf-8", errors="replace")
        stderr = (proc.stderr or b"")[:cap].decode("utf-8", errors="replace")
        return {
            "ok": proc.returncode == 0,
            "returncode": proc.returncode,
            "stdout": stdout,
            "stderr": stderr,
            "cwd": str(target),
            "sandboxed": True,
        }
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "error": f"Délai d'exécution dépassé ({timeout}s) dans la sandbox.",
            "cwd": str(target),
            "sandboxed": True,
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc), "cwd": str(target), "sandboxed": True}


def _make_handler(missions_root: Path) -> type[BaseHTTPRequestHandler]:
    class _SandboxHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_GET(self) -> None:
            if self.path == "/health":
                body = json.dumps({"ok": True}).encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_error(HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:
            if self.path != "/exec":
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > 262144:
                self.send_error(HTTPStatus.BAD_REQUEST)
                return
            try:
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
            except Exception:
                self.send_error(HTTPStatus.BAD_REQUEST)
                return

            res = execute_local_in_mission_dir(
                missions_root,
                mission_id=str(payload.get("mission_id") or ""),
                command=str(payload.get("command") or ""),
                cwd=payload.get("cwd"),
                timeout_seconds=int(payload.get("timeout_seconds") or 30),
                max_output_bytes=int(payload.get("max_output_bytes") or _DEFAULT_MAX_OUTPUT_BYTES),
            )
            body = json.dumps(res, ensure_ascii=False).encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return _SandboxHandler


if hasattr(socketserver, "UnixStreamServer"):

    class UnixSandboxServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
        daemon_threads = True


class TcpSandboxServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True


def create_sandbox_server(
    *,
    missions_root: Path,
    socket_path: str | None = None,
    host: str = "127.0.0.1",
    port: int = 8766,
) -> socketserver.BaseServer:
    missions_root.mkdir(parents=True, exist_ok=True)
    handler = _make_handler(missions_root)
    if socket_path:
        sock_file = Path(socket_path)
        sock_file.parent.mkdir(parents=True, exist_ok=True)
        if sock_file.exists():
            sock_file.unlink()
        server = UnixSandboxServer(str(sock_file), handler)
        os.chmod(sock_file, 0o600)
        return server
    return TcpSandboxServer((host, port), handler)


async def execute_in_sandbox(
    sandbox_url: str,
    *,
    mission_id: str,
    command: str,
    cwd: str | None = None,
    timeout_seconds: int = 30,
    max_output_bytes: int = _DEFAULT_MAX_OUTPUT_BYTES,
) -> dict[str, Any]:
    """Client asynchrone vers le conteneur frere mission-sandbox (aucun fallback local en cas d'echec)."""
    import httpx

    url = (sandbox_url or "").strip()
    payload = {
        "mission_id": mission_id,
        "command": command,
        "cwd": cwd,
        "timeout_seconds": int(timeout_seconds),
        "max_output_bytes": int(max_output_bytes),
    }
    try:
        if url.startswith("unix://"):
            uds_path = url[len("unix://") :]
            transport = httpx.AsyncHTTPTransport(uds=uds_path)
            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://sandbox.local",
                timeout=float(timeout_seconds) + 5.0,
            ) as client:
                resp = await client.post("/exec", json=payload)
        else:
            async with httpx.AsyncClient(timeout=float(timeout_seconds) + 5.0) as client:
                resp = await client.post(f"{url.rstrip('/')}/exec", json=payload)
        resp.raise_for_status()
        data = resp.json()
        return (
            data if isinstance(data, dict) else {"ok": False, "error": "Réponse sandbox invalide."}
        )
    except Exception as exc:
        return {
            "ok": False,
            "sandbox_error": True,
            "error": (
                f"Sandbox mission indisponible ({exc}) : exécution locale refusée (aucun fallback)."
            ),
        }


def main() -> int:
    missions_root = Path(os.environ.get("JARVIS_SANDBOX_MISSIONS_ROOT", "/data/missions"))
    socket_path = os.environ.get("JARVIS_SANDBOX_SOCKET", "").strip() or None
    bind_host = os.environ.get("JARVIS_SANDBOX_HOST", "127.0.0.1").strip()
    bind_port = int(os.environ.get("JARVIS_SANDBOX_PORT", "8766"))
    server = create_sandbox_server(
        missions_root=missions_root,
        socket_path=socket_path,
        host=bind_host,
        port=bind_port,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


class AutoSandboxManager:
    """Gere automatiquement le conteneur frere jarvis-mission-sandbox:2.0.0 en mode GUI local."""

    def __init__(
        self,
        missions_root: Path,
        *,
        project_root: Path | None = None,
        image: str = SANDBOX_IMAGE,
        container_name: str | None = None,
        run_cmd: Callable[..., Any] | None = None,
        health_check: Callable[[str], Awaitable[bool]] | None = None,
        find_free_port: Callable[[], int] | None = None,
    ) -> None:
        self.missions_root = Path(missions_root).expanduser().resolve()
        self.project_root = (
            Path(project_root).expanduser().resolve()
            if project_root is not None
            else Path(__file__).resolve().parents[3]
        )
        self.image = image
        self.container_name = container_name or DEFAULT_SANDBOX_CONTAINER_NAME
        self._run_cmd = run_cmd or self._default_run_cmd
        self._health_check = health_check or self._default_health_check
        self._find_free_port = find_free_port or self._default_find_free_port

        self.status: Literal["ready", "building", "docker_unavailable", "error"] = (
            "docker_unavailable"
        )
        self.sandbox_url: str = ""
        self.detail: str = ""
        self.container_id: str | None = None
        self.port: int | None = None
        self.enforce_isolation: bool = False
        self._build_task: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()

    @property
    def sandbox_ready(self) -> bool:
        return self.status == "ready" and bool(self.sandbox_url)

    def status_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "sandbox_ready": self.sandbox_ready,
            "sandbox_url": self.sandbox_url,
            "image": self.image,
            "container_name": self.container_name,
            "detail": self.detail,
        }

    @staticmethod
    def _default_run_cmd(
        cmd: list[str], *, timeout: float = 30.0
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )

    @staticmethod
    def _default_find_free_port() -> int:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            return int(sock.getsockname()[1])

    @staticmethod
    async def _default_health_check(url: str) -> bool:
        import httpx

        try:
            async with httpx.AsyncClient(timeout=1.5) as client:
                resp = await client.get(f"{url.rstrip('/')}/health")
                return resp.status_code == 200
        except Exception:
            return False

    def _check_docker_available(self) -> bool:
        try:
            res = self._run_cmd(["docker", "info", "--format", "{{.ServerVersion}}"], timeout=5.0)
            return res.returncode == 0
        except Exception:
            return False

    def _image_exists(self) -> bool:
        try:
            res = self._run_cmd(["docker", "image", "inspect", self.image], timeout=5.0)
            return res.returncode == 0
        except Exception:
            return False

    async def ensure_started(self, *, background_build: bool = True) -> dict[str, Any]:
        async with self._lock:
            env_url = os.environ.get("JARVIS_SANDBOX_URL", "").strip()
            if env_url:
                self.status = "ready"
                self.sandbox_url = env_url
                self.enforce_isolation = True
                self.detail = "Sandbox externe configuré via JARVIS_SANDBOX_URL."
                return self.status_dict()

            if self.sandbox_ready and await self._health_check(self.sandbox_url):
                return self.status_dict()

            if self._build_task is not None and not self._build_task.done():
                self.status = "building"
                return self.status_dict()

            docker_ok = await asyncio.to_thread(self._check_docker_available)
            if not docker_ok:
                self.status = "docker_unavailable"
                self.sandbox_url = ""
                self.detail = "Docker non détecté localement."
                return self.status_dict()

            img_ok = await asyncio.to_thread(self._image_exists)
            if not img_ok:
                self.status = "building"
                self.sandbox_url = ""
                self.detail = f"Construction de l'image {self.image} en cours..."
                if background_build:
                    self._build_task = asyncio.create_task(self._build_and_start())
                    return self.status_dict()
                await self._build_and_start()
                return self.status_dict()

            await self._start_container()
            return self.status_dict()

    async def _build_and_start(self) -> None:
        dockerfile = self.project_root / "Dockerfile.sandbox"
        if not dockerfile.is_file():
            self.status = "error"
            self.sandbox_url = ""
            self.detail = f"Dockerfile.sandbox introuvable ({dockerfile})."
            return

        def _build() -> subprocess.CompletedProcess[str]:
            return self._run_cmd(
                [
                    "docker",
                    "build",
                    "-f",
                    str(dockerfile),
                    "-t",
                    self.image,
                    str(self.project_root),
                ],
                timeout=300.0,
            )

        try:
            res = await asyncio.to_thread(_build)
        except Exception as exc:
            self.status = "error"
            self.sandbox_url = ""
            self.detail = f"Échec build sandbox : {exc}"
            return

        if res.returncode != 0:
            err_tail = (res.stderr or res.stdout or "").strip()[-400:]
            self.status = "error"
            self.sandbox_url = ""
            self.detail = f"Échec build sandbox (code {res.returncode}) : {err_tail}"
            return

        await self._start_container()

    async def _start_container(self) -> None:
        self.missions_root.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(self._remove_container_sync)

        port = self._find_free_port()
        self.port = port
        cmd = [
            "docker",
            "run",
            "-d",
            "--rm",
            "--name",
            self.container_name,
            "--read-only",
            "--security-opt",
            "no-new-privileges:true",
            "--cap-drop",
            "ALL",
            "--cpus",
            "1.0",
            "--memory",
            "512m",
            "--pids-limit",
            "128",
            "--tmpfs",
            "/tmp:size=128m,mode=1777",
            "--add-host",
            "host.docker.internal:127.0.0.1",
            "-p",
            f"127.0.0.1:{port}:8766",
            "-e",
            "JARVIS_SANDBOX_MISSIONS_ROOT=/data/missions",
            "-e",
            "JARVIS_SANDBOX_SOCKET=",
            "-e",
            "JARVIS_SANDBOX_HOST=0.0.0.0",
            "-e",
            "JARVIS_SANDBOX_PORT=8766",
            "-v",
            f"{self.missions_root}:/data/missions:rw",
            self.image,
        ]
        try:
            res = await asyncio.to_thread(self._run_cmd, cmd, timeout=30.0)
        except Exception as exc:
            self.status = "error"
            self.sandbox_url = ""
            self.detail = f"Impossible de démarrer le conteneur sandbox : {exc}"
            return

        if res.returncode != 0:
            err_tail = (res.stderr or res.stdout or "").strip()[-400:]
            self.status = "error"
            self.sandbox_url = ""
            self.detail = f"Échec démarrage conteneur sandbox : {err_tail}"
            return

        self.container_id = (res.stdout or "").strip()[:64] or self.container_name
        candidate_url = f"http://127.0.0.1:{port}"
        for _ in range(15):
            if await self._health_check(candidate_url):
                self.sandbox_url = candidate_url
                self.status = "ready"
                self.enforce_isolation = True
                self.detail = f"Sandbox actif sur {candidate_url}"
                return
            await asyncio.sleep(0.25)

        await asyncio.to_thread(self._remove_container_sync)
        self.container_id = None
        self.sandbox_url = ""
        self.status = "error"
        self.detail = f"Conteneur sandbox démarré mais /health injoignable sur {candidate_url}."

    def _remove_container_sync(self) -> None:
        try:
            self._run_cmd(["docker", "rm", "-f", self.container_name], timeout=10.0)
        except Exception:
            pass

    async def rebuild(self, *, background: bool = True) -> dict[str, Any]:
        await self.stop()
        docker_ok = await asyncio.to_thread(self._check_docker_available)
        if not docker_ok:
            self.status = "docker_unavailable"
            self.sandbox_url = ""
            self.detail = "Docker non détecté localement."
            return self.status_dict()
        self.status = "building"
        self.sandbox_url = ""
        self.detail = f"Reconstruction de l'image {self.image} en cours..."
        if background:
            self._build_task = asyncio.create_task(self._build_and_start())
            return self.status_dict()
        await self._build_and_start()
        return self.status_dict()

    async def stop(self) -> None:
        if self._build_task is not None and not self._build_task.done():
            self._build_task.cancel()
            try:
                await self._build_task
            except BaseException:
                pass
            self._build_task = None
        await asyncio.to_thread(self._remove_container_sync)
        self.container_id = None
        self.sandbox_url = ""
        self.port = None


if __name__ == "__main__":
    raise SystemExit(main())
