"""Clipes pré-gerados no Google Flow (custo zero) como visual das cenas.

Fluxo (ver documentacao/04-esteira.md, seção "Clipes gerados no Flow"):
o roteirista escreve um ``video_prompt_en`` por cena + uma
``character_reference`` fixa (``viralpanel.scripting.flow_prompts``); o
usuário gera os clipes no Flow com os créditos do Google AI Pro e baixa
para uma pasta, um arquivo por cena, nomeado ``scene-00.mp4``,
``scene-01.mp4``, ... O pipeline usa esses clipes como visual da cena,
com a mesma montagem (narração, legenda, avatar) do b-roll.

Validação fail-closed (nunca publica clipe ruim): cada clipe passa por
``validate_generated_clip`` antes de entrar — precisa ser vídeo retrato
com duração mínima, ter movimento mensurável entre dois instantes e não
ter texto embutido persistente (OCR em dois frames). Clipe reprovado é
descartado e a cena cai para a cascata de b-roll (Pexels/Pixabay/
Wikimedia) ou para o avatar — nunca trava o vídeo nem entra torto.
"""
from __future__ import annotations

import json
import logging
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

#: Extensões aceitas para clipes gerados (o Flow baixa .mp4; .mov/.webm
#: cobrem exportações de outras ferramentas).
GENERATED_CLIP_EXTENSIONS = frozenset({".mp4", ".mov", ".webm", ".mkv"})

#: Duração mínima de um clipe gerado: menos que isso não é um clipe, é
#: um quadro. Abaixo da duração da cena, a montagem estende com loop/
#: último frame (mesmo comportamento do b-roll) — só avisa, não reprova.
MIN_GENERATED_CLIP_SECONDS = 1.0
#: Movimento mínimo entre dois instantes (mesma régua do validador V6).
MIN_GENERATED_MOTION_DIFF = 1.0
#: OCR: texto embutido só reprova quando persiste nos dois frames
#: amostrados (mesma lógica do portão visual: texto num frame só pode
#: ser falso positivo de textura; nos dois, é legenda/marca embutida).
OCR_MIN_CONFIDENCE = 0.7
OCR_MIN_TEXT_LEN = 3
#: Tamanho do frame amostrado p/ medir movimento (pequeno = rápido).
MOTION_SAMPLE_SIZE = (320, 568)


@dataclass
class GeneratedClipValidation:
    is_valid: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)


def find_generated_clip(generated_dir: Path | str | None, scene_index: int) -> Path | None:
    """Arquivo do clipe gerado da cena (``scene-00.mp4`` etc.), se existir."""
    if generated_dir is None:
        return None
    directory = Path(generated_dir)
    if not directory.is_dir():
        return None
    stem = f"scene-{scene_index:02d}"
    for suffix in sorted(GENERATED_CLIP_EXTENSIONS):
        candidate = directory / f"{stem}{suffix}"
        if candidate.is_file():
            return candidate
    return None


def probe_clip(path: Path | str) -> dict[str, Any]:
    """Metadados do clipe via ffprobe: width, height, duration, has_video."""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"Clipe gerado não encontrado: {path}")
    if shutil.which("ffprobe") is None:
        raise RuntimeError("ffprobe é obrigatório para validar clipes gerados.")
    proc = subprocess.run(
        [
            "ffprobe", "-v", "error",
            "-show_streams", "-show_format", "-of", "json",
            str(path),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe falhou em {path}: {proc.stderr[:200]}")
    data = json.loads(proc.stdout or "{}")
    video = next(
        (s for s in data.get("streams") or [] if s.get("codec_type") == "video"),
        None,
    )
    if video is None:
        return {"has_video": False, "width": 0, "height": 0, "duration": 0.0}
    duration = float(
        video.get("duration")
        or (data.get("format") or {}).get("duration")
        or 0.0
    )
    return {
        "has_video": True,
        "width": int(video.get("width") or 0),
        "height": int(video.get("height") or 0),
        "duration": round(duration, 3),
    }


def _extract_frame_rgb_small(video_path: Path, timestamp: float) -> bytes:
    """Frame amostrado em 320x568 (RGB24) para medir movimento."""
    if shutil.which("ffmpeg") is None:
        raise RuntimeError("FFmpeg é obrigatório para validar clipes gerados.")
    proc = subprocess.run(
        [
            "ffmpeg", "-v", "error",
            "-ss", str(max(0.0, timestamp)),
            "-i", str(video_path),
            "-frames:v", "1",
            "-vf", f"scale={MOTION_SAMPLE_SIZE[0]}:{MOTION_SAMPLE_SIZE[1]}",
            "-f", "rawvideo",
            "-pix_fmt", "rgb24",
            "pipe:1",
        ],
        capture_output=True,
        check=True,
        timeout=60,
    )
    return proc.stdout


def _measure_motion(video_path: Path, duration: float) -> float:
    """Diferença média entre dois instantes (25% e 75% da duração)."""
    if duration <= 0.4:
        return 0.0
    early = _extract_frame_rgb_small(video_path, duration * 0.25)
    late = _extract_frame_rgb_small(video_path, duration * 0.75)
    expected = MOTION_SAMPLE_SIZE[0] * MOTION_SAMPLE_SIZE[1] * 3
    if len(early) < expected or len(late) < expected:
        raise ValueError("extração de frame devolveu frame vazio")
    diffs = [abs(a - b) for a, b in zip(early[::997], late[::997])]
    return sum(diffs) / max(len(diffs), 1)


def _extract_frame_png(video_path: Path, timestamp: float, dest: Path) -> Path:
    """Frame como PNG (para o OCR) no instante pedido."""
    if shutil.which("ffmpeg") is None:
        raise RuntimeError("FFmpeg é obrigatório para validar clipes gerados.")
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-ss", str(max(0.0, timestamp)),
            "-i", str(video_path),
            "-frames:v", "1",
            "-vf", "scale=720:-2",
            str(dest),
        ],
        check=True,
        capture_output=True,
        timeout=60,
    )
    return dest


def _persistent_text_detections(video_path: Path, duration: float, ocr_engine) -> list[str]:
    """Textos com confiança alta presentes nos DOIS frames amostrados.

    Um frame só pode ser falso positivo (textura lida como letra); texto
    nos dois instantes é legenda/marca embutida persistente — o que o
    prompt do Flow proíbe ("no on-screen text").
    """
    from viralpanel.media.visual_gate import VisualGateTechnicalError

    texts_per_frame: list[set[str]] = []
    with tempfile.TemporaryDirectory(prefix="flow-ocr-") as tmp:
        for frac in (0.25, 0.75):
            png = Path(tmp) / f"frame-{int(frac * 100)}.png"
            _extract_frame_png(video_path, duration * frac, png)
            try:
                detections = ocr_engine.detect(png)
            except VisualGateTechnicalError as exc:
                raise RuntimeError(f"OCR indisponível na validação: {exc}") from exc
            texts_per_frame.append(
                {
                    d.text.strip()
                    for d in detections
                    if d.confidence >= OCR_MIN_CONFIDENCE
                    and len(d.text.strip()) >= OCR_MIN_TEXT_LEN
                }
            )
    if len(texts_per_frame) != 2:
        return []
    return sorted(texts_per_frame[0] & texts_per_frame[1])


def validate_generated_clip(
    path: Path | str,
    scene_duration: float,
    ocr_engine=None,
) -> GeneratedClipValidation:
    """Valida um clipe gerado no Flow antes de entrar na montagem.

    Checa, nesta ordem: (1) é vídeo retrato com duração mínima;
    (2) tem movimento mensurável; (3) não tem texto embutido persistente.
    Falha técnica (ffprobe/ffmpeg/OCR indisponível) reprova — fail-closed,
    igual ao portão visual: melhor cair para o b-roll do que publicar um
    clipe que não foi conferido.
    """
    path = Path(path)
    errors: list[str] = []
    warnings: list[str] = []
    metrics: dict[str, Any] = {}

    # 1. Formato e duração.
    try:
        info = probe_clip(path)
    except (FileNotFoundError, RuntimeError, ValueError) as exc:
        return GeneratedClipValidation(is_valid=False, errors=[str(exc)])
    metrics.update(info)
    if not info["has_video"]:
        return GeneratedClipValidation(
            is_valid=False,
            errors=[f"Clipe gerado sem stream de vídeo: {path}"],
            metrics=metrics,
        )
    if info["height"] <= info["width"]:
        errors.append(
            f"Clipe gerado não é retrato ({info['width']}x{info['height']}): {path}"
        )
    duration = float(info["duration"] or 0.0)
    if duration < MIN_GENERATED_CLIP_SECONDS:
        errors.append(
            f"Clipe gerado curto demais: {duration:.2f}s "
            f"(mínimo {MIN_GENERATED_CLIP_SECONDS}s): {path}"
        )
    if errors:
        return GeneratedClipValidation(is_valid=False, errors=errors, metrics=metrics)
    if duration < scene_duration:
        warnings.append(
            f"Clipe gerado ({duration:.2f}s) mais curto que a cena "
            f"({scene_duration:.2f}s); a montagem estende com loop/último frame."
        )

    # 2. Movimento: dois instantes distantes têm que diferir.
    try:
        motion = _measure_motion(path, duration)
    except (RuntimeError, ValueError, subprocess.CalledProcessError) as exc:
        return GeneratedClipValidation(
            is_valid=False,
            errors=[f"Não deu para medir movimento do clipe gerado: {exc}"],
            metrics=metrics,
        )
    metrics["motion"] = round(motion, 3)
    if motion < MIN_GENERATED_MOTION_DIFF:
        errors.append(
            f"Clipe gerado parado (diferença média {motion:.2f} "
            f"< {MIN_GENERATED_MOTION_DIFF}): {path}"
        )
        return GeneratedClipValidation(is_valid=False, errors=errors, metrics=metrics)

    # 3. Texto embutido persistente (OCR nos dois frames amostrados).
    if ocr_engine is None:
        from viralpanel.media.visual_gate import RapidOCREngine

        ocr_engine = RapidOCREngine()
    try:
        persistent = _persistent_text_detections(path, duration, ocr_engine)
    except RuntimeError as exc:
        return GeneratedClipValidation(
            is_valid=False, errors=[str(exc)], metrics=metrics
        )
    metrics["persistent_text"] = persistent
    if persistent:
        errors.append(
            f"Clipe gerado com texto embutido persistente {persistent}: {path}"
        )
        return GeneratedClipValidation(is_valid=False, errors=errors, metrics=metrics)

    return GeneratedClipValidation(
        is_valid=True, errors=errors, warnings=warnings, metrics=metrics
    )
