from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from dataflow import store
from dataflow.config import Settings
from dataflow.models import WorkspaceExtractionWindow
from dataflow.security import timestamp, utc_now


def make_settings(tmp_path):
    return Settings(
        _env_file=None,
        database_path=str(tmp_path / "workspace-rate-limit.sqlite3"),
        allowed_hosts=["example.com"],
        dashboard_username="operator",
        dashboard_password="a-very-long-test-password",
        max_extractions_per_minute=5,
    )


def create_identity(settings):
    store.initialize(settings)
    identity = store.authenticate_password(
        settings,
        "operator",
        "a-very-long-test-password",
        "127.0.0.1",
    )
    assert identity is not None
    return identity


def test_workspace_quota_limits_requests_and_resets_after_one_minute(tmp_path):
    settings = make_settings(tmp_path)
    identity = create_identity(settings)
    workspace_id = identity["workspace_id"]

    for _ in range(5):
        assert store.consume_extraction_quota(settings, workspace_id, 5) == 0

    retry_after = store.consume_extraction_quota(settings, workspace_id, 5)
    assert 1 <= retry_after <= 60

    with store.db_session(settings) as session:
        window = session.get(WorkspaceExtractionWindow, workspace_id)
        window.window_started_at = timestamp(utc_now() - timedelta(seconds=61))

    assert store.consume_extraction_quota(settings, workspace_id, 5) == 0


def test_workspace_quotas_are_isolated_between_workspaces(tmp_path):
    settings = make_settings(tmp_path)
    identity = create_identity(settings)
    second = store.create_workspace(
        settings,
        identity["user_id"],
        "Separate quota workspace",
    )

    assert store.consume_extraction_quota(settings, identity["workspace_id"], 1) == 0
    assert store.consume_extraction_quota(settings, identity["workspace_id"], 1) > 0
    assert store.consume_extraction_quota(settings, second["id"], 1) == 0


def test_workspace_quota_is_atomic_under_concurrent_requests(tmp_path):
    settings = make_settings(tmp_path)
    identity = create_identity(settings)
    workspace_id = identity["workspace_id"]

    with ThreadPoolExecutor(max_workers=8) as executor:
        results = list(
            executor.map(
                lambda _index: store.consume_extraction_quota(
                    settings,
                    workspace_id,
                    5,
                ),
                range(20),
            )
        )

    assert sum(result == 0 for result in results) == 5
    assert all(result >= 0 for result in results)
