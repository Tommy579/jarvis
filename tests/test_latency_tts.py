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
    assert tts._tts_speed() == pytest.approx(1.6)
    monkeypatch.setenv("GEMINI_TTS_SPEED", "1.25")
    assert tts._tts_speed() == pytest.approx(1.25)
    monkeypatch.setenv("GEMINI_TTS_SPEED", "9")
    assert tts._tts_speed() == pytest.approx(2.0)
    monkeypatch.setenv("GEMINI_TTS_SPEED", "n'importe quoi")
    assert tts._tts_speed() == pytest.approx(1.6)


def test_apply_speed_is_noop_at_1x(monkeypatch: pytest.MonkeyPatch) -> None:
    called: list[Any] = []
    monkeypatch.setattr(tts, "_transcode_audio", lambda *a, **k: called.append(a) or b"sped")
    data = b"RIFFtest"
    assert tts._apply_speed(data, 1.0) == data
    assert called == []
