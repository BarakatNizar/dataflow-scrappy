import asyncio
import logging

from starlette.concurrency import run_in_threadpool

from dataflow import store
from dataflow.config import Settings
from dataflow.queueing import QueueProvider

logger = logging.getLogger("dataflow.outbox")


async def dispatch_outbox_once(
    settings: Settings,
    queue: QueueProvider,
    *,
    batch_size: int = 20,
) -> int:
    events = await run_in_threadpool(
        store.claim_outbox_events,
        settings,
        batch_size=batch_size,
        lease_seconds=60,
    )
    dispatched = 0

    for event in events:
        try:
            task_id = await run_in_threadpool(
                queue.enqueue,
                outbox_id=event["id"],
                run_id=event["run_id"],
                workspace_id=event["workspace_id"],
                encrypted_payload=event["payload_encrypted"],
            )
            await run_in_threadpool(
                store.mark_outbox_published,
                settings,
                event["id"],
                task_id,
            )
            dispatched += 1
        except Exception as exc:
            logger.warning(
                "Outbox dispatch failed for event %s (%s). The event will be retried.",
                event["id"],
                type(exc).__name__,
            )
            await run_in_threadpool(
                store.retry_outbox_event,
                settings,
                event["id"],
                type(exc).__name__,
            )

    return dispatched


async def run_outbox_dispatcher(
    settings: Settings,
    queue: QueueProvider,
    *,
    poll_interval_seconds: float = 1.0,
) -> None:
    while True:
        try:
            await dispatch_outbox_once(settings, queue)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Unexpected outbox dispatcher error.")
        await asyncio.sleep(poll_interval_seconds)
