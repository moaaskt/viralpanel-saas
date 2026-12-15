"""V5 — Último recurso: foto com movimento (nunca quadro parado).

Uma cena sem clipe de vídeo (banco e IA falharam) vira uma foto de banco
com zoom e deslocamento suave em FFmpeg (``zoompan``). O vídeo final nunca
tem plano parado: cada foto vira um clipe animado de 1080x1920 com a
duração da cena.

Padrão 12/12 (correção do vídeo de teste do memes): o zoom antigo
(+0,0015/frame, ~10% em 3 s) era quase imperceptível no celular — o vídeo
parecia uma sequência de slides. O zoom agora é ~4x mais forte (~25–30%
por cena) e os movimentos do plano são respeitados (antes, a montagem
forçava ``slow_zoom_in`` em todas as cenas). Clipes de vídeo também
ganham movimento (crop animado por frame), porque o clipe-fonte pode ser
estático (ex.: satélite do lago Urmia, que sozinho não tinha movimento).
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

# Zoom por frame do zoompan de foto: 0,004/frame dá ~29% de zoom numa cena
# de 3 s (72 frames) — visível no celular sem enjoar. O teto 1,35 é a
# janela mínima de crop (800x1422) antes de perder nitidez.
ZOOM_RATE_PER_FRAME = 0.004
ZOOM_MAX = 1.35
PAN_ZOOM = 1.3

# Movimento em clipe de vídeo: o quadro é escalado para 1,3x (1404x2496)
# e o zoompan anima o enquadramento (zoom 1,0 -> 1,3; pan com zoom fixo
# 1,3). NÃO usar crop com w/h animado por ``n``: o crop avalia w/h só na
# inicialização (ffmpeg 8.1) e o zoom virava no-op silencioso — o vídeo
# de teste do memes continuava parado mesmo com o filtro aplicado.
# Só x/y do crop animam por frame; o zoom precisa do zoompan.
VIDEO_SCALE_W = 1404
VIDEO_SCALE_H = 2496
VIDEO_ZOOM_END = 1.3  # zoom final do zoom-in / fixo do pan (teto 1,35)


def _zoompan_filter(movement: str, duration: float, fps: int = FPS) -> str:
    """Expressão zoompan por movimento; ``d`` cobre todos os frames da cena."""
    total_frames = max(1, int(math.ceil(duration * fps)))
    if movement == "slow_zoom_out":
        zoom = f"if(eq(on,0),{ZOOM_MAX},max(zoom-{ZOOM_RATE_PER_FRAME},1.0))"
        x = "iw/2-(iw/zoom/2)"
        y = "ih/2-(ih/zoom/2)"
    elif movement == "slow_pan_left":
        zoom = f"{PAN_ZOOM}"
        x = f"(iw-iw/zoom)*max(0,1-on/{total_frames})"
        y = "ih/2-(ih/zoom/2)"
    elif movement == "slow_pan_right":
        zoom = f"{PAN_ZOOM}"
        x = f"(iw-iw/zoom)*on/{total_frames}"
        y = "ih/2-(ih/zoom/2)"
    else:  # slow_zoom_in (padrão)
        zoom = f"min(zoom+{ZOOM_RATE_PER_FRAME},{ZOOM_MAX})"
        x = "iw/2-(iw/zoom/2)"
        y = "ih/2-(ih/zoom/2)"
    return (
        f"zoompan=z='{zoom}':x='{x}':y='{y}':d={total_frames}:"
        f"s={TARGET_WIDTH}x{TARGET_HEIGHT}:fps={fps}"
    )


def video_motion_filter(movement: str, duration: float, fps: int = FPS) -> str:
    """Filtro de movimento para clipes de vídeo (zoompan, d=1).

    O clipe já vem escalado para 1404x2496 (1,3x); o zoompan anima o
    enquadramento quadro a quadro e normaliza para 1080x1920. ``d=1``
    (um quadro de saída por quadro de entrada) porque a entrada é
    vídeo, não foto — o ``d`` do zoompan de foto cobre a cena inteira
    a partir de um só quadro. O zoom varia com ``on`` (nº do quadro
    de saída), não com ``n`` do crop: o crop não reavalia w/h por
    frame e o zoom por crop era no-op silencioso. Garante movimento
    mesmo quando o clipe-fonte é estático — sem isso, um vídeo parado
    vira um slide no meio do vídeo.
    """
    total_frames = max(1, int(math.ceil(duration * fps)))
    zoom_end = VIDEO_ZOOM_END
    if movement == "slow_zoom_out":
        zoom = f"{zoom_end}-0.3*on/{total_frames}"
        x = "iw/2-(iw/zoom/2)"
        y = "ih/2-(ih/zoom/2)"
    elif movement == "slow_pan_left":
        zoom = f"{zoom_end}"
        x = f"(iw-iw/zoom)*(1-on/{total_frames})"
        y = "ih/2-(ih/zoom/2)"
    elif movement == "slow_pan_right":
        zoom = f"{zoom_end}"
        x = f"(iw-iw/zoom)*on/{total_frames}"
        y = "ih/2-(ih/zoom/2)"
    else:  # slow_zoom_in (padrão)
        zoom = f"1+0.3*on/{total_frames}"
        x = "iw/2-(iw/zoom/2)"
        y = "ih/2-(ih/zoom/2)"
    return (
        f"zoompan=z='{zoom}':x='{x}':y='{y}':d=1:"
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
    # A duração é controlada por -frames:v (contagem exata), NÃO por -t
    # (mesmo motivo do segmento de vídeo: o -t cortava o último frame e
    # o vídeo montado ficava mais curto que o plano).
    frames = max(1, int(round(duration * fps)))
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-loop", "1",
            "-i", str(photo_path),
            "-vf", filter_chain,
            "-r", str(fps),
            "-frames:v", str(frames),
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


def mean_abs_diff_rgb(first: bytes, second: bytes) -> float:
    """Diferença média absoluta entre dois frames RGB24 brutos (amostrados).

    0.0 = frames idênticos (quadro parado). O validador do b-roll usa o
    mesmo cálculo por cena sobre o vídeo montado.
    """
    if not first or len(first) != len(second):
        return 0.0
    # Amostra 1 a cada 997 bytes para não varrer 6 MB em Python puro.
    diffs = [abs(a - b) for a, b in zip(first[::997], second[::997])]
    return sum(diffs) / max(len(diffs), 1)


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
    return mean_abs_diff_rgb(early, late) >= min_mean_abs_diff
