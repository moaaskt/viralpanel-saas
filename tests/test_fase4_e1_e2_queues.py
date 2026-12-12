"""Fase 4 — E1/E2: filas separadas por tipo de tarefa e reentrega no Redis.

E1: discovery (despachantes leves), render (esteira pesada, concorrência
baixa) e publish (hora marcada, worker dedicado) — uma renderização longa
não pode atrasar a publicação. E2: visibility_timeout de 4 h (o padrão
do Redis é 1 h; run > 1 h seria reentregue e rodaria duas vezes) e
soft/hard time limits por tarefa.
"""

from pathlib import Path

import yaml

from viralpanel.celery_app import (
    TASK_TIME_LIMITS,
    VISIBILITY_TIMEOUT_SECONDS,
    celery_app,
)

REPO = Path(__file__).resolve().parents[1]


def test_queues_declared():
    queues = {q.name for q in celery_app.conf.task_queues}
    assert {"discovery", "render", "publish", "default"} <= queues


def test_task_routes_send_each_task_to_its_queue():
    routes = celery_app.conf.task_routes
    assert routes["viralpanel.tasks.dispatch_daily_pipelines"]["queue"] == "discovery"
    assert routes["viralpanel.tasks.dispatch_due_channels"]["queue"] == "discovery"
    assert routes["viralpanel.tasks.trigger_daily_pipeline"]["queue"] == "render"
    assert routes["viralpanel.tasks.publish_tiktok_slot"]["queue"] == "publish"


def test_visibility_timeout_exceeds_one_hour_default():
    """E2: run de até 4 h não é reentregue pelo Redis."""
    assert VISIBILITY_TIMEOUT_SECONDS == 4 * 3600
    assert celery_app.conf.broker_transport_options["visibility_timeout"] == (
        VISIBILITY_TIMEOUT_SECONDS
    )


def test_time_limits_per_task():
    """E2: soft < hard; a esteira completa tolera até 90 min."""
    limits = TASK_TIME_LIMITS["viralpanel.tasks.trigger_daily_pipeline"]
    assert 0 < limits["soft_time_limit"] < limits["time_limit"]
    assert limits["time_limit"] == 90 * 60
    for name, lim in TASK_TIME_LIMITS.items():
        assert 0 < lim["soft_time_limit"] < lim["time_limit"], name
    annotations = celery_app.conf.task_annotations
    assert annotations["viralpanel.tasks.trigger_daily_pipeline"]["time_limit"] == 90 * 60


def test_compose_has_one_worker_per_queue():
    """docker-compose: um serviço por fila, render com concorrência 1."""
    compose = yaml.safe_load((REPO / "docker-compose.yml").read_text(encoding="utf-8"))
    services = compose["services"]
    assert "celery_worker_discovery" in services
    assert "celery_worker_render" in services
    assert "celery_worker_publish" in services
    assert "celery_worker" not in services  # o worker único foi removido
    assert "-Q render --concurrency=1" in services["celery_worker_render"]["command"]
    assert "-Q publish" in services["celery_worker_publish"]["command"]
    assert "-Q discovery" in services["celery_worker_discovery"]["command"]
