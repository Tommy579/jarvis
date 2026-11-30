"""Synthese vocale via Google AI Studio (Gemini TTS) et conversions audio."""

from __future__ import annotations

import base64
import io
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import wave
from typing import Any

import httpx

logger = logging.getLogger("jarvis.tts")

_URL_SECRET_RE = re.compile(r"([?&](?:key|api_key|token|access_token)=)[^&\s]+", re.IGNORECASE)


def _sanitize_tts_log(text: str, secret: str = "") -> str:
    cleaned = _URL_SECRET_RE.sub(r"\1***", str(text or ""))
    if secret:
        cleaned = cleaned.replace(secret, "***")
    return cleaned


DEFAULT_GEMINI_TTS_MODEL = "gemini-3.8-flash-lite-tts"
DEFAULT_GEMINI_TTS_VOICE = "orus"
DEFAULT_GEMINI_TTS_SPEED = 1.4
# L'API Gemini TTS refuse le champ `speakingRate` (HTTP 400 INVALID_ARGUMENT) :
# la vitesse est appliquee apres coup par ffmpeg (atempo), pas dans speechConfig.
_MAX_ATEMPO = 2.0
_MIN_ATEMPO = 0.5
TTS_SETTINGS_KEY = "tts_settings_v1"

# Reglage choisi dans la GUI (persiste en base). Prioritaire sur GEMINI_TTS_SPEED.
_SPEED_OVERRIDE: float | None = None


def clamp_speed(value: float) -> float:
    """Borne la vitesse a 0.5-2.0 (limites du filtre atempo de ffmpeg)."""
    return round(min(max(float(value), _MIN_ATEMPO), _MAX_ATEMPO), 2)


def set_speed_override(speed: float | None) -> None:
    """Fixe la vitesse choisie dans la configuration. None = revenir a l'environnement."""
    global _SPEED_OVERRIDE
    _SPEED_OVERRIDE = None if speed is None else clamp_speed(speed)


def get_speed_override() -> float | None:
    return _SPEED_OVERRIDE


def _tts_speed() -> float:
    """Vitesse de lecture effective : config GUI, sinon GEMINI_TTS_SPEED, sinon defaut."""
    if _SPEED_OVERRIDE is not None:
        return _SPEED_OVERRIDE
    raw = os.environ.get("GEMINI_TTS_SPEED", "")
    try:
        value = float(raw) if raw.strip() else DEFAULT_GEMINI_TTS_SPEED
    except ValueError:
        value = DEFAULT_GEMINI_TTS_SPEED
    return clamp_speed(value)


class TtsSettingsStore:
    """Persiste les reglages de voix (vitesse de lecture) dans la base."""

    def __init__(self, db: Any) -> None:
        self.db = db
        self._speed: float = DEFAULT_GEMINI_TTS_SPEED
        self._load()

    def _load(self) -> None:
        raw = self.db.get_setting(TTS_SETTINGS_KEY)
        if not raw:
            set_speed_override(None)
            return
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            set_speed_override(None)
            return
        try:
            self._speed = clamp_speed(float(data.get("speed", DEFAULT_GEMINI_TTS_SPEED)))
        except (TypeError, ValueError):
            self._speed = DEFAULT_GEMINI_TTS_SPEED
        set_speed_override(self._speed)

    def _save(self) -> None:
        self.db.set_setting(TTS_SETTINGS_KEY, json.dumps({"speed": self._speed}))

    def get_settings(self) -> dict[str, Any]:
        return {"speed": self._speed}

    def update_settings(self, *, speed: float | None = None) -> dict[str, Any]:
        if speed is not None:
            self._speed = clamp_speed(speed)
            set_speed_override(self._speed)
            self._save()
        return self.get_settings()


def _apply_speed(wav_bytes: bytes, speed: float) -> bytes:
    """Accelere/ralentit un WAV via ffmpeg atempo. Renvoie l'original si echec."""
    if not wav_bytes or abs(speed - 1.0) < 0.01:
        return wav_bytes
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return wav_bytes
    # Sortie dans un fichier temporaire : ecrit sur un pipe, ffmpeg ne peut pas
    # revenir corriger l'en-tete WAV (tailles invalides, duree illisible).
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
            tmp_path = tmp.name
        proc = subprocess.run(
            [
                ffmpeg_bin,
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                "pipe:0",
                "-filter:a",
                f"atempo={speed:.2f}",
                "-acodec",
                "pcm_s16le",
                "-y",
                tmp_path,
            ],
            input=wav_bytes,
            capture_output=True,
            timeout=15.0,
            check=False,
        )
        if proc.returncode != 0:
            logger.warning(
                "Gemini TTS: acceleration x%.2f impossible (%s)",
                speed,
                proc.stderr.decode("utf-8", errors="replace")[:200],
            )
            return wav_bytes
        with open(tmp_path, "rb") as fh:
            sped = fh.read()
        return sped or wav_bytes
    except Exception as exc:  # noqa: BLE001 - jamais bloquant pour la voix
        logger.warning("Gemini TTS: acceleration x%.2f echouee (%s)", speed, exc)
        return wav_bytes
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def _wrap_pcm16_as_wav(pcm_bytes: bytes, sample_rate: int = 24000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


def _transcode_audio(
    audio_bytes: bytes, output_args: list[str], timeout: float = 8.0
) -> bytes | None:
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin or not audio_bytes:
        return None
    proc = subprocess.run(
        [
            ffmpeg_bin,
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            "pipe:0",
            *output_args,
            "pipe:1",
        ],
        input=audio_bytes,
        capture_output=True,
        timeout=timeout,
        check=False,
    )
    if proc.returncode == 0 and proc.stdout:
        return proc.stdout
    return None


def synthesize_gemini_tts_wav(
    text: str,
    *,
    api_key: str | None = None,
    voice_name: str | None = None,
    model: str | None = None,
    timeout: float = 12.0,
) -> bytes | None:
    """Genere un flux audio WAV via l'API Google AI Studio (Gemini TTS)."""
    cleaned = (text or "").strip()
    if not cleaned:
        return None
    key = (api_key if api_key is not None else os.environ.get("GEMINI_API_KEY", "")).strip()
    if not key:
        return None
    tts_model = (
        model if model is not None else os.environ.get("GEMINI_TTS_MODEL", DEFAULT_GEMINI_TTS_MODEL)
    ).strip() or DEFAULT_GEMINI_TTS_MODEL
    tts_voice = (
        voice_name
        if voice_name is not None
        else os.environ.get("GEMINI_TTS_VOICE", DEFAULT_GEMINI_TTS_VOICE)
    ).strip() or DEFAULT_GEMINI_TTS_VOICE

    def _call_tts(voice: str | None) -> httpx.Response:
        speech_config: dict = {}
        if voice:
            speech_config["voiceConfig"] = {"prebuiltVoiceConfig": {"voiceName": voice}}
        return httpx.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{tts_model}:generateContent",
            headers={"x-goog-api-key": key},
            json={
                "contents": [{"parts": [{"text": cleaned}]}],
                "generationConfig": {
                    "responseModalities": ["AUDIO"],
                    "speechConfig": speech_config,
                },
            },
            timeout=timeout,
        )

    try:
        resp = _call_tts(tts_voice)
        if resp.status_code != 200 and tts_voice:
            err_text = _sanitize_tts_log(resp.text[:300], key)
            logger.warning(
                "Gemini TTS voix principale (%s) echoue (HTTP %s), tentative avec la voix par defaut du modele: %s",
                tts_voice,
                resp.status_code,
                err_text,
            )
            resp = _call_tts(None)

        if resp.status_code != 200:
            err_text = _sanitize_tts_log(resp.text[:300], key)
            if resp.status_code == 429:
                logger.warning("Gemini TTS Rate Limit (429) atteint: %s", err_text)
            else:
                logger.error(
                    "Gemini TTS erreur HTTP %s (%s): %s", resp.status_code, tts_model, err_text
                )
            return None
        payload = resp.json()
        part = payload["candidates"][0]["content"]["parts"][0]["inlineData"]
        raw_bytes = base64.b64decode(part["data"])
        mime_type = str(part.get("mimeType") or "").lower()
        if raw_bytes.startswith(b"RIFF") or "wav" in mime_type:
            wav_bytes = raw_bytes
        else:
            wav_bytes = _wrap_pcm16_as_wav(raw_bytes, sample_rate=24000)
        return _apply_speed(wav_bytes, _tts_speed())
    except Exception as exc:
        logger.error(
            "Erreur Gemini TTS (%s): %s", type(exc).__name__, _sanitize_tts_log(str(exc), key)
        )
        return None


def wav_to_pcm16_16khz(wav_bytes: bytes) -> bytes | None:
    """Convertit un WAV en PCM16 mono 16 kHz brut (s16le)"""
    return _transcode_audio(
        wav_bytes,
        ["-f", "s16le", "-acodec", "pcm_s16le", "-ac", "1", "-ar", "16000"],
    )


def wav_to_mp3(wav_bytes: bytes) -> bytes | None:
    """Convertit un WAV en MP3 pour les messages vocaux Telegram"""
    return _transcode_audio(
        wav_bytes,
        ["-f", "mp3", "-acodec", "libmp3lame", "-b:a", "96k"],
    )
