"""Nichos configuráveis do ViralPanel SaaS.

Cada nicho altera (decisão do Moacir, 11/12/2026 — ampliada no mesmo dia):
  tema          — o que a garimpagem busca (tópicos, hashtags, buscas)
  tom_da_voz    — o tom da narração/roteiro daquele nicho
  cor_da_legenda — a cor de destaque da legenda (palavra-chave), em hexadecimal
  avatar        — qual avatar, tamanho, posição, cor e largura da borda
  legenda       — fonte, tamanho, cor do texto, cor de fundo e posição

Tudo o que o nicho não define usa o padrão v8 do Zunto como fallback.
O nicho "curiosidades" É o Zunto (perfil nº 1): os valores dele reproduzem
exatamente o que já funciona hoje, inclusive a cor #FFD400 da legenda e o
avatar 262px embaixo à direita com borda amarela 6px.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

_HEX_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")

DEFAULT_NICHE_ID = "curiosidades"
DEFAULT_HIGHLIGHT_COLOR = "#FFD400"  # amarelo do padrão v8 da abelha

# Padrão v8 da abelha (11/12, aprovado pelo Moacir): avatar 262px embaixo à
# direita (x=678, y=1361), borda 6px #FFD400; legenda Montserrat Bold 44px,
# texto branco, fundo preto, embaixo à esquerda (base y=1570).
DEFAULT_AVATAR_SIZE = 262
DEFAULT_AVATAR_BORDER_WIDTH = 6
DEFAULT_AVATAR_BORDER_COLOR = "#FFD400"
DEFAULT_AVATAR_POSITION = "inferior-direita"
DEFAULT_SUBTITLE_FONT = "Montserrat"
DEFAULT_SUBTITLE_SIZE = 44
DEFAULT_SUBTITLE_TEXT_COLOR = "#FFFFFF"
DEFAULT_SUBTITLE_BG_COLOR = "#000000"
DEFAULT_SUBTITLE_POSITION = "inferior-esquerda"

AVATAR_POSITIONS = ("inferior-direita", "inferior-esquerda", "superior-direita")
SUBTITLE_POSITIONS = ("inferior-esquerda", "inferior-direita")

# Margens do padrão v8 em 1080x1920: avatar a 140px da borda direita e a
# 297px da borda inferior; legenda a 40px da borda esquerda.
_AVATAR_RIGHT_MARGIN = 140
_AVATAR_BOTTOM_MARGIN = 297
_AVATAR_TOP_Y = 300


@dataclass(frozen=True)
class NicheAvatar:
    """Avatar do nicho: imagem, tamanho, posição e borda. Padrão = v8 Zunto."""

    imagem: str | None = None  # None = avatar padrão do Zunto
    tamanho: int = DEFAULT_AVATAR_SIZE
    posicao: str = DEFAULT_AVATAR_POSITION
    borda_cor: str = DEFAULT_AVATAR_BORDER_COLOR
    borda_largura: int = DEFAULT_AVATAR_BORDER_WIDTH

    def __post_init__(self) -> None:
        if not 120 <= self.tamanho <= 320:
            raise ValueError(
                f"tamanho de avatar inválido: {self.tamanho} (use 120–320px)"
            )
        if self.posicao not in AVATAR_POSITIONS:
            raise ValueError(
                f"posição de avatar inválida: {self.posicao!r} "
                f"(use uma de {AVATAR_POSITIONS})"
            )
        if not _HEX_COLOR.match(self.borda_cor):
            raise ValueError(
                f"borda_cor de avatar inválida: {self.borda_cor!r} "
                "(use hexadecimal #RRGGBB)"
            )
        if not 0 <= self.borda_largura <= 12:
            raise ValueError(
                f"borda_largura de avatar inválida: {self.borda_largura} (use 0–12px)"
            )

    def overlay_xy(self, width: int = 1080, height: int = 1920) -> tuple[int, int]:
        """Coordenadas (x, y) do canto superior esquerdo do avatar no quadro."""
        if self.posicao == "inferior-esquerda":
            return (40, height - self.tamanho - _AVATAR_BOTTOM_MARGIN)
        if self.posicao == "superior-direita":
            return (width - self.tamanho - _AVATAR_RIGHT_MARGIN, _AVATAR_TOP_Y)
        return (
            width - self.tamanho - _AVATAR_RIGHT_MARGIN,
            height - self.tamanho - _AVATAR_BOTTOM_MARGIN,
        )  # inferior-direita (padrão v8)

    def to_avatar_kwargs(self) -> dict:
        """Kwargs prontos para AvatarConfig (studio/avatar.py)."""
        x, y = self.overlay_xy()
        return {
            "size": self.tamanho,
            "border_color": self.borda_cor,
            "border_width": self.borda_largura,
            "overlay_x_expr": str(x),
            "overlay_y_expr": str(y),
        }


@dataclass(frozen=True)
class NicheLegenda:
    """Legenda do nicho: fonte, tamanho, cores e posição. Padrão = v8 Zunto."""

    fonte: str = DEFAULT_SUBTITLE_FONT
    tamanho: int = DEFAULT_SUBTITLE_SIZE
    cor_texto: str = DEFAULT_SUBTITLE_TEXT_COLOR
    cor_fundo: str = DEFAULT_SUBTITLE_BG_COLOR
    posicao: str = DEFAULT_SUBTITLE_POSITION

    def __post_init__(self) -> None:
        if not self.fonte:
            raise ValueError("fonte da legenda não pode ser vazia")
        if not 24 <= self.tamanho <= 80:
            raise ValueError(
                f"tamanho de legenda inválido: {self.tamanho} (use 24–80px)"
            )
        for nome, cor in (("cor_texto", self.cor_texto), ("cor_fundo", self.cor_fundo)):
            if not _HEX_COLOR.match(cor):
                raise ValueError(
                    f"{nome} da legenda inválida: {cor!r} (use hexadecimal #RRGGBB)"
                )
        if self.posicao not in SUBTITLE_POSITIONS:
            raise ValueError(
                f"posição de legenda inválida: {self.posicao!r} "
                f"(use uma de {SUBTITLE_POSITIONS})"
            )

    def ass_margins(self) -> tuple[int, int, int]:
        """(MarginL, MarginR, MarginV) do estilo ASS no padrão v8."""
        if self.posicao == "inferior-direita":
            return (440, 40, 350)
        return (40, 440, 350)  # inferior-esquerda (padrão v8)


@dataclass(frozen=True)
class NicheTema:
    topicos: list[str] = field(default_factory=list)
    hashtags: list[str] = field(default_factory=list)
    buscas: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Niche:
    """Um nicho do ViralPanel SaaS: tema, tom da voz, cor, avatar e legenda."""

    id: str
    display_name: str
    tema: NicheTema = field(default_factory=NicheTema)
    tom_da_voz: str = ""
    cor_da_legenda: str = DEFAULT_HIGHLIGHT_COLOR
    avatar: NicheAvatar = field(default_factory=NicheAvatar)
    legenda: NicheLegenda = field(default_factory=NicheLegenda)

    def __post_init__(self) -> None:
        if not self.id or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", self.id):
            raise ValueError(f"id de nicho inválido: {self.id!r}")
        if not _HEX_COLOR.match(self.cor_da_legenda):
            raise ValueError(
                f"cor_da_legenda inválida no nicho {self.id!r}: {self.cor_da_legenda!r} "
                "(use hexadecimal #RRGGBB)"
            )


def _parse_avatar(raw: dict | None) -> NicheAvatar:
    raw = raw or {}
    return NicheAvatar(
        imagem=str(raw["imagem"]) if raw.get("imagem") else None,
        tamanho=int(raw.get("tamanho", DEFAULT_AVATAR_SIZE)),
        posicao=str(raw.get("posicao", DEFAULT_AVATAR_POSITION)),
        borda_cor=str(raw.get("borda_cor", DEFAULT_AVATAR_BORDER_COLOR)),
        borda_largura=int(raw.get("borda_largura", DEFAULT_AVATAR_BORDER_WIDTH)),
    )


def _parse_legenda(raw: dict | None) -> NicheLegenda:
    raw = raw or {}
    return NicheLegenda(
        fonte=str(raw.get("fonte", DEFAULT_SUBTITLE_FONT)),
        tamanho=int(raw.get("tamanho", DEFAULT_SUBTITLE_SIZE)),
        cor_texto=str(raw.get("cor_texto", DEFAULT_SUBTITLE_TEXT_COLOR)),
        cor_fundo=str(raw.get("cor_fundo", DEFAULT_SUBTITLE_BG_COLOR)),
        posicao=str(raw.get("posicao", DEFAULT_SUBTITLE_POSITION)),
    )


def _parse_niche(raw: dict) -> Niche:
    tema_raw = raw.get("tema") or {}
    return Niche(
        id=str(raw["id"]),
        display_name=str(raw.get("display_name") or raw["id"]),
        tema=NicheTema(
            topicos=[str(t) for t in tema_raw.get("topicos", [])],
            hashtags=[str(h) for h in tema_raw.get("hashtags", [])],
            buscas=[str(b) for b in tema_raw.get("buscas", [])],
        ),
        tom_da_voz=str(raw.get("tom_da_voz") or ""),
        cor_da_legenda=str(raw.get("cor_da_legenda") or DEFAULT_HIGHLIGHT_COLOR),
        avatar=_parse_avatar(raw.get("avatar")),
        legenda=_parse_legenda(raw.get("legenda")),
    )


def load_niches(path: str | Path = "config/niches.yaml") -> list[Niche]:
    """Carrega os nichos de config/niches.yaml. Falha se houver id duplicado."""
    cfg_path = Path(path)
    raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    niches = [_parse_niche(item) for item in raw.get("nichos", [])]
    ids = [n.id for n in niches]
    if len(ids) != len(set(ids)):
        raise ValueError(f"ids de nicho duplicados em {cfg_path}: {ids}")
    if not niches:
        raise ValueError(f"nenhum nicho definido em {cfg_path}")
    return niches


def list_niches(path: str | Path = "config/niches.yaml") -> list[Niche]:
    return load_niches(path)


def get_niche(niche_id: str, path: str | Path = "config/niches.yaml") -> Niche:
    """Devolve o nicho pelo id; lança ValueError para nicho desconhecido."""
    for niche in load_niches(path):
        if niche.id == niche_id:
            return niche
    known = ", ".join(n.id for n in load_niches(path))
    raise ValueError(f"nicho desconhecido: {niche_id!r} (conhecidos: {known})")


def highlight_color_for_niche(niche: Niche | None) -> str:
    """Cor de destaque da legenda do nicho; #FFD400 (padrão v8) sem nicho."""
    if niche is None:
        return DEFAULT_HIGHLIGHT_COLOR
    return niche.cor_da_legenda


def avatar_for_niche(niche: Niche | None) -> NicheAvatar:
    """Avatar do nicho; o padrão v8 do Zunto quando o nicho não define."""
    if niche is None:
        return NicheAvatar()
    return niche.avatar


def legenda_for_niche(niche: Niche | None) -> NicheLegenda:
    """Legenda do nicho; o padrão v8 do Zunto quando o nicho não define."""
    if niche is None:
        return NicheLegenda()
    return niche.legenda
