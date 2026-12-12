"""Unit and integration tests for ViralPanel REST API."""

from datetime import datetime, timezone
from unittest.mock import MagicMock, patch
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from viralpanel.api import routes
from viralpanel.api.app import create_app
from viralpanel.config import Settings
from viralpanel.database import get_db_session
from viralpanel.models import Asset, Base, PipelineRun, Publication, Script, SourceVideo, DEFAULT_TENANT_ID


@pytest.fixture(name="db_session")
def fixture_db_session():
    """In-memory SQLite DB session for API tests."""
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
    """TestClient configured with overridden database dependency."""
    app = create_app()

    def override_get_db():
        yield db_session

    app.dependency_overrides[get_db_session] = override_get_db
    with TestClient(app) as test_client:
        # S1: a API exige sessão; os testes logam como owner.
        from tests.auth_helpers import authed_client

        authed_client(test_client, db_session)
        yield test_client


def test_api_health(client):
    """Test health check endpoint."""
    response = client.get("/api/health")
    assert response.status_code == 200
    data = response.json()
    assert "status" in data
    assert data["database"] == "connected"


def test_api_stats_empty(client):
    """Test stats endpoint on empty database."""
    response = client.get("/api/stats")
    assert response.status_code == 200
    data = response.json()
    assert data["total_runs"] == 0
    assert data["total_videos"] == 0
    assert data["total_scripts"] == 0
    assert data["total_publications"] == 0


def test_api_runs_crud_and_stats(client, db_session):
    """Test listing runs and statistics calculation."""
    run1 = PipelineRun(
        id="run-001",
        stage="publishing",
        status="completed",
        duration_seconds=12.5,
        tenant_id=DEFAULT_TENANT_ID,
    )
    run2 = PipelineRun(
        id="run-002",
        stage="studio",
        status="failed",
        error_message="Test failure",
        duration_seconds=5.0,
        tenant_id=DEFAULT_TENANT_ID,
    )
    db_session.add_all([run1, run2])
    db_session.commit()

    # Test /api/runs
    response = client.get("/api/runs")
    assert response.status_code == 200
    data = response.json()
    assert len(data) == 2

    # Test /api/runs/{id}
    res_single = client.get(f"/api/runs/{run1.id}")
    assert res_single.status_code == 200
    assert res_single.json()["status"] == "completed"

    res_not_found = client.get("/api/runs/non-existent-id")
    assert res_not_found.status_code == 404

    # Test /api/stats with populated runs
    res_stats = client.get("/api/stats")
    assert res_stats.status_code == 200
    stats = res_stats.json()
    assert stats["total_runs"] == 2
    assert stats["successful_runs"] == 1
    assert stats["failed_runs"] == 1


def test_api_videos_scripts_and_assets(client, db_session):
    """Test listing source videos, scripts, and assets."""
    video = SourceVideo(
        id="sv-1",
        platform="tiktok",
        url="https://tiktok.com/@test/video/123",
        author="@coach_mindset",
        metrics={"views": 150000, "likes": 18000},
        score=88.5,
        status="selected",
        tenant_id=DEFAULT_TENANT_ID,
    )
    db_session.add(video)
    db_session.flush()

    script = Script(
        id="sc-1",
        source_video_id=video.id,
        hook="Pare de procrastinar agora!",
        script_text="Texto completo do roteiro...",
        version=1,
        metadata_json={
            "factual_claims": [{"claim": "Foco exige eliminação de distrações."}],
            "closing_thought": "Você não sabia. Agora sabe.",
            "cta": "Salva esse vídeo.",
        },
        tenant_id=DEFAULT_TENANT_ID,
    )
    script_without_meta = Script(
        id="sc-2",
        source_video_id=video.id,
        hook="Segundo roteiro",
        script_text="Texto sem metadata.",
        version=2,
        metadata_json=None,
        tenant_id=DEFAULT_TENANT_ID,
    )
    db_session.add_all([script, script_without_meta])
    db_session.flush()

    asset = Asset(
        id="as-1",
        script_id=script.id,
        asset_type="final_video",
        file_path="/tmp/test_final.mp4",
        duration_seconds=42.0,
        tenant_id=DEFAULT_TENANT_ID,
    )
    pub = Publication(
        id="pb-1",
        asset_id=asset.id,
        platform="tiktok",
        status="published",
        url="https://tiktok.com/@me/video/999",
        published_at=datetime.now(timezone.utc),
        tenant_id=DEFAULT_TENANT_ID,
    )
    db_session.add_all([asset, pub])
    db_session.commit()

    # Test /api/videos
    res_videos = client.get("/api/videos")
    assert res_videos.status_code == 200
    v_data = res_videos.json()
    assert len(v_data) == 1
    assert v_data[0]["id"] == "sv-1"
    assert v_data[0]["score"] == 88.5

    # Test /api/scripts
    res_scripts = client.get(f"/api/scripts?source_video_id={video.id}")
    assert res_scripts.status_code == 200
    s_data = res_scripts.json()
    assert len(s_data) == 2
    by_id = {item["id"]: item for item in s_data}
    assert "Pare de procrastinar" in by_id["sc-1"]["hook"]
    assert by_id["sc-1"]["metadata_json"] == {
        "factual_claims": [{"claim": "Foco exige eliminação de distrações."}],
        "closing_thought": "Você não sabia. Agora sabe.",
        "cta": "Salva esse vídeo.",
    }
    assert by_id["sc-2"]["metadata_json"] is None

    # Test /api/assets
    res_assets = client.get(f"/api/assets?script_id={script.id}")
    assert res_assets.status_code == 200
    a_data = res_assets.json()
    assert len(a_data) == 1
    assert a_data[0]["asset_type"] == "final_video"

    # Test /api/publications
    res_pubs = client.get(f"/api/publications?platform=tiktok")
    assert res_pubs.status_code == 200
    p_data = res_pubs.json()
    assert len(p_data) == 1
    assert p_data[0]["platform"] == "tiktok"
    assert p_data[0]["url"] == "https://tiktok.com/@me/video/999"


@patch("viralpanel.tasks.trigger_daily_pipeline.delay")
def test_api_trigger_pipeline(mock_celery_delay, client):
    """Test triggering daily automation via API."""
    mock_task = MagicMock()
    mock_task.id = "mock-celery-task-12345"
    mock_celery_delay.return_value = mock_task

    response = client.post("/api/runs/trigger")
    assert response.status_code == 200
    data = response.json()
    assert data["task_id"] == "mock-celery-task-12345"
    assert "sucesso" in data["message"]
    mock_celery_delay.assert_called_once()


def test_settings_default_urls_use_ipv4_loopback(monkeypatch):
    """Default service URLs must use 127.0.0.1 instead of localhost."""
    for env_key in (
        "DATABASE_URL",
        "REDIS_URL",
        "CELERY_BROKER_URL",
        "CELERY_RESULT_BACKEND",
    ):
        monkeypatch.delenv(env_key, raising=False)

    settings = Settings(_env_file=None)
    assert (
        settings.database_url
        == "postgresql+psycopg2://viraluser:viralpass@127.0.0.1:5432/viralpanel"
    )
    assert settings.redis_url == "redis://127.0.0.1:6379/0"
    assert settings.celery_broker_url == "redis://127.0.0.1:6379/0"
    assert settings.celery_result_backend == "redis://127.0.0.1:6379/0"
    for url in (
        settings.database_url,
        settings.redis_url,
        settings.celery_broker_url,
        settings.celery_result_backend,
    ):
        assert "localhost" not in url


def test_api_health_reuses_cached_redis_client(client):
    """Repeated /api/health calls reuse cached Redis client keyed by redis_url."""
    mock_redis_client = MagicMock()
    mock_redis_client.ping.return_value = True
    mock_settings = MagicMock(redis_url="redis://127.0.0.1:6379/0")

    routes._redis_clients.clear()
    try:
        with (
            patch.object(routes, "get_settings", return_value=mock_settings),
            patch("redis.Redis.from_url", return_value=mock_redis_client) as mock_from_url,
        ):
            res1 = client.get("/api/health")
            res2 = client.get("/api/health")

        assert res1.status_code == 200
        assert res2.status_code == 200
        assert res1.json()["redis"] == "connected"
        assert res2.json()["redis"] == "connected"
        mock_from_url.assert_called_once_with(
            "redis://127.0.0.1:6379/0",
            socket_connect_timeout=1.0,
            socket_timeout=1.0,
        )
        assert mock_redis_client.ping.call_count == 2
    finally:
        routes._redis_clients.clear()


def test_api_health_handles_redis_ping_error_with_cached_client(client):
    """/api/health returns 200 with redis error details when ping() raises."""
    mock_redis_client = MagicMock()
    mock_redis_client.ping.side_effect = RuntimeError("connection refused")
    mock_settings = MagicMock(redis_url="redis://127.0.0.1:6379/0")

    routes._redis_clients.clear()
    try:
        with (
            patch.object(routes, "get_settings", return_value=mock_settings),
            patch("redis.Redis.from_url", return_value=mock_redis_client) as mock_from_url,
        ):
            res = client.get("/api/health")

        assert res.status_code == 200
        data = res.json()
        assert data["status"] == "healthy"
        assert data["database"] == "connected"
        assert data["redis"].startswith("error: ")
        assert "connection refused" in data["redis"]
        mock_from_url.assert_called_once_with(
            "redis://127.0.0.1:6379/0",
            socket_connect_timeout=1.0,
            socket_timeout=1.0,
        )
    finally:
        routes._redis_clients.clear()


def _seed_webhook_run(db_session, run_id: str = "run-wh-1") -> tuple[str, str, str]:
    video = SourceVideo(
        id=f"sv-{run_id}",
        platform="tiktok",
        url=f"https://tiktok.com/@zunto/video/{run_id}",
        author="@zunto",
        score=95.0,
        status="awaiting_approval",
        tenant_id=DEFAULT_TENANT_ID,
    )
    db_session.add(video)
    db_session.flush()

    script = Script(
        id=f"sc-{run_id}",
        source_video_id=video.id,
        hook="Você sabia disso?",
        script_text="Texto científico completo.",
        version=1,
        tenant_id=DEFAULT_TENANT_ID,
    )
    db_session.add(script)
    db_session.flush()

    asset = Asset(
        id=f"as-{run_id}",
        script_id=script.id,
        asset_type="final_video",
        file_path="/tmp/final_wh.mp4",
        duration_seconds=30.0,
        tenant_id=DEFAULT_TENANT_ID,
    )
    db_session.add(asset)
    db_session.flush()

    run = PipelineRun(
        id=run_id,
        stage="supervision",
        status="running",
        run_metadata={
            "final_asset_id": asset.id,
            "selected_video_id": video.id,
            "approval_status": "awaiting_approval",
        },
        tenant_id=DEFAULT_TENANT_ID,
    )
    db_session.add(run)
    db_session.commit()
    return run.id, asset.id, video.id


def test_telegram_webhook_rejects_unset_missing_or_wrong_secret_before_parsing(client):
    """Fail-closed 401/403 on unset, missing, or mismatched X-Telegram-Bot-Api-Secret-Token."""
    # 1. Secret unset in settings -> 403 even if body is invalid JSON
    unset_settings = Settings(
        telegram_webhook_secret=None,
        telegram_chat_id="555111",
        pipeline_mock_mode=True,
        _env_file=None,
    )
    with patch.object(routes, "get_settings", return_value=unset_settings):
        res_unset = client.post(
            "/api/telegram/webhook",
            content=b"{not-valid-json",
            headers={"X-Telegram-Bot-Api-Secret-Token": "any-secret"},
        )
    assert res_unset.status_code in (401, 403)

    configured_settings = Settings(
        telegram_webhook_secret="wh-super-secret-123",
        telegram_chat_id="555111",
        pipeline_mock_mode=True,
        _env_file=None,
    )
    with patch.object(routes, "get_settings", return_value=configured_settings):
        # 2. Missing header -> 401 before body parsing
        res_missing = client.post(
            "/api/telegram/webhook",
            content=b"{not-valid-json",
        )
        assert res_missing.status_code in (401, 403)

        # 3. Wrong header -> 403 before body parsing
        res_wrong = client.post(
            "/api/telegram/webhook",
            content=b"{not-valid-json",
            headers={"X-Telegram-Bot-Api-Secret-Token": "wrong-secret"},
        )
        assert res_wrong.status_code in (401, 403)


def test_telegram_webhook_authorized_unauthorized_chat_idempotent_and_stale(
    client, db_session
):
    """Test authorized 200, unauthorized chat 403, duplicate idempotency, and stale callbacks."""
    import fakeredis

    run_id, asset_id, video_id = _seed_webhook_run(db_session, run_id="run-wh-auth")
    fake_redis = fakeredis.FakeRedis()
    configured_settings = Settings(
        telegram_webhook_secret="wh-secret-ok",
        telegram_chat_id="777000",
        pipeline_mock_mode=True,
        redis_url="redis://127.0.0.1:6379/0",
        _env_file=None,
    )
    headers = {"X-Telegram-Bot-Api-Secret-Token": "wh-secret-ok"}

    published_events: list[dict] = []

    class StubPubService:
        def __init__(self, notifier=None):
            self.notifier = notifier

        def publish_asset(self, db, asset, script, platforms=None):
            published_events.append({"asset_id": asset.id, "platforms": platforms})
            return []

    routes._redis_clients.clear()
    try:
        with (
            patch.object(routes, "get_settings", return_value=configured_settings),
            patch.object(routes, "_get_redis_client", return_value=fake_redis),
            patch.object(routes, "PublishingService", StubPubService),
        ):
            # Unauthorized chat_id -> 403 without mutating DB or publishing
            res_unauth = client.post(
                "/api/telegram/webhook",
                headers=headers,
                json={
                    "update_id": 2001,
                    "callback_query": {
                        "id": "cb-unauth-1",
                        "data": f"approve_all:{run_id}",
                        "message": {"chat": {"id": 999999}},
                    },
                },
            )
            assert res_unauth.status_code == 403
            assert published_events == []
            assert db_session.get(SourceVideo, video_id).status == "awaiting_approval"

            # Authorized granular approval for TikTok -> 200
            valid_payload = {
                "update_id": 2002,
                "callback_query": {
                    "id": "cb-tt-2002",
                    "data": f"approve_platform:tiktok:{run_id}",
                    "message": {"chat": {"id": 777000}},
                },
            }
            res_ok = client.post("/api/telegram/webhook", headers=headers, json=valid_payload)
            assert res_ok.status_code == 200
            assert res_ok.json()["ok"] is True
            assert res_ok.json()["status"] == "approved"
            assert published_events == [{"asset_id": asset_id, "platforms": ["tiktok"]}]

            # Duplicate replay of exact same callback -> 200 duplicate, no extra publish
            res_dup = client.post("/api/telegram/webhook", headers=headers, json=valid_payload)
            assert res_dup.status_code == 200
            assert res_dup.json()["ok"] is True
            assert res_dup.json()["status"] == "duplicate"
            assert len(published_events) == 1

            # Stale/out-of-order reject after approval -> 200 ignored
            res_stale_reject = client.post(
                "/api/telegram/webhook",
                headers=headers,
                json={
                    "update_id": 2003,
                    "callback_query": {
                        "id": "cb-stale-rej-2003",
                        "data": f"reject:{run_id}",
                        "message": {"chat": {"id": 777000}},
                    },
                },
            )
            assert res_stale_reject.status_code == 200
            assert res_stale_reject.json()["status"] == "ignored"
            assert db_session.get(SourceVideo, video_id).status == "approved"

            # Second run: reject first, then out-of-order approve_all -> 200 ignored, zero publish
            run2_id, _, video2_id = _seed_webhook_run(db_session, run_id="run-wh-rej")
            res_rej = client.post(
                "/api/telegram/webhook",
                headers=headers,
                json={
                    "update_id": 2004,
                    "callback_query": {
                        "id": "cb-rej-2004",
                        "data": f"reject:{run2_id}",
                        "message": {"chat": {"id": 777000}},
                    },
                },
            )
            assert res_rej.status_code == 200
            assert res_rej.json()["status"] == "rejected"

            res_app_after_rej = client.post(
                "/api/telegram/webhook",
                headers=headers,
                json={
                    "update_id": 2005,
                    "callback_query": {
                        "id": "cb-app-2005",
                        "data": f"approve_all:{run2_id}",
                        "message": {"chat": {"id": 777000}},
                    },
                },
            )
            assert res_app_after_rej.status_code == 200
            assert res_app_after_rej.json()["status"] == "ignored"
            assert len(published_events) == 1
            assert db_session.get(SourceVideo, video2_id).status == "rejected"
    finally:
        routes._redis_clients.clear()

