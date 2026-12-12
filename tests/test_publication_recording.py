"""Registro de publicações fora do pipeline: dispatch TikTok + backfill manual.

Cobre ``viralpanel.publishing.record`` (upsert/idempotência/cadeia manual),
a gravação do ``scripts/publish_tiktok_slot.py`` após publicar, e o
``scripts/backfill_manual_publications.py`` (vaca publicada, tubarão/lua
agendados, validações).
"""

from __future__ import annotations

import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from viralpanel.database import Base
from viralpanel.models import Asset, Publication, Script, SourceVideo
from viralpanel.publishing.record import (
    ensure_manual_asset_chain,
    find_asset_by_video_path,
    record_publication,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"


def _load_script_module(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS_DIR / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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


@pytest.fixture(name="asset")
def fixture_asset(db_session: Session):
    source = SourceVideo(url="https://example.com/source", author="zunto", status="approved")
    db_session.add(source)
    db_session.flush()
    script = Script(source_video_id=source.id, hook="Hook?", script_text="Texto.")
    db_session.add(script)
    db_session.flush()
    asset = Asset(script_id=script.id, asset_type="final_video", file_path="/tmp/video.mp4")
    db_session.add(asset)
    db_session.commit()
    return asset


NOW = datetime(2026, 12, 10, 15, 0, tzinfo=timezone.utc)


def test_record_publication_inserts_published(db_session: Session, asset: Asset):
    pub = record_publication(
        db_session, asset, "tiktok", status="published",
        url="https://tiktok.example/video", published_at=NOW,
    )
    db_session.commit()
    assert pub is not None
    assert pub.status == "published"
    assert pub.url == "https://tiktok.example/video"
    # SQLite devolve datetime sem tzinfo; normaliza antes de comparar.
    assert pub.published_at.replace(tzinfo=timezone.utc) == NOW
    assert db_session.query(Publication).count() == 1


def test_record_publication_is_idempotent(db_session: Session, asset: Asset):
    first = record_publication(
        db_session, asset, "youtube", status="published",
        url="https://youtube.example/shorts/x", published_at=NOW,
    )
    second = record_publication(
        db_session, asset, "youtube", status="published",
        url="https://youtube.example/shorts/x", published_at=NOW,
    )
    db_session.commit()
    assert first.id == second.id
    assert db_session.query(Publication).count() == 1


def test_record_publication_upgrades_scheduled_to_published(
    db_session: Session, asset: Asset
):
    scheduled = record_publication(
        db_session, asset, "tiktok", status="scheduled",
        scheduled_for=datetime(2026, 12, 11, 22, 0, tzinfo=timezone.utc),
    )
    published = record_publication(
        db_session, asset, "tiktok", status="published",
        url="https://tiktok.example/video", published_at=NOW,
    )
    db_session.commit()
    assert published.id == scheduled.id
    assert published.status == "published"
    assert published.url == "https://tiktok.example/video"
    # SQLite devolve datetime sem tzinfo; normaliza antes de comparar.
    assert published.published_at.replace(tzinfo=timezone.utc) == NOW
    assert published.scheduled_for is not None  # histórico do agendamento mantido
    assert db_session.query(Publication).count() == 1


def test_record_publication_scheduled_without_url(db_session: Session, asset: Asset):
    pub = record_publication(
        db_session, asset, "tiktok", status="scheduled",
        scheduled_for=datetime(2026, 12, 12, 22, 0, tzinfo=timezone.utc),
    )
    db_session.commit()
    assert pub.status == "scheduled"
    assert pub.url is None
    assert pub.published_at is None


def test_find_asset_by_video_path_exact_and_basename(db_session: Session, asset: Asset):
    assert find_asset_by_video_path(db_session, "/tmp/video.mp4").id == asset.id
    # caminho absoluto diferente, mesmo nome base (outra máquina)
    assert find_asset_by_video_path(db_session, "/home/outro/video.mp4").id == asset.id
    assert find_asset_by_video_path(db_session, "/tmp/outro.mp4") is None


def test_ensure_manual_asset_chain_creates_and_reuses(db_session: Session, tmp_path: Path):
    video = tmp_path / "vaca.mp4"
    video.write_bytes(b"fake")
    first = ensure_manual_asset_chain(
        db_session,
        video_file=video,
        title="Vaca — 5 segredos",
        hook="Você sabia que as vacas têm uma melhor amiga?",
        script_text="Você sabia que as vacas têm uma melhor amiga?",
        source_url="https://tiktok.example/vaca",
    )
    second = ensure_manual_asset_chain(
        db_session,
        video_file=video,
        title="Vaca — 5 segredos",
        hook="Você sabia que as vacas têm uma melhor amiga?",
        script_text="Você sabia que as vacas têm uma melhor amiga?",
        source_url="https://tiktok.example/vaca",
    )
    db_session.commit()
    assert first.id == second.id
    assert db_session.query(Asset).count() == 1
    assert db_session.query(Script).count() == 1
    assert db_session.query(SourceVideo).count() == 1
    script = db_session.query(Script).one()
    assert script.metadata_json["origin"] == "manual_backfill"


def _patch_session_local(monkeypatch, db_session: Session):
    """Faz SessionLocal() dos scripts devolver a sessão de teste (sqlite)."""
    factory = sessionmaker(bind=db_session.get_bind())

    class _FakeSessionLocal:
        def __call__(self):
            return factory()

    monkeypatch.setattr("viralpanel.database.SessionLocal", _FakeSessionLocal())


def test_dispatch_records_publication_on_success(
    monkeypatch, db_session: Session, asset: Asset, tmp_path: Path
):
    dispatch = _load_script_module("publish_tiktok_slot")
    _patch_session_local(monkeypatch, db_session)
    video = tmp_path / "video.mp4"
    video.write_bytes(b"fake")

    out = dispatch._record_dispatch_publication(video, "https://tiktok.example/video")
    assert out["db_recorded"] is True
    assert db_session.query(Publication).count() == 1
    pub = db_session.query(Publication).one()
    assert pub.platform == "tiktok"
    assert pub.status == "published"
    assert pub.url == "https://tiktok.example/video"

    # segunda chamada (republicação/retentativa) não duplica
    out2 = dispatch._record_dispatch_publication(video, "https://tiktok.example/video")
    assert out2["db_recorded"] is True
    assert db_session.query(Publication).count() == 1


def test_dispatch_warns_when_asset_not_found(
    monkeypatch, db_session: Session, tmp_path: Path
):
    dispatch = _load_script_module("publish_tiktok_slot")
    _patch_session_local(monkeypatch, db_session)
    video = tmp_path / "desconhecido.mp4"
    video.write_bytes(b"fake")

    out = dispatch._record_dispatch_publication(video, "https://tiktok.example/video")
    assert out["db_recorded"] is False
    assert "asset não encontrado" in out["db_warning"]
    assert db_session.query(Publication).count() == 0


def _run_backfill(monkeypatch, argv: list[str]) -> tuple[int, dict]:
    backfill = _load_script_module("backfill_manual_publications")
    monkeypatch.setattr("sys.argv", ["backfill_manual_publications.py", *argv])
    captured: list[str] = []
    monkeypatch.setattr("builtins.print", lambda *a, **k: captured.append(" ".join(str(x) for x in a)))
    code = backfill.main()
    return code, json.loads(captured[-1])


def test_backfill_cow_dry_run(tmp_path: Path, capsys):
    video = tmp_path / "zunto-vaca-v2-final.mp4"
    video.write_bytes(b"fake")
    # chamada direta sem monkeypatch de DB (dry-run não toca no banco)
    import sys

    backfill = _load_script_module("backfill_manual_publications")
    sys.argv = [
        "backfill_manual_publications.py",
        "--video-file", str(video),
        "--title", "Vaca — 5 segredos",
        "--hook", "Você sabia que as vacas têm uma melhor amiga?",
        "--script-text", "Você sabia que as vacas têm uma melhor amiga?",
        "--source-url", "https://www.tiktok.com/@zunto.ofc/video/7717802990119177492",
        "--published-at", "2026-12-10T12:00:00-03:00",
        "--publication", "instagram:https://www.instagram.com/reel/DgyLWVRMUlI/",
        "--publication", "facebook:https://facebook.com/reel/1719847776335314/",
        "--publication", "tiktok:https://www.tiktok.com/@zunto.ofc/video/7717802990119177492",
        "--publication", "youtube:https://youtube.com/shorts/wcdrqiXA5AQ",
        "--dry-run",
    ]
    assert backfill.main() == 0
    out = json.loads(capsys.readouterr().out)
    assert out["success"] is True
    assert out["status"] == "published"
    assert len(out["publications"]) == 4


def test_backfill_cow_creates_four_publications(
    monkeypatch, db_session: Session, tmp_path: Path
):
    _patch_session_local(monkeypatch, db_session)
    video = tmp_path / "zunto-vaca-v2-final.mp4"
    video.write_bytes(b"fake")
    argv = [
        "--video-file", str(video),
        "--title", "Vaca — 5 segredos",
        "--hook", "Você sabia que as vacas têm uma melhor amiga?",
        "--script-text", "Você sabia que as vacas têm uma melhor amiga?",
        "--source-url", "https://www.tiktok.com/@zunto.ofc/video/7717802990119177492",
        "--published-at", "2026-12-10T12:00:00-03:00",
        "--publication", "instagram:https://www.instagram.com/reel/DgyLWVRMUlI/",
        "--publication", "facebook:https://facebook.com/reel/1719847776335314/",
        "--publication", "tiktok:https://www.tiktok.com/@zunto.ofc/video/7717802990119177492",
        "--publication", "youtube:https://youtube.com/shorts/wcdrqiXA5AQ",
    ]
    code, out = _run_backfill(monkeypatch, argv)
    assert code == 0
    assert out["success"] is True
    assert len(out["publications"]) == 4
    assert db_session.query(Publication).count() == 4
    assert db_session.query(Asset).count() == 1
    assert {p.platform for p in db_session.query(Publication)} == {
        "instagram", "facebook", "tiktok", "youtube",
    }
    assert all(p.status == "published" for p in db_session.query(Publication))

    # rodar de novo não duplica nada
    code, out = _run_backfill(monkeypatch, argv)
    assert code == 0
    assert db_session.query(Publication).count() == 4
    assert db_session.query(Asset).count() == 1


def test_backfill_scheduled_allows_empty_url(
    monkeypatch, db_session: Session, tmp_path: Path
):
    _patch_session_local(monkeypatch, db_session)
    video = tmp_path / "zunto-tubarao-um-fato.mp4"
    video.write_bytes(b"fake")
    argv = [
        "--video-file", str(video),
        "--title", "Tubarões antes das árvores",
        "--hook", "Você sabia que os tubarões já nadavam na Terra antes das árvores existirem?",
        "--script-text", "Você sabia que os tubarões já nadavam na Terra antes das árvores existirem?",
        "--source-url", "https://www.youtube.com/shorts/TyjJx5ZTUP0",
        "--scheduled-for", "2026-12-11T19:00:00-03:00",
        "--publication", "youtube:https://www.youtube.com/shorts/TyjJx5ZTUP0",
        "--publication", "facebook:",
        "--publication", "tiktok:",
    ]
    code, out = _run_backfill(monkeypatch, argv)
    assert code == 0
    assert out["success"] is True
    pubs = db_session.query(Publication).all()
    assert len(pubs) == 3
    assert all(p.status == "scheduled" for p in pubs)
    assert all(p.published_at is None for p in pubs)
    tiktok = next(p for p in pubs if p.platform == "tiktok")
    assert tiktok.url is None
    assert tiktok.scheduled_for is not None


def test_backfill_rejects_published_without_url(
    monkeypatch, db_session: Session, tmp_path: Path
):
    _patch_session_local(monkeypatch, db_session)
    video = tmp_path / "v.mp4"
    video.write_bytes(b"fake")
    code, out = _run_backfill(monkeypatch, [
        "--video-file", str(video),
        "--title", "X",
        "--source-url", "https://example.com/x",
        "--published-at", "2026-12-10T12:00:00-03:00",
        "--publication", "tiktok:",
    ])
    assert code == 1
    assert out["success"] is False
    assert db_session.query(Publication).count() == 0


def test_backfill_rejects_both_instants(
    monkeypatch, db_session: Session, tmp_path: Path
):
    _patch_session_local(monkeypatch, db_session)
    video = tmp_path / "v.mp4"
    video.write_bytes(b"fake")
    code, out = _run_backfill(monkeypatch, [
        "--video-file", str(video),
        "--title", "X",
        "--source-url", "https://example.com/x",
        "--published-at", "2026-12-10T12:00:00-03:00",
        "--scheduled-for", "2026-12-11T19:00:00-03:00",
        "--publication", "tiktok:https://example.com/t",
    ])
    assert code == 1
    assert out["success"] is False


def test_record_publication_upgrades_scheduled_to_cancelled(
    db_session: Session, asset: Asset
):
    scheduled = record_publication(
        db_session, asset, "youtube", status="scheduled",
        url="https://www.youtube.com/shorts/TyjJx5ZTUP0",
        scheduled_for=datetime(2026, 12, 11, 22, 0, tzinfo=timezone.utc),
    )
    cancelled = record_publication(
        db_session, asset, "youtube", status="cancelled",
        url="https://www.youtube.com/shorts/TyjJx5ZTUP0",
        scheduled_for=datetime(2026, 12, 11, 22, 0, tzinfo=timezone.utc),
    )
    db_session.commit()
    assert cancelled.id == scheduled.id
    assert cancelled.status == "cancelled"
    assert cancelled.url == "https://www.youtube.com/shorts/TyjJx5ZTUP0"
    assert cancelled.scheduled_for is not None  # horário original mantido
    assert cancelled.published_at is None
    assert db_session.query(Publication).count() == 1


def test_record_publication_cancelled_direct_insert(
    db_session: Session, asset: Asset
):
    pub = record_publication(
        db_session, asset, "tiktok", status="cancelled",
        scheduled_for=datetime(2026, 12, 11, 22, 0, tzinfo=timezone.utc),
    )
    db_session.commit()
    assert pub.status == "cancelled"
    assert pub.url is None
    assert pub.published_at is None
    assert db_session.query(Publication).count() == 1


def test_ensure_manual_asset_chain_stores_voice_and_avatar(
    db_session: Session, tmp_path: Path
):
    video = tmp_path / "lua.mp4"
    video.write_bytes(b"fake")
    asset = ensure_manual_asset_chain(
        db_session,
        video_file=video,
        title="Lua — está fugindo da Terra",
        hook="Você sabia que a Lua está fugindo da Terra?",
        script_text="Você sabia que a Lua está fugindo da Terra?",
        source_url="https://www.youtube.com/shorts/5srcirdZhvo",
        voice="original ViralPanel (pt-BR-AntonioNeural)",
        avatar="avatar oficial Zunto (círculo)",
    )
    db_session.commit()
    script = db_session.query(Script).one()
    assert script.id == asset.script_id
    assert script.metadata_json["voice"] == "original ViralPanel (pt-BR-AntonioNeural)"
    assert script.metadata_json["avatar"] == "avatar oficial Zunto (círculo)"
    assert script.metadata_json["title"] == "Lua — está fugindo da Terra"


def test_backfill_cancelled_for_shark(
    monkeypatch, db_session: Session, tmp_path: Path
):
    _patch_session_local(monkeypatch, db_session)
    video = tmp_path / "zunto-tubarao-um-fato.mp4"
    video.write_bytes(b"fake")
    argv = [
        "--video-file", str(video),
        "--title", "Tubarões antes das árvores",
        "--hook", "Você sabia que os tubarões já nadavam na Terra antes das árvores existirem?",
        "--script-text", "Você sabia que os tubarões já nadavam na Terra antes das árvores existirem?",
        "--source-url", "https://www.youtube.com/shorts/TyjJx5ZTUP0",
        "--cancelled-for", "2026-12-11T19:00:00-03:00",
        "--voice", "original ViralPanel (pt-BR-AntonioNeural)",
        "--avatar", "avatar oficial Zunto (círculo)",
        "--publication", "youtube:https://www.youtube.com/shorts/TyjJx5ZTUP0",
        "--publication", "facebook:",
        "--publication", "tiktok:",
    ]
    code, out = _run_backfill(monkeypatch, argv)
    assert code == 0
    assert out["success"] is True
    assert out["status"] == "cancelled"
    pubs = db_session.query(Publication).all()
    assert len(pubs) == 3
    assert all(p.status == "cancelled" for p in pubs)
    assert all(p.published_at is None for p in pubs)
    assert all(p.scheduled_for is not None for p in pubs)
    youtube = next(p for p in pubs if p.platform == "youtube")
    assert youtube.url == "https://www.youtube.com/shorts/TyjJx5ZTUP0"
    script = db_session.query(Script).one()
    assert script.metadata_json["voice"] == "original ViralPanel (pt-BR-AntonioNeural)"


def test_backfill_rejects_three_instants(
    monkeypatch, db_session: Session, tmp_path: Path
):
    _patch_session_local(monkeypatch, db_session)
    video = tmp_path / "v.mp4"
    video.write_bytes(b"fake")
    code, out = _run_backfill(monkeypatch, [
        "--video-file", str(video),
        "--title", "X",
        "--source-url", "https://example.com/x",
        "--published-at", "2026-12-10T12:00:00-03:00",
        "--cancelled-for", "2026-12-11T19:00:00-03:00",
        "--publication", "tiktok:https://example.com/t",
    ])
    assert code == 1
    assert out["success"] is False


def test_list_publications_enriches_title_hook_voice_avatar(
    db_session: Session, tmp_path: Path
):
    from fastapi.testclient import TestClient

    from tests.auth_helpers import login_client, seed_tenant_and_user
    from viralpanel.api.app import create_app
    from viralpanel.database import get_db_session
    from viralpanel.models import DEFAULT_TENANT_ID

    seed_tenant_and_user(db_session)
    video = tmp_path / "vaca.mp4"
    video.write_bytes(b"fake")
    asset = ensure_manual_asset_chain(
        db_session,
        video_file=video,
        title="Vaca — 5 segredos",
        hook="Você sabia que as vacas têm uma melhor amiga?",
        script_text="Você sabia que as vacas têm uma melhor amiga?",
        source_url="https://www.tiktok.com/@zunto.ofc/video/7717802990119177492",
        voice="Voice A (avocado_v2:vdc_5723_pt_br, placeholder)",
        avatar="avatar oficial Zunto (círculo)",
    )
    publication = record_publication(
        db_session, asset, "instagram", status="published",
        url="https://www.instagram.com/reel/DgyLWVRMUlI/", published_at=NOW,
    )
    # A listagem é filtrada por tenant (M3): a publicação pertence ao tenant
    # padrão do usuário autenticado.
    if publication is not None:
        publication.tenant_id = DEFAULT_TENANT_ID
    db_session.commit()

    app = create_app()

    def _override_get_db():
        yield db_session

    app.dependency_overrides[get_db_session] = _override_get_db
    with TestClient(app) as client:
        login_client(client)
        res = client.get("/api/publications")
    assert res.status_code == 200
    data = res.json()
    assert len(data) == 1
    row = data[0]
    assert row["platform"] == "instagram"
    assert row["status"] == "published"
    assert row["title"] == "Vaca — 5 segredos"
    assert row["hook"] == "Você sabia que as vacas têm uma melhor amiga?"
    assert row["voice"] == "Voice A (avocado_v2:vdc_5723_pt_br, placeholder)"
    assert row["avatar"] == "avatar oficial Zunto (círculo)"
