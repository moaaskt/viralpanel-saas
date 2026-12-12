"""Fase 5 — X4: dispatch cronometrado do TikTok como job do Celery.

A Content Posting API não agenda: quem agenda é quem enfileira
``viralpanel.tasks.publish_tiktok_slot`` com ``eta`` (fila ``publish``,
E1). O script solto continua só para vídeos avulsos.
"""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from viralpanel.database import Base
from viralpanel.models import Asset, Publication, Script, SourceVideo
from viralpanel.publishing.base import MockPublisher
from viralpanel.publishing.service import PublishingService
from viralpanel.tasks import publish_tiktok_slot


def _factory():
    eng = create_engine(
        "sqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(eng)
    return sessionmaker(bind=eng, expire_on_commit=False)


def _chain(db):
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


def test_tiktok_slot_dry_run_validates_without_network():
    factory = _factory()
    with factory() as db:
        asset = _chain(db)
        result = publish_tiktok_slot.apply(
            args=[asset.id], kwargs={"session_factory": factory, "dry_run": True}
        ).get()
    assert result["status"] == "dry_run_ok"
    assert result["asset_id"] == asset.id
    assert result["hook"] == "Hook?"
    with factory() as db:
        assert db.query(Publication).count() == 0


def test_tiktok_slot_publishes_and_records():
    import fakeredis

    from viralpanel.idempotency import IdempotencyManager

    factory = _factory()
    with factory() as db:
        asset = _chain(db)
        service = PublishingService(
            publishers={"tiktok": MockPublisher("tiktok")},
            locker=IdempotencyManager(client=fakeredis.FakeRedis()),
        )
        result = publish_tiktok_slot.apply(
            args=[asset.id],
            kwargs={
                "session_factory": factory,
                "publishing_service": service,
            },
        ).get()
    assert result["status"] == "published"
    assert result["platform"] == "tiktok"
    assert result["publication_id"]
    with factory() as db:
        pubs = db.query(Publication).all()
        assert len(pubs) == 1
        assert pubs[0].platform == "tiktok"


def test_tiktok_slot_unknown_asset_fails_closed():
    factory = _factory()
    with pytest.raises(ValueError, match="Asset desconhecido"):
        publish_tiktok_slot.apply(
            args=["asset-inexistente"],
            kwargs={"session_factory": factory},
        ).get()


def test_tiktok_slot_task_is_routed_to_publish_queue():
    from viralpanel.celery_app import celery_app

    assert celery_app.conf.task_routes[
        "viralpanel.tasks.publish_tiktok_slot"
    ]["queue"] == "publish"
