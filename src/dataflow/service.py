import asyncio

from dataflow.config import Settings
from dataflow.extractors import extract_url
from dataflow.security import validate_source_url


async def collect(url: str, allowed_hostname: str, settings: Settings) -> dict:
    await asyncio.to_thread(validate_source_url, url, allowed_hostname)
    return await extract_url(url, settings)
