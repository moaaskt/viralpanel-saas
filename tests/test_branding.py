"""Testes unitários e de renderização tipográfica para o módulo central de Branding ZUNTO!."""
from dataclasses import FrozenInstanceError
from pathlib import Path
import re
import shutil
import subprocess
from typing import get_type_hints

import pytest

from viralpanel.studio.validator import check_subtitle_avatar_non_overlap
import viralpanel.branding as branding_module
from viralpanel.branding import (
    BrandGuidelines,
    FontResolutionError,
    ResolvedFont,
    SafeZones9x16,
    ZuntoPalette,
    ZuntoTypography,
    hex_to_ass_color,
    resolve_typography_font,
)


def test_zunto_palette_constants():
    """Valida constantes da paleta oficial ZUNTO! per D-10 e BRND-01."""
    palette = ZuntoPalette()
    assert palette.DEEP_BLACK == "#0A0A0A"
    assert palette.IMPACT_YELLOW == "#FACC15"
    assert palette.PURE_WHITE == "#FFFFFF"
    assert palette.DARK_NEUTRAL == "#1A1A1A"
    assert palette.PURE_BLACK == "#000000"
    assert palette.MASTER_YELLOW == "#FFD400"

    # Valida imutabilidade
    with pytest.raises(FrozenInstanceError):
        palette.IMPACT_YELLOW = "#000000"


def test_zunto_typography_constants():
    """Valida especificações tipográficas calibradas para 1080x1920."""
    typography = ZuntoTypography()
    assert typography.PRIMARY_FONT == "Montserrat"
    assert typography.FALLBACK_FONT == "DejaVu Sans"
    assert typography.SUBTITLE_FONT_SIZE == 58
    assert typography.SUBTITLE_MIN_FONT_SIZE == 42
    assert typography.TITLE_FONT_SIZE == 84
    assert typography.SUBTITLE_MAX_CHARS_PER_LINE == 22
    assert typography.SUBTITLE_MAX_LINES == 2

    # Valida imutabilidade
    with pytest.raises(FrozenInstanceError):
        typography.SUBTITLE_FONT_SIZE = 42


def test_safe_zones_9x16_constants():
    """Valida SafeZones9x16 calibradas para Phase 13.3 como referências conservadoras configuráveis."""
    safe = SafeZones9x16()
    assert safe.WIDTH == 1080
    assert safe.HEIGHT == 1920

    # Referências conservadoras da UI mobile
    assert safe.TOP_MARGIN == 220
    assert safe.BOTTOM_MARGIN == 340
    assert safe.RIGHT_MARGIN == 140
    assert safe.LEFT_MARGIN == 48

    # Área segura master TikTok (1080x1920):
    # conteúdo entre x 120-960 e y 240-1248, borda direita <= x=960.
    assert safe.SAFE_ZONE_TOP == 240
    assert safe.SAFE_ZONE_BOTTOM == 1248
    assert safe.SAFE_ZONE_RIGHT_EDGE_MAX == 960

    # Zonas calibradas de legendas (padrão do Zunto, 12/12 — gato v7) —
    # texto na cor do nicho, borda preta 8, sem caixa, alinhado à direita
    # junto do avatar (borda direita x=720), base y=1660, altura máx ~140
    # (2 linhas a 58px). Base abaixo da área segura conservadora, na zona
    # de descrição, por pedido do Moacir.
    assert safe.SUBTITLE_MARGIN_V == 260
    assert safe.SUBTITLE_MARGIN_RIGHT == 360
    assert safe.SUBTITLE_MARGIN_LEFT == 40
    assert safe.SUBTITLE_Y_MIN == 1520
    assert safe.SUBTITLE_Y_MAX == 1660
    assert safe.SUBTITLE_Y_MIN >= safe.SAFE_ZONE_TOP
    # Base da legenda (1660) abaixo da área segura conservadora (1248) e na
    # zona de descrição por pedido do Moacir (padrão do Zunto, 12/12).
    assert safe.SUBTITLE_Y_MAX > safe.SAFE_ZONE_BOTTOM
    assert safe.SUBTITLE_Y_MAX < 1920
    assert safe.WIDTH - safe.SUBTITLE_MARGIN_RIGHT <= safe.SAFE_ZONE_RIGHT_EDGE_MAX

    # Avatar fixo 165x165 embaixo à DIREITA (X in [775, 940], Y in [1620, 1785])
    assert safe.AVATAR_SIZE == 165
    assert safe.AVATAR_MARGIN_LEFT == 775
    assert safe.AVATAR_MARGIN_TOP == 1620

    # Palco Cinematic Backdrop
    assert safe.STAGE_FG_Y_TOP == 240
    assert safe.STAGE_FG_MAX_H == 900
    assert safe.STAGE_BACKDROP_BLUR == "20:5"
    assert safe.STAGE_BACKDROP_BRIGHTNESS == -0.15
    assert safe.STAGE_BACKDROP_CONTRAST == 0.9

    # Valida tipagem Final em todas as constantes declaradas
    hints = get_type_hints(SafeZones9x16, include_extras=True)
    for field_name, hint in hints.items():
        assert "Final[" in str(hint), f"{field_name} deve ser tipado como Final[...], obtido {hint}"

    # Valida imutabilidade
    with pytest.raises(FrozenInstanceError):
        safe.SUBTITLE_MARGIN_V = 500


def test_brand_guidelines_constants():
    """Valida diretrizes de marca e slogan per D-02 e BRND-02."""
    guidelines = BrandGuidelines()
    assert guidelines.BRAND_NAME == "ZUNTO!"
    assert guidelines.SLOGAN == "Você não sabia. Agora sabe."
    assert "livre de clichês" in guidelines.TONE_OF_VOICE.lower()

    # Valida imutabilidade
    with pytest.raises(FrozenInstanceError):
        guidelines.BRAND_NAME = "OUTRO"


def test_hex_to_ass_color_zunto_palette():
    """Valida conversão de cores hexadecimais para ASS BGR (&HAABBGGRR&)."""
    # Amarelo ZUNTO! (#FACC15 -> R=FA, G=CC, B=15) -> &H0015CCFA&
    assert hex_to_ass_color("#FACC15") == "&H0015CCFA&"

    # Preto Profundo (#0A0A0A) -> &H000A0A0A&
    assert hex_to_ass_color("#0A0A0A") == "&H000A0A0A&"

    # Branco Puro (#FFFFFF) -> &H00FFFFFF&
    assert hex_to_ass_color("#FFFFFF") == "&H00FFFFFF&"

    # Cinza Escuro Neutro (#1A1A1A) -> &H001A1A1A&
    assert hex_to_ass_color("#1A1A1A") == "&H001A1A1A&"

    # Suporte a minúsculas
    assert hex_to_ass_color("#facc15") == "&H0015CCFA&"

    # Sem hashtag inicial
    assert hex_to_ass_color("FACC15") == "&H0015CCFA&"


def test_hex_to_ass_color_alpha_support():
    """Valida conversão com canal alpha customizado e formato 8 dígitos."""
    # Alpha explícito como argumento
    assert hex_to_ass_color("#FACC15", alpha_hex="80") == "&H8015CCFA&"
    assert hex_to_ass_color("#FACC15", alpha_hex="&H80") == "&H8015CCFA&"

    # Formato 8 dígitos #RRGGBBAA -> &HAABBGGRR&
    assert hex_to_ass_color("#FACC1580") == "&H8015CCFA&"
    assert hex_to_ass_color("FACC15FF") == "&HFF15CCFA&"


def test_hex_to_ass_color_invalid_input():
    """Valida tratamento de erro (ValueError) em formatos inválidos per T-09-01."""
    with pytest.raises(ValueError, match="Formato de cor Hex inválido"):
        hex_to_ass_color("")

    with pytest.raises(ValueError, match="Formato de cor Hex inválido"):
        hex_to_ass_color("#12345")  # 5 dígitos

    with pytest.raises(ValueError, match="Formato de cor Hex inválido"):
        hex_to_ass_color("#1234567")  # 7 dígitos

    with pytest.raises(ValueError, match="Formato de cor Hex inválido"):
        hex_to_ass_color("#GGFFFF")  # caracteres não hexadecimais

    with pytest.raises(ValueError, match="Formato de cor Hex inválido"):
        hex_to_ass_color("invalid_color")


def test_resolve_typography_font_returns_resolved_font_structure():
    """Valida que resolve_typography_font() retorna ResolvedFont imutável e válido."""
    resolved = resolve_typography_font()
    assert isinstance(resolved, ResolvedFont)
    assert resolved.font_path.is_file()
    assert resolved.fonts_dir.is_dir()
    assert resolved.font_path.parent == resolved.fonts_dir
    assert resolved.font_name in (ZuntoTypography.PRIMARY_FONT, ZuntoTypography.FALLBACK_FONT)
    assert resolved.variant in ("montserrat", "dejavu_sans")

    with pytest.raises(FrozenInstanceError):
        resolved.font_name = "Arial"


def test_resolve_typography_font_custom_dejavu_fallback(tmp_path):
    """Valida reconhecimento de variante DejaVu Sans quando caminho aponta para DejaVuSans-Bold.ttf."""
    fake_dejavu = tmp_path / "DejaVuSans-Bold.ttf"
    fake_dejavu.write_bytes(b"TTF-DUMMY")

    resolved = resolve_typography_font(custom_font_path=fake_dejavu)
    assert resolved.font_path == fake_dejavu.resolve()
    assert resolved.fonts_dir == fake_dejavu.resolve().parent
    assert resolved.font_name == "DejaVu Sans"
    assert resolved.variant == "dejavu_sans"


def test_resolve_typography_font_fail_closed(monkeypatch):
    """Política fail-closed: levanta FontResolutionError se nenhuma fonte homologada existir."""
    monkeypatch.setattr(branding_module.Path, "is_file", lambda self: False)

    with pytest.raises(FontResolutionError) as exc_info:
        resolve_typography_font()

    msg = str(exc_info.value)
    assert "Montserrat-Bold.ttf" in msg
    assert "DejaVuSans-Bold.ttf" in msg
    assert "fonts-dejavu-core" in msg
    assert "fonts-montserrat" in msg


def test_avatar_safe_zone_conformance():
    """Comprova X_avatar_min=775 e X_avatar_max=940, Y em [1620, 1785], embaixo
    à DIREITA, pequeno tipo marca d'água (165px) — padrão do Zunto (12/12,
    gato v7), por pedido do Moacir.
    Exceção deliberada à borda direita da área segura (x<=960): o avatar fica
    na zona de botões/descrição (direita 940, a 140px da borda) e abaixo da
    área segura (y até 1785); o Moacir viu e quer exatamente assim."""
    safe = SafeZones9x16()
    x_avatar_min = safe.AVATAR_MARGIN_LEFT
    x_avatar_max = safe.AVATAR_MARGIN_LEFT + safe.AVATAR_SIZE

    assert x_avatar_min == 775
    assert x_avatar_max == 940
    assert safe.WIDTH - x_avatar_max == 140  # 140px da borda direita
    assert safe.AVATAR_MARGIN_TOP + safe.AVATAR_SIZE == 1785
    # Avatar 165px, mais abaixo que o v8: o topo dele (1620) fica abaixo do
    # topo da legenda (1520) e a base (1785) abaixo da base da legenda (1660);
    # a separação legenda/avatar é horizontal, não vertical.
    assert safe.AVATAR_MARGIN_TOP > safe.SUBTITLE_Y_MIN
    assert safe.AVATAR_MARGIN_TOP + safe.AVATAR_SIZE >= safe.SUBTITLE_Y_MAX


def test_avatar_vertical_conformance():
    """Comprova Y_avatar_min=1620 e Y_avatar_max=1785, na altura da base da
    legenda [1520, 1660] (o centro do avatar, y=1702, fica junto da base
    y=1660) e dentro da zona de botões/descrição por pedido do
    Moacir (abaixo da área segura conservadora)."""
    safe = SafeZones9x16()
    y_avatar_min = safe.AVATAR_MARGIN_TOP
    y_avatar_max = safe.AVATAR_MARGIN_TOP + safe.AVATAR_SIZE

    assert y_avatar_min == 1620
    assert y_avatar_max == 1785
    assert y_avatar_min < safe.SUBTITLE_Y_MAX  # avatar começa antes da base da legenda
    assert y_avatar_max >= safe.SUBTITLE_Y_MAX  # e termina abaixo da base da legenda
    assert y_avatar_max < 1920


def test_subtitle_and_avatar_no_overlap_with_outline():
    """Prova: avatar (x 775-940, y 1620-1785) e legendas (x 40-720, y 1520-1660)
    não se sobrepõem — a separação é HORIZONTAL (55px nominais entre a borda
    direita da legenda e a borda esquerda do avatar; 47px com o outline de
    8px da borda preta), porque a legenda fica embaixo à esquerda e o avatar
    embaixo à direita, lado a lado."""
    safe = SafeZones9x16()
    box_padding = 8  # borda preta do texto (BorderStyle=1, sem caixa)
    x_text_min = safe.SUBTITLE_MARGIN_LEFT
    x_text_max = safe.WIDTH - safe.SUBTITLE_MARGIN_RIGHT
    x_box_max = x_text_max + box_padding
    x_avatar_min = safe.AVATAR_MARGIN_LEFT
    y_avatar_min = safe.AVATAR_MARGIN_TOP
    y_avatar_max = y_avatar_min + safe.AVATAR_SIZE

    assert x_text_min == 40
    assert x_text_max == 720
    assert x_box_max == 728
    assert x_box_max <= safe.SAFE_ZONE_RIGHT_EDGE_MAX
    assert x_avatar_min == 775
    assert x_avatar_min - x_box_max == 47  # folga horizontal nominal legenda -> avatar
    assert y_avatar_min < safe.SUBTITLE_Y_MAX  # avatar começa antes da base da legenda
    assert y_avatar_max == 1785
    # Sem sobreposição AABB sem padding (folga nominal de 47px com outline,
    # 55px sem outline); a separação é horizontal.
    assert check_subtitle_avatar_non_overlap(
        (x_text_min, safe.SUBTITLE_Y_MIN, x_text_max, safe.SUBTITLE_Y_MAX),
        (x_avatar_min, y_avatar_min, x_avatar_min + safe.AVATAR_SIZE, y_avatar_max),
        box_padding=0,
    ) is True


def test_stage_fg_conformance():
    """Valida que o stage foreground respeita topo >= 220px e termina acima das legendas (< 1466px).

    Com a geometria do padrão v8 da abelha (legenda com topo em y=1466), a
    invariante original volta a valer: o palco (que termina em y=1140)
    termina acima do topo da legenda e dentro da área segura (< 1248px).
    """
    safe = SafeZones9x16()
    assert safe.STAGE_FG_Y_TOP > safe.TOP_MARGIN
    assert safe.STAGE_FG_Y_TOP + safe.STAGE_FG_MAX_H == 1140
    assert safe.STAGE_FG_Y_TOP + safe.STAGE_FG_MAX_H < safe.SUBTITLE_Y_MIN
    assert safe.STAGE_FG_Y_TOP + safe.STAGE_FG_MAX_H < safe.SAFE_ZONE_BOTTOM


def test_subtitle_box_dimensions_with_real_font_measurement(tmp_path):
    """Valida via renderização ASS real FFmpeg/libass (fontselect + pixels rgb24)
    que o texto (amarelo, borda preta 8, sem caixa) fica com a direita <= 728px
    e sem caixa preta sólida — padrão do Zunto (12/12)."""
    assert shutil.which("ffmpeg") is not None, "FFmpeg deve estar disponível no ambiente de teste."

    resolved_font = resolve_typography_font()
    safe = SafeZones9x16()
    box_padding = 8  # borda preta do texto (BorderStyle=1, sem caixa)
    escaped_fontsdir = (
        str(resolved_font.fonts_dir).replace("\\", "/").replace(":", "\\:")
    )

    cues = [
        ("0:00:00.00", "0:00:01.00", "O desenvolvimento tecnológico extraordinariamente"),
        ("0:00:01.00", "0:00:02.00", "Transformação digital exige responsabilidade"),
        ("0:00:02.00", "0:00:03.00", "Decisão inconstitucionalmente contestada hoje"),
        ("0:00:03.00", "0:00:04.00", "Extraordinariamente relevante para você"),
        ("0:00:04.00", "0:00:05.00", "Desenvolvimento exige responsabilidade real"),
    ]

    forbidden_system_fallbacks = ("arial", "liberation", "tahoma", "segoe", "times new roman")

    for font_size in (58, 64):
        ass_path = tmp_path / f"subtitles_{font_size}.ass"
        raw_path = tmp_path / f"frame_{font_size}.rgb"

        events_lines = "\n".join(
            f"Dialogue: 0,{start},{end},Default,,0,0,0,,{text}"
            for start, end, text in cues
        )
        ass_content = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {safe.WIDTH}
PlayResY: {safe.HEIGHT}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{resolved_font.font_name},{font_size},&H0000D4FF&,&H0000D4FF&,&H00000000&,&H00000000&,-1,0,0,0,100,100,0,0,1,{box_padding},0,3,{safe.SUBTITLE_MARGIN_LEFT},{safe.SUBTITLE_MARGIN_RIGHT},{safe.SUBTITLE_MARGIN_V},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
{events_lines}
"""
        ass_path.write_text(ass_content, encoding="utf-8")
        escaped_ass = str(ass_path.resolve()).replace("\\", "/").replace(":", "\\:")

        proc = subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-loglevel",
                "verbose",
                "-f",
                "lavfi",
                "-i",
                f"color=c=magenta:s={safe.WIDTH}x{safe.HEIGHT}:r=1:d=5",
                "-vf",
                f"ass='{escaped_ass}':fontsdir='{escaped_fontsdir}'",
                "-frames:v",
                "5",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "rgb24",
                str(raw_path),
            ],
            capture_output=True,
            text=True,
            check=True,
        )

        stderr = proc.stderr
        fontselect_lines = [line for line in stderr.splitlines() if "fontselect:" in line]
        assert fontselect_lines, f"Log fontselect do libass ausente no stderr:\n{stderr}"

        expected_pattern = re.compile(
            rf"fontselect:\s*\({re.escape(resolved_font.font_name)},\s*700,\s*0\)\s*->\s*.*{re.escape(resolved_font.font_path.stem)}",
            re.IGNORECASE,
        )
        assert any(expected_pattern.search(line) for line in fontselect_lines), (
            f"libass não selecionou a fonte esperada {resolved_font.font_path.stem}: {fontselect_lines}"
        )
        for line in fontselect_lines:
            lower_line = line.lower()
            for forbidden in forbidden_system_fallbacks:
                assert forbidden not in lower_line, (
                    f"Fallback espúrio detectado no fontselect: {line}"
                )

        if "Using font provider directwrite" in stderr:
            assert any(
                "Loading font file" in line and resolved_font.font_path.name in line
                for line in stderr.splitlines()
            ), f"Esperado log 'Loading font file' para {resolved_font.font_path.name}"

        raw_bytes = raw_path.read_bytes()
        frame_size = safe.WIDTH * safe.HEIGHT * 3
        assert len(raw_bytes) == frame_size * len(cues)

        for cue_idx in range(len(cues)):
            frame_offset = cue_idx * frame_size
            max_x = -1
            min_x = safe.WIDTH
            box_pixels = 0

            # Inspeciona a metade inferior completa (Y=1000..1920) para máxima cobertura
            for y in range(1000, safe.HEIGHT):
                row_start = frame_offset + y * safe.WIDTH * 3
                for x in range(safe.WIDTH):
                    idx = row_start + x * 3
                    r = raw_bytes[idx]
                    g = raw_bytes[idx + 1]
                    b = raw_bytes[idx + 2]
                    # Fundo magenta puro = (255, 0, 255)
                    if abs(r - 255) > 15 or g > 15 or abs(b - 255) > 15:
                        if x > max_x:
                            max_x = x
                        if x < min_x:
                            min_x = x
                        # Caixa preta sólida sobre magenta ~= (0, 0, 0)
                        if r <= 40 and g <= 40 and b <= 40:
                            box_pixels += 1

            # Pixels escuros = só o contorno preto do texto (sem caixa sólida):
            # tem que existir (borda visível), mas ser uma fração pequena da área.
            assert box_pixels > 200, (
                f"Fontsize {font_size}, cue {cue_idx}: contorno preto #000000 não detectado."
            )
            assert box_pixels < 0.05 * (safe.WIDTH * (safe.HEIGHT - 1000)), (
                f"Fontsize {font_size}, cue {cue_idx}: pixels escuros demais "
                f"({box_pixels}) — parece caixa preta sólida, não contorno."
            )
            assert max_x <= 728, (
                f"Fontsize {font_size}, cue {cue_idx} ({cues[cue_idx][2]!r}): "
                f"pixel do texto atingiu X={max_x} > 728px."
            )
            assert safe.SAFE_ZONE_RIGHT_EDGE_MAX - max_x >= 24, (
                f"Folga até a borda direita da área segura (x=960) inferior a 24px: max_x={max_x}"
            )
            assert min_x >= safe.SUBTITLE_MARGIN_LEFT - box_padding - 4


def test_subtitle_vertical_optical_alignment_with_avatar(tmp_path):
    """Mede empiricamente no libass a contenção vertical da legenda (2 linhas e 1 linha)
    na zona [1466, 1570] (+ outline de 16px abaixo da base), abaixo da área segura
    conservadora (1248) e na zona de descrição por pedido do Moacir (padrão v8
    da abelha), e a folga até a borda direita (x<=656, bem dentro de x<=960).
    O avatar é fixo embaixo à direita, então a invariante é a contenção na zona
    de legendas — não mais o alinhamento com o centro do avatar."""
    assert shutil.which("ffmpeg") is not None, "FFmpeg deve estar disponível no ambiente de teste."

    resolved_font = resolve_typography_font()
    safe = SafeZones9x16()
    box_padding = 16
    escaped_fontsdir = str(resolved_font.fonts_dir).replace("\\", "/").replace(":", "\\:")

    cues = [
        ("0:00:00.00", "0:00:01.00", "Evidências fósseis de escamas atribuídas"),  # 2 linhas
        ("0:00:01.00", "0:00:02.00", "Você não sabia."),  # 1 linha
    ]
    events_lines = "\n".join(
        f"Dialogue: 0,{start},{end},Default,,0,0,0,,{text}"
        for start, end, text in cues
    )
    ass_path = tmp_path / "optical_alignment.ass"
    raw_path = tmp_path / "optical_alignment.rgb"
    ass_content = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {safe.WIDTH}
PlayResY: {safe.HEIGHT}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{resolved_font.font_name},{ZuntoTypography.SUBTITLE_FONT_SIZE},&H00FFFFFF&,&H0000D4FF&,&H00000000&,&H00000000&,-1,0,0,0,100,100,0,0,3,{box_padding},0,1,{safe.SUBTITLE_MARGIN_LEFT},{safe.SUBTITLE_MARGIN_RIGHT},{safe.SUBTITLE_MARGIN_V},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
{events_lines}
"""
    ass_path.write_text(ass_content, encoding="utf-8")
    escaped_ass = str(ass_path.resolve()).replace("\\", "/").replace(":", "\\:")

    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"color=c=magenta:s={safe.WIDTH}x{safe.HEIGHT}:r=1:d=2",
            "-vf",
            f"ass='{escaped_ass}':fontsdir='{escaped_fontsdir}'",
            "-frames:v",
            "2",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            str(raw_path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )

    raw_bytes = raw_path.read_bytes()
    frame_size = safe.WIDTH * safe.HEIGHT * 3
    assert len(raw_bytes) == frame_size * 2

    def _measure_box(frame_idx: int) -> tuple[int, int, int, int]:
        offset = frame_idx * frame_size
        min_x, max_x = safe.WIDTH, -1
        min_y, max_y = safe.HEIGHT, -1
        box_pixels = 0
        for y in range(1000, safe.HEIGHT):
            row_start = offset + y * safe.WIDTH * 3
            for x in range(safe.WIDTH):
                idx = row_start + x * 3
                r, g, b = raw_bytes[idx], raw_bytes[idx + 1], raw_bytes[idx + 2]
                # Caixa preta sólida sobre magenta ~= (0, 0, 0)
                if r <= 40 and g <= 40 and b <= 40:
                    box_pixels += 1
                    min_x = min(min_x, x)
                    max_x = max(max_x, x)
                    min_y = min(min_y, y)
                    max_y = max(max_y, y)
        assert box_pixels > 500, f"Caixa opaca não encontrada no frame {frame_idx}"
        return min_x, max_x, min_y, max_y

    # A caixa BorderStyle=3 estende um outline (16px) abaixo da base nominal
    # do texto (SUBTITLE_Y_MAX): a base medida pode chegar a Y_MAX + 16.
    # A base (1570) fica abaixo da área segura conservadora (1248) e na zona
    # de descrição por pedido do Moacir (padrão final do tubarão).
    box_bottom_max = safe.SUBTITLE_Y_MAX + box_padding

    # Frame 0: bloco de 2 linhas contido na zona de legendas [1466, 1570]
    # e com folga até a borda direita (x<=656).
    min_x_2l, max_x_2l, min_y_2l, max_y_2l = _measure_box(0)
    assert min_y_2l >= safe.SUBTITLE_Y_MIN, f"Topo de 2 linhas abaixo do limite: {min_y_2l} < {safe.SUBTITLE_Y_MIN}"
    assert max_y_2l <= box_bottom_max, f"Base de 2 linhas invadiu safe zone: {max_y_2l} > {box_bottom_max}"
    assert max_x_2l <= 656 and (safe.SAFE_ZONE_RIGHT_EDGE_MAX - max_x_2l) >= 24

    # Frame 1: bloco de 1 linha contido na mesma zona, sem forçar alinhamento com o avatar
    # (o avatar é fixo embaixo à direita; a invariante é a contenção na zona de legendas).
    min_x_1l, max_x_1l, min_y_1l, max_y_1l = _measure_box(1)
    assert safe.SUBTITLE_Y_MIN <= min_y_1l <= max_y_1l <= box_bottom_max, (
        f"Bloco de 1 linha [{min_y_1l}, {max_y_1l}] fora da zona de legendas "
        f"[{safe.SUBTITLE_Y_MIN}, {box_bottom_max}]"
    )
    assert max_y_1l <= box_bottom_max, f"Base de 1 linha invadiu safe zone: {max_y_1l} > {box_bottom_max}"
    assert abs(max_y_1l - max_y_2l) <= 4, (
        f"Instabilidade vertical (jumping subtitles): base 1L={max_y_1l} vs base 2L={max_y_2l}"
    )
    assert max_x_1l <= 656 and (safe.SAFE_ZONE_RIGHT_EDGE_MAX - max_x_1l) >= 24

