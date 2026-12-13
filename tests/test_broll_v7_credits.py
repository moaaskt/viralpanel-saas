"""V7 — Licenças, créditos e rastreio: aceite do plano.

- Para qualquer vídeo, é possível listar de onde veio cada clipe
  (provedor, id, URL de origem, autor, licença) e o custo estimado.
- Os créditos (Pexels/Pixabay) vão para a descrição do post.
"""
import json
import subprocess
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

from viralpanel.broll.credits import build_credits_text
from viralpanel.broll.providers.stock import PexelsProvider, ResponseCache
from viralpanel.broll.service import BrollService
from viralpanel.models import Script
from viralpanel.publishing.metadata import MetadataGenerator, with_broll_credits
from viralpanel.storage import StorageManager


def _manifest():
    return {
        "clips": [
            {
                "scene_index": 0, "provider": "pexels", "id": "101",
                "url": "https://www.pexels.com/video/101/", "author": "Ana Silva",
                "license": "Pexels License", "resolved": True,
            },
            {
                "scene_index": 1, "provider": "pixabay", "id": "202",
                "url": "https://pixabay.com/videos/202/", "author": "Bruno Souza",
                "license": "Pixabay License", "is_photo": True, "resolved": True,
            },
            {
                "scene_index": 2, "provider": "omni", "id": "op-1",
                "url": "", "author": "Gemini Omni",
                "license": "AI-generated video", "resolved": True,
            },
            # Mesmo clipe da cena 0 reutilizado: o crédito aparece uma só vez.
            {
                "scene_index": 3, "provider": "pexels", "id": "101",
                "url": "https://www.pexels.com/video/101/", "author": "Ana Silva",
                "license": "Pexels License", "resolved": True,
            },
            {"scene_index": 4, "provider": None, "id": None, "resolved": False},
        ],
        "resolved_count": 4,
        "total_scenes": 5,
        "estimated_cost_usd": 0.28,
    }


def test_credits_text_lists_each_distinct_clip_once():
    text = build_credits_text(_manifest())
    assert "Ana Silva" in text
    assert "https://www.pexels.com/video/101/" in text
    assert "Pexels" in text
    assert "Bruno Souza" in text
    assert "https://pixabay.com/videos/202/" in text
    assert "Pixabay" in text
    assert "Foto:" in text  # o clipe da Pixabay é foto
    assert "gerado por IA (Gemini Omni)" in text
    assert text.count("Ana Silva") == 1, "clipe reutilizado não duplica o crédito"


def test_credits_text_empty_without_resolved_clips():
    assert build_credits_text(None) == ""
    assert build_credits_text({}) == ""
    assert build_credits_text({"clips": []}) == ""
    assert build_credits_text({"clips": [{"resolved": False}]}) == ""


def test_with_broll_credits_appends_to_description_and_caption():
    meta = MetadataGenerator().generate("Texto do roteiro.", "youtube", hook="Gancho forte")
    assert "Créditos" not in meta.formatted_caption
    credited = with_broll_credits(meta, _manifest())
    assert "Ana Silva" in credited.description
    assert "Ana Silva" in credited.formatted_caption
    assert "Pexels" in credited.formatted_caption
    assert credited.title == meta.title  # título não muda
    assert credited.platform == meta.platform


def test_with_broll_credits_without_manifest_returns_metadata_unchanged():
    meta = MetadataGenerator().generate("Texto do roteiro.", "tiktok", hook="Gancho")
    assert with_broll_credits(meta, None) == meta
    assert with_broll_credits(meta, {"clips": []}) == meta


def _make_real_clip(tmp_path):
    # Textura animada (testsrc), não cor sólida: o validador de movimento
    # mede a diferença entre o início e o fim de cada cena, e um zoom
    # sobre cor sólida continua sólido (diferença ~0).
    path = tmp_path / "real.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc=size=720x1280:rate=24:duration=8",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)],
        check=True, capture_output=True, timeout=60,
    )
    return path


def test_build_source_video_records_manifest_and_cost_on_script(tmp_path):
    real_clip = _make_real_clip(tmp_path)
    clip_bytes = real_clip.read_bytes()

    class FakeTransport:
        def http_get(self, url, headers):
            if "api.pexels.com/videos/search" in url:
                query = parse_qs(urlparse(url).query).get("query", [""])[0]
                videos = [
                    {
                        "id": f"{query}-{j}", "width": 720, "height": 1280,
                        "duration": 8.0, "url": f"https://www.pexels.com/video/{query}-{j}/",
                        "user": {"name": f"Author {j}"},
                        "video_files": [{
                            "link": f"https://videos.pexels.com/f/{query}-{j}.mp4",
                            "width": 720, "height": 1280, "quality": "hd",
                            "file_type": "video/mp4",
                        }],
                    }
                    for j in range(3)
                ]
                return 200, {}, json.dumps({"videos": videos}).encode()
            return 200, {}, clip_bytes

    transport = FakeTransport()
    provider = PexelsProvider(
        api_key="fake-key",
        cache=ResponseCache(tmp_path / "cache"),
        http_get=transport.http_get,
    )
    service = BrollService(providers=[provider], storage=StorageManager(tmp_path / "storage"))
    script = Script(
        source_video_id="x",
        hook="Você sabia que gatos não sentem doce?",
        script_text=" ".join(f"palavra{i + 1}" for i in range(100)) + ".",
        version=1,
        metadata_json={},
    )
    words = [
        {"word": f"palavra{i + 1}", "start": round(i * 0.4, 3), "end": round((i + 1) * 0.4, 3)}
        for i in range(100)
    ]
    result = service.build_source_video("run-v7", script, 40.0, words, ass_path=None)
    assert result is not None, "montagem+validador deveriam passar"
    manifest = result["manifest"]
    assert manifest["resolved_count"] >= 8
    assert manifest["estimated_cost_usd"] == 0.0  # só banco gratuito
    assert manifest["total_scenes"] == len(result["plan"].scenes)
    assert 8 <= manifest["total_scenes"] <= 14  # aceite V2 para 40 s de voz
    for entry in manifest["clips"]:
        if entry["resolved"]:
            assert entry["provider"] in ("pexels", "pixabay", "omni", "photo")
            assert entry["id"]
            assert entry["author"]
            assert entry["license"]
            assert entry["url"]
    # O manifesto fica no Script (para os créditos na publicação) e o plano também.
    stored = (script.metadata_json or {}).get("broll_manifest")
    assert stored is not None
    assert len(stored["clips"]) == manifest["total_scenes"]
    assert stored["estimated_cost_usd"] == 0.0
    assert "scene_plan" in (script.metadata_json or {})
    # E os créditos saem do manifesto armazenado.
    credits = build_credits_text(stored)
    assert "Pexels" in credits
    assert "Author 0" in credits
