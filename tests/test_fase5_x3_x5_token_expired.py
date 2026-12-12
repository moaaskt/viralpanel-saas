"""Fase 5 — X3/X5: token expirado vira conexão expirada + alerta.

Meta Graph erro 190, Google invalid_grant e TikTok 401 de token
expirado não podem falhar silenciosamente a cada publicação: o
publicador devolve o erro, o PublishingService detecta e marca a
conexão do canal como ``expired`` (com alerta no Telegram). A
reconexão é manual — o token nunca é apagado.
"""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from viralpanel.database import Base
from viralpanel.models import (
    Asset,
    Channel,
    Connection,
    Script,
    SourceVideo,
    Tenant,
)
from viralpanel.publishing.auth import is_expired_token_error
from viralpanel.publishing.base import BasePublisher, PublicationResult
from viralpanel.publishing.connections import mark_connection_expired
from viralpanel.publishing.service import PublishingService


def _factory():
    eng = create_engine(
        "sqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(eng)
    return sessionmaker(bind=eng, expire_on_commit=False)


def _setup(db):
    db.add(Tenant(id="tenant-default", name="Default"))
    ch = Channel(
        id="ch-1", tenant_id="tenant-default", niche_id="animais", name="Canal",
    )
    db.add(ch)
    conn = Connection(
        channel_id="ch-1", platform="facebook", status="active",
        account_id="page-1",
    )
    db.add(conn)
    src = SourceVideo(url="https://example.com/v1", author="zunto", status="approved")
    db.add(src)
    db.flush()
    script = Script(source_video_id=src.id, hook="Hook?", script_text="Texto.")
    db.add(script)
    db.flush()
    asset = Asset(
        script_id=script.id, asset_type="final_video",
        file_path="/tmp/video.mp4", tenant_id="tenant-default",
    )
    db.add(asset)
    db.commit()
    return asset


class FailingPublisher(BasePublisher):
    """Publicador que sempre falha com a mensagem dada."""

    def __init__(self, platform: str, error_message: str):
        self.platform_name = platform
        self._error = error_message

    def publish(self, video_path, metadata, scheduled_for=None):
        return PublicationResult(
            success=False, platform=self.platform_name, status="failed",
            error_message=self._error,
        )


def test_detector_matches_known_expired_signals():
    assert is_expired_token_error(
        '{"error": {"code": 190, "message": "Error validating access token"}}'
    )
    assert is_expired_token_error("Error validating access token: session expired")
    assert is_expired_token_error('{"error": "invalid_grant", "error_description": "Token expired"}')
    assert is_expired_token_error("401 Unauthorized: access_token expired")
    assert is_expired_token_error("Token has expired")
    assert not is_expired_token_error("chunk size is invalid")
    assert not is_expired_token_error("timeout after 30s")
    assert not is_expired_token_error(None)
    assert not is_expired_token_error("")


def _service(publishers):
    import fakeredis

    from viralpanel.idempotency import IdempotencyManager

    return PublishingService(
        publishers=publishers,
        locker=IdempotencyManager(client=fakeredis.FakeRedis()),
    )


def test_meta_190_marks_connection_expired():
    factory = _factory()
    with factory() as db:
        asset = _setup(db)
        service = _service(
            publishers={
                "facebook": FailingPublisher(
                    "facebook",
                    '{"error": {"code": 190, "message": "Error validating access token"}}',
                )
            },
        )
        pubs = service.publish_asset(
            db=db, asset=asset, script=asset.script,
            platforms=["facebook"], channel_id="ch-1",
        )
        assert pubs[0].status == "failed"
        conn = db.query(Connection).filter_by(channel_id="ch-1").one()
        assert conn.status == "expired"


def test_non_auth_error_does_not_expire_connection():
    factory = _factory()
    with factory() as db:
        asset = _setup(db)
        service = _service(
            publishers={
                "facebook": FailingPublisher("facebook", "chunk size is invalid")
            },
        )
        pubs = service.publish_asset(
            db=db, asset=asset, script=asset.script,
            platforms=["facebook"], channel_id="ch-1",
        )
        assert pubs[0].status == "failed"
        conn = db.query(Connection).filter_by(channel_id="ch-1").one()
        assert conn.status == "active"


def test_mark_connection_expired_is_idempotent_and_safe_without_connection():
    factory = _factory()
    with factory() as db:
        assert mark_connection_expired(db, "ch-x", "youtube") is None
        _setup(db)
        conn = mark_connection_expired(db, "ch-1", "facebook")
        assert conn.status == "expired"
        conn2 = mark_connection_expired(db, "ch-1", "facebook")
        assert conn2.status == "expired"
