"""Módulo Central de Identidade Visual e Safe Zones da marca ZUNTO!.

Fonte única de verdade para constantes visuais, cores oficiais, safe zones 9:16
e conversão de cores para legendas e composição FFmpeg.
"""
from dataclasses import dataclass
import os
from pathlib import Path
from typing import Final, Literal


class FontResolutionError(RuntimeError):
    """Lançada quando nenhuma fonte homologada for encontrada ou configurável para o libass."""


@dataclass(frozen=True)
class ResolvedFont:
    """Contrato formal da fonte tipográfica resolvida para o pipeline audiovisual."""

    font_path: Path
    fonts_dir: Path
    font_name: str
    variant: Literal["montserrat", "dejavu_sans"]


@dataclass(frozen=True)
class ZuntoPalette:
    """Paleta de cores oficial da marca ZUNTO!."""

    DEEP_BLACK: Final[str] = "#0A0A0A"     # Preto profundo (fundo, caixas opacas)
    IMPACT_YELLOW: Final[str] = "#FACC15"  # Amarelo de alto impacto (destaques, bordas, ênfases)
    PURE_WHITE: Final[str] = "#FFFFFF"     # Branco puro (texto primário)
    DARK_NEUTRAL: Final[str] = "#1A1A1A"   # Cinza escuro neutro (cards, detalhes secundários)
    PURE_BLACK: Final[str] = "#000000"     # Preto puro (contorno da legenda no padrão 12/12)
    MASTER_YELLOW: Final[str] = "#FFD400"  # Amarelo do padrão do Zunto (legendas, borda do avatar)


@dataclass(frozen=True)
class ZuntoTypography:
    """Especificações tipográficas para resolução base 1080x1920."""

    PRIMARY_FONT: Final[str] = "Montserrat"
    FALLBACK_FONT: Final[str] = "DejaVu Sans"
    # PADRÃO DO ZUNTO (12/12, decisão do Moacir — substitui o v8 da abelha
    # de 11/12): legenda 58px, máx 2 linhas, SEM caixa preta — texto na cor
    # do nicho (amarelo #FFD400 no Zunto) com borda preta 8, alinhado à
    # direita junto do avatar (MarginR 360, base y=1660). Um cartão por
    # frase; a fonte pode cair até o piso (42px) se um trecho não couber
    # em 2 linhas — nunca abaixo disso; se nem assim couber, o trecho é
    # dividido em dois cartões.
    SUBTITLE_FONT_SIZE: Final[int] = 58
    SUBTITLE_MIN_FONT_SIZE: Final[int] = 42
    TITLE_FONT_SIZE: Final[int] = 84
    SUBTITLE_MAX_CHARS_PER_LINE: Final[int] = 22  # típico 19–22 conforme o texto a 58px na caixa de 680px; o limite efetivo é a largura medida em pixels
    SUBTITLE_MAX_LINES: Final[int] = 2


@dataclass(frozen=True)
class SafeZones9x16:
    """Referências defensivas conservadoras configuráveis de safe zone em 1080x1920.

    Projetadas para maximizar compatibilidade entre variações de interface do
    TikTok, Instagram Reels e YouTube Shorts (iOS/Android e diferentes proporções de tela).
    """

    WIDTH: Final[int] = 1080
    HEIGHT: Final[int] = 1920

    # Margens de segurança da UI mobile (referências defensivas conservadoras configuráveis)
    TOP_MARGIN: Final[int] = 220       # Evitar ícones de busca, abas 'Seguindo/Para Você'
    BOTTOM_MARGIN: Final[int] = 340    # Evitar descrição, áudio giratório e barra de navegação
    RIGHT_MARGIN: Final[int] = 140     # Evitar botões de like, comentários, salvar e compartilhar
    LEFT_MARGIN: Final[int] = 48       # Margem lateral esquerda segura base

    # Área segura master TikTok (1080x1920): conteúdo entre x 120-960 e
    # y 240-1248. A borda direita de qualquer legenda não passa de x=960.
    # Exceções deliberadas (pedido do Moacir, padrão do Zunto 12/12): a
    # base da legenda (y=1660) e o avatar (x 775-940, y 1620-1785) ficam
    # ABAIXO da área segura conservadora, na zona de botões/descrição das
    # redes — o Moacir viu e quer exatamente assim; NÃO subir por conta
    # própria; se alguma rede cobrir, avisar antes de mudar qualquer medida.
    # O avatar fica embaixo à DIREITA, PEQUENO (165px, tipo marca d'água),
    # e a legenda à direita dele, junto do avatar.
    SAFE_ZONE_TOP: Final[int] = 240
    SAFE_ZONE_BOTTOM: Final[int] = 1248
    SAFE_ZONE_RIGHT_EDGE_MAX: Final[int] = 960

    # Zonas calibradas de legendas (padrão do Zunto, 12/12 — gato v7):
    # texto na cor do nicho, borda preta 8, SEM caixa, alinhado à direita
    # junto do avatar (borda direita x=720, ~55px do avatar), base y=1660,
    # altura máx ~140px (2 linhas a 58px). MarginV=260 -> base do texto
    # em y=1660. Y_MIN/Y_MAX são os limites nominais do texto
    # (ver test_branding.py).
    SUBTITLE_MARGIN_V: Final[int] = 260
    SUBTITLE_MARGIN_RIGHT: Final[int] = 360
    SUBTITLE_MARGIN_LEFT: Final[int] = 40
    SUBTITLE_Y_MIN: Final[int] = 1520
    SUBTITLE_Y_MAX: Final[int] = 1660

    # Avatar Reaction: fixo, PEQUENO 165x165, EMBAIXO à DIREITA — x=775-940,
    # y=1620-1785, borda 6px #FFD400, circular. Medido no vídeo v7 do gato:
    # centro em y≈1702-1712 (altura da tigela), borda direita x=940 (fora
    # do trilho de botões, x>=960). Fica à direita da legenda (que termina
    # em x<=720), com 55px de folga nominal.
    # Bounding box: X in [775, 940], Y in [1620, 1785].
    AVATAR_SIZE: Final[int] = 165
    AVATAR_MARGIN_LEFT: Final[int] = 775
    AVATAR_MARGIN_TOP: Final[int] = 1620

    # Palco Cinematic Backdrop (foreground + plano de fundo desfocado)
    STAGE_FG_Y_TOP: Final[int] = 240
    STAGE_FG_MAX_H: Final[int] = 900
    STAGE_BACKDROP_BLUR: Final[str] = "20:5"
    STAGE_BACKDROP_BRIGHTNESS: Final[float] = -0.15
    STAGE_BACKDROP_CONTRAST: Final[float] = 0.9


@dataclass(frozen=True)
class BrandGuidelines:
    """Diretrizes editoriais e slogan da marca ZUNTO!."""

    BRAND_NAME: Final[str] = "ZUNTO!"
    SLOGAN: Final[str] = "Você não sabia. Agora sabe."
    TONE_OF_VOICE: Final[str] = "Direto, maduro, confiante, provocativo e livre de clichês motivacionais rasos."


_HEX_CHARS = set("0123456789abcdefABCDEF")


def hex_to_ass_color(hex_color: str, alpha_hex: str = "00") -> str:
    """Converte cor Hex (#RRGGBB ou #RRGGBBAA) para formato ASS BGR (&HAABBGGRR&).

    Args:
        hex_color: String contendo cor hexadecimal (ex: "#FACC15", "FACC15", "#FACC1580").
        alpha_hex: Canal alpha opcional de 2 dígitos em hexadecimal (padrão "00" = opaco no ASS).

    Returns:
        String formatada no padrão ASS BGR com delimitadores: &HAABBGGRR&.

    Raises:
        ValueError: Caso o formato hexadecimal seja inválido ou contenha caracteres não-hexadecimais.
    """
    cleaned = hex_color.strip().lstrip("#")
    if not cleaned or not all(c in _HEX_CHARS for c in cleaned):
        raise ValueError(
            f"Formato de cor Hex inválido: {hex_color!r}. Esperado #RRGGBB ou #RRGGBBAA com caracteres válidos."
        )

    if len(cleaned) == 6:
        r, g, b = cleaned[0:2], cleaned[2:4], cleaned[4:6]
        raw_a = alpha_hex.strip().lstrip("&Hh")
        if len(raw_a) == 2 and all(c in _HEX_CHARS for c in raw_a):
            a = raw_a
        else:
            a = "00"
    elif len(cleaned) == 8:
        r, g, b, a = cleaned[0:2], cleaned[2:4], cleaned[4:6], cleaned[6:8]
    else:
        raise ValueError(
            f"Formato de cor Hex inválido: {hex_color!r}. Esperado comprimento de 6 ou 8 dígitos hexadecimais."
        )

    return f"&H{a.upper()}{b.upper()}{g.upper()}{r.upper()}&"


def _infer_font_metadata(font_path: Path) -> tuple[str, Literal["montserrat", "dejavu_sans"]]:
    """Infere família ASS e variante homologada a partir do arquivo TTF."""
    if "dejavu" in font_path.name.lower():
        return ZuntoTypography.FALLBACK_FONT, "dejavu_sans"
    return ZuntoTypography.PRIMARY_FONT, "montserrat"


def _build_font_candidates(
    custom_font_path: Path | str | None = None,
) -> list[tuple[Path, str, Literal["montserrat", "dejavu_sans"]]]:
    """Constrói a lista ordenada de caminhos homologados para resolução tipográfica."""
    candidates: list[tuple[Path, str, Literal["montserrat", "dejavu_sans"]]] = []
    seen: set[str] = set()

    def _add(path: Path, font_name: str, variant: Literal["montserrat", "dejavu_sans"]) -> None:
        key = os.path.normcase(os.path.abspath(str(path)))
        if key not in seen:
            seen.add(key)
            candidates.append((path, font_name, variant))

    # 1. Caminho customizado explícito
    if custom_font_path is not None and str(custom_font_path).strip():
        custom_p = Path(custom_font_path)
        c_name, c_var = _infer_font_metadata(custom_p)
        _add(custom_p, c_name, c_var)

    # 2. Ativo versionado no repositório (assets/fonts/Montserrat-Bold.ttf)
    repo_root = Path(__file__).resolve().parents[2]
    _add(
        repo_root / "assets" / "fonts" / "Montserrat-Bold.ttf",
        ZuntoTypography.PRIMARY_FONT,
        "montserrat",
    )
    _add(
        Path.cwd() / "assets" / "fonts" / "Montserrat-Bold.ttf",
        ZuntoTypography.PRIMARY_FONT,
        "montserrat",
    )

    # 3. Instalação local Windows
    _add(
        Path("C:/Windows/Fonts/Montserrat-Bold.ttf"),
        ZuntoTypography.PRIMARY_FONT,
        "montserrat",
    )
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        _add(
            Path(local_app_data) / "Microsoft" / "Windows" / "Fonts" / "Montserrat-Bold.ttf",
            ZuntoTypography.PRIMARY_FONT,
            "montserrat",
        )

    # 4. Instalação Linux
    _add(
        Path("/usr/share/fonts/truetype/montserrat/Montserrat-Bold.ttf"),
        ZuntoTypography.PRIMARY_FONT,
        "montserrat",
    )
    _add(
        Path.home() / ".local" / "share" / "fonts" / "Montserrat-Bold.ttf",
        ZuntoTypography.PRIMARY_FONT,
        "montserrat",
    )

    # 5. Fallback homologado DejaVuSans-Bold
    _add(
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
        ZuntoTypography.FALLBACK_FONT,
        "dejavu_sans",
    )
    _add(
        Path("C:/Windows/Fonts/DejaVuSans-Bold.ttf"),
        ZuntoTypography.FALLBACK_FONT,
        "dejavu_sans",
    )

    return candidates


def resolve_typography_font(custom_font_path: Path | str | None = None) -> ResolvedFont:
    """Resolve a fonte tipográfica homologada segundo ordem estrita de prioridade.

    Política fail-closed: se nenhum arquivo TTF homologado for encontrado em disco,
    levanta FontResolutionError detalhando caminhos verificados e instrução de
    provisionamento explícito. Nunca retorna None e nunca delega silenciosamente.
    """
    candidates = _build_font_candidates(custom_font_path=custom_font_path)
    searched_paths: list[str] = []

    for candidate_path, font_name, variant in candidates:
        searched_paths.append(str(candidate_path))
        if candidate_path.is_file():
            resolved_path = candidate_path.resolve()
            return ResolvedFont(
                font_path=resolved_path,
                fonts_dir=resolved_path.parent,
                font_name=font_name,
                variant=variant,
            )

    raise FontResolutionError(
        "Nenhuma fonte tipográfica homologada (Montserrat-Bold.ttf ou DejaVuSans-Bold.ttf) "
        f"foi encontrada. Caminhos pesquisados: {', '.join(searched_paths)}. "
        "Provisione explicitamente as fontes no ambiente antes de renderizar: "
        "sudo apt-get install -y fonts-dejavu-core fonts-montserrat"
    )
