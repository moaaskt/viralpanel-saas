"""B1: isolamento por nicho na fila de vídeos (Fase 1).

Critério de aceite do plano: teste com dois nichos e candidatos de ambos
no banco; a run de cada nicho só recebe candidatos do próprio nicho.
"""
from datetime import datetime, timezone

import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from viralpanel.database import Base
from viralpanel.discovery.service import DiscoveryService
from viralpanel.discovery.tiktok import MockDiscoveryScraper
from viralpanel.models import SourceVideo


def _make_session():
    eng = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    return sessionmaker(bind=eng, expire_on_commit=False)


def _seed(db, niche, url, score):
    row = SourceVideo(url=url, author="autor", score=score, status="pending", niche=niche)
    db.add(row)
    db.commit()
    return row


def test_select_best_candidate_isola_nichos():
    factory = _make_session()
    with factory() as db:
        # Candidatos dos dois nichos; o de finanças tem score maior.
        animais_top = _seed(db, "animais", "https://www.tiktok.com/@a/video/1", 90.0)
        _seed(db, "animais", "https://www.tiktok.com/@a/video/2", 50.0)
        financas_top = _seed(db, "financas", "https://www.tiktok.com/@f/video/1", 99.0)
        _seed(db, "financas", "https://www.tiktok.com/@f/video/2", 10.0)

        animais = DiscoveryService(scraper=MockDiscoveryScraper(), niche="animais")
        financas = DiscoveryService(scraper=MockDiscoveryScraper(), niche="financas")

        picked_animais = animais.select_best_candidate(db=db, run_id="run-a")
        assert picked_animais is not None
        assert picked_animais.id == animais_top.id
        assert picked_animais.niche == "animais"

        picked_financas = financas.select_best_candidate(db=db, run_id="run-f")
        assert picked_financas is not None
        assert picked_financas.id == financas_top.id
        assert picked_financas.niche == "financas"

        # Nicho sem candidato: nada a selecionar (não vaza o outro nicho).
        tecnologia = DiscoveryService(scraper=MockDiscoveryScraper(), niche="tecnologia")
        assert tecnologia.select_best_candidate(db=db, run_id="run-t") is None


def test_select_best_candidate_legado_null_so_para_nicho_padrao():
    factory = _make_session()
    with factory() as db:
        legacy = _seed(db, None, "https://www.tiktok.com/@legacy/video/1", 80.0)

        # Serviço sem nicho = Zunto/curiosidades: pode pegar o legado.
        default = DiscoveryService(scraper=MockDiscoveryScraper())
        picked = default.select_best_candidate(db=db, run_id="run-default")
        assert picked is not None and picked.id == legacy.id

        # Serviço de outro nicho: o legado NÃO vaza para ele.
        legacy.status = "pending"
        legacy.reservation_token = None
        legacy.lease_expires_at = None
        legacy.claimed_run_id = None
        db.commit()
        animais = DiscoveryService(scraper=MockDiscoveryScraper(), niche="animais")
        assert animais.select_best_candidate(db=db, run_id="run-a") is None


def test_collect_and_rank_grava_nicho():
    factory = _make_session()
    now = datetime(2026, 11, 5, 12, 0, tzinfo=timezone.utc)
    service = DiscoveryService(scraper=MockDiscoveryScraper(base_now=now), niche="animais")
    with factory() as db:
        candidates, _best = service.run_discovery_cycle(db=db, limit=5, now=now)
        assert len(candidates) == 5
        assert all(c.niche == "animais" for c in candidates)
        stored = db.scalars(select(SourceVideo)).all()
        assert all(row.niche == "animais" for row in stored)


def test_migration_004_adiciona_coluna_niche(tmp_path):
    """Alembic 004 cria a coluna indexada nos três modelos (SQLite)."""
    from pathlib import Path

    repo_root = Path(__file__).resolve().parents[1]
    eng = create_engine(f"sqlite:///{tmp_path}/mig004.db")
    cfg = Config(str(repo_root / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{tmp_path}/mig004.db")
    cfg.config_file_name = str(repo_root / "alembic.ini")
    # Aponta o env.py para o repo clonado.
    import sys

    sys.path.insert(0, str(repo_root / "src"))
    from alembic import command

    command.upgrade(cfg, "004")
    insp = inspect(eng)
    for table in ("source_videos", "runs", "publications"):
        cols = {c["name"] for c in insp.get_columns(table)}
        assert "niche" in cols, f"coluna niche ausente em {table}"
        idx_cols = [c for idx in insp.get_indexes(table) for c in idx["column_names"]]
        assert "niche" in idx_cols, f"índice de niche ausente em {table}"
    ctx = MigrationContext.configure(eng.connect())
    assert ctx.get_current_revision() == "004"
    script = ScriptDirectory.from_config(cfg)
    # Pós-merge das fases 2-3 e migration 009, a cabeça é 009; 004
    # continua sendo a migration que cria a coluna niche (ver upgrade).
    assert script.get_current_head() == "009"
