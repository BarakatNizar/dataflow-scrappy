import socket

import pytest
from fastapi import HTTPException

from dataflow.config import Settings
from dataflow.security import validate_source_url


def test_rejects_non_https_url() -> None:
    settings = Settings(allowed_hosts=["example.com"])
    with pytest.raises(HTTPException) as error:
        validate_source_url("http://example.com/data", settings)
    assert error.value.status_code == 400


def test_rejects_host_not_in_allowlist(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings(allowed_hosts=["allowed.example"])
    with pytest.raises(HTTPException) as error:
        validate_source_url("https://other.example/data", settings)
    assert error.value.status_code == 403


def test_rejects_private_resolution(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings(allowed_hosts=["example.com"])
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))],
    )
    with pytest.raises(HTTPException) as error:
        validate_source_url("https://example.com/data", settings)
    assert error.value.status_code == 403
