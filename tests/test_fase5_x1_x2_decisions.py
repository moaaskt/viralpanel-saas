"""Fase 5 — X1/X2: fonte de conteúdo original e TTS sem contrato.

X1 (ADR 0001): o vídeo garimpado é só sinal de tema/estrutura; o vídeo
final é original. A decisão vive em código: CONTENT_SOURCE_MODE só
aceita "original_only" e a cascata de b-roll rejeita provedores de
vídeo de terceiro. X2 (ADR 0002): nenhum TTS pago contratado — o Edge
segue como único provedor ativo e pedir outro sem implementação falha
na subida, em vez de cair em silêncio no Edge.
"""

import pytest
from pydantic import ValidationError

from viralpanel.broll.providers import BrollProvider, Clip
from viralpanel.broll.service import BrollService
from viralpanel.config import Settings


class FakeProvider(BrollProvider):
    name = "fake-stock"

    @property
    def available(self):
        return True

    def search(self, query, orientation="portrait", per_page=10, min_duration=None):
        return []

    def search_photos(self, query, orientation="portrait", per_page=5):
        return []

    def download(self, clip, dest_path):
        raise NotImplementedError


class TikTokScrapeProvider(FakeProvider):
    name = "tiktok"


def test_content_source_mode_only_original():
    assert Settings(_env_file=None).content_source_mode == "original_only"
    with pytest.raises(ValidationError, match="original_only"):
        Settings(_env_file=None, content_source_mode="repost")


def test_tts_provider_only_edge_or_xtts():
    assert Settings(_env_file=None).tts_provider == "edge"
    assert Settings(_env_file=None, tts_provider="xtts").tts_provider == "xtts"
    with pytest.raises(ValidationError, match="TTS_PROVIDER"):
        Settings(_env_file=None, tts_provider="elevenlabs")


def test_broll_rejects_third_party_video_provider():
    with pytest.raises(ValueError, match="proibido"):
        BrollService(providers=[TikTokScrapeProvider()])


def test_broll_rejects_banned_generative_provider():
    with pytest.raises(ValueError, match="proibido"):
        BrollService(
            providers=[FakeProvider()],
            generative_provider=TikTokScrapeProvider(),
        )


def test_broll_accepts_licensed_stock_provider():
    service = BrollService(providers=[FakeProvider()])
    assert service.providers[0].name == "fake-stock"


def test_adr_files_exist():
    from pathlib import Path

    adr = Path(__file__).resolve().parents[1] / "documentacao" / "adr"
    for name in (
        "0001-fonte-de-conteudo-original.md",
        "0002-tts-sem-contrato.md",
        "0003-orcamento-ia-video-zero.md",
        "0004-modelo-groq.md",
    ):
        assert (adr / name).is_file(), f"ADR ausente: {name}"
    assert (adr / "README.md").is_file()
