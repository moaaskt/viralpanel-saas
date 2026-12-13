"""Roteirista do canal Zunto para o ViralPanel (Fase 1 do perfil Zunto).

Usa o prompt e a validação do :class:`ChannelProfile` (``config/channels/zunto.yaml``
+ ``src/viralpanel/prompts/zunto_scriptwriter.md``) sobre os provedores existentes
(Gemini 3.5 Flash / Flash Lite / Groq Llama), com a mesma cadeia de fallback do
:class:`FallbackScriptWriter`. O JSON do perfil é validado por
``ChannelProfile.parse_script`` e mapeado para :class:`GeneratedScriptSchema`,
que é o que o resto do pipeline (Studio, Telegram, Publisher) já consome.
"""
from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable
from pathlib import Path

from viralpanel.config import get_settings
from viralpanel.media.transcriber import TranscriptionResult
from viralpanel.profiles.zunto_profile import ChannelProfile, ScriptValidationError
from viralpanel.scripting.flow_prompts import (
    extract_embedded_reference,
    fix_english_articles,
    strip_leading_reference,
)
from viralpanel.scripting.gemini import (
    FallbackScriptWriter,
    FactualClaim,
    GeneratedScriptSchema,
    GeminiScriptWriter,
    GroqScriptWriter,
    SceneDraft,
    ScriptWriter,
)

logger = logging.getLogger(__name__)

# Schema de resposta do Gemini para o JSON do perfil Zunto.
ZUNTO_RESPONSE_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "topic": {"type": "STRING"},
        "hook": {"type": "STRING"},
        "promise": {"type": "STRING"},
        "facts": {
            "type": "ARRAY",
            "minItems": 1,
            "maxItems": 1,
            "items": {
                "type": "OBJECT",
                "properties": {
                    "n": {"type": "NUMBER"},
                    "text": {"type": "STRING"},
                    "scene": {"type": "STRING"},
                    "source": {"type": "STRING"},
                },
                "required": ["n", "text", "source"],
            },
        },
        "loop_line": {"type": "STRING"},
        "audience_question": {"type": "STRING"},
        "full_narration": {"type": "STRING"},
        "character_reference": {"type": "STRING"},
        # V2 — plano de cenas: um item por trecho da narração (gancho, fato,
        # fechamento). Os tempos são calculados depois, com a voz real; aqui
        # o roteirista só descreve o que mostrar em cada cena.
        "scenes": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "narration": {"type": "STRING"},
                    "visual_query_en": {"type": "STRING"},
                    "visual_prompt": {"type": "STRING"},
                    "video_prompt_en": {"type": "STRING"},
                    "kind": {"type": "STRING"},
                    "movement": {"type": "STRING"},
                },
                "required": ["narration", "visual_query_en", "visual_prompt", "kind"],
            },
        },
        "metadata": {
            "type": "OBJECT",
            "properties": {
                "tiktok": {
                    "type": "OBJECT",
                    "properties": {
                        "caption": {"type": "STRING"},
                        "hashtags": {"type": "ARRAY", "items": {"type": "STRING"}},
                    },
                    "required": ["caption"],
                },
                "youtube": {
                    "type": "OBJECT",
                    "properties": {
                        "title": {"type": "STRING"},
                        "description": {"type": "STRING"},
                        "hashtags": {"type": "ARRAY", "items": {"type": "STRING"}},
                    },
                    "required": ["title"],
                },
                "instagram": {
                    "type": "OBJECT",
                    "properties": {
                        "caption": {"type": "STRING"},
                        "hashtags": {"type": "ARRAY", "items": {"type": "STRING"}},
                        "stories": {"type": "ARRAY", "items": {"type": "STRING"}},
                    },
                    "required": ["caption"],
                },
            },
            "required": ["tiktok", "youtube", "instagram"],
        },
    },
    "required": ["topic", "hook", "facts", "loop_line", "audience_question", "full_narration", "scenes", "metadata"],
}


def load_default_zunto_profile() -> ChannelProfile:
    """Carrega o perfil Zunto dos caminhos padrão do repo."""
    repo_root = Path(__file__).resolve().parents[3]
    cfg_path = repo_root / "config" / "channels" / "zunto.yaml"
    prompt_path = repo_root / "src" / "viralpanel" / "prompts" / "zunto_scriptwriter.md"
    if not cfg_path.exists() or not prompt_path.exists():
        raise FileNotFoundError(
            f"Perfil Zunto não encontrado: {cfg_path} / {prompt_path}"
        )
    return ChannelProfile.load(cfg_path, prompt_path)


def load_niche_profile(niche_id: str) -> ChannelProfile:
    """Carrega o perfil de canal de um nicho do SaaS (só tema, tom e cor mudam)."""
    from viralpanel.niches import get_niche

    return ChannelProfile.from_niche(get_niche(niche_id))


def _strip_affixes(
    narration: str, hook: str, loop_line: str, audience_question: str | None = None
) -> str:
    """Remove o gancho do início e a frase de loop + pergunta do fim da narração corrida.

    A narração completa (``full_narration``) já contém gancho, loop e pergunta;
    sem o corte, o ``full_text`` do ``GeneratedScriptSchema`` repetiria os três.
    A pergunta é a última frase falada, então é removida do fim antes do loop.
    """
    text = narration.strip()
    if hook and text.startswith(hook.strip()):
        text = text[len(hook.strip()):].strip(" \n-–—")
    if audience_question and text.endswith(audience_question.strip()):
        text = text[: -len(audience_question.strip())].strip(" \n-–—")
    if loop_line and text.endswith(loop_line.strip()):
        text = text[: -len(loop_line.strip())].strip(" \n-–—")
    return text


def _map_to_generated(
    profile: ChannelProfile,
    data: dict,
    verification: dict[str, dict] | None = None,
) -> GeneratedScriptSchema:
    """Mapeia o JSON validado do perfil para o schema que o pipeline consome.

    ``verification`` (quando presente) traz o resultado da checagem de cada fato
    (``FactVerifier``): fato confirmado vira ``verification_status="verified"``;
    sem verificação ou com veredicto incerto, ``"unverified"``.
    """
    hook = data["hook"]
    loop_line = data["loop_line"]
    narration = data["full_narration"]
    body = _strip_affixes(narration, hook, loop_line, data.get("audience_question"))
    if len(body) < 20:  # o modelo não seguiu o formato; usa os fatos como corpo
        body = "\n\n".join(f["text"] for f in data["facts"])

    min_s, max_s = profile.cfg["studio"]["target_duration_s"]
    words = len(narration.split())
    estimated = max(min_s, min(max_s, words / 2.5))
    estimated = max(10.0, min(75.0, estimated))

    claims = []
    verification_summary = []
    for f in data["facts"]:
        result = (verification or {}).get(f["text"], {})
        verdict = result.get("verdict", "uncertain")
        status = "verified" if verdict == "confirmed" else "unverified"
        # Fonte do verificador só vale quando o fato foi confirmado; caso
        # contrário, mantém a fonte citada pelo roteirista.
        source_ref = (
            result.get("source") or f.get("source")
            if verdict == "confirmed"
            else f.get("source")
        )
        claims.append(
            FactualClaim(
                claim=f["text"],
                source_reference=source_ref,
                verification_status=status,
            )
        )
        if verification is not None:
            verification_summary.append(
                {
                    "claim": f["text"],
                    "verdict": verdict,
                    "source": source_ref,
                    "notes": result.get("notes", ""),
                }
            )
    profile_data = (
        {**data, "fact_verification": verification_summary}
        if verification is not None
        else data
    )

    # V2 — plano de cenas do roteirista (rascunho, sem tempos; a temporização
    # usa os word timestamps reais da voz, em broll.planner).
    scene_drafts = []
    for raw_scene in data.get("scenes") or []:
        try:
            scene_drafts.append(SceneDraft.model_validate(raw_scene))
        except Exception as exc:  # cena malformada não derruba o roteiro
            logger.warning("Cena descartada do plano (inválida): %s (%s)", raw_scene, exc)

    character_reference = fix_english_articles(
        (data.get("character_reference") or "").strip()
    ) or None
    if character_reference is None and scene_drafts:
        # O LLM às vezes não devolve character_reference no nível do
        # roteiro e embute a descrição no início de cada video_prompt_en
        # (prévia "Me at the zoo", 13/12/2026). Recupera a referência do
        # prefixo comum e tira de cada prompt — ela vai separada.
        extracted = extract_embedded_reference(
            [s.video_prompt_en for s in scene_drafts]
        )
        if extracted:
            character_reference = fix_english_articles(extracted)
            for draft in scene_drafts:
                draft.video_prompt_en = strip_leading_reference(
                    draft.video_prompt_en, character_reference
                )
    elif character_reference is not None:
        # Referência veio separada mas o LLM também a repetiu no início
        # dos prompts: tira de lá, o prompt fica só com a cena.
        for draft in scene_drafts:
            draft.video_prompt_en = strip_leading_reference(
                draft.video_prompt_en, character_reference
            )

    return GeneratedScriptSchema(
        theme=data["topic"],
        hook=hook,
        body=body,
        closing_thought=loop_line,
        cta=data.get("audience_question"),
        estimated_duration_seconds=estimated,
        factual_claims=claims,
        character_reference=character_reference,
        scenes=scene_drafts,
        profile_data=profile_data,
    )


# Regra Zunto (2026-12-11): conferir o fato em fonte confiável ANTES de gerar.
VERIFICATION_PROMPT_TEMPLATE = """\
Você é um verificador de fatos cético. Avalie a afirmação abaixo usando seu
conhecimento de fontes confiáveis (NASA, universidades, periódicos científicos,
enciclopédias, órgãos oficiais). Responda SOMENTE com JSON válido, sem markdown:
{{"verdict": "confirmed" | "uncertain" | "false", "source": "<fonte confiável que confirma a afirmação, ou a fonte citada se ela for confiável>", "notes": "<justificativa curta em pt-BR>"}}

Afirmação: {claim}
Fonte citada pelo roteirista: {source}
"""


class FactVerifier:
    """Verifica cada fato do roteiro ANTES da geração, via um segundo chamado ao LLM.

    Limitação honesta: é uma checagem cruzada por LLM usando os provedores já
    existentes (Gemini/Groq), NÃO uma consulta independente à fonte citada —
    o pipeline não tem API de busca. A exigência de fonte confiável nomeada +
    a validação do perfil é a outra metade da regra 5.
    """

    def __init__(self, call: Callable[[str], str]):
        self._call = call

    def verify(self, claim: str, source: str | None = None) -> dict:
        """Retorna {verdict, source, notes}; falha técnica vira 'uncertain'."""
        prompt = VERIFICATION_PROMPT_TEMPLATE.format(
            claim=claim, source=source or "(não informada)"
        )
        try:
            raw = self._call(prompt)
        except Exception as e:
            logger.warning("Verificação do fato falhou tecnicamente (%s); tratando como incerta.", e)
            return {"verdict": "uncertain", "source": source, "notes": f"erro técnico na verificação: {e}"}
        clean = re.sub(r"```(?:json)?", "", raw).strip()
        try:
            data = json.loads(clean)
        except json.JSONDecodeError:
            logger.warning("Verificação do fato retornou JSON inválido; tratando como incerta.")
            return {"verdict": "uncertain", "source": source, "notes": "resposta de verificação inválida"}
        verdict = str(data.get("verdict", "uncertain")).strip().lower()
        if verdict not in ("confirmed", "uncertain", "false"):
            verdict = "uncertain"
        return {
            "verdict": verdict,
            "source": data.get("source") or source,
            "notes": str(data.get("notes") or ""),
        }


def _verify_facts(verifier: FactVerifier | None, data: dict) -> dict | None:
    """Verifica cada fato do roteiro; fato refutado ('false') rejeita o roteiro.

    Sem verificador (modo mock), retorna None e os fatos ficam 'unverified'.
    """
    if verifier is None:
        return None
    results: dict[str, dict] = {}
    for fact in data.get("facts", []):
        result = verifier.verify(fact["text"], fact.get("source"))
        if result["verdict"] == "false":
            raise ScriptValidationError(
                f"fato refutado na verificação: {fact['text'][:120]} "
                f"(fonte citada: {fact.get('source')})"
            )
        if result["verdict"] == "uncertain":
            logger.warning("Fato sem confirmação (unverified): %s", fact["text"][:120])
        results[fact["text"]] = result
    return results


def _topic_from_video(transcription: TranscriptionResult, fallback_context: str = "") -> str:
    """Assunto do roteiro: vem do vídeo garimpado, nunca da rotação de temas.

    Decisão do Moacir (11/12/2026): o roteiro é criado em cima do vídeo viral
    (título/descrição/tags + transcrição), qualquer assunto. A rotação de temas
    do perfil (ChannelProfile.pick_topic) não é mais usada pelo roteirista —
    ela gerava roteiro sobre um tema fixo do dia (ex.: cérebro) em cima de um
    vídeo de outro assunto (ex.: limpeza de ponte de vidro).
    """
    context = (fallback_context or "").strip()
    if context:
        return context
    text = (transcription.text or "").strip()
    if text:
        return text[:200]
    return "o assunto do vídeo (ver transcrição abaixo)"


class ZuntoGeminiScriptWriter(GeminiScriptWriter):
    """Gemini com o prompt e o schema JSON do perfil Zunto."""

    def __init__(
        self,
        profile: ChannelProfile | None = None,
        api_key: str | None = None,
        model: str | None = None,
        timeout: int = 45,
        max_retries: int = 3,
    ):
        super().__init__(api_key=api_key, model=model, timeout=timeout, max_retries=max_retries)
        self.profile = profile or load_default_zunto_profile()
        self.response_schema = ZUNTO_RESPONSE_SCHEMA
        self.verifier: FactVerifier | None = None

    def build_prompt(
        self, transcription: TranscriptionResult, fallback_context: str = ""
    ) -> str:
        transcript_text = transcription.to_timestamped_text().strip()
        if not transcript_text:
            transcript_text = "(Áudio sem fala identificada ou apenas trilha sonora de fundo)"
        if fallback_context:
            transcript_text = (
                f"Contexto do vídeo (título/descrição original):\n{fallback_context}\n\n"
                f"Transcrição de referência:\n{transcript_text}"
            )
        # O assunto vem do vídeo garimpado (título/descrição + transcrição) — ver _topic_from_video.
        topic = _topic_from_video(transcription, fallback_context)
        return self.profile.build_prompt(transcript_text, topic, [])

    def generate(
        self,
        transcription: TranscriptionResult,
        fallback_context: str = "",
    ) -> GeneratedScriptSchema:
        prompt = self.build_prompt(transcription, fallback_context=fallback_context)
        raw_json = self._call(prompt)
        data = self.profile.parse_script(raw_json)
        verification = _verify_facts(self.verifier, data)
        return _map_to_generated(self.profile, data, verification)


class ZuntoGroqScriptWriter(GroqScriptWriter):
    """Groq com o prompt do perfil Zunto (fallback independente do Gemini)."""

    def __init__(
        self,
        profile: ChannelProfile | None = None,
        api_key: str | None = None,
        model: str | None = None,
        timeout: int = 45,
        max_retries: int = 3,
    ):
        super().__init__(api_key=api_key, model=model, timeout=timeout, max_retries=max_retries)
        self.profile = profile or load_default_zunto_profile()
        self.verifier: FactVerifier | None = None

    def build_system_message(self) -> str:
        return (
            "Você é o roteirista do canal Zunto! Responda SOMENTE com JSON válido, "
            "sem markdown, seguindo exatamente o formato pedido no prompt do usuário."
        )

    def build_user_prompt(
        self, transcription: TranscriptionResult, fallback_context: str = ""
    ) -> str:
        transcript_text = transcription.to_timestamped_text().strip()
        if not transcript_text:
            transcript_text = "(Áudio sem fala identificada ou apenas trilha sonora de fundo)"
        if fallback_context:
            transcript_text = (
                f"Contexto do vídeo (título/descrição original):\n{fallback_context}\n\n"
                f"Transcrição de referência:\n{transcript_text}"
            )
        topic = _topic_from_video(transcription, fallback_context)
        return self.profile.build_prompt(transcript_text, topic, [])

    def generate(
        self,
        transcription: TranscriptionResult,
        fallback_context: str = "",
    ) -> GeneratedScriptSchema:
        prompt = self.build_user_prompt(transcription, fallback_context=fallback_context)
        raw_json = self._call(prompt)
        data = self.profile.parse_script(raw_json)
        verification = _verify_facts(self.verifier, data)
        return _map_to_generated(self.profile, data, verification)


def create_zunto_script_writer(
    profile: ChannelProfile | None = None, niche: str | None = None
) -> ScriptWriter:
    """Cadeia de fallback com o perfil Zunto (Gemini -> Gemini Lite -> Groq).

    Com ``niche`` (id de um nicho do SaaS), o perfil usado é o do nicho:
    só tema, tom da voz e cor da legenda mudam em relação ao Zunto.
    """
    settings = get_settings()
    if profile is None and niche is not None:
        profile = load_niche_profile(niche)
    profile = profile or load_default_zunto_profile()
    writers: list[ScriptWriter] = []

    if settings.gemini_api_key:
        try:
            writers.append(
                ZuntoGeminiScriptWriter(profile=profile, model=settings.gemini_model)
            )
        except Exception as e:
            logger.warning("Não foi possível inicializar Zunto Gemini Primário: %s", e)

    if settings.gemini_api_key and settings.gemini_fallback_model:
        try:
            writers.append(
                ZuntoGeminiScriptWriter(
                    profile=profile, model=settings.gemini_fallback_model
                )
            )
        except Exception as e:
            logger.warning("Não foi possível inicializar Zunto Gemini Fallback: %s", e)

    if settings.groq_api_key:
        try:
            writers.append(
                ZuntoGroqScriptWriter(profile=profile, model=settings.groq_model)
            )
        except Exception as e:
            logger.warning("Não foi possível inicializar Zunto Groq Fallback: %s", e)

    if not writers:
        if not settings.pipeline_mock_mode:
            raise RuntimeError(
                "Nenhum provedor de IA real configurado (GEMINI_API_KEY/GROQ_API_KEY ausentes) "
                "e PIPELINE_MOCK_MODE=false. Configure as chaves de API necessárias no .env "
                "ou ative explicitamente PIPELINE_MOCK_MODE=true para testes simulados."
            )
        return FallbackScriptWriter()

    # Regra 5: verificação cruzada — roteiros do Gemini são verificados pelo Groq
    # e vice-versa; com um único provedor, o segundo chamado usa o mesmo modelo.
    gemini_writers = [w for w in writers if isinstance(w, ZuntoGeminiScriptWriter)]
    groq_writers = [w for w in writers if isinstance(w, ZuntoGroqScriptWriter)]
    for w in gemini_writers:
        verifier_call = groq_writers[0]._call if groq_writers else w._call
        w.verifier = FactVerifier(verifier_call)
    for w in groq_writers:
        verifier_call = gemini_writers[0]._call if gemini_writers else w._call
        w.verifier = FactVerifier(verifier_call)

    return FallbackScriptWriter(writers=writers)
