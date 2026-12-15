"""V2 — Planejador de cenas (Fase 1B).

O roteiro passa a vir acompanhado de um plano de cenas: cada cena tem o
trecho da narração, ``visual_query_en`` (busca em inglês, 2–4 palavras),
``visual_prompt`` (descrição para geração por IA), o tipo
(``gancho`` / ``fato`` / ``fechamento``) e o movimento desejado.

Duas fontes de plano:

1. **Plano do LLM** (preferido): o roteirista (perfil Zunto) já devolve
   ``scenes`` no JSON; :func:`retime_llm_scenes` casa cada trecho com os
   word timestamps reais da voz e reparte as durações.
2. **Plano automático** (fallback): :func:`plan_scenes_from_voice` divide
   a narração em cenas de 2–4 s a partir dos tempos reais da voz
   (``word_timestamps`` do TTS), sem estimar por número de caracteres.

Em ambos os casos a soma das durações das cenas fecha com a duração da voz
(±0,3 s no aceite; por construção, a soma é exata: as fronteiras das cenas
são contíguas, da primeira ao fim da voz).

O plano final é gravado em ``Script.metadata_json["scene_plan"]`` (ver
``scripting/service.py``) e em ``run_metadata["broll"]["scene_plan"]``.
"""
from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator

# Ritmo de retenção (V6): nenhum plano com mais de 4 s; cortes a cada 2–4 s.
MIN_SCENE_SECONDS = 2.0
MAX_SCENE_SECONDS = 4.0
# Alvo de corte: com 40 s de voz, dá 10–14 cenas (aceite V2: 8–14).
TARGET_SCENE_SECONDS = 3.2
# Só corta numa fronteira de frase quando a cena já passou deste piso,
# para não estourar o teto de 14 cenas num roteiro de 40 s.
SENTENCE_CUT_MIN_SECONDS = 2.8

SceneKind = Literal["gancho", "fato", "fechamento"]
MOVEMENTS = ("slow_zoom_in", "slow_pan_right", "slow_zoom_out", "slow_pan_left")

# Palavras sem conteúdo visual para a extração de keywords (fallback).
_PT_STOPWORDS = frozenset(
    "o a os as um uma uns umas de do da dos das em no na nos nas por pelo pela "
    "pelos pelas para com sem que se e ou mas como quando onde quem qual quais "
    "isso isto este esta esse essa aquele aquela aquilo ele ela eles elas seu "
    "sua seus suas meu minha teu tua nosso nossa vosso vossa lhe lhes me te "
    "nos vos já não sim foi era são é há muito pouco mais menos tão bem mal "
    "aqui aí lá então depois antes agora hoje ontem sempre nunca cada todo "
    "toda todos todas outro outra outros outras mesmo mesma você vocês ele "
    "ela nós vós eles elas mim ti si consigo sobre entre até desde ainda "
    "também só apenas porquê porque pois embora apesar durante contra "
    "segundo após sob sobre trás frente dentro fora".split()
)

# Glossário mínimo pt->en para a query de busca do fallback automático.
# Sem tradução, a palavra em pt é mantida (Pexels/Pixabay aceitam a busca,
# e o provedor pode não achar nada — o que é tratado pela cascata V3–V5).
_PT_EN_GLOSSARY = {
    "gato": "cat", "gatos": "cats", "cachorro": "dog", "cachorros": "dogs",
    "abelha": "bee", "abelhas": "bees", "tubarão": "shark", "tubarao": "shark",
    "baleia": "whale", "polvo": "octopus", "lua": "moon", "sol": "sun",
    "terra": "earth", "planeta": "planet", "espaço": "space", "espaco": "space",
    "estrela": "star", "estrelas": "stars", "céu": "sky", "ceu": "sky",
    "mar": "sea", "oceano": "ocean", "praia": "beach", "floresta": "forest",
    "árvore": "tree", "arvore": "tree", "flor": "flower", "montanha": "mountain",
    "vulcão": "volcano", "vulcao": "volcano", "chuva": "rain", "neve": "snow",
    "fogo": "fire", "água": "water", "agua": "water",
    "cérebro": "brain", "cerebro": "brain", "coração": "heart", "coracao": "heart",
    "corpo": "body", "humano": "human", "pessoa": "person", "pessoas": "people",
    "criança": "child", "crianca": "child", "bebê": "baby", "bebe": "baby",
    "comida": "food", "café": "coffee", "cafe": "coffee",
    "cidade": "city", "carro": "car", "avião": "airplane", "aviao": "airplane",
    "dinheiro": "money", "tempo": "time", "relógio": "clock", "relogio": "clock",
    "livro": "book", "música": "music", "musica": "music",
    "tecnologia": "technology", "robô": "robot", "robo": "robot",
    "computador": "computer", "celular": "smartphone", "internet": "internet",
    "história": "history", "historia": "history", "ciência": "science",
    "ciencia": "science", "mistério": "mystery", "misterio": "mystery",
    "fato": "fact", "fatos": "facts", "curiosidade": "curiosity",
    "animal": "animal", "animais": "animals", "natureza": "nature",
    "sono": "sleep", "sonho": "dream", "sonhos": "dreams",
    "formiga": "ant", "formigas": "ants", "aranha": "spider",
    "cobra": "snake", "pássaro": "bird", "passaro": "bird",
    "peixe": "fish", "peixes": "fish", "golfinho": "dolphin",
    "elefante": "elephant", "leão": "lion", "leao": "lion",
    "urso": "bear", "lobo": "wolf", "raposa": "fox",
    "brasil": "brazil", "mundo": "world", "vida": "life",
    "amor": "love", "medo": "fear", "felicidade": "happiness",
}


class Scene(BaseModel):
    """Uma cena do plano: trecho da narração + o que mostrar + por quanto tempo."""

    index: int = Field(ge=0)
    kind: SceneKind
    narration_text: str = Field(min_length=1)
    visual_query_en: str = Field(
        description="Busca em inglês para o banco de vídeos, 2–4 palavras."
    )
    visual_prompt: str = Field(description="Descrição para geração por IA.")
    video_prompt_en: str = Field(
        default="",
        description=(
            "Prompt de vídeo da cena para o Google Flow/Veo (estilo UGC 2D "
            "selfie, vertical 9:16); NÃO inclui a character_reference do "
            "roteiro — ela vai separada na exportação do Flow. Vazio no plano "
            "automático — o roteirista é quem escreve; o fallback deriva um "
            "padrão do visual_query_en."
        ),
    )
    movement: str = Field(default="slow_zoom_in", description="Movimento desejado da cena.")
    start: float = Field(ge=0.0)
    end: float = Field(gt=0.0)

    @property
    def duration(self) -> float:
        return round(self.end - self.start, 3)

    @field_validator("visual_query_en")
    @classmethod
    def _query_has_2_to_4_words(cls, value: str) -> str:
        words = value.split()
        if len(words) > 4:
            # O roteirista (LLM) às vezes devolve 5–6 palavras ("wild lion
            # cat side by side"); truncar para as 4 primeiras em vez de
            # derrubar o vídeo inteiro — a busca é só uma dica p/ o banco.
            return " ".join(words[:4])
        if len(words) < 2:
            raise ValueError(f"visual_query_en precisa de 2–4 palavras, recebeu {len(words)}: {value!r}")
        return value

    @field_validator("end")
    @classmethod
    def _end_after_start(cls, value: float, info) -> float:
        start = (info.data or {}).get("start")
        if start is not None and value <= start:
            raise ValueError(f"fim da cena ({value}) precisa ser maior que o início ({start})")
        return value


class ScenePlan(BaseModel):
    """Plano de cenas completo de um roteiro, com tempos reais da voz."""

    scenes: list[Scene] = Field(min_length=1)
    voice_duration: float = Field(gt=0.0)

    @property
    def total_duration(self) -> float:
        return round(sum(s.duration for s in self.scenes), 3)

    @property
    def distinct_kinds(self) -> set[str]:
        return {s.kind for s in self.scenes}

    def to_dict(self) -> dict:
        return self.model_dump(mode="json")

    @classmethod
    def from_dict(cls, data: dict) -> "ScenePlan":
        return cls.model_validate(data)


def _normalize_words(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-zà-ú0-9]+", text.lower()) if w]


def _keywords_for_query(narration_text: str, kind: str) -> str:
    """Extrai 2–4 palavras em inglês do trecho narrado (fallback automático)."""
    seen: list[str] = []
    for word in _normalize_words(narration_text):
        if word in _PT_STOPWORDS or len(word) < 3:
            continue
        translated = _PT_EN_GLOSSARY.get(word, word)
        if translated not in seen:
            seen.append(translated)
        if len(seen) == 4:
            break
    if len(seen) < 2:
        # Completa com um substantivo genérico do tipo de cena.
        filler = {"gancho": "surprise", "fato": "discovery", "fechamento": "wonder"}.get(kind, "fact")
        for extra in (filler, "science"):
            if extra not in seen:
                seen.append(extra)
            if len(seen) == 2:
                break
    return " ".join(seen[:4])


def _movement_for(index: int) -> str:
    return MOVEMENTS[index % len(MOVEMENTS)]


def _default_video_prompt(query: str) -> str:
    """Prompt de vídeo padrão (plano automático): UGC selfie, filmável."""
    return (
        f"UGC selfie-style vertical video of {query}, photorealistic, "
        "handheld phone camera, natural light, subject doing something "
        "visible, vertical 9:16, no on-screen text"
    )


def _scene_from_words(
    index: int,
    kind: SceneKind,
    words: list[dict],
    start: float,
    end: float,
    visual_query_en: str | None = None,
    visual_prompt: str | None = None,
    video_prompt_en: str | None = None,
    movement: str | None = None,
) -> Scene:
    text = " ".join(str(w["word"]) for w in words).strip()
    query = visual_query_en or _keywords_for_query(text, kind)
    return Scene(
        index=index,
        kind=kind,
        narration_text=text,
        visual_query_en=query,
        visual_prompt=visual_prompt or f"Cinematic vertical video of {query}, natural light, high detail",
        video_prompt_en=video_prompt_en or _default_video_prompt(query),
        movement=movement or _movement_for(index),
        start=round(start, 3),
        end=round(end, 3),
    )


def _split_word_groups(
    words: list[dict], voice_duration: float
) -> list[tuple[int, int]]:
    """Divide a lista de palavras em grupos de 2–4 s (índices [início, fim)).

    Corta numa fronteira de frase quando a cena já tem >= 2,8 s, corta por
    duração-alvo (~3,2 s) e corta à força aos 4 s. Garante 10–14 cenas para
    40 s de voz (aceite V2: 8–14).
    """
    groups: list[tuple[int, int]] = []
    if not words:
        return groups
    start_idx = 0
    group_start = float(words[0]["start"])
    last_end = float(words[-1]["end"])
    for i, word in enumerate(words):
        group_end = float(word["end"])
        duration = group_end - group_start
        is_last = i == len(words) - 1
        ends_sentence = str(word["word"]).rstrip().endswith((".", "!", "?", "…"))
        next_would_exceed = False
        if not is_last:
            next_end = float(words[i + 1]["end"])
            next_would_exceed = (next_end - group_start) > MAX_SCENE_SECONDS
        # Não deixa rabo curto: se o que sobra depois do corte duraria menos
        # de 2 s e cabe nesta cena (<= 4 s), absorve o resto em vez de cortar.
        tail_too_short = False
        if not is_last:
            tail_duration = last_end - float(words[i + 1]["start"])
            if tail_duration < MIN_SCENE_SECONDS and duration + tail_duration <= MAX_SCENE_SECONDS:
                tail_too_short = True
        cut = (
            is_last
            or (duration >= MAX_SCENE_SECONDS and not tail_too_short)
            or (next_would_exceed and not tail_too_short)
            or (duration >= TARGET_SCENE_SECONDS and not tail_too_short)
            or (ends_sentence and duration >= SENTENCE_CUT_MIN_SECONDS and not tail_too_short)
        )
        if cut:
            groups.append((start_idx, i + 1))
            start_idx = i + 1
            if not is_last:
                group_start = float(words[i + 1]["start"])
    if start_idx < len(words):
        groups.append((start_idx, len(words)))
    return groups


def plan_scenes_from_voice(
    script_text: str,
    word_timestamps: list[dict] | None,
    voice_duration: float,
    words_per_second: float = 2.5,
) -> ScenePlan:
    """Plano automático a partir dos tempos reais da voz.

    ``word_timestamps`` é a lista ``{word, start, end}`` do TTS (sidecar
    ``.words.json``). Sem timestamps, estima os tempos por palavras/segundo
    (mesma taxa usada na estimativa de duração do roteiro).
    """
    if voice_duration <= 0:
        raise ValueError(f"duração da voz inválida: {voice_duration}")
    words = list(word_timestamps or [])
    if not words:
        # Estima tempos uniformes a partir do texto (fallback sem TTS real).
        tokens = script_text.split()
        if not tokens:
            raise ValueError("roteiro vazio: não há palavras para planejar cenas")
        per_word = 1.0 / max(words_per_second, 0.5)
        words = [
            {"word": tok, "start": round(i * per_word, 3), "end": round((i + 1) * per_word, 3)}
            for i, tok in enumerate(tokens)
        ]
        voice_duration = max(voice_duration, words[-1]["end"])
    words = sorted(words, key=lambda w: float(w["start"]))
    groups = _split_word_groups(words, voice_duration)
    if not groups:
        raise ValueError("não foi possível dividir a narração em cenas")

    # Fronteiras contíguas: a cena i começa onde a anterior termina; a
    # primeira começa em 0 e a última termina na duração da voz. A soma das
    # durações fecha exatamente com a voz.
    boundaries: list[float] = [0.0]
    for (s_idx, _e_idx) in groups[1:]:
        boundaries.append(float(words[s_idx]["start"]))
    boundaries.append(round(voice_duration, 3))

    scenes: list[Scene] = []
    for i, (s_idx, e_idx) in enumerate(groups):
        kind: SceneKind = "gancho" if i == 0 else ("fechamento" if i == len(groups) - 1 else "fato")
        scenes.append(
            _scene_from_words(
                index=i,
                kind=kind,
                words=words[s_idx:e_idx],
                start=boundaries[i],
                end=boundaries[i + 1],
            )
        )
    return ScenePlan(scenes=scenes, voice_duration=round(voice_duration, 3))


def retime_llm_scenes(
    llm_scenes: list[dict],
    word_timestamps: list[dict] | None,
    voice_duration: float,
    script_text: str = "",
) -> ScenePlan:
    """Casa o plano de cenas do LLM com os tempos reais da voz.

    Cada cena do LLM traz ``narration`` (trecho falado); o trecho é localizado
    na sequência de palavras e recebe start/end reais. Cenas sem correspondência
    recebem repartição proporcional do tempo restante. Cenas do LLM com mais
    de 4 s são divididas em sub-cenas (o ritmo de 2–4 s é regra de retenção).
    """
    if not llm_scenes:
        return plan_scenes_from_voice(script_text, word_timestamps, voice_duration)
    words = sorted(list(word_timestamps or []), key=lambda w: float(w["start"]))
    if not words:
        # Sem timestamps reais, usa o plano do LLM com durações proporcionais.
        return _retime_llm_proportional(llm_scenes, voice_duration)

    flat_words = [_normalize_words(str(w["word"])) for w in words]
    flat_norm = [tok for sub in flat_words for tok in sub]
    # Índice palavra -> posição achatada (uma palavra pode virar vários tokens).
    word_token_span: list[tuple[int, int]] = []
    pos = 0
    for sub in flat_words:
        word_token_span.append((pos, pos + len(sub)))
        pos += len(sub)

    consumed = 0  # índice da próxima palavra livre
    timed: list[dict] = []
    for scene in llm_scenes:
        narration = str(scene.get("narration") or scene.get("narration_text") or "")
        tokens = _normalize_words(narration)
        start_word = None
        if tokens:
            start_word = _find_subsequence(flat_norm, tokens, start_at=consumed)
        if start_word is None:
            timed.append({**scene, "_start_word": None, "_end_word": None})
            continue
        end_token = start_word + len(tokens)
        # Converte posição de token -> índice de palavra.
        end_word = next(
            (i for i, (a, b) in enumerate(word_token_span) if b >= end_token),
            len(words) - 1,
        )
        timed.append({**scene, "_start_word": start_word, "_end_word": end_word})
        consumed = end_token  # próxima busca começa após o trecho casado (posição de token)

    # Cenas sem correspondência herdam o intervalo entre vizinhas conhecidas.
    known = [(i, t) for i, t in enumerate(timed) if t["_start_word"] is not None]
    if not known:
        return plan_scenes_from_voice(script_text, word_timestamps, voice_duration)
    scenes: list[Scene] = []
    for i, scene in enumerate(timed):
        if scene["_start_word"] is not None:
            start = float(words[_word_index_for_token(word_token_span, scene["_start_word"])]["start"])
            end = float(words[scene["_end_word"]]["end"])
        else:
            prev = max([t for t in timed[:i] if t["_start_word"] is not None], default=None, key=lambda t: t["_end_word"])
            nxt = min([t for t in timed[i + 1:] if t["_start_word"] is not None], default=None, key=lambda t: t["_start_word"])
            start = float(words[prev["_end_word"]]["end"]) if prev else 0.0
            end = (
                float(words[_word_index_for_token(word_token_span, nxt["_start_word"])]["start"])
                if nxt
                else round(voice_duration, 3)
            )
            if end <= start:
                end = min(round(start + TARGET_SCENE_SECONDS, 3), round(voice_duration, 3))
        kind = str(scene.get("kind") or scene.get("type") or "fato").lower()
        if kind not in ("gancho", "fato", "fechamento"):
            kind = "gancho" if i == 0 else ("fechamento" if i == len(timed) - 1 else "fato")
        scene_words = (
            words[_word_index_for_token(word_token_span, scene["_start_word"]): scene["_end_word"] + 1]
            if scene["_start_word"] is not None
            else [{"word": str(scene.get("narration") or "")}]
        )
        scenes.append(
            _scene_from_words(
                index=i,
                kind=kind,  # type: ignore[arg-type]
                words=scene_words,
                start=start,
                end=end,
                visual_query_en=scene.get("visual_query_en"),
                visual_prompt=scene.get("visual_prompt"),
                video_prompt_en=scene.get("video_prompt_en"),
                movement=scene.get("movement"),
            )
        )

    # Fronteiras contíguas + divisão de cenas longas (> 4 s).
    scenes = _make_contiguous(scenes, voice_duration)
    scenes = _split_long_scenes(scenes)
    scenes = _make_contiguous(scenes, voice_duration)
    return ScenePlan(scenes=scenes, voice_duration=round(voice_duration, 3))


def _word_index_for_token(spans: list[tuple[int, int]], token_pos: int) -> int:
    for i, (a, b) in enumerate(spans):
        if a <= token_pos < b:
            return i
    return len(spans) - 1


def _find_subsequence(haystack: list[str], needle: list[str], start_at: int = 0) -> int | None:
    """Primeira ocorrência de ``needle`` em ``haystack`` a partir de ``start_at`` (tokens)."""
    if not needle:
        return None
    for i in range(start_at, max(start_at, len(haystack) - len(needle) + 1)):
        if haystack[i : i + len(needle)] == needle:
            return i
    return None


def _retime_llm_proportional(llm_scenes: list[dict], voice_duration: float) -> ScenePlan:
    """Sem word timestamps: reparte a voz proporcionalmente ao nº de palavras de cada cena."""
    counts = [max(len(str(s.get("narration") or s.get("narration_text") or "").split()), 1) for s in llm_scenes]
    total = sum(counts)
    scenes: list[Scene] = []
    cursor = 0.0
    for i, scene in enumerate(llm_scenes):
        share = round(voice_duration * counts[i] / total, 3)
        start = cursor
        end = round(voice_duration, 3) if i == len(llm_scenes) - 1 else round(cursor + share, 3)
        kind = str(scene.get("kind") or scene.get("type") or "fato").lower()
        if kind not in ("gancho", "fato", "fechamento"):
            kind = "gancho" if i == 0 else ("fechamento" if i == len(llm_scenes) - 1 else "fato")
        narration = str(scene.get("narration") or scene.get("narration_text") or "")
        scenes.append(
            _scene_from_words(
                index=i,
                kind=kind,  # type: ignore[arg-type]
                words=[{"word": narration}] if narration else [{"word": "…"}],
                start=start,
                end=end,
                visual_query_en=scene.get("visual_query_en"),
                visual_prompt=scene.get("visual_prompt"),
                video_prompt_en=scene.get("video_prompt_en"),
                movement=scene.get("movement"),
            )
        )
        cursor = end
    scenes = _split_long_scenes(scenes)
    scenes = _make_contiguous(scenes, voice_duration)
    return ScenePlan(scenes=scenes, voice_duration=round(voice_duration, 3))


def _make_contiguous(scenes: list[Scene], voice_duration: float) -> list[Scene]:
    """Ajusta fronteiras para contíguas: [0, s1), [s1, s2), …, [sn, voz]."""
    if not scenes:
        return scenes
    boundaries = [0.0]
    for scene in scenes[1:]:
        boundaries.append(round(scene.start, 3))
    boundaries.append(round(voice_duration, 3))
    # Garante monotonicidade estrita (cenas sem correspondência podem colapsar).
    fixed: list[float] = [boundaries[0]]
    for b in boundaries[1:]:
        fixed.append(max(b, fixed[-1] + 0.1))
    if fixed[-1] > voice_duration:
        fixed[-1] = round(voice_duration, 3)
    out: list[Scene] = []
    for i, scene in enumerate(scenes):
        out.append(scene.model_copy(update={"start": fixed[i], "end": fixed[i + 1]}))
    return out


def _split_long_scenes(scenes: list[Scene]) -> list[Scene]:
    """Divide cenas com mais de 4 s em sub-cenas de ~3,2 s (mesmo tipo)."""
    out: list[Scene] = []
    for scene in scenes:
        if scene.duration <= MAX_SCENE_SECONDS:
            out.append(scene)
            continue
        n = max(2, round(scene.duration / TARGET_SCENE_SECONDS))
        words = scene.narration_text.split()
        per = max(1, len(words) // n)
        cursor = scene.start
        for j in range(n):
            is_last = j == n - 1
            chunk = words[j * per :] if is_last else words[j * per : (j + 1) * per]
            end = scene.end if is_last else round(scene.start + scene.duration * (j + 1) / n, 3)
            out.append(
                Scene(
                    index=len(out),
                    kind=scene.kind,
                    narration_text=" ".join(chunk) or scene.narration_text,
                    visual_query_en=scene.visual_query_en,
                    visual_prompt=scene.visual_prompt,
                    video_prompt_en=scene.video_prompt_en,
                    movement=_movement_for(len(out)),
                    start=round(cursor, 3),
                    end=round(end, 3),
                )
            )
            cursor = end
    for i, scene in enumerate(out):
        out[i] = scene.model_copy(update={"index": i})
    return out


def build_scene_plan(
    script_text: str,
    word_timestamps: list[dict] | None,
    voice_duration: float,
    llm_scenes: list[dict] | None = None,
) -> ScenePlan:
    """Ponto de entrada: plano do LLM (re-temporizado) ou plano automático."""
    if llm_scenes:
        return retime_llm_scenes(llm_scenes, word_timestamps, voice_duration, script_text)
    return plan_scenes_from_voice(script_text, word_timestamps, voice_duration)
