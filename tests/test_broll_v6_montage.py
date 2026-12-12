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
from viralpanel.broll.montage import MontageError, assemble_source_video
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
    path = tmp_path / name
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi",
            "-i", f"color=c={color}:s=720x1280:r=24:d={duration}",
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


def _ass_file(tmp_path, margin_r=440, margin_l=40, margin_v=350):
    """ASS mínimo com PlayRes 1080x1920 e margens do padrão v8."""
    content = (
        "[Script Info]\n"
        "PlayResX: 1080\n"
        "PlayResY: 1920\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
        "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Default,Montserrat,44,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,"
        f"1,0,0,0,100,100,0,0,3,16,0,2,{margin_l},{margin_r},{margin_v},1\n"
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
