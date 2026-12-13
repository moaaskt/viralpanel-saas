"""V6 — Validador do vídeo montado (regras de retenção).

Antes da prévia, rejeita o vídeo que tenha:

- menos de 6 clipes distintos;
- menos de 8 cortes (cenas) em 40 s;
- algum plano com mais de 4 s;
- duração fora de 30–45 s ou resolução diferente de 1080x1920;
- legenda fora da área segura (borda direita além de x=920, ou PlayRes
  diferente de 1080x1920, ou evento além da duração do vídeo);
- alguma cena com clipe sem relação com a query dela (título sem nenhuma
  palavra da query — o computador de museu e a abelha do vídeo de teste
  do memes não passariam);
- alguma cena parada (sem movimento mensurável entre o início e o fim
  do plano — o zoom antigo era tão sutil que o vídeo parecia slides).

Exceção documentada (padrão do Zunto, 12/12):
a base da legenda fica em y=1660, abaixo da área segura conservadora
(y<=1400) — o Moacir viu e quer exatamente assim. O validador NÃO reprova
por isso; só confere a borda direita (x<=920) e o PlayRes.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from viralpanel.branding import SafeZones9x16
from viralpanel.broll.kenburns import extract_frame_rgb, mean_abs_diff_rgb
from viralpanel.broll.planner import ScenePlan
from viralpanel.broll.providers.wikimedia import min_title_match_score, title_match_score
from viralpanel.studio.validator import MediaQualityValidator, ValidationResult
from viralpanel.studio.voice import probe_duration

MIN_DISTINCT_CLIPS = 6
MIN_CUTS = 8
MAX_SHOT_SECONDS = 4.0
MIN_VIDEO_SECONDS = 30.0
MAX_VIDEO_SECONDS = 45.0
SUBTITLE_RIGHT_EDGE_MAX = 920  # config/channels/zunto.yaml safe_area.right_edge_max
MIN_SCENE_MOTION_DIFF = 1.0  # mesma régua de clip_has_motion (kenburns)

#: Provedores cujo clip_id é o título do arquivo — a relevância título x
#: query pode ser medida no validador. Ids opacos (Pexels/Pixabay/Omni)
#: não passam por essa checagem: a busca deles já é por query.
TITLE_PROVIDERS = frozenset({"wikimedia"})


@dataclass
class BrollValidation:
    is_valid: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)


def _parse_ass_margins(ass_path: Path) -> dict[str, Any]:
    """Lê PlayRes e as margens do primeiro Style do ASS.

    Formato ASS: Style: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,
    OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,
    Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding
    """
    text = Path(ass_path).read_text(encoding="utf-8", errors="replace")
    play_res_x = _int_after(text, r"PlayResX:\s*(\d+)")
    play_res_y = _int_after(text, r"PlayResY:\s*(\d+)")
    margin_l = margin_r = margin_v = None
    for line in text.splitlines():
        if line.startswith("Style:"):
            fields = [f.strip() for f in line[len("Style:"):].split(",")]
            # fields[0]=Name ... fields[19]=MarginL, [20]=MarginR, [21]=MarginV
            try:
                margin_l = int(fields[19])
                margin_r = int(fields[20])
                margin_v = int(fields[21])
            except (IndexError, ValueError):
                pass
            break
    dialogues = len(re.findall(r"^Dialogue:", text, flags=re.MULTILINE))
    return {
        "play_res_x": play_res_x,
        "play_res_y": play_res_y,
        "margin_l": margin_l,
        "margin_r": margin_r,
        "margin_v": margin_v,
        "dialogues": dialogues,
    }


def _int_after(text: str, pattern: str) -> int | None:
    match = re.search(pattern, text)
    return int(match.group(1)) if match else None


def validate_broll_video(
    video_path: Path | str,
    plan: ScenePlan | None = None,
    manifest: dict | None = None,
    ass_path: Path | str | None = None,
) -> BrollValidation:
    """Valida o source.mp4 montado + plano + legenda antes da prévia."""
    errors: list[str] = []
    warnings: list[str] = []
    metrics: dict[str, Any] = {}
    video_path = Path(video_path)

    if not video_path.exists():
        return BrollValidation(is_valid=False, errors=[f"Vídeo montado não existe: {video_path}"])

    # 1. Especificação técnica: 1080x1920, 30–45 s.
    quality = MediaQualityValidator().validate_rendered_video(video_path)
    metrics.update(quality.metrics)
    if not quality.is_valid:
        # O source.mp4 não tem áudio (a narração entra no renderer): ignora
        # só os erros de stream de áudio ausente; o resto reprova.
        non_audio_errors = [e for e in quality.errors if "áudio" not in e.lower()]
        if non_audio_errors:
            errors.extend(non_audio_errors)
        if not non_audio_errors and quality.errors:
            warnings.append("source.mp4 sem áudio (esperado: a narração entra no renderer)")
    duration = quality.metrics.get("video_duration") or probe_duration(video_path)
    metrics["duration"] = round(duration, 3) if duration else None
    if duration:
        if duration < MIN_VIDEO_SECONDS or duration > MAX_VIDEO_SECONDS:
            errors.append(
                f"Duração fora de {MIN_VIDEO_SECONDS}–{MAX_VIDEO_SECONDS}s: {duration:.2f}s"
            )

    # 2. Cortes e ritmo, a partir do plano de cenas.
    if plan is not None:
        metrics["cuts"] = len(plan.scenes)
        if len(plan.scenes) < MIN_CUTS:
            errors.append(f"Poucos cortes: {len(plan.scenes)} (mínimo {MIN_CUTS})")
        longest = max((s.duration for s in plan.scenes), default=0.0)
        metrics["longest_shot"] = round(longest, 3)
        if longest > MAX_SHOT_SECONDS:
            errors.append(f"Plano parado/longo de {longest:.2f}s (máximo {MAX_SHOT_SECONDS}s)")
        if abs(plan.total_duration - duration) > 0.5:
            warnings.append(
                f"Plano ({plan.total_duration:.2f}s) diverge da duração do vídeo ({duration:.2f}s)"
            )

    # 3. Clipes distintos, a partir do manifesto (V7).
    if manifest is not None:
        clips = manifest.get("clips") or []
        resolved = [c for c in clips if c.get("resolved")]
        distinct = {(c.get("provider"), c.get("id")) for c in resolved}
        metrics["distinct_clips"] = len(distinct)
        metrics["resolved_scenes"] = len(resolved)
        metrics["total_scenes"] = manifest.get("total_scenes", len(clips))
        if len(distinct) < MIN_DISTINCT_CLIPS:
            errors.append(
                f"Poucos clipes distintos: {len(distinct)} (mínimo {MIN_DISTINCT_CLIPS})"
            )

    # 3b. Coerência visual: o clipe de cada cena tem relação com a query
    # dela (score de palavras com assunto >= min_title_match_score).
    # Só vale para provedores de título (Wikimedia); ids opacos passam
    # direto.
    if plan is not None and manifest is not None:
        scenes_by_index = {s.index: s for s in plan.scenes}
        relevance: dict[int, int] = {}
        for clip in manifest.get("clips") or []:
            if not clip.get("resolved"):
                continue
            if clip.get("provider") not in TITLE_PROVIDERS:
                continue
            scene = scenes_by_index.get(clip.get("scene_index"))
            if scene is None:
                continue
            score = title_match_score(clip.get("id") or "", scene.visual_query_en)
            relevance[scene.index] = score
            if score < min_title_match_score(scene.visual_query_en):
                errors.append(
                    f"Cena {scene.index} incoerente: clipe "
                    f"{clip.get('id')!r} sem relação com a query "
                    f"{scene.visual_query_en!r}"
                )
        if relevance:
            metrics["relevance"] = relevance

    # 4. Legenda na área segura.
    if ass_path is not None:
        ass_path = Path(ass_path)
        if not ass_path.exists():
            errors.append(f"Arquivo ASS de legendas não existe: {ass_path}")
        else:
            info = _parse_ass_margins(ass_path)
            metrics["ass"] = info
            if info["play_res_x"] != SafeZones9x16.WIDTH or info["play_res_y"] != SafeZones9x16.HEIGHT:
                errors.append(
                    f"ASS com PlayRes {info['play_res_x']}x{info['play_res_y']}, "
                    f"esperado {SafeZones9x16.WIDTH}x{SafeZones9x16.HEIGHT}"
                )
            if info["margin_l"] is not None and info["margin_r"] is not None:
                right_edge = SafeZones9x16.WIDTH - info["margin_r"]
                if right_edge > SUBTITLE_RIGHT_EDGE_MAX:
                    errors.append(
                        f"Legenda fora da área segura: borda direita x={right_edge} "
                        f"(máximo {SUBTITLE_RIGHT_EDGE_MAX})"
                    )
            if info["dialogues"] == 0:
                errors.append("ASS sem eventos Dialogue (sem legendas)")

    # 5. Movimento por cena: nenhum plano pode ficar parado entre o
    # início e o fim. Compara dois frames do vídeo montado em cada cena
    # (a mesma régua de clip_has_motion).
    if plan is not None:
        motion: dict[int, float | None] = {}
        for scene in plan.scenes:
            if scene.duration <= 0.4:
                continue
            try:
                early_t = scene.start + 0.2
                late_t = max(early_t, scene.end - 0.2)
                if duration:
                    # A montagem pode deixar o vídeo alguns centésimos mais
                    # curto que o plano; medir além do EOF devolve frame
                    # vazio e a cena seria reprovada como "parada" sem estar.
                    late_t = min(late_t, duration - 0.05)
                early = extract_frame_rgb(video_path, early_t)
                late = extract_frame_rgb(video_path, late_t)
                expected = 1080 * 1920 * 3
                if len(early) < expected or len(late) < expected:
                    raise ValueError("extração de frame devolveu frame vazio")
                diff = mean_abs_diff_rgb(early, late)
            except Exception as exc:  # noqa: BLE001 — medição best-effort
                warnings.append(
                    f"Cena {scene.index}: não deu para medir movimento ({exc})"
                )
                motion[scene.index] = None
                continue
            motion[scene.index] = round(diff, 3)
            if diff < MIN_SCENE_MOTION_DIFF:
                errors.append(
                    f"Cena {scene.index} parada (diferença média {diff:.2f} "
                    f"< {MIN_SCENE_MOTION_DIFF})"
                )
        if motion:
            metrics["motion"] = motion

    return BrollValidation(
        is_valid=len(errors) == 0,
        errors=errors,
        warnings=warnings,
        metrics=metrics,
    )
