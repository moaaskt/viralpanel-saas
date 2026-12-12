"""Detecção de run travada (stale-run): heartbeat, limite e marcação.

Cobre ``viralpanel.stale_runs`` (find/mark/touch), o ``_set_stage`` de
``tasks.py`` e a reconciliação em ``GET /api/runs``. A regra de ouro: só o
status da run muda — nunca publicações, assets ou scripts.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from viralpanel.api.app import create_app
from viralpanel.database import Base, get_db_session
from viralpanel.models import (
    DEFAULT_TENANT_ID,
    Asset,
    PipelineRun,
    Publication,
    Script,
    SourceVideo,
)
from viralpanel.stale_runs import (
    HEARTBEAT_KEY,
    STALE_AFTER_MINUTES,
    find_stale_runs,
    mark_stale_runs_failed,
    touch_run_heartbeat,
)
from viralpanel.tasks import _set_stage

NOW = datetime(2026, 12, 11, 6, 0, tzinfo=timezone.utc)


@pytest.fixture(name="db_session")
def fixture_db_session():
    engine = create_engine(
        "sqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()
    engine.dispose()


def _make_run(
    db_session: Session,
    *,
    status: str = "running",
    stage: str = "render",
    started_hours_ago: float = 2.0,
    heartbeat_minutes_ago: float | None = None,
) -> PipelineRun:
    meta: dict = {}
    if heartbeat_minutes_ago is not None:
        meta[HEARTBEAT_KEY] = (
            NOW - timedelta(minutes=heartbeat_minutes_ago)
        ).isoformat()
    run = PipelineRun(
        stage=stage,
        status=status,
        started_at=NOW - timedelta(hours=started_hours_ago),
        run_metadata=meta,
    )
    db_session.add(run)
    db_session.commit()
    return run


def test_stale_after_limit_by_started_at(db_session: Session):
    old = _make_run(db_session, started_hours_ago=2.0)
    recent = _make_run(db_session, started_hours_ago=0.1)
    stale = find_stale_runs(db_session, now=NOW)
    assert [r.id for r in stale] == [old.id]
    assert recent.id not in [r.id for r in stale]


def test_completed_and_failed_runs_are_never_stale(db_session: Session):
    _make_run(db_session, status="completed", started_hours_ago=5.0)
    _make_run(db_session, status="failed", started_hours_ago=5.0)
    assert find_stale_runs(db_session, now=NOW) == []


def test_heartbeat_beats_started_at(db_session: Session):
    # Começou há 2h, mas o heartbeat é de 5 min atrás: está viva.
    alive = _make_run(db_session, started_hours_ago=2.0, heartbeat_minutes_ago=5)
    # Começou há 5 min, mas o último heartbeat é de 2h: travou no estágio.
    stuck = _make_run(db_session, started_hours_ago=0.1, heartbeat_minutes_ago=120)
    stale = find_stale_runs(db_session, now=NOW)
    assert [r.id for r in stale] == [stuck.id]
    assert alive.id not in [r.id for r in stale]


def test_custom_limit(db_session: Session):
    run = _make_run(db_session, started_hours_ago=0.4)  # 24 min
    assert find_stale_runs(db_session, stale_after_minutes=15, now=NOW) == [run]
    assert find_stale_runs(db_session, stale_after_minutes=30, now=NOW) == []


def test_mark_stale_runs_failed_marks_only_status(db_session: Session):
    # Uma publicação existente não pode ser tocada pela reconciliação.
    source = SourceVideo(url="https://example.com/source", author="zunto", status="approved")
    db_session.add(source)
    db_session.flush()
    script = Script(source_video_id=source.id, hook="Hook?", script_text="Texto.")
    db_session.add(script)
    db_session.flush()
    asset = Asset(script_id=script.id, asset_type="final_video", file_path="/tmp/v.mp4")
    db_session.add(asset)
    db_session.flush()
    pub = Publication(asset_id=asset.id, platform="tiktok", status="published",
                      url="https://example.com/t", published_at=NOW)
    db_session.add(pub)
    db_session.commit()

    stale = _make_run(db_session, started_hours_ago=3.0, stage="render")
    marked = mark_stale_runs_failed(db_session, now=NOW)
    assert [r.id for r in marked] == [stale.id]
    db_session.refresh(stale)
    assert stale.status == "failed"
    assert "worker interrompido" in (stale.error_message or "")
    assert str(STALE_AFTER_MINUTES) in (stale.error_message or "")
    assert stale.duration_seconds is not None and stale.duration_seconds > 0
    # Nada além da run mudou.
    assert db_session.query(Publication).count() == 1
    assert db_session.query(Publication).one().status == "published"
    assert db_session.query(Asset).count() == 1

    # Segunda chamada não marca de novo (já não está "running").
    assert mark_stale_runs_failed(db_session, now=NOW) == []


def test_touch_run_heartbeat_stamps_metadata_and_summary(db_session: Session):
    run = _make_run(db_session, started_hours_ago=0.1)
    summary: dict = {"run_date": "2026-12-11"}
    stamp = touch_run_heartbeat(db_session, run, summary)
    assert run.run_metadata[HEARTBEAT_KEY] == stamp
    assert summary[HEARTBEAT_KEY] == stamp
    # O heartbeat é recente: a run não é stale.
    assert find_stale_runs(db_session, now=NOW) == []


def test_set_stage_updates_stage_and_heartbeat(db_session: Session):
    run = _make_run(db_session, started_hours_ago=0.1, stage="init")
    summary: dict = {}
    _set_stage(db_session, run, "production", summary)
    assert run.stage == "production"
    assert HEARTBEAT_KEY in (run.run_metadata or {})
    assert summary[HEARTBEAT_KEY] == run.run_metadata[HEARTBEAT_KEY]
    assert find_stale_runs(db_session, now=NOW) == []


def test_get_runs_reconciles_stale_runs(db_session: Session):
    from tests.auth_helpers import login_client, seed_tenant_and_user

    seed_tenant_and_user(db_session)
    stale = _make_run(db_session, started_hours_ago=3.0, stage="render")
    # A reconciliação e a listagem são filtradas por tenant (M3).
    stale.tenant_id = DEFAULT_TENANT_ID
    db_session.commit()
    app = create_app()

    def override_get_db():
        yield db_session

    app.dependency_overrides[get_db_session] = override_get_db
    with TestClient(app) as client:
        login_client(client)
        resp = client.get("/api/runs")
    assert resp.status_code == 200
    rows = {row["id"]: row for row in resp.json()}
    assert rows[stale.id]["status"] == "failed"
    assert "worker interrompido" in (rows[stale.id]["error_message"] or "")
