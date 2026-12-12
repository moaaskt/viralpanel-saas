"""V4 — Geração por IA com teto de custo: aceite do plano.

- Com orçamento zero, nenhuma chamada paga acontece.
- Com orçamento positivo, o teto nunca é ultrapassado (por vídeo e por dia).
- O custo estimado de cada chamada é registrado (manifesto/run_metadata).
- Sem chave ou sem modelo, o provedor fica indisponível.
Nenhum teste toca na rede nem gasta dinheiro: o transporte é falso.
"""
import json
from pathlib import Path

import pytest

from viralpanel.broll.planner import Scene, ScenePlan
from viralpanel.broll.providers.omni import BudgetTracker, OmniProvider
from viralpanel.broll.service import BrollService
from viralpanel.storage import StorageManager


class FakeOmniTransport:
    """Simula o fluxo long-running do Gemini: start -> poll done -> download."""

    def __init__(self):
        self.post_calls: list[dict] = []
        self.get_calls: list[str] = []

    def http_post(self, url, headers, payload):
        self.post_calls.append({"url": url, "payload": payload})
        return 200, {}, json.dumps({"name": "operations/op-123"}).encode()

    def http_get(self, url, headers):
        self.get_calls.append(url)
        if "operations/op-123" in url:
            body = {
                "done": True,
                "response": {
                    "generatedVideos": [{"video": {"uri": "https://example.com/gen.mp4"}}]
                },
            }
            return 200, {}, json.dumps(body).encode()
        return 200, {}, b"FAKEAIVIDEO"


def _omni(transport, budget, **kwargs):
    return OmniProvider(
        api_key="fake-omni-key",
        model="gemini-omni-flash-test",
        budget=budget,
        http_post=transport.http_post,
        http_get=transport.http_get,
        sleep=lambda s: None,
        poll_interval_seconds=0,
        **kwargs,
    )


def test_zero_budget_makes_no_paid_call(tmp_path):
    transport = FakeOmniTransport()
    provider = _omni(transport, BudgetTracker(per_video_usd=0.0, per_day_usd=0.0))
    assert provider.available is True  # chave+modelo ok, mas sem verba
    result = provider.generate("a cat close up", 4.0, tmp_path / "gen.mp4")
    assert result is None
    assert transport.post_calls == []
    assert transport.get_calls == []
    assert not (tmp_path / "gen.mp4").exists()


def test_positive_budget_generates_and_records_cost(tmp_path):
    transport = FakeOmniTransport()
    budget = BudgetTracker(per_video_usd=5.0, per_day_usd=5.0)
    provider = _omni(transport, budget)
    result = provider.generate("a cat close up", 4.0, tmp_path / "gen.mp4")
    assert result is not None
    assert result.provider == "omni"
    assert (tmp_path / "gen.mp4").read_bytes() == b"FAKEAIVIDEO"
    assert len(transport.post_calls) == 1
    # Custo estimado: 4 s x US$ 0,07/s = US$ 0,28.
    assert budget.spent_video_usd == pytest.approx(0.28)
    assert budget.spent_day_usd == pytest.approx(0.28)
    assert provider.estimate_cost(4.0) == pytest.approx(0.28)


def test_budget_cap_never_exceeded(tmp_path):
    transport = FakeOmniTransport()
    # Teto por vídeo: US$ 0,30 — cabe 1 clipe de 4 s (US$ 0,28), não 2.
    budget = BudgetTracker(per_video_usd=0.30, per_day_usd=10.0)
    provider = _omni(transport, budget)
    first = provider.generate("a cat close up", 4.0, tmp_path / "gen1.mp4")
    assert first is not None
    second = provider.generate("a dog running", 4.0, tmp_path / "gen2.mp4")
    assert second is None
    assert len(transport.post_calls) == 1, "segunda geração não pode chamar a API"
    assert budget.spent_video_usd == pytest.approx(0.28)


def test_daily_budget_persists_across_instances(tmp_path):
    state = tmp_path / "budget.json"
    budget1 = BudgetTracker(per_video_usd=10.0, per_day_usd=0.30, state_path=state)
    assert budget1.reserve(0.28) is True
    budget2 = BudgetTracker(per_video_usd=10.0, per_day_usd=0.30, state_path=state)
    assert budget2.spent_day_usd == pytest.approx(0.28)
    assert budget2.can_spend(0.28) is False
    assert budget2.reserve(0.28) is False


def test_omni_unavailable_without_key_or_model():
    assert OmniProvider(api_key=None, model="m").available is False
    assert OmniProvider(api_key="k", model=None).available is False
    assert OmniProvider(api_key="k", model="").available is False


def _ten_scene_plan():
    scenes = [
        Scene(
            index=i,
            kind="gancho" if i == 0 else ("fechamento" if i == 9 else "fato"),
            narration_text=f"trecho {i}",
            visual_query_en=f"no such query {i}",
            visual_prompt=f"Scene {i}",
            movement="slow_zoom_in",
            start=float(i * 4),
            end=float((i + 1) * 4),
        )
        for i in range(10)
    ]
    return ScenePlan(scenes=scenes, voice_duration=40.0)


def test_service_uses_omni_only_for_hook_and_key_scenes_with_cost_in_manifest(tmp_path):
    transport = FakeOmniTransport()
    budget = BudgetTracker(per_video_usd=5.0, per_day_usd=5.0)
    omni = _omni(transport, budget)
    service = BrollService(
        providers=[],  # banco vazio de propósito
        storage=StorageManager(tmp_path / "storage"),
        generative_provider=omni,
        max_generative_scenes_per_video=2,
    )
    resolved = service.resolve_plan(_ten_scene_plan(), "run-v4")
    generated = [r for r in resolved if r.source == "omni"]
    assert len(generated) == 2, "só gancho + 1 cena-chave por vídeo"
    assert len(transport.post_calls) == 2
    manifest = service.manifest(resolved)
    assert manifest["estimated_cost_usd"] == pytest.approx(2 * 0.28)
    omni_entries = [c for c in manifest["clips"] if c["provider"] == "omni"]
    assert len(omni_entries) == 2
    assert all(c["estimated_cost_usd"] == pytest.approx(0.28) for c in omni_entries)


def test_service_with_zero_budget_never_calls_omni(tmp_path):
    transport = FakeOmniTransport()
    omni = _omni(transport, BudgetTracker(per_video_usd=0.0, per_day_usd=0.0))
    service = BrollService(
        providers=[],
        storage=StorageManager(tmp_path / "storage"),
        generative_provider=omni,
    )
    resolved = service.resolve_plan(_ten_scene_plan(), "run-v4-zero")
    assert all(r.source is None for r in resolved)
    assert transport.post_calls == []
    assert service.manifest(resolved)["estimated_cost_usd"] == 0.0
