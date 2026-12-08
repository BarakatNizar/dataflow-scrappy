import hashlib
import sqlite3

from sqlalchemy import inspect

from dataflow import store
from dataflow.config import Settings


def create_legacy_v1_database(path):
    connection = sqlite3.connect(path)
    try:
        connection.executescript(
            """
            CREATE TABLE sources (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                hostname TEXT NOT NULL UNIQUE,
                enabled INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            );

            CREATE TABLE extraction_runs (
                id TEXT PRIMARY KEY,
                source_id TEXT NOT NULL REFERENCES sources(id),
                source_url TEXT NOT NULL,
                status TEXT NOT NULL,
                content_type TEXT,
                upstream_status INTEGER,
                title TEXT,
                text_content TEXT,
                result_json TEXT,
                error TEXT,
                created_at TEXT NOT NULL,
                finished_at TEXT,
                duration_ms INTEGER
            );

            CREATE TABLE sessions (
                token_hash TEXT PRIMARY KEY,
                username TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE login_attempts (
                username TEXT PRIMARY KEY,
                failed_count INTEGER NOT NULL DEFAULT 0,
                window_started_at TEXT NOT NULL,
                blocked_until TEXT
            );
            """
        )
        connection.execute(
            """
            INSERT INTO sources (id, name, hostname, enabled, created_at)
            VALUES ('source-1', 'Example', 'example.com', 1, '2026-01-01T00:00:00+00:00')
            """
        )
        connection.execute(
            """
            INSERT INTO extraction_runs (
                id, source_id, source_url, status, content_type, result_json,
                created_at, finished_at, duration_ms
            ) VALUES (
                'run-1', 'source-1', 'https://example.com/data', 'succeeded',
                'application/json', '{"ok": true}', '2026-01-01T00:00:00+00:00',
                '2026-01-01T00:00:01+00:00', 100
            )
            """
        )
        legacy_token_hash = hashlib.sha256(b"legacy-token").hexdigest()
        connection.execute(
            """
            INSERT INTO sessions (token_hash, username, expires_at, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (
                legacy_token_hash,
                "operator",
                "2099-01-01T00:00:00+00:00",
                "2026-01-01T00:00:00+00:00",
            ),
        )
        connection.commit()
    finally:
        connection.close()


def test_v1_sqlite_data_is_adopted_and_old_sessions_are_revoked(tmp_path):
    database_path = tmp_path / "legacy.sqlite3"
    create_legacy_v1_database(database_path)
    settings = Settings(
        _env_file=None,
        database_path=str(database_path),
        dashboard_username="operator",
        dashboard_password="a-very-long-test-password",
    )

    store.initialize(settings)
    workspace = store.get_bootstrap_workspace(settings)
    sources = store.list_sources(settings, workspace["id"])
    assert sources[0]["id"] == "source-1"

    run = store.get_run(settings, workspace["id"], "run-1")
    assert run is not None
    assert run["data"] == {"ok": True}

    identity = store.authenticate_password(
        settings,
        "operator",
        "a-very-long-test-password",
        "127.0.0.1",
    )
    assert identity is not None
    second_workspace = store.create_workspace(
        settings,
        identity["user_id"],
        "Second workspace",
    )
    duplicate_hostname = store.create_source(
        settings,
        second_workspace["id"],
        "Example in another workspace",
        "example.com",
    )
    assert duplicate_hostname["hostname"] == "example.com"

    unique_constraints = inspect(store.get_database(settings).engine).get_unique_constraints(
        "sources"
    )
    assert any(
        constraint.get("column_names") == ["workspace_id", "hostname"]
        for constraint in unique_constraints
    )
    assert not any(
        constraint.get("column_names") == ["hostname"]
        for constraint in unique_constraints
    )

    # The v1 cookie has no user or workspace membership and cannot survive migration.
    assert store.get_session(settings, "legacy-token") is None
