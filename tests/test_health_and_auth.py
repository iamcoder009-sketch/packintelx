"""TDD tests for /health, customer authentication, and request schema validation."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.app.schemas import AnalysisCreateRequest


def test_health_endpoint_returns_ok(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["database"] == "ok"
    assert body["version"] == "0.1.0"


def test_protected_endpoint_rejects_missing_api_key(client: TestClient) -> None:
    response = client.get("/api/v1/analyses")
    assert response.status_code == 401


def test_protected_endpoint_rejects_invalid_api_key(client: TestClient) -> None:
    response = client.get(
        "/api/v1/analyses",
        headers={"Authorization": "Bearer invalid_key"},
    )
    assert response.status_code == 401


def test_protected_endpoint_accepts_bearer_and_x_api_key(
    client: TestClient, seeded_customers: dict[str, dict[str, str]]
) -> None:
    res_bearer = client.get(
        "/api/v1/analyses",
        headers={"Authorization": f"Bearer {seeded_customers['a']['api_key']}"},
    )
    assert res_bearer.status_code == 200

    res_header = client.get(
        "/api/v1/analyses",
        headers={"X-API-Key": seeded_customers["b"]["api_key"]},
    )
    assert res_header.status_code == 200


def test_analysis_schema_requires_website_or_description() -> None:
    with pytest.raises(ValidationError):
        AnalysisCreateRequest(
            company_name="Acme",
            competitors=[
                {"name": "Comp1", "website": "https://comp1.com"},
                {"name": "Comp2", "website": "https://comp2.com"},
            ],
            recipient_email="manager@example.com",
        )


def test_analysis_schema_requires_exactly_two_competitors() -> None:
    with pytest.raises(ValidationError):
        AnalysisCreateRequest(
            company_name="Acme",
            company_website="https://acme.com",
            competitors=[{"name": "Comp1", "website": "https://comp1.com"}],
            recipient_email="manager@example.com",
        )


def test_analysis_schema_blocks_ssrf_competitor_url() -> None:
    with pytest.raises(ValidationError):
        AnalysisCreateRequest(
            company_name="Acme",
            company_description="B2B SaaS analytics platform",
            competitors=[
                {"name": "Internal", "website": "http://backend:8000/health"},
                {"name": "Comp2", "website": "https://comp2.com"},
            ],
            recipient_email="manager@example.com",
        )
