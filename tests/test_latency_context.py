"""Tests du budget de contexte et de la detection de changement de sujet.

Objectif : le contexte envoye au modele ne doit plus depasser ~12 000 tokens d'historique,
et un changement de sujet doit couper l'historique ancien au lieu de le relire en entier.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from jarvis_core.memory.engine import MemoryEngine
from jarvis_core.memory.storage import MemoryStorage
from jarvis_core.memory.wiki import MarkdownWiki
from jarvis_shared.models import Message, Role, ToolResult


def _engine(tmp: str) -> MemoryEngine:
    storage = MemoryStorage(Path(tmp) / "jarvis.db")
    wiki = MarkdownWiki(Path(tmp) / "wiki")
    return MemoryEngine(storage=storage, wiki=wiki, persona_prompt="Tu es Jarvis.")


def _tool_message(name: str, payload: str) -> Message:
    return Message(
        role=Role.TOOL,
        tool_results=[ToolResult(tool_call_id="tc_1", name=name, output=payload)],
    )


def test_detect_topic_change_ignores_related_followup() -> None:
    previous = "Quelle est la meteo a Paris demain matin ?"
    followup = "Et la meteo a Lyon demain, elle sera comment ?"
    assert MemoryEngine.detect_topic_change(previous, followup) is False


def test_detect_topic_change_detects_unrelated_subject() -> None:
    previous = "Quelle est la meteo a Paris demain matin ?"
    new_topic = "Corrige le bug de connexion dans le serveur FastAPI du projet jarvis"
    assert MemoryEngine.detect_topic_change(previous, new_topic) is True


def test_detect_topic_change_honours_explicit_marker() -> None:
    previous = "Quelle est la meteo a Paris demain matin ?"
    assert MemoryEngine.detect_topic_change(previous, "Autre sujet : relis mon agenda") is True


def test_detect_topic_change_needs_two_real_sentences() -> None:
    assert MemoryEngine.detect_topic_change("", "bonjour") is False
    assert MemoryEngine.detect_topic_change("ok", "merci") is False


def test_trim_history_caps_tokens_and_keeps_last_tool_result() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        engine = _engine(tmp)
        big = "x" * 40_000  # ~10 000 tokens
        history = [
            Message(role=Role.USER, content="Premiere demande avec beaucoup de details"),
            _tool_message("browser_snapshot", big),
            Message(role=Role.ASSISTANT, content="J'ai lu la page."),
            _tool_message("browser_snapshot", big),
            Message(role=Role.ASSISTANT, content="J'ai lu la deuxieme page."),
            _tool_message("read_file", "contenu recent du fichier"),
        ]
        trimmed = engine._trim_history(history, topic_changed=False)
        total = sum(engine._message_tokens(m) for m in trimmed)
        assert total <= engine.HISTORY_TOKEN_BUDGET
        # Le dernier resultat d'outil reste intact : c'est l'etat du tour en cours.
        last_tool = [m for m in trimmed if m.role == Role.TOOL][-1]
        assert last_tool.tool_results[0].output == "contenu recent du fichier"
        # Les snapshots anciens sont compactes, pas supprimes : le contexte reste sous budget.
        tool_outputs = [m.tool_results[0].output for m in trimmed if m.role == Role.TOOL]
        assert len(tool_outputs[0]) <= engine.TOOL_RESULT_MAX_CHARS + 32
        assert "tronque" in tool_outputs[0]


def test_trim_history_compacts_old_tool_outputs_instead_of_dropping_them() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        engine = _engine(tmp)
        history = [
            Message(role=Role.USER, content="Inspecte la page web"),
            _tool_message("browser_snapshot", "y" * 5000),
            Message(role=Role.ASSISTANT, content="page analysee"),
            _tool_message("browser_snapshot", "dernier snapshot"),
        ]
        trimmed = engine._trim_history(history, topic_changed=False)
        tool_msgs = [m for m in trimmed if m.role == Role.TOOL]
        assert len(tool_msgs) == 2
        assert len(tool_msgs[0].tool_results[0].output) <= engine.TOOL_RESULT_MAX_CHARS + 32
        assert "tronque" in tool_msgs[0].tool_results[0].output
        assert tool_msgs[1].tool_results[0].output == "dernier snapshot"


def test_trim_history_on_topic_change_keeps_only_recent_messages() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        engine = _engine(tmp)
        history = [
            Message(role=Role.USER, content="Quelle meteo a Paris ?"),
            Message(role=Role.ASSISTANT, content="Il fait beau."),
            Message(role=Role.USER, content="Et a Lyon ?"),
            Message(role=Role.ASSISTANT, content="Il pleut."),
            Message(role=Role.USER, content="Corrige le bug du serveur FastAPI"),
            Message(role=Role.ASSISTANT, content="Je regarde."),
        ]
        trimmed = engine._trim_history(history, topic_changed=True)
        assert len(trimmed) <= 5
        assert "Sujet precedent" in trimmed[0].content
        assert trimmed[-1].content == "Je regarde."


def test_recap_keeps_assistant_conclusions() -> None:
    """Le recap doit rappeler ce que l'agent a conclu, pas seulement ce qui a ete demande."""
    dropped = [
        Message(role=Role.USER, content="Analyse les performances du serveur"),
        Message(
            role=Role.ASSISTANT,
            content="Le goulot est le parsing JSON : 40 % du temps CPU. Cache le parsing.",
        ),
        Message(role=Role.USER, content="Et la memoire ?"),
        Message(role=Role.ASSISTANT, content="Pic a 577 Mo sur 2 jours, normal pour le daemon."),
        _tool_message("read_file", "x" * 2000),
    ]
    recap = MemoryEngine._recap_dropped(dropped)
    assert "conclusions :" in recap
    assert "goulot est le parsing JSON" in recap
    assert "Pic a 577 Mo" in recap
    assert "demandes :" in recap


def test_trim_history_recap_carries_conclusions_when_dropping() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        engine = _engine(tmp)
        history: list[Message] = []
        for i in range(40):
            history.append(
                Message(role=Role.USER, content=f"Question numero {i} " + "details " * 200)
            )
            history.append(
                Message(role=Role.ASSISTANT, content=f"Conclusion {i} : " + "analyse " * 200)
            )
        trimmed = engine._trim_history(history, topic_changed=False)
        total = sum(engine._message_tokens(m) for m in trimmed)
        assert total <= engine.HISTORY_TOKEN_BUDGET
        assert trimmed[0].role == Role.SYSTEM
        assert "conclusions :" in trimmed[0].content, "le recap doit reprendre les conclusions"


def test_assemble_context_uses_trimmed_history() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        engine = _engine(tmp)
        history = [
            Message(role=Role.USER, content="Quelle meteo a Paris ?"),
            _tool_message("browser_snapshot", "z" * 60_000),
            Message(role=Role.ASSISTANT, content="Il fait beau."),
            Message(role=Role.USER, content="Corrige le bug du serveur FastAPI"),
        ]
        assembled = engine.assemble_context(
            query="Corrige le bug du serveur FastAPI",
            history=history,
            channel="web",
        )
        total = sum(engine._message_tokens(m) for m in assembled)
        assert total < 8000, f"contexte trop gros : {total} tokens"
        assert any(m.role == Role.SYSTEM for m in assembled)
