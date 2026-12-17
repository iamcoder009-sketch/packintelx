"""EmailSender protocol and Gmail OAuth 2.0 sender implementation."""

from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Protocol

import httpx
from sqlalchemy.orm import Session

from backend.app.config import Settings
from backend.app.models import EmailConnection
from backend.app.security import TokenCipher, redact_secrets

GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GMAIL_SEND_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"


@dataclass(frozen=True)
class EmailSendResult:
    success: bool
    sender_email: str
    provider_message_id: str | None = None
    error_message: str | None = None


class EmailSender(Protocol):
    """Protocol for per-customer email delivery providers (DIP/OCP)."""

    def send_report(
        self,
        db: Session,
        connection: EmailConnection,
        recipient_email: str,
        subject: str,
        markdown_body: str,
        html_body: str,
    ) -> EmailSendResult: ...


class GmailOAuthEmailSender:
    """Sends competitive analysis reports via the customer's own connected Gmail account."""

    def __init__(self, settings: Settings, http_client: httpx.Client | None = None) -> None:
        self._settings = settings
        self._cipher = TokenCipher(settings.token_encryption_key)
        self._http_client = http_client

    def _get_valid_access_token(self, db: Session, connection: EmailConnection) -> str:
        now = datetime.now(UTC)
        access_token = self._cipher.decrypt(connection.encrypted_access_token)
        expiry = connection.token_expiry
        if expiry is not None and expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=UTC)

        if expiry is not None and expiry > now + timedelta(seconds=60):
            return access_token

        refresh_token = self._cipher.decrypt(connection.encrypted_refresh_token)
        client = self._http_client or httpx.Client(timeout=15.0)
        close_after = self._http_client is None
        try:
            resp = client.post(
                GOOGLE_TOKEN_URL,
                data={
                    "client_id": self._settings.google_client_id,
                    "client_secret": self._settings.google_client_secret,
                    "refresh_token": refresh_token,
                    "grant_type": "refresh_token",
                },
            )
            if resp.status_code != 200:
                detail = redact_secrets(resp.text[:300])
                raise RuntimeError(
                    f"Gmail OAuth token refresh failed ({resp.status_code}): {detail}"
                )
            token_data = resp.json()
            new_access_token = token_data["access_token"]
            expires_in = int(token_data.get("expires_in", 3600))
            connection.encrypted_access_token = self._cipher.encrypt(new_access_token)
            connection.token_expiry = now + timedelta(seconds=expires_in)
            db.add(connection)
            db.commit()
            return new_access_token
        finally:
            if close_after:
                client.close()

    @staticmethod
    def _build_mime_message(
        sender_email: str,
        recipient_email: str,
        subject: str,
        markdown_body: str,
        html_body: str,
    ) -> str:
        message = MIMEMultipart("alternative")
        message["From"] = sender_email
        message["To"] = recipient_email
        message["Subject"] = subject
        message.attach(MIMEText(markdown_body or "Competitive Analysis Report", "plain", "utf-8"))
        message.attach(MIMEText(html_body or "<p>Competitive Analysis Report</p>", "html", "utf-8"))
        return base64.urlsafe_b64encode(message.as_bytes()).decode("ascii")

    def send_report(
        self,
        db: Session,
        connection: EmailConnection,
        recipient_email: str,
        subject: str,
        markdown_body: str,
        html_body: str,
    ) -> EmailSendResult:
        if recipient_email.strip().lower() == connection.sender_email.strip().lower():
            return EmailSendResult(
                success=False,
                sender_email=connection.sender_email,
                error_message="Recipient email must be different from the connected sender email",
            )

        try:
            access_token = self._get_valid_access_token(db, connection)
            raw_mime = self._build_mime_message(
                sender_email=connection.sender_email,
                recipient_email=recipient_email,
                subject=subject,
                markdown_body=markdown_body,
                html_body=html_body,
            )

            client = self._http_client or httpx.Client(timeout=20.0)
            close_after = self._http_client is None
            try:
                resp = client.post(
                    GMAIL_SEND_URL,
                    headers={"Authorization": f"Bearer {access_token}"},
                    json={"raw": raw_mime},
                )
            finally:
                if close_after:
                    client.close()

            if resp.status_code not in {200, 202}:
                detail = redact_secrets(resp.text[:300])
                return EmailSendResult(
                    success=False,
                    sender_email=connection.sender_email,
                    error_message=f"Gmail API send failed ({resp.status_code}): {detail}",
                )

            payload = resp.json()
            return EmailSendResult(
                success=True,
                sender_email=connection.sender_email,
                provider_message_id=payload.get("id"),
            )
        except Exception as exc:  # noqa: BLE001 - boundary: sender must return a sanitized result
            return EmailSendResult(
                success=False,
                sender_email=connection.sender_email,
                error_message=redact_secrets(str(exc)),
            )
