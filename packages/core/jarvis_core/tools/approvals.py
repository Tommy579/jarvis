"""Gestionnaire d'approbations asynchrones (expiration, integrite anti-TOCTOU, PIN vocal niveau 3)."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any

from jarvis_shared.models import ApprovalRequest, RiskLevel, utc_now_iso


def compute_approval_digest(
    tool_name: str,
    arguments: dict[str, Any],
    task_id: str | None = None,
) -> str:
    """Calcule l'empreinte SHA-256 canonique liant l'outil, ses arguments exacts et optionnellement task_id."""
    payload: dict[str, Any] = {"tool": tool_name, "args": arguments}
    if task_id is not None:
        payload["task_id"] = task_id
    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class ApprovalManager:
    """Gere les demandes d'approbation pour les outils de niveau 2 et 3."""

    def __init__(
        self,
        ttl_seconds: float = 120.0,
        voice_pin: str | None = None,
        on_approval_requested: Callable[[ApprovalRequest], Any] | None = None,
    ):
        self.ttl_seconds = ttl_seconds
        self.voice_pin = voice_pin
        self.on_approval_requested = on_approval_requested
        self._requests: dict[str, ApprovalRequest] = {}
        self._events: dict[str, asyncio.Event] = {}
        self._loops: dict[str, asyncio.AbstractEventLoop] = {}
        self._digests: dict[str, str] = {}
        self._consumed: set[str] = set()

    def _wake(self, request_id: str) -> None:
        ev = self._events.get(request_id)
        if ev is None:
            return
        loop = self._loops.get(request_id)
        if loop is not None and not loop.is_closed():
            try:
                running = asyncio.get_running_loop()
            except RuntimeError:
                running = None
            if running is not loop:
                loop.call_soon_threadsafe(ev.set)
                return
        ev.set()

    def _prune_old_requests(self, max_entries: int = 500) -> None:
        if len(self._requests) <= max_entries:
            return
        now = datetime.now(timezone.utc)
        for req_id, req in list(self._requests.items()):
            if len(self._requests) <= max_entries // 2:
                break
            if req.status != "pending" or now >= datetime.fromisoformat(req.expires_at):
                self._requests.pop(req_id, None)
                self._events.pop(req_id, None)
                self._loops.pop(req_id, None)
                self._digests.pop(req_id, None)
                self._consumed.discard(req_id)

    def create_request(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        description: str,
        risk: RiskLevel,
        exact_command: str | None = None,
        *,
        raw_arguments: dict[str, Any] | None = None,
        ttl_seconds: float | None = None,
        task_id: str | None = None,
        target: str = "",
        artifact_ref: str = "",
        review_score: int | None = None,
        reversible: bool = True,
    ) -> ApprovalRequest:
        self._prune_old_requests()
        effective_ttl = float(ttl_seconds) if ttl_seconds is not None else float(self.ttl_seconds)
        expires = (datetime.now(timezone.utc) + timedelta(seconds=effective_ttl)).isoformat()
        req = ApprovalRequest(
            tool_name=tool_name,
            arguments=arguments,
            description=description,
            exact_command=exact_command,
            risk=risk,
            expires_at=expires,
            task_id=task_id,
            target=target,
            artifact_ref=artifact_ref,
            review_score=review_score,
            reversible=bool(reversible),
        )
        bound_args = raw_arguments if raw_arguments is not None else arguments
        self._requests[req.id] = req
        self._digests[req.id] = compute_approval_digest(tool_name, bound_args, task_id=task_id)
        self._events[req.id] = asyncio.Event()
        try:
            self._loops[req.id] = asyncio.get_running_loop()
        except RuntimeError:
            pass
        if self.on_approval_requested:
            self.on_approval_requested(req)
        return req

    def resolve(
        self,
        request_id: str,
        approved: bool,
        channel: str = "web",
        provided_pin: str | None = None,
    ) -> ApprovalRequest:
        req = self._requests.get(request_id)
        if not req:
            raise KeyError(f"Demande d'approbation '{request_id}' introuvable.")

        # Etats terminaux immuables : interdit l'ecrasement d'un refus ou le brute-force PIN
        if req.status != "pending":
            return req

        now = datetime.now(timezone.utc)
        expires_dt = datetime.fromisoformat(req.expires_at)
        if now >= expires_dt:
            req.status = "expired"
            req.decided_at = utc_now_iso()
            self._wake(request_id)
            return req

        # Au telephone, une action de niveau 3 exige un code PIN vocal valide
        if approved and channel == "phone" and req.risk >= RiskLevel.DANGEROUS:
            if (
                not self.voice_pin
                or not provided_pin
                or not hmac.compare_digest(str(self.voice_pin), str(provided_pin).strip())
            ):
                req.status = "denied"
                req.decided_at = utc_now_iso()
                self._wake(request_id)
                return req

        req.status = "approved" if approved else "denied"
        req.decided_at = utc_now_iso()
        self._wake(request_id)
        return req

    async def wait_for_decision(self, request_id: str, timeout: float | None = None) -> str:
        req = self._requests.get(request_id)
        ev = self._events.get(request_id)
        if not req or not ev:
            return "expired"
        try:
            self._loops[request_id] = asyncio.get_running_loop()
        except RuntimeError:
            pass
        wait_secs = timeout if timeout is not None else self.ttl_seconds
        try:
            await asyncio.wait_for(ev.wait(), timeout=wait_secs)
        except asyncio.TimeoutError:
            if req.status == "pending":
                req.status = "expired"
        return req.status

    def get_request(self, request_id: str) -> ApprovalRequest | None:
        return self._requests.get(request_id)

    def consume_approved(
        self,
        request_id: str,
        tool_name: str,
        arguments: dict[str, Any],
        *,
        task_id: str | None = None,
    ) -> bool:
        """Consomme atomiquement une approbation validee en verifiant l'absence de TOCTOU, task_id et expiration."""
        if request_id in self._consumed:
            return False
        req = self._requests.get(request_id)
        expected_digest = self._digests.get(request_id)
        if not req or not expected_digest or req.status != "approved":
            return False
        if req.tool_name != tool_name:
            return False
        if req.task_id is not None and req.task_id != task_id:
            return False
        now = datetime.now(timezone.utc)
        if now >= datetime.fromisoformat(req.expires_at):
            req.status = "expired"
            req.decided_at = utc_now_iso()
            return False
        actual_digest = compute_approval_digest(tool_name, arguments, task_id=req.task_id)
        if not hmac.compare_digest(expected_digest, actual_digest):
            return False
        self._consumed.add(request_id)
        return True

    def list_pending(self) -> list[ApprovalRequest]:
        now = datetime.now(timezone.utc)
        pending: list[ApprovalRequest] = []
        for req in self._requests.values():
            if req.status == "pending":
                if now >= datetime.fromisoformat(req.expires_at):
                    req.status = "expired"
                else:
                    pending.append(req)
        return pending
