"""V6 — Montagem 1080x1920 com cortes a cada 2–4 s.

Cada cena resolvida vira um segmento 1080x1920/24fps com a duração exata
da cena (clipe de vídeo cortado e enquadrado; foto animada com zoompan).
Os segmentos são concatenados com cortes secos e o resultado vira o
``source.mp4`` real que o layout ``reaction`` já espera (com o mascote em
PIP por cima, no renderer existente).

Cena sem resolução (banco, IA e foto falharam): reutiliza o clipe
resolvido MAIS RELEVANTE para a query da cena (não o mais próximo no
tempo), com outro ponto de início, para o vídeo nunca ficar com buraco
— e o validador (``broll/validator.py``) ainda exige pelo menos 6 clipes
distintos no vídeo final e relevância mínima por cena.

Movimento (padrão 12/12): cada cena usa o movimento planejado para ela
(``Scene.movement`` — o planejador alterna zoom-in, zoom-out e pans); o
zoom é forte o bastante para ser visível no celular (~25–30% por cena) e
clipes de vídeo ganham movimento (crop animado), porque o clipe-fonte
pode ser estático.
"""
from __future__ import annotations

import logging
import shutil
import subprocess
from pathlib import Path

from viralpanel.broll.kenburns import photo_to_video, video_motion_filter
from viralpanel.broll.planner import ScenePlan
from viralpanel.broll.providers.wikimedia import title_match_score
from viralpanel.broll.service import ResolvedScene
from viralpanel.storage import StorageManager
from viralpanel.studio.voice import probe_duration

logger = logging.getLogger(__name__)

TARGET_WIDTH = 1080
TARGET_HEIGHT = 1920
TARGET_FPS = 24


class MontageError(RuntimeError):
    """Montagem impossível (ex.: nenhuma cena resolvida)."""


def _segment_filter(movement: str = "slow_zoom_in", duration: float = 0.0) -> str:
    """Enquadramento 1080x1920 do clipe de vídeo, COM movimento.

    O clipe é escalado para 1,3x (1404x2496) e o zoompan de
    ``video_motion_filter`` anima o enquadramento ao longo da cena —
    um clipe estático não vira um slide no meio do vídeo. O zoompan
    já sai em 1080x1920@24fps, então não há ``fps=`` depois dele.
    """
    return (
        "scale=1404:2496:force_original_aspect_ratio=increase,"
        "crop=1404:2496,"
        f"{video_motion_filter(movement, duration, TARGET_FPS)},"
        "setsar=1,format=yuv420p"
    )


def build_video_segment(
    clip_path: Path,
    clip_duration: float,
    scene_duration: float,
    start_offset: float,
    output_path: Path,
    movement: str = "slow_zoom_in",
) -> Path:
    """Corta um clipe de vídeo para a duração da cena, em 1080x1920/24fps.

    O clipe é lido em loop (``-stream_loop``) a partir de ``start_offset``
    para nunca faltar duração, e ganha o movimento da cena (zoom/pan) para
    nunca ficar parado. Sem áudio: o source.mp4 alimenta só o palco
    visual; a narração vem do TTS no renderer.
    """
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if shutil.which("ffmpeg") is None:
        raise RuntimeError("FFmpeg é obrigatório para montar o b-roll.")
    # A duração é controlada por -frames:v (contagem exata), NÃO por -t:
    # o -t 4.0 cortava o 96º frame (o arredondamento de PTS do -ss +
    # -stream_loop empurra o timestamp dele para 4,0) e o segmento saía
    # com 95 frames (3,958 s) — o vídeo montado ficava 39,83 s e a medição
    # de movimento da última cena caía fora do EOF.
    frames = max(1, int(round(scene_duration * TARGET_FPS)))
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-ss", str(max(0.0, start_offset)),
            "-stream_loop", "-1",
            "-i", str(clip_path),
            "-vf", _segment_filter(movement, scene_duration),
            "-r", str(TARGET_FPS),
            "-frames:v", str(frames),
            "-an",
            "-c:v", "libx264",
            "-preset", "veryfast",
            "-crf", "20",
            "-pix_fmt", "yuv420p",
            str(output_path),
        ],
        check=True,
        capture_output=True,
        timeout=180,
    )
    return output_path


def build_segment(
    resolved: ResolvedScene,
    scene_duration: float,
    work_dir: Path,
    movement: str = "slow_zoom_in",
) -> Path:
    """Um segmento 1080x1920 da cena: vídeo cortado ou foto animada.

    O movimento é o planejado para a cena (``Scene.movement``); antes, a
    montagem forçava ``slow_zoom_in`` em todas as fotos e nenhum movimento
    nos vídeos — daí o aspecto de slides do vídeo de teste.
    """
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    seg_path = work_dir / f"seg-{resolved.scene_index:02d}.mp4"
    clip = resolved.clip
    if clip is None or resolved.local_path is None:
        raise MontageError(f"Cena {resolved.scene_index} sem clipe resolvido.")
    if clip.is_photo:
        return photo_to_video(
            resolved.local_path,
            scene_duration,
            seg_path,
            movement=movement,
        )
    return build_video_segment(
        resolved.local_path,
        clip.duration,
        scene_duration,
        start_offset=_offset_for(resolved.scene_index, clip.duration, scene_duration),
        output_path=seg_path,
        movement=movement,
    )


def _offset_for(scene_index: int, clip_duration: float, scene_duration: float) -> float:
    """Ponto de início dentro do clipe: varia por cena para não repetir o quadro."""
    if clip_duration <= scene_duration:
        return 0.0
    span = clip_duration - scene_duration
    return round((scene_index * 1.7) % span, 3)


def _best_matching_resolved(
    resolved: list[ResolvedScene], index: int, query: str | None = None
) -> ResolvedScene | None:
    """Clipe resolvido mais relevante para a query da cena (desempate: o mais próximo).

    Antes, o buraco era preenchido com o clipe da cena mais próxima no
    tempo — que podia ser sobre outro assunto (ex.: reutilizar a abelha
    numa cena sobre elefantes). Agora a relevância do título manda; sem
    query ou sem título que case, cai no mais próximo como antes.
    """
    scored: list[tuple[int, int, ResolvedScene]] = []
    for r in resolved:
        if not r.resolved or r.clip is None:
            continue
        score = title_match_score(r.clip.clip_id, query) if query else 0
        scored.append((score, -abs(r.scene_index - index), r))
    if not scored:
        return None
    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return scored[0][2]


def assemble_source_video(
    resolved: list[ResolvedScene],
    plan: ScenePlan,
    output_path: Path,
    work_dir: Path | None = None,
) -> Path:
    """Concatena as cenas em ``source.mp4`` 1080x1920 com cortes secos."""
    if not resolved:
        raise MontageError("Nenhuma cena para montar.")
    if not any(r.resolved for r in resolved):
        raise MontageError(
            "Nenhuma cena resolvida (banco, IA e foto falharam); "
            "não há material para montar o source.mp4."
        )
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    work_dir = Path(work_dir) if work_dir else output_path.parent / "segments"
    work_dir.mkdir(parents=True, exist_ok=True)

    scenes_by_index = {s.index: s for s in plan.scenes}
    segment_paths: list[Path] = []
    for entry in sorted(resolved, key=lambda r: r.scene_index):
        scene = scenes_by_index.get(entry.scene_index)
        if scene is None:
            continue
        effective = entry
        if not entry.resolved:
            donor = _best_matching_resolved(resolved, entry.scene_index, scene.visual_query_en)
            assert donor is not None  # garantido pelo any() acima
            logger.warning(
                "Cena %d sem resolução; reutilizando o clipe mais relevante "
                "para %r (cena %d) com outro ponto de início.",
                entry.scene_index, scene.visual_query_en, donor.scene_index,
            )
            effective = ResolvedScene(
                scene_index=entry.scene_index,
                clip=donor.clip,
                local_path=donor.local_path,
                source=donor.source,
                estimated_cost_usd=0.0,
            )
        segment_paths.append(build_segment(effective, scene.duration, work_dir, movement=scene.movement))

    concat_file = work_dir / "concat.txt"
    concat_file.write_text(
        "".join(f"file '{p.resolve()}'\n" for p in segment_paths),
        encoding="utf-8",
    )
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "concat",
            "-safe", "0",
            "-i", str(concat_file),
            "-c", "copy",
            str(output_path),
        ],
        check=True,
        capture_output=True,
        timeout=180,
    )
    actual = probe_duration(output_path)
    logger.info(
        "source.mp4 montado: %d segmentos, %.2fs -> %s",
        len(segment_paths), actual, output_path,
    )
    return output_path


def default_source_path(run_id: str, storage: StorageManager | None = None) -> Path:
    """Caminho do source.mp4 que o layout reaction já espera (V1)."""
    storage = storage or StorageManager()
    return storage.get_run_dir(run_id).parent / "source" / "source.mp4"
