"""Add the transactional job outbox and worker leases.

Revision ID: 20261208_0002
Revises: 20261208_0001
Create Date: 2026-12-08
"""

from alembic import op
from sqlalchemy import Column, String, inspect

from dataflow.models import OutboxEvent

revision = "20261208_0002"
down_revision = "20261208_0001"
branch_labels = None
depends_on = None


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

    OutboxEvent.__table__.create(bind=connection, checkfirst=True)
    for index in OutboxEvent.__table__.indexes:
        index.create(bind=connection, checkfirst=True)


def downgrade() -> None:
    # Keep queued work and worker history intact. Reverting the application should
    # not silently discard dispatch records or execution lease timestamps.
    pass
