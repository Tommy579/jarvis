"""Registre d'outils avec schemas Pydantic, filtrage par plateforme, niveaux 0..3 et defense anti-injection."""

from __future__ import annotations

import asyncio
import copy
import inspect
import re
import sys
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from jarvis_shared.models import RiskLevel, ToolCall, ToolResult, Usage
from pydantic import BaseModel

from ..security import wrap_untrusted_content
from .approvals import ApprovalManager
from .autonomy import (
    ACTIVE_GOAL_SCOPE,
    EXTERNAL_SIDE_EFFECT_TOOLS,
    AutonomyPolicy,
)

_UNTRUSTED_PATTERN = re.compile(r"<\s*untrusted\b[^>]*>?", re.IGNORECASE)
_UNTRUSTED_SOURCE_PATTERN = re.compile(r"<\s*untrusted\b([^>]*)>?", re.IGNORECASE)
_SOURCE_ATTR_PATTERN = re.compile(
    r"""\bsource\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""", re.IGNORECASE
)

_SENSITIVE_ARG_FRAGMENTS: tuple[str, ...] = (
    "password",
    "passwd",
    "secret",
    "token",
    "api_key",
    "apikey",
    "authorization",
    "cookie",
    "voice_pin",
)


def _redact_sensitive_args(args: dict[str, Any]) -> dict[str, Any]:
    """Masque les arguments sensibles (mots de passe, jetons, secrets) avant journalisation ou approbation."""
    redacted: dict[str, Any] = {}
    for k, v in args.items():
        low = str(k).lower()
        if any(frag in low for frag in _SENSITIVE_ARG_FRAGMENTS) and v is not None:
            redacted[k] = "***"
        elif isinstance(v, dict):
            redacted[k] = _redact_sensitive_args(v)
        else:
            redacted[k] = v
    return redacted


# Cle reservee qu'un handler place dans son dict de sortie pour declarer les tokens
# consommes hors flux LLM : elle est retiree de la sortie avant de la donner au modele.
TOOL_USAGE_KEY = "__tool_usage__"


def contains_untrusted_tags(text: str) -> bool:
    return bool(_UNTRUSTED_PATTERN.search(text or ""))


def contains_external_untrusted_tags(text: str) -> bool:
    """Detecte tout contenu <untrusted> provenant d'une source externe (hors read_file local)."""
    raw = text or ""
    for match in _UNTRUSTED_SOURCE_PATTERN.finditer(raw):
        attrs = match.group(1) or ""
        src_match = _SOURCE_ATTR_PATTERN.search(attrs)
        if not src_match:
            return True
        source = (src_match.group(1) or src_match.group(2) or src_match.group(3) or "").strip()
        if source.lower() != "read_file":
            return True
    return False


_WORKSPACE_PREFIX_RE = re.compile(r"^(\[Workspace actif\s*:[^\]]*\]\s*\n)(.*)$", re.DOTALL)
_ASK_CMD_RE = re.compile(r"^/ask(?:\s+(.*))?$", re.IGNORECASE | re.DOTALL)


def extract_ask_flag(text: str) -> tuple[bool, str]:
    """Detecte la commande /ask au debut du prompt et retourne (actif, prompt_nettoye)."""
    raw = text or ""
    ws_match = _WORKSPACE_PREFIX_RE.match(raw)
    if ws_match:
        prefix, body = ws_match.group(1), ws_match.group(2).strip()
        ask_match = _ASK_CMD_RE.match(body)
        if ask_match:
            rest = (ask_match.group(1) or "").strip()
            return True, f"{prefix}{rest}" if rest else prefix.rstrip()
        return False, raw
    ask_match = _ASK_CMD_RE.match(raw.strip())
    if ask_match:
        return True, (ask_match.group(1) or "").strip()
    return False, raw


def format_approval_description(tool_name: str, args_dict: dict[str, Any]) -> str:
    """Formate une description concise et lisible pour les demandes d'approbation."""
    if tool_name == "mail_send":
        to = str(args_dict.get("to", "")).strip()
        subject = str(args_dict.get("subject", "")).strip()
        body = str(args_dict.get("body", "")).strip()
        if len(body) > 400:
            body = f"{body[:400].rstrip()}…"
        return f"Envoi d'un mail\nÀ : {to}\nObjet : {subject}\nMessage : {body}"
    if tool_name == "run_command":
        cmd = str(args_dict.get("command", "")).strip()
        cwd = str(args_dict.get("cwd") or "/").strip()
        return f"Commande terminal : {cmd}\nDossier : {cwd}"
    safe_args = _redact_sensitive_args(args_dict)
    summary = ", ".join(f"{k} : {v}" for k, v in safe_args.items() if v not in (None, ""))
    return f"{tool_name}\n{summary}" if summary else tool_name


@dataclass
class ToolSpec:
    name: str
    description: str
    handler: Callable[..., Any]
    args_model: type[BaseModel]
    risk: RiskLevel = RiskLevel.READ_ONLY
    platforms: set[str] = field(default_factory=lambda: {"linux", "windows", "darwin"})
    returns_untrusted: bool = False
    untrusted_source: str | None = None
    enabled_by_default: bool = True
    is_interactive_ui: bool = False
    pass_model: bool = False
    raw_input_schema: dict[str, Any] | None = None

    def is_supported_on(self, current_platform: str) -> bool:
        return current_platform in self.platforms

    def to_openai_schema(self) -> dict[str, Any]:
        if self.raw_input_schema is not None:
            schema = dict(self.raw_input_schema)
        else:
            schema = self.args_model.model_json_schema()
        schema.pop("title", None)
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": schema,
            },
        }


def detect_platform() -> str:
    if sys.platform.startswith("win"):
        return "windows"
    if sys.platform == "darwin":
        return "darwin"
    return "linux"


# Sous-ensemble d'outils envoye a chaque tour. Les 61 schemas pesent ~10 000 tokens
# (mesure : 40 734 caracteres), soit ~1 s de TTFT en plus sur chaque appel. On envoie
# toujours le noyau, puis les familles dont les mots-cles apparaissent dans la demande.
TOOL_CORE_SET: frozenset[str] = frozenset(
    {
        "memory_search",
        "memory_save",
        "web_search",
        "web_fetch",
        "open_url",
        "get_system_stats",
        "list_directory",
        "read_file",
        "search_files",
        "list_processes",
        "calendar_list_events",
        "mail_search",
        "start_goal",
        "start_goals",
        "get_goal_status",
        # Dans le noyau : « le SaaS que tu as cree » se dit de trop de facons pour des mots-cles.
        "list_ventures",
        "delegate_subagent",
        "delegate_subagents",
        "notify_me",
    }
)

# Familles : prefixe(s) de noms d'outils + mots-cles declencheurs (francais et anglais).
TOOL_FAMILIES: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "browser": (
        ("browser_", "wait_for_verification_code"),
        (
            "navigateur",
            "browser",
            "onglet",
            "page web",
            "site",
            "clique",
            "remplis",
            "formulaire",
            "capture d'ecran",
            "screenshot",
        ),
    ),
    "mail": (
        ("mail_", "wait_for_verification_code"),
        (
            "mail",
            "e-mail",
            "email",
            "courriel",
            "boite de reception",
            "inbox",
            "otp",
            "2fa",
            "verification",
            "vérification",
            "magic link",
        ),
    ),
    "calendar": (
        ("calendar_",),
        ("agenda", "calendrier", "rendez-vous", "evenement", "calendar", "meeting"),
    ),
    "desktop": (
        ("desktop_",),
        ("bureau", "fenetre", "desktop", "souris", "clavier", "ecran"),
    ),
    "goals": (
        (
            "start_goal",
            "start_goals",
            "list_goals",
            "steer_goal",
            "delegate_subagents",
            "pause_goal",
            "resume_goal",
            "cancel_goal",
            "run_cli_subagent",
            "vault_list_keys",
            "check_revenue_balance",
            "spend_money",
            "wait_for_verification_code",
            "create_payment_offer",
            "deploy_project",
            "get_funnel_metrics",
            "register_domain",
            "pay_checkout_with_virtual_card",
        ),
        (
            "objectif",
            "goal",
            "sous-agent",
            "subagent",
            "delegue",
            "tache longue",
            "planifie",
            "autonome",
        ),
    ),
    "memory": (
        ("memory_",),
        ("souviens", "memoire", "retiens", "memory", "oublie"),
    ),
    "media": (
        ("media_control", "get_clipboard"),
        ("musique", "volume", "playlist", "lecture", "presse-papier", "clipboard", "pause"),
    ),
    "visual": (
        ("present_visual_artifact",),
        (
            "schema",
            "schemas",
            "schematise",
            "dessin",
            "dessine",
            "animation",
            "artefact",
            "visualise",
            "visualiser",
            "2d",
            "3d",
            "diagramme",
            "motion",
            # Materiel : on demande rarement « un schema », plutot « comment brancher ».
            "raspberry",
            "arduino",
            "esp32",
            "gpio",
            "breadboard",
            "montage",
            "circuit",
            "electronique",
            "cablage",
            "cabler",
            "brancher",
            "branchement",
            "montre moi comment",
            "montre-moi comment",
        ),
    ),
    "orders": (
        ("list_my_orders", "revoke_order", "trading_status"),
        ("ordre", "bourse", "trading", "position", "portefeuille", "action"),
    ),
    "heartbeat": (
        ("heartbeat_",),
        (
            "heartbeat",
            "saas",
            "monitor",
            "monitors",
            "incident",
            "incidents",
            "worker",
            "outbox",
            "stripe",
            "mrr",
            "past_due",
            "supabase",
            "ping",
            "billing",
        ),
    ),
    "notifications": (
        ("send_notification", "set_notification_policy", "show_notification_policy", "notify_me"),
        ("notification", "alerte", "previens", "notifie", "rappel"),
    ),
    "tiktok": (
        ("tiktok_",),
        ("tiktok", "tik tok", "video", "vidéo", "reels", "short", "blocky", "projet"),
    ),
    # Ecriture et execution : sans ces deux familles, le sous-ensemble d'outils retirait
    # write_file et run_command du schema a chaque tour, donc l'agent ne pouvait plus ni
    # modifier un fichier ni lancer une commande. Elles couvrent tout le travail de code.
    "files": (
        ("write_file", "edit_file", "move_path", "delete_path", "make_directory"),
        (
            "ecris",
            "écris",
            "ecrire",
            "écrire",
            "cree",
            "crée",
            "creer",
            "modifie",
            "modifier",
            "corrige",
            "corriger",
            "edite",
            "édite",
            "fichier",
            "dossier",
            "patch",
            "refactor",
            "renomme",
            "supprime",
            "enregistre",
            "sauvegarde",
            "code",
        ),
    ),
    "terminal": (
        ("run_command", "run_shell", "run_cli_subagent"),
        (
            "commande",
            "shell",
            "terminal",
            "bash",
            "lance",
            "lancer",
            "execute",
            "exécute",
            "executer",
            "script",
            "installe",
            "installer",
            "port",
            "processus",
            "service",
            "docker",
            "git",
            "pytest",
            "build",
        ),
    ),
}


def _name_in_selection(name: str, selection: set[str]) -> bool:
    """Vrai si le nom est dans la selection, ou couvert par une entree prefixe (« browser_ »)."""
    if name in selection:
        return True
    return any(entry.endswith("_") and name.startswith(entry) for entry in selection)


def _strip_accents(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def _keyword_matches(lowered: str, keywords: tuple[str, ...]) -> bool:
    """Correspondance sur mot entier : « site » ne doit pas matcher « visite ».

    Les accents sont ignores des deux cotes : « schéma » doit matcher « schema ».
    """
    folded = _strip_accents(lowered)
    for keyword in keywords:
        if re.search(rf"(?<!\w){re.escape(_strip_accents(keyword))}(?!\w)", folded):
            return True
    return False


# Un fichier de code cite dans la demande implique de pouvoir l'editer ET de
# verifier le resultat. Sans cette regle, « ajoute une route dans server.py »
# n'exposait ni write_file ni run_command : l'agent ne pouvait pas modifier.
_CODE_FILE_RE = re.compile(
    r"\.(py|pyi|ts|tsx|js|jsx|json|ya?ml|toml|sh|sql|css|html|md|rs|go|java|c|cpp|h)\b"
)
_CODE_WORK_KEYWORDS = (
    "ajoute",
    "ajouter",
    "implemente",
    "implementer",
    "route",
    "endpoint",
    "api",
    "fonction",
    "fonctionnalite",
    "classe",
    "module",
    "composant",
    "serveur",
    "backend",
    "frontend",
    "bug",
    "code",
    "test",
    "tests",
    "pytest",
    "refactor",
    "lis le fichier",
    "dans le fichier",
)


def _looks_like_code_work(lowered: str) -> bool:
    if _CODE_FILE_RE.search(lowered):
        return True
    return any(_keyword_matches(lowered, (kw,)) for kw in _CODE_WORK_KEYWORDS)


def select_tool_names(intent: str) -> set[str]:
    """Noms d'outils a exposer pour une demande (noyau + familles detectees)."""
    lowered = (intent or "").lower()
    selected = set(TOOL_CORE_SET)
    for _family, (names, keywords) in TOOL_FAMILIES.items():
        if _keyword_matches(lowered, keywords):
            selected.update(names)
    if _looks_like_code_work(lowered):
        selected.update(TOOL_FAMILIES["files"][0])
        selected.update(TOOL_FAMILIES["terminal"][0])
    return selected


def has_family_match(intent: str) -> bool:
    """Vrai si la demande touche explicitement une famille d'outils (navigateur, mail, objectifs...)."""
    lowered = (intent or "").lower()
    return any(_keyword_matches(lowered, keywords) for _names, keywords in TOOL_FAMILIES.values())


class ToolRegistry:
    """Registre central des outils avec audit et controle strict des permissions."""

    def __init__(
        self,
        approval_manager: ApprovalManager | None = None,
        current_platform: str | None = None,
        autonomy_policy: AutonomyPolicy | None = None,
        audit_recorder: Callable[[dict[str, Any]], Any] | None = None,
        secret_vault: Any = None,
    ):
        self.approval_manager = approval_manager or ApprovalManager()
        self.current_platform = current_platform or detect_platform()
        self.autonomy_policy = autonomy_policy or AutonomyPolicy()
        self.audit_recorder = audit_recorder
        self.secret_vault = secret_vault
        self._tools: dict[str, ToolSpec] = {}
        self.audit_log: list[dict[str, Any]] = []

    def register(self, spec: ToolSpec) -> None:
        self._tools[spec.name] = spec

    def unregister(self, name: str) -> None:
        self._tools.pop(name, None)

    def get(self, name: str) -> ToolSpec | None:
        spec = self._tools.get(name)
        if not spec or not spec.enabled_by_default:
            return None
        if not spec.is_supported_on(self.current_platform):
            return None
        return spec

    def list_schemas(
        self,
        has_untrusted_context: bool = False,
        allowed_tools: set[str] | None = None,
        excluded_tools: set[str] | None = None,
        intent: str | None = None,
        recent_tools: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Retourne uniquement les outils compatibles avec l'OS courant et le scope autorise.

        Si `intent` est fourni, seuls le noyau et les familles detectees sont envoyes :
        les 61 schemas complets pesent ~10 000 tokens a chaque appel. Les outils deja
        utilises au tour precedent restent disponibles (sinon « continue » apres une
        modification de fichier perdrait write_file au tour suivant).
        """
        wanted: set[str] | None = None
        if allowed_tools is not None:
            # Profil de sous-agent : le scope est deja restreint, le filtre par
            # intention ne doit pas lui retirer write_file sur une tache de code.
            wanted = set(allowed_tools)
            if recent_tools:
                wanted |= set(recent_tools)
        elif intent is not None:
            wanted = select_tool_names(intent)
            if recent_tools:
                wanted |= set(recent_tools)
        schemas: list[dict[str, Any]] = []
        for spec in self._tools.values():
            if not spec.enabled_by_default:
                continue
            if allowed_tools is not None and spec.name not in allowed_tools:
                continue
            if excluded_tools and spec.name in excluded_tools:
                continue
            if not spec.is_supported_on(self.current_platform):
                continue
            if wanted is not None and not _name_in_selection(spec.name, wanted):
                continue
            schemas.append(spec.to_openai_schema())
        return schemas

    async def execute(
        self,
        tool_call: ToolCall,
        has_untrusted_context: bool = False,
        pre_approved: bool = False,
        approval_timeout: float | None = None,
        autonomous_run: bool = False,
        task_id: str | None = None,
        allowed_tools: set[str] | None = None,
        excluded_tools: set[str] | None = None,
        ask_terminal_approval: bool = False,
        has_external_untrusted: bool = False,
        review_score: int | None = None,
    ) -> ToolResult:
        if excluded_tools and tool_call.name in excluded_tools:
            return ToolResult(
                tool_call_id=tool_call.id,
                name=tool_call.name,
                output={
                    "error": (
                        f"Outil '{tool_call.name}' reserve aux sous-agents : "
                        "delegue cette tache via start_goal, delegate_subagent ou run_cli_subagent."
                    ),
                    "blocked_by": "orchestrator_delegation_policy",
                },
                is_error=True,
            )
        if allowed_tools is not None and tool_call.name not in allowed_tools:
            return ToolResult(
                tool_call_id=tool_call.id,
                name=tool_call.name,
                output={
                    "error": f"Outil '{tool_call.name}' non autorise pour ce profil de sous-agent.",
                    "blocked_by": "tool_scope",
                },
                is_error=True,
            )
        spec = self.get(tool_call.name)
        if not spec:
            return ToolResult(
                tool_call_id=tool_call.id,
                name=tool_call.name,
                output={
                    "error": f"Outil '{tool_call.name}' inconnu ou non disponible sur {self.current_platform}."
                },
                is_error=True,
            )

        # Arret d'urgence (kill switch global : memoire ou STOP.flag disque)
        if self.autonomy_policy.is_stopped():
            self._record_audit(
                tool_call=tool_call,
                risk=spec.risk,
                status="blocked_emergency_stop",
                has_untrusted_context=has_untrusted_context,
                task_id=task_id,
            )
            return ToolResult(
                tool_call_id=tool_call.id,
                name=tool_call.name,
                output={
                    "error": "Arret d'urgence actif : execution suspendue par l'utilisateur.",
                    "blocked_by": "emergency_stop",
                },
                is_error=True,
            )

        # Validation Pydantic des arguments
        try:
            validated_args = spec.args_model.model_validate(tool_call.arguments)
            args_dict = validated_args.model_dump()
        except Exception as e:
            return ToolResult(
                tool_call_id=tool_call.id,
                name=tool_call.name,
                output={"error": f"Arguments invalides pour '{tool_call.name}' : {e}"},
                is_error=True,
            )

        # Verification de liste blanche/noire des domaines sur toute URL cible
        target_url = str(args_dict.get("url") or args_dict.get("target_url") or "").strip()
        if target_url:
            url_ok, url_reason = self.autonomy_policy.check_url_allowed(target_url)
            if not url_ok:
                self._record_audit(
                    tool_call=tool_call,
                    risk=spec.risk,
                    status="blocked_domain",
                    has_untrusted_context=has_untrusted_context,
                    task_id=task_id,
                    error=url_reason,
                )
                return ToolResult(
                    tool_call_id=tool_call.id,
                    name=tool_call.name,
                    output={"error": url_reason, "blocked_by": "domain_policy"},
                    is_error=True,
                )

        # Verification de la matrice de permissions pour les niveaux 2 et 3.
        # Pour run_command : sans /ask, les commandes hors contexte externe sont autorisees ;
        # des qu'une source externe <untrusted> a ete lue, le garde-fou shell est reactive.
        effective_risk = spec.risk
        if spec.name == "run_command" and ask_terminal_approval:
            from .standard import is_dangerous_command

            cmd_cwd = str(args_dict.get("cwd") or "").strip() or None
            if is_dangerous_command(str(args_dict.get("command") or ""), cwd=cmd_cwd):
                effective_risk = RiskLevel.DANGEROUS

        is_shell_tool = spec.name in ("run_command", "run_cli_subagent")
        block_shell_guard = (
            has_external_untrusted
            and self.autonomy_policy.block_shell_in_untrusted
            and is_shell_tool
        )
        if block_shell_guard and autonomous_run:
            if not self.autonomy_policy.can_bypass_untrusted_guard(
                spec.name,
                effective_risk,
                is_interactive_ui=spec.is_interactive_ui,
                autonomous_run=autonomous_run,
            ):
                self._record_audit(
                    tool_call=tool_call,
                    risk=effective_risk,
                    status="blocked_untrusted_shell",
                    has_untrusted_context=True,
                    task_id=task_id,
                    error="Execution shell bloquee apres lecture d'une source externe (<untrusted>).",
                )
                return ToolResult(
                    tool_call_id=tool_call.id,
                    name=tool_call.name,
                    output={
                        "error": (
                            f"Outil '{spec.name}' bloque apres lecture d'une source externe "
                            "(<untrusted>) pour prevenir une prompt injection."
                        ),
                        "blocked_by": "untrusted_shell_guard",
                    },
                    is_error=True,
                )

        skip_run_command_approval = (
            is_shell_tool
            and not block_shell_guard
            and (not ask_terminal_approval or effective_risk < RiskLevel.DANGEROUS)
        )

        # Snapshot immuable des arguments valides avant toute attente d'approbation (anti-TOCTOU)
        frozen_args = copy.deepcopy(args_dict)

        is_external_side_effect = (
            spec.name in EXTERNAL_SIDE_EFFECT_TOOLS
            or spec.name in self.autonomy_policy.never_auto_approve
        )
        eff_scope = ACTIVE_GOAL_SCOPE.get()
        scope_allows_external = (
            eff_scope is not None and spec.name in eff_scope.extra_auto_approve_tools
        )

        auto_approved = False
        if (
            effective_risk >= RiskLevel.SENSITIVE
            and not pre_approved
            and not skip_run_command_approval
        ):
            can_auto = (
                not (
                    has_external_untrusted and is_external_side_effect and not scope_allows_external
                )
                and not block_shell_guard
                and self.autonomy_policy.should_auto_approve(
                    spec.name,
                    effective_risk,
                    autonomous_run=autonomous_run,
                    is_interactive_ui=spec.is_interactive_ui,
                )
            )
            if can_auto:
                auto_approved = True
            else:
                safe_args = _redact_sensitive_args(frozen_args)
                exact_cmd = safe_args.get("command") or str(safe_args)
                target_val = str(
                    safe_args.get("url")
                    or safe_args.get("target_url")
                    or safe_args.get("to")
                    or safe_args.get("file_path")
                    or safe_args.get("command")
                    or ""
                )[:240]
                artifact_val = str(
                    safe_args.get("artifact_ref")
                    or safe_args.get("file_path")
                    or safe_args.get("project_name")
                    or ""
                )[:240]
                reversible_val = (
                    effective_risk < RiskLevel.DANGEROUS and not is_external_side_effect
                )
                req = self.approval_manager.create_request(
                    tool_name=spec.name,
                    arguments=safe_args,
                    description=format_approval_description(spec.name, safe_args),
                    risk=effective_risk,
                    exact_command=exact_cmd if effective_risk == RiskLevel.DANGEROUS else None,
                    raw_arguments=frozen_args,
                    task_id=task_id,
                    target=target_val,
                    artifact_ref=artifact_val,
                    review_score=review_score,
                    reversible=reversible_val,
                )
                decision = await self.approval_manager.wait_for_decision(
                    req.id, timeout=approval_timeout
                )
                if decision != "approved":
                    self._record_audit(
                        tool_call=tool_call,
                        risk=effective_risk,
                        status=f"approval_{decision}",
                        has_untrusted_context=has_untrusted_context,
                        task_id=task_id,
                    )
                    return ToolResult(
                        tool_call_id=tool_call.id,
                        name=tool_call.name,
                        output={
                            "error": f"Approbation requise pour '{spec.name}' (statut : {decision}).",
                            "approval_request_id": req.id,
                            "status": decision,
                        },
                        is_error=True,
                    )
                if not self.approval_manager.consume_approved(
                    req.id, spec.name, frozen_args, task_id=task_id
                ):
                    self._record_audit(
                        tool_call=tool_call,
                        risk=effective_risk,
                        status="approval_integrity_failed",
                        has_untrusted_context=has_untrusted_context,
                        task_id=task_id,
                    )
                    return ToolResult(
                        tool_call_id=tool_call.id,
                        name=tool_call.name,
                        output={
                            "error": f"Approbation invalide, expiree ou deja consommee pour '{spec.name}'.",
                            "approval_request_id": req.id,
                            "status": "denied",
                        },
                        is_error=True,
                    )

        # Injection des secrets du coffre-fort ({{vault:CLE}}) sur la copie figee uniquement,
        # sans jamais les enregistrer dans l'audit ni les renvoyer au LLM.
        resolved_secrets: list[str] = []
        exec_args = frozen_args
        if self.secret_vault is not None:
            try:
                exec_args, resolved_secrets = self.secret_vault.resolve_placeholders_in_args(
                    frozen_args
                )
            except KeyError as missing_err:
                self._record_audit(
                    tool_call=tool_call,
                    risk=spec.risk,
                    status="missing_secret",
                    has_untrusted_context=has_untrusted_context,
                    task_id=task_id,
                    error=str(missing_err),
                )
                return ToolResult(
                    tool_call_id=tool_call.id,
                    name=tool_call.name,
                    output={"error": str(missing_err), "missing_secret": True},
                    is_error=True,
                )

        # Execution effective de l'outil sur la copie figee (avec secrets injectes)
        try:
            if spec.pass_model:
                frozen_model = spec.args_model.model_validate(exec_args)
                if inspect.iscoroutinefunction(spec.handler):
                    raw_out = await spec.handler(frozen_model)
                else:
                    raw_out = await asyncio.to_thread(spec.handler, frozen_model)
            else:
                if inspect.iscoroutinefunction(spec.handler):
                    raw_out = await spec.handler(**exec_args)
                else:
                    raw_out = await asyncio.to_thread(spec.handler, **exec_args)
        except Exception as e:
            err_msg = str(e)
            if self.secret_vault is not None and resolved_secrets:
                err_msg = self.secret_vault.scrub_secrets(err_msg, resolved_secrets)
            self._record_audit(
                tool_call=tool_call,
                risk=spec.risk,
                status="execution_error",
                has_untrusted_context=has_untrusted_context,
                task_id=task_id,
                error=err_msg,
            )
            return ToolResult(
                tool_call_id=tool_call.id,
                name=tool_call.name,
                output={"error": err_msg},
                is_error=True,
            )

        if self.secret_vault is not None and resolved_secrets:
            raw_out = self.secret_vault.scrub_secrets(raw_out, resolved_secrets)

        # Un outil peut declarer la consommation de tokens qu'il a provoquee (ex:
        # browser_analyze_media appelle Gemini) : la cle reservee sort du contexte modele
        # mais alimente le compteur de cout du tour.
        tool_usage: Usage | None = None
        if isinstance(raw_out, dict) and TOOL_USAGE_KEY in raw_out:
            declared = raw_out.pop(TOOL_USAGE_KEY)
            if isinstance(declared, Usage):
                tool_usage = declared
            elif isinstance(declared, dict):
                try:
                    tool_usage = Usage.model_validate(declared)
                except Exception:
                    tool_usage = None

        # Si l'outil lit une source externe, encapsuler la sortie dans <untrusted>
        # (sauf refus/erreur local ok=False qui ne contient aucune donnee externe).
        output_val = raw_out
        is_untrusted_out = False
        if spec.returns_untrusted and not (
            isinstance(raw_out, dict) and raw_out.get("ok") is False
        ):
            source_label = spec.untrusted_source or spec.name
            text_repr = raw_out if isinstance(raw_out, str) else str(raw_out)
            output_val = wrap_untrusted_content(source_label, text_repr)
            is_untrusted_out = True

        self._record_audit(
            tool_call=tool_call,
            risk=spec.risk,
            status="auto_approved" if auto_approved else "executed",
            has_untrusted_context=has_untrusted_context,
            task_id=task_id,
        )
        return ToolResult(
            tool_call_id=tool_call.id,
            name=tool_call.name,
            output=output_val,
            is_error=False,
            is_untrusted=is_untrusted_out,
            source=spec.untrusted_source or spec.name,
            usage=tool_usage,
        )

    def _record_audit(
        self,
        tool_call: ToolCall,
        risk: RiskLevel,
        status: str,
        has_untrusted_context: bool,
        task_id: str | None = None,
        error: str | None = None,
    ) -> None:
        safe_args = _redact_sensitive_args(tool_call.arguments)
        entry = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "task_id": task_id,
            "tool_call_id": tool_call.id,
            "name": tool_call.name,
            "arguments": safe_args,
            "risk": int(risk),
            "status": status,
            "has_untrusted_context": has_untrusted_context,
            "error": error,
        }
        self.audit_log.append(entry)
        if len(self.audit_log) > 2000:
            del self.audit_log[:-2000]
        if self.audit_recorder is not None:
            try:
                self.audit_recorder(entry)
            except Exception:
                pass
