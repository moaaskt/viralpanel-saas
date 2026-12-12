import inspect
import logging
from pathlib import Path

from sqlalchemy.orm import Session

from viralpanel.config import get_settings
from viralpanel.idempotency import IdempotencyManager
from viralpanel.models import Asset, PipelineRun
from viralpanel.telegram.approval import (
    SUPPORTED_PLATFORMS,
    parse_approval_callback_data,
    send_approval_request,
)
from viralpanel.telegram.client import BaseTelegramClient, MockTelegramClient, TelegramClient
from viralpanel.telegram.notifier import TelegramNotifier

logger = logging.getLogger(__name__)

MAX_PROCESSED_CALLBACKS = 50
CALLBACK_LOCK_TTL_SECONDS = 86400


def _build_approval_preview(final_asset: Asset) -> str:
    """Monta o preview com fatos + fontes a partir do metadata do perfil Zunto.

    Retorna "" quando o roteiro não veio do perfil (comportamento antigo: só
    vídeo + gancho + score) ou quando os dados estão incompletos.
    """
    script = getattr(final_asset, "script", None)
    metadata = (script.metadata_json or {}) if script is not None else {}
    profile_data = metadata.get("profile") if isinstance(metadata, dict) else None
    if not isinstance(profile_data, dict):
        return ""
    try:
        from viralpanel.profiles.zunto_profile import ChannelProfile

        return ChannelProfile.approval_preview(profile_data)
    except Exception:
        logger.warning(
            "Não foi possível montar o preview de aprovação do perfil", exc_info=True
        )
        return ""


def _auto_approval_check(channel, score: float | None, broll_ok: bool | None) -> tuple[bool, str]:
    """Regras objetivas do modo automático do canal (E4).

    Aprova só quando: (1) o vídeo é animado e passou no validador do
    b-roll (``broll_ok`` — None significa "sem informação", e aí NÃO
    aprova: fail-closed); (2) o score atinge o mínimo do canal, quando
    definido. Qualquer regra reprovada cai no fluxo manual (nada publica
    sem o dono aprovar).
    """
    if broll_ok is not True:
        return False, "vídeo sem b-roll validado (fallback ou sem informação)"
    min_score = getattr(channel, "auto_min_score", None)
    if min_score is not None:
        if score is None or score < min_score:
            return False, f"score {score} abaixo do mínimo do canal ({min_score})"
    return True, ""


def _append_bounded(items: list, value, max_entries: int = MAX_PROCESSED_CALLBACKS) -> list:
    updated = [item for item in items if item != value]
    updated.append(value)
    if len(updated) > max_entries:
        updated = updated[-max_entries:]
    return updated


class SupervisionService:
    """Gerencia notificações e o fluxo de aprovação humana via Telegram."""

    def __init__(
        self,
        client: BaseTelegramClient | None = None,
        notifier: TelegramNotifier | None = None,
        supervised_mode: bool | None = None,
        authorized_chat_id: str | None = None,
        locker: IdempotencyManager | None = None,
    ):
        settings = get_settings()
        if client is not None:
            self.client = client
        elif settings.pipeline_mock_mode:
            self.client = MockTelegramClient()
        else:
            if not settings.telegram_bot_token:
                raise ValueError("TELEGRAM_BOT_TOKEN is required when PIPELINE_MOCK_MODE=false")
            self.client = TelegramClient(
                bot_token=settings.telegram_bot_token,
                default_chat_id=settings.telegram_chat_id,
            )
        self.notifier = notifier or TelegramNotifier(client=self.client)
        self.supervised_mode = (
            settings.telegram_supervised_mode if supervised_mode is None else supervised_mode
        )
        self._authorized_chat_id = authorized_chat_id
        self._locker = locker

    def _get_locker(self, locker: IdempotencyManager | None = None) -> IdempotencyManager:
        if locker is not None:
            return locker
        if self._locker is None:
            self._locker = IdempotencyManager()
        return self._locker

    def _verify_authorized_chat_id(self, chat_id: str | int | None) -> str:
        configured = (
            self._authorized_chat_id
            if self._authorized_chat_id is not None
            else get_settings().telegram_chat_id
        )
        if configured is None or not str(configured).strip():
            raise PermissionError("TELEGRAM_CHAT_ID não configurado (fail-closed).")
        if chat_id is None or not str(chat_id).strip():
            raise PermissionError("chat_id ausente no callback do Telegram (fail-closed).")
        normalized_chat = str(chat_id).strip()
        normalized_expected = str(configured).strip()
        if normalized_chat != normalized_expected:
            raise PermissionError("chat_id não autorizado para operações no Telegram.")
        return normalized_chat

    def handle_post_production(
        self,
        db: Session,
        run: PipelineRun,
        final_asset: Asset,
        hook: str = "",
        score: float | None = None,
        channel=None,
        broll_ok: bool | None = None,
    ) -> str:
        """Retorna o status de aprovação ('awaiting_approval' ou 'approved').

        E4: ``channel`` com ``approval_mode == "auto"`` aprova sozinho
        quando as regras objetivas passam (vídeo animado validado +
        score mínimo); se alguma regra reprovar, cai no fluxo manual.
        ``channel.telegram_chat_id`` (modo manual) recebe o pedido no
        chat do dono do canal, em vez do chat global.
        """
        meta = dict(run.run_metadata or {})
        meta.setdefault("final_asset_id", final_asset.id)
        if not self.supervised_mode:
            meta["approval_status"] = "approved"
            meta["approved_asset_id"] = final_asset.id
            run.run_metadata = meta
            if final_asset.script and final_asset.script.source_video:
                final_asset.script.source_video.status = "approved"
            try:
                db.commit()
            except Exception:
                db.rollback()
                raise
            self.notifier.notify_stage_completed(
                run.id, "supervision", {"mode": "auto", "approval_status": "approved"}
            )
            return "approved"

        if channel is not None and getattr(channel, "approval_mode", "manual") == "auto":
            auto_ok, auto_reason = _auto_approval_check(channel, score, broll_ok)
            meta["approval_mode"] = "auto"
            if auto_ok:
                meta["approval_status"] = "approved"
                meta["approved_asset_id"] = final_asset.id
                meta["auto_approval"] = {"score": score, "broll_ok": broll_ok}
                run.run_metadata = meta
                if final_asset.script and final_asset.script.source_video:
                    final_asset.script.source_video.status = "approved"
                try:
                    db.commit()
                except Exception:
                    db.rollback()
                    raise
                self.notifier.notify_stage_completed(
                    run.id,
                    "supervision",
                    {"mode": "auto", "channel_id": channel.id, "approval_status": "approved"},
                )
                return "approved"
            meta["auto_approval_denied"] = auto_reason
            logger.info(
                "Canal %s em modo auto, mas regras reprovaram (%s); "
                "pedido manual no Telegram.",
                channel.id, auto_reason,
            )

        send_approval_request(
            client=self.client,
            run_id=run.id,
            video_path=Path(final_asset.file_path),
            hook=hook,
            score=score,
            preview=_build_approval_preview(final_asset),
            chat_id=getattr(channel, "telegram_chat_id", None) if channel else None,
        )
        meta["approval_status"] = "awaiting_approval"
        run.run_metadata = meta
        if final_asset.script and final_asset.script.source_video:
            final_asset.script.source_video.status = "awaiting_approval"
        try:
            db.commit()
        except Exception:
            db.rollback()
            raise
        return "awaiting_approval"

    @staticmethod
    def _dispatch_publish_asset(
        publishing_service,
        db: Session,
        asset: Asset,
        platforms: list[str] | None,
    ) -> None:
        sig = inspect.signature(publishing_service.publish_asset)
        params = sig.parameters
        accepts_var_kw = any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
        )
        kwargs: dict = {
            "db": db,
            "asset": asset,
            "script": asset.script,
        }
        if "platforms" in params or accepts_var_kw:
            kwargs["platforms"] = platforms
        publishing_service.publish_asset(**kwargs)

    def process_callback(
        self,
        db: Session,
        callback_data: str,
        callback_query_id: str | None = None,
        publishing_service=None,
        chat_id: str | int | None = None,
        update_id: int | str | None = None,
        expected_asset_id: str | None = None,
        locker: IdempotencyManager | None = None,
    ) -> str:
        """Processa clique humano nos botões de aprovação/rejeição do Telegram."""
        self._verify_authorized_chat_id(chat_id)
        parsed = parse_approval_callback_data(callback_data)
        action = parsed.action
        run_id = parsed.run_id
        platform = parsed.platform

        run = db.get(PipelineRun, run_id)
        if run is None:
            raise ValueError(f"PipelineRun não encontrado: {run_id}")

        meta = dict(run.run_metadata or {})
        processed_callbacks = list(meta.get("processed_callbacks") or [])
        processed_updates = list(meta.get("processed_update_ids") or [])

        if update_id is not None and not callback_query_id:
            callback_key = str(update_id)
        elif callback_query_id:
            callback_key = str(callback_query_id)
        else:
            callback_key = f"{run_id}:{callback_data}"

        if callback_key in processed_callbacks or (
            update_id is not None and str(update_id) in processed_updates
        ):
            if callback_query_id:
                self.client.answer_callback_query(
                    callback_query_id, text="Callback já processado anteriormente."
                )
            return "duplicate"

        active_locker = self._get_locker(locker)
        lock_name = f"tg:cb:{callback_key}"
        if not active_locker.acquire_lock(lock_name, ttl_seconds=CALLBACK_LOCK_TTL_SECONDS):
            if callback_query_id:
                self.client.answer_callback_query(
                    callback_query_id, text="Callback já em processamento ou processado."
                )
            return "duplicate"

        if update_id is not None and str(update_id) != callback_key:
            update_lock_name = f"tg:cb:upd:{update_id}"
            if not active_locker.acquire_lock(
                update_lock_name, ttl_seconds=CALLBACK_LOCK_TTL_SECONDS
            ):
                active_locker.release_lock(lock_name)
                if callback_query_id:
                    self.client.answer_callback_query(
                        callback_query_id, text="Update já processado anteriormente."
                    )
                return "duplicate"
        else:
            update_lock_name = None

        try:
            final_asset_id = meta.get("final_asset_id")
            asset: Asset | None = db.get(Asset, final_asset_id) if final_asset_id else None
            source_video = (
                asset.script.source_video if asset and asset.script else None
            )

            current_status = meta.get("approval_status")
            approved_platforms = list(meta.get("approved_platforms") or [])
            approved_all = bool(meta.get("approved_all", False))

            # Precedência: uma vez rejeitado, nenhum approve_* subsequente pode publicar
            if current_status == "rejected" or (
                source_video is not None and source_video.status == "rejected"
            ):
                meta["processed_callbacks"] = _append_bounded(processed_callbacks, callback_key)
                if update_id is not None:
                    meta["processed_update_ids"] = _append_bounded(
                        processed_updates, str(update_id)
                    )
                run.run_metadata = meta
                db.commit()
                if callback_query_id:
                    self.client.answer_callback_query(
                        callback_query_id,
                        text="Operação ignorada: este vídeo já foi rejeitado. ❌",
                    )
                return "ignored"

            if action == "reject":
                if current_status == "approved" or approved_platforms or approved_all:
                    meta["processed_callbacks"] = _append_bounded(
                        processed_callbacks, callback_key
                    )
                    if update_id is not None:
                        meta["processed_update_ids"] = _append_bounded(
                            processed_updates, str(update_id)
                        )
                    run.run_metadata = meta
                    db.commit()
                    if callback_query_id:
                        self.client.answer_callback_query(
                            callback_query_id,
                            text="Operação ignorada: este vídeo já foi aprovado. ✅",
                        )
                    return "ignored"

                meta["approval_status"] = "rejected"
                meta["processed_callbacks"] = _append_bounded(processed_callbacks, callback_key)
                if update_id is not None:
                    meta["processed_update_ids"] = _append_bounded(
                        processed_updates, str(update_id)
                    )
                run.run_metadata = meta
                if source_video is not None:
                    source_video.status = "rejected"
                db.commit()
                if callback_query_id:
                    self.client.answer_callback_query(
                        callback_query_id, text="Vídeo rejeitado. ❌"
                    )
                self.notifier.notify_stage_completed(
                    run_id, "supervision_decision", {"decision": "rejected"}
                )
                return "rejected"

            # Ações de aprovação (approve_all / approve_platform): validar vínculo estrito com final_asset_id
            if not final_asset_id:
                raise ValueError(
                    f"PipelineRun {run_id} não possui final_asset_id vinculado para aprovação."
                )
            if expected_asset_id is not None and str(expected_asset_id) != str(final_asset_id):
                raise ValueError(
                    f"Asset {expected_asset_id} não corresponde ao final_asset_id {final_asset_id} do run {run_id}."
                )
            existing_bound_asset = meta.get("approved_asset_id")
            if existing_bound_asset and str(existing_bound_asset) != str(final_asset_id):
                raise ValueError(
                    f"Conflito de vínculo de asset no run {run_id}: {existing_bound_asset} != {final_asset_id}."
                )
            if asset is None or str(asset.id) != str(final_asset_id):
                raise ValueError(f"Asset final vinculado não encontrado: {final_asset_id}")
            if asset.status == "purged":
                raise ValueError(f"Asset {final_asset_id} já foi purgado e não pode ser publicado.")

            # Verificar se a plataforma ou aprovação global já foi consolidada anteriormente
            if action == "approve_platform" and platform is not None:
                if approved_all or platform in approved_platforms:
                    meta["processed_callbacks"] = _append_bounded(
                        processed_callbacks, callback_key
                    )
                    if update_id is not None:
                        meta["processed_update_ids"] = _append_bounded(
                            processed_updates, str(update_id)
                        )
                    run.run_metadata = meta
                    db.commit()
                    if callback_query_id:
                        self.client.answer_callback_query(
                            callback_query_id,
                            text=f"Plataforma {platform} já aprovada anteriormente. ✅",
                        )
                    return "ignored"
                target_platforms: list[str] | None = [platform]
                updated_platforms = _append_bounded(
                    approved_platforms, platform, max_entries=len(SUPPORTED_PLATFORMS)
                )
                is_all_now = set(updated_platforms) >= set(SUPPORTED_PLATFORMS)
            else:
                if approved_all or set(approved_platforms) >= set(SUPPORTED_PLATFORMS):
                    meta["processed_callbacks"] = _append_bounded(
                        processed_callbacks, callback_key
                    )
                    if update_id is not None:
                        meta["processed_update_ids"] = _append_bounded(
                            processed_updates, str(update_id)
                        )
                    run.run_metadata = meta
                    db.commit()
                    if callback_query_id:
                        self.client.answer_callback_query(
                            callback_query_id,
                            text="Vídeo já aprovado em todas as plataformas. ✅",
                        )
                    return "ignored"
                if approved_platforms:
                    target_platforms = [
                        p for p in SUPPORTED_PLATFORMS if p not in approved_platforms
                    ]
                else:
                    target_platforms = None
                updated_platforms = list(SUPPORTED_PLATFORMS)
                is_all_now = True

            meta["approval_status"] = "approved"
            meta["approved_asset_id"] = asset.id
            meta["approved_platforms"] = updated_platforms
            meta["approved_all"] = is_all_now
            meta["processed_callbacks"] = _append_bounded(processed_callbacks, callback_key)
            if update_id is not None:
                meta["processed_update_ids"] = _append_bounded(
                    processed_updates, str(update_id)
                )
            run.run_metadata = meta
            if source_video is not None:
                source_video.status = "approved"

            if publishing_service and asset.script:
                self._dispatch_publish_asset(
                    publishing_service=publishing_service,
                    db=db,
                    asset=asset,
                    platforms=target_platforms,
                )

            db.commit()

            if callback_query_id:
                if action == "approve_platform" and platform:
                    label = f"Vídeo aprovado para {platform.capitalize()}! ✅"
                else:
                    label = "Vídeo aprovado para publicação em todas as redes! ✅"
                self.client.answer_callback_query(callback_query_id, text=label)

            self.notifier.notify_stage_completed(
                run_id,
                "supervision_decision",
                {
                    "decision": "approved",
                    "asset_id": asset.id,
                    "platforms": target_platforms or list(SUPPORTED_PLATFORMS),
                },
            )
            return "approved"
        except Exception:
            db.rollback()
            active_locker.release_lock(lock_name)
            if update_lock_name:
                active_locker.release_lock(update_lock_name)
            raise

    def process_telegram_update(
        self,
        db: Session,
        update: dict,
        publishing_service=None,
        locker: IdempotencyManager | None = None,
    ) -> dict:
        """Processa um objeto Update oficial da Telegram Bot API (webhook ou getUpdates)."""
        if not isinstance(update, dict):
            raise ValueError("Payload de Update do Telegram inválido.")

        update_id = update.get("update_id")
        callback_query = update.get("callback_query")
        if callback_query is None:
            msg = update.get("message") or update.get("edited_message") or {}
            msg_chat_id = (msg.get("chat") or {}).get("id")
            if msg_chat_id is not None:
                self._verify_authorized_chat_id(msg_chat_id)
            else:
                # Garante fail-closed caso TELEGRAM_CHAT_ID nem esteja configurado
                configured = (
                    self._authorized_chat_id
                    if self._authorized_chat_id is not None
                    else get_settings().telegram_chat_id
                )
                if configured is None or not str(configured).strip():
                    raise PermissionError("TELEGRAM_CHAT_ID não configurado (fail-closed).")
            return {
                "ok": True,
                "status": "ignored",
                "reason": "no_callback_query",
                "update_id": update_id,
            }

        if not isinstance(callback_query, dict):
            raise ValueError("Campo callback_query inválido no Update do Telegram.")

        message = callback_query.get("message") or {}
        chat = message.get("chat") or {}
        chat_id = chat.get("id")
        self._verify_authorized_chat_id(chat_id)

        callback_data = callback_query.get("data")
        if not callback_data or not isinstance(callback_data, str):
            raise ValueError("callback_query.data ausente ou inválido.")

        callback_query_id = callback_query.get("id")
        decision = self.process_callback(
            db=db,
            callback_data=callback_data,
            callback_query_id=str(callback_query_id) if callback_query_id is not None else None,
            publishing_service=publishing_service,
            chat_id=chat_id,
            update_id=update_id,
            locker=locker,
        )
        return {
            "ok": True,
            "status": decision,
            "update_id": update_id,
            "callback_query_id": callback_query_id,
        }

