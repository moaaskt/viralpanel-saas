"""Nichos configuráveis do ViralPanel SaaS.

Cada nicho altera SÓ 3 coisas (decisão do Moacir, 11/12/2026):
  tema          — o que a garimpagem busca (tópicos, hashtags, buscas)
  tom_da_voz    — o tom da narração/roteiro daquele nicho
  cor_da_legenda — a cor de destaque da legenda (palavra-chave), em hexadecimal

Tudo o resto (avatar, layout, fonte, tamanho da legenda, grade, voz base)
continua igual ao padrão v8 do Zunto, que é o fallback. O nicho
"curiosidades" É o Zunto (perfil nº 1): os valores dele reproduzem
exatamente o que já funciona hoje, inclusive a cor #FFD400 da legenda.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

_HEX_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")

DEFAULT_NICHE_ID = "curiosidades"
DEFAULT_HIGHLIGHT_COLOR = "#FFD400"  # amarelo do padrão v8 da abelha


@dataclass(frozen=True)
class NicheTema:
    topicos: list[str] = field(default_factory=list)
    hashtags: list[str] = field(default_factory=list)
    buscas: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Niche:
    """Um nicho do ViralPanel SaaS: só tema, tom da voz e cor da legenda."""

    id: str
    display_name: str
    tema: NicheTema = field(default_factory=NicheTema)
    tom_da_voz: str = ""
    cor_da_legenda: str = DEFAULT_HIGHLIGHT_COLOR

    def __post_init__(self) -> None:
        if not self.id or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", self.id):
            raise ValueError(f"id de nicho inválido: {self.id!r}")
        if not _HEX_COLOR.match(self.cor_da_legenda):
            raise ValueError(
                f"cor_da_legenda inválida no nicho {self.id!r}: {self.cor_da_legenda!r} "
                "(use hexadecimal #RRGGBB)"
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
