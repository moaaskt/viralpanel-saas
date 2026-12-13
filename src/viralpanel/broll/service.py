"""BrollService — cascata de b-roll por cena (V3, estendida em V4–V6).

Ordem por cena: banco de vídeos gratuito (Pexels, Pixabay de reserva) ->
geração por IA só com orçamento (V4) -> foto com movimento (V5). Nenhum
clipe se repete dentro do mesmo vídeo. O arquivo é sempre baixado para o
armazenamento local; o ``file_url`` nunca vai para o vídeo final.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from viralpanel.broll.planner import ScenePlan
from viralpanel.broll.providers import BrollProvider, Clip, RateLimitError
from viralpanel.broll.providers.wikimedia import min_title_match_score, title_match_score
from viralpanel.storage import StorageManager

logger = logging.getLogger(__name__)

MAX_CANDIDATES_PER_PROVIDER = 3


@dataclass
class ResolvedScene:
    """Resultado da cascata para uma cena do plano."""

    scene_index: int
    clip: Clip | None = None
    local_path: Path | None = None
    source: str | None = None  # "generated" | "stock" | "omni" | "photo" | None
    estimated_cost_usd: float = 0.0

    @property
    def resolved(self) -> bool:
        return self.clip is not None and self.local_path is not None

    def manifest_entry(self) -> dict:
        if self.clip is None:
            return {
                "scene_index": self.scene_index,
                "provider": None,
                "id": None,
                "resolved": False,
            }
        entry = self.clip.manifest_entry(
            self.scene_index,
            local_path=str(self.local_path) if self.local_path else None,
        )
        entry["source"] = self.source
        entry["estimated_cost_usd"] = round(self.estimated_cost_usd, 4)
        entry["resolved"] = self.resolved
        return entry


def pick_best_clip(
    clips: list[Clip],
    scene_duration: float,
    used_ids: set[str],
    query: str | None = None,
) -> Clip | None:
    """Melhor candidato: relevância do título primeiro, depois retrato/duração.

    Antes, a escolha era só por folga de duração e altura — o ranking de
    relevância do provedor (título x query) era descartado na hora do
    pick. Foi assim que o vídeo de teste do memes ganhou um computador de
    museu e uma abelha numa cena sobre elefantes: o clipe certo existia
    na lista, mas o pick escolheu outro por ser 0,1 s mais comprido.

    Ordem de desempate: (1) score título x query (Wikimedia; 0 para ids
    opacos — Pexels/Pixabay/Omni — onde a ordem do provedor manda);
    (2) folga de duração (ou o mais longo, quando nenhum cobre a cena);
    (3) altura perto de 1080; (4) ordem do provedor.
    Sem candidato com duração suficiente, aceita o mais longo
    disponível (a montagem estende com o último frame ou o loop — nunca
    deixa a cena vazia por causa disso).
    """
    indexed = [
        (i, c) for i, c in enumerate(clips)
        if c.clip_id not in used_ids and c.is_portrait
    ]
    if not indexed:
        return None
    long_enough = [(i, c) for i, c in indexed if c.duration >= scene_duration]
    pool = long_enough or indexed

    def score(item: tuple[int, Clip]) -> tuple:
        index, clip = item
        duration_slack = (
            abs(clip.duration - scene_duration) if long_enough else -clip.duration
        )
        height_gap = abs(clip.height - 1080)
        return (-title_match_score(clip.clip_id, query), duration_slack, height_gap, index)

    return min(pool, key=score)[1]


def clip_matches_scene(clip: Clip, query: str | None, provider: BrollProvider) -> bool:
    """True quando o clipe tem relação com a query da cena.

    Só é exigível quando o id do provedor é um título (Wikimedia):
    o score de palavras com assunto precisa atingir
    ``min_title_match_score(query)`` — 2 acertos para query com 3+
    palavras de assunto, 1 para query curta. Provedores de id opaco
    (Pexels/Pixabay/Omni) sempre passam — a busca deles já é por query.
    """
    if not getattr(provider, "ids_are_titles", False):
        return True
    return title_match_score(clip.clip_id, query) >= min_title_match_score(query)


class BrollService:
    """Resolve o plano de cenas em arquivos locais, com a cascata V3–V5."""

    #: X1 (ADR 0001): a cascata só aceita banco licenciado ou geração.
    #: Um provedor de vídeo de terceiro (TikTok/YouTube/raspado) nunca
    #: pode virar imagem do vídeo final — é rejeitado na construção.
    BANNED_PROVIDER_NAMES = frozenset({"tiktok", "youtube", "scraped", "mined"})

    def __init__(
        self,
        providers: list[BrollProvider] | None = None,
        storage: StorageManager | None = None,
        generative_provider: BrollProvider | None = None,
        max_generative_scenes_per_video: int = 2,
        generated_clips_dir: Path | str | None = None,
    ):
        from viralpanel.broll.providers.stock import default_stock_providers

        self.providers = providers if providers is not None else default_stock_providers()
        banned = [
            p.name for p in self.providers
            if (p.name or "").strip().lower() in self.BANNED_PROVIDER_NAMES
        ]
        if banned:
            raise ValueError(
                "Provedor de b-roll proibido (ADR 0001 — conteúdo original "
                f"apenas): {banned}. Use banco licenciado ou geração."
            )
        if generative_provider is not None and (
            (generative_provider.name or "").strip().lower()
            in self.BANNED_PROVIDER_NAMES
        ):
            raise ValueError(
                "Provedor generativo proibido (ADR 0001): "
                f"{generative_provider.name!r}."
            )
        self.storage = storage or StorageManager()
        # V4: provedor de geração por IA (None = sem geração). Só gancho e
        # até N cenas-chave por vídeo; o teto de custo é do próprio provedor.
        self.generative_provider = generative_provider
        self.max_generative_scenes_per_video = max_generative_scenes_per_video
        # Clipes pré-gerados no Google Flow (custo zero): pasta com um
        # arquivo por cena (scene-00.mp4, scene-01.mp4, ...). None = sem
        # clipes gerados; a cascata começa no b-roll. O diretório também
        # pode ser passado por chamada em resolve_plan/build_source_video.
        self.generated_clips_dir: Path | None = (
            Path(generated_clips_dir) if generated_clips_dir else None
        )

    def _resolve_generated_clip(
        self, scene, dest: Path
    ) -> ResolvedScene | None:
        """Clipe pré-gerado no Flow para a cena, validado fail-closed.

        Devolve o ResolvedScene quando o clipe existe e passa na validação
        (retrato, duração mínima, movimento, sem texto embutido persistente).
        Devolve None quando não há clipe ou ele foi reprovado — a cena cai
        para a cascata de b-roll, nunca trava o vídeo nem entra torta.
        """
        from viralpanel.broll.generated import find_generated_clip, validate_generated_clip

        generated_dir = self.generated_clips_dir
        if generated_dir is None:
            return None
        clip_path = find_generated_clip(generated_dir, scene.index)
        if clip_path is None:
            return None
        validation = validate_generated_clip(clip_path, scene.duration)
        if not validation.is_valid:
            logger.warning(
                "Clipe gerado da cena %d reprovado (%s); caindo para o b-roll.",
                scene.index, "; ".join(validation.errors),
            )
            return None
        if validation.warnings:
            logger.info(
                "Clipe gerado da cena %d com ressalvas: %s",
                scene.index, "; ".join(validation.warnings),
            )
        info = validation.metrics
        dest_path = dest / (
            f"scene-{scene.index:02d}-generated-{clip_path.stem}"
            f"{clip_path.suffix.lower()}"
        )
        try:
            import shutil

            shutil.copyfile(clip_path, dest_path)
        except OSError as exc:
            logger.warning(
                "Cópia do clipe gerado da cena %d falhou: %s; caindo para o b-roll.",
                scene.index, exc,
            )
            return None
        clip = Clip(
            provider="generated",
            clip_id=clip_path.stem,
            page_url="",
            author="Google Flow (Veo) — clipe gerado pelo usuário",
            license="Gerado por IA no Google Flow; uso próprio",
            file_url=str(clip_path),
            width=int(info.get("width") or 0),
            height=int(info.get("height") or 0),
            duration=float(info.get("duration") or 0.0),
        )
        return ResolvedScene(
            scene_index=scene.index,
            clip=clip,
            local_path=dest_path,
            source="generated",
        )

    def broll_dir(self, run_id: str) -> Path:
        run_dir = self.storage.get_run_dir(run_id)
        broll_dir = run_dir.parent / "broll"
        broll_dir.mkdir(parents=True, exist_ok=True)
        return broll_dir

    def resolve_plan(
        self,
        plan: ScenePlan,
        run_id: str,
        dest_dir: Path | None = None,
        generated_clips_dir: Path | str | None = None,
    ) -> list[ResolvedScene]:
        """Para cada cena, busca o melhor clipe (sem repetir) e baixa localmente.

        Ordem por cena: clipe pré-gerado no Flow (quando
        ``generated_clips_dir`` é passado ou o serviço foi construído com
        um) -> cascata de b-roll (Pexels/Pixabay/Wikimedia) -> geração por
        IA com orçamento -> foto com movimento.
        """
        dest = Path(dest_dir) if dest_dir else self.broll_dir(run_id)
        dest.mkdir(parents=True, exist_ok=True)
        previous_dir = self.generated_clips_dir
        if generated_clips_dir is not None:
            self.generated_clips_dir = Path(generated_clips_dir)
        try:
            used_ids: set[str] = set()
            generative_used = 0
            resolved: list[ResolvedScene] = []
            for scene in plan.scenes:
                entry = self._resolve_scene(scene, dest, used_ids, generative_used)
                if entry.source == "omni":
                    generative_used += 1
                if entry.clip is not None:
                    used_ids.add(entry.clip.clip_id)
                resolved.append(entry)
        finally:
            self.generated_clips_dir = previous_dir
        covered = sum(1 for r in resolved if r.resolved)
        logger.info(
            "B-roll resolvido: %d/%d cenas com clipe (run %s)",
            covered, len(resolved), run_id,
        )
        return resolved

    def _resolve_scene(
        self, scene, dest: Path, used_ids: set[str], generative_used: int = 0
    ) -> ResolvedScene:
        # Clipes pré-gerados no Flow (custo zero) primeiro: o usuário gerou
        # a cena exata no Flow, então ela vence o b-roll — desde que passe
        # na validação fail-closed (ver _resolve_generated_clip).
        generated = self._resolve_generated_clip(scene, dest)
        if generated is not None:
            return generated
        for provider in self.providers:
            if not provider.available:
                logger.debug("Provedor %s indisponível (sem chave); pulando.", provider.name)
                continue
            try:
                candidates = provider.search(
                    scene.visual_query_en,
                    min_duration=scene.duration,
                )
            except RateLimitError:
                logger.warning(
                    "Limite do %s excedido na cena %d; tentando o próximo provedor.",
                    provider.name, scene.index,
                )
                continue
            except Exception as exc:
                logger.warning("Busca no %s falhou na cena %d: %s", provider.name, scene.index, exc)
                continue
            for _ in range(MAX_CANDIDATES_PER_PROVIDER):
                clip = pick_best_clip(
                    candidates, scene.duration, used_ids,
                    query=scene.visual_query_en,
                )
                if clip is None:
                    break
                if not clip_matches_scene(clip, scene.visual_query_en, provider):
                    # O melhor candidato não tem relação com a cena (score
                    # de palavras com assunto abaixo do mínimo): não usar.
                    # Tenta o próximo provedor em vez de publicar um visual
                    # incoerente — foi assim que o computador de museu e a
                    # abelha pararam no vídeo do memes, e a torta Watergate
                    # e o rosto da Susan Scott no gancho da 2ª tentativa.
                    logger.warning(
                        "Clipe %s (%s) sem relação com %r na cena %d; "
                        "tentando o próximo provedor.",
                        clip.clip_id, provider.name,
                        scene.visual_query_en, scene.index,
                    )
                    break
                used_ids.add(clip.clip_id)
                local_path = dest / f"scene-{scene.index:02d}-{provider.name}-{clip.clip_id}.mp4"
                try:
                    provider.download(clip, local_path)
                except Exception as exc:
                    logger.warning(
                        "Download do clipe %s (%s) falhou: %s; tentando outro candidato.",
                        clip.clip_id, provider.name, exc,
                    )
                    continue
                return ResolvedScene(
                    scene_index=scene.index,
                    clip=clip,
                    local_path=local_path,
                    source="stock",
                )
        # V4 — geração por IA: só gancho e até N cenas-chave por vídeo, e só
        # se houver orçamento. Com orçamento zero, o provedor recusa sem
        # nenhuma chamada paga (ver OmniProvider.generate).
        generative = self.generative_provider
        if generative is not None and generative_used < self.max_generative_scenes_per_video:
            generate = getattr(generative, "generate", None)
            if callable(generate):
                dest_path = dest / f"scene-{scene.index:02d}-omni.mp4"
                clip = generate(scene.visual_prompt, scene.duration, dest_path)
                if clip is not None:
                    cost = getattr(generative, "estimate_cost", lambda d: 0.0)(scene.duration)
                    return ResolvedScene(
                        scene_index=scene.index,
                        clip=clip,
                        local_path=dest_path,
                        source="omni",
                        estimated_cost_usd=cost,
                    )
        # V5 — foto com movimento (último recurso): foto de banco com zoom e
        # deslocamento suave (zoompan, em broll/kenburns.py). Nunca um quadro
        # parado: a montagem (V6) anima a foto pela duração da cena.
        for provider in self.providers:
            if not provider.available:
                continue
            try:
                photos = provider.search_photos(scene.visual_query_en)
            except Exception as exc:
                logger.warning("Busca de fotos no %s falhou na cena %d: %s", provider.name, scene.index, exc)
                continue
            for photo in photos:
                key = f"{provider.name}:{photo.clip_id}"
                if key in used_ids:
                    continue
                if not clip_matches_scene(photo, scene.visual_query_en, provider):
                    continue  # foto sem relação com a cena; tenta a próxima
                used_ids.add(key)
                suffix = Path(photo.file_url.split("?")[0]).suffix or ".jpg"
                local_path = dest / f"scene-{scene.index:02d}-{provider.name}-{photo.clip_id}{suffix}"
                try:
                    provider.download(photo, local_path)
                except Exception as exc:
                    logger.warning(
                        "Download da foto %s (%s) falhou: %s; tentando outra.",
                        photo.clip_id, provider.name, exc,
                    )
                    continue
                return ResolvedScene(
                    scene_index=scene.index,
                    clip=photo,
                    local_path=local_path,
                    source="photo",
                )
        return ResolvedScene(scene_index=scene.index)

    def manifest(self, resolved: list[ResolvedScene]) -> dict:
        """Manifesto de rastreio (V7): origem de cada clipe + custo estimado."""
        clips = [r.manifest_entry() for r in resolved]
        return {
            "clips": clips,
            "resolved_count": sum(1 for r in resolved if r.resolved),
            "total_scenes": len(resolved),
            "estimated_cost_usd": round(sum(r.estimated_cost_usd for r in resolved), 4),
        }

    def build_source_video(
        self,
        run_id: str,
        script,
        voice_duration: float,
        word_timestamps: list[dict] | None,
        ass_path: Path | None = None,
        generated_clips_dir: Path | str | None = None,
    ) -> dict | None:
        """Monta e valida o source.mp4 real de um run (V6).

        1. Plano de cenas a partir do rascunho do roteirista (ou automático)
           com os tempos reais da voz.
        2. Cascata por cena: clipe pré-gerado no Flow (``generated_clips_dir``)
           -> b-roll (Pexels/Pixabay/Wikimedia) -> geração por IA -> foto.
        3. Montagem 1080x1920 com cortes a cada 2–4 s.
        4. Validador (≥6 clipes distintos, ≥8 cortes, nenhum plano > 4 s,
           legenda na área segura).

        Devolve ``{"source_path", "plan", "manifest", "validation"}`` ou
        None quando a montagem/validação falha — o Studio cai então no
        full_avatar de emergência, com alerta no Telegram (V1/V6).
        """
        from viralpanel.broll.montage import assemble_source_video, default_source_path
        from viralpanel.broll.planner import build_scene_plan
        from viralpanel.broll.validator import validate_broll_video

        script_text = script.script_text or script.hook or ""
        metadata = dict(script.metadata_json or {})
        llm_scenes = metadata.get("scene_drafts") or (
            (metadata.get("profile") or {}).get("scenes")
        )
        plan = build_scene_plan(
            script_text, word_timestamps, voice_duration, llm_scenes=llm_scenes
        )
        metadata["scene_plan"] = plan.to_dict()
        script.metadata_json = metadata

        resolved = self.resolve_plan(plan, run_id, generated_clips_dir=generated_clips_dir)
        manifest = self.manifest(resolved)
        manifest["scene_plan"] = plan.to_dict()
        # V7: o manifesto (sem o plano aninhado) também fica no Script, para
        # a publicação gerar os créditos na descrição do post.
        metadata["broll_manifest"] = {
            "clips": manifest["clips"],
            "resolved_count": manifest["resolved_count"],
            "total_scenes": manifest["total_scenes"],
            "estimated_cost_usd": manifest["estimated_cost_usd"],
        }
        script.metadata_json = metadata
        source_path = default_source_path(run_id, self.storage)
        try:
            assemble_source_video(resolved, plan, source_path)
        except Exception as exc:
            logger.warning("Montagem do b-roll falhou no run %s: %s", run_id, exc)
            return None
        validation = validate_broll_video(
            source_path, plan=plan, manifest=manifest, ass_path=ass_path
        )
        if not validation.is_valid:
            logger.warning(
                "source.mp4 do run %s reprovado no validador: %s",
                run_id, "; ".join(validation.errors),
            )
            return None
        logger.info(
            "source.mp4 validado no run %s: %d cenas, %d clipes distintos, %.2fs",
            run_id, len(plan.scenes), validation.metrics.get("distinct_clips"),
            validation.metrics.get("duration") or 0,
        )
        return {
            "source_path": source_path,
            "plan": plan,
            "manifest": manifest,
            "validation": validation,
        }
