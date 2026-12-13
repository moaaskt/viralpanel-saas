"""Prompts de vídeo para o Google Flow (custo zero, créditos do Google AI Pro).

O roteirista devolve por cena um ``video_prompt_en`` (estilo UGC 2D selfie,
vertical 9:16) e, no nível do roteiro, uma ``character_reference`` fixa.
A referência vai SEPARADA do prompt de cada cena: o usuário cola no Flow
duas peças — a referência do personagem (igual em todas as cenas, é o que
mantém o mesmo personagem) + o prompt da cena (só assunto + ação + câmera
+ cenário). A referência NUNCA é embutida dentro do ``video_prompt``.

Fluxo (ver documentacao/04-esteira.md, seção "Clipes gerados no Flow"):
roteiro -> prompts daqui -> gerar no Flow -> baixar os clipes para uma
pasta -> o pipeline monta o vídeo com eles (``viralpanel.broll.generated``).
Nada aqui toca na rede nem gera custo: só formata o que o roteirista
já devolveu.

Correção 13/12/2026 (prévia "Me at the zoo", msgs 3718–3720): o roteirista
escrevia "A energetic young male mascot..." (artigo errado) e embutia a
referência no início de cada ``video_prompt_en`` sem devolvê-la no nível
do roteiro. Por isso este módulo (a) corrige "a"/"an" no texto em inglês
(``fix_english_articles``), (b) nunca embute a referência no prompt e
(c) recupera a referência quando ela só existe embutida nos prompts
(``extract_embedded_reference``).
"""
from __future__ import annotations

import re

from viralpanel.broll.planner import Scene

#: Texto usado quando a cena não trouxe video_prompt_en (plano automático
#: antigo ou roteirista que não devolveu o campo): o planejador já deriva
#: um padrão, mas a exportação nunca devolve prompt vazio.
FALLBACK_VIDEO_PROMPT_TEMPLATE = (
    "UGC selfie-style vertical video of {query}, photorealistic, handheld "
    "phone camera, natural light, subject doing something visible, "
    "vertical 9:16, no on-screen text"
)

#: Palavras com som inicial de vogal apesar de começarem com consoante
#: (h mudo) — levam "an".
_AN_EXCEPTIONS = frozenset({"hour", "honest", "honour", "honor", "heir", "herb"})

#: Palavras com som inicial de consoante apesar de começarem com vogal:
#: "u"/"eu" com som de /ju:/ e "one"/"once" com som de /w/ — levam "a".
_A_EXCEPTIONS = frozenset({
    "user", "unique", "university", "uniform", "united", "unit", "union",
    "universal", "universe", "useful", "usual", "utility", "utopia",
    "european", "eulogy", "euphemism", "euphoria", "euro",
    "one", "once", "ouija",
})

_VOWELS = frozenset("aeiou")

_ARTICLE_RE = re.compile(r"\b([Aa]n?)\s+([A-Za-z]+)")


def fix_english_articles(text: str) -> str:
    """Corrige o artigo "a"/"an" antes de cada palavra em texto em inglês.

    Regra: "an" antes de som de vogal ("an energetic mascot", "an old
    camera"), "a" antes de som de consoante ("a young man", "a user").
    Cobre os casos comuns de som x letra (h mudo, "u" com som de /ju:/,
    "one"/"once"); siglas pronunciadas letra a letra ("an MBA") e
    números ("a 8-year-old") ficam fora — o corretor só toca em
    artigo + palavra com letras.
    """
    def _fix(match: re.Match) -> str:
        article, word = match.group(1), match.group(2)
        lower = word.lower()
        if lower in _AN_EXCEPTIONS:
            want_an = True
        elif lower in _A_EXCEPTIONS:
            want_an = False
        else:
            want_an = lower[0] in _VOWELS
        correct = "an" if want_an else "a"
        if article[0].isupper():
            correct = correct.capitalize()
        return f"{correct} {word}" if correct != article else match.group(0)

    return _ARTICLE_RE.sub(_fix, text or "")


def strip_leading_reference(prompt: str, reference: str) -> str:
    """Tira a referência do personagem do início do prompt, se estiver lá.

    Defesa para roteirista antigo (ou teimoso) que repetiu a referência
    verbatim no início do ``video_prompt_en``: a referência vai separada,
    então o prompt fica só com assunto + ação. Sem a referência no início,
    devolve o prompt como está.
    """
    prompt = (prompt or "").strip()
    reference = (reference or "").strip()
    if reference and prompt.lower().startswith(reference.lower()):
        return prompt[len(reference):].lstrip(" ,.").strip()
    return prompt


def extract_embedded_reference(prompts: list[str]) -> str | None:
    """Recupera a referência do personagem embutida no início dos prompts.

    Quando o roteirista não devolveu ``character_reference`` no nível do
    roteiro mas repetiu a mesma descrição no início de cada
    ``video_prompt_en``, o prefixo comum (palavra a palavra) a todos os
    prompts É a referência. Só vale se o prefixo tiver 4+ palavras e
    terminar num limite de oração (vírgula ou ponto): sem isso, o prefixo
    comum pode ser só o padrão do prompt automático ("UGC selfie-style
    vertical video of ..."), que não é personagem nenhum. Devolve None
    quando não há prefixo comum confiável — nesse caso os prompts saem
    como estão e a referência fica vazia.
    """
    texts = [(p or "").strip() for p in prompts if (p or "").strip()]
    if len(texts) < 2:
        return None
    words_list = [t.split() for t in texts]
    prefix: list[str] = []
    for group in zip(*words_list):
        if len({w.lower() for w in group}) == 1:
            prefix.append(group[0])
        else:
            break
    if len(prefix) < 4:
        return None
    candidate = " ".join(prefix)
    if candidate[-1] not in ",.":
        return None
    if any(len(t) <= len(candidate) for t in texts):
        return None
    # A vírgula/ponto é o limite da oração, não parte da descrição.
    return candidate.rstrip(",.")


def compose_video_prompt(
    video_prompt_en: str | None,
    character_reference: str | None,
    visual_query_en: str = "",
) -> str:
    """Um prompt pronto para o Flow: só a cena, sem a referência embutida.

    A ``character_reference`` NÃO vai dentro do prompt — ela é devolvida
    separada (campo ``character_reference`` de ``build_flow_prompts``) e o
    usuário cola as duas peças no Flow. O parâmetro continua existindo
    para tirar a referência do início quando o roteirista a repetiu lá
    (defesa, via ``strip_leading_reference``). Sem prompt, deriva um
    padrão do ``visual_query_en`` — nunca devolve string vazia. O texto
    final passa por ``fix_english_articles`` ("A energetic" -> "An
    energetic").
    """
    prompt = (video_prompt_en or "").strip()
    reference = (character_reference or "").strip()
    if not prompt:
        prompt = FALLBACK_VIDEO_PROMPT_TEMPLATE.format(query=visual_query_en or "subject")
    prompt = fix_english_articles(prompt)
    reference = fix_english_articles(reference)
    prompt = strip_leading_reference(prompt, reference)
    if not prompt:  # o prompt ERA só a referência
        prompt = FALLBACK_VIDEO_PROMPT_TEMPLATE.format(query=visual_query_en or "subject")
    return prompt


def build_flow_prompts(
    scenes: list[Scene | dict],
    character_reference: str | None = None,
) -> list[dict]:
    """Lista de prompts do Flow, um por cena, na ordem do vídeo.

    Aceita cenas do plano (``Scene``), rascunhos do roteirista (``SceneDraft``
    ou dicts com ``narration``/``visual_query_en``/``video_prompt_en``).
    Cada item: ``scene_index``, ``kind``, ``narration``, ``video_prompt``
    (só a cena, pronto para colar no Flow) e ``character_reference``
    (separada — a mesma em todos os itens; colar junto com o prompt, como
    segunda peça). Quando a referência não veio no nível do roteiro, ela é
    recuperada do prefixo comum dos prompts (``extract_embedded_reference``)
    e tirada de cada prompt.
    """
    raw_prompts: list[str] = []
    parsed: list[dict] = []
    for i, scene in enumerate(scenes):
        if isinstance(scene, dict):
            index = int(scene.get("index", i))
            kind = str(scene.get("kind") or "fato")
            narration = str(scene.get("narration") or scene.get("narration_text") or "")
            query = str(scene.get("visual_query_en") or "")
            video_prompt_en = scene.get("video_prompt_en") or ""
        elif hasattr(scene, "narration_text"):
            index = scene.index
            kind = scene.kind
            narration = scene.narration_text
            query = scene.visual_query_en
            video_prompt_en = scene.video_prompt_en
        else:  # SceneDraft: sem índice próprio — usa a posição na lista.
            index = i
            kind = str(getattr(scene, "kind", None) or "fato")
            narration = str(getattr(scene, "narration", "") or "")
            query = str(getattr(scene, "visual_query_en", "") or "")
            video_prompt_en = getattr(scene, "video_prompt_en", "") or ""
        raw_prompts.append(fix_english_articles(str(video_prompt_en or "")))
        parsed.append(
            {
                "scene_index": index,
                "kind": kind,
                "narration": narration,
                "query": query,
                "video_prompt_en": str(video_prompt_en or ""),
            }
        )
    reference = fix_english_articles((character_reference or "").strip())
    if not reference:
        extracted = extract_embedded_reference(raw_prompts)
        if extracted:
            reference = fix_english_articles(extracted)
    prompts: list[dict] = []
    for item in parsed:
        prompts.append(
            {
                "scene_index": item["scene_index"],
                "kind": item["kind"],
                "narration": item["narration"],
                "video_prompt": compose_video_prompt(
                    item["video_prompt_en"], reference, item["query"]
                ),
                "character_reference": reference,
            }
        )
    return prompts


def render_flow_prompts_text(
    prompts: list[dict],
    character_reference: str | None = None,
) -> str:
    """Texto dos prompts, pronto para Telegram/doc (um bloco por cena).

    A referência do personagem aparece UMA vez, no cabeçalho, como peça
    separada para colar no Flow junto com cada prompt — nunca repetida
    dentro dos prompts das cenas.
    """
    lines: list[str] = []
    if character_reference:
        lines.append(
            "Personagem (igual em todas as cenas — colar no Flow junto com "
            f"cada prompt, como peça separada): {character_reference}"
        )
        lines.append("")
    for p in prompts:
        lines.append(
            f"Cena {p['scene_index'] + 1} [{p['kind']}] — narração: "
            f"\"{p['narration']}\""
        )
        lines.append(f"Prompt Flow: {p['video_prompt']}")
        lines.append("")
    return "\n".join(lines).strip()
