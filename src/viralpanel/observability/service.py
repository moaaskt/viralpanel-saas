"""Agregação dos sinais de observabilidade (somente leitura).

O service junta os probes e as tabelas que já existem num retrato só.
Sem regra de tela aqui. Cada método é defensivo: se uma fonte falhar,
o retrato sai parcial com o motivo, nunca com erro 500.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Sequence

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from viralpanel.api.schemas import PipelineRunSchema, PublicationSchema
from viralpanel.models import Asset, PipelineRun, Publication, Script
from viralpanel.observability.pagination import ListQuery
from viralpanel.observability.providers import (
    CeleryInspector,
    Probe,
    QueueProbe,
)
from viralpanel.observability.schemas import (
    ComponentHealthSchema,
    FailureItemSchema,
    OverviewSchema,
    QueueSchema,
    QueueSummarySchema,
    QueuedTaskSchema,
    WorkerSchema,
    WorkersSchema,
)

logger = logging.getLogger(__name__)

COMPONENT_LABELS = {
    "api": "API",
    "postgresql": "PostgreSQL",
    "redis": "Redis",
    "worker": "Worker Celery",
    "beat": "Beat (agendador)",
    "storage": "Disco / storage",
}

#: Teto de falhas buscadas de cada tabela antes de mesclar (a tabela da
#: aba já nasce paginada; o teto só evita carregar o histórico inteiro).
FAILURES_FETCH_CAP = 500


def enrich_publication(db: Session, pub: Publication) -> PublicationSchema:
    """PublicationSchema com tema, gancho, voz e avatar da cadeia.

    E6: o contexto gravado na publicação (hook, voice, avatar) tem
    precedência — o histórico fica estável mesmo se o roteiro mudar.
    Quando a linha é antiga (colunas vazias), cai no enriquecimento
    pela cadeia Asset -> Script, como antes.
    """
    title = hook = voice = avatar = None
    hook = pub.hook
    voice = pub.voice
    avatar = pub.avatar
    asset = db.get(Asset, pub.asset_id) if pub.asset_id else None
    script = db.get(Script, asset.script_id) if asset and asset.script_id else None
    if script is not None:
        meta = script.metadata_json or {}
        title = meta.get("title")
        hook = hook or script.hook
        voice = voice or meta.get("voice")
        avatar = avatar or meta.get("avatar")
    return PublicationSchema(
        id=pub.id,
        asset_id=pub.asset_id,
        platform=pub.platform,
        scheduled_for=pub.scheduled_for,
        published_at=pub.published_at,
        url=pub.url,
        status=pub.status,
        title=title,
        hook=hook,
        voice=voice,
        avatar=avatar,
        niche=pub.niche,
        channel_id=pub.channel_id,
    )


class ObservabilityService:
    """Agrega probes + banco no retrato da aba Observabilidade."""

    def __init__(
        self,
        *,
        probes: Sequence[Probe],
        inspector: CeleryInspector,
        queue_probe: QueueProbe,
    ):
        self._probes = list(probes)
        self._inspector = inspector
        self._queue_probe = queue_probe

    def get_overview(self, db: Session, tenant_id: str | None = None) -> OverviewSchema:
        """Retrato geral: componentes, fila, runs em andamento e última run.

        Com ``tenant_id`` (M3), as contagens e a última run são só daquele
        tenant; a saúde dos componentes e da fila é global (infra).
        """
        started = time.monotonic()
        components: list[ComponentHealthSchema] = []
        probe_by_name: dict[str, str] = {}
        for probe in self._probes:
            result = probe.check()
            probe_by_name[result.name] = result.status
            components.append(
                ComponentHealthSchema(
                    name=result.name,
                    label=COMPONENT_LABELS.get(result.name, result.name),
                    status=result.status,
                    latency_ms=(
                        round(result.latency_ms, 1)
                        if result.latency_ms is not None
                        else None
                    ),
                    detail=result.detail,
                )
            )

        snapshot = self._inspector.snapshot()
        queued = self._queue_probe.depth() or 0
        queue = QueueSummarySchema(
            queued=queued,
            active=len(snapshot.active),
            reserved=len(snapshot.reserved),
            scheduled=len(snapshot.scheduled),
            workers=snapshot.worker_count,
        )

        try:
            running_stmt = select(func.count(PipelineRun.id)).where(
                PipelineRun.status == "running"
            )
            if tenant_id is not None:
                running_stmt = running_stmt.where(
                    PipelineRun.tenant_id == tenant_id
                )
            running_runs = db.scalar(running_stmt) or 0
        except Exception:  # noqa: BLE001 - banco fora: retrato parcial
            running_runs = 0
        try:
            since = datetime.now(timezone.utc) - timedelta(hours=24)
            failed_stmt = select(func.count(PipelineRun.id)).where(
                PipelineRun.status == "failed",
                PipelineRun.started_at >= since,
            )
            if tenant_id is not None:
                failed_stmt = failed_stmt.where(
                    PipelineRun.tenant_id == tenant_id
                )
            failed_24h = db.scalar(failed_stmt) or 0
        except Exception:  # noqa: BLE001 - banco fora: retrato parcial
            failed_24h = 0
        last_run = None
        try:
            last_stmt = select(PipelineRun).order_by(PipelineRun.started_at.desc())
            if tenant_id is not None:
                last_stmt = last_stmt.where(PipelineRun.tenant_id == tenant_id)
            last = db.scalars(last_stmt.limit(1)).first()
            if last is not None:
                last_run = PipelineRunSchema.model_validate(last)
        except Exception:  # noqa: BLE001 - banco fora: retrato parcial
            last_run = None

        api_latency_ms = round((time.monotonic() - started) * 1000, 1)
        components.insert(
            0,
            ComponentHealthSchema(
                name="api",
                label="API",
                status="ok",
                latency_ms=api_latency_ms,
                detail="API respondendo",
            ),
        )

        if probe_by_name.get("postgresql") == "down":
            overall = "down"
        elif any(c.status in ("degraded", "down") for c in components):
            overall = "degraded"
        else:
            overall = "healthy"

        return OverviewSchema(
            status=overall,
            checked_at=datetime.now(timezone.utc),
            components=components,
            queue=queue,
            running_runs=running_runs,
            failed_runs_24h=failed_24h,
            last_run=last_run,
        )

    def get_queue(self) -> QueueSchema:
        """Detalhe da fila: aguardando, ativas, reservadas e agendadas."""
        snapshot = self._inspector.snapshot()
        queued = self._queue_probe.depth() or 0
        queued_tasks = self._queue_probe.peek(50) if queued > 0 else []
        tasks = [
            QueuedTaskSchema(**t)
            for t in (
                queued_tasks + snapshot.active + snapshot.reserved + snapshot.scheduled
            )
        ]
        return QueueSchema(
            queued=queued,
            active=len(snapshot.active),
            reserved=len(snapshot.reserved),
            scheduled=len(snapshot.scheduled),
            tasks=tasks,
            checked_at=datetime.now(timezone.utc),
        )

    def get_workers(self) -> WorkersSchema:
        """Workers que responderam, com filas e tarefas em execução."""
        snapshot = self._inspector.snapshot()
        queues_by_worker = self._inspector.active_queues()
        active_by_worker: dict[str, int] = {}
        for task in snapshot.active:
            worker = task.get("worker") or "?"
            active_by_worker[worker] = active_by_worker.get(worker, 0) + 1
        workers = [
            WorkerSchema(
                name=worker,
                status="online",
                queues=queues_by_worker.get(worker, []),
                active_tasks=active_by_worker.get(worker, 0),
            )
            for worker in snapshot.workers
        ]
        return WorkersSchema(
            workers=workers, checked_at=datetime.now(timezone.utc)
        )

    def get_failures(
        self, db: Session, list_query: ListQuery, tenant_id: str | None = None
    ) -> tuple[list[FailureItemSchema], int]:
        """Últimas runs e publicações com falha, mescladas por data.

        Com ``tenant_id`` (M3), só as falhas daquele tenant aparecem.
        Publicação não guarda o motivo nem a hora da falha (só o status):
        a hora usada é a criação do asset e o motivo fica vazio — a tela
        mostra "motivo não registrado (ver logs)". A limitação está
        registrada no relatório da entrega; uma coluna própria exigiria
        migração Alembic (fora desta fase).
        """
        items: list[FailureItemSchema] = []
        try:
            failed_runs_stmt = (
                select(PipelineRun)
                .where(PipelineRun.status == "failed")
                .order_by(PipelineRun.started_at.desc())
                .limit(FAILURES_FETCH_CAP)
            )
            if tenant_id is not None:
                failed_runs_stmt = failed_runs_stmt.where(
                    PipelineRun.tenant_id == tenant_id
                )
            failed_runs = db.scalars(failed_runs_stmt).all()
        except Exception:  # noqa: BLE001 - banco fora: lista parcial
            failed_runs = []
        for run in failed_runs:
            items.append(
                FailureItemSchema(
                    kind="run",
                    id=run.id,
                    title=f"Run {run.id[:8]} · {run.stage}",
                    stage=run.stage,
                    status="failed",
                    occurred_at=run.started_at,
                    duration_seconds=run.duration_seconds,
                    error_message=run.error_message,
                    platform=None,
                    retryable=True,
                )
            )
        try:
            failed_pubs_stmt = (
                select(Publication)
                .where(Publication.status == "failed")
                .limit(FAILURES_FETCH_CAP)
            )
            if tenant_id is not None:
                failed_pubs_stmt = failed_pubs_stmt.where(
                    Publication.tenant_id == tenant_id
                )
            failed_pubs = db.scalars(failed_pubs_stmt).all()
        except Exception:  # noqa: BLE001 - banco fora: lista parcial
            failed_pubs = []
        for pub in failed_pubs:
            asset = db.get(Asset, pub.asset_id) if pub.asset_id else None
            occurred_at = asset.created_at if asset else None
            title = pub.platform
            if asset is not None:
                script = (
                    db.get(Script, asset.script_id) if asset.script_id else None
                )
                if script is not None:
                    meta = script.metadata_json or {}
                    if meta.get("title"):
                        title = f"{pub.platform} · {meta['title']}"
            items.append(
                FailureItemSchema(
                    kind="publication",
                    id=pub.id,
                    title=title,
                    stage=None,
                    status="failed",
                    occurred_at=occurred_at or datetime.now(timezone.utc),
                    duration_seconds=None,
                    error_message=None,
                    platform=pub.platform,
                    retryable=True,
                )
            )

        reverse = list_query.sort_dir == "desc"
        if list_query.sort_by == "kind":
            items.sort(key=lambda i: (i.kind, i.occurred_at), reverse=reverse)
        else:
            items.sort(key=lambda i: i.occurred_at, reverse=reverse)
        total = len(items)
        start = list_query.offset
        page_items = items[start : start + list_query.page_size]
        return page_items, total
