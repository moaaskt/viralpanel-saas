"""M3 (schema): tabelas tenants/users e tenant_id nas tabelas existentes."""

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

from viralpanel import models  # noqa: F401
from viralpanel.models import DEFAULT_TENANT_ID


@pytest.fixture
def alembic_config_sqlite(tmp_path):
    db_file = tmp_path / "test_m3.db"
    db_url = f"sqlite:///{db_file}"
    engine = create_engine(db_url)
    ini_path = Path(__file__).parent.parent / "alembic.ini"
    cfg = Config(str(ini_path))
    cfg.set_main_option("sqlalchemy.url", db_url.replace("%", "%%"))
    try:
        yield cfg, engine
    finally:
        engine.dispose()


def test_migration_005_creates_tenants_users_and_backfills(alembic_config_sqlite):
    """004 cria tenants/users, semeia o tenant padrão e preenche tenant_id."""
    cfg, engine = alembic_config_sqlite

    # Linha legada criada antes da 004 (schema 003).
    with engine.connect() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "003")
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO runs (id, started_at, stage, status) "
                "VALUES ('run-legada', '2026-12-11 10:00:00', 'init', 'completed')"
            )
        )

    with engine.connect() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "005")

    inspector = inspect(engine)
    assert {"tenants", "users"}.issubset(set(inspector.get_table_names()))
    with engine.connect() as conn:
        tenant = conn.execute(
            text("SELECT id, name FROM tenants WHERE id = :id"),
            {"id": DEFAULT_TENANT_ID},
        ).one()
        assert tenant.name == "Zunto"
        run_tenant = conn.execute(
            text("SELECT tenant_id FROM runs WHERE id = 'run-legada'")
        ).scalar_one()
        assert run_tenant == DEFAULT_TENANT_ID
        for table in ("source_videos", "scripts", "assets", "publications", "runs"):
            cols = {c["name"] for c in inspector.get_columns(table)}
            assert "tenant_id" in cols, table


def test_migration_005_downgrade_removes_tables(alembic_config_sqlite):
    """Downgrade da 004 remove tenants/users e as colunas tenant_id."""
    cfg, engine = alembic_config_sqlite
    with engine.connect() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "005")
        command.downgrade(cfg, "003")
    inspector = inspect(engine)
    assert "tenants" not in inspector.get_table_names()
    assert "users" not in inspector.get_table_names()
    for table in ("source_videos", "scripts", "assets", "publications", "runs"):
        cols = {c["name"] for c in inspector.get_columns(table)}
        assert "tenant_id" not in cols, table
