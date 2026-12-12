"""M1: canais — CRUD, disparo por canal, grade do canal e despachante."""

from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import fakeredis
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from viralpanel.api.app import create_app
from viralpanel.database import get_db_session
from viralpanel.idempotency import IdempotencyManager
from viralpanel.models import Base, Channel, PipelineRun
from viralpanel.storage import StorageManager
from viralpanel.tasks import (
    _resolve_publish_schedule,
    build_default_services,
    dispatch_due_channels,
    trigger_daily_pipeline,
)
from tests.auth_helpers import (
    OWNER_EMAIL,
    OWNER_PASSWORD,
    authed_client,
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
        authed_client(test_client, db_session)
        yield test_client


def _make_channel(db_session, tenant_id="tenant-default", niche_id="animais",
                  name="Canal Animais", schedule=None, active=True):
    channel = Channel(
        tenant_id=tenant_id, niche_id=niche_id, name=name,
        timezone="America/Sao_Paulo", schedule=schedule or {}, active=active,
    )
    db_session.add(channel)
    db_session.commit()
    return channel


# ---------------------------------------------------------------- migration


@pytest.fixture
def alembic_config_sqlite(tmp_path):
    db_file = tmp_path / "test_m1.db"
    db_url = f"sqlite:///{db_file}"
    engine = create_engine(db_url)
    ini_path = Path(__file__).parent.parent / "alembic.ini"
    cfg = Config(str(ini_path))
    cfg.set_main_option("sqlalchemy.url", db_url.replace("%", "%%"))
    try:
        yield cfg, engine
    finally:
        engine.dispose()


def test_migration_006_creates_channels(alembic_config_sqlite):
    cfg, engine = alembic_config_sqlite
    with engine.connect() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "006")
    assert "channels" in inspect(engine).get_table_names()
    with engine.connect() as conn:
        cfg.attributes["connection"] = conn
        command.downgrade(cfg, "005")
    assert "channels" not in inspect(engine).get_table_names()


# ---------------------------------------------------------------- API CRUD


def test_create_channel_ok_and_validation(client, db_session):
    resp = client.post("/api/channels", json={
        "niche_id": "animais", "name": "Canal Animais",
        "schedule": {"tiktok": ["19:00"], "youtube": ["11:00", "19:00"]},
    })
    assert resp.status_code == 201, resp.text
    data = resp.json()
    assert data["tenant_id"] == "tenant-default"
    assert data["niche_id"] == "animais"
    assert data["schedule"] == {"tiktok": ["19:00"], "youtube": ["11:00", "19:00"]}
    assert data["active"] is True

    assert client.post("/api/channels", json={
        "niche_id": "nicho-fantasma", "name": "X",
    }).status_code == 400
    assert client.post("/api/channels", json={
        "niche_id": "animais", "name": "X",
        "schedule": {"orkut": ["19:00"]},
    }).status_code == 400
    assert client.post("/api/channels", json={
        "niche_id": "animais", "name": "X",
        "schedule": {"tiktok": ["25:00"]},
    }).status_code == 400
    assert client.post("/api/channels", json={
        "niche_id": "animais", "name": "X", "timezone": "Fuso/Fantasma",
    }).status_code == 400


def test_channel_crud_scoped_to_tenant_and_owner_only(client, db_session):
    seed_tenant_and_user(
        db_session, email=EMAIL_B, password=OWNER_PASSWORD,
        tenant_id=TENANT_B, tenant_name="Tenant B",
    )
    mine = _make_channel(db_session, name="Meu")
    other = _make_channel(db_session, tenant_id=TENANT_B, name="Outro")

    assert [c["id"] for c in client.get("/api/channels").json()] == [mine.id]
    assert client.get(f"/api/channels/{other.id}").status_code == 404
    assert client.get(f"/api/channels/{mine.id}").status_code == 200

    patched = client.patch(
        f"/api/channels/{mine.id}", json={"name": "Renomeado", "active": False}
    )
    assert patched.status_code == 200
    assert patched.json()["name"] == "Renomeado"
    assert patched.json()["active"] is False

    # Viewer lê, mas não cria/altera/remove.
    seed_tenant_and_user(
        db_session, email="viewer@viralpanel.local",
        password=OWNER_PASSWORD, role="viewer",
    )
    client.post("/api/auth/logout")
    login_client(client, email="viewer@viralpanel.local", password=OWNER_PASSWORD)
    assert client.get("/api/channels").status_code == 200
    assert client.post("/api/channels", json={
        "niche_id": "animais", "name": "X",
    }).status_code == 403
    assert client.patch(f"/api/channels/{mine.id}", json={"name": "Y"}).status_code == 403
    assert client.delete(f"/api/channels/{mine.id}").status_code == 403

    client.post("/api/auth/logout")
    login_client(client)
    assert client.delete(f"/api/channels/{mine.id}").status_code == 204
    assert client.get(f"/api/channels/{mine.id}").status_code == 404


# ---------------------------------------------------------------- trigger


def test_trigger_with_channel_id_forwards_channel_and_tenant(client, db_session):
    channel = _make_channel(db_session)
    with patch("viralpanel.tasks.trigger_daily_pipeline.delay") as mock_delay:
        mock_delay.return_value = MagicMock(id="task-ch")
        resp = client.post("/api/runs/trigger", json={"channel_id": channel.id})
    assert resp.status_code == 200
    mock_delay.assert_called_once_with(
        channel_id=channel.id, tenant_id="tenant-default"
    )


def test_trigger_with_other_tenant_channel_is_404(client, db_session):
    seed_tenant_and_user(
        db_session, email=EMAIL_B, password=OWNER_PASSWORD,
        tenant_id=TENANT_B, tenant_name="Tenant B",
    )
    other = _make_channel(db_session, tenant_id=TENANT_B)
    with patch("viralpanel.tasks.trigger_daily_pipeline.delay") as mock_delay:
        resp = client.post("/api/runs/trigger", json={"channel_id": other.id})
    assert resp.status_code == 404
    mock_delay.assert_not_called()


def test_pipeline_with_channel_uses_channel_niche_and_tenant(tmp_path):
    eng = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    factory = sessionmaker(bind=eng, expire_on_commit=False)
    with factory() as s:
        channel = Channel(
            tenant_id="tenant-default", niche_id="animais", name="Animais",
            timezone="America/Sao_Paulo", schedule={"tiktok": ["19:00"]},
        )
        s.add(channel)
        s.commit()
        channel_id = channel.id
    locker = IdempotencyManager(client=fakeredis.FakeRedis())
    discovery, scripting, studio, supervision, publishing = build_default_services(mock=True)
    storage = StorageManager(tmp_path)
    scripting.downloader.storage = storage
    studio.storage = storage
    kw = {
        "session_factory": factory, "locker": locker,
        "discovery_service": discovery, "scripting_service": scripting,
        "studio_service": studio, "supervision_service": supervision,
        "publishing_service": publishing,
        "channel_id": channel_id,
    }
    res = trigger_daily_pipeline.apply(args=["2026-01-03"], kwargs=kw).get()
    assert res["status"] == "completed"
    with factory() as s:
        run = s.get(PipelineRun, res["run_id"])
        assert run.tenant_id == "tenant-default"
        assert run.run_metadata["channel_id"] == channel_id
        assert run.run_metadata["niche"] == "animais"


def test_two_channels_same_niche_do_not_collide(tmp_path):
    """Dois canais do mesmo nicho rodam no mesmo dia sem colidir (M1)."""
    eng = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    factory = sessionmaker(bind=eng, expire_on_commit=False)
    ids = []
    with factory() as s:
        for name in ("Canal A", "Canal B"):
            ch = Channel(
                tenant_id="tenant-default", niche_id="animais", name=name,
                timezone="America/Sao_Paulo", schedule={"tiktok": ["19:00"]},
            )
            s.add(ch)
            s.flush()
            ids.append(ch.id)
        s.commit()
    locker = IdempotencyManager(client=fakeredis.FakeRedis())
    discovery, scripting, studio, supervision, publishing = build_default_services(mock=True)
    storage = StorageManager(tmp_path)
    scripting.downloader.storage = storage
    studio.storage = storage
    base_kw = {
        "session_factory": factory, "locker": locker,
        "discovery_service": discovery, "scripting_service": scripting,
        "studio_service": studio, "supervision_service": supervision,
        "publishing_service": publishing,
    }
    r1 = trigger_daily_pipeline.apply(
        args=["2026-01-04"], kwargs={**base_kw, "channel_id": ids[0]}
    ).get()
    r2 = trigger_daily_pipeline.apply(
        args=["2026-01-04"], kwargs={**base_kw, "channel_id": ids[1]}
    ).get()
    assert r1["status"] == "completed"
    assert r2["status"] == "completed"
    assert r1["run_id"] != r2["run_id"]
    with factory() as s:
        assert len(s.scalars(select(PipelineRun)).all()) == 2


# ---------------------------------------------------------------- schedule


def test_resolve_schedule_reads_channel_grid():
    """A grade do canal (não a do Zunto) define os slots (M1)."""
    channel = SimpleNamespace(
        timezone="America/Sao_Paulo",
        schedule={"youtube": ["11:00"], "tiktok": ["19:00"]},
    )
    now = datetime(2026, 12, 12, 10, 0, tzinfo=timezone.utc)  # 07:00 em SP
    schedule = _resolve_publish_schedule("video-1", now=now, channel=channel)
    assert schedule["youtube"].hour == 11
    assert schedule["tiktok"].hour == 19
    assert schedule["youtube"].date().isoformat() == "2026-12-12"
    assert "facebook" not in schedule


def test_resolve_schedule_without_channel_keeps_zunto_profile():
    schedule = _resolve_publish_schedule(
        "video-1", now=datetime(2026, 12, 12, 10, 0, tzinfo=timezone.utc)
    )
    assert schedule, "sem canal, a grade do perfil Zunto continua valendo"


# ---------------------------------------------------------------- dispatcher


def _dispatch_setup(db_session):
    ch19 = _make_channel(db_session, name="19h", schedule={"tiktok": ["19:00"]})
    ch12 = _make_channel(db_session, name="12h", schedule={"tiktok": ["12:00"]})
    inactive = _make_channel(
        db_session, name="inativo", schedule={"tiktok": ["19:00"]}, active=False
    )
    no_schedule = _make_channel(db_session, name="sem-grade", schedule={})
    return ch19, ch12, inactive, no_schedule


def test_dispatcher_enqueues_only_due_channels(db_session):
    from sqlalchemy.orm import sessionmaker as _sm

    ch19, ch12, inactive, no_schedule = _dispatch_setup(db_session)
    factory = _sm(bind=db_session.get_bind(), expire_on_commit=False)

    def run_dispatch(now):
        with patch("viralpanel.tasks.trigger_daily_pipeline.delay") as mock_delay:
            result = dispatch_due_channels.apply(
                kwargs={"now": now, "session_factory": factory}
            ).get()
        return result, [c.kwargs.get("channel_id") for c in mock_delay.call_args_list]

    # 19:05 em SP: só o canal das 19h.
    now19 = datetime(2026, 12, 12, 22, 5, tzinfo=timezone.utc)
    result, dispatched = run_dispatch(now19)
    assert dispatched == [ch19.id]
    assert result["dispatched"] == [ch19.id]

    # 12:05 em SP: só o canal das 12h.
    now12 = datetime(2026, 12, 12, 15, 5, tzinfo=timezone.utc)
    result, dispatched = run_dispatch(now12)
    assert dispatched == [ch12.id]

    # 10:00 em SP: nenhum slot devido.
    now10 = datetime(2026, 12, 12, 13, 0, tzinfo=timezone.utc)
    result, dispatched = run_dispatch(now10)
    assert dispatched == []
