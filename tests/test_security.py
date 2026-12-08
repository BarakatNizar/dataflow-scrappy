import socket

import pytest
from fastapi import HTTPException

from dataflow.security import (
    ensure_public_resolution,
    normalize_hostname,
    validate_source_url,
)


def resolved_to(ip: str):
    def fake_getaddrinfo(host: str, port: int, type: int):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]

    return fake_getaddrinfo


def test_rejects_non_https_urls(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", resolved_to("93.184.216.34"))
    with pytest.raises(HTTPException) as error:
        validate_source_url("http://example.com", "example.com")
    assert error.value.status_code == 400


def test_requires_exact_allowlisted_hostname(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", resolved_to("93.184.216.34"))
    with pytest.raises(HTTPException) as error:
        validate_source_url("https://sub.example.com", "example.com")
    assert error.value.status_code == 403


def test_rejects_private_dns_resolution(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", resolved_to("127.0.0.1"))
    with pytest.raises(HTTPException) as error:
        ensure_public_resolution("example.com")
    assert error.value.status_code == 403


@pytest.mark.parametrize(
    "hostname",
    ["localhost", "127.0.0.1", "example.com/path", "-bad.example"],
)
def test_hostname_validation_rejects_invalid_values(hostname):
    with pytest.raises(ValueError):
        normalize_hostname(hostname)


def test_rejects_nonstandard_https_port(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", resolved_to("93.184.216.34"))
    with pytest.raises(HTTPException) as error:
        validate_source_url("https://example.com:8443/data", "example.com")
    assert error.value.status_code == 400
