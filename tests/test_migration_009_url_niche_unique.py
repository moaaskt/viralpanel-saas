"""Migration 009: unicidade composta (url + niche) em source_videos."""

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from viralpanel.database import Base
from viralpanel.discovery.service import DiscoveryService
from viralpanel.discovery.tiktok import MockDiscoveryScraper
from viralpanel.models import SourceVideo


@pytest.fixture
def alembic_config_sqlite(tmp_path):
    db_file = tmp_path / "test_009.db"
    db_url = f"sqlite:///{db_file}"
    engine = create_engine(db_url)
    ini_path = Path(__file__).parent.parent / "alembic.ini"
    cfg = Config(str(ini_path))
    cfg.set_main_option("sqlalchemy.url", db_url.replace("%", "%%"))
    try:
        yield cfg, engine
    finally:
        engine.dispose()


def _revision(engine):
    with engine.connect() as conn:
        return MigrationContext.configure(conn).get_current_revision()


def test_migration_009_url_niche_composta(alembic_config_sqlite):
    """009 troca UNIQUE(url) por UNIQUE(url, niche); head passa a 009."""
    cfg, engine = alembic_config_sqlite
    with engine.connect() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "008")
    assert _revision(engine) == "008"

    with engine.connect() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "009")
    assert _revision(engine) == "009"

    uniques = inspect(engine).get_unique_constraints("source_videos")
    assert any(
        u["column_names"] == ["url", "niche"]
        and u["name"] == "uq_source_videos_url_niche"
        for u in uniques
    ), uniques
    assert not any(u["column_names"] == ["url"] for u in uniques)

    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO source_videos (id, platform, url, niche, status, collected_at) "
                "VALUES ('a','tiktok','https://x/v','animais','pending', CURRENT_TIMESTAMP)"
            )
        )
        # Mesma URL noutro nicho: permitido.
        conn.execute(
            text(
                "INSERT INTO source_videos (id, platform, url, niche, status, collected_at) "
                "VALUES ('b','tiktok','https://x/v','financas','pending', CURRENT_TIMESTAMP)"
            )
        )
        # Mesma URL no mesmo nicho: rejeitado.
        with pytest.raises(IntegrityError):
            conn.execute(
                text(
                    "INSERT INTO source_videos (id, platform, url, niche, status, collected_at) "
                    "VALUES ('c','tiktok','https://x/v','animais','pending', CURRENT_TIMESTAMP)"
                )
            )


def test_migration_009_downgrade_volta_url_unica(alembic_config_sqlite):
    """Downgrade 009 -> 008 restaura UNIQUE(url)."""
    cfg, engine = alembic_config_sqlite
    with engine.connect() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "009")
    assert _revision(engine) == "009"

    with engine.connect() as conn:
        cfg.attributes["connection"] = conn
        command.downgrade(cfg, "008")
    assert _revision(engine) == "008"
    uniques = inspect(engine).get_unique_constraints("source_videos")
    assert any(u["column_names"] == ["url"] for u in uniques)
    assert not any(u["column_names"] == ["url", "niche"] for u in uniques)


def test_coleta_mesma_url_em_dois_nichos_cria_duas_linhas():
    """Dedupe da descoberta é por (url, nicho): reaproveita entre nichos."""
    from datetime import datetime, timezone

    from sqlalchemy.pool import StaticPool

    eng = create_engine(
        "sqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(eng)
    factory = sessionmaker(bind=eng, expire_on_commit=False)
    now = datetime(2026, 11, 5, 12, 0, tzinfo=timezone.utc)

    with factory() as db:
        DiscoveryService(
            scraper=MockDiscoveryScraper(base_now=now), niche="animais"
        ).collect_and_rank(db=db, limit=5, now=now)
        DiscoveryService(
            scraper=MockDiscoveryScraper(base_now=now), niche="financas"
        ).collect_and_rank(db=db, limit=5, now=now)
        rows = db.scalars(select(SourceVideo)).all()
        assert len(rows) == 10
        assert {r.niche for r in rows} == {"animais", "financas"}
        # Segunda coleta no mesmo nicho não duplica.
        DiscoveryService(
            scraper=MockDiscoveryScraper(base_now=now), niche="animais"
        ).collect_and_rank(db=db, limit=5, now=now)
        assert len(db.scalars(select(SourceVideo)).all()) == 10
