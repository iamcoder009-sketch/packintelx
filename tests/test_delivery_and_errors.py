"""TDD tests for report delivery, sender isolation, concurrency, and failure handling."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from backend.app.config import Settings
from backend.app.models import Analysis, EmailConnection
from backend.app.security import TokenCipher
from backend.app.services.email_sender import EmailSendResult, GmailOAuthEmailSender
from backend.app.services.n8n_client import N8nClient


def _seed_completed_analysis(
    db: Session, customer_id: str, recipient: str = "managerA@example.com"
) -> Analysis:
    analysis = Analysis(
        customer_id=customer_id,
        company_name="Acme",
        company_website="https://acme.example.com",
        competitors_json=[
            {"name": "C1", "website": "https://c1.example.com"},
            {"name": "C2", "website": "https://c2.example.com"},
        ],
        priorities_json=["pricing"],
        recipient_email=recipient,
        analysis_status="completed",
        report_json={"executive_summary": "Summary"},
        report_markdown="# Summary",
        report_html="<h1>Summary</h1>",
    )
    db.add(analysis)
    db.commit()
    db.refresh(analysis)
    return analysis


def _seed_email_connection(
    db: Session, customer_id: str, sender_email: str, encryption_key: str
) -> EmailConnection:
    cipher = TokenCipher(encryption_key)
    conn = EmailConnection(
        customer_id=customer_id,
        provider="gmail",
        sender_email=sender_email,
        encrypted_access_token=cipher.encrypt(f"access_{sender_email}"),
        encrypted_refresh_token=cipher.encrypt(f"refresh_{sender_email}"),
        token_expiry=datetime.now(UTC) + timedelta(hours=1),
        status="active",
    )
    db.add(conn)
    db.commit()
    db.refresh(conn)
    return conn


def test_deliver_rejects_unconnected_customer_and_same_sender_recipient(
    client: TestClient,
    db_session: Session,
    seeded_customers: dict[str, dict[str, str]],
    test_settings: Settings,
) -> None:
    analysis = _seed_completed_analysis(
        db_session, seeded_customers["a"]["id"], "customerA@gmail.com"
    )
    headers_a = {"Authorization": f"Bearer {seeded_customers['a']['api_key']}"}

    # No email connection yet -> 400
    res_no_conn = client.post(f"/api/v1/analyses/{analysis.id}/deliver", headers=headers_a)
    assert res_no_conn.status_code == 400

    # Connect Gmail A -> recipient == sender must be rejected (422)
    _seed_email_connection(
        db_session,
        seeded_customers["a"]["id"],
        "customerA@gmail.com",
        test_settings.token_encryption_key,
    )
    res_same = client.post(f"/api/v1/analyses/{analysis.id}/deliver", headers=headers_a)
    assert res_same.status_code == 422


def test_deliver_uses_owning_customers_sender_and_blocks_cross_tenant(
    client: TestClient,
    db_session: Session,
    seeded_customers: dict[str, dict[str, str]],
    test_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_email_connection(
        db_session,
        seeded_customers["a"]["id"],
        "customerA@gmail.com",
        test_settings.token_encryption_key,
    )
    _seed_email_connection(
        db_session,
        seeded_customers["b"]["id"],
        "customerB@gmail.com",
        test_settings.token_encryption_key,
    )
    analysis_a = _seed_completed_analysis(
        db_session, seeded_customers["a"]["id"], "managerA@example.com"
    )
    analysis_b = _seed_completed_analysis(
        db_session, seeded_customers["b"]["id"], "managerB@example.com"
    )

    sent_records: list[tuple[str, str]] = []

    def _fake_send_report(
        self, db, connection, recipient_email, subject, markdown_body, html_body
    ) -> EmailSendResult:
        sent_records.append((connection.sender_email, recipient_email))
        return EmailSendResult(
            success=True,
            sender_email=connection.sender_email,
            provider_message_id=f"msg_{connection.sender_email}",
        )

    # Simulate reusable n8n workflow invoking internal dispatch endpoint with zero tokens
    def _fake_trigger_delivery(self, payload: dict) -> dict:
        assert "access_token" not in str(payload)
        assert "refresh_token" not in str(payload)
        dispatch_res = client.post(
            "/api/v1/internal/email/dispatch",
            json={
                "analysis_id": payload["analysis_id"],
                "delivery_request_id": payload["delivery_request_id"],
            },
            headers={"X-Internal-Secret": test_settings.internal_callback_secret},
        )
        assert dispatch_res.status_code == 200
        return dispatch_res.json()

    monkeypatch.setattr(GmailOAuthEmailSender, "send_report", _fake_send_report)
    monkeypatch.setattr(N8nClient, "trigger_delivery", _fake_trigger_delivery)

    headers_a = {"Authorization": f"Bearer {seeded_customers['a']['api_key']}"}
    headers_b = {"Authorization": f"Bearer {seeded_customers['b']['api_key']}"}

    # Customer A cannot trigger delivery for Customer B
    assert (
        client.post(f"/api/v1/analyses/{analysis_b.id}/deliver", headers=headers_a).status_code
        == 404
    )

    # Customer A delivers with recipient override -> sent FROM Gmail A TO overrideA@example.com
    res_a = client.post(
        f"/api/v1/analyses/{analysis_a.id}/deliver",
        json={"recipient_email": "overrideA@example.com"},
        headers=headers_a,
    )
    assert res_a.status_code == 200
    assert res_a.json()["email_delivery_status"] == "sent"
    assert res_a.json()["sender_email_used"] == "customerA@gmail.com"
    assert res_a.json()["recipient_email"] == "overrideA@example.com"

    # Re-delivering already sent analysis returns 409
    assert (
        client.post(f"/api/v1/analyses/{analysis_a.id}/deliver", headers=headers_a).status_code
        == 409
    )

    # Customer B delivers -> sent FROM Gmail B TO managerB@example.com
    res_b = client.post(f"/api/v1/analyses/{analysis_b.id}/deliver", headers=headers_b)
    assert res_b.status_code == 200
    assert res_b.json()["email_delivery_status"] == "sent"
    assert res_b.json()["sender_email_used"] == "customerB@gmail.com"
    assert res_b.json()["recipient_email"] == "managerB@example.com"

    assert sent_records == [
        ("customerA@gmail.com", "overrideA@example.com"),
        ("customerB@gmail.com", "managerB@example.com"),
    ]


def test_email_delivery_failure_keeps_analysis_completed_and_allows_retry(
    client: TestClient,
    db_session: Session,
    seeded_customers: dict[str, dict[str, str]],
    test_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_email_connection(
        db_session,
        seeded_customers["a"]["id"],
        "customerA@gmail.com",
        test_settings.token_encryption_key,
    )
    analysis_a = _seed_completed_analysis(
        db_session, seeded_customers["a"]["id"], "managerA@example.com"
    )

    def _fail_send(
        self, db, connection, recipient_email, subject, markdown_body, html_body
    ) -> EmailSendResult:
        return EmailSendResult(
            success=False,
            sender_email=connection.sender_email,
            error_message="Gmail OAuth token revoked (invalid_grant)",
        )

    def _fake_trigger_delivery(self, payload: dict) -> dict:
        dispatch_res = client.post(
            "/api/v1/internal/email/dispatch",
            json={
                "analysis_id": payload["analysis_id"],
                "delivery_request_id": payload["delivery_request_id"],
            },
            headers={"X-Internal-Secret": test_settings.internal_callback_secret},
        )
        return dispatch_res.json()

    monkeypatch.setattr(GmailOAuthEmailSender, "send_report", _fail_send)
    monkeypatch.setattr(N8nClient, "trigger_delivery", _fake_trigger_delivery)

    headers_a = {"Authorization": f"Bearer {seeded_customers['a']['api_key']}"}
    res = client.post(f"/api/v1/analyses/{analysis_a.id}/deliver", headers=headers_a)
    assert res.status_code == 200
    body = res.json()
    assert body["analysis_status"] == "completed"
    assert body["email_delivery_status"] == "failed"
    assert "invalid_grant" in body["email_delivery_error"]
