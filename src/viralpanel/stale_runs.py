"""Detecção de runs travadas (stale-run).

Uma run fica "Em Andamento" para sempre quando o worker morre no meio da
execução (ex.: reinício do worker durante o render — run 07e2d848, 2026-12-11
02:43–02:46): o ``except``/``finally`` da task Celery nunca roda e nada
marca a falha. Este módulo fecha essa lacuna.

Regras:

- Só marca o status — nunca republica, nunca retoma, nunca toca em
  publicações. A marcação é só um registro honesto do histórico.
- Limite padrão: 30 minutos sem progresso (heartbeat ou início). O pipeline
  normal completa bem abaixo disso; o limite fica na ponta segura da faixa
  sugerida (15–30 min) para não marcar como falha uma run lenta legítima.
- O heartbeat vive em ``run_metadata["last_heartbeat_at"]`` (ISO UTC), sem
  migração de schema: ``tasks._set_stage`` o atualiza a cada mudança de
  estágio. Sem heartbeat, usa-se ``started_at``.
- A reconciliação roda na leitura (``GET /api/runs``) e no disparo
  (``POST /api/runs/trigger``): o dashboard para de mentir sem precisar de
  um novo cron/beat, e um novo disparo começa limpo.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from viralpanel.models import PipelineRun

logger = logging.getLogger(__name__)

#: Minutos sem progresso até uma run "running" ser considerada travada.
STALE_AFTER_MINUTES = 30

#: Chave do heartbeat em ``run_metadata``.
HEARTBEAT_KEY = "last_heartbeat_at"

STALE_FAILURE_REASON = (
    "worker interrompido: run sem progresso há mais de {minutes} minutos "
    "(detectada como travada; nenhuma publicação foi feita por causa disso)"
)


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _last_activity_at(run: PipelineRun) -> datetime | None:
    """Último progresso conhecido da run: heartbeat, senão o início."""
    raw = (run.run_metadata or {}).get(HEARTBEAT_KEY)
    if isinstance(raw, str) and raw:
        try:
            parsed = datetime.fromisoformat(raw)
        except ValueError:
            parsed = None
        if parsed is not None:
            return _as_utc(parsed)
    return _as_utc(run.started_at)


def touch_run_heartbeat(
    db: Session, run: PipelineRun, summary: dict | None = None
) -> str:
    """Carimba o heartbeat da run (agora, UTC) e persiste.

    Também espelha o carimbo no ``summary`` em memória, para que ele
    sobreviva quando o pipeline reescreve ``run_metadata = summary``.
    Retorna o carimbo ISO.
    """
    stamp = datetime.now(timezone.utc).isoformat()
    meta = dict(run.run_metadata or {})
    meta[HEARTBEAT_KEY] = stamp
    run.run_metadata = meta
    if summary is not None:
        summary[HEARTBEAT_KEY] = stamp
    db.commit()
    return stamp


def find_stale_runs(
    db: Session,
    *,
    stale_after_minutes: int = STALE_AFTER_MINUTES,
    now: datetime | None = None,
    tenant_id: str | None = None,
) -> list[PipelineRun]:
    """Runs com status ``running`` sem progresso além do limite.

    Com ``tenant_id`` (M3), só reconcilia as runs daquele tenant — um
    usuário nunca marca como falha a run de outro tenant.
    """
    now = _as_utc(now) or datetime.now(timezone.utc)
    cutoff = now - timedelta(minutes=stale_after_minutes)
    stmt = select(PipelineRun).where(PipelineRun.status == "running")
    if tenant_id is not None:
        stmt = stmt.where(PipelineRun.tenant_id == tenant_id)
    stale: list[PipelineRun] = []
    for run in db.scalars(stmt).all():
        last = _last_activity_at(run)
        if last is not None and last < cutoff:
            stale.append(run)
    return stale


def mark_stale_runs_failed(
    db: Session,
    *,
    stale_after_minutes: int = STALE_AFTER_MINUTES,
    now: datetime | None = None,
    tenant_id: str | None = None,
) -> list[PipelineRun]:
    """Marca as runs travadas como ``failed`` com motivo claro.

    Só toca em linhas de ``PipelineRun`` com status ``running`` — nunca em
    publicações, assets ou scripts. Retorna as runs marcadas.
    """
    now = _as_utc(now) or datetime.now(timezone.utc)
    marked: list[PipelineRun] = []
    for run in find_stale_runs(
        db, stale_after_minutes=stale_after_minutes, now=now, tenant_id=tenant_id
    ):
        last = _last_activity_at(run)
        run.status = "failed"
        run.error_message = STALE_FAILURE_REASON.format(minutes=stale_after_minutes)
        if last is not None:
            run.duration_seconds = (now - last).total_seconds()
        marked.append(run)
        logger.warning(
            "Run %s marcada como falha (travada desde %s, estágio %s).",
            run.id,
            last.isoformat() if last else "?",
            run.stage,
        )
    if marked:
        db.commit()
    return marked
