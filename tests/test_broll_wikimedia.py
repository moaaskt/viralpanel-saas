"""Provedor Wikimedia Commons (b-roll sem chave, licença livre).

Cobre busca de vídeos e fotos, filtro de retrato, exclusão de GIF/WebP
e download — com o acesso à rede mockado (sem sair da máquina).
"""

import io
import json
import urllib.request

import pytest

from viralpanel.broll.providers.wikimedia import WikimediaCommonsProvider, min_title_match_score, title_match_score


def _fake_opener_factory(payload: dict, body: bytes = b"FAKEBYTES"):
    calls: list[str] = []

    class FakeResp:
        def __init__(self, data: bytes):
            self._data = data

        def read(self):
            return self._data

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def opener(req, timeout=None):
        url = req.full_url if isinstance(req, urllib.request.Request) else req
        calls.append(url)
        if "w/api.php" in url:
            return FakeResp(json.dumps(payload).encode("utf-8"))
        return FakeResp(body)

    opener.calls = calls
    return opener


def _api_payload():
    return {
        "query": {
            "pages": {
                "1": {
                    "title": "File:Cat portrait.webm",
                    "imageinfo": [
                        {
                            "url": "https://upload.wikimedia.org/cat.webm",
                            "mime": "video/webm",
                            "width": 720,
                            "height": 1280,
                        }
                    ],
                    "videoinfo": [{"duration": 12.0}],
                },
                "2": {
                    "title": "File:Landscape cat.jpg",
                    "imageinfo": [
                        {
                            "url": "https://upload.wikimedia.org/cat.jpg",
                            "mime": "image/jpeg",
                            "width": 1920,
                            "height": 1080,
                        }
                    ],
                },
                "3": {
                    "title": "File:Cat portrait.jpg",
                    "imageinfo": [
                        {
                            "url": "https://upload.wikimedia.org/cat2.jpg",
                            "mime": "image/jpeg",
                            "width": 1080,
                            "height": 1920,
                        }
                    ],
                },
                "4": {
                    "title": "File:Funny cat.gif",
                    "imageinfo": [
                        {
                            "url": "https://upload.wikimedia.org/cat.gif",
                            "mime": "image/gif",
                            "width": 500,
                            "height": 500,
                        }
                    ],
                },
            }
        }
    }


def test_provider_is_available_without_key():
    assert WikimediaCommonsProvider().available is True


def test_search_returns_portrait_videos_first():
    provider = WikimediaCommonsProvider(opener=_fake_opener_factory(_api_payload()))
    clips = provider.search("cat")
    assert len(clips) == 1
    assert clips[0].clip_id == "Cat_portrait.webm"
    assert clips[0].is_portrait
    assert clips[0].duration == 12.0
    assert clips[0].provider == "wikimedia"
    assert "wikimedia.org" in clips[0].page_url


def test_search_photos_excludes_gif_and_prefers_portrait():
    provider = WikimediaCommonsProvider(opener=_fake_opener_factory(_api_payload()))
    photos = provider.search_photos("cat")
    assert [p.clip_id for p in photos] == ["Cat_portrait.jpg", "Landscape_cat.jpg"]
    assert all(p.is_photo for p in photos)
    assert all(p.file_url.endswith(".jpg") for p in photos)


def test_download_writes_bytes(tmp_path):
    provider = WikimediaCommonsProvider(opener=_fake_opener_factory(_api_payload()))
    from viralpanel.broll.providers import Clip

    clip = Clip(
        provider="wikimedia", clip_id="x", page_url="https://x",
        author="a", license="CC", file_url="https://upload.wikimedia.org/x.jpg",
    )
    dest = tmp_path / "x.jpg"
    assert provider.download(clip, dest) == dest
    assert dest.read_bytes() == b"FAKEBYTES"


def test_default_stock_providers_ends_with_wikimedia():
    from viralpanel.broll.providers.stock import default_stock_providers

    providers = default_stock_providers()
    assert [p.name for p in providers] == ["pexels", "pixabay", "wikimedia"]
    assert providers[-1].available is True


def test_broll_service_accepts_wikimedia_provider():
    from viralpanel.broll.service import BrollService

    service = BrollService(providers=[WikimediaCommonsProvider()])
    assert service.providers[0].name == "wikimedia"


def test_search_photos_prefers_title_match_over_portrait():
    """E2E animais 12/12: a busca do Commons devolveu retrato de marajá
    e aquário de 1893 p/ um fato sobre gatos — o serviço de fotos pega
    o 1º da lista, sem checar relevância. O título do arquivo é o
    sinal: quem tem palavra da busca no título vem primeiro."""
    payload = {
        "query": {
            "pages": {
                "1": {
                    "title": "File:Portrait painting of Maharaja Ranjit Singh.jpg",
                    "imageinfo": [{
                        "url": "https://upload.wikimedia.org/maharaja.jpg",
                        "mime": "image/jpeg", "width": 1080, "height": 1920,
                    }],
                },
                "2": {
                    "title": "File:Cute cat.jpg",
                    "imageinfo": [{
                        "url": "https://upload.wikimedia.org/cutecat.jpg",
                        "mime": "image/jpeg", "width": 1920, "height": 1080,
                    }],
                },
            }
        }
    }
    provider = WikimediaCommonsProvider(opener=_fake_opener_factory(payload))
    photos = provider.search_photos("cat sweet taste")
    assert photos[0].clip_id == "Cute_cat.jpg"
    assert photos[1].clip_id == "Portrait_painting_of_Maharaja_Ranjit_Singh.jpg"


def test_search_photos_relaxes_query_when_no_results():
    """E2E IA/programação 12/12: a busca do Commons é AND — 'vintage
    retro computer 1950s' devolve zero páginas e a cena ficava sem
    clipe (2/9 resolvidas). Relaxar tirando a última palavra até
    achar algo."""
    import urllib.parse

    empty = {"query": {"pages": {}}}
    hit = {
        "query": {
            "pages": {
                "1": {
                    "title": "File:Retro computer.jpg",
                    "imageinfo": [{
                        "url": "https://upload.wikimedia.org/retro.jpg",
                        "mime": "image/jpeg", "width": 1920, "height": 1080,
                    }],
                },
            }
        }
    }

    def opener(req, timeout=None):
        url = req.full_url if isinstance(req, urllib.request.Request) else req
        params = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        gsr = params.get("gsrsearch", [""])[0]
        payload = empty if "1950s" in gsr else hit

        class FakeResp:
            def __init__(self, data):
                self._data = data

            def read(self):
                return self._data

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        return FakeResp(json.dumps(payload).encode("utf-8"))

    provider = WikimediaCommonsProvider(opener=opener)
    photos = provider.search_photos("vintage retro computer 1950s")
    assert [p.clip_id for p in photos] == ["Retro_computer.jpg"]


def test_title_match_score_counts_query_words_in_title():
    """O sinal de relevância: quantas palavras COM ASSUNTO da query estão no título."""
    assert title_match_score("File:Elephants at the zoo.jpg", "elephants zoo") == 2
    assert title_match_score("File:Elephants at the zoo.jpg", "elephants") == 1
    # O computador de museu do vídeo de teste: zero relação com elefantes.
    assert title_match_score("File:BBC Micro computer museum.jpg", "elephants zoo") == 0
    assert title_match_score("File:Trachusa ridingsii bee.jpg", "first youtube video") == 0
    # Sem query não há o que medir; título vazio também zera.
    assert title_match_score("File:Elephants.jpg", None) == 0
    assert title_match_score("", "elephants zoo") == 0
    # Case-insensitive e sem o prefixo File:.
    assert title_match_score("File:AFRICAN ELEPHANT.jpg", "elephants") == 0
    assert title_match_score("File:African Elephant.jpg", "elephant") == 1
    # Palavras genéricas NÃO contam: a torta e o rosto do gancho do
    # vídeo de teste do memes casavam só por "youtube"/"video"/"old".
    assert title_match_score(
        "File:Watergate_Pie,_Good_Old_Fashioned_Country_Cooking_-_YouTube_-_0-9-53.jpg",
        "old youtube video",
    ) == 0
    assert title_match_score(
        "File:Susan_Marjorie_Scott_in_the_video_'500_million_year_old_star_collision_discovered'.png",
        "old youtube video",
    ) == 0
    # Falso positivo conhecido (só título entende): a borboleta
    # "Question Mark" casa com "question mark neon" (2) — o título
    # não distingue borboleta de letreiro neon. Limitação documentada.
    assert title_match_score(
        "File:Question_Mark_butterfly_on_Common_milkweed_-_DPLA_-_5220d13f9a2ef04e6ccb42fe70dbed06.jpg",
        "question mark neon",
    ) == 2


def test_min_title_match_score():
    """Mínimo de acertos por query: 2 para 3+ palavras de assunto, 1 para curta."""
    assert min_title_match_score("question mark neon") == 2
    assert min_title_match_score("san diego zoo") == 2
    assert min_title_match_score("elephant trunk closeup") == 2
    assert min_title_match_score("confused mascot") == 1
    assert min_title_match_score("elephants") == 1
    # Query só com palavras genéricas: mínimo 1, mas o score é sempre
    # 0 — nada casa, a cena fica sem resolução em vez de ganhar lixo.
    assert min_title_match_score("old youtube video") == 1
    assert title_match_score("File:Anything video.jpg", "old youtube video") == 0
