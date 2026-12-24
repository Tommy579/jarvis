"""Tests de l'outil present_visual_artifact et de l'émission WebSocket associée."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from jarvis_core.runtime import build_runtime
from jarvis_core.tools.component_catalog import COMPONENT_MODELS, infer_model
from jarvis_core.tools.visual_artifact import (
    PresentVisualArtifactArgs,
    VisualArtifactToolkit,
    format_visual_artifact_telegram_steps,
    render_visual_artifact_media,
    render_visual_artifact_step_svg,
    should_auto_close_visual_artifact,
)
from jarvis_shared.models import ToolCall
from jarvis_shared.ws_protocol import ServerWsEvent
from pydantic import TypeAdapter, ValidationError


@pytest.mark.asyncio
async def test_present_visual_artifact_raspberry_pi_led(tmp_path: Path) -> None:
    emitted: list[tuple[str, dict[str, Any]]] = []

    def _on_ws_event(event_type: str, payload: dict[str, Any]) -> None:
        emitted.append((event_type, payload))

    rt = build_runtime(
        data_dir=tmp_path / "data",
        config_dir=Path(__file__).resolve().parents[1] / "config",
        allow_offline=True,
        on_ws_event=_on_ws_event,
    )

    spec = rt.tool_registry.get("present_visual_artifact")
    assert spec is not None

    args = {
        "title": "Montage LED + Résistance sur Raspberry Pi",
        "subtitle": "GPIO 17 (Pin 11) vers GND (Pin 6)",
        "mode": "3d",
        "category": "hardware",
        "elements": [
            {
                "id": "rpi",
                "kind": "board",
                "label": "Raspberry Pi",
                "x": 25,
                "y": 55,
                "width": 24,
                "height": 28,
            },
            {
                "id": "res",
                "kind": "resistor",
                "label": "Résistance",
                "sublabel": "330 Ω",
                "x": 55,
                "y": 42,
            },
            {
                "id": "led",
                "kind": "led",
                "label": "LED Rouge",
                "color": "#ef4444",
                "x": 78,
                "y": 55,
            },
            {
                "id": "w1",
                "kind": "wire",
                "label": "GPIO 17",
                "from_id": "rpi",
                "to_id": "res",
                "from_pin": "GPIO 17",
                "to_pin": "Entrée",
                "color": "#f59e0b",
            },
            {
                "id": "w2",
                "kind": "wire",
                "label": "Anode",
                "from_id": "res",
                "to_id": "led",
                "color": "#ef4444",
            },
            {
                "id": "w3",
                "kind": "wire",
                "label": "GND",
                "from_id": "led",
                "to_id": "rpi",
                "from_pin": "Cathode (-)",
                "to_pin": "GND (Pin 6)",
                "color": "#38bdf8",
            },
        ],
        "steps": [
            {
                "title": "Préparer le Raspberry Pi",
                "spoken_text": "On commence par repérer la broche GPIO 17 et une broche de masse sur le Raspberry Pi.",
                "annotation": "Pin 11 = GPIO 17 · Pin 6 = GND",
                "reveal_elements": ["rpi"],
                "highlight_elements": ["rpi"],
            },
            {
                "title": "Placer la résistance 330 Ω",
                "spoken_text": "Relie la broche GPIO 17 à la résistance de 330 ohms pour limiter le courant.",
                "reveal_elements": ["res", "w1"],
                "highlight_elements": ["res", "w1"],
                "active_connections": ["w1"],
            },
            {
                "title": "Connecter la LED et la masse",
                "spoken_text": "Branche la patte longue de la LED après la résistance et ramène la patte courte vers GND.",
                "reveal_elements": ["led", "w2", "w3"],
                "highlight_elements": ["led"],
                "active_connections": ["w1", "w2", "w3"],
            },
        ],
    }

    res = await rt.tool_registry.execute(
        ToolCall(id="tc-vis-1", name="present_visual_artifact", arguments=args)
    )
    assert res.is_error is False
    assert res.output["ok"] is True
    assert res.output["steps_count"] == 3
    assert res.output["elements_count"] == 6

    assert len(emitted) == 1
    ev_type, ev_payload = emitted[0]
    assert ev_type == "visual.artifact"

    adapter = TypeAdapter(ServerWsEvent)
    validated = adapter.validate_python({"type": ev_type, "payload": ev_payload})
    assert validated.type == "visual.artifact"
    assert len(validated.payload.steps) == 3
    assert validated.payload.steps[2].active_connections == ["w1", "w2", "w3"]


@pytest.mark.asyncio
async def test_colors_are_sanitized_and_positions_clamped() -> None:
    emitted: list[dict[str, Any]] = []
    toolkit = VisualArtifactToolkit(on_ws_event=lambda _event, payload: emitted.append(payload))

    await toolkit.present_visual_artifact(
        title="Test",
        elements=[
            {
                "id": "a",
                "label": "A",
                "color": "url(http://evil.test/x.png)",
                "x": 999,
                "y": -5,
                "z": 99,
            },
            {"id": "b", "label": "B", "color": "#ef4444"},
        ],
        steps=[
            {
                "title": "Etape 1",
                "spoken_text": "Voici A.",
                "reveal_elements": ["a", "inconnu"],
                "highlight_elements": ["inconnu"],
            }
        ],
    )

    payload = emitted[0]
    first = payload["elements"][0]
    assert first["color"] == "#38bdf8"
    assert first["x"] == 96.0
    assert first["y"] == 4.0
    assert first["z"] == 25.0
    assert payload["elements"][1]["color"] == "#ef4444"
    # "b" n'est reference par aucune etape : l'outil le revele a la premiere etape.
    assert payload["steps"][0]["reveal_elements"] == ["a", "b"]
    assert payload["steps"][0]["highlight_elements"] == []


@pytest.mark.asyncio
async def test_elements_not_referenced_are_revealed_in_first_step() -> None:
    emitted: list[dict[str, Any]] = []
    toolkit = VisualArtifactToolkit(on_ws_event=lambda _event, payload: emitted.append(payload))

    await toolkit.present_visual_artifact(
        title="T",
        elements=[{"id": "a", "label": "A"}, {"id": "b", "label": "B"}],
        steps=[{"title": "E1", "spoken_text": "s"}, {"title": "E2", "spoken_text": "s"}],
    )

    assert [element["id"] for element in emitted[0]["elements"]] == ["a", "b"]
    assert set(emitted[0]["steps"][0]["reveal_elements"]) == {"a", "b"}


def test_oversized_payload_is_rejected() -> None:
    with pytest.raises(ValidationError):
        PresentVisualArtifactArgs(
            title="T",
            elements=[{"id": f"e{i}", "label": "x"} for i in range(81)],
            steps=[{"title": "E", "spoken_text": "s"}],
        )


@pytest.mark.asyncio
async def test_should_auto_close_visual_artifact_on_topic_change() -> None:
    emitted: list[tuple[str, dict[str, Any]]] = []
    toolkit = VisualArtifactToolkit(on_ws_event=lambda ev, payload: emitted.append((ev, payload)))

    await toolkit.present_visual_artifact(
        title="Montage LED sur Raspberry Pi",
        subtitle="GPIO 17 vers GND",
        elements=[
            {"id": "rpi", "kind": "board", "label": "Raspberry Pi"},
            {"id": "led", "kind": "led", "label": "LED Rouge"},
        ],
        steps=[
            {
                "title": "Connexion",
                "spoken_text": "Branche la LED sur la broche GPIO 17.",
                "reveal_elements": ["rpi", "led"],
            }
        ],
    )
    assert toolkit.active_artifact is not None

    assert (
        should_auto_close_visual_artifact(
            "Et sur quelle broche brancher la LED ?", toolkit.active_artifact
        )
        is False
    )
    assert (
        should_auto_close_visual_artifact(
            "Mets ma playlist sur Apple Music", toolkit.active_artifact
        )
        is True
    )
    assert (
        should_auto_close_visual_artifact("Quel temps fait-il demain ?", toolkit.active_artifact)
        is True
    )
    assert should_auto_close_visual_artifact("/clear", toolkit.active_artifact) is True

    assert toolkit.close_active_artifact(reason="topic_change") is True
    assert toolkit.active_artifact is None
    assert emitted[-1] == ("visual.artifact.close", {"reason": "topic_change"})
    # Deja fermee : aucun nouvel evenement emis
    assert toolkit.close_active_artifact(reason="topic_change") is False
    assert len(emitted) == 2


@pytest.mark.asyncio
async def test_telegram_visual_artifact_rendering_and_gateway_delivery() -> None:
    from jarvis_core.channels.telegram import TelegramGateway

    toolkit = VisualArtifactToolkit()
    await toolkit.present_visual_artifact(
        title="Montage LED sur Raspberry Pi",
        subtitle="GPIO 17 vers GND",
        elements=[
            {"id": "rpi", "kind": "board", "label": "Raspberry Pi", "x": 28, "y": 50},
            {
                "id": "led",
                "kind": "led",
                "label": "LED Rouge",
                "color": "#ef4444",
                "x": 74,
                "y": 50,
            },
            {
                "id": "w1",
                "kind": "wire",
                "label": "GPIO 17",
                "from_id": "rpi",
                "to_id": "led",
                "from_pin": "GPIO 17",
                "to_pin": "Anode",
            },
        ],
        steps=[
            {
                "title": "Placer la carte",
                "spoken_text": "Repère la broche GPIO 17 sur le Raspberry Pi.",
                "annotation": "Pin 11",
                "reveal_elements": ["rpi"],
                "highlight_elements": ["rpi"],
            },
            {
                "title": "Relier la LED",
                "spoken_text": "Connecte la LED Rouge à la broche GPIO 17.",
                "reveal_elements": ["led", "w1"],
                "highlight_elements": ["led"],
                "active_connections": ["w1"],
            },
        ],
    )
    assert toolkit.active_artifact is not None

    formatted = format_visual_artifact_telegram_steps(
        toolkit.active_artifact, "Voici le montage demandé."
    )
    assert "Voici le montage demandé." in formatted
    assert (
        "1. Placer la carte : Repère la broche GPIO 17 sur le Raspberry Pi. [Pin 11]" in formatted
    )
    assert "2. Relier la LED : Connecte la LED Rouge à la broche GPIO 17." in formatted

    svg = render_visual_artifact_step_svg(toolkit.active_artifact, 1)
    assert "<svg" in svg
    assert "Raspberry Pi" in svg
    assert "LED Rouge" in svg

    media = render_visual_artifact_media(toolkit.active_artifact)
    assert media is not None
    media_bytes, media_name, media_kind = media
    assert len(media_bytes) > 100
    assert media_kind in ("animation", "photo")
    assert media_name in ("motion.mp4", "schema.png")

    pending = [media]

    async def _fake_on_text(_txt: str) -> str:
        return formatted

    gw = TelegramGateway(
        bot_token="123456:ABCDEF_fake_token_1234567890",
        allowed_chat_id=42,
        on_text=_fake_on_text,
        pop_visual_media=lambda: pending.pop(0) if pending else None,
    )
    res = await gw.handle_text(42, "Explique le montage LED", user_id=42)
    assert res.authorized is True
    assert res.media_bytes == media_bytes
    assert res.media_filename == media_name
    assert res.media_kind == media_kind
    assert "1. Placer la carte" in res.reply_text


def test_component_catalog_matches_shipped_models() -> None:
    root = Path(__file__).resolve().parents[1] / "web"
    ports = json.loads((root / "src/visual/componentCatalog.json").read_text(encoding="utf-8"))
    assert set(ports) == set(COMPONENT_MODELS)
    for model in COMPONENT_MODELS:
        assert (root / "public/models" / f"{model}.glb").read_bytes()[:4] == b"glTF"
        assert (root / "public/models" / f"{model}.png").is_file()


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        ("Raspberry Pi 5", "raspberry_pi_5"),
        ("Raspberry Pi 4 Model B", "raspberry_pi_4"),
        ("Raspberry Pi Zero 2 W", "raspberry_pi_zero"),
        ("Raspberry Pi Pico", "pico"),
        ("Boîtier + ventilo", "pi_case"),
        ("Alim USB-C 27 W", "power_adapter"),
        ("microSD 64 Go", "microsd"),
        ("SSD NVMe (option)", "ssd_nvme"),
        ("Dongle USB Wi-Fi", "usb_dongle"),
        ("Box / routeur", "router"),
        ("Téléphone / PC / tablette", "devices"),
        ("Résistance 330 Ω", "resistor"),
        ("Caméra Pi", "pi_camera"),
        ("Module inconnu XJ-9", None),
    ],
)
def test_infer_model_from_label(label: str, expected: str | None) -> None:
    assert infer_model("node", label) == expected


def test_infer_model_prefers_valid_request_and_ignores_unknown() -> None:
    assert infer_model("node", "Carte", requested="arduino_uno") == "arduino_uno"
    assert infer_model("node", "Carte", requested="../../etc/passwd") is None
    assert infer_model("wire", "Câble LED", requested="led") is None
    assert infer_model("node", "Pile d'appels", category="algorithm") is None


@pytest.mark.asyncio
async def test_connections_without_kind_become_wires() -> None:
    emitted: list[dict[str, Any]] = []
    toolkit = VisualArtifactToolkit(on_ws_event=lambda _event, payload: emitted.append(payload))
    await toolkit.present_visual_artifact(
        title="T",
        elements=[
            {"id": "rpi", "label": "Raspberry Pi 5"},
            {"id": "psu", "label": "Alimentation"},
            {"id": "w", "label": "USB-C", "from_id": "psu", "to_id": "rpi"},
            {"id": "orphan", "label": "Module X", "from_id": "psu", "to_id": "absent"},
        ],
        steps=[{"title": "E", "spoken_text": "s"}],
    )
    elements = {el["id"]: el for el in emitted[0]["elements"]}
    assert elements["w"]["kind"] == "wire"
    assert elements["w"]["model"] is None
    assert elements["orphan"]["kind"] == "node"
    assert elements["rpi"]["model"] == "raspberry_pi_5"
    assert "data:image/png;base64," in render_visual_artifact_step_svg(emitted[0])


@pytest.mark.asyncio
async def test_near_miss_arguments_from_small_models_still_open_the_view() -> None:
    """Appel reel d'un modele gratuit : `kind` recevait le nom du modele 3D."""
    emitted: list[dict[str, Any]] = []
    toolkit = VisualArtifactToolkit(on_ws_event=lambda _event, payload: emitted.append(payload))
    await toolkit.present_visual_artifact(
        title="T" * 300,
        subtitle=None,
        mode="2D",
        category="reseau",
        elements=json.dumps(
            [
                {"id": "pi5", "kind": "board", "label": "Raspberry Pi 5", "color": None},
                {"id": "sd", "kind": "microsd", "label": "Stockage"},
                {"id": "tunnel", "kind": "cloud", "label": "Tunnel", "model": None},
                {"id": "x", "kind": "truc"},
            ]
        ),
        steps=[{"title": "E", "spoken_text": "s" * 900, "annotation": None}],
    )
    payload = emitted[0]
    assert payload["mode"] == "2d"
    assert {el["id"]: (el["kind"], el["model"]) for el in payload["elements"]} == {
        "pi5": ("board", "raspberry_pi_5"),
        "sd": ("node", "microsd"),
        "tunnel": ("node", "cloud"),
        "x": ("node", None),
    }


def test_missing_steps_are_still_rejected() -> None:
    with pytest.raises(ValidationError):
        PresentVisualArtifactArgs(title="T", elements=[{"id": "a", "label": "A"}])
