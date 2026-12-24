"""Adaptateur FreeLLM API (passerelle locale compatible OpenAI sur http://127.0.0.1:31415/v1)."""

from __future__ import annotations

import os
from urllib.parse import urlparse

import httpx
from jarvis_shared.models import ModelCapabilities

from .openrouter import OpenRouterProvider

DEFAULT_FREELLM_BASE_URL = "http://127.0.0.1:31415/v1"

DEFAULT_KNOWN_FREELLM_MODELS: dict[str, ModelCapabilities] = {
    "auto": ModelCapabilities(
        model_id="auto",
        provider="freellm",
        supports_tools=True,
        supports_vision=False,
        context_length=102400,
        input_cost_per_1m=0.0,
        output_cost_per_1m=0.0,
    ),
    "fusion": ModelCapabilities(
        model_id="fusion",
        provider="freellm",
        supports_tools=True,
        supports_vision=False,
        context_length=102400,
        input_cost_per_1m=0.0,
        output_cost_per_1m=0.0,
    ),
    "claude-opus-4-5": ModelCapabilities(
        model_id="claude-opus-4-5",
        provider="freellm",
        supports_tools=True,
        supports_vision=False,
        context_length=102400,
        input_cost_per_1m=0.0,
        output_cost_per_1m=0.0,
    ),
    "claude-sonnet-4-5": ModelCapabilities(
        model_id="claude-sonnet-4-5",
        provider="freellm",
        supports_tools=True,
        supports_vision=False,
        context_length=102400,
        input_cost_per_1m=0.0,
        output_cost_per_1m=0.0,
    ),
    "claude-haiku-4-5": ModelCapabilities(
        model_id="claude-haiku-4-5",
        provider="freellm",
        supports_tools=True,
        supports_vision=False,
        context_length=102400,
        input_cost_per_1m=0.0,
        output_cost_per_1m=0.0,
    ),
    "gpt-oss-120b": ModelCapabilities(
        model_id="gpt-oss-120b",
        provider="freellm",
        supports_tools=True,
        supports_vision=False,
        context_length=104857,
        input_cost_per_1m=0.0,
        output_cost_per_1m=0.0,
    ),
    "llama-3.3-70b": ModelCapabilities(
        model_id="llama-3.3-70b",
        provider="freellm",
        supports_tools=True,
        supports_vision=False,
        context_length=104857,
        input_cost_per_1m=0.0,
        output_cost_per_1m=0.0,
    ),
    "qwen3.8-27b": ModelCapabilities(
        model_id="qwen3.8-27b",
        provider="freellm",
        supports_tools=True,
        supports_vision=False,
        context_length=209600,
        input_cost_per_1m=0.0,
        output_cost_per_1m=0.0,
    ),
    "free-router": ModelCapabilities(
        model_id="free-router",
        provider="freellm",
        supports_tools=True,
        supports_vision=False,
        context_length=160000,
        input_cost_per_1m=0.0,
        output_cost_per_1m=0.0,
    ),
}


def _normalize_freellm_base_url(base_url: str | None) -> str:
    raw_base = (
        base_url or os.environ.get("FREELLM_BASE_URL", "").strip() or DEFAULT_FREELLM_BASE_URL
    ).rstrip("/")
    parsed = urlparse(raw_base)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raw_base = DEFAULT_FREELLM_BASE_URL
    if not raw_base.endswith("/v1"):
        raw_base = f"{raw_base}/v1"
    return raw_base


class FreeLLMProvider(OpenRouterProvider):
    """Adaptateur pour les modeles gratuits exposes par FreeLLM API."""

    name = "freellm"

    def __init__(
        self,
        api_key: str = "",
        base_url: str | None = None,
        trusted_for_highly_private: bool = False,
        timeout: float = 60.0,
    ):
        resolved_base = _normalize_freellm_base_url(base_url)
        super().__init__(
            api_key=api_key,
            base_url=resolved_base,
            app_name="JARVIS",
            trusted_for_highly_private=trusted_for_highly_private,
            timeout=timeout,
        )
        self._models_fetched: bool = False

    async def fetch_available_models(self) -> dict[str, ModelCapabilities]:
        if not (self.api_key or "").strip():
            return {}
        headers = {"Authorization": f"Bearer {self.api_key.strip()}"}
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.get(f"{self.base_url}/models", headers=headers)
                resp.raise_for_status()
                payload = resp.json()
        except Exception:
            return dict(DEFAULT_KNOWN_FREELLM_MODELS)

        caps: dict[str, ModelCapabilities] = {}
        for item in payload.get("data", []):
            if not isinstance(item, dict):
                continue
            if not item.get("available", True):
                continue
            mid = str(item.get("id") or "").strip()
            if not mid:
                continue
            low = mid.lower()
            raw_ctx = item.get("context_length") or item.get("context_window") or 128000
            try:
                ctx_len = int(raw_ctx)
            except (TypeError, ValueError):
                ctx_len = 128000
            params = item.get("supported_parameters")
            caps[mid] = ModelCapabilities(
                model_id=mid,
                provider="freellm",
                # Sans indication de la passerelle, on suppose les outils acceptes.
                supports_tools=not params or "tools" in params,
                supports_vision=any(tok in low for tok in ("vl", "vision", "omni")),
                context_length=ctx_len,
                input_cost_per_1m=0.0,
                output_cost_per_1m=0.0,
            )

        self._models_fetched = True
        return caps or dict(DEFAULT_KNOWN_FREELLM_MODELS)
