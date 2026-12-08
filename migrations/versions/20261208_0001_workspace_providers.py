"""Create provider-driven, workspace-scoped DataFlow schema.

Revision ID: 20261208_0001
Revises:
Create Date: 2026-12-08

This revision deliberately owns a frozen schema snapshot. Do not import current
application ORM models here: later model changes belong in later Alembic revisions.
"""

from datetime import UTC, datetime

from alembic import op
from sqlalchemy import (
    Boolean,
    Column,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
    false,
    inspect,
    text,
    true,
)

revision = "20261208_0001"
down_revision = None
branch_labels = None
depends_on = None

migration_metadata = MetaData()

Table(
    "workspaces",
    migration_metadata,
    Column("id", String(36), primary_key=True),
    Column("name", String(120), nullable=False),
    Column("created_at", String(40), nullable=False),
)

users = Table(
    "users",
    migration_metadata,
    Column("id", String(36), primary_key=True),
    Column("username", String(80), nullable=False),
    Column("email", String(254), nullable=True, unique=True),
    Column("display_name", String(120), nullable=False),
    Column("password_hash", String(512), nullable=False),
    Column("is_active", Boolean, nullable=False, server_default=true()),
    Column("is_platform_admin", Boolean, nullable=False, server_default=false()),
    Column("created_at", String(40), nullable=False),
    Column("updated_at", String(40), nullable=False),
)
Index("ix_users_username", users.c.username, unique=True)

memberships = Table(
    "workspace_memberships",
    migration_metadata,
    Column("id", String(36), primary_key=True),
    Column("workspace_id", String(36), ForeignKey("workspaces.id"), nullable=False),
    Column("user_id", String(36), ForeignKey("users.id"), nullable=False),
    Column("role", String(20), nullable=False),
    Column("created_at", String(40), nullable=False),
    UniqueConstraint("workspace_id", "user_id", name="uq_membership_workspace_user"),
)
Index("ix_membership_user", memberships.c.user_id)

sources = Table(
    "sources",
    migration_metadata,
    Column("id", String(36), primary_key=True),
    Column("workspace_id", String(36), ForeignKey("workspaces.id"), nullable=True),
    Column("name", String(80), nullable=False),
    Column("hostname", String(253), nullable=False),
    Column("enabled", Boolean, nullable=False, server_default=true()),
    Column("created_at", String(40), nullable=False),
)
Index("ix_sources_workspace_enabled", sources.c.workspace_id, sources.c.enabled)

runs = Table(
    "extraction_runs",
    migration_metadata,
    Column("id", String(36), primary_key=True),
    Column("workspace_id", String(36), ForeignKey("workspaces.id"), nullable=True),
    Column("source_id", String(36), ForeignKey("sources.id"), nullable=False),
    Column("user_id", String(36), ForeignKey("users.id"), nullable=True),
    Column("source_url", Text, nullable=False),
    Column("status", String(20), nullable=False),
    Column("content_type", String(120), nullable=True),
    Column("upstream_status", Integer, nullable=True),
    Column("title", String(500), nullable=True),
    Column("text_content", Text, nullable=True),
    Column("result_json", Text, nullable=True),
    Column("error", Text, nullable=True),
    Column("created_at", String(40), nullable=False),
    Column("finished_at", String(40), nullable=True),
    Column("duration_ms", Integer, nullable=True),
    Column("queue_task_id", String(100), nullable=True),
)
Index("ix_runs_workspace_created", runs.c.workspace_id, runs.c.created_at)
Index("ix_runs_workspace_status", runs.c.workspace_id, runs.c.status)
Index("ix_runs_source", runs.c.source_id)

sessions = Table(
    "sessions",
    migration_metadata,
    Column("token_hash", String(64), primary_key=True),
    Column("username", String(100), nullable=True),
    Column("user_id", String(36), ForeignKey("users.id"), nullable=True),
    Column("workspace_id", String(36), ForeignKey("workspaces.id"), nullable=True),
    Column("expires_at", String(40), nullable=False),
    Column("created_at", String(40), nullable=False),
)
Index("ix_sessions_expiry", sessions.c.expires_at)

Table(
    "login_attempts",
    migration_metadata,
    Column("username", String(160), primary_key=True),
    Column("failed_count", Integer, nullable=False, server_default=text("0")),
    Column("window_started_at", String(40), nullable=False),
    Column("blocked_until", String(40), nullable=True),
)

api_keys = Table(
    "api_keys",
    migration_metadata,
    Column("id", String(36), primary_key=True),
    Column("workspace_id", String(36), ForeignKey("workspaces.id"), nullable=False),
    Column("user_id", String(36), ForeignKey("users.id"), nullable=False),
    Column("name", String(100), nullable=False),
    Column("prefix", String(24), nullable=False, unique=True),
    Column("key_hash", String(64), nullable=False, unique=True),
    Column("scopes_json", Text, nullable=False),
    Column("created_at", String(40), nullable=False),
    Column("expires_at", String(40), nullable=True),
    Column("last_used_at", String(40), nullable=True),
    Column("revoked_at", String(40), nullable=True),
)
Index("ix_api_keys_workspace", api_keys.c.workspace_id)

audit_events = Table(
    "audit_events",
    migration_metadata,
    Column("id", String(36), primary_key=True),
    Column("workspace_id", String(36), ForeignKey("workspaces.id"), nullable=False),
    Column("actor_id", String(36), ForeignKey("users.id"), nullable=True),
    Column("action", String(100), nullable=False),
    Column("resource_type", String(60), nullable=False),
    Column("resource_id", String(36), nullable=True),
    Column("metadata_json", Text, nullable=True),
    Column("created_at", String(40), nullable=False),
)
Index("ix_audit_workspace_created", audit_events.c.workspace_id, audit_events.c.created_at)


def _columns(connection, table_name):
    return {column["name"] for column in inspect(connection).get_columns(table_name)}


def upgrade() -> None:
    connection = op.get_bind()

    # Create only the tables owned by this revision. Existing v1 application
    # tables are preserved and receive the nullable workspace/user linkage below.
    migration_metadata.create_all(bind=connection)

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
