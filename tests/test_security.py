import socket

import pytest
from fastapi import HTTPException

from dataflow.security import (
    hash_password,
    normalize_hostname,
    resolve_public_addresses,
    sanitize_url,
    validate_source_url,
    verify_password,
)


def resolved_to(*ips: str):
    def fake_getaddrinfo(host: str, port: int, family: int, type: int):
        records = []
        for ip in ips:
            address_family = socket.AF_INET6 if ":" in ip else socket.AF_INET
            if family in (socket.AF_UNSPEC, address_family):
                sockaddr = (ip, port, 0, 0) if address_family == socket.AF_INET6 else (ip, port)
                records.append((address_family, socket.SOCK_STREAM, 6, "", sockaddr))
        return records

    return fake_getaddrinfo


def test_rejects_non_https_urls():
    with pytest.raises(HTTPException) as error:
        validate_source_url("http://example.com", "example.com", ["93.184.216.34"])
    assert error.value.status_code == 400


def test_requires_exact_allowlisted_hostname():
    with pytest.raises(HTTPException) as error:
        validate_source_url(
            "https://sub.example.com",
            "example.com",
            ["93.184.216.34"],
        )
    assert error.value.status_code == 403


def test_rejects_nonstandard_https_port():
    with pytest.raises(HTTPException) as error:
        validate_source_url(
            "https://example.com:8443/data",
            "example.com",
            ["93.184.216.34"],
        )
    assert error.value.status_code == 400


def test_rejects_userinfo_even_when_hostname_is_allowed():
    with pytest.raises(HTTPException) as error:
        validate_source_url(
            "https://user:password@example.com/catalog",
            "example.com",
            ["93.184.216.34"],
        )
    assert error.value.status_code == 400


def test_rejects_missing_validated_addresses():
    with pytest.raises(HTTPException) as error:
        validate_source_url("https://example.com/catalog", "example.com", [])
    assert error.value.status_code == 400


def test_resolves_all_addresses_and_rejects_mixed_public_private_answers(monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        resolved_to("93.184.216.34", "10.0.0.10"),
    )
    with pytest.raises(HTTPException) as error:
        resolve_public_addresses("example.com")
    assert error.value.status_code == 403


def test_returns_only_public_addresses(monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        resolved_to("93.184.216.34", "2606:4700:4700::1111"),
    )
    assert resolve_public_addresses("example.com") == [
        "2606:4700:4700::1111",
        "93.184.216.34",
    ]


@pytest.mark.parametrize(
    "hostname",
    ["localhost", "127.0.0.1", "example.com/path", "-bad.example", "example.com:443"],
)
def test_hostname_validation_rejects_invalid_values(hostname):
    with pytest.raises(ValueError):
        normalize_hostname(hostname)


def test_normalizes_idna_and_trailing_dot():
    assert normalize_hostname("BÜCHER.example.") == "xn--bcher-kva.example"


def test_sanitizes_credentials_in_query_string():
    safe = sanitize_url(
        "https://example.com/items?category=books&api_key=secret&token=private#section"
    )
    assert safe == (
        "https://example.com/items?category=books&api_key=%5BREDACTED%5D"
        "&token=%5BREDACTED%5D"
    )


def test_sanitizer_removes_url_userinfo_before_persisting():
    safe = sanitize_url(
        "https://alice:super-secret@example.com:8443/catalog?token=private"
    )
    assert safe == "https://example.com:8443/catalog?token=%5BREDACTED%5D"
    assert "alice" not in safe
    assert "super-secret" not in safe


def test_sanitizer_preserves_bracketed_ipv6_authority():
    safe = sanitize_url("https://user:password@[2606:4700:4700::1111]/items")
    assert safe == "https://[2606:4700:4700::1111]/items"


def test_password_hash_is_not_the_plaintext_and_verifies():
    encoded = hash_password("a-long-test-password")
    assert encoded != "a-long-test-password"
    assert verify_password("a-long-test-password", encoded)
    assert not verify_password("wrong-password", encoded)
