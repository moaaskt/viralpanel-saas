"""Interface comum dos provedores de b-roll (V3/V4).

Tanto o banco de vídeos gratuito (Pexels, Pixabay) quanto a geração por IA
(Omni) falam esta interface: ``search`` devolve candidatos e ``download``
baixa o arquivo para o armazenamento local. A cascata do ``BrollService``
não conhece o provedor concreto — só a ordem de tentativa.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path


class RateLimitError(RuntimeError):
    """Provedor devolveu HTTP 429 e as tentativas se esgotaram."""


class ProviderUnavailableError(RuntimeError):
    """Provedor sem chave configurada ou com falha que impede o uso."""


@dataclass(frozen=True)
class Clip:
    """Um clipe (ou foto) candidato, com os dados de licença para o V7."""

    provider: str  # "pexels" | "pixabay" | "omni" | "photo"
    clip_id: str
    page_url: str  # URL de origem (página do clipe, para crédito)
    author: str
    license: str  # ex.: "Pexels License", "Pixabay License"
    file_url: str  # URL direta do arquivo (download local, nunca hotlink)
    width: int = 0
    height: int = 0
    duration: float = 0.0  # segundos; 0.0 para foto
    is_photo: bool = False

    @property
    def is_portrait(self) -> bool:
        return self.height > self.width

    def manifest_entry(self, scene_index: int, local_path: str | None = None) -> dict:
        """Entrada de rastreio (V7): de onde veio cada clipe do vídeo final."""
        return {
            "scene_index": scene_index,
            "provider": self.provider,
            "id": self.clip_id,
            "url": self.page_url,
            "author": self.author,
            "license": self.license,
            "file_url": self.file_url,
            "local_path": local_path,
            "width": self.width,
            "height": self.height,
            "duration": self.duration,
            "is_photo": self.is_photo,
        }


@dataclass
class SearchResult:
    """Resultado de uma busca: clipes + se o provedor estava disponível."""

    clips: list[Clip] = field(default_factory=list)
    provider: str = ""


class BrollProvider(ABC):
    """Contrato mínimo de um provedor de b-roll."""

    name: str = "base"

    #: True quando o ``clip_id`` é o título do arquivo (Wikimedia): a
    #: relevância título x query pode ser medida e exigida. Provedores
    #: de id opaco (Pexels/Pixabay/Omni) deixam False — a busca deles já
    #: é por query, então a ordem do provedor manda.
    ids_are_titles: bool = False

    @property
    @abstractmethod
    def available(self) -> bool:
        """False quando o provedor não pode ser usado (ex.: sem chave)."""

    @abstractmethod
    def search(
        self,
        query: str,
        orientation: str = "portrait",
        per_page: int = 10,
        min_duration: float | None = None,
    ) -> list[Clip]:
        """Busca clipes pela query; [] quando nada é encontrado."""

    @abstractmethod
    def search_photos(
        self,
        query: str,
        orientation: str = "portrait",
        per_page: int = 5,
    ) -> list[Clip]:
        """Busca fotos (último recurso, V5); [] quando nada é encontrado."""

    @abstractmethod
    def download(self, clip: Clip, dest_path: Path) -> Path:
        """Baixa o arquivo do clipe para ``dest_path`` e devolve o caminho."""
