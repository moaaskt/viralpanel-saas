"""Testes da API REST de nichos do ViralPanel SaaS.

GET /api/niches, GET /api/niches/{id} e POST /api/runs/trigger com nicho.
Mesmo padrão de tests/test_api.py: SQLite em memória + TestClient com a
sessão injetada, e trigger_daily_pipeline.delay mockado — nada aqui
depende de banco/Redis reais nem dispara a esteira de verdade.
"""

from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from viralpanel.api.app import create_app
from viralpanel.database import get_db_session
from viralpanel.models import Base, DEFAULT_TENANT_ID

EXPECTED_IDS = [
    "curiosidades",
    "natureza",
    "animais",
    "financas",
    "motivacao",
    "tecnologia",
    "inteligencia-artificial",
    "programacao",
    "memes",
]


@pytest.fixture(name="db_session")
def fixture_db_session():
    """In-memory SQLite DB session for API tests."""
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
    """TestClient configured with overridden database dependency."""
    app = create_app()

    def override_get_db():
        yield db_session

    app.dependency_overrides[get_db_session] = override_get_db
    with TestClient(app) as test_client:
        # S1: a API exige sessão; os testes logam como owner.
        from tests.auth_helpers import authed_client

        authed_client(test_client, db_session)
        yield test_client


def test_list_niches_returns_nine_with_three_fields(client):
    """GET /api/niches lista os 9 nichos, cada um com tema, tom e cor."""
    response = client.get("/api/niches")
    assert response.status_code == 200
    data = response.json()
    assert [n["id"] for n in data] == EXPECTED_IDS
    for niche in data:
        assert niche["display_name"]
        assert niche["tema"]["topicos"], niche["id"]
        assert niche["tema"]["hashtags"], niche["id"]
        assert niche["tema"]["buscas"], niche["id"]
        assert niche["tom_da_voz"], niche["id"]
        assert niche["cor_da_legenda"].startswith("#")
        assert len(niche["cor_da_legenda"]) == 7, niche["id"]


def test_get_niche_by_id(client):
    """GET /api/niches/{id} devolve o nicho com os 3 campos."""
    response = client.get("/api/niches/animais")
    assert response.status_code == 200
    data = response.json()
    assert data["id"] == "animais"
    assert data["display_name"] == "Animais"
    assert data["cor_da_legenda"] == "#FB923C"
    assert "carinhoso" in data["tom_da_voz"]
    assert data["tema"]["hashtags"] == ["#animais", "#pets", "#vidaselvagem"]
    assert "gatos" in data["tema"]["topicos"]


def test_get_niche_unknown_returns_404(client):
    """GET /api/niches/{id} desconhecido retorna 404."""
    response = client.get("/api/niches/nicho-que-nao-existe")
    assert response.status_code == 404
    assert "nicho desconhecido" in response.json()["detail"]


@patch("viralpanel.tasks.trigger_daily_pipeline.delay")
def test_trigger_pipeline_with_valid_niche_forwards_niche(
    mock_celery_delay, client
):
    """POST /api/runs/trigger com nicho válido repassa o nicho à esteira."""
    mock_task = MagicMock()
    mock_task.id = "mock-celery-task-nicho"
    mock_celery_delay.return_value = mock_task

    response = client.post("/api/runs/trigger", json={"niche": "animais"})
    assert response.status_code == 200
    assert response.json()["task_id"] == "mock-celery-task-nicho"
    mock_celery_delay.assert_called_once_with(niche="animais", tenant_id="tenant-default")


@patch("viralpanel.tasks.trigger_daily_pipeline.delay")
def test_trigger_pipeline_with_unknown_niche_returns_400_and_does_not_dispatch(
    mock_celery_delay, client
):
    """POST /api/runs/trigger com nicho inválido retorna 400 e NÃO dispara."""
    response = client.post(
        "/api/runs/trigger", json={"niche": "nicho-que-nao-existe"}
    )
    assert response.status_code == 400
    assert "nicho desconhecido" in response.json()["detail"]
    mock_celery_delay.assert_not_called()


@patch("viralpanel.tasks.trigger_daily_pipeline.delay")
def test_trigger_pipeline_without_niche_keeps_current_behavior(
    mock_celery_delay, client
):
    """POST /api/runs/trigger sem nicho dispara como antes (sem argumentos)."""
    mock_task = MagicMock()
    mock_task.id = "mock-celery-task-sem-nicho"
    mock_celery_delay.return_value = mock_task

    response = client.post("/api/runs/trigger")
    assert response.status_code == 200
    assert response.json()["task_id"] == "mock-celery-task-sem-nicho"
    mock_celery_delay.assert_called_once_with(tenant_id="tenant-default")
