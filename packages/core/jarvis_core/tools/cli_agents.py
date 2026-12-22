"""Outils CLI pour déléguer des sous-tâches à `agy`, `hermes` ou `claude` (Claude Code) comme sous-agents."""

from __future__ import annotations

import asyncio
import os
import shutil
import signal
from pathlib import Path
from typing import Any, Literal

from jarvis_shared.models import RiskLevel
from pydantic import BaseModel, Field, field_validator

from jarvis_core.tools.registry import ToolRegistry, ToolSpec

CliAgentName = Literal["agy", "hermes", "claude"]

DEFAULT_HERMES_MODEL = "deepseek/deepseek-v4.1-flash-1017"
DEFAULT_HERMES_PROVIDER = "openrouter"

_CLAUDE_PERMISSION_MODES: dict[str, str] = {
    "auto": "bypassPermissions",
    "accept-edits": "acceptEdits",
    "plan": "plan",
}


class RunCliSubagentArgs(BaseModel):
    agent: CliAgentName = Field(
        description=(
            "Agent CLI à exécuter : 'agy' (Antigravity CLI), 'hermes' (Hermes Agent) "
            "ou 'claude' (Claude Code)."
        )
    )

    @field_validator("agent", mode="before")
    @classmethod
    def _normalize_agent(cls, v: Any) -> Any:
        if isinstance(v, str):
            norm = v.strip().lower()
            if norm in ("claude-code", "claude_code", "claude code", "claudecode"):
                return "claude"
            return norm
        return v

    prompt: str = Field(
        min_length=1,
        max_length=12000,
        description=(
            "Pour 'agy', 'hermes' et 'claude' : objectif global ou général orienté résultat (le besoin, le contexte, "
            "les contraintes et le résultat attendu avec workdir), sans dicter de suite de commandes shell (sed, cat), "
            "ni de numéros de lignes, ni de pas-à-pas micro-managé — ils explorent, lisent, modifient et vérifient "
            "eux-mêmes en autonomie."
        ),
    )
    workdir: str | None = Field(
        default=None,
        description="Répertoire de travail cible (optionnel).",
    )
    model: str | None = Field(
        default=None,
        description=(
            "Modèle optionnel. Pour 'hermes', défaut 'deepseek/deepseek-v4.1-flash-1017' "
            "via OpenRouter (ou 'qwen3.5:2b' en secours local uniquement si nécessaire). "
            "Pour 'claude', alias ('sonnet', 'opus', 'haiku') ou identifiant complet."
        ),
    )
    provider: str | None = Field(
        default=None,
        description="Fournisseur explicite pour hermes (défaut: 'openrouter', ou 'ollama' pour qwen3.5:2b).",
    )
    mode: Literal["auto", "accept-edits", "plan"] = Field(
        default="auto",
        description="Mode d'exécution pour agy et claude ('auto', 'accept-edits' ou 'plan').",
    )
    timeout_s: float = Field(
        default=180.0,
        ge=5.0,
        le=900.0,
        description="Délai maximal d'exécution en secondes.",
    )


def _normalize_cli_model(raw: str | None) -> str | None:
    if not raw or not raw.strip():
        return None
    cleaned = raw.strip()
    low = cleaned.lower()
    if low in ("qwen-3.5-2b", "qwen3.5-2b", "ollama/qwen3.5:2b"):
        return "qwen3.5:2b"
    if low in ("deepseek-v4.1-1017", "deepseek-v4.1-flash-1017"):
        return "deepseek/deepseek-v4.1-flash-1017"
    return cleaned


def build_cli_subagent_command(
    *,
    agent: CliAgentName,
    prompt: str,
    workdir: str | None = None,
    model: str | None = None,
    provider: str | None = None,
    mode: Literal["auto", "accept-edits", "plan"] = "auto",
    executable: str | None = None,
) -> tuple[list[str], str | None]:
    """Construit la ligne de commande et le cwd pour `agy`, `hermes` ou `claude`."""
    cwd: str | None = None
    if workdir and workdir.strip():
        resolved = Path(workdir).expanduser().resolve()
        if resolved.exists() and resolved.is_dir():
            cwd = str(resolved)

    norm_model = _normalize_cli_model(model)
    bin_path = executable or shutil.which(agent) or agent

    if agent == "agy":
        cmd = [
            bin_path,
            "-p",
            prompt,
            "--output-format",
            "text",
            "--mode",
            mode,
        ]
        if norm_model:
            cmd.extend(["--model", norm_model])
        if cwd:
            cmd.extend(["--add-dir", cwd])
        return cmd, cwd

    if agent == "claude":
        perm_mode = _CLAUDE_PERMISSION_MODES.get(mode, "bypassPermissions")
        cmd = [
            bin_path,
            "-p",
            prompt,
            "--output-format",
            "text",
            "--no-session-persistence",
            "--permission-mode",
            perm_mode,
        ]
        if norm_model:
            cmd.extend(["--model", norm_model])
        if cwd:
            cmd.extend(["--add-dir", cwd])
        return cmd, cwd

    effective_model = norm_model or DEFAULT_HERMES_MODEL
    effective_provider = provider
    if not effective_provider:
        if effective_model == "qwen3.5:2b" or ":" in effective_model:
            effective_provider = "ollama"
        else:
            effective_provider = DEFAULT_HERMES_PROVIDER

    cmd = [
        bin_path,
        "-z",
        prompt,
        "-m",
        effective_model,
        "--provider",
        effective_provider,
        "--yolo",
    ]
    if cwd:
        cmd.extend(["--in", cwd])
    return cmd, cwd


def _kill_process_group(proc: asyncio.subprocess.Process) -> None:
    if proc.returncode is not None:
        return
    try:
        if os.name != "nt" and proc.pid:
            os.killpg(proc.pid, signal.SIGKILL)
        else:
            proc.kill()
    except ProcessLookupError:
        pass
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


_MAX_STREAM_BYTES = 512_000


async def _read_capped_stream(
    stream: asyncio.StreamReader | None, max_bytes: int = _MAX_STREAM_BYTES
) -> bytes:
    if stream is None:
        return b""
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await stream.read(65536)
        if not chunk:
            break
        if total < max_bytes:
            remaining = max_bytes - total
            chunks.append(chunk[:remaining])
            total += min(len(chunk), remaining)
    return b"".join(chunks)


async def execute_cli_subagent(args: RunCliSubagentArgs) -> dict[str, Any]:
    """Exécute `agy`, `hermes` ou `claude` en sous-processus non interactif et retourne sa sortie."""
    exe = shutil.which(args.agent)
    if not exe:
        return {
            "ok": False,
            "agent": args.agent,
            "error": f"Binaire '{args.agent}' introuvable dans le PATH.",
        }

    cmd, cwd = build_cli_subagent_command(
        agent=args.agent,
        prompt=args.prompt,
        workdir=args.workdir,
        model=args.model,
        provider=args.provider,
        mode=args.mode,
        executable=exe,
    )
    proc_env = (
        {k: v for k, v in os.environ.items() if k != "CLAUDECODE"}
        if args.agent == "claude"
        else None
    )
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=cwd,
        env=proc_env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=(os.name != "nt"),
    )
    try:
        if getattr(proc, "stdout", None) is not None and getattr(proc, "stderr", None) is not None:
            stdout_b, stderr_b, _ = await asyncio.wait_for(
                asyncio.gather(
                    _read_capped_stream(proc.stdout),
                    _read_capped_stream(proc.stderr),
                    proc.wait(),
                ),
                timeout=float(args.timeout_s),
            )
        else:
            raw_out, raw_err = await asyncio.wait_for(
                proc.communicate(), timeout=float(args.timeout_s)
            )
            stdout_b = (raw_out or b"")[:_MAX_STREAM_BYTES]
            stderr_b = (raw_err or b"")[:_MAX_STREAM_BYTES]
    except (TimeoutError, asyncio.TimeoutError):
        _kill_process_group(proc)
        await proc.wait()
        return {
            "ok": False,
            "agent": args.agent,
            "command": cmd[:4],
            "error": f"Dépassement du délai ({args.timeout_s:.0f}s) pour {args.agent}.",
        }
    except asyncio.CancelledError:
        _kill_process_group(proc)
        await proc.wait()
        raise

    stdout = stdout_b.decode("utf-8", errors="replace").strip()
    stderr = stderr_b.decode("utf-8", errors="replace").strip()
    ok = proc.returncode == 0
    return {
        "ok": ok,
        "agent": args.agent,
        "returncode": proc.returncode,
        "model": _normalize_cli_model(args.model)
        or (DEFAULT_HERMES_MODEL if args.agent == "hermes" else "default"),
        "output": stdout[-8000:] if stdout else "",
        "stderr": stderr[-2000:] if stderr else "",
    }


class CLIAgentToolkit:
    """Expose `run_cli_subagent` pour piloter `agy`, `hermes` et `claude` en CLI."""

    def register_all(self, registry: ToolRegistry) -> None:
        registry.register(
            ToolSpec(
                name="run_cli_subagent",
                description=(
                    "Agent CLI externe de dernier recours ('agy', 'hermes' ou 'claude' pour Claude Code). "
                    "À n'utiliser QUE si l'utilisateur demande explicitement 'agy', 'hermes' ou 'claude'/'claude code', "
                    "ou si les sous-agents standards (`delegate_subagent` / `start_goal`) ont échoué. "
                    "Dans ce cas, confie un objectif global avec `workdir` sans dicter de micro-étapes."
                ),
                handler=self.run_cli_subagent,
                args_model=RunCliSubagentArgs,
                risk=RiskLevel.SENSITIVE,
                returns_untrusted=True,
                untrusted_source="cli_subagent",
                pass_model=True,
            )
        )

    async def run_cli_subagent(self, args: RunCliSubagentArgs) -> dict[str, Any]:
        return await execute_cli_subagent(args)
