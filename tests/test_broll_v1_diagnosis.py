"""V1 — Diagnóstico do vídeo estático: full_avatar é emergência e alerta.

Cobre o critério de aceite do V1: quando o layout reaction não tem
vídeo-fonte real e cai no full_avatar, o Telegram é avisado (nunca
silencioso); com source.mp4 real, o layout reaction é mantido e nenhum
alerta é disparado.
"""
import subprocess

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from viralpanel.database import Base
from viralpanel.models import Script, SourceVideo
from viralpanel.storage import StorageManager
from viralpanel.studio.avatar import MockAvatarAnimator
from viralpanel.studio.renderer import StudioRenderRequest
from viralpanel.studio.service import StudioService
from viralpanel.studio.voice import MockVoiceSynthesizer
from viralpanel.telegram.client import MockTelegramClient
from viralpanel.telegram.notifier import TelegramNotifier


class SpyRenderer:
    """Renderer falso que registra o layout efetivo do request."""

    def __init__(self):
        self.requests: list[StudioRenderRequest] = []

    def render_from_request(self, request: StudioRenderRequest):
        self.requests.append(request)
        request.output_path.parent.mkdir(parents=True, exist_ok=True)
        request.output_path.write_bytes(b"SPY_OUTPUT_VIDEO")
        return request.output_path, 3.5


def _make_script(db, url="https://www.tiktok.com/@creator/video/1"):
    src = SourceVideo(url=url, author="creator", score=90.0)
    db.add(src)
    db.flush()
    script = Script(
        source_video_id=src.id,
        hook="Hook de teste",
        script_text="Texto do script de teste para validar o alerta de fallback.",
        version=1,
    )
    db.add(script)
    db.commit()
    return script


def _make_service(tmp_path, renderer, notifier):
    return StudioService(
        voice_synthesizer=MockVoiceSynthesizer(min_duration=2.0, max_duration=2.0),
        avatar_animator=MockAvatarAnimator(width=240, height=240),
        renderer=renderer,
        storage=StorageManager(tmp_path),
        layout="reaction",
        layout_fallback="full_avatar",
        notifier=notifier,
    )


def _db_factory():
    eng = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    return sessionmaker(bind=eng, expire_on_commit=False)


def test_full_avatar_fallback_sends_telegram_alert(tmp_path):
    client = MockTelegramClient()
    notifier = TelegramNotifier(client=client)
    renderer = SpyRenderer()
    service = _make_service(tmp_path, renderer, notifier)
    factory = _db_factory()

    with factory() as db:
        script = _make_script(db)
        service.produce(db=db, run_id="run-v1-alert", script=script)

    assert len(renderer.requests) == 1
    assert renderer.requests[0].layout == "full_avatar"
    assert len(client.messages) == 1
    text = client.messages[0]["text"]
    assert "full_avatar" in text
    assert "run-v1-alert" in text


def test_reaction_layout_with_real_source_sends_no_alert(tmp_path):
    # source.mp4 real (com stream de vídeo) no lugar que _find_source_video lê.
    source_dir = tmp_path / "runs" / "run-v1-ok" / "source"
    source_dir.mkdir(parents=True)
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi",
            "-i", "color=c=#112233:s=360x640:r=24:d=2",
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
            str(source_dir / "source.mp4"),
        ],
        check=True, capture_output=True, timeout=60,
    )

    client = MockTelegramClient()
    notifier = TelegramNotifier(client=client)
    renderer = SpyRenderer()
    service = _make_service(tmp_path, renderer, notifier)
    factory = _db_factory()

    with factory() as db:
        script = _make_script(db, url="https://www.tiktok.com/@creator/video/2")
        service.produce(db=db, run_id="run-v1-ok", script=script)

    assert len(renderer.requests) == 1
    assert renderer.requests[0].layout == "reaction"
    assert client.messages == []


def test_notifier_formats_fallback_alert():
    client = MockTelegramClient()
    notifier = TelegramNotifier(client=client)
    result = notifier.notify_full_avatar_fallback("run-x", "sem source.mp4")
    assert result is not None
    assert "full_avatar" in client.messages[0]["text"]
    assert "sem source.mp4" in client.messages[0]["text"]
