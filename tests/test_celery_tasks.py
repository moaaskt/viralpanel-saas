import pytest

fakeredis = pytest.importorskip("fakeredis")

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from viralpanel.celery_app import celery_app
from viralpanel.database import Base
from viralpanel.idempotency import IdempotencyManager
from viralpanel.models import Asset, PipelineRun, SourceVideo
from viralpanel.scripting.service import InsufficientSpeechError
from viralpanel.storage import StorageManager
from viralpanel.tasks import _run_pipeline, build_default_services, trigger_daily_pipeline


def test_beat_schedule_and_timezone():
    # B5: o Beat dispara só o despachante por nicho (01:00); a entrada única
    # sem nicho foi removida.
    entry = celery_app.conf.beat_schedule["daily-pipelines-dispatch"]
    assert "daily-pipeline-trigger" not in celery_app.conf.beat_schedule
    assert celery_app.conf.timezone == "America/Sao_Paulo"
    assert entry["task"] == "viralpanel.tasks.dispatch_daily_pipelines"
    assert entry["schedule"].hour == {1} and entry["schedule"].minute == {0}
    assert celery_app.conf.task_acks_late is True


def test_task_records_run_and_is_idempotent(tmp_path):
    eng = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    factory = sessionmaker(bind=eng, expire_on_commit=False)
    locker = IdempotencyManager(client=fakeredis.FakeRedis())

    discovery, scripting, studio, supervision, publishing = build_default_services(mock=True)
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
    r2 = trigger_daily_pipeline.apply(args=["2026-01-01"], kwargs=kw).get()

    assert r1["status"] == "completed"
    assert r1["selected_video_id"] and r1["script_id"] and r1["final_asset_id"]
    assert r1["approval_status"] in ("awaiting_approval", "approved")
    assert r2["status"] == "skipped"
    with factory() as s:
        assert len(s.scalars(select(PipelineRun)).all()) == 1


def test_task_falls_back_to_next_candidate_on_insufficient_speech(tmp_path):
    eng = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    factory = sessionmaker(bind=eng, expire_on_commit=False)
    locker = IdempotencyManager(client=fakeredis.FakeRedis())

    discovery, scripting, studio, supervision, publishing = build_default_services(mock=True)
    storage = StorageManager(tmp_path)
    scripting.downloader.storage = storage
    studio.storage = storage

    original_process = scripting.process
    calls = {"count": 0}

    def flaky_process(db, run_id, source):
        calls["count"] += 1
        if calls["count"] == 1:
            source.status = "skipped_no_speech"
            db.commit()
            raise InsufficientSpeechError(f"Vídeo {source.url} sem fala")
        return original_process(db, run_id, source)

    scripting.process = flaky_process

    kw = {
        "session_factory": factory,
        "locker": locker,
        "discovery_service": discovery,
        "scripting_service": scripting,
        "studio_service": studio,
        "supervision_service": supervision,
        "publishing_service": publishing,
    }

    res = trigger_daily_pipeline.apply(args=["2026-01-02"], kwargs=kw).get()
    assert res["status"] == "completed"
    assert calls["count"] == 2
    with factory() as s:
        skipped = s.scalars(select(SourceVideo).where(SourceVideo.status == "skipped_no_speech")).all()
        assert len(skipped) == 1


def test_run_pipeline_success(tmp_path):
    eng = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    factory = sessionmaker(bind=eng, expire_on_commit=False)

    discovery, scripting, studio, supervision, publishing = build_default_services(mock=True)
    storage = StorageManager(tmp_path)
    scripting.downloader.storage = storage
    studio.storage = storage

    with factory() as db:
        run = PipelineRun(status="running", stage="started", run_metadata={"run_date": "2026-01-03"})
        db.add(run)
        db.commit()

        summary = _run_pipeline(
            run=run,
            db=db,
            discovery_service=discovery,
            scripting_service=scripting,
            studio_service=studio,
            supervision_service=supervision,
            publishing_service=publishing,
        )

        assert summary["selected_video_id"] is not None
        assert summary["script_id"] is not None
        assert summary["final_asset_id"] is not None
        assert summary["final_video_path"] is not None
        assert summary["final_video_duration"] is not None

        # Verificar persistência dos assets no banco: 2 de scripting + 3 do studio
        assets = db.scalars(select(Asset).where(Asset.script_id == summary["script_id"])).all()
        assert len(assets) == 5
        types = {a.asset_type for a in assets}
        assert {"source_video", "source_audio", "audio", "avatar", "final_video"} == types

        # Verificar status do source video: transiciona por produced e chega em awaiting_approval/approved
        src_video = db.get(SourceVideo, summary["selected_video_id"])
        assert src_video is not None
        assert src_video.status in ("produced", "awaiting_approval", "approved")
        assert summary.get("approval_status") in ("awaiting_approval", "approved")


def test_trigger_daily_pipeline_stop_after_production_ends_at_studio(tmp_path):
    from viralpanel.models import Publication

    eng = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    factory = sessionmaker(bind=eng, expire_on_commit=False)
    locker = IdempotencyManager(client=fakeredis.FakeRedis())

    discovery, scripting, studio, supervision, publishing = build_default_services(
        mock=True,
        stop_after="production",
    )
    assert supervision is None
    assert publishing is None

    storage = StorageManager(tmp_path)
    scripting.downloader.storage = storage
    studio.storage = storage

    res = trigger_daily_pipeline.apply(
        args=["2026-01-04"],
        kwargs={
            "session_factory": factory,
            "locker": locker,
            "discovery_service": discovery,
            "scripting_service": scripting,
            "studio_service": studio,
            "supervision_service": supervision,
            "publishing_service": publishing,
            "stop_after": "production",
        },
    ).get()

    assert res["status"] == "completed"
    assert res["final_asset_id"] is not None
    assert res["approval_status"] is None
    assert res["published_count"] == 0

    with factory() as db:
        run = db.get(PipelineRun, res["run_id"])
        assert run is not None
        assert run.stage == "production"
        assert run.status == "completed"
        src_video = db.get(SourceVideo, res["selected_video_id"])
        assert src_video is not None
        assert src_video.status == "produced"
        assert len(db.scalars(select(Publication)).all()) == 0


def test_pipeline_skips_visual_rejected_candidate_and_advances(tmp_path) -> None:
    from viralpanel.discovery.base import ScrapedVideoMetadata
    from viralpanel.media.visual_gate import VisualQualityResult

    eng = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    factory = sessionmaker(bind=eng, expire_on_commit=False)
    locker = IdempotencyManager(client=fakeredis.FakeRedis())

    class _TwoCandidateScraper:
        def discover_trending(
            self,
            hashtags: list[str],
            limit: int = 20,
            seed_accounts: list[str] | None = None,
            search_queries: list[str] | None = None,
        ) -> list[ScrapedVideoMetadata]:
            return [
                ScrapedVideoMetadata(
                    platform="tiktok",
                    url="https://tiktok.com/@bad/video/1",
                    author="bad",
                    duration_seconds=30,
                    views=5000000,
                    likes=400000,
                    comments=10000,
                    shares=5000,
                    title="Clean science",
                ),
                ScrapedVideoMetadata(
                    platform="tiktok",
                    url="https://tiktok.com/@good/video/2",
                    author="good",
                    duration_seconds=30,
                    views=100000,
                    likes=5000,
                    comments=100,
                    shares=50,
                    title="Clean science",
                ),
            ]

    created_files: list = []

    class _TempDownloader:
        def fetch(self, run_id: str, url: str):
            tag = "bad" if "bad" in url else "good"
            v = tmp_path / f"{tag}_source.mp4"
            a = tmp_path / f"{tag}_audio.wav"
            v.write_bytes(b"video")
            a.write_bytes(b"audio")
            created_files.append((tag, v, a))
            return v, a

    class _RejectFirstVisualGate:
        def evaluate(self, video_path):
            if "bad" in video_path.name:
                return VisualQualityResult(
                    approved=False,
                    reason="hard_subs",
                    checked_at="2026-12-02T00:00:00+00:00",
                    metrics={"subtitle_ratio": 0.75},
                    error=None,
                )
            return VisualQualityResult(
                approved=True,
                reason=None,
                checked_at="2026-12-02T00:00:01+00:00",
                metrics={"subtitle_ratio": 0.0},
                error=None,
            )

    discovery, scripting, studio, _, _ = build_default_services(mock=True, stop_after="production")
    discovery.scraper = _TwoCandidateScraper()
    scripting.downloader = _TempDownloader()
    scripting.visual_gate = _RejectFirstVisualGate()
    storage = StorageManager(tmp_path)
    studio.storage = storage

    res = trigger_daily_pipeline.apply(
        args=["2026-01-05"],
        kwargs={
            "session_factory": factory,
            "locker": locker,
            "discovery_service": discovery,
            "scripting_service": scripting,
            "studio_service": studio,
            "stop_after": "production",
        },
    ).get()

    assert res["status"] == "completed"

    # 1st candidate temporary files were cleaned up
    bad_video, bad_audio = created_files[0][1], created_files[0][2]
    assert not bad_video.exists()
    assert not bad_audio.exists()

    with factory() as db:
        run = db.get(PipelineRun, res["run_id"])
        assert run is not None
        assert run.run_metadata["selected_video_url"] == "https://www.tiktok.com/@good/video/2"
        assert run.run_metadata["skipped_candidates"] == ["https://www.tiktok.com/@bad/video/1"]
        assert run.run_metadata["candidate_attempts"] == 2

        bad_src = db.scalar(select(SourceVideo).where(SourceVideo.url == "https://www.tiktok.com/@bad/video/1"))
        assert bad_src is not None
        assert bad_src.status == "skipped_hard_subs"
        assert bad_src.metrics["visual_quality_gate"]["reason"] == "hard_subs"
        assert bad_src.metrics["visual_quality_gate"]["metrics"]["subtitle_ratio"] == 0.75


def test_trigger_daily_pipeline_retry_resumes_analyzing_candidate_by_run_id(tmp_path):
    from datetime import datetime, timedelta, timezone

    eng = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    factory = sessionmaker(bind=eng, expire_on_commit=False)
    locker = IdempotencyManager(client=fakeredis.FakeRedis())

    discovery, scripting, studio, _, _ = build_default_services(mock=True, stop_after="production")
    storage = StorageManager(tmp_path)
    scripting.downloader.storage = storage
    studio.storage = storage

    now = datetime.now(timezone.utc)
    with factory() as db:
        failed_run = PipelineRun(
            id="run-resume-analyzing",
            stage="scripting",
            status="failed",
            run_metadata={"run_date": "2026-01-10"},
        )
        claimed_sv = SourceVideo(
            url="https://www.tiktok.com/@resume/video/1",
            author="resume",
            score=50.0,
            status="analyzing",
            reservation_token="tok-analyzing-1",
            lease_expires_at=now + timedelta(minutes=10),
            claimed_run_id="run-resume-analyzing",
        )
        higher_pending = SourceVideo(
            url="https://www.tiktok.com/@other/video/2",
            author="other",
            score=9999.0,
            status="pending",
        )
        db.add_all([failed_run, claimed_sv, higher_pending])
        db.commit()
        claimed_id = claimed_sv.id
        other_id = higher_pending.id

    res = trigger_daily_pipeline.apply(
        args=["2026-01-10"],
        kwargs={
            "session_factory": factory,
            "locker": locker,
            "discovery_service": discovery,
            "scripting_service": scripting,
            "studio_service": studio,
            "stop_after": "production",
            "existing_run_id": "run-resume-analyzing",
        },
    ).get()

    assert res["status"] == "completed"
    assert res["run_id"] == "run-resume-analyzing"
    assert res["selected_video_id"] == claimed_id
    with factory() as db:
        assert db.get(SourceVideo, claimed_id).status == "produced"
        assert db.get(SourceVideo, other_id).status == "pending"


def test_trigger_daily_pipeline_retry_resumes_scripted_candidate_without_re_scripting(tmp_path):
    from datetime import datetime, timedelta, timezone
    from viralpanel.models import Script

    eng = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    factory = sessionmaker(bind=eng, expire_on_commit=False)
    locker = IdempotencyManager(client=fakeredis.FakeRedis())

    discovery, scripting, studio, _, _ = build_default_services(mock=True, stop_after="production")
    storage = StorageManager(tmp_path)
    studio.storage = storage

    def forbid_scripting(*args, **kwargs):
        raise AssertionError("ScriptingService.process must not be called when resuming scripted candidate")

    scripting.process = forbid_scripting

    now = datetime.now(timezone.utc)
    with factory() as db:
        failed_run = PipelineRun(
            id="run-resume-scripted",
            stage="production",
            status="failed",
            run_metadata={"run_date": "2026-01-11"},
        )
        sv = SourceVideo(
            url="https://www.tiktok.com/@resume/video/scripted",
            author="resume",
            score=85.0,
            status="scripted",
            reservation_token="tok-scripted-1",
            lease_expires_at=now + timedelta(minutes=10),
            claimed_run_id="run-resume-scripted",
        )
        db.add_all([failed_run, sv])
        db.flush()
        existing_script = Script(
            source_video_id=sv.id,
            hook="Hook retomado",
            script_text="Texto retomado para produção no Studio.",
            version=1,
        )
        db.add(existing_script)
        db.commit()
        script_id = existing_script.id
        sv_id = sv.id

    res = trigger_daily_pipeline.apply(
        args=["2026-01-11"],
        kwargs={
            "session_factory": factory,
            "locker": locker,
            "discovery_service": discovery,
            "scripting_service": scripting,
            "studio_service": studio,
            "stop_after": "production",
            "existing_run_id": "run-resume-scripted",
        },
    ).get()

    assert res["status"] == "completed"
    assert res["run_id"] == "run-resume-scripted"
    assert res["selected_video_id"] == sv_id
    assert res["script_id"] == script_id
    assert res["final_asset_id"] is not None
    with factory() as db:
        assert db.get(SourceVideo, sv_id).status == "produced"


def test_fencing_blocks_stale_worker_in_scripting_service(tmp_path):
    from datetime import datetime, timedelta, timezone
    from viralpanel.discovery.service import StaleReservationError

    eng = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    factory = sessionmaker(bind=eng, expire_on_commit=False)

    discovery, scripting, _, _, _ = build_default_services(mock=True, stop_after="production")
    scripting.downloader.storage = StorageManager(tmp_path)

    now = datetime.now(timezone.utc)
    with factory() as setup_db:
        sv = SourceVideo(
            url="https://www.tiktok.com/@fencing/video/worker-race",
            author="fencing",
            score=95.0,
            status="pending",
        )
        setup_db.add(sv)
        setup_db.commit()
        sv_id = sv.id

    db1 = factory()
    try:
        worker1_claim = discovery.select_best_candidate(db1, lease_seconds=60, run_id="run-w1")
        assert worker1_claim is not None
        stale_token = worker1_claim.reservation_token

        # Simula expiração e tomada da reserva pelo worker 2 em outra sessão
        with factory() as db2:
            expired_row = db2.get(SourceVideo, sv_id)
            assert expired_row is not None
            expired_row.lease_expires_at = now - timedelta(seconds=5)
            db2.commit()

            worker2_claim = discovery.select_best_candidate(db2, lease_seconds=60, run_id="run-w2")
            assert worker2_claim is not None
            assert worker2_claim.reservation_token != stale_token
            fresh_token = worker2_claim.reservation_token

        # Worker 1 ainda mantém o objeto worker1_claim com stale_token em memória
        assert worker1_claim.reservation_token == stale_token
        with pytest.raises(StaleReservationError):
            scripting.process(db1, run_id="run-w1", source=worker1_claim)
    finally:
        db1.close()

    with factory() as verify_db:
        current = verify_db.get(SourceVideo, sv_id)
        assert current is not None
        assert current.status == "analyzing"
        assert current.reservation_token == fresh_token
        assert current.claimed_run_id == "run-w2"



