from typing import Any

from pydantic import BaseModel, Field, HttpUrl


class ExtractionRequest(BaseModel):
    url: HttpUrl


class ExtractionResult(BaseModel):
    source_url: str
    content_type: str
    status_code: int
    extracted_at: str
    title: str | None = None
    text: str | None = None
    data: Any | None = None
    metadata: dict[str, str] = Field(default_factory=dict)
