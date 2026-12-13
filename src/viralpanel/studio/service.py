"""Orquestra Voz -> Avatar -> Legendas -> Renderização 9:16 e salva os Assets no banco.

V1 — DIAGNÓSTICO: por que o vídeo final saía estático (Fase 1B)
----------------------------------------------------------------
O layout ``reaction`` precisa de um vídeo-fonte real em
``storage/runs/<run>/source/source.mp4``. Quando ele não existe, o estúdio
caía no ``full_avatar`` — e o próprio renderer documenta esse layout como
"nenhum frame do vídeo-fonte entra": fundo preto da marca, mascote no centro
e legenda por cima. Resultado: mascote parado, zero cenas.

Por que o vídeo-fonte não existia:

1. O vídeo garimpado é descartado quando tem marca d'água ou legenda
   embutida (portão visual em ``scripting/service.py``), e a recriação da
   cena não tinha provedor — não havia nada que produzisse cenas novas.
2. Sem fonte e sem fallback, ``_ensure_source_video`` ainda fabricava um
   quadro cinza de 360x640 como placeholder — um único quadro parado
   esticado pela duração da narração (ver o aviso no método).
3. O roteiro já trazia um campo ``scene`` por fato
   (``facts[].scene``, prompt ``zunto_scriptwriter.md``), mas nada
   transformava essa descrição em imagem ou vídeo.

A correção é a cascata do pacote ``viralpanel.broll`` (Fase 1B, V2–V7):
plano de cenas a partir do roteiro + voz -> banco de vídeos gratuito
(Pexels, Pixabay de reserva) -> geração por IA só com orçamento (padrão
zero) -> foto com movimento (zoompan, nunca quadro parado) -> montagem
1080x1920 que vira o ``source.mp4`` real que o ``reaction`` já espera.
O ``full_avatar`` fica só como emergência e dispara alerta no Telegram
(``TelegramNotifier.notify_full_avatar_fallback``) — nunca silencioso.
"""
import logging
import shutil
import subprocess
from pathlib import Path

from sqlalchemy.orm import Session

from viralpanel.branding import SafeZones9x16
from viralpanel.discovery.service import fenced_update_source_in_tx
from viralpanel.models import Asset, Script
from viralpanel.niches import Niche, avatar_for_niche, legenda_for_niche
from viralpanel.storage import StorageManager
from viralpanel.studio.avatar import AvatarConfig, BaseAvatarAnimator
from viralpanel.studio.renderer import (
    ReactionCompositionSpec,
    ReactionVideoRenderer,
    StudioRenderRequest,
    has_video_stream,
)
from viralpanel.studio.subtitles import SubtitleJobConfig, generate_subtitles
from viralpanel.studio.voice import BaseVoiceSynthesizer, load_and_validate_word_timestamps
from viralpanel.telegram.notifier import TelegramNotifier

logger = logging.getLogger(__name__)


class StudioService:
    """Orquestra Voz -> Avatar -> Legendas -> Renderização 9:16 e salva os Assets no banco."""

    def __init__(
        self,
        voice_synthesizer: BaseVoiceSynthesizer,
        avatar_animator: BaseAvatarAnimator,
        renderer: ReactionVideoRenderer | None = None,
        storage: StorageManager | None = None,
        avatar_config: AvatarConfig | None = None,
        composition: ReactionCompositionSpec | None = None,
        layout: str = "reaction",
        layout_fallback: str | None = None,
        highlight_color: str | None = None,
        niche: Niche | None = None,
        notifier: TelegramNotifier | None = None,
        broll_service: object | None = None,
        generated_clips_dir=None,
    ):
        """``niche`` (B2) liga avatar e legenda do nicho à esteira: o avatar
        (tamanho, posição, borda) e a legenda (fonte, tamanho, cores,
        posição) do nicho passam a valer na renderização. Sem nicho, vale
        o padrão do Zunto (fallback em ``niches.py``)."""
        if layout not in ("reaction", "full_avatar"):
            raise ValueError(f"Layout de renderização desconhecido: {layout!r}")
        if layout_fallback is not None and layout_fallback not in ("reaction", "full_avatar"):
            raise ValueError(f"Layout de fallback desconhecido: {layout_fallback!r}")
        self.voice_synthesizer = voice_synthesizer
        self.avatar_animator = avatar_animator
        self.renderer = renderer or ReactionVideoRenderer()
        self.storage = storage or StorageManager()
        self.niche = niche
        # B2: avatar e legenda do nicho (fallback do Zunto quando sem nicho).
        self.niche_avatar = avatar_for_niche(niche)
        self.niche_legenda = legenda_for_niche(niche)
        if avatar_config is not None:
            self.avatar_config = avatar_config
        elif niche is not None:
            self.avatar_config = AvatarConfig(
                avatar_image_path=self.niche_avatar.imagem,
                **self.niche_avatar.to_avatar_kwargs(),
            )
        else:
            self.avatar_config = getattr(avatar_animator, "config", None)
        if niche is not None and hasattr(avatar_animator, "config"):
            # O animador lê tamanho/borda do próprio config na geração do
            # vídeo do avatar; sem isso a borda do nicho não apareceria.
            avatar_animator.config = self.avatar_config
        self.composition = composition or ReactionCompositionSpec()
        self.layout = layout
        self.layout_fallback = layout_fallback
        # Cor da legenda do nicho (#FFD400 no Zunto, padrão do Zunto).
        self.highlight_color = highlight_color or (
            niche.cor_da_legenda if niche is not None else "#FFD400"
        )
        # V1/V6: sem notifier, o fallback full_avatar fica só no log.
        self.notifier = notifier
        # V6: serviço de b-roll (viralpanel.broll) que monta o source.mp4 real
        # a partir do plano de cenas. None = comportamento legado (sem cenas).
        self.broll_service = broll_service
        # Clipes pré-gerados no Google Flow (custo zero): repassado ao
        # build_source_video; None = sem clipes gerados.
        self.generated_clips_dir = generated_clips_dir
        # Último manifesto/plan do b-roll produzido (V7): o pipeline grava
        # em run_metadata (mesmo padrão de voice.last_word_timestamps).
        self.last_broll_manifest: dict | None = None
        self.last_scene_plan: dict | None = None

    def _find_source_video(self, run_id: str) -> Path | None:
        """Vídeo-fonte real do run, se existir com stream de vídeo; None caso contrário."""
        source_dir = self.storage._safe(self.storage.get_run_dir(run_id).parent / "source")
        video_path = source_dir / "source.mp4"
        if video_path.exists() and has_video_stream(video_path):
            return video_path
        return None

    def _ensure_source_video(self, run_id: str, duration: float = 2.0) -> Path:
        """Garante um source.mp4 (legado, V1).

        AVISO (V1): quando não há vídeo-fonte real, este método fabrica um
        quadro cinza estático de 360x640 — UM único quadro parado esticado
        pela duração da narração. É exatamente o defeito que a Fase 1B
        corrige: o caminho de produção deve montar o source.mp4 real com o
        pacote ``viralpanel.broll`` (V6) antes de chegar aqui. Este método
        só existe para não quebrar chamadores legados/testes sem b-roll.
        """
        source_dir = self.storage._safe(self.storage.get_run_dir(run_id).parent / "source")
        source_dir.mkdir(parents=True, exist_ok=True)
        video_path = source_dir / "source.mp4"
        if video_path.exists() and has_video_stream(video_path):
            return video_path

        logger.warning(
            "V1: fabricando placeholder ESTÁTICO de source.mp4 para o run %s "
            "(quadro cinza 360x640, sem cenas). O vídeo final ficará parado; "
            "o caminho de produção deve usar viralpanel.broll (V6).",
            run_id,
        )

        if shutil.which("ffmpeg"):
            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    f"color=c=#334155:s=360x640:r=24:d={duration}",
                    "-f",
                    "lavfi",
                    "-i",
                    f"sine=frequency=220:duration={duration}",
                    "-shortest",
                    "-c:v",
                    "libx264",
                    "-pix_fmt",
                    "yuv420p",
                    "-c:a",
                    "aac",
                    str(video_path),
                ],
                check=True,
                capture_output=True,
                timeout=60,
            )
        else:
            video_path.write_bytes(b"MOCKSOURCEVIDEO")
        return video_path

    def produce(self, db: Session, run_id: str, script: Script) -> Asset:
        assets_dir = self.storage.get_run_dir(run_id)
        script_text = script.script_text or script.hook or "Conteúdo de desenvolvimento pessoal."

        try:
            # 1. Síntese de Voz (XTTS / Mock)
            voice_path = assets_dir / "narration.wav"
            voice_path, voice_duration = self.voice_synthesizer.synthesize(script_text, voice_path)
            db.add(
                Asset(
                    script_id=script.id,
                    asset_type="audio",
                    file_path=str(voice_path),
                    duration_seconds=voice_duration,
                )
            )
            db.flush()

            # 2. Animação do Avatar sincronizado
            avatar_path = assets_dir / "avatar.mp4"
            avatar_path, avatar_duration = self.avatar_animator.generate_avatar_video(voice_path, avatar_path)
            db.add(
                Asset(
                    script_id=script.id,
                    asset_type="avatar",
                    file_path=str(avatar_path),
                    duration_seconds=avatar_duration,
                )
            )
            db.flush()

            # 3. Legendas ASS sincronizadas (Active Word Highlight quando timestamps disponíveis)
            word_timestamps = getattr(self.voice_synthesizer, "last_word_timestamps", None) or None
            if word_timestamps is None:
                word_timestamps = load_and_validate_word_timestamps(
                    voice_path.with_suffix(".words.json"),
                    expected_text=script_text,
                    expected_duration=voice_duration,
                    expected_audio_path=voice_path,
                )

            subtitles_path = assets_dir / "captions.ass"
            # B2: fonte, tamanho e posição da legenda vêm do nicho; as
            # margens ASS vêm de NicheLegenda.ass_margins(). Padrão 12/12:
            # o texto é TODO na cor do nicho (cor_da_legenda) — sem caixa
            # preta e sem palavra-chave de cor diferente. cor_texto/
            # cor_fundo do nicho são legado do v8 e não afetam o render.
            margin_l, margin_r, margin_v = self.niche_legenda.ass_margins()
            job_config = SubtitleJobConfig(
                script_text=script_text,
                total_duration=voice_duration,
                output_path=subtitles_path,
                font_size=self.niche_legenda.tamanho,
                font_name=self.niche_legenda.fonte,
                margin_l=margin_l,
                margin_r=margin_r,
                margin_v=margin_v,
                text_color=self.highlight_color,
                background_color=self.niche_legenda.cor_fundo,
                timing_mode="word_timestamp_aligned" if word_timestamps else "proportional_character_estimate",
                word_timestamps=word_timestamps,
                highlight_color=self.highlight_color,
            )
            generate_subtitles(job_config)

            # 3b. B-roll animado (V6): monta o source.mp4 real a partir do
            # plano de cenas, com os tempos reais da voz. Sem b-roll (ou com
            # o vídeo reprovado no validador), cai no full_avatar de
            # emergência com alerta no Telegram (V1).
            self.last_broll_manifest = None
            self.last_scene_plan = None
            if self.broll_service is not None:
                try:
                    broll_result = self.broll_service.build_source_video(
                        run_id,
                        script,
                        voice_duration,
                        word_timestamps,
                        ass_path=subtitles_path,
                        generated_clips_dir=self.generated_clips_dir,
                    )
                except Exception as exc:
                    logger.warning("B-roll falhou no run %s: %s", run_id, exc)
                    broll_result = None
                if broll_result is not None:
                    self.last_broll_manifest = broll_result["manifest"]
                    self.last_scene_plan = broll_result["plan"].to_dict()

            # 4. Composição 9:16 via FFmpeg (layout do perfil: reaction; full_avatar só sem cenas)
            source_video_path = self._find_source_video(run_id)
            effective_layout = self.layout
            if (
                effective_layout == "reaction"
                and source_video_path is None
                and self.layout_fallback
            ):
                # V1/V6: full_avatar é EMERGÊNCIA — nunca silencioso.
                reason = (
                    "sem vídeo-fonte real (source.mp4 ausente) e sem b-roll; "
                    "o layout reaction precisa de cenas"
                )
                logger.warning(
                    "Sem vídeo-fonte real para o layout reaction; usando fallback %s",
                    self.layout_fallback,
                )
                if self.notifier is not None:
                    self.notifier.notify_full_avatar_fallback(run_id, reason)
                effective_layout = self.layout_fallback
            if source_video_path is None and effective_layout == "reaction":
                source_video_path = self._ensure_source_video(run_id, duration=max(voice_duration, 2.0))
            if source_video_path is None:
                # full_avatar não lê o vídeo-fonte; passa o caminho esperado mesmo assim.
                source_video_path = (
                    self.storage._safe(self.storage.get_run_dir(run_id).parent / "source")
                    / "source.mp4"
                )
            final_video_path = assets_dir / "final_reaction_9x16.mp4"
            render_request = StudioRenderRequest(
                run_id=run_id,
                source_video_path=source_video_path,
                avatar_video_path=avatar_path,
                voice_audio_path=voice_path,
                ass_subtitle_path=subtitles_path,
                output_path=final_video_path,
                voice_duration=voice_duration,
                avatar_config=self.avatar_config,
                composition=self.composition,
                layout=effective_layout,
                # PADRÃO DO ZUNTO: SEM caixa de gancho no topo e
                # SEM CTA duplicado no topo — o gancho é o primeiro cartão da
                # legenda e o CTA é o cartão final da legenda. O overlay de
                # gancho/CTA continua disponível via render explícito
                # (StudioRenderRequest com hook_text/cta_text), mas o caminho
                # padrão de produção nunca o emite.
                hook_text=None,
                cta_text=None,
            )

            if hasattr(self.renderer, "render_from_request"):
                final_video_path, final_duration = self.renderer.render_from_request(render_request)
            else:
                final_video_path, final_duration = self.renderer.render(
                    source_video_path=source_video_path,
                    avatar_video_path=avatar_path,
                    voice_audio_path=voice_path,
                    ass_subtitle_path=subtitles_path,
                    output_path=final_video_path,
                )

            final_asset = Asset(
                script_id=script.id,
                asset_type="final_video",
                file_path=str(final_video_path),
                duration_seconds=final_duration,
            )
            db.add(final_asset)
            if script.source_video is not None:
                fenced_update_source_in_tx(
                    db,
                    script.source_video,
                    script.source_video.reservation_token,
                    status="produced",
                    reservation_token=None,
                    lease_expires_at=None,
                )
            db.commit()
            db.refresh(final_asset)
            return final_asset
        except Exception:
            db.rollback()
            raise

