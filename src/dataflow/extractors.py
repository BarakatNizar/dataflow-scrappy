import asyncio
import ipaddress
import json
import socket
from typing import Any

import aiohttp
import httpx
from bs4 import BeautifulSoup
from fastapi import HTTPException, status
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from dataflow.config import Settings


class PinnedResolver(aiohttp.abc.AbstractResolver):
    """Resolve only to the addresses already checked by the SSRF policy."""

    def __init__(self, hostname: str, addresses: list[str]) -> None:
        self.hostname = hostname
        self.addresses = addresses

    async def resolve(
        self,
        host: str,
        port: int = 0,
        family: int = socket.AF_INET,
    ) -> list[dict[str, Any]]:
        if host.lower().rstrip(".") != self.hostname:
            raise OSError("The HTTP client attempted to resolve an unexpected host.")

        results: list[dict[str, Any]] = []
        for address in self.addresses:
            ip = ipaddress.ip_address(address)
            address_family = socket.AF_INET6 if ip.version == 6 else socket.AF_INET
            if family not in (socket.AF_UNSPEC, address_family):
                continue
            results.append(
                {
                    "hostname": host,
                    "host": address,
                    "port": port,
                    "family": address_family,
                    "proto": 0,
                    "flags": 0,
                }
            )
        if not results:
            raise OSError("No validated address matches the requested address family.")
        return results

    async def close(self) -> None:
        return None


def _extract_response(response: httpx.Response) -> dict:
    if response.status_code >= 400:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"The upstream source returned HTTP {response.status_code}.",
        )

    body = response.content
    content_type = response.headers.get("content-type", "").split(";", maxsplit=1)[0].lower()
    common = {
        "content_type": content_type or "application/octet-stream",
        "upstream_status": response.status_code,
    }

    if "application/json" in content_type or content_type.endswith("+json"):
        try:
            payload = json.loads(body)
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise HTTPException(
                status_code=422,
                detail="The upstream response declared JSON but contained invalid JSON.",
            ) from exc
        return {**common, "data": payload}

    if "text/html" in content_type:
        soup = BeautifulSoup(body, "html.parser")
        for element in soup(["script", "style", "noscript", "svg"]):
            element.decompose()
        title = soup.title.get_text(" ", strip=True) if soup.title else None
        text = " ".join(soup.stripped_strings)
        return {**common, "title": title, "text": text}

    raise HTTPException(
        status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
        detail=f"Unsupported upstream content type: {content_type or 'unknown'}.",
    )


@retry(
    retry=retry_if_exception_type((aiohttp.ClientError, asyncio.TimeoutError)),
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=0.25, min=0.25, max=2.0),
    reraise=True,
)
async def _fetch_pinned(
    url: str,
    settings: Settings,
    hostname: str,
    resolved_addresses: list[str],
) -> httpx.Response:
    resolver = PinnedResolver(hostname, resolved_addresses)
    timeout = aiohttp.ClientTimeout(
        total=settings.request_timeout_seconds,
        connect=min(settings.request_timeout_seconds, 10.0),
        sock_read=settings.request_timeout_seconds,
    )
    connector = aiohttp.TCPConnector(
        resolver=resolver,
        use_dns_cache=False,
        limit=1,
        ssl=True,
    )
    headers = {
        "User-Agent": "DataFlow/1.0 (+https://github.com/BarakatNizar/dataflow-scrappy)",
        "Accept": "application/json, text/html;q=0.9, */*;q=0.1",
        "Accept-Encoding": "gzip, deflate",
    }

    async with aiohttp.ClientSession(
        connector=connector,
        timeout=timeout,
        headers=headers,
        trust_env=False,
        auto_decompress=True,
    ) as client:
        async with client.get(url, allow_redirects=False) as upstream:
            if 300 <= upstream.status < 400:
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="Redirect responses are not followed.",
                )
            body = bytearray()
            if upstream.status < 300:
                async for chunk in upstream.content.iter_chunked(64 * 1024):
                    body.extend(chunk)
                    if len(body) > settings.max_response_bytes:
                        raise HTTPException(
                            status_code=413,
                            detail="The upstream response exceeded the configured size limit.",
                        )

            return httpx.Response(
                status_code=upstream.status,
                headers=dict(upstream.headers),
                content=bytes(body),
                request=httpx.Request("GET", url),
            )


async def extract_url(
    url: str,
    settings: Settings,
    hostname: str,
    resolved_addresses: list[str],
) -> dict:
    try:
        response = await _fetch_pinned(url, settings, hostname, resolved_addresses)
    except asyncio.TimeoutError as exc:
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail="The source request timed out after retries.",
        ) from exc
    except aiohttp.ClientError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="The source could not be reached after retries.",
        ) from exc
    return _extract_response(response)
