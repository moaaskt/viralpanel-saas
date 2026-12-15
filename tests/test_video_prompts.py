"""Prompts de vídeo para o Flow (custo zero) — roteirista, plano e export.

- O roteirista devolve ``video_prompt_en`` por cena (só a cena, sem a
  referência) + ``character_reference`` no nível do roteiro; o schema e o
  plano carregam os dois.
- A exportação para o Flow NUNCA embute a referência no prompt: ela vai
  separada (campo ``character_reference``), para colar no Flow como
  segunda peça. Se o roteirista a repetiu no início do prompt, a
  exportação tira de lá; se ele não a devolveu separada, ela é recuperada
  do prefixo comum dos prompts.
- O corretor de artigo ("A energetic" -> "An energetic") atua na
  validação do schema e na exportação.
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
    extract_embedded_reference,
    fix_english_articles,
    render_flow_prompts_text,
    strip_leading_reference,
)
from viralpanel.scripting.gemini import GeneratedScriptSchema, SceneDraft
from viralpanel.scripting.zunto import _map_to_generated, load_default_zunto_profile

REPO_ROOT = Path(__file__).resolve().parents[1]
CHARACTER = "Young Brazilian man, early 20s, curly dark hair, filming himself selfie-style"
VIDEO_PROMPT = (
    "Orange tabby cat ignoring a chocolate cake "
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
                "video_prompt_en": "Holding an old 2005 video camera, handheld phone camera, vertical 9:16, no on-screen text",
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
    # A referência vai separada: o prompt NÃO a repete (defeito 13/12/2026).
    assert "não a repita" in text.lower()
    assert "não comece com a `character_reference`" in text.lower()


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
    # Artigo errado no prompt do LLM é corrigido na validação.
    fixed = SceneDraft.model_validate(
        {
            "narration": "trecho",
            "visual_query_en": "mascot",
            "visual_prompt": "Mascot",
            "video_prompt_en": "A energetic mascot looking shocked, vertical 9:16",
            "kind": "gancho",
        }
    )
    assert fixed.video_prompt_en.startswith("An energetic mascot")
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
    # O prompt da cena NÃO carrega a referência (ela vai separada).
    assert all(CHARACTER not in s.video_prompt_en for s in generated.scenes)


def test_map_to_generated_corrige_artigo_da_referencia():
    profile = load_default_zunto_profile()
    data = _zunto_data()
    # O defeito da prévia "Me at the zoo" (13/12/2026): "A energetic...".
    data["character_reference"] = (
        "A energetic young male mascot with headphones and black ZUNTO hoodie"
    )
    generated = _map_to_generated(profile, profile.parse_script(json.dumps(data)))
    assert generated.character_reference.startswith("An energetic young male mascot")


def test_map_to_generated_recupera_referencia_embutida_nos_prompts():
    profile = load_default_zunto_profile()
    data = _zunto_data()
    # O LLM não devolveu character_reference no nível do roteiro, mas
    # repetiu a descrição no início de cada video_prompt_en (prévia 3718).
    data.pop("character_reference")
    embedded = (
        "A energetic young male mascot with headphones and black ZUNTO hoodie "
        "holding a phone selfie-style, "
    )
    for scene in data["scenes"]:
        scene["video_prompt_en"] = embedded + scene["video_prompt_en"]
    generated = _map_to_generated(profile, profile.parse_script(json.dumps(data)))
    assert generated.character_reference == (
        "An energetic young male mascot with headphones and black ZUNTO hoodie "
        "holding a phone selfie-style"
    )
    assert all(
        "mascot" not in s.video_prompt_en for s in generated.scenes
    )
    assert generated.scenes[0].video_prompt_en == VIDEO_PROMPT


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


def test_fix_english_articles_corrige_a_antes_de_vogal():
    # O defeito da prévia "Me at the zoo" (13/12/2026).
    assert fix_english_articles("A energetic young male mascot") == (
        "An energetic young male mascot"
    )
    assert fix_english_articles("A old camera in a kitchen") == (
        "An old camera in a kitchen"
    )
    # O inverso também corrige ("an" antes de consoante).
    assert fix_english_articles("an cat and an user") == "a cat and a user"
    # Casos de som x letra.
    assert fix_english_articles("a hour later") == "an hour later"
    assert fix_english_articles("a unique video") == "a unique video"
    assert fix_english_articles("a one-eyed cat") == "a one-eyed cat"
    # Já certo, não muda; maiúscula preservada.
    assert fix_english_articles("An energetic mascot") == "An energetic mascot"
    assert fix_english_articles("A Energetic mascot") == "An Energetic mascot"
    assert fix_english_articles("a young man") == "a young man"
    # Sem artigo + palavra, nada muda.
    assert fix_english_articles("no article here") == "no article here"


def test_extract_embedded_reference_recupera_prefixo_comum():
    prompts = [
        "A energetic young male mascot with headphones, looking shocked at his phone",
        "A energetic young male mascot with headphones, pointing at a vintage camera",
        "A energetic young male mascot with headphones, walking near zoo greenery",
    ]
    assert extract_embedded_reference(prompts) == (
        "A energetic young male mascot with headphones"
    )
    # Sem prefixo comum de 4+ palavras terminando em vírgula/ponto: None.
    assert extract_embedded_reference(["Elephants walking", "Cats sleeping"]) is None
    # Prefixo comum sem limite de oração é só o padrão do prompt automático.
    assert extract_embedded_reference([
        "UGC selfie-style vertical video of elephants zoo",
        "UGC selfie-style vertical video of vintage computer",
    ]) is None
    # Uma cena só não permite inferir referência.
    assert extract_embedded_reference(["A energetic mascot, smiling"]) is None


def test_compose_nao_embute_referencia_e_corrige_artigo():
    # A referência NÃO vai dentro do prompt — vai separada.
    composed = compose_video_prompt("Elephants walking, vertical 9:16", CHARACTER, "elephants zoo")
    assert CHARACTER not in composed
    assert composed == "Elephants walking, vertical 9:16"
    # Artigo errado no prompt é corrigido na exportação.
    composed = compose_video_prompt(
        "A energetic mascot looking shocked, vertical 9:16", None, "mascot"
    )
    assert composed.startswith("An energetic mascot")
    # Roteirista que repetiu a referência no início: tira de lá.
    composed = compose_video_prompt(f"{CHARACTER}, " + VIDEO_PROMPT, CHARACTER, "cat")
    assert composed == VIDEO_PROMPT
    assert CHARACTER not in composed
    # Sem prompt e sem referência: deriva padrão, nunca vazio.
    composed = compose_video_prompt("", None, "elephants zoo")
    assert "elephants zoo" in composed
    assert "9:16" in composed


def test_strip_leading_reference_so_tira_do_inicio():
    assert strip_leading_reference(f"{CHARACTER}, smiling", CHARACTER) == "smiling"
    assert strip_leading_reference("Smiling " + CHARACTER, CHARACTER) == "Smiling " + CHARACTER
    assert strip_leading_reference("", CHARACTER) == ""


def test_build_flow_prompts_um_por_cena_com_narracao_e_kind():
    profile = load_default_zunto_profile()
    data = profile.parse_script(json.dumps(_zunto_data()))
    generated = _map_to_generated(profile, data)
    prompts = build_flow_prompts(generated.scenes, generated.character_reference)
    assert len(prompts) == 3
    assert [p["scene_index"] for p in prompts] == [0, 1, 2]
    assert prompts[0]["kind"] == "gancho"
    assert prompts[-1]["kind"] == "fechamento"
    # A referência vai separada (campo próprio), nunca dentro do prompt.
    assert all(p["character_reference"] == CHARACTER for p in prompts)
    assert all(CHARACTER not in p["video_prompt"] for p in prompts)
    assert prompts[0]["video_prompt"] == VIDEO_PROMPT
    assert prompts[0]["narration"].startswith("Você sabia que")
    text = render_flow_prompts_text(prompts, generated.character_reference)
    # No texto, a referência aparece UMA vez (cabeçalho), não por cena.
    assert text.count(CHARACTER) == 1
    assert "Cena 1 [gancho]" in text
    assert "Prompt Flow:" in text
    assert "peça separada" in text


def test_build_flow_prompts_recupera_referencia_quando_falta():
    # Sem referência no nível do roteiro, mas embutida nos prompts.
    scenes = [
        {
            "narration": "trecho um",
            "visual_query_en": "elephants zoo",
            "video_prompt_en": (
                "A energetic young male mascot with headphones, looking shocked"
            ),
            "kind": "gancho",
        },
        {
            "narration": "trecho dois",
            "visual_query_en": "vintage computer",
            "video_prompt_en": (
                "A energetic young male mascot with headphones, pointing at a camera"
            ),
            "kind": "fato",
        },
    ]
    prompts = build_flow_prompts(scenes, None)
    assert prompts[0]["character_reference"] == (
        "An energetic young male mascot with headphones"
    )
    assert prompts[0]["video_prompt"] == "looking shocked"
    assert prompts[1]["video_prompt"] == "pointing at a camera"
