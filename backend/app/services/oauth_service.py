"""Google OAuth 2.0 account-connection service with single-use CSRF state tokens."""

from __future__ import annotations

import secrets
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

import httpx
from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.config import Settings
from backend.app.models import EmailConnection, OAuthState
from backend.app.security import TokenCipher, hash_api_key, redact_secrets

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://www.googleapis.com/oauth2/v2/userinfo"
GMAIL_SCOPES = (
    "https://www.googleapis.com/auth/gmail.send https://www.googleapis.com/auth/userinfo.email"
)


class GoogleOAuthService:
    """Handles per-customer Gmail OAuth 2.0 linking, token encryption, and disconnection."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._cipher = TokenCipher(settings.token_encryption_key)

    def start_oauth(self, db: Session, customer_id: str) -> str:
        raw_state = secrets.token_urlsafe(32)
        state_record = OAuthState(
            state_hash=hash_api_key(raw_state),
            customer_id=customer_id,
            expires_at=datetime.now(UTC) + timedelta(minutes=15),
        )
        db.add(state_record)
        db.commit()

        params = {
            "client_id": self._settings.google_client_id,
            "redirect_uri": self._settings.google_oauth_redirect_uri,
            "response_type": "code",
            "scope": GMAIL_SCOPES,
            "access_type": "offline",
            "prompt": "consent",
            "state": raw_state,
        }
        return f"{GOOGLE_AUTH_URL}?{urlencode(params)}"

    def _exchange_code_for_tokens(self, code: str) -> dict:
        with httpx.Client(timeout=15.0) as client:
            resp = client.post(
                GOOGLE_TOKEN_URL,
                data={
                    "code": code,
                    "client_id": self._settings.google_client_id,
                    "client_secret": self._settings.google_client_secret,
                    "redirect_uri": self._settings.google_oauth_redirect_uri,
                    "grant_type": "authorization_code",
                },
            )
        if resp.status_code != 200:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"OAuth token exchange failed: {redact_secrets(resp.text[:200])}",
            )
        return resp.json()

    def _fetch_user_email(self, access_token: str) -> str:
        with httpx.Client(timeout=15.0) as client:
            resp = client.get(
                GOOGLE_USERINFO_URL,
                headers={"Authorization": f"Bearer {access_token}"},
            )
        if resp.status_code != 200 or not resp.json().get("email"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Unable to verify Gmail account email from Google userinfo",
            )
        return str(resp.json()["email"])

    def handle_callback(self, db: Session, code: str, state: str) -> EmailConnection:
        now = datetime.now(UTC)
        state_hash = hash_api_key(state)
        state_record = db.scalar(
            select(OAuthState).where(OAuthState.state_hash == state_hash).with_for_update()
        )

        if state_record is None or state_record.used_at is not None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid or already-used OAuth state",
            )

        expires_at = state_record.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        if expires_at < now:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Expired OAuth state",
            )

        state_record.used_at = now
        db.add(state_record)
        db.commit()

        token_data = self._exchange_code_for_tokens(code)
        access_token = token_data.get("access_token")
        refresh_token = token_data.get("refresh_token")
        if not access_token:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Google OAuth response missing access_token",
            )

        sender_email = self._fetch_user_email(access_token)
        expires_in = int(token_data.get("expires_in", 3600))
        token_expiry = now + timedelta(seconds=expires_in)

        existing = db.scalar(
            select(EmailConnection).where(
                EmailConnection.customer_id == state_record.customer_id,
                EmailConnection.provider == "gmail",
            )
        )

        if existing is None:
            if not refresh_token:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        "Google OAuth did not return a refresh_token; "
                        "re-consent with prompt=consent"
                    ),
                )
            existing = EmailConnection(
                customer_id=state_record.customer_id,
                provider="gmail",
                sender_email=sender_email,
                encrypted_access_token=self._cipher.encrypt(access_token),
                encrypted_refresh_token=self._cipher.encrypt(refresh_token),
                token_expiry=token_expiry,
                status="active",
            )
        else:
            existing.sender_email = sender_email
            existing.encrypted_access_token = self._cipher.encrypt(access_token)
            if refresh_token:
                existing.encrypted_refresh_token = self._cipher.encrypt(refresh_token)
            existing.token_expiry = token_expiry
            existing.status = "active"

        db.add(existing)
        db.commit()
        db.refresh(existing)
        return existing

    @staticmethod
    def get_connection(db: Session, customer_id: str) -> EmailConnection | None:
        return db.scalar(
            select(EmailConnection).where(
                EmailConnection.customer_id == customer_id,
                EmailConnection.provider == "gmail",
                EmailConnection.status == "active",
            )
        )

    @staticmethod
    def disconnect(db: Session, customer_id: str) -> bool:
        existing = db.scalar(
            select(EmailConnection).where(
                EmailConnection.customer_id == customer_id,
                EmailConnection.provider == "gmail",
            )
        )
        if existing is None:
            return False
        db.delete(existing)
        db.commit()
        return True
