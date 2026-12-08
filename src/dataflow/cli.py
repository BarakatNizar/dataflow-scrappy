import argparse
from collections.abc import Sequence

from sqlalchemy import func, select

from dataflow.config import Settings
from dataflow.database import get_database
from dataflow.models import Base


def migrate_database(source_url: str, target_url: str, batch_size: int = 1000) -> dict[str, int]:
    if source_url == target_url:
        raise ValueError("Source and target database URLs must be different.")

    from dataflow.store import _run_schema_migrations

    source_settings = Settings(_env_file=None, database_url=source_url)
    target_settings = Settings(_env_file=None, database_url=target_url)

    # Upgrade both schemas to the exact same application revision first.
    _run_schema_migrations(source_settings)
    _run_schema_migrations(target_settings)

    source = get_database(source_settings)
    target = get_database(target_settings)
    copied: dict[str, int] = {}

    with source.engine.connect() as source_connection:
        with target.engine.begin() as target_connection:
            # Never merge into a non-empty target: that could overwrite or combine
            # independent workspaces in ways the operator did not intend.
            for table in Base.metadata.sorted_tables:
                target_count = target_connection.scalar(
                    select(func.count()).select_from(table)
                )
                if target_count:
                    raise RuntimeError(
                        f"Target table '{table.name}' already contains data. "
                        "Use a fresh target database or export and reconcile it separately."
                    )

            source_tables = set(__import__("sqlalchemy").inspect(source_connection).get_table_names())
            for table in Base.metadata.sorted_tables:
                if table.name not in source_tables:
                    raise RuntimeError(
                        f"Source database is missing table '{table.name}'. "
                        "Run the source schema migration before copying."
                    )

                result = source_connection.execution_options(stream_results=True).execute(
                    select(table)
                )
                count = 0
                while batch := result.mappings().fetchmany(batch_size):
                    target_connection.execute(table.insert(), [dict(row) for row in batch])
                    count += len(batch)
                copied[table.name] = count

    return copied


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="dataflow",
        description="DataFlow administration commands.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    migrate = subparsers.add_parser(
        "migrate-db",
        help="Copy all DataFlow records to a different supported database provider.",
    )
    migrate.add_argument("--source-url", required=True)
    migrate.add_argument("--target-url", required=True)
    migrate.add_argument("--batch-size", type=int, default=1000)

    arguments = parser.parse_args(argv)
    if arguments.command == "migrate-db":
        if arguments.batch_size < 1 or arguments.batch_size > 10000:
            parser.error("--batch-size must be between 1 and 10000.")
        copied = migrate_database(
            arguments.source_url,
            arguments.target_url,
            arguments.batch_size,
        )
        print("DataFlow database migration completed.")
        for table_name, count in copied.items():
            print(f"  {table_name}: {count}")
        print("The source database was not modified or deleted.")
        return 0

    parser.error("Unknown command.")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
