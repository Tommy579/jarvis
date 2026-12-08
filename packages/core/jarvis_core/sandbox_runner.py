"""Daemon minimaliste d'execution de commandes dans un conteneur frere sans secrets."""

from __future__ import annotations

import json
import os
import re
import socketserver
import subprocess
import tempfile
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any

_MISSION_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")
_MAX_TIMEOUT_S = 120
_DEFAULT_MAX_OUTPUT_BYTES = 65536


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
        return {"ok": False, "error": "Evasion de repertoire mission refusee."}
    root.mkdir(parents=True, exist_ok=True)

    if cwd:
        cand = Path(cwd)
        target = (cand if cand.is_absolute() else (root / cand)).resolve()
    else:
        target = root

    if target != root and not target.is_relative_to(root):
        return {
            "ok": False,
            "error": f"Repertoire de travail refuse hors du dossier mission '{root}' : '{target}'.",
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
            "error": f"Delai d'execution depasse ({timeout}s) dans la sandbox.",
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
            data if isinstance(data, dict) else {"ok": False, "error": "Reponse sandbox invalide."}
        )
    except Exception as exc:
        return {
            "ok": False,
            "sandbox_error": True,
            "error": (
                f"Sandbox mission indisponible ({exc}) : execution locale refusee (aucun fallback)."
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


if __name__ == "__main__":
    raise SystemExit(main())
