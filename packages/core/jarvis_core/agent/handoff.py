"""Contrat de handoff deterministe entre sous-agents et orchestrateur."""

from __future__ import annotations

import json
import re
from typing import Any

from jarvis_shared.rest_models import SubtaskHandoff
from pydantic import ValidationError

_OUTER_UNTRUSTED_RE = re.compile(
    r"^\s*<untrusted\b[^>]*>(.*)</untrusted>\s*$", re.DOTALL | re.IGNORECASE
)
_ANY_UNTRUSTED_TAG_RE = re.compile(r"</?untrusted\b[^>]*>", re.IGNORECASE)
_FENCED_JSON_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL | re.IGNORECASE)
_SOURCE_MARKER_RE = re.compile(
    r"(https?://|file://|/[\w./-]+|[\w.-]+\.(?:py|ts|tsx|js|jsx|json|md|yaml|yml|toml|sql|sh)\b|"
    r"pytest|vitest|mypy|ruff|tsc|curl|tool:|source:|fact_|run_|appr_)",
    re.IGNORECASE,
)
_NOT_VERIFIED_RE = re.compile(r"\bNOT\s+VERIFIED\b", re.IGNORECASE)

_HANDOFF_KEYS = frozenset({"task_id", "from_role", "status", "output", "done_check"})


def _unwrap_untrusted(raw_text: str) -> str:
    text = (raw_text or "").strip()
    m = _OUTER_UNTRUSTED_RE.match(text)
    if m:
        text = m.group(1).strip()
    return _ANY_UNTRUSTED_TAG_RE.sub("", text).strip()


def _extract_handoff_json(text: str) -> dict[str, Any] | None:
    for match in reversed(list(_FENCED_JSON_RE.finditer(text))):
        try:
            obj = json.loads(match.group(1))
            if isinstance(obj, dict) and (_HANDOFF_KEYS & set(obj.keys())):
                if "done_check" in obj or "evidence" in obj or "from_role" in obj or "from" in obj:
                    return obj
        except json.JSONDecodeError:
            continue

    decoder = json.JSONDecoder()
    for pos in range(len(text) - 1, -1, -1):
        if text[pos] != "{":
            continue
        try:
            obj, _ = decoder.raw_decode(text, pos)
            if isinstance(obj, dict) and (
                "done_check" in obj
                or ("status" in obj and ("evidence" in obj or "from_role" in obj or "from" in obj))
            ):
                return obj
        except json.JSONDecodeError:
            continue
    return None


def contains_handoff_payload(raw_output: str | dict[str, Any]) -> bool:
    """Indique si une sortie contient une tentative de payload handoff JSON."""
    if isinstance(raw_output, dict):
        return bool(
            "done_check" in raw_output
            or (
                "status" in raw_output
                and ("evidence" in raw_output or "from_role" in raw_output or "from" in raw_output)
            )
        )
    cleaned = _unwrap_untrusted(raw_output)
    return _extract_handoff_json(cleaned) is not None


def _normalize_raw_dict(
    raw: dict[str, Any], *, expected_task_id: str, from_role: str, to_role: str
) -> dict[str, Any]:
    data = dict(raw)
    if "from" in data and "from_role" not in data:
        data["from_role"] = data.pop("from")
    if "to" in data and "to_role" not in data:
        data["to_role"] = data.pop("to")
    if not data.get("from_role"):
        data["from_role"] = from_role
    if not data.get("to_role"):
        data["to_role"] = to_role
    if not data.get("task_id"):
        data["task_id"] = expected_task_id
    return data


def check_sourcing_compliance(handoff: SubtaskHandoff, role_profile: str) -> list[str]:
    """Pour research/writer en statut ready, exige une source identifiable ou le marqueur NOT VERIFIED."""
    profile = (role_profile or handoff.from_role or "").strip().lower()
    if profile not in ("research", "writer") or handoff.status != "ready":
        return []
    combined_evidence = " ".join(str(e).strip() for e in handoff.evidence if str(e).strip())
    if _NOT_VERIFIED_RE.search(handoff.output) or _NOT_VERIFIED_RE.search(combined_evidence):
        return []
    if _SOURCE_MARKER_RE.search(combined_evidence):
        return []
    return [
        f"Sourcing manquant pour le profil '{profile}' : chaque affirmation factuelle doit "
        "citer une source verifiable (URL, fichier, sortie d'outil/test) dans `evidence` "
        "ou etre marquee explicitement `NOT VERIFIED`."
    ]


def parse_and_validate_handoff(
    raw_output: str | dict[str, Any],
    *,
    expected_task_id: str,
    from_role: str,
    to_role: str = "orchestrator",
    role_profile: str = "",
) -> tuple[SubtaskHandoff | None, list[str]]:
    """Valide de maniere strictement deterministe un contrat de handoff entre agents."""
    if isinstance(raw_output, dict):
        extracted: dict[str, Any] | None = raw_output
    else:
        cleaned = _unwrap_untrusted(raw_output)
        extracted = _extract_handoff_json(cleaned)

    if extracted is None:
        return None, [
            "Contrat de handoff JSON absent. Champs requis : task_id, from_role, to_role, "
            "status (ready|blocked|needs_decision), output, evidence, done_check (status pass|fail + reason), open_questions."
        ]

    normalized = _normalize_raw_dict(
        extracted,
        expected_task_id=expected_task_id,
        from_role=from_role,
        to_role=to_role,
    )

    try:
        handoff = SubtaskHandoff.model_validate(normalized)
    except ValidationError as exc:
        errs = [
            f"{'.'.join(str(p) for p in err.get('loc', ()))}: {err.get('msg', 'invalide')}"
            for err in exc.errors()
        ]
        return None, errs

    errors: list[str] = []
    if expected_task_id and handoff.task_id != expected_task_id:
        errors.append(
            f"task_id discordant : recu '{handoff.task_id}', attendu '{expected_task_id}'."
        )

    clean_output = handoff.output.strip()
    if not clean_output:
        errors.append("Le champ `output` ne peut pas etre vide.")

    non_empty_evidence = [e.strip() for e in handoff.evidence if str(e).strip()]
    clean_questions = [q.strip() for q in handoff.open_questions if str(q).strip()]

    if handoff.status == "ready":
        if not non_empty_evidence:
            errors.append(
                "Handoff rejete : `evidence` ne peut pas etre vide lorsque `status` vaut 'ready'."
            )
        if handoff.done_check.status != "pass":
            errors.append(
                "Handoff rejete : `done_check.status` doit valoir 'pass' lorsque `status` vaut 'ready'."
            )
        errors.extend(check_sourcing_compliance(handoff, role_profile or from_role))
    else:
        # blocked | needs_decision
        if not handoff.done_check.reason.strip() and not clean_questions:
            errors.append(
                f"Handoff '{handoff.status}' invalide : fournir `done_check.reason` ou au moins une `open_questions`."
            )

    if errors:
        return None, errors

    return handoff.model_copy(
        update={
            "output": clean_output,
            "evidence": non_empty_evidence,
            "open_questions": clean_questions,
        }
    ), []


HANDOFF_SYSTEM_INSTRUCTION = (
    "SOURCING STRICT :\n"
    "- Lie chaque affirmation factuelle a une source concrete (URL, chemin de fichier, sortie de test ou d'outil) "
    "ou marque-la explicitement `NOT VERIFIED`.\n"
    "CONTRAT DE HANDOFF :\n"
    "- Termine ta reponse par un bloc JSON strict respectant le schema :\n"
    "```json\n"
    '{"task_id":"<id>","from_role":"<profil>","to_role":"orchestrator",'
    '"status":"ready|blocked|needs_decision","output":"synthese factuelle",'
    '"evidence":["source ou sortie de test"],"done_check":{"status":"pass|fail","reason":"motif"},'
    '"open_questions":[]}\n'
    "```\n"
    "- Un statut `ready` exige `evidence` non vide et `done_check.status`='pass'. "
    "En cas d'ambiguite ou de blocage externe, utilise `needs_decision` ou `blocked` avec `open_questions` ou `done_check.reason`."
)
