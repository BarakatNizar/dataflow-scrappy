"""Create provider-driven, workspace-scoped DataFlow schema.

Revision ID: 20261208_0001
Revises:
Create Date: 2026-12-08
"""

from datetime import UTC, datetime

from alembic import op
from sqlalchemy import inspect, text

from dataflow.models import Base

revision = "20261208_0001"
down_revision = None
branch_labels = None
depends_on = None


def _columns(connection, table_name):
    return {column["name"] for column in inspect(connection).get_columns(table_name)}


def upgrade() -> None:
    connection = op.get_bind()

    # Create new tables for a fresh database. Existing v1 tables are preserved
    # and receive nullable workspace/user linkage below.
    Base.metadata.create_all(bind=connection)

    additions = {
        "sources": {
            "workspace_id": "VARCHAR(36) REFERENCES workspaces(id)",
        },
        "extraction_runs": {
            "workspace_id": "VARCHAR(36) REFERENCES workspaces(id)",
            "user_id": "VARCHAR(36) REFERENCES users(id)",
            "queue_task_id": "VARCHAR(100)",
        },
        "sessions": {
            "user_id": "VARCHAR(36) REFERENCES users(id)",
            "workspace_id": "VARCHAR(36) REFERENCES workspaces(id)",
        },
    }

    for table_name, columns in additions.items():
        existing = _columns(connection, table_name)
        for column_name, sql_type in columns.items():
            if column_name not in existing:
                connection.exec_driver_sql(
                    f"ALTER TABLE {table_name} ADD COLUMN {column_name} {sql_type}"
                )

    legacy_source_count = connection.execute(
        text("SELECT COUNT(*) FROM sources")
    ).scalar_one()
    legacy_run_count = connection.execute(
        text("SELECT COUNT(*) FROM extraction_runs")
    ).scalar_one()

    # A fresh v2 database remains empty here; store.initialize creates its
    # configured workspace and owner. Create a compatibility workspace only
    # when actual v1 sources or runs need to be adopted.
    if legacy_source_count or legacy_run_count:
        workspace_id = "default-workspace-v2"
        now = datetime.now(UTC).isoformat()
        connection.execute(
            text(
                """
                INSERT INTO workspaces (id, name, created_at)
                SELECT :id, 'My workspace', :created_at
                WHERE NOT EXISTS (SELECT 1 FROM workspaces)
                """
            ),
            {"id": workspace_id, "created_at": now},
        )
        default_workspace = connection.execute(
            text("SELECT id FROM workspaces ORDER BY created_at LIMIT 1")
        ).scalar_one()
        connection.execute(
            text("UPDATE sources SET workspace_id = :workspace_id WHERE workspace_id IS NULL"),
            {"workspace_id": default_workspace},
        )
        connection.execute(
            text(
                "UPDATE extraction_runs SET workspace_id = :workspace_id "
                "WHERE workspace_id IS NULL"
            ),
            {"workspace_id": default_workspace},
        )

    # v1 sessions authenticated by username only. Force re-authentication so no
    # legacy cookie remains valid after identity and membership checks are enabled.
    connection.execute(text("DELETE FROM sessions"))

    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS ix_sources_workspace_enabled "
        "ON sources (workspace_id, enabled)"
    )
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS ix_runs_workspace_created "
        "ON extraction_runs (workspace_id, created_at)"
    )
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS ix_runs_workspace_status "
        "ON extraction_runs (workspace_id, status)"
    )
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS ix_audit_workspace_created "
        "ON audit_events (workspace_id, created_at)"
    )


def downgrade() -> None:
    # Workspace migration is intentionally non-destructive. Removing workspace
    # ownership from source/run rows could merge data across tenants. Reversal
    # requires an explicit export and data-retention decision.
    pass
