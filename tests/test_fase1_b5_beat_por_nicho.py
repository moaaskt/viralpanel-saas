"""B5: Beat por nicho (Fase 1).

Critério de aceite do plano: com três nichos ativos, o Beat gera três
runs distintas no dia, cada uma com sua trava.
"""
from types import SimpleNamespace

import pytest

fakeredis = pytest.importorskip("fakeredis")

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from viralpanel.celery_app import celery_app
from viralpanel.database import Base
from viralpanel.idempotency import IdempotencyManager
from viralpanel.models import PipelineRun
from viralpanel.storage import StorageManager
from viralpanel.tasks import (
    build_default_services,
    dispatch_daily_pipelines,
    trigger_daily_pipeline,
)

THREE_NICHES_YAML = """\
nichos:
  - id: curiosidades
    display_name: "Curiosidades"
    cor_da_legenda: "#FFD400"
  - id: animais
    display_name: "Animais"
    cor_da_legenda: "#FB923C"
  - id: financas
    display_name: "Finanças"
    cor_da_legenda: "#059669"
"""


def test_beat_tem_despachante_por_nicho():
    # Pós-merge da fase 2-3, o Beat tem dois despachantes: o por nicho
    # (B5) e o por canal (M1, a cada 15 min).
    assert set(celery_app.conf.beat_schedule) == {
        "daily-pipelines-dispatch",
        "channel-pipeline-dispatcher",
    }
    entry = celery_app.conf.beat_schedule["daily-pipelines-dispatch"]
    assert entry["task"] == "viralpanel.tasks.dispatch_daily_pipelines"
    channel_entry = celery_app.conf.beat_schedule["channel-pipeline-dispatcher"]
    assert channel_entry["task"] == "viralpanel.tasks.dispatch_due_channels"


def test_dispatch_enfileira_uma_run_por_nicho(tmp_path, monkeypatch):
    niches_path = tmp_path / "niches.yaml"
    niches_path.write_text(THREE_NICHES_YAML, encoding="utf-8")
    dispatched = []

    def fake_delay(*args, **kwargs):
        dispatched.append(kwargs)
        return SimpleNamespace(id=f"task-{kwargs.get('niche')}")

    monkeypatch.setattr(
        "viralpanel.tasks.trigger_daily_pipeline.delay", fake_delay
    )
    result = dispatch_daily_pipelines.run(
        run_date="2026-12-12", niches_path=str(niches_path)
    )
    assert result["status"] == "dispatched"
    assert result["run_date"] == "2026-12-12"
    assert [d["niche"] for d in result["niches"]] == [
        "curiosidades",
        "animais",
        "financas",
    ]
    assert len(dispatched) == 3
    assert all(d["run_date"] == "2026-12-12" for d in dispatched)
    assert {d["niche"] for d in dispatched} == {"curiosidades", "animais", "financas"}


def test_dispatch_com_niches_yaml_do_repo_enfileira_todos_os_nichos(monkeypatch):
    dispatched = []

    def fake_delay(*args, **kwargs):
        dispatched.append(kwargs)
        return SimpleNamespace(id=f"task-{kwargs.get('niche')}")

    monkeypatch.setattr(
        "viralpanel.tasks.trigger_daily_pipeline.delay", fake_delay
    )
    result = dispatch_daily_pipelines.run(run_date="2026-12-12")
    assert result["status"] == "dispatched"
    assert len(dispatched) == 9
    assert len({d["niche"] for d in dispatched}) == 9


def test_tres_nichos_geram_tres_runs_distintas_com_travas_proprias(tmp_path):
    """Três nichos no mesmo dia: três runs, cada uma com sua trava."""
    eng = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    factory = sessionmaker(bind=eng, expire_on_commit=False)
    locker = IdempotencyManager(client=fakeredis.FakeRedis())

    discovery, scripting, studio, supervision, publishing = build_default_services(mock=True)
    storage = StorageManager(tmp_path)
    scripting.downloader.storage = storage
    studio.storage = storage
    kw = {
        "session_factory": factory,
        "locker": locker,
        "discovery_service": discovery,
        "scripting_service": scripting,
        "studio_service": studio,
        "supervision_service": supervision,
        "publishing_service": publishing,
    }

    results = {}
    for niche in ("animais", "financas", "tecnologia"):
        results[niche] = trigger_daily_pipeline.run(
            "2026-12-12", niche=niche, **kw
        )
        assert results[niche]["status"] == "completed", niche

    run_ids = {r["run_id"] for r in results.values()}
    assert len(run_ids) == 3
    with factory() as db:
        runs = db.scalars(select(PipelineRun)).all()
        assert len(runs) == 3
        assert {r.niche for r in runs} == {"animais", "financas", "tecnologia"}
        assert all(r.status == "completed" for r in runs)

    # Cada nicho tem sua trava: repetir um nicho no mesmo dia é duplicata,
    # mas os outros nichos já rodaram sem colidir.
    again = trigger_daily_pipeline.run("2026-12-12", niche="animais", **kw)
    assert again["status"] == "skipped"
    assert again["reason"] == "duplicate"
    with factory() as db:
        assert len(db.scalars(select(PipelineRun)).all()) == 3
