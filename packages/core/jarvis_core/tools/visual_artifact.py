"""Outil backend permettant à Jarvis de présenter une animation 2D Motion ou un modèle 3D synchronisé à sa voix."""

from __future__ import annotations

import base64
import html
import io
import json
import math
import re
import shutil
import subprocess
import tempfile
import unicodedata
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal, get_args

from jarvis_shared.models import RiskLevel
from jarvis_shared.ws_protocol import (
    VisualArtifactPayload,
    VisualElementKind,
    VisualElementPayload,
    VisualStepPayload,
)
from pydantic import BaseModel, Field, model_validator

from ..resources import resolve_web_dist
from .component_catalog import COMPONENT_MODELS, infer_model
from .registry import ToolRegistry, ToolSpec


def _clamp_pct(val: Any, default: float = 50.0) -> float:
    """Ramene un pourcentage arbitraire (valeur absente ou invalide incluse) dans [4, 96]."""

    try:
        num = float(val)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(num):
        return default
    return round(max(4.0, min(96.0, num)), 2)


def _clamp_finite(val: float, low: float, high: float, default: float) -> float:
    try:
        num = float(val)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(num):
        return default
    return max(low, min(high, num))


_HEX_COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")
_SVG_PATH_RE = re.compile(r"^[Mm][MmLlHhVvCcSsQqTtAaZz0-9.,+\-\s]*$")
DEFAULT_ELEMENT_COLOR = "#38bdf8"

_TOPIC_STOPWORDS = frozenset(
    {
        "les",
        "des",
        "une",
        "pour",
        "dans",
        "avec",
        "sur",
        "est",
        "sont",
        "que",
        "qui",
        "quoi",
        "quel",
        "quelle",
        "quels",
        "quelles",
        "comment",
        "peux",
        "veux",
        "fais",
        "dis",
        "moi",
        "toi",
        "ton",
        "son",
        "nos",
        "vos",
        "cet",
        "cette",
        "ces",
        "mais",
        "donc",
        "alors",
        "plus",
        "pas",
        "tout",
        "tous",
        "bien",
        "tres",
        "aussi",
        "meme",
        "autre",
        "autres",
        "faire",
        "avoir",
        "etre",
        "comme",
        "sans",
        "sous",
        "vers",
        "chez",
        "par",
        "aux",
    }
)

_VISUAL_FOLLOWUP_VOCAB = frozenset(
    {
        "schema",
        "montage",
        "circuit",
        "etape",
        "etapes",
        "modele",
        "visuel",
        "animation",
        "composant",
        "composants",
        "cable",
        "cables",
        "fil",
        "fils",
        "broche",
        "broches",
        "pin",
        "gpio",
        "led",
        "resistance",
        "carte",
        "branchement",
        "brancher",
        "connecter",
        "connexion",
        "anode",
        "cathode",
        "masse",
        "gnd",
        "rejoue",
        "rejouer",
        "recommence",
        "precedent",
        "suivant",
        "dessus",
        "celui",
        "celle",
        "3d",
        "2d",
        "motion",
    }
)

_EXPLICIT_CLOSE_PHRASES = (
    "ferme la fenetre",
    "ferme le schema",
    "ferme l'animation",
    "ferme le visuel",
    "fermer la fenetre",
    "fermer le schema",
)


def _normalize_for_topic(text: str) -> str:
    stripped = unicodedata.normalize("NFKD", text or "")
    no_marks = "".join(ch for ch in stripped if unicodedata.category(ch) != "Mn")
    return no_marks.replace("\u2019", "'").lower()


def _extract_topic_tokens(text: str) -> set[str]:
    norm = _normalize_for_topic(text)
    tokens: set[str] = set()
    for tok in re.findall(r"[a-z0-9]{2,}", norm):
        if (len(tok) >= 3 or tok in {"2d", "3d"}) and tok not in _TOPIC_STOPWORDS:
            tokens.add(tok)
    return tokens


def _collect_artifact_tokens(artifact: dict[str, Any] | VisualArtifactPayload) -> set[str]:
    data = artifact.model_dump() if isinstance(artifact, VisualArtifactPayload) else artifact
    parts: list[str] = [
        str(data.get("title") or ""),
        str(data.get("subtitle") or ""),
        str(data.get("category") or ""),
    ]
    for el in data.get("elements") or []:
        if isinstance(el, dict):
            for key in ("label", "sublabel", "from_pin", "to_pin"):
                val = el.get(key)
                if val:
                    parts.append(str(val))
    for st in data.get("steps") or []:
        if isinstance(st, dict):
            for key in ("title", "annotation", "spoken_text"):
                val = st.get(key)
                if val:
                    parts.append(str(val))
    return _extract_topic_tokens(" ".join(parts))


def should_auto_close_visual_artifact(
    user_text: str, active_artifact: dict[str, Any] | VisualArtifactPayload | None
) -> bool:
    """Indique s'il faut fermer automatiquement la fenetre visuelle quand l'utilisateur change de sujet."""
    if active_artifact is None:
        return False
    clean_text = re.sub(r"^\[Workspace actif\s*:[^\]]*\]\s*", "", user_text or "").strip()
    if not clean_text:
        return False
    if clean_text.startswith("/"):
        return True
    norm_text = _normalize_for_topic(clean_text)
    if any(phrase in norm_text for phrase in _EXPLICIT_CLOSE_PHRASES):
        return True
    user_words = _extract_topic_tokens(clean_text)
    if not user_words:
        return False
    related_words = _collect_artifact_tokens(active_artifact) | _VISUAL_FOLLOWUP_VOCAB
    return user_words.isdisjoint(related_words)


def _safe_color(value: str | None, default: str = DEFAULT_ELEMENT_COLOR) -> str:
    """N'accepte qu'une couleur hexadecimale.

    Une valeur libre finit dans `fill`/`stroke` SVG : `url(http://...)` y declencherait une
    requete sortante depuis le navigateur. Le modele ne doit pas pouvoir choisir cela.
    """
    candidate = (value or "").strip()
    return candidate if _HEX_COLOR_RE.match(candidate) else default


def _safe_svg_path(value: str | None) -> str | None:
    """N'accepte qu'une chaine de commandes de chemin SVG `d` valide (sans URL, balise ni entite)."""
    if not value:
        return None
    candidate = value.strip()
    if not candidate or len(candidate) > 2000:
        return None
    return candidate if _SVG_PATH_RE.match(candidate) else None


_ELEMENT_KINDS = frozenset(get_args(VisualElementKind))


def _tolerant(cls: type[BaseModel], data: Any) -> Any:
    """Accepte les ecarts courants des petits modeles : champ a null, texte trop long.

    Un refus de validation fait disparaitre tout le schema, pour un detail sans importance.
    """
    if not isinstance(data, dict):
        return data
    clean: dict[str, Any] = {}
    for key, value in data.items():
        if value is None:
            continue
        field = cls.model_fields.get(key)
        if isinstance(value, str) and field is not None:
            limits = [m.max_length for m in field.metadata if hasattr(m, "max_length")]
            if limits:
                value = value[: limits[0]]
        clean[key] = value
    return clean


def _decoded_list(value: Any) -> Any:
    """Certains modeles envoient une liste sous forme de texte JSON."""
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


class VisualElementInput(BaseModel):
    id: str = Field(
        ...,
        min_length=1,
        max_length=64,
        description="Identifiant unique de l'élément (ex: 'rpi', 'led_1', 'wire_gpio17').",
    )
    kind: VisualElementKind = Field(
        default="node",
        description=(
            "Type de composant 2D/3D : 'board' (carte Raspberry Pi/Arduino), 'chip', 'led', 'resistor', "
            "'sensor', 'button', 'wire' (câble), 'node', 'box', 'cylinder', 'sphere', 'arrow', 'label', 'svg_path'."
        ),
    )
    model: str | None = Field(
        default=None,
        max_length=64,
        description=(
            "Modèle 3D réaliste du composant, à renseigner dès qu'il existe : "
            + ", ".join(COMPONENT_MODELS)
            + ". Absent de la liste : laisser vide (forme simple)."
        ),
    )
    label: str = Field(
        ..., min_length=1, max_length=120, description="Nom lisible affiché sur le schéma."
    )
    sublabel: str | None = Field(
        default=None, max_length=120, description="Sous-titre technique (ex: '330 Ω', 'GPIO 17')."
    )
    color: str = Field(
        default="#38bdf8",
        max_length=32,
        description="Couleur hexadécimale (ex: '#ef4444', '#22c55e', '#38bdf8').",
    )
    x: float = Field(default=50.0, description="Position horizontale normalisée 0..100.")
    y: float = Field(default=50.0, description="Position verticale normalisée 0..100.")
    z: float = Field(default=0.0, description="Hauteur 3D optionnelle (-20..20).")
    width: float = Field(default=14.0, description="Largeur normalisée (4..45).")
    height: float = Field(default=10.0, description="Hauteur normalisée (4..45).")
    from_id: str | None = Field(
        default=None,
        max_length=64,
        description="ID source d'un câble : chaque câble est un élément à part entière.",
    )
    to_id: str | None = Field(
        default=None, max_length=64, description="ID cible pour 'wire' ou 'arrow'."
    )
    from_pin: str | None = Field(
        default=None, max_length=120, description="Broche de départ (ex: 'GPIO 17 (Pin 11)')."
    )
    to_pin: str | None = Field(
        default=None, max_length=120, description="Broche d'arrivée (ex: 'Anode (+)')."
    )
    svg_path: str | None = Field(
        default=None, max_length=2000, description="Chemin SVG optionnel pour 'svg_path'."
    )

    @model_validator(mode="before")
    @classmethod
    def _accept_near_misses(cls, data: Any) -> Any:
        clean = _tolerant(cls, data)
        if not isinstance(clean, dict):
            return clean
        kind = clean.get("kind")
        if kind is not None and kind not in _ELEMENT_KINDS:
            # Souvent le nom du modele 3D (« microsd », « router ») a la place du type.
            clean.setdefault("model", str(kind))
            clean["kind"] = "node"
        if "id" in clean:
            clean.setdefault("label", clean["id"])
        return clean


class VisualStepInput(BaseModel):
    title: str = Field(..., min_length=1, max_length=160, description="Titre court de l'étape.")
    spoken_text: str = Field(
        ...,
        min_length=1,
        max_length=600,
        description="Phrase complète et concise que Jarvis prononce à voix haute pendant cette étape.",
    )
    annotation: str = Field(
        default="",
        max_length=200,
        description="Note technique courte affichée en badge sur le canevas.",
    )
    reveal_elements: list[str] = Field(
        default_factory=list,
        max_length=80,
        description="IDs des composants/câbles qui apparaissent à cette étape.",
    )
    highlight_elements: list[str] = Field(
        default_factory=list,
        max_length=80,
        description="IDs des éléments mis en avant (focus caméra / halo) à cette étape.",
    )
    active_connections: list[str] = Field(
        default_factory=list,
        max_length=80,
        description="IDs des câbles/flèches où circule un flux animé à cette étape.",
    )

    @model_validator(mode="before")
    @classmethod
    def _accept_near_misses(cls, data: Any) -> Any:
        return _tolerant(cls, data)


class PresentVisualArtifactArgs(BaseModel):
    title: str = Field(..., min_length=1, max_length=160, description="Titre du montage ou schéma.")
    subtitle: str = Field(default="", max_length=240, description="Sous-titre bref.")
    mode: Literal["2d", "3d"] = Field(
        default="3d",
        description="Mode initial : '3d' pour un montage matériel/circuit ou objet 3D, '2d' pour un schéma/flux/motion.",
    )
    category: Literal["hardware", "architecture", "algorithm", "physics", "custom"] = Field(
        default="hardware",
        description="Catégorie du visuel.",
    )
    elements: list[VisualElementInput] = Field(
        ...,
        min_length=1,
        max_length=80,
        description="Liste des composants, blocs et connexions du montage.",
    )
    steps: list[VisualStepInput] = Field(
        ...,
        min_length=1,
        max_length=30,
        description="Étapes séquentielles synchronisées avec la voix.",
    )
    auto_play: bool = Field(
        default=True,
        description="Lance automatiquement la narration vocale étape par étape.",
    )

    @model_validator(mode="before")
    @classmethod
    def _accept_near_misses(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        # Decoder avant de raccourcir : la limite d'une liste compte des elements, pas des lettres.
        clean = _tolerant(
            cls,
            {k: _decoded_list(v) if k in ("elements", "steps") else v for k, v in data.items()},
        )
        clean["mode"] = str(clean.get("mode", "")).lower()
        if clean["mode"] not in ("2d", "3d"):
            del clean["mode"]
        if clean.get("category") not in _CATEGORY_LABELS_FR:
            clean.pop("category", None)
        return clean


class VisualArtifactToolkit:
    """Expose l'outil `present_visual_artifact` pour afficher des animations 2D/3D synchronisées."""

    def __init__(self, on_ws_event: Callable[[str, dict[str, Any]], Any] | None = None) -> None:
        self.on_ws_event = on_ws_event
        self.active_artifact: VisualArtifactPayload | None = None

    def close_active_artifact(self, reason: str = "topic_change") -> bool:
        """Ferme l'artefact actif et emet l'evenement WebSocket si necessaire."""
        if self.active_artifact is None:
            return False
        self.active_artifact = None
        if self.on_ws_event is not None:
            self.on_ws_event("visual.artifact.close", {"reason": reason})
        return True

    def register_all(self, registry: ToolRegistry) -> None:
        registry.register(
            ToolSpec(
                name="present_visual_artifact",
                description=(
                    "Affiche une fenêtre dédiée avec une animation 2D Motion ou un modèle 3D interactif, "
                    "synchronisée étape par étape avec la voix de Jarvis (ex: montage Raspberry Pi, câblage GPIO, "
                    "circuit électronique, schéma d'architecture ou explication visuelle). "
                    "À utiliser UNIQUEMENT avec parcimonie lorsque la demande porte sur du matériel/électronique, "
                    "un mécanisme physique, une architecture complexe ou si l'utilisateur demande un schéma/animation."
                ),
                risk=RiskLevel.READ_ONLY,
                handler=self.present_visual_artifact,
                args_model=PresentVisualArtifactArgs,
            )
        )

    async def present_visual_artifact(self, **raw_args: Any) -> dict[str, Any]:
        args = PresentVisualArtifactArgs.model_validate(raw_args)
        input_ids = {el.id for el in args.elements}
        kinds: dict[str, VisualElementKind] = {
            # Le modele oublie souvent `kind="wire"` : deux extremites connues font un cable.
            el.id: "wire"
            if el.kind != "arrow" and el.from_id in input_ids and el.to_id in input_ids
            else el.kind
            for el in args.elements
        }
        elements = [
            VisualElementPayload(
                id=el.id,
                kind=kinds[el.id],
                model=infer_model(kinds[el.id], el.label, el.sublabel, el.model, args.category),
                label=el.label,
                sublabel=el.sublabel,
                color=_safe_color(el.color),
                x=_clamp_pct(el.x),
                y=_clamp_pct(el.y),
                z=_clamp_finite(el.z, -25.0, 25.0, 0.0),
                width=_clamp_finite(el.width, 4.0, 50.0, 14.0),
                height=_clamp_finite(el.height, 4.0, 50.0, 10.0),
                from_id=el.from_id,
                to_id=el.to_id,
                from_pin=el.from_pin,
                to_pin=el.to_pin,
                svg_path=_safe_svg_path(el.svg_path),
            )
            for el in args.elements
        ]

        known_ids = {el.id for el in elements}
        revealed_so_far: set[str] = set()
        steps: list[VisualStepPayload] = []
        for idx, st in enumerate(args.steps):
            reveal = [eid for eid in st.reveal_elements if eid in known_ids]
            revealed_so_far.update(reveal)
            steps.append(
                VisualStepPayload(
                    index=idx,
                    title=st.title,
                    spoken_text=st.spoken_text,
                    annotation=st.annotation,
                    reveal_elements=reveal,
                    highlight_elements=[eid for eid in st.highlight_elements if eid in known_ids],
                    active_connections=[eid for eid in st.active_connections if eid in known_ids],
                )
            )

        # Si certains éléments n'ont été rattachés à aucune étape, les révéler à la première étape
        unassigned = [el.id for el in elements if el.id not in revealed_so_far]
        if unassigned and steps:
            steps[0].reveal_elements = list(dict.fromkeys([*steps[0].reveal_elements, *unassigned]))

        artifact = VisualArtifactPayload(
            id=f"art_{uuid.uuid4().hex[:10]}",
            title=args.title,
            subtitle=args.subtitle,
            mode=args.mode,
            category=args.category,
            elements=elements,
            steps=steps,
            auto_play=args.auto_play,
        )

        self.active_artifact = artifact

        if self.on_ws_event is not None:
            self.on_ws_event("visual.artifact", artifact.model_dump())

        return {
            "ok": True,
            "artifact_id": artifact.id,
            "title": artifact.title,
            "mode": artifact.mode,
            "steps_count": len(steps),
            "elements_count": len(elements),
            "instruction": (
                "La fenêtre visuelle interactive est ouverte et va lire chaque étape à voix haute "
                "de façon synchronisée. Réponds maintenant à l'utilisateur en 1 seule phrase courte "
                "d'introduction sans répéter le détail des étapes."
            ),
        }


_CATEGORY_LABELS_FR: dict[str, str] = {
    "hardware": "HARDWARE & CIRCUITS",
    "architecture": "ARCHITECTURE",
    "algorithm": "ALGORITHME",
    "physics": "PHYSIQUE",
    "custom": "MOTION",
}


def _artifact_as_dict(artifact: dict[str, Any] | VisualArtifactPayload) -> dict[str, Any]:
    return artifact.model_dump() if isinstance(artifact, VisualArtifactPayload) else dict(artifact)


def format_visual_artifact_telegram_steps(
    artifact: dict[str, Any] | VisualArtifactPayload, intro_text: str = ""
) -> str:
    """Formate le recapitulatif complet etape par etape d'un artefact visuel pour Telegram."""
    data = _artifact_as_dict(artifact)
    title = str(data.get("title") or "Schema visuel").strip()
    subtitle = str(data.get("subtitle") or "").strip()
    steps = data.get("steps") or []
    header = f"{title} ({subtitle})" if subtitle else title
    lines: list[str] = [header]
    for idx, st in enumerate(steps):
        if not isinstance(st, dict):
            continue
        st_title = str(st.get("title") or f"Etape {idx + 1}").strip()
        spoken = str(st.get("spoken_text") or "").strip()
        annot = str(st.get("annotation") or "").strip()
        line = f"{idx + 1}. {st_title} : {spoken}" if spoken else f"{idx + 1}. {st_title}"
        if annot:
            line = f"{line} [{annot}]"
        lines.append(line)
    steps_block = "\n".join(lines).strip()
    clean_intro = (intro_text or "").strip()
    if not clean_intro:
        return steps_block
    if len(steps) > 0 and str(steps[0].get("title") or "") in clean_intro:
        return clean_intro
    return f"{clean_intro}\n\n{steps_block}"


def _compute_step_state(
    data: dict[str, Any], step_index: int | None
) -> tuple[set[str], set[str], set[str], dict[str, Any] | None, int]:
    elements = [e for e in (data.get("elements") or []) if isinstance(e, dict)]
    steps = [s for s in (data.get("steps") or []) if isinstance(s, dict)]
    if not steps:
        return (
            {str(e.get("id")) for e in elements if e.get("id")},
            set(),
            set(),
            None,
            0,
        )
    idx = len(steps) - 1 if step_index is None else max(0, min(len(steps) - 1, int(step_index)))
    visible: set[str] = set()
    for i in range(idx + 1):
        for eid in steps[i].get("reveal_elements") or []:
            visible.add(str(eid))
    cur = steps[idx]
    highlighted = {str(eid) for eid in (cur.get("highlight_elements") or [])}
    active_conns = {str(eid) for eid in (cur.get("active_connections") or [])}
    visible |= highlighted | active_conns
    if not visible:
        visible = {str(e.get("id")) for e in elements if e.get("id")}
    return visible, highlighted, active_conns, cur, idx


def _model_thumbnail_uri(model: Any) -> str | None:
    """Vignette du composant en data URI, ou None (modele inconnu ou interface non compilee)."""
    if model not in COMPONENT_MODELS:
        return None
    dist = resolve_web_dist()
    for folder in (dist, dist.parent / "public"):
        path = folder / "models" / f"{model}.png"
        if path.is_file():
            return "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode("ascii")
    return None


def render_visual_artifact_step_svg(
    artifact: dict[str, Any] | VisualArtifactPayload, step_index: int | None = None
) -> str:
    """Genere un document SVG 1000x620 autonome (style 60-30-10) pour une etape du visuel."""
    data = _artifact_as_dict(artifact)
    W, H = 1000, 620
    visible, highlighted, active_conns, cur_step, safe_idx = _compute_step_state(data, step_index)
    elements = [e for e in (data.get("elements") or []) if isinstance(e, dict)]
    steps = [s for s in (data.get("steps") or []) if isinstance(s, dict)]
    by_id = {str(e.get("id")): e for e in elements if e.get("id")}

    def px(val: Any) -> float:
        return (_clamp_pct(val, 50.0) / 100.0) * W

    def py(val: Any) -> float:
        # Zone libre entre la barre de titre et le bandeau d'etape.
        return 95.0 + (_clamp_pct(val, 50.0) / 100.0) * 360.0

    vis_elements = [e for e in elements if str(e.get("id")) in visible]
    connections = [e for e in vis_elements if e.get("kind") in ("wire", "arrow")]
    components = [e for e in vis_elements if e.get("kind") not in ("wire", "arrow")]

    parts: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}">',
        "<defs>",
        '<pattern id="grid" width="40" height="40" patternUnits="userSpaceOnUse">',
        '<path d="M 40 0 L 0 0 0 40" fill="none" stroke="#94a3b8" stroke-opacity="0.06" stroke-width="1"/>',
        "</pattern>",
        "</defs>",
        f'<rect width="{W}" height="{H}" fill="#060a10"/>',
        f'<rect width="{W}" height="{H}" fill="url(#grid)"/>',
    ]

    # Connexions
    for conn in connections:
        cid = str(conn.get("id") or "")
        from_el = by_id.get(str(conn.get("from_id") or ""))
        to_el = by_id.get(str(conn.get("to_id") or ""))
        x1 = px(from_el.get("x") if from_el else (_clamp_pct(conn.get("x"), 50.0) - 10))
        y1 = py(from_el.get("y") if from_el else conn.get("y"))
        x2 = px(to_el.get("x") if to_el else (_clamp_pct(conn.get("x"), 50.0) + 10))
        y2 = py(to_el.get("y") if to_el else conn.get("y"))
        dx = (x2 - x1) * 0.45
        d = f"M {x1:.1f} {y1:.1f} C {x1 + dx:.1f} {y1:.1f}, {x2 - dx:.1f} {y2:.1f}, {x2:.1f} {y2:.1f}"
        color = _safe_color(conn.get("color"))
        is_active = cid in highlighted or cid in active_conns
        sw = 4.0 if is_active else 2.5
        parts.append(
            f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{sw}" stroke-linecap="round"/>'
        )
        if cid in active_conns:
            parts.append(
                f'<path d="{d}" fill="none" stroke="#ffffff" stroke-width="2.5" stroke-dasharray="10 16" stroke-linecap="round"/>'
            )
        from_pin = str(conn.get("from_pin") or "").strip()
        to_pin = str(conn.get("to_pin") or "").strip()
        raw_lbl = (
            f"{from_pin} -> {to_pin}"
            if (from_pin and to_pin)
            else str(conn.get("label") or "").strip()
        )
        if raw_lbl:
            lbl = html.escape(raw_lbl[:32])
            lw = max(60, min(180, len(raw_lbl) * 7 + 18))
            mx, my = (x1 + x2) / 2.0, (y1 + y2) / 2.0 - 12.0
            parts.append(
                f'<rect x="{mx - lw / 2:.1f}" y="{my - 11:.1f}" width="{lw}" height="22" rx="6" fill="#0b111b" stroke="#94a3b8" stroke-opacity="0.3"/>'
                f'<text x="{mx:.1f}" y="{my + 4:.1f}" text-anchor="middle" fill="#e2e8f0" font-size="11" font-family="monospace">{lbl}</text>'
            )

    # Composants
    for el in components:
        eid = str(el.get("id") or "")
        kind = str(el.get("kind") or "node")
        cx, cy = px(el.get("x")), py(el.get("y"))
        w = max(48.0, (_clamp_finite(el.get("width", 14.0), 4.0, 50.0, 14.0) / 100.0) * W)
        h = max(36.0, (_clamp_finite(el.get("height", 10.0), 4.0, 50.0, 10.0) / 100.0) * H)
        color = _safe_color(el.get("color"))
        is_hi = eid in highlighted
        opacity = "0.75" if (highlighted and not is_hi) else "1.0"
        parts.append(f'<g opacity="{opacity}">')
        if is_hi:
            parts.append(
                f'<rect x="{cx - w / 2 - 10:.1f}" y="{cy - h / 2 - 10:.1f}" width="{w + 20:.1f}" height="{h + 20:.1f}" rx="14" fill="none" stroke="{color}" stroke-opacity="0.65" stroke-width="2"/>'
            )
        # La LED reste vectorielle pour garder sa couleur.
        is_led = kind == "led" or el.get("model") == "led"
        thumbnail = None if is_led else _model_thumbnail_uri(el.get("model"))
        if thumbnail:
            # Rangees serrees : la vignette et son nom tiennent dans une hauteur fixe.
            side = max(56.0, min(72.0, w * 0.5))
            h = side * 0.7
            parts.append(
                f'<image href="{thumbnail}" x="{cx - side / 2:.1f}" y="{cy - side / 2:.1f}" '
                f'width="{side:.1f}" height="{side:.1f}"/>'
            )
        elif kind == "board":
            parts.append(
                f'<rect x="{cx - w / 2:.1f}" y="{cy - h / 2:.1f}" width="{w:.1f}" height="{h:.1f}" rx="12" fill="#0f3d2e" stroke="{color}" stroke-width="2"/>'
                f'<rect x="{cx - 18:.1f}" y="{cy - 4:.1f}" width="36" height="28" rx="4" fill="#1e293b" stroke="#64748b"/>'
            )
        elif is_led:
            parts.append(
                f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="26" fill="{color}" fill-opacity="0.24"/>'
                f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="14" fill="{color}" stroke="#ffffff" stroke-width="1.5"/>'
            )
        elif kind == "resistor":
            parts.append(
                f'<line x1="{cx - 42:.1f}" y1="{cy:.1f}" x2="{cx + 42:.1f}" y2="{cy:.1f}" stroke="#cbd5e1" stroke-width="3"/>'
                f'<rect x="{cx - 26:.1f}" y="{cy - 10:.1f}" width="52" height="20" rx="6" fill="#e7cba9" stroke="#78350f" stroke-width="1.5"/>'
            )
        elif kind == "sphere":
            r = min(w, h) * 0.48
            parts.append(
                f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{r:.1f}" fill="#0f172a" stroke="{color}" stroke-width="2"/>'
            )
        else:
            parts.append(
                f'<rect x="{cx - w / 2:.1f}" y="{cy - h / 2:.1f}" width="{w:.1f}" height="{h:.1f}" rx="10" fill="#0f172a" stroke="{color}" stroke-width="2"/>'
            )
        label = html.escape(str(el.get("label") or "")[:40])
        sublabel = html.escape(str(el.get("sublabel") or "")[:40])
        parts.append(
            f'<text x="{cx:.1f}" y="{cy + h / 2 + 18:.1f}" text-anchor="middle" fill="#f8fafc" font-size="13" font-weight="600" font-family="sans-serif">{label}</text>'
        )
        if sublabel:
            parts.append(
                f'<text x="{cx:.1f}" y="{cy + h / 2 + 34:.1f}" text-anchor="middle" fill="#94a3b8" font-size="11" font-family="monospace">{sublabel}</text>'
            )
        parts.append("</g>")

    # Barre superieure epuree
    cat_label = html.escape(
        _CATEGORY_LABELS_FR.get(str(data.get("category") or "hardware"), "MOTION")
    )
    title = html.escape(str(data.get("title") or "")[:70])
    subtitle = html.escape(str(data.get("subtitle") or "")[:80])
    parts.append(
        '<rect x="16" y="14" width="968" height="44" rx="10" fill="#0b111b" fill-opacity="0.88" stroke="#94a3b8" stroke-opacity="0.18"/>'
        f'<text x="32" y="41" fill="#94a3b8" font-size="11" font-family="monospace">{cat_label}</text>'
        f'<text x="195" y="41" fill="#f8fafc" font-size="15" font-weight="600" font-family="sans-serif">{title}</text>'
    )
    if subtitle:
        parts.append(
            f'<text x="968" y="41" text-anchor="end" fill="#94a3b8" font-size="12" font-family="sans-serif">{subtitle}</text>'
        )

    # Dock inferieur d'etape
    if cur_step and steps:
        total = len(steps)
        parts.append(
            '<rect x="160" y="514" width="680" height="90" rx="12" fill="#0b111b" fill-opacity="0.9" stroke="#94a3b8" stroke-opacity="0.18"/>'
        )
        rail_w = 648.0
        gap = 6.0
        seg_w = (rail_w - gap * max(0, total - 1)) / max(1, total)
        for i in range(total):
            sx = 176.0 + i * (seg_w + gap)
            sc = "#38bdf8" if i == safe_idx else ("#1d4ed8" if i < safe_idx else "#1e293b")
            parts.append(
                f'<rect x="{sx:.1f}" y="526" width="{seg_w:.1f}" height="4" rx="2" fill="{sc}"/>'
            )
        counter = f"{safe_idx + 1:02d} / {total:02d}"
        st_title = html.escape(str(cur_step.get("title") or "")[:52])
        spoken = html.escape(str(cur_step.get("spoken_text") or "")[:95])
        parts.append(
            f'<text x="176" y="554" fill="#94a3b8" font-size="11" font-family="monospace">{counter}</text>'
            f'<text x="236" y="554" fill="#f8fafc" font-size="14" font-weight="600" font-family="sans-serif">{st_title}</text>'
            f'<text x="176" y="580" fill="#cbd5e1" font-size="12" font-family="sans-serif">{spoken}</text>'
        )

    parts.append("</svg>")
    return "\n".join(parts)


def _render_step_png_pillow(
    artifact: dict[str, Any] | VisualArtifactPayload, step_index: int | None = None
) -> bytes | None:
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        return None
    data = _artifact_as_dict(artifact)
    W, H = 1000, 620
    visible, highlighted, active_conns, cur_step, safe_idx = _compute_step_state(data, step_index)
    elements = [e for e in (data.get("elements") or []) if isinstance(e, dict)]
    steps = [s for s in (data.get("steps") or []) if isinstance(s, dict)]
    by_id = {str(e.get("id")): e for e in elements if e.get("id")}

    img = Image.new("RGB", (W, H), "#060a10")
    draw = ImageDraw.Draw(img)
    for gx in range(0, W, 40):
        draw.line([(gx, 0), (gx, H)], fill=(18, 28, 42), width=1)
    for gy in range(0, H, 40):
        draw.line([(0, gy), (W, gy)], fill=(18, 28, 42), width=1)

    def px(val: Any) -> float:
        return (_clamp_pct(val, 50.0) / 100.0) * W

    def py(val: Any) -> float:
        return (_clamp_pct(val, 50.0) / 100.0) * H

    vis_elements = [e for e in elements if str(e.get("id")) in visible]
    for conn in vis_elements:
        if conn.get("kind") not in ("wire", "arrow"):
            continue
        from_el = by_id.get(str(conn.get("from_id") or ""))
        to_el = by_id.get(str(conn.get("to_id") or ""))
        x1 = px(from_el.get("x") if from_el else (_clamp_pct(conn.get("x"), 50.0) - 10))
        y1 = py(from_el.get("y") if from_el else conn.get("y"))
        x2 = px(to_el.get("x") if to_el else (_clamp_pct(conn.get("x"), 50.0) + 10))
        y2 = py(to_el.get("y") if to_el else conn.get("y"))
        color = _safe_color(conn.get("color"))
        cid = str(conn.get("id") or "")
        draw.line([(x1, y1), (x2, y2)], fill=color, width=4 if cid in active_conns else 2)

    for el in vis_elements:
        if el.get("kind") in ("wire", "arrow"):
            continue
        cx, cy = px(el.get("x")), py(el.get("y"))
        w = max(48.0, (_clamp_finite(el.get("width", 14.0), 4.0, 50.0, 14.0) / 100.0) * W)
        h = max(36.0, (_clamp_finite(el.get("height", 10.0), 4.0, 50.0, 10.0) / 100.0) * H)
        color = _safe_color(el.get("color"))
        draw.rectangle(
            [cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2],
            fill="#0f172a",
            outline=color,
            width=3 if str(el.get("id")) in highlighted else 2,
        )
        draw.text((cx - w / 2 + 8, cy - 6), str(el.get("label") or "")[:28], fill="#f8fafc")

    draw.rectangle([16, 14, 984, 58], fill="#0b111b", outline="#1e293b")
    draw.text((32, 30), str(data.get("title") or "")[:70], fill="#f8fafc")
    if cur_step and steps:
        draw.rectangle([160, 514, 840, 604], fill="#0b111b", outline="#1e293b")
        draw.text(
            (176, 534),
            f"{safe_idx + 1:02d}/{len(steps):02d} - {cur_step.get('title', '')}",
            fill="#38bdf8",
        )
        draw.text((176, 562), str(cur_step.get("spoken_text") or "")[:85], fill="#cbd5e1")

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _render_step_png_bytes(
    artifact: dict[str, Any] | VisualArtifactPayload, step_index: int | None = None
) -> bytes | None:
    svg = render_visual_artifact_step_svg(artifact, step_index)
    rsvg_bin = shutil.which("rsvg-convert")
    if rsvg_bin:
        try:
            proc = subprocess.run(
                [rsvg_bin, "-w", "1000", "-h", "620"],
                input=svg.encode("utf-8"),
                capture_output=True,
                timeout=6.0,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.startswith(b"\x89PNG"):
                return proc.stdout
        except Exception:
            pass
    return _render_step_png_pillow(artifact, step_index)


def render_visual_artifact_media(
    artifact: dict[str, Any] | VisualArtifactPayload,
) -> tuple[bytes, str, str] | None:
    """Genere une animation MP4 etape par etape (ou un PNG en repli) pour Telegram."""
    data = _artifact_as_dict(artifact)
    steps = [s for s in (data.get("steps") or []) if isinstance(s, dict)]
    indices: list[int | None] = list(range(len(steps))) if steps else [None]
    frames: list[bytes] = []
    for idx in indices:
        png = _render_step_png_bytes(data, idx)
        if png:
            frames.append(png)
    if not frames:
        return None

    ffmpeg_bin = shutil.which("ffmpeg")
    if len(frames) >= 2 and ffmpeg_bin:
        try:
            with tempfile.TemporaryDirectory(prefix="jarvis_tg_motion_") as tmpdir:
                tmp_path = Path(tmpdir)
                for i, frame_bytes in enumerate(frames):
                    (tmp_path / f"frame_{i:02d}.png").write_bytes(frame_bytes)
                out_mp4 = tmp_path / "motion.mp4"
                proc = subprocess.run(
                    [
                        ffmpeg_bin,
                        "-y",
                        "-hide_banner",
                        "-loglevel",
                        "error",
                        "-framerate",
                        "0.45",
                        "-i",
                        str(tmp_path / "frame_%02d.png"),
                        "-vf",
                        "fps=12,format=yuv420p",
                        "-c:v",
                        "libx264",
                        "-preset",
                        "ultrafast",
                        "-crf",
                        "23",
                        "-movflags",
                        "+faststart",
                        "-an",
                        str(out_mp4),
                    ],
                    capture_output=True,
                    timeout=10.0,
                    check=False,
                )
                if proc.returncode == 0 and out_mp4.is_file() and out_mp4.stat().st_size > 0:
                    return (out_mp4.read_bytes(), "motion.mp4", "animation")
        except Exception:
            pass

    return (frames[-1], "schema.png", "photo")
