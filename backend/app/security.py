"""Security utilities: token encryption, API key hashing, secret redaction, SSRF URL checks."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import logging
import re
import secrets
import socket
from urllib.parse import urlparse

from cryptography.fernet import Fernet, InvalidToken

BLOCKED_HOSTNAMES = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "backend",
        "postgres",
        "n8n",
        "redis",
        "metadata.google.internal",
    }
)

_SECRET_PATTERNS = [
    re.compile(r"(Bearer\s+)[^\s\"']+", re.IGNORECASE),
    re.compile(
        r"([\"']?(?:access_token|refresh_token|client_secret|api_key|token|password|authorization)[\"']?\s*[=:]\s*[\"']?)[^\s\"'&,{}]+",
        re.IGNORECASE,
    ),
]


class TokenCipher:
    """Symmetric authenticated encryption (Fernet) for OAuth tokens at rest."""

    def __init__(self, key: str) -> None:
        try:
            self._fernet = Fernet(key.encode("utf-8"))
        except Exception as exc:
            raise ValueError("Invalid TOKEN_ENCRYPTION_KEY for Fernet cipher") from exc

    def encrypt(self, plaintext: str) -> str:
        return self._fernet.encrypt(plaintext.encode("utf-8")).decode("utf-8")

    def decrypt(self, ciphertext: str) -> str:
        try:
            return self._fernet.decrypt(ciphertext.encode("utf-8")).decode("utf-8")
        except InvalidToken as exc:
            raise ValueError("Unable to decrypt token with configured key") from exc


def hash_api_key(raw_key: str) -> str:
    """Return deterministic SHA-256 hex digest for API keys and single-use OAuth states."""
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def generate_api_key(prefix: str = "pk_live_") -> str:
    """Generate a high-entropy customer API key."""
    return f"{prefix}{secrets.token_urlsafe(32)}"


def verify_secret(expected: str, provided: str) -> bool:
    """Constant-time string comparison for secrets and hashes."""
    return hmac.compare_digest(expected.encode("utf-8"), provided.encode("utf-8"))


def redact_secrets(text: str) -> str:
    """Scrub Bearer tokens and sensitive key=value pairs from logs and error messages."""
    redacted = text
    for pattern in _SECRET_PATTERNS:
        redacted = pattern.sub(r"\1[REDACTED]", redacted)
    return redacted


class SecretRedactionFilter(logging.Filter):
    """Logging filter that redacts secrets before log emission."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_secrets(record.msg)
        if record.args:
            record.args = tuple(
                redact_secrets(arg) if isinstance(arg, str) else arg for arg in record.args
            )
        return True


def _is_disallowed_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_public_http_url(url: str) -> str:
    """Validate that a URL is a public http(s) URL and block SSRF/internal targets."""
    cleaned = url.strip()
    parsed = urlparse(cleaned)

    if parsed.scheme not in {"http", "https"}:
        raise ValueError("URL must use http or https scheme")

    hostname = (parsed.hostname or "").strip().lower()
    if not hostname:
        raise ValueError("URL must include a valid hostname")

    if hostname in BLOCKED_HOSTNAMES or hostname.endswith((".local", ".internal")):
        raise ValueError(f"URL hostname '{hostname}' is not allowed")

    try:
        ip = ipaddress.ip_address(hostname)
    except ValueError:
        ip = None

    if ip is not None:
        if _is_disallowed_ip(ip):
            raise ValueError("Private, loopback, or reserved IP addresses are not allowed")
    else:
        if "." not in hostname:
            raise ValueError("URL hostname must be a public domain name")
        try:
            addr_infos = socket.getaddrinfo(hostname, None)
        except OSError:
            addr_infos = []
        for info in addr_infos:
            resolved_ip = ipaddress.ip_address(info[4][0])
            if _is_disallowed_ip(resolved_ip):
                raise ValueError(
                    f"URL hostname '{hostname}' resolves to a private, loopback, "
                    "or reserved IP address"
                )

    return cleaned
