"""Testes da Observabilidade (fases 0–4): probes, service, paginação,
retry de runs/publicações e o fluxo Telegram -> Facebook.

Padrão dos testes existentes: SQLite em memória + TestClient com a
dependência de banco sobrescrita; Celery/Redis falsos (fakeredis) onde
houver infra externa.
"""

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import fakeredis
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from viralpanel.api.app import create_app
from viralpanel.config import Settings
from viralpanel.database import Base, get_db_session
from viralpanel.idempotency import IdempotencyManager
from viralpanel.models import Asset, PipelineRun, Publication, Script, SourceVideo, DEFAULT_TENANT_ID
from viralpanel.observability.pagination import (
    apply_list_query,
    resolve_list_query,
)
from viralpanel.observability.providers import (
    BeatProbe,
    CeleryInspector,
    CeleryProbe,
    DatabaseProbe,
    ProbeResult,
    QueueProbe,
    RedisProbe,
    StorageProbe,
)
from viralpanel.observability.schemas import FailureItemSchema
from viralpanel.observability.service import ObservabilityService
from viralpanel.publishing.base import MockPublisher
from viralpanel.publishing.service import PublishingService
from viralpanel.telegram.client import MockTelegramClient
from viralpanel.telegram.service import SupervisionService

AUTHORIZED_CHAT_ID = "999888777"


# ---------------------------------------------------------------- fixtures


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
        # S1: a API exige sessão; os testes logam como owner.
        from tests.auth_helpers import authed_client

        authed_client(test_client, db_session)
        yield test_client


def _make_run(run_id, status="completed", stage="production", hours_ago=0,
              error=None):
    return PipelineRun(
        id=run_id,
        stage=stage,
        status=status,
        error_message=error,
        started_at=datetime.now(timezone.utc) - timedelta(hours=hours_ago),
        duration_seconds=12.5,
        tenant_id=DEFAULT_TENANT_ID,
    )


def _make_failed_publication(db_session, tmp_path, platform="facebook"):
    video_file = tmp_path / f"video-{platform}.mp4"
    video_file.write_bytes(b"MOCKMP4DATA")
    src = SourceVideo(url=f"https://example.com/{platform}", author="zunto", tenant_id=DEFAULT_TENANT_ID)
    db_session.add(src)
    db_session.flush()
    script = Script(
        source_video_id=src.id,
        hook="Gancho de teste.",
        script_text="Texto.",
        metadata_json={"title": "Vídeo de teste"},
        tenant_id=DEFAULT_TENANT_ID,
    )
    db_session.add(script)
    db_session.flush()
    asset = Asset(
        script_id=script.id,
        asset_type="final_video",
        file_path=str(video_file),
        duration_seconds=15.0,
        tenant_id=DEFAULT_TENANT_ID,
    )
    db_session.add(asset)
    db_session.flush()
    pub = Publication(asset_id=asset.id, platform=platform, status="failed", tenant_id=DEFAULT_TENANT_ID)
    db_session.add(pub)
    db_session.commit()
    return pub, asset, script


class _FakeProbe:
    """Probe falso para o service (nome, status, latência, detalhe)."""

    def __init__(self, name, status="ok", detail="ok"):
        self.name = name
        self._status = status
        self._detail = detail

    def check(self):
        return ProbeResult(
            name=self.name, status=self._status, latency_ms=1.0,
            detail=self._detail,
        )


class _FakeInspector:
    """CeleryInspector falso: sem workers, sem tarefas."""

    def __init__(self, workers=None, active=None, reserved=None,
                 scheduled=None, queues=None):
        self._workers = workers or []
        self._active = active or []
        self._reserved = reserved or []
        self._scheduled = scheduled or []
        self._queues = queues or {}

    def ping(self):
        return list(self._workers)

    def snapshot(self):
        from viralpanel.observability.providers import CelerySnapshot

        return CelerySnapshot(
            workers=list(self._workers),
            active=list(self._active),
            reserved=list(self._reserved),
            scheduled=list(self._scheduled),
        )

    def active_queues(self):
        return dict(self._queues)


class _FakeQueueProbe:
    def __init__(self, depth=0, messages=None):
        self._depth = depth
        self._messages = messages or []

    def depth(self):
        return self._depth

    def peek(self, count=50):
        return list(self._messages[:count])


def _make_service(db_session, probes=None, inspector=None, queue_probe=None):
    return ObservabilityService(
        probes=probes
        or [_FakeProbe("postgresql"), _FakeProbe("redis")],
        inspector=inspector or _FakeInspector(),
        queue_probe=queue_probe or _FakeQueueProbe(),
    )


# ---------------------------------------------------------------- paginação


def test_resolve_list_query_defaults():
    lq = resolve_list_query(
        page=None, page_size=None, sort_by=None, sort_dir="desc",
        limit=None, offset=None,
        allowed_sorts={"started_at": (), "status": ()},
        default_sort="started_at",
    )
    assert lq.page == 1
    assert lq.page_size == 20
    assert lq.sort_by == "started_at"
    assert lq.sort_dir == "desc"


def test_resolve_list_query_legacy_limit_offset():
    lq = resolve_list_query(
        page=None, page_size=None, sort_by=None, sort_dir="desc",
        limit=10, offset=20,
        allowed_sorts={"started_at": ()},
        default_sort="started_at",
    )
    assert (lq.page, lq.page_size) == (3, 10)


def test_resolve_list_query_invalid_sort_and_dir():
    with pytest.raises(HTTPException) as exc:
        resolve_list_query(
            page=1, page_size=20, sort_by="nao_existe", sort_dir="desc",
            limit=None, offset=None,
            allowed_sorts={"started_at": ()}, default_sort="started_at",
        )
    assert exc.value.status_code == 422
    with pytest.raises(HTTPException) as exc:
        resolve_list_query(
            page=1, page_size=20, sort_by="started_at", sort_dir="sideways",
            limit=None, offset=None,
            allowed_sorts={"started_at": ()}, default_sort="started_at",
        )
    assert exc.value.status_code == 422


def test_apply_list_query_total_sort_and_page(db_session):
    for i, status in enumerate(["completed", "failed", "failed", "running"]):
        db_session.add(_make_run(f"run-{i}", status=status))
    db_session.commit()
    lq = resolve_list_query(
        page=2, page_size=2, sort_by="started_at", sort_dir="desc",
        limit=None, offset=None,
        allowed_sorts={"started_at": (PipelineRun.started_at,)},
        default_sort="started_at",
    )
    rows, total = apply_list_query(
        db_session, select(PipelineRun), lq
    )
    assert total == 4
    assert len(rows) == 2
    # Página 2: os dois mais antigos (ordem desc por started_at).
    assert rows[0].id == "run-1"


def test_apply_list_query_sort_by_status_groups_equal(db_session):
    db_session.add(_make_run("run-a", status="completed", hours_ago=3))
    db_session.add(_make_run("run-b", status="failed", hours_ago=2))
    db_session.add(_make_run("run-c", status="failed", hours_ago=1))
    db_session.commit()
    lq = resolve_list_query(
        page=1, page_size=10, sort_by="status", sort_dir="asc",
        limit=None, offset=None,
        allowed_sorts={
            "status": (PipelineRun.status, PipelineRun.started_at.desc())
        },
        default_sort="status",
    )
    rows, total = apply_list_query(db_session, select(PipelineRun), lq)
    assert total == 3
    assert [r.status for r in rows] == ["completed", "failed", "failed"]
    # Desempate por data desc dentro do mesmo status.
    assert [r.id for r in rows[1:]] == ["run-c", "run-b"]


# ---------------------------------------------------------------- probes


def test_database_probe_ok(db_session):
    result = DatabaseProbe(db_session).check()
    assert result.status == "ok"
    assert result.latency_ms is not None


def test_database_probe_down_when_session_broken():
    broken = MagicMock()
    broken.execute.side_effect = RuntimeError("banco fora")
    result = DatabaseProbe(broken).check()
    assert result.status == "down"
    assert "banco fora" in result.detail


def test_redis_probe_with_fakeredis():
    result = RedisProbe(fakeredis.FakeRedis()).check()
    assert result.status == "ok"


def test_queue_probe_depth_and_peek(tmp_path):
    client = fakeredis.FakeRedis()
    assert QueueProbe(client).depth() == 0
    import base64
    import json

    body = base64.b64encode(json.dumps([["2026-01-01"], {}]).encode()).decode()
    envelope = json.dumps(
        {
            "headers": {
                "task": "viralpanel.tasks.trigger_daily_pipeline",
                "id": "task-1",
            },
            "body": body,
        }
    ).encode()
    client.rpush("celery", envelope)
    probe = QueueProbe(client)
    assert probe.depth() == 1
    peeked = probe.peek()
    assert len(peeked) == 1
    assert peeked[0]["name"] == "viralpanel.tasks.trigger_daily_pipeline"
    assert peeked[0]["state"] == "queued"


def test_celery_inspector_no_workers():
    class _FakeControl:
        def inspect(self, timeout=None):
            class _Insp:
                def ping(self):
                    return None

                def active(self):
                    return None

                def reserved(self):
                    return None

                def scheduled(self):
                    return None

            return _Insp()

    class _FakeApp:
        control = _FakeControl()

    inspector = CeleryInspector(_FakeApp())
    assert inspector.ping() == []
    snapshot = inspector.snapshot()
    assert snapshot.workers == [] and snapshot.active == []
    assert CeleryProbe(inspector).check().status == "down"


def test_celery_inspector_with_workers_normalizes_tasks():
    class _FakeControl:
        def inspect(self, timeout=None):
            class _Insp:
                def ping(self):
                    return {"worker1@host": {"ok": "pong"}}

                def active(self):
                    return {
                        "worker1@host": [
                            {
                                "id": "t-1",
                                "name": "viralpanel.tasks.trigger_daily_pipeline",
                                "args": ["2026-01-01"],
                                "kwargs": {},
                                "hostname": "worker1@host",
                                "time_start": 1700000000.0,
                            }
                        ]
                    }

                def reserved(self):
                    return {}

                def scheduled(self):
                    return {
                        "worker1@host": [
                            {
                                "request": {
                                    "id": "t-2",
                                    "name": "viralpanel.tasks.trigger_daily_pipeline",
                                    "args": [],
                                    "kwargs": {},
                                },
                                "eta": "2026-01-02T01:00:00+00:00",
                            }
                        ]
                    }

            return _Insp()

    class _FakeApp:
        control = _FakeControl()

    inspector = CeleryInspector(_FakeApp())
    assert inspector.ping() == ["worker1@host"]
    snapshot = inspector.snapshot()
    assert len(snapshot.active) == 1
    assert snapshot.active[0]["state"] == "active"
    assert snapshot.active[0]["waiting_seconds"] is not None
    assert len(snapshot.scheduled) == 1
    assert snapshot.scheduled[0]["eta"] == "2026-01-02T01:00:00+00:00"


def test_storage_probe_ok_and_missing(tmp_path):
    assert StorageProbe(str(tmp_path)).check().status == "ok"
    missing = StorageProbe(str(tmp_path / "nao-existe")).check()
    assert missing.status == "down"


def test_beat_probe_no_runs_is_degraded(db_session):
    assert BeatProbe(db_session).check().status == "degraded"


def test_beat_probe_recent_run_is_ok(db_session):
    db_session.add(_make_run("run-recent", hours_ago=2))
    db_session.commit()
    assert BeatProbe(db_session).check().status == "ok"


def test_beat_probe_old_run_is_degraded(db_session):
    db_session.add(_make_run("run-old", hours_ago=40))
    db_session.commit()
    assert BeatProbe(db_session).check().status == "degraded"


# ---------------------------------------------------------------- service


def test_overview_aggregates_probes_and_counts(db_session):
    db_session.add(_make_run("run-1", status="completed", hours_ago=2))
    db_session.add(_make_run("run-2", status="failed", hours_ago=1,
                             error="boom"))
    db_session.add(_make_run("run-3", status="running", hours_ago=0))
    db_session.commit()
    service = _make_service(
        db_session,
        probes=[_FakeProbe("postgresql"), _FakeProbe("redis")],
        inspector=_FakeInspector(workers=["w1"]),
        queue_probe=_FakeQueueProbe(depth=3),
    )
    overview = service.get_overview(db_session)
    assert overview.status == "healthy"
    assert {c.name for c in overview.components} >= {
        "api", "postgresql", "redis",
    }
    assert overview.queue.queued == 3
    assert overview.queue.workers == 1
    assert overview.running_runs == 1
    assert overview.failed_runs_24h == 1
    assert overview.last_run is not None
    assert overview.last_run.id == "run-3"


def test_overview_degraded_when_a_probe_is_down(db_session):
    service = _make_service(
        db_session,
        probes=[_FakeProbe("postgresql"), _FakeProbe("redis", "down", "fora")],
    )
    assert service.get_overview(db_session).status == "degraded"


def test_overview_down_when_database_is_down(db_session):
    service = _make_service(
        db_session,
        probes=[_FakeProbe("postgresql", "down", "fora")],
    )
    assert service.get_overview(db_session).status == "down"


def test_get_workers_lists_queues_and_active_tasks(db_session):
    service = _make_service(
        db_session,
        inspector=_FakeInspector(
            workers=["w1@host"],
            active=[{"id": "t1", "worker": "w1@host"}],
            queues={"w1@host": ["celery"]},
        ),
    )
    workers = service.get_workers()
    assert len(workers.workers) == 1
    assert workers.workers[0].name == "w1@host"
    assert workers.workers[0].queues == ["celery"]
    assert workers.workers[0].active_tasks == 1


def test_get_failures_merges_runs_and_publications(db_session, tmp_path):
    db_session.add(_make_run("run-fail", status="failed", hours_ago=1,
                             error="render quebrou"))
    db_session.commit()
    pub, _, _ = _make_failed_publication(db_session, tmp_path)
    service = _make_service(db_session)
    lq = resolve_list_query(
        page=1, page_size=20, sort_by=None, sort_dir="desc",
        limit=None, offset=None,
        allowed_sorts={"occurred_at": (), "kind": ()},
        default_sort="occurred_at",
    )
    items, total = service.get_failures(db_session, lq)
    assert total == 2
    assert {i.kind for i in items} == {"run", "publication"}
    run_item = next(i for i in items if i.kind == "run")
    assert run_item.error_message == "render quebrou"
    assert run_item.retryable is True
    pub_item = next(i for i in items if i.kind == "publication")
    assert pub_item.platform == "facebook"
    # Publicação não guarda o motivo: sai vazio (limitação conhecida).
    assert pub_item.error_message is None


def test_get_failures_pagination(db_session):
    for i in range(5):
        db_session.add(_make_run(f"run-{i}", status="failed", hours_ago=i))
    db_session.commit()
    service = _make_service(db_session)
    lq = resolve_list_query(
        page=2, page_size=2, sort_by=None, sort_dir="desc",
        limit=None, offset=None,
        allowed_sorts={"occurred_at": (), "kind": ()},
        default_sort="occurred_at",
    )
    items, total = service.get_failures(db_session, lq)
    assert total == 5
    assert len(items) == 2
    assert items[0].id == "run-2"


# ---------------------------------------------------------------- API: overview / failures


def test_api_overview_fail_closed_when_infra_down(client, db_session):
    """Endpoint responde mesmo com Redis/worker fora (retrato parcial)."""
    db_session.add(_make_run("run-1", status="completed", hours_ago=2))
    db_session.commit()
    response = client.get("/api/observability/overview")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] in ("healthy", "degraded", "down")
    names = {c["name"] for c in data["components"]}
    assert {"api", "postgresql", "redis", "worker", "beat", "storage"} <= names
    assert data["components"][0]["name"] == "api"
    db_comp = next(c for c in data["components"] if c["name"] == "postgresql")
    assert db_comp["status"] == "ok"
    assert data["last_run"]["id"] == "run-1"


def test_api_failures_endpoint_and_total_header(client, db_session, tmp_path):
    db_session.add(_make_run("run-fail", status="failed", hours_ago=1,
                             error="x"))
    db_session.commit()
    _make_failed_publication(db_session, tmp_path)
    response = client.get("/api/observability/failures?page=1&page_size=10")
    assert response.status_code == 200
    assert response.headers["X-Total-Count"] == "2"
    kinds = {item["kind"] for item in response.json()}
    assert kinds == {"run", "publication"}


def test_api_failures_invalid_sort_returns_422(client):
    response = client.get("/api/observability/failures?sort_by=nao_existe")
    assert response.status_code == 422


def test_api_queue_and_workers_endpoints_fail_closed(client):
    for path in ("/api/observability/queue", "/api/observability/workers"):
        response = client.get(path)
        assert response.status_code == 200
        assert "checked_at" in response.json()


# ---------------------------------------------------------------- API: paginação nas listas existentes


def test_api_runs_pagination_sort_and_total_header(client, db_session):
    db_session.add(_make_run("run-a", status="completed", hours_ago=3))
    db_session.add(_make_run("run-b", status="failed", hours_ago=2))
    db_session.add(_make_run("run-c", status="failed", hours_ago=1))
    db_session.commit()
    response = client.get(
        "/api/runs?page=1&page_size=2&sort_by=status&sort_dir=asc"
    )
    assert response.status_code == 200
    assert response.headers["X-Total-Count"] == "3"
    assert [r["id"] for r in response.json()] == ["run-a", "run-c"]

    # Compatibilidade: limit/offset antigos continuam funcionando.
    response = client.get("/api/runs?limit=1&offset=1")
    assert response.status_code == 200
    assert response.headers["X-Total-Count"] == "3"
    assert len(response.json()) == 1

    # Filtro por status (novo) + ordenação inválida (422).
    response = client.get("/api/runs?status=failed")
    assert response.status_code == 200
    assert {r["id"] for r in response.json()} == {"run-b", "run-c"}
    response = client.get("/api/runs?sort_by=nao_existe")
    assert response.status_code == 422


def test_api_publications_pagination_and_status_filter(
    client, db_session, tmp_path
):
    pub, _, _ = _make_failed_publication(db_session, tmp_path)
    response = client.get("/api/publications?page=1&page_size=10&status=failed")
    assert response.status_code == 200
    assert response.headers["X-Total-Count"] == "1"
    assert response.json()[0]["id"] == pub.id
    assert response.json()[0]["title"] == "Vídeo de teste"


# ---------------------------------------------------------------- API: retry de run


@patch("viralpanel.tasks.trigger_daily_pipeline.delay")
def test_api_retry_run_creates_new_run_and_dispatches(
    mock_delay, client, db_session
):
    mock_delay.return_value = MagicMock(id="task-abc")
    db_session.add(_make_run("run-old", status="failed", error="render"))
    db_session.commit()
    response = client.post("/api/runs/run-old/retry?origin=pipeline")
    assert response.status_code == 200
    data = response.json()
    assert data["retry_of"] == "run-old"
    assert data["task_id"] == "task-abc"
    assert data["run_id"] != "run-old"
    mock_delay.assert_called_once()
    _, kwargs = mock_delay.call_args
    assert kwargs["existing_run_id"] == data["run_id"]
    assert kwargs["force"] is True
    # A original continua falhada no histórico; a nova está em andamento.
    original = db_session.get(PipelineRun, "run-old")
    assert original.status == "failed"
    new_run = db_session.get(PipelineRun, data["run_id"])
    assert new_run.status == "running"
    assert new_run.run_metadata["retry_of"] == "run-old"
    assert new_run.run_metadata["retry_origin"] == "pipeline"
    assert new_run.run_metadata["celery_task_id"] == "task-abc"


def test_api_retry_run_refuses_non_failed(client, db_session):
    db_session.add(_make_run("run-ok", status="completed"))
    db_session.commit()
    response = client.post("/api/runs/run-ok/retry")
    assert response.status_code == 409


def test_api_retry_run_refuses_when_another_is_running(client, db_session):
    db_session.add(_make_run("run-fail", status="failed", error="x"))
    db_session.add(_make_run("run-busy", status="running"))
    db_session.commit()
    response = client.post("/api/runs/run-fail/retry")
    assert response.status_code == 409


def test_api_retry_run_not_found(client):
    assert client.post("/api/runs/nao-existe/retry").status_code == 404


def test_retry_run_lock_taken_returns_conflict(db_session):
    """Trava de retry já segurada -> 409 (cobre o caminho do lock)."""
    from viralpanel.observability.retry import (
        RetryConflictError,
        retry_failed_run,
    )

    db_session.add(_make_run("run-fail", status="failed", error="x"))
    db_session.commit()
    busy_locker = MagicMock()
    busy_locker.acquire_lock.return_value = False
    with pytest.raises(RetryConflictError):
        retry_failed_run(db_session, "run-fail", "observability",
                         locker=busy_locker)



# ---------------------------------------------------------------- API: retry de publicação


class _StubPublishingService:
    """Imita a trava do PublishingService real (publicado bloqueia)."""

    def publish_asset(self, db, asset, script, platforms=None, **kwargs):
        platform = (platforms or ["facebook"])[0]
        blocking = db.scalars(
            select(Publication).where(
                Publication.asset_id == asset.id,
                Publication.platform == platform,
                Publication.status.in_(("published", "pending_reconciliation")),
            )
        ).first()
        if blocking is not None:
            return []
        pub = Publication(
            asset_id=asset.id,
            platform=platform,
            status="published",
            url="https://www.facebook.com/reel/2000000001",
            published_at=datetime.now(timezone.utc),
            tenant_id=DEFAULT_TENANT_ID,
        )
        db.add(pub)
        db.commit()
        return [pub]


@patch(
    "viralpanel.observability.retry.PublishingService",
    return_value=_StubPublishingService(),
)
def test_api_retry_publication_publishes_once(
    _mock_service, client, db_session, tmp_path
):
    pub, _, _ = _make_failed_publication(db_session, tmp_path)
    response = client.post(f"/api/publications/{pub.id}/retry?origin=publications")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "published"
    assert data["url"] == "https://www.facebook.com/reel/2000000001"
    assert data["title"] == "Vídeo de teste"
    # A falha original continua no histórico; a nova tentativa é outra linha.
    rows = db_session.scalars(
        select(Publication).where(Publication.asset_id == pub.asset_id)
    ).all()
    assert len(rows) == 2
    assert {r.status for r in rows} == {"failed", "published"}
    # Segundo clique: a publicação já foi resolvida -> 409, sem duplicar.
    response = client.post(f"/api/publications/{pub.id}/retry")
    assert response.status_code == 409
    rows = db_session.scalars(
        select(Publication).where(Publication.asset_id == pub.asset_id)
    ).all()
    assert len(rows) == 2


def test_api_retry_publication_refuses_non_failed(client, db_session, tmp_path):
    pub, _, _ = _make_failed_publication(db_session, tmp_path)
    pub.status = "published"
    db_session.commit()
    response = client.post(f"/api/publications/{pub.id}/retry")
    assert response.status_code == 409


def test_api_retry_publication_missing_video_file(client, db_session, tmp_path):
    pub, asset, _ = _make_failed_publication(db_session, tmp_path)
    asset.file_path = str(tmp_path / "sumiu.mp4")
    db_session.commit()
    response = client.post(f"/api/publications/{pub.id}/retry")
    assert response.status_code == 409


# ---------------------------------------------------------------- task: force ignora a trava diária


def test_task_force_bypasses_daily_lock(tmp_path):
    """Retry explícito roda no mesmo dia; disparo normal não duplica."""
    from viralpanel.celery_app import celery_app  # noqa: F401 - registra a task
    from viralpanel.database import Base as _Base
    from viralpanel.storage import StorageManager
    from viralpanel.tasks import build_default_services, trigger_daily_pipeline

    eng = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    _Base.metadata.create_all(eng)
    factory = sessionmaker(bind=eng, expire_on_commit=False)
    locker = IdempotencyManager(client=fakeredis.FakeRedis())
    discovery, scripting, studio, supervision, publishing = (
        build_default_services(mock=True)
    )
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
    r1 = trigger_daily_pipeline.apply(args=["2026-01-01"], kwargs=kw).get()
    assert r1["status"] == "completed"
    r2 = trigger_daily_pipeline.apply(args=["2026-01-01"], kwargs=kw).get()
    assert r2["status"] == "skipped"
    r3 = trigger_daily_pipeline.apply(
        args=["2026-01-01"], kwargs={**kw, "force": True}
    ).get()
    assert r3["status"] == "completed"
    with factory() as s:
        assert len(s.scalars(select(PipelineRun)).all()) == 2


# ---------------------------------------------------------------- Fase 4: Telegram -> Facebook (automatizado)


def _setup_produced_video(db_session, tmp_path):
    video_file = tmp_path / "final_reaction_9x16.mp4"
    video_file.write_bytes(b"MOCKMP4DATA")
    src = SourceVideo(
        url="https://www.tiktok.com/@creator/video/777",
        author="creator",
        score=125.0,
        status="produced",
        tenant_id=DEFAULT_TENANT_ID,
    )
    db_session.add(src)
    db_session.flush()
    script = Script(
        source_video_id=src.id,
        hook="Disciplina vence talento.",
        script_text="Texto completo.",
        version=1,
        metadata_json={"title": "Vídeo de teste"},
        tenant_id=DEFAULT_TENANT_ID,
    )
    db_session.add(script)
    db_session.flush()
    asset = Asset(
        script_id=script.id,
        asset_type="final_video",
        file_path=str(video_file),
        duration_seconds=15.0,
        tenant_id=DEFAULT_TENANT_ID,
    )
    db_session.add(asset)
    db_session.flush()
    run = PipelineRun(
        stage="supervision",
        status="running",
        run_metadata={"final_asset_id": asset.id, "selected_video_id": src.id},
        tenant_id=DEFAULT_TENANT_ID,
    )
    db_session.add(run)
    db_session.commit()
    return run.id, asset.id


def test_telegram_approve_facebook_publishes_once_and_lands_in_history(
    client, db_session, tmp_path
):
    """Aprovar Facebook no Telegram publica 1x e cai no histórico.

    Cobre o fluxo da seção 6 do plano no nível automatizado (o teste ao
    vivo com o token real da Página continua pendente do Moacir).
    """
    run_id, _asset_id = _setup_produced_video(db_session, tmp_path)
    service = SupervisionService(
        client=MockTelegramClient(default_chat_id=AUTHORIZED_CHAT_ID),
        supervised_mode=True,
        authorized_chat_id=AUTHORIZED_CHAT_ID,
        locker=IdempotencyManager(client=fakeredis.FakeRedis()),
    )
    publishing = PublishingService(
        publishers={"facebook": MockPublisher("facebook")},
        locker=IdempotencyManager(client=fakeredis.FakeRedis()),
    )
    result = service.process_callback(
        db_session,
        f"approve_platform:facebook:{run_id}",
        callback_query_id="cb-1",
        publishing_service=publishing,
        chat_id=AUTHORIZED_CHAT_ID,
        update_id=1001,
    )
    assert result == "approved"
    pubs = db_session.scalars(
        select(Publication).where(Publication.platform == "facebook")
    ).all()
    assert len(pubs) == 1
    assert pubs[0].status == "published"
    assert pubs[0].url.startswith("https://www.facebook.com/reel/")
    run = db_session.get(PipelineRun, run_id)
    assert run.run_metadata["approved_platforms"] == ["facebook"]
    assert run.run_metadata["approved_all"] is False

    # Segundo toque no mesmo botão: ignorado, sem duplicar.
    result = service.process_callback(
        db_session,
        f"approve_platform:facebook:{run_id}",
        callback_query_id="cb-2",
        publishing_service=publishing,
        chat_id=AUTHORIZED_CHAT_ID,
        update_id=1002,
    )
    assert result == "ignored"
    pubs = db_session.scalars(
        select(Publication).where(Publication.platform == "facebook")
    ).all()
    assert len(pubs) == 1

    # A publicação aparece no histórico (GET /api/publications).
    response = client.get("/api/publications?platform=facebook")
    assert response.status_code == 200
    assert len(response.json()) == 1
    assert response.json()[0]["status"] == "published"
    assert response.json()[0]["url"].startswith("https://www.facebook.com/reel/")


def test_telegram_reject_publishes_nothing(client, db_session, tmp_path):
    run_id, _asset_id = _setup_produced_video(db_session, tmp_path)
    service = SupervisionService(
        client=MockTelegramClient(default_chat_id=AUTHORIZED_CHAT_ID),
        supervised_mode=True,
        authorized_chat_id=AUTHORIZED_CHAT_ID,
        locker=IdempotencyManager(client=fakeredis.FakeRedis()),
    )
    publishing = PublishingService(
        publishers={"facebook": MockPublisher("facebook")},
        locker=IdempotencyManager(client=fakeredis.FakeRedis()),
    )
    result = service.process_callback(
        db_session,
        f"reject:{run_id}",
        callback_query_id="cb-9",
        publishing_service=publishing,
        chat_id=AUTHORIZED_CHAT_ID,
        update_id=2001,
    )
    assert result == "rejected"
    assert db_session.scalars(select(Publication)).all() == []
    assert client.get("/api/publications").json() == []
