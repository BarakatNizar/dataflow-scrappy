from dataflow import store
from dataflow.cli import migrate_database
from dataflow.config import Settings


def test_database_migration_copies_workspaces_and_runs_without_touching_source(tmp_path):
    source_path = tmp_path / "source.sqlite3"
    target_path = tmp_path / "target.sqlite3"
    source_settings = Settings(
        _env_file=None,
        database_path=str(source_path),
        allowed_hosts=["example.com"],
        dashboard_username="operator",
        dashboard_password="a-very-long-test-password",
    )
    store.initialize(source_settings)
    identity = store.authenticate_password(
        source_settings,
        "operator",
        "a-very-long-test-password",
        "127.0.0.1",
    )
    workspace_id = identity["workspace_id"]
    source = store.list_sources(source_settings, workspace_id)[0]
    run = store.create_run(
        source_settings,
        workspace_id,
        source["id"],
        "https://example.com/catalog",
        identity["user_id"],
        status="running",
    )
    store.finish_run(
        source_settings,
        run["id"],
        workspace_id,
        status="succeeded",
        duration_ms=80,
        result={"content_type": "application/json", "upstream_status": 200, "data": {"ok": True}},
    )

    copied = migrate_database(
        "sqlite+pysqlite:///" + str(source_path),
        "sqlite+pysqlite:///" + str(target_path),
        batch_size=10,
    )
    target_settings = Settings(_env_file=None, database_path=str(target_path))
    target_workspace = store.get_bootstrap_workspace(target_settings)

    assert copied["workspaces"] == 1
    assert copied["users"] == 1
    assert copied["sources"] == 1
    assert copied["extraction_runs"] == 1
    migrated_sources = store.list_sources(target_settings, target_workspace["id"])
    assert migrated_sources[0]["hostname"] == "example.com"
    migrated_run = store.get_run(target_settings, target_workspace["id"], run["id"])
    assert migrated_run["data"] == {"ok": True}

    # The source remains available and unchanged after the copy.
    assert store.get_run(source_settings, workspace_id, run["id"])["data"] == {"ok": True}
