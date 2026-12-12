"""Fase 4 — E5: consultas e índices.

- ``_occupied_publication_slots`` filtra por status e por
  ``scheduled_for >= agora`` (no SQL em PostgreSQL; em Python no
  SQLite) e slots passados não ocupam nada.
- Índice composto (platform, status, scheduled_for) em publications
  (migration 011).
- ``/stats`` com cache curto por (tenant, engine).
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from viralpanel.api import routes
from viralpanel.database import Base
from viralpanel.models import Asset, PipelineRun, Publication, Script, SourceVideo
from viralpanel.tasks import _occupied_publication_slots


@pytest.fixture
def alembic_config_sqlite(tmp_path):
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


from pathlib import Path


def _factory():
    eng = create_engine(
        "sqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(eng)
    return sessionmaker(bind=eng, expire_on_commit=False)


def _tz():
    from zoneinfo import ZoneInfo

    return ZoneInfo("America/Sao_Paulo")


def test_occupied_slots_excludes_past_and_failed():
    factory = _factory()
    # Horários no fuso do perfil (como os testes de grade fazem): o
    # SQLite grava datetimes sem tz e a leitura reinterpreta no fuso.
    now = datetime.now(_tz())
    now_utc = now.astimezone(timezone.utc)
    with factory() as db:
        for platform, status, when in [
            ("tiktok", "scheduled", now + timedelta(hours=2)),
            ("tiktok", "scheduled", now - timedelta(hours=2)),  # passado
            ("youtube", "failed", now + timedelta(hours=2)),  # não ocupa
            ("youtube", "pending_reconciliation", now + timedelta(hours=3)),
            ("instagram", "scheduled", None),  # sem horário
        ]:
            db.add(
                Publication(
                    asset_id="a1", platform=platform, status=status,
                    scheduled_for=when,
                )
            )
        db.commit()
        occupied = _occupied_publication_slots(db, _tz(), now=now_utc)
    from viralpanel.tasks import _normalize_slot_instant

    expected_future = _normalize_slot_instant(now + timedelta(hours=2), _tz())
    assert ("tiktok", expected_future) in occupied
    assert len(occupied) == 2  # só os dois futuros com status que ocupa
    assert all(p != "instagram" for p, _ in occupied)


def test_occupied_slots_scales_with_many_rows():
    """1000 linhas fora do filtro não atrasam nem poluem o resultado."""
    factory = _factory()
    now = datetime.now(_tz())
    now_utc = now.astimezone(timezone.utc)
    with factory() as db:
        for i in range(1000):
            db.add(
                Publication(
                    asset_id=f"a{i}", platform="tiktok", status="failed",
                    scheduled_for=now + timedelta(hours=1),
                )
            )
        db.add(
            Publication(
                asset_id="a-live", platform="tiktok", status="scheduled",
                scheduled_for=now + timedelta(hours=1),
            )
        )
        db.commit()
        occupied = _occupied_publication_slots(db, _tz(), now=now_utc)
    assert len(occupied) == 1


def test_migration_011_creates_composite_index(alembic_config_sqlite):
    cfg, engine = alembic_config_sqlite
    with engine.connect() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "head")
    indexes = inspect(engine).get_indexes("publications")
    names = {idx["name"] for idx in indexes}
    assert "ix_publications_platform_status_scheduled_for" in names
    idx = next(
        i for i in indexes
        if i["name"] == "ix_publications_platform_status_scheduled_for"
    )
    assert idx["column_names"] == ["platform", "status", "scheduled_for"]


def test_stats_cache_returns_cached_within_ttl(monkeypatch):
    monkeypatch.setattr(routes, "STATS_CACHE_TTL_SECONDS", 60)
    factory = _factory()
    user = SimpleNamespace(tenant_id="tenant-default")
    with factory() as db:
        db.add(PipelineRun(status="completed", tenant_id="tenant-default"))
        db.commit()
        first = routes.get_stats(db=db, user=user)
        assert first.total_runs == 1
        db.add(PipelineRun(status="completed", tenant_id="tenant-default"))
        db.commit()
        second = routes.get_stats(db=db, user=user)
        assert second.total_runs == 1  # cache: ainda 1, não 2


def test_stats_cache_expires_after_ttl(monkeypatch):
    monkeypatch.setattr(routes, "STATS_CACHE_TTL_SECONDS", 0)
    factory = _factory()
    user = SimpleNamespace(tenant_id="tenant-default")
    with factory() as db:
        db.add(PipelineRun(status="completed", tenant_id="tenant-default"))
        db.commit()
        assert routes.get_stats(db=db, user=user).total_runs == 1
        db.add(PipelineRun(status="completed", tenant_id="tenant-default"))
        db.commit()
        assert routes.get_stats(db=db, user=user).total_runs == 2
