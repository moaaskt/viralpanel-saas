"""V3 — Provedor de banco de vídeos: aceite do plano.

- Plano de 10 cenas -> pelo menos 8 com clipe; nenhum clipe se repete.
- Pexels primeiro, Pixabay de reserva quando a Pexels não tem nada.
- HTTP 429: espera (Retry-After) e tenta de novo; esgotado, levanta
  RateLimitError e a cascata segue para o próximo provedor.
- Cache de 24 h: segunda busca igual não toca na rede; cache expirado
  busca de novo. Sem chave, o provedor fica indisponível.
"""
import json
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

from viralpanel.broll.providers import RateLimitError
from viralpanel.broll.providers.stock import (
    PexelsProvider,
    PixabayProvider,
    ResponseCache,
)
from viralpanel.broll.service import BrollService, pick_best_clip
from viralpanel.broll.providers import Clip
from viralpanel.storage import StorageManager


def pexels_video(vid, duration=8.0, width=720, height=1280):
    return {
        "id": vid,
        "width": width,
        "height": height,
        "duration": duration,
        "url": f"https://www.pexels.com/video/{vid}/",
        "user": {"name": f"Author {vid}"},
        "video_files": [
            {
                "link": f"https://videos.pexels.com/video-files/{vid}/file.mp4",
                "width": width,
                "height": height,
                "quality": "hd",
                "file_type": "video/mp4",
            }
        ],
    }


def pixabay_hit(vid, duration=8.0, width=720, height=1280):
    return {
        "id": vid,
        "pageURL": f"https://pixabay.com/videos/{vid}/",
        "user": f"Author {vid}",
        "duration": duration,
        "videos": {
            "large": {"url": f"https://cdn.pixabay.com/video/{vid}.mp4", "width": width, "height": height},
            "medium": {"url": f"https://cdn.pixabay.com/video/{vid}-m.mp4", "width": 640, "height": 360},
        },
    }


class FakeTransport:
    """HTTP falso: payloads por provedor + 429 controlado + log de chamadas."""

    def __init__(self, pexels_by_query=None, pixabay_by_query=None, fail_429_times=0):
        self.pexels_by_query = pexels_by_query or {}
        self.pixabay_by_query = pixabay_by_query or {}
        self.fail_429_times = fail_429_times
        self.calls: list[str] = []
        self.sleeps: list[float] = []
        self._429_count = 0

    def sleep(self, seconds: float):
        self.sleeps.append(seconds)

    def http_get(self, url, headers):
        self.calls.append(url)
        if url.startswith("https://videos.pexels.com/") or url.startswith("https://cdn.pixabay.com/"):
            return 200, {}, b"FAKEVIDEO" + url.encode()
        if "api.pexels.com" in url:
            if self._429_count < self.fail_429_times:
                self._429_count += 1
                return 429, {"retry-after": "0"}, b""
            query = parse_qs(urlparse(url).query).get("query", [""])[0]
            videos = self.pexels_by_query.get(query, [])
            return 200, {}, json.dumps({"videos": videos}).encode()
        if "pixabay.com/api/videos" in url:
            query = parse_qs(urlparse(url).query).get("q", [""])[0]
            hits = self.pixabay_by_query.get(query, [])
            return 200, {}, json.dumps({"hits": hits}).encode()
        if "pixabay.com/api/" in url:
            return 200, {}, json.dumps({"hits": []}).encode()
        raise AssertionError(f"URL inesperada no transporte falso: {url}")


def _ten_scene_plan():
    """Plano exato de 10 cenas de 4 s (40 s), uma query distinta por cena."""
    from viralpanel.broll.planner import Scene, ScenePlan

    scenes = [
        Scene(
            index=i,
            kind="gancho" if i == 0 else ("fechamento" if i == 9 else "fato"),
            narration_text=f"trecho da cena {i}",
            visual_query_en=f"scene query {i}",
            visual_prompt=f"Scene {i}",
            movement="slow_zoom_in",
            start=float(i * 4),
            end=float((i + 1) * 4),
        )
        for i in range(10)
    ]
    return ScenePlan(scenes=scenes, voice_duration=40.0)


def _service_for(transport, tmp_path):
    cache = ResponseCache(tmp_path / "cache")
    providers = [
        PexelsProvider(api_key="fake-pexels-key", cache=cache, http_get=transport.http_get, sleep=transport.sleep),
        PixabayProvider(api_key="fake-pixabay-key", cache=cache, http_get=transport.http_get, sleep=transport.sleep),
    ]
    return BrollService(providers=providers, storage=StorageManager(tmp_path / "storage"))


def test_ten_scenes_get_at_least_eight_clips_without_repeats(tmp_path):
    queries = {}
    plan = _ten_scene_plan()
    for scene in plan.scenes:
        queries[scene.visual_query_en] = [
            pexels_video(f"{scene.index}-{j}", duration=6.0 + j) for j in range(3)
        ]
    transport = FakeTransport(pexels_by_query=queries)
    service = _service_for(transport, tmp_path)

    resolved = service.resolve_plan(plan, "run-v3")

    assert len(resolved) == len(plan.scenes)
    got = [r for r in resolved if r.resolved]
    assert len(got) >= 8
    ids = [r.clip.clip_id for r in got]
    assert len(ids) == len(set(ids)), "clipe repetido no mesmo vídeo"
    assert all(r.clip.is_portrait for r in got)
    assert all(r.local_path and r.local_path.exists() for r in got)
    assert all(r.source == "stock" for r in got)


def test_pixabay_is_fallback_when_pexels_has_nothing(tmp_path):
    plan = _ten_scene_plan()
    pixabay_by_query = {
        scene.visual_query_en: [pixabay_hit(f"px-{scene.index}", duration=9.0)]
        for scene in plan.scenes
    }
    transport = FakeTransport(pexels_by_query={}, pixabay_by_query=pixabay_by_query)
    service = _service_for(transport, tmp_path)

    resolved = service.resolve_plan(plan, "run-v3-fallback")

    got = [r for r in resolved if r.resolved]
    assert len(got) >= 8
    assert all(r.clip.provider == "pixabay" for r in got)


def test_rate_limit_retries_with_retry_after_then_succeeds(tmp_path):
    plan = _ten_scene_plan()
    scene = plan.scenes[0]
    transport = FakeTransport(
        pexels_by_query={scene.visual_query_en: [pexels_video("rl-1", duration=8.0)]},
        fail_429_times=2,
    )
    provider = PexelsProvider(
        api_key="fake-key", http_get=transport.http_get, sleep=transport.sleep
    )
    clips = provider.search(scene.visual_query_en)
    assert len(clips) == 1
    assert clips[0].clip_id == "rl-1"
    assert transport.sleeps == [0.0, 0.0]
    assert transport._429_count == 2


def test_rate_limit_exhausted_raises_and_service_continues(tmp_path):
    plan = _ten_scene_plan()
    transport = FakeTransport(fail_429_times=99)
    provider = PexelsProvider(
        api_key="fake-key", http_get=transport.http_get, sleep=transport.sleep
    )
    with pytest.raises(RateLimitError):
        provider.search(plan.scenes[0].visual_query_en)

    # No serviço, o 429 esgotado não derruba o vídeo: a Pexels falha e a
    # cascata tenta a Pixabay (que aqui não tem nada) — nenhuma cena resolve,
    # mas nenhuma exceção vaza.
    service = _service_for(transport, tmp_path)
    resolved = service.resolve_plan(plan, "run-v3-429")
    assert all(r.clip is None for r in resolved)


def test_cache_avoids_second_request_and_expires_after_24h(tmp_path):
    cache = ResponseCache(tmp_path / "cache")
    transport = FakeTransport(
        pexels_by_query={"cat close up": [pexels_video("c1", duration=8.0)]}
    )
    provider = PexelsProvider(
        api_key="fake-key", cache=cache, http_get=transport.http_get
    )
    first = provider.search("cat close up")
    assert len(first) == 1
    search_calls = [c for c in transport.calls if "api.pexels.com" in c]
    assert len(search_calls) == 1

    second = provider.search("cat close up")
    assert len(second) == 1
    search_calls = [c for c in transport.calls if "api.pexels.com" in c]
    assert len(search_calls) == 1, "segunda busca igual deveria usar o cache"

    # Envelhece o cache em 25 h: a próxima busca toca na rede de novo.
    cache_file = next((tmp_path / "cache").glob("*.json"))
    data = json.loads(cache_file.read_text())
    data["fetched_at"] = "2026-12-10T00:00:00+00:00"
    cache_file.write_text(json.dumps(data))
    third = provider.search("cat close up")
    assert len(third) == 1
    search_calls = [c for c in transport.calls if "api.pexels.com" in c]
    assert len(search_calls) == 2


def test_provider_without_key_is_unavailable(monkeypatch):
    monkeypatch.delenv("PEXELS_API_KEY", raising=False)
    monkeypatch.delenv("PIXABAY_API_KEY", raising=False)
    assert PexelsProvider().available is False
    assert PixabayProvider().available is False
    assert PexelsProvider(api_key="x").available is True


def test_pick_best_prefers_long_enough_portrait_and_closest_height():
    clips = [
        Clip(provider="pexels", clip_id="short", page_url="u", author="a", license="L",
             file_url="f", width=720, height=1280, duration=2.0),
        Clip(provider="pexels", clip_id="long", page_url="u", author="a", license="L",
             file_url="f", width=720, height=1280, duration=9.0),
        Clip(provider="pexels", clip_id="landscape", page_url="u", author="a", license="L",
             file_url="f", width=1280, height=720, duration=12.0),
    ]
    best = pick_best_clip(clips, 4.0, used_ids=set())
    assert best.clip_id == "long"
    # Já usado: não repete.
    assert pick_best_clip(clips, 4.0, used_ids={"long"}) is None or \
        pick_best_clip(clips, 4.0, used_ids={"long"}).clip_id != "long"
    # Sem clipe longo o bastante, aceita o mais longo disponível.
    assert pick_best_clip(clips, 20.0, used_ids=set()).clip_id == "long"


def test_pick_best_prefers_title_relevance_over_duration():
    """Com query, a relevância do título manda: um clipe curto e coerente
    ganha de um longo e incoerente (o bug do vídeo de teste do memes)."""
    clips = [
        Clip(provider="wikimedia", clip_id="File:BBC Micro computer museum.jpg",
             page_url="u", author="a", license="L", file_url="f",
             width=720, height=1280, duration=9.0),
        Clip(provider="wikimedia", clip_id="File:Elephants at the zoo.jpg",
             page_url="u", author="a", license="L", file_url="f",
             width=720, height=1280, duration=4.0),
    ]
    best = pick_best_clip(clips, 4.0, used_ids=set(), query="elephants zoo")
    assert best.clip_id == "File:Elephants at the zoo.jpg"
    # Sem query, o comportamento antigo (folga de duração/altura) continua
    # valendo: o clipe de 4,0 s casa exato com a cena e ganha do de 9,0 s.
    best = pick_best_clip(clips, 4.0, used_ids=set())
    assert best.clip_id == "File:Elephants at the zoo.jpg"
