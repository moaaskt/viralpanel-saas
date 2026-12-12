"""Regras do tentar de novo (seção 4 do plano).

Só falha tenta de novo. Sem duplicar. Tudo registrado.

- Run falhada: cria uma NOVA execução (a run original continua no
  histórico como falha, visível) e dispara a esteira pelo Celery com
  ``existing_run_id`` da nova run e ``force=True`` — o retry explícito
  do operador ignora a trava de duplicata diária, que existe para o
  disparo automático/manual, não para um retry pedido por um humano.
  Se já existe qualquer execução em andamento, recusa (409): o worker
  é solo e a segunda execução ficaria enfileirada como "running" sem
  estar rodando.
- Publicação falhada: reenvia só aquela publicação, pela plataforma
  dela, pelo ``PublishingService`` — o mesmo caminho da publicação
  original. A trava de idempotência dele (lock + status bloqueante)
  impede duplicar; a falha original continua no histórico e a nova
  tentativa vira uma linha nova.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from viralpanel.dates import today_local
from viralpanel.idempotency import IdempotencyManager
from viralpanel.models import Asset, PipelineRun, Publication, Script
from viralpanel.publishing.service import PublishingService
from viralpanel.stale_runs import mark_stale_runs_failed

logger = logging.getLogger(__name__)

#: TTL da trava anti-duplo-clique do retry (a trava do banco — run em
#: andamento — assume a proteção depois do disparo).
RETRY_LOCK_TTL_SECONDS = 120


class RetryError(Exception):
    """Base dos erros de retry (o router traduz para HTTP)."""


class RetryNotFoundError(RetryError):
    """O item a retentar não existe."""


class RetryNotRetryableError(RetryError):
    """O item não está num estado que aceita retry (só ``failed``)."""


class RetryConflictError(RetryError):
    """Já existe uma tentativa em andamento ou o item já foi resolvido."""


class RetryDispatchError(RetryError):
    """O disparo no Celery falhou (nada foi criado)."""


def _locker_or_default(locker: IdempotencyManager | None) -> IdempotencyManager:
    return locker if locker is not None else IdempotencyManager()


def _try_acquire_lock(locker: IdempotencyManager, key: str) -> bool | None:
    """Tenta adquirir a trava anti-duplo-clique.

    Devolve True (adquirida), False (já segura por outra tentativa) ou
    None (Redis fora do ar). No último caso o retry segue sem a trava
    distribuída — a proteção do banco (run em andamento / status
    bloqueante) continua valendo — e o motivo fica no log.
    """
    try:
        return bool(
            locker.acquire_lock(key, ttl_seconds=RETRY_LOCK_TTL_SECONDS)
        )
    except Exception as exc:  # noqa: BLE001 - Redis fora não pode travar o retry
        logger.warning("Trava de retry indisponível (%s): seguindo sem ela.", exc)
        return None


def _try_release_lock(locker: IdempotencyManager, key: str) -> None:
    try:
        locker.release_lock(key)
    except Exception as exc:  # noqa: BLE001 - Redis fora não pode travar o retry
        logger.warning("Falha ao liberar trava de retry (%s).", exc)


def retry_failed_run(
    db: Session,
    run_id: str,
    origin: str,
    *,
    locker: IdempotencyManager | None = None,
) -> tuple[PipelineRun, str]:
    """Cria uma nova execução para a run falhada e a dispara no Celery.

    Devolve (nova run, task_id do Celery). A run original não é tocada.
    """
    mark_stale_runs_failed(db)
    original = db.get(PipelineRun, run_id)
    if original is None:
        raise RetryNotFoundError(f"Pipeline run {run_id} não encontrada.")
    if original.status != "failed":
        raise RetryNotRetryableError(
            f"Só runs com falha podem ser tentadas de novo "
            f"(status atual: {original.status})."
        )
    running = db.scalars(
        select(PipelineRun).where(
            PipelineRun.status == "running",
            PipelineRun.tenant_id == original.tenant_id,
        )
    ).first()
    if running is not None:
        raise RetryConflictError(
            "Já existe uma execução em andamento "
            f"({running.id[:8]}); aguarde ela terminar para tentar de novo."
        )

    active_locker = _locker_or_default(locker)
    lock_key = f"retry:run:{run_id}"
    if _try_acquire_lock(active_locker, lock_key) is False:
        raise RetryConflictError("Já existe uma tentativa de retry em andamento.")

    new_run = PipelineRun(
        stage="init",
        status="running",
        tenant_id=original.tenant_id,
        run_metadata={
            "retry_of": original.id,
            "retry_origin": origin,
            "retry_attempted_at": datetime.now(timezone.utc).isoformat(),
            "run_date": today_local().isoformat(),
        },
    )
    try:
        db.add(new_run)
        db.commit()
        db.refresh(new_run)

        from viralpanel.tasks import trigger_daily_pipeline

        task = trigger_daily_pipeline.delay(
            existing_run_id=new_run.id,
            force=True,
            tenant_id=original.tenant_id,
        )
        task_id = str(task.id)
        meta = dict(new_run.run_metadata or {})
        meta["celery_task_id"] = task_id
        new_run.run_metadata = meta
        db.commit()
    except Exception as exc:  # noqa: BLE001 - falha no disparo desfaz a run
        db.rollback()
        db.delete(new_run)
        db.commit()
        logger.exception("Falha ao disparar retry da run %s", run_id)
        raise RetryDispatchError(
            f"Falha ao disparar a nova execução no Celery: {exc}"
        ) from exc
    finally:
        _try_release_lock(active_locker, lock_key)

    logger.info(
        "Retry da run %s (origem %s): nova run %s, task %s.",
        run_id,
        origin,
        new_run.id,
        task_id,
    )
    return new_run, task_id


def retry_failed_publication(
    db: Session,
    publication_id: str,
    origin: str,
    *,
    locker: IdempotencyManager | None = None,
    publishing_service: PublishingService | None = None,
) -> Publication:
    """Reenvia a publicação falhada pela plataforma dela.

    Devolve a linha da nova tentativa (a falha original continua no
    histórico). Publica na hora, sem agendamento futuro — a trava do
    TikTok continua valendo (o publisher recusa agendamento futuro).
    """
    pub = db.get(Publication, publication_id)
    if pub is None:
        raise RetryNotFoundError(
            f"Publicação {publication_id} não encontrada."
        )
    if pub.status != "failed":
        raise RetryNotRetryableError(
            f"Só publicações com falha podem ser tentadas de novo "
            f"(status atual: {pub.status})."
        )
    asset = db.get(Asset, pub.asset_id) if pub.asset_id else None
    script = (
        db.get(Script, asset.script_id)
        if asset is not None and asset.script_id
        else None
    )
    if asset is None or script is None:
        raise RetryNotRetryableError(
            "A cadeia do vídeo (asset/script) não foi encontrada; "
            "não dá para tentar de novo."
        )
    if not Path(asset.file_path).exists():
        raise RetryNotRetryableError(
            f"Arquivo do vídeo não encontrado: {asset.file_path}."
        )

    active_locker = _locker_or_default(locker)
    lock_key = f"retry:pub:{publication_id}"
    if _try_acquire_lock(active_locker, lock_key) is False:
        raise RetryConflictError("Já existe uma tentativa de retry em andamento.")

    try:
        service = publishing_service or PublishingService()
        results = service.publish_asset(
            db, asset, script, platforms=[pub.platform]
        )
    finally:
        _try_release_lock(active_locker, lock_key)

    if not results:
        blocking = db.scalars(
            select(Publication).where(
                Publication.asset_id == asset.id,
                Publication.platform == pub.platform,
                Publication.status.in_(("published", "pending_reconciliation")),
            )
        ).first()
        if blocking is not None:
            raise RetryConflictError(
                "A publicação já foi resolvida (publicada ou aguardando "
                "reconciliação); não há o que tentar de novo."
            )
        raise RetryConflictError(
            "A publicação já está em andamento (outra tentativa segurando "
            "a trava); aguarde e recarregue a lista."
        )

    new_pub = results[0]
    logger.info(
        "Retry da publicação %s (origem %s, %s): nova tentativa %s, "
        "status %s.",
        publication_id,
        origin,
        pub.platform,
        new_pub.id,
        new_pub.status,
    )
    return new_pub
