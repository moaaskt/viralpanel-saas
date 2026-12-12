from dataclasses import FrozenInstanceError
from pathlib import Path
import shutil
import subprocess

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from viralpanel.branding import (
    FontResolutionError,
    SafeZones9x16,
    ZuntoPalette,
    hex_to_ass_color,
    resolve_typography_font,
)
from viralpanel.database import Base
from viralpanel.models import Asset, Script, SourceVideo
from viralpanel.storage import StorageManager
from viralpanel.studio.avatar import (
    AudioReactiveAvatarAnimator,
    MockAvatarAnimator,
    ensure_default_avatar_image,
)
from viralpanel.studio.renderer import (
    FULL_AVATAR_SIZE,
    ReactionCompositionSpec,
    ReactionVideoRenderer,
    StudioRenderRequest,
    build_full_avatar_filter_complex,
    build_reaction_filter_complex,
    calculate_stage_foreground_dimensions,
    classify_stage_strategy,
    has_video_stream,
    probe_video_dimensions,
)
from viralpanel.studio.service import StudioService
from viralpanel.studio.subtitles import (
    SubtitleJobConfig,
    build_cues_from_script,
    generate_subtitles,
    write_ass_subtitles,
)
from viralpanel.studio.voice import MockVoiceSynthesizer


def test_studio_render_request_dto():
    """Valida DTOs imutáveis ReactionCompositionSpec e StudioRenderRequest (D-03, D-04)."""
    spec = ReactionCompositionSpec()
    assert spec.target_width == 1080
    assert spec.target_height == 1920
    assert spec.fps == 24
    assert spec.video_codec == "libx264"
    assert spec.preset == "veryfast"
    assert spec.crf == 20
    assert spec.pix_fmt == "yuv420p"
    assert spec.audio_codec == "aac"
    assert spec.audio_bitrate == "192k"
    assert spec.single_pass is True
    assert spec.timeout_seconds == 180

    with pytest.raises(FrozenInstanceError):
        spec.preset = "slow"  # type: ignore

    req = StudioRenderRequest(
        run_id="run-123",
        source_video_path="/tmp/source.mp4",  # type: ignore
        avatar_video_path="/tmp/avatar.mp4",  # type: ignore
        voice_audio_path="/tmp/voice.wav",  # type: ignore
        ass_subtitle_path="/tmp/subs.ass",  # type: ignore
        output_path="/tmp/out.mp4",  # type: ignore
    )

    assert isinstance(req.source_video_path, Path)
    assert req.source_video_path == Path("/tmp/source.mp4")
    assert isinstance(req.avatar_video_path, Path)
    assert req.avatar_video_path == Path("/tmp/avatar.mp4")
    assert isinstance(req.voice_audio_path, Path)
    assert req.voice_audio_path == Path("/tmp/voice.wav")
    assert isinstance(req.ass_subtitle_path, Path)
    assert req.ass_subtitle_path == Path("/tmp/subs.ass")
    assert isinstance(req.output_path, Path)
    assert req.output_path == Path("/tmp/out.mp4")
    assert req.composition == spec
    assert req.voice_duration is None
    assert req.avatar_config is None

    with pytest.raises(FrozenInstanceError):
        req.run_id = "run-999"  # type: ignore


def test_ass_subtitles_generation(tmp_path):
    cues = build_cues_from_script(
        "Pare de esperar motivação. Comece agora com cinco minutos de foco.",
        total_duration=4.0,
        max_words_per_cue=4,
    )
    assert len(cues) >= 2
    ass_file = write_ass_subtitles(cues, tmp_path / "subs.ass")
    content = ass_file.read_text(encoding="utf-8")
    assert "[V4+ Styles]" in content
    assert "Dialogue:" in content


def test_studio_service_renders_vertical_9x16_reaction_video(tmp_path):
    eng = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    factory = sessionmaker(bind=eng, expire_on_commit=False)

    service = StudioService(
        voice_synthesizer=MockVoiceSynthesizer(min_duration=1.5, max_duration=3.0),
        avatar_animator=MockAvatarAnimator(width=240, height=240),
        storage=StorageManager(tmp_path),
    )

    with factory() as db:
        src = SourceVideo(url="https://www.tiktok.com/@creator/video/99", author="creator", score=95.0)
        db.add(src)
        db.flush()
        script = Script(
            source_video_id=src.id,
            hook="Pare de adiar seus objetivos.",
            script_text="Pare de adiar seus objetivos. Cinco minutos hoje valem mais que promessas amanhã.",
            version=1,
        )
        db.add(script)
        db.commit()

        final_asset = service.produce(db=db, run_id="run-studio-1", script=script)
        assert final_asset.asset_type == "final_video"
        assert final_asset.duration_seconds and final_asset.duration_seconds >= 1.4

        width, height = probe_video_dimensions(tmp_path / "runs" / "run-studio-1" / "assets" / "final_reaction_9x16.mp4")
        assert (width, height) == (1080, 1920)
        assert src.status == "produced"

        all_assets = db.scalars(select(Asset).where(Asset.script_id == script.id)).all()
        asset_types = {a.asset_type for a in all_assets}
        assert {"audio", "avatar", "final_video"}.issubset(asset_types)

        # Validação do arquivo captions.ass gerado em service.produce (D-01, D-05)
        captions_path = tmp_path / "runs" / "run-studio-1" / "assets" / "captions.ass"
        assert captions_path.exists(), "captions.ass deve ser gerado em service.produce"
        ass_content = captions_path.read_text(encoding="utf-8")

        # 1. Validar BorderStyle=1 (sem caixa), Outline=8, Alignment=3,
        # MarginL=40, MarginR=360, MarginV=260 e texto na cor do nicho.
        assert "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding" in ass_content
        assert (
            f",1,8,0,3,{SafeZones9x16.SUBTITLE_MARGIN_LEFT},"
            f"{SafeZones9x16.SUBTITLE_MARGIN_RIGHT},{SafeZones9x16.SUBTITLE_MARGIN_V},1"
        ) in ass_content, (
            f"Estilo Default deve conter BorderStyle=1, Outline=8, Alignment=3, MarginL={SafeZones9x16.SUBTITLE_MARGIN_LEFT}, MarginR={SafeZones9x16.SUBTITLE_MARGIN_RIGHT} e MarginV={SafeZones9x16.SUBTITLE_MARGIN_V}"
        )
        niche_yellow_ass = hex_to_ass_color(ZuntoPalette.MASTER_YELLOW)  # &H0000D4FF&
        assert niche_yellow_ass in ass_content, f"Cor do texto do nicho {niche_yellow_ass} deve estar no cabeçalho ASS"
        assert "Dialogue: 0," in ass_content, "Eventos de diálogo devem estar presentes no arquivo ASS"


def test_studio_service_produce_encapsulates_studio_render_request(tmp_path):
    """Valida que StudioService.produce instancia e delega via StudioRenderRequest (D-04, COMP-03)."""
    eng = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    factory = sessionmaker(bind=eng, expire_on_commit=False)

    received_requests: list[StudioRenderRequest] = []

    class SpyRenderer:
        def render_from_request(self, request: StudioRenderRequest) -> tuple[Path, float]:
            received_requests.append(request)
            request.output_path.parent.mkdir(parents=True, exist_ok=True)
            request.output_path.write_bytes(b"SPY_OUTPUT_VIDEO")
            return request.output_path, 3.5

    spy_renderer = SpyRenderer()
    service = StudioService(
        voice_synthesizer=MockVoiceSynthesizer(min_duration=2.0, max_duration=2.0),
        avatar_animator=MockAvatarAnimator(width=240, height=240),
        renderer=spy_renderer,  # type: ignore
        storage=StorageManager(tmp_path),
    )

    with factory() as db:
        src = SourceVideo(url="https://www.tiktok.com/@creator/video/101", author="creator", score=90.0)
        db.add(src)
        db.flush()
        script = Script(
            source_video_id=src.id,
            hook="Hook de teste",
            script_text="Texto do script de teste para validar o DTO tipado StudioRenderRequest.",
            version=1,
        )
        db.add(script)
        db.commit()

        final_asset = service.produce(db=db, run_id="run-spy-dto", script=script)

        # 1. Validação da delegação ao DTO StudioRenderRequest
        assert len(received_requests) == 1
        req = received_requests[0]
        assert isinstance(req, StudioRenderRequest)
        assert req.run_id == "run-spy-dto"
        assert req.source_video_path.name == "source.mp4"
        assert req.avatar_video_path.name == "avatar.mp4"
        assert req.voice_audio_path.name == "narration.wav"
        assert req.ass_subtitle_path.name == "captions.ass"
        assert req.output_path.name == "final_reaction_9x16.mp4"
        assert req.voice_duration == 2.0
        assert req.avatar_config == service.avatar_config
        assert req.composition == service.composition

        # 2. Validação dos contratos e persistência atômica
        assert final_asset.asset_type == "final_video"
        assert final_asset.duration_seconds == 3.5
        assert src.status == "produced"

        assets = db.scalars(select(Asset).where(Asset.script_id == script.id)).all()
        assert len(assets) == 3
        types = {a.asset_type for a in assets}
        assert types == {"audio", "avatar", "final_video"}


def test_reaction_renderer_single_ass_layer_and_path_escape(tmp_path, monkeypatch):
    """Garante camada única de legenda e escape blindado de caminhos no FFmpeg (T-10-04, SUB-02)."""
    captured_commands = []

    original_run = subprocess.run

    def mock_run(cmd, *args, **kwargs):
        captured_commands.append(cmd)
        # Se for ffprobe de dimensões/duração, retorna dummy
        if cmd[0] == "ffprobe":
            return subprocess.CompletedProcess(args=cmd, returncode=0, stdout='{"streams":[{"width":1080,"height":1920}]}', stderr="")
        # Para ffmpeg, cria o arquivo de saída fake se aplicável
        out_file = Path(cmd[-1])
        out_file.parent.mkdir(parents=True, exist_ok=True)
        out_file.write_bytes(b"MOCKRENDER")
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", mock_run)
    monkeypatch.setattr(shutil, "which", lambda x: "/usr/bin/" + x)

    renderer = ReactionVideoRenderer(width=1080, height=1920)

    # Cria caminhos fictícios com caracteres especiais (dois pontos e barras)
    source_vid = tmp_path / "source.mp4"
    source_vid.write_bytes(b"DUMMY_SOURCE")
    avatar_vid = tmp_path / "avatar.mp4"
    avatar_vid.write_bytes(b"DUMMY_AVATAR")
    audio_file = tmp_path / "audio.wav"
    audio_file.write_bytes(b"DUMMY_AUDIO")
    ass_file = tmp_path / "captions_zunto.ass"
    ass_file.write_text("[Script Info]\nTitle: Test\n", encoding="utf-8")
    output_vid = tmp_path / "output.mp4"

    # Força duration positiva
    monkeypatch.setattr("viralpanel.studio.renderer.probe_duration", lambda p: 3.0)
    monkeypatch.setattr("viralpanel.studio.renderer.has_video_stream", lambda p: True)

    out, dur = renderer.render(
        source_video_path=source_vid,
        avatar_video_path=avatar_vid,
        voice_audio_path=audio_file,
        ass_subtitle_path=ass_file,
        output_path=output_vid,
    )

    assert out == output_vid
    assert dur == 3.0

    # Localizar a chamada principal do FFmpeg
    ffmpeg_cmds = [c for c in captured_commands if c[0] == "ffmpeg" and "-filter_complex" in c]
    assert len(ffmpeg_cmds) == 1, "Deve haver exatamente 1 execução de FFmpeg com filter_complex"

    cmd = ffmpeg_cmds[0]
    filter_idx = cmd.index("-filter_complex") + 1
    filter_complex_str = cmd[filter_idx]

    # Validar camada única: o filtro ass= deve aparecer exatamente UMA vez com fontsdir obrigatório
    assert filter_complex_str.count("ass='") == 1, (
        f"Filtro ass='...' deve ocorrer exatamente 1 vez, sem duplicação de legendas. Encontrado: {filter_complex_str}"
    )
    assert "[composed]ass='" in filter_complex_str and ":fontsdir='" in filter_complex_str and filter_complex_str.endswith("'[vout]"), (
        "Legendas devem ser aplicadas na camada final sobre [composed] com fontsdir explícito"
    )

    # Validar escape de caminhos: dois pontos devem ser escapados como \\:
    escaped_expected = str(ass_file.resolve()).replace("\\", "/").replace(":", "\\:")
    assert f"ass='{escaped_expected}':fontsdir='" in filter_complex_str, (
        f"Caminho do arquivo ASS e fontsdir devem ser rigidamente escapados. Esperado ass='{escaped_expected}':fontsdir='...'"
    )

    # Validar remoção do pad retangular branco (Cenário 3 da auditoria) e overlay em safe zone calibrada
    assert "color=white" not in filter_complex_str, (
        "Filtro pad retangular branco (color=white) deve ser completamente removido de filter_complex"
    )
    expected_overlay = (
        f"overlay={SafeZones9x16.AVATAR_MARGIN_LEFT}:{SafeZones9x16.AVATAR_MARGIN_TOP}:shortest=1"
    )
    assert expected_overlay in filter_complex_str, (
        f"Overlay do avatar deve estar posicionado na safe zone ({expected_overlay})"
    )


def test_empirical_reference_frame_ass_rendering(tmp_path):
    """Validação geométrica empírica: renderiza frame 1080x1920 com FFmpeg/libass e analisa pixels da legenda.

    Padrão do Zunto (12/12): texto todo na cor do nicho (amarelo #FFD400),
    borda preta 8, SEM caixa preta — os pixels escuros na zona são só o
    contorno do texto (~7% da zona), nunca um retângulo sólido.

    Metadados & Governança (D-01, SUB-01, Phase 13 Delegation):
    ----------------------------------------------------------
    - Demonstra que a posição efetiva da legenda depende de:
      * Alignment = 3 (alinhamento inferior direito, junto do avatar)
      * PlayResY = 1920 (espaço de coordenadas vertical)
      * FontSize = 58px
      * Outline = 8px (borda preta, BorderStyle=1, sem caixa)
      * MarginV = 260px (distância nominal a partir da base inferior)
    - Inspeciona empiricamente a ausência de caixa preta sólida e a presença
      de texto amarelo na região (Y ≈ 1520px a 1660px) sobre fundo contrastante magenta.
    - Delegação Formal: A comprovação visual definitiva perante as interfaces dinâmicas dos apps móveis
      (TikTok, Instagram Reels e YouTube Shorts) e variações de hard-subs de vídeos de terceiros
      fica formalmente delegada à inspeção audiovisual da Phase 13.
    """
    if shutil.which("ffmpeg") is None:
        pytest.skip("FFmpeg não disponível para teste empírico de renderização")

    # Verificar se o ffmpeg suporta o filtro ass
    proc_check = subprocess.run(["ffmpeg", "-filters"], capture_output=True, text=True)
    if "ass" not in proc_check.stdout:
        pytest.skip("FFmpeg sem suporte a libass (filtro ass ausente)")

    resolved_font = resolve_typography_font()
    ass_path = tmp_path / "reference_zunto.ass"
    job_cfg = SubtitleJobConfig(
        script_text="Você não sabia. Agora sabe.",
        total_duration=3.0,
        output_path=ass_path,
        margin_v=SafeZones9x16.SUBTITLE_MARGIN_V,
        box_padding=8,
        resolved_font=resolved_font,
    )
    generate_subtitles(job_cfg)
    assert ass_path.exists()

    escaped_ass = str(ass_path.resolve()).replace("\\", "/").replace(":", "\\:")
    escaped_fontsdir = str(resolved_font.fonts_dir).replace("\\", "/").replace(":", "\\:")
    raw_frame_path = tmp_path / "ref_frame_1080x1920.raw"

    # Renderiza 1 frame de referência 1080x1920 sobre fundo magenta (RGB: 255, 0, 255)
    render_cmd = [
        "ffmpeg",
        "-y",
        "-f", "lavfi",
        "-i", "color=c=magenta:s=1080x1920:d=0.1",
        "-vf", f"ass='{escaped_ass}':fontsdir='{escaped_fontsdir}'",
        "-vframes", "1",
        "-f", "rawvideo",
        "-pix_fmt", "rgb24",
        str(raw_frame_path),
    ]

    subprocess.run(render_cmd, check=True, capture_output=True)
    assert raw_frame_path.exists()

    raw_bytes = raw_frame_path.read_bytes()
    expected_size = 1080 * 1920 * 3  # 6.220.800 bytes
    assert len(raw_bytes) == expected_size, f"Tamanho do raw frame deve ser {expected_size} bytes"

    def get_pixel_rgb(x: int, y: int) -> tuple[int, int, int]:
        idx = (y * 1080 + x) * 3
        return raw_bytes[idx], raw_bytes[idx + 1], raw_bytes[idx + 2]

    # 1. Regiões fora da safe zone de legendas devem preservar o fundo magenta (R≈255, G≈0, B≈255)
    top_r, top_g, top_b = get_pixel_rgb(540, 500)
    assert top_r > 200 and top_g < 30 and top_b > 200, "Topo deve permanecer fundo magenta"

    bot_r, bot_g, bot_b = get_pixel_rgb(540, 1700)
    assert bot_r > 200 and bot_g < 30 and bot_b > 200, "Base inferior deve permanecer fundo magenta"

    # 2. Inspecionar empiricamente a ausência de caixa preta sólida na zona de
    # legendas (Y 1520..1660, X 40..720): os pixels escuros são só o contorno
    # do texto (~7% da zona); uma caixa sólida cobriria ~100% da zona.
    # O texto em si deve ser amarelo (cor do nicho), nunca branco.
    dark_pixels = 0
    yellow_pixels = 0
    white_pixels = 0
    zone_x1 = SafeZones9x16.WIDTH - SafeZones9x16.SUBTITLE_MARGIN_RIGHT  # 720
    for y in range(SafeZones9x16.SUBTITLE_Y_MIN, SafeZones9x16.SUBTITLE_Y_MAX + 1):
        for x in range(SafeZones9x16.SUBTITLE_MARGIN_LEFT, zone_x1 + 1):
            r, g, b = get_pixel_rgb(x, y)
            if r <= 40 and g <= 40 and b <= 40:
                dark_pixels += 1
            elif r > 180 and g > 140 and b < 90 and (r - b) > 100:
                yellow_pixels += 1
            elif r > 190 and g > 190 and b > 190:
                white_pixels += 1

    zone_area = (SafeZones9x16.SUBTITLE_Y_MAX - SafeZones9x16.SUBTITLE_Y_MIN + 1) * (zone_x1 - SafeZones9x16.SUBTITLE_MARGIN_LEFT + 1)
    assert dark_pixels > 1000, (
        f"O contorno preto do texto deve estar presente na faixa SafeZone Y {SafeZones9x16.SUBTITLE_Y_MIN}-{SafeZones9x16.SUBTITLE_Y_MAX}. Encontrados {dark_pixels} pixels escuros."
    )
    assert dark_pixels < zone_area * 0.25, (
        f"Sem caixa preta sólida: pixels escuros ({dark_pixels}) devem ser < 25% da zona ({zone_area}px). "
        "Uma caixa sólida cobriria ~100% da zona."
    )
    assert yellow_pixels > 1000, f"Texto amarelo (cor do nicho) deve estar presente na zona. Encontrados {yellow_pixels} pixels amarelos."
    assert white_pixels == 0, f"Não deve haver texto branco na zona (padrão 12/12 é todo amarelo). Encontrados {white_pixels} pixels brancos."


def test_avatar_reaction_overlay_pixel_transparency_and_no_white_box(tmp_path):
    """Renderiza composição real 1080x1920 sobre fundo magenta e valida transparência e anel amarelo per AVTR-01, AVTR-02 e BRND-01."""
    if shutil.which("ffmpeg") is None:
        pytest.skip("FFmpeg não disponível para teste empírico de composição")

    # 1. Gera áudio de narração mock e avatar com recorte circular em canal alfa
    voice_path = tmp_path / "voice_sample.wav"
    MockVoiceSynthesizer(min_duration=1.5, max_duration=2.0).synthesize("Você não sabia. Agora sabe.", voice_path)

    img_path = tmp_path / "creator_avatar.png"
    ensure_default_avatar_image(img_path)

    avatar_video_path = tmp_path / "avatar_circular.mp4"
    animator = AudioReactiveAvatarAnimator(default_avatar_image=img_path)
    animator.generate_avatar_video(voice_path, avatar_video_path)
    assert avatar_video_path.exists()

    # 2. Gera vídeo base com fundo magenta puro (#FF00FF / RGB: 255, 0, 255)
    source_video_path = tmp_path / "source_magenta.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f", "lavfi",
            "-i", "color=c=magenta:s=1080x1920:r=24:d=2.0",
            "-c:v", "libx264",
            "-pix_fmt", "yuv420p",
            str(source_video_path),
        ],
        check=True,
        capture_output=True,
    )

    # 3. Gera legenda ASS em safe zone
    ass_path = tmp_path / "subtitles_zunto.ass"
    job_cfg = SubtitleJobConfig(
        script_text="Você não sabia. Agora sabe.",
        total_duration=2.0,
        output_path=ass_path,
        margin_v=SafeZones9x16.SUBTITLE_MARGIN_V,
    )
    generate_subtitles(job_cfg)

    # 4. Executa composição com ReactionVideoRenderer
    final_output_path = tmp_path / "final_reaction_composed.mp4"
    renderer = ReactionVideoRenderer(width=1080, height=1920)
    out_file, duration = renderer.render(
        source_video_path=source_video_path,
        avatar_video_path=avatar_video_path,
        voice_audio_path=voice_path,
        ass_subtitle_path=ass_path,
        output_path=final_output_path,
    )
    assert out_file == final_output_path
    assert final_output_path.exists()

    # 5. Extrai o primeiro frame do vídeo composto em rawvideo rgb24 (1080x1920)
    raw_frame_path = tmp_path / "composed_frame_1080x1920.raw"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-i", str(final_output_path),
            "-vframes", "1",
            "-f", "rawvideo",
            "-pix_fmt", "rgb24",
            str(raw_frame_path),
        ],
        check=True,
        capture_output=True,
    )
    assert raw_frame_path.exists()

    raw_bytes = raw_frame_path.read_bytes()
    expected_size = 1080 * 1920 * 3  # 6.220.800 bytes
    assert len(raw_bytes) == expected_size, f"Tamanho do raw frame deve ser {expected_size} bytes"

    def get_pixel_rgb(x: int, y: int) -> tuple[int, int, int]:
        idx = (y * 1080 + x) * 3
        return raw_bytes[idx], raw_bytes[idx + 1], raw_bytes[idx + 2]

    # Amostragem no quadrante calibrado do avatar (X in [775, 940], Y in [1620, 1785], size=165):
    box_x0 = SafeZones9x16.AVATAR_MARGIN_LEFT  # 775
    box_y0 = SafeZones9x16.AVATAR_MARGIN_TOP  # 1620
    box_x1 = box_x0 + SafeZones9x16.AVATAR_SIZE  # 940
    box_y1 = box_y0 + SafeZones9x16.AVATAR_SIZE  # 1785
    cx = box_x0 + SafeZones9x16.AVATAR_SIZE // 2  # 809
    cy = box_y0 + SafeZones9x16.AVATAR_SIZE // 2  # 1492

    # a) Canto superior esquerdo do bounding box do avatar: DEVE ser magenta puro
    r, g, b = get_pixel_rgb(box_x0 + 10, box_y0 + 10)
    assert r > 200 and g < 30 and b > 200, (
        f"Canto superior esquerdo do avatar deve ser transparente (fundo magenta). Obtido: RGB({r}, {g}, {b})"
    )

    # b) Canto inferior externo da área do avatar: DEVE ser magenta puro (sem fundo opaco na onda sonora)
    r, g, b = get_pixel_rgb(box_x0 + 10, box_y1 - 10)
    assert r > 200 and g < 30 and b > 200, (
        f"Canto inferior externo do avatar deve ser transparente (fundo magenta). Obtido: RGB({r}, {g}, {b})"
    )

    # c) Ponto onde ficava a antiga moldura retangular no canto (box_x0, box_y0): NÃO deve ser branco puro
    r, g, b = get_pixel_rgb(box_x0, box_y0)
    assert not (r > 240 and g > 240 and b > 240), (
        f"Ponto ({box_x0}, {box_y0}) não deve ser branco puro. Obtido: RGB({r}, {g}, {b})"
    )
    assert r > 200 and g < 30 and b > 200, (
        f"Ponto ({box_x0}, {box_y0}) deve ser fundo magenta devido à transparência dos cantos. Obtido: RGB({r}, {g}, {b})"
    )

    # d) Continuidade do anel circular (#FFD400): amostragem em 4 pontos cardeais
    border_samples = [
        (cx, box_y0 + 2, "topo"),
        (cx, box_y1 - 3, "base"),
        (box_x0 + 2, cy, "lateral esquerda"),
        (box_x1 - 3, cy, "lateral direita"),
    ]
    for x, y, desc in border_samples:
        br, bg, bb = get_pixel_rgb(x, y)
        assert br > 210 and bg > 170 and bb < 70, (
            f"Anel amarelo (#FFD400) no {desc} ({x}, {y}) deve ter amarelo contínuo. Obtido: RGB({br}, {bg}, {bb})"
        )

    # e) Centro do avatar: NÃO deve ser magenta puro (exibe a figura do avatar)
    cr, cg, cb = get_pixel_rgb(cx, cy)
    assert not (cr > 200 and cg < 30 and cb > 200), (
        f"Centro do avatar não deve ser magenta puro. Obtido: RGB({cr}, {cg}, {cb})"
    )


def test_single_pass_composition_no_disk_fallback(tmp_path):
    """Garante que a composição single-pass não cria source_visual_bg.mp4 em disco (COMP-01, D-02)."""
    if shutil.which("ffmpeg") is None:
        pytest.skip("FFmpeg não disponível")

    # 1. Cria áudio de voz sintético
    voice_path = tmp_path / "voice_sample.wav"
    MockVoiceSynthesizer(min_duration=1.5, max_duration=2.0).synthesize("Teste single pass.", voice_path)

    # 2. Cria avatar circular sintético rápido
    avatar_video_path = tmp_path / "avatar_simple.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi",
            "-i", "color=c=yellow:s=240x240:r=24:d=1.5",
            "-c:v", "libx264",
            "-pix_fmt", "yuv420p",
            str(avatar_video_path),
        ],
        check=True,
        capture_output=True,
    )

    # 3. Legendas ASS
    ass_path = tmp_path / "subtitles.ass"
    job_cfg = SubtitleJobConfig(
        script_text="Teste single pass.",
        total_duration=1.5,
        output_path=ass_path,
        margin_v=SafeZones9x16.SUBTITLE_MARGIN_V,
    )
    generate_subtitles(job_cfg)

    # 4. Source video sem stream de vídeo (arquivo vazio de áudio / sem vídeo)
    source_video = tmp_path / "source_no_video.mp4"
    source_video.write_bytes(b"DUMMY_AUDIO_ONLY_NO_VIDEO")
    assert not has_video_stream(source_video)

    out_file = tmp_path / "output_single_pass.mp4"
    request = StudioRenderRequest(
        run_id="run-sp-1",
        source_video_path=source_video,
        avatar_video_path=avatar_video_path,
        voice_audio_path=voice_path,
        ass_subtitle_path=ass_path,
        output_path=out_file,
    )

    renderer = ReactionVideoRenderer()
    rendered_path, dur = renderer.render_from_request(request)

    assert rendered_path == out_file
    assert out_file.exists()
    assert dur >= 1.4

    # Assegurar explicitamente que nenhum arquivo source_visual_bg.mp4 foi criado em disco
    assert not (source_video.parent / "source_visual_bg.mp4").exists()
    assert not (tmp_path / "source_visual_bg.mp4").exists()


def test_reaction_renderer_output_specs_and_encoding_flags(tmp_path, monkeypatch):
    """Valida argumentos de codificação de alta fidelidade e mapeamento FFmpeg (COMP-02, D-03)."""
    captured_commands = []

    def mock_run(cmd, *args, **kwargs):
        captured_commands.append(cmd)
        if cmd[0] == "ffprobe":
            return subprocess.CompletedProcess(
                args=cmd, returncode=0, stdout='{"streams":[{"width":1080,"height":1920}]}', stderr=""
            )
        out_file = Path(cmd[-1])
        out_file.parent.mkdir(parents=True, exist_ok=True)
        out_file.write_bytes(b"MOCKRENDER")
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", mock_run)
    monkeypatch.setattr(shutil, "which", lambda x: "/usr/bin/" + x)

    source_vid = tmp_path / "source_audio.mp4"
    source_vid.write_bytes(b"NO_VIDEO")
    avatar_vid = tmp_path / "avatar.mp4"
    avatar_vid.write_bytes(b"AVATAR")
    audio_file = tmp_path / "audio.wav"
    audio_file.write_bytes(b"AUDIO")
    ass_file = tmp_path / "subs.ass"
    ass_file.write_text("[Script Info]\n", encoding="utf-8")
    output_vid = tmp_path / "output.mp4"

    monkeypatch.setattr("viralpanel.studio.renderer.probe_duration", lambda p: 2.5)
    monkeypatch.setattr("viralpanel.studio.renderer.has_video_stream", lambda p: False)

    req = StudioRenderRequest(
        run_id="run-enc-test",
        source_video_path=source_vid,
        avatar_video_path=avatar_vid,
        voice_audio_path=audio_file,
        ass_subtitle_path=ass_file,
        output_path=output_vid,
        composition=ReactionCompositionSpec(
            preset="veryfast",
            crf=20,
            pix_fmt="yuv420p",
            video_codec="libx264",
            audio_codec="aac",
            audio_bitrate="192k",
        ),
    )

    renderer = ReactionVideoRenderer()
    renderer.render_from_request(req)

    # Encontrar comando do ffmpeg com filter_complex
    ffmpeg_cmds = [c for c in captured_commands if c[0] == "ffmpeg" and "-filter_complex" in c]
    assert len(ffmpeg_cmds) == 1, "Deve haver exatamente 1 execução de FFmpeg"
    cmd = ffmpeg_cmds[0]

    # Flags de codificação obrigatórias
    assert "-preset" in cmd and cmd[cmd.index("-preset") + 1] == "veryfast"
    assert "-crf" in cmd and cmd[cmd.index("-crf") + 1] == "20"
    assert "-pix_fmt" in cmd and cmd[cmd.index("-pix_fmt") + 1] == "yuv420p"
    assert "-c:v" in cmd and cmd[cmd.index("-c:v") + 1] == "libx264"
    assert "-c:a" in cmd and cmd[cmd.index("-c:a") + 1] == "aac"
    assert "-b:a" in cmd and cmd[cmd.index("-b:a") + 1] == "192k"
    assert "-shortest" in cmd

    # Mapeamento audiovisual
    vout_idx = cmd.index("-map")
    assert cmd[vout_idx + 1] == "[vout]"
    a2_idx = cmd.index("-map", vout_idx + 2)
    assert cmd[a2_idx + 1] == "2:a"

    # lavfi inline quando has_video_stream é False
    assert "-f" in cmd and cmd[cmd.index("-f") + 1] == "lavfi"
    lavfi_input = cmd[cmd.index("-f") + 3]
    assert lavfi_input.startswith("color=c=#0f172a:s=1080x1920:r=24:d=2.5")


def test_karaoke_subtitles_rendered_pixel_inspection(tmp_path: Path):
    """Renderiza clipe com FFmpeg libass e comprova o padrão do Zunto (12/12): texto TODO amarelo (cor do nicho) em todos os instantes, contorno preto fino (sem caixa sólida) e nenhum texto branco. O karaokê palavra a palavra continua existindo como timing, mas sem distinção de cor — o vídeo não muda de cor entre palavra ativa e pausa."""
    if shutil.which("ffmpeg") is None:
        pytest.skip("FFmpeg não disponível para inspeção visual de legendas")

    proc_check = subprocess.run(["ffmpeg", "-filters"], capture_output=True, text=True)
    if "ass" not in proc_check.stdout:
        pytest.skip("FFmpeg sem suporte ao filtro libass (ass)")

    resolved_font = resolve_typography_font()
    ass_path = tmp_path / "karaoke_pixels.ass"
    job_cfg = SubtitleJobConfig(
        script_text="Você não sabia.",
        total_duration=2.0,
        output_path=ass_path,
        resolved_font=resolved_font,
        word_timestamps=[
            {"word": "Você", "start": 0.1, "end": 0.5, "duration": 0.4},
            {"word": "não", "start": 0.6, "end": 1.0, "duration": 0.4},
            {"word": "sabia.", "start": 1.4, "end": 1.9, "duration": 0.5},
        ],
    )
    generate_subtitles(job_cfg)
    assert ass_path.exists()

    escaped_ass = str(ass_path.resolve()).replace("\\", "/").replace(":", "\\:")
    escaped_fontsdir = str(resolved_font.fonts_dir).replace("\\", "/").replace(":", "\\:")
    clip_mp4 = tmp_path / "karaoke_clip.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f", "lavfi",
            "-i", "color=c=magenta:s=1080x1920:r=24:d=2.0",
            "-vf", f"ass='{escaped_ass}':fontsdir='{escaped_fontsdir}'",
            "-c:v", "libx264",
            "-pix_fmt", "yuv420p",
            "-r", "24",
            str(clip_mp4),
        ],
        check=True,
        capture_output=True,
        timeout=60,
    )
    assert clip_mp4.exists()

    def _inspect_frame(ts: float) -> dict:
        raw_path = tmp_path / f"frame_{ts:.1f}.raw"
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-ss", f"{ts:.2f}",
                "-i", str(clip_mp4),
                "-vframes", "1",
                "-f", "rawvideo",
                "-pix_fmt", "rgb24",
                str(raw_path),
            ],
            check=True,
            capture_output=True,
            timeout=30,
        )
        raw_bytes = raw_path.read_bytes()
        assert len(raw_bytes) == 1080 * 1920 * 3

        yellow_xs: list[int] = []
        yellow_count = 0
        dark_count = 0
        white_count = 0
        # Região Safe Zone calibrada das legendas (Y ~ 1520..1660, X ~ 40..720)
        zone_x1 = SafeZones9x16.WIDTH - SafeZones9x16.SUBTITLE_MARGIN_RIGHT  # 720
        for y in range(SafeZones9x16.SUBTITLE_Y_MIN, SafeZones9x16.SUBTITLE_Y_MAX + 1):
            for x in range(SafeZones9x16.SUBTITLE_MARGIN_LEFT, zone_x1 + 1):
                idx = (y * 1080 + x) * 3
                r, g, b = raw_bytes[idx], raw_bytes[idx + 1], raw_bytes[idx + 2]
                # Contorno preto do texto sobre magenta ~= (0, 0, 0); H.264 desloca alguns pontos
                if r <= 40 and g <= 40 and b <= 40:
                    dark_count += 1
                elif r > 180 and g > 140 and b < 90 and (r - b) > 100:
                    yellow_count += 1
                    yellow_xs.append(x)
                elif r > 190 and g > 190 and b > 190:
                    white_count += 1

        zone_area = (SafeZones9x16.SUBTITLE_Y_MAX - SafeZones9x16.SUBTITLE_Y_MIN + 1) * (zone_x1 - SafeZones9x16.SUBTITLE_MARGIN_LEFT + 1)
        return {
            "white_count": white_count,
            "yellow_count": yellow_count,
            "yellow_x_min": min(yellow_xs) if yellow_xs else None,
            "yellow_x_max": max(yellow_xs) if yellow_xs else None,
            "dark_count": dark_count,
            "zone_area": zone_area,
        }

    f_word1 = _inspect_frame(0.3)
    f_word2 = _inspect_frame(0.8)
    f_pause = _inspect_frame(1.2)
    f_word3 = _inspect_frame(1.6)

    # Padrão 12/12 em todos os instantes (palavra ativa, pausa e fim): texto
    # TODO amarelo, contorno preto fino (sem caixa sólida) e zero branco.
    for label, stats in [("t=0.3s", f_word1), ("t=0.8s", f_word2), ("t=1.2s(pausa)", f_pause), ("t=1.6s", f_word3)]:
        assert stats["dark_count"] > 1000, f"Contorno preto do texto ausente em {label}: {stats}"
        assert stats["dark_count"] < stats["zone_area"] * 0.25, f"Sem caixa preta sólida em {label}: {stats}"
        assert stats["yellow_count"] > 1000, f"Texto amarelo (cor do nicho) ausente em {label}: {stats}"
        assert stats["white_count"] == 0, f"Não deve haver texto branco em {label}: {stats}"

    # O texto inteiro fica visível o tempo todo (o karaokê é só timing):
    # o amarelo cobre as 3 palavras em todos os instantes, inclusive na pausa.
    for label, stats in [("t=0.3s", f_word1), ("t=0.8s", f_word2), ("t=1.2s(pausa)", f_pause), ("t=1.6s", f_word3)]:
        assert stats["yellow_x_min"] is not None and stats["yellow_x_max"] is not None
        assert stats["yellow_x_max"] - stats["yellow_x_min"] > 200, (
            f"Amarelo deve cobrir as 3 palavras em {label} (não só 1): {stats}"
        )
    assert abs(f_word1["yellow_count"] - f_pause["yellow_count"]) < 200, (
        f"Amarelo deve ser estável entre palavra ativa e pausa: {f_word1} vs {f_pause}"
    )


def _probe_filter_output_dimensions(width: int, height: int, scale_filter: str) -> tuple[int, int]:
    """Executa o filtro de escala em um frame lavfi real e extrai dimensões via showinfo."""
    proc = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"color=c=red:s={width}x{height}:d=0.1",
            "-vf",
            f"{scale_filter},showinfo",
            "-frames:v",
            "1",
            "-f",
            "null",
            "-",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    for line in proc.stderr.splitlines():
        if "showinfo" in line and "s:" in line:
            for token in line.split():
                if token.startswith("s:"):
                    w_str, h_str = token[2:].split("x")
                    return int(w_str), int(h_str)
    raise AssertionError(f"showinfo não retornou dimensões para {width}x{height}: {proc.stderr}")


def test_reaction_renderer_invokes_font_resolution_and_injects_fontsdir(tmp_path, monkeypatch):
    """ReactionVideoRenderer.render_from_request invoca resolve_typography_font e injeta :fontsdir."""
    from viralpanel.branding import ResolvedFont

    font_file = tmp_path / "custom_fonts" / "Montserrat-Bold.ttf"
    font_file.parent.mkdir(parents=True, exist_ok=True)
    font_file.write_bytes(b"DUMMY_TTF")
    resolved = ResolvedFont(
        font_path=font_file.resolve(),
        fonts_dir=font_file.parent.resolve(),
        font_name="Montserrat",
        variant="montserrat",
    )

    resolve_calls = 0

    def spy_resolve():
        nonlocal resolve_calls
        resolve_calls += 1
        return resolved

    captured_cmds: list[list[str]] = []

    def mock_run(cmd, *args, **kwargs):
        captured_cmds.append(cmd)
        if cmd[0] == "ffprobe":
            return subprocess.CompletedProcess(
                args=cmd, returncode=0, stdout='{"streams":[{"width":1280,"height":720}]}', stderr=""
            )
        out = Path(cmd[-1])
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"MP4")
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="", stderr="")

    monkeypatch.setattr("viralpanel.studio.renderer.resolve_typography_font", spy_resolve)
    monkeypatch.setattr(subprocess, "run", mock_run)
    monkeypatch.setattr(shutil, "which", lambda x: "/usr/bin/" + x)
    monkeypatch.setattr("viralpanel.studio.renderer.probe_duration", lambda p: 2.0)
    monkeypatch.setattr("viralpanel.studio.renderer.has_video_stream", lambda p: True)

    src = tmp_path / "src.mp4"
    src.write_bytes(b"SRC")
    avatar = tmp_path / "avatar.mp4"
    avatar.write_bytes(b"AVT")
    voice = tmp_path / "voice.wav"
    voice.write_bytes(b"WAV")
    ass = tmp_path / "subs.ass"
    ass.write_text("[Script Info]\n", encoding="utf-8")
    out = tmp_path / "out.mp4"

    req = StudioRenderRequest(
        run_id="run-fontsdir",
        source_video_path=src,
        avatar_video_path=avatar,
        voice_audio_path=voice,
        ass_subtitle_path=ass,
        output_path=out,
    )
    ReactionVideoRenderer().render_from_request(req)

    assert resolve_calls == 1
    ffmpeg_cmds = [c for c in captured_cmds if c[0] == "ffmpeg" and "-filter_complex" in c]
    assert len(ffmpeg_cmds) == 1
    fc = ffmpeg_cmds[0][ffmpeg_cmds[0].index("-filter_complex") + 1]
    escaped_fontsdir = str(resolved.fonts_dir).replace("\\", "/").replace(":", "\\:")
    assert f":fontsdir='{escaped_fontsdir}'[vout]" in fc


def test_build_reaction_filter_complex_enforces_fontsdir_fail_closed():
    """build_reaction_filter_complex rejeita fonts_dir None ou vazio com FontResolutionError."""
    spec = ReactionCompositionSpec()
    for bad_dir in (None, "", "   "):
        with pytest.raises(FontResolutionError, match="fonts_dir"):
            build_reaction_filter_complex(
                composition=spec,
                avatar_size=SafeZones9x16.AVATAR_SIZE,
                escaped_ass="C\\:/tmp/subs.ass",
                source_width=1280,
                source_height=720,
                has_video=True,
                fonts_dir=bad_dir,
            )


def test_aspect_ratio_boundary_0_75(tmp_path):
    """Testa fronteira AR=0.75: 0.749 e 0.750 (Portrait direto sem split), 0.751 (Square confinado com split)."""
    spec = ReactionCompositionSpec()
    fonts_dir = tmp_path

    # 0.749 -> Portrait
    assert classify_stage_strategy(749, 1000) == "portrait"
    fc_0749 = build_reaction_filter_complex(spec, 260, "sub.ass", 749, 1000, True, fonts_dir)
    assert "split=2" not in fc_0749
    assert "boxblur=" not in fc_0749
    assert ":fontsdir='" in fc_0749

    # 0.750 -> Portrait (fronteira inclusiva <= 0.75)
    assert classify_stage_strategy(750, 1000) == "portrait"
    fc_0750 = build_reaction_filter_complex(spec, 260, "sub.ass", 750, 1000, True, fonts_dir)
    assert "split=2" not in fc_0750
    assert "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1[bg]" in fc_0750

    # 0.751 -> Square/4:5 confinado com split + boxblur
    assert classify_stage_strategy(751, 1000) == "square"
    fc_0751 = build_reaction_filter_complex(spec, 260, "sub.ass", 751, 1000, True, fonts_dir)
    assert "split=2[raw_bg][raw_fg]" in fc_0751
    assert f"boxblur={SafeZones9x16.STAGE_BACKDROP_BLUR}" in fc_0751
    assert f"overlay=(W-w)/2:{SafeZones9x16.STAGE_FG_Y_TOP}[stage]" in fc_0751
    assert ":fontsdir='" in fc_0751

    if shutil.which("ffmpeg"):
        fg_clause = fc_0751.split("[raw_fg]")[-1].split("[fg]")[0]
        w, h = _probe_filter_output_dimensions(751, 1000, fg_clause)
        assert w % 2 == 0 and h % 2 == 0
        assert w <= 1080 and h <= 900


def test_aspect_ratio_boundary_1_20(tmp_path):
    """Testa fronteira AR=1.20 (1080x900): confinamento por altura (1.199), match exato (1.200) e largura (1.201)."""
    spec = ReactionCompositionSpec()
    fonts_dir = tmp_path

    for src_w, src_h in ((1199, 1000), (1200, 1000), (1201, 1000)):
        strategy, fg_w, fg_h = calculate_stage_foreground_dimensions(src_w, src_h)
        assert strategy == "square"
        assert fg_w % 2 == 0 and fg_h % 2 == 0
        assert fg_w <= 1080 and fg_h <= 900
        fc = build_reaction_filter_complex(spec, 260, "sub.ass", src_w, src_h, True, fonts_dir)
        assert f"overlay=(W-w)/2:{SafeZones9x16.STAGE_FG_Y_TOP}[stage]" in fc
        assert ":fontsdir='" in fc

    _, w_1199, h_1199 = calculate_stage_foreground_dimensions(1199, 1000)
    _, w_1200, h_1200 = calculate_stage_foreground_dimensions(1200, 1000)
    _, w_1201, h_1201 = calculate_stage_foreground_dimensions(1201, 1000)
    assert (w_1199, h_1199) == (1078, 900)
    assert (w_1200, h_1200) == (1080, 900)
    assert h_1201 < 900 and w_1201 <= 1080

    if shutil.which("ffmpeg"):
        for src_w, src_h in ((1199, 1000), (1200, 1000), (1201, 1000)):
            fc = build_reaction_filter_complex(spec, 260, "sub.ass", src_w, src_h, True, fonts_dir)
            fg_clause = fc.split("[raw_fg]")[-1].split("[fg]")[0]
            pw, ph = _probe_filter_output_dimensions(src_w, src_h, fg_clause)
            assert pw % 2 == 0 and ph % 2 == 0
            assert pw <= 1080 and ph <= 900
            if (src_w, src_h) == (1200, 1000):
                assert (pw, ph) == (1080, 900)


def test_aspect_ratio_boundary_1_25(tmp_path):
    """Testa fronteira AR=1.25: 1.249 (Square confinado) vs 1.250 e 1.251 (Landscape 100% largura + backdrop)."""
    spec = ReactionCompositionSpec()
    fonts_dir = tmp_path

    # 1.249 -> Square/híbrido confinado
    assert classify_stage_strategy(1249, 1000) == "square"
    fc_1249 = build_reaction_filter_complex(spec, 260, "sub.ass", 1249, 1000, True, fonts_dir)
    assert "min(1080,trunc(900*a/2)*2)" in fc_1249

    # 1.250 e 1.251 -> Landscape backdrop com escala direta 1080:-2:flags=lanczos
    for src_w, src_h in ((1250, 1000), (1251, 1000)):
        strategy, fg_w, fg_h = calculate_stage_foreground_dimensions(src_w, src_h)
        assert strategy == "landscape"
        assert fg_w == 1080
        assert fg_h % 2 == 0 and fg_h <= 864
        fc = build_reaction_filter_complex(spec, 260, "sub.ass", src_w, src_h, True, fonts_dir)
        assert "split=2[raw_bg][raw_fg]" in fc
        assert "[raw_fg]scale=1080:-2:flags=lanczos[fg]" in fc
        assert f"boxblur={SafeZones9x16.STAGE_BACKDROP_BLUR}" in fc
        assert f"eq=brightness={SafeZones9x16.STAGE_BACKDROP_BRIGHTNESS}:contrast={SafeZones9x16.STAGE_BACKDROP_CONTRAST}" in fc
        assert ":fontsdir='" in fc

    if shutil.which("ffmpeg"):
        for src_w, src_h in ((1249, 1000), (1250, 1000), (1251, 1000)):
            fc = build_reaction_filter_complex(spec, 260, "sub.ass", src_w, src_h, True, fonts_dir)
            fg_clause = fc.split("[raw_fg]")[-1].split("[fg]")[0]
            pw, ph = _probe_filter_output_dimensions(src_w, src_h, fg_clause)
            assert pw == 1080 and ph % 2 == 0 and ph <= 864


def test_build_reaction_filter_complex_lavfi(tmp_path):
    """Quando has_video=False, utiliza lavfi inline sem split e injeta :fontsdir."""
    spec = ReactionCompositionSpec()
    fc = build_reaction_filter_complex(spec, 260, "sub.ass", 1080, 1920, False, tmp_path)
    assert "split=2" not in fc
    assert "boxblur=" not in fc
    assert "[0:v]setsar=1[bg]" in fc
    assert "[bg][pip]overlay=775:1620" in fc
    assert ":fontsdir='" in fc


def test_reaction_renderer_renders_cinematic_backdrop_e2e(tmp_path):
    """Renderiza clipe 16:9 real de 8s comprovando 1080x1920, A/V válidos e que o
    enquadramento (zoom ~1.11x + pan a cada 3.5s) preserva as bordas do foreground:
    no centro do ciclo (t=4s, pan central) vermelho à esquerda e azul à direita
    seguem visíveis — o zoom corta ~10% nas bordas por instante, sem destruir o conteúdo."""
    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        pytest.skip("FFmpeg/ffprobe não disponíveis")

    # Cria vídeo 16:9 (1280x720) com faixa lateral esquerda vermelha, centro verde e faixa direita azul
    # Com o enquadramento antigo (sem zoom) as laterais nunca sumiam; com o zoom ~1.11x elas
    # perdem ~54px por lado no pan central, mas os pontos amostrados (X=20 e X=1060) seguem dentro.
    source_16x9 = tmp_path / "source_16x9.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=green:s=1280x720:r=24:d=8.0",
            "-vf",
            "drawbox=x=0:y=0:w=120:h=720:color=red:t=fill,drawbox=x=1160:y=0:w=120:h=720:color=blue:t=fill",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(source_16x9),
        ],
        check=True,
        capture_output=True,
        timeout=60,
    )

    voice_path = tmp_path / "voice.wav"
    MockVoiceSynthesizer(min_duration=8.0, max_duration=8.0).synthesize(
        "Você não sabia. Agora sabe.", voice_path
    )

    img_path = tmp_path / "avatar_src.png"
    ensure_default_avatar_image(img_path)
    avatar_path = tmp_path / "avatar.mp4"
    AudioReactiveAvatarAnimator(default_avatar_image=img_path).generate_avatar_video(
        voice_path, avatar_path
    )

    ass_path = tmp_path / "subs.ass"
    generate_subtitles(
        SubtitleJobConfig(
            script_text="Você não sabia. Agora sabe.",
            total_duration=8.0,
            output_path=ass_path,
            resolved_font=resolve_typography_font(),
        )
    )

    output_mp4 = tmp_path / "cinematic_output.mp4"
    req = StudioRenderRequest(
        run_id="run-cinematic-e2e",
        source_video_path=source_16x9,
        avatar_video_path=avatar_path,
        voice_audio_path=voice_path,
        ass_subtitle_path=ass_path,
        output_path=output_mp4,
        voice_duration=8.0,
    )

    out_path, dur = ReactionVideoRenderer().render_from_request(req)
    assert out_path == output_mp4 and output_mp4.exists()
    assert dur >= 7.8

    import json
    probe = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type,width,height,sample_aspect_ratio",
            "-of",
            "json",
            str(output_mp4),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    streams = json.loads(probe.stdout)["streams"]
    video_streams = [s for s in streams if s["codec_type"] == "video"]
    audio_streams = [s for s in streams if s["codec_type"] == "audio"]
    assert len(video_streams) == 1 and len(audio_streams) == 1
    assert (video_streams[0]["width"], video_streams[0]["height"]) == (1080, 1920)
    assert video_streams[0].get("sample_aspect_ratio") == "1:1"

    # Verifica em frame bruto (t=4.0s, pan central do ciclo de enquadramento) que as
    # bordas extremas do foreground 16:9 (Y=240..847 -> centro Y=540) preservam
    # vermelho à esquerda (X=20) e azul à direita (X=1060) apesar do zoom ~1.11x.
    raw_path = tmp_path / "e2e_frame.rgb"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-ss",
            "4.0",
            "-i",
            str(output_mp4),
            "-vframes",
            "1",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            str(raw_path),
        ],
        check=True,
        capture_output=True,
    )
    raw = raw_path.read_bytes()

    def px(x: int, y: int) -> tuple[int, int, int]:
        i = (y * 1080 + x) * 3
        return raw[i], raw[i + 1], raw[i + 2]

    left_r, left_g, left_b = px(20, 540)
    center_r, center_g, center_b = px(540, 540)
    right_r, right_g, right_b = px(1060, 540)
    assert left_r > 180 and left_g < 60, f"Borda esquerda do 16:9 foi cortada! RGB={left_r, left_g, left_b}"
    assert center_g > 100 and center_r < 60, f"Centro do 16:9 incorreto! RGB={center_r, center_g, center_b}"
    assert right_b > 180 and right_r < 60, f"Borda direita do 16:9 foi cortada! RGB={right_r, right_g, right_b}"


def test_build_reaction_filter_complex_applies_framing_cycle(tmp_path):
    """Regra 4: o palco passa por crop+scale (zoom ~1.11x, pan esquerda/centro/direita
    a cada 3.5s) antes do PIP e das legendas, nas três estratégias com vídeo."""
    for source_w, source_h in [(1280, 720), (720, 720), (720, 1280)]:
        spec = ReactionCompositionSpec()
        fc = build_reaction_filter_complex(spec, 260, "sub.ass", source_w, source_h, True, tmp_path)
        assert "crop=w='trunc(iw*0.9/2)*2'" in fc, f"crop de enquadramento ausente p/ {source_w}x{source_h}"
        assert "mod(floor(t/3.5),3)" in fc, f"ciclo de pan ausente p/ {source_w}x{source_h}"
        assert "[framed]" in fc
        assert "[framed][pip]overlay=775:1620" in fc
        assert "[stage][pip]" not in fc and "[bg][pip]" not in fc


def test_reaction_framing_changes_between_pan_positions(tmp_path):
    """Regra 4 (empírico): frames em t=1s (pan esquerda) e t=5s (pan central) diferem
    na faixa do foreground, enquanto frames dentro do mesmo pan (t=1s vs t=2s) são
    praticamente idênticos — o enquadramento muda a cada 3.5s, não a cada frame."""
    if shutil.which("ffmpeg") is None:
        pytest.skip("FFmpeg não disponível")

    source_16x9 = tmp_path / "source_16x9.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi",
            "-i", "color=c=green:s=1280x720:r=24:d=8.0",
            "-vf", "drawbox=x=0:y=0:w=120:h=720:color=red:t=fill,drawbox=x=1160:y=0:w=120:h=720:color=blue:t=fill",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", str(source_16x9),
        ],
        check=True, capture_output=True, timeout=60,
    )
    voice_path = tmp_path / "voice.wav"
    MockVoiceSynthesizer(min_duration=8.0, max_duration=8.0).synthesize(
        "Você não sabia. Agora sabe.", voice_path
    )
    img_path = tmp_path / "avatar_src.png"
    ensure_default_avatar_image(img_path)
    avatar_path = tmp_path / "avatar.mp4"
    AudioReactiveAvatarAnimator(default_avatar_image=img_path).generate_avatar_video(
        voice_path, avatar_path
    )
    ass_path = tmp_path / "subs.ass"
    generate_subtitles(
        SubtitleJobConfig(
            script_text="Você não sabia. Agora sabe.",
            total_duration=8.0,
            output_path=ass_path,
            resolved_font=resolve_typography_font(),
        )
    )
    output_mp4 = tmp_path / "framing_output.mp4"
    ReactionVideoRenderer().render_from_request(
        StudioRenderRequest(
            run_id="run-framing-e2e",
            source_video_path=source_16x9,
            avatar_video_path=avatar_path,
            voice_audio_path=voice_path,
            ass_subtitle_path=ass_path,
            output_path=output_mp4,
            voice_duration=8.0,
        )
    )
    assert output_mp4.exists()

    def extract_frame(t: float) -> bytes:
        raw_path = tmp_path / f"frame_{t}.rgb"
        subprocess.run(
            ["ffmpeg", "-y", "-ss", str(t), "-i", str(output_mp4),
             "-vframes", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", str(raw_path)],
            check=True, capture_output=True,
        )
        return raw_path.read_bytes()

    def band_diff(raw_a: bytes, raw_b: bytes) -> float:
        # Faixa do foreground (y 520..580, x 40..160): acima do PIP (y 1620..1785),
        # acima das legendas (y>=1520) — só o palco muda com o pan.
        total = 0
        count = 0
        for y in range(520, 581, 4):
            for x in range(40, 161, 4):
                idx = (y * 1080 + x) * 3
                for c in range(3):
                    total += abs(raw_a[idx + c] - raw_b[idx + c])
                    count += 1
        return total / max(count, 1)

    frame_1s = extract_frame(1.0)
    frame_2s = extract_frame(2.0)
    frame_5s = extract_frame(5.0)
    d_same = band_diff(frame_1s, frame_2s)
    d_cross = band_diff(frame_1s, frame_5s)
    assert d_cross > 20, f"Enquadramento não mudou entre pans: diff média={d_cross:.2f}"
    assert d_same < 5, f"Frames dentro do mesmo pan divergiram: diff média={d_same:.2f}"








# =============================================================================
# Layout full_avatar (perfil Zunto): nenhum frame do vídeo-fonte no vídeo final
# =============================================================================

def test_render_request_rejects_unknown_layout(tmp_path):
    with pytest.raises(ValueError, match="Layout de renderização desconhecido"):
        StudioRenderRequest(
            run_id="run-x",
            source_video_path=tmp_path / "source.mp4",
            avatar_video_path=tmp_path / "avatar.mp4",
            voice_audio_path=tmp_path / "narration.wav",
            ass_subtitle_path=tmp_path / "subs.ass",
            output_path=tmp_path / "out.mp4",
            layout="side_by_side",
        )


def test_build_full_avatar_filter_complex_has_no_source_video(tmp_path):
    filt = build_full_avatar_filter_complex(
        composition=ReactionCompositionSpec(),
        avatar_size=FULL_AVATAR_SIZE,
        escaped_ass="subs.ass",
        fonts_dir=tmp_path,
    )
    assert f"scale={FULL_AVATAR_SIZE}:{FULL_AVATAR_SIZE}" in filt
    assert "overlay=(W-w)/2:(H-h)/2-180" in filt
    assert "ass='subs.ass'" in filt
    assert "boxblur" not in filt
    assert "split" not in filt


def test_full_avatar_render_ignores_missing_source_video(tmp_path):
    audio_path, _ = MockVoiceSynthesizer(min_duration=1.5, max_duration=3.0).synthesize(
        "Uma vaca tem uma melhor amiga e produz menos leite longe dela.",
        tmp_path / "narration.wav",
    )
    avatar_path, _ = MockAvatarAnimator(width=240, height=240).generate_avatar_video(
        audio_path, tmp_path / "avatar.mp4"
    )
    cues = build_cues_from_script(
        "Uma vaca tem uma melhor amiga.",
        total_duration=2.0,
        max_words_per_cue=4,
    )
    ass_file = write_ass_subtitles(cues, tmp_path / "subs.ass")

    request = StudioRenderRequest(
        run_id="run-full-avatar",
        source_video_path=tmp_path / "nao-existe.mp4",
        avatar_video_path=avatar_path,
        voice_audio_path=audio_path,
        ass_subtitle_path=ass_file,
        output_path=tmp_path / "final_full_avatar.mp4",
        voice_duration=2.0,
        layout="full_avatar",
    )
    out, dur = ReactionVideoRenderer().render_from_request(request)

    assert out.exists()
    assert dur >= 1.4
    width, height = probe_video_dimensions(out)
    assert (width, height) == (1080, 1920)


def test_full_avatar_render_command_has_no_source_input(tmp_path, monkeypatch):
    captured_commands: list = []
    original_run = subprocess.run

    def mock_run(cmd, *args, **kwargs):
        captured_commands.append(cmd)
        if cmd[0] == "ffprobe":
            return subprocess.CompletedProcess(args=cmd, returncode=0, stdout='{"streams":[{"width":1080,"height":1920}]}', stderr="")
        out_file = Path(cmd[-1])
        out_file.parent.mkdir(parents=True, exist_ok=True)
        out_file.write_bytes(b"MOCKRENDER")
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", mock_run)
    monkeypatch.setattr(shutil, "which", lambda x: "/usr/bin/" + x)
    monkeypatch.setattr("viralpanel.studio.renderer.probe_duration", lambda p: 3.0)

    source_vid = tmp_path / "source.mp4"
    source_vid.write_bytes(b"DUMMY_SOURCE")
    request = StudioRenderRequest(
        run_id="run-full-avatar-cmd",
        source_video_path=source_vid,
        avatar_video_path=tmp_path / "avatar.mp4",
        voice_audio_path=tmp_path / "audio.wav",
        ass_subtitle_path=tmp_path / "subs.ass",
        output_path=tmp_path / "output.mp4",
        voice_duration=3.0,
        layout="full_avatar",
    )
    out, dur = ReactionVideoRenderer().render_from_request(request)
    assert out == tmp_path / "output.mp4"

    ffmpeg_cmds = [c for c in captured_commands if c[0] == "ffmpeg" and "-filter_complex" in c]
    assert len(ffmpeg_cmds) == 1
    cmd_text = " ".join(ffmpeg_cmds[0])
    assert "source.mp4" not in cmd_text
    assert "color=c=#0A0A0A" in cmd_text


def test_studio_service_produce_passes_full_avatar_layout(tmp_path):
    eng = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    factory = sessionmaker(bind=eng, expire_on_commit=False)

    received_requests: list[StudioRenderRequest] = []

    class SpyRenderer:
        def render_from_request(self, request: StudioRenderRequest) -> tuple[Path, float]:
            received_requests.append(request)
            request.output_path.parent.mkdir(parents=True, exist_ok=True)
            request.output_path.write_bytes(b"SPY_OUTPUT_VIDEO")
            return request.output_path, 3.5

    service = StudioService(
        voice_synthesizer=MockVoiceSynthesizer(min_duration=2.0, max_duration=2.0),
        avatar_animator=MockAvatarAnimator(width=240, height=240),
        renderer=SpyRenderer(),  # type: ignore
        storage=StorageManager(tmp_path),
        layout="full_avatar",
    )

    with factory() as db:
        src = SourceVideo(url="https://www.tiktok.com/@creator/video/102", author="creator", score=90.0)
        db.add(src)
        db.flush()
        script = Script(
            source_video_id=src.id,
            hook="Hook de teste",
            script_text="Texto do script de teste para validar o layout full_avatar.",
            version=1,
        )
        db.add(script)
        db.commit()

        final_asset = service.produce(db=db, run_id="run-spy-full-avatar", script=script)

        assert len(received_requests) == 1
        assert received_requests[0].layout == "full_avatar"
        assert final_asset.asset_type == "final_video"


# ---------------------------------------------------------------------------
# Layout fallback: reaction (referência) com full_avatar só quando não há cenas
# ---------------------------------------------------------------------------
def _make_spy_service(tmp_path, **service_kwargs):
    received_requests: list[StudioRenderRequest] = []

    class SpyRenderer:
        def render_from_request(self, request: StudioRenderRequest) -> tuple[Path, float]:
            received_requests.append(request)
            request.output_path.parent.mkdir(parents=True, exist_ok=True)
            request.output_path.write_bytes(b"SPY_OUTPUT_VIDEO")
            return request.output_path, 3.5

    service = StudioService(
        voice_synthesizer=MockVoiceSynthesizer(min_duration=2.0, max_duration=2.0),
        avatar_animator=MockAvatarAnimator(width=240, height=240),
        renderer=SpyRenderer(),  # type: ignore
        storage=StorageManager(tmp_path),
        **service_kwargs,
    )
    return service, received_requests


def _setup_script_db(tmp_path):
    eng = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    factory = sessionmaker(bind=eng, expire_on_commit=False)
    with factory() as db:
        src = SourceVideo(url="https://www.tiktok.com/@creator/video/103", author="creator", score=90.0)
        db.add(src)
        db.flush()
        script = Script(
            source_video_id=src.id,
            hook="Hook de teste",
            script_text="Texto do script de teste para validar o fallback de layout.",
            version=1,
        )
        db.add(script)
        db.commit()
        return factory, script.id


def test_studio_service_produce_falls_back_to_full_avatar_without_source_video(tmp_path):
    """Sem vídeo-fonte real e com fallback configurado, produce usa full_avatar."""
    service, received_requests = _make_spy_service(
        tmp_path, layout="reaction", layout_fallback="full_avatar"
    )
    factory, script_id = _setup_script_db(tmp_path)

    with factory() as db:
        script = db.get(Script, script_id)
        final_asset = service.produce(db=db, run_id="run-fallback", script=script)

    assert len(received_requests) == 1
    assert received_requests[0].layout == "full_avatar"
    assert final_asset.asset_type == "final_video"


def test_studio_service_produce_keeps_reaction_with_real_source_video(tmp_path):
    """Com vídeo-fonte real no run, produce mantém o layout reaction."""
    run_id = "run-with-source"
    source_dir = tmp_path / "runs" / run_id / "source"
    source_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=#334155:s=360x640:r=24:d=2",
            "-f", "lavfi", "-i", "sine=frequency=220:duration=2",
            "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
            str(source_dir / "source.mp4"),
        ],
        check=True,
        capture_output=True,
        timeout=60,
    )

    service, received_requests = _make_spy_service(
        tmp_path, layout="reaction", layout_fallback="full_avatar"
    )
    factory, script_id = _setup_script_db(tmp_path)

    with factory() as db:
        script = db.get(Script, script_id)
        service.produce(db=db, run_id=run_id, script=script)

    assert len(received_requests) == 1
    assert received_requests[0].layout == "reaction"
    assert received_requests[0].source_video_path.name == "source.mp4"


def test_studio_service_produce_without_fallback_keeps_reaction_placeholder(tmp_path):
    """Sem fallback configurado, o comportamento antigo é mantido: reaction com
    vídeo-fonte placeholder gerado."""
    service, received_requests = _make_spy_service(tmp_path, layout="reaction")
    factory, script_id = _setup_script_db(tmp_path)

    with factory() as db:
        script = db.get(Script, script_id)
        service.produce(db=db, run_id="run-no-fallback", script=script)

    assert len(received_requests) == 1
    assert received_requests[0].layout == "reaction"


def test_studio_service_produce_passes_hook_and_cta_to_render_request(tmp_path):
    """Padrão v8 da abelha: produce NÃO repassa gancho (script.hook) nem CTA
    (metadata cta) ao render — sem overlay de gancho/CTA no topo; gancho e CTA
    vivem na legenda. O overlay continua disponível via render explícito."""
    eng = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    factory = sessionmaker(bind=eng, expire_on_commit=False)

    received_requests: list[StudioRenderRequest] = []

    class SpyRenderer:
        def render_from_request(self, request: StudioRenderRequest) -> tuple[Path, float]:
            received_requests.append(request)
            request.output_path.parent.mkdir(parents=True, exist_ok=True)
            request.output_path.write_bytes(b"SPY_OUTPUT_VIDEO")
            return request.output_path, 3.5

    service = StudioService(
        voice_synthesizer=MockVoiceSynthesizer(min_duration=2.0, max_duration=2.0),
        avatar_animator=MockAvatarAnimator(width=240, height=240),
        renderer=SpyRenderer(),  # type: ignore
        storage=StorageManager(tmp_path),
    )

    with factory() as db:
        src = SourceVideo(url="https://www.tiktok.com/@creator/video/102", author="creator", score=90.0)
        db.add(src)
        db.flush()
        script = Script(
            source_video_id=src.id,
            hook="Você sabia que abelhas reconhecem rostos?",
            script_text="Você sabia que abelhas reconhecem rostos? E você, reconheceria a mesma abelha?",
            metadata_json={"cta": "E você, reconheceria a mesma abelha?"},
            version=1,
        )
        db.add(script)
        db.commit()

        service.produce(db=db, run_id="run-spy-hook-cta", script=script)

        assert len(received_requests) == 1
        req = received_requests[0]
        assert req.hook_text is None
        assert req.cta_text is None


def test_render_request_with_hook_and_cta_renders_successfully(tmp_path):
    """Regra Coragem: render real com gancho/CTA completa e não deixa ASS temporário para trás."""
    eng = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    factory = sessionmaker(bind=eng, expire_on_commit=False)

    service = StudioService(
        voice_synthesizer=MockVoiceSynthesizer(min_duration=2.0, max_duration=3.0),
        avatar_animator=MockAvatarAnimator(width=240, height=240),
        storage=StorageManager(tmp_path),
    )

    with factory() as db:
        src = SourceVideo(url="https://www.tiktok.com/@creator/video/103", author="creator", score=95.0)
        db.add(src)
        db.flush()
        script = Script(
            source_video_id=src.id,
            hook="Você sabia que abelhas reconhecem rostos?",
            script_text="Você sabia que abelhas reconhecem rostos? Cientistas provaram. E você, reconheceria a mesma abelha?",
            metadata_json={"cta": "E você, reconheceria a mesma abelha?"},
            version=1,
        )
        db.add(script)
        db.commit()

        final_asset = service.produce(db=db, run_id="run-hook-cta", script=script)
        assert final_asset.asset_type == "final_video"
        assert final_asset.duration_seconds and final_asset.duration_seconds >= 1.4
        out_path = tmp_path / "runs" / "run-hook-cta" / "assets" / "final_reaction_9x16.mp4"
        assert out_path.exists()
        width, height = probe_video_dimensions(out_path)
        assert (width, height) == (1080, 1920)
        leftovers = list((tmp_path / "runs" / "run-hook-cta" / "assets").glob(".overlay-*.ass"))
        assert leftovers == []
