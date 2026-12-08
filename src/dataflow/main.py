from fastapi import FastAPI

from dataflow.config import get_settings
from dataflow.schemas import ExtractionRequest, ExtractionResult
from dataflow.service import collect

app = FastAPI(
    title="DataFlow API",
    description="An allowlist-based API for resilient JSON and HTML extraction.",
    version="0.1.0",
)


@app.get("/health", tags=["Operations"])
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post(
    "/api/v1/extractions",
    response_model=ExtractionResult,
    tags=["Extractions"],
)
async def create_extraction(
    request: ExtractionRequest,
) -> ExtractionResult:
    return await collect(str(request.url), get_settings())
