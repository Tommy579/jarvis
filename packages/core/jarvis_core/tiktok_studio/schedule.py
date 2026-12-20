"""Calcul des échéances de création automatique."""

from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from jarvis_shared.rest_models import TikTokSchedule

# Au-delà de ce retard, l'heure est considérée comme manquée et Jarvis demande confirmation.
GRACE = timedelta(minutes=10)
DAY_NAMES = ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche")


def latest_due(schedule: TikTokSchedule, now: datetime, tz: ZoneInfo) -> datetime | None:
    """Dernière échéance (UTC) atteinte et pas encore traitée, sinon None."""
    if not schedule.enabled or schedule.handled_until is None:
        return None
    handled = datetime.fromisoformat(schedule.handled_until)
    hour, minute = (int(part) for part in schedule.time.split(":"))
    today = now.astimezone(tz).date()
    for back in range(8):
        day = today - timedelta(days=back)
        if day.weekday() not in schedule.days:
            continue
        # Comparaison en UTC, sans ambiguïté lors des changements d'heure.
        slot = datetime.combine(day, time(hour, minute), tz).astimezone(timezone.utc)
        if slot <= now:
            return slot if slot > handled else None
    return None
