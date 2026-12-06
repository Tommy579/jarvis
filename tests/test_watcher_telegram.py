import json

from jarvis_core.attention.engine import AttentionEngine, SystemEvent
from jarvis_core.attention.presence import PresenceDetector
from jarvis_shared.notifications import NotificationOrder


class _FakeStorage:
    def __init__(self, order: NotificationOrder) -> None:
        self.order = order.model_dump()
        self.notifs = []

    def list_orders(self, active_only: bool = True) -> list[dict]:
        _ = active_only
        return [dict(self.order)]

    def upsert_order(self, order_dict: dict) -> None:
        self.order = dict(order_dict)

    def insert_notification(self, notif) -> None:
        self.notifs.append(notif)


async def test_matched_order_dispatches_telegram_even_when_at_pc() -> None:
    presence = PresenceDetector()
    order = NotificationOrder(
        source_glob="*",
        event_type_glob="*",
        text_match="claude_done",
        min_urgency=2,
        channels_json=json.dumps(["telegram"]),
        note="Prévenir Tom sur Telegram quand Claude Code a répondu",
    )
    storage = _FakeStorage(order)
    dispatched = []
    engine = AttentionEngine(
        presence=presence,
        storage=storage,
        on_dispatch=lambda notif, dec: dispatched.append((notif, dec)),
    )

    decision = await engine.ingest_event(
        SystemEvent(
            source="watcher:claude",
            event_type="claude.turn_done",
            payload={"message": "claude_done : Claude Code a répondu à ton prompt."},
        )
    )
    assert decision is not None
    assert "telegram" in decision.channels
    assert len(dispatched) == 1
    assert "telegram" in dispatched[0][1].channels
