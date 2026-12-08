import hashlib
import hmac
import ipaddress
import re
import secrets
import socket
import urllib.parse
from datetime import UTC, datetime

from fastapi import HTTPException, status
from pwdlib import PasswordHash

_PASSWORD_HASHER = PasswordHash.recommended()
DUMMY_PASSWORD_HASH = _PASSWORD_HASHER.hash("dataflow-password-timing-placeholder")
_HOST_PATTERN = re.compile(
    r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}\Z"
)
SENSITIVE_QUERY_KEYS = {
    "access_token",
    "api_key",
    "apikey",
    "auth",
    "authorization",
    "key",
    "password",
    "secret",
    "session",
    "sessionid",
    "token",
}


def utc_now() -> datetime:
    return datetime.now(UTC)


def timestamp(value: datetime | None = None) -> str:
    return (value or utc_now()).isoformat()


def parse_timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed


def normalize_hostname(hostname: str) -> str:
    host = hostname.strip().lower().rstrip(".")
    try:
        host = host.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise ValueError("The hostname is not valid.") from exc
    if not _HOST_PATTERN.fullmatch(host):
        raise ValueError("Enter a public DNS hostname, such as example.com.")
    return host


def resolve_public_addresses(hostname: str) -> list[str]:
    try:
        records = socket.getaddrinfo(
            hostname,
            443,
            family=socket.AF_UNSPEC,
            type=socket.SOCK_STREAM,
        )
    except socket.gaierror as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The source host could not be resolved.",
        ) from exc

    addresses = sorted({record[4][0].split("%", maxsplit=1)[0] for record in records})
    if not addresses:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The source host did not resolve to an address.",
        )

    for address in addresses:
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

    return addresses


def validate_source_url(
    url: str,
    allowed_hostname: str,
    resolved_addresses: list[str],
) -> str:
    parsed = urllib.parse.urlsplit(url)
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
    if not resolved_addresses:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The source host has no validated public addresses.",
        )

    for address in resolved_addresses:
        if not ipaddress.ip_address(address).is_global:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="The source host resolves to a non-public address.",
            )
    return hostname


def validate_new_source(hostname: str) -> tuple[str, list[str]]:
    try:
        normalized = normalize_hostname(hostname)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    addresses = resolve_public_addresses(normalized)
    return normalized, addresses


def sanitize_url(url: str) -> str:
    parsed = urllib.parse.urlsplit(url)
    hostname = parsed.hostname or ""
    if ":" in hostname and not hostname.startswith("["):
        hostname = f"[{hostname}]"
    try:
        port = parsed.port
    except ValueError:
        port = None
    netloc = f"{hostname}:{port}" if port is not None else hostname

    query_items = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
    sanitized = [
        (key, "[REDACTED]" if key.lower() in SENSITIVE_QUERY_KEYS else value)
        for key, value in query_items
    ]
    return urllib.parse.urlunsplit(
        (
            parsed.scheme,
            netloc,
            parsed.path,
            urllib.parse.urlencode(sanitized),
            "",
        )
    )


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def generate_session_token() -> str:
    return secrets.token_urlsafe(48)


def hash_password(password: str) -> str:
    return _PASSWORD_HASHER.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _PASSWORD_HASHER.verify(password, password_hash)
    except Exception:
        return False


def verify_admin_token(candidate: str, expected: str) -> bool:
    return hmac.compare_digest(candidate.encode("utf-8"), expected.encode("utf-8"))


def login_identity_key(username: str, remote_ip: str | None) -> str:
    identity = f"{username.strip().casefold()}|{remote_ip or 'unknown'}"
    return hash_token(identity)
