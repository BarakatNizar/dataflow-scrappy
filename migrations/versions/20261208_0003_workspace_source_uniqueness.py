"""Make source-host uniqueness workspace-scoped on upgraded databases.

Revision ID: 20261208_0003
Revises: 20261208_0002
Create Date: 2026-12-08
"""

from alembic import op
from sqlalchemy import inspect

revision = "20261208_0003"
down_revision = "20261208_0002"
branch_labels = None
depends_on = None

_UNNAMED_UNIQUE_CONVENTION = {
    "uq": "uq_%(table_name)s_%(column_0_name)s",
}


def upgrade() -> None:
    connection = op.get_bind()
    unique_constraints = inspect(connection).get_unique_constraints("sources")
    legacy_constraint = next(
        (
            constraint
            for constraint in unique_constraints
            if constraint.get("column_names") == ["hostname"]
        ),
        None,
    )
    has_workspace_constraint = any(
        constraint.get("column_names") == ["workspace_id", "hostname"]
        for constraint in unique_constraints
    )

    if connection.dialect.name == "sqlite":
        if legacy_constraint is None and has_workspace_constraint:
            return

        # The old inline UNIQUE declaration is unnamed. Deferring FK checks lets
        # SQLite replace the parent table while preserving its referenced IDs.
        connection.exec_driver_sql("PRAGMA defer_foreign_keys=ON")
        with op.batch_alter_table(
            "sources",
            recreate="always",
            naming_convention=_UNNAMED_UNIQUE_CONVENTION,
        ) as batch_op:
            if legacy_constraint is not None:
                batch_op.drop_constraint("uq_sources_hostname", type_="unique")
            if not has_workspace_constraint:
                batch_op.create_unique_constraint(
                    "uq_source_workspace_hostname",
                    ["workspace_id", "hostname"],
                )
        return

    if legacy_constraint is not None:
        constraint_name = legacy_constraint.get("name")
        if not constraint_name:
            raise RuntimeError(
                "The legacy hostname uniqueness constraint has no discoverable name."
            )
        op.drop_constraint(constraint_name, "sources", type_="unique")

    if not has_workspace_constraint:
        op.create_unique_constraint(
            "uq_source_workspace_hostname",
            "sources",
            ["workspace_id", "hostname"],
        )


def downgrade() -> None:
    # A global hostname constraint is incompatible with workspace-scoped source
    # registries and can fail when different workspaces share a hostname.
    # Reintroducing it requires checking and reconciling cross-workspace data.
    pass
