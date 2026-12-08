from dataflow.config import Settings
from dataflow.extractors import extract_url
from dataflow.schemas import ExtractionResult
from dataflow.security import validate_source_url


async def collect(url: str, settings: Settings) -> ExtractionResult:
    validate_source_url(url, settings)
    return await extract_url(url, settings)
