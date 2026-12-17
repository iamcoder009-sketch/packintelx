"""TDD tests for analysis lifecycle, n8n callbacks, stale-running timeout, and tenant isolation."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from backend.app.config import Settings
from backend.app.models import Analysis
from backend.app.services.n8n_client import N8nClient


def _sample_payload(company: str = "Acme", recipient: str = "managerA@example.com") -> dict:
    return {
        "company_name": company,
        "company_website": "https://acme.example.com",
        "company_description": "Cloud packaging analytics",
        "competitors": [
            {"name": "CompOne", "website": "https://compone.example.com"},
            {"name": "CompTwo", "website": "https://comptwo.example.com"},
        ],
        "priorities": ["pricing", "features"],
        "recipient_email": recipient,
    }


def test_create_analysis_triggers_n8n_and_handles_callbacks_and_isolation(
    client: TestClient,
    seeded_customers: dict[str, dict[str, str]],
    test_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    triggered: list[dict] = []

    def _fake_trigger_analyze(self, payload: dict) -> str | None:
        triggered.append(payload)
        return "exec_101"

    monkeypatch.setattr(N8nClient, "trigger_analysis", _fake_trigger_analyze)

    headers_a = {"Authorization": f"Bearer {seeded_customers['a']['api_key']}"}
    headers_b = {"Authorization": f"Bearer {seeded_customers['b']['api_key']}"}

    # Customer A submits analysis before connecting email (allowed)
    create_res = client.post("/api/v1/analyses", json=_sample_payload(), headers=headers_a)
    assert create_res.status_code == 202
    created = create_res.json()
    analysis_id = created["id"]
    assert created["analysis_status"] == "running"
    assert created["email_delivery_status"] == "not_requested"
    assert len(triggered) == 1

    # Customer B cannot view Customer A's analysis or report
    assert client.get(f"/api/v1/analyses/{analysis_id}", headers=headers_b).status_code == 404
    assert (
        client.get(
            f"/api/v1/analyses/{analysis_id}/report?format=json", headers=headers_b
        ).status_code
        == 404
    )

    # Internal callback rejects missing/wrong secret
    bad_cb = client.post(
        "/api/v1/internal/n8n/callback",
        json={"analysis_id": analysis_id, "status": "completed"},
        headers={"X-Internal-Secret": "wrong-secret"},
    )
    assert bad_cb.status_code == 401

    # Internal callback marks completed with structured JSON + HTML + Markdown
    good_cb = client.post(
        "/api/v1/internal/n8n/callback",
        json={
            "analysis_id": analysis_id,
            "status": "completed",
            "n8n_execution_id": "exec_101",
            "report_json": {
                "executive_summary": "Acme leads on SMB pricing",
                "sources": ["https://acme.example.com"],
            },
            "report_markdown": "# Executive Summary\nAcme leads.",
            "report_html": "<h1>Executive Summary</h1><p>Acme leads.</p>",
        },
        headers={"X-Internal-Secret": test_settings.internal_callback_secret},
    )
    assert good_cb.status_code == 200

    # Late/duplicate failed callback must NOT overwrite completed analysis
    late_cb = client.post(
        "/api/v1/internal/n8n/callback",
        json={"analysis_id": analysis_id, "status": "failed", "error_message": "late error"},
        headers={"X-Internal-Secret": test_settings.internal_callback_secret},
    )
    assert late_cb.status_code == 200

    detail = client.get(f"/api/v1/analyses/{analysis_id}", headers=headers_a)
    assert detail.status_code == 200
    assert detail.json()["analysis_status"] == "completed"
    assert detail.json()["report_json"]["executive_summary"] == "Acme leads on SMB pricing"

    # Report format endpoint serves markdown and html
    md_res = client.get(f"/api/v1/analyses/{analysis_id}/report?format=markdown", headers=headers_a)
    assert md_res.status_code == 200
    assert "# Executive Summary" in md_res.text

    html_res = client.get(f"/api/v1/analyses/{analysis_id}/report?format=html", headers=headers_a)
    assert html_res.status_code == 200
    assert "<h1>Executive Summary</h1>" in html_res.text


def test_n8n_unreachable_marks_analysis_failed(
    client: TestClient,
    seeded_customers: dict[str, dict[str, str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _fail_trigger(self, payload: dict) -> str | None:
        raise RuntimeError("Connection refused to n8n webhook")

    monkeypatch.setattr(N8nClient, "trigger_analysis", _fail_trigger)

    headers_a = {"Authorization": f"Bearer {seeded_customers['a']['api_key']}"}
    res = client.post("/api/v1/analyses", json=_sample_payload(), headers=headers_a)
    assert res.status_code == 202
    assert res.json()["analysis_status"] == "failed"
    assert "Connection refused" in res.json()["analysis_error"]


def test_stale_running_analysis_transitions_to_failed_on_timeout(
    client: TestClient,
    db_session: Session,
    seeded_customers: dict[str, dict[str, str]],
) -> None:
    stale = Analysis(
        customer_id=seeded_customers["a"]["id"],
        company_name="StaleCo",
        company_description="Desc",
        competitors_json=[
            {"name": "C1", "website": "https://c1.example.com"},
            {"name": "C2", "website": "https://c2.example.com"},
        ],
        priorities_json=[],
        recipient_email="managerA@example.com",
        analysis_status="running",
        running_started_at=datetime.now(UTC) - timedelta(seconds=600),
    )
    db_session.add(stale)
    db_session.commit()

    headers_a = {"Authorization": f"Bearer {seeded_customers['a']['api_key']}"}
    res = client.get(f"/api/v1/analyses/{stale.id}", headers=headers_a)
    assert res.status_code == 200
    assert res.json()["analysis_status"] == "failed"
    assert "timed out" in res.json()["analysis_error"].lower()


def test_completed_callback_requires_report_payload(
    client: TestClient,
    test_settings: Settings,
) -> None:
    res = client.post(
        "/api/v1/internal/n8n/callback",
        json={"analysis_id": "any-id", "status": "completed"},
        headers={"X-Internal-Secret": test_settings.internal_callback_secret},
    )
    assert res.status_code == 422
