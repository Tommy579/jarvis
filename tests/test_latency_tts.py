"""Tests du streaming TTS par phrase et du fallback de synthese vocale."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest
from jarvis_core import tts
from jarvis_core.api.server import _SentenceTtsStreamer


def _collector() -> tuple[list[str], list[tuple[int, str]]]:
    spoken: list[str] = []
    sent: list[tuple[int, str]] = []

    async def synthesize(sentence: str) -> tuple[str, int]:
        spoken.append(sentence)
        return f"audio::{sentence}", 16000

    async def send(seq: int, audio: str) -> None:
        sent.append((seq, audio))

    return spoken, sent


async def test_emits_one_chunk_per_complete_sentence() -> None:
    spoken2: list[str] = []
    sent2: list[tuple[int, str]] = []

    async def synthesize(sentence: str) -> tuple[str, int]:
        spoken2.append(sentence)
        return f"audio::{sentence}", 16000

    async def send(seq: int, audio: str) -> None:
        sent2.append((seq, audio))

    streamer = _SentenceTtsStreamer(synthesize=synthesize, send_chunk=send)
    streamer.start()
    for token in ["Bonjour Tom. ", "Voici la meteo ", "de demain. ", "Rien de plus."]:
        streamer.feed(token)
    streamer.close()
    await streamer.wait(timeout=5)

    assert spoken2 == ["Bonjour Tom.", "Voici la meteo de demain.", "Rien de plus."]
    assert [seq for seq, _ in sent2] == [1, 2, 3]
    assert sent2[0][1] == "audio::Bonjour Tom."


async def test_fragments_below_minimum_are_merged() -> None:
    spoken: list[str] = []

    async def synthesize(sentence: str) -> tuple[str, int]:
        spoken.append(sentence)
        return "audio", 16000

    async def send(seq: int, audio: str) -> None:
        _ = seq, audio

    streamer = _SentenceTtsStreamer(synthesize=synthesize, send_chunk=send)
    streamer.start()
    streamer.feed("Oui. ")
    streamer.feed("Non, pas maintenant, ")
    streamer.feed("je termine ce calcul.")
    streamer.close()
    await streamer.wait(timeout=5)

    assert len(spoken) == 1
    assert spoken[0].startswith("Oui. Non, pas maintenant")


async def test_disabled_streamer_does_nothing() -> None:
    spoken: list[str] = []

    async def synthesize(sentence: str) -> tuple[str, int]:
        spoken.append(sentence)
        return "audio", 16000

    async def send(seq: int, audio: str) -> None:
        _ = seq, audio

    streamer = _SentenceTtsStreamer(synthesize=synthesize, send_chunk=send, enabled=False)
    streamer.start()
    streamer.feed("Bonjour Tom, voici une phrase complete.")
    streamer.close()
    await streamer.wait(timeout=2)
    assert spoken == []


async def test_empty_audio_is_not_sent() -> None:
    sent: list[tuple[int, str]] = []

    async def synthesize(sentence: str) -> tuple[str, int]:
        _ = sentence
        return "", 16000

    async def send(seq: int, audio: str) -> None:
        sent.append((seq, audio))

    streamer = _SentenceTtsStreamer(synthesize=synthesize, send_chunk=send)
    streamer.start()
    streamer.feed("Une phrase assez longue pour etre lue.")
    streamer.close()
    await streamer.wait(timeout=2)
    assert sent == []


async def test_close_flushes_unterminated_text() -> None:
    spoken: list[str] = []

    async def synthesize(sentence: str) -> tuple[str, int]:
        spoken.append(sentence)
        return "audio", 16000

    async def send(seq: int, audio: str) -> None:
        _ = seq, audio

    streamer = _SentenceTtsStreamer(synthesize=synthesize, send_chunk=send)
    streamer.start()
    streamer.feed("Une phrase sans ponctuation finale")
    streamer.close()
    await asyncio.wait_for(streamer.wait(timeout=2), timeout=5)
    assert spoken == ["Une phrase sans ponctuation finale"]


def test_tts_fallback_and_no_speaking_rate(monkeypatch: pytest.Fixture) -> None:
    requests_payloads = []
    urls: list[str] = []

    class MockResponse:
        def __init__(self, status_code: int, json_data: dict | None = None) -> None:
            self.status_code = status_code
            self._json_data = json_data or {}
            self.text = "error" if status_code != 200 else "ok"

        def json(self) -> dict:
            return self._json_data

    def mock_post(url: str, **kwargs: Any) -> MockResponse:
        requests_payloads.append(kwargs.get("json"))
        urls.append(url)
        # First call fails (orus), second succeeds (fallback default voice)
        if len(requests_payloads) == 1:
            return MockResponse(500)
        return MockResponse(
            200,
            {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "inlineData": {
                                        "mimeType": "audio/wav",
                                        "data": "UklGRiQAAABXQVZFZm10IBAAAAABAAEAQB8AAEAfAAABAAgAZGF0YQAAAAA=",
                                    }
                                }
                            ]
                        }
                    }
                ]
            },
        )

    monkeypatch.setattr(httpx, "post", mock_post)
    # Evite de dependre de ffmpeg dans ce test unitaire.
    monkeypatch.setattr(tts, "_apply_speed", lambda data, speed: data)

    result = tts.synthesize_gemini_tts_wav("Test", api_key="fake-key")
    assert result is not None
    assert len(requests_payloads) == 2
    # `speakingRate` n'existe pas dans l'API Gemini TTS : l'envoyer donne un 400.
    for payload in requests_payloads:
        assert "speakingRate" not in payload["generationConfig"]["speechConfig"]
    # Le modele doit porter le suffixe -tts (gemini-3.8-flash-lite seul renvoie 404).
    assert all("gemini-3.8-flash-lite-tts" in u for u in urls)

    # First attempt has orus voice
    assert (
        requests_payloads[0]["generationConfig"]["speechConfig"]["voiceConfig"][
            "prebuiltVoiceConfig"
        ]["voiceName"]
        == "orus"
    )
    # Second attempt (fallback) omits voiceConfig (default model voice)
    assert "voiceConfig" not in requests_payloads[1]["generationConfig"]["speechConfig"]


def test_tts_speed_default_and_bounds(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GEMINI_TTS_SPEED", raising=False)
    assert tts._tts_speed() == pytest.approx(1.4)
    monkeypatch.setenv("GEMINI_TTS_SPEED", "1.25")
    assert tts._tts_speed() == pytest.approx(1.25)
    monkeypatch.setenv("GEMINI_TTS_SPEED", "9")
    assert tts._tts_speed() == pytest.approx(2.0)
    monkeypatch.setenv("GEMINI_TTS_SPEED", "n'importe quoi")
    assert tts._tts_speed() == pytest.approx(1.4)


def test_apply_speed_is_noop_at_1x(monkeypatch: pytest.MonkeyPatch) -> None:
    called: list[Any] = []
    monkeypatch.setattr(tts, "_transcode_audio", lambda *a, **k: called.append(a) or b"sped")
    data = b"RIFFtest"
    assert tts._apply_speed(data, 1.0) == data
    assert called == []


async def test_streamer_flush_cancel_and_idempotent_close() -> None:
    spoken: list[str] = []

    async def synthesize(sentence: str) -> tuple[str, int]:
        spoken.append(sentence)
        return f"audio::{sentence}", 16000

    sent: list[tuple[int, str]] = []

    async def send(seq: int, audio: str) -> None:
        sent.append((seq, audio))

    streamer = _SentenceTtsStreamer(synthesize=synthesize, send_chunk=send)
    streamer.start()
    streamer.feed("Je vérifie la météo")
    streamer.flush()
    streamer.feed("Il fait 20 degrés demain.")
    streamer.close()
    streamer.close()
    await streamer.wait(timeout=5)

    assert spoken == ["Je vérifie la météo", "Il fait 20 degrés demain."]
    assert [seq for seq, _ in sent] == [1, 2]

    # cancel() doit couper les phrases encore en attente sans envoyer la suite
    release = asyncio.Event()
    sent_after_cancel: list[tuple[int, str]] = []

    async def slow_synth(sentence: str) -> tuple[str, int]:
        await release.wait()
        return f"audio::{sentence}", 16000

    async def send_cancel(seq: int, audio: str) -> None:
        sent_after_cancel.append((seq, audio))

    streamer2 = _SentenceTtsStreamer(synthesize=slow_synth, send_chunk=send_cancel)
    streamer2.start()
    streamer2.feed("Premiere phrase bloquee. Deuxieme phrase ignoree.")
    await asyncio.sleep(0)
    streamer2.cancel()
    release.set()
    await streamer2.wait(timeout=2)
    assert sent_after_cancel == []


def test_ws_voice_turn_marks_tts_streamed_and_never_duplicates(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pathlib import Path

    from fastapi.testclient import TestClient
    from jarvis_core.api.server import JarvisCoreState, create_app

    root = Path(__file__).resolve().parents[1]
    token = "tok-tts-race-1"
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("JARVIS_ENV_PATH", str(tmp_path / ".env"))
    monkeypatch.setenv("JARVIS_API_TOKEN", token)
    monkeypatch.delenv("JARVIS_ALLOW_INSECURE", raising=False)

    state = JarvisCoreState(
        data_dir=tmp_path / "data",
        config_dir=root / "config",
        legacy_profile_path=tmp_path / "missing.json",
    )
    synthesized: list[str] = []

    async def _slow_synth(text: str) -> tuple[str, int]:
        synthesized.append(text)
        await asyncio.sleep(0.06)
        return f"pcm::{text}", 16000

    async def _fake_turn(
        self: Any,
        text: str,
        *,
        on_delta: Any | None = None,
        on_done: Any | None = None,
        on_sentence: Any | None = None,
        **kwargs: Any,
    ) -> Any:
        _ = (self, text, kwargs)
        for chunk in ["Bonjour Tom. ", "Voici ta réponse."]:
            if on_delta is not None:
                await on_delta("msg_voice_1", chunk)
            if on_sentence is not None:
                on_sentence(chunk)
        if on_done is not None:
            await on_done(
                "msg_voice_1",
                {"model": "test", "tokens_in": 5, "tokens_out": 8, "cost": 0.0},
            )
        return None

    monkeypatch.setattr(state, "synthesize_speech", _slow_synth)
    monkeypatch.setattr(JarvisCoreState, "run_chat_turn", _fake_turn)

    app = create_app(state)
    with TestClient(app) as client:
        client.get(f"/api/models?token={token}")
        with client.websocket_connect("/ws") as ws:
            assert ws.receive_json()["type"] == "state"

            # 1) Tour vocal : assistant.done annonce tts_streamed=True meme avant les tts.chunk
            ws.send_json({"type": "user.text", "payload": {"text": "Salut", "voice": True}})
            voice_events: list[dict[str, Any]] = []
            for _ in range(15):
                ev = ws.receive_json()
                voice_events.append(ev)
                if ev["type"] == "state" and ev["payload"].get("value") == "idle":
                    break

            done_ev = next(e for e in voice_events if e["type"] == "assistant.done")
            chunks = [e for e in voice_events if e["type"] == "tts.chunk"]
            assert done_ev["payload"].get("tts_streamed") is True
            assert [c["payload"]["audio"] for c in chunks] == [
                "pcm::Bonjour Tom.",
                "pcm::Voici ta réponse.",
            ]
            assert synthesized == ["Bonjour Tom.", "Voici ta réponse."]

            # 2) Tour texte (voice=False) : aucun tts.chunk et tts_streamed=False
            synthesized.clear()
            ws.send_json({"type": "user.text", "payload": {"text": "Texte", "voice": False}})
            text_events: list[dict[str, Any]] = []
            for _ in range(15):
                ev = ws.receive_json()
                text_events.append(ev)
                if ev["type"] == "state" and ev["payload"].get("value") == "idle":
                    break

            done_text = next(e for e in text_events if e["type"] == "assistant.done")
            assert done_text["payload"].get("tts_streamed") is False
            assert [e for e in text_events if e["type"] == "tts.chunk"] == []
            assert synthesized == []

