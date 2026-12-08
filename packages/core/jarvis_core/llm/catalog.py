"""Catalogue strict des modeles low-cost autorises pour l'orchestration autonome et les sous-agents."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import yaml

from .freellm import DEFAULT_KNOWN_FREELLM_MODELS


@dataclass(frozen=True)
class ModelProfile:
    """Profil d'un modele autorise avec cout indicatif et scores de performance par domaine."""

    model_id: str
    provider: str
    tier: str  # "ultra_cheap" | "cheap" | "escalation"
    input_cost_per_1m: float
    output_cost_per_1m: float
    supports_vision: bool = False
    supports_tools: bool = True
    strengths: str = ""
    best_for: tuple[str, ...] = field(default_factory=tuple)
    domain_scores: dict[str, int] = field(default_factory=dict)
    # Ordre de preference pour les sous-agents : 1 = essaye en premier.
    # 99 = non classe (passe apres les modeles explicitement ordonnes).
    priority: int = 99

    def domain_score(self, domain: str) -> int:
        if domain in self.domain_scores:
            return int(self.domain_scores[domain])
        if self.domain_scores:
            return int(sum(self.domain_scores.values()) / len(self.domain_scores))
        return 5


_ROLE_TO_DOMAIN: dict[str, str] = {
    "coder": "coding",
    "code": "coding",
    "system": "coding",
    "browser": "agentic",
    "agentic": "agentic",
    "cli_agent": "agentic",
    "research": "research",
    "analysis": "research",
    "writer": "writing",
    "vision": "vision",
    "hocs": "intelligence",
    "verifier": "intelligence",
    "orchestrator": "intelligence",
    "deep": "intelligence",
    "escalation": "intelligence",
    "triage": "intelligence",
    "extract": "intelligence",
    "verify_light": "intelligence",
    "general": "intelligence",
}


DEFAULT_AUTONOMOUS_MODELS: tuple[ModelProfile, ...] = (
    ModelProfile(
        model_id="gemini-4-carbon",
        provider="gemini",
        tier="ultra_cheap",
        input_cost_per_1m=0.075,
        output_cost_per_1m=0.30,
        supports_vision=True,
        strengths="Ultra economique et tres rapide : triage, extraction, verification legere, formatage.",
        best_for=("triage", "extract", "verify_light", "general"),
        domain_scores={
            "coding": 6,
            "agentic": 7,
            "intelligence": 6,
            "research": 6,
            "writing": 7,
            "vision": 8,
        },
        priority=5,
    ),
    ModelProfile(
        model_id="deepseek/deepseek-v4.1-flash-1017",
        provider="openrouter",
        tier="ultra_cheap",
        input_cost_per_1m=0.15,
        output_cost_per_1m=0.60,
        supports_vision=False,
        strengths="Code, bash, debug, logique structuree et appels d'outils rapides.",
        best_for=("code", "coder", "system", "verifier", "general"),
        domain_scores={
            "coding": 9,
            "agentic": 8,
            "intelligence": 8,
            "research": 7,
            "writing": 7,
            "vision": 0,
        },
        priority=3,
    ),
    ModelProfile(
        model_id="minimax/minimax-m3",
        provider="openrouter",
        tier="cheap",
        input_cost_per_1m=0.20,
        output_cost_per_1m=0.80,
        supports_vision=True,
        strengths="Agentique multi-etapes, long contexte et vision.",
        best_for=("research", "browser", "vision", "agentic"),
        domain_scores={
            "coding": 7,
            "agentic": 9,
            "intelligence": 8,
            "research": 8,
            "writing": 7,
            "vision": 8,
        },
        priority=7,
    ),
    ModelProfile(
        model_id="z-ai/glm-5.3",
        provider="openrouter",
        tier="cheap",
        input_cost_per_1m=0.25,
        output_cost_per_1m=0.80,
        supports_vision=False,
        strengths="Synthese, redaction, planification et repli fiable sur raisonnement.",
        best_for=("writer", "research", "code", "general"),
        domain_scores={
            "coding": 8,
            "agentic": 8,
            "intelligence": 8,
            "research": 8,
            "writing": 9,
            "vision": 0,
        },
        priority=8,
    ),
    ModelProfile(
        model_id="moonshotai/kimi-k3",
        provider="openrouter",
        tier="cheap",
        input_cost_per_1m=0.25,
        output_cost_per_1m=0.90,
        supports_vision=False,
        strengths="Analyse de longs documents, recherche approfondie et synthese claire.",
        best_for=("research", "writer", "analysis"),
        domain_scores={
            "coding": 7,
            "agentic": 7,
            "intelligence": 8,
            "research": 9,
            "writing": 9,
            "vision": 0,
        },
        priority=4,
    ),
    ModelProfile(
        model_id="gemini-4-argon",
        provider="gemini",
        tier="cheap",
        input_cost_per_1m=0.30,
        output_cost_per_1m=1.20,
        supports_vision=True,
        strengths="Multimodal natif, navigateur AXTree, orchestration et verification robuste.",
        best_for=("browser", "orchestrator", "verifier", "vision", "general"),
        domain_scores={
            "coding": 8,
            "agentic": 9,
            "intelligence": 9,
            "research": 8,
            "writing": 8,
            "vision": 9,
        },
        priority=6,
    ),
    ModelProfile(
        model_id="gemini-4-neon",
        provider="gemini",
        tier="cheap",
        input_cost_per_1m=0.35,
        output_cost_per_1m=1.40,
        supports_vision=True,
        strengths="Generaliste multimodal rapide : bon partout, sans le cout de l'escalade.",
        best_for=("hocs", "general", "code", "coder", "browser", "research", "writer", "verifier"),
        domain_scores={
            "coding": 9,
            "agentic": 9,
            "intelligence": 9,
            "research": 9,
            "writing": 9,
            "vision": 9,
        },
        priority=2,
    ),
    ModelProfile(
        model_id="gemini-4-hydrogen",
        provider="gemini",
        tier="escalation",
        input_cost_per_1m=1.25,
        output_cost_per_1m=5.00,
        supports_vision=True,
        strengths="Escalade ultime pour debloquer un sous-agent coince ou tache critique complexe.",
        best_for=("escalation", "verifier", "deep"),
        domain_scores={
            "coding": 9,
            "agentic": 9,
            "intelligence": 10,
            "research": 9,
            "writing": 9,
            "vision": 10,
        },
        priority=1,
    ),
    ModelProfile(
        model_id="auto",
        provider="freellm",
        tier="cheap",
        input_cost_per_1m=0.0,
        output_cost_per_1m=0.0,
        supports_vision=False,
        strengths="Routeur automatique FreeLLM (gratuit) : choisit le meilleur modele disponible cote passerelle.",
        best_for=("general", "coder", "research", "writer", "agentic"),
        domain_scores={
            "coding": 8,
            "agentic": 8,
            "intelligence": 8,
            "research": 8,
            "writing": 8,
            "vision": 0,
        },
        priority=10,
    ),
    ModelProfile(
        model_id="fusion",
        provider="freellm",
        tier="cheap",
        input_cost_per_1m=0.0,
        output_cost_per_1m=0.0,
        supports_vision=False,
        strengths="Fusion multi-modeles FreeLLM (gratuit) : synthese de plusieurs reponses.",
        best_for=("hocs", "general", "research", "writer"),
        domain_scores={
            "coding": 9,
            "agentic": 8,
            "intelligence": 9,
            "research": 9,
            "writing": 9,
            "vision": 0,
        },
        priority=11,
    ),
    ModelProfile(
        model_id="claude-opus-4-5",
        provider="freellm",
        tier="cheap",
        input_cost_per_1m=0.0,
        output_cost_per_1m=0.0,
        supports_vision=False,
        strengths="Claude Opus 4.5 via FreeLLM (gratuit) : raisonnement haut de gamme.",
        best_for=("escalation", "verifier", "coding", "research"),
        domain_scores={
            "coding": 9,
            "agentic": 9,
            "intelligence": 10,
            "research": 9,
            "writing": 9,
            "vision": 0,
        },
        priority=12,
    ),
    ModelProfile(
        model_id="claude-sonnet-4-5",
        provider="freellm",
        tier="cheap",
        input_cost_per_1m=0.0,
        output_cost_per_1m=0.0,
        supports_vision=False,
        strengths="Claude Sonnet 4.5 via FreeLLM (gratuit) : bon compromis code et redaction.",
        best_for=("coder", "writer", "research", "verifier"),
        domain_scores={
            "coding": 9,
            "agentic": 8,
            "intelligence": 9,
            "research": 8,
            "writing": 9,
            "vision": 0,
        },
        priority=13,
    ),
    ModelProfile(
        model_id="claude-haiku-4-5",
        provider="freellm",
        tier="cheap",
        input_cost_per_1m=0.0,
        output_cost_per_1m=0.0,
        supports_vision=False,
        strengths="Claude Haiku 4.5 via FreeLLM (gratuit) : rapide pour triage et extraction.",
        best_for=("triage", "extract", "verify_light", "general"),
        domain_scores={
            "coding": 7,
            "agentic": 7,
            "intelligence": 7,
            "research": 7,
            "writing": 7,
            "vision": 0,
        },
        priority=14,
    ),
    ModelProfile(
        model_id="gpt-oss-120b",
        provider="freellm",
        tier="cheap",
        input_cost_per_1m=0.0,
        output_cost_per_1m=0.0,
        supports_vision=False,
        strengths="GPT-OSS 120B via FreeLLM (gratuit) : bon generaliste code et logique.",
        best_for=("coder", "general", "verifier"),
        domain_scores={
            "coding": 8,
            "agentic": 7,
            "intelligence": 7,
            "research": 7,
            "writing": 7,
            "vision": 0,
        },
        priority=15,
    ),
    ModelProfile(
        model_id="llama-3.3-70b",
        provider="freellm",
        tier="cheap",
        input_cost_per_1m=0.0,
        output_cost_per_1m=0.0,
        supports_vision=False,
        strengths="Llama 3.3 70B via FreeLLM (gratuit) : redaction et recherche.",
        best_for=("writer", "research", "general"),
        domain_scores={
            "coding": 7,
            "agentic": 6,
            "intelligence": 6,
            "research": 7,
            "writing": 7,
            "vision": 0,
        },
        priority=16,
    ),
    ModelProfile(
        model_id="qwen3.8-27b",
        provider="freellm",
        tier="cheap",
        input_cost_per_1m=0.0,
        output_cost_per_1m=0.0,
        supports_vision=False,
        strengths="Qwen 3.8 27B via FreeLLM (gratuit) : generaliste multilingue.",
        best_for=("general", "coder", "research"),
        domain_scores={
            "coding": 7,
            "agentic": 7,
            "intelligence": 7,
            "research": 7,
            "writing": 7,
            "vision": 0,
        },
        priority=17,
    ),
    ModelProfile(
        model_id="free-router",
        provider="freellm",
        tier="cheap",
        input_cost_per_1m=0.0,
        output_cost_per_1m=0.0,
        supports_vision=False,
        strengths="Routeur gratuit FreeLLM : bascule sur le modele gratuit disponible.",
        best_for=("general", "local_fallback"),
        domain_scores={
            "coding": 7,
            "agentic": 7,
            "intelligence": 7,
            "research": 7,
            "writing": 7,
            "vision": 0,
        },
        priority=18,
    ),
    ModelProfile(
        model_id="qwen3.5:2b",
        provider="ollama",
        tier="local_fallback",
        input_cost_per_1m=0.0,
        output_cost_per_1m=0.0,
        supports_vision=False,
        strengths="Secours local ultra-leger (faible capacite : uniquement si vraiment necessaire ou hors-ligne).",
        best_for=("local_fallback",),
        domain_scores={
            "coding": 4,
            "agentic": 4,
            "intelligence": 4,
            "research": 4,
            "writing": 4,
            "vision": 0,
        },
        priority=9,
    ),
)

_ALIAS_MAP: dict[str, str] = {
    "deepseek": "deepseek/deepseek-v4.1-flash-1017",
    "deepseek-v4.1": "deepseek/deepseek-v4.1-flash-1017",
    "deepseek-v4.1-1017": "deepseek/deepseek-v4.1-flash-1017",
    "deepseek/deepseek-v4.1-flash": "deepseek/deepseek-v4.1-flash-1017",
    "glm": "z-ai/glm-5.3",
    "glm-5.3": "z-ai/glm-5.3",
    "minimax": "minimax/minimax-m3",
    "minimax-m3": "minimax/minimax-m3",
    "kimi": "moonshotai/kimi-k3",
    "kimi-k3": "moonshotai/kimi-k3",
    "carbon": "gemini-4-carbon",
    "4-carbon": "gemini-4-carbon",
    "argon": "gemini-4-argon",
    "4-argon": "gemini-4-argon",
    "hydrogen": "gemini-4-hydrogen",
    "4-hydrogen": "gemini-4-hydrogen",
    "neon": "gemini-4-neon",
    "4-neon": "gemini-4-neon",
    "qwen-3.5-2b": "qwen3.5:2b",
    "qwen3.5-2b": "qwen3.5:2b",
    "qwen3.5:2b": "qwen3.5:2b",
}


class ModelSelectionCatalog:
    """Gere la liste blanche des modeles low-cost et le routage par profil de tache."""

    def __init__(
        self,
        profiles: list[ModelProfile] | None = None,
        allowed_override: list[str] | None = None,
    ) -> None:
        base = list(profiles or DEFAULT_AUTONOMOUS_MODELS)
        if allowed_override:
            norm_allowed = {self.normalize_id(m) for m in allowed_override if m.strip()}
            filtered = [p for p in base if p.model_id in norm_allowed]
            # Ajouter aussi tout modele explicitement autorise par l'utilisateur meme absent du preset
            known_ids = {p.model_id for p in filtered}
            for raw_id in norm_allowed - known_ids:
                filtered.append(self._build_custom_profile(raw_id))
            base = filtered or base

        self._profiles: dict[str, ModelProfile] = {p.model_id: p for p in base}
        self._order: list[str] = [p.model_id for p in base]

    @staticmethod
    def _build_custom_profile(raw_id: str) -> ModelProfile:
        if "/" in raw_id and not raw_id.startswith("models/"):
            prov = "openrouter"
        elif ":" in raw_id:
            prov = "ollama"
        elif raw_id in DEFAULT_KNOWN_FREELLM_MODELS:
            prov = "freellm"
        else:
            prov = "gemini"
        return ModelProfile(
            model_id=raw_id,
            provider=prov,
            tier="cheap",
            input_cost_per_1m=0.30,
            output_cost_per_1m=1.20,
            supports_vision=("gemini" in raw_id or "minimax" in raw_id),
            strengths="Modele autorise par configuration utilisateur.",
        )

    def apply_user_selection(self, ordered_allowed_ids: list[str]) -> None:
        """Met a jour en place les modeles autorises et leur ordre de priorite (1 = premier)."""
        defaults_by_id = {p.model_id: p for p in DEFAULT_AUTONOMOUS_MODELS}
        seen: set[str] = set()
        next_profiles: dict[str, ModelProfile] = {}
        next_order: list[str] = []

        for raw in ordered_allowed_ids:
            norm = self.normalize_id(str(raw))
            if not norm or norm in seen:
                continue
            seen.add(norm)
            base_prof = (
                defaults_by_id.get(norm)
                or self._profiles.get(norm)
                or self._build_custom_profile(norm)
            )
            prio = len(next_order) + 1
            next_profiles[norm] = replace(base_prof, priority=prio)
            next_order.append(norm)

        if not next_order:
            return
        self._profiles = next_profiles
        self._order = next_order

    def reset_to_defaults(self) -> None:
        """Retablit la liste et les priorites par defaut."""
        self._profiles = {p.model_id: p for p in DEFAULT_AUTONOMOUS_MODELS}
        self._order = [p.model_id for p in DEFAULT_AUTONOMOUS_MODELS]

    def describe_catalog_for_ui(self, router: Any | None = None) -> list[dict[str, Any]]:
        """Liste tous les modeles connus (actifs en tete par priorite, puis desactives)."""
        defaults_by_id = {p.model_id: p for p in DEFAULT_AUTONOMOUS_MODELS}

        def _serialize(p: ModelProfile, *, enabled: bool) -> dict[str, Any]:
            return {
                "id": p.model_id,
                "provider": p.provider,
                "tier": p.tier,
                "enabled": enabled,
                "priority": p.priority if enabled else 99,
                "available": self._is_provider_ready(p, router),
                "supports_vision": p.supports_vision,
                "strengths": p.strengths,
                "best_for": list(p.best_for),
                "domain_scores": dict(p.domain_scores),
                "in_cost_per_m": p.input_cost_per_1m,
                "out_cost_per_m": p.output_cost_per_1m,
            }

        enabled_items = [
            _serialize(self._profiles[mid], enabled=True)
            for mid in sorted(self._order, key=lambda m: self._profiles[m].priority)
        ]
        disabled_items = [
            _serialize(p, enabled=False)
            for p in DEFAULT_AUTONOMOUS_MODELS
            if p.model_id not in self._profiles
        ]
        # Inclure aussi les modeles par defaut non-presents dans self._profiles
        _ = defaults_by_id
        return enabled_items + disabled_items

    @staticmethod
    def _is_provider_ready(prof: ModelProfile, router: Any | None) -> bool:
        if router is None:
            return True
        prov = router.providers.get(prof.provider)
        is_exhausted = getattr(router, "_is_provider_exhausted", None)
        if callable(is_exhausted) and is_exhausted(prof.provider):
            return False
        return prov is not None and router._is_provider_configured(prov)

    @classmethod
    def from_yaml(cls, config_dir: Path | None) -> ModelSelectionCatalog:
        if config_dir is None:
            return cls()
        models_file = config_dir / "models.yaml"
        if not models_file.exists():
            return cls()
        try:
            raw: dict[str, Any] = yaml.safe_load(models_file.read_text(encoding="utf-8")) or {}
        except Exception:
            return cls()
        pool = raw.get("autonomous_pool")
        if isinstance(pool, list) and pool:
            return cls(allowed_override=[str(item) for item in pool])
        return cls()

    @staticmethod
    def normalize_id(model_or_alias: str) -> str:
        raw = (model_or_alias or "").strip()
        key = raw.lower()
        return _ALIAS_MAP.get(key, raw)

    @property
    def allowed_models(self) -> list[str]:
        return list(self._order)

    def get(self, model_or_alias: str) -> ModelProfile | None:
        norm = self.normalize_id(model_or_alias)
        return self._profiles.get(norm)

    def is_allowed(self, model_or_alias: str) -> bool:
        return self.get(model_or_alias) is not None

    def available_profiles(self, router: Any | None = None) -> list[ModelProfile]:
        """Filtre eventuellement selon les providers effectivement configures dans le router."""
        if router is None:
            return [self._profiles[m] for m in self._order]
        out: list[ModelProfile] = [
            self._profiles[mid]
            for mid in self._order
            if self._is_provider_ready(self._profiles[mid], router)
        ]
        return out or [self._profiles[m] for m in self._order]

    def resolve_model(
        self,
        requested: str | None,
        *,
        role_profile: str = "general",
        require_vision: bool = False,
        router: Any | None = None,
    ) -> str:
        """Retourne un modele strictement dans l'allowlist et compatible avec le role/provider."""
        candidates = self.available_profiles(router)
        if require_vision:
            vision_cands = [p for p in candidates if p.supports_vision]
            if vision_cands:
                candidates = vision_cands

        if requested:
            norm = self.normalize_id(requested)
            for p in candidates:
                if p.model_id == norm:
                    return p.model_id

        if role_profile == "browser" and router is not None:
            roles_map = getattr(router, "roles", None)
            if isinstance(roles_map, dict) and "browser" in roles_map:
                configured_browser = self.normalize_id(getattr(roles_map["browser"], "model", ""))
                for p in candidates:
                    if p.model_id == configured_browser:
                        return p.model_id

        # Ordre de priorite utilisateur (1 = premier choix), mais uniquement parmi les
        # modeles competents pour la tache : un modele a plus de 2 points sous le
        # meilleur score du domaine est ecarte, meme s'il est prioritaire.
        domain = _ROLE_TO_DOMAIN.get(role_profile, "intelligence")
        non_local = [p for p in candidates if p.tier != "local_fallback"]
        pool = non_local or candidates
        best_score = max(p.domain_score(domain) for p in pool)
        floor = max(7, best_score - 2)
        qualified = [p for p in pool if p.domain_score(domain) >= floor]
        ranked_pool = qualified or pool
        best = min(
            ranked_pool,
            key=lambda p: (
                p.priority,  # ordre de preference explicite
                -p.domain_score(domain),  # a priorite egale, le meilleur sur la tache
                # a egalite de score, preferer le profil dont c'est la specialite
                0 if role_profile in p.best_for else 1,
                p.input_cost_per_1m + p.output_cost_per_1m,  # puis le moins cher
            ),
        )
        return best.model_id

    def escalation_chain(
        self,
        current_model: str,
        *,
        require_vision: bool = False,
        router: Any | None = None,
    ) -> list[str]:
        """Retourne les modeles de remplacement / escalade disponibles dans l'allowlist."""
        candidates = self.available_profiles(router)
        if require_vision:
            vision_cands = [p for p in candidates if p.supports_vision]
            if vision_cands:
                candidates = vision_cands

        norm = self.normalize_id(current_model)
        # Ne jamais retrograder vers un petit modele local lors d'une escalade tant qu'il existe du cloud
        cloud_candidates = [p for p in candidates if p.tier != "local_fallback"]
        pool = cloud_candidates or candidates
        ordered = sorted(
            pool,
            key=lambda p: (
                p.priority,
                p.input_cost_per_1m + p.output_cost_per_1m,
            ),
        )
        return [p.model_id for p in ordered if p.model_id != norm]

    def describe_for_orchestrator(self, router: Any | None = None) -> str:
        """Description compacte des modeles low-cost et de leurs scores par domaine."""
        lines = [
            "Modèles autorisés, dans l'ordre de priorité demandé (1 = essayé en premier). "
            "Un modèle à plus de 2 points sous le meilleur score du domaine est écarté pour cette tâche :"
        ]
        ordered = sorted(self.available_profiles(router), key=lambda p: p.priority)
        for p in ordered:
            vision = "vision" if p.supports_vision else "texte"
            scores_str = ""
            if p.domain_scores:
                scores_str = (
                    f" [code={p.domain_score('coding')}/10, "
                    f"agentique={p.domain_score('agentic')}/10, "
                    f"intel={p.domain_score('intelligence')}/10, "
                    f"recherche={p.domain_score('research')}/10, "
                    f"redaction={p.domain_score('writing')}/10, "
                    f"vision={p.domain_score('vision')}/10]"
                )
            prio = "hors classement" if p.priority >= 99 else f"priorité {p.priority}"
            lines.append(
                f"- `{p.model_id}` ({prio}, {p.provider}, {p.tier}, ${p.input_cost_per_1m:.3f}/${p.output_cost_per_1m:.2f} par 1M, {vision}){scores_str} : {p.strengths}"
            )
        return "\n".join(lines)
