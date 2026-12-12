from celery import Celery
from celery.schedules import crontab

from viralpanel.config import get_settings

settings = get_settings()

celery_app = Celery(
    "viralpanel",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
    include=["viralpanel.tasks"],
)

celery_app.conf.update(
    timezone=settings.timezone,
    enable_utc=True,
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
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
