from __future__ import annotations

from dataclasses import dataclass, field
import json
import logging
from pathlib import Path
import shutil
import subprocess
from typing import TYPE_CHECKING, Literal
import uuid

from viralpanel.branding import (
    FontResolutionError,
    SafeZones9x16,
    ZuntoPalette,
    resolve_typography_font,
)
from viralpanel.studio.voice import probe_duration

if TYPE_CHECKING:
    from viralpanel.studio.avatar import AvatarConfig

logger = logging.getLogger(__name__)

# Tamanho do avatar no layout full_avatar: ocupa o centro da tela (y 340–1220),
# acima da base da zona de legendas (y 1466–1570, SafeZones9x16) — a legenda
# é desenhada por cima do vídeo composto, sobre a parte inferior do avatar.
FULL_AVATAR_SIZE: int = 880

# Regra Zunto (2026-12-11): trocar o enquadramento a cada 3–4 segundos.
# O palco é recortado com zoom e o recorte alterna esquerda/centro/direita a
# cada FRAMING_INTERVAL_SECONDS, antes do PIP e das legendas (que ficam fixos).
# O recorte mantém 90% do quadro (972x1728, exatos 9:16) para o scale de volta
# não introduzir SAR diferente de 1:1.
FRAMING_INTERVAL_SECONDS: float = 3.5
FRAMING_CROP_FRACTION: float = 0.9


def build_framing_filter(
    composition: ReactionCompositionSpec, input_label: str = "stage"
) -> str:
    """Crop + scale que muda o enquadramento do palco a cada intervalo.

    Zoom de 1/FRAMING_CROP_FRACTION (~1.11x) com pan esquerda/centro/direita
    ciclando a cada FRAMING_INTERVAL_SECONDS (expressão sobre o timestamp `t`
    do frame). Entrada: stream do palco (``input_label``); saída: [framed] 1080x1920.
    """
    target_w = composition.target_width
    target_h = composition.target_height
    interval = FRAMING_INTERVAL_SECONDS
    frac = FRAMING_CROP_FRACTION
    return (
        f"[{input_label}]"
        f"crop=w='trunc(iw*{frac}/2)*2':h='trunc(ih*{frac}/2)*2':"
        f"x='(iw-ow)*mod(floor(t/{interval}),3)/2':y='(ih-oh)/2',"
        f"scale={target_w}:{target_h}[framed];"
    )


@dataclass(frozen=True)
class ReactionCompositionSpec:
    """Especificações técnicas da composição FFmpeg."""

    target_width: int = SafeZones9x16.WIDTH
    target_height: int = SafeZones9x16.HEIGHT
    fps: int = 24
    video_codec: str = "libx264"
    preset: str = "veryfast"
    crf: int = 20
    pix_fmt: str = "yuv420p"
    audio_codec: str = "aac"
    audio_bitrate: str = "192k"
    single_pass: bool = True
    timeout_seconds: int = 180


@dataclass(frozen=True)
class StudioRenderRequest:
    """Insumos estruturados para renderização de vídeo 9:16.

    layout "reaction": vídeo-fonte no meio da tela + avatar pequeno no canto.
    layout "full_avatar": nenhum frame do vídeo-fonte entra no vídeo final —
    fundo preto da marca + avatar grande centralizado + legendas.
    """

    run_id: str | uuid.UUID
    source_video_path: Path
    avatar_video_path: Path
    voice_audio_path: Path
    ass_subtitle_path: Path
    output_path: Path
    voice_duration: float | None = None
    avatar_config: AvatarConfig | None = None
    composition: ReactionCompositionSpec = field(default_factory=ReactionCompositionSpec)
    layout: str = "reaction"
    # PADRÃO v8 DA ABELHA (11/12): gancho/CTA em overlay no topo são opt-in
    # explícito — o caminho padrão de produção NÃO os usa (a legenda embaixo
    # carrega o gancho desde o primeiro cartão e o CTA é o cartão final).
    # None = sem overlay.
    hook_text: str | None = None
    cta_text: str | None = None

    def __post_init__(self) -> None:
        if self.layout not in ("reaction", "full_avatar"):
            raise ValueError(f"Layout de renderização desconhecido: {self.layout!r}")
        for field_name in (
            "source_video_path",
            "avatar_video_path",
            "voice_audio_path",
            "ass_subtitle_path",
            "output_path",
        ):
            val = getattr(self, field_name)
            if val is not None and not isinstance(val, Path):
                object.__setattr__(self, field_name, Path(val))


def _augment_ass_with_overlays(
    ass_path: Path,
    hook_text: str | None,
    cta_text: str | None,
    total_duration: float,
    output_dir: Path,
) -> Path:
    """Devolve o caminho do ASS com os eventos de gancho/CTA (Overlay).

    Sem gancho nem CTA, devolve o próprio ``ass_path``. Caso contrário, grava
    uma cópia aumentada num arquivo temporário em ``output_dir`` (o chamador
    remove o arquivo após o render).
    """
    from viralpanel.studio.subtitles import add_overlay_events

    if not hook_text and not cta_text:
        return Path(ass_path)
    ass_text = Path(ass_path).read_text(encoding="utf-8")
    augmented = add_overlay_events(ass_text, hook_text, cta_text, total_duration)
    if augmented == ass_text:
        return Path(ass_path)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    tmp_path = output_dir / f".overlay-{uuid.uuid4().hex}.ass"
    tmp_path.write_text(augmented, encoding="utf-8")
    return tmp_path


def probe_video_dimensions(video_path: Path) -> tuple[int, int]:
    """Retorna (width, height) do vídeo via ffprobe."""
    if not video_path.exists() or shutil.which("ffprobe") is None:
        return (1080, 1920)
    proc = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height",
            "-of",
            "json",
            str(video_path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    data = json.loads(proc.stdout or "{}")
    streams = data.get("streams") or [{}]
    return int(streams[0].get("width", 1080)), int(streams[0].get("height", 1920))


def has_video_stream(media_path: Path) -> bool:
    """Verifica se o arquivo contém ao menos uma stream de vídeo."""
    if not media_path.exists() or shutil.which("ffprobe") is None:
        return False
    try:
        proc = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v",
                "-show_entries",
                "stream=codec_type",
                "-of",
                "csv=p=0",
                str(media_path),
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        return "video" in proc.stdout.lower()
    except Exception:
        return False


def classify_stage_strategy(
    source_width: int,
    source_height: int,
) -> Literal["landscape", "square", "portrait"]:
    """Classifica deterministicamente a estratégia de composição conforme o Aspect Ratio."""
    if source_width <= 0 or source_height <= 0:
        raise ValueError(
            f"Dimensões da fonte devem ser positivas: {source_width}x{source_height}"
        )
    ar = source_width / source_height
    if ar >= 1.25:
        return "landscape"
    if ar <= 0.75:
        return "portrait"
    return "square"


def calculate_stage_foreground_dimensions(
    source_width: int,
    source_height: int,
    target_width: int = SafeZones9x16.WIDTH,
    target_height: int = SafeZones9x16.HEIGHT,
    max_square_height: int = SafeZones9x16.STAGE_FG_MAX_H,
) -> tuple[Literal["landscape", "square", "portrait"], int, int]:
    """Calcula estratégia e dimensões pares do foreground para o stage 9:16."""
    strategy = classify_stage_strategy(source_width, source_height)
    ar = source_width / source_height

    if strategy == "landscape":
        fg_h = max(2, int(round(target_width / ar / 2) * 2))
        return strategy, target_width, fg_h

    if strategy == "portrait":
        return strategy, target_width, target_height

    # Square / 4:5 / 5:4 (0.75 < AR < 1.25) confinado em target_width x max_square_height
    if ar <= (target_width / max_square_height):
        fg_h = min(max_square_height, max(2, int((target_width / ar) // 2) * 2))
        fg_w = min(target_width, max(2, int((fg_h * ar) // 2) * 2))
    else:
        fg_h = min(max_square_height, max(2, int((target_width / ar) // 2) * 2))
        fg_w = min(target_width, max(2, int((fg_h * ar) // 2) * 2))
    return strategy, fg_w, fg_h


def build_reaction_filter_complex(
    composition: ReactionCompositionSpec,
    avatar_size: int,
    escaped_ass: str,
    source_width: int,
    source_height: int,
    has_video: bool,
    fonts_dir: Path | str | None,
    avatar_x: str | int | None = None,
    avatar_y: str | int | None = None,
) -> str:
    """Constrói grafo de filtros FFmpeg single-pass adaptativo com fontsdir obrigatório (fail-closed).

    ``avatar_x``/``avatar_y`` posicionam o PIP do avatar (B2: por nicho);
    sem eles, vale o padrão v8 da abelha (x=678, y=1361).
    """
    if fonts_dir is None or not str(fonts_dir).strip():
        raise FontResolutionError(
            "O diretório de fontes fonts_dir é obrigatório para renderização e não pode ser omitido."
        )

    escaped_fontsdir = (
        str(Path(fonts_dir).resolve()).replace("\\", "/").replace(":", "\\:")
    )
    target_w = composition.target_width
    target_h = composition.target_height

    avatar_filter = (
        f"[1:v]scale={avatar_size}:{avatar_size}:force_original_aspect_ratio=decrease:flags=lanczos,format=rgba[pip];"
    )
    avatar_x_expr = avatar_x if avatar_x is not None else SafeZones9x16.AVATAR_MARGIN_LEFT
    avatar_y_expr = avatar_y if avatar_y is not None else SafeZones9x16.AVATAR_MARGIN_TOP
    overlay_pip = (
        f"overlay={avatar_x_expr}:"
        f"{avatar_y_expr}:"
        f"shortest=1:format=yuv420:alpha=straight[composed];"
    )
    ass_filter = f"[composed]ass='{escaped_ass}':fontsdir='{escaped_fontsdir}'[vout]"

    if not has_video:
        return f"[0:v]setsar=1[bg];{avatar_filter}[bg][pip]{overlay_pip}{ass_filter}"

    strategy = classify_stage_strategy(source_width, source_height)

    if strategy == "landscape":
        return (
            f"[0:v]split=2[raw_bg][raw_fg];"
            f"[raw_bg]scale={target_w}:{target_h}:force_original_aspect_ratio=increase,"
            f"crop={target_w}:{target_h},"
            f"boxblur={SafeZones9x16.STAGE_BACKDROP_BLUR},"
            f"eq=brightness={SafeZones9x16.STAGE_BACKDROP_BRIGHTNESS}:contrast={SafeZones9x16.STAGE_BACKDROP_CONTRAST},"
            f"setsar=1[bg];"
            f"[raw_fg]scale={target_w}:-2:flags=lanczos[fg];"
            f"[bg][fg]overlay=(W-w)/2:{SafeZones9x16.STAGE_FG_Y_TOP}[stage];"
            f"{build_framing_filter(composition, 'stage')}"
            f"{avatar_filter}"
            f"[framed][pip]{overlay_pip}"
            f"{ass_filter}"
        )

    if strategy == "square":
        max_h = SafeZones9x16.STAGE_FG_MAX_H
        return (
            f"[0:v]split=2[raw_bg][raw_fg];"
            f"[raw_bg]scale={target_w}:{target_h}:force_original_aspect_ratio=increase,"
            f"crop={target_w}:{target_h},"
            f"boxblur={SafeZones9x16.STAGE_BACKDROP_BLUR},"
            f"eq=brightness={SafeZones9x16.STAGE_BACKDROP_BRIGHTNESS}:contrast={SafeZones9x16.STAGE_BACKDROP_CONTRAST},"
            f"setsar=1[bg];"
            f"[raw_fg]scale=w='min({target_w},trunc({max_h}*a/2)*2)':"
            f"h='min({max_h},trunc({target_w}/a/2)*2)':"
            f"force_original_aspect_ratio=decrease:force_divisible_by=2:flags=lanczos[fg];"
            f"[bg][fg]overlay=(W-w)/2:{SafeZones9x16.STAGE_FG_Y_TOP}[stage];"
            f"{build_framing_filter(composition, 'stage')}"
            f"{avatar_filter}"
            f"[framed][pip]{overlay_pip}"
            f"{ass_filter}"
        )

    # Portrait nativo (AR <= 0.75): preenchimento vertical direto (com possível crop de enquadramento)
    return (
        f"[0:v]scale={target_w}:{target_h}:force_original_aspect_ratio=increase,"
        f"crop={target_w}:{target_h},setsar=1[bg];"
        f"{build_framing_filter(composition, 'bg')}"
        f"{avatar_filter}"
        f"[framed][pip]{overlay_pip}"
        f"{ass_filter}"
    )


def build_full_avatar_filter_complex(
    composition: ReactionCompositionSpec,
    avatar_size: int,
    escaped_ass: str,
    fonts_dir: Path | str | None,
) -> str:
    """Grafo de filtros FFmpeg do layout full_avatar.

    Entrada [0:v] é o fundo preto da marca (lavfi color); entrada [1:v] é o vídeo
    do avatar. Nenhum frame do vídeo-fonte entra na composição — o vídeo final
    contém apenas o mascote Zunto, as legendas e o fundo da marca.
    """
    if fonts_dir is None or not str(fonts_dir).strip():
        raise FontResolutionError(
            "O diretório de fontes fonts_dir é obrigatório para renderização e não pode ser omitido."
        )

    escaped_fontsdir = (
        str(Path(fonts_dir).resolve()).replace("\\", "/").replace(":", "\\:")
    )
    return (
        f"[0:v]setsar=1[bg];"
        f"[1:v]scale={avatar_size}:{avatar_size}:force_original_aspect_ratio=decrease:flags=lanczos,format=rgba[avatar];"
        f"[bg][avatar]overlay=(W-w)/2:(H-h)/2-180:shortest=1:format=yuv420:alpha=straight[composed];"
        f"[composed]ass='{escaped_ass}':fontsdir='{escaped_fontsdir}'[vout]"
    )


class ReactionVideoRenderer:
    """Compõe vídeo vertical 9:16 (1080x1920) com avatar e legendas ASS.

    Layout "reaction": vídeo base + avatar em PIP. Layout "full_avatar": fundo
    preto da marca + avatar grande centralizado, sem nenhum frame do vídeo-fonte.
    """

    def __init__(
        self,
        width: int = SafeZones9x16.WIDTH,
        height: int = SafeZones9x16.HEIGHT,
        avatar_size: int = SafeZones9x16.AVATAR_SIZE,
        preset: str = "veryfast",
        crf: int = 20,
        timeout_seconds: int = 180,
    ):
        self.width = width
        self.height = height
        self.avatar_size = avatar_size
        self.preset = preset
        self.crf = crf
        self.timeout_seconds = timeout_seconds

    def render_from_request(self, request: StudioRenderRequest) -> tuple[Path, float]:
        """Executa renderização FFmpeg em passagem única a partir de StudioRenderRequest."""
        request.output_path.parent.mkdir(parents=True, exist_ok=True)
        duration = (
            max(request.voice_duration, 1.5)
            if request.voice_duration and request.voice_duration > 0
            else max(probe_duration(request.voice_audio_path), 1.5)
        )

        if shutil.which("ffmpeg") is None:
            request.output_path.write_bytes(b"MOCKFINALMP4")
            return request.output_path, duration

        composition = request.composition
        resolved_font = resolve_typography_font()

        # Padrão v8 da abelha: overlay de gancho/CTA só quando explicitamente
        # pedido no request (o caminho padrão de produção não passa hook/cta).
        # Sem gancho nem CTA, usa o ASS original.
        tmp_ass_path: Path | None = None
        effective_ass_path = request.ass_subtitle_path
        if request.hook_text or request.cta_text:
            tmp_ass_path = _augment_ass_with_overlays(
                request.ass_subtitle_path,
                request.hook_text,
                request.cta_text,
                duration,
                request.output_path.parent,
            )
            effective_ass_path = tmp_ass_path

        # Escapa o caminho do arquivo ASS para o filtro do FFmpeg
        escaped_ass = str(effective_ass_path.resolve()).replace("\\", "/").replace(":", "\\:")

        if request.layout == "full_avatar":
            # Layout full_avatar (perfil Zunto): o vídeo-fonte NÃO é usado — nem
            # lido, nem probado. Fundo preto da marca + avatar grande centralizado.
            source_inputs = [
                "-f",
                "lavfi",
                "-i",
                f"color=c={ZuntoPalette.DEEP_BLACK}:s={composition.target_width}x{composition.target_height}:r={composition.fps}:d={duration}",
            ]
            filter_complex = build_full_avatar_filter_complex(
                composition=composition,
                avatar_size=FULL_AVATAR_SIZE,
                escaped_ass=escaped_ass,
                fonts_dir=resolved_font.fonts_dir,
            )
        else:
            has_video = has_video_stream(request.source_video_path)

            if has_video:
                source_inputs = ["-stream_loop", "-1", "-i", str(request.source_video_path)]
                source_width, source_height = probe_video_dimensions(request.source_video_path)
            else:
                logger.info(
                    "Source %s sem stream de vídeo. Injetando lavfi inline 9:16 diretamente em [0:v].",
                    request.source_video_path,
                )
                source_width = composition.target_width
                source_height = composition.target_height
                source_inputs = [
                    "-f",
                    "lavfi",
                    "-i",
                    f"color=c=#0f172a:s={composition.target_width}x{composition.target_height}:r={composition.fps}:d={duration}",
                ]

            avatar_size = request.avatar_config.size if request.avatar_config else self.avatar_size
            # B2: posição do avatar por nicho (AvatarConfig do NicheAvatar);
            # sem avatar_config, o builder usa o padrão v8.
            avatar_x = request.avatar_config.overlay_x_expr if request.avatar_config else None
            avatar_y = request.avatar_config.overlay_y_expr if request.avatar_config else None

            filter_complex = build_reaction_filter_complex(
                composition=composition,
                avatar_size=avatar_size,
                escaped_ass=escaped_ass,
                source_width=source_width,
                source_height=source_height,
                has_video=has_video,
                fonts_dir=resolved_font.fonts_dir,
                avatar_x=avatar_x,
                avatar_y=avatar_y,
            )

        cmd = [
            "ffmpeg",
            "-y",
            "-threads",
            "1",
            "-filter_complex_threads",
            "1",
            *source_inputs,
            "-stream_loop",
            "-1",
            "-i",
            str(request.avatar_video_path),
            "-i",
            str(request.voice_audio_path),
            "-t",
            str(duration),
            "-filter_complex",
            filter_complex,
            "-map",
            "[vout]",
            "-map",
            "2:a",
            "-c:v",
            composition.video_codec,
            "-preset",
            composition.preset,
            "-crf",
            str(composition.crf),
            "-threads",
            "2",
            "-x264-params",
            "threads=2:lookahead_threads=0",
            "-pix_fmt",
            composition.pix_fmt,
            "-r",
            str(composition.fps),
            "-c:a",
            composition.audio_codec,
            "-b:a",
            composition.audio_bitrate,
            "-ar",
            "44100",
            "-shortest",
            str(request.output_path),
        ]

        try:
            subprocess.run(
                cmd,
                check=True,
                capture_output=True,
                text=True,
                timeout=composition.timeout_seconds,
            )
        except subprocess.CalledProcessError as exc:
            if tmp_ass_path is not None:
                tmp_ass_path.unlink(missing_ok=True)
            stderr_msg = exc.stderr.strip() if exc.stderr else "sem detalhes de stderr"
            logger.error("Falha na renderização de vídeo final FFmpeg: %s", stderr_msg)
            raise RuntimeError(f"Erro ao renderizar vídeo com FFmpeg: {stderr_msg}") from exc
        if tmp_ass_path is not None:
            tmp_ass_path.unlink(missing_ok=True)

        actual_duration = probe_duration(request.output_path) or duration
        return request.output_path, round(actual_duration, 2)

    def render(
        self,
        source_video_path: Path | StudioRenderRequest,
        avatar_video_path: Path | None = None,
        voice_audio_path: Path | None = None,
        ass_subtitle_path: Path | None = None,
        output_path: Path | None = None,
        **kwargs,
    ) -> tuple[Path, float]:
        if isinstance(source_video_path, StudioRenderRequest):
            return self.render_from_request(source_video_path)

        if (
            avatar_video_path is None
            or voice_audio_path is None
            or ass_subtitle_path is None
            or output_path is None
        ):
            raise ValueError(
                "avatar_video_path, voice_audio_path, ass_subtitle_path e output_path são obrigatórios quando StudioRenderRequest não é utilizado."
            )

        run_id = kwargs.get("run_id", "legacy_run")
        voice_duration = kwargs.get("voice_duration")
        avatar_config = kwargs.get("avatar_config")
        composition = kwargs.get(
            "composition",
            ReactionCompositionSpec(
                target_width=self.width,
                target_height=self.height,
                preset=self.preset,
                crf=self.crf,
                timeout_seconds=self.timeout_seconds,
            ),
        )

        request = StudioRenderRequest(
            run_id=run_id,
            source_video_path=source_video_path,
            avatar_video_path=avatar_video_path,
            voice_audio_path=voice_audio_path,
            ass_subtitle_path=ass_subtitle_path,
            output_path=output_path,
            voice_duration=voice_duration,
            avatar_config=avatar_config,
            composition=composition,
            layout=kwargs.get("layout", "reaction"),
            hook_text=kwargs.get("hook_text"),
            cta_text=kwargs.get("cta_text"),
        )
        return self.render_from_request(request)

