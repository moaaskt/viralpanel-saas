"""Testes dos nichos do ViralPanel SaaS (config/niches.yaml).

Escopo do Moacir: cada nicho altera SÓ tema, tom da voz e cor da legenda.
"""
from pathlib import Path

import pytest

from viralpanel.niches import (
    DEFAULT_HIGHLIGHT_COLOR,
    get_niche,
    highlight_color_for_niche,
    list_niches,
    load_niches,
)
from viralpanel.profiles.zunto_profile import ChannelProfile

REPO_ROOT = Path(__file__).resolve().parents[1]

EXPECTED_IDS = [
    "curiosidades",
    "natureza",
    "animais",
    "financas",
    "motivacao",
    "tecnologia",
    "inteligencia-artificial",
    "programacao",
    "memes",
]


def test_nove_nichos_com_os_tres_campos():
    niches = load_niches(REPO_ROOT / "config" / "niches.yaml")
    assert [n.id for n in niches] == EXPECTED_IDS
    for niche in niches:
        assert niche.display_name
        assert niche.tema.topicos, niche.id
        assert niche.tema.hashtags, niche.id
        assert niche.tema.buscas, niche.id
        assert niche.tom_da_voz, niche.id
        assert niche.cor_da_legenda.startswith("#") and len(niche.cor_da_legenda) == 7, niche.id


def test_curiosidades_e_o_zunto_sem_mudanca():
    zunto = get_niche("curiosidades")
    assert zunto.cor_da_legenda == "#FFD400"  # amarelo do padrão v8 da abelha
    assert "curiosidades" in zunto.tema.topicos
    assert "rápido, surpreso, divertido" in zunto.tom_da_voz


def test_nicho_desconhecido_falha_com_mensagem_clara():
    with pytest.raises(ValueError, match="nicho desconhecido"):
        get_niche("nicho-que-nao-existe")


def test_cor_invalida_falha():
    import yaml

    from viralpanel.niches import _parse_niche

    with pytest.raises(ValueError, match="cor_da_legenda inválida"):
        _parse_niche(
            {"id": "teste", "tema": {}, "tom_da_voz": "x", "cor_da_legenda": "amarelo"}
        )


def test_highlight_color_sem_nicho_e_o_padrao_v8():
    assert highlight_color_for_niche(None) == DEFAULT_HIGHLIGHT_COLOR == "#FFD400"
    assert highlight_color_for_niche(get_niche("animais")) == "#FB923C"


def test_perfil_do_nicho_muda_so_tema_tom_e_cor():
    base = ChannelProfile.load(
        REPO_ROOT / "config" / "channels" / "zunto.yaml",
        REPO_ROOT / "src" / "viralpanel" / "prompts" / "zunto_scriptwriter.md",
    )
    perfil = ChannelProfile.from_niche(get_niche("animais"))
    # O que o nicho muda:
    assert perfil.cfg["brand"]["tone"] == get_niche("animais").tom_da_voz
    assert perfil.cfg["brand"]["colors"]["primary"] == "#FB923C"
    assert perfil.cfg["discovery"]["hashtags"] == ["#animais", "#pets", "#vidaselvagem"]
    assert perfil.cfg["discovery"]["topic_rotation"] == [
        "animais",
        "pets",
        "vida selvagem",
        "caes",
        "gatos",
    ]
    # O que NÃO muda (resto do Zunto intacto):
    assert perfil.cfg["studio"] == base.cfg["studio"]
    assert perfil.cfg["script"] == base.cfg["script"]
    assert perfil.cfg["approval"] == base.cfg["approval"]
    assert perfil.cfg["distribution"] == base.cfg["distribution"]


def test_garimpagem_usa_hashtags_e_buscas_do_nicho():
    from viralpanel.discovery.service import DiscoveryService

    service = DiscoveryService(niche="financas")
    assert service.scoring_config.discovery.hashtags == [
        "financas",
        "dinheiro",
        "investimentos",
    ]
    assert "curiosidades" not in service.scoring_config.discovery.search_queries
    assert any("finanças" in q or "financas" in q for q in service.scoring_config.discovery.search_queries)

    padrao = DiscoveryService()
    assert padrao.scoring_config.discovery.hashtags != service.scoring_config.discovery.hashtags


def test_legenda_usa_a_cor_do_nicho():
    from viralpanel.studio.subtitles import SubtitleJobConfig, build_ass_header

    header = build_ass_header(
        SubtitleJobConfig(
            script_text="teste",
            total_duration=1.0,
            output_path=Path("/tmp/teste.ass"),
            highlight_color="#EC4899",
        )
    )
    # #EC4899 (rosa, memes) em ASS é BGR: &H009948EC&
    assert "&H009948EC&" in header
    header_padrao = build_ass_header()
    assert "&H0000D4FF&" in header_padrao  # #FFD400 do Zunto
