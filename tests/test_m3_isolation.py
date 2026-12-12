"""M3: isolamento por tenant — o usuário A não enxerga nem altera nada do tenant B."""

from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from viralpanel.api.app import create_app
from viralpanel.database import get_db_session
from viralpanel.models import (
    DEFAULT_TENANT_ID,
    Asset,
    PipelineRun,
    Publication,
    Script,
    SourceVideo,
    Base,
)
from tests.auth_helpers import (
    OWNER_EMAIL,
    OWNER_PASSWORD,
    login_client,
    seed_tenant_and_user,
)

TENANT_B = "tenant-b"
EMAIL_B = "owner-b@viralpanel.local"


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
        yield test_client


def _seed_tenant_data(db_session, tenant_id: str, tag: str) -> dict:
    """Uma run + vídeo + roteiro + asset + publicação de um tenant."""
    run = PipelineRun(id=f"run-{tag}", stage="production", status="completed", tenant_id=tenant_id)
    failed_run = PipelineRun(
        id=f"run-{tag}-failed", stage="studio", status="failed",
        error_message="falha de teste", tenant_id=tenant_id,
    )
    video = SourceVideo(
        id=f"sv-{tag}", url=f"https://example.com/{tag}",
        author="@teste", score=90.0, status="selected", tenant_id=tenant_id,
    )
    db_session.add_all([run, failed_run, video])
    db_session.flush()
    script = Script(
        id=f"sc-{tag}", source_video_id=video.id, hook="Gancho.",
        script_text="Texto.", version=1, tenant_id=tenant_id,
    )
    db_session.add(script)
    db_session.flush()
    asset = Asset(
        id=f"as-{tag}", script_id=script.id, asset_type="final_video",
        file_path=f"/tmp/{tag}.mp4", duration_seconds=30.0, tenant_id=tenant_id,
    )
    db_session.add(asset)
    db_session.flush()
    pub = Publication(
        id=f"pb-{tag}", asset_id=asset.id, platform="tiktok",
        status="published", url=f"https://example.com/{tag}/pub",
        published_at=datetime.now(timezone.utc), tenant_id=tenant_id,
    )
    db_session.add(pub)
    db_session.commit()
    return {"run": run, "failed_run": failed_run, "video": video,
            "script": script, "asset": asset, "pub": pub}


@pytest.fixture(name="tenants_data")
def fixture_tenants_data(client, db_session):
    seed_tenant_and_user(db_session)  # owner A (tenant-default)
    seed_tenant_and_user(
        db_session, email=EMAIL_B, password=OWNER_PASSWORD,
        tenant_id=TENANT_B, tenant_name="Tenant B",
    )
    data_a = _seed_tenant_data(db_session, DEFAULT_TENANT_ID, "a")
    data_b = _seed_tenant_data(db_session, TENANT_B, "b")
    login_client(client)  # loga como A
    return {"a": data_a, "b": data_b}


def _login_as_b(client):
    client.post("/api/auth/logout")
    login_client(client, email=EMAIL_B, password=OWNER_PASSWORD)


def test_user_a_lists_only_own_tenant(client, db_session, tenants_data):
    assert sorted(r["id"] for r in client.get("/api/runs").json()) == [
        "run-a",
        "run-a-failed",
    ]
    assert [v["id"] for v in client.get("/api/videos").json()] == ["sv-a"]
    assert [s["id"] for s in client.get("/api/scripts").json()] == ["sc-a"]
    assert [a["id"] for a in client.get("/api/assets").json()] == ["as-a"]
    assert [p["id"] for p in client.get("/api/publications").json()] == ["pb-a"]
    stats = client.get("/api/stats").json()
    assert stats["total_runs"] == 2
    assert stats["total_videos"] == 1
    assert stats["total_publications"] == 1


def test_user_a_get_run_of_tenant_b_is_404(client, db_session, tenants_data):
    assert client.get("/api/runs/run-b").status_code == 404
    assert client.get("/api/runs/run-a").status_code == 200


def test_user_a_cannot_retry_run_of_tenant_b(client, db_session, tenants_data):
    with patch("viralpanel.tasks.trigger_daily_pipeline.delay") as mock_delay:
        mock_delay.return_value = MagicMock(id="task-x")
        assert client.post("/api/runs/run-b-failed/retry").status_code == 404
        assert client.post("/api/runs/run-a-failed/retry").status_code == 200


def test_trigger_creates_run_in_triggering_tenant(client, db_session, tenants_data):
    with patch("viralpanel.tasks.trigger_daily_pipeline.delay") as mock_delay:
        mock_delay.return_value = MagicMock(id="task-y")
        assert client.post("/api/runs/trigger", json={}).status_code == 200
    _, kwargs = mock_delay.call_args
    assert kwargs.get("tenant_id") == DEFAULT_TENANT_ID


def test_observability_scoped_to_tenant(client, db_session, tenants_data):
    failures = client.get("/api/observability/failures").json()
    assert {f["id"] for f in failures} == {"run-a-failed"}
    overview = client.get("/api/observability/overview").json()
    assert overview["failed_runs_24h"] == 1
    assert overview["last_run"]["id"] in {"run-a", "run-a-failed"}

    _login_as_b(client)
    failures_b = client.get("/api/observability/failures").json()
    assert {f["id"] for f in failures_b} == {"run-b-failed"}
    assert [r["id"] for r in client.get("/api/runs").json()] != ["run-a"]
    assert "run-b" in [r["id"] for r in client.get("/api/runs").json()]


def test_stale_reconciliation_does_not_touch_other_tenant(client, db_session, tenants_data):
    """A reconciliação de runs travadas na leitura só toca o próprio tenant."""
    from datetime import timedelta

    from viralpanel.stale_runs import mark_stale_runs_failed

    old = datetime.now(timezone.utc) - timedelta(hours=2)
    run_b = db_session.get(PipelineRun, "run-b")
    run_b.status = "running"
    run_b.started_at = old
    run_b.run_metadata = {}
    db_session.commit()
    # Listagem como A: a run B continua "running" (não foi marcada).
    client.get("/api/runs")
    assert db_session.get(PipelineRun, "run-b").status == "running"
    # Reconciliação explícita do tenant B marca.
    assert len(mark_stale_runs_failed(db_session, tenant_id=TENANT_B)) == 1
    assert db_session.get(PipelineRun, "run-b").status == "failed"
