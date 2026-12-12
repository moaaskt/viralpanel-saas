"""B3: a trava de duplicata não pode vazar (Fase 1).

Critério de aceite do plano: teste que força erro em
``build_default_services()`` e verifica que a trava foi liberada e que o
retry executa de verdade.
"""
import pytest

fakeredis = pytest.importorskip("fakeredis")

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from viralpanel.database import Base
from viralpanel.idempotency import IdempotencyManager
from viralpanel.models import PipelineRun
from viralpanel.storage import StorageManager
from viralpanel.tasks import build_default_services as real_build
from viralpanel.tasks import trigger_daily_pipeline


def _make_factory():
    eng = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    return sessionmaker(bind=eng, expire_on_commit=False)


def test_falha_no_build_libera_trava_e_retry_executa(tmp_path, monkeypatch):
    factory = _make_factory()
    locker = IdempotencyManager(client=fakeredis.FakeRedis())
    calls = {"n": 0}

    def flaky_build(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            # Simula o caso do plano: sem TELEGRAM_BOT_TOKEN.
            raise ValueError("TELEGRAM_BOT_TOKEN is required when PIPELINE_MOCK_MODE=false")
        services = real_build(*args, mock=True, **kwargs)
        # Isola os arquivos do teste (o build padrão usaria ./storage).
        _discovery, scripting, studio, _supervision, _publishing = services
        storage = StorageManager(tmp_path)
        scripting.downloader.storage = storage
        studio.storage = storage
        return services

    monkeypatch.setattr("viralpanel.tasks.build_default_services", flaky_build)

    kw = {"session_factory": factory, "locker": locker}
    # .run() executa o corpo da task sem o maquinário de autoretry do Celery.
    with pytest.raises(ValueError, match="TELEGRAM_BOT_TOKEN"):
        trigger_daily_pipeline.run("2026-01-05", **kw)

    # A trava foi liberada: dá para adquiri-la de novo (não ficou presa 6h).
    assert locker.acquire_lock("daily:2026-01-05", ttl_seconds=6 * 3600) is True
    locker.release_lock("daily:2026-01-05")

    # O retry executa de verdade (não volta como `skipped: duplicate`).
    result = trigger_daily_pipeline.run("2026-01-05", **kw)
    assert result["status"] == "completed"
    assert result["selected_video_id"] and result["script_id"] and result["final_asset_id"]
    with factory() as db:
        runs = db.scalars(select(PipelineRun)).all()
        assert len(runs) == 1
        assert runs[0].status == "completed"

    # Depois do sucesso, a trava continua valendo (semântica preservada):
    # uma terceira tentativa no mesmo dia é ignorada como duplicata.
    again = trigger_daily_pipeline.run("2026-01-05", **kw)
    assert again["status"] == "skipped"
    assert again["reason"] == "duplicate"
