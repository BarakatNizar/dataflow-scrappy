import asyncio
import urllib.parse

from dataflow.config import Settings
from dataflow.extractors import extract_url
from dataflow.security import (
    normalize_hostname,
    resolve_public_addresses,
    validate_source_url,
)


async def collect(url: str, allowed_hostname: str, settings: Settings) -> dict:
    parsed = urllib.parse.urlsplit(url)
    try:
        hostname = normalize_hostname(parsed.hostname or "")
    except ValueError as exc:
        from fastapi import HTTPException, status

        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The source URL contains an invalid hostname.",
        ) from exc

    resolved_addresses = await asyncio.to_thread(resolve_public_addresses, hostname)
    validate_source_url(url, allowed_hostname, resolved_addresses)

    # The validated addresses are also supplied to the HTTP connector. It cannot
    # perform a second DNS lookup, closing the DNS rebinding check/use gap.
    return await extract_url(url, settings, hostname, resolved_addresses)
