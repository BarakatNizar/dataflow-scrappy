from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl


class ExtractionRequest(BaseModel):
    url: HttpUrl


class ExtractionOutput(BaseModel):
    id: str
    status: Literal["succeeded", "failed"]
    source_url: str
    content_type: str | None = None
    upstream_status: int | None = None
    title: str | None = None
    text: str | None = None
    data: Any | None = None
    error: str | None = None
    created_at: str
    finished_at: str | None = None
    duration_ms: int | None = None


class SourceCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(min_length=2, max_length=80)
    hostname: str = Field(min_length=3, max_length=253)


class SourceRead(BaseModel):
    id: str
    name: str
    hostname: str
    enabled: bool | int
    created_at: str


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=256)
