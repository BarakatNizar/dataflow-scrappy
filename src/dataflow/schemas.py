from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, HttpUrl


class ExtractionRequest(BaseModel):
    url: HttpUrl


class ExtractionOutput(BaseModel):
    id: str
    status: Literal["queued", "running", "succeeded", "failed"]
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


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=256)


class PasswordChangeRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=12, max_length=256)


class WorkspaceCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)


class MemberCreate(BaseModel):
    username: str = Field(min_length=3, max_length=80, pattern=r"^[a-zA-Z0-9._-]+$")
    display_name: str = Field(min_length=2, max_length=120)
    email: EmailStr | None = None
    password: str = Field(min_length=12, max_length=256)
    role: Literal["admin", "member"] = "member"


class MemberRoleUpdate(BaseModel):
    role: Literal["admin", "member"]


class ApiKeyCreate(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    scopes: list[Literal["extractions:create", "extractions:read", "sources:read"]] = Field(
        min_length=1,
        max_length=3,
    )
    expires_in_days: int | None = Field(default=90, ge=1, le=365)


class SourceRead(BaseModel):
    id: str
    name: str
    hostname: str
    enabled: bool
    created_at: str
