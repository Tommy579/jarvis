"""Connecteur multi-environnements (prod/local) et parseur webhook pour le SaaS Heartbeat."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import os
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

import httpx

HeartbeatEnv = Literal["prod", "local"]
HeartbeatService = Literal["web", "worker"]

DEFAULT_HEARTBEAT_REPO_PATH = Path.home() / "Documents" / "projets" / "heartbeat"
DEFAULT_HTTP_TIMEOUT_S = 10.0
DEFAULT_WEBHOOK_TOLERANCE_SEC = 300
_HEX64_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_DIGITS_RE = re.compile(r"^\d+$")
_VALID_SERVICES: frozenset[str] = frozenset({"web", "worker"})


@dataclass(frozen=True)
class HeartbeatEnvConfig:
    """Configuration d'un environnement Heartbeat (prod ou local)."""

    env: HeartbeatEnv
    site_url: str
    supabase_url: str
    supabase_service_key: str
    repo_path: Path
    pro_price_eur: float = 9.0
    redeploy_webhook_url: str = ""
    redeploy_webhook_token: str = ""
    railway_token: str = ""
    railway_project_id: str = ""
    railway_service_id: str = ""
    railway_env_id: str = ""
    polar_access_token: str = ""
    polar_org_slug: str = ""
    polar_product_id: str = ""
    polar_server: str = "production"

    @property
    def has_web(self) -> bool:
        return bool(self.site_url)

    @property
    def has_supabase(self) -> bool:
        return bool(self.supabase_url and self.supabase_service_key)

    @property
    def has_railway(self) -> bool:
        return bool(self.railway_token)

    @property
    def has_polar(self) -> bool:
        return bool(self.polar_access_token or self.polar_product_id or self.polar_org_slug)

    @property
    def is_configured(self) -> bool:
        return self.has_web or self.has_supabase


def default_heartbeat_env() -> HeartbeatEnv:
    raw = os.environ.get("HEARTBEAT_DEFAULT_ENV", "prod").strip().lower()
    return "local" if raw == "local" else "prod"


def resolve_heartbeat_repo_path() -> Path:
    raw = os.environ.get("HEARTBEAT_REPO_PATH", "").strip()
    if raw:
        return Path(raw).expanduser()
    return DEFAULT_HEARTBEAT_REPO_PATH


def _read_repo_env_fallback(repo_path: Path) -> dict[str, str]:
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return {}
    env_file = repo_path / ".env"
    if not env_file.is_file():
        return {}
    try:
        from dotenv import dotenv_values

        raw = dotenv_values(env_file)
        return {str(k): str(v).strip() for k, v in raw.items() if k and v is not None}
    except Exception:
        return {}


def resolve_heartbeat_env(env: HeartbeatEnv | None = None) -> HeartbeatEnvConfig:
    """Lit la configuration d'un environnement Heartbeat depuis les variables d'environnement."""
    target: HeartbeatEnv = env if env in ("prod", "local") else default_heartbeat_env()
    prefix = "HEARTBEAT_PROD_" if target == "prod" else "HEARTBEAT_LOCAL_"
    repo_path = resolve_heartbeat_repo_path()
    repo_env = _read_repo_env_fallback(repo_path) if target == "prod" else {}

    default_url = "http://127.0.0.1:4321" if target == "local" else repo_env.get("PUBLIC_SITE_URL", "")
    site_url = os.environ.get(f"{prefix}URL", default_url).strip().rstrip("/")
    supabase_url = (
        os.environ.get(f"{prefix}SUPABASE_URL", "").strip()
        or repo_env.get("PUBLIC_SUPABASE_URL", "")
    ).rstrip("/")
    supabase_key = (
        os.environ.get(f"{prefix}SUPABASE_SERVICE_KEY", "").strip()
        or repo_env.get("SUPABASE_SERVICE_ROLE_KEY", "")
    )

    raw_price = os.environ.get("HEARTBEAT_PRO_PRICE_EUR", "9").strip()
    try:
        pro_price = max(0.0, float(raw_price))
    except ValueError:
        pro_price = 9.0

    redeploy_url = (
        os.environ.get("HEARTBEAT_PROD_REDEPLOY_WEBHOOK_URL", "").strip()
        if target == "prod"
        else ""
    )
    redeploy_token = (
        os.environ.get("HEARTBEAT_PROD_REDEPLOY_WEBHOOK_TOKEN", "").strip()
        if target == "prod"
        else ""
    )

    railway_token = (
        os.environ.get("HEARTBEAT_RAILWAY_TOKEN", "").strip()
        or os.environ.get("RAILWAY_API_TOKEN", "").strip()
        or repo_env.get("RAILWAY_API_TOKEN", "")
        or repo_env.get("RAILWAY_TOKEN", "")
    )
    railway_project_id = (
        os.environ.get("HEARTBEAT_RAILWAY_PROJECT_ID", "").strip()
        or os.environ.get("RAILWAY_PROJECT_ID", "").strip()
        or repo_env.get("RAILWAY_PROJECT_ID", "")
    )
    railway_service_id = (
        os.environ.get("HEARTBEAT_RAILWAY_SERVICE_ID", "").strip()
        or os.environ.get("RAILWAY_SERVICE_ID", "").strip()
        or repo_env.get("RAILWAY_SERVICE_ID", "")
    )
    railway_env_id = (
        os.environ.get("HEARTBEAT_RAILWAY_ENV_ID", "").strip()
        or os.environ.get("RAILWAY_ENVIRONMENT_ID", "").strip()
        or repo_env.get("RAILWAY_ENVIRONMENT_ID", "")
    )

    polar_token = (
        os.environ.get("HEARTBEAT_POLAR_ACCESS_TOKEN", "").strip()
        or os.environ.get("POLAR_ACCESS_TOKEN", "").strip()
        or repo_env.get("POLAR_ACCESS_TOKEN", "")
    )
    polar_org_slug = (
        os.environ.get("HEARTBEAT_POLAR_ORG_SLUG", "").strip()
        or os.environ.get("POLAR_ORG_SLUG", "").strip()
        or repo_env.get("POLAR_ORG_SLUG", "")
    )
    polar_product_id = (
        os.environ.get("HEARTBEAT_POLAR_PRODUCT_ID", "").strip()
        or os.environ.get("POLAR_PRODUCT_ID", "").strip()
        or repo_env.get("POLAR_PRODUCT_ID", "")
    )
    polar_server = (
        os.environ.get("HEARTBEAT_POLAR_SERVER", "").strip()
        or os.environ.get("POLAR_SERVER", "").strip()
        or repo_env.get("POLAR_SERVER", "")
        or "production"
    )

    return HeartbeatEnvConfig(
        env=target,
        site_url=site_url,
        supabase_url=supabase_url,
        supabase_service_key=supabase_key,
        repo_path=repo_path,
        pro_price_eur=pro_price,
        redeploy_webhook_url=redeploy_url,
        redeploy_webhook_token=redeploy_token,
        railway_token=railway_token,
        railway_project_id=railway_project_id,
        railway_service_id=railway_service_id,
        railway_env_id=railway_env_id,
        polar_access_token=polar_token,
        polar_org_slug=polar_org_slug,
        polar_product_id=polar_product_id,
        polar_server=polar_server,
    )


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _validate_uuid(value: str) -> str:
    """Valide un UUID pour eviter toute injection dans les filtres PostgREST."""
    return str(UUID(str(value).strip()))


def _postgrest_headers(service_key: str, *, prefer: str | None = None) -> dict[str, str]:
    headers = {
        "apikey": service_key,
        "Authorization": f"Bearer {service_key}",
        "Accept": "application/json",
    }
    if prefer:
        headers["Prefer"] = prefer
    return headers


class HeartbeatConnector:
    """Client asynchrone de diagnostic et d'operations controlees pour Heartbeat."""

    def __init__(
        self,
        *,
        client: httpx.AsyncClient | None = None,
        timeout_s: float = DEFAULT_HTTP_TIMEOUT_S,
    ) -> None:
        self._injected_client = client
        self._timeout_s = timeout_s

    def _get_client(self) -> tuple[httpx.AsyncClient, bool]:
        if self._injected_client is not None:
            return self._injected_client, False
        return httpx.AsyncClient(timeout=self._timeout_s, follow_redirects=False), True

    async def _pg_get(
        self,
        cfg: HeartbeatEnvConfig,
        table: str,
        params: dict[str, str],
    ) -> list[dict[str, Any]]:
        if not cfg.has_supabase:
            raise RuntimeError(
                f"Supabase non configure pour l'environnement '{cfg.env}' "
                f"(definir HEARTBEAT_{cfg.env.upper()}_SUPABASE_URL et _SUPABASE_SERVICE_KEY)."
            )
        url = f"{cfg.supabase_url}/rest/v1/{table}"
        client, should_close = self._get_client()
        try:
            resp = await client.get(
                url,
                params=params,
                headers=_postgrest_headers(cfg.supabase_service_key),
            )
            resp.raise_for_status()
            data = resp.json()
            return data if isinstance(data, list) else []
        finally:
            if should_close:
                await client.aclose()

    async def get_railway_status(
        self,
        env: HeartbeatEnv | None = None,
        *,
        hours: int = 24,
    ) -> dict[str, Any]:
        """Lit le statut Railway (deploiements, trafic HTTP, metriques) et la sonde web."""
        cfg = resolve_heartbeat_env(env)
        health = await self.check_health(cfg.env)
        if not cfg.has_railway:
            return {
                "ok": bool(health.get("ok")),
                "env": cfg.env,
                "railway_configured": False,
                "site_url": cfg.site_url or None,
                "health": health,
                "note": "Definir HEARTBEAT_RAILWAY_TOKEN dans .env pour les metriques Railway.",
            }

        client, should_close = self._get_client()
        try:
            # 1. Tente d'abord un Project-Access-Token (qui connait directement projectId/environmentId)
            pt_resp = await client.post(
                "https://backboard.railway.app/graphql/v2",
                headers={
                    "Project-Access-Token": cfg.railway_token,
                    "Content-Type": "application/json",
                },
                json={"query": "{ projectToken { projectId environmentId } }"},
            )
            pt_data = (pt_resp.json() or {}).get("data") or {}
            pt_info = pt_data.get("projectToken")
            if isinstance(pt_info, dict) and pt_info.get("projectId"):
                headers = {
                    "Project-Access-Token": cfg.railway_token,
                    "Content-Type": "application/json",
                }
                project_id = str(pt_info["projectId"])
                env_id = str(pt_info.get("environmentId") or cfg.railway_env_id or "")
            else:
                headers = {
                    "Authorization": f"Bearer {cfg.railway_token}",
                    "Content-Type": "application/json",
                }
                project_id = cfg.railway_project_id
                env_id = cfg.railway_env_id

            if not project_id:
                return {
                    "ok": False,
                    "env": cfg.env,
                    "railway_configured": True,
                    "error": "HEARTBEAT_RAILWAY_PROJECT_ID manquant pour ce token compte Railway.",
                    "health": health,
                }

            gql = """
            query($projectId: String!, $envId: String) {
              project(id: $projectId) {
                id
                name
                services {
                  edges {
                    node {
                      id
                      name
                    }
                  }
                }
              }
              deployments(first: 10, input: { projectId: $projectId, environmentId: $envId }) {
                edges {
                  node {
                    id
                    status
                    createdAt
                    serviceId
                    staticUrl
                  }
                }
              }
            }
            """
            resp = await client.post(
                "https://backboard.railway.app/graphql/v2",
                headers=headers,
                json={
                    "query": gql,
                    "variables": {"projectId": project_id, "envId": env_id or None},
                },
            )
            resp.raise_for_status()
            payload = resp.json()
            if payload.get("errors") and not (payload.get("data") or {}).get("project"):
                return {
                    "ok": False,
                    "env": cfg.env,
                    "railway_configured": True,
                    "error": str(payload["errors"][0].get("message") or payload["errors"]),
                    "health": health,
                }
            data = payload.get("data") or {}
            proj = data.get("project") or {}
            deps_by_service: dict[str, list[dict[str, Any]]] = {}
            for edge in (data.get("deployments") or {}).get("edges") or []:
                dnode = edge.get("node") or {}
                sid = str(dnode.get("serviceId") or "")
                deps_by_service.setdefault(sid, []).append(dnode)

            services: list[dict[str, Any]] = []
            for edge in (proj.get("services") or {}).get("edges") or []:
                snode = edge.get("node") or {}
                sid = str(snode.get("id") or "")
                services.append(
                    {
                        "id": sid,
                        "name": snode.get("name"),
                        "latest_deployments": deps_by_service.get(sid, [])[:3],
                    }
                )
            return {
                "ok": True,
                "env": cfg.env,
                "railway_configured": True,
                "project": {"id": proj.get("id"), "name": proj.get("name")},
                "environment_id": env_id or None,
                "services": services,
                "health": health,
                "window_hours": hours,
            }
        except Exception as exc:
            return {
                "ok": False,
                "env": cfg.env,
                "railway_configured": True,
                "error": str(exc),
                "health": health,
            }
        finally:
            if should_close:
                await client.aclose()

    async def get_polar_metrics(
        self,
        env: HeartbeatEnv | None = None,
        *,
        days: int = 7,
    ) -> dict[str, Any]:
        """Lit les abonnes, commandes et revenus Polar (Portal) + Supabase."""
        cfg = resolve_heartbeat_env(env)
        kpis = await self.get_business_kpis(cfg.env, days=days)
        base_out: dict[str, Any] = {
            "ok": bool(kpis.get("ok")) or bool(cfg.polar_access_token),
            "env": cfg.env,
            "polar_configured": cfg.has_polar,
            "polar_api_configured": bool(cfg.polar_access_token),
            "polar_org_slug": cfg.polar_org_slug or None,
            "polar_product_id": cfg.polar_product_id or None,
            "supabase_kpis": kpis,
        }
        if not cfg.polar_access_token:
            return base_out

        api_base = (
            "https://sandbox-api.polar.sh/v1"
            if cfg.polar_server == "sandbox"
            else "https://api.polar.sh/v1"
        )
        headers = {"Authorization": f"Bearer {cfg.polar_access_token}"}
        client, should_close = self._get_client()
        try:
            subs_resp, orders_resp = await asyncio.gather(
                client.get(f"{api_base}/subscriptions/", headers=headers, params={"limit": 100}),
                client.get(f"{api_base}/orders/", headers=headers, params={"limit": 100}),
            )
            subs_resp.raise_for_status()
            orders_resp.raise_for_status()
            subs_items = (subs_resp.json() or {}).get("items") or []
            orders_items = (orders_resp.json() or {}).get("items") or []

            cutoff = _iso_utc(_utc_now() - timedelta(days=max(1, days)))
            active_subs = [s for s in subs_items if s.get("status") in ("active", "trialing")]
            new_subs = [s for s in subs_items if str(s.get("created_at") or "") >= cutoff]
            recent_orders = [o for o in orders_items if str(o.get("created_at") or "") >= cutoff]
            revenue_cents = sum(int(o.get("total_amount") or o.get("amount") or 0) for o in recent_orders)

            base_out["polar"] = {
                "total_subscriptions": len(subs_items),
                "active_subscriptions": len(active_subs),
                "new_subscriptions_window": len(new_subs),
                "recent_orders_count": len(recent_orders),
                "recent_revenue_eur": round(revenue_cents / 100.0, 2),
                "latest_orders": [
                    {
                        "id": o.get("id"),
                        "created_at": o.get("created_at"),
                        "amount_eur": round(int(o.get("total_amount") or o.get("amount") or 0) / 100.0, 2),
                        "status": o.get("status"),
                    }
                    for o in recent_orders[:5]
                ],
            }
            base_out["ok"] = True
            return base_out
        except Exception as exc:
            base_out["polar_error"] = str(exc)
            return base_out
        finally:
            if should_close:
                await client.aclose()

    async def _pg_patch(
        self,
        cfg: HeartbeatEnvConfig,
        table: str,
        params: dict[str, str],
        payload: dict[str, Any],
    ) -> list[dict[str, Any]]:
        if not cfg.has_supabase:
            raise RuntimeError(
                f"Supabase non configure pour l'environnement '{cfg.env}' "
                f"(definir HEARTBEAT_{cfg.env.upper()}_SUPABASE_URL et _SUPABASE_SERVICE_KEY)."
            )
        url = f"{cfg.supabase_url}/rest/v1/{table}"
        client, should_close = self._get_client()
        try:
            resp = await client.patch(
                url,
                params=params,
                json=payload,
                headers={
                    **_postgrest_headers(cfg.supabase_service_key, prefer="return=representation"),
                    "Content-Type": "application/json",
                },
            )
            resp.raise_for_status()
            data = resp.json()
            return data if isinstance(data, list) else []
        finally:
            if should_close:
                await client.aclose()

    async def get_railway_status(
        self,
        env: HeartbeatEnv | None = None,
        *,
        hours: int = 24,
    ) -> dict[str, Any]:
        """Lit le statut Railway (deploiements, trafic HTTP, metriques) et la sonde web."""
        cfg = resolve_heartbeat_env(env)
        health = await self.check_health(cfg.env)
        if not cfg.has_railway:
            return {
                "ok": bool(health.get("ok")),
                "env": cfg.env,
                "railway_configured": False,
                "site_url": cfg.site_url or None,
                "health": health,
                "note": "Definir HEARTBEAT_RAILWAY_TOKEN dans .env pour les metriques Railway.",
            }

        client, should_close = self._get_client()
        try:
            # 1. Tente d'abord un Project-Access-Token (qui connait directement projectId/environmentId)
            pt_resp = await client.post(
                "https://backboard.railway.app/graphql/v2",
                headers={
                    "Project-Access-Token": cfg.railway_token,
                    "Content-Type": "application/json",
                },
                json={"query": "{ projectToken { projectId environmentId } }"},
            )
            pt_data = (pt_resp.json() or {}).get("data") or {}
            pt_info = pt_data.get("projectToken")
            if isinstance(pt_info, dict) and pt_info.get("projectId"):
                headers = {
                    "Project-Access-Token": cfg.railway_token,
                    "Content-Type": "application/json",
                }
                project_id = str(pt_info["projectId"])
                env_id = str(pt_info.get("environmentId") or cfg.railway_env_id or "")
            else:
                headers = {
                    "Authorization": f"Bearer {cfg.railway_token}",
                    "Content-Type": "application/json",
                }
                project_id = cfg.railway_project_id
                env_id = cfg.railway_env_id

            if not project_id:
                return {
                    "ok": False,
                    "env": cfg.env,
                    "railway_configured": True,
                    "error": "HEARTBEAT_RAILWAY_PROJECT_ID manquant pour ce token compte Railway.",
                    "health": health,
                }

            gql = """
            query($projectId: String!, $envId: String) {
              project(id: $projectId) {
                id
                name
                services {
                  edges {
                    node {
                      id
                      name
                    }
                  }
                }
              }
              deployments(first: 10, input: { projectId: $projectId, environmentId: $envId }) {
                edges {
                  node {
                    id
                    status
                    createdAt
                    serviceId
                    staticUrl
                  }
                }
              }
            }
            """
            resp = await client.post(
                "https://backboard.railway.app/graphql/v2",
                headers=headers,
                json={
                    "query": gql,
                    "variables": {"projectId": project_id, "envId": env_id or None},
                },
            )
            resp.raise_for_status()
            payload = resp.json()
            if payload.get("errors") and not (payload.get("data") or {}).get("project"):
                return {
                    "ok": False,
                    "env": cfg.env,
                    "railway_configured": True,
                    "error": str(payload["errors"][0].get("message") or payload["errors"]),
                    "health": health,
                }
            data = payload.get("data") or {}
            proj = data.get("project") or {}
            deps_by_service: dict[str, list[dict[str, Any]]] = {}
            for edge in (data.get("deployments") or {}).get("edges") or []:
                dnode = edge.get("node") or {}
                sid = str(dnode.get("serviceId") or "")
                deps_by_service.setdefault(sid, []).append(dnode)

            services: list[dict[str, Any]] = []
            for edge in (proj.get("services") or {}).get("edges") or []:
                snode = edge.get("node") or {}
                sid = str(snode.get("id") or "")
                services.append(
                    {
                        "id": sid,
                        "name": snode.get("name"),
                        "latest_deployments": deps_by_service.get(sid, [])[:3],
                    }
                )
            return {
                "ok": True,
                "env": cfg.env,
                "railway_configured": True,
                "project": {"id": proj.get("id"), "name": proj.get("name")},
                "environment_id": env_id or None,
                "services": services,
                "health": health,
                "window_hours": hours,
            }
        except Exception as exc:
            return {
                "ok": False,
                "env": cfg.env,
                "railway_configured": True,
                "error": str(exc),
                "health": health,
            }
        finally:
            if should_close:
                await client.aclose()

    async def get_polar_metrics(
        self,
        env: HeartbeatEnv | None = None,
        *,
        days: int = 7,
    ) -> dict[str, Any]:
        """Lit les abonnes, commandes et revenus Polar (Portal) + Supabase."""
        cfg = resolve_heartbeat_env(env)
        kpis = await self.get_business_kpis(cfg.env, days=days)
        base_out: dict[str, Any] = {
            "ok": bool(kpis.get("ok")) or bool(cfg.polar_access_token),
            "env": cfg.env,
            "polar_configured": cfg.has_polar,
            "polar_api_configured": bool(cfg.polar_access_token),
            "polar_org_slug": cfg.polar_org_slug or None,
            "polar_product_id": cfg.polar_product_id or None,
            "supabase_kpis": kpis,
        }
        if not cfg.polar_access_token:
            return base_out

        api_base = (
            "https://sandbox-api.polar.sh/v1"
            if cfg.polar_server == "sandbox"
            else "https://api.polar.sh/v1"
        )
        headers = {"Authorization": f"Bearer {cfg.polar_access_token}"}
        client, should_close = self._get_client()
        try:
            subs_resp, orders_resp = await asyncio.gather(
                client.get(f"{api_base}/subscriptions/", headers=headers, params={"limit": 100}),
                client.get(f"{api_base}/orders/", headers=headers, params={"limit": 100}),
            )
            subs_resp.raise_for_status()
            orders_resp.raise_for_status()
            subs_items = (subs_resp.json() or {}).get("items") or []
            orders_items = (orders_resp.json() or {}).get("items") or []

            cutoff = _iso_utc(_utc_now() - timedelta(days=max(1, days)))
            active_subs = [s for s in subs_items if s.get("status") in ("active", "trialing")]
            new_subs = [s for s in subs_items if str(s.get("created_at") or "") >= cutoff]
            recent_orders = [o for o in orders_items if str(o.get("created_at") or "") >= cutoff]
            revenue_cents = sum(int(o.get("total_amount") or o.get("amount") or 0) for o in recent_orders)

            base_out["polar"] = {
                "total_subscriptions": len(subs_items),
                "active_subscriptions": len(active_subs),
                "new_subscriptions_window": len(new_subs),
                "recent_orders_count": len(recent_orders),
                "recent_revenue_eur": round(revenue_cents / 100.0, 2),
                "latest_orders": [
                    {
                        "id": o.get("id"),
                        "created_at": o.get("created_at"),
                        "amount_eur": round(int(o.get("total_amount") or o.get("amount") or 0) / 100.0, 2),
                        "status": o.get("status"),
                    }
                    for o in recent_orders[:5]
                ],
            }
            base_out["ok"] = True
            return base_out
        except Exception as exc:
            base_out["polar_error"] = str(exc)
            return base_out
        finally:
            if should_close:
                await client.aclose()

    async def check_health(self, env: HeartbeatEnv | None = None) -> dict[str, Any]:
        """Verifie la sante de l'application web (/api/health), de Supabase et du worker."""
        cfg = resolve_heartbeat_env(env)
        if not cfg.is_configured:
            return {
                "ok": False,
                "env": cfg.env,
                "configured": False,
                "error": f"Environnement Heartbeat '{cfg.env}' non configure dans .env.",
            }

        web_status: dict[str, Any] = {"checked": False}
        if cfg.has_web:
            client, should_close = self._get_client()
            t0 = time.monotonic()
            try:
                resp = await client.get(f"{cfg.site_url}/api/health")
                latency_ms = int((time.monotonic() - t0) * 1000)
                body = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}
                web_ok = resp.status_code == 200 and bool(body.get("ok", True))
                web_status = {
                    "checked": True,
                    "ok": web_ok,
                    "status_code": resp.status_code,
                    "latency_ms": latency_ms,
                    "version": body.get("version"),
                    "url": cfg.site_url,
                }
            except Exception as exc:
                web_status = {
                    "checked": True,
                    "ok": False,
                    "url": cfg.site_url,
                    "error": str(exc),
                }
            finally:
                if should_close:
                    await client.aclose()

        worker_status: dict[str, Any] = {"checked": False}
        db_ok = True
        if cfg.has_supabase:
            now = _utc_now()
            stuck_cutoff = _iso_utc(now - timedelta(minutes=10))
            overdue_cutoff = _iso_utc(now - timedelta(minutes=3))
            try:
                stuck_sending = await self._pg_get(
                    cfg,
                    "notifications",
                    {
                        "select": "id,claimed_at",
                        "status": "eq.sending",
                        "claimed_at": f"lt.{stuck_cutoff}",
                        "limit": "20",
                    },
                )
                overdue_monitors = await self._pg_get(
                    cfg,
                    "monitors",
                    {
                        "select": "id,name,state,next_due_at",
                        "paused": "eq.false",
                        "state": "neq.PENDING",
                        "next_due_at": f"lt.{overdue_cutoff}",
                        "limit": "20",
                    },
                )
                failed_notifs = await self._pg_get(
                    cfg,
                    "notifications",
                    {
                        "select": "id",
                        "status": "eq.failed",
                        "limit": "50",
                    },
                )
                stalled = len(stuck_sending) > 0
                worker_status = {
                    "checked": True,
                    "ok": not stalled,
                    "stalled": stalled,
                    "stuck_sending_count": len(stuck_sending),
                    "overdue_monitors_count": len(overdue_monitors),
                    "failed_notifications_count": len(failed_notifs),
                }
            except Exception as exc:
                db_ok = False
                worker_status = {"checked": True, "ok": False, "error": str(exc)}

        overall_ok = (
            (not web_status["checked"] or bool(web_status.get("ok")))
            and db_ok
            and (not worker_status["checked"] or bool(worker_status.get("ok")))
        )
        return {
            "ok": overall_ok,
            "env": cfg.env,
            "configured": True,
            "checked_at": _iso_utc(_utc_now()),
            "web": web_status,
            "worker": worker_status,
        }

    async def get_ops_snapshot(
        self,
        env: HeartbeatEnv | None = None,
        *,
        hours: int = 24,
    ) -> dict[str, Any]:
        """Synthese ops : repartition des monitors, incidents ouverts/recents et outbox."""
        cfg = resolve_heartbeat_env(env)
        if not cfg.has_supabase:
            return {
                "ok": False,
                "env": cfg.env,
                "error": f"Supabase non configure pour '{cfg.env}'.",
            }

        since_iso = _iso_utc(_utc_now() - timedelta(hours=max(1, hours)))
        try:
            monitors, open_incidents, recent_incidents, recent_notifs = await asyncio.gather(
                self._pg_get(
                    cfg,
                    "monitors",
                    {
                        "select": "id,name,slug,kind,state,paused,needs_review,consecutive_failures,last_ping_at,next_due_at",
                        "limit": "1000",
                    },
                ),
                self._pg_get(
                    cfg,
                    "incidents",
                    {
                        "select": "id,monitor_id,kind,started_at,cause,notified_at",
                        "resolved_at": "is.null",
                        "order": "started_at.desc",
                        "limit": "50",
                    },
                ),
                self._pg_get(
                    cfg,
                    "incidents",
                    {
                        "select": "id,kind,started_at,resolved_at,duration_sec,cause",
                        "started_at": f"gte.{since_iso}",
                        "order": "started_at.desc",
                        "limit": "200",
                    },
                ),
                self._pg_get(
                    cfg,
                    "notifications",
                    {
                        "select": "id,kind,status,attempts,last_error,created_at,claimed_at",
                        "created_at": f"gte.{since_iso}",
                        "order": "created_at.desc",
                        "limit": "500",
                    },
                ),
            )
        except Exception as exc:
            return {"ok": False, "env": cfg.env, "error": str(exc)}

        by_state = {"PENDING": 0, "UP": 0, "LATE": 0, "DOWN": 0}
        paused_count = 0
        needs_review_count = 0
        degraded_monitors: list[dict[str, Any]] = []
        for m in monitors:
            st = str(m.get("state") or "PENDING")
            by_state[st] = by_state.get(st, 0) + 1
            if m.get("paused"):
                paused_count += 1
            if m.get("needs_review"):
                needs_review_count += 1
            if st in ("DOWN", "LATE") and not m.get("paused"):
                degraded_monitors.append(
                    {
                        "id": m.get("id"),
                        "name": m.get("name"),
                        "slug": m.get("slug"),
                        "state": st,
                        "consecutive_failures": m.get("consecutive_failures", 0),
                    }
                )

        outbox = {"pending": 0, "sending": 0, "sent": 0, "failed": 0, "skipped": 0}
        for n in recent_notifs:
            st = str(n.get("status") or "pending")
            outbox[st] = outbox.get(st, 0) + 1

        resolved_durations = [
            int(inc["duration_sec"])
            for inc in recent_incidents
            if isinstance(inc.get("duration_sec"), (int, float))
        ]
        avg_mttr_sec = (
            round(sum(resolved_durations) / len(resolved_durations), 1)
            if resolved_durations
            else None
        )

        return {
            "ok": True,
            "env": cfg.env,
            "window_hours": hours,
            "monitors": {
                "total": len(monitors),
                "by_state": by_state,
                "paused": paused_count,
                "needs_review": needs_review_count,
                "degraded": degraded_monitors[:15],
            },
            "incidents": {
                "open_count": len(open_incidents),
                "recent_count": len(recent_incidents),
                "avg_mttr_sec": avg_mttr_sec,
                "open": open_incidents[:15],
            },
            "notifications_outbox": outbox,
        }

    async def get_business_kpis(
        self,
        env: HeartbeatEnv | None = None,
        *,
        days: int = 7,
    ) -> dict[str, Any]:
        """Indicateurs SaaS : inscrits, Free/Pro, statuts Stripe, past_due, MRR estime."""
        cfg = resolve_heartbeat_env(env)
        if not cfg.has_supabase:
            return {
                "ok": False,
                "env": cfg.env,
                "error": f"Supabase non configure pour '{cfg.env}'.",
            }

        now = _utc_now()
        since_days_iso = _iso_utc(now - timedelta(days=max(1, days)))
        since_24h_iso = _iso_utc(now - timedelta(hours=24))
        try:
            profiles, billing_events, needs_review_monitors = await asyncio.gather(
                self._pg_get(
                    cfg,
                    "users_profiles",
                    {
                        "select": "id,email,plan,subscription_status,current_period_end,created_at",
                        "limit": "2000",
                    },
                ),
                self._pg_get(
                    cfg,
                    "billing_events",
                    {
                        "select": "event_id,event_type,user_id,received_at",
                        "received_at": f"gte.{since_days_iso}",
                        "order": "received_at.desc",
                        "limit": "100",
                    },
                ),
                self._pg_get(
                    cfg,
                    "monitors",
                    {
                        "select": "id,user_id,name,needs_review_reason",
                        "needs_review": "eq.true",
                        "limit": "100",
                    },
                ),
            )
        except Exception as exc:
            return {"ok": False, "env": cfg.env, "error": str(exc)}

        by_plan = {"free": 0, "pro": 0}
        by_sub_status: dict[str, int] = {}
        active_pro_count = 0
        new_24h = 0
        new_window = 0
        at_risk_accounts: list[dict[str, Any]] = []

        for p in profiles:
            plan = str(p.get("plan") or "free")
            sub_status = str(p.get("subscription_status") or "inactive")
            by_plan[plan] = by_plan.get(plan, 0) + 1
            by_sub_status[sub_status] = by_sub_status.get(sub_status, 0) + 1

            if plan == "pro" and sub_status in ("active", "trialing"):
                active_pro_count += 1
            if sub_status in ("past_due", "unpaid"):
                at_risk_accounts.append(
                    {
                        "user_id": p.get("id"),
                        "email": p.get("email"),
                        "subscription_status": sub_status,
                        "current_period_end": p.get("current_period_end"),
                    }
                )
            created_at = str(p.get("created_at") or "")
            if created_at >= since_days_iso:
                new_window += 1
            if created_at >= since_24h_iso:
                new_24h += 1

        event_counts: dict[str, int] = {}
        for ev in billing_events:
            et = str(ev.get("event_type") or "unknown")
            event_counts[et] = event_counts.get(et, 0) + 1

        total_users = len(profiles)
        conversion_pct = round((active_pro_count / total_users) * 100, 2) if total_users else 0.0
        estimated_mrr_eur = round(active_pro_count * cfg.pro_price_eur, 2)

        return {
            "ok": True,
            "env": cfg.env,
            "window_days": days,
            "users": {
                "total": total_users,
                "new_24h": new_24h,
                f"new_{days}d": new_window,
                "by_plan": by_plan,
                "by_subscription_status": by_sub_status,
                "active_pro": active_pro_count,
                "conversion_pct": conversion_pct,
                "estimated_mrr_eur": estimated_mrr_eur,
                "pro_price_eur": cfg.pro_price_eur,
            },
            "at_risk_accounts": at_risk_accounts[:20],
            "needs_review_monitors_count": len(needs_review_monitors),
            "billing_events": {
                "total": len(billing_events),
                "by_type": event_counts,
                "recent": billing_events[:15],
            },
        }

    async def list_incidents(
        self,
        env: HeartbeatEnv | None = None,
        *,
        open_only: bool = True,
        limit: int = 20,
    ) -> dict[str, Any]:
        cfg = resolve_heartbeat_env(env)
        if not cfg.has_supabase:
            return {"ok": False, "env": cfg.env, "error": f"Supabase non configure pour '{cfg.env}'."}
        params: dict[str, str] = {
            "select": "id,monitor_id,kind,started_at,resolved_at,duration_sec,cause,notified_at,recovery_notified_at,monitors(name,slug,kind,state)",
            "order": "started_at.desc",
            "limit": str(max(1, min(limit, 100))),
        }
        if open_only:
            params["resolved_at"] = "is.null"
        try:
            rows = await self._pg_get(cfg, "incidents", params)
            return {"ok": True, "env": cfg.env, "count": len(rows), "incidents": rows}
        except Exception as exc:
            return {"ok": False, "env": cfg.env, "error": str(exc)}

    async def list_failed_notifications(
        self,
        env: HeartbeatEnv | None = None,
        *,
        limit: int = 20,
    ) -> dict[str, Any]:
        cfg = resolve_heartbeat_env(env)
        if not cfg.has_supabase:
            return {"ok": False, "env": cfg.env, "error": f"Supabase non configure pour '{cfg.env}'."}
        params = {
            "select": "id,monitor_id,incident_id,kind,status,attempts,last_error,next_attempt_at,claimed_at,created_at",
            "status": "in.(failed,sending)",
            "order": "created_at.desc",
            "limit": str(max(1, min(limit, 100))),
        }
        try:
            rows = await self._pg_get(cfg, "notifications", params)
            return {"ok": True, "env": cfg.env, "count": len(rows), "notifications": rows}
        except Exception as exc:
            return {"ok": False, "env": cfg.env, "error": str(exc)}

    async def retry_failed_notifications(
        self,
        env: HeartbeatEnv | None = None,
        *,
        notification_ids: list[str] | None = None,
        max_count: int = 20,
    ) -> dict[str, Any]:
        """Remet des notifications en echec a l'etat pending pour un nouvel envoi par le worker."""
        cfg = resolve_heartbeat_env(env)
        if not cfg.has_supabase:
            return {"ok": False, "env": cfg.env, "error": f"Supabase non configure pour '{cfg.env}'."}

        try:
            if notification_ids:
                safe_ids = [_validate_uuid(nid) for nid in notification_ids[:max_count]]
            else:
                failed = await self._pg_get(
                    cfg,
                    "notifications",
                    {
                        "select": "id",
                        "status": "eq.failed",
                        "order": "created_at.desc",
                        "limit": str(max(1, min(max_count, 50))),
                    },
                )
                safe_ids = [_validate_uuid(row["id"]) for row in failed if row.get("id")]

            if not safe_ids:
                return {"ok": True, "env": cfg.env, "retried_count": 0, "notification_ids": []}

            updated = await self._pg_patch(
                cfg,
                "notifications",
                {
                    "id": f"in.({','.join(safe_ids)})",
                    "status": "eq.failed",
                },
                {
                    "status": "pending",
                    "attempts": 0,
                    "next_attempt_at": _iso_utc(_utc_now()),
                    "last_error": None,
                    "claimed_at": None,
                },
            )
            return {
                "ok": True,
                "env": cfg.env,
                "retried_count": len(updated),
                "notification_ids": [r.get("id") for r in updated],
            }
        except Exception as exc:
            return {"ok": False, "env": cfg.env, "error": str(exc)}

    async def set_monitor_paused(
        self,
        env: HeartbeatEnv | None = None,
        *,
        monitor_id: str,
        paused: bool,
    ) -> dict[str, Any]:
        """Met en pause ou reprend un monitor Heartbeat."""
        cfg = resolve_heartbeat_env(env)
        if not cfg.has_supabase:
            return {"ok": False, "env": cfg.env, "error": f"Supabase non configure pour '{cfg.env}'."}
        try:
            safe_id = _validate_uuid(monitor_id)
            updated = await self._pg_patch(
                cfg,
                "monitors",
                {"id": f"eq.{safe_id}"},
                {"paused": bool(paused)},
            )
            if not updated:
                return {"ok": False, "env": cfg.env, "error": f"Monitor '{safe_id}' introuvable."}
            row = updated[0]
            return {
                "ok": True,
                "env": cfg.env,
                "monitor": {
                    "id": row.get("id"),
                    "name": row.get("name"),
                    "paused": row.get("paused"),
                    "state": row.get("state"),
                },
            }
        except Exception as exc:
            return {"ok": False, "env": cfg.env, "error": str(exc)}

    async def restart_service(
        self,
        env: HeartbeatEnv | None = None,
        *,
        service: HeartbeatService,
    ) -> dict[str, Any]:
        """Redemarre un service Heartbeat (docker compose en local, webhook redeploy en prod)."""
        if service not in _VALID_SERVICES:
            return {"ok": False, "error": f"Service invalide: {service}"}
        cfg = resolve_heartbeat_env(env)

        if cfg.env == "local":
            if not cfg.repo_path.is_dir():
                return {
                    "ok": False,
                    "env": "local",
                    "error": f"Dossier Heartbeat introuvable: {cfg.repo_path}",
                }
            proc = await asyncio.create_subprocess_exec(
                "docker",
                "compose",
                "restart",
                service,
                cwd=str(cfg.repo_path),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            try:
                stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=45.0)
            except asyncio.TimeoutError:
                proc.kill()
                return {
                    "ok": False,
                    "env": "local",
                    "service": service,
                    "error": "Timeout lors du redemarrage docker compose (45 s).",
                }
            out = stdout_b.decode("utf-8", errors="replace").strip()
            err = stderr_b.decode("utf-8", errors="replace").strip()
            return {
                "ok": proc.returncode == 0,
                "env": "local",
                "service": service,
                "returncode": proc.returncode,
                "stdout": out[:1000],
                "stderr": err[:1000],
            }

        # Environnement prod : webhook de redeploy optionnel (Coolify / Railway / Render)
        if not cfg.redeploy_webhook_url:
            return {
                "ok": False,
                "env": "prod",
                "service": service,
                "error": (
                    "Aucun webhook de redeploy prod configure "
                    "(definir HEARTBEAT_PROD_REDEPLOY_WEBHOOK_URL dans .env)."
                ),
            }
        headers = {"Content-Type": "application/json"}
        if cfg.redeploy_webhook_token:
            headers["Authorization"] = f"Bearer {cfg.redeploy_webhook_token}"
        client, should_close = self._get_client()
        try:
            resp = await client.post(
                cfg.redeploy_webhook_url,
                headers=headers,
                json={"service": service, "source": "jarvis"},
            )
            return {
                "ok": 200 <= resp.status_code < 300,
                "env": "prod",
                "service": service,
                "status_code": resp.status_code,
            }
        except Exception as exc:
            return {"ok": False, "env": "prod", "service": service, "error": str(exc)}
        finally:
            if should_close:
                await client.aclose()

    async def get_railway_status(
        self,
        env: HeartbeatEnv | None = None,
        *,
        hours: int = 24,
    ) -> dict[str, Any]:
        """Lit le statut Railway (deploiements, trafic HTTP, metriques) et la sonde web."""
        cfg = resolve_heartbeat_env(env)
        health = await self.check_health(cfg.env)
        if not cfg.has_railway:
            return {
                "ok": bool(health.get("ok")),
                "env": cfg.env,
                "railway_configured": False,
                "site_url": cfg.site_url or None,
                "health": health,
                "note": "Definir HEARTBEAT_RAILWAY_TOKEN dans .env pour les metriques Railway.",
            }

        client, should_close = self._get_client()
        try:
            # 1. Tente d'abord un Project-Access-Token (qui connait directement projectId/environmentId)
            pt_resp = await client.post(
                "https://backboard.railway.app/graphql/v2",
                headers={
                    "Project-Access-Token": cfg.railway_token,
                    "Content-Type": "application/json",
                },
                json={"query": "{ projectToken { projectId environmentId } }"},
            )
            pt_data = (pt_resp.json() or {}).get("data") or {}
            pt_info = pt_data.get("projectToken")
            if isinstance(pt_info, dict) and pt_info.get("projectId"):
                headers = {
                    "Project-Access-Token": cfg.railway_token,
                    "Content-Type": "application/json",
                }
                project_id = str(pt_info["projectId"])
                env_id = str(pt_info.get("environmentId") or cfg.railway_env_id or "")
            else:
                headers = {
                    "Authorization": f"Bearer {cfg.railway_token}",
                    "Content-Type": "application/json",
                }
                project_id = cfg.railway_project_id
                env_id = cfg.railway_env_id

            if not project_id:
                return {
                    "ok": False,
                    "env": cfg.env,
                    "railway_configured": True,
                    "error": "HEARTBEAT_RAILWAY_PROJECT_ID manquant pour ce token compte Railway.",
                    "health": health,
                }

            gql = """
            query($projectId: String!, $envId: String) {
              project(id: $projectId) {
                id
                name
                services {
                  edges {
                    node {
                      id
                      name
                    }
                  }
                }
              }
              deployments(first: 10, input: { projectId: $projectId, environmentId: $envId }) {
                edges {
                  node {
                    id
                    status
                    createdAt
                    serviceId
                    staticUrl
                  }
                }
              }
            }
            """
            resp = await client.post(
                "https://backboard.railway.app/graphql/v2",
                headers=headers,
                json={
                    "query": gql,
                    "variables": {"projectId": project_id, "envId": env_id or None},
                },
            )
            resp.raise_for_status()
            payload = resp.json()
            if payload.get("errors") and not (payload.get("data") or {}).get("project"):
                return {
                    "ok": False,
                    "env": cfg.env,
                    "railway_configured": True,
                    "error": str(payload["errors"][0].get("message") or payload["errors"]),
                    "health": health,
                }
            data = payload.get("data") or {}
            proj = data.get("project") or {}
            deps_by_service: dict[str, list[dict[str, Any]]] = {}
            for edge in (data.get("deployments") or {}).get("edges") or []:
                dnode = edge.get("node") or {}
                sid = str(dnode.get("serviceId") or "")
                deps_by_service.setdefault(sid, []).append(dnode)

            services: list[dict[str, Any]] = []
            for edge in (proj.get("services") or {}).get("edges") or []:
                snode = edge.get("node") or {}
                sid = str(snode.get("id") or "")
                services.append(
                    {
                        "id": sid,
                        "name": snode.get("name"),
                        "latest_deployments": deps_by_service.get(sid, [])[:3],
                    }
                )
            return {
                "ok": True,
                "env": cfg.env,
                "railway_configured": True,
                "project": {"id": proj.get("id"), "name": proj.get("name")},
                "environment_id": env_id or None,
                "services": services,
                "health": health,
                "window_hours": hours,
            }
        except Exception as exc:
            return {
                "ok": False,
                "env": cfg.env,
                "railway_configured": True,
                "error": str(exc),
                "health": health,
            }
        finally:
            if should_close:
                await client.aclose()

    async def get_polar_metrics(
        self,
        env: HeartbeatEnv | None = None,
        *,
        days: int = 7,
    ) -> dict[str, Any]:
        """Lit les abonnes, commandes et revenus Polar (Portal) + Supabase."""
        cfg = resolve_heartbeat_env(env)
        kpis = await self.get_business_kpis(cfg.env, days=days)
        base_out: dict[str, Any] = {
            "ok": bool(kpis.get("ok")) or bool(cfg.polar_access_token),
            "env": cfg.env,
            "polar_configured": cfg.has_polar,
            "polar_api_configured": bool(cfg.polar_access_token),
            "polar_org_slug": cfg.polar_org_slug or None,
            "polar_product_id": cfg.polar_product_id or None,
            "supabase_kpis": kpis,
        }
        if not cfg.polar_access_token:
            return base_out

        api_base = (
            "https://sandbox-api.polar.sh/v1"
            if cfg.polar_server == "sandbox"
            else "https://api.polar.sh/v1"
        )
        headers = {"Authorization": f"Bearer {cfg.polar_access_token}"}
        client, should_close = self._get_client()
        try:
            subs_resp, orders_resp = await asyncio.gather(
                client.get(f"{api_base}/subscriptions/", headers=headers, params={"limit": 100}),
                client.get(f"{api_base}/orders/", headers=headers, params={"limit": 100}),
            )
            subs_resp.raise_for_status()
            orders_resp.raise_for_status()
            subs_items = (subs_resp.json() or {}).get("items") or []
            orders_items = (orders_resp.json() or {}).get("items") or []

            cutoff = _iso_utc(_utc_now() - timedelta(days=max(1, days)))
            active_subs = [s for s in subs_items if s.get("status") in ("active", "trialing")]
            new_subs = [s for s in subs_items if str(s.get("created_at") or "") >= cutoff]
            recent_orders = [o for o in orders_items if str(o.get("created_at") or "") >= cutoff]
            revenue_cents = sum(int(o.get("total_amount") or o.get("amount") or 0) for o in recent_orders)

            base_out["polar"] = {
                "total_subscriptions": len(subs_items),
                "active_subscriptions": len(active_subs),
                "new_subscriptions_window": len(new_subs),
                "recent_orders_count": len(recent_orders),
                "recent_revenue_eur": round(revenue_cents / 100.0, 2),
                "latest_orders": [
                    {
                        "id": o.get("id"),
                        "created_at": o.get("created_at"),
                        "amount_eur": round(int(o.get("total_amount") or o.get("amount") or 0) / 100.0, 2),
                        "status": o.get("status"),
                    }
                    for o in recent_orders[:5]
                ],
            }
            base_out["ok"] = True
            return base_out
        except Exception as exc:
            base_out["polar_error"] = str(exc)
            return base_out
        finally:
            if should_close:
                await client.aclose()


def verify_heartbeat_signature(
    secret: str,
    signature_header: str | None,
    raw_body: bytes | str,
    *,
    now_sec: int | None = None,
    tolerance_sec: int = DEFAULT_WEBHOOK_TOLERANCE_SEC,
) -> tuple[bool, str]:
    """Verifie l'en-tete `x-heartbeat-signature: t=<unix>,v1=<hex>` (HMAC-SHA256)."""
    if not secret:
        return False, "missing_secret"
    if not signature_header:
        return False, "missing_header"

    timestamp: int | None = None
    signatures: list[str] = []
    for part in signature_header.split(","):
        if "=" not in part:
            continue
        key, value = part.split("=", 1)
        key = key.strip()
        value = value.strip()
        if key == "t":
            if not _DIGITS_RE.match(value):
                return False, "malformed"
            timestamp = int(value)
        elif key == "v1" and _HEX64_RE.match(value):
            signatures.append(value.lower())

    if timestamp is None or not signatures:
        return False, "malformed"

    current = int(time.time()) if now_sec is None else int(now_sec)
    if abs(current - timestamp) > tolerance_sec:
        return False, "timestamp_out_of_tolerance"

    body_text = raw_body.decode("utf-8", errors="strict") if isinstance(raw_body, bytes) else raw_body
    expected = hmac.new(
        secret.encode("utf-8"),
        f"{timestamp}.{body_text}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()

    for candidate in signatures:
        if hmac.compare_digest(candidate, expected):
            return True, "ok"
    return False, "no_match"


def format_heartbeat_webhook_event(
    event_kind: str,
    payload: Mapping[str, Any],
    *,
    delivery_id: str | None = None,
) -> tuple[str, str, str | None]:
    """Transforme un webhook Heartbeat en (event_type, summary, dedup_key)."""
    kind = (event_kind or str(payload.get("event") or "down")).strip().lower()
    raw_monitor = payload.get("monitor")
    monitor: Mapping[str, Any] = raw_monitor if isinstance(raw_monitor, Mapping) else {}
    raw_incident = payload.get("incident")
    incident: Mapping[str, Any] = raw_incident if isinstance(raw_incident, Mapping) else {}
    mon_name = str(monitor.get("name") or payload.get("monitor_name") or "Monitor inconnu")
    cause = str(incident.get("cause") or payload.get("cause") or "").strip()

    if kind == "down":
        event_type = "heartbeat.down"
        cause_part = f" (cause : {cause})" if cause else ""
        summary = f"Heartbeat : monitor '{mon_name}' DOWN{cause_part}"
    elif kind == "recovery":
        event_type = "heartbeat.recovery"
        dur = incident.get("duration_sec")
        dur_part = f" apres {int(dur)}s" if isinstance(dur, (int, float)) else ""
        summary = f"Heartbeat : monitor '{mon_name}' retabli (UP){dur_part}"
    elif kind == "digest":
        event_type = "heartbeat.digest"
        count = payload.get("incidents_24h", "?")
        summary = f"Heartbeat : activite instable sur '{mon_name}' ({count} incidents / 24h)"
    elif kind in ("billing", "billing_alert"):
        event_type = "heartbeat.billing_alert"
        detail = str(payload.get("message") or payload.get("event_type") or "evenement Stripe")
        summary = f"Heartbeat Billing : {detail}"
    elif kind == "worker_stalled":
        event_type = "heartbeat.worker_stalled"
        summary = str(payload.get("message") or "Heartbeat : worker bloque ou inactif")
    else:
        event_type = f"heartbeat.{kind}"
        summary = str(payload.get("message") or f"Heartbeat : evenement '{kind}' sur {mon_name}")

    sent_at = str(payload.get("sent_at") or "").strip()
    dedup_token = (delivery_id or "").strip() or (f"{kind}:{mon_name}:{sent_at}" if sent_at else "")
    dedup_key = f"heartbeat:{dedup_token}" if dedup_token else None
    return event_type, summary, dedup_key


def format_daily_digest(
    health: Mapping[str, Any],
    ops: Mapping[str, Any],
    kpis: Mapping[str, Any],
) -> str:
    """Formate un resume quotidien concis de l'etat ops et business de Heartbeat."""
    env = health.get("env") or ops.get("env") or "prod"
    raw_web = health.get("web")
    web = raw_web if isinstance(raw_web, Mapping) else {}
    raw_worker = health.get("worker")
    worker = raw_worker if isinstance(raw_worker, Mapping) else {}
    web_ok = bool(web.get("ok", False))
    worker_ok = bool(worker.get("ok", True))

    raw_monitors = ops.get("monitors")
    monitors = raw_monitors if isinstance(raw_monitors, Mapping) else {}
    raw_by_state = monitors.get("by_state")
    by_state = raw_by_state if isinstance(raw_by_state, Mapping) else {}
    raw_incidents = ops.get("incidents")
    incidents = raw_incidents if isinstance(raw_incidents, Mapping) else {}
    raw_outbox = ops.get("notifications_outbox")
    outbox = raw_outbox if isinstance(raw_outbox, Mapping) else {}
    raw_users = kpis.get("users")
    users = raw_users if isinstance(raw_users, Mapping) else {}

    parts = [
        f"Heartbeat ({env}) — Web {'OK' if web_ok else 'KO'}, Worker {'OK' if worker_ok else 'BLOQUE'}.",
        (
            f"Monitors : {monitors.get('total', 0)} total "
            f"({by_state.get('UP', 0)} UP, {by_state.get('DOWN', 0)} DOWN, "
            f"{by_state.get('LATE', 0)} LATE, {monitors.get('needs_review', 0)} a verifier)."
        ),
        (
            f"Incidents : {incidents.get('open_count', 0)} ouvert(s), "
            f"{incidents.get('recent_count', 0)} sur 24h ; "
            f"outbox failed={outbox.get('failed', 0)}."
        ),
    ]
    if users:
        parts.append(
            f"Business : {users.get('total', 0)} utilisateurs (+{users.get('new_24h', 0)} / 24h), "
            f"{users.get('active_pro', 0)} Pro actifs (~{users.get('estimated_mrr_eur', 0)} EUR MRR), "
            f"{len(kpis.get('at_risk_accounts') or [])} compte(s) past_due/unpaid."
        )
    return " ".join(parts)
