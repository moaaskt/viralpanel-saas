"""Celery app do ViralPanel SaaS — filas separadas por tipo de tarefa (E1/E2).

Filas:
- ``discovery`` — despachantes do Beat (leves, rápidos); um worker pode
  rodar vários em paralelo.
- ``render`` — a esteira diária completa (garimpagem, roteiro, render
  FFmpeg): pesada, concorrência baixa (1 por worker) para não atrasar
  a publicação.
- ``publish`` — publicações e dispatches cronometrados: tem hora
  marcada, então tem prioridade — worker dedicado, nunca atrás de
  renderização longa.
- ``default`` — resto (observabilidade, retries).

E2: o broker é Redis e ``task_acks_late=True``; o ``visibility_timeout``
padrão do Redis é 1 h — uma run que passe disso seria reentregue a
outro worker e rodaria duas vezes. O timeout aqui (4 h) é maior que a
pior run observada, e cada tarefa tem ``soft_time_limit``/``time_limit``
para morrer com erro em vez de ficar presa para sempre.

Workers (docker-compose.yml): um serviço por fila; o de ``render`` com
``--concurrency=1`` e o de ``publish`` sempre ligado, mesmo com renders
em andamento.
"""

from celery import Celery
from celery.schedules import crontab
from kombu import Queue

from viralpanel.config import get_settings

settings = get_settings()

celery_app = Celery(
    "viralpanel",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
    include=["viralpanel.tasks"],
)

#: E2: visibilidade no Redis maior que a pior run observada (4 h).
#: Sem isso, run > 1 h é reentregue e roda duas vezes.
VISIBILITY_TIMEOUT_SECONDS = 4 * 3600

#: E2: limites por tipo de tarefa (segundos). O soft avisa antes do hard
#: matar a tarefa — a run falha com erro em vez de ficar presa.
TASK_TIME_LIMITS = {
    # Esteira completa: Whisper em CPU + render FFmpeg podem passar de 1 h.
    "viralpanel.tasks.trigger_daily_pipeline": {
        "soft_time_limit": 80 * 60,
        "time_limit": 90 * 60,
    },
    "viralpanel.tasks.dispatch_daily_pipelines": {
        "soft_time_limit": 5 * 60,
        "time_limit": 10 * 60,
    },
    "viralpanel.tasks.dispatch_due_channels": {
        "soft_time_limit": 5 * 60,
        "time_limit": 10 * 60,
    },
    # Dispatch cronometrado do TikTok (X4): upload + espera da API.
    "viralpanel.tasks.publish_tiktok_slot": {
        "soft_time_limit": 10 * 60,
        "time_limit": 15 * 60,
    },
}

celery_app.conf.update(
    timezone=settings.timezone,
    enable_utc=True,
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    # E1: filas separadas por tipo de tarefa.
    task_queues=(
        Queue("discovery", routing_key="discovery"),
        Queue("render", routing_key="render"),
        Queue("publish", routing_key="publish"),
        Queue("default", routing_key="default"),
    ),
    task_default_queue="default",
    task_routes={
        # Despachantes do Beat: leves, vão para discovery.
        "viralpanel.tasks.dispatch_daily_pipelines": {"queue": "discovery"},
        "viralpanel.tasks.dispatch_due_channels": {"queue": "discovery"},
        # Esteira completa: pesada, vai para render (concorrência baixa).
        "viralpanel.tasks.trigger_daily_pipeline": {"queue": "render"},
        # Publicação/dispatch: hora marcada, fila própria com prioridade.
        "viralpanel.tasks.publish_tiktok_slot": {"queue": "publish"},
    },
    task_annotations={
        name: {"soft_time_limit": limits["soft_time_limit"], "time_limit": limits["time_limit"]}
        for name, limits in TASK_TIME_LIMITS.items()
    },
    # E2: reentrega no Redis só depois de 4 h sem ack.
    broker_transport_options={"visibility_timeout": VISIBILITY_TIMEOUT_SECONDS},
    beat_schedule={
        # B5: o Beat dispara só o despachante (01:00); ele enfileira uma
        # run por nicho ativo a partir de config/niches.yaml. A entrada
        # única sem nicho ("daily-pipeline-trigger") foi removida.
        "daily-pipelines-dispatch": {
            "task": "viralpanel.tasks.dispatch_daily_pipelines",
            "schedule": crontab(hour=1, minute=0),
        },
        # M1: a cada 15 min, enfileira os canais cujo slot de hoje venceu.
        "channel-pipeline-dispatcher": {
            "task": "viralpanel.tasks.dispatch_due_channels",
            "schedule": crontab(minute="*/15"),
        },
    },
)
