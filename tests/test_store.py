from dataflow import store
from dataflow.config import Settings


def test_workspace_sources_runs_sessions_keys_and_overview_are_persisted(tmp_path):
    settings = Settings(
        _env_file=None,
        database_path=str(tmp_path / "dataflow.sqlite3"),
        allowed_hosts=["example.com"],
        dashboard_username="operator",
        dashboard_password="a-very-long-test-password",
    )
    store.initialize(settings)

    identity = store.authenticate_password(
        settings,
        "operator",
        "a-very-long-test-password",
        "127.0.0.1",
    )
    assert identity is not None
    workspace_id = identity["workspace_id"]
    sources = store.list_sources(settings, workspace_id)
    assert len(sources) == 1

    run = store.create_run(
        settings,
        workspace_id,
        sources[0]["id"],
        "https://example.com/catalog",
        identity["user_id"],
        status="running",
    )
    store.finish_run(
        settings,
        run["id"],
        workspace_id,
        status="succeeded",
        duration_ms=125,
        result={
            "content_type": "application/json",
            "upstream_status": 200,
            "data": {"products": 3},
        },
    )

    saved = store.get_run(settings, workspace_id, run["id"])
    assert saved is not None
    assert saved["data"] == {"products": 3}
    assert saved["duration_ms"] == 125

    stats = store.overview(settings, workspace_id)
    assert stats["total_runs"] == 1
    assert stats["successful_runs"] == 1
    assert stats["success_rate"] == 100.0

    token = "random-session-token"
    store.create_session(settings, token, identity["user_id"], workspace_id)
    assert store.get_session(settings, token)["username"] == "operator"
    store.delete_session(settings, token)
    assert store.get_session(settings, token) is None

    key = store.create_api_key(
        settings,
        workspace_id,
        identity["user_id"],
        "test key",
        ["extractions:read"],
        None,
    )
    authenticated_key = store.authenticate_api_key(settings, key["key"])
    assert authenticated_key is not None
    assert authenticated_key["scopes"] == ["extractions:read"]
    assert store.revoke_api_key(settings, workspace_id, key["id"])
    assert store.authenticate_api_key(settings, key["key"]) is None


def test_repeated_initialization_is_idempotent(tmp_path):
    settings = Settings(
        _env_file=None,
        database_path=str(tmp_path / "dataflow.sqlite3"),
        allowed_hosts=["example.com", "api.example.com"],
        dashboard_username="operator",
        dashboard_password="a-very-long-test-password",
    )
    store.initialize(settings)
    store.initialize(settings)
    workspace = store.get_bootstrap_workspace(settings)
    assert len(store.list_sources(settings, workspace["id"])) == 2
