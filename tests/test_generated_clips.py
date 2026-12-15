"""Clipes pré-gerados no Google Flow (custo zero) — validação e cascata.

- A pasta de clipes é ``scene-00.mp4``, ``scene-01.mp4``, ... (um por cena).
- A validação é fail-closed: retrato, duração mínima, movimento e sem
  texto embutido persistente. Clipe reprovado cai para o b-roll.
- Sem chaves Pexels/Pixabay, a cascata continua funcionando: só o
  Wikimedia fica disponível e o b-roll vem dele.
"""
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

from viralpanel.broll.generated import (
    find_generated_clip,
    validate_generated_clip,
)
from viralpanel.broll.planner import Scene, ScenePlan
from viralpanel.broll.providers import BrollProvider, Clip
from viralpanel.broll.providers.stock import (
    PexelsProvider,
    PixabayProvider,
    default_stock_providers,
)
from viralpanel.broll.service import BrollService
from viralpanel.storage import StorageManager


def _make_clip(tmp_path, name, source="testsrc", size="720x1280", duration=4.0):
    """Clipe de teste: testsrc (animado) ou color=<cor> (parado), retrato por padrão."""
    path = tmp_path / name
    if source.startswith("color="):
        lavfi_input = f"{source}:size={size}:rate=24:duration={duration}"
    else:
        lavfi_input = f"{source}=size={size}:rate=24:duration={duration}"
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi",
            "-i", lavfi_input,
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
            str(path),
        ],
        check=True, capture_output=True, timeout=60,
    )
    return path


def _one_scene_plan(duration=3.0):
    scene = Scene(
        index=0,
        kind="gancho",
        narration_text="Você sabia que o primeiro vídeo do YouTube tem só 19 segundos?",
        visual_query_en="elephants zoo",
        visual_prompt="Elephants at the zoo",
        movement="slow_zoom_in",
        start=0.0,
        end=duration,
    )
    return ScenePlan(scenes=[scene], voice_duration=duration)


@dataclass
class FakeDetection:
    text: str
    confidence: float = 0.9


class FakeOCR:
    """OCR fake: devolve as detecções configuradas por chamada."""

    def __init__(self, per_call):
        self.per_call = per_call
        self.calls = 0

    def detect(self, image_path):
        idx = min(self.calls, len(self.per_call) - 1)
        self.calls += 1
        return [FakeDetection(text=t) for t in self.per_call[idx]]


class RaisingOCR:
    def detect(self, image_path):
        from viralpanel.media.visual_gate import VisualGateTechnicalError

        raise VisualGateTechnicalError("ocr_unavailable: fake")


def test_find_generated_clip_por_indice_e_extensao(tmp_path):
    generated_dir = tmp_path / "flow"
    generated_dir.mkdir()
    (generated_dir / "scene-00.mp4").write_bytes(b"fake")
    (generated_dir / "scene-01.mov").write_bytes(b"fake")
    (generated_dir / "scene-02.txt").write_text("não é vídeo")
    assert find_generated_clip(generated_dir, 0) == generated_dir / "scene-00.mp4"
    assert find_generated_clip(generated_dir, 1) == generated_dir / "scene-01.mov"
    assert find_generated_clip(generated_dir, 2) is None
    assert find_generated_clip(generated_dir, 3) is None
    assert find_generated_clip(tmp_path / "inexistente", 0) is None
    assert find_generated_clip(None, 0) is None


def test_validate_moving_portrait_clip_is_valid(tmp_path):
    clip = _make_clip(tmp_path, "scene-00.mp4")
    result = validate_generated_clip(clip, 3.0, ocr_engine=FakeOCR([[], []]))
    assert result.is_valid, result.errors
    assert result.metrics["width"] == 720
    assert result.metrics["height"] == 1280
    assert result.metrics["motion"] >= 1.0


def test_validate_static_clip_is_rejected(tmp_path):
    clip = _make_clip(tmp_path, "scene-00.mp4", source="color=c=red")
    result = validate_generated_clip(clip, 3.0, ocr_engine=FakeOCR([[], []]))
    assert not result.is_valid
    assert any("parado" in e for e in result.errors)


def test_validate_landscape_clip_is_rejected(tmp_path):
    clip = _make_clip(tmp_path, "scene-00.mp4", size="1280x720")
    result = validate_generated_clip(clip, 3.0, ocr_engine=FakeOCR([[], []]))
    assert not result.is_valid
    assert any("retrato" in e for e in result.errors)


def test_validate_too_short_clip_is_rejected(tmp_path):
    clip = _make_clip(tmp_path, "scene-00.mp4", duration=0.5)
    result = validate_generated_clip(clip, 3.0, ocr_engine=FakeOCR([[], []]))
    assert not result.is_valid
    assert any("curto" in e for e in result.errors)


def test_validate_missing_file_is_rejected(tmp_path):
    result = validate_generated_clip(tmp_path / "scene-00.mp4", 3.0, ocr_engine=FakeOCR([[], []]))
    assert not result.is_valid


def test_validate_persistent_text_is_rejected(tmp_path):
    clip = _make_clip(tmp_path, "scene-00.mp4")
    # Texto confiante nos DOIS frames amostrados = embutido persistente.
    result = validate_generated_clip(clip, 3.0, ocr_engine=FakeOCR([["LEGEND"], ["LEGEND"]]))
    assert not result.is_valid
    assert any("texto embutido" in e for e in result.errors)


def test_validate_single_frame_text_is_only_warning(tmp_path):
    clip = _make_clip(tmp_path, "scene-00.mp4")
    # Texto num frame só pode ser falso positivo: não reprova.
    result = validate_generated_clip(clip, 3.0, ocr_engine=FakeOCR([["LEGEND"], []]))
    assert result.is_valid, result.errors


def test_validate_ocr_unavailable_fails_closed(tmp_path):
    clip = _make_clip(tmp_path, "scene-00.mp4")
    result = validate_generated_clip(clip, 3.0, ocr_engine=RaisingOCR())
    assert not result.is_valid
    assert any("OCR" in e for e in result.errors)


class _LocalStockProvider(BrollProvider):
    """Provedor de b-roll fake, com um clipe local e contagem de buscas."""

    name = "localstock"

    def __init__(self, clip_path):
        self._clip_path = Path(clip_path)
        self.searches = 0

    @property
    def available(self):
        return True

    def search(self, query, orientation="portrait", per_page=10, min_duration=None):
        self.searches += 1
        return [
            Clip(
                provider="localstock",
                clip_id="stock-1",
                page_url="",
                author="t",
                license="t",
                file_url=str(self._clip_path),
                width=720,
                height=1280,
                duration=6.0,
            )
        ]

    def search_photos(self, query, orientation="portrait", per_page=5):
        return []

    def download(self, clip, dest_path):
        shutil.copyfile(self._clip_path, dest_path)
        return Path(dest_path)


def _service(tmp_path, generated_dir=None):
    stock_clip = _make_clip(tmp_path, "stock.mp4")
    provider = _LocalStockProvider(stock_clip)
    service = BrollService(
        providers=[provider],
        storage=StorageManager(tmp_path / "storage"),
        generated_clips_dir=generated_dir,
    )
    return service, provider


def test_generated_clip_wins_over_stock_and_stock_is_not_consulted(tmp_path):
    generated_dir = tmp_path / "flow"
    generated_dir.mkdir()
    _make_clip(generated_dir, "scene-00.mp4")
    service, provider = _service(tmp_path, generated_dir)
    resolved = service.resolve_plan(_one_scene_plan(), "run-flow")
    assert len(resolved) == 1
    assert resolved[0].resolved
    assert resolved[0].source == "generated"
    assert resolved[0].clip.provider == "generated"
    assert provider.searches == 0
    assert resolved[0].manifest_entry()["source"] == "generated"


def test_rejected_generated_clip_falls_back_to_stock(tmp_path):
    generated_dir = tmp_path / "flow"
    generated_dir.mkdir()
    _make_clip(generated_dir, "scene-00.mp4", source="color=c=red")
    service, provider = _service(tmp_path, generated_dir)
    resolved = service.resolve_plan(_one_scene_plan(), "run-flow-fallback")
    assert resolved[0].resolved
    assert resolved[0].source == "stock"
    assert provider.searches >= 1


def test_resolve_plan_accepts_generated_dir_per_call(tmp_path):
    generated_dir = tmp_path / "flow"
    generated_dir.mkdir()
    _make_clip(generated_dir, "scene-00.mp4")
    service, _provider = _service(tmp_path, generated_dir=None)
    resolved = service.resolve_plan(
        _one_scene_plan(), "run-flow-call", generated_clips_dir=generated_dir
    )
    assert resolved[0].source == "generated"


def test_stock_cascade_works_without_pexels_pixabay_keys(monkeypatch):
    monkeypatch.delenv("PEXELS_API_KEY", raising=False)
    monkeypatch.delenv("PIXABAY_API_KEY", raising=False)
    assert PexelsProvider().available is False
    assert PixabayProvider().available is False
    providers = default_stock_providers()
    available = [p.name for p in providers if p.available]
    assert available == ["wikimedia"]
