"""B2: avatar e legenda por nicho ligados à esteira (Fase 1).

Critério de aceite do plano: renderizar um vídeo de amostra do nicho
``animais`` pela esteira real (StudioService.produce, não script avulso)
e conferir quadro a quadro borda laranja e posição; o nicho
``curiosidades`` continua idêntico ao padrão do Zunto.
"""
import shutil
import subprocess
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from viralpanel.database import Base
from viralpanel.models import Asset, Script, SourceVideo
from viralpanel.niches import get_niche
from viralpanel.storage import StorageManager
from viralpanel.studio.avatar import AudioReactiveAvatarAnimator
from viralpanel.studio.service import StudioService
from viralpanel.studio.voice import MockVoiceSynthesizer

SCRIPT_TEXT = "Gatos não sentem gosto doce. Eles não têm o receptor. Você sabia disso?"
WIDTH, HEIGHT = 1080, 1920
# Avatar padrão do Zunto (12/12): 165px embaixo à direita, x=775, y=1620; centro (857, 1702).
AVATAR_CENTER = (857, 1702)
RING_POINTS = [(857, 1623), (857, 1782), (778, 1702), (937, 1702)]


def _make_source_video(tmp_path: Path, run_id: str) -> None:
    source_dir = tmp_path / "runs" / run_id / "source"
    source_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=#334155:s=360x640:r=24:d=3",
            "-f", "lavfi", "-i", "sine=frequency=220:duration=3",
            "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
            str(source_dir / "source.mp4"),
        ],
        check=True, capture_output=True, timeout=60,
    )


def _render_niche(tmp_path: Path, niche_id: str, run_id: str):
    """Renderiza pela esteira real (StudioService.produce) com o nicho."""
    eng = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    factory = sessionmaker(bind=eng, expire_on_commit=False)
    _make_source_video(tmp_path, run_id)
    niche = get_niche(niche_id)
    service = StudioService(
        voice_synthesizer=MockVoiceSynthesizer(min_duration=1.5, max_duration=3.0),
        avatar_animator=AudioReactiveAvatarAnimator(),
        storage=StorageManager(tmp_path),
        layout="reaction",
        layout_fallback="full_avatar",
        niche=niche,
    )
    with factory() as db:
        src = SourceVideo(url=f"https://www.tiktok.com/@c/video/{niche_id}", author="c", score=95.0, niche=niche_id)
        db.add(src)
        db.flush()
        script = Script(
            source_video_id=src.id,
            hook="Gatos não sentem gosto doce.",
            script_text=SCRIPT_TEXT,
            version=1,
        )
        db.add(script)
        db.commit()
        final_asset = service.produce(db=db, run_id=run_id, script=script)
        assert final_asset.asset_type == "final_video"
        assert db.scalars(select(Asset).where(Asset.script_id == script.id)).all()
    final_path = tmp_path / "runs" / run_id / "assets" / "final_reaction_9x16.mp4"
    captions_path = tmp_path / "runs" / run_id / "assets" / "captions.ass"
    return service, final_path, captions_path


def _frame_pixels(video_path: Path, tmp_path: Path, at_seconds: float = 1.0):
    raw_path = tmp_path / f"frame-{video_path.parent.parent.name}.raw"
    subprocess.run(
        [
            "ffmpeg", "-y", "-ss", str(at_seconds), "-i", str(video_path),
            "-vframes", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", str(raw_path),
        ],
        check=True, capture_output=True, timeout=60,
    )
    raw = raw_path.read_bytes()
    assert len(raw) == WIDTH * HEIGHT * 3

    def px(x: int, y: int):
        off = (y * WIDTH + x) * 3
        return tuple(raw[off:off + 3])

    return px


def _assert_ring_color(px, check, label):
    for pt in RING_POINTS:
        r, g, b = px(*pt)
        assert check(r, g, b), f"Borda do avatar em {pt} deveria ser {label}, obteve R={r} G={g} B={b}"
    # Fora do círculo (à direita do avatar) não pode ter a cor da borda.
    r, g, b = px(955, 1702)
    assert not check(r, g, b), f"Fora do avatar (955,1702) não deveria ter a cor da borda: R={r} G={g} B={b}"
    # Centro do avatar é a imagem, não a borda.
    r, g, b = px(*AVATAR_CENTER)
    assert not check(r, g, b), f"Centro do avatar não deveria ter a cor da borda: R={r} G={g} B={b}"


def test_animais_renderiza_borda_laranja_na_posicao_padrao(tmp_path):
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg não disponível no ambiente")
    service, final_path, captions_path = _render_niche(tmp_path, "animais", "run-animais")

    # 1. O StudioService recebeu o avatar do nicho (borda laranja, posição padrão).
    assert service.avatar_config.size == 165
    assert service.avatar_config.border_color == "#FB923C"
    assert service.avatar_config.overlay_x_expr == "775"
    assert service.avatar_config.overlay_y_expr == "1620"

    # 2. A legenda ASS usa a cor do nicho, mesmo layout do padrão 12/12.
    ass = captions_path.read_text(encoding="utf-8")
    assert "&H003C92FB&" in ass  # #FB923C em BGR (ASS)
    assert ",1,8,0,3,40,360,260,1" in ass  # margens do padrão 12/12
    assert ",Montserrat,58," in ass

    # 3. Quadro a quadro: anel laranja na posição padrão do avatar.
    px = _frame_pixels(final_path, tmp_path)
    _assert_ring_color(px, lambda r, g, b: r > 200 and 100 <= g <= 190 and b < 110, "laranja #FB923C")


def test_curiosidades_continua_identico_ao_padrao_zunto(tmp_path):
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg não disponível no ambiente")
    service, final_path, captions_path = _render_niche(tmp_path, "curiosidades", "run-curiosidades")

    # 1. Avatar padrão do Zunto: borda amarela #FFD400, mesma posição/tamanho.
    assert service.avatar_config.size == 165
    assert service.avatar_config.border_color == "#FFD400"
    assert service.avatar_config.overlay_x_expr == "775"
    assert service.avatar_config.overlay_y_expr == "1620"

    # 2. Legenda ASS idêntica ao padrão do Zunto (texto amarelo, margens e fonte).
    ass = captions_path.read_text(encoding="utf-8")
    assert "&H0000D4FF&" in ass  # #FFD400 em BGR (ASS)
    assert ",1,8,0,3,40,360,260,1" in ass
    assert ",Montserrat,58," in ass

    # 3. Quadro a quadro: anel amarelo na posição padrão do avatar.
    px = _frame_pixels(final_path, tmp_path)
    _assert_ring_color(px, lambda r, g, b: r > 220 and g > 180 and b < 80, "amarelo #FFD400")
