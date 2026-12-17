"""Server-side customer API-key authentication and internal webhook secret verification."""

from __future__ import annotations

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.config import Settings, get_settings
from backend.app.database import get_db
from backend.app.models import Customer
from backend.app.security import hash_api_key, verify_secret


def _extract_api_key(
    authorization: str | None,
    x_api_key: str | None,
) -> str | None:
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
        if token:
            return token
    if x_api_key and x_api_key.strip():
        return x_api_key.strip()
    return None


def get_current_customer(
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    db: Session = Depends(get_db),
) -> Customer:
    """Resolve authenticated customer strictly from server-side hashed API key."""
    raw_key = _extract_api_key(authorization, x_api_key)
    if not raw_key:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing API key",
        )

    key_hash = hash_api_key(raw_key)
    customer = db.scalar(select(Customer).where(Customer.api_key_hash == key_hash))
    if customer is None or not verify_secret(customer.api_key_hash, key_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid API key",
        )
    return customer


def verify_internal_secret(
    x_internal_secret: str | None = Header(default=None, alias="X-Internal-Secret"),
    settings: Settings = Depends(get_settings),
) -> None:
    """Verify shared internal secret for n8n -> backend callbacks and dispatch calls."""
    if not x_internal_secret or not verify_secret(
        settings.internal_callback_secret, x_internal_secret
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid internal secret",
        )
