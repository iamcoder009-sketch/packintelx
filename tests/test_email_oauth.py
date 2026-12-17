"""TDD tests for per-customer Gmail OAuth 2.0 connection & GmailOAuthEmailSender."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.config import Settings
from backend.app.models import EmailConnection
from backend.app.security import TokenCipher
from backend.app.services.email_sender import EmailSendResult, GmailOAuthEmailSender


def test_oauth_start_returns_google_consent_url_with_state(
    client: TestClient, seeded_customers: dict[str, dict[str, str]]
) -> None:
    response = client.get(
        "/api/v1/email/oauth/start",
        headers={"Authorization": f"Bearer {seeded_customers['a']['api_key']}"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["provider"] == "gmail"
    parsed = urlparse(body["authorization_url"])
    assert parsed.netloc == "accounts.google.com"
    params = parse_qs(parsed.query)
    assert "state" in params and len(params["state"][0]) > 16
    assert "https://www.googleapis.com/auth/gmail.send" in params["scope"][0]
    assert params["access_type"][0] == "offline"


def test_oauth_callback_stores_encrypted_tokens_and_rejects_replay(
    client: TestClient,
    db_session: Session,
    seeded_customers: dict[str, dict[str, str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    start_res = client.get(
        "/api/v1/email/oauth/start",
        headers={"Authorization": f"Bearer {seeded_customers['a']['api_key']}"},
    )
    state = parse_qs(urlparse(start_res.json()["authorization_url"]).query)["state"][0]

    def _fake_exchange(self, code: str) -> dict:
        assert code == "google_auth_code_a"
        return {
            "access_token": "ya29.plain_access_a",
            "refresh_token": "1//plain_refresh_a",
            "expires_in": 3600,
        }

    def _fake_userinfo(self, access_token: str) -> str:
        assert access_token == "ya29.plain_access_a"
        return "customerA@gmail.com"

    from backend.app.services.oauth_service import GoogleOAuthService

    monkeypatch.setattr(GoogleOAuthService, "_exchange_code_for_tokens", _fake_exchange)
    monkeypatch.setattr(GoogleOAuthService, "_fetch_user_email", _fake_userinfo)

    cb_res = client.get(f"/api/v1/email/oauth/callback?code=google_auth_code_a&state={state}")
    assert cb_res.status_code == 200
    body = cb_res.json()
    assert body["connected"] is True
    assert body["sender_email"] == "customerA@gmail.com"
    assert "ya29.plain_access_a" not in cb_res.text
    assert "1//plain_refresh_a" not in cb_res.text

    # Verify DB stores ciphertext, never plaintext
    conn = db_session.scalar(
        select(EmailConnection).where(EmailConnection.customer_id == seeded_customers["a"]["id"])
    )
    assert conn is not None
    assert conn.encrypted_access_token != "ya29.plain_access_a"
    assert conn.encrypted_refresh_token != "1//plain_refresh_a"

    # Replaying the same state must fail
    replay_res = client.get(f"/api/v1/email/oauth/callback?code=google_auth_code_a&state={state}")
    assert replay_res.status_code == 400

    # Customer B must NOT see Customer A's connection
    conn_b = client.get(
        "/api/v1/email/connection",
        headers={"Authorization": f"Bearer {seeded_customers['b']['api_key']}"},
    )
    assert conn_b.status_code == 200
    assert conn_b.json()["connected"] is False

    # Customer A can disconnect cleanly
    del_res = client.delete(
        "/api/v1/email/connection",
        headers={"Authorization": f"Bearer {seeded_customers['a']['api_key']}"},
    )
    assert del_res.status_code == 200
    assert del_res.json()["connected"] is False


def test_gmail_sender_refreshes_expired_token_and_sends(
    db_session: Session,
    seeded_customers: dict[str, dict[str, str]],
    test_settings: Settings,
) -> None:
    cipher = TokenCipher(test_settings.token_encryption_key)
    conn = EmailConnection(
        customer_id=seeded_customers["a"]["id"],
        provider="gmail",
        sender_email="customerA@gmail.com",
        encrypted_access_token=cipher.encrypt("expired_access_token"),
        encrypted_refresh_token=cipher.encrypt("valid_refresh_token"),
        token_expiry=datetime.now(UTC) - timedelta(minutes=10),
        status="active",
    )
    db_session.add(conn)
    db_session.commit()

    calls: list[str] = []

    def _mock_transport(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if "oauth2.googleapis.com/token" in str(request.url):
            return httpx.Response(
                200, json={"access_token": "fresh_access_token", "expires_in": 3600}
            )
        if "gmail.googleapis.com/gmail/v1/users/me/messages/send" in str(request.url):
            assert request.headers["Authorization"] == "Bearer fresh_access_token"
            return httpx.Response(200, json={"id": "gmail_msg_123"})
        return httpx.Response(404)

    http_client = httpx.Client(transport=httpx.MockTransport(_mock_transport))
    sender = GmailOAuthEmailSender(settings=test_settings, http_client=http_client)

    result: EmailSendResult = sender.send_report(
        db=db_session,
        connection=conn,
        recipient_email="managerA@example.com",
        subject="Competitive Analysis: Acme",
        markdown_body="# Report",
        html_body="<h1>Report</h1>",
    )
    assert result.success is True
    assert result.provider_message_id == "gmail_msg_123"
    assert result.sender_email == "customerA@gmail.com"
    assert len(calls) == 2
    assert cipher.decrypt(conn.encrypted_access_token) == "fresh_access_token"
