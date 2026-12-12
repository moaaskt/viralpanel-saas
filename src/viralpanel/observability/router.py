"""Endpoints de observabilidade (somente leitura + retry).

Rotas finas: validam a entrada, chamam o service/retry e devolvem o
schema. Nenhuma regra de negócio aqui. O ``GET /api/health`` atual
continua existindo e respondendo igual.
"""

from __future__ import annotations

import redis
from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from viralpanel.api.auth import get_current_user, require_owner
from viralpanel.api.schemas import PublicationSchema
from viralpanel.celery_app import celery_app
from viralpanel.config import get_settings
from viralpanel.database import get_db_session
from viralpanel.observability.pagination import (
    TOTAL_COUNT_HEADER,
    list_query_params,
)
from viralpanel.observability.providers import (
    BeatProbe,
    CeleryInspector,
    CeleryProbe,
    DatabaseProbe,
    QueueProbe,
    RedisProbe,
    StorageProbe,
)
from viralpanel.observability.retry import (
    RetryConflictError,
    RetryDispatchError,
    RetryNotFoundError,
    RetryNotRetryableError,
    retry_failed_publication,
    retry_failed_run,
)
from viralpanel.models import PipelineRun, Publication, User
from viralpanel.observability.schemas import (
    OverviewSchema,
    QueueSchema,
    RetryRunResponse,
    WorkersSchema,
)
from viralpanel.observability.service import (
    ObservabilityService,
    enrich_publication,
)
from viralpanel.stale_runs import mark_stale_runs_failed

router = APIRouter()

#: Origens registradas nas tentativas de retry (qual tela pediu).
RETRY_ORIGIN_QUERY_PARAM = Query(
    default="observability",
    description="Origem da tentativa (pipeline, publications, observability).",
)

FAILURE_SORTS = {
    "occurred_at": (),
    "kind": (),
}


def _build_service(db: Session) -> ObservabilityService:
    """Monta o service com os probes reais da máquina que serve a API."""
    settings = get_settings()
    redis_client = redis.Redis.from_url(
        settings.redis_url, socket_connect_timeout=1.0, socket_timeout=1.0
    )
    broker_client = redis.Redis.from_url(
        settings.celery_broker_url,
        socket_connect_timeout=1.0,
        socket_timeout=1.0,
    )
    inspector = CeleryInspector(celery_app)
    queue_name = getattr(celery_app.conf, "task_default_queue", None) or "celery"
    return ObservabilityService(
        probes=[
            DatabaseProbe(db),
            RedisProbe(redis_client),
            CeleryProbe(inspector),
            BeatProbe(db, timezone_name=settings.timezone),
            StorageProbe(settings.storage_dir),
        ],
        inspector=inspector,
        queue_probe=QueueProbe(broker_client, queue_name=queue_name),
    )


def _translate_retry_error(exc: Exception) -> HTTPException:
    if isinstance(exc, RetryNotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, (RetryNotRetryableError, RetryConflictError)):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, RetryDispatchError):
        return HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)
        )
    return HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)
    )


@router.get("/observability/overview", response_model=OverviewSchema)
def get_overview(
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),
) -> OverviewSchema:
    """Retrato geral: saúde por componente, fila e última run (do tenant — M3)."""
    mark_stale_runs_failed(db, tenant_id=user.tenant_id)
    return _build_service(db).get_overview(db, tenant_id=user.tenant_id)


@router.get("/observability/queue", response_model=QueueSchema)
def get_queue(db: Session = Depends(get_db_session)) -> QueueSchema:
    """Detalhe da fila: aguardando, ativas, reservadas e agendadas."""
    return _build_service(db).get_queue()


@router.get("/observability/workers", response_model=WorkersSchema)
def get_workers(db: Session = Depends(get_db_session)) -> WorkersSchema:
    """Workers que responderam, com filas e tarefas em execução."""
    return _build_service(db).get_workers()


@router.get("/observability/failures")
def get_failures(
    response: Response,
    page: int | None = Query(default=None, ge=1),
    page_size: int | None = Query(default=None, ge=1, le=100),
    sort_by: str | None = Query(default=None),
    sort_dir: str = Query(default="desc"),
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),
):
    """Últimas runs e publicações com falha, paginado e ordenável (do tenant — M3).

    O total vai no header ``X-Total-Count`` (mesmo padrão das outras
    listas). Publicação não guarda o motivo da falha (só o status) —
    ``error_message`` sai vazio nesses itens.
    """
    mark_stale_runs_failed(db, tenant_id=user.tenant_id)
    list_query = list_query_params(
        page=page,
        page_size=page_size,
        sort_by=sort_by,
        sort_dir=sort_dir,
        allowed_sorts=FAILURE_SORTS,
        default_sort="occurred_at",
    )
    items, total = _build_service(db).get_failures(
        db, list_query, tenant_id=user.tenant_id
    )
    response.headers[TOTAL_COUNT_HEADER] = str(total)
    return items


@router.post(
    "/runs/{run_id}/retry",
    response_model=RetryRunResponse,
    dependencies=[Depends(require_owner)],
)
def retry_run(
    run_id: str,
    origin: str = RETRY_ORIGIN_QUERY_PARAM,
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),
) -> RetryRunResponse:
    """Tenta de novo uma run falhada (nova execução, do zero).

    Só aceita run com status ``failed``. Recusa se já existe uma
    execução em andamento. A run original continua no histórico.
    Run de outro tenant responde 404 (M3).
    """
    run = db.get(PipelineRun, run_id)
    if run is None or run.tenant_id != user.tenant_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Run {run_id} não encontrada.",
        )
    try:
        new_run, task_id = retry_failed_run(db, run_id, origin)
    except Exception as exc:  # noqa: BLE001 - tradução p/ HTTP
        raise _translate_retry_error(exc) from exc
    return RetryRunResponse(
        run_id=new_run.id,
        task_id=task_id,
        retry_of=run_id,
        message=(
            "Nova execução disparada na fila Celery "
            f"(run {new_run.id[:8]})."
        ),
    )


@router.post(
    "/publications/{publication_id}/retry",
    response_model=PublicationSchema,
    dependencies=[Depends(require_owner)],
)
def retry_publication(
    publication_id: str,
    origin: str = RETRY_ORIGIN_QUERY_PARAM,
    db: Session = Depends(get_db_session),
    user: User = Depends(get_current_user),
) -> PublicationSchema:
    """Tenta de novo uma publicação falhada, pela plataforma dela.

    Só aceita publicação com status ``failed``. Publica na hora, sem
    agendamento futuro. A falha original continua no histórico.
    Publicação de outro tenant responde 404 (M3).
    """
    pub = db.get(Publication, publication_id)
    if pub is None or pub.tenant_id != user.tenant_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Publicação {publication_id} não encontrada.",
        )
    try:
        new_pub = retry_failed_publication(db, publication_id, origin)
    except Exception as exc:  # noqa: BLE001 - tradução p/ HTTP
        raise _translate_retry_error(exc) from exc
    return enrich_publication(db, new_pub)
