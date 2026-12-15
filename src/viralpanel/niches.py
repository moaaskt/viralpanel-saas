"""Nichos configuráveis do ViralPanel SaaS.

Cada nicho altera (decisão do Moacir, 11/12/2026 — ampliada no mesmo dia):
  tema          — o que a garimpagem busca (tópicos, hashtags, buscas)
  tom_da_voz    — o tom da narração/roteiro daquele nicho
  cor_da_legenda — a cor da legenda (todo o texto), em hexadecimal
  avatar        — qual avatar, tamanho, posição, cor e largura da borda
  legenda       — fonte, tamanho, cor do texto, cor de fundo e posição

Tudo o que o nicho não define usa o padrão do Zunto como fallback.
O nicho "curiosidades" É o Zunto (perfil nº 1): os valores dele reproduzem
exatamente o que já funciona hoje, inclusive a cor #FFD400 da legenda e o
avatar 165px embaixo à direita com borda amarela 6px.

Padrão 12/12 (decisão do Moacir — substitui o v8 da abelha): legenda SEM
caixa preta — texto na cor do nicho com borda preta 8, 58px, alinhado à
direita junto do avatar; avatar 165px embaixo à direita (x=775, y=1620),
tipo marca d'água. Os campos ``cor_texto``/``cor_fundo`` de NicheLegenda
são legado do v8 (texto branco/caixa preta) e NÃO afetam mais o render —
a cor do texto é ``cor_da_legenda``; são mantidos por compatibilidade de
API/validação.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

_HEX_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")

DEFAULT_NICHE_ID = "curiosidades"
DEFAULT_HIGHLIGHT_COLOR = "#FFD400"  # amarelo do Zunto (cor da legenda)

# Padrão do Zunto (12/12, gato v7, aprovado pelo Moacir): avatar 165px
# embaixo à direita (x=775, y=1620), borda 6px #FFD400; legenda Montserrat
# Bold 58px, texto na cor do nicho, borda preta 8, sem caixa, alinhada à
# direita junto do avatar (base y=1660).
DEFAULT_AVATAR_SIZE = 165
DEFAULT_AVATAR_BORDER_WIDTH = 6
DEFAULT_AVATAR_BORDER_COLOR = "#FFD400"
DEFAULT_AVATAR_POSITION = "inferior-direita"
DEFAULT_SUBTITLE_FONT = "Montserrat"
DEFAULT_SUBTITLE_SIZE = 58
DEFAULT_SUBTITLE_TEXT_COLOR = "#FFFFFF"  # legado v8; o texto usa cor_da_legenda
DEFAULT_SUBTITLE_BG_COLOR = "#000000"  # legado v8; não há mais caixa
DEFAULT_SUBTITLE_POSITION = "inferior-esquerda"

AVATAR_POSITIONS = ("inferior-direita", "inferior-esquerda", "superior-direita")
SUBTITLE_POSITIONS = ("inferior-esquerda", "inferior-direita")

# Margens do padrão 12/12 em 1080x1920: avatar a 140px da borda direita e a
# 135px da borda inferior (x=775, y=1620 com 165px); legenda a 40px da
# borda esquerda.
_AVATAR_RIGHT_MARGIN = 140
_AVATAR_BOTTOM_MARGIN = 135
_AVATAR_TOP_Y = 300


@dataclass(frozen=True)
class NicheAvatar:
    """Avatar do nicho: imagem, tamanho, posição e borda. Padrão = Zunto 12/12."""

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
        )  # inferior-direita (padrão do Zunto)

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
    """Legenda do nicho: fonte, tamanho, cores e posição. Padrão = Zunto 12/12.

    ``cor_texto``/``cor_fundo`` são legado do v8 e não afetam o render: o
    texto é sempre ``cor_da_legenda`` do nicho, sem caixa.
    """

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
        """(MarginL, MarginR, MarginV) do estilo ASS no padrão do Zunto (12/12).

        Layout unificado desde 12/12: legenda alinhada à direita junto do
        avatar (borda direita x=720), base y=1660 — ``posicao`` é mantida
        por compatibilidade de API e não muda mais a geometria.
        """
        return (40, 360, 260)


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
    """Cor da legenda do nicho; #FFD400 (padrão do Zunto) sem nicho."""
    if niche is None:
        return DEFAULT_HIGHLIGHT_COLOR
    return niche.cor_da_legenda


def avatar_for_niche(niche: Niche | None) -> NicheAvatar:
    """Avatar do nicho; o padrão do Zunto quando o nicho não define."""
    if niche is None:
        return NicheAvatar()
    return niche.avatar


def legenda_for_niche(niche: Niche | None) -> NicheLegenda:
    """Legenda do nicho; o padrão do Zunto quando o nicho não define."""
    if niche is None:
        return NicheLegenda()
    return niche.legenda


# ------------------------------------------------------------------ M4: nichos no banco


def record_to_niche(row) -> Niche:
    """Niche dataclass a partir de uma linha da tabela ``niches`` (M4)."""
    return _parse_niche(
        {
            "id": row.id,
            "display_name": row.display_name,
            "tema": row.tema or {},
            "tom_da_voz": row.tom_da_voz or "",
            "cor_da_legenda": row.cor_da_legenda or DEFAULT_HIGHLIGHT_COLOR,
            "avatar": row.avatar or {},
            "legenda": row.legenda or {},
        }
    )


def niche_from_payload(payload: dict) -> Niche:
    """Valida um payload de criação/edição com as mesmas regras do YAML (M4).

    Reaproveita ``_parse_niche`` — hexadecimal, faixas de tamanho e
    posições válidas — e levanta ``ValueError`` com a mensagem da regra.
    """
    if not isinstance(payload, dict) or not payload.get("id"):
        raise ValueError("payload do nicho deve ser um objeto com 'id'")
    return _parse_niche(payload)


def resolve_niche(
    niche_id: str, db=None, path: str | Path = "config/niches.yaml"
) -> Niche:
    """Nicho pelo id: a tabela primeiro (M4), o YAML como fallback.

    Sem ``db`` (ou com a tabela vazia), comporta-se como ``get_niche``.
    """
    if db is not None:
        from viralpanel.models import NicheRecord

        row = db.get(NicheRecord, niche_id)
        if row is not None:
            return record_to_niche(row)
    return get_niche(niche_id, path)


def load_niches_merged(
    db=None, path: str | Path = "config/niches.yaml"
) -> list[Niche]:
    """Lista de nichos: YAML + tabela, com a tabela vencendo no conflito (M4).

    A tabela é semeada na migration 007 com os 9 nichos do YAML; em
    bancos criados sem migração (testes), o YAML continua valendo. Um
    nicho criado na tela aparece junto aos do YAML, sem escondê-los.
    """
    yaml_niches = load_niches(path)
    if db is None:
        return yaml_niches
    from sqlalchemy import select

    from viralpanel.models import NicheRecord

    rows = db.scalars(select(NicheRecord).order_by(NicheRecord.id)).all()
    if not rows:
        return yaml_niches
    merged = list(yaml_niches)
    by_id = {n.id: i for i, n in enumerate(merged)}
    for row in rows:
        niche = record_to_niche(row)
        if niche.id in by_id:
            merged[by_id[niche.id]] = niche
        else:
            by_id[niche.id] = len(merged)
            merged.append(niche)
    return merged


def niche_to_record_values(niche: Niche) -> dict:
    """Valores de coluna da tabela ``niches`` para um Niche (M4)."""
    return {
        "id": niche.id,
        "display_name": niche.display_name,
        "tema": {
            "topicos": list(niche.tema.topicos),
            "hashtags": list(niche.tema.hashtags),
            "buscas": list(niche.tema.buscas),
        },
        "tom_da_voz": niche.tom_da_voz,
        "cor_da_legenda": niche.cor_da_legenda,
        "avatar": {
            "imagem": niche.avatar.imagem,
            "tamanho": niche.avatar.tamanho,
            "posicao": niche.avatar.posicao,
            "borda_cor": niche.avatar.borda_cor,
            "borda_largura": niche.avatar.borda_largura,
        },
        "legenda": {
            "fonte": niche.legenda.fonte,
            "tamanho": niche.legenda.tamanho,
            "cor_texto": niche.legenda.cor_texto,
            "cor_fundo": niche.legenda.cor_fundo,
            "posicao": niche.legenda.posicao,
        },
    }
