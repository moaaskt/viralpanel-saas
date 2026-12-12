"""M4: nicho editável — tabela semeada do YAML, CRUD na API e esteira sem arquivo."""

from pathlib import Path
from unittest.mock import MagicMock, patch

import fakeredis
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from viralpanel.api.app import create_app
from viralpanel.database import get_db_session
from viralpanel.idempotency import IdempotencyManager
from viralpanel.models import Base, Channel, NicheRecord, PipelineRun
from viralpanel.niches import load_niches_merged, niche_to_record_values, resolve_niche
from viralpanel.storage import StorageManager
from viralpanel.tasks import build_default_services, trigger_daily_pipeline
from tests.auth_helpers import (
    OWNER_PASSWORD,
    authed_client,
    login_client,
    seed_tenant_and_user,
)

ESPORTES = {
    "id": "esportes",
    "display_name": "Esportes",
    "tema": {
        "topicos": ["esportes", "futebol"],
        "hashtags": ["#esportes"],
        "buscas": ["curiosidades do esporte"],
    },
    "tom_da_voz": "empolgado, narrador de estádio",
    "cor_da_legenda": "#3B82F6",
    "avatar": {
        "imagem": None, "tamanho": 200, "posicao": "inferior-direita",
        "borda_cor": "#3B82F6", "borda_largura": 6,
    },
    "legenda": {
        "fonte": "Montserrat", "tamanho": 44, "cor_texto": "#FFFFFF",
        "cor_fundo": "#000000", "posicao": "inferior-esquerda",
    },
}


@pytest.fixture(name="db_session")
def fixture_db_session():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    session_factory = sessionmaker(bind=engine)
    session = session_factory()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture(name="client")
def fixture_client(db_session):
    app = create_app()

    def override_get_db():
        yield db_session

    app.dependency_overrides[get_db_session] = override_get_db
    with TestClient(app) as test_client:
        authed_client(test_client, db_session)
        yield test_client


@pytest.fixture
def alembic_config_sqlite(tmp_path):
    db_file = tmp_path / "test_m4.db"
    db_url = f"sqlite:///{db_file}"
    engine = create_engine(db_url)
    ini_path = Path(__file__).parent.parent / "alembic.ini"
    cfg = Config(str(ini_path))
    cfg.set_main_option("sqlalchemy.url", db_url.replace("%", "%%"))
    try:
        yield cfg, engine
    finally:
        engine.dispose()


def test_migration_007_creates_and_seeds_niches(alembic_config_sqlite):
    """007 cria a tabela e semeia os 9 nichos do YAML."""
    cfg, engine = alembic_config_sqlite
    with engine.connect() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "007")
    assert "niches" in inspect(engine).get_table_names()
    from sqlalchemy import text

    with engine.connect() as conn:
        ids = [r[0] for r in conn.execute(text("SELECT id FROM niches ORDER BY id"))]
    assert ids == [
        "animais", "curiosidades", "financas", "inteligencia-artificial",
        "memes", "motivacao", "natureza", "programacao", "tecnologia",
    ]
    with engine.connect() as conn:
        cfg.attributes["connection"] = conn
        command.downgrade(cfg, "006")
    assert "niches" not in inspect(engine).get_table_names()


def test_list_niches_falls_back_to_yaml_when_table_empty(client):
    data = client.get("/api/niches").json()
    assert [n["id"] for n in data] == [
        "curiosidades", "natureza", "animais", "financas", "motivacao",
        "tecnologia", "inteligencia-artificial", "programacao", "memes",
    ]


def test_create_niche_via_api_and_list_merges(client, db_session):
    resp = client.post("/api/niches", json=ESPORTES)
    assert resp.status_code == 201, resp.text
    assert resp.json()["id"] == "esportes"
    assert resp.json()["cor_da_legenda"] == "#3B82F6"
    assert resp.json()["avatar"]["tamanho"] == 200

    # O nicho novo aparece junto aos 9 do YAML (não os esconde).
    ids = [n["id"] for n in client.get("/api/niches").json()]
    assert len(ids) == 10
    assert "esportes" in ids

    # Duplicado -> 409.
    assert client.post("/api/niches", json=ESPORTES).status_code == 409


def test_create_niche_validation_uses_niches_py_rules(client):
    bad_color = {**ESPORTES, "id": "x1", "cor_da_legenda": "azul"}
    assert client.post("/api/niches", json=bad_color).status_code == 400
    bad_avatar = {
        **ESPORTES, "id": "x2",
        "avatar": {**ESPORTES["avatar"], "tamanho": 500},
    }
    assert client.post("/api/niches", json=bad_avatar).status_code == 400
    bad_position = {
        **ESPORTES, "id": "x3",
        "legenda": {**ESPORTES["legenda"], "posicao": "meio"},
    }
    assert client.post("/api/niches", json=bad_position).status_code == 400
    bad_id = {**ESPORTES, "id": "Esportes Com Espaço"}
    assert client.post("/api/niches", json=bad_id).status_code == 400


def test_update_yaml_niche_materializes_in_db(client, db_session):
    resp = client.put("/api/niches/animais", json={
        "display_name": "Animais",
        "tema": {
            "topicos": ["animais"], "hashtags": ["#animais"],
            "buscas": ["curiosidades sobre animais"],
        },
        "tom_da_voz": "carinhoso",
        "cor_da_legenda": "#FB923C",
        "avatar": {
            "imagem": None, "tamanho": 262, "posicao": "inferior-direita",
            "borda_cor": "#FB923C", "borda_largura": 6,
        },
        "legenda": {
            "fonte": "Montserrat", "tamanho": 48, "cor_texto": "#FFFFFF",
            "cor_fundo": "#000000", "posicao": "inferior-esquerda",
        },
    })
    assert resp.status_code == 200, resp.text
    assert resp.json()["legenda"]["tamanho"] == 48
    # A linha agora existe na tabela (materializada do YAML).
    assert db_session.get(NicheRecord, "animais") is not None
    assert client.get("/api/niches/animais").json()["legenda"]["tamanho"] == 48
    assert client.put("/api/niches/fantasma", json={
        "display_name": "X",
    }).status_code == 404


def test_delete_niche_rules(client, db_session):
    client.post("/api/niches", json=ESPORTES)
    assert client.delete("/api/niches/esportes").status_code == 204
    assert client.get("/api/niches/esportes").status_code == 404
    # Nicho só do YAML não é removido pela API.
    assert client.delete("/api/niches/animais").status_code == 409
    # Nicho em uso por canal não é removido.
    client.post("/api/niches", json=ESPORTES)
    db_session.add(Channel(
        tenant_id="tenant-default", niche_id="esportes", name="Canal",
        timezone="America/Sao_Paulo", schedule={},
    ))
    db_session.commit()
    assert client.delete("/api/niches/esportes").status_code == 409


def test_viewer_cannot_write_niches(client, db_session):
    seed_tenant_and_user(
        db_session, email="viewer@viralpanel.local",
        password=OWNER_PASSWORD, role="viewer",
    )
    client.post("/api/auth/logout")
    login_client(client, email="viewer@viralpanel.local", password=OWNER_PASSWORD)
    assert client.get("/api/niches").status_code == 200
    assert client.post("/api/niches", json=ESPORTES).status_code == 403
    assert client.put("/api/niches/animais", json={"display_name": "X"}).status_code == 403
    assert client.delete("/api/niches/animais").status_code == 403


def test_trigger_db_created_niche_without_file_or_restart(client, db_session):
    """Aceite M4: nicho criado na tela dispara a esteira (mock do Celery)."""
    client.post("/api/niches", json=ESPORTES)
    with patch("viralpanel.tasks.trigger_daily_pipeline.delay") as mock_delay:
        mock_delay.return_value = MagicMock(id="task-m4")
        resp = client.post("/api/runs/trigger", json={"niche": "esportes"})
    assert resp.status_code == 200
    mock_delay.assert_called_once_with(niche="esportes", tenant_id="tenant-default")


def test_pipeline_runs_db_created_niche(tmp_path, db_session):
    """A esteira roda com o nicho que só existe na tabela (sem YAML)."""
    from sqlalchemy.orm import sessionmaker as _sm

    engine = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(engine)
    factory = _sm(bind=engine, expire_on_commit=False)
    with factory() as s:
        record = NicheRecord(**niche_to_record_values(
            __import__("viralpanel.niches", fromlist=["niche_from_payload"]).niche_from_payload(ESPORTES)
        ))
        s.add(record)
        s.commit()
    locker = IdempotencyManager(client=fakeredis.FakeRedis())
    discovery, scripting, studio, supervision, publishing = build_default_services(mock=True)
    storage = StorageManager(tmp_path)
    scripting.downloader.storage = storage
    studio.storage = storage
    kw = {
        "session_factory": factory, "locker": locker,
        "discovery_service": discovery, "scripting_service": scripting,
        "studio_service": studio, "supervision_service": supervision,
        "publishing_service": publishing, "niche": "esportes",
    }
    res = trigger_daily_pipeline.apply(args=["2026-01-05"], kwargs=kw).get()
    assert res["status"] == "completed"
    with factory() as s:
        run = s.get(PipelineRun, res["run_id"])
        assert run.run_metadata["niche"] == "esportes"


def test_resolve_niche_prefers_db_over_yaml(db_session):
    from viralpanel.niches import niche_from_payload

    record = NicheRecord(**niche_to_record_values(niche_from_payload(ESPORTES)))
    db_session.add(record)
    db_session.commit()
    niche = resolve_niche("esportes", db=db_session)
    assert niche.display_name == "Esportes"
    assert niche.cor_da_legenda == "#3B82F6"
    # YAML continua valendo para os demais.
    assert resolve_niche("animais", db=db_session).cor_da_legenda == "#FB923C"
    assert load_niches_merged(db_session)[0].id == "curiosidades"
