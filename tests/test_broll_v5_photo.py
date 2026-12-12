"""V5 — Foto com movimento: aceite do plano.

- Nenhuma cena do vídeo final fica sem movimento, mesmo quando o banco e
  a IA falham: a foto vira clipe animado (zoompan) com a duração da cena.
- A cascata resolve a cena com foto quando não há vídeo em nenhum provedor.
"""
import subprocess
from pathlib import Path

import pytest

from viralpanel.broll.kenburns import clip_has_motion, photo_to_video
from viralpanel.broll.planner import Scene, ScenePlan
from viralpanel.broll.providers.stock import PexelsProvider, ResponseCache
from viralpanel.broll.service import BrollService
from viralpanel.storage import StorageManager


def _make_photo(tmp_path, name="photo.png"):
    """Foto de teste 720x1280 com padrão (testsrc) — tem textura p/ o zoom."""
    path = tmp_path / name
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi",
            "-i", "testsrc=size=720x1280:rate=1:duration=1",
            "-frames:v", "1",
            str(path),
        ],
        check=True, capture_output=True, timeout=60,
    )
    return path


@pytest.mark.parametrize("movement", ["slow_zoom_in", "slow_zoom_out", "slow_pan_left", "slow_pan_right"])
def test_photo_to_video_has_motion_for_every_movement(tmp_path, movement):
    photo = _make_photo(tmp_path)
    out = tmp_path / f"out-{movement}.mp4"
    result = photo_to_video(photo, 4.0, out, movement=movement)
    assert result.exists() and result.stat().st_size > 0
    assert clip_has_motion(result, 4.0) is True, f"{movement} não gerou movimento"


def test_static_frame_is_detected_as_no_motion(tmp_path):
    """Controle: um clipe de cor sólida NÃO tem movimento (o detector funciona)."""
    static = tmp_path / "static.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi",
            "-i", "color=c=#112233:s=1080x1920:r=24:d=4",
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
            str(static),
        ],
        check=True, capture_output=True, timeout=60,
    )
    assert clip_has_motion(static, 4.0) is False


def test_photo_to_video_rejects_missing_photo(tmp_path):
    with pytest.raises(FileNotFoundError):
        photo_to_video(tmp_path / "nao-existe.png", 4.0, tmp_path / "out.mp4")


def _ten_scene_plan():
    scenes = [
        Scene(
            index=i,
            kind="gancho" if i == 0 else ("fechamento" if i == 9 else "fato"),
            narration_text=f"trecho {i}",
            visual_query_en=f"query {i}",
            visual_prompt=f"Scene {i}",
            movement="slow_zoom_in",
            start=float(i * 4),
            end=float((i + 1) * 4),
        )
        for i in range(10)
    ]
    return ScenePlan(scenes=scenes, voice_duration=40.0)


class FakePhotoTransport:
    """Pexels sem vídeos, mas com fotos; download devolve um PNG válido."""

    def __init__(self, photo_path: Path):
        self.photo_bytes = photo_path.read_bytes()
        self.calls: list[str] = []

    def http_get(self, url, headers):
        self.calls.append(url)
        if "api.pexels.com/v1/search" in url:
            import json

            payload = {
                "photos": [
                    {
                        "id": 4242,
                        "url": "https://www.pexels.com/photo/4242/",
                        "photographer": "Foto Author",
                        "width": 720,
                        "height": 1280,
                        "src": {"large2x": "https://images.pexels.com/photo-4242.jpeg"},
                    }
                ]
            }
            return 200, {}, json.dumps(payload).encode()
        if "api.pexels.com/videos/search" in url:
            import json

            return 200, {}, json.dumps({"videos": []}).encode()
        if "images.pexels.com" in url:
            return 200, {}, self.photo_bytes
        raise AssertionError(f"URL inesperada: {url}")


def test_service_falls_back_to_photo_when_no_video_available(tmp_path):
    photo = _make_photo(tmp_path)
    transport = FakePhotoTransport(photo)
    provider = PexelsProvider(
        api_key="fake-key",
        cache=ResponseCache(tmp_path / "cache"),
        http_get=transport.http_get,
    )
    service = BrollService(
        providers=[provider],
        storage=StorageManager(tmp_path / "storage"),
    )
    resolved = service.resolve_plan(_ten_scene_plan(), "run-v5")
    photos = [r for r in resolved if r.source == "photo"]
    assert len(photos) >= 1
    assert all(r.clip.is_photo for r in photos)
    assert all(r.local_path and r.local_path.exists() for r in photos)
    # A foto baixada é animável: vira clipe com movimento.
    animated = photo_to_video(photos[0].local_path, 4.0, tmp_path / "animated.mp4")
    assert clip_has_motion(animated, 4.0) is True
