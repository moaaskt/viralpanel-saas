"""Fase 4 — E4: aprovação por canal, sem gargalo.

Cada canal escolhe o modo de aprovação: manual (padrão — a "regra de
ouro" continua valendo, pedido no Telegram do dono do canal) ou auto
(aprova sozinho quando as regras objetivas passam: vídeo animado e
validado pelo b-roll + score >= mínimo do canal). Regra reprovada cai
no fluxo manual — nunca publica por engano.
"""

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool


@pytest.fixture
def alembic_config_sqlite(tmp_path):
    """Engine SQLite isolado + Alembic Config p/ um banco temporário."""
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

from viralpanel.database import Base
from viralpanel.models import (
    Asset,
    Channel,
    PipelineRun,
    Script,
    SourceVideo,
    Tenant,
)
from viralpanel.telegram.client import MockTelegramClient
from viralpanel.telegram.service import SupervisionService


def _setup(tmp_path):
    eng = create_engine(
        "sqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(eng)
    factory = sessionmaker(bind=eng, expire_on_commit=False)
    video_file = tmp_path / "final.mp4"
    video_file.write_bytes(b"MOCKMP4DATA")
    with factory() as db:
        db.add(Tenant(id="tenant-default", name="Default"))
        src = SourceVideo(
            url="https://www.tiktok.com/@x/video/1", author="x",
            score=90.0, status="produced", niche="animais",
        )
        db.add(src)
        db.flush()
        script = Script(
            source_video_id=src.id, hook="Hook.", script_text="Texto.",
            version=1,
        )
        db.add(script)
        db.flush()
        asset = Asset(
            script_id=script.id, asset_type="final_video",
            file_path=str(video_file), duration_seconds=30.0,
        )
        db.add(asset)
        db.flush()
        run = PipelineRun(
            stage="supervision", status="running",
            run_metadata={"final_asset_id": asset.id},
        )
        db.add(run)
        db.commit()
        return factory, run.id, asset.id


def _channel(db, mode="manual", min_score=None, chat_id=None):
    ch = Channel(
        tenant_id="tenant-default", niche_id="animais", name="Canal",
        approval_mode=mode, auto_min_score=min_score,
        telegram_chat_id=chat_id,
    )
    db.add(ch)
    db.commit()
    db.refresh(ch)
    return ch


def _service():
    return SupervisionService(
        client=MockTelegramClient(default_chat_id="999"),
        supervised_mode=True,
        authorized_chat_id="999",
    )


def test_auto_mode_approves_when_rules_pass(tmp_path):
    factory, run_id, asset_id = _setup(tmp_path)
    with factory() as db:
        ch = _channel(db, mode="auto", min_score=80.0)
        run = db.get(PipelineRun, run_id)
        asset = db.get(Asset, asset_id)
        status = _service().handle_post_production(
            db, run, asset, hook="Hook.", score=90.0,
            channel=ch, broll_ok=True,
        )
    assert status == "approved"
    with factory() as db:
        run = db.get(PipelineRun, run_id)
        assert run.run_metadata["approval_status"] == "approved"
        assert run.run_metadata["approval_mode"] == "auto"


def test_auto_mode_falls_back_to_manual_when_score_below_min(tmp_path):
    factory, run_id, asset_id = _setup(tmp_path)
    client = MockTelegramClient(default_chat_id="999")
    service = SupervisionService(
        client=client, supervised_mode=True, authorized_chat_id="999",
    )
    with factory() as db:
        ch = _channel(db, mode="auto", min_score=95.0)
        run = db.get(PipelineRun, run_id)
        asset = db.get(Asset, asset_id)
        status = service.handle_post_production(
            db, run, asset, hook="Hook.", score=90.0,
            channel=ch, broll_ok=True,
        )
    assert status == "awaiting_approval"
    assert len(client.videos) == 1  # pedido manual foi enviado
    with factory() as db:
        run = db.get(PipelineRun, run_id)
        assert "score" in run.run_metadata["auto_approval_denied"]


def test_auto_mode_falls_back_to_manual_without_validated_broll(tmp_path):
    factory, run_id, asset_id = _setup(tmp_path)
    client = MockTelegramClient(default_chat_id="999")
    service = SupervisionService(
        client=client, supervised_mode=True, authorized_chat_id="999",
    )
    with factory() as db:
        ch = _channel(db, mode="auto")
        run = db.get(PipelineRun, run_id)
        asset = db.get(Asset, asset_id)
        status = service.handle_post_production(
            db, run, asset, hook="Hook.", score=99.0,
            channel=ch, broll_ok=False,  # fallback full_avatar
        )
    assert status == "awaiting_approval"
    assert len(client.videos) == 1


def test_manual_channel_uses_its_own_telegram_chat(tmp_path):
    factory, run_id, asset_id = _setup(tmp_path)
    client = MockTelegramClient(default_chat_id="999")
    service = SupervisionService(
        client=client, supervised_mode=True, authorized_chat_id="999",
    )
    with factory() as db:
        ch = _channel(db, mode="manual", chat_id="555111222")
        run = db.get(PipelineRun, run_id)
        asset = db.get(Asset, asset_id)
        service.handle_post_production(
            db, run, asset, hook="Hook.", score=90.0, channel=ch,
        )
    assert client.videos[0]["chat_id"] == "555111222"


def test_manual_channel_without_chat_uses_global(tmp_path):
    factory, run_id, asset_id = _setup(tmp_path)
    client = MockTelegramClient(default_chat_id="999")
    service = SupervisionService(
        client=client, supervised_mode=True, authorized_chat_id="999",
    )
    with factory() as db:
        ch = _channel(db, mode="manual")
        run = db.get(PipelineRun, run_id)
        asset = db.get(Asset, asset_id)
        service.handle_post_production(
            db, run, asset, hook="Hook.", score=90.0, channel=ch,
        )
    assert client.videos[0]["chat_id"] == "999"


def test_channel_defaults_to_manual(tmp_path):
    factory, _, _ = _setup(tmp_path)
    with factory() as db:
        ch = Channel(tenant_id="tenant-default", niche_id="animais", name="C")
        db.add(ch)
        db.commit()
        db.refresh(ch)
        assert ch.approval_mode == "manual"
        assert ch.auto_min_score is None
        assert ch.telegram_chat_id is None


def test_migration_010_adds_columns(alembic_config_sqlite):
    """Upgrade até a cabeça aplica a 010 (colunas de aprovação)."""
    from alembic import command
    from sqlalchemy import inspect

    cfg, engine = alembic_config_sqlite
    with engine.connect() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "head")
    cols = {c["name"] for c in inspect(engine).get_columns("channels")}
    assert {"approval_mode", "auto_min_score", "telegram_chat_id"} <= cols
