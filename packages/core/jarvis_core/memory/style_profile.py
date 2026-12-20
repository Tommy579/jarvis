"""Profil de style adaptatif pour le mode pote (stocke hors memoire dans settings)."""

from __future__ import annotations

import json
import re
from typing import Any

from jarvis_shared.models import Message, Role

from .schema import MemoryDatabase

BUDDY_PERSONA_ENABLED_KEY = "buddy_persona_enabled"
BUDDY_STYLE_PROFILE_KEY = "buddy_style_profile"
MAX_PROMPT_CHARS = 340
SUMMARY_REFRESH_INTERVAL = 10

_BASE_BUDDY_INSTRUCTION = (
    "Mode pote : tutoie toujours l'utilisateur et parle-lui naturellement comme un vrai pote "
    "(détendu, direct, complice, jamais guindé ni scolaire), tout en restant concis."
)

_CASUAL_TERMS: tuple[str, ...] = (
    "c'est carré",
    "pas de souci",
    "t'inquiète",
    "trop bien",
    "ça marche",
    "c'est bon",
    "en mode",
    "au calme",
    "en vrai",
    "du coup",
    "franchement",
    "carrément",
    "tranquille",
    "vas-y",
    "nickel",
    "chelou",
    "galère",
    "stylé",
    "chaud",
    "lourd",
    "grave",
    "chill",
    "wesh",
    "ptdr",
    "frère",
    "ouais",
    "t'as",
    "y'a",
    "pote",
    "bref",
    "cool",
    "oklm",
    "nope",
    "gros",
    "stp",
    "svp",
    "mdr",
    "lol",
    "mec",
    "bro",
    "yep",
    "nan",
    "top",
    "tkt",
    "jsp",
    "jpp",
    "ouf",
    "bof",
    "genre",
)

_CASUAL_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        term,
        re.compile(rf"(?<!\w){re.escape(term)}(?!\w)", flags=re.IGNORECASE),
    )
    for term in _CASUAL_TERMS
]

_FRANGLAIS_TERMS = {
    "bug",
    "build",
    "check",
    "chill",
    "clean",
    "commit",
    "cool",
    "crash",
    "debug",
    "deploy",
    "design",
    "fix",
    "lag",
    "live",
    "mail",
    "nice",
    "ok",
    "okay",
    "ping",
    "plan",
    "prod",
    "push",
    "run",
    "setup",
    "shit",
    "split",
    "start",
    "stop",
    "test",
    "tips",
    "update",
    "vibe",
    "wtf",
}

_EMOJI_RE = re.compile(
    "[\U0001f300-\U0001f64f\U0001f680-\U0001f6ff\U0001f900-\U0001f9ff\u2600-\u27bf]+",
    flags=re.UNICODE,
)


class StyleProfileStore:
    """Apprend discretement le registre linguistique de l'utilisateur dans `settings`."""

    def __init__(self, db: MemoryDatabase) -> None:
        self.db = db
        self._seed_attempted = False

    def is_enabled(self) -> bool:
        raw = self.db.get_setting(BUDDY_PERSONA_ENABLED_KEY)
        if raw is None:
            return True
        return raw.strip().lower() not in {"false", "0", "no", "off"}

    def set_enabled(self, enabled: bool) -> dict[str, Any]:
        self.db.set_setting(BUDDY_PERSONA_ENABLED_KEY, "true" if enabled else "false")
        if enabled:
            self._seed_attempted = False
            self.seed_from_chat_history()
        return self.get_settings()

    def get_settings(self) -> dict[str, Any]:
        if self.is_enabled() and not self._seed_attempted:
            self.seed_from_chat_history()
        profile = self._load_profile()
        return {
            "enabled": self.is_enabled(),
            "samples_count": int(profile.get("sample_count", 0) or 0),
        }

    def _load_profile(self) -> dict[str, Any]:
        raw = self.db.get_setting(BUDDY_STYLE_PROFILE_KEY)
        if not raw:
            return {}
        try:
            data = json.loads(raw)
            return data if isinstance(data, dict) else {}
        except (ValueError, TypeError):
            return {}

    def _save_profile(self, profile: dict[str, Any]) -> None:
        self.db.set_setting(
            BUDDY_STYLE_PROFILE_KEY,
            json.dumps(profile, ensure_ascii=False, separators=(",", ":")),
        )

    @staticmethod
    def _clean_user_text(raw_text: str) -> str:
        text = (raw_text or "").strip()
        if not text:
            return ""
        text = re.sub(r"^\[Workspace actif\s*:[^\]]*\]\s*", "", text).strip()
        if not text or text.startswith("/") or text.startswith("["):
            return ""
        text = re.sub(r"```[\s\S]*?```", " ", text)
        text = re.sub(r"`[^`]*`", " ", text)
        text = re.sub(r"https?://\S+", " ", text)
        text = re.sub(r"(?<!\w)(?:~|/)?[\w.\-]+(?:/[\w.\-]+){1,}", " ", text)
        text = re.sub(r"\s+", " ", text).strip()
        if len(text) < 2:
            return ""
        return text

    @staticmethod
    def _ema(prev: float | None, value: float, alpha: float = 0.25) -> float:
        if prev is None:
            return round(value, 3)
        return round(prev * (1.0 - alpha) + value * alpha, 3)

    def _apply_sample(self, profile: dict[str, Any], cleaned: str) -> int:
        sample_count = int(profile.get("sample_count", 0) or 0) + 1
        words = re.findall(r"[\w'’-]+", cleaned.lower())
        word_count = len(words)

        alpha_chars = [ch for ch in cleaned if ch.isalpha()]
        is_lowercase = (
            1.0 if (not alpha_chars or sum(1 for ch in alpha_chars if ch.isupper()) <= 0) else 0.0
        )
        has_exclam = 1.0 if ("!" in cleaned or "?" in cleaned) else 0.0
        franglais_hits = sum(1 for w in words if w in _FRANGLAIS_TERMS)
        franglais_val = 1.0 if franglais_hits > 0 else 0.0

        profile["sample_count"] = sample_count
        profile["avg_words"] = self._ema(profile.get("avg_words"), float(word_count))
        profile["lowercase_ratio"] = self._ema(profile.get("lowercase_ratio"), is_lowercase)
        profile["exclam_ratio"] = self._ema(profile.get("exclam_ratio"), has_exclam)
        profile["franglais_ratio"] = self._ema(profile.get("franglais_ratio"), franglais_val)

        casual_counts: dict[str, int] = dict(profile.get("casual_counts") or {})
        for term, pat in _CASUAL_PATTERNS:
            if pat.search(cleaned):
                casual_counts[term] = int(casual_counts.get(term, 0)) + 1
        if len(casual_counts) > 20:
            casual_counts = dict(sorted(casual_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:20])
        profile["casual_counts"] = casual_counts

        emoji_counts: dict[str, int] = dict(profile.get("emoji_counts") or {})
        for match in _EMOJI_RE.findall(cleaned):
            for ch in match:
                emoji_counts[ch] = int(emoji_counts.get(ch, 0)) + 1
        if len(emoji_counts) > 8:
            emoji_counts = dict(sorted(emoji_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:8])
        profile["emoji_counts"] = emoji_counts

        samples = list(profile.get("recent_samples") or [])
        samples.append(cleaned[:90])
        profile["recent_samples"] = samples[-8:]
        return sample_count

    def seed_from_chat_history(self, limit: int = 200) -> int:
        """Initialise le profil une seule fois depuis les anciens messages utilisateur."""
        if not self.is_enabled():
            return 0
        self._seed_attempted = True
        profile = self._load_profile()
        if profile.get("seeded_from_history") or int(profile.get("sample_count", 0) or 0) > 0:
            return 0
        try:
            with self.db._connect() as conn:
                rows = conn.execute(
                    "SELECT content FROM chat_messages WHERE role = 'user' ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        except Exception:
            return 0

        absorbed = 0
        for row in reversed(rows):
            cleaned = self._clean_user_text(str(row["content"] or ""))
            if not cleaned:
                continue
            self._apply_sample(profile, cleaned)
            absorbed += 1

        if absorbed > 0:
            profile["seeded_from_history"] = True
            self._save_profile(profile)
        return absorbed

    def absorb_external_messages(self, texts: list[str], limit: int = 500) -> int:
        """Enrichit le profil de style a partir d'une archive externe (messages de l'utilisateur)."""
        if not self.is_enabled() or not texts:
            return 0
        profile = self._load_profile()
        absorbed = 0
        for raw_text in texts[:limit]:
            cleaned = self._clean_user_text(raw_text)
            if not cleaned:
                continue
            self._apply_sample(profile, cleaned)
            absorbed += 1
        if absorbed > 0:
            self._save_profile(profile)
        return absorbed

    def observe_user_message(self, raw_text: str) -> bool:
        """Met a jour les statistiques de style. Retourne True si une synthese LLM est due."""
        if not self.is_enabled():
            return False
        if not self._seed_attempted:
            self.seed_from_chat_history()
        cleaned = self._clean_user_text(raw_text)
        if not cleaned:
            return False

        profile = self._load_profile()
        sample_count = self._apply_sample(profile, cleaned)
        needs_seed_summary = bool(
            profile.get("seeded_from_history")
            and not profile.get("llm_summary")
            and not profile.get("seed_summary_requested")
            and sample_count >= 3
        )
        if needs_seed_summary:
            profile["seed_summary_requested"] = True

        self._save_profile(profile)
        return needs_seed_summary or (
            sample_count > 0 and sample_count % SUMMARY_REFRESH_INTERVAL == 0
        )

    async def refresh_summary_async(self, router: Any) -> str | None:
        """Distille 1 phrase courte sur le style de l'utilisateur (sans faits personnels)."""
        if not self.is_enabled() or router is None:
            return None
        profile = self._load_profile()
        samples = [str(s).strip() for s in (profile.get("recent_samples") or []) if str(s).strip()]
        if len(samples) < 3:
            return None

        prompt = (
            "Analyse uniquement le STYLE d'expression de l'utilisateur dans ces messages "
            "(ton, registre, rythme des phrases, tics de langage). "
            "Interdiction absolue de citer des faits personnels, noms ou projets. "
            "Réponds en 1 seule phrase courte (130 caractères max) :\n"
            + "\n".join(f"- {s}" for s in samples[-8:])
        )
        try:
            delta = await router.complete(
                role="memory",
                messages=[Message(role=Role.USER, content=prompt)],
                temperature=0.2,
                thinking_mode="off",
            )
            raw = " ".join((delta.text or "").split()).strip()
            if not raw:
                return None
            summary = raw[:140].rstrip()
            latest = self._load_profile()
            latest["llm_summary"] = summary
            self._save_profile(latest)
            return summary
        except Exception:
            return None

    def render_prompt_block(self) -> str:
        """Retourne le bloc systeme ultra-compact (<= 340 chars) ou '' si desactive."""
        if not self.is_enabled():
            return ""
        if not self._seed_attempted:
            self.seed_from_chat_history()
        profile = self._load_profile()
        sample_count = int(profile.get("sample_count", 0) or 0)
        llm_summary = str(profile.get("llm_summary") or "").strip()

        if sample_count < 1 and not llm_summary:
            return _BASE_BUDDY_INSTRUCTION[:MAX_PROMPT_CHARS]

        traits: list[str] = []
        if llm_summary:
            traits.append(llm_summary)
        else:
            avg_words = float(profile.get("avg_words") or 0.0)
            if avg_words > 0 and avg_words <= 10:
                traits.append("phrases très courtes et directes")
            if float(profile.get("lowercase_ratio") or 0.0) >= 0.6:
                traits.append("style spontané sans chichi")
            if float(profile.get("franglais_ratio") or 0.0) >= 0.25:
                traits.append("un peu de franglais tech")

        casual_counts = profile.get("casual_counts") or {}
        top_terms = [
            f"« {term} »"
            for term, _ in sorted(
                casual_counts.items(),
                key=lambda kv: (-int(kv[1]), kv[0]),
            )[:5]
        ]

        extra_parts: list[str] = []
        if traits:
            extra_parts.append(", ".join(traits))
        if top_terms:
            extra_parts.append(f"expressions : {', '.join(top_terms)}")

        if not extra_parts:
            return _BASE_BUDDY_INSTRUCTION[:MAX_PROMPT_CHARS]

        style_line = f"Style utilisateur : {' ; '.join(extra_parts)}."
        combined = f"{_BASE_BUDDY_INSTRUCTION}\n{style_line}"
        if len(combined) <= MAX_PROMPT_CHARS:
            return combined

        available = MAX_PROMPT_CHARS - len(_BASE_BUDDY_INSTRUCTION) - 2
        if available <= 24:
            return _BASE_BUDDY_INSTRUCTION[:MAX_PROMPT_CHARS]
        trimmed_line = style_line[:available].rstrip(" ,;.") + "."
        return f"{_BASE_BUDDY_INSTRUCTION}\n{trimmed_line}"[:MAX_PROMPT_CHARS]
