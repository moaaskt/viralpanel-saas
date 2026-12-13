import logging
import shutil
import subprocess
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from viralpanel.branding import SafeZones9x16, ZuntoPalette
from viralpanel.config import get_settings
from viralpanel.studio.voice import probe_duration

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AvatarConfig:
    """Configuração geométrica e visual do avatar reaction circular estático ZUNTO!.

    O pipeline oficial de produção (ReactionVideoRenderer e StudioService) opera estritamente
    com mascote 100% estático (``enable_waveform=False``). O parâmetro ``enable_waveform=True``
    existe exclusivamente como modo legado isolado para testes unitários, sendo terminantemente
    proibida sua ativação na esteira de produção do canal ZUNTO!.
    """

    avatar_image_path: Path | str | None = None
    size: int = SafeZones9x16.AVATAR_SIZE
    crop_mode: Literal["circle_alpha", "native_rgba"] = "circle_alpha"
    # Padrão v8 da abelha (11/12): borda circular fixa de 6px #FFD400.
    border_color: str = ZuntoPalette.MASTER_YELLOW
    border_width: int = 6
    overlay_x_expr: str = f"{SafeZones9x16.AVATAR_MARGIN_LEFT}"
    overlay_y_expr: str = f"{SafeZones9x16.AVATAR_MARGIN_TOP}"
    enable_waveform: bool = False
    waveform_color: str = "#FACC15@0.85"


def ensure_default_avatar_image(avatar_path: Path | str | None = None) -> Path:
    """Garante a existência da imagem base de avatar em assets/, criando uma imagem dark moderna se necessário."""
    target = Path(avatar_path).resolve() if avatar_path else Path("assets/creator_avatar.png").resolve()
    if target.exists() and target.stat().st_size > 0:
        return target

    target.parent.mkdir(parents=True, exist_ok=True)
    if shutil.which("ffmpeg"):
        try:
            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=#0f172a:s=512x512:d=0.1",
                    "-vf",
                    (
                        "drawbox=x=96:y=96:w=320:h=320:color=#1e293b:t=fill,"
                        "drawbox=x=128:y=128:w=256:h=256:color=#334155:t=fill,"
                        "drawbox=x=192:y=160:w=128:h=128:color=#38bdf8:t=fill,"
                        "drawbox=x=160:y=310:w=192:h=90:color=#1a1a1a:t=fill"
                    ),
                    "-frames:v",
                    "1",
                    "-update",
                    "1",
                    str(target),
                ],
                check=True,
                capture_output=True,
                timeout=15,
            )
            if target.exists():
                return target
        except Exception as exc:
            logger.warning("Falha ao gerar imagem padrão de avatar com FFmpeg: %s", exc)

    # Fallback PNG mínimo válido (1x1 transparente ou bytes)
    target.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82")
    return target


class BaseAvatarAnimator(ABC):
    @abstractmethod
    def generate_avatar_video(
        self,
        audio_path: Path,
        output_path: Path,
        avatar_image_path: Path | None = None,
    ) -> tuple[Path, float]:
        """Gera vídeo do avatar sincronizado com o áudio narrado e retorna (caminho, duracao_segundos)."""
        raise NotImplementedError


class AudioReactiveAvatarAnimator(BaseAvatarAnimator):
    """Gera vídeo do avatar circular estático em canal alfa calibrado por SafeZones9x16."""

    def __init__(
        self,
        width: int = SafeZones9x16.AVATAR_SIZE,
        height: int = SafeZones9x16.AVATAR_SIZE,
        default_avatar_image: Path | str | None = None,
        config: AvatarConfig | None = None,
    ):
        settings = get_settings()
        self.width = width
        self.height = height
        raw_avatar_img = (
            default_avatar_image
            or (config.avatar_image_path if config else None)
            or settings.avatar_image_path
            or "assets/creator_avatar.png"
        )
        self.default_avatar_image = Path(raw_avatar_img)
        if config is not None:
            self.config = config
            self.width = config.size
            self.height = config.size
        else:
            self.config = AvatarConfig(
                size=self.width,
                avatar_image_path=self.default_avatar_image,
            )

    def generate_avatar_video(
        self,
        audio_path: Path,
        output_path: Path,
        avatar_image_path: Path | None = None,
    ) -> tuple[Path, float]:
        audio_path = Path(audio_path).resolve()
        output_path = Path(output_path).resolve()
        output_path.parent.mkdir(parents=True, exist_ok=True)
        duration = max(probe_duration(audio_path), 1.5)
        raw_img = avatar_image_path or self.config.avatar_image_path or self.default_avatar_image
        img_path = ensure_default_avatar_image(raw_img)

        if shutil.which("ffmpeg") and audio_path.exists() and img_path.exists():
            size = self.config.size
            border_width = self.config.border_width
            r_outer = size / 2.0
            r_inner = r_outer - border_width
            cx = size / 2.0
            cy = size / 2.0

            # Decomposição RGB da cor da borda (#FFD400 -> R=255, G=212, B=0)
            border_color_clean = self.config.border_color.strip().lstrip("#")
            if len(border_color_clean) >= 6:
                r_val = int(border_color_clean[0:2], 16)
                g_val = int(border_color_clean[2:4], 16)
                b_val = int(border_color_clean[4:6], 16)
            else:
                r_val, g_val, b_val = 255, 212, 0

            geq_expr = (
                f"geq="
                f"r='if(gt(hypot(X-{cx},Y-{cy}),{r_outer + 1.0}),0,if(gt(hypot(X-{cx},Y-{cy}),{r_inner}),{r_val},r(X,Y)))':"
                f"g='if(gt(hypot(X-{cx},Y-{cy}),{r_outer + 1.0}),0,if(gt(hypot(X-{cx},Y-{cy}),{r_inner}),{g_val},g(X,Y)))':"
                f"b='if(gt(hypot(X-{cx},Y-{cy}),{r_outer + 1.0}),0,if(gt(hypot(X-{cx},Y-{cy}),{r_inner}),{b_val},b(X,Y)))':"
                f"a='clip(255*({r_outer + 1.0}-hypot(X-{cx},Y-{cy}))/2.0, 0, 255)'"
            )

            if self.config.enable_waveform:
                # Modo legado isolado exclusivamente para testes unitários; proibido na esteira de produção ZUNTO!
                showwaves_color = self.config.waveform_color
                if showwaves_color.startswith("#"):
                    showwaves_color = f"0x{showwaves_color[1:]}"
                filter_complex = (
                    f"[0:v]scale={size}:{size}:force_original_aspect_ratio=increase,"
                    f"crop={size}:{size},format=rgba[base];"
                    f"[1:a]showwaves=s={size}x80:mode=line:colors={showwaves_color}:draw=full:rate=24,format=rgba[wave];"
                    f"[base][wave]overlay=x=0:y=H-h-20:shortest=1[composed];"
                    f"[composed]{geq_expr}[vout]"
                )
            else:
                filter_complex = (
                    f"[0:v]scale={size}:{size}:force_original_aspect_ratio=increase,"
                    f"crop={size}:{size},format=rgba,{geq_expr}[vout]"
                )
            if self.config.enable_waveform:
                # Modo legado (waveform): mantém o comando único original.
                cmd = [
                    "ffmpeg",
                    "-y",
                    "-loop",
                    "1",
                    "-i",
                    str(img_path),
                    "-i",
                    str(audio_path),
                    "-filter_complex",
                    filter_complex,
                    "-map",
                    "[vout]",
                    "-map",
                    "1:a",
                    "-c:v",
                    "png",
                    "-pix_fmt",
                    "rgba",
                    "-c:a",
                    "aac",
                    "-shortest",
                    str(output_path),
                ]
                subprocess.run(cmd, check=True, capture_output=True, timeout=90)
            else:
                # Avatar estático: a máscara circular (geq) é idêntica em todos
                # os frames, então renderiza UM frame e faz loop dele. O comando
                # único aplicava geq por frame e estourava o timeout de 90s em
                # narrações longas (~45s).
                frame_path = output_path.with_suffix(".frame.png")
                frame_cmd = [
                    "ffmpeg",
                    "-y",
                    "-i",
                    str(img_path),
                    "-filter_complex",
                    filter_complex,
                    "-map",
                    "[vout]",
                    "-frames:v",
                    "1",
                    "-c:v",
                    "png",
                    "-pix_fmt",
                    "rgba",
                    str(frame_path),
                ]
                try:
                    subprocess.run(frame_cmd, check=True, capture_output=True, timeout=90)
                    cmd = [
                        "ffmpeg",
                        "-y",
                        "-framerate",
                        "24",
                        "-loop",
                        "1",
                        "-t",
                        str(duration),
                        "-i",
                        str(frame_path),
                        "-i",
                        str(audio_path),
                        "-map",
                        "0:v",
                        "-map",
                        "1:a",
                        "-c:v",
                        "png",
                        "-pix_fmt",
                        "rgba",
                        "-c:a",
                        "aac",
                        "-shortest",
                        str(output_path),
                    ]
                    subprocess.run(cmd, check=True, capture_output=True, timeout=90)
                finally:
                    frame_path.unlink(missing_ok=True)
            actual = probe_duration(output_path) or duration
            return output_path, round(actual, 2)

        output_path.write_bytes(b"MOCKAVATARMP4")
        return output_path, duration


class MockAvatarAnimator(BaseAvatarAnimator):
    """Gera vídeo sintético do avatar falante sincronizado com a duração exata do áudio de narração."""

    def __init__(
        self,
        width: int = SafeZones9x16.AVATAR_SIZE,
        height: int = SafeZones9x16.AVATAR_SIZE,
    ):
        self.width = width
        self.height = height

    def generate_avatar_video(
        self,
        audio_path: Path,
        output_path: Path,
        avatar_image_path: Path | None = None,
    ) -> tuple[Path, float]:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        duration = max(probe_duration(audio_path), 1.5)

        if shutil.which("ffmpeg") and audio_path.exists():
            # libx264 + yuv420p exige dimensões pares; o avatar padrão
            # (165px, 12/12) é ímpar. Arredonda para cima (166x166) — o
            # renderer escala de volta para 165 no overlay, então a
            # geometria final não muda.
            width = self.width + (self.width % 2)
            height = self.height + (self.height % 2)
            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    f"color=c=#1e293b:s={width}x{height}:r=24:d={duration}",
                    "-i",
                    str(audio_path),
                    "-shortest",
                    "-c:v",
                    "libx264",
                    "-pix_fmt",
                    "yuv420p",
                    "-c:a",
                    "aac",
                    str(output_path),
                ],
                check=True,
                capture_output=True,
                timeout=90,
            )
            actual = probe_duration(output_path) or duration
            return output_path, round(actual, 2)

        output_path.write_bytes(b"MOCKAVATARMP4")
        return output_path, duration

