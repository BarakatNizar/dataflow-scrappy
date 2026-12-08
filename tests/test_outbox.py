import asyncio
import json
from datetime import timedelta

from cryptography.fernet import Fernet
from sqlalchemy import select

from dataflow import store
from dataflow.config import Settings
from dataflow.models import ExtractionRun, OutboxEvent
from dataflow.outbox import dispatch_outbox_once
from dataflow.queueing import encrypt_queue_payload
from dataflow.security import timestamp, utc_now


class FakeQueue:
    name = "fake-celery"
    durable = True

    def __init__(self):
        self.events = []

    def enqueue(self, **kwargs):
        self.events.append(kwargs)
        return "celery-task-" + str(len(self.events))


def create_run_and_event(tmp_path):
    settings = Settings(
        _env_file=None,
        database_path=str(tmp_path / "outbox.sqlite3"),
        allowed_hosts=["example.com"],
        dashboard_username="operator",
        dashboard_password="a-very-long-test-password",
        queue_encryption_key=Fernet.generate_key().decode("ascii"),
    )
    store.initialize(settings)
    identity = store.authenticate_password(
        settings,
        "operator",
        "a-very-long-test-password",
        "127.0.0.1",
    )
    source = store.list_sources(settings, identity["workspace_id"])[0]
    payload = json.dumps(
        {"source_url": "https://example.com/catalog?token=private", "hostname": "example.com"}
    )
    encrypted = encrypt_queue_payload(settings, payload)
    run = store.create_queued_run(
        settings,
        identity["workspace_id"],
        source["id"],
        "https://example.com/catalog?token=%5BREDACTED%5D",
        identity["user_id"],
        encrypted,
    )
    return settings, identity, run, encrypted


def test_run_and_encrypted_outbox_event_are_created_atomically(tmp_path):
    settings, identity, run, encrypted = create_run_and_event(tmp_path)

    assert run["status"] == "queued"
    assert store.count_pending_outbox(settings) == 1

    with store.db_session(settings) as session:
        event = session.scalar(select(OutboxEvent).where(OutboxEvent.run_id == run["id"]))
        assert event is not None
        assert event.workspace_id == identity["workspace_id"]
        assert event.payload_encrypted == encrypted
        assert "token=private" not in event.payload_encrypted
        assert event.published_at is None


def test_dispatcher_publishes_and_marks_outbox_event(tmp_path):
    settings, identity, run, encrypted = create_run_and_event(tmp_path)
    queue = FakeQueue()

    dispatched = asyncio.run(dispatch_outbox_once(settings, queue))

    assert dispatched == 1
    assert len(queue.events) == 1
    assert queue.events[0]["run_id"] == run["id"]
    assert queue.events[0]["workspace_id"] == identity["workspace_id"]
    assert queue.events[0]["encrypted_payload"] == encrypted
    assert queue.events[0]["outbox_id"]

    with store.db_session(settings) as session:
        event = session.scalar(select(OutboxEvent).where(OutboxEvent.run_id == run["id"]))
        saved_run = session.get(ExtractionRun, run["id"])
        assert event.published_at is not None
        assert event.queue_task_id == "celery-task-1"
        assert saved_run.queue_task_id == "celery-task-1"

    assert store.count_pending_outbox(settings) == 0
    assert asyncio.run(dispatch_outbox_once(settings, queue)) == 0


def test_failed_dispatch_releases_lease_and_sets_backoff(tmp_path):
    settings, _identity, run, _encrypted = create_run_and_event(tmp_path)

    event = store.claim_outbox_events(settings, batch_size=1, lease_seconds=60)[0]
    assert event["run_id"] == run["id"]

    assert store.retry_outbox_event(settings, event["id"], "ConnectionError")

    with store.db_session(settings) as session:
        saved = session.get(OutboxEvent, event["id"])
        assert saved.lease_until is None
        assert saved.last_error == "ConnectionError"
        assert saved.attempts == 1
        assert saved.available_at > timestamp()


def test_worker_claim_is_idempotent_and_recovers_stale_leases(tmp_path):
    settings, identity, run, _encrypted = create_run_and_event(tmp_path)
    assert store.claim_run_for_worker(
        settings,
        run["id"],
        identity["workspace_id"],
        lease_seconds=120,
    ) == "claimed"
    assert store.claim_run_for_worker(
        settings,
        run["id"],
        identity["workspace_id"],
        lease_seconds=120,
    ) == "active"

    with store.db_session(settings) as session:
        saved = session.get(ExtractionRun, run["id"])
        saved.started_at = timestamp(utc_now() - timedelta(minutes=10))

    assert store.claim_run_for_worker(
        settings,
        run["id"],
        identity["workspace_id"],
        lease_seconds=120,
    ) == "claimed"

    store.finish_run(
        settings,
        run["id"],
        identity["workspace_id"],
        status="succeeded",
        duration_ms=20,
        result={"content_type": "application/json", "data": {"ok": True}},
    )
    assert store.claim_run_for_worker(
        settings,
        run["id"],
        identity["workspace_id"],
        lease_seconds=120,
    ) == "complete"


def test_terminal_run_deletion_removes_its_outbox_foreign_key_row(tmp_path):
    settings, identity, run, _encrypted = create_run_and_event(tmp_path)
    store.finish_run(
        settings,
        run["id"],
        identity["workspace_id"],
        status="succeeded",
        duration_ms=10,
        result={"content_type": "application/json", "data": {"ok": True}},
    )

    assert store.delete_run(settings, identity["workspace_id"], run["id"])
    with store.db_session(settings) as session:
        assert session.scalar(
            select(OutboxEvent).where(OutboxEvent.run_id == run["id"])
        ) is None
