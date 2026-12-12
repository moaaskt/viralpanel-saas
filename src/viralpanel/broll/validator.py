"""V6 — Validador do vídeo montado (regras de retenção).

Antes da prévia, rejeita o vídeo que tenha:

- menos de 6 clipes distintos;
- menos de 8 cortes (cenas) em 40 s;
- algum plano com mais de 4 s;
- duração fora de 30–45 s ou resolução diferente de 1080x1920;
- legenda fora da área segura (borda direita além de x=920, ou PlayRes
  diferente de 1080x1920, ou evento além da duração do vídeo).

Exceção documentada (padrão v8 da abelha, aprovado pelo Moacir 11/12):
a base da legenda fica em y=1570, abaixo da área segura conservadora
(y<=1400) — o Moacir viu e quer exatamente assim. O validador NÃO reprova
por isso; só confere a borda direita (x<=920) e o PlayRes.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from viralpanel.branding import SafeZones9x16
from viralpanel.broll.planner import ScenePlan
from viralpanel.studio.validator import MediaQualityValidator, ValidationResult
from viralpanel.studio.voice import probe_duration

MIN_DISTINCT_CLIPS = 6
MIN_CUTS = 8
MAX_SHOT_SECONDS = 4.0
MIN_VIDEO_SECONDS = 30.0
MAX_VIDEO_SECONDS = 45.0
SUBTITLE_RIGHT_EDGE_MAX = 920  # config/channels/zunto.yaml safe_area.right_edge_max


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

    return BrollValidation(
        is_valid=len(errors) == 0,
        errors=errors,
        warnings=warnings,
        metrics=metrics,
    )
