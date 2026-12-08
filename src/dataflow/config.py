from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="DATAFLOW_",
        env_file=".env",
        extra="ignore",
    )

    allowed_hosts: list[str] = Field(default_factory=list)
    request_timeout_seconds: float = Field(default=15.0, gt=0, le=60)
    max_response_bytes: int = Field(default=2_000_000, gt=0, le=10_000_000)


@lru_cache
def get_settings() -> Settings:
    return Settings()
