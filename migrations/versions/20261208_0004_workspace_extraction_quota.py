"""Add database-backed workspace extraction request windows.

Revision ID: 20261208_0004
Revises: 20261208_0003
Create Date: 2026-12-08
"""

from alembic import op
from sqlalchemy import Column, ForeignKey, Integer, MetaData, String, Table

revision = "20261208_0004"
down_revision = "20261208_0003"
branch_labels = None
depends_on = None

quota_metadata = MetaData()
# Revision 0001 creates the full workspace table; this minimal reference keeps
# the quota migration's foreign key self-contained without importing ORM models.
Table(
    "workspaces",
    quota_metadata,
    Column("id", String(36), primary_key=True),
)
Table(
    "workspace_extraction_windows",
    quota_metadata,
    Column(
        "workspace_id",
        String(36),
        ForeignKey("workspaces.id"),
        primary_key=True,
    ),
    Column("window_started_at", String(40), nullable=False),
    Column("request_count", Integer, nullable=False, server_default="0"),
)


def upgrade() -> None:
    quota_metadata.create_all(bind=op.get_bind())


def downgrade() -> None:
    op.drop_table("workspace_extraction_windows", if_exists=True)
