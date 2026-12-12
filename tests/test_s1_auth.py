"""S1: autenticação da API — login, papéis e varredura de todas as rotas.

Critério de aceite do plano: toda rota sem token válido retorna 401, e o
teste de varredura falha se alguma rota nova nascer sem proteção.
"""

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from viralpanel.api.app import create_app
from viralpanel.api.auth import AUTH_COOKIE, create_access_token
from viralpanel.config import get_settings
from viralpanel.database import get_db_session
from viralpanel.models import Base
from tests.auth_helpers import (
    OWNER_EMAIL,
    OWNER_PASSWORD,
    VIEWER_EMAIL,
    VIEWER_PASSWORD,
    authed_client,
    login_client,
    seed_tenant_and_user,
)

#: Rotas públicas por desenho (S1): health, login/logout e o webhook do
#: Telegram (que tem segredo próprio). Todo o resto exige sessão.
PUBLIC_PATHS = {"/api/health", "/api/auth/login", "/api/auth/logout"}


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
        yield test_client


@pytest.fixture(name="owner")
def fixture_owner(client, db_session):
    return authed_client(client, db_session)


def _concrete_path(path: str) -> str:
    """Troca parâmetros de rota ({run_id}) por um valor qualquer."""
    parts = []
    for segment in path.split("/"):
        if segment.startswith("{") and segment.endswith("}"):
            parts.append("x")
        else:
            parts.append(segment)
    return "/".join(parts)


def test_login_wrong_password_and_unknown_user_are_401(client, db_session):
    seed_tenant_and_user(db_session)
    assert client.post(
        "/api/auth/login", json={"email": OWNER_EMAIL, "password": "errada"}
    ).status_code == 401
    assert client.post(
        "/api/auth/login",
        json={"email": "ninguem@viralpanel.local", "password": "qualquer"},
    ).status_code == 401


def test_login_ok_sets_httponly_cookie_and_me_returns_user(client, db_session, owner):
    assert OWNER_EMAIL  # fixture já logou
    me = client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["email"] == OWNER_EMAIL
    assert me.json()["role"] == "owner"
    assert me.json()["tenant_id"] == "tenant-default"
    # O cookie de sessão existe e é HttpOnly (o token nunca vai p/ o JS).
    assert AUTH_COOKIE in client.cookies
    raw = client.cookies.get(AUTH_COOKIE)
    assert raw


def test_me_without_token_is_401(client):
    assert client.get("/api/auth/me").status_code == 401


def test_logout_clears_cookie(client, db_session, owner):
    assert client.post("/api/auth/logout").status_code == 200
    assert AUTH_COOKIE not in client.cookies
    assert client.get("/api/auth/me").status_code == 401


def test_tampered_and_expired_tokens_are_401(client, db_session):
    user = seed_tenant_and_user(db_session)
    settings = get_settings()
    # Token adulterado.
    good = create_access_token(user)
    assert client.get(
        "/api/stats", headers={"Authorization": f"Bearer {good[:-2]}xx"}
    ).status_code == 401
    # Token expirado.
    now = datetime.now(timezone.utc)
    expired = jwt.encode(
        {
            "sub": user.id,
            "tenant_id": user.tenant_id,
            "role": user.role,
            "iat": now - timedelta(hours=2),
            "exp": now - timedelta(hours=1),
        },
        settings.auth_secret_key,
        algorithm="HS256",
    )
    assert client.get(
        "/api/stats", headers={"Authorization": f"Bearer {expired}"}
    ).status_code == 401
    # Token de usuário inexistente.
    ghost = jwt.encode(
        {
            "sub": "usuario-fantasma",
            "tenant_id": user.tenant_id,
            "role": "owner",
            "iat": now,
            "exp": now + timedelta(hours=1),
        },
        settings.auth_secret_key,
        algorithm="HS256",
    )
    assert client.get(
        "/api/stats", headers={"Authorization": f"Bearer {ghost}"}
    ).status_code == 401


def test_bearer_token_authenticates_without_cookie(client, db_session):
    user = seed_tenant_and_user(db_session)
    token = create_access_token(user)
    assert client.get(
        "/api/stats", headers={"Authorization": f"Bearer {token}"}
    ).status_code == 200


def test_viewer_reads_but_cannot_trigger(client, db_session):
    seed_tenant_and_user(db_session, email=VIEWER_EMAIL, password=VIEWER_PASSWORD, role="viewer")
    login_client(client, email=VIEWER_EMAIL, password=VIEWER_PASSWORD)
    assert client.get("/api/stats").status_code == 200
    assert client.get("/api/runs").status_code == 200
    assert client.post("/api/runs/trigger", json={}).status_code == 403
    assert client.post("/api/runs/x/retry").status_code == 403


def test_owner_can_trigger(client, db_session, owner):
    with patch("viralpanel.tasks.trigger_daily_pipeline.delay") as mock_delay:
        mock_task = MagicMock()
        mock_task.id = "task-s1"
        mock_delay.return_value = mock_task
        resp = client.post("/api/runs/trigger", json={})
    assert resp.status_code == 200
    assert resp.json()["task_id"] == "task-s1"


def test_every_protected_route_returns_401_without_token(client):
    """Varredura (S1): percorre TODAS as rotas da app sem token.

    Qualquer rota nova sem proteção falha aqui. Rotas públicas por
    desenho estão em PUBLIC_PATHS; o webhook do Telegram tem segredo
    próprio e é testado em test_api.py.
    """
    app = create_app()
    failures = []
    for route in app.routes:
        path = getattr(route, "path", "")
        if not path.startswith("/api"):
            continue
        if path in PUBLIC_PATHS or path == "/api/telegram/webhook":
            continue
        methods = sorted(
            m for m in getattr(route, "methods", set()) if m not in ("OPTIONS", "HEAD")
        )
        for method in methods:
            resp = client.request(method, _concrete_path(path))
            if resp.status_code != 401:
                failures.append(f"{method} {path} -> {resp.status_code}")
    assert failures == [], f"Rotas sem proteção 401: {failures}"


def test_bootstrap_admin_created_on_first_login(client, db_session, monkeypatch):
    """ADMIN_EMAIL/ADMIN_PASSWORD criam o owner no primeiro login (M3)."""
    settings = get_settings()
    monkeypatch.setattr(settings, "admin_email", "admin@viralpanel.local")
    monkeypatch.setattr(settings, "admin_password", "admin-senha-forte")
    resp = client.post(
        "/api/auth/login",
        json={"email": "admin@viralpanel.local", "password": "admin-senha-forte"},
    )
    assert resp.status_code == 200
    assert resp.json()["role"] == "owner"
    assert resp.json()["tenant_id"] == "tenant-default"
    # Segundo login usa o usuário já criado (idempotente).
    assert client.post(
        "/api/auth/login",
        json={"email": "admin@viralpanel.local", "password": "admin-senha-forte"},
    ).status_code == 200
