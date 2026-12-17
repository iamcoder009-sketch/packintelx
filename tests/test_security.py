"""TDD unit tests for backend.app.security."""

from __future__ import annotations

import pytest
from cryptography.fernet import Fernet

from backend.app.security import (
    TokenCipher,
    hash_api_key,
    redact_secrets,
    validate_public_http_url,
    verify_secret,
)


def test_token_cipher_round_trip() -> None:
    key = Fernet.generate_key().decode()
    cipher = TokenCipher(key)
    plaintext = "ya29.a0AfH6SMC_secret_access_token"
    encrypted = cipher.encrypt(plaintext)
    assert encrypted != plaintext
    assert plaintext not in encrypted
    assert cipher.decrypt(encrypted) == plaintext


def test_token_cipher_rejects_wrong_key() -> None:
    cipher_a = TokenCipher(Fernet.generate_key().decode())
    cipher_b = TokenCipher(Fernet.generate_key().decode())
    encrypted = cipher_a.encrypt("refresh_token_secret")
    with pytest.raises(ValueError, match="decrypt"):
        cipher_b.decrypt(encrypted)


def test_hash_api_key_is_deterministic_and_non_plaintext() -> None:
    raw_key = "pk_live_customer_a_super_secret"
    digest = hash_api_key(raw_key)
    assert digest != raw_key
    assert len(digest) == 64
    assert digest == hash_api_key(raw_key)
    assert verify_secret(digest, hash_api_key(raw_key)) is True
    assert verify_secret(digest, hash_api_key("wrong_key")) is False


def test_redact_secrets_scrubs_bearer_and_tokens() -> None:
    raw = (
        "Authorization: Bearer sk_secret_123 "
        "access_token=ya29.abc123 "
        "refresh_token=1//0gxyz "
        "client_secret=GOCSPX-secret"
    )
    scrubbed = redact_secrets(raw)
    assert "sk_secret_123" not in scrubbed
    assert "ya29.abc123" not in scrubbed
    assert "1//0gxyz" not in scrubbed
    assert "GOCSPX-secret" not in scrubbed
    assert "[REDACTED]" in scrubbed


@pytest.mark.parametrize(
    "valid_url",
    [
        "https://stripe.com",
        "https://www.notion.so/pricing",
        "http://example.com/features",
    ],
)
def test_validate_public_http_url_accepts_public_urls(valid_url: str) -> None:
    assert validate_public_http_url(valid_url) == valid_url


@pytest.mark.parametrize(
    "unsafe_url",
    [
        "ftp://example.com/file",
        "file:///etc/passwd",
        "http://localhost:8000/health",
        "http://127.0.0.1:5678/webhook",
        "http://[::1]:8000/",
        "http://10.0.0.5/internal",
        "http://172.16.0.2/admin",
        "http://192.168.1.10/",
        "http://169.254.169.254/latest/meta-data/",
        "http://backend:8000/api/v1/internal/n8n/callback",
        "http://postgres:5432/",
        "http://n8n:5678/",
    ],
)
def test_validate_public_http_url_blocks_ssrf_and_non_http(unsafe_url: str) -> None:
    with pytest.raises(ValueError):
        validate_public_http_url(unsafe_url)


def test_redact_secrets_scrubs_json_formatted_tokens() -> None:
    raw = '{"access_token": "ya29.secret_tok", "refresh_token": "1//refresh_val"}'
    redacted = redact_secrets(raw)
    assert "ya29.secret_tok" not in redacted
    assert "1//refresh_val" not in redacted
    assert "[REDACTED]" in redacted


def test_validate_public_http_url_blocks_dns_resolving_to_private_ip(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import socket

    def _fake_getaddrinfo(host: str, port: object) -> list:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0))]

    monkeypatch.setattr(socket, "getaddrinfo", _fake_getaddrinfo)
    with pytest.raises(ValueError, match="resolves to a private"):
        validate_public_http_url("https://rebind.example.com")
