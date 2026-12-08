"""Add database-backed workspace extraction request windows.

Revision ID: 20261208_0004
Revises: 20261208_0003
Create Date: 2026-12-08
"""

from alembic import op

from dataflow.models import WorkspaceExtractionWindow

revision = "20261208_0004"
down_revision = "20261208_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    WorkspaceExtractionWindow.__table__.create(bind=op.get_bind(), checkfirst=True)


def downgrade() -> None:
    op.drop_table("workspace_extraction_windows", if_exists=True)
