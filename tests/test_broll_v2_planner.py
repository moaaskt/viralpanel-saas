"""V2 — Planejador de cenas: aceite do plano.

- Roteiro de 40 s -> 8–14 cenas, soma das durações fecha com a voz (±0,3 s).
- Cenas de 2–4 s; primeira é gancho, última é fechamento.
- Plano do LLM é re-temporizado com os tempos reais da voz; cena longa
  do LLM é dividida.
- O roteirista Zunto devolve as cenas no JSON e o ScriptingService grava
  o rascunho em Script.metadata_json["scene_drafts"].
"""
import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from viralpanel.broll.planner import (
    build_scene_plan,
    plan_scenes_from_voice,
    retime_llm_scenes,
)
from viralpanel.database import Base
from viralpanel.media.downloader import MockMediaDownloader
from viralpanel.media.transcriber import MockTranscriber
from viralpanel.models import SourceVideo
from viralpanel.scripting.gemini import GeneratedScriptSchema, SceneDraft
from viralpanel.scripting.service import ScriptingService
from viralpanel.scripting.zunto import _map_to_generated, load_default_zunto_profile
from viralpanel.storage import StorageManager


def _word_timestamps(n_words: int, total: float, start_offset: float = 0.0):
    """Timestamps sintéticos uniformes: palavra i em [t_i, t_i+passo)."""
    step = total / n_words
    words = []
    for i in range(n_words):
        words.append(
            {
                "word": f"palavra{i + 1}",
                "start": round(start_offset + i * step, 3),
                "end": round(start_offset + (i + 1) * step, 3),
            }
        )
    return words


def _script_text(n_words: int) -> str:
    # Frases de ~10 palavras, para exercitar o corte em fronteira de frase.
    sentences = []
    for s in range(n_words // 10):
        sentences.append(" ".join(f"palavra{s * 10 + i + 1}" for i in range(10)) + ".")
    return " ".join(sentences)


def test_acceptance_40s_script_has_8_to_14_scenes_and_matches_voice():
    words = _word_timestamps(100, 40.0)
    text = _script_text(100)
    plan = plan_scenes_from_voice(text, words, 40.0)

    assert 8 <= len(plan.scenes) <= 14
    assert abs(plan.total_duration - 40.0) <= 0.3
    assert plan.scenes[0].kind == "gancho"
    assert plan.scenes[-1].kind == "fechamento"
    assert all(s.kind == "fato" for s in plan.scenes[1:-1])
    for scene in plan.scenes:
        assert 2.0 <= scene.duration <= 4.0, f"cena {scene.index} com {scene.duration}s"
        assert 2 <= len(scene.visual_query_en.split()) <= 4
    # Fronteiras contíguas, do zero ao fim da voz.
    assert plan.scenes[0].start == 0.0
    assert plan.scenes[-1].end == 40.0
    for prev, nxt in zip(plan.scenes, plan.scenes[1:]):
        assert prev.end == nxt.start


def test_acceptance_other_durations_stay_in_rhythm():
    for total in (30.0, 35.0, 45.0):
        n_words = int(total * 2.5)
        plan = plan_scenes_from_voice(_script_text(n_words), _word_timestamps(n_words, total), total)
        assert abs(plan.total_duration - total) <= 0.3
        assert all(s.duration <= 4.0 for s in plan.scenes)
        assert len(plan.scenes) >= 8


def test_planner_without_word_timestamps_estimates_from_text():
    text = _script_text(100)
    plan = plan_scenes_from_voice(text, None, 40.0)
    assert 8 <= len(plan.scenes) <= 14
    assert abs(plan.total_duration - 40.0) <= 0.3


def test_llm_plan_is_retimed_to_real_voice_times():
    words = []
    cursor = 0.0
    text_parts = []
    for chunk_words in (12, 25, 25, 25, 13):
        chunk = []
        for _ in range(chunk_words):
            w = f"palavra{len(words) + 1}"
            words.append({"word": w, "start": round(cursor, 3), "end": round(cursor + 0.4, 3)})
            chunk.append(w)
            cursor += 0.4
        text_parts.append(" ".join(chunk))
    script_text = " ".join(text_parts)
    llm_scenes = [
        {
            "narration": text_parts[0],
            "visual_query_en": "cat close up",
            "visual_prompt": "Close-up of a cat",
            "kind": "gancho",
            "movement": "slow_zoom_in",
        },
        {
            "narration": text_parts[1],
            "visual_query_en": "cat playing yarn",
            "visual_prompt": "Cat playing with yarn",
            "kind": "fato",
            "movement": "slow_pan_left",
        },
        {
            "narration": " ".join(text_parts[2:]),
            "visual_query_en": "cat sleeping sun",
            "visual_prompt": "Cat sleeping in the sun",
            "kind": "fechamento",
            "movement": "slow_zoom_out",
        },
    ]
    plan = retime_llm_scenes(llm_scenes, words, 40.0, script_text)

    assert abs(plan.total_duration - 40.0) <= 0.3
    assert plan.scenes[0].visual_query_en == "cat close up"
    assert plan.scenes[0].kind == "gancho"
    assert all(s.duration <= 4.0 for s in plan.scenes)
    # A cena longa do LLM (última, ~20 s) foi dividida em sub-cenas.
    assert len(plan.scenes) >= 5
    assert plan.scenes[-1].kind == "fechamento"


def test_build_scene_plan_prefers_llm_plan_when_present():
    words = _word_timestamps(100, 40.0)
    text = _script_text(100)
    llm_scenes = [
        {
            "narration": " ".join(f"palavra{i + 1}" for i in range(50)) + ".",
            "visual_query_en": "cat close up",
            "visual_prompt": "Close-up of a cat",
            "kind": "gancho",
            "movement": "slow_zoom_in",
        },
        {
            "narration": " ".join(f"palavra{i + 1}" for i in range(50, 100)) + ".",
            "visual_query_en": "cat sleeping sun",
            "visual_prompt": "Cat sleeping in the sun",
            "kind": "fechamento",
            "movement": "slow_zoom_out",
        },
    ]
    plan = build_scene_plan(text, words, 40.0, llm_scenes=llm_scenes)
    assert plan.scenes[0].visual_query_en == "cat close up"
    assert abs(plan.total_duration - 40.0) <= 0.3


def _zunto_data_with_scenes():
    return {
        "topic": "gatos não sentem gosto doce",
        "hook": "Você sabia que seu gato não sente gosto doce?",
        "facts": [
            {
                "n": 1,
                "text": "Gatos não têm o receptor de sabor doce.",
                "scene": "gato cheirando um bolo e ignorando",
                "source": "Li et al., PLoS Genetics 2005",
            }
        ],
        "loop_line": "É uma adaptação incrível.",
        "audience_question": "Seu gato já te surpreendeu assim?",
        "full_narration": (
            "Você sabia que seu gato não sente gosto doce? Gatos não têm o receptor "
            "de sabor doce. Seu gato já te surpreendeu assim?"
        ),
        "scenes": [
            {
                "narration": "Você sabia que seu gato não sente gosto doce?",
                "visual_query_en": "cat close up",
                "visual_prompt": "Close-up of a curious cat",
                "kind": "gancho",
                "movement": "slow_zoom_in",
            },
            {
                "narration": "Gatos não têm o receptor de sabor doce.",
                "visual_query_en": "cat eating food",
                "visual_prompt": "Cat sniffing food and ignoring cake",
                "kind": "fato",
                "movement": "slow_pan_right",
            },
            {
                "narration": "Seu gato já te surpreendeu assim?",
                "visual_query_en": "cat looking camera",
                "visual_prompt": "Cat looking at the camera",
                "kind": "fechamento",
                "movement": "slow_zoom_out",
            },
        ],
        "metadata": {
            "tiktok": {"caption": "gato", "hashtags": ["#gato"]},
            "youtube": {"title": "Gato não sente doce", "description": "d", "hashtags": ["#shorts"]},
            "instagram": {"caption": "gato", "hashtags": ["#gato"]},
        },
    }


def test_zunto_writer_maps_scenes_to_generated_schema():
    profile = load_default_zunto_profile()
    data = profile.parse_script(json.dumps(_zunto_data_with_scenes()))
    generated = _map_to_generated(profile, data)
    assert isinstance(generated, GeneratedScriptSchema)
    assert len(generated.scenes) == 3
    assert generated.scenes[0].visual_query_en == "cat close up"
    assert generated.scenes[0].kind == "gancho"
    assert generated.scenes[-1].kind == "fechamento"


def test_scripting_service_persists_scene_drafts_in_metadata(tmp_path):
    class SceneWriter:
        def generate(self, transcription, fallback_context=""):
            return GeneratedScriptSchema(
                theme="gatos",
                hook="Você sabia que seu gato não sente gosto doce?",
                body="Gatos não têm o receptor de sabor doce.",
                closing_thought="É uma adaptação incrível.",
                cta="Seu gato já te surpreendeu assim?",
                estimated_duration_seconds=30,
                scenes=[
                    SceneDraft(
                        narration="Você sabia que seu gato não sente gosto doce?",
                        visual_query_en="cat close up",
                        visual_prompt="Close-up of a curious cat",
                        kind="gancho",
                        movement="slow_zoom_in",
                    )
                ],
            )

    eng = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    factory = sessionmaker(bind=eng, expire_on_commit=False)

    # Portão visual aprovado (stub): o rapidocr real não está instalado
    # neste venv de teste; o que importa aqui é a persistência das cenas.
    from viralpanel.media.visual_gate import VisualQualityResult

    class ApprovingGate:
        def evaluate(self, video_path):
            return VisualQualityResult(
                approved=True, reason=None, checked_at="2026-12-12T00:00:00Z", metrics={}
            )

    svc = ScriptingService(
        MockMediaDownloader(storage=StorageManager(tmp_path)),
        MockTranscriber(),
        SceneWriter(),  # type: ignore[arg-type]
        visual_gate=ApprovingGate(),  # type: ignore[arg-type]
    )
    with factory() as db:
        src = SourceVideo(url="https://www.tiktok.com/@creator/video/7", author="creator", score=90.0)
        db.add(src)
        db.commit()
        script = svc.process(db=db, run_id="run-v2", source=src)
        drafts = (script.metadata_json or {}).get("scene_drafts")
        assert drafts and len(drafts) == 1
        assert drafts[0]["visual_query_en"] == "cat close up"
        assert drafts[0]["kind"] == "gancho"


def test_scene_query_with_too_many_words_is_truncated_not_rejected():
    """Fase 5: o roteirista (LLM) devolveu 6 palavras no E2E de 12/12 e o
    validador derrubou o b-roll inteiro (full_avatar). Truncar p/ 4."""
    from viralpanel.broll.planner import Scene

    scene = Scene(
        index=0,
        kind="fato",
        narration_text="O leão e o gato lado a lado.",
        visual_query_en="wild lion cat side by side",
        visual_prompt="A lion and a cat side by side.",
        start=0.0,
        end=3.0,
    )
    assert scene.visual_query_en == "wild lion cat side"
