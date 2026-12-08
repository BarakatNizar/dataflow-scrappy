from dataclasses import dataclass
from typing import Protocol

from celery import Celery

from dataflow.config import Settings


class QueueProvider(Protocol):
    name: str
    durable: bool

    def enqueue(
        self,
        *,
        run_id: str,
        workspace_id: str,
        source_url: str,
        hostname: str,
    ) -> str: ...


@dataclass(frozen=True)
class InlineQueue:
    name: str = "inline"
    durable: bool = False

    def enqueue(self, **_kwargs) -> str:
        raise RuntimeError("The inline queue does not dispatch background jobs.")


class CeleryQueue:
    name = "celery"
    durable = True

    def __init__(self, celery_app: Celery) -> None:
        self.celery_app = celery_app

    def enqueue(
        self,
        *,
        run_id: str,
        workspace_id: str,
        source_url: str,
        hostname: str,
    ) -> str:
        task = self.celery_app.send_task(
            "dataflow.execute_extraction",
            args=[run_id, workspace_id, source_url, hostname],
            queue="dataflow-extractions",
        )
        return str(task.id)


def create_queue(settings: Settings) -> QueueProvider:
    if settings.queue_backend == "inline":
        return InlineQueue()
    if not settings.queue_redis_url:
        raise RuntimeError(
            "DATAFLOW_QUEUE_BACKEND=celery requires DATAFLOW_QUEUE_REDIS_URL."
        )

    celery_app = Celery(
        "dataflow",
        broker=settings.queue_redis_url,
        backend=settings.queue_redis_url,
    )
    celery_app.conf.update(
        task_serializer="json",
        accept_content=["json"],
        result_serializer="json",
        task_track_started=True,
        task_acks_late=True,
        task_reject_on_worker_lost=True,
        worker_prefetch_multiplier=1,
        broker_connection_retry_on_startup=True,
        broker_transport_options={"visibility_timeout": 3600},
        result_expires=3600,
        timezone="UTC",
        enable_utc=True,
    )
    return CeleryQueue(celery_app)
