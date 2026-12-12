"""M2: conexões por canal — tokens cifrados, renovação centralizada, sem vazamento."""

import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from viralpanel.api.app import create_app
from viralpanel.config import get_settings
from viralpanel.database import get_db_session
from viralpanel.models import Base, Channel, Connection
from viralpanel.publishing import connections as conn_mod
from viralpanel.publishing.connections import (
    build_publishers_for_channel,
    connection_tokens,
    get_connection,
    mark_expired_connections,
    refresh_connection,
    upsert_connection,
)
from viralpanel.publishing.crypto import (
    decrypt_token,
    encrypt_token,
    reset_fernet_cache,
)
from tests.auth_helpers import OWNER_PASSWORD, authed_client, seed_tenant_and_user

YT_TOKEN_A = "ya29.token-do-canal-A-12345678"
YT_TOKEN_B = "ya29.token-do-canal-B-87654321"
YT_REFRESH_A = "1//refresh-do-canal-A-abcdefgh"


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


@pytest.fixture(autouse=True)
def _reset_crypto():
    reset_fernet_cache()
    yield
    reset_fernet_cache()


def _make_channel(db_session, name="Canal", niche_id="animais"):
    channel = Channel(
        tenant_id="tenant-default", niche_id=niche_id, name=name,
        timezone="America/Sao_Paulo", schedule={"tiktok": ["19:00"]},
    )
    db_session.add(channel)
    db_session.commit()
    return channel


# ---------------------------------------------------------------- crypto


def test_fernet_roundtrip_and_wrong_key_fails(monkeypatch):
    assert encrypt_token("segredo-123") != "segredo-123"
    assert decrypt_token(encrypt_token("segredo-123")) == "segredo-123"
    assert encrypt_token(None) is None
    assert decrypt_token(None) is None
    # Cifragens do mesmo texto diferem (Fernet usa IV aleatório).
    assert encrypt_token("x") != encrypt_token("x")

    # Outra chave não decifra.
    settings = get_settings()
    other_key = Fernet.generate_key().decode()
    ciphertext = encrypt_token("segredo-123")
    monkeypatch.setattr(settings, "token_encryption_key", other_key)
    reset_fernet_cache()
    with pytest.raises(ValueError, match="inválido"):
        decrypt_token(ciphertext)


# ---------------------------------------------------------------- migration


@pytest.fixture
def alembic_config_sqlite(tmp_path):
    db_file = tmp_path / "test_m2.db"
    db_url = f"sqlite:///{db_file}"
    engine = create_engine(db_url)
    ini_path = Path(__file__).parent.parent / "alembic.ini"
    cfg = Config(str(ini_path))
    cfg.set_main_option("sqlalchemy.url", db_url.replace("%", "%%"))
    try:
        yield cfg, engine
    finally:
        engine.dispose()


def test_migration_006_creates_connections(alembic_config_sqlite):
    cfg, engine = alembic_config_sqlite
    with engine.connect() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "006")
    assert "connections" in inspect(engine).get_table_names()
    with engine.connect() as conn:
        cfg.attributes["connection"] = conn
        command.downgrade(cfg, "005")
    assert "connections" not in inspect(engine).get_table_names()


# ---------------------------------------------------------------- API


def test_connection_api_never_returns_tokens(client, db_session):
    channel = _make_channel(db_session)
    resp = client.post(
        f"/api/channels/{channel.id}/connections",
        json={
            "platform": "youtube",
            "access_token": YT_TOKEN_A,
            "refresh_token": YT_REFRESH_A,
            "scope": "youtube.upload",
            "account_id": "UC-canal-A",
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    # Nenhum campo de token na resposta.
    assert "access_token" not in data
    assert "refresh_token" not in data
    assert YT_TOKEN_A not in json.dumps(data)
    assert YT_REFRESH_A not in json.dumps(data)
    assert data["has_access_token"] is True
    assert data["has_refresh_token"] is True
    assert data["access_token_last4"] == YT_TOKEN_A[-4:]
    assert data["status"] == "active"
    assert data["account_id"] == "UC-canal-A"

    # No banco, o valor guardado é cifrado (não é o texto puro).
    row = db_session.scalar(
        select(Connection).where(Connection.channel_id == channel.id)
    )
    assert row.access_token != YT_TOKEN_A
    assert row.refresh_token != YT_REFRESH_A
    assert connection_tokens(row) == (YT_TOKEN_A, YT_REFRESH_A)

    listed = client.get(f"/api/channels/{channel.id}/connections").json()
    assert len(listed) == 1
    assert listed[0]["platform"] == "youtube"
    assert "access_token" not in listed[0]

    # Upsert parcial mantém o token anterior.
    resp2 = client.post(
        f"/api/channels/{channel.id}/connections",
        json={"platform": "youtube", "scope": "novo-escopo"},
    )
    assert resp2.status_code == 200
    assert resp2.json()["has_access_token"] is True
    assert resp2.json()["scope"] == "novo-escopo"

    assert client.delete(
        f"/api/channels/{channel.id}/connections/youtube"
    ).status_code == 204
    assert client.get(f"/api/channels/{channel.id}/connections").json() == []


def test_connection_api_validates_platform_and_tenant(client, db_session):
    channel = _make_channel(db_session)
    assert client.post(
        f"/api/channels/{channel.id}/connections",
        json={"platform": "orkut", "access_token": "x"},
    ).status_code == 400
    assert client.get("/api/channels/canal-fantasma/connections").status_code == 404

    # Viewer não cria conexão.
    seed_tenant_and_user(
        db_session, email="viewer@viralpanel.local",
        password=OWNER_PASSWORD, role="viewer",
    )
    client.post("/api/auth/logout")
    from tests.auth_helpers import login_client

    login_client(client, email="viewer@viralpanel.local", password=OWNER_PASSWORD)
    assert client.post(
        f"/api/channels/{channel.id}/connections",
        json={"platform": "youtube", "access_token": "x"},
    ).status_code == 403


def test_channel_delete_blocked_with_connections(client, db_session):
    channel = _make_channel(db_session)
    upsert_connection(db_session, channel_id=channel.id, platform="youtube",
                      access_token=YT_TOKEN_A)
    assert client.delete(f"/api/channels/{channel.id}").status_code == 409
    assert client.delete(
        f"/api/channels/{channel.id}/connections/youtube"
    ).status_code == 204
    assert client.delete(f"/api/channels/{channel.id}").status_code == 204


# ---------------------------------------------------------------- publishers


def test_two_channels_publish_with_different_youtube_accounts(db_session):
    """Dois canais publicam no YouTube com contas diferentes (M2)."""
    ch_a = _make_channel(db_session, name="A")
    ch_b = _make_channel(db_session, name="B")
    upsert_connection(db_session, channel_id=ch_a.id, platform="youtube",
                      access_token=YT_TOKEN_A, refresh_token=YT_REFRESH_A,
                      account_id="UC-A")
    upsert_connection(db_session, channel_id=ch_b.id, platform="youtube",
                      access_token=YT_TOKEN_B, refresh_token="1//refresh-B",
                      account_id="UC-B")
    pubs_a = build_publishers_for_channel(db_session, ch_a.id)
    pubs_b = build_publishers_for_channel(db_session, ch_b.id)
    assert pubs_a["youtube"].refresh_token == YT_REFRESH_A
    assert pubs_b["youtube"].refresh_token == "1//refresh-B"
    assert pubs_a["youtube"].refresh_token != pubs_b["youtube"].refresh_token


def test_expired_connection_is_skipped_and_alerted(db_session, caplog):
    channel = _make_channel(db_session)
    conn = upsert_connection(
        db_session, channel_id=channel.id, platform="instagram",
        access_token="ig-token-12345678",
        expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
    )
    # Expiração forçada direto no banco (status ainda active).
    conn.expires_at = datetime.now(timezone.utc) - timedelta(minutes=5)
    db_session.commit()
    with caplog.at_level(logging.WARNING):
        expired = mark_expired_connections(db_session)
    assert [c.id for c in expired] == [conn.id]
    assert db_session.get(Connection, conn.id).status == "expired"
    assert "expirada" in caplog.text
    assert "ig-token-12345678" not in caplog.text
    assert build_publishers_for_channel(db_session, channel.id) == {}


class _FakeTokenResponse:
    def __init__(self, payload):
        self._body = json.dumps(payload).encode()

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_youtube_refresh_centralized_and_persisted(db_session):
    """Renovação centralizada do YouTube persiste o novo token cifrado."""
    channel = _make_channel(db_session)
    conn = upsert_connection(
        db_session, channel_id=channel.id, platform="youtube",
        access_token="ya29.antigo-12345678", refresh_token=YT_REFRESH_A,
        expires_at=datetime.now(timezone.utc) - timedelta(minutes=5),
    )
    assert conn.status == "expired"  # upsert já marca pela expiração

    def fake_opener(request, timeout=30):
        import urllib.parse

        body = urllib.parse.parse_qs(request.data.decode())
        assert body["grant_type"] == ["refresh_token"]
        assert body["refresh_token"] == [YT_REFRESH_A]
        return _FakeTokenResponse({
            "access_token": "ya29.novo-87654321",
            "expires_in": 3600,
            "scope": "https://www.googleapis.com/auth/youtube.upload",
        })

    assert refresh_connection(db_session, conn, opener=fake_opener) is True
    fresh = db_session.get(Connection, conn.id)
    assert fresh.status == "active"
    assert connection_tokens(fresh)[0] == "ya29.novo-87654321"
    # SQLite devolve naive; comparar sem tz.
    assert fresh.expires_at.replace(tzinfo=timezone.utc) > datetime.now(timezone.utc)


def test_no_token_leaks_into_logs(db_session, caplog):
    """Criar conexão e montar publicadores não registra nenhum token."""
    channel = _make_channel(db_session)
    with caplog.at_level(logging.INFO):
        upsert_connection(db_session, channel_id=channel.id, platform="youtube",
                          access_token=YT_TOKEN_A, refresh_token=YT_REFRESH_A)
        build_publishers_for_channel(db_session, channel.id)
    assert YT_TOKEN_A not in caplog.text
    assert YT_REFRESH_A not in caplog.text
    # Nem o valor cifrado aparece (o log não inclui o conteúdo).
    row = get_connection(db_session, channel.id, "youtube")
    assert row.access_token not in caplog.text
