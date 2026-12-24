"""Adaptateur Gemini direct via google-genai (sans auto-execution d'outils pour respecter les permissions)."""

from __future__ import annotations

import array
import asyncio
import base64
import io
import json
import math
import mimetypes
import os
import re
import threading
import time
import wave
from collections import OrderedDict
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from jarvis_shared.models import (
    Message,
    ModelCapabilities,
    Role,
    StreamDelta,
    ToolCall,
    Usage,
)

from .base import LLMProvider, ProviderError, RateLimitError

DEFAULT_KNOWN_GEMINI_MODELS: dict[str, ModelCapabilities] = {
    "gemini-3.5-flash-lite": ModelCapabilities(
        model_id="gemini-3.5-flash-lite",
        provider="gemini",
        supports_tools=True,
        supports_vision=True,
        supports_audio=True,
        context_length=1000000,
        input_cost_per_1m=0.075,
        output_cost_per_1m=0.30,
    ),
    "models/gemini-3.5-flash-lite": ModelCapabilities(
        model_id="models/gemini-3.5-flash-lite",
        provider="gemini",
        supports_tools=True,
        supports_vision=True,
        supports_audio=True,
        context_length=1000000,
        input_cost_per_1m=0.075,
        output_cost_per_1m=0.30,
    ),
    "gemini-4-hydrogen": ModelCapabilities(
        model_id="gemini-4-hydrogen",
        provider="gemini",
        supports_tools=True,
        supports_vision=True,
        supports_audio=True,
        context_length=2000000,
        input_cost_per_1m=1.25,
        output_cost_per_1m=5.00,
    ),
    "gemini-4-neon": ModelCapabilities(
        model_id="gemini-4-neon",
        provider="gemini",
        supports_tools=True,
        supports_vision=True,
        supports_audio=True,
        context_length=1000000,
        input_cost_per_1m=0.35,
        output_cost_per_1m=1.40,
    ),
    "models/gemini-4-neon": ModelCapabilities(
        model_id="models/gemini-4-neon",
        provider="gemini",
        supports_tools=True,
        supports_vision=True,
        supports_audio=True,
        context_length=1000000,
        input_cost_per_1m=0.35,
        output_cost_per_1m=1.40,
    ),
    "gemini-4-argon": ModelCapabilities(
        model_id="gemini-4-argon",
        provider="gemini",
        supports_tools=True,
        supports_vision=True,
        supports_audio=True,
        context_length=1000000,
        input_cost_per_1m=0.30,
        output_cost_per_1m=1.20,
    ),
    "gemini-4-carbon": ModelCapabilities(
        model_id="gemini-4-carbon",
        provider="gemini",
        supports_tools=True,
        supports_vision=True,
        supports_audio=True,
        context_length=1000000,
        input_cost_per_1m=0.075,
        output_cost_per_1m=0.30,
    ),
    "gemini-live": ModelCapabilities(
        model_id="gemini-live",
        provider="gemini",
        supports_tools=True,
        supports_vision=True,
        supports_audio=True,
        context_length=128000,
    ),
    "gemini-3-flash-preview": ModelCapabilities(
        model_id="gemini-3-flash-preview",
        provider="gemini",
        supports_tools=True,
        supports_vision=True,
        supports_audio=True,
        context_length=1000000,
        input_cost_per_1m=0.10,
        output_cost_per_1m=0.40,
    ),
    "gemini-3.1-pro-preview": ModelCapabilities(
        model_id="gemini-3.1-pro-preview",
        provider="gemini",
        supports_tools=True,
        supports_vision=True,
        supports_audio=True,
        context_length=2000000,
        input_cost_per_1m=1.25,
        output_cost_per_1m=5.00,
    ),
}


# Le mode "auto" est borne a 1024 tokens pour eviter des reflexions illimitees (30-40s).
_THINKING_BUDGETS: dict[str, int] = {
    "off": 0,
    "auto": 1024,
    "low": 1024,
    "medium": 4096,
    "high": 16384,
}


class GeminiProvider(LLMProvider):
    """Adaptateur Google Gemini direct utilisant google-genai avec controle manuel des outils."""

    name = "gemini"

    def __init__(
        self,
        api_key: str = "",
        trusted_for_highly_private: bool = True,
        vertexai: bool | None = None,
        project: str | None = None,
        location: str | None = None,
    ):
        self.api_key = api_key
        self.vertexai = (
            vertexai
            if vertexai is not None
            else (
                os.getenv("GOOGLE_GENAI_USE_VERTEXAI", "false").lower() in ("true", "1", "yes")
                or self.api_key.startswith("AQ.")
            )
        )
        self.project = (
            project if project is not None else (os.getenv("GOOGLE_CLOUD_PROJECT") or None)
        )
        self.location = (
            location
            if location is not None
            else (os.getenv("GOOGLE_CLOUD_LOCATION") or ("global" if self.vertexai else None))
        )
        self.trusted_for_highly_private = trusted_for_highly_private
        self._client: Any = None
        self._thought_signatures: OrderedDict[str, bytes] = OrderedDict()

    _FALLBACK_THOUGHT_SIGNATURE = b"skip_thought_signature_validator"
    _MAX_THOUGHT_SIGNATURES = 2048

    def _get_client(self) -> Any:
        if self._client is None:
            from google import genai

            if self.vertexai:
                if self.project or not self.api_key:
                    self._client = genai.Client(
                        vertexai=True,
                        project=self.project,
                        location=self.location,
                    )
                else:
                    self._client = genai.Client(
                        vertexai=True,
                        api_key=self.api_key,
                    )
            else:
                self._client = genai.Client(
                    api_key=self.api_key,
                    http_options={"api_version": "v1beta"},
                )
        return self._client

    async def fetch_available_models(self) -> dict[str, ModelCapabilities]:
        catalog = dict(DEFAULT_KNOWN_GEMINI_MODELS)
        if not self.api_key and not self.vertexai:
            return catalog

        def _list() -> dict[str, ModelCapabilities]:
            client = self._get_client()
            for m in client.models.list():
                name = getattr(m, "name", None)
                if not name:
                    continue
                short_name = name.removeprefix("models/")
                cap = ModelCapabilities(
                    model_id=short_name,
                    provider="gemini",
                    supports_tools=True,
                    supports_vision=True,
                    supports_audio=True,
                    context_length=int(getattr(m, "input_token_limit", 1000000) or 1000000),
                )
                catalog[short_name] = cap
                catalog[name] = cap
            return catalog

        try:
            return await asyncio.to_thread(_list)
        except Exception:
            return catalog

    @staticmethod
    def _sanitize_gemini_schema(
        schema: dict[str, Any],
        defs: dict[str, Any] | None = None,
        *,
        _seen: set[str] | None = None,
    ) -> dict[str, Any]:
        if not isinstance(schema, dict):
            return {"type": "object", "properties": {}}
        root_defs = defs if defs is not None else dict(schema.get("$defs") or {})
        seen = _seen if _seen is not None else set()

        ref = schema.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/$defs/"):
            def_name = ref.removeprefix("#/$defs/")
            if def_name in root_defs and def_name not in seen:
                target = dict(root_defs[def_name])
                if "description" in schema and "description" not in target:
                    target["description"] = schema["description"]
                return GeminiProvider._sanitize_gemini_schema(
                    target, root_defs, _seen=seen | {def_name}
                )

        out: dict[str, Any] = {}
        for k, v in schema.items():
            if k in (
                "$defs",
                "$schema",
                "additionalProperties",
                "$ref",
                "const",
                "examples",
                "$id",
                "$comment",
            ):
                continue
            if k == "exclusiveMinimum":
                out.setdefault("minimum", v)
                continue
            if k == "exclusiveMaximum":
                out.setdefault("maximum", v)
                continue
            if k == "anyOf" and isinstance(v, list):
                non_null = [
                    item
                    for item in v
                    if not (isinstance(item, dict) and item.get("type") == "null")
                ]
                has_null = len(non_null) < len(v)
                if len(non_null) == 1 and isinstance(non_null[0], dict):
                    resolved = GeminiProvider._sanitize_gemini_schema(
                        non_null[0], root_defs, _seen=seen
                    )
                    out.update(resolved)
                    if has_null:
                        out["nullable"] = True
                    continue
                out[k] = [
                    GeminiProvider._sanitize_gemini_schema(item, root_defs, _seen=seen)
                    if isinstance(item, dict)
                    else item
                    for item in v
                ]
                continue
            if k == "properties" and isinstance(v, dict):
                out[k] = {
                    pk: GeminiProvider._sanitize_gemini_schema(pv, root_defs, _seen=seen)
                    for pk, pv in v.items()
                }
            elif k == "items" and isinstance(v, dict):
                out[k] = GeminiProvider._sanitize_gemini_schema(v, root_defs, _seen=seen)
            else:
                out[k] = v
        return out

    @staticmethod
    def _to_gemini_function_declarations(
        tools: list[dict[str, Any]] | None,
    ) -> list[dict[str, Any]]:
        if not tools:
            return []
        decls: list[dict[str, Any]] = []
        for t in tools:
            fn = t.get("function") or t
            raw_params = fn.get("parameters", {"type": "object", "properties": {}})
            decls.append(
                {
                    "name": fn.get("name"),
                    "description": fn.get("description", ""),
                    "parameters": GeminiProvider._sanitize_gemini_schema(raw_params),
                }
            )
        return [{"function_declarations": decls}]

    def _resolve_vertex_model(self, raw_model: str) -> str:
        cleaned = raw_model.removeprefix("models/").removeprefix("google/")
        if cleaned in ("gemini-2.5-flash", "gemini-live"):
            return "gemini-3.5-flash-lite"
        return cleaned

    @staticmethod
    def _is_thinking_config_error(exc: Exception, config: dict[str, Any]) -> bool:
        err_msg = str(exc).lower()
        return (
            "thinking_config" in config
            and "thinking" in err_msg
            and any(k in err_msg for k in ("400", "invalid", "disable", "budget", "cannot"))
        )

    @staticmethod
    def _is_model_not_found_error(
        exc: Exception, effective_model: str, fallback_models: list[str] | None
    ) -> bool:
        err_msg = str(exc).lower()
        return (
            ("404" in err_msg or "not_found" in err_msg)
            and not fallback_models
            and effective_model != "gemini-3.5-flash-lite"
            and not effective_model.removeprefix("models/").startswith("gemini-4-")
        )

    @staticmethod
    def _has_part_key(entry: dict[str, Any], key: str) -> bool:
        return any(isinstance(p, dict) and key in p for p in entry.get("parts") or ())

    @staticmethod
    def _format_orphaned_tool_result(tr: Any) -> str:
        raw = (
            tr.output
            if isinstance(tr.output, str)
            else json.dumps(tr.output, ensure_ascii=False, default=str)
        )
        snippet = raw if len(raw) <= 1200 else raw[:1200] + "…"
        return f"[Résultat outil précédent ({tr.name})] {snippet}"

    @staticmethod
    def _synthetic_missing_tool_responses(model_entry: dict[str, Any]) -> dict[str, Any] | None:
        pending_calls = [
            p["function_call"].get("name")
            for p in model_entry.get("parts") or ()
            if isinstance(p, dict) and "function_call" in p
        ]
        if not pending_calls:
            return None
        return {
            "role": "user",
            "parts": [
                {
                    "function_response": {
                        "name": name or "tool",
                        "response": {
                            "ok": False,
                            "error": "Résultat outil manquant, poursuis la tâche.",
                        },
                    }
                }
                for name in pending_calls
            ],
        }

    def _prepare_request(
        self,
        model: str,
        messages: list[Message],
        tools: list[dict[str, Any]] | None,
        temperature: float,
        thinking_mode: str | None,
    ) -> tuple[str, list[Any], dict[str, Any]]:
        system_parts = [m.content for m in messages if m.role == Role.SYSTEM and m.content]
        system_instruction = "\n\n".join(system_parts) if system_parts else None

        contents: list[Any] = []
        for msg in messages:
            if msg.role == Role.SYSTEM:
                continue

            if msg.role == Role.TOOL:
                can_emit_fn_response = (
                    bool(msg.tool_results)
                    and bool(contents)
                    and (
                        (
                            contents[-1]["role"] == "model"
                            and self._has_part_key(contents[-1], "function_call")
                        )
                        or (
                            contents[-1]["role"] == "user"
                            and self._has_part_key(contents[-1], "function_response")
                        )
                    )
                )
                if can_emit_fn_response:
                    fn_parts: list[Any] = [
                        {
                            "function_response": {
                                "name": tr.name,
                                "response": (
                                    tr.output
                                    if isinstance(tr.output, dict)
                                    else {"result": tr.output}
                                ),
                            }
                        }
                        for tr in msg.tool_results
                    ]
                    if contents[-1]["role"] == "user" and self._has_part_key(
                        contents[-1], "function_response"
                    ):
                        contents[-1]["parts"].extend(fn_parts)
                    else:
                        contents.append({"role": "user", "parts": fn_parts})
                    continue

                # Outil orphelin (ex: debut d'historique tronque ou sans function_call precedent) :
                # convertir en texte utilisateur pour eviter un 400 Vertex AI.
                orphan_parts: list[Any] = []
                if msg.content:
                    orphan_parts.append({"text": msg.content})
                for tr in msg.tool_results:
                    orphan_parts.append({"text": self._format_orphaned_tool_result(tr)})
                for img in msg.images:
                    orphan_parts.append(
                        {
                            "inline_data": {
                                "mime_type": img.mime_type,
                                "data": base64.b64decode(img.base64_data),
                            }
                        }
                    )
                if not orphan_parts:
                    continue
                parts = orphan_parts
                role = "user"
            else:
                role = "model" if msg.role == Role.ASSISTANT else "user"
                parts = []
                if msg.content:
                    parts.append({"text": msg.content})
                for img in msg.images:
                    parts.append(
                        {
                            "inline_data": {
                                "mime_type": img.mime_type,
                                "data": base64.b64decode(img.base64_data),
                            }
                        }
                    )
                if msg.role == Role.ASSISTANT and msg.tool_calls:
                    for tc in msg.tool_calls:
                        fc_part: dict[str, Any] = {
                            "function_call": {
                                "name": tc.name,
                                "args": tc.arguments,
                            }
                        }
                        sig = self._thought_signatures.get(tc.id)
                        fc_part["thought_signature"] = (
                            sig if sig else self._FALLBACK_THOUGHT_SIGNATURE
                        )
                        parts.append(fc_part)

            if not parts:
                continue

            if role == "user":
                if (
                    contents
                    and contents[-1]["role"] == "model"
                    and self._has_part_key(contents[-1], "function_call")
                ):
                    synth_resp = self._synthetic_missing_tool_responses(contents[-1])
                    if synth_resp is not None:
                        contents.append(synth_resp)
                        contents.append({"role": "model", "parts": [{"text": "Bien reçu."}]})
                elif (
                    contents
                    and contents[-1]["role"] == "user"
                    and self._has_part_key(contents[-1], "function_response")
                ):
                    # Ne jamais fusionner un message utilisateur texte/image dans un tour function_response.
                    contents.append({"role": "model", "parts": [{"text": "Bien reçu."}]})

                if (
                    contents
                    and contents[-1]["role"] == "user"
                    and not self._has_part_key(contents[-1], "function_response")
                ):
                    contents[-1]["parts"].extend(parts)
                else:
                    contents.append({"role": "user", "parts": parts})
            else:
                # Fusionner deux tours consecutifs de meme role pour respecter l'alternance Gemini
                if contents and contents[-1]["role"] == "model":
                    contents[-1]["parts"].extend(parts)
                else:
                    contents.append({"role": "model", "parts": parts})

        # Gemini refuse toute requete vide ou se terminant par un tour 'model' (400 INVALID_ARGUMENT).
        if not contents:
            contents.append({"role": "user", "parts": [{"text": "Continue."}]})
        elif contents[-1]["role"] == "model":
            synth_resp = self._synthetic_missing_tool_responses(contents[-1])
            if synth_resp is not None:
                contents.append(synth_resp)
            else:
                contents.append(
                    {
                        "role": "user",
                        "parts": [{"text": "[SYSTÈME] Poursuis la tâche en cours."}],
                    }
                )

        config: dict[str, Any] = {"temperature": temperature}
        if system_instruction:
            config["system_instruction"] = system_instruction
        if tools:
            config["tools"] = self._to_gemini_function_declarations(tools)
            # Desactiver l'appel automatique des outils par le SDK Gemini :
            # c'est AgentLoop qui controle les permissions niveaux 0..3.
            config["automatic_function_calling"] = {"disable": True}
        effective_thinking = (
            thinking_mode if thinking_mode is not None else getattr(self, "thinking_mode", "auto")
        )
        if effective_thinking in _THINKING_BUDGETS:
            config["thinking_config"] = {"thinking_budget": _THINKING_BUDGETS[effective_thinking]}
        effective_model = self._resolve_vertex_model(model) if self.vertexai else model
        return effective_model, contents, config

    def _extract_parts_from_response(self, response: Any) -> tuple[list[str], list[ToolCall]]:
        text_parts: list[str] = []
        tool_calls: list[ToolCall] = []
        for cand in getattr(response, "candidates", None) or []:
            content = getattr(cand, "content", None)
            for part in getattr(content, "parts", None) or []:
                if getattr(part, "text", None):
                    text_parts.append(part.text)
                fc = getattr(part, "function_call", None)
                if fc and getattr(fc, "name", None):
                    args = dict(getattr(fc, "args", None) or {})
                    tc = ToolCall(name=fc.name, arguments=args)
                    sig = getattr(part, "thought_signature", None)
                    if isinstance(sig, bytearray):
                        sig = bytes(sig)
                    elif isinstance(sig, str) and sig:
                        sig = sig.encode("utf-8")
                    if isinstance(sig, bytes) and sig:
                        self._thought_signatures[tc.id] = sig
                        while len(self._thought_signatures) > self._MAX_THOUGHT_SIGNATURES:
                            self._thought_signatures.popitem(last=False)
                    tool_calls.append(tc)
        return text_parts, tool_calls

    def _build_usage(
        self,
        usage_meta: Any,
        used_model: str,
        latency_ms: float,
    ) -> Usage:
        tokens_in = int(getattr(usage_meta, "prompt_token_count", 0) or 0)
        tokens_out = int(getattr(usage_meta, "candidates_token_count", 0) or 0)
        cached = int(getattr(usage_meta, "cached_content_token_count", 0) or 0)
        lookup_model = used_model.removeprefix("models/").removeprefix("google/")
        cap = DEFAULT_KNOWN_GEMINI_MODELS.get(lookup_model) or DEFAULT_KNOWN_GEMINI_MODELS.get(
            used_model
        )
        cost_usd = 0.0
        if cap is not None:
            cost_usd = (
                tokens_in * cap.input_cost_per_1m / 1_000_000
                + tokens_out * cap.output_cost_per_1m / 1_000_000
            )
        return Usage(
            model=used_model,
            provider=self.name,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            cached_tokens=cached,
            cost_usd=cost_usd,
            latency_ms=latency_ms,
        )

    async def complete(
        self,
        model: str,
        messages: list[Message],
        tools: list[dict[str, Any]] | None = None,
        fallback_models: list[str] | None = None,
        temperature: float = 0.2,
        thinking_mode: str | None = None,
    ) -> StreamDelta:
        t0 = time.perf_counter()
        effective_model, contents, config = self._prepare_request(
            model=model,
            messages=messages,
            tools=tools,
            temperature=temperature,
            thinking_mode=thinking_mode,
        )

        def _invoke() -> tuple[Any, str]:
            client = self._get_client()
            try:
                return (
                    client.models.generate_content(
                        model=effective_model,
                        contents=contents,
                        config=config,
                    ),
                    effective_model,
                )
            except Exception as exc:
                if self._is_thinking_config_error(exc, config):
                    retry_config = {k: v for k, v in config.items() if k != "thinking_config"}
                    return (
                        client.models.generate_content(
                            model=effective_model,
                            contents=contents,
                            config=retry_config,
                        ),
                        effective_model,
                    )
                if self._is_model_not_found_error(exc, effective_model, fallback_models):
                    return (
                        client.models.generate_content(
                            model="gemini-3.5-flash-lite",
                            contents=contents,
                            config=config,
                        ),
                        "gemini-3.5-flash-lite",
                    )
                raise

        try:
            response, used_model = await asyncio.to_thread(_invoke)
        except Exception as e:
            err_str = str(e).lower()
            if "429" in err_str or "resource_exhausted" in err_str or "quota" in err_str:
                raise RateLimitError(str(e)) from e
            raise ProviderError(f"Erreur Gemini ({model}) : {e}") from e

        latency_ms = (time.perf_counter() - t0) * 1000.0
        text_parts, tool_calls = self._extract_parts_from_response(response)
        if not text_parts and not tool_calls and getattr(response, "text", None):
            text_parts.append(response.text)

        usage = self._build_usage(
            getattr(response, "usage_metadata", None),
            used_model=used_model,
            latency_ms=latency_ms,
        )

        return StreamDelta(
            text="".join(text_parts),
            tool_calls=tool_calls,
            finish_reason="stop",
            usage=usage,
        )

    async def stream(
        self,
        model: str,
        messages: list[Message],
        tools: list[dict[str, Any]] | None = None,
        fallback_models: list[str] | None = None,
        temperature: float = 0.2,
        thinking_mode: str | None = None,
    ) -> AsyncIterator[StreamDelta]:
        client = self._get_client()
        if not hasattr(client.models, "generate_content_stream"):
            async for chunk in self._stream_via_complete(
                model=model,
                messages=messages,
                tools=tools,
                fallback_models=fallback_models,
                temperature=temperature,
                thinking_mode=thinking_mode,
            ):
                yield chunk
            return

        t0 = time.perf_counter()
        effective_model, contents, config = self._prepare_request(
            model=model,
            messages=messages,
            tools=tools,
            temperature=temperature,
            thinking_mode=thinking_mode,
        )
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
        stop_flag = threading.Event()

        def _iterate_stream(stream_model: str, stream_cfg: dict[str, Any]) -> bool:
            emitted_any = False
            for chunk in client.models.generate_content_stream(
                model=stream_model,
                contents=contents,
                config=stream_cfg,
            ):
                if stop_flag.is_set():
                    break
                emitted_any = True
                loop.call_soon_threadsafe(queue.put_nowait, ("chunk", (chunk, stream_model)))
            return emitted_any

        def _producer() -> None:
            try:
                try:
                    _iterate_stream(effective_model, config)
                except Exception as exc:
                    if self._is_thinking_config_error(exc, config):
                        retry_cfg = {k: v for k, v in config.items() if k != "thinking_config"}
                        _iterate_stream(effective_model, retry_cfg)
                    elif self._is_model_not_found_error(exc, effective_model, fallback_models):
                        _iterate_stream("gemini-3.5-flash-lite", config)
                    else:
                        raise
            except Exception as exc:
                loop.call_soon_threadsafe(queue.put_nowait, ("error", exc))
            finally:
                loop.call_soon_threadsafe(queue.put_nowait, ("done", None))

        threading.Thread(target=_producer, daemon=True).start()

        all_tool_calls: list[ToolCall] = []
        last_usage_meta: Any = None
        used_model = effective_model
        last_emit_mono = time.monotonic()

        try:
            while True:
                kind, payload = await queue.get()
                if kind == "done":
                    break
                if kind == "error":
                    exc = payload
                    err_str = str(exc).lower()
                    if "429" in err_str or "resource_exhausted" in err_str or "quota" in err_str:
                        raise RateLimitError(str(exc)) from exc
                    raise ProviderError(f"Erreur Gemini ({model}) : {exc}") from exc

                chunk, used_model = payload
                chunk_meta = getattr(chunk, "usage_metadata", None)
                if chunk_meta is not None:
                    last_usage_meta = chunk_meta

                text_parts, tc_parts = self._extract_parts_from_response(chunk)
                if not text_parts and not tc_parts and getattr(chunk, "text", None):
                    text_parts.append(chunk.text)
                if tc_parts:
                    all_tool_calls.extend(tc_parts)
                if text_parts:
                    last_emit_mono = time.monotonic()
                    yield StreamDelta(text="".join(text_parts))
                elif time.monotonic() - last_emit_mono >= 4.0:
                    last_emit_mono = time.monotonic()
                    yield StreamDelta(text="")

            latency_ms = (time.perf_counter() - t0) * 1000.0
            usage = self._build_usage(last_usage_meta, used_model=used_model, latency_ms=latency_ms)
            yield StreamDelta(
                text="",
                tool_calls=all_tool_calls,
                finish_reason="stop",
                usage=usage,
            )
        finally:
            stop_flag.set()

    async def transcribe_audio(self, audio_bytes: bytes, mime_type: str = "audio/wav") -> str:
        """Transcrit un segment audio via Gemini Flash (retourne '' si silence)."""
        if not audio_bytes:
            return ""
        if audio_bytes[:4] == b"RIFF":
            try:
                with wave.open(io.BytesIO(audio_bytes), "rb") as wav_file:
                    if wav_file.getsampwidth() == 2:
                        frames = wav_file.readframes(wav_file.getnframes())
                        samples = array.array("h", frames)
                        if not samples:
                            return ""
                        peak = max(abs(sample) for sample in samples)
                        rms = math.sqrt(sum(sample * sample for sample in samples) / len(samples))
                        if peak < 400 and rms < 150:
                            return ""
            except (wave.Error, EOFError):
                return ""
        from google.genai import types

        client = self._get_client()
        prompt = (
            "Transcris mot pour mot uniquement la parole humaine clairement audible en francais "
            "dans cet audio. N'invente rien. S'il n'y a aucune parole claire (silence, souffle "
            "ou bruit ambiant), reponds exactement SILENCE."
        )
        contents = [
            types.Part.from_bytes(data=audio_bytes, mime_type=mime_type),
            prompt,
        ]
        response = await asyncio.to_thread(
            client.models.generate_content,
            model="gemini-3.5-flash-lite",
            contents=contents,
            config=types.GenerateContentConfig(temperature=0.0),
        )
        raw = (getattr(response, "text", None) or "").strip()
        # Ne rejeter que le marqueur exact SILENCE (pas une phrase contenant le mot "silence")
        if not raw or re.sub(r"[^a-zA-Z]+", "", raw).upper() == "SILENCE":
            return ""
        return raw

    def _usage_from_response(self, response: Any, model: str, started: float) -> Usage:
        """Convertit usage_metadata en Usage (tokens + cout estime) pour la comptabilite."""
        usage_meta = getattr(response, "usage_metadata", None)
        tokens_in = int(getattr(usage_meta, "prompt_token_count", 0) or 0)
        tokens_out = int(getattr(usage_meta, "candidates_token_count", 0) or 0)
        cached = int(getattr(usage_meta, "cached_content_token_count", 0) or 0)
        lookup_model = model.removeprefix("models/").removeprefix("google/")
        cap = DEFAULT_KNOWN_GEMINI_MODELS.get(lookup_model) or DEFAULT_KNOWN_GEMINI_MODELS.get(
            model
        )
        cost_usd = 0.0
        if cap is not None:
            cost_usd = (
                tokens_in * cap.input_cost_per_1m / 1_000_000
                + tokens_out * cap.output_cost_per_1m / 1_000_000
            )
        return Usage(
            model=model,
            provider=self.name,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            cached_tokens=cached,
            cost_usd=cost_usd,
            latency_ms=(time.monotonic() - started) * 1000.0,
        )

    async def analyze_media(
        self,
        file_path: Path,
        prompt: str,
        mime_type: str | None = None,
        model: str = "gemini-3.5-flash-lite",
        with_usage: bool = False,
        *,
        extra_parts: list[tuple[str, Path]] | None = None,
        thinking_mode: str | None = None,
        response_schema: dict[str, Any] | None = None,
        processing_timeout_s: float = 45.0,
    ) -> Any:
        """Analyse un fichier audio ou video via Gemini (inline pour petit audio, Files API sinon).

        extra_parts ajoute des images etiquetees apres le fichier. Avec response_schema, la
        reponse est du JSON, et un fichier que Gemini n'a pas pu traiter leve une erreur.

        with_usage=True renvoie (texte, Usage) pour que l'appelant puisse facturer l'appel
        dans son budget.
        """
        from google.genai import types

        resolved_mime = (
            mime_type or mimetypes.guess_type(str(file_path))[0] or "application/octet-stream"
        )
        client = self._get_client()
        size_bytes = file_path.stat().st_size
        started = time.monotonic()

        if resolved_mime.startswith("audio/") and size_bytes <= 15 * 1024 * 1024:
            data = await asyncio.to_thread(file_path.read_bytes)
            response = await asyncio.to_thread(
                client.models.generate_content,
                model=model,
                contents=[types.Part.from_bytes(data=data, mime_type=resolved_mime), prompt],
            )
            text = (getattr(response, "text", None) or "").strip()
            if with_usage:
                return text, self._usage_from_response(response, model, started)
            return text

        uploaded: Any = None
        if self.vertexai:
            # Vertex n'a pas d'envoi de fichiers : le media part dans la requete.
            data = await asyncio.to_thread(file_path.read_bytes)
            media: Any = types.Part.from_bytes(data=data, mime_type=resolved_mime)
        else:
            uploaded = await asyncio.to_thread(client.files.upload, file=str(file_path))
        try:
            deadline = time.monotonic() + processing_timeout_s
            state_name = ""
            while uploaded is not None:
                state_name = getattr(getattr(uploaded, "state", None), "name", None) or ""
                if state_name.upper() == "PROCESSING" and time.monotonic() < deadline:
                    await asyncio.sleep(1.5)
                    uploaded = await asyncio.to_thread(client.files.get, name=uploaded.name)
                else:
                    break
            if response_schema is not None and state_name.upper() in ("PROCESSING", "FAILED"):
                raise RuntimeError(f"Gemini n'a pas pu lire le fichier (état {state_name}).")
            contents: list[Any] = [uploaded if uploaded is not None else media]
            for label, image in extra_parts or []:
                data = await asyncio.to_thread(image.read_bytes)
                image_mime = mimetypes.guess_type(str(image))[0] or "image/jpeg"
                contents += [label, types.Part.from_bytes(data=data, mime_type=image_mime)]
            contents.append(prompt)
            config: dict[str, Any] = {}
            if model.startswith("gemini-4"):
                # Cette famille refuse thinking_budget (erreur 400).
                if thinking_mode in ("low", "medium", "high"):
                    config["thinking_config"] = {"thinking_level": thinking_mode}
            elif thinking_mode in _THINKING_BUDGETS:
                config["thinking_config"] = {"thinking_budget": _THINKING_BUDGETS[thinking_mode]}
            if response_schema is not None:
                config["response_mime_type"] = "application/json"
                config["response_schema"] = response_schema
            response = await asyncio.to_thread(
                client.models.generate_content,
                model=model,
                contents=contents,
                **({"config": config} if config else {}),
            )
            text = (getattr(response, "text", None) or "").strip()
            if with_usage:
                return text, self._usage_from_response(response, model, started)
            return text
        finally:
            if uploaded is not None:
                try:
                    await asyncio.to_thread(client.files.delete, name=uploaded.name)
                except Exception:
                    pass
