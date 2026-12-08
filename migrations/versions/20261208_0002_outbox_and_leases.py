"""Add the transactional job outbox and worker leases.

Revision ID: 20261208_0002
Revises: 20261208_0001
Create Date: 2026-12-08
"""

from alembic import op
from sqlalchemy import (
    Column,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
    inspect,
)

revision = "20261208_0002"
down_revision = "20261208_0001"
branch_labels = None
depends_on = None

outbox_metadata = MetaData()
# Lightweight references resolve foreign keys within this migration's frozen
# metadata. Revision 0001 creates the full referenced tables before this runs.
Table(
    "workspaces",
    outbox_metadata,
    Column("id", String(36), primary_key=True),
)
Table(
    "extraction_runs",
    outbox_metadata,
    Column("id", String(36), primary_key=True),
)
outbox_events = Table(
    "outbox_events",
    outbox_metadata,
    Column("id", String(36), primary_key=True),
    Column("workspace_id", String(36), ForeignKey("workspaces.id"), nullable=False),
    Column("run_id", String(36), ForeignKey("extraction_runs.id"), nullable=False),
    Column("event_type", String(80), nullable=False),
    Column("payload_encrypted", Text, nullable=False),
    Column("created_at", String(40), nullable=False),
    Column("available_at", String(40), nullable=False),
    Column("lease_until", String(40), nullable=True),
    Column("published_at", String(40), nullable=True),
    Column("queue_task_id", String(100), nullable=True),
    Column("attempts", Integer, nullable=False, server_default="0"),
    Column("last_error", Text, nullable=True),
    UniqueConstraint("run_id", name="uq_outbox_run"),
)
Index(
    "ix_outbox_pending",
    outbox_events.c.published_at,
    outbox_events.c.available_at,
    outbox_events.c.lease_until,
    outbox_events.c.created_at,
)
Index("ix_outbox_workspace", outbox_events.c.workspace_id, outbox_events.c.created_at)


def upgrade() -> None:
    connection = op.get_bind()
    columns = {
        column["name"]
        for column in inspect(connection).get_columns("extraction_runs")
    }
    if "started_at" not in columns:
        op.add_column(
            "extraction_runs",
            Column("started_at", String(40), nullable=True),
        )

    outbox_metadata.create_all(bind=connection)


def downgrade() -> None:
    # Keep queued work and worker history intact. Reverting the application should
    # not silently discard dispatch records or execution lease timestamps.
    pass
