from functools import cached_property, lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="DATAFLOW_",
        env_file=".env",
        extra="ignore",
    )

    environment: str = "development"
    database_url: str = ""
    database_path: str = "./data/dataflow.sqlite3"
    database_pool_size: int = Field(default=10, ge=1, le=50)
    database_max_overflow: int = Field(default=20, ge=0, le=100)

    queue_backend: Literal["inline", "celery"] = "inline"
    queue_redis_url: str = ""
    queue_encryption_key: str = ""
    queue_concurrency: int = Field(default=2, ge=1, le=32)
    max_extractions_per_minute: int = Field(default=30, ge=1, le=1000)

    allowed_hosts: list[str] = Field(default_factory=list)
    trusted_origins: list[str] = Field(default_factory=list)
    request_timeout_seconds: float = Field(default=15.0, gt=0, le=120)
    max_response_bytes: int = Field(default=2_000_000, gt=0, le=20_000_000)
    max_concurrent_extractions: int = Field(default=4, ge=1, le=64)

    dashboard_username: str = "admin"
    dashboard_password: str = ""
    workspace_name: str = "My workspace"
    session_ttl_hours: int = Field(default=12, ge=1, le=168)
    secure_cookies: bool = False
    cookie_name: str = "dataflow_session"

    login_max_attempts: int = Field(default=5, ge=3, le=20)
    login_window_minutes: int = Field(default=15, ge=1, le=120)
    login_block_minutes: int = Field(default=15, ge=1, le=240)

    @field_validator("trusted_origins")
    @classmethod
    def validate_origins(cls, values: list[str]) -> list[str]:
        normalized: list[str] = []
        for origin in values:
            item = origin.strip().rstrip("/")
            if not item.startswith(("http://", "https://")):
                raise ValueError("Trusted origins must be complete http(s) origins.")
            normalized.append(item)
        return list(dict.fromkeys(normalized))

    @property
    def is_production(self) -> bool:
        return self.environment.lower() == "production"

    @cached_property
    def resolved_database_url(self) -> str:
        if self.database_url.strip():
            url = self.database_url.strip()
            if url.startswith("postgres://"):
                return "postgresql+psycopg://" + url[len("postgres://") :]
            if url.startswith("postgresql://"):
                return "postgresql+psycopg://" + url[len("postgresql://") :]
            return url

        path = Path(self.database_path).expanduser().resolve()
        return f"sqlite+pysqlite:///{path.as_posix()}"

    @property
    def database_backend(self) -> str:
        return "postgresql" if self.resolved_database_url.startswith("postgresql+") else "sqlite"


@lru_cache
def get_settings() -> Settings:
    return Settings()
