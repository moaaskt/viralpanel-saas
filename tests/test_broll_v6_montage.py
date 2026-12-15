"""V6 — Montagem e validador: aceite do plano.

- Vídeo final de 30–45 s em 1080x1920 que passa no validador; pelo menos
  8 cortes em 40 s; nenhum plano parado por mais de 4 s.
- Validador rejeita: < 6 clipes distintos, plano > 4 s, legenda fora da
  área segura.
- Cena sem resolução é preenchida com o clipe vizinho (sem buraco);
  sem nenhuma cena resolvida, a montagem falha.
- Foto vira segmento animado dentro da montagem.
- Integração: StudioService usa o source.mp4 montado no layout reaction.
"""
import json
import subprocess
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from viralpanel.broll.kenburns import clip_has_motion, extract_frame_rgb
from viralpanel.broll.montage import (
    MontageError,
    _segment_filter,
    assemble_source_video,
    build_segment,
    build_video_segment,
)
from viralpanel.broll.planner import Scene, ScenePlan
from viralpanel.broll.providers import Clip
from viralpanel.broll.providers.stock import PexelsProvider, ResponseCache
from viralpanel.broll.service import BrollService, ResolvedScene
from viralpanel.broll.validator import validate_broll_video
from viralpanel.database import Base
from viralpanel.models import Script, SourceVideo
from viralpanel.storage import StorageManager
from viralpanel.studio.avatar import MockAvatarAnimator
from viralpanel.studio.renderer import StudioRenderRequest, probe_video_dimensions
from viralpanel.studio.service import StudioService
from viralpanel.studio.voice import MockVoiceSynthesizer, probe_duration
from viralpanel.telegram.client import MockTelegramClient
from viralpanel.telegram.notifier import TelegramNotifier

COLORS = ["red", "green", "blue", "yellow", "magenta", "cyan", "orange", "purple", "lime", "pink"]


def _make_clip(tmp_path, name, color, duration=6.0):
    # Textura animada (testsrc) em vez de cor sólida: o validador de movimento
    # mede a diferença entre o início e o fim de cada cena, e um zoom sobre
    # cor sólida continua sólido (diferença ~0). O ``color`` só diferencia o
    # nome do arquivo — o conteúdo é o mesmo padrão animado.
    path = tmp_path / name
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi",
            "-i", f"testsrc=size=720x1280:rate=24:duration={duration}",
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
            str(path),
        ],
        check=True, capture_output=True, timeout=60,
    )
    return path


def _ten_scene_plan():
    scenes = [
        Scene(
            index=i,
            kind="gancho" if i == 0 else ("fechamento" if i == 9 else "fato"),
            narration_text=f"trecho da cena {i}",
            visual_query_en=f"query {i}",
            visual_prompt=f"Scene {i}",
            movement="slow_zoom_in",
            start=float(i * 4),
            end=float((i + 1) * 4),
        )
        for i in range(10)
    ]
    return ScenePlan(scenes=scenes, voice_duration=40.0)


def _resolved_with_real_clips(tmp_path, plan, unresolved=()):
    resolved = []
    for scene in plan.scenes:
        if scene.index in unresolved:
            resolved.append(ResolvedScene(scene_index=scene.index))
            continue
        clip_path = _make_clip(tmp_path, f"clip-{scene.index}.mp4", COLORS[scene.index])
        clip = Clip(
            provider="pexels",
            clip_id=f"clip-{scene.index}",
            page_url=f"https://www.pexels.com/video/{scene.index}/",
            author=f"Author {scene.index}",
            license="Pexels License",
            file_url=str(clip_path),
            width=720,
            height=1280,
            duration=6.0,
        )
        resolved.append(
            ResolvedScene(scene_index=scene.index, clip=clip, local_path=clip_path, source="stock")
        )
    return resolved


def _ass_file(tmp_path, margin_r=360, margin_l=40, margin_v=260):
    """ASS mínimo com PlayRes 1080x1920 e margens do padrão do Zunto (12/12)."""
    content = (
        "[Script Info]\n"
        "PlayResX: 1080\n"
        "PlayResY: 1920\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
        "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Default,Montserrat,58,&H0000D4FF&,&H0000D4FF&,&H00000000,&H00000000,"
        f"1,0,0,0,100,100,0,0,1,8,0,3,{margin_l},{margin_r},{margin_v},1\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        "Dialogue: 0,0:00:00.00,0:00:02.00,Default,,0,0,0,,Você sabia que gatos não sentem doce?\n"
        "Dialogue: 0,0:00:02.00,0:00:04.00,Default,,0,0,0,,Eles não têm o receptor de sabor doce.\n"
    )
    path = tmp_path / "captions.ass"
    path.write_text(content, encoding="utf-8")
    return path


def test_montage_40s_video_passes_validator(tmp_path):
    plan = _ten_scene_plan()
    resolved = _resolved_with_real_clips(tmp_path, plan)
    service = BrollService(providers=[], storage=StorageManager(tmp_path / "storage"))
    manifest = service.manifest(resolved)
    out = tmp_path / "source.mp4"

    assemble_source_video(resolved, plan, out)

    assert probe_video_dimensions(out) == (1080, 1920)
    assert abs(probe_duration(out) - 40.0) <= 0.6
    validation = validate_broll_video(out, plan=plan, manifest=manifest, ass_path=_ass_file(tmp_path))
    assert validation.is_valid, validation.errors
    assert validation.metrics["distinct_clips"] == 10
    assert validation.metrics["cuts"] == 10
    assert validation.metrics["longest_shot"] == pytest.approx(4.0)


def test_validator_rejects_few_distinct_clips(tmp_path):
    plan = _ten_scene_plan()
    # 10 cenas, mas só 3 clipes distintos (reuso).
    resolved = []
    for scene in plan.scenes:
        clip_id = f"clip-{scene.index % 3}"
        clip_path = _make_clip(tmp_path, f"{clip_id}.mp4", COLORS[scene.index % 3])
        clip = Clip(
            provider="pexels", clip_id=clip_id, page_url="u", author="a",
            license="Pexels License", file_url=str(clip_path),
            width=720, height=1280, duration=6.0,
        )
        resolved.append(ResolvedScene(scene_index=scene.index, clip=clip, local_path=clip_path, source="stock"))
    service = BrollService(providers=[], storage=StorageManager(tmp_path / "storage"))
    out = tmp_path / "source.mp4"
    assemble_source_video(resolved, plan, out)
    validation = validate_broll_video(out, plan=plan, manifest=service.manifest(resolved))
    assert validation.is_valid is False
    assert any("distintos" in e for e in validation.errors)


def test_validator_rejects_long_shot(tmp_path):
    plan = _ten_scene_plan()
    long_scene = plan.scenes[3].model_copy(update={"end": plan.scenes[3].start + 6.0})
    scenes = plan.scenes[:3] + [long_scene] + plan.scenes[4:]
    long_plan = ScenePlan(scenes=scenes, voice_duration=42.0)
    resolved = _resolved_with_real_clips(tmp_path, plan)
    out = tmp_path / "source.mp4"
    assemble_source_video(resolved, plan, out)
    validation = validate_broll_video(out, plan=long_plan, manifest=None)
    assert validation.is_valid is False
    assert any("4" in e and ("s" in e) for e in validation.errors)


def test_validator_rejects_subtitle_outside_safe_area(tmp_path):
    plan = _ten_scene_plan()
    resolved = _resolved_with_real_clips(tmp_path, plan)
    service = BrollService(providers=[], storage=StorageManager(tmp_path / "storage"))
    out = tmp_path / "source.mp4"
    assemble_source_video(resolved, plan, out)
    # MarginR=100 -> borda direita x=980, além do máximo 920.
    bad_ass = _ass_file(tmp_path, margin_r=100)
    validation = validate_broll_video(out, plan=plan, manifest=service.manifest(resolved), ass_path=bad_ass)
    assert validation.is_valid is False
    assert any("área segura" in e for e in validation.errors)


def test_montage_fills_unresolved_scene_without_hole(tmp_path):
    plan = _ten_scene_plan()
    resolved = _resolved_with_real_clips(tmp_path, plan, unresolved=(4, 7))
    service = BrollService(providers=[], storage=StorageManager(tmp_path / "storage"))
    out = tmp_path / "source.mp4"
    assemble_source_video(resolved, plan, out)
    assert abs(probe_duration(out) - 40.0) <= 0.6
    validation = validate_broll_video(out, plan=plan, manifest=service.manifest(resolved))
    assert validation.is_valid, validation.errors  # 8 clipes distintos ainda passam


def test_montage_fails_with_no_resolved_scene(tmp_path):
    plan = _ten_scene_plan()
    resolved = [ResolvedScene(scene_index=s.index) for s in plan.scenes]
    with pytest.raises(MontageError):
        assemble_source_video(resolved, plan, tmp_path / "source.mp4")


def test_photo_scene_is_animated_inside_montage(tmp_path):
    plan = _ten_scene_plan()
    resolved = _resolved_with_real_clips(tmp_path, plan)
    # Cena 5 vira foto: quadro de teste com textura.
    photo = tmp_path / "photo.png"
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc=size=720x1280:rate=1:duration=1",
         "-frames:v", "1", str(photo)],
        check=True, capture_output=True, timeout=60,
    )
    photo_clip = Clip(
        provider="pexels", clip_id="photo-5", page_url="u", author="a",
        license="Pexels License", file_url=str(photo),
        width=720, height=1280, duration=0.0, is_photo=True,
    )
    resolved[5] = ResolvedScene(scene_index=5, clip=photo_clip, local_path=photo, source="photo")
    out = tmp_path / "source.mp4"
    assemble_source_video(resolved, plan, out)
    # Dentro da cena 5 (t=20–24 s, a foto animada), os frames inicial e final diferem.
    early = extract_frame_rgb(out, 20.3)
    late = extract_frame_rgb(out, 23.7)
    diffs = [abs(a - b) for a, b in zip(early[::997], late[::997])]
    assert sum(diffs) / len(diffs) >= 1.0, "foto na montagem ficou parada"


class SpyRenderer:
    def __init__(self):
        self.requests: list[StudioRenderRequest] = []

    def render_from_request(self, request: StudioRenderRequest):
        self.requests.append(request)
        request.output_path.parent.mkdir(parents=True, exist_ok=True)
        request.output_path.write_bytes(b"SPY_OUTPUT_VIDEO")
        return request.output_path, 40.0


def test_studio_produce_uses_broll_source_in_reaction_layout(tmp_path):
    # Clipe real servido pelo transporte falso para qualquer download.
    real_clip = _make_clip(tmp_path, "real.mp4", "teal", duration=8.0)
    clip_bytes = real_clip.read_bytes()

    class FakeTransport:
        def __init__(self):
            self.calls: list[str] = []

        def http_get(self, url, headers):
            self.calls.append(url)
            if "api.pexels.com/videos/search" in url:
                import urllib.parse

                query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query).get("query", [""])[0]
                videos = [
                    {
                        "id": f"{query}-{j}",
                        "width": 720, "height": 1280, "duration": 8.0,
                        "url": f"https://www.pexels.com/video/{query}-{j}/",
                        "user": {"name": "Author"},
                        "video_files": [{
                            "link": f"https://videos.pexels.com/f/{query}-{j}.mp4",
                            "width": 720, "height": 1280, "quality": "hd",
                            "file_type": "video/mp4",
                        }],
                    }
                    for j in range(3)
                ]
                return 200, {}, json.dumps({"videos": videos}).encode()
            return 200, {}, clip_bytes

    transport = FakeTransport()
    provider = PexelsProvider(
        api_key="fake-key",
        cache=ResponseCache(tmp_path / "cache"),
        http_get=transport.http_get,
    )
    broll = BrollService(providers=[provider], storage=StorageManager(tmp_path / "storage"))

    renderer = SpyRenderer()
    notifier = TelegramNotifier(client=MockTelegramClient())
    service = StudioService(
        voice_synthesizer=MockVoiceSynthesizer(words_per_second=2.5, min_duration=40.0, max_duration=40.0),
        avatar_animator=MockAvatarAnimator(width=240, height=240),
        renderer=renderer,
        storage=StorageManager(tmp_path / "storage"),
        layout="reaction",
        layout_fallback="full_avatar",
        notifier=notifier,
        broll_service=broll,
    )

    eng = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    factory = sessionmaker(bind=eng, expire_on_commit=False)
    with factory() as db:
        src = SourceVideo(url="https://www.tiktok.com/@creator/video/9", author="creator", score=90.0)
        db.add(src)
        db.flush()
        script_text = " ".join(f"palavra{i + 1}" for i in range(100)) + "."
        script = Script(
            source_video_id=src.id,
            hook="Você sabia que gatos não sentem doce?",
            script_text=script_text,
            version=1,
        )
        db.add(script)
        db.commit()
        final_asset = service.produce(db=db, run_id="run-v6", script=script)

    assert len(renderer.requests) == 1
    assert renderer.requests[0].layout == "reaction"
    source_path = renderer.requests[0].source_video_path
    assert source_path.exists()
    assert probe_video_dimensions(source_path) == (1080, 1920)
    assert service.last_broll_manifest is not None
    assert service.last_broll_manifest["resolved_count"] >= 8
    assert service.last_broll_manifest["estimated_cost_usd"] == 0.0
    assert final_asset.asset_type == "final_video"
    # Nenhum alerta de emergência: o vídeo tem cenas de verdade.
    assert notifier.client.messages == []


# --- Regressão do vídeo de teste do memes (12/12): slides estáticos e
# incoerentes. O zoom antigo era tão sutil que o vídeo parecia slides, e
# a escolha ignorava a relevância do título. ---


def _static_textured_clip(tmp_path, name, duration=6.0):
    """Clipe de vídeo ESTÁTICO com textura (foto em loop): o pior caso do
    vídeo de teste — sem o filtro de movimento, ele sai como slide."""
    photo = tmp_path / f"{name}.png"
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc=size=720x1280:rate=1:duration=1",
         "-frames:v", "1", str(photo)],
        check=True, capture_output=True, timeout=60,
    )
    path = tmp_path / name
    subprocess.run(
        ["ffmpeg", "-y", "-loop", "1", "-i", str(photo), "-t", str(duration),
         "-r", "24", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)],
        check=True, capture_output=True, timeout=60,
    )
    return path


def test_static_video_clip_gets_motion_in_segment(tmp_path):
    """Um clipe de vídeo estático (foto em loop) não pode sair como slide:
    a montagem aplica zoom/pan e o segmento ganha movimento mensurável."""
    clip_path = _static_textured_clip(tmp_path, "static.mp4")
    # Sem o filtro, o clipe é perfeitamente parado (frames 0,15 s e 5,85 s iguais).
    assert clip_has_motion(clip_path, 6.0) is False
    for movement in ("slow_zoom_in", "slow_zoom_out", "slow_pan_left", "slow_pan_right"):
        out = tmp_path / f"seg-{movement}.mp4"
        build_video_segment(
            clip_path, clip_duration=6.0, scene_duration=3.0,
            start_offset=0.0, output_path=out, movement=movement,
        )
        assert clip_has_motion(out, 3.0) is True, f"segmento {movement} ficou parado"


def test_build_segment_uses_planned_movement(tmp_path):
    """O movimento do plano (Scene.movement) chega ao segmento: zoom e pan
    geram enquadramentos diferentes do mesmo clipe estático."""
    clip_path = _static_textured_clip(tmp_path, "static2.mp4")
    clip = Clip(
        provider="wikimedia", clip_id="File:Elephants at the zoo.jpg",
        page_url="u", author="a", license="CC", file_url=str(clip_path),
        width=720, height=1280, duration=6.0,
    )
    resolved = ResolvedScene(scene_index=0, clip=clip, local_path=clip_path, source="stock")
    zoom = build_segment(resolved, 3.0, tmp_path / "work-zoom", movement="slow_zoom_in")
    pan = build_segment(resolved, 3.0, tmp_path / "work-pan", movement="slow_pan_left")
    assert clip_has_motion(zoom, 3.0) is True
    assert clip_has_motion(pan, 3.0) is True
    # Enquadramentos diferentes: o quadro final do zoom não é o do pan.
    zoom_frame = extract_frame_rgb(zoom, 2.8)
    pan_frame = extract_frame_rgb(pan, 2.8)
    diff = sum(abs(a - b) for a, b in zip(zoom_frame[::997], pan_frame[::997])) / len(zoom_frame[::997])
    assert diff > 1.0, "zoom e pan produziram o mesmo quadro final"


def test_segment_filter_differs_by_movement():
    """O filtro de segmento carrega o movimento pedido (não um fixo)."""
    zoom = _segment_filter("slow_zoom_in", 3.0)
    pan = _segment_filter("slow_pan_left", 3.0)
    assert zoom != pan
    # zoompan (d=1): o crop com w/h animado por ``n`` era no-op silencioso
    # (o crop só reavalia x/y por frame) — o zoom precisa do zoompan.
    assert "zoompan=" in zoom and "zoompan=" in pan
    assert "crop=" not in zoom.split("zoompan=")[1]
    assert "crop=" not in pan.split("zoompan=")[1]


def test_validator_rejects_incoherent_wikimedia_clip(tmp_path):
    """Título sem nenhuma palavra da query reprova (o computador de museu
    do vídeo de teste não passaria). Título coerente passa."""
    plan = _ten_scene_plan()
    # Cena 0 fala de elefantes no zoológico; as demais mantêm "query i".
    plan = ScenePlan(
        scenes=[plan.scenes[0].model_copy(update={"visual_query_en": "elephants zoo"})] + plan.scenes[1:],
        voice_duration=40.0,
    )
    resolved = _resolved_with_real_clips(tmp_path, plan)
    service = BrollService(providers=[], storage=StorageManager(tmp_path / "storage"))
    manifest = service.manifest(resolved)
    # Troca só a cena 0 por um clipe Wikimedia incoerente (título de museu).
    manifest["clips"][0] = {
        "scene_index": 0, "provider": "wikimedia",
        "id": "File:BBC Micro computer museum.jpg", "resolved": True,
    }
    out = tmp_path / "source.mp4"
    assemble_source_video(resolved, plan, out)
    validation = validate_broll_video(out, plan=plan, manifest=manifest)
    assert validation.is_valid is False
    assert any("incoerente" in e and "Cena 0" in e for e in validation.errors)
    assert validation.metrics["relevance"][0] == 0
    # O mesmo clipe com título coerente passa na régua de relevância.
    manifest["clips"][0]["id"] = "File:Elephants at the zoo.jpg"
    validation = validate_broll_video(out, plan=plan, manifest=manifest)
    assert validation.is_valid, validation.errors
    assert validation.metrics["relevance"][0] == 2


def test_validator_rejects_static_scene(tmp_path):
    """Vídeo de 40 s feito de uma única imagem parada: todas as cenas são
    reprovadas como paradas (diferença ~0 entre início e fim do plano)."""
    plan = _ten_scene_plan()
    photo = tmp_path / "photo.png"
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc=size=1080x1920:rate=1:duration=1",
         "-frames:v", "1", str(photo)],
        check=True, capture_output=True, timeout=60,
    )
    out = tmp_path / "static.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-loop", "1", "-i", str(photo), "-t", "40",
         "-vf", "scale=1080:1920", "-r", "24", "-c:v", "libx264",
         "-pix_fmt", "yuv420p", str(out)],
        check=True, capture_output=True, timeout=60,
    )
    validation = validate_broll_video(out, plan=plan)
    assert validation.is_valid is False
    assert any("parada" in e for e in validation.errors)
    assert all(v is not None and v < 1.0 for v in validation.metrics["motion"].values())
