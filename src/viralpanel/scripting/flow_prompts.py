"""Prompts de vídeo para o Google Flow (custo zero, créditos do Google AI Pro).

O roteirista devolve por cena um ``video_prompt_en`` (estilo UGC 2D selfie,
vertical 9:16) e, no nível do roteiro, uma ``character_reference`` fixa.
Este módulo compõe a lista de prompts pronta para colar no Flow, cena por
cena, garantindo que a referência do personagem abre cada prompt (é o que
mantém o mesmo personagem em todas as cenas geradas).

Fluxo (ver documentacao/04-esteira.md, seção "Clipes gerados no Flow"):
roteiro -> prompts daqui -> gerar no Flow -> baixar os clipes para uma
pasta -> o pipeline monta o vídeo com eles (``viralpanel.broll.generated``).
Nada aqui toca na rede nem gera custo: só formata o que o roteirista
já devolveu.
"""
from __future__ import annotations

from viralpanel.broll.planner import Scene

#: Texto usado quando a cena não trouxe video_prompt_en (plano automático
#: antigo ou roteirista que não devolveu o campo): o planejador já deriva
#: um padrão, mas a exportação nunca devolve prompt vazio.
FALLBACK_VIDEO_PROMPT_TEMPLATE = (
    "UGC selfie-style vertical video of {query}, photorealistic, handheld "
    "phone camera, natural light, subject doing something visible, "
    "vertical 9:16, no on-screen text"
)


def compose_video_prompt(
    video_prompt_en: str | None,
    character_reference: str | None,
    visual_query_en: str = "",
) -> str:
    """Um prompt pronto para o Flow: referência do personagem + ação da cena.

    Quando o ``video_prompt_en`` já traz a referência (o roteirista é
    instruído a repeti-la verbatim no início), usa como está. Quando não
    traz, prefixa a referência. Sem referência e sem prompt, deriva um
    padrão do ``visual_query_en`` — nunca devolve string vazia.
    """
    prompt = (video_prompt_en or "").strip()
    reference = (character_reference or "").strip()
    if not prompt:
        prompt = FALLBACK_VIDEO_PROMPT_TEMPLATE.format(query=visual_query_en or "subject")
    if reference and reference.lower() not in prompt.lower():
        prompt = f"{reference}. {prompt}"
    return prompt


def build_flow_prompts(
    scenes: list[Scene | dict],
    character_reference: str | None = None,
) -> list[dict]:
    """Lista de prompts do Flow, um por cena, na ordem do vídeo.

    Aceita cenas do plano (``Scene``), rascunhos do roteirista (``SceneDraft``
    ou dicts com ``narration``/``visual_query_en``/``video_prompt_en``).
    Cada item: ``scene_index``, ``kind``, ``narration``, ``video_prompt``
    (pronto para colar no Flow) e ``character_reference``.
    """
    prompts: list[dict] = []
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
        prompts.append(
            {
                "scene_index": index,
                "kind": kind,
                "narration": narration,
                "video_prompt": compose_video_prompt(
                    video_prompt_en, character_reference, query
                ),
                "character_reference": character_reference or "",
            }
        )
    return prompts


def render_flow_prompts_text(
    prompts: list[dict],
    character_reference: str | None = None,
) -> str:
    """Texto dos prompts, pronto para Telegram/doc (um bloco por cena)."""
    lines: list[str] = []
    if character_reference:
        lines.append(f"Personagem (igual em todas as cenas): {character_reference}")
        lines.append("")
    for p in prompts:
        lines.append(
            f"Cena {p['scene_index'] + 1} [{p['kind']}] — narração: "
            f"\"{p['narration']}\""
        )
        lines.append(f"Prompt Flow: {p['video_prompt']}")
        lines.append("")
    return "\n".join(lines).strip()
