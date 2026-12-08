from functools import lru_cache
from pathlib import Path
from typing import Protocol

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

from dataflow.config import Settings


class DatabaseProvider(Protocol):
    name: str
    engine: Engine
    session_factory: sessionmaker[Session]

    def check(self) -> None: ...

    def dispose(self) -> None: ...


class SQLAlchemyDatabase:
    def __init__(self, url: str, pool_size: int = 10, max_overflow: int = 20) -> None:
        self.url = url
        self.name = "postgresql" if url.startswith("postgresql+") else "sqlite"
        connect_args = {"check_same_thread": False, "timeout": 30} if self.name == "sqlite" else {}
        options = {
            "pool_pre_ping": True,
            "connect_args": connect_args,
        }
        if self.name == "postgresql":
            options.update({"pool_size": pool_size, "max_overflow": max_overflow})

        self.engine = create_engine(url, **options)
        self.session_factory = sessionmaker(
            bind=self.engine,
            autoflush=False,
            expire_on_commit=False,
        )

        if self.name == "sqlite":
            @event.listens_for(self.engine, "connect")
            def configure_sqlite(dbapi_connection, _connection_record):
                cursor = dbapi_connection.cursor()
                cursor.execute("PRAGMA foreign_keys = ON")
                cursor.execute("PRAGMA busy_timeout = 30000")
                cursor.execute("PRAGMA journal_mode = WAL")
                cursor.close()

    def check(self) -> None:
        with self.engine.connect() as connection:
            connection.execute(text("SELECT 1"))

    def dispose(self) -> None:
        self.engine.dispose()


@lru_cache(maxsize=32)
def _database_for_url(
    url: str,
    pool_size: int,
    max_overflow: int,
) -> SQLAlchemyDatabase:
    if url.startswith("sqlite+") and not url.endswith(":memory:"):
        database_path = url.split("///", maxsplit=1)[-1]
        Path(database_path).expanduser().parent.mkdir(parents=True, exist_ok=True)
    if not (url.startswith("sqlite+") or url.startswith("postgresql+psycopg://")):
        raise ValueError(
            "Unsupported DATABASE_URL. Choose SQLite or PostgreSQL using "
            "sqlite+pysqlite:///... or postgresql+psycopg://..."
        )
    return SQLAlchemyDatabase(url, pool_size, max_overflow)


def get_database(settings: Settings) -> DatabaseProvider:
    return _database_for_url(
        settings.resolved_database_url,
        settings.database_pool_size,
        settings.database_max_overflow,
    )


def session_scope(settings: Settings):
    database = get_database(settings)
    return database.session_factory()
