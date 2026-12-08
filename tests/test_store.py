from dataflow import store
from dataflow.config import Settings


def test_sources_runs_sessions_and_overview_are_persisted(tmp_path):
    settings = Settings(
        _env_file=None,
        database_path=str(tmp_path / "dataflow.sqlite3"),
        allowed_hosts=["example.com"],
        dashboard_username="operator",
        dashboard_password="a-very-long-test-password",
    )
    store.initialize(settings)

    sources = store.list_sources(settings)
    assert len(sources) == 1
    assert sources[0]["hostname"] == "example.com"

    run = store.create_run(settings, sources[0]["id"], "https://example.com/catalog")
    store.finish_run(
        settings,
        run["id"],
        status="succeeded",
        duration_ms=125,
        result={
            "content_type": "application/json",
            "upstream_status": 200,
            "data": {"products": 3},
        },
    )

    saved = store.get_run(settings, run["id"])
    assert saved is not None
    assert saved["data"] == {"products": 3}
    assert saved["duration_ms"] == 125

    stats = store.overview(settings)
    assert stats["total_runs"] == 1
    assert stats["successful_runs"] == 1
    assert stats["success_rate"] == 100.0

    store.create_session(settings, "random-session-token", "operator")
    assert store.get_session(settings, "random-session-token")["username"] == "operator"
    store.delete_session(settings, "random-session-token")
    assert store.get_session(settings, "random-session-token") is None


def test_repeated_initialization_is_idempotent(tmp_path):
    settings = Settings(
        _env_file=None,
        database_path=str(tmp_path / "dataflow.sqlite3"),
        allowed_hosts=["example.com", "api.example.com"],
    )
    store.initialize(settings)
    store.initialize(settings)
    assert len(store.list_sources(settings)) == 2
