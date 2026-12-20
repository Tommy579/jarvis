"""Création programmée : échéance à l'heure, manquée, confirmée ou ignorée."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from jarvis_core.tiktok_studio.manager import StudioError

from tests.tiktok_studio_fakes import Studio

PARIS = ZoneInfo("Europe/Paris")
ALL_DAYS = [0, 1, 2, 3, 4, 5, 6]


def at(day: int, hour: int, minute: int = 0) -> datetime:
    """Décembre 2026 ; le 21 est un lundi."""
    return datetime(2026, 12, day, hour, minute, tzinfo=PARIS)


@pytest.fixture
async def studio(tmp_path: Path):
    studio = Studio(tmp_path)
    studio.manager.set_schedule("a", enabled=True, time="18:00", days=ALL_DAYS, now=at(21, 9))
    yield studio
    await studio.manager.shutdown()


def runs(studio: Studio) -> list[str]:
    return [r.trigger for r in studio.store.list_runs("a")]


def pending(studio: Studio) -> str | None:
    return studio.store.get_schedule("a").pending_catchup


async def test_on_time_creates_once_without_asking(studio: Studio) -> None:
    studio.manager.tick(at(21, 17, 59))
    assert runs(studio) == []
    studio.manager.tick(at(21, 18, 0))
    studio.manager.tick(at(21, 18, 1))
    assert runs(studio) == ["schedule"]
    assert pending(studio) is None


async def test_missed_asks_and_creates_nothing(studio: Studio) -> None:
    studio.manager.tick(at(21, 18, 11))
    studio.manager.tick(at(21, 18, 12))
    assert runs(studio) == []
    assert pending(studio) is not None
    assert len(studio.notified) == 1
    message, options = studio.notified[0]
    assert "prévue lundi à 18:00" in message and "maintenant ?" in message
    assert [b["text"] for b in options["buttons"][0]] == ["Créer", "Ignorer"]


async def test_three_missed_days_and_two_restarts_ask_one_video(studio: Studio) -> None:
    studio.manager.tick(at(24, 9))
    first = pending(studio)
    for minute in (1, 2):
        studio.manager = studio.new_manager()
        studio.manager.recover_on_startup()
        studio.manager.remind_catchups()
        studio.manager.tick(at(24, 9, minute))
    assert pending(studio) == first
    assert runs(studio) == []
    assert len(studio.notified) == 3
    run = studio.manager.answer_catchup("a", True)
    assert run.trigger == "catchup"
    await studio.until(run.id, "ready")
    studio.manager.tick(at(24, 9, 30))
    assert runs(studio) == ["catchup"]
    assert pending(studio) is None


async def test_refuse_waits_next_slot(studio: Studio) -> None:
    studio.manager.tick(at(22, 9))
    assert studio.manager.answer_catchup("a", False) is None
    studio.manager.tick(at(22, 10))
    assert (runs(studio), pending(studio)) == ([], None)
    studio.manager.tick(at(22, 18, 1))
    assert runs(studio) == ["schedule"]
    with pytest.raises(StudioError):
        studio.manager.answer_catchup("a", True)


async def test_manual_creation_answers_the_question(studio: Studio) -> None:
    studio.manager.tick(at(22, 9))
    studio.manager.create_next("a")
    assert pending(studio) is None


async def test_enabling_after_todays_time_does_not_trigger(studio: Studio) -> None:
    studio.manager.set_schedule("a", enabled=True, time="18:00", days=ALL_DAYS, now=at(21, 19))
    studio.manager.tick(at(21, 19, 1))
    assert (runs(studio), pending(studio)) == ([], None)


async def test_disabled_never_triggers(studio: Studio) -> None:
    studio.manager.tick(at(22, 9))
    studio.manager.set_schedule("a", enabled=False, time="18:00", days=ALL_DAYS, now=at(22, 10))
    studio.manager.tick(at(25, 18))
    assert (runs(studio), pending(studio)) == ([], None)


async def test_days_filter(studio: Studio) -> None:
    studio.manager.set_schedule("a", enabled=True, time="18:00", days=[2], now=at(21, 9))
    studio.manager.tick(at(22, 18))
    assert runs(studio) == []
    studio.manager.tick(at(23, 18))
    assert runs(studio) == ["schedule"]


async def test_active_run_skips_slot_and_says_so(studio: Studio) -> None:
    studio.runner.gate.clear()
    run = studio.manager.create_next("a")
    studio.manager.tick(at(21, 18))
    assert "sautée" in studio.notified[-1][0]
    studio.runner.gate.set()
    await studio.until(run.id, "ready")
    studio.manager.tick(at(21, 18, 5))
    assert runs(studio) == ["manual"]


async def test_on_time_slot_replaces_old_pending(studio: Studio) -> None:
    studio.manager.tick(at(22, 9))
    studio.manager.tick(at(22, 18))
    assert (runs(studio), pending(studio)) == (["schedule"], None)


async def test_emergency_stop_never_creates(studio: Studio) -> None:
    studio.emergency = True
    studio.manager.tick(at(21, 18))
    assert runs(studio) == []
    studio.emergency = False
    studio.manager.tick(at(21, 20))
    assert (runs(studio), pending(studio) is not None) == ([], True)


async def test_dst_change_fires_once(studio: Studio) -> None:
    # Le 28 mars 2027, 02:30 n'existe pas à Paris.
    start = datetime(2027, 3, 28, 0, 30, tzinfo=PARIS)
    studio.manager.set_schedule("a", enabled=True, time="02:30", days=ALL_DAYS, now=start)
    moment = start.astimezone(ZoneInfo("UTC"))
    for _ in range(60 * 5):
        moment += timedelta(minutes=1)
        studio.manager.tick(moment)
        for run in studio.store.list_runs("a"):
            await studio.until(run.id, "ready")
    assert runs(studio) == ["schedule"]


async def test_telegram_callback_answers_the_right_project(studio: Studio) -> None:
    studio.manager.tick(at(22, 9))
    data = studio.notified[0][1]["buttons"][0][0]["callback_data"]
    prefix, key, answer = data.split(":")
    assert (prefix, answer, len(data) <= 64) == ("ttk", "yes", True)
    assert "lancée" in studio.manager.answer_catchup_key(key, True)
    assert runs(studio) == ["catchup"]
    assert "Aucune" in studio.manager.answer_catchup_key(key, True)
    assert "introuvable" in studio.manager.answer_catchup_key("00000000", True)


async def test_editing_the_schedule_keeps_the_question(studio: Studio) -> None:
    studio.manager.tick(at(22, 9))
    question = pending(studio)
    assert question
    studio.manager.set_schedule("a", enabled=True, time="19:00", days=[0, 1], now=at(22, 10))
    assert pending(studio) == question
    studio.manager.set_schedule("a", enabled=False, time="19:00", days=[0, 1], now=at(22, 11))
    assert pending(studio) is None
