"""Pydantic request and response schemas with SSRF and domain validation."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator

from backend.app.security import validate_public_http_url


class CompetitorInput(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    website: str = Field(..., min_length=1, max_length=500)

    @field_validator("website")
    @classmethod
    def _validate_website(cls, value: str) -> str:
        return validate_public_http_url(value)


class AnalysisCreateRequest(BaseModel):
    company_name: str = Field(..., min_length=1, max_length=200)
    company_website: str | None = Field(default=None, max_length=500)
    company_description: str | None = Field(default=None, max_length=2000)
    competitors: list[CompetitorInput] = Field(..., min_length=2, max_length=2)
    priorities: list[str] = Field(default_factory=list, max_length=10)
    recipient_email: EmailStr

    @field_validator("company_website")
    @classmethod
    def _validate_company_website(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        return validate_public_http_url(value)

    @model_validator(mode="after")
    def _require_website_or_description(self) -> AnalysisCreateRequest:
        has_website = bool(self.company_website and self.company_website.strip())
        has_desc = bool(self.company_description and self.company_description.strip())
        if not has_website and not has_desc:
            raise ValueError("Provide at least one of company_website or company_description")
        return self


class AnalysisSummaryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    company_name: str
    recipient_email: str
    analysis_status: str
    analysis_error: str | None = None
    email_delivery_status: str
    email_delivery_error: str | None = None
    sender_email_used: str | None = None
    sent_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class AnalysisDetailResponse(AnalysisSummaryResponse):
    company_website: str | None = None
    company_description: str | None = None
    competitors_json: list[dict[str, Any]]
    priorities_json: list[str]
    n8n_execution_id: str | None = None
    provider_message_id: str | None = None
    report_json: dict[str, Any] | None = None
    report_markdown: str | None = None
    report_html: str | None = None


class DeliverReportRequest(BaseModel):
    recipient_email: EmailStr | None = None


class DeliverReportResponse(BaseModel):
    analysis_id: str
    analysis_status: str
    email_delivery_status: str
    sender_email_used: str | None = None
    recipient_email: str
    provider_message_id: str | None = None
    email_delivery_error: str | None = None
    sent_at: datetime | None = None


class N8nCallbackRequest(BaseModel):
    analysis_id: str
    status: Literal["running", "completed", "failed"]
    n8n_execution_id: str | None = None
    report_json: dict[str, Any] | None = None
    report_markdown: str | None = None
    report_html: str | None = None
    error_message: str | None = None

    @model_validator(mode="after")
    def _validate_completed_payload(self) -> N8nCallbackRequest:
        has_text_report = bool(self.report_markdown or self.report_html)
        if self.status == "completed" and (not self.report_json or not has_text_report):
            raise ValueError(
                "Completed callback must include report_json and at least one of "
                "report_markdown or report_html"
            )
        return self


class InternalEmailDispatchRequest(BaseModel):
    analysis_id: str
    delivery_request_id: str


class InternalEmailDispatchResponse(BaseModel):
    analysis_id: str
    email_delivery_status: Literal["sent", "failed"]
    sender_email_used: str | None = None
    recipient_email: str
    provider_message_id: str | None = None
    email_delivery_error: str | None = None
    sent_at: datetime | None = None


class EmailOAuthStartResponse(BaseModel):
    authorization_url: str
    provider: str = "gmail"


class EmailConnectionResponse(BaseModel):
    connected: bool
    provider: str = "gmail"
    sender_email: str | None = None
    status: str | None = None
    updated_at: datetime | None = None
