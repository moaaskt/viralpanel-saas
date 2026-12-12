"""V3 — Provedores de banco de vídeos gratuito: Pexels (principal) e Pixabay (reserva).

Regras do plano:

- Chaves SÓ em variável de ambiente (``PEXELS_API_KEY`` / ``PIXABAY_API_KEY``);
  sem chave, o provedor fica indisponível e a cascata pula para o próximo.
- Respostas cacheadas por 24 h (a Pixabay pede cache de 24 h; a Pexels
  também se beneficia do limite de 200 req/hora).
- O arquivo é baixado para o armazenamento local (a Pixabay não permite
  hotlink permanente); o ``file_url`` nunca vai para o vídeo final.
- HTTP 429: respeita ``Retry-After``, espera e tenta de novo (até 3 vezes);
  depois levanta :class:`RateLimitError`.

O transporte HTTP é injetável (``http_get``) para testes não tocarem na rede;
o padrão usa ``urllib`` (stdlib, mesmo padrão de ``scripting/gemini.py``).
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

from viralpanel.broll.providers import (
    BrollProvider,
    Clip,
    ProviderUnavailableError,
    RateLimitError,
)

logger = logging.getLogger(__name__)

CACHE_TTL_SECONDS = 24 * 3600  # 24 h
MAX_429_RETRIES = 3
DEFAULT_TIMEOUT = 30
MAX_DOWNLOAD_BYTES = 200 * 1024 * 1024

# http_get(url, headers) -> (status, headers_dict, body_bytes)
HttpGet = Callable[[str, dict[str, str]], tuple[int, dict[str, str], bytes]]


def default_http_get(url: str, headers: dict[str, str]) -> tuple[int, dict[str, str], bytes]:
    """GET real via urllib, com limite de tamanho no corpo."""
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=DEFAULT_TIMEOUT) as resp:
            body = resp.read(MAX_DOWNLOAD_BYTES + 1)
            if len(body) > MAX_DOWNLOAD_BYTES:
                raise RuntimeError(f"Resposta maior que o limite de download: {url}")
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, body
    except urllib.error.HTTPError as exc:
        body = exc.read() if exc.fp else b""
        return exc.code, {k.lower(): v for k, v in exc.headers.items()}, body


class ResponseCache:
    """Cache JSON em disco com TTL (24 h), um arquivo por busca."""

    def __init__(self, cache_dir: Path | str, ttl_seconds: int = CACHE_TTL_SECONDS):
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.ttl_seconds = ttl_seconds

    def _path(self, key: str) -> Path:
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
        return self.cache_dir / f"{digest}.json"

    def get(self, key: str) -> dict | None:
        path = self._path(key)
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        fetched_at = data.get("fetched_at")
        if not fetched_at:
            return None
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(fetched_at)).total_seconds()
        if age > self.ttl_seconds:
            return None
        return data.get("payload")

    def put(self, key: str, payload: dict) -> None:
        path = self._path(key)
        data = {
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "payload": payload,
        }
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


class _BaseStockProvider(BrollProvider):
    """Base comum: cache 24 h + retry em 429 + download local."""

    name = "base"

    def __init__(
        self,
        api_key: str | None = None,
        cache: ResponseCache | None = None,
        http_get: HttpGet | None = None,
        sleep: Callable[[float], None] | None = None,
        max_429_retries: int = MAX_429_RETRIES,
    ):
        self.api_key = (api_key or "").strip() or None
        self.cache = cache
        self.http_get = http_get or default_http_get
        self.sleep = sleep or time.sleep
        self.max_429_retries = max_429_retries

    @property
    def available(self) -> bool:
        return self.api_key is not None

    def _get_json(self, url: str, headers: dict[str, str], cache_key: str | None = None) -> dict:
        if not self.available:
            raise ProviderUnavailableError(f"Provedor {self.name} sem chave de API configurada.")
        if self.cache is not None and cache_key:
            cached = self.cache.get(cache_key)
            if cached is not None:
                logger.debug("Cache de b-roll (%s): %s", self.name, cache_key)
                return cached
        last_error: Exception | None = None
        for attempt in range(1, self.max_429_retries + 1):
            status, resp_headers, body = self.http_get(url, headers)
            if status == 429:
                retry_after = _parse_retry_after(resp_headers)
                logger.warning(
                    "429 do %s (tentativa %d/%d); aguardando %.1fs",
                    self.name, attempt, self.max_429_retries, retry_after,
                )
                if attempt < self.max_429_retries:
                    self.sleep(retry_after)
                    continue
                last_error = RateLimitError(
                    f"{self.name}: limite excedido (HTTP 429) após {self.max_429_retries} tentativas"
                )
                break
            if status != 200:
                raise RuntimeError(f"{self.name}: HTTP {status} em {url}: {body[:200]!r}")
            try:
                payload = json.loads(body.decode("utf-8"))
            except (ValueError, UnicodeDecodeError) as exc:
                raise RuntimeError(f"{self.name}: resposta JSON inválida: {exc}") from exc
            if self.cache is not None and cache_key:
                self.cache.put(cache_key, payload)
            return payload
        raise last_error or RuntimeError(f"{self.name}: falha desconhecida em {url}")

    def _download_bytes(self, url: str, headers: dict[str, str]) -> bytes:
        status, _resp_headers, body = self.http_get(url, headers)
        if status == 429:
            raise RateLimitError(f"{self.name}: limite excedido (HTTP 429) no download de {url}")
        if status != 200:
            raise RuntimeError(f"{self.name}: HTTP {status} no download de {url}")
        if not body:
            raise RuntimeError(f"{self.name}: download vazio: {url}")
        return body

    def download(self, clip: Clip, dest_path: Path) -> Path:
        dest_path = Path(dest_path)
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        data = self._download_bytes(clip.file_url, self._auth_headers())
        dest_path.write_bytes(data)
        logger.info("B-roll baixado (%s %s): %s", self.name, clip.clip_id, dest_path)
        return dest_path

    def _auth_headers(self) -> dict[str, str]:
        raise NotImplementedError


def _parse_retry_after(headers: dict[str, str]) -> float:
    raw = (headers or {}).get("retry-after", "")
    try:
        return max(0.0, float(str(raw).strip()))
    except (TypeError, ValueError):
        return 1.0


def _best_video_file(video_files: list[dict], min_height: int = 720) -> dict | None:
    """Arquivo de vídeo preferido: menor altura >= 720 (retrato), senão o maior."""
    usable = [
        f for f in video_files
        if f.get("link") and str(f.get("file_type", "")).startswith("video/")
    ]
    if not usable:
        return None
    tall_enough = [f for f in usable if int(f.get("height") or 0) >= min_height]
    pool = tall_enough or usable
    return min(pool, key=lambda f: int(f.get("height") or 0))


class PexelsProvider(_BaseStockProvider):
    """Pexels — fonte principal (200 req/hora, 20 mil/mês, chave gratuita).

    Licença: Pexels License — uso gratuito, pede link de crédito (ver V7).
    """

    name = "pexels"
    LICENSE = "Pexels License"
    SEARCH_URL = "https://api.pexels.com/videos/search"
    PHOTOS_URL = "https://api.pexels.com/v1/search"

    def __init__(self, api_key: str | None = None, **kwargs):
        from viralpanel.config import get_settings

        # Ordem: argumento explícito > variável de ambiente > .env (Settings).
        super().__init__(
            api_key=api_key or os.environ.get("PEXELS_API_KEY") or get_settings().pexels_api_key,
            **kwargs,
        )

    def _auth_headers(self) -> dict[str, str]:
        return {"Authorization": self.api_key or ""}

    def search(
        self,
        query: str,
        orientation: str = "portrait",
        per_page: int = 10,
        min_duration: float | None = None,
    ) -> list[Clip]:
        params = {
            "query": query,
            "orientation": orientation,
            "size": "medium",
            "per_page": str(per_page),
            "page": "1",
        }
        url = f"{self.SEARCH_URL}?{urllib.parse.urlencode(params)}"
        payload = self._get_json(url, self._auth_headers(), cache_key=f"pexels:videos:{query}:{orientation}:{per_page}")
        clips: list[Clip] = []
        for video in payload.get("videos") or []:
            width = int(video.get("width") or 0)
            height = int(video.get("height") or 0)
            duration = float(video.get("duration") or 0)
            if orientation == "portrait" and height <= width:
                continue
            if min_duration is not None and duration < min_duration:
                continue
            best = _best_video_file(video.get("video_files") or [])
            if best is None:
                continue
            user = video.get("user") or {}
            clips.append(
                Clip(
                    provider="pexels",
                    clip_id=str(video.get("id")),
                    page_url=str(video.get("url") or ""),
                    author=str(user.get("name") or "Pexels"),
                    license=self.LICENSE,
                    file_url=str(best["link"]),
                    width=width,
                    height=height,
                    duration=duration,
                )
            )
        return clips

    def search_photos(
        self,
        query: str,
        orientation: str = "portrait",
        per_page: int = 5,
    ) -> list[Clip]:
        params = {
            "query": query,
            "orientation": orientation,
            "per_page": str(per_page),
            "page": "1",
        }
        url = f"{self.PHOTOS_URL}?{urllib.parse.urlencode(params)}"
        payload = self._get_json(url, self._auth_headers(), cache_key=f"pexels:photos:{query}:{orientation}:{per_page}")
        clips: list[Clip] = []
        for photo in payload.get("photos") or []:
            width = int(photo.get("width") or 0)
            height = int(photo.get("height") or 0)
            if orientation == "portrait" and height <= width:
                continue
            src = photo.get("src") or {}
            file_url = src.get("large2x") or src.get("large") or src.get("original") or ""
            if not file_url:
                continue
            clips.append(
                Clip(
                    provider="pexels",
                    clip_id=str(photo.get("id")),
                    page_url=str(photo.get("url") or ""),
                    author=str(photo.get("photographer") or "Pexels"),
                    license=self.LICENSE,
                    file_url=str(file_url),
                    width=width,
                    height=height,
                    duration=0.0,
                    is_photo=True,
                )
            )
        return clips


class PixabayProvider(_BaseStockProvider):
    """Pixabay — reserva da Pexels (100 req/60 s, chave gratuita).

    Licença: Pixabay License — uso gratuito, pede indicar a origem (ver V7).
    A Pixabay pede cache de 24 h e não permite hotlink permanente: o arquivo
    é sempre baixado para o armazenamento local.
    """

    name = "pixabay"
    LICENSE = "Pixabay License"
    VIDEOS_URL = "https://pixabay.com/api/videos/"
    PHOTOS_URL = "https://pixabay.com/api/"

    def __init__(self, api_key: str | None = None, **kwargs):
        from viralpanel.config import get_settings

        # Ordem: argumento explícito > variável de ambiente > .env (Settings).
        super().__init__(
            api_key=api_key or os.environ.get("PIXABAY_API_KEY") or get_settings().pixabay_api_key,
            **kwargs,
        )

    def _auth_headers(self) -> dict[str, str]:
        return {}

    def _videos_url(self, query: str, per_page: int) -> str:
        params = {
            "key": self.api_key or "",
            "q": query,
            "orientation": "vertical",
            "per_page": str(per_page),
            "safesearch": "true",
        }
        return f"{self.VIDEOS_URL}?{urllib.parse.urlencode(params)}"

    @staticmethod
    def _best_pixabay_video(videos: dict) -> dict | None:
        """Maior qualidade disponível: large -> medium -> small -> tiny."""
        for key in ("large", "medium", "small", "tiny"):
            entry = videos.get(key)
            if entry and entry.get("url"):
                return entry
        return None

    def search(
        self,
        query: str,
        orientation: str = "portrait",
        per_page: int = 10,
        min_duration: float | None = None,
    ) -> list[Clip]:
        url = self._videos_url(query, per_page)
        payload = self._get_json(url, {}, cache_key=f"pixabay:videos:{query}:{per_page}")
        clips: list[Clip] = []
        for hit in payload.get("hits") or []:
            duration = float(hit.get("duration") or 0)
            if min_duration is not None and duration < min_duration:
                continue
            best = self._best_pixabay_video(hit.get("videos") or {})
            if best is None:
                continue
            width = int(best.get("width") or 0)
            height = int(best.get("height") or 0)
            if orientation == "portrait" and height <= width:
                continue
            clips.append(
                Clip(
                    provider="pixabay",
                    clip_id=str(hit.get("id")),
                    page_url=str(hit.get("pageURL") or ""),
                    author=str(hit.get("user") or "Pixabay"),
                    license=self.LICENSE,
                    file_url=str(best["url"]),
                    width=width,
                    height=height,
                    duration=duration,
                )
            )
        return clips

    def search_photos(
        self,
        query: str,
        orientation: str = "portrait",
        per_page: int = 5,
    ) -> list[Clip]:
        params = {
            "key": self.api_key or "",
            "q": query,
            "orientation": "vertical",
            "image_type": "photo",
            "per_page": str(per_page),
            "safesearch": "true",
        }
        url = f"{self.PHOTOS_URL}?{urllib.parse.urlencode(params)}"
        payload = self._get_json(url, {}, cache_key=f"pixabay:photos:{query}:{per_page}")
        clips: list[Clip] = []
        for hit in payload.get("hits") or []:
            width = int(hit.get("imageWidth") or 0)
            height = int(hit.get("imageHeight") or 0)
            if orientation == "portrait" and height <= width:
                continue
            file_url = hit.get("webformatURL") or hit.get("largeImageURL") or ""
            if not file_url:
                continue
            clips.append(
                Clip(
                    provider="pixabay",
                    clip_id=str(hit.get("id")),
                    page_url=str(hit.get("pageURL") or ""),
                    author=str(hit.get("user") or "Pixabay"),
                    license=self.LICENSE,
                    file_url=str(file_url),
                    width=width,
                    height=height,
                    duration=0.0,
                    is_photo=True,
                )
            )
        return clips


def default_stock_providers(
    cache: ResponseCache | None = None,
    http_get: HttpGet | None = None,
    include_wikimedia: bool = True,
) -> list[BrollProvider]:
    """Pexels primeiro, Pixabay de reserva, Wikimedia por último (V3).

    O Wikimedia Commons é sem chave e de licença livre: entra quando
    não há chave comercial configurada. A ordem é a da cascata — o
    banco licenciado pago/gratuito com chave vem antes.
    """
    from viralpanel.broll.providers.wikimedia import WikimediaCommonsProvider

    kwargs: dict = {}
    if cache is not None:
        kwargs["cache"] = cache
    if http_get is not None:
        kwargs["http_get"] = http_get
    providers: list[BrollProvider] = [PexelsProvider(**kwargs), PixabayProvider(**kwargs)]
    if include_wikimedia:
        providers.append(WikimediaCommonsProvider())
    return providers
