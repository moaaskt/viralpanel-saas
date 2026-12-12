"""Fase 4 — E6: contexto da publicação gravado (decisão: opção A).

A publicação guarda niche, channel_id, hook, voice e avatar — o
histórico fica estável mesmo se o roteiro mudar, e a tela de
Publicações filtra por nicho e canal no banco. A leitura prefere o
contexto gravado e só usa a cadeia Asset -> Script quando a linha é
antiga (colunas vazias).
"""

from datetime import datetime, timezone

import pytest
from alembic.config import Config
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool


@pytest.fixture
def alembic_config_sqlite(tmp_path):
    """Engine SQLite isolado + Alembic Config p/ um banco temporário."""
    from pathlib import Path

    db_file = tmp_path / "test_migration.db"
    db_url = f"sqlite:///{db_file}"
    engine = create_engine(db_url)
    ini_path = Path(__file__).parent.parent / "alembic.ini"
    cfg = Config(str(ini_path))
    cfg.set_main_option("sqlalchemy.url", db_url.replace("%", "%%"))
    try:
        yield cfg, engine
    finally:
        engine.dispose()


from viralpanel.database import Base
from viralpanel.models import Asset, Publication, Script, SourceVideo
from viralpanel.observability.service import enrich_publication
from viralpanel.publishing.base import MockPublisher
from viralpanel.publishing.record import publication_context, record_publication
from viralpanel.publishing.service import PublishingService


def _factory():
    eng = create_engine(
        "sqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(eng)
    return sessionmaker(bind=eng, expire_on_commit=False)


def _chain(db, niche="animais", hook="Hook do gato?", voice="AntonioNeural",
          avatar="zunto_mascot.png"):
    src = SourceVideo(
        url="https://example.com/v1", author="zunto", status="approved",
        niche=niche,
    )
    db.add(src)
    db.flush()
    script = Script(
        source_video_id=src.id, hook=hook, script_text="Texto.",
        metadata_json={"voice": voice, "avatar": avatar, "title": "Título"},
    )
    db.add(script)
    db.flush()
    asset = Asset(
        script_id=script.id, asset_type="final_video",
        file_path="/tmp/video.mp4", tenant_id="tenant-default",
    )
    db.add(asset)
    db.commit()
    return asset


def test_publication_context_from_chain():
    factory = _factory()
    with factory() as db:
        asset = _chain(db)
        ctx = publication_context(asset, channel_id="ch-1")
    assert ctx == {
        "niche": "animais",
        "channel_id": "ch-1",
        "hook": "Hook do gato?",
        "voice": "AntonioNeural",
        "avatar": "zunto_mascot.png",
    }


def test_publish_asset_records_context():
    import fakeredis

    from viralpanel.idempotency import IdempotencyManager

    factory = _factory()
    with factory() as db:
        asset = _chain(db)
        service = PublishingService(
            publishers={"tiktok": MockPublisher("tiktok")},
            locker=IdempotencyManager(client=fakeredis.FakeRedis()),
        )
        pubs = service.publish_asset(
            db=db, asset=asset, script=asset.script,
            channel_id="ch-9",
        )
        assert len(pubs) == 1
        pub = pubs[0]
        assert pub.niche == "animais"
        assert pub.channel_id == "ch-9"
        assert pub.hook == "Hook do gato?"
        assert pub.voice == "AntonioNeural"
        assert pub.avatar == "zunto_mascot.png"


def test_record_publication_records_context_and_fills_on_update():
    factory = _factory()
    with factory() as db:
        asset = _chain(db)
        pub = record_publication(
            db, asset, "tiktok", status="scheduled",
            scheduled_for=datetime(2026, 12, 12, 19, 0, tzinfo=timezone.utc),
            channel_id="ch-2",
        )
        db.commit()
        assert pub.niche == "animais"
        assert pub.channel_id == "ch-2"
        assert pub.hook == "Hook do gato?"
        # Atualização scheduled -> published preenche o que faltar.
        pub2 = record_publication(
            db, asset, "tiktok", status="published",
            url="https://tiktok.com/@z/v/1",
            published_at=datetime(2026, 12, 12, 19, 5, tzinfo=timezone.utc),
        )
        db.commit()
        assert pub2.id == pub.id
        assert pub2.status == "published"
        assert pub2.niche == "animais"
        assert pub2.hook == "Hook do gato?"


def test_enrich_prefers_stored_context_over_chain():
    factory = _factory()
    with factory() as db:
        asset = _chain(db)
        pub = Publication(
            asset_id=asset.id, platform="youtube", status="published",
            niche="animais", channel_id="ch-3",
            hook="Hook GRAVADO (novo)",
            voice="Voz GRAVADA", avatar="Avatar GRAVADO",
        )
        db.add(pub)
        db.commit()
        enriched = enrich_publication(db, pub)
    assert enriched.hook == "Hook GRAVADO (novo)"
    assert enriched.voice == "Voz GRAVADA"
    assert enriched.avatar == "Avatar GRAVADO"
    assert enriched.niche == "animais"
    assert enriched.channel_id == "ch-3"


def test_enrich_falls_back_to_chain_for_legacy_rows():
    factory = _factory()
    with factory() as db:
        asset = _chain(db)
        pub = Publication(
            asset_id=asset.id, platform="youtube", status="published",
            niche="animais",
        )
        db.add(pub)
        db.commit()
        enriched = enrich_publication(db, pub)
    assert enriched.hook == "Hook do gato?"
    assert enriched.voice == "AntonioNeural"
    assert enriched.avatar == "zunto_mascot.png"


def test_migration_012_adds_columns(alembic_config_sqlite):
    from alembic import command
    from sqlalchemy import inspect

    cfg, engine = alembic_config_sqlite
    with engine.connect() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "head")
    cols = {c["name"] for c in inspect(engine).get_columns("publications")}
    assert {"channel_id", "hook", "voice", "avatar"} <= cols
