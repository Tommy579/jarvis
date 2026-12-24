"""Presets de missions autonomes cote humain (ex: mission 'earn' pour generer 1 EUR)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from jarvis_shared.models import utc_now_iso
from jarvis_shared.rest_models import (
    GoalAutonomyScope,
    GoalCreate,
    MissionConfig,
    RevenueOracleConfig,
    RevenueProviderLiteral,
)

from .sandbox_runner import is_sandbox_ready

DEFAULT_EARN_AUTO_APPROVE_TOOLS: tuple[str, ...] = (
    "mail_send",
    "browser_upload_file",
    "create_payment_offer",
    "deploy_project",
    "register_domain",
    "pay_checkout_with_virtual_card",
)
DEFAULT_EARN_SHELL_TOOLS: tuple[str, ...] = ("write_file", "run_command")
DEFAULT_EARN_UNBLOCK_DOMAINS: tuple[str, ...] = ("stripe.com", "polar.sh")
LIVE_REVENUE_PROVIDERS: tuple[RevenueProviderLiteral, ...] = ("stripe", "polar")


def resolve_projects_root() -> Path:
    """Retourne le repertoire racine ou Jarvis cree ses projets autonomes (un sous-dossier par projet)."""
    raw = os.environ.get("JARVIS_PROJECTS_DIR", "").strip()
    if raw:
        return Path(raw).expanduser().resolve()
    return (Path.home() / "Documents" / "projets" / "jarvis-projects").resolve()


class EarnPreflightError(ValueError):
    """Erreur levee au lancement d'une mission earn quand aucun oracle financier live ne repond."""

    def __init__(
        self,
        message: str,
        *,
        missing_keys: list[str] | None = None,
        errors: list[str] | None = None,
    ) -> None:
        super().__init__(message)
        self.missing_keys = missing_keys or []
        self.errors = errors or []


async def preflight_earn(
    revenue_oracle: Any,
    *,
    target_eur: float = 1.0,
    providers: list[RevenueProviderLiteral] | None = None,
) -> tuple[list[RevenueProviderLiteral], float]:
    """Verifie qu'au moins un fournisseur financier live (Stripe ou Polar) repond avant de lancer."""
    requested: list[RevenueProviderLiteral] = list(providers or LIVE_REVENUE_PROVIDERS)
    if revenue_oracle is None:
        return requested, 0.0

    probe_cfg = RevenueOracleConfig(
        target_eur=float(target_eur),
        providers=requested,
        baseline_eur=0.0,
    )
    res = await revenue_oracle.check(probe_cfg)
    active: list[RevenueProviderLiteral] = [p for p in requested if p in (res.sources or {})]
    if not active:
        missing: list[str] = []
        errs = list(res.errors or [])
        joined = " ".join(errs)
        if "stripe" in requested and ("STRIPE_API_KEY" in joined or "stripe" not in res.sources):
            missing.append("STRIPE_API_KEY")
        if "polar" in requested and ("POLAR_ACCESS_TOKEN" in joined or "polar" not in res.sources):
            missing.append("POLAR_ACCESS_TOKEN")
        keys_str = ", ".join(missing) if missing else "STRIPE_API_KEY / POLAR_ACCESS_TOKEN"
        raise EarnPreflightError(
            f"Impossible de lancer la mission earn : aucun oracle live actif ({keys_str}). "
            "Ajoutez au moins une clé via POST /api/vault/secrets (ou .env) avant de relancer. "
            f"Details : {'; '.join(errs) if errs else 'aucune source disponible'}.",
            missing_keys=missing,
            errors=errs,
        )
    return active, float(res.total_eur)


async def build_earn_mission(
    *,
    revenue_oracle: Any = None,
    max_spend_eur: float = 0.0,
    stop_loss_usd: float | None = 15.0,
    max_wall_days: int | None = 7,
    target_eur: float = 1.0,
    tools: list[str] | None = None,
    allow_shell: bool = False,
    unblock_domains: list[str] | None = None,
    self_emails: list[str] | None = None,
    self_card_fingerprints: list[str] | None = None,
    require_payout: bool = False,
    extra_instructions: str = "",
    orchestrator_model: str | None = None,
    notify_on_finish: bool = True,
    sandbox_ready: bool | None = None,
) -> GoalCreate:
    """Construit un GoalCreate complet pour la mission autonome 'gagne 1 EUR'."""
    is_sandboxed = (
        os.environ.get("JARVIS_SANDBOXED", "").strip() == "1"
        or sandbox_ready is True
        or (sandbox_ready is None and is_sandbox_ready())
    )
    if allow_shell and not is_sandboxed:
        raise PermissionError(
            "allow_shell=True exige un environnement isole (sandbox Docker actif ou JARVIS_SANDBOXED=1)."
        )

    base_tools = tools if tools is not None else list(DEFAULT_EARN_AUTO_APPROVE_TOOLS)
    if allow_shell:
        selected_tools = list(dict.fromkeys([*base_tools, *DEFAULT_EARN_SHELL_TOOLS]))
    else:
        selected_tools = [
            t.strip() for t in base_tools if t.strip() and t.strip() not in DEFAULT_EARN_SHELL_TOOLS
        ]
    selected_domains = [
        d.strip().lower()
        for d in (unblock_domains if unblock_domains is not None else DEFAULT_EARN_UNBLOCK_DOMAINS)
        if d.strip()
    ]
    providers, baseline_eur = await preflight_earn(
        revenue_oracle,
        target_eur=float(target_eur),
        providers=list(LIVE_REVENUE_PROVIDERS),
    )

    autonomy_scope = GoalAutonomyScope(
        unblock_domains=selected_domains,
        extra_auto_approve_tools=selected_tools,
        max_spend_eur=float(max_spend_eur),
    )
    revenue_cfg = RevenueOracleConfig(
        target_eur=float(target_eur),
        providers=providers,
        baseline_eur=baseline_eur,
        since=utc_now_iso(),
        self_emails=list(self_emails or []),
        self_card_fingerprints=list(self_card_fingerprints or []),
        require_payout=bool(require_payout),
    )
    mission_cfg = MissionConfig(
        kind="earn",
        persistent=True,
        stop_loss_usd=stop_loss_usd,
        max_wall_days=max_wall_days,
        lessons=[],
    )
    per_cycle_budget = min(2.0, float(stop_loss_usd)) if stop_loss_usd is not None else 2.0
    providers_label = ", ".join(providers)

    projects_dir = resolve_projects_root()
    goal_lines = [
        f"Mission : générer au moins {target_eur:.2f} € de revenu réel vérifiable (providers actifs : {providers_label}).",
        "Règles impératives :",
        f"1. Crée et déploie une offre légitime (micro-SaaS, produit numérique, script ou service réel) via `create_payment_offer` (Stripe/Polar live) et `deploy_project` (Cloudflare/Vercel) sans jamais contourner les CGU ni faire de spam. Lorsque tu crées le dépôt/dossier d'un vrai projet à monétiser, place-le dans un sous-dossier nommé sous `{projects_dir}/<nom-du-projet>` (ex. `mon-outil`), sans jamais créer de dossier `goal_...` dedans.",
        "2. Dès qu'un mot de passe, un IBAN ou une vérification KYC est indispensable, appelle `request_secret` (ce qui met la mission en pause `waiting_user` avec `pending_secret_request`) puis utilise `{{vault:CLE}}` sans jamais manipuler de secret en clair. Pour un code OTP / 2FA ou magic link reçu par courriel, utilise `wait_for_verification_code` avec `sender_filter`.",
        "3. Si tu attends un paiement ou une conversion, appelle `sleep_goal` pour te mettre en veille asynchrone jusqu'au réveil automatique.",
        "4. Avant de pivoter, inspecte `get_funnel_metrics` pour diagnostiquer distribution vs conversion, puis appelle `pivot_strategy` pour enregistrer la leçon et le snapshot de métriques.",
        "5. Ne termine par `complete_goal` que lorsque l'oracle financier live (`stripe`, `polar`) confirme l'encaissement réel.",
    ]
    if extra_instructions.strip():
        goal_lines.append(f"Consignes complémentaires : {extra_instructions.strip()}")

    return GoalCreate(
        goal="\n".join(goal_lines),
        max_cost_usd=per_cycle_budget,
        orchestrator_model=orchestrator_model,
        notify_on_finish=notify_on_finish,
        autonomy_scope=autonomy_scope,
        revenue_oracle=revenue_cfg,
        mission_config=mission_cfg,
    )
