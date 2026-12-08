from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="DATAFLOW_",
        env_file=".env",
        extra="ignore",
    )

    environment: str = "development"
    database_path: str = "./data/dataflow.sqlite3"
    allowed_hosts: list[str] = Field(default_factory=list)
    trusted_origins: list[str] = Field(default_factory=list)
    request_timeout_seconds: float = Field(default=15.0, gt=0, le=60)
    max_response_bytes: int = Field(default=2_000_000, gt=0, le=10_000_000)
    max_concurrent_extractions: int = Field(default=4, ge=1, le=32)
    dashboard_username: str = "admin"
    dashboard_password: str = ""
    session_ttl_hours: int = Field(default=12, ge=1, le=168)
    secure_cookies: bool = False
    login_max_attempts: int = Field(default=5, ge=3, le=20)
    login_window_minutes: int = Field(default=15, ge=1, le=120)

    @property
    def is_production(self) -> bool:
        return self.environment.lower() == "production"


@lru_cache
def get_settings() -> Settings:
    return Settings()
