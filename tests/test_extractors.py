import asyncio
import socket

import httpx
import pytest
from fastapi import HTTPException

from dataflow.extractors import PinnedResolver, _extract_response


def test_extracts_json_response():
    response = httpx.Response(
        200,
        headers={"content-type": "application/json"},
        json={"items": [1, 2, 3]},
    )
    extracted = _extract_response(response)
    assert extracted["data"] == {"items": [1, 2, 3]}
    assert extracted["upstream_status"] == 200


def test_extracts_html_text_and_title():
    response = httpx.Response(
        200,
        headers={"content-type": "text/html"},
        text="<html><title>Catalog</title><script>hidden()</script><p>Useful data</p></html>",
    )
    extracted = _extract_response(response)
    assert extracted["title"] == "Catalog"
    assert extracted["text"] == "Catalog Useful data"


def test_rejects_unsupported_content_type():
    response = httpx.Response(200, headers={"content-type": "image/png"}, content=b"")
    with pytest.raises(HTTPException) as error:
        _extract_response(response)
    assert error.value.status_code == 415


def test_rejects_invalid_upstream_json():
    response = httpx.Response(
        200,
        headers={"content-type": "application/json"},
        content=b"{invalid",
    )
    with pytest.raises(HTTPException) as error:
        _extract_response(response)
    assert error.value.status_code == 422


def test_pinned_resolver_returns_only_prevalidated_public_addresses():
    resolver = PinnedResolver(
        "example.com",
        ["93.184.216.34", "2606:4700:4700::1111"],
    )
    results = asyncio.run(resolver.resolve("example.com", 443, socket.AF_UNSPEC))
    assert {item["host"] for item in results} == {
        "93.184.216.34",
        "2606:4700:4700::1111",
    }


def test_pinned_resolver_respects_ipv4_family():
    resolver = PinnedResolver(
        "example.com",
        ["93.184.216.34", "2606:4700:4700::1111"],
    )
    results = asyncio.run(resolver.resolve("example.com", 443, socket.AF_INET))
    assert [item["host"] for item in results] == ["93.184.216.34"]


def test_pinned_resolver_refuses_a_different_hostname():
    resolver = PinnedResolver("example.com", ["93.184.216.34"])
    with pytest.raises(OSError):
        asyncio.run(resolver.resolve("attacker.example", 443, socket.AF_UNSPEC))


def test_pinned_resolver_fails_closed_for_unavailable_address_family():
    resolver = PinnedResolver("example.com", ["93.184.216.34"])
    with pytest.raises(OSError):
        asyncio.run(resolver.resolve("example.com", 443, socket.AF_INET6))
