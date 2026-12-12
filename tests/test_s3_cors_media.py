"""S3: CORS com lista explícita e /media protegido por assinatura ou sessão."""

import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from viralpanel.api.app import create_app
from viralpanel.api.media import sign_media_path
from viralpanel.config import get_settings
from viralpanel.database import get_db_session
from viralpanel.models import Base
from tests.auth_helpers import authed_client

VIDEO_BYTES = b"MOCKMP4DATA"


@pytest.fixture(name="storage_dir")
def fixture_storage_dir(tmp_path, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))
    (tmp_path / "previa.mp4").write_bytes(VIDEO_BYTES)
    return tmp_path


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


@pytest.fixture(name="app")
def fixture_app(db_session, storage_dir):
    app = create_app()

    def override_get_db():
        yield db_session

    app.dependency_overrides[get_db_session] = override_get_db
    return app


@pytest.fixture(name="client")
def fixture_client(app, db_session):
    with TestClient(app) as test_client:
        authed_client(test_client, db_session)
        yield test_client


@pytest.fixture(name="anon_client")
def fixture_anon_client(app):
    with TestClient(app) as test_client:
        yield test_client


def test_cors_listed_origin_allowed_unlisted_blocked(client):
    """Origem listada recebe ACAO; origem fora da lista não recebe (navegador bloqueia)."""
    listed = client.get(
        "/api/health", headers={"Origin": "http://localhost:5173"}
    )
    assert listed.headers.get("access-control-allow-origin") == "http://localhost:5173"
    unlisted = client.get(
        "/api/health", headers={"Origin": "https://evil.example"}
    )
    assert "access-control-allow-origin" not in unlisted.headers
    preflight = client.options(
        "/api/health",
        headers={
            "Origin": "https://evil.example",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert "access-control-allow-origin" not in preflight.headers


def test_cors_wildcard_refuses_to_start(monkeypatch):
    """CORS_ORIGINS com '*' + credentials: a app recusa subir (S3)."""
    settings = get_settings()
    monkeypatch.setattr(settings, "cors_origins", "*")
    with pytest.raises(ValueError, match="não pode conter"):
        create_app()


def test_media_without_signature_or_session_is_403(anon_client):
    assert anon_client.get("/media/previa.mp4").status_code == 403


def test_media_with_session_is_200(client):
    resp = client.get("/media/previa.mp4")
    assert resp.status_code == 200
    assert resp.content == VIDEO_BYTES


def test_media_signed_url_works_without_session(client, anon_client):
    signed = client.get("/api/media/sign", params={"path": "previa.mp4"})
    assert signed.status_code == 200, signed.text
    url = signed.json()["url"]
    assert "sig=" in url and "exp=" in url
    resp = anon_client.get(url)
    assert resp.status_code == 200
    assert resp.content == VIDEO_BYTES


def test_media_sign_requires_auth(anon_client):
    assert anon_client.get("/api/media/sign", params={"path": "previa.mp4"}).status_code == 401


def test_media_expired_and_tampered_signatures_are_403(anon_client):
    settings = get_settings()
    expired = int(time.time()) - 10
    sig = sign_media_path("previa.mp4", expired, settings.auth_secret_key)
    assert anon_client.get(f"/media/previa.mp4?exp={expired}&sig={sig}").status_code == 403

    valid_exp = int(time.time()) + 3600
    good_sig = sign_media_path("previa.mp4", valid_exp, settings.auth_secret_key)
    assert anon_client.get(
        f"/media/previa.mp4?exp={valid_exp}&sig={good_sig[:-2]}xx"
    ).status_code == 403
    # Assinatura de outro arquivo não vale.
    other_sig = sign_media_path("outro.mp4", valid_exp, settings.auth_secret_key)
    assert anon_client.get(
        f"/media/previa.mp4?exp={valid_exp}&sig={other_sig}"
    ).status_code == 403


def test_media_traversal_is_403_and_missing_is_404(client, anon_client):
    # ".." codificado sobrevive à normalização do cliente e chega à rota.
    assert anon_client.get("/media/%2e%2e/secret.txt").status_code == 403
    settings = get_settings()
    exp = int(time.time()) + 3600
    sig = sign_media_path("inexistente.mp4", exp, settings.auth_secret_key)
    assert client.get(f"/media/inexistente.mp4?exp={exp}&sig={sig}").status_code == 404
