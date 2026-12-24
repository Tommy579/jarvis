"""Boucle agent a limite adaptative, execution parallele d'outils, streaming TTS et sous-agents."""

from __future__ import annotations

import asyncio
import contextvars
import inspect
import json
import os
import re
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from jarvis_shared.models import (
    AgentState,
    ImageAttachment,
    Message,
    RiskLevel,
    Role,
    ToolCall,
    ToolResult,
    Usage,
)
from pydantic import BaseModel, Field

from jarvis_core.channels.telegram import strip_telegram_continuation_markers
from jarvis_core.llm.base import BudgetExceededError, ProviderError
from jarvis_core.llm.router import LLMRouter
from jarvis_core.memory.engine import strip_telegram_suite_prompt_instructions
from jarvis_core.tools.registry import (
    TOOL_USAGE_KEY,
    ToolRegistry,
    ToolSpec,
    contains_external_untrusted_tags,
    contains_untrusted_tags,
    extract_ask_flag,
    has_family_match,
    wrap_untrusted_content,
)

_CURRENT_SUBAGENT_DEPTH: contextvars.ContextVar[int] = contextvars.ContextVar(
    "jarvis_subagent_depth", default=0
)
_CURRENT_HAS_UNTRUSTED: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "jarvis_has_untrusted", default=False
)

# Marqueurs qui excluent un tour du mode "rapide" (pas de raisonnement explicite).
_COMPLEXITY_MARKERS = (
    "analyse",
    "architecture",
    "audit",
    "bug",
    "cherche",
    "code",
    "compare",
    "corrige",
    "debug",
    "explique",
    "optimise",
    "plan",
    "pourquoi",
    "refactor",
    "regarde",
    "securite",
    "test",
    "trouve",
    "verifie",
)


_CONTINUATION_COMMANDS = frozenset({"reprends", "continue", "relance", "recommence"})


def is_trivial_turn(text: str) -> bool:
    """Vrai pour une demande courte et simple (heure, meteo, oui/non, politesse).

    Sert a couper le raisonnement explicite sur ces tours : le modele n'a rien a planifier,
    et les tokens de reflexion sont du temps d'attente pur pour Tom.
    """
    cleaned = re.sub(r"^\[Workspace actif\s*:[^\]]*\]\s*", "", text or "").strip()
    words = re.findall(r"[\w'-]+", cleaned)
    if not words or len(words) > 14:
        return False
    lowered = cleaned.lower()
    if any(cmd in lowered for cmd in _CONTINUATION_COMMANDS):
        return False
    if any(marker in lowered for marker in _COMPLEXITY_MARKERS):
        return False
    if has_family_match(lowered):
        return False
    return True


def ensure_concise_response(text: str, max_chars: int = 320, max_sentences: int = 2) -> str:
    """Garantit que quel que soit le modele, la reponse reste concise avec mention [suite] si trop longue."""
    cleaned = (text or "").strip()
    if not cleaned or len(cleaned) <= max_chars:
        return cleaned

    lower = cleaned.lower()
    if "[suite]" in lower or "(suite)" in lower or "... suite" in lower or "suite..." in lower:
        return cleaned

    # Si le texte comporte plus de max_sentences phrases
    sentences = re.split(r"(?<=[.!?])\s+", cleaned)
    if len(sentences) > max_sentences:
        shortened = " ".join(sentences[:max_sentences]).strip()
        if len(shortened) <= max_chars:
            return f"{shortened}\n\n... [suite]"

    # Recherche d'un point de coupure propre sous le seuil max_chars
    cut = cleaned[:max_chars].rfind(".")
    if cut == -1:
        cut = cleaned[:max_chars].rfind("!")
    if cut == -1:
        cut = cleaned[:max_chars].rfind("?")
    if cut == -1:
        cut = cleaned[:max_chars].rfind("\n")
    if cut == -1 or cut < 120:
        cut = cleaned[:max_chars].rfind(" ")

    if cut > 80:
        return f"{cleaned[:cut].strip()}\n\n... [suite]"

    return f"{cleaned[:max_chars].strip()}... [suite]"


class DelegateSubagentArgs(BaseModel):
    task: str = Field(
        min_length=1,
        description="Description claire et autonome de la sous-tâche à exécuter par le sous-agent.",
    )
    role: str = Field(
        default="deep",
        description="Rôle LLM ciblé ('deep' pour réflexion et tâches complexes, 'agent' pour le modèle général, 'memory' pour faits/wiki).",
    )
    context: str | None = Field(
        default=None,
        description="Contexte ou données spécifiques nécessaires à la réalisation de la sous-tâche.",
    )
    wait: bool = Field(
        default=False,
        description=(
            "Toujours exécuté en arrière-plan sur l'agent principal pour garder la conversation "
            "disponible en parallèle ; ce paramètre est ignoré au niveau principal."
        ),
    )


class DelegateSubagentsArgs(BaseModel):
    tasks: list[str] = Field(
        min_length=2,
        max_length=12,
        description=(
            "Sous-tâches indépendantes à exécuter en parallèle. Chaque entrée doit être "
            "autonome (le sous-agent ne voit pas la conversation)."
        ),
    )
    role: str = Field(
        default="deep",
        description="Rôle LLM ciblé pour tous les sous-agents ('deep', 'agent', 'memory').",
    )
    wait: bool = Field(
        default=False,
        description=(
            "Exécuté en arrière-plan par défaut sur l'agent principal pour garder la conversation "
            "disponible ; passer wait=True uniquement si l'appelant exige d'attendre tous les résultats."
        ),
    )


@dataclass
class AgentTurnResult:
    text: str
    tool_calls_made: list[ToolCall] = field(default_factory=list)
    tool_results: list[ToolResult] = field(default_factory=list)
    iterations: int = 0
    had_untrusted_context: bool = False
    usages: list[Usage] = field(default_factory=list)
    completed_normally: bool = True
    error: str | None = None


class SubagentStuckError(RuntimeError):
    """Levee lorsqu'un sous-agent supervise tourne en boucle, enchaine les erreurs ou depasse son delai."""

    def __init__(self, reason: str, detail: str, recent_tools: list[str] | None = None) -> None:
        super().__init__(detail)
        self.reason = reason
        self.detail = detail
        self.recent_tools = recent_tools or []


class AgentLoop:
    """Cycle d'execution d'un tour d'agent avec defense anti-injection et sous-agents."""

    MAX_ITERATIONS = 8
    # Plafond initial d'un tour de chat : au-dela, le modele doit conclure ou demander.
    # L'extension adaptative reste active (jusqu'a ADAPTIVE_MAX_ITERATIONS), donc une
    # tache longue n'est jamais coupee — on evite seulement les tours qui s'eternisent.
    MAX_CHAT_ITERATIONS = 4
    BASE_ITERATIONS = 12
    ADAPTIVE_MAX_ITERATIONS = 64
    ADAPTIVE_STEP_INCREMENT = 8
    AUTONOMOUS_MAX_ITERATIONS = 200
    # Delai maximal d'un appel LLM. 120 s laissait l'utilisateur deux minutes sans signal
    # quand un fournisseur tombait ; les p90 mesures sont de 6 a 16 s, donc 45 s laisse
    # une marge de 3x sur le pire cas observe sans bloquer le tour.
    LLM_STEP_TIMEOUT_S = 45.0
    STREAM_HEARTBEAT_INTERVAL_S = 4.0

    @staticmethod
    def _prune_old_snapshots(messages: list[Message], keep_recent: int = 2) -> list[Message]:
        """Ne garde en entier que les N derniers browser_snapshot pour eviter l'explosion du contexte."""
        seen = 0
        pruned: list[Message] = []
        for msg in reversed(messages):
            if msg.role == Role.TOOL and msg.tool_results:
                new_results: list[ToolResult] = []
                changed = False
                for tr in reversed(msg.tool_results):
                    if tr.name == "browser_snapshot":
                        seen += 1
                        if seen > keep_recent:
                            changed = True
                            new_results.append(
                                tr.model_copy(
                                    update={
                                        "output": {
                                            "ok": True,
                                            "snapshot": "[snapshot précédent omis pour alléger le contexte]",
                                        }
                                    }
                                )
                            )
                            continue
                    new_results.append(tr)
                if changed:
                    new_results.reverse()
                    pruned.append(msg.model_copy(update={"tool_results": new_results}))
                    continue
            pruned.append(msg)
        pruned.reverse()
        return pruned

    def __init__(
        self,
        router: LLMRouter,
        tool_registry: ToolRegistry,
        memory_engine: Any = None,
        max_iterations: int | None = None,
        on_state_change: Callable[[AgentState], Any] | None = None,
        on_sentence_ready: Callable[[str], Any] | None = None,
        on_tool_call: Callable[[ToolCall], Any] | None = None,
        on_tool_result: Callable[[ToolResult], Any] | None = None,
        subagent_depth: int = 0,
        allow_extended_iterations: bool = False,
        adaptive_iterations: bool = True,
        register_delegate_tool: bool = True,
        allowed_tools: set[str] | None = None,
        excluded_tools: set[str] | None = None,
        system_prompt_override: str | None = None,
        fast_chat_model: str | None = None,
        fast_chat_provider: str | None = None,
        model_catalog: Any = None,
        on_ws_event: Callable[[str, dict[str, Any]], Any] | None = None,
        alert_queue: asyncio.Queue[Any] | None = None,
    ):
        self.router = router
        self.tool_registry = tool_registry
        self.memory_engine = memory_engine
        # Catalogue de modeles : sert a appliquer l'ordre de priorite des sous-agents.
        self.model_catalog = model_catalog
        self.on_ws_event = on_ws_event
        self.alert_queue = alert_queue
        self._background_subagent_tasks: dict[str, asyncio.Task[Any]] = {}
        self._background_subagent_results: list[dict[str, Any]] = []
        self.allow_extended_iterations = allow_extended_iterations
        if max_iterations is None:
            # Par defaut : aucun plafond dur, une tache longue n'est jamais coupee
            # (test_agent_loop_uncapped_even_with_errors l'exige). Le plafond de chat
            # reste disponible en opt-in via JARVIS_CHAT_ITERATIONS pour ceux qui veulent
            # couper court aux tours qui s'eternisent.
            raw_cap = os.environ.get("JARVIS_CHAT_ITERATIONS")
            if raw_cap:
                try:
                    self.max_iterations: int | None = max(1, int(raw_cap))
                except ValueError:
                    self.max_iterations = None
            else:
                self.max_iterations = None
            self.adaptive_iterations = adaptive_iterations
        else:
            self.max_iterations = max(1, int(max_iterations))
            self.adaptive_iterations = adaptive_iterations and allow_extended_iterations
        self.on_state_change = on_state_change
        self.on_sentence_ready = on_sentence_ready
        self.on_tool_call = on_tool_call
        self.on_tool_result = on_tool_result
        self.subagent_depth = subagent_depth
        self.allowed_tools = allowed_tools
        self.excluded_tools = excluded_tools
        self.system_prompt_override = system_prompt_override
        # Modele rapide pour les tours simples (question courte, aucun outil) :
        # TTFT mesure 0,77 s contre 1,25 s pour le modele agent par defaut.
        self.fast_chat_model = fast_chat_model or os.environ.get("JARVIS_FAST_CHAT_MODEL") or None
        self.fast_chat_provider = (
            fast_chat_provider or os.environ.get("JARVIS_FAST_CHAT_PROVIDER") or None
        )
        self.history: list[Message] = []
        self._last_tokens_in: int = 0
        self._turn_lock = asyncio.Lock()
        if register_delegate_tool:
            self._register_subagent_tool()

    def clear_history(self) -> int:
        """Vide integralement l'historique conversationnel en RAM et les retours en attente."""
        count = len(self.history)
        self.history.clear()
        self._background_subagent_results.clear()
        self._last_tokens_in = 0
        return count

    def cancel_background_subagents(self) -> list[str]:
        """Annule proprement tous les sous-agents lances en arriere-plan (delegate_subagent)."""
        cancelled: list[str] = []
        for sub_id, task in list(self._background_subagent_tasks.items()):
            if not task.done():
                task.cancel()
                cancelled.append(sub_id)
            self._background_subagent_tasks.pop(sub_id, None)
        return cancelled

    def inspect_context(self, channel: str = "web") -> dict[str, Any]:
        """Calcule la repartition actuelle du contexte envoye au modele principal."""
        from jarvis_core.llm.gemini import DEFAULT_KNOWN_GEMINI_MODELS
        from jarvis_core.memory.engine import DEFAULT_PERSONA_PROMPT, MemoryEngine

        active_model = "inconnu"
        active_thinking = "auto"
        context_window = 128_000
        if self.router is not None:
            try:
                route = self.router.get_role_route("agent")
                active_model = route.model
                active_thinking = self.router._effective_thinking_mode(route)
            except Exception:
                pass
            try:
                caps = self.router.list_capabilities()
                cap = caps.get(active_model) or caps.get(
                    active_model.removeprefix("models/").removeprefix("google/")
                )
                if cap is not None and cap.context_length > 0:
                    context_window = int(cap.context_length)
            except Exception:
                pass
        if context_window == 128_000:
            clean_m = active_model.removeprefix("models/").removeprefix("google/")
            gem_cap = DEFAULT_KNOWN_GEMINI_MODELS.get(clean_m)
            if gem_cap is not None and gem_cap.context_length > 0:
                context_window = int(gem_cap.context_length)
            elif clean_m.startswith("gemini-"):
                context_window = 1_000_000

        last_user = ""
        for msg in reversed(self.history):
            if msg.role == Role.USER and msg.content.strip():
                last_user = msg.content.strip()
                break

        schemas: list[dict[str, Any]] = []
        if self.tool_registry is not None:
            tool_subset_enabled = os.environ.get("JARVIS_TOOL_SUBSET", "1") != "0"
            sticky: set[str] = set()
            for msg in self.history[-6:]:
                sticky.update(tc.name for tc in msg.tool_calls)
            schemas = self.tool_registry.list_schemas(
                has_untrusted_context=False,
                allowed_tools=self.allowed_tools,
                excluded_tools=self.excluded_tools,
                intent=last_user if (tool_subset_enabled and last_user) else None,
                recent_tools=sticky if tool_subset_enabled else None,
            )
        tools_json = json.dumps(schemas, ensure_ascii=False) if schemas else ""
        tools_tokens = MemoryEngine._estimate_tokens(tools_json) if tools_json else 0

        if self.memory_engine is not None:
            bd = self.memory_engine.inspect_context_breakdown(
                query=last_user,
                history=self.history,
                live_state={"channel": channel},
                channel=channel,
            )
        else:
            sys_txt = self.system_prompt_override or DEFAULT_PERSONA_PROMPT
            conv_msgs = [m for m in self.history if m.role != Role.TOOL]
            tool_msgs = [m for m in self.history if m.role == Role.TOOL]
            bd = {
                "system_budget": MemoryEngine.TOKEN_BUDGET,
                "history_budget": MemoryEngine.HISTORY_TOKEN_BUDGET,
                "system_persona": {
                    "tokens": MemoryEngine._estimate_tokens(sys_txt),
                    "chars": len(sys_txt),
                    "items": 1,
                },
                "wiki_profile": {"tokens": 0, "chars": 0, "items": 0},
                "memory_recall": {"tokens": 0, "chars": 0, "items": 0},
                "history_messages": {
                    "tokens": sum(MemoryEngine._message_tokens(m) for m in conv_msgs),
                    "chars": sum(len(m.content or "") for m in conv_msgs),
                    "items": len(conv_msgs),
                },
                "history_tools": {
                    "tokens": sum(MemoryEngine._message_tokens(m) for m in tool_msgs),
                    "chars": 0,
                    "items": sum(len(m.tool_results) for m in tool_msgs),
                },
            }

        sections = [
            {
                "id": "system_persona",
                "label": "Prompt système & règles",
                **bd["system_persona"],
            },
            {
                "id": "wiki_profile",
                "label": "Profil & fiches mémoire",
                **bd["wiki_profile"],
            },
            {
                "id": "memory_recall",
                "label": "Mémoire & état courant",
                **bd["memory_recall"],
            },
            {
                "id": "tools_schema",
                "label": "Schémas d'outils actifs",
                "tokens": tools_tokens,
                "chars": len(tools_json),
                "items": len(schemas),
            },
            {
                "id": "history_messages",
                "label": "Historique conversation",
                **bd["history_messages"],
            },
            {
                "id": "history_tools",
                "label": "Sorties d'outils (historique)",
                **bd["history_tools"],
            },
        ]
        total_tokens = sum(int(sec["tokens"]) for sec in sections)
        return {
            "model": active_model,
            "thinking_mode": active_thinking,
            "context_window": context_window,
            "total_tokens": total_tokens,
            "usage_pct": round((total_tokens / max(1, context_window)) * 100.0, 1),
            "history_count": len(self.history),
            "history_budget": int(bd["history_budget"]),
            "last_prompt_tokens": self._last_tokens_in,
            "sections": sections,
        }

    async def compact_history(self, keep_recent: int = 4) -> dict[str, Any]:
        """Compacte l'historique en RAM pour reduire les tokens et accelerer les prochains tours."""
        from jarvis_core.memory.engine import MemoryEngine

        async with self._turn_lock:
            messages_before = len(self.history)
            tokens_before = sum(MemoryEngine._message_tokens(m) for m in self.history)
            if not self.history:
                return {
                    "ok": True,
                    "messages_before": 0,
                    "messages_after": 0,
                    "tokens_before": 0,
                    "tokens_after": 0,
                    "tokens_saved": 0,
                    "summary": "",
                }

            if len(self.history) <= keep_recent:
                self.history = [
                    MemoryEngine._compact_tool_message(m) if m.role == Role.TOOL else m
                    for m in self.history
                ]
                tokens_after = sum(MemoryEngine._message_tokens(m) for m in self.history)
                return {
                    "ok": True,
                    "messages_before": messages_before,
                    "messages_after": len(self.history),
                    "tokens_before": tokens_before,
                    "tokens_after": tokens_after,
                    "tokens_saved": max(0, tokens_before - tokens_after),
                    "summary": "Sorties d'outils anciennes compactées.",
                }

            split_idx = len(self.history) - keep_recent
            # Eviter de laisser un Role.TOOL orphelin en tete de kept sans son assistant(tool_calls).
            while split_idx > 0 and self.history[split_idx].role == Role.TOOL:
                split_idx -= 1
            if split_idx == 0:
                self.history = [
                    MemoryEngine._compact_tool_message(m) if m.role == Role.TOOL else m
                    for m in self.history
                ]
                tokens_after = sum(MemoryEngine._message_tokens(m) for m in self.history)
                return {
                    "ok": True,
                    "messages_before": messages_before,
                    "messages_after": len(self.history),
                    "tokens_before": tokens_before,
                    "tokens_after": tokens_after,
                    "tokens_saved": max(0, tokens_before - tokens_after),
                    "summary": "Sorties d'outils anciennes compactées.",
                }

            dropped = self.history[:split_idx]
            kept = [
                MemoryEngine._compact_tool_message(m) if m.role == Role.TOOL else m
                for m in self.history[split_idx:]
            ]
            summary = MemoryEngine._recap_dropped(dropped)

            if self.router is not None:
                lines: list[str] = []
                for m in dropped:
                    txt = (m.content or "").strip()
                    if txt:
                        lines.append(f"{m.role.value}: {' '.join(txt.split())[:400]}")
                    if m.tool_calls:
                        lines.append("tool_calls: " + ", ".join(tc.name for tc in m.tool_calls[:8]))
                transcript = "\n".join(lines)[-12000:]
                if transcript:
                    prompt_msgs = [
                        Message(
                            role=Role.SYSTEM,
                            content=(
                                "Résume cet historique de conversation en 3 à 6 puces concises en français "
                                "(décisions, fichiers/chemins clés, résultats obtenus, tâches en cours). "
                                "Sois factuel et bref."
                            ),
                        ),
                        Message(role=Role.USER, content=transcript),
                    ]
                    for role_cand in ("memory", "agent"):
                        try:
                            delta = await self.router.complete(
                                role=role_cand,
                                messages=prompt_msgs,
                                temperature=0.1,
                                timeout_s=12.0,
                                thinking_mode="off",
                            )
                            candidate = (delta.text or "").strip()
                            if candidate:
                                summary = candidate
                                break
                        except Exception:
                            continue

            if summary:
                self.history = [
                    Message(
                        role=Role.SYSTEM,
                        content=f"Résumé compacté de la conversation précédente :\n{summary}",
                    ),
                    *kept,
                ]
            else:
                self.history = kept

            tokens_after = sum(MemoryEngine._message_tokens(m) for m in self.history)
            return {
                "ok": True,
                "messages_before": messages_before,
                "messages_after": len(self.history),
                "tokens_before": tokens_before,
                "tokens_after": tokens_after,
                "tokens_saved": max(0, tokens_before - tokens_after),
                "summary": summary,
            }

    def _register_subagent_tool(self) -> None:
        """Enregistre l'outil delegate_subagent permettant au modele d'orchestrer des sous-agents."""
        if self.tool_registry is None:
            return
        if "delegate_subagent" in self.tool_registry._tools:
            return

        async def _execute_subagent(task: str, role: str, context: str | None) -> dict[str, Any]:
            if self.tool_registry.autonomy_policy.emergency_stop:
                return {
                    "ok": False,
                    "error": "Arret d'urgence actif : delegation suspendue par l'utilisateur.",
                }
            current_depth = max(self.subagent_depth, _CURRENT_SUBAGENT_DEPTH.get())
            if current_depth >= 2:
                return {
                    "ok": False,
                    "error": "Profondeur maximale de sous-agents atteinte (2 niveaux maximum).",
                }
            inherited_untrusted = _CURRENT_HAS_UNTRUSTED.get()
            sub_task = task
            if context:
                sub_task = f"Contexte:\n{context}\n\nSous-tâche:\n{task}"

            turn_res = await self.delegate(
                task=sub_task,
                role_name=role,
                max_iterations=None,
                depth=current_depth + 1,
                is_untrusted_input=inherited_untrusted,
            )
            result_text = (
                wrap_untrusted_content("subagent", turn_res.text)
                if (turn_res.had_untrusted_context or inherited_untrusted)
                else turn_res.text
            )
            out: dict[str, Any] = {
                "ok": True,
                "result": result_text,
                "tool_calls_made": [tc.name for tc in turn_res.tool_calls_made],
                "had_untrusted_context": turn_res.had_untrusted_context or inherited_untrusted,
            }
            if turn_res.usages:
                out[TOOL_USAGE_KEY] = Usage(
                    model=turn_res.usages[-1].model,
                    provider=turn_res.usages[-1].provider,
                    tokens_in=sum(int(u.tokens_in) for u in turn_res.usages),
                    tokens_out=sum(int(u.tokens_out) for u in turn_res.usages),
                    cached_tokens=sum(int(u.cached_tokens) for u in turn_res.usages),
                    cost_usd=sum(float(u.cost_usd) for u in turn_res.usages),
                ).model_dump()
            return out

        async def _emit_subagent_ws(payload: dict[str, Any]) -> None:
            if self.on_ws_event is None:
                return
            try:
                res = self.on_ws_event("goal.subagent", payload)
                if inspect.isawaitable(res):
                    await res
            except Exception:
                pass

        async def _notify_subagent_finished(
            sub_id: str,
            task_text: str,
            res: dict[str, Any],
        ) -> None:
            if self.alert_queue is None:
                return
            try:
                from jarvis_shared.models import AttentionDecision, NotificationRecord, UrgencyLevel

                ok = bool(res.get("ok"))
                urgency = UrgencyLevel.NORMAL if ok else UrgencyLevel.URGENT
                body = str(res.get("result") or res.get("error") or "(aucun détail)").strip()
                if len(body) > 900:
                    body = f"{body[:900].rstrip()}…"
                prefix = "Sous-agent général terminé" if ok else "Échec sous-agent général"
                msg = f"{prefix} ({sub_id})\nTâche : {task_text[:140]}\n\n{body}"
                notif = NotificationRecord(
                    channel="web",
                    urgency=urgency,
                    message=msg,
                    reason=f"general_subagent:{'completed' if ok else 'failed'}",
                )
                dec = AttentionDecision(
                    urgency=urgency,
                    channels=["web"],
                    message=msg,
                    reason=f"general_subagent:{'completed' if ok else 'failed'}",
                    dedup_key=f"subagent:{sub_id}",
                )
                if self.alert_queue.full():
                    try:
                        self.alert_queue.get_nowait()
                    except asyncio.QueueEmpty:
                        pass
                self.alert_queue.put_nowait((notif, dec))
            except Exception:
                pass

        async def _emit_general_subagent_status(
            sub_id: str,
            title: str,
            status: str,
            *,
            model: str = "",
            cost_usd: float = 0.0,
            error: str | None = None,
        ) -> None:
            await _emit_subagent_ws(
                {
                    "goal_id": "orchestrator:general_subagent",
                    "subtask_id": sub_id,
                    "run_id": sub_id,
                    "title": title[:100],
                    "model": model,
                    "role_profile": "general_subagent",
                    "status": status,
                    "iterations": 0,
                    "max_iterations": 0,
                    "cost_usd": cost_usd,
                    "last_tool": "",
                    "error": error,
                }
            )

        async def _spawn_background_subagent(
            task_item: str,
            role: str,
            context: str | None,
        ) -> str:
            sub_id = f"sub_{uuid.uuid4().hex[:10]}"
            await _emit_general_subagent_status(sub_id, task_item, "running")

            async def _run_background() -> None:
                try:
                    res = await _execute_subagent(task_item, role, context)
                except Exception as exc:
                    res = {"ok": False, "error": str(exc)}
                finally:
                    self._background_subagent_tasks.pop(sub_id, None)

                ok = bool(res.get("ok"))
                usage_raw = res.get(TOOL_USAGE_KEY)
                cost = float(usage_raw.get("cost_usd", 0.0)) if isinstance(usage_raw, dict) else 0.0
                model_used = str(usage_raw.get("model", "")) if isinstance(usage_raw, dict) else ""
                self._background_subagent_results.append(
                    {
                        "subagent_id": sub_id,
                        "task": task_item[:200],
                        "ok": ok,
                        "result": str(res.get("result") or "")[:1200],
                        "error": res.get("error"),
                    }
                )
                await _emit_general_subagent_status(
                    sub_id,
                    task_item,
                    "completed" if ok else "failed",
                    model=model_used,
                    cost_usd=cost,
                    error=res.get("error"),
                )
                await _notify_subagent_finished(sub_id, task_item, res)

            bg_task = asyncio.create_task(_run_background(), name=f"delegate_subagent:{sub_id}")
            self._background_subagent_tasks[sub_id] = bg_task
            return sub_id

        async def _handle_delegate_subagent(
            task: str,
            role: str = "deep",
            context: str | None = None,
            wait: bool = False,
            **kwargs: Any,
        ) -> dict[str, Any]:
            _ = kwargs
            current_depth = max(self.subagent_depth, _CURRENT_SUBAGENT_DEPTH.get())
            if wait and current_depth > 0:
                return await _execute_subagent(task, role, context)

            if self.tool_registry.autonomy_policy.emergency_stop:
                return {
                    "ok": False,
                    "error": "Arret d'urgence actif : delegation suspendue par l'utilisateur.",
                }
            if current_depth >= 2:
                return {
                    "ok": False,
                    "error": "Profondeur maximale de sous-agents atteinte (2 niveaux maximum).",
                }

            sub_id = await _spawn_background_subagent(task, role, context)
            return {
                "ok": True,
                "status": "started",
                "background": True,
                "subagent_id": sub_id,
                "role": role,
                "task": task[:200],
                "message": (
                    "Sous-agent général lancé en arrière-plan sans bloquer l'agent principal. "
                    "Tu peux répondre immédiatement à l'utilisateur ; le résultat lui sera notifié automatiquement dès la fin."
                ),
            }

        async def _handle_delegate_subagents(
            tasks: list[str],
            role: str = "deep",
            wait: bool = False,
            **kwargs: Any,
        ) -> dict[str, Any]:
            """Sous-taches independantes lancees en parallele (non-bloquantes par defaut)."""
            _ = kwargs
            if len(tasks) < 2:
                return {"ok": False, "error": "Fournir au moins deux sous-taches independantes."}

            if self.tool_registry.autonomy_policy.emergency_stop:
                return {
                    "ok": False,
                    "error": "Arret d'urgence actif : delegation suspendue par l'utilisateur.",
                }
            current_depth = max(self.subagent_depth, _CURRENT_SUBAGENT_DEPTH.get())
            if current_depth >= 2:
                return {
                    "ok": False,
                    "error": "Profondeur maximale de sous-agents atteinte (2 niveaux maximum).",
                }

            batch = tasks[:12]
            if not wait and current_depth == 0:
                sub_ids = [await _spawn_background_subagent(t, role, None) for t in batch]
                return {
                    "ok": True,
                    "status": "started",
                    "background": True,
                    "count": len(sub_ids),
                    "subagent_ids": sub_ids,
                    "role": role,
                    "message": (
                        "Sous-agents généraux lancés en arrière-plan sans bloquer l'agent principal. "
                        "Tu peux répondre immédiatement à l'utilisateur ; les résultats lui seront notifiés automatiquement dès la fin."
                    ),
                }

            async def _run_tracked(task_item: str) -> dict[str, Any]:
                sub_id = f"sub_{uuid.uuid4().hex[:10]}"
                await _emit_general_subagent_status(sub_id, task_item, "running")
                try:
                    res = await _execute_subagent(task_item, role, None)
                except Exception as exc:
                    await _emit_general_subagent_status(sub_id, task_item, "failed", error=str(exc))
                    raise
                ok = bool(res.get("ok"))
                usage_raw = res.get(TOOL_USAGE_KEY)
                cost = float(usage_raw.get("cost_usd", 0.0)) if isinstance(usage_raw, dict) else 0.0
                model_used = str(usage_raw.get("model", "")) if isinstance(usage_raw, dict) else ""
                await _emit_general_subagent_status(
                    sub_id,
                    task_item,
                    "completed" if ok else "failed",
                    model=model_used,
                    cost_usd=cost,
                    error=res.get("error"),
                )
                return res

            results = await asyncio.gather(
                *[_run_tracked(task) for task in batch],
                return_exceptions=True,
            )
            payload: list[dict[str, Any]] = []
            for task, result in zip(batch, results, strict=False):
                if isinstance(result, BaseException):
                    payload.append({"task": task, "ok": False, "error": str(result)})
                else:
                    payload.append({"task": task, **result})
            return {"ok": True, "count": len(payload), "results": payload}

        self.tool_registry.register(
            ToolSpec(
                name="delegate_subagent",
                description=(
                    "Délègue une action ponctuelle (commande shell, lancement d'app/GUI/serveur, vérification de port ou modification ciblée) "
                    "ou une sous-tâche spécialisée au sous-agent général indépendant en arrière-plan, sans jamais bloquer l'agent conversationnel principal."
                ),
                handler=_handle_delegate_subagent,
                args_model=DelegateSubagentArgs,
                risk=RiskLevel.READ_ONLY,
            )
        )
        if "delegate_subagents" not in self.tool_registry._tools:
            self.tool_registry.register(
                ToolSpec(
                    name="delegate_subagents",
                    description=(
                        "Lance 2 à 12 sous-tâches indépendantes en parallèle en arrière-plan sans bloquer l'agent principal. "
                        "À utiliser dès que plusieurs recherches, éditions ou vérifications ne dépendent pas l'une de l'autre."
                    ),
                    handler=_handle_delegate_subagents,
                    args_model=DelegateSubagentsArgs,
                    risk=RiskLevel.READ_ONLY,
                )
            )

    @staticmethod
    async def _maybe_call(cb: Callable[..., Any] | None, arg: Any) -> None:
        if cb is None:
            return
        res = cb(arg)
        if inspect.isawaitable(res):
            await res

    def _set_state(self, state: AgentState) -> None:
        if self.on_state_change:
            self.on_state_change(state)

    @staticmethod
    def _scan_untrusted(messages: list[Message]) -> bool:
        for msg in messages:
            if msg.role == Role.SYSTEM:
                continue
            if msg.contains_untrusted or contains_untrusted_tags(msg.content):
                return True
            for tr in msg.tool_results:
                if tr.is_untrusted or contains_untrusted_tags(str(tr.output)):
                    return True
        return False

    async def run_turn(
        self,
        user_input: str,
        channel: str = "web",
        role_name: str = "agent",
        images: list[ImageAttachment] | None = None,
        is_untrusted_input: bool = False,
        live_state: dict[str, Any] | None = None,
        on_delta: Callable[[str], Any] | None = None,
        on_tool_call: Callable[[ToolCall], Any] | None = None,
        on_tool_result: Callable[[ToolResult], Any] | None = None,
        *,
        autonomous_run: bool = False,
        task_id: str | None = None,
        max_iterations_override: int | None = None,
        max_cost_usd: float | None = None,
        max_tokens_budget: int | None = None,
        cancel_event: asyncio.Event | None = None,
        on_iteration: Callable[[int, str], Any] | None = None,
        preserve_full_output: bool = False,
        repeat_confirm_threshold: int = 30,
        model_override: str | None = None,
        provider_override: str | None = None,
        fallback_models_override: list[str] | None = None,
        step_timeout_s: float | None = None,
        guidance_queue: asyncio.Queue[str] | None = None,
        supervised_subagent: bool = False,
        max_consecutive_errors: int = 3,
        on_heartbeat: Callable[[dict[str, Any]], Any] | None = None,
        skip_memory_write: bool = False,
        ask_terminal_approval: bool | None = None,
        on_sentence_ready: Callable[[str], Any] | None = None,
    ) -> AgentTurnResult:
        if ask_terminal_approval is None:
            effective_ask, user_input = extract_ask_flag(user_input)
        else:
            effective_ask = ask_terminal_approval
        if self.subagent_depth == 0 and self._background_subagent_results:
            finished = self._background_subagent_results[:]
            self._background_subagent_results.clear()
            notes = []
            for item in finished[-5:]:
                status_lbl = "succès" if item.get("ok") else "échec"
                detail = item.get("result") or item.get("error") or ""
                notes.append(
                    f"- [{item.get('subagent_id')}] ({status_lbl}) Tâche: {item.get('task')} -> {detail[:500]}"
                )
            user_input = (
                f"{user_input}\n\n"
                "[Sous-agents généraux terminés en arrière-plan depuis le dernier tour :\n"
                + "\n".join(notes)
                + "]"
            )
        async with self._turn_lock:
            return await self._run_turn_locked(
                user_input=user_input,
                channel=channel,
                role_name=role_name,
                images=images,
                is_untrusted_input=is_untrusted_input,
                live_state=live_state,
                on_delta=on_delta,
                on_tool_call=on_tool_call,
                on_tool_result=on_tool_result,
                autonomous_run=autonomous_run,
                task_id=task_id,
                max_iterations_override=max_iterations_override,
                max_cost_usd=max_cost_usd,
                max_tokens_budget=max_tokens_budget,
                cancel_event=cancel_event,
                on_iteration=on_iteration,
                preserve_full_output=preserve_full_output,
                repeat_confirm_threshold=repeat_confirm_threshold,
                model_override=model_override,
                provider_override=provider_override,
                fallback_models_override=fallback_models_override,
                step_timeout_s=step_timeout_s,
                guidance_queue=guidance_queue,
                supervised_subagent=supervised_subagent,
                max_consecutive_errors=max_consecutive_errors,
                on_heartbeat=on_heartbeat,
                skip_memory_write=skip_memory_write,
                ask_terminal_approval=effective_ask,
                on_sentence_ready=on_sentence_ready,
            )

    @staticmethod
    async def _cancel_in_flight(tasks: dict[str, asyncio.Task[ToolResult]]) -> None:
        pending = [t for t in tasks.values() if not t.done()]
        for t in pending:
            t.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        tasks.clear()

    async def _run_turn_locked(
        self,
        user_input: str,
        channel: str = "web",
        role_name: str = "agent",
        images: list[ImageAttachment] | None = None,
        is_untrusted_input: bool = False,
        live_state: dict[str, Any] | None = None,
        on_delta: Callable[[str], Any] | None = None,
        on_tool_call: Callable[[ToolCall], Any] | None = None,
        on_tool_result: Callable[[ToolResult], Any] | None = None,
        *,
        autonomous_run: bool = False,
        task_id: str | None = None,
        max_iterations_override: int | None = None,
        max_cost_usd: float | None = None,
        max_tokens_budget: int | None = None,
        cancel_event: asyncio.Event | None = None,
        on_iteration: Callable[[int, str], Any] | None = None,
        preserve_full_output: bool = False,
        repeat_confirm_threshold: int = 30,
        model_override: str | None = None,
        provider_override: str | None = None,
        fallback_models_override: list[str] | None = None,
        step_timeout_s: float | None = None,
        guidance_queue: asyncio.Queue[str] | None = None,
        supervised_subagent: bool = False,
        max_consecutive_errors: int = 3,
        on_heartbeat: Callable[[dict[str, Any]], Any] | None = None,
        skip_memory_write: bool = False,
        ask_terminal_approval: bool = False,
        on_sentence_ready: Callable[[str], Any] | None = None,
    ) -> AgentTurnResult:
        self._active_ask_terminal_approval = ask_terminal_approval
        sentence_cb = on_sentence_ready or self.on_sentence_ready
        self._set_state(AgentState.THINKING)

        user_msg = Message(
            role=Role.USER,
            content=user_input,
            images=images or [],
            contains_untrusted=is_untrusted_input or contains_untrusted_tags(user_input),
        )
        self.history.append(user_msg)

        effective_channel = str(channel or (live_state or {}).get("channel") or "").strip().lower()
        is_telegram = effective_channel.startswith("telegram")
        # Le modele doit savoir ou il travaille : sans ca, il invente des chemins
        # relatifs et se retrouve a la racine du disque.
        try:
            from jarvis_core.tools.standard import default_workdir

            _cwd = str(default_workdir())
        except Exception:  # noqa: BLE001 - jamais bloquant pour un tour
            _cwd = ""
        effective_live_state = {
            "channel": channel,
            "dossier_de_travail": _cwd,
            **(live_state or {}),
        }

        require_trusted_provider = False
        # Assemblage du contexte sous budget de tokens (~6 000 tokens hors historique)
        if self.system_prompt_override is not None:
            sys_prompt = (
                strip_telegram_suite_prompt_instructions(self.system_prompt_override)
                if is_telegram
                else self.system_prompt_override
            )
            context_messages = [
                Message(role=Role.SYSTEM, content=sys_prompt),
                *self.history,
            ]
        elif self.memory_engine is not None:
            provider_trusted = self.router.is_role_provider_trusted_for_highly_private(role_name)
            if provider_trusted and self.memory_engine.query_touches_highly_private_topic(
                user_input
            ):
                require_trusted_provider = True
            context_messages = await asyncio.to_thread(
                self.memory_engine.assemble_context,
                query=user_input,
                history=self.history,
                live_state=effective_live_state,
                provider_trusted=provider_trusted,
                channel=channel,
            )
        else:
            from jarvis_core.memory.engine import DEFAULT_PERSONA_PROMPT

            sys_prompt = (
                strip_telegram_suite_prompt_instructions(DEFAULT_PERSONA_PROMPT)
                if is_telegram
                else DEFAULT_PERSONA_PROMPT
            )
            context_messages = [
                Message(role=Role.SYSTEM, content=sys_prompt),
                *self.history,
            ]

        # Consigne de batching : chaque iteration est un aller-retour complet avec le modele.
        if context_messages and context_messages[0].role == Role.SYSTEM:
            _batching_hint = (
                "\n\n### Efficacite des appels d'outils\n"
                "Regroupe les appels independants dans un meme message (plusieurs tool_calls "
                "en une seule reponse) plutot qu'un aller-retour par outil. Chaque iteration "
                "coute un tour de modele complet."
            )
            context_messages[0] = context_messages[0].model_copy(
                update={"content": context_messages[0].content + _batching_hint}
            )

        has_untrusted = user_msg.contains_untrusted
        has_external_untrusted = contains_external_untrusted_tags(user_msg.content) or (
            is_untrusted_input and contains_external_untrusted_tags(user_input)
        )
        depth_token = _CURRENT_SUBAGENT_DEPTH.set(
            max(self.subagent_depth, _CURRENT_SUBAGENT_DEPTH.get())
        )
        untrusted_token = _CURRENT_HAS_UNTRUSTED.set(has_untrusted)
        all_tool_calls: list[ToolCall] = []
        all_tool_results: list[ToolResult] = []
        usages: list[Usage] = []
        final_text = ""
        turn_error: str | None = None
        completed_normally = False
        iteration = 0
        last_step_sig: tuple[tuple[str, str], ...] | None = None
        consecutive_repeats = 0
        consecutive_errors = 0
        recent_sigs: list[tuple[tuple[str, str], ...]] = []
        effective_max_iters: int | None = (
            max(1, int(max_iterations_override))
            if max_iterations_override is not None
            else self.max_iterations
        )
        effective_step_timeout = (
            step_timeout_s if step_timeout_s is not None else self.LLM_STEP_TIMEOUT_S
        )
        effective_repeat_threshold = (
            min(repeat_confirm_threshold, 4) if supervised_subagent else repeat_confirm_threshold
        )
        total_tokens = 0
        total_cost = 0.0

        try:
            while effective_max_iters is None or iteration < effective_max_iters:
                if (
                    cancel_event and cancel_event.is_set()
                ) or self.tool_registry.autonomy_policy.is_stopped():
                    final_text = final_text or "Tâche interrompue par arrêt d'urgence."
                    break

                if guidance_queue is not None:
                    while not guidance_queue.empty():
                        try:
                            hint = guidance_queue.get_nowait()
                        except asyncio.QueueEmpty:
                            break
                        if hint.strip():
                            hint_msg = Message(
                                role=Role.USER,
                                content=f"[CONSIGNE DU SUPERVISEUR — APPLIQUE IMMEDIATEMENT]\n{hint.strip()}",
                            )
                            self.history.append(hint_msg)
                            context_messages.append(hint_msg)

                iteration += 1
                if on_iteration is not None:
                    iter_label = (
                        f"Itération {iteration}/{effective_max_iters}"
                        if effective_max_iters is not None
                        else f"Itération {iteration}"
                    )
                    res_cb = on_iteration(iteration, iter_label)
                    if inspect.isawaitable(res_cb):
                        await res_cb

                if on_heartbeat is not None:
                    await self._maybe_call(
                        on_heartbeat,
                        {
                            "phase": "llm_start",
                            "iteration": iteration,
                            "total_tokens": total_tokens,
                            "total_cost": total_cost,
                            "consecutive_errors": consecutive_errors,
                        },
                    )

                # Sous-ensemble d'outils par tour : les 61 schemas pesent ~10 000 tokens.
                # JARVIS_TOOL_SUBSET=0 revient au comportement historique (tous les outils).
                tool_subset_enabled = os.environ.get("JARVIS_TOOL_SUBSET", "1") != "0"
                # Outils deja utilises (ce tour ou le tour precedent) : ils restent dans le
                # schema pour qu'un « continue » apres une modification de fichier ne perde
                # pas write_file/run_command.
                sticky_tools: set[str] = {tc.name for tc in all_tool_calls}
                for msg in context_messages[-6:]:
                    sticky_tools.update(tc.name for tc in msg.tool_calls)
                tools_schema = self.tool_registry.list_schemas(
                    has_untrusted_context=has_untrusted,
                    allowed_tools=self.allowed_tools,
                    excluded_tools=self.excluded_tools,
                    intent=user_input if tool_subset_enabled else None,
                    recent_tools=sticky_tools if tool_subset_enabled else None,
                )

                if (
                    role_name == "hocs"
                    and effective_max_iters is not None
                    and effective_max_iters >= 2
                    and iteration == effective_max_iters
                ):
                    final_hocs_msg = Message(
                        role=Role.USER,
                        content=(
                            "[SYSTÈME] Dernière itération HOCS : n'appelle plus d'outils "
                            "et rends immédiatement ton verdict JSON final (PASS ou FAIL)."
                        ),
                    )
                    self.history.append(final_hocs_msg)
                    context_messages.append(final_hocs_msg)
                    tools_schema = []

                text_chunks: list[str] = []
                turn_tool_calls: list[ToolCall] = []
                in_flight_tool_tasks: dict[str, asyncio.Task[ToolResult]] = {}
                tc_cb = on_tool_call or self.on_tool_call
                allow_early_dispatch = not (autonomous_run or supervised_subagent)

                pruned_messages = self._prune_old_snapshots(context_messages, keep_recent=2)
                from jarvis_core.memory.engine import MemoryEngine

                last_tool_idx = max(
                    (i for i, m in enumerate(pruned_messages) if m.role == Role.TOOL),
                    default=-1,
                )
                if last_tool_idx > 0:
                    pruned_messages = [
                        MemoryEngine._compact_tool_message(m)
                        if (m.role == Role.TOOL and i != last_tool_idx)
                        else m
                        for i, m in enumerate(pruned_messages)
                    ]
                stream_kwargs: dict[str, Any] = {
                    "role": role_name,
                    "messages": pruned_messages,
                    "tools": tools_schema if tools_schema else None,
                }
                try:
                    sig = inspect.signature(self.router.stream)
                    accepts_varkw = any(
                        p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
                    )
                    trivial_turn = iteration == 1 and is_trivial_turn(user_input)
                    active_route_provider: str | None = None
                    get_route = getattr(self.router, "get_role_route", None)
                    if callable(get_route):
                        try:
                            active_route_provider = getattr(get_route(role_name), "provider", None)
                        except Exception:
                            active_route_provider = None
                    fast_provider_compatible = (
                        not self.fast_chat_provider
                        or active_route_provider is None
                        or active_route_provider == self.fast_chat_provider
                    )
                    if (
                        trivial_turn
                        and self.fast_chat_model
                        and fast_provider_compatible
                        and not model_override
                        and not provider_override
                        and not autonomous_run
                        and not supervised_subagent
                    ):
                        # Tour simple : on prend le modele le plus rapide disponible.
                        stream_kwargs["model_override"] = self.fast_chat_model
                        if self.fast_chat_provider:
                            stream_kwargs["provider_override"] = self.fast_chat_provider
                    if accepts_varkw or "model_override" in sig.parameters:
                        stream_kwargs["model_override"] = stream_kwargs.get(
                            "model_override", model_override
                        )
                    if accepts_varkw or "provider_override" in sig.parameters:
                        stream_kwargs["provider_override"] = stream_kwargs.get(
                            "provider_override", provider_override
                        )
                    if accepts_varkw or "fallback_models_override" in sig.parameters:
                        stream_kwargs["fallback_models_override"] = fallback_models_override
                    if accepts_varkw or "timeout_s" in sig.parameters:
                        stream_kwargs["timeout_s"] = effective_step_timeout
                    if accepts_varkw or "require_trusted" in sig.parameters:
                        stream_kwargs["require_trusted"] = require_trusted_provider
                    if accepts_varkw or "thinking_mode" in sig.parameters:
                        # Tour simple : pas de raisonnement explicite. None = mode du role.
                        stream_kwargs["thinking_mode"] = "off" if trivial_turn else None
                except (TypeError, ValueError):
                    pass
                budget_stopped = False
                step_failed_msg: str | None = None
                max_attempts = 1 if supervised_subagent else 3
                for attempt_idx in range(max_attempts):
                    text_chunks.clear()
                    turn_tool_calls.clear()
                    await self._cancel_in_flight(in_flight_tool_tasks)
                    try:
                        last_stream_hb_mono = time.monotonic()
                        async with asyncio.timeout(effective_step_timeout):
                            async for delta in self.router.stream(**stream_kwargs):
                                if on_heartbeat is not None:
                                    now_hb = time.monotonic()
                                    if (
                                        now_hb - last_stream_hb_mono
                                        >= self.STREAM_HEARTBEAT_INTERVAL_S
                                    ):
                                        last_stream_hb_mono = now_hb
                                        await self._maybe_call(
                                            on_heartbeat,
                                            {
                                                "phase": "llm_stream",
                                                "iteration": iteration,
                                                "total_tokens": total_tokens,
                                                "total_cost": total_cost,
                                                "consecutive_errors": consecutive_errors,
                                            },
                                        )
                                if delta.text:
                                    self._set_state(AgentState.SPEAKING)
                                    text_chunks.append(delta.text)
                                    await self._maybe_call(on_delta, delta.text)
                                    if sentence_cb is not None:
                                        await self._maybe_call(sentence_cb, delta.text)
                                if delta.tool_calls:
                                    turn_tool_calls.extend(delta.tool_calls)
                                    if allow_early_dispatch:
                                        _CURRENT_HAS_UNTRUSTED.set(has_untrusted)
                                        for tc in delta.tool_calls:
                                            if tc.id not in in_flight_tool_tasks:
                                                await self._maybe_call(tc_cb, tc)
                                                in_flight_tool_tasks[tc.id] = asyncio.create_task(
                                                    self.tool_registry.execute(
                                                        tc,
                                                        has_untrusted_context=has_untrusted,
                                                        autonomous_run=autonomous_run,
                                                        task_id=task_id,
                                                        allowed_tools=self.allowed_tools,
                                                        excluded_tools=self.excluded_tools,
                                                        ask_terminal_approval=ask_terminal_approval,
                                                        has_external_untrusted=has_external_untrusted,
                                                    )
                                                )
                                if delta.usage:
                                    usages.append(delta.usage)
                                    if int(delta.usage.tokens_in) > 0:
                                        self._last_tokens_in = int(delta.usage.tokens_in)
                                    total_tokens += int(delta.usage.tokens_in) + int(
                                        delta.usage.tokens_out
                                    )
                                    total_cost += float(delta.usage.cost_usd)
                        step_failed_msg = None
                        break
                    except BudgetExceededError as exc:
                        await self._cancel_in_flight(in_flight_tool_tasks)
                        if supervised_subagent:
                            raise
                        budget_stopped = True
                        turn_error = str(exc)
                        if not final_text:
                            final_text = (
                                f"Plafond journalier atteint ({exc.limit_usd:.2f} $ par fournisseur IA). "
                                f"La tâche s'est arrêtée proprement après {iteration} étape(s)."
                            )
                        break
                    except (TimeoutError, asyncio.TimeoutError) as exc:
                        await self._cancel_in_flight(in_flight_tool_tasks)
                        if supervised_subagent:
                            raise SubagentStuckError(
                                "step_timeout",
                                f"Dépassement de délai LLM ({effective_step_timeout:.0f}s) à l'itération {iteration}.",
                                recent_tools=[tc.name for tc in all_tool_calls[-5:]],
                            ) from exc
                        if attempt_idx + 1 < max_attempts:
                            await asyncio.sleep(0.4 * (attempt_idx + 1))
                            continue
                        turn_error = "timeout"
                        step_failed_msg = (
                            final_text
                            or "Le modèle n'a pas répondu dans les délais ; demande-moi de reprendre pour continuer."
                        )
                    except ProviderError as exc:
                        await self._cancel_in_flight(in_flight_tool_tasks)
                        if supervised_subagent:
                            raise
                        if attempt_idx + 1 < max_attempts:
                            await asyncio.sleep(0.4 * (attempt_idx + 1))
                            continue
                        turn_error = str(exc)
                        step_failed_msg = (
                            final_text
                            or f"Fournisseur IA momentanément indisponible ({exc}). Demande-moi de reprendre."
                        )

                if budget_stopped:
                    await self._cancel_in_flight(in_flight_tool_tasks)
                    break
                if step_failed_msg is not None:
                    await self._cancel_in_flight(in_flight_tool_tasks)
                    final_text = step_failed_msg
                    break

                step_text = "".join(text_chunks).strip()
                if step_text:
                    final_text = step_text

                if not turn_tool_calls:
                    await self._cancel_in_flight(in_flight_tool_tasks)
                    if is_telegram:
                        final_text = strip_telegram_continuation_markers(final_text)
                    elif not preserve_full_output:
                        final_text = ensure_concise_response(final_text)
                    assistant_msg = Message(role=Role.ASSISTANT, content=final_text)
                    self.history.append(assistant_msg)
                    completed_normally = True
                    break

                if max_tokens_budget is not None and total_tokens >= max_tokens_budget:
                    await self._cancel_in_flight(in_flight_tool_tasks)
                    final_text = (
                        f"{final_text}\n\n[Budget de tokens atteint : {total_tokens}/{max_tokens_budget}]"
                    ).strip()
                    break
                if max_cost_usd is not None and total_cost >= max_cost_usd:
                    await self._cancel_in_flight(in_flight_tool_tasks)
                    final_text = (
                        f"{final_text}\n\n[Budget coût atteint : ${total_cost:.4f}/${max_cost_usd:.2f}]"
                    ).strip()
                    break

                # Detecter une repetition exacte d'etape ou un cycle court (longueur 1..4)
                step_sig = tuple(
                    (
                        tc.name,
                        json.dumps(tc.arguments, sort_keys=True, ensure_ascii=False, default=str),
                    )
                    for tc in turn_tool_calls
                )
                recent_sigs.append(step_sig)
                if len(recent_sigs) > 60:
                    recent_sigs.pop(0)
                if step_sig == last_step_sig:
                    consecutive_repeats += 1
                else:
                    last_step_sig = step_sig
                    consecutive_repeats = 1

                cycle_detected = False
                if effective_repeat_threshold > 0:
                    if consecutive_repeats >= effective_repeat_threshold:
                        cycle_detected = True
                    elif autonomous_run or supervised_subagent:
                        needed_cycles = 3 if supervised_subagent else 8
                        for k in (2, 3, 4):
                            if len(recent_sigs) >= k * needed_cycles:
                                pat = recent_sigs[-k:]
                                if all(
                                    recent_sigs[-k * (c + 1) : len(recent_sigs) - k * c] == pat
                                    for c in range(needed_cycles)
                                ):
                                    cycle_detected = True
                                    break

                if cycle_detected:
                    await self._cancel_in_flight(in_flight_tool_tasks)
                    if supervised_subagent:
                        raise SubagentStuckError(
                            "loop_detected",
                            (
                                f"Boucle d'actions répétées détectée sur {[tc.name for tc in turn_tool_calls]} "
                                f"({consecutive_repeats} répétitions)."
                            ),
                            recent_tools=[tc.name for tc in all_tool_calls[-6:]],
                        )
                    final_text = (
                        final_text
                        or "J'ai atteint une répétition d'actions identiques et je me suis arrêté proprement pour éviter de boucler."
                    )
                    completed_normally = True
                    break

                # Le modele a demande un ou plusieurs appels d'outils : execution en parallele
                assistant_tc_msg = Message(
                    role=Role.ASSISTANT,
                    content=step_text,
                    tool_calls=turn_tool_calls,
                )
                self.history.append(assistant_tc_msg)
                context_messages.append(assistant_tc_msg)
                all_tool_calls.extend(turn_tool_calls)

                _CURRENT_HAS_UNTRUSTED.set(has_untrusted)
                for tc in turn_tool_calls:
                    if tc.id not in in_flight_tool_tasks:
                        await self._maybe_call(tc_cb, tc)

                async def _await_or_exec(tc: ToolCall) -> ToolResult:
                    existing = in_flight_tool_tasks.get(tc.id)
                    if existing is not None:
                        return await existing
                    return await self.tool_registry.execute(
                        tc,
                        has_untrusted_context=has_untrusted,
                        autonomous_run=autonomous_run,
                        task_id=task_id,
                        allowed_tools=self.allowed_tools,
                        excluded_tools=self.excluded_tools,
                        ask_terminal_approval=ask_terminal_approval,
                        has_external_untrusted=has_external_untrusted,
                    )

                try:
                    results = await asyncio.gather(*[_await_or_exec(tc) for tc in turn_tool_calls])
                except BaseException:
                    await self._cancel_in_flight(in_flight_tool_tasks)
                    if self.history and self.history[-1] is assistant_tc_msg:
                        self.history.pop()
                    raise
                tr_cb = on_tool_result or self.on_tool_result
                iter_all_failed = bool(results)
                last_err_text = ""
                for res in results:
                    await self._maybe_call(tr_cb, res)
                    # Cout declare par un outil (analyse media, sous-traitance...)
                    if res.usage is not None:
                        usages.append(res.usage)
                        total_tokens += int(res.usage.tokens_in) + int(res.usage.tokens_out)
                        total_cost += float(res.usage.cost_usd)
                    if res.is_untrusted or contains_untrusted_tags(str(res.output)):
                        has_untrusted = True
                        _CURRENT_HAS_UNTRUSTED.set(True)
                    if (
                        res.is_untrusted and (res.source or "").lower() != "read_file"
                    ) or contains_external_untrusted_tags(str(res.output)):
                        has_external_untrusted = True
                    all_tool_results.append(res)
                    out_ok = res.output.get("ok", True) if isinstance(res.output, dict) else True
                    if not res.is_error and out_ok is not False:
                        iter_all_failed = False
                    elif isinstance(res.output, dict) and res.output.get("error"):
                        last_err_text = str(res.output.get("error"))[:240]

                if iter_all_failed:
                    consecutive_errors += 1
                else:
                    consecutive_errors = 0

                if on_heartbeat is not None:
                    await self._maybe_call(
                        on_heartbeat,
                        {
                            "phase": "tools_done",
                            "iteration": iteration,
                            "last_tool": turn_tool_calls[-1].name if turn_tool_calls else "",
                            "total_tokens": total_tokens,
                            "total_cost": total_cost,
                            "consecutive_errors": consecutive_errors,
                        },
                    )

                if supervised_subagent and consecutive_errors >= max_consecutive_errors:
                    raise SubagentStuckError(
                        "error_thrashing",
                        (
                            f"{consecutive_errors} erreurs d'outils consécutives "
                            f"(dernière : {last_err_text or 'échec outil'})."
                        ),
                        recent_tools=[tc.name for tc in all_tool_calls[-6:]],
                    )

                tool_msg = Message(
                    role=Role.TOOL,
                    tool_results=list(results),
                    contains_untrusted=has_untrusted,
                )
                self.history.append(tool_msg)
                context_messages.append(tool_msg)

                if not supervised_subagent and consecutive_repeats in (6, 12, 18):
                    nudge_msg = Message(
                        role=Role.USER,
                        content=(
                            "[SYSTÈME] Tu viens de répéter la même action plusieurs fois sans avancer. "
                            "Change d'approche, vérifie l'état actuel ou conclus proprement si la tâche est terminée."
                        ),
                    )
                    self.history.append(nudge_msg)
                    context_messages.append(nudge_msg)

                # Extension adaptative du budget si une limite explicite a ete fournie
                if (
                    effective_max_iters is not None
                    and iteration >= effective_max_iters
                    and self.adaptive_iterations
                    and max_iterations_override is None
                    and consecutive_errors == 0
                    and consecutive_repeats <= 1
                ):
                    adaptive_cap = (
                        self.AUTONOMOUS_MAX_ITERATIONS
                        if (autonomous_run or self.allow_extended_iterations)
                        else self.ADAPTIVE_MAX_ITERATIONS
                    )
                    if effective_max_iters < adaptive_cap:
                        effective_max_iters = min(
                            effective_max_iters + self.ADAPTIVE_STEP_INCREMENT,
                            adaptive_cap,
                        )

            if not completed_normally and self.history and self.history[-1].role == Role.TOOL:
                self.history.append(
                    Message(
                        role=Role.ASSISTANT,
                        content=final_text or "Tour interrompu.",
                    )
                )
        finally:
            _CURRENT_SUBAGENT_DEPTH.reset(depth_token)
            _CURRENT_HAS_UNTRUSTED.reset(untrusted_token)
            # Borner self.history en RAM pour eviter une croissance infinie
            if len(self.history) > 200:
                del self.history[:-200]

        if (
            not completed_normally
            and not final_text
            and effective_max_iters is not None
            and iteration >= effective_max_iters
        ):
            final_text = (
                f"Limite d'étapes atteinte ({iteration}/{effective_max_iters}) avant la fin complète de la tâche. "
                "Demande-moi de continuer sur les onglets ouverts pour reprendre sans tout refaire."
            )

        # Apprentissage discret du style d'expression de l'utilisateur (hors memoire)
        if (
            self.subagent_depth == 0
            and not autonomous_run
            and not skip_memory_write
            and not has_untrusted
            and effective_channel != "system"
            and self.memory_engine is not None
        ):
            style_profile = getattr(self.memory_engine, "style_profile", None)
            if style_profile is not None:
                try:
                    should_refresh = style_profile.observe_user_message(user_input)
                    if should_refresh and self.router is not None:
                        asyncio.create_task(style_profile.refresh_summary_async(self.router))
                except Exception:
                    pass

        # Persistance selective : jamais d'extraction automatique sur contexte non fiable (<untrusted>)
        if (
            not skip_memory_write
            and not has_untrusted
            and self.memory_engine is not None
            and final_text
            and self.memory_engine.should_remember_turn(user_input, final_text)
        ):
            if all_tool_calls or self.memory_engine.has_explicit_memory_intent(user_input):
                self.memory_engine.record_episode(
                    kind="conversation",
                    channel=channel,
                    summary=f"Utilisateur: {user_input[:200]} -> Jarvis: {final_text[:200]}",
                )
            asyncio.create_task(
                self.memory_engine.extract_facts_from_turn_async(
                    user_text=user_input,
                    assistant_text=final_text,
                    router=self.router,
                )
            )

        if is_telegram:
            final_text = strip_telegram_continuation_markers(final_text)
        elif not preserve_full_output:
            final_text = ensure_concise_response(final_text)
        self._set_state(AgentState.IDLE)
        return AgentTurnResult(
            text=final_text,
            tool_calls_made=all_tool_calls,
            tool_results=all_tool_results,
            iterations=iteration,
            had_untrusted_context=has_untrusted,
            usages=usages,
            completed_normally=completed_normally,
            error=turn_error,
        )

    async def delegate(
        self,
        task: str,
        role_name: str = "deep",
        max_iterations: int | None = None,
        *,
        depth: int | None = None,
        is_untrusted_input: bool = False,
    ) -> AgentTurnResult:
        """Lance un sous-agent isole sur une tache longue avec son propre contexte."""
        next_depth = depth if depth is not None else (self.subagent_depth + 1)
        sub_agent = AgentLoop(
            router=self.router,
            tool_registry=self.tool_registry,
            memory_engine=self.memory_engine,
            max_iterations=max_iterations,
            allow_extended_iterations=True,
            adaptive_iterations=True,
            subagent_depth=next_depth,
            register_delegate_tool=False,
            model_catalog=self.model_catalog,
        )
        # Ordre de priorite des modeles pour les sous-agents : resolu via le catalogue,
        # sinon le role retombait sur la route configuree (souvent le modele principal).
        model_override = None
        if self.model_catalog is not None:
            try:
                model_override = self.model_catalog.resolve_model(
                    None,
                    role_profile=role_name,
                    require_vision=role_name in ("browser", "vision"),
                    router=self.router,
                )
            except Exception:  # noqa: BLE001 - jamais bloquant pour une delegation
                model_override = None
        return await sub_agent.run_turn(
            user_input=task,
            channel="subagent",
            role_name=role_name,
            is_untrusted_input=is_untrusted_input,
            ask_terminal_approval=getattr(self, "_active_ask_terminal_approval", False),
            model_override=model_override,
        )
