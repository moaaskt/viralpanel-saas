from __future__ import annotations

import pytest

fakeredis = pytest.importorskip("fakeredis")

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from viralpanel.cli import main as cli_main
from viralpanel.config import Settings
from viralpanel.database import Base
from viralpanel.idempotency import IdempotencyManager
from viralpanel.models import Asset, PipelineRun, Publication, SourceVideo
from viralpanel.publishing.base import MockPublisher
from viralpanel.publishing.instagram import InstagramPublisher
from viralpanel.publishing.service import PublishingService
from viralpanel.publishing.tiktok import TikTokPublisher
from viralpanel.scripting.gemini import (
    FallbackScriptWriter,
    GeminiScriptWriter,
    GroqScriptWriter,
    MockGeminiScriptWriter,
)
from viralpanel.storage import StorageManager
from viralpanel.studio.voice import (
    EdgeTTSVoiceSynthesizer,
    FallbackVoiceSynthesizer,
    MockVoiceSynthesizer,
)
from viralpanel.tasks import _run_pipeline, build_default_services, trigger_daily_pipeline
from viralpanel.telegram.client import MockTelegramClient, TelegramClient
from viralpanel.telegram.service import SupervisionService


def _real_mode_settings(**overrides) -> Settings:
    defaults = dict(
        pipeline_mock_mode=False,
        gemini_api_key=None,
        groq_api_key=None,
        telegram_bot_token=None,
        telegram_chat_id=None,
        tiktok_access_token=None,
        instagram_access_token=None,
        instagram_account_id=None,
        facebook_page_id=None,
        facebook_page_access_token=None,
        youtube_client_secret=None,
        youtube_refresh_token=None,
        tts_provider="edge",
        _env_file=None,
    )
    defaults.update(overrides)
    return Settings(**defaults)


def _patch_all_settings(monkeypatch, settings_obj: Settings) -> None:
    targets = [
        "viralpanel.config.get_settings",
        "viralpanel.scripting.gemini.get_settings",
        "viralpanel.scripting.zunto.get_settings",
        "viralpanel.telegram.service.get_settings",
        "viralpanel.telegram.client.get_settings",
        "viralpanel.studio.voice.get_settings",
        "viralpanel.publishing.service.get_settings",
        "viralpanel.publishing.auth.get_settings",
        "viralpanel.publishing.tiktok.get_settings",
        "viralpanel.publishing.instagram.get_settings",
        "viralpanel.publishing.youtube.get_settings",
        "viralpanel.tasks.get_settings",
    ]
    for target in targets:
        monkeypatch.setattr(target, lambda: settings_obj, raising=False)


# ---------------------------------------------------------------------------
# Cenário 1 (D-10): Ausência de credenciais sob PIPELINE_MOCK_MODE=false
# ---------------------------------------------------------------------------
def test_missing_llm_credentials_fail_closed_under_real_mode(monkeypatch):
    settings_obj = _real_mode_settings(gemini_api_key=None, groq_api_key=None)
    _patch_all_settings(monkeypatch, settings_obj)

    with pytest.raises(ValueError, match="GEMINI_API_KEY ausente"):
        GeminiScriptWriter()

    with pytest.raises(ValueError, match="GROQ_API_KEY ausente"):
        GroqScriptWriter()

    with pytest.raises(RuntimeError, match="Nenhum provedor de IA real configurado"):
        FallbackScriptWriter()


def test_missing_telegram_token_fails_closed_in_supervision_and_wiring(monkeypatch):
    settings_obj = _real_mode_settings(gemini_api_key="fake-gemini-key", telegram_bot_token=None)
    _patch_all_settings(monkeypatch, settings_obj)

    with pytest.raises(ValueError, match="TELEGRAM_BOT_TOKEN is required when PIPELINE_MOCK_MODE=false"):
        SupervisionService()

    with pytest.raises(ValueError, match="TELEGRAM_BOT_TOKEN is required when PIPELINE_MOCK_MODE=false"):
        build_default_services(mock=False)


def test_missing_and_partial_social_credentials_in_publishing_service(monkeypatch):
    # Nenhuma plataforma configurada -> ValueError
    empty_settings = _real_mode_settings()
    _patch_all_settings(monkeypatch, empty_settings)

    with pytest.raises(ValueError, match="At least one publishing platform must be configured"):
        PublishingService()

    # Credencial parcial (apenas Instagram configurado) -> instancia só Instagram, zero MockPublisher
    partial_settings = _real_mode_settings(
        instagram_access_token="ig-token",
        instagram_account_id="ig-acc-123",
    )
    _patch_all_settings(monkeypatch, partial_settings)

    pub_service = PublishingService()
    assert set(pub_service.publishers.keys()) == {"instagram"}
    assert isinstance(pub_service.publishers["instagram"], InstagramPublisher)
    assert not any(isinstance(p, MockPublisher) for p in pub_service.publishers.values())


# ---------------------------------------------------------------------------
# Cenário 2 (D-10): Falha do Edge-TTS sob PIPELINE_MOCK_MODE=false
# ---------------------------------------------------------------------------
def test_edge_tts_failure_propagates_runtime_error_without_mock_fallback(tmp_path, monkeypatch):
    settings_obj = _real_mode_settings(tts_provider="edge")
    _patch_all_settings(monkeypatch, settings_obj)

    class BrokenCommunicate:
        def __init__(self, text, voice, **kwargs):
            pass

        async def stream(self):
            raise RuntimeError("WebSocket connection refused by Edge-TTS")
            yield  # pragma: no cover

    monkeypatch.setattr("edge_tts.Communicate", BrokenCommunicate)

    def _failing_direct(*args, **kwargs):
        raise RuntimeError("WebSocket connection refused by Edge-TTS direto")

    monkeypatch.setattr("viralpanel.studio.edge_ws.synthesize_edge_tts", _failing_direct)

    mock_called = {"called": False}

    def forbidden_mock_synth(*args, **kwargs):
        mock_called["called"] = True
        raise AssertionError("MockVoiceSynthesizer jamais deve ser chamado quando PIPELINE_MOCK_MODE=false")

    monkeypatch.setattr(MockVoiceSynthesizer, "synthesize", forbidden_mock_synth)

    chain = FallbackVoiceSynthesizer()
    # Dois sintetizadores Edge-TTS: direto (WebSocket stdlib) + biblioteca.
    assert len(chain.synthesizers) == 2
    assert all(isinstance(s, EdgeTTSVoiceSynthesizer) for s in chain.synthesizers)
    assert not any(isinstance(s, MockVoiceSynthesizer) for s in chain.synthesizers)

    with pytest.raises(RuntimeError, match="Todos os sintetizadores de voz falharam"):
        chain.synthesize("Curiosidade científica real.", tmp_path / "narration.wav")

    assert mock_called["called"] is False


# ---------------------------------------------------------------------------
# Cenário 3 (D-10): Bloqueio explícito de Mocks sob PIPELINE_MOCK_MODE=false
# ---------------------------------------------------------------------------
def test_real_mode_blocks_mock_publisher_mock_telegram_and_mock_script_writer(monkeypatch):
    full_real_settings = _real_mode_settings(
        gemini_api_key="gemini-real-key",
        telegram_bot_token="123456:REAL_BOT_TOKEN",
        telegram_chat_id="999888",
        tiktok_access_token="tt-real-token",
    )
    _patch_all_settings(monkeypatch, full_real_settings)

    writer_chain = FallbackScriptWriter()
    assert not any(isinstance(w, MockGeminiScriptWriter) for w in writer_chain.writers)

    sup = SupervisionService()
    assert isinstance(sup.client, TelegramClient)
    assert not isinstance(sup.client, MockTelegramClient)

    pub = PublishingService()
    assert set(pub.publishers.keys()) == {"tiktok"}
    assert isinstance(pub.publishers["tiktok"], TikTokPublisher)
    assert not any(isinstance(p, MockPublisher) for p in pub.publishers.values())

    voice = FallbackVoiceSynthesizer()
    assert not any(isinstance(v, MockVoiceSynthesizer) for v in voice.synthesizers)


# ---------------------------------------------------------------------------
# Cenário 4 (D-10): Parada controlada stop_after="production"
# ---------------------------------------------------------------------------
def test_build_default_services_stop_after_production_skips_telegram_and_publishing(monkeypatch):
    """Com stop_after='production' e PIPELINE_MOCK_MODE=false, não exige TELEGRAM_BOT_TOKEN nem credenciais sociais."""
    settings_obj = _real_mode_settings(
        gemini_api_key="gemini-real-key",
        telegram_bot_token=None,
        tiktok_access_token=None,
    )
    _patch_all_settings(monkeypatch, settings_obj)

    def forbidden_supervision(*args, **kwargs):
        raise AssertionError("SupervisionService não deve ser instanciado quando stop_after='production'")

    def forbidden_publishing(*args, **kwargs):
        raise AssertionError("PublishingService não deve ser instanciado quando stop_after='production'")

    monkeypatch.setattr("viralpanel.tasks.SupervisionService", forbidden_supervision)
    monkeypatch.setattr("viralpanel.tasks.PublishingService", forbidden_publishing)

    discovery, scripting, studio, supervision, publishing = build_default_services(
        mock=False,
        stop_after="production",
    )

    assert discovery is not None
    assert scripting is not None
    assert studio is not None
    assert supervision is None
    assert publishing is None


def test_stop_after_production_end_to_end_via_run_pipeline_trigger_and_cli(tmp_path, monkeypatch):
    """Comprova parada controlada em _run_pipeline, trigger_daily_pipeline e CLI viralpanel run-pipeline --stop-after production."""
    eng = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    factory = sessionmaker(bind=eng, expire_on_commit=False)
    locker = IdempotencyManager(client=fakeredis.FakeRedis())
    storage = StorageManager(tmp_path)

    discovery, scripting, studio, _, _ = build_default_services(mock=True, stop_after="production")
    scripting.downloader.storage = storage
    studio.storage = storage

    produce_spy = {"calls": 0}
    original_produce = studio.produce

    def spied_produce(db, run_id, script):
        produce_spy["calls"] += 1
        return original_produce(db=db, run_id=run_id, script=script)

    studio.produce = spied_produce

    def forbidden_tg_or_pub(*args, **kwargs):
        raise AssertionError("Telegram/Supervision/Publishing jamais devem ser invocados em stop_after='production'")

    monkeypatch.setattr("viralpanel.tasks.SupervisionService", forbidden_tg_or_pub)
    monkeypatch.setattr("viralpanel.tasks.PublishingService", forbidden_tg_or_pub)
    monkeypatch.setattr("viralpanel.tasks.TelegramClient", forbidden_tg_or_pub)

    # 1. Via _run_pipeline direto
    with factory() as db:
        run_direct = PipelineRun(stage="init", status="running", run_metadata={"run_date": "2026-12-01"})
        db.add(run_direct)
        db.commit()

        summary = _run_pipeline(
            run=run_direct,
            db=db,
            discovery_service=discovery,
            scripting_service=scripting,
            studio_service=studio,
            supervision_service=None,
            publishing_service=None,
            stop_after="production",
        )
        run_direct.run_metadata = summary
        run_direct.status = "completed"
        db.commit()

        assert produce_spy["calls"] == 1
        assert run_direct.stage == "production"
        assert run_direct.status == "completed"
        src_vid = db.get(SourceVideo, summary["selected_video_id"])
        assert src_vid is not None
        assert src_vid.status == "produced"
        assert summary.get("approval_status") is None
        assert len(db.scalars(select(Publication)).all()) == 0
        assets = db.scalars(select(Asset).where(Asset.script_id == summary["script_id"])).all()
        assert {a.asset_type for a in assets} == {"source_video", "source_audio", "audio", "avatar", "final_video"}

    # 2. Via CLI -> trigger_daily_pipeline(stop_after="production")
    def fake_build_services_for_cli(mock=None, stop_after=None, **kwargs):
        assert stop_after == "production"
        d, sc, st, sup, pub = discovery, scripting, studio, None, None
        return (d, sc, st, sup, pub)

    monkeypatch.setattr("viralpanel.tasks.build_default_services", fake_build_services_for_cli)
    monkeypatch.setattr("viralpanel.tasks.SessionLocal", factory)
    monkeypatch.setattr("viralpanel.tasks.IdempotencyManager", lambda: locker)

    rc = cli_main(["run-pipeline", "--stop-after", "production", "--run-date", "2026-12-02"])
    assert rc == 0
    assert produce_spy["calls"] == 2

    with factory() as db:
        runs = db.scalars(select(PipelineRun).order_by(PipelineRun.started_at)).all()
        assert len(runs) == 2
        cli_run = runs[-1]
        assert cli_run.stage == "production"
        assert cli_run.status == "completed"
        assert cli_run.run_metadata.get("stop_after") == "production"
        assert cli_run.run_metadata.get("approval_status") is None
        cli_video = db.get(SourceVideo, cli_run.run_metadata["selected_video_id"])
        assert cli_video is not None
        assert cli_video.status == "produced"
        assert len(db.scalars(select(Publication)).all()) == 0
