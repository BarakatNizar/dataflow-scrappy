import asyncio
import json
import logging
import time

from celery import Celery
from celery.signals import worker_process_init

from dataflow import store
from dataflow.config import get_settings
from dataflow.queueing import decrypt_queue_payload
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


@worker_process_init.connect
def verify_worker_database(**_kwargs) -> None:
    # The API service applies Alembic migrations before it becomes healthy.
    # Workers only verify the configured database; they never run migrations.
    store.health_check(settings)


@celery_app.task(
    name="dataflow.execute_extraction",
    bind=True,
    acks_late=True,
    max_retries=None,
)
def execute_extraction(
    self,
    run_id: str,
    workspace_id: str,
    encrypted_payload: str,
) -> dict:
    lease_seconds = max(int(settings.request_timeout_seconds * 5), 120)
    claim_state = store.claim_run_for_worker(
        settings,
        run_id,
        workspace_id,
        lease_seconds=lease_seconds,
    )
    if claim_state == "active":
        # A previous delivery may still be running, or its worker may have died
        # and left a lease behind. Retry after the lease rather than acknowledging
        # the only durable task message.
        raise self.retry(countdown=lease_seconds)
    if claim_state != "claimed":
        return {"run_id": run_id, "status": claim_state}

    started = time.perf_counter()
    try:
        payload = json.loads(decrypt_queue_payload(settings, encrypted_payload))
        source_url = payload["source_url"]
        hostname = payload["hostname"]
        source = store.get_enabled_source(settings, workspace_id, hostname)
        if source is None:
            raise RuntimeError(
                "The source was disabled or removed before the queued extraction started."
            )
        result = asyncio.run(collect(source_url, source["hostname"], settings))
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
        safe_error = (
            str(exc.detail)
            if isinstance(getattr(exc, "detail", None), str)
            else (
                str(exc)
                if isinstance(exc, RuntimeError)
                and str(exc).startswith("The source was disabled or removed")
                else "The background extraction failed."
            )
        )
        store.finish_run(
            settings,
            run_id,
            workspace_id,
            status="failed",
            duration_ms=duration_ms,
            error=safe_error,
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
