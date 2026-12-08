import json
from datetime import UTC, datetime

import httpx
from bs4 import BeautifulSoup
from fastapi import HTTPException, status
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from dataflow.config import Settings
from dataflow.schemas import ExtractionResult


def _extract_response(
    response: httpx.Response,
    source_url: str,
    settings: Settings,
) -> ExtractionResult:
    if response.status_code >= 400:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"The upstream source returned HTTP {response.status_code}.",
        )

    body = response.content
    content_type = response.headers.get("content-type", "").split(";", maxsplit=1)[0].lower()
    common = {
        "source_url": source_url,
        "content_type": content_type or "application/octet-stream",
        "status_code": response.status_code,
        "extracted_at": datetime.now(UTC).isoformat(),
        "metadata": {"final_url": str(response.url)},
    }

    if "application/json" in content_type or content_type.endswith("+json"):
        try:
            payload = json.loads(body)
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="The upstream response declared JSON but contained invalid JSON.",
            ) from exc
        return ExtractionResult(**common, data=payload)

    if "text/html" in content_type:
        soup = BeautifulSoup(body, "html.parser")
        for element in soup(["script", "style", "noscript", "svg"]):
            element.decompose()
        title = soup.title.get_text(" ", strip=True) if soup.title else None
        text = " ".join(soup.stripped_strings)
        return ExtractionResult(**common, title=title, text=text)

    raise HTTPException(
        status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
        detail=f"Unsupported upstream content type: {content_type or 'unknown'}.",
    )


@retry(
    retry=retry_if_exception_type((httpx.TimeoutException, httpx.TransportError)),
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=0.2, min=0.2, max=1.0),
    reraise=True,
)
async def _fetch(url: str, settings: Settings) -> httpx.Response:
    timeout = httpx.Timeout(settings.request_timeout_seconds)
    limits = httpx.Limits(max_connections=5, max_keepalive_connections=2)

    async with httpx.AsyncClient(
        timeout=timeout,
        limits=limits,
        follow_redirects=False,
        headers={"User-Agent": "DataFlow/0.1 (+https://github.com/BarakatNizar/dataflow-scrappy)"},
    ) as client:
        async with client.stream("GET", url) as upstream:
            body = bytearray()
            if upstream.status_code < 300:
                async for chunk in upstream.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > settings.max_response_bytes:
                        raise HTTPException(
                            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                            detail="The upstream response exceeded the configured size limit.",
                        )

            return httpx.Response(
                status_code=upstream.status_code,
                headers=upstream.headers,
                content=bytes(body),
                request=httpx.Request("GET", url),
            )


async def extract_url(url: str, settings: Settings) -> ExtractionResult:
    try:
        response = await _fetch(url, settings)
    except httpx.TimeoutException as exc:
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail="The source request timed out after retries.",
        ) from exc
    except httpx.TransportError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="The source could not be reached after retries.",
        ) from exc

    if 300 <= response.status_code < 400:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Redirect responses are not followed.",
        )

    return _extract_response(response, url, settings)
