"""QA gap-coverage tests for Plan 002 acceptance criteria not covered by the implementer suite.

Each test targets a user-facing behavior or security invariant that the plan requires but the
implementer tests do not assert directly (replay rejection, pending-state 409s, failed callbacks,
dispatch edge cases, real N8nClient outbound contract, log redaction filter).
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from backend.app.config import Settings
from backend.app.models import Analysis, EmailConnection
from backend.app.security import SecretRedactionFilter, TokenCipher
from backend.app.services import n8n_client as n8n_client_module
from backend.app.services.email_sender import EmailSendResult, GmailOAuthEmailSender
from backend.app.services.n8n_client import N8nClient


def _analysis(
    db: Session,
    customer_id: str,
    *,
    status: str = "completed",
    delivery: str = "not_requested",
    pending_request_id: str | None = None,
    recipient: str = "managerA@example.com",
    company_website: str | None = "https://acme.example.com",
    company_description: str | None = None,
    analysis_status_running_started: datetime | None = None,
) -> Analysis:
    analysis = Analysis(
        customer_id=customer_id,
        company_name="Acme",
        company_website=company_website,
        company_description=company_description,
        competitors_json=[
            {"name": "C1", "website": "https://c1.example.com"},
            {"name": "C2", "website": "https://c2.example.com"},
        ],
        priorities_json=[],
        recipient_email=recipient,
        analysis_status=status,
        report_json={"executive_summary": "S"} if status == "completed" else None,
        report_markdown="# S" if status == "completed" else None,
        report_html="<h1>S</h1>" if status == "completed" else None,
        email_delivery_status=delivery,
        pending_delivery_request_id=pending_request_id,
        running_started_at=analysis_status_running_started,
    )
    db.add(analysis)
    db.commit()
    db.refresh(analysis)
    return analysis


def _connection(db: Session, customer_id: str, sender: str, key: str) -> EmailConnection:
    cipher = TokenCipher(key)
    conn = EmailConnection(
        customer_id=customer_id,
        provider="gmail",
        sender_email=sender,
        encrypted_access_token=cipher.encrypt(f"access_{sender}"),
        encrypted_refresh_token=cipher.encrypt(f"refresh_{sender}"),
        token_expiry=datetime.now(UTC) + timedelta(hours=1),
        status="active",
    )
    db.add(conn)
    db.commit()
    db.refresh(conn)
    return conn


def _internal(test_settings: Settings) -> dict[str, str]:
    return {"X-Internal-Secret": test_settings.internal_callback_secret}


# --- Replay & concurrency invariants (Plan M5b: 409 on replay / pending) ---


def test_dispatch_rejects_replayed_delivery_request_id(
    client: TestClient,
    db_session: Session,
    seeded_customers: dict[str, dict[str, str]],
    test_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _connection(
        db_session,
        seeded_customers["a"]["id"],
        "customerA@gmail.com",
        test_settings.token_encryption_key,
    )
    analysis = _analysis(
        db_session,
        seeded_customers["a"]["id"],
        delivery="pending",
        pending_request_id="req-once",
    )
    monkeypatch.setattr(
        GmailOAuthEmailSender,
        "send_report",
        lambda self, db, connection, recipient_email, subject, markdown_body, html_body: (
            EmailSendResult(
                success=True, sender_email=connection.sender_email, provider_message_id="m1"
            )
        ),
    )
    payload = {"analysis_id": analysis.id, "delivery_request_id": "req-once"}

    first = client.post(
        "/api/v1/internal/email/dispatch", json=payload, headers=_internal(test_settings)
    )
    assert first.status_code == 200
    assert first.json()["email_delivery_status"] == "sent"

    replay = client.post(
        "/api/v1/internal/email/dispatch", json=payload, headers=_internal(test_settings)
    )
    assert replay.status_code == 409


def test_dispatch_with_unknown_analysis_returns_404(
    client: TestClient, test_settings: Settings
) -> None:
    res = client.post(
        "/api/v1/internal/email/dispatch",
        json={"analysis_id": "does-not-exist", "delivery_request_id": "x"},
        headers=_internal(test_settings),
    )
    assert res.status_code == 404


def test_deliver_returns_409_while_delivery_is_pending(
    client: TestClient,
    db_session: Session,
    seeded_customers: dict[str, dict[str, str]],
    test_settings: Settings,
) -> None:
    _connection(
        db_session,
        seeded_customers["a"]["id"],
        "customerA@gmail.com",
        test_settings.token_encryption_key,
    )
    analysis = _analysis(
        db_session, seeded_customers["a"]["id"], delivery="pending", pending_request_id="req-x"
    )
    headers_a = {"Authorization": f"Bearer {seeded_customers['a']['api_key']}"}

    res = client.post(f"/api/v1/analyses/{analysis.id}/deliver", headers=headers_a)
    assert res.status_code == 409


def test_recipient_override_equal_to_sender_is_rejected(
    client: TestClient,
    db_session: Session,
    seeded_customers: dict[str, dict[str, str]],
    test_settings: Settings,
) -> None:
    _connection(
        db_session,
        seeded_customers["a"]["id"],
        "customerA@gmail.com",
        test_settings.token_encryption_key,
    )
    analysis = _analysis(db_session, seeded_customers["a"]["id"], recipient="managerA@example.com")
    headers_a = {"Authorization": f"Bearer {seeded_customers['a']['api_key']}"}

    res = client.post(
        f"/api/v1/analyses/{analysis.id}/deliver",
        json={"recipient_email": "CustomerA@gmail.com"},
        headers=headers_a,
    )
    assert res.status_code == 422
    assert "separate" in res.json()["detail"]
    db_session.refresh(analysis)
    assert analysis.email_delivery_status == "not_requested"


# --- Trigger failure during delivery (must never report sent) ---


def test_deliver_marks_failed_when_n8n_trigger_errors(
    client: TestClient,
    db_session: Session,
    seeded_customers: dict[str, dict[str, str]],
    test_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _connection(
        db_session,
        seeded_customers["a"]["id"],
        "customerA@gmail.com",
        test_settings.token_encryption_key,
    )
    analysis = _analysis(db_session, seeded_customers["a"]["id"])

    def _boom(self, payload: dict) -> dict:
        raise RuntimeError("n8n webhook unreachable")

    monkeypatch.setattr(N8nClient, "trigger_delivery", _boom)
    headers_a = {"Authorization": f"Bearer {seeded_customers['a']['api_key']}"}

    res = client.post(f"/api/v1/analyses/{analysis.id}/deliver", headers=headers_a)
    assert res.status_code == 200
    body = res.json()
    assert body["email_delivery_status"] == "failed"
    assert body["analysis_status"] == "completed"
    assert "n8n webhook unreachable" in body["email_delivery_error"]


def test_dispatch_without_active_connection_marks_failed(
    client: TestClient,
    db_session: Session,
    seeded_customers: dict[str, dict[str, str]],
    test_settings: Settings,
) -> None:
    analysis = _analysis(
        db_session, seeded_customers["a"]["id"], delivery="pending", pending_request_id="req-nc"
    )

    res = client.post(
        "/api/v1/internal/email/dispatch",
        json={"analysis_id": analysis.id, "delivery_request_id": "req-nc"},
        headers=_internal(test_settings),
    )
    assert res.status_code == 200
    body = res.json()
    assert body["email_delivery_status"] == "failed"
    assert "No active email connection" in body["email_delivery_error"]
    assert body["analysis_id"] == analysis.id


# --- Analysis lifecycle edge cases ---


def test_report_endpoint_returns_409_before_completion(
    client: TestClient,
    db_session: Session,
    seeded_customers: dict[str, dict[str, str]],
) -> None:
    analysis = _analysis(db_session, seeded_customers["a"]["id"], status="queued")
    headers_a = {"Authorization": f"Bearer {seeded_customers['a']['api_key']}"}

    res = client.get(f"/api/v1/analyses/{analysis.id}/report?format=json", headers=headers_a)
    assert res.status_code == 409


def test_failed_callback_records_sanitized_error_and_terminal_state(
    client: TestClient,
    db_session: Session,
    seeded_customers: dict[str, dict[str, str]],
    test_settings: Settings,
) -> None:
    analysis = _analysis(
        db_session,
        seeded_customers["a"]["id"],
        status="running",
        analysis_status_running_started=datetime.now(UTC),
    )

    res = client.post(
        "/api/v1/internal/n8n/callback",
        json={
            "analysis_id": analysis.id,
            "status": "failed",
            "error_message": "Gemini quota exceeded Authorization: Bearer sk-leaked-token",
        },
        headers=_internal(test_settings),
    )
    assert res.status_code == 200
    assert res.json()["analysis_status"] == "failed"

    headers_a = {"Authorization": f"Bearer {seeded_customers['a']['api_key']}"}
    detail = client.get(f"/api/v1/analyses/{analysis.id}", headers=headers_a).json()
    assert detail["analysis_status"] == "failed"
    assert "Gemini quota exceeded" in detail["analysis_error"]
    assert "sk-leaked-token" not in detail["analysis_error"]


def test_description_only_analysis_is_accepted_without_website(
    client: TestClient,
    seeded_customers: dict[str, dict[str, str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(N8nClient, "trigger_analysis", lambda self, payload: "exec_desc")
    headers_a = {"Authorization": f"Bearer {seeded_customers['a']['api_key']}"}
    payload = {
        "company_name": "NoSiteCo",
        "company_description": "Private beta analytics product",
        "competitors": [
            {"name": "CompOne", "website": "https://compone.example.com"},
            {"name": "CompTwo", "website": "https://comptwo.example.com"},
        ],
        "recipient_email": "managerA@example.com",
    }

    res = client.post("/api/v1/analyses", json=payload, headers=headers_a)
    assert res.status_code == 202
    body = res.json()
    assert body["analysis_status"] == "running"
    assert body["company_website"] is None


# --- Real N8nClient outbound contract (previously only monkeypatched) ---


def test_n8n_client_posts_analyze_contract_with_webhook_secret(
    test_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    def _handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        captured["body"] = request.read().decode()
        return httpx.Response(202, json={"execution_id": "exec-42"})

    real_client = httpx.Client

    def _client_factory(*args: object, **kwargs: object) -> httpx.Client:
        return real_client(transport=httpx.MockTransport(_handler), timeout=kwargs.get("timeout"))

    monkeypatch.setattr(n8n_client_module.httpx, "Client", _client_factory)

    execution_id = N8nClient(test_settings).trigger_analysis(
        {"analysis_id": "a1", "callback_url": "http://x"}
    )

    assert execution_id == "exec-42"
    assert captured["url"] == test_settings.n8n_webhook_url
    assert captured["headers"]["x-webhook-secret"] == test_settings.n8n_webhook_secret  # type: ignore[index]
    import json

    assert json.loads(captured["body"])["mode"] == "analyze"  # type: ignore[arg-type]


def test_n8n_client_rejects_non_2xx_with_redacted_error(
    test_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text='{"error": "bad", "token": "leaky-value"}')

    real_client = httpx.Client

    def _client_factory(*args: object, **kwargs: object) -> httpx.Client:
        return real_client(transport=httpx.MockTransport(_handler), timeout=kwargs.get("timeout"))

    monkeypatch.setattr(n8n_client_module.httpx, "Client", _client_factory)

    with pytest.raises(RuntimeError) as exc_info:
        N8nClient(test_settings).trigger_delivery({"analysis_id": "a1"})
    assert "401" in str(exc_info.value)
    assert "leaky-value" not in str(exc_info.value)


# --- Log redaction filter (Plan M3: tokens/Authorization never logged) ---


def test_secret_redaction_filter_scrubs_authorization_header_in_log_record() -> None:
    record = logging.LogRecord(
        name="backend.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="Incoming request Authorization: Bearer pk_live_supersecret",
        args=(),
        exc_info=None,
    )
    assert SecretRedactionFilter().filter(record) is True
    assert "pk_live_supersecret" not in record.getMessage()
    assert "[REDACTED]" in record.getMessage()
