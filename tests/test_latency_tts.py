"""Tests du streaming TTS par phrase (voix qui demarre avant la fin du tour)."""

from __future__ import annotations

import asyncio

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

    # "Oui." est trop court (moins de 12 caracteres) : il est fusionne avec la suite.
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
