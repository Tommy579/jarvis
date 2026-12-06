"""Orchestrateur metier dedie au SaaS Heartbeat, appuye sur le GoalOrchestrator de Jarvis."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from jarvis_core.integrations.heartbeat import (
    HeartbeatEnv,
    default_heartbeat_env,
    resolve_heartbeat_repo_path,
)

HeartbeatDomain = Literal["ops", "business", "engineering", "growth_support", "full_audit"]

_DOMAIN_PLAYBOOKS: dict[HeartbeatDomain, str] = {
    "ops": (
        "[PLAYBOOK OPS & MONITORING]\n"
        "1. Lance un sous-agent `heartbeat_ops` pour collecter : `heartbeat_health`, "
        "`heartbeat_ops_snapshot`, `heartbeat_list_incidents(open_only=true)` et "
        "`heartbeat_list_failed_notifications` sur l'environnement cible.\n"
        "2. Analyse la cause racine : web hors ligne, worker bloque (notifications `sending` > 10 min "
        "ou monitors en retard), pic d'echecs outbox (Telegram/Webhook/Resend) ou incidents recurrents.\n"
        "3. Si une action corrective est pertinente (`heartbeat_retry_notifications`, "
        "`heartbeat_set_monitor_paused`, `heartbeat_restart_service`), propose-la et declenche l'outil "
        "dedie (qui demandera automatiquement l'approbation humaine obligatoire dans Jarvis).\n"
        "4. Termine par un rapport concis : etat, causes racines, actions validees/proposees."
    ),
    "business": (
        "[PLAYBOOK BUSINESS & BILLING]\n"
        "1. Lance un sous-agent `heartbeat_ops` pour lire `heartbeat_business_kpis`, "
        "`heartbeat_polar_metrics` (nouveaux abonnes, commandes Polar/Portal) et `heartbeat_railway_status` "
        "(trafic/deploiements Railway), ainsi que les inscrits, "
        "repartition Free/Pro, conversion, MRR estime, comptes `past_due`/`unpaid`, `needs_review`, "
        "evenements Stripe recents).\n"
        "2. Identifie les priorites business : risques de churn (`past_due`, `canceled`), comptes "
        "retrogrades avec monitors `needs_review`, tendances d'inscription.\n"
        "3. Si une relance client est pertinente, prepare uniquement des brouillons via `mail_draft` "
        "(JAMAIS `mail_send` sans approbation humaine explicite).\n"
        "4. Produis une synthese executive chiffree et actionnable."
    ),
    "engineering": (
        "[PLAYBOOK ENGINEERING & MAINTENANCE]\n"
        "1. Le depot local Heartbeat est situe dans `{repo_path}`.\n"
        "2. Avant toute modification de code ou de schema, un sous-agent `coder` DOIT lire "
        "`{repo_path}/CONTRACTS.md` (source de verite unique du projet : schema SQL, routes API, "
        "machine a etats, quotas).\n"
        "3. Respecte la stack Astro SSR + TypeScript + Zod + Worker Node/TS + migrations SQL ordonnees.\n"
        "4. Fais verifier systematiquement toute modification par un sous-agent `verifier` executant "
        "`npm run typecheck` et `npm test` (Vitest + PGlite) dans `{repo_path}`.\n"
        "5. Ne lance JAMAIS de migration en production ni de deploiement sans approbation explicite."
    ),
    "growth_support": (
        "[PLAYBOOK SUPPORT & CROISSANCE]\n"
        "1. Pour le support : utilise `mail_search` pour recenser les demandes clients Heartbeat "
        "recentes, croise avec `heartbeat_ops_snapshot` / `heartbeat_business_kpis` si un compte ou "
        "un monitor est mentionne, et prepare des reponses en brouillon (`mail_draft`).\n"
        "2. Pour la croissance : mobilise un sous-agent `research` (veille concurrentielle, positionnement) "
        "et un sous-agent `writer` (changelogs, articles, posts, pages produit).\n"
        "3. Ne publie ni n'envoie aucun message externe sans approbation humaine."
    ),
    "full_audit": (
        "[PLAYBOOK AUDIT COMPLET 360 HEARTBEAT]\n"
        "Lance en parallele des sous-agents specialises sur les 4 axes :\n"
        "- Axe 1 (`heartbeat_ops`) : sante web/worker, incidents ouverts, outbox failed/stuck.\n"
        "- Axe 2 (`heartbeat_ops`) : KPIs business, comptes `past_due`/`needs_review`, evenements Stripe.\n"
        "- Axe 3 (`verifier`) : etat git, `npm run typecheck` et `npm test` sur `{repo_path}`.\n"
        "- Axe 4 (`research`/`writer`) : triage rapide des emails support recents (`mail_search`) si connecte.\n"
        "Consolide le tout dans un tableau de bord executif priorise (P0 critique -> P2 amelioration)."
    ),
}


def build_heartbeat_goal_prompt(
    mission: str,
    *,
    domain: HeartbeatDomain = "ops",
    env: HeartbeatEnv | None = None,
    repo_path: Path | None = None,
) -> str:
    """Construit le prompt structure remis au GoalOrchestrator pour piloter Heartbeat."""
    target_env: HeartbeatEnv = env if env in ("prod", "local") else default_heartbeat_env()
    repo = repo_path or resolve_heartbeat_repo_path()
    playbook = _DOMAIN_PLAYBOOKS[domain].format(repo_path=str(repo))

    return (
        f"[ORCHESTRATEUR SAAS HEARTBEAT | DOMAINE={domain.upper()} | ENV={target_env.upper()}]\n"
        f"Mission demandee : {mission.strip()}\n\n"
        f"{playbook}\n\n"
        "[REGLES DE SECURITE OBLIGATOIRES]\n"
        "- Diagnostic et lectures (`heartbeat_health`, `heartbeat_ops_snapshot`, "
        "`heartbeat_business_kpis`, `heartbeat_list_incidents`, `heartbeat_list_failed_notifications`) "
        "sont autonomes.\n"
        "- Toute action d'ecriture ou d'exploitation (`heartbeat_retry_notifications`, "
        "`heartbeat_set_monitor_paused`, `heartbeat_restart_service`, `mail_send`, `run_command`) "
        "est soumise a approbation humaine obligatoire : explique clairement le pourquoi et l'impact.\n"
        "- Ne divulgue jamais de cles API, tokens Supabase `service_role` ou secrets webhook."
    )


class HeartbeatOrchestrator:
    """Point d'entree metier qui lance des objectifs Heartbeat supervises sur GoalManager."""

    def __init__(self, goal_manager: Any) -> None:
        self.goal_manager = goal_manager

    def launch(
        self,
        *,
        mission: str,
        domain: HeartbeatDomain = "ops",
        env: HeartbeatEnv | None = None,
        max_cost_usd: float = 0.0,
        orchestrator_model: str | None = None,
        notify_on_finish: bool = True,
    ) -> dict[str, Any]:
        target_env: HeartbeatEnv = env if env in ("prod", "local") else default_heartbeat_env()
        goal_prompt = build_heartbeat_goal_prompt(mission, domain=domain, env=target_env)
        rec = self.goal_manager.start_goal(
            goal_text=goal_prompt,
            max_cost_usd=max_cost_usd,
            orchestrator_model=orchestrator_model,
            notify_on_finish=notify_on_finish,
        )
        return {
            "ok": True,
            "goal_id": rec.id,
            "domain": domain,
            "env": target_env,
            "status": rec.status,
            "orchestrator_model": rec.orchestrator_model,
            "max_cost_usd": rec.max_cost_usd,
            "message": (
                f"Orchestrateur Heartbeat lance (goal={rec.id}, domaine={domain}, env={target_env}). "
                "Suivi temps reel disponible dans l'onglet Objectifs ; toute action sensible "
                "demandera ton approbation."
            ),
        }
