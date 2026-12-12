"""Testes do perfil de canal Zunto (Fase 1) e do roteirista Zunto."""
import copy
import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from viralpanel.media.transcriber import TranscriptionResult, TranscriptionSegment
from viralpanel.profiles.zunto_profile import ChannelProfile, ScriptValidationError
from viralpanel.scripting.gemini import FallbackScriptWriter, GeneratedScriptSchema
from viralpanel.scripting.zunto import (
    FactVerifier,
    ZuntoGeminiScriptWriter,
    ZuntoGroqScriptWriter,
    create_zunto_script_writer,
    load_default_zunto_profile,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def sample_profile_json() -> dict:
    return {
        "topic": "animais",
        "hook": "Você sabia que uma vaca tem uma melhor amiga?",
        "facts": [
            {
                "n": 1,
                "text": "Vacas formam laços fortes e escolhem uma melhor amiga no rebanho. Separada dela, a vaca fica estressada e produz menos leite.",
                "scene": "[BALÃO: \"Cadê minha amiga?\"]",
                "source": "Universidade de Northampton",
            },
        ],
        "loop_line": "E tudo isso começa com uma vaca que só queria a melhor amiga por perto.",
        "audience_question": "E você, já viu uma vaca com melhor amiga?",
        "full_narration": (
            "Você sabia que uma vaca tem uma melhor amiga? "
            "Vacas formam laços fortes e escolhem uma melhor amiga no rebanho. "
            "Separada dela, a vaca fica estressada e produz menos leite. "
            "E tudo isso começa com uma vaca que só queria a melhor amiga por perto. "
            "E você, já viu uma vaca com melhor amiga?"
        ),
        "metadata": {
            "tiktok": {
                "caption": "Você sabia que as vacas têm melhor amiga?",
                "hashtags": ["curiosidades", "vocesabia", "fatos", "animais", "vaca", "extra"],
            },
            "youtube": {
                "title": "🐄 A vaca tem melhor amiga (e você não sabia)",
                "description": "Um fato sobre vacas.",
                "hashtags": ["#shorts", "#curiosidades"],
            },
            "instagram": {
                "caption": "Você sabia que as vacas têm melhor amiga? Qual te surpreendeu?",
                "hashtags": ["curiosidades", "vocesabia", "fatos", "animais", "vaca", "extra"],
                "stories": ["enquete: você sabia disso?", "quiz: o que acontece quando a vaca se separa da amiga?"],
            },
        },
    }


@pytest.fixture()
def profile() -> ChannelProfile:
    return load_default_zunto_profile()


@pytest.fixture()
def transcription() -> TranscriptionResult:
    return TranscriptionResult(
        text="vacas têm melhor amiga e produzem menos leite longe dela",
        language="pt",
        segments=[
            TranscriptionSegment(start=0.0, end=4.0, text="vacas têm melhor amiga"),
            TranscriptionSegment(start=4.0, end=8.0, text="e produzem menos leite longe dela"),
        ],
    )


def test_load_default_profile_has_correct_brand(profile):
    assert profile.cfg["channel_id"] == "zunto"
    assert profile.cfg["brand"]["colors"]["primary"] == "#FACC15"
    assert profile.cfg["brand"]["colors"]["secondary"] == "#0A0A0A"
    assert "facebook" not in profile.cfg["distribution"]["platforms"]
    assert profile.requires_approval is True
    # Formato decidido 2026-12-10: reaction (referência) + full_avatar só sem cenas, 30-45s
    assert profile.cfg["studio"]["layout"] == "reaction"
    assert profile.cfg["studio"]["layout_fallback"] == "full_avatar"
    assert profile.cfg["studio"]["target_duration_s"] == [30, 45]


def test_pick_topic_is_deterministic_and_avoids_recent(profile):
    day = date(2026, 12, 10)
    first = profile.pick_topic([], day=day)
    assert profile.pick_topic([], day=day) == first
    assert profile.pick_topic([first], day=day) != first
    rotation = profile.cfg["discovery"]["topic_rotation"]
    assert profile.pick_topic(rotation, day=day) in rotation


def test_build_prompt_fills_all_placeholders(profile):
    prompt = profile.build_prompt("transcrição de teste", "animais", ["oceano"])
    for placeholder in ("{promise}", "{character}", "{tone}", "{format}",
                        "{banned_openers}", "{facts_per_video}", "{max_words_per_sentence}",
                        "{min_s}", "{max_s}", "{topic}", "{recent_topics}", "{transcript}"):
        assert placeholder not in prompt
    assert "animais" in prompt
    assert "transcrição de teste" in prompt
    assert "oceano" in prompt
    assert "Exatamente 1 fato" in prompt


def _bridge_transcription() -> TranscriptionResult:
    return TranscriptionResult(
        text="uma mulher limpa uma ponte de vidro com um rodo",
        language="pt",
        segments=[
            TranscriptionSegment(start=0.0, end=4.0, text="uma mulher limpa uma ponte de vidro com um rodo"),
        ],
    )


def _no_rotation(monkeypatch, profile):
    """O roteirista não pode consultar a rotação de temas: se consultar, o teste quebra."""
    monkeypatch.setattr(
        profile, "pick_topic",
        lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("rotação de temas não deve ser usada pelo roteirista")
        ),
    )


def test_writer_prompt_uses_video_content_not_topic_rotation(profile, monkeypatch):
    """Decisão 2026-12-11 (Moacir): o roteiro é criado em cima do vídeo viral garimpado,
    qualquer assunto — nunca do tema da rotação do dia (ex.: cérebro em cima de ponte)."""
    writer = ZuntoGeminiScriptWriter(profile=profile, api_key="test-key")
    _no_rotation(monkeypatch, profile)
    prompt = writer.build_prompt(
        _bridge_transcription(),
        fallback_context="Título/Descrição: limpando a ponte de vidro | Criador: @limpezas | Tags: #ponte #vidro",
    )
    assert "limpando a ponte de vidro" in prompt
    assert "ponte de vidro" in prompt
    assert "Tema sugerido" not in prompt
    assert "SÓ como inspiração" not in prompt
    assert "DEVE ser sobre o assunto desse vídeo" in prompt
    for tema in profile.cfg["discovery"]["topic_rotation"]:
        assert f"Assunto do vídeo: {tema}" not in prompt


def test_groq_writer_prompt_uses_video_content_not_topic_rotation(profile, monkeypatch):
    """Mesma regra do teste anterior, para o roteirista Groq (fallback)."""
    writer = ZuntoGroqScriptWriter(profile=profile, api_key="test-key")
    _no_rotation(monkeypatch, profile)
    prompt = writer.build_user_prompt(
        _bridge_transcription(),
        fallback_context="Título/Descrição: limpando a ponte de vidro | Criador: @limpezas | Tags: #ponte #vidro",
    )
    assert "limpando a ponte de vidro" in prompt
    assert "Tema sugerido" not in prompt
    assert "DEVE ser sobre o assunto desse vídeo" in prompt


def test_writer_prompt_without_context_uses_transcription_as_topic(profile, monkeypatch):
    """Sem título/descrição, o assunto vem da transcrição — nunca da rotação."""
    writer = ZuntoGeminiScriptWriter(profile=profile, api_key="test-key")
    _no_rotation(monkeypatch, profile)
    prompt = writer.build_prompt(_bridge_transcription())
    assert "uma mulher limpa uma ponte de vidro" in prompt
    assert "Assunto do vídeo: uma mulher limpa uma ponte de vidro" in prompt


def test_parse_script_valid_and_caps_hashtags(profile):
    data = profile.parse_script(json.dumps(sample_profile_json()))
    assert data["topic"] == "animais"
    assert len(data["facts"]) == 1
    assert len(data["metadata"]["tiktok"]["hashtags"]) == 5
    assert len(data["metadata"]["instagram"]["hashtags"]) == 5
    assert len(data["metadata"]["youtube"]["hashtags"]) == 2


def test_parse_script_rejects_wrong_fact_count(profile):
    bad = sample_profile_json()
    bad["facts"] = []
    with pytest.raises(ScriptValidationError, match="esperava 1 fato"):
        profile.parse_script(json.dumps(bad))


def test_parse_script_rejects_two_facts(profile):
    """Decisão 2026-12-10: um fato por vídeo — 2 fatos são rejeitados."""
    bad = sample_profile_json()
    bad["facts"] = bad["facts"] + [
        {
            "n": 2,
            "text": "Uma vaca reconhece rostos e lembra quem a tratou mal por anos.",
            "scene": "[OLHOS ESBUGALHADOS]",
            "source": "Universidade de Cambridge",
        }
    ]
    with pytest.raises(ScriptValidationError, match="esperava 1 fato"):
        profile.parse_script(json.dumps(bad))


def test_parse_script_rejects_banned_opener(profile):
    bad = sample_profile_json()
    bad["hook"] = "Fala galera, hoje vou falar de vacas."
    with pytest.raises(ScriptValidationError, match="abertura proibida"):
        profile.parse_script(json.dumps(bad))


def test_parse_script_rejects_missing_source(profile):
    bad = sample_profile_json()
    bad["facts"][0]["source"] = ""
    with pytest.raises(ScriptValidationError, match="fato sem fonte"):
        profile.parse_script(json.dumps(bad))


def test_parse_script_rejects_missing_loop(profile):
    bad = sample_profile_json()
    bad["loop_line"] = ""
    with pytest.raises(ScriptValidationError, match="sem frase de loop"):
        profile.parse_script(json.dumps(bad))


def test_parse_script_rejects_missing_audience_question(profile):
    bad = sample_profile_json()
    del bad["audience_question"]
    with pytest.raises(ScriptValidationError, match="sem pergunta ao público"):
        profile.parse_script(json.dumps(bad))


def test_parse_script_rejects_audience_question_without_question_mark(profile):
    bad = sample_profile_json()
    bad["audience_question"] = "E você, já viu uma vaca com melhor amiga"
    bad["full_narration"] = bad["full_narration"].replace(
        "E você, já viu uma vaca com melhor amiga?",
        "E você, já viu uma vaca com melhor amiga",
    )
    with pytest.raises(ScriptValidationError, match="sem '\\?' no fim"):
        profile.parse_script(json.dumps(bad))


def test_parse_script_rejects_narration_not_ending_with_audience_question(profile):
    bad = sample_profile_json()
    bad["full_narration"] = bad["full_narration"].replace(
        " E você, já viu uma vaca com melhor amiga?", ""
    )
    with pytest.raises(ScriptValidationError, match="não termina com a pergunta"):
        profile.parse_script(json.dumps(bad))


def test_parse_script_rejects_missing_platform_metadata(profile):
    bad = sample_profile_json()
    del bad["metadata"]["youtube"]
    with pytest.raises(ScriptValidationError, match="metadata sem youtube"):
        profile.parse_script(json.dumps(bad))


def test_parse_script_rejects_invalid_json(profile):
    with pytest.raises(ScriptValidationError, match="JSON inválido"):
        profile.parse_script("{não é json")


def test_plan_distribution_is_sorted_and_has_no_facebook(profile):
    # Grade seg-sex (2026-12-11 é sexta): TikTok 3 + YouTube 2 + Instagram 2 = 7.
    plan = profile.plan_distribution(["v1", "v2", "v3"], day=date(2026, 12, 11))
    assert len(plan) == 7
    assert [p["time"] for p in plan] == sorted(p["time"] for p in plan)
    assert all(p["platform"] != "facebook" for p in plan)
    assert plan[0] == {"video_id": "v1", "platform": "tiktok", "time": "08:00"}


def test_slots_for_day_weekday_vs_weekend(profile):
    weekday = profile.slots_for_day(date(2026, 12, 11))  # sexta
    assert weekday == {
        "tiktok": ["08:00", "12:30", "19:30"],
        "youtube": ["12:30", "21:00"],
        "instagram": ["12:00", "20:00"],
    }
    weekend = profile.slots_for_day(date(2026, 12, 12))  # sábado
    assert weekend == {
        "tiktok": ["11:00", "15:00", "19:00"],
        "youtube": ["11:00"],  # 1 Short/dia no fim de semana
        "instagram": ["11:00", "14:00"],
    }


def test_plan_distribution_weekend_has_fewer_youtube_slots(profile):
    # Fim de semana (2026-12-12 é sábado): TikTok 3 + YouTube 1 + Instagram 2 = 6.
    plan = profile.plan_distribution(["v1", "v2", "v3"], day=date(2026, 12, 12))
    assert len(plan) == 6
    assert [p["time"] for p in plan] == sorted(p["time"] for p in plan)
    assert plan[0] == {"video_id": "v1", "platform": "tiktok", "time": "11:00"}
    assert [p for p in plan if p["platform"] == "youtube"] == [
        {"video_id": "v1", "platform": "youtube", "time": "11:00"}
    ]


def test_approval_preview_has_no_facebook(profile):
    preview = profile.approval_preview(sample_profile_json())
    assert "Facebook" not in preview
    assert "animais" in preview
    assert "GANCHO" in preview
    assert "TikTok" in preview and "YouTube" in preview and "Instagram" in preview


def test_map_to_generated_does_not_duplicate_hook_or_loop(profile):
    from viralpanel.scripting.zunto import _map_to_generated

    data = profile.parse_script(json.dumps(sample_profile_json()))
    generated = _map_to_generated(profile, data)
    assert isinstance(generated, GeneratedScriptSchema)
    assert generated.theme == "animais"
    assert generated.hook == data["hook"]
    assert generated.closing_thought == data["loop_line"]
    assert generated.cta == data["audience_question"]
    assert len(generated.factual_claims) == 1
    assert generated.factual_claims[0].source_reference == "Universidade de Northampton"
    assert 30 <= generated.estimated_duration_seconds <= 45
    assert generated.profile_data is not None
    assert generated.profile_data["metadata"]["youtube"]["title"].startswith("🐄")
    # gancho, loop e pergunta aparecem uma única vez no texto falado
    assert generated.full_text.count(generated.hook) == 1
    assert generated.full_text.count(generated.closing_thought) == 1
    assert generated.full_text.count(generated.cta) == 1
    assert generated.full_text.strip().endswith(generated.cta)


def test_zunto_gemini_writer_generate_with_mocked_call(profile, transcription, monkeypatch):
    writer = ZuntoGeminiScriptWriter(profile=profile, api_key="test-key")
    monkeypatch.setattr(writer, "_call", lambda prompt: json.dumps(sample_profile_json()))
    generated = writer.generate(transcription)
    assert generated.theme == "animais"
    assert generated.hook.startswith("Você sabia que uma vaca tem uma melhor amiga")
    assert len(generated.factual_claims) == 1


def test_zunto_groq_writer_generate_with_mocked_call(profile, transcription, monkeypatch):
    writer = ZuntoGroqScriptWriter(profile=profile, api_key="test-key")
    monkeypatch.setattr(writer, "_call", lambda prompt: json.dumps(sample_profile_json()))
    generated = writer.generate(transcription)
    assert generated.theme == "animais"
    assert generated.profile_data["topic"] == "animais"


def test_create_zunto_script_writer_builds_chain(monkeypatch):
    fake = SimpleNamespace(
        gemini_api_key="k1",
        gemini_model="gemini-3.5-flash",
        gemini_fallback_model="gemini-3.5-flash-lite",
        groq_api_key="k2",
        groq_model="llama-3.3-70b-versatile",
        pipeline_mock_mode=False,
    )
    monkeypatch.setattr("viralpanel.scripting.zunto.get_settings", lambda: fake)
    # Os construtores dos writers leem a chave em viralpanel.scripting.gemini.
    monkeypatch.setattr("viralpanel.scripting.gemini.get_settings", lambda: fake)
    writer = create_zunto_script_writer()
    assert isinstance(writer, FallbackScriptWriter)
    assert len(writer.writers) == 3


def test_create_zunto_script_writer_without_keys_raises(monkeypatch):
    fake = SimpleNamespace(
        gemini_api_key=None,
        gemini_model="gemini-3.5-flash",
        gemini_fallback_model="gemini-3.5-flash-lite",
        groq_api_key=None,
        groq_model="llama-3.3-70b-versatile",
        pipeline_mock_mode=False,
    )
    monkeypatch.setattr("viralpanel.scripting.zunto.get_settings", lambda: fake)
    with pytest.raises(RuntimeError, match="Nenhum provedor de IA real configurado"):
        create_zunto_script_writer()


# ---- Regra 5: verificação do fato antes de gerar ----

def _writer_with_fake_verifier(profile, monkeypatch, verdict, source="NASA"):
    """Roteirista Gemini com _call mockado (roteiro) + verificador fake."""
    writer = ZuntoGeminiScriptWriter(profile=profile, api_key="test-key")
    monkeypatch.setattr(writer, "_call", lambda prompt: json.dumps(sample_profile_json()))
    writer.verifier = FactVerifier(
        lambda prompt: json.dumps({"verdict": verdict, "source": source, "notes": "teste"})
    )
    return writer


def test_fact_verifier_confirmed_marks_verified(profile, transcription, monkeypatch):
    writer = _writer_with_fake_verifier(profile, monkeypatch, "confirmed")
    generated = writer.generate(transcription)
    claim = generated.factual_claims[0]
    assert claim.verification_status == "verified"
    assert claim.source_reference == "NASA"
    assert generated.profile_data["fact_verification"][0]["verdict"] == "confirmed"
    assert generated.profile_data["fact_verification"][0]["source"] == "NASA"
    preview = profile.approval_preview(generated.profile_data)
    assert "VERIFICAÇÃO" in preview
    assert "confirmed" in preview
    assert "NASA" in preview


def test_fact_verifier_uncertain_keeps_unverified(profile, transcription, monkeypatch):
    writer = _writer_with_fake_verifier(profile, monkeypatch, "uncertain")
    generated = writer.generate(transcription)
    claim = generated.factual_claims[0]
    assert claim.verification_status == "unverified"
    # sem fonte confirmada, mantém a fonte citada pelo roteirista
    assert claim.source_reference == "Universidade de Northampton"


def test_fact_verifier_false_rejects_script(profile, transcription, monkeypatch):
    writer = _writer_with_fake_verifier(profile, monkeypatch, "false")
    with pytest.raises(ScriptValidationError, match="refutado"):
        writer.generate(transcription)


def test_fact_verifier_invalid_json_treated_as_uncertain():
    verifier = FactVerifier(lambda prompt: "não é json")
    result = verifier.verify("A Lua se afasta 3,8 cm por ano.", "NASA")
    assert result["verdict"] == "uncertain"


def test_fact_verifier_technical_error_treated_as_uncertain():
    def _boom(prompt):
        raise RuntimeError("provedor fora do ar")

    verifier = FactVerifier(_boom)
    result = verifier.verify("A Lua se afasta 3,8 cm por ano.", "NASA")
    assert result["verdict"] == "uncertain"


def test_generate_without_verifier_keeps_unverified(profile, transcription, monkeypatch):
    writer = ZuntoGeminiScriptWriter(profile=profile, api_key="test-key")
    monkeypatch.setattr(writer, "_call", lambda prompt: json.dumps(sample_profile_json()))
    assert writer.verifier is None  # modo mock / sem verificador
    generated = writer.generate(transcription)
    assert generated.factual_claims[0].verification_status == "unverified"
    assert "fact_verification" not in generated.profile_data


def test_create_zunto_script_writer_wires_cross_verification(monkeypatch):
    fake = SimpleNamespace(
        gemini_api_key="fake-gemini-key",
        gemini_model="gemini-3.5-flash",
        gemini_fallback_model="gemini-3.5-flash-lite",
        groq_api_key="fake-groq-key",
        groq_model="llama-3.3-70b-versatile",
        pipeline_mock_mode=False,
    )
    monkeypatch.setattr("viralpanel.scripting.zunto.get_settings", lambda: fake)
    # Os construtores dos writers leem a chave em viralpanel.scripting.gemini.
    monkeypatch.setattr("viralpanel.scripting.gemini.get_settings", lambda: fake)
    writer = create_zunto_script_writer()
    assert isinstance(writer, FallbackScriptWriter)
    assert len(writer.writers) == 3
    gemini_writers = [w for w in writer.writers if isinstance(w, ZuntoGeminiScriptWriter)]
    groq_writers = [w for w in writer.writers if isinstance(w, ZuntoGroqScriptWriter)]
    assert len(gemini_writers) == 2 and len(groq_writers) == 1
    for w in gemini_writers:
        assert w.verifier is not None
        assert w.verifier._call == groq_writers[0]._call  # Gemini verificado pelo Groq
    assert groq_writers[0].verifier is not None
    assert groq_writers[0].verifier._call == gemini_writers[0]._call  # Groq verificado pelo Gemini
