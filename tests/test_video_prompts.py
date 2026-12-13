"""Prompts de vídeo para o Flow (custo zero) — roteirista, plano e export.

- O roteirista devolve ``video_prompt_en`` por cena + ``character_reference``
  no nível do roteiro; o schema e o plano carregam os dois.
- O plano automático deriva um prompt padrão quando o roteirista não devolve.
- A exportação para o Flow prefixa a referência do personagem uma só vez.
"""
import json
from pathlib import Path

from viralpanel.broll.planner import (
    build_scene_plan,
    plan_scenes_from_voice,
    retime_llm_scenes,
)
from viralpanel.scripting.flow_prompts import (
    build_flow_prompts,
    compose_video_prompt,
    render_flow_prompts_text,
)
from viralpanel.scripting.gemini import GeneratedScriptSchema, SceneDraft
from viralpanel.scripting.zunto import _map_to_generated, load_default_zunto_profile

REPO_ROOT = Path(__file__).resolve().parents[1]
CHARACTER = "Young Brazilian man, early 20s, curly dark hair, filming himself selfie-style"
VIDEO_PROMPT = (
    f"{CHARACTER} in a kitchen, orange tabby cat ignoring a chocolate cake "
    "on the table, handheld phone camera, natural light, vertical 9:16, "
    "no on-screen text"
)


def _word_timestamps(n_words: int, total: float):
    step = total / n_words
    return [
        {
            "word": f"palavra{i + 1}",
            "start": round(i * step, 3),
            "end": round((i + 1) * step, 3),
        }
        for i in range(n_words)
    ]


def _zunto_data():
    return {
        "topic": "O primeiro vídeo do YouTube",
        "hook": "Você sabia que o primeiro vídeo do YouTube tem só 19 segundos?",
        "facts": [
            {
                "n": 1,
                "text": "O primeiro vídeo do YouTube tem 19 segundos.",
                "scene": "elefantes no zoológico",
                "source": "História documentada",
            }
        ],
        "loop_line": "E o vídeo original continua lá como uma peça de museu.",
        "audience_question": "Qual foi o primeiro vídeo que você viu no YouTube?",
        "full_narration": (
            "Você sabia que o primeiro vídeo do YouTube tem só 19 segundos? "
            "Ele foi postado em 23 de abril de 2005 por Jawed Karim. "
            "Qual foi o primeiro vídeo que você viu no YouTube?"
        ),
        "character_reference": CHARACTER,
        "scenes": [
            {
                "narration": "Você sabia que o primeiro vídeo do YouTube tem só 19 segundos?",
                "visual_query_en": "elephants zoo",
                "visual_prompt": "Elephants at the zoo",
                "video_prompt_en": VIDEO_PROMPT,
                "kind": "gancho",
                "movement": "slow_zoom_in",
            },
            {
                "narration": "Ele foi postado em 23 de abril de 2005 por Jawed Karim.",
                "visual_query_en": "vintage computer",
                "visual_prompt": "Old computer from 2005",
                "video_prompt_en": f"{CHARACTER} holding an old 2005 video camera, handheld phone camera, vertical 9:16, no on-screen text",
                "kind": "fato",
                "movement": "slow_pan_right",
            },
            {
                "narration": "Qual foi o primeiro vídeo que você viu no YouTube?",
                "visual_query_en": "elephants zoo",
                "visual_prompt": "Elephants again",
                "video_prompt_en": VIDEO_PROMPT,
                "kind": "fechamento",
                "movement": "slow_zoom_out",
            },
        ],
        "metadata": {
            "tiktok": {"caption": "zoo", "hashtags": ["#zoo"]},
            "youtube": {"title": "Primeiro vídeo do YouTube", "description": "d", "hashtags": ["#shorts"]},
            "instagram": {"caption": "zoo", "hashtags": ["#zoo"]},
        },
    }


def test_prompt_exige_video_prompt_en_e_character_reference():
    text = (REPO_ROOT / "src" / "viralpanel" / "prompts" / "zunto_scriptwriter.md").read_text(encoding="utf-8")
    assert "video_prompt_en" in text
    assert "character_reference" in text
    assert "UGC" in text
    assert "9:16" in text
    assert "no on-screen text" in text


def test_scene_draft_aceita_video_prompt_en_e_mantem_compatibilidade():
    with_prompt = SceneDraft.model_validate(
        {
            "narration": "trecho",
            "visual_query_en": "elephants zoo",
            "visual_prompt": "Elephants",
            "video_prompt_en": VIDEO_PROMPT,
            "kind": "gancho",
        }
    )
    assert with_prompt.video_prompt_en == VIDEO_PROMPT
    # Roteiro antigo (sem o campo) continua válido: o plano deriva padrão.
    legacy = SceneDraft.model_validate(
        {
            "narration": "trecho",
            "visual_query_en": "elephants zoo",
            "visual_prompt": "Elephants",
            "kind": "gancho",
        }
    )
    assert legacy.video_prompt_en == ""


def test_map_to_generated_carrega_character_reference_e_video_prompts():
    profile = load_default_zunto_profile()
    data = profile.parse_script(json.dumps(_zunto_data()))
    generated = _map_to_generated(profile, data)
    assert isinstance(generated, GeneratedScriptSchema)
    assert generated.character_reference == CHARACTER
    assert len(generated.scenes) == 3
    assert generated.scenes[0].video_prompt_en == VIDEO_PROMPT
    assert generated.scenes[1].video_prompt_en.startswith(CHARACTER)


def test_planner_carrega_video_prompt_en_do_llm_e_divide_cena_longa():
    words = _word_timestamps(60, 30.0)
    text = " ".join(f"palavra{i + 1}" for i in range(60)) + "."
    llm_scenes = [
        {
            "narration": " ".join(f"palavra{i + 1}" for i in range(60)) + ".",
            "visual_query_en": "elephants zoo",
            "visual_prompt": "Elephants",
            "video_prompt_en": VIDEO_PROMPT,
            "kind": "gancho",
        }
    ]
    plan = retime_llm_scenes(llm_scenes, words, 30.0, text)
    # Cena longa do LLM é dividida em sub-cenas; todas herdam o prompt.
    assert len(plan.scenes) > 1
    assert all(s.video_prompt_en == VIDEO_PROMPT for s in plan.scenes)
    assert all(s.duration <= 4.0 for s in plan.scenes)


def test_plano_automatico_deriva_prompt_padrao_nao_vazio():
    words = _word_timestamps(100, 40.0)
    text = " ".join(f"palavra{i + 1}" for i in range(100)) + "."
    plan = plan_scenes_from_voice(text, words, 40.0)
    for scene in plan.scenes:
        assert scene.video_prompt_en, f"cena {scene.index} sem video_prompt_en"
        assert "9:16" in scene.video_prompt_en
        assert "no on-screen text" in scene.video_prompt_en


def test_build_scene_plan_prefere_plano_llm_com_video_prompt():
    words = _word_timestamps(30, 15.0)
    text = " ".join(f"palavra{i + 1}" for i in range(30)) + "."
    llm_scenes = [
        {
            "narration": text,
            "visual_query_en": "elephants zoo",
            "visual_prompt": "Elephants",
            "video_prompt_en": VIDEO_PROMPT,
            "kind": "gancho",
        }
    ]
    plan = build_scene_plan(text, words, 15.0, llm_scenes=llm_scenes)
    assert plan.scenes[0].video_prompt_en == VIDEO_PROMPT


def test_compose_prefixa_referencia_uma_vez_somente():
    # Sem referência no prompt: prefixa.
    composed = compose_video_prompt("Elephants walking, vertical 9:16", CHARACTER, "elephants zoo")
    assert composed.startswith(CHARACTER)
    assert composed.count(CHARACTER) == 1
    # Já com a referência: não duplica.
    composed = compose_video_prompt(VIDEO_PROMPT, CHARACTER, "elephants zoo")
    assert composed == VIDEO_PROMPT
    assert composed.count(CHARACTER) == 1
    # Sem prompt e sem referência: deriva padrão, nunca vazio.
    composed = compose_video_prompt("", None, "elephants zoo")
    assert "elephants zoo" in composed
    assert "9:16" in composed


def test_build_flow_prompts_um_por_cena_com_narracao_e_kind():
    profile = load_default_zunto_profile()
    data = profile.parse_script(json.dumps(_zunto_data()))
    generated = _map_to_generated(profile, data)
    prompts = build_flow_prompts(generated.scenes, generated.character_reference)
    assert len(prompts) == 3
    assert [p["scene_index"] for p in prompts] == [0, 1, 2]
    assert prompts[0]["kind"] == "gancho"
    assert prompts[-1]["kind"] == "fechamento"
    assert all(p["video_prompt"].startswith(CHARACTER) for p in prompts)
    assert prompts[0]["narration"].startswith("Você sabia que")
    text = render_flow_prompts_text(prompts, generated.character_reference)
    assert CHARACTER in text
    assert "Cena 1 [gancho]" in text
    assert "Prompt Flow:" in text
