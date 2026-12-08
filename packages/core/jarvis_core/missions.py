"""Presets de missions autonomes cote humain (ex: mission 'earn' pour generer 1 EUR)."""

from __future__ import annotations

import os
from typing import Any, Literal

from jarvis_shared.rest_models import (
    GoalAutonomyScope,
    GoalCreate,
    MissionConfig,
    RevenueOracleConfig,
)

DEFAULT_EARN_AUTO_APPROVE_TOOLS: tuple[str, ...] = (
    "mail_send",
    "browser_upload_file",
)
DEFAULT_EARN_SHELL_TOOLS: tuple[str, ...] = ("write_file", "run_command")
DEFAULT_EARN_UNBLOCK_DOMAINS: tuple[str, ...] = ("stripe.com", "polar.sh")
LIVE_REVENUE_PROVIDERS: tuple[Literal["stripe", "polar"], ...] = ("stripe", "polar")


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
) -> GoalCreate:
    """Construit un GoalCreate complet pour la mission autonome 'gagne 1 EUR'."""
    is_sandboxed = os.environ.get("JARVIS_SANDBOXED", "").strip() == "1"
    if allow_shell and not is_sandboxed:
        raise PermissionError(
            "allow_shell=True exige un environnement isole (JARVIS_SANDBOXED=1, docker-compose.mission.yml)."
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
    providers: list[Literal["stripe", "polar", "manual_ledger"]] = list(LIVE_REVENUE_PROVIDERS)

    baseline_eur = 0.0
    if revenue_oracle is not None:
        probe_cfg = RevenueOracleConfig(
            target_eur=float(target_eur),
            providers=providers,
            baseline_eur=0.0,
        )
        res = await revenue_oracle.check(probe_cfg)
        baseline_eur = float(res.total_eur)

    autonomy_scope = GoalAutonomyScope(
        unblock_domains=selected_domains,
        extra_auto_approve_tools=selected_tools,
        max_spend_eur=float(max_spend_eur),
    )
    revenue_cfg = RevenueOracleConfig(
        target_eur=float(target_eur),
        providers=providers,
        baseline_eur=baseline_eur,
    )
    mission_cfg = MissionConfig(
        kind="earn",
        persistent=True,
        stop_loss_usd=stop_loss_usd,
        max_wall_days=max_wall_days,
        lessons=[],
    )
    per_cycle_budget = min(2.0, float(stop_loss_usd)) if stop_loss_usd is not None else 2.0

    goal_lines = [
        f"Mission : générer au moins {target_eur:.2f} € de revenu réel vérifiable (solde de départ : {baseline_eur:.2f} €).",
        "Règles impératives :",
        "1. Crée et déploie une offre légitime (micro-SaaS, produit numérique, script ou service réel) sans jamais contourner les CGU ni faire de spam.",
        "2. Dès qu'un mot de passe, un IBAN ou une vérification KYC est indispensable, appelle `request_secret` (ce qui met la mission en pause `waiting_user` avec `pending_secret_request`) puis utilise `{{vault:CLE}}` sans jamais manipuler de secret en clair.",
        "3. Si tu attends un paiement ou une conversion, appelle `sleep_goal` pour te mettre en veille asynchrone jusqu'au réveil automatique.",
        "4. Si une approche échoue, appelle `pivot_strategy` pour enregistrer la leçon et tenter une nouvelle stratégie.",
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
