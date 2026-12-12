import logging
from sqlalchemy.orm import Session

from viralpanel.discovery.service import StaleReservationError, fenced_update_source_in_tx
from viralpanel.media.downloader import MediaDownloader
from viralpanel.media.transcriber import AudioTranscriber, MockTranscriber
from viralpanel.media.visual_gate import (
    SourceVisualQualityError,
    SourceVisualQualityGate,
    VisualGateTechnicalError,
    cleanup_media_files,
)
from viralpanel.models import Asset, Script, SourceVideo
from viralpanel.scripting.gemini import ScriptWriter

logger = logging.getLogger(__name__)

MIN_SPEECH_WORDS = 15


class InsufficientSpeechError(RuntimeError):
    """Levantada quando o vídeo transcrito possui menos palavras faladas que o mínimo exigido."""


class ScriptingService:
    """Download -> extração de áudio -> transcrição -> portão pós-Whisper -> roteiro IA -> persistência."""

    def __init__(
        self,
        downloader: MediaDownloader,
        transcriber: AudioTranscriber,
        writer: ScriptWriter,
        min_speech_words: int = MIN_SPEECH_WORDS,
        visual_gate: SourceVisualQualityGate | None = None,
    ):
        self.downloader = downloader
        self.transcriber = transcriber
        self.writer = writer
        self.min_speech_words = min_speech_words
        self.visual_gate = visual_gate or SourceVisualQualityGate()

    def process(self, db: Session, run_id: str, source: SourceVideo) -> Script:
        expected_token = source.reservation_token
        fenced_update_source_in_tx(db, source, expected_token, status="analyzing")
        db.commit()
        try:
            video, audio = self.downloader.fetch(run_id, source.url)
            gate_result = self.visual_gate.evaluate(video)
            if gate_result.error:
                # Erro técnico do portão (ex.: OCR indisponível): fail-closed,
                # mas registra o motivo no candidato para auditoria antes de subir.
                # Status/lease ficam como estão: o candidato pode ser retomado
                # após expirar o lease, com o motivo já registrado.
                reason = gate_result.reason or "visual_gate_error"
                existing_metrics = dict(source.metrics) if isinstance(source.metrics, dict) else {}
                existing_metrics["visual_quality_gate"] = {
                    "checked_at": gate_result.checked_at,
                    "reason": reason,
                    "error": gate_result.error,
                    "metrics": gate_result.metrics,
                }
                fenced_update_source_in_tx(db, source, expected_token, metrics=existing_metrics)
                db.commit()
                raise VisualGateTechnicalError(gate_result.error)
            existing_metrics = dict(source.metrics) if isinstance(source.metrics, dict) else {}
            existing_metrics["visual_quality_gate"] = {
                "approved": gate_result.approved,
                "checked_at": gate_result.checked_at,
                "reason": gate_result.reason,
                "metrics": gate_result.metrics,
            }
            if not gate_result.approved:
                reason = gate_result.reason or "visual_quality_rejected"
                existing_metrics["visual_quality_gate"]["reason"] = reason
                fenced_update_source_in_tx(
                    db,
                    source,
                    expected_token,
                    status=f"skipped_{reason}",
                    metrics=existing_metrics,
                    reservation_token=None,
                    lease_expires_at=None,
                )
                db.commit()
                cleanup_report = cleanup_media_files([p for p in (video, audio) if p.exists()])
                if cleanup_report["errors"]:
                    logger.warning("Partial media cleanup errors for %s: %s", source.url, cleanup_report["errors"])
                raise SourceVisualQualityError(reason)

            fenced_update_source_in_tx(
                db,
                source,
                expected_token,
                metrics=existing_metrics,
            )
            db.commit()

            transcription = self.transcriber.transcribe(audio)

            # Portão Pós-Whisper: exige ao menos N palavras reais faladas (exceto se for MockTranscriber)
            words = [w for w in transcription.text.strip().split() if w.strip()]
            word_count = len(words)
            if not isinstance(self.transcriber, MockTranscriber) and word_count < self.min_speech_words:
                fenced_update_source_in_tx(
                    db,
                    source,
                    expected_token,
                    status="skipped_no_speech",
                    reservation_token=None,
                    lease_expires_at=None,
                )
                db.commit()
                if video.exists():
                    video.unlink(missing_ok=True)
                if audio.exists():
                    audio.unlink(missing_ok=True)
                msg = (
                    f"Vídeo {source.url} rejeitado: apenas {word_count} palavras faladas "
                    f"(mínimo exigido: {self.min_speech_words})"
                )
                logger.warning(msg)
                raise InsufficientSpeechError(msg)

            # Contexto complementar a partir dos metadados do vídeo fonte (título, autor, tags)
            fallback_context = ""
            if source.metrics and isinstance(source.metrics, dict):
                title = source.metrics.get("title", "")
                author = source.author or ""
                tags = " ".join(f"#{t}" for t in source.metrics.get("hashtags", []))
                fallback_context = f"Título/Descrição: {title} | Criador: @{author} | Tags: {tags}".strip()

            generated = self.writer.generate(transcription, fallback_context=fallback_context)

            last_version = max((s.version for s in source.scripts), default=0)
            metadata_json = {
                "factual_claims": [c.model_dump() for c in generated.factual_claims],
                "closing_thought": generated.closing_thought,
                "cta": generated.cta,
            }
            # V2 — rascunho do plano de cenas do roteirista (sem tempos; a
            # temporização usa a voz real, no Studio, via broll.planner).
            if getattr(generated, "scenes", None):
                metadata_json["scene_drafts"] = [s.model_dump() for s in generated.scenes]
            if getattr(generated, "profile_data", None):
                metadata_json["profile"] = generated.profile_data
            script = Script(
                source_video_id=source.id,
                transcription=transcription.model_dump_json(),
                script_text=generated.full_text,
                hook=generated.hook,
                version=last_version + 1,
                metadata_json=metadata_json,
            )
            db.add(script)
            db.flush()

            # Registra tanto o vídeo quanto o áudio como assets essenciais para a etapa de Studio (reaction 9:16)
            db.add(Asset(script_id=script.id, asset_type="source_video", file_path=str(video)))
            db.add(Asset(script_id=script.id, asset_type="source_audio", file_path=str(audio)))

            fenced_update_source_in_tx(db, source, expected_token, status="scripted")
            db.commit()
            db.refresh(script)
            return script
        except (
            InsufficientSpeechError,
            SourceVisualQualityError,
            VisualGateTechnicalError,
            StaleReservationError,
        ):
            raise
        except Exception:
            db.rollback()
            try:
                fenced_update_source_in_tx(
                    db,
                    source,
                    expected_token,
                    status="failed",
                    reservation_token=None,
                    lease_expires_at=None,
                )
                db.commit()
            except StaleReservationError:
                pass
            raise
