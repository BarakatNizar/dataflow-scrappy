import os
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest

from dataflow import store
from dataflow.config import Settings
from dataflow.database import get_database


@pytest.mark.skipif(
    not os.environ.get("DATAFLOW_TEST_POSTGRES_URL"),
    reason="PostgreSQL integration service is not configured.",
)
def test_postgresql_provider_runs_migrations_and_workspace_operations():
    database_url = os.environ["DATAFLOW_TEST_POSTGRES_URL"]
    settings = Settings(
        _env_file=None,
        database_url=database_url,
        dashboard_username="postgres-ci",
        dashboard_password="a-very-long-ci-test-password",
        workspace_name="PostgreSQL integration",
    )

    provider = get_database(settings)
    assert provider.name == "postgresql"
    provider.check()

    # Simulate multiple API replicas starting together against a fresh schema.
    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [
            executor.submit(store.initialize, settings),
            executor.submit(store.initialize, settings),
        ]
        for future in futures:
            future.result()

    identity = store.authenticate_password(
        settings,
        "postgres-ci",
        "a-very-long-ci-test-password",
        "127.0.0.1",
    )
    assert identity is not None
    workspace_id = identity["workspace_id"]

    workspace = store.create_workspace(
        settings,
        identity["user_id"],
        "PostgreSQL provider workspace " + str(uuid4()),
    )
    assert workspace["id"] != workspace_id

    # Both the bootstrap workspace and newly created workspace are independently scoped.
    assert store.list_sources(settings, workspace_id) == []
    assert store.list_sources(settings, workspace["id"]) == []

    source = store.create_source(settings, workspace_id, "Example", "example.com")
    run = store.create_queued_run(
        settings,
        workspace_id,
        source["id"],
        "https://example.com/catalog",
        identity["user_id"],
        "encrypted-test-payload",
    )
    pending = store.claim_outbox_events(settings, batch_size=10, lease_seconds=60)
    assert len(pending) == 1
    assert pending[0]["run_id"] == run["id"]
    assert store.mark_outbox_published(settings, pending[0]["id"], "postgres-task-1")
    assert store.count_pending_outbox(settings) == 0

    # The workspace quota is shared across concurrent PostgreSQL API replicas.
    with ThreadPoolExecutor(max_workers=8) as executor:
        quota_results = list(
            executor.map(
                lambda _index: store.consume_extraction_quota(
                    settings,
                    workspace_id,
                    4,
                ),
                range(20),
            )
        )
    assert sum(result == 0 for result in quota_results) == 4
    assert all(result >= 0 for result in quota_results)
