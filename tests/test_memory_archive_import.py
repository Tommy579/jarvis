import json
import sqlite3
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jarvis_core.memory.archive_import import (
    import_personal_archive,
    load_archive,
    parse_instagram_json,
    parse_whatsapp_txt,
)
from jarvis_core.memory.embeddings import EmbeddingEngine
from jarvis_core.memory.engine import MemoryEngine
from jarvis_core.memory.schema import MemoryDatabase
from jarvis_core.memory.storage import MemoryStorage
from jarvis_core.memory.wiki import MarkdownWiki


def _make_engine(tmp_path: Path) -> MemoryEngine:
    db_path = tmp_path / "jarvis.db"
    db = MemoryDatabase(db_path)
    storage = MemoryStorage(db_path, database=db)
    wiki = MarkdownWiki(tmp_path / "wiki", auto_git=False)
    return MemoryEngine(storage=storage, wiki=wiki, embedder=EmbeddingEngine(use_fastembed=False))


@dataclass
class _FakeDelta:
    text: str


class _ScriptedRouter:
    def __init__(self, responses: list[str]) -> None:
        self.responses = list(responses)
        self.calls = 0

    async def complete(
        self, role: str, messages: list[Any], temperature: float = 0.0, **kwargs: Any
    ) -> _FakeDelta:
        _ = (role, messages, temperature, kwargs)
        self.calls += 1
        text = self.responses.pop(0) if self.responses else "{}"
        return _FakeDelta(text=text)


def test_parse_instagram_fixes_meta_mojibake_and_filters_system(tmp_path: Path) -> None:
    ig_file = tmp_path / "message_1.json"
    # "C'est carré frère !" encodé UTF-8 puis relu en latin-1 comme Meta le fait
    mojibake = "C'est carré frère !".encode("utf-8").decode("latin-1")
    payload = {
        "title": "Lucas",
        "messages": [
            {"sender_name": "Lucas", "content": "a aimé un message", "timestamp_ms": 1700000003000},
            {"sender_name": "Tom", "content": mojibake, "timestamp_ms": 1700000002000},
            {"sender_name": "Lucas", "content": "On se voit demain au sport ?", "timestamp_ms": 1700000001000},
        ],
    }
    ig_file.write_text(json.dumps(payload), encoding="utf-8")

    msgs = parse_instagram_json(ig_file, {"tom"})
    assert len(msgs) == 2
    assert msgs[0].sender == "Lucas"
    assert msgs[1].is_owner is True
    assert msgs[1].text == "C'est carré frère !"


def test_parse_whatsapp_ios_and_android_and_masks_secrets(tmp_path: Path) -> None:
    wa_file = tmp_path / "_chat_avec_Paul.txt"
    wa_file.write_text(
        "[12/05/2026, 14:20:01] Tom: ouais carrément on fait ça ce soir\n"
        "[12/05/2026, 14:20:30] Paul: <Médias omis>\n"
        "12/05/2026, 14:21 - Tom: mon iban c'est FR76 3000 6000 0112 3456 7890 189\n",
        encoding="utf-8",
    )
    msgs = parse_whatsapp_txt(wa_file, {"tom"})
    assert len(msgs) == 2
    assert msgs[0].is_owner is True
    assert "[IBAN]" in msgs[1].text
    assert "3456" not in msgs[1].text


def test_load_archive_imessage_sqlite_and_chatgpt_zip(tmp_path: Path) -> None:
    # 1. iMessage chat.db minimal
    db_file = tmp_path / "chat.db"
    conn = sqlite3.connect(db_file)
    conn.execute("CREATE TABLE handle (ROWID INTEGER PRIMARY KEY, id TEXT)")
    conn.execute("CREATE TABLE chat (ROWID INTEGER PRIMARY KEY, display_name TEXT, chat_identifier TEXT)")
    conn.execute("CREATE TABLE message (ROWID INTEGER PRIMARY KEY, text TEXT, is_from_me INTEGER, date INTEGER, handle_id INTEGER)")
    conn.execute("CREATE TABLE chat_message_join (chat_id INTEGER, message_id INTEGER)")
    conn.execute("INSERT INTO handle (ROWID, id) VALUES (1, '+33600000000')")
    conn.execute("INSERT INTO chat (ROWID, display_name, chat_identifier) VALUES (1, 'Maman', '+33600000000')")
    conn.execute("INSERT INTO message (ROWID, text, is_from_me, date, handle_id) VALUES (1, 'Je passe dimanche', 1, 700000000000000000, 1)")
    conn.execute("INSERT INTO chat_message_join (chat_id, message_id) VALUES (1, 1)")
    conn.commit()
    conn.close()

    imsg = load_archive(db_file, source="auto")
    assert len(imsg) == 1
    assert imsg[0].is_owner is True
    assert imsg[0].conversation == "Maman"

    # 2. ChatGPT conversations.json dans un .zip
    conv_json = [
        {
            "title": "Architecture Jarvis",
            "mapping": {
                "n1": {
                    "message": {
                        "author": {"role": "user"},
                        "content": {"parts": ["du coup je veux optimiser mon bot Python"]},
                        "create_time": 1700000000,
                    }
                },
                "n2": {
                    "message": {
                        "author": {"role": "assistant"},
                        "content": {"parts": ["Voici comment faire"]},
                    }
                },
            },
        }
    ]
    zip_path = tmp_path / "chatgpt_export.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("conversations.json", json.dumps(conv_json))

    cgpt = load_archive(zip_path, source="auto")
    assert len(cgpt) == 1
    assert cgpt[0].source == "chatgpt"
    assert cgpt[0].is_owner is True


async def test_import_personal_archive_enriches_style_entities_and_obsidian_vault(
    tmp_path: Path,
) -> None:
    engine = _make_engine(tmp_path)
    archive_dir = tmp_path / "export"
    archive_dir.mkdir()
    wa = archive_dir / "_chat_Lucas.txt"
    wa.write_text(
        "[10/06/2026, 18:00:00] Tom: ouais carrement je cours 3 fois par semaine au parc\n"
        "[10/06/2026, 18:01:00] Lucas: grave chaud on court ensemble mardi\n"
        "[10/06/2026, 18:02:00] Tom: nickel du coup je prends mes chaussures de trail\n"
        "[10/06/2026, 18:03:00] Tom: par contre j'ai encore mal au genou droit\n",
        encoding="utf-8",
    )

    extraction_json = json.dumps(
        {
            "entities": [
                {"name": "Lucas", "type": "personne", "aliases": []},
                {"name": "Course à pied", "type": "sujet", "aliases": ["running"]},
            ],
            "facts": [
                {
                    "entity": "Course à pied",
                    "predicate": "frequence",
                    "object": "3 fois par semaine",
                    "text": "Tom court 3 fois par semaine au parc",
                    "category": "habitudes",
                    "importance": 0.8,
                    "confidence": 0.9,
                    "sensitivity": "normal",
                },
                {
                    "entity": "Tom",
                    "predicate": "douleur",
                    "object": "genou droit",
                    "text": "Tom a mal au genou droit",
                    "category": "sante",
                    "importance": 0.7,
                    "confidence": 0.9,
                    "sensitivity": "tres_prive",
                },
            ],
            "links": [
                {"source": "Tom", "relation": "pratique", "target": "Course à pied"},
                {"source": "Tom", "relation": "court_avec", "target": "Lucas"},
            ],
        }
    )
    router = _ScriptedRouter(
        [
            "Style spontané, direct, tutoiement naturel avec tics comme 'ouais' et 'du coup'.",
            extraction_json,
        ]
    )

    # Dry-run n'ecrit rien
    dry = await import_personal_archive(engine, router, archive_dir, dry_run=True)
    assert dry["dry_run"] is True
    assert dry["messages_loaded"] == 4
    assert router.calls == 0

    # Vrai import
    res = await import_personal_archive(engine, router, archive_dir, use_llm=True)
    assert res["style_samples"] == 3
    assert res["facts_created"] == 2
    assert res["links"] >= 2

    # Le profil de style est enrichi
    assert engine.style_profile.get_settings()["samples_count"] == 3

    # Le dossier Obsidian est genere avec les fiches et sans la donnee tres_prive
    course_page = engine.wiki.root_dir / "Sujets" / "Course à pied.md"
    assert course_page.is_file()
    assert "3 fois par semaine" in course_page.read_text(encoding="utf-8")
    for md in engine.wiki.root_dir.rglob("*.md"):
        assert "genou droit" not in md.read_text(encoding="utf-8")


async def test_import_personal_archive_no_llm_mode(tmp_path: Path) -> None:
    engine = _make_engine(tmp_path)
    wa = tmp_path / "chat.txt"
    wa.write_text(
        "[10/06/2026, 18:00:00] Tom: salut ça va\n"
        "[10/06/2026, 18:01:00] Emma: oui super et toi\n"
        "[10/06/2026, 18:02:00] Emma: tu fais quoi ce weekend\n",
        encoding="utf-8",
    )
    res = await import_personal_archive(engine, None, wa, use_llm=False)
    assert res["style_samples"] == 1
    assert res["facts_created"] == 1
    assert (engine.wiki.root_dir / "Personnes" / "Emma.md").is_file()


def test_import_archive_rest_endpoint_base64_and_dry_run(
    tmp_path: Path, monkeypatch: Any
) -> None:
    import base64

    from fastapi.testclient import TestClient
    from jarvis_core.api.server import JarvisCoreState, create_app
    from jarvis_core.runtime import build_runtime

    root_dir = Path(__file__).resolve().parents[1]
    monkeypatch.setenv("JARVIS_API_TOKEN", "test-archive-token")
    state = JarvisCoreState(
        data_dir=tmp_path / "data",
        config_dir=root_dir / "config",
        legacy_profile_path=tmp_path / "none.json",
    )
    state.runtime = build_runtime(
        data_dir=tmp_path / "data",
        config_dir=root_dir / "config",
        database=state.db,
        allow_offline=True,
    )
    client = TestClient(create_app(state))
    headers = {"Authorization": "Bearer test-archive-token"}

    wa_content = (
        "[10/06/2026, 18:00:00] Tom: ouais carrément on fait ça\n"
        "[10/06/2026, 18:01:00] Clara: trop bien\n"
        "[10/06/2026, 18:02:00] Clara: à demain !\n"
    ).encode("utf-8")
    b64 = base64.b64encode(wa_content).decode("ascii")

    r_dry = client.post(
        "/api/memory/import-archive",
        headers=headers,
        json={
            "filename": "chat_clara.txt",
            "content_base64": b64,
            "source": "whatsapp",
            "owner": "Tom",
            "use_llm": False,
            "dry_run": True,
        },
    )
    assert r_dry.status_code == 200
    assert r_dry.json()["dry_run"] is True
    assert r_dry.json()["messages_loaded"] == 3

    r_real = client.post(
        "/api/memory/import-archive",
        headers=headers,
        json={
            "filename": "chat_clara.txt",
            "content_base64": b64,
            "source": "whatsapp",
            "owner": "Tom",
            "use_llm": False,
            "dry_run": False,
        },
    )
    assert r_real.status_code == 200
    body = r_real.json()
    assert body["dry_run"] is False
    assert body["style_samples"] == 1
    assert body["facts_created"] == 1


def test_import_archive_start_status_and_cancel_endpoints(
    tmp_path: Path, monkeypatch: Any
) -> None:
    import base64

    from fastapi.testclient import TestClient
    from jarvis_core.api.server import JarvisCoreState, create_app
    from jarvis_core.runtime import build_runtime

    root_dir = Path(__file__).resolve().parents[1]
    monkeypatch.setenv("JARVIS_API_TOKEN", "test-archive-job-token")
    state = JarvisCoreState(
        data_dir=tmp_path / "data",
        config_dir=root_dir / "config",
        legacy_profile_path=tmp_path / "none.json",
    )
    state.runtime = build_runtime(
        data_dir=tmp_path / "data",
        config_dir=root_dir / "config",
        database=state.db,
        allow_offline=True,
    )
    client = TestClient(create_app(state))
    headers = {"Authorization": "Bearer test-archive-job-token"}

    wa_content = (
        "[10/06/2026, 18:00:00] Tom: salut\n"
        "[10/06/2026, 18:01:00] Nina: coucou\n"
        "[10/06/2026, 18:02:00] Nina: ça va ?\n"
    ).encode("utf-8")
    b64 = base64.b64encode(wa_content).decode("ascii")

    r_start = client.post(
        "/api/memory/import-archive/start",
        headers=headers,
        json={
            "filename": "chat_nina.txt",
            "content_base64": b64,
            "source": "whatsapp",
            "owner": "Tom",
            "use_llm": False,
            "dry_run": False,
        },
    )
    assert r_start.status_code == 200
    job_id = r_start.json()["job_id"]
    assert job_id.startswith("imp_")

    r_status = client.get(f"/api/memory/import-archive/status/{job_id}", headers=headers)
    assert r_status.status_code == 200
    assert r_status.json()["status"] in {"running", "completed"}

    r_cancel = client.post(f"/api/memory/import-archive/cancel/{job_id}", headers=headers)
    assert r_cancel.status_code == 200
    assert r_cancel.json()["status"] in {"cancelled", "completed"}
