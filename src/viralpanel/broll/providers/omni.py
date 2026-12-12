"""V4 — Provedor de geração por IA (Gemini Omni Flash), com teto de custo.

Regras duras do plano:

- O nome do modelo vem de variável de ambiente (``BROLL_OMNI_MODEL``): o
  Veo 3.1 já foi descontinuado uma vez, então o id do modelo NÃO é fixo no
  código. Sem modelo configurado, o provedor fica indisponível.
- Orçamento por vídeo e por dia em configuração, com padrão **ZERO**: com
  orçamento zero, nenhuma chamada paga acontece — nem por engano. O teto
  nunca é ultrapassado, nem por vídeo nem por dia.
- O custo estimado de cada chamada é registrado em ``run_metadata``
  (via ``ResolvedScene.estimated_cost_usd`` / ``BrollService.manifest``).

NENHUMA chamada real é feita sem chave e sem orçamento. A chave vem de
``BROLL_OMNI_API_KEY`` (ou ``GEMINI_API_KEY`` como reserva) — nunca de
código, teste ou commit.

Fluxo da API: a geração de vídeo do Gemini é uma long-running operation
(``:predictLongRunning`` + poll da operação + download do vídeo), conforme
https://ai.google.dev/gemini-api/docs/video. O endpoint e o payload DEVEM
ser revalidados na documentação atual antes do primeiro uso real — o
modelo e o formato mudam com frequência. O transporte é injetável
(``http_post``/``http_get``) para testes não tocarem na rede.
"""
from __future__ import annotations

import json
import logging
import os
import time
from collections.abc import Callable
from datetime import date
from pathlib import Path

from viralpanel.broll.providers import (
    BrollProvider,
    Clip,
)

logger = logging.getLogger(__name__)

# Preço de terceiros (não confirmado na Google): ~US$ 0,07/s em 720p.
DEFAULT_PRICE_PER_SECOND_USD = 0.07
DEFAULT_POLL_INTERVAL_SECONDS = 10.0
DEFAULT_MAX_POLLS = 30

# http_post(url, headers, payload_dict) -> (status, headers_dict, body_bytes)
HttpPost = Callable[[str, dict[str, str], dict], tuple[int, dict[str, str], bytes]]
# http_get(url, headers) -> (status, headers_dict, body_bytes)
HttpGet = Callable[[str, dict[str, str]], tuple[int, dict[str, str], bytes]]


class BudgetTracker:
    """Teto de custo por vídeo e por dia, com padrão zero.

    O gasto do dia persiste num arquivo JSON (sobrevive a reinícios); o
    gasto do vídeo é em memória e zera com :meth:`new_video`.
    """

    def __init__(
        self,
        per_video_usd: float = 0.0,
        per_day_usd: float = 0.0,
        price_per_second_usd: float = DEFAULT_PRICE_PER_SECOND_USD,
        state_path: Path | str | None = None,
        today: date | None = None,
    ):
        self.per_video_usd = max(0.0, float(per_video_usd))
        self.per_day_usd = max(0.0, float(per_day_usd))
        self.price_per_second_usd = float(price_per_second_usd)
        self.state_path = Path(state_path) if state_path else None
        self._today = today or date.today()
        self.spent_video_usd = 0.0
        self.spent_day_usd = self._load_day_spent()

    def _load_day_spent(self) -> float:
        if self.state_path is None or not self.state_path.exists():
            return 0.0
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return 0.0
        if data.get("date") != self._today.isoformat():
            return 0.0
        try:
            return max(0.0, float(data.get("spent_usd") or 0.0))
        except (TypeError, ValueError):
            return 0.0

    def _save_day_spent(self) -> None:
        if self.state_path is None:
            return
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(
            json.dumps({"date": self._today.isoformat(), "spent_usd": round(self.spent_day_usd, 4)}),
            encoding="utf-8",
        )

    def estimate_cost(self, duration_seconds: float) -> float:
        return round(max(0.0, float(duration_seconds)) * self.price_per_second_usd, 4)

    def can_spend(self, amount_usd: float) -> bool:
        """Com orçamento zero, sempre False: nenhuma chamada paga acontece."""
        if amount_usd <= 0:
            return True  # custo zero não gasta nada
        return (
            self.spent_video_usd + amount_usd <= self.per_video_usd
            and self.spent_day_usd + amount_usd <= self.per_day_usd
        )

    def reserve(self, amount_usd: float) -> bool:
        """Reserva o valor se couber nos dois tetos; False sem gastar nada."""
        if not self.can_spend(amount_usd):
            return False
        self.spent_video_usd = round(self.spent_video_usd + amount_usd, 4)
        self.spent_day_usd = round(self.spent_day_usd + amount_usd, 4)
        self._save_day_spent()
        return True

    def new_video(self) -> None:
        """Zera o teto por vídeo (o teto por dia continua)."""
        self.spent_video_usd = 0.0


class OmniProvider(BrollProvider):
    """Geração de vídeo por IA (Gemini Omni Flash) — só gancho e cenas-chave.

    ``search``/``search_photos`` devolvem [] (geração não é busca): o uso é
    via :meth:`generate`, chamado pela cascata quando o banco não tem nada
    bom. Sem chave, sem modelo ou sem orçamento, ``available`` é False e
    ``generate`` retorna None sem tocar na rede.
    """

    name = "omni"
    LICENSE = "AI-generated video — verify provider terms before commercial use"

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        budget: BudgetTracker | None = None,
        http_post: HttpPost | None = None,
        http_get: HttpGet | None = None,
        sleep: Callable[[float], None] | None = None,
        poll_interval_seconds: float = DEFAULT_POLL_INTERVAL_SECONDS,
        max_polls: int = DEFAULT_MAX_POLLS,
    ):
        from viralpanel.config import get_settings

        settings = get_settings()
        self.api_key = (
            (api_key or os.environ.get("BROLL_OMNI_API_KEY") or settings.broll_omni_api_key
             or settings.gemini_api_key or "").strip()
            or None
        )
        self.model = (
            (model or os.environ.get("BROLL_OMNI_MODEL") or settings.broll_omni_model or "").strip()
            or None
        )
        self.budget = budget or BudgetTracker()
        self.http_post = http_post or _default_http_post
        self.http_get = http_get or _default_http_get
        self.sleep = sleep or time.sleep
        self.poll_interval_seconds = poll_interval_seconds
        self.max_polls = max_polls

    @property
    def available(self) -> bool:
        return self.api_key is not None and self.model is not None

    def search(self, query: str, orientation: str = "portrait", per_page: int = 10,
               min_duration: float | None = None) -> list[Clip]:
        return []

    def search_photos(self, query: str, orientation: str = "portrait", per_page: int = 5) -> list[Clip]:
        return []

    def download(self, clip: Clip, dest_path: Path) -> Path:
        dest_path = Path(dest_path)
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        status, _headers, body = self.http_get(clip.file_url, self._headers())
        if status != 200:
            raise RuntimeError(f"Omni: HTTP {status} no download de {clip.file_url}")
        if not body:
            raise RuntimeError(f"Omni: download vazio: {clip.file_url}")
        dest_path.write_bytes(body)
        return dest_path

    def _headers(self) -> dict[str, str]:
        return {"x-goog-api-key": self.api_key or "", "Content-Type": "application/json"}

    def estimate_cost(self, duration_seconds: float) -> float:
        return self.budget.estimate_cost(duration_seconds)

    def generate(
        self,
        prompt: str,
        duration_seconds: float,
        dest_path: Path,
        aspect_ratio: str = "9:16",
    ) -> Clip | None:
        """Gera um clipe por IA, se houver orçamento; None sem gastar nada.

        Sem chave/modelo, ou com custo estimado acima de qualquer teto, não
        faz nenhuma chamada HTTP e retorna None.
        """
        if not self.available:
            logger.debug("Omni indisponível (sem chave ou sem modelo); geração pulada.")
            return None
        cost = self.estimate_cost(duration_seconds)
        if not self.budget.reserve(cost):
            logger.warning(
                "Omni: custo estimado US$ %.4f acima do teto "
                "(vídeo US$ %.2f / dia US$ %.2f); geração recusada sem chamada.",
                cost, self.budget.per_video_usd, self.budget.per_day_usd,
            )
            return None
        try:
            video_uri, video_id = self._call_api(prompt, duration_seconds, aspect_ratio)
            clip = Clip(
                provider="omni",
                clip_id=video_id,
                page_url="",
                author="Gemini Omni",
                license=self.LICENSE,
                file_url=video_uri,
                width=720,
                height=1280,
                duration=duration_seconds,
            )
            self.download(clip, dest_path)
            logger.info("Omni gerou %s (US$ %.4f estimado)", video_id, cost)
            return clip
        except Exception as exc:
            # A reserva já foi feita: o gasto estimado conta mesmo com falha
            # (a chamada foi paga). Loga e devolve None para a cascata seguir.
            logger.warning("Omni: geração falhou após reserva de US$ %.4f: %s", cost, exc)
            return None

    def _call_api(self, prompt: str, duration_seconds: float, aspect_ratio: str) -> tuple[str, str]:
        """Long-running operation do Gemini; devolve (video_uri, operation_id)."""
        base = "https://generativelanguage.googleapis.com/v1beta/models"
        start_url = f"{base}/{self.model}:predictLongRunning"
        payload = {
            "instances": [{"prompt": prompt}],
            "parameters": {
                "aspectRatio": aspect_ratio,
                "durationSeconds": int(round(duration_seconds)),
            },
        }
        status, _headers, body = self.http_post(start_url, self._headers(), payload)
        if status != 200:
            raise RuntimeError(f"Omni: HTTP {status} ao iniciar geração: {body[:200]!r}")
        data = json.loads(body.decode("utf-8"))
        operation = str(data.get("name") or "")
        if not operation:
            raise RuntimeError(f"Omni: resposta sem operation: {data}")
        for _ in range(self.max_polls):
            self.sleep(self.poll_interval_seconds)
            status, _headers, body = self.http_get(
                f"https://generativelanguage.googleapis.com/v1beta/{operation}",
                self._headers(),
            )
            if status != 200:
                raise RuntimeError(f"Omni: HTTP {status} ao consultar operação: {body[:200]!r}")
            data = json.loads(body.decode("utf-8"))
            if data.get("done"):
                response = data.get("response") or {}
                videos = response.get("generatedVideos") or []
                if not videos:
                    raise RuntimeError(f"Omni: operação concluída sem vídeo: {data}")
                video = videos[0].get("video") or {}
                uri = str(video.get("uri") or "")
                if not uri:
                    raise RuntimeError(f"Omni: vídeo sem URI: {data}")
                return uri, operation.rsplit("/", 1)[-1]
        raise RuntimeError(f"Omni: operação {operation} não concluiu após {self.max_polls} polls")


def _default_http_post(url: str, headers: dict[str, str], payload: dict) -> tuple[int, dict[str, str], bytes]:
    import urllib.error
    import urllib.request

    req = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST"
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, {k.lower(): v for k, v in exc.headers.items()}, exc.read() if exc.fp else b""


def _default_http_get(url: str, headers: dict[str, str]) -> tuple[int, dict[str, str], bytes]:
    import urllib.error
    import urllib.request

    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, {k.lower(): v for k, v in exc.headers.items()}, exc.read() if exc.fp else b""
