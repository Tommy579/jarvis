from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from jarvis_core.api.server import JarvisCoreState, create_app
from jarvis_core.runtime import build_runtime
from jarvis_shared.models import EntityLink, Sensitivity

ROOT_DIR = Path(__file__).resolve().parents[1]


def _make_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[TestClient, JarvisCoreState, dict[str, str]]:
    monkeypatch.setenv("JARVIS_API_TOKEN", "test-graph-token")
    data_dir = tmp_path / "data"
    state = JarvisCoreState(
        data_dir=data_dir,
        config_dir=ROOT_DIR / "config",
        legacy_profile_path=tmp_path / "none.json",
    )
    state.runtime = build_runtime(
        data_dir=data_dir,
        config_dir=ROOT_DIR / "config",
        database=state.db,
        allow_offline=True,
    )
    headers = {"Authorization": "Bearer test-graph-token"}
    return TestClient(create_app(state)), state, headers


def test_graph_returns_nodes_and_edges(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client, state, headers = _make_client(tmp_path, monkeypatch)
    engine = state.runtime.memory_engine  # type: ignore[union-attr]
    hb = engine.resolver.resolve("Heartbeat", type="projet")
    sup = engine.resolver.resolve("Supabase", type="outil")
    engine.entities.add_link(
        EntityLink(src_entity_id=hb.id, dst_entity_id=sup.id, relation="utilise")
    )

    resp = client.get("/api/memory/graph", headers=headers)
    assert resp.status_code == 200
    data = resp.json()
    names = {n["name"] for n in data["nodes"]}
    assert {"Heartbeat", "Supabase"} <= names
    assert len(data["edges"]) == 1
    assert data["edges"][0]["relation"] == "utilise"


def test_graph_excludes_tres_prive_nodes_and_edges(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, state, headers = _make_client(tmp_path, monkeypatch)
    engine = state.runtime.memory_engine  # type: ignore[union-attr]
    hb = engine.resolver.resolve("Heartbeat", type="projet")
    sec = engine.resolver.resolve(
        "SecretSante", type="sujet", sensitivity=Sensitivity.HIGHLY_PRIVATE
    )
    engine.entities.add_link(
        EntityLink(src_entity_id=hb.id, dst_entity_id=sec.id, relation="lie_a")
    )

    resp = client.get("/api/memory/graph", headers=headers)
    assert resp.status_code == 200
    data = resp.json()
    assert all(n["name"] != "SecretSante" for n in data["nodes"])
    assert data["edges"] == []


def test_graph_excludes_archived_links(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client, state, headers = _make_client(tmp_path, monkeypatch)
    engine = state.runtime.memory_engine  # type: ignore[union-attr]
    hb = engine.resolver.resolve("Heartbeat", type="projet")
    sup = engine.resolver.resolve("Supabase", type="outil")
    lnk = engine.entities.add_link(
        EntityLink(src_entity_id=hb.id, dst_entity_id=sup.id, relation="utilise")
    )
    engine.storage._exec(
        "UPDATE entity_links SET archived_at = '2026-01-01T00:00:00Z' WHERE id = ?",
        (lnk.id,),
    )

    resp = client.get("/api/memory/graph", headers=headers)
    assert resp.status_code == 200
    assert resp.json()["edges"] == []


def test_entity_card_returns_summary_facts_and_directed_links(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, state, headers = _make_client(tmp_path, monkeypatch)
    engine = state.runtime.memory_engine  # type: ignore[union-attr]
    tom = engine.resolver.ensure_self()
    hb = engine.resolver.resolve("Heartbeat", type="projet", aliases=["Heartbeat Monitoring"])
    hb.summary = "SaaS de monitoring."
    engine.entities.upsert(hb, [0.1])
    sup = engine.resolver.resolve("Supabase", type="outil")
    engine.save_fact(
        "Tom",
        "port",
        "4321",
        text="Heartbeat tourne sur le port 4321",
        entity="Heartbeat",
        entity_type="projet",
    )
    engine.save_fact(
        "Tom",
        "secret",
        "x",
        text="SECRET-CARD",
        entity="Heartbeat",
        entity_type="projet",
        sensitivity=Sensitivity.HIGHLY_PRIVATE,
    )
    engine.entities.add_link(
        EntityLink(src_entity_id=hb.id, dst_entity_id=sup.id, relation="utilise")
    )
    engine.entities.add_link(
        EntityLink(src_entity_id=tom.id, dst_entity_id=hb.id, relation="travaille_sur")
    )

    resp = client.get(f"/api/memory/entities/{hb.id}", headers=headers)
    assert resp.status_code == 200
    card = resp.json()
    assert card["name"] == "Heartbeat"
    assert card["summary"] == "SaaS de monitoring."
    assert "Heartbeat Monitoring" in card["aliases"]
    assert [f["text"] for f in card["facts"]] == ["Heartbeat tourne sur le port 4321"]
    links = {(lk["direction"], lk["relation"], lk["name"]) for lk in card["links"]}
    assert links == {("out", "utilise", "Supabase"), ("in", "travaille_sur", "Tom")}


def test_entity_card_hides_tres_prive_and_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, state, headers = _make_client(tmp_path, monkeypatch)
    engine = state.runtime.memory_engine  # type: ignore[union-attr]
    sec = engine.resolver.resolve(
        "SecretSante", type="sujet", sensitivity=Sensitivity.HIGHLY_PRIVATE
    )
    hb = engine.resolver.resolve("Heartbeat", type="projet")
    engine.save_fact("Tom", "port", "4321", entity="Heartbeat", entity_type="projet")
    engine.entities.add_link(
        EntityLink(src_entity_id=hb.id, dst_entity_id=sec.id, relation="lie_a")
    )
    assert client.get(f"/api/memory/entities/{sec.id}", headers=headers).status_code == 404
    assert client.get("/api/memory/entities/ent_inconnu", headers=headers).status_code == 404
    card = client.get(f"/api/memory/entities/{hb.id}", headers=headers).json()
    assert card["links"] == []
