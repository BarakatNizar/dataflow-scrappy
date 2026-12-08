import httpx
import pytest

from dataflow.config import Settings
from dataflow.extractors import _extract_response


def make_response(body: bytes, content_type: str) -> httpx.Response:
    request = httpx.Request("GET", "https://example.com")
    return httpx.Response(
        200,
        headers={"content-type": content_type},
        content=body,
        request=request,
    )


def test_extracts_json_payload() -> None:
    result = _extract_response(
        make_response(b'{"items":[1,2]}', "application/json"),
        "https://example.com/data",
        Settings(),
    )
    assert result.data == {"items": [1, 2]}
    assert result.title is None


def test_extracts_html_title_and_text() -> None:
    result = _extract_response(
        make_response(
            b"<html><head><title>Example</title></head><body><p>Hello</p><script>bad()</script></body></html>",
            "text/html",
        ),
        "https://example.com",
        Settings(),
    )
    assert result.title == "Example"
    assert "Hello" in (result.text or "")
    assert "bad()" not in (result.text or "")
