"""Outils agent Jarvis pour diagnostiquer, piloter et orchestrer le SaaS Heartbeat."""

from __future__ import annotations

from typing import Any, Literal

from jarvis_shared.models import RiskLevel
from pydantic import BaseModel, Field

from ..agent.heartbeat_orchestrator import HeartbeatDomain, HeartbeatOrchestrator
from ..integrations.heartbeat import HeartbeatConnector, HeartbeatEnv, HeartbeatService
from .registry import ToolRegistry, ToolSpec


class HeartbeatEnvArgs(BaseModel):
    env: HeartbeatEnv | None = Field(
        default=None,
        description="Environnement cible : 'prod' ou 'local' (defaut: HEARTBEAT_DEFAULT_ENV).",
    )


class HeartbeatOpsSnapshotArgs(BaseModel):
    env: HeartbeatEnv | None = Field(
        default=None, description="Environnement cible : 'prod' ou 'local'."
    )
    hours: int = Field(
        default=24, ge=1, le=168, description="Fenetre d'observation en heures (1 a 168)."
    )


class HeartbeatBusinessKpisArgs(BaseModel):
    env: HeartbeatEnv | None = Field(
        default=None, description="Environnement cible : 'prod' ou 'local'."
    )
    days: int = Field(
        default=7, ge=1, le=90, description="Fenetre de calcul des inscrits et evenements Stripe."
    )


class HeartbeatListIncidentsArgs(BaseModel):
    env: HeartbeatEnv | None = Field(default=None, description="'prod' ou 'local'.")
    open_only: bool = Field(
        default=True, description="Si vrai, ne retourne que les incidents encore ouverts."
    )
    limit: int = Field(default=20, ge=1, le=100)


class HeartbeatListFailedNotificationsArgs(BaseModel):
    env: HeartbeatEnv | None = Field(default=None, description="'prod' ou 'local'.")
    limit: int = Field(default=20, ge=1, le=100)


class HeartbeatRetryNotificationsArgs(BaseModel):
    env: HeartbeatEnv | None = Field(default=None, description="'prod' ou 'local'.")
    notification_ids: list[str] | None = Field(
        default=None,
        description="Liste d'UUID de notifications a relancer (si vide, relance jusqu'a max_count echecs recents).",
    )
    max_count: int = Field(default=20, ge=1, le=50)
    reason: str = Field(
        min_length=1,
        max_length=500,
        description="Raison de la relance, affichee dans la demande d'approbation.",
    )


class HeartbeatSetMonitorPausedArgs(BaseModel):
    env: HeartbeatEnv | None = Field(default=None, description="'prod' ou 'local'.")
    monitor_id: str = Field(min_length=1, description="UUID du monitor Heartbeat.")
    paused: bool = Field(description="True pour mettre en pause, False pour reprendre.")
    reason: str = Field(
        min_length=1,
        max_length=500,
        description="Raison du changement d'etat, affichee dans la demande d'approbation.",
    )


class HeartbeatRestartServiceArgs(BaseModel):
    env: HeartbeatEnv | None = Field(default=None, description="'prod' ou 'local'.")
    service: HeartbeatService = Field(description="Service cible : 'web' ou 'worker'.")
    reason: str = Field(
        min_length=1,
        max_length=500,
        description="Raison du redemarrage, affichee dans la demande d'approbation.",
    )


class HeartbeatOrchestrateArgs(BaseModel):
    mission: str = Field(
        min_length=1,
        max_length=4000,
        description="Mission complete a orchestrer sur le SaaS Heartbeat.",
    )
    domain: HeartbeatDomain = Field(
        default="ops",
        description="Volet metier : ops | business | engineering | growth_support | full_audit.",
    )
    env: Literal["prod", "local"] | None = Field(
        default=None, description="Environnement cible : 'prod' ou 'local'."
    )
    max_cost_usd: float = Field(default=0.0, ge=0.0, le=50.0)
    orchestrator_model: str | None = Field(default=None)
    notify_on_finish: bool = True


class HeartbeatToolkit:
    """Enregistre les outils natifs Heartbeat (lecture autonome, actions sensibles, orchestrateur)."""

    def __init__(
        self,
        *,
        connector: HeartbeatConnector | None = None,
        orchestrator: HeartbeatOrchestrator | None = None,
    ) -> None:
        self.connector = connector or HeartbeatConnector()
        self.orchestrator = orchestrator

    async def heartbeat_health(self, args: HeartbeatEnvArgs) -> dict[str, Any]:
        return await self.connector.check_health(args.env)

    async def heartbeat_ops_snapshot(self, args: HeartbeatOpsSnapshotArgs) -> dict[str, Any]:
        return await self.connector.get_ops_snapshot(args.env, hours=args.hours)

    async def heartbeat_business_kpis(self, args: HeartbeatBusinessKpisArgs) -> dict[str, Any]:
        return await self.connector.get_business_kpis(args.env, days=args.days)

    async def heartbeat_railway_status(self, args: HeartbeatOpsSnapshotArgs) -> dict[str, Any]:
        return await self.connector.get_railway_status(args.env, hours=args.hours)

    async def heartbeat_polar_metrics(self, args: HeartbeatBusinessKpisArgs) -> dict[str, Any]:
        return await self.connector.get_polar_metrics(args.env, days=args.days)

    async def heartbeat_list_incidents(self, args: HeartbeatListIncidentsArgs) -> dict[str, Any]:
        return await self.connector.list_incidents(
            args.env, open_only=args.open_only, limit=args.limit
        )

    async def heartbeat_list_failed_notifications(
        self, args: HeartbeatListFailedNotificationsArgs
    ) -> dict[str, Any]:
        return await self.connector.list_failed_notifications(args.env, limit=args.limit)

    async def heartbeat_retry_notifications(
        self, args: HeartbeatRetryNotificationsArgs
    ) -> dict[str, Any]:
        res = await self.connector.retry_failed_notifications(
            args.env, notification_ids=args.notification_ids, max_count=args.max_count
        )
        return {**res, "reason": args.reason}

    async def heartbeat_set_monitor_paused(
        self, args: HeartbeatSetMonitorPausedArgs
    ) -> dict[str, Any]:
        res = await self.connector.set_monitor_paused(
            args.env, monitor_id=args.monitor_id, paused=args.paused
        )
        return {**res, "reason": args.reason}

    async def heartbeat_restart_service(
        self, args: HeartbeatRestartServiceArgs
    ) -> dict[str, Any]:
        res = await self.connector.restart_service(args.env, service=args.service)
        return {**res, "reason": args.reason}

    async def heartbeat_orchestrate(self, args: HeartbeatOrchestrateArgs) -> dict[str, Any]:
        if self.orchestrator is None:
            return {
                "ok": False,
                "error": "Orchestrateur Heartbeat indisponible (GoalManager non initialise).",
            }
        try:
            return self.orchestrator.launch(
                mission=args.mission,
                domain=args.domain,
                env=args.env,
                max_cost_usd=args.max_cost_usd,
                orchestrator_model=args.orchestrator_model,
                notify_on_finish=args.notify_on_finish,
            )
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def register_all(self, registry: ToolRegistry) -> None:
        specs: list[tuple[str, str, type[BaseModel], Any, RiskLevel]] = [
            (
                "heartbeat_health",
                "Verifie la sante du SaaS Heartbeat (endpoint /api/health, latence, detection worker bloque).",
                HeartbeatEnvArgs,
                self.heartbeat_health,
                RiskLevel.READ_ONLY,
            ),
            (
                "heartbeat_ops_snapshot",
                "Synthese ops Heartbeat : repartition des monitors (UP/DOWN/LATE/paused/needs_review), incidents ouverts et outbox.",
                HeartbeatOpsSnapshotArgs,
                self.heartbeat_ops_snapshot,
                RiskLevel.READ_ONLY,
            ),
            (
                "heartbeat_business_kpis",
                "KPIs business Heartbeat : inscrits, repartition Free/Pro, MRR estime, comptes past_due et evenements Stripe.",
                HeartbeatBusinessKpisArgs,
                self.heartbeat_business_kpis,
                RiskLevel.READ_ONLY,
            ),
            (
                "heartbeat_railway_status",
                "Statut Railway de Heartbeat : derniers deploiements web/worker, URLs et sante du service.",
                HeartbeatOpsSnapshotArgs,
                self.heartbeat_railway_status,
                RiskLevel.READ_ONLY,
            ),
            (
                "heartbeat_polar_metrics",
                "Metriques Polar (Portal) et abonnes Heartbeat : nouveaux abonnes, commandes recentes et revenus.",
                HeartbeatBusinessKpisArgs,
                self.heartbeat_polar_metrics,
                RiskLevel.READ_ONLY,
            ),
            (
                "heartbeat_list_incidents",
                "Liste les incidents Heartbeat ouverts ou recents avec le detail des monitors associes.",
                HeartbeatListIncidentsArgs,
                self.heartbeat_list_incidents,
                RiskLevel.READ_ONLY,
            ),
            (
                "heartbeat_list_failed_notifications",
                "Liste les notifications Heartbeat en echec (failed) ou bloquees (sending) dans l'outbox.",
                HeartbeatListFailedNotificationsArgs,
                self.heartbeat_list_failed_notifications,
                RiskLevel.READ_ONLY,
            ),
            (
                "heartbeat_retry_notifications",
                "Relance des notifications en echec dans l'outbox Heartbeat (action sensible soumise a approbation).",
                HeartbeatRetryNotificationsArgs,
                self.heartbeat_retry_notifications,
                RiskLevel.SENSITIVE,
            ),
            (
                "heartbeat_set_monitor_paused",
                "Met en pause ou reprend un monitor Heartbeat specifique (action sensible soumise a approbation).",
                HeartbeatSetMonitorPausedArgs,
                self.heartbeat_set_monitor_paused,
                RiskLevel.SENSITIVE,
            ),
            (
                "heartbeat_restart_service",
                "Redemarre le service web ou worker de Heartbeat (action sensible soumise a approbation).",
                HeartbeatRestartServiceArgs,
                self.heartbeat_restart_service,
                RiskLevel.SENSITIVE,
            ),
            (
                "heartbeat_orchestrate",
                (
                    "Lance l'orchestrateur autonome dedie au SaaS Heartbeat pour une mission multi-etapes "
                    "(domaines : ops, business, engineering, growth_support, full_audit)."
                ),
                HeartbeatOrchestrateArgs,
                self.heartbeat_orchestrate,
                RiskLevel.REVERSIBLE_WRITE,
            ),
        ]
        for name, desc, args_model, handler, risk in specs:
            registry.register(
                ToolSpec(
                    name=name,
                    description=desc,
                    handler=handler,
                    args_model=args_model,
                    risk=risk,
                    pass_model=True,
                )
            )
