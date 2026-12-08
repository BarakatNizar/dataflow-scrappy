from dataflow.config import Settings
from dataflow.database import get_database


def test_sqlite_database_provider_is_selected_by_default(tmp_path):
    settings = Settings(
        _env_file=None,
        database_path=str(tmp_path / "provider.sqlite3"),
    )
    provider = get_database(settings)
    assert provider.name == "sqlite"
    provider.check()
    provider.dispose()


def test_postgresql_provider_is_selected_from_database_url():
    settings = Settings(
        _env_file=None,
        database_url="postgresql://dataflow:secret@localhost:5432/dataflow",
    )
    assert settings.resolved_database_url == (
        "postgresql+psycopg://dataflow:secret@localhost:5432/dataflow"
    )
    assert settings.database_backend == "postgresql"


def test_unsupported_database_provider_fails_explicitly():
    import pytest

    settings = Settings(_env_file=None, database_url="mysql://user:secret@localhost/dataflow")
    with pytest.raises(ValueError, match="Unsupported DATABASE_URL"):
        get_database(settings)
