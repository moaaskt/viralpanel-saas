"""B4: o "dia" da esteira usa o fuso do perfil (Fase 1).

Critério de aceite do plano: teste com relógio simulado às 22h de
Brasília confirmando que a data ainda é a de hoje.
"""
from datetime import date, datetime, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

fakeredis = pytest.importorskip("fakeredis")

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from viralpanel.database import Base
from viralpanel.dates import today_local
from viralpanel.idempotency import IdempotencyManager
from viralpanel.models import PipelineRun
from viralpanel.observability.retry import retry_failed_run
from viralpanel.scripting.zunto import load_default_zunto_profile
from viralpanel.tasks import trigger_daily_pipeline

TZ_SP = ZoneInfo("America/Sao_Paulo")


def test_today_local_22h_brasilia_ainda_e_hoje():
    # 22h de Brasília num sábado: no fuso do servidor (UTC) já é domingo.
    agora_sp = datetime(2026, 12, 12, 22, 0, tzinfo=TZ_SP)
    assert today_local(agora_sp) == date(2026, 12, 12)

    # O mesmo instante visto em UTC já virou o dia seguinte...
    agora_utc = agora_sp.astimezone(timezone.utc)
    assert agora_utc.date() == date(2026, 12, 13)
    # ...mas no fuso do perfil continua hoje.
    assert today_local(agora_utc) == date(2026, 12, 12)

    # Depois da meia-noite em Brasília, vira o dia seguinte.
    assert today_local(datetime(2026, 12, 13, 0, 30, tzinfo=TZ_SP)) == date(2026, 12, 13)


def test_trigger_daily_pipeline_usa_today_local(monkeypatch):
    """Sem run_date, a trava e o run_date vêm de today_local()."""
    monkeypatch.setattr("viralpanel.tasks.today_local", lambda now=None: date(2026, 12, 12))
    locker = IdempotencyManager(client=fakeredis.FakeRedis())
    # Trava já segurada para o dia de today_local(): o disparo é duplicata.
    assert locker.acquire_lock("daily:2026-12-12", ttl_seconds=6 * 3600) is True

    result = trigger_daily_pipeline.run(session_factory=None, locker=locker)
    assert result["status"] == "skipped"
    assert result["reason"] == "duplicate"
    assert result["run_date"] == "2026-12-12"


def test_retry_failed_run_usa_today_local(monkeypatch):
    """A nova run do retry carimba o run_date no fuso do perfil."""
    monkeypatch.setattr(
        "viralpanel.observability.retry.today_local", lambda now=None: date(2026, 12, 12)
    )
    monkeypatch.setattr(
        "viralpanel.tasks.trigger_daily_pipeline.delay",
        lambda *args, **kwargs: SimpleNamespace(id="task-123"),
    )
    eng = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    factory = sessionmaker(bind=eng, expire_on_commit=False)
    locker = IdempotencyManager(client=fakeredis.FakeRedis())

    with factory() as db:
        original = PipelineRun(status="failed", stage="production", run_metadata={"run_date": "2026-12-10"})
        db.add(original)
        db.commit()
        new_run, task_id = retry_failed_run(db, original.id, origin="teste", locker=locker)

    assert task_id == "task-123"
    assert new_run.run_metadata["run_date"] == "2026-12-12"
    assert new_run.run_metadata["celery_task_id"] == "task-123"


def test_slots_for_day_usa_today_local(monkeypatch):
    """A grade (semana vs fim de semana) segue o dia no fuso do perfil."""
    profile = load_default_zunto_profile()
    # Sábado 12/12/2026: grade de fim de semana.
    monkeypatch.setattr(
        "viralpanel.profiles.zunto_profile.today_local", lambda now=None: date(2026, 12, 12)
    )
    assert profile.slots_for_day()["tiktok"] == ["11:00", "15:00", "19:00"]
    # Sexta 11/12/2026: grade de semana.
    monkeypatch.setattr(
        "viralpanel.profiles.zunto_profile.today_local", lambda now=None: date(2026, 12, 11)
    )
    assert profile.slots_for_day()["tiktok"] == ["08:00", "12:30", "19:30"]
