import ipaddress
import socket
from urllib.parse import urlsplit

from fastapi import HTTPException, status

from dataflow.config import Settings


def validate_source_url(url: str, settings: Settings) -> str:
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

    hostname = parsed.hostname.lower().rstrip(".")
    allowed_hosts = {host.lower().strip().rstrip(".") for host in settings.allowed_hosts}

    if not allowed_hosts or hostname not in allowed_hosts:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="The source host is not allowlisted.",
        )

    try:
        addresses = socket.getaddrinfo(hostname, parsed.port or 443, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The source host could not be resolved.",
        ) from exc

    if not addresses:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The source host did not resolve to an address.",
        )

    for address in {item[4][0] for item in addresses}:
        ip = ipaddress.ip_address(address)
        if not ip.is_global:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="The source host resolves to a non-public address.",
            )

    return hostname
