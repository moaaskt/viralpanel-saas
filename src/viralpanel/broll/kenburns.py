"""V5 — Último recurso: foto com movimento (nunca quadro parado).

Uma cena sem clipe de vídeo (banco e IA falharam) vira uma foto de banco
com zoom e deslocamento suave em FFmpeg (``zoompan``). O vídeo final nunca
tem plano parado: cada foto vira um clipe animado de 1080x1920 com a
duração da cena.
"""
from __future__ import annotations

import logging
import math
import shutil
import subprocess
from pathlib import Path

logger = logging.getLogger(__name__)

MOVEMENTS = ("slow_zoom_in", "slow_zoom_out", "slow_pan_left", "slow_pan_right")
TARGET_WIDTH = 1080
TARGET_HEIGHT = 1920
FPS = 24


def _zoompan_filter(movement: str, duration: float, fps: int = FPS) -> str:
    """Expressão zoompan por movimento; ``d`` cobre todos os frames da cena."""
    total_frames = max(1, int(math.ceil(duration * fps)))
    if movement == "slow_zoom_out":
        zoom = "if(eq(on,0),1.25,max(zoom-0.0015,1.0))"
        x = "iw/2-(iw/zoom/2)"
        y = "ih/2-(ih/zoom/2)"
    elif movement == "slow_pan_left":
        zoom = "1.2"
        x = f"(iw-iw/zoom)*max(0,1-on/{total_frames})"
        y = "ih/2-(ih/zoom/2)"
    elif movement == "slow_pan_right":
        zoom = "1.2"
        x = f"(iw-iw/zoom)*on/{total_frames}"
        y = "ih/2-(ih/zoom/2)"
    else:  # slow_zoom_in (padrão)
        zoom = "min(zoom+0.0015,1.25)"
        x = "iw/2-(iw/zoom/2)"
        y = "ih/2-(ih/zoom/2)"
    return (
        f"zoompan=z='{zoom}':x='{x}':y='{y}':d={total_frames}:"
        f"s={TARGET_WIDTH}x{TARGET_HEIGHT}:fps={fps}"
    )


def photo_to_video(
    photo_path: Path,
    duration: float,
    output_path: Path,
    movement: str = "slow_zoom_in",
    fps: int = FPS,
) -> Path:
    """Converte uma foto num clipe animado 1080x1920 com a duração pedida.

    Levanta RuntimeError sem FFmpeg ou se a foto não existir. O clipe
    resultante sempre tem movimento (ver :func:`clip_has_motion`).
    """
    photo_path = Path(photo_path)
    output_path = Path(output_path)
    if not photo_path.exists():
        raise FileNotFoundError(f"Foto não encontrada: {photo_path}")
    if shutil.which("ffmpeg") is None:
        raise RuntimeError("FFmpeg é obrigatório para animar a foto.")
    if duration <= 0:
        raise ValueError(f"Duração inválida para foto com movimento: {duration}")
    if movement not in MOVEMENTS:
        logger.warning("Movimento desconhecido %r; usando slow_zoom_in.", movement)
        movement = "slow_zoom_in"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    filter_chain = (
        f"scale={TARGET_WIDTH}:{TARGET_HEIGHT}:force_original_aspect_ratio=increase,"
        f"crop={TARGET_WIDTH}:{TARGET_HEIGHT},"
        f"{_zoompan_filter(movement, duration, fps)},"
        "setsar=1,format=yuv420p"
    )
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-loop", "1",
            "-i", str(photo_path),
            "-vf", filter_chain,
            "-t", str(duration),
            "-r", str(fps),
            "-c:v", "libx264",
            "-preset", "veryfast",
            "-pix_fmt", "yuv420p",
            str(output_path),
        ],
        check=True,
        capture_output=True,
        timeout=120,
    )
    return output_path


def extract_frame_rgb(video_path: Path, timestamp: float) -> bytes:
    """Extrai um frame como RGB24 bruto (1080x1920) via FFmpeg."""
    if shutil.which("ffmpeg") is None:
        raise RuntimeError("FFmpeg é obrigatório para extrair frames.")
    proc = subprocess.run(
        [
            "ffmpeg", "-v", "error",
            "-ss", str(timestamp),
            "-i", str(video_path),
            "-frames:v", "1",
            "-f", "rawvideo",
            "-pix_fmt", "rgb24",
            "pipe:1",
        ],
        capture_output=True,
        check=True,
        timeout=60,
    )
    return proc.stdout


def clip_has_motion(
    video_path: Path,
    duration: float,
    min_mean_abs_diff: float = 1.0,
) -> bool:
    """True quando dois frames distantes no tempo diferem (há movimento).

    Compara o frame inicial com o final: num quadro parado a diferença é
    zero; num zoompan/pan ela é bem maior que o limiar. Usado pelo validador
    (V6) para garantir que nenhuma cena do vídeo final ficou parada.
    """
    if duration <= 0.4:
        return True  # cena curta demais para medir; o zoompan já anima
    early = extract_frame_rgb(video_path, 0.15)
    late = extract_frame_rgb(video_path, max(0.2, duration - 0.15))
    expected = TARGET_WIDTH * TARGET_HEIGHT * 3
    if len(early) < expected or len(late) < expected:
        return False
    # Amostra 1 a cada 997 bytes para não varrer 6 MB em Python puro.
    diffs = [
        abs(a - b) for a, b in zip(early[::997], late[::997])
    ]
    mean_diff = sum(diffs) / max(len(diffs), 1)
    return mean_diff >= min_mean_abs_diff
