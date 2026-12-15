"""Provedor de b-roll Wikimedia Commons (sem chave, licença livre).

Terceiro na cascata (V3), depois de Pexels e Pixabay: entra quando não
há chave de banco comercial configurada — caso deste ambiente, onde
não existe nenhuma chave Pexels/Pixabay. Só devolve arquivos com
licença livre (CC BY-SA / domínio público, conforme a página do
arquivo) e nunca hotlink: o arquivo é baixado para o armazenamento
local, como os demais provedores.

Vídeos: busca ``filetype:video`` e só aceita retrato (o ``pick_best_clip``
exige retrato); fotos: JPEG/PNG (GIF/WebP quebram o zoompan da
montagem — o Pexels só devolve JPG — então ficam fora).

Extraído de ``scripts/e2e_nicho_animais_telegram.py``, onde nasceu como
provedor de teste do E2E de 12/12/2026.
"""

from __future__ import annotations

import json
import logging
import urllib.parse
import urllib.request
from pathlib import Path

from viralpanel.broll.providers import BrollProvider, Clip

logger = logging.getLogger(__name__)

#: Identificação nas requisições ao Commons (boas práticas da API).
USER_AGENT = (
    "ViralPanel-SaaS/0.1 (teste interno; contato: moacirneto59@gmail.com)"
)

#: Mimes de foto aceitos pela montagem (zoompan).
PHOTO_MIMES = ("image/jpeg", "image/png")


#: Palavras que não carregam assunto no título de um arquivo do Commons.
#: "video"/"youtube" aparecem em qualquer thumb de vídeo do YouTube
#: ("Watergate Pie ... - YouTube - 0-9-53.jpg"); "old" aparece em
#: "Good Old Fashioned" e "500 million year old". Contar essas palavras
#: faz uma torta ou um rosto aleatório "casar" com a query
#: "old youtube video" — foi o que colocou a torta e o rosto da
#: Susan Scott no gancho do vídeo de teste do memes (12/12/2026).
#: O score só conta palavras com assunto: o que sobra depois de
#: tirar essas.
GENERIC_TITLE_WORDS = frozenset({
    "video", "youtube", "photo", "image", "picture", "file",
    "old", "new", "the", "a", "an", "of", "in", "on", "at",
    "and", "with", "for", "to", "from", "by",
})


def meaningful_query_words(query: str | None) -> list[str]:
    """Palavras da query que carregam assunto (sem as genéricas)."""
    if not query:
        return []
    import re

    return [
        w for w in re.findall(r"[a-zà-ú0-9]+", query.lower())
        if w not in GENERIC_TITLE_WORDS
    ]


def min_title_match_score(query: str | None) -> int:
    """Score mínimo para um clipe casar com a cena.

    Query com 3+ palavras de assunto exige 2 acertos no título —
    1 acerto só (ex.: "video" ou "old") já provou deixar entrar
    torta e rosto aleatório no gancho. Query curta (1–2 palavras
    de assunto) exige 1 acerto. Query só com palavras genéricas
    ("old youtube video" → nenhuma de assunto) não casa com nada:
    o score é sempre 0 e a cena fica sem resolução (reuso de
    clipe próximo) em vez de ganhar um visual aleatório.
    """
    return 2 if len(meaningful_query_words(query)) >= 3 else 1


def title_match_score(title: str, query: str | None) -> int:
    """Quantas palavras COM ASSUNTO da busca aparecem no título do arquivo.

    A busca do Commons é full-text (descrição, categorias): uma busca
    por "sweet taste" devolve foto de sobremesa, retrato de marajá e
    aquário de 1893 — tudo com alguma palavra na descrição. O título
    do arquivo é o sinal mais confiável de que a imagem é sobre o
    assunto ("Confused cat.jpg" vs. "Portrait painting of Maharaja
    Ranjit Singh).

    Palavras genéricas ("video", "youtube", "old", ...) NÃO contam:
    elas aparecem em qualquer título e deixavam entrar visual
    incoerente — a torta Watergate e o rosto da Susan Scott no
    gancho do vídeo de teste do memes (query "old youtube video",
    score antigo 1 por "youtube"/"video"). Com o score novo, as
    duas dão 0 e o clipe é recusado (ver ``min_title_match_score``).

    Pública porque a escolha do clipe (``pick_best_clip``), o reuso de
    buraco (``montage``) e o validador usam o mesmo sinal: um clipe só
    é coerente com a cena quando o score atinge
    ``min_title_match_score(query)``. Provedores de id opaco
    (Pexels/Pixabay/Omni) devolvem 0 para tudo — a busca deles já é
    por query, então a ordem do provedor manda nesses casos.
    """
    if not query:
        return 0
    import re

    def words(text: str) -> set[str]:
        return set(re.findall(r"[a-zà-ú0-9]+", text.lower()))

    title_words = words(title.replace("File:", ""))
    return sum(1 for w in meaningful_query_words(query) if w in title_words)


# Compatibilidade: o nome privado era usado em testes e no ranking interno.
_title_match_score = title_match_score


def _rank_key(clip: Clip, query: str) -> tuple:
    # Relevância do título primeiro; retrato depois (o pick_best_clip
    # exige retrato); altura perto de 1080 por último.
    return (-title_match_score(clip.clip_id, query), not clip.is_portrait, abs(clip.height - 1080))


class WikimediaCommonsProvider(BrollProvider):
    """B-roll do Wikimedia Commons, sem chave."""

    name = "wikimedia"
    # O clip_id é o título do arquivo: a relevância pode (e deve) ser medida.
    ids_are_titles = True

    def __init__(self, user_agent: str = USER_AGENT, opener=None):
        self.user_agent = user_agent
        self._opener = opener or urllib.request.urlopen

    @property
    def available(self) -> bool:
        return True

    def _query(self, query: str, namespace: int, limit: int, filetype: str):
        params = {
            "action": "query",
            "format": "json",
            "generator": "search",
            "gsrsearch": f"{query} filetype:{filetype}",
            "gsrnamespace": str(namespace),
            "gsrlimit": str(limit),
            "prop": "imageinfo|videoinfo",
            "iiprop": "url|size|mime",
            "viprop": "derivatives",
        }
        url = "https://commons.wikimedia.org/w/api.php?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(url, headers={"User-Agent": self.user_agent})
        with self._opener(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _clips(self, query: str, filetype: str, is_photo: bool, limit: int):
        # A busca do Commons é AND sobre todas as palavras: uma busca
        # com 4 palavras específicas ("vintage retro computer 1950s")
        # devolve zero resultados, e a cena ficava sem clipe. Relaxar
        # progressivamente (tirar a última palavra) até achar algo.
        # Piso de 2 palavras (12/12): relaxar até 1 palavra genérica
        # ("first", "video") devolvia qualquer coisa — foi assim que o
        # vídeo de teste do memes ganhou um computador de museu e uma
        # estação de metrô de Berlim. Query de 1 palavra só relaxa nela
        # mesma; sem resultado com 2+ palavras, a cena fica sem clipe e
        # cai no reuso mais relevante / validador, em vez de usar lixo.
        words = query.split()
        floor = 1 if len(words) <= 1 else 2
        data = None
        for n in range(len(words), floor - 1, -1):
            attempt = " ".join(words[:n])
            data = self._query(attempt, 6, limit, filetype)
            pages = (data.get("query") or {}).get("pages") or {}
            if pages:
                if n < len(words):
                    logger.info(
                        "Wikimedia: busca %r sem resultado; relaxada p/ %r.",
                        query, attempt,
                    )
                break
        pages = (data.get("query") or {}).get("pages") or {}
        clips: list[Clip] = []
        for page in pages.values():
            info = (page.get("imageinfo") or [{}])[0]
            url = info.get("url") or ""
            mime = info.get("mime") or ""
            if not url:
                continue
            if is_photo and mime not in PHOTO_MIMES:
                continue
            if not is_photo and not mime.startswith("video/"):
                continue
            width = int(info.get("width") or 0)
            height = int(info.get("height") or 0)
            duration = 0.0
            for v in page.get("videoinfo") or []:
                duration = float(v.get("duration") or 0.0)
                break
            title = page.get("title") or url
            clips.append(
                Clip(
                    provider=self.name,
                    clip_id=title.replace("File:", "").replace(" ", "_"),
                    page_url=f"https://commons.wikimedia.org/wiki/{urllib.parse.quote(title)}",
                    author=str((info.get("extmetadata") or {}).get("Artist", {}).get("value", "Wikimedia Commons")),
                    license="CC BY-SA / domínio público (ver página do arquivo)",
                    file_url=url,
                    width=width,
                    height=height,
                    duration=duration,
                    is_photo=is_photo,
                )
            )
        return clips

    def search(self, query, orientation="portrait", per_page=10, min_duration=None):
        clips = self._clips(query, "video", False, per_page * 2)
        clips.sort(key=lambda c: _rank_key(c, query))
        return clips[:per_page]

    def search_photos(self, query, orientation="portrait", per_page=5):
        clips = self._clips(query, "bitmap", True, per_page * 2)
        clips.sort(key=lambda c: _rank_key(c, query))
        return clips[:per_page]

    def download(self, clip: Clip, dest_path: Path) -> Path:
        req = urllib.request.Request(clip.file_url, headers={"User-Agent": self.user_agent})
        with self._opener(req, timeout=120) as resp, open(dest_path, "wb") as fh:
            fh.write(resp.read())
        return dest_path
