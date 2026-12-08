import asyncio
import logging
import time

from celery import Celery

from dataflow import store
from dataflow.config import get_settings
from dataflow.service import collect

logger = logging.getLogger("dataflow.worker")
settings = get_settings()
broker = settings.queue_redis_url or "redis://localhost:6379/0"

celery_app = Celery("dataflow", broker=broker, backend=broker)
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


@celery_app.task(name="dataflow.execute_extraction", bind=True, acks_late=True)
def execute_extraction(
    self,
    run_id: str,
    workspace_id: str,
    source_url: str,
    hostname: str,
) -> dict:
    store.initialize(settings)
    store.set_run_running(settings, run_id, workspace_id)
    started = time.perf_counter()
    try:
        result = asyncio.run(collect(source_url, hostname, settings))
        duration_ms = round((time.perf_counter() - started) * 1000)
        store.finish_run(
            settings,
            run_id,
            workspace_id,
            status="succeeded",
            duration_ms=duration_ms,
            result=result,
        )
        store.record_audit(
            settings,
            workspace_id,
            None,
            "extraction.completed",
            "extraction",
            run_id,
            {"execution": "celery"},
        )
        return {"run_id": run_id, "status": "succeeded"}
    except Exception as exc:
        logger.exception("Background extraction %s failed", run_id)
        duration_ms = round((time.perf_counter() - started) * 1000)
        store.finish_run(
            settings,
            run_id,
            workspace_id,
            status="failed",
            duration_ms=duration_ms,
            error=(
                str(exc.detail)
                if hasattr(exc, "detail")
                else "The background extraction failed."
            ),
        )
        store.record_audit(
            settings,
            workspace_id,
            None,
            "extraction.failed",
            "extraction",
            run_id,
            {"execution": "celery"},
        )
        raise
