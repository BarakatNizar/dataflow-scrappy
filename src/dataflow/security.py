import ipaddress
import re
import socket
from urllib.parse import urlsplit

from fastapi import HTTPException, status


_HOST_PATTERN = re.compile(
    r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}\Z"
)


def normalize_hostname(hostname: str) -> str:
    host = hostname.strip().lower().rstrip(".")
    try:
        host = host.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise ValueError("The hostname is not valid.") from exc
    if not _HOST_PATTERN.fullmatch(host):
        raise ValueError("Enter a valid public DNS hostname, such as example.com.")
    return host


def ensure_public_resolution(hostname: str, port: int = 443) -> None:
    try:
        addresses = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The source host could not be resolved.",
        ) from exc

    resolved = {item[4][0] for item in addresses}
    if not resolved:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The source host did not resolve to an address.",
        )

    for address in resolved:
        try:
            ip = ipaddress.ip_address(address)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="The source host returned an invalid network address.",
            ) from exc
        if not ip.is_global:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="The source host resolves to a non-public address.",
            )


def validate_source_url(url: str, allowed_hostname: str) -> str:
    parsed = urlsplit(url)

    if parsed.scheme != "https":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only HTTPS source URLs are supported.",
        )

    if not parsed.hostname or parsed.username or parsed.password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The source URL is invalid.",
        )

    try:
        hostname = normalize_hostname(parsed.hostname)
        port = parsed.port
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The source URL contains an invalid hostname or port.",
        ) from exc

    if port not in (None, 443):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only the standard HTTPS port (443) is supported.",
        )

    if hostname != allowed_hostname:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="The source host is not allowlisted.",
        )

    ensure_public_resolution(hostname, 443)
    return hostname


def validate_new_source(hostname: str) -> str:
    try:
        normalized = normalize_hostname(hostname)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    ensure_public_resolution(normalized, 443)
    return normalized
