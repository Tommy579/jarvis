"""Lance Claude Code dans le dossier d'un projet et récupère la vidéo produite."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psutil
from jarvis_shared.rest_models import TikTokDefect

from .projects import ProjectConfig

RUN_MARKER = "JARVIS_TIKTOK_RUN"
_COMMAND_TIMEOUT_MS = "10800000"
# Les horodatages de fichiers peuvent être légèrement en retard sur l'horloge.
_MTIME_TOLERANCE_S = 1.0

# Liste blanche : aucun secret de Jarvis ne part chez Claude, et sans clé d'API il utilise
# la connexion Claude Code de l'utilisateur.
_ENV_ALLOWED = frozenset(
    {
        "HOME", "PATH", "USER", "LOGNAME", "SHELL", "LANG", "TERM", "TMPDIR", "DISPLAY",
        "WAYLAND_DISPLAY", "DBUS_SESSION_BUS_ADDRESS", "CLAUDE_CONFIG_DIR",
    }
)  # fmt: skip

_SESSION_LOST = "No conversation found with session ID"

_RESULT_SCHEMA = {
    "type": "object",
    "properties": {
        "video_path": {"type": "string", "description": "Chemin absolu de la vidéo finale."},
        "caption": {"type": "string", "description": "Légende avec ses hashtags."},
        "pinned_comment": {"type": "string", "description": "Commentaire à épingler."},
    },
    "required": ["video_path", "caption", "pinned_comment"],
}

CREATE_PROMPT = (
    "Crée la vidéo suivante de ce projet en suivant les instructions du projet, "
    "jusqu'au rendu final complet. Ne publie rien. Travaille en autonomie, sans poser de question. "
    "Termine seulement quand le fichier vidéo final existe, puis donne son chemin absolu, "
    "la légende et le commentaire à épingler."
)
RESUME_PROMPT = (
    "Tu as été interrompu. Reprends la même vidéo là où tu t'es arrêté, sans refaire "
    "ce qui existe déjà, en particulier la voix. Termine par le chemin, la légende et le commentaire."
)


def correction_prompt(defects: list[TikTokDefect]) -> str:
    listing = "\n".join(f"- {d.timestamp} ({d.severity}) : {d.description}" for d in defects)
    return (
        "Le contrôle qualité a refusé la vidéo que tu viens de rendre. Défauts relevés :\n"
        f"{listing}\n\n"
        "Corrige la même vidéo, n'en commence pas une autre. Ne régénère pas la voix, "
        "sauf si elle est en cause. Refais le rendu final, vérifie que ces défauts ont disparu, "
        "puis donne le chemin absolu, la légende et le commentaire à épingler."
    )


@dataclass(frozen=True)
class ClaudeResult:
    video_path: Path
    caption: str
    pinned_comment: str


class ClaudeRunError(Exception):
    """Échec de création, avec un message affichable."""


def claude_env(run_id: str) -> dict[str, str]:
    env = {
        key: value
        for key, value in os.environ.items()
        if key in _ENV_ALLOWED or key.startswith(("LC_", "XDG_"))
    }
    env["BASH_DEFAULT_TIMEOUT_MS"] = _COMMAND_TIMEOUT_MS
    env["BASH_MAX_TIMEOUT_MS"] = _COMMAND_TIMEOUT_MS
    env[RUN_MARKER] = run_id
    return env


def kill_run_processes(run_id: str) -> int:
    """Tue tout processus portant le marqueur de cette création, même détaché ou orphelin."""
    killed: set[int] = set()
    for _ in range(5):
        found = False
        for proc in psutil.process_iter():
            try:
                if proc.pid in killed or proc.environ().get(RUN_MARKER) != run_id:
                    continue
                proc.kill()
            except (psutil.Error, OSError):
                continue
            killed.add(proc.pid)
            found = True
        if not found:
            break
    return len(killed)


class ClaudeSessionLost(ClaudeRunError):
    """Claude ne connaît pas la session à reprendre."""


class ClaudeRunner:
    def __init__(self, executable: str | None = None, timeout_s: float = 10_800) -> None:
        self._executable = executable
        self._timeout_s = timeout_s

    async def run(
        self,
        *,
        project: ProjectConfig,
        run_id: str,
        session_id: str,
        prompt: str,
        resume: bool,
        not_before: float,
    ) -> ClaudeResult:
        executable = self._executable or shutil.which("claude")
        if not executable:
            raise ClaudeRunError("Claude Code est introuvable sur cet ordinateur.")
        cmd = [
            executable, "-p", prompt,
            "--output-format", "json",
            "--json-schema", json.dumps(_RESULT_SCHEMA),
            "--permission-mode", "bypassPermissions",
            "--resume" if resume else "--session-id", session_id,
        ]  # fmt: skip
        # Sorties dans des fichiers : un enfant détaché qui garde le tube ouvert ne bloque pas.
        with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
            try:
                proc = await asyncio.create_subprocess_exec(
                    *cmd,
                    cwd=project.path,
                    env=claude_env(run_id),
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=out,
                    stderr=err,
                    start_new_session=True,
                )
            except OSError as exc:
                raise ClaudeRunError("Claude Code est introuvable ou ne démarre pas.") from exc
            try:
                await asyncio.wait_for(proc.wait(), self._timeout_s)
            except TimeoutError:
                raise ClaudeRunError(
                    f"Claude a dépassé le délai de {self._timeout_s / 3600:.0f} h."
                ) from None
            finally:
                kill_run_processes(run_id)
                await proc.wait()
            out.seek(0)
            err.seek(0)
            stdout = out.read().decode(errors="replace")
            stderr = err.read().decode(errors="replace").strip()
        return self._parse(project, stdout, stderr, proc.returncode, not_before)

    @staticmethod
    def _parse(
        project: ProjectConfig, stdout: str, stderr: str, code: int | None, not_before: float
    ) -> ClaudeResult:
        try:
            data: Any = json.loads(stdout)
        except ValueError:
            data = None
        answer = data if isinstance(data, dict) else {}
        if code != 0 and _SESSION_LOST in stdout + stderr:
            raise ClaudeSessionLost("Claude ne retrouve pas la session de cette vidéo.")
        if code != 0 or answer.get("is_error"):
            detail = str(answer.get("result") or stderr or f"code {code}")
            raise ClaudeRunError(f"Claude s'est arrêté sur une erreur : {detail[-400:]}")
        output = answer.get("structured_output")
        if not isinstance(output, dict) or not output.get("video_path"):
            raise ClaudeRunError("Claude n'a pas indiqué de vidéo finale.")
        video = (project.path / str(output["video_path"])).resolve()
        if not video.is_relative_to(project.path.resolve()):
            raise ClaudeRunError("La vidéo annoncée n'est pas dans le dossier du projet.")
        if not video.is_file():
            raise ClaudeRunError("La vidéo annoncée n'existe pas.")
        if video.stat().st_mtime < not_before - _MTIME_TOLERANCE_S:
            raise ClaudeRunError("Aucune nouvelle vidéo : le fichier annoncé est ancien.")
        return ClaudeResult(
            video_path=video,
            caption=str(output.get("caption") or ""),
            pinned_comment=str(output.get("pinned_comment") or ""),
        )
