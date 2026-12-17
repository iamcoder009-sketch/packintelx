"""Core tenant-scoped analysis lifecycle, callback idempotency, and delivery orchestration."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.config import Settings
from backend.app.models import Analysis, EmailConnection
from backend.app.schemas import (
    AnalysisCreateRequest,
    DeliverReportRequest,
    InternalEmailDispatchRequest,
    N8nCallbackRequest,
)
from backend.app.security import redact_secrets
from backend.app.services.email_sender import EmailSender, GmailOAuthEmailSender
from backend.app.services.n8n_client import N8nClient
from backend.app.services.oauth_service import GoogleOAuthService

TERMINAL_ANALYSIS_STATES = frozenset({"completed", "failed"})


class AnalysisService:
    """Manages customer-scoped analyses, stale-job timeouts, callbacks, and email delivery."""

    def __init__(
        self,
        settings: Settings,
        n8n_client: N8nClient | None = None,
        email_sender: EmailSender | None = None,
    ) -> None:
        self._settings = settings
        self._n8n = n8n_client or N8nClient(settings)
        self._email_sender = email_sender or GmailOAuthEmailSender(settings)

    def _apply_stale_timeout_if_needed(self, db: Session, analysis: Analysis) -> Analysis:
        if analysis.analysis_status != "running" or analysis.running_started_at is None:
            return analysis

        started = analysis.running_started_at
        if started.tzinfo is None:
            started = started.replace(tzinfo=UTC)

        timeout_delta = timedelta(seconds=self._settings.analysis_running_timeout_seconds)
        if datetime.now(UTC) - started > timeout_delta:
            analysis.analysis_status = "failed"
            analysis.analysis_error = (
                f"Analysis timed out after {self._settings.analysis_running_timeout_seconds}s "
                "waiting for n8n workflow callback"
            )
            db.add(analysis)
            db.commit()
            db.refresh(analysis)
        return analysis

    def create_and_trigger(
        self, db: Session, customer_id: str, request: AnalysisCreateRequest
    ) -> Analysis:
        conn = GoogleOAuthService.get_connection(db, customer_id)
        if (
            conn is not None
            and request.recipient_email.strip().lower() == conn.sender_email.strip().lower()
        ):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Recipient email must be separate from your connected sender email account",
            )

        analysis = Analysis(
            customer_id=customer_id,
            company_name=request.company_name.strip(),
            company_website=request.company_website,
            company_description=request.company_description.strip()
            if request.company_description
            else None,
            competitors_json=[c.model_dump() for c in request.competitors],
            priorities_json=request.priorities,
            recipient_email=str(request.recipient_email),
            analysis_status="queued",
            email_delivery_status="not_requested",
        )
        db.add(analysis)
        db.commit()
        db.refresh(analysis)

        callback_url = (
            f"{self._settings.backend_internal_base_url.rstrip('/')}/api/v1/internal/n8n/callback"
        )
        payload = {
            "analysis_id": analysis.id,
            "company_name": analysis.company_name,
            "company_website": analysis.company_website,
            "company_description": analysis.company_description,
            "competitors": analysis.competitors_json,
            "priorities": analysis.priorities_json,
            "callback_url": callback_url,
        }

        try:
            execution_id = self._n8n.trigger_analysis(payload)
            analysis.analysis_status = "running"
            analysis.running_started_at = datetime.now(UTC)
            if execution_id:
                analysis.n8n_execution_id = execution_id
        except Exception as exc:  # noqa: BLE001 - boundary: any n8n failure becomes a failed state
            analysis.analysis_status = "failed"
            analysis.analysis_error = redact_secrets(str(exc))

        db.add(analysis)
        db.commit()
        db.refresh(analysis)
        return analysis

    def list_for_customer(self, db: Session, customer_id: str) -> list[Analysis]:
        rows = list(
            db.scalars(
                select(Analysis)
                .where(Analysis.customer_id == customer_id)
                .order_by(Analysis.created_at.desc())
            ).all()
        )
        return [self._apply_stale_timeout_if_needed(db, row) for row in rows]

    def get_for_customer(self, db: Session, customer_id: str, analysis_id: str) -> Analysis:
        analysis = db.scalar(
            select(Analysis).where(Analysis.id == analysis_id, Analysis.customer_id == customer_id)
        )
        if analysis is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Analysis not found")
        return self._apply_stale_timeout_if_needed(db, analysis)

    def handle_n8n_callback(self, db: Session, payload: N8nCallbackRequest) -> Analysis:
        analysis = db.scalar(select(Analysis).where(Analysis.id == payload.analysis_id))
        if analysis is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Analysis not found")

        # Idempotency: ignore late callbacks once terminal
        if analysis.analysis_status in TERMINAL_ANALYSIS_STATES:
            return analysis

        if payload.n8n_execution_id:
            analysis.n8n_execution_id = payload.n8n_execution_id

        if payload.status == "running":
            analysis.analysis_status = "running"
            if analysis.running_started_at is None:
                analysis.running_started_at = datetime.now(UTC)
        elif payload.status == "completed":
            analysis.analysis_status = "completed"
            analysis.analysis_error = None
            analysis.report_json = payload.report_json
            analysis.report_markdown = payload.report_markdown
            analysis.report_html = payload.report_html
        elif payload.status == "failed":
            analysis.analysis_status = "failed"
            analysis.analysis_error = redact_secrets(
                payload.error_message or "n8n workflow execution failed"
            )

        db.add(analysis)
        db.commit()
        db.refresh(analysis)
        return analysis

    def request_delivery(
        self,
        db: Session,
        customer_id: str,
        analysis_id: str,
        request: DeliverReportRequest | None = None,
    ) -> Analysis:
        analysis = db.scalar(
            select(Analysis)
            .where(Analysis.id == analysis_id, Analysis.customer_id == customer_id)
            .with_for_update()
        )
        if analysis is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Analysis not found")
        analysis = self._apply_stale_timeout_if_needed(db, analysis)

        if analysis.analysis_status != "completed":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Cannot deliver report while analysis_status is '{analysis.analysis_status}'"
                ),
            )

        if analysis.email_delivery_status in {"pending", "sent"}:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Email delivery already '{analysis.email_delivery_status}' for this analysis"
                ),
            )

        conn = GoogleOAuthService.get_connection(db, customer_id)
        if conn is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No active email connection for customer; connect Gmail OAuth first",
            )

        effective_recipient = (
            str(request.recipient_email)
            if request and request.recipient_email
            else analysis.recipient_email
        )
        if effective_recipient.strip().lower() == conn.sender_email.strip().lower():
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Recipient email must be separate from your connected sender email account",
            )

        delivery_request_id = str(uuid.uuid4())
        analysis.recipient_email = effective_recipient
        analysis.email_delivery_status = "pending"
        analysis.email_delivery_error = None
        analysis.pending_delivery_request_id = delivery_request_id
        db.add(analysis)
        db.commit()
        db.refresh(analysis)

        dispatch_url = (
            f"{self._settings.backend_internal_base_url.rstrip('/')}/api/v1/internal/email/dispatch"
        )
        try:
            self._n8n.trigger_delivery(
                {
                    "analysis_id": analysis.id,
                    "delivery_request_id": delivery_request_id,
                    "dispatch_url": dispatch_url,
                }
            )
        except Exception as exc:  # noqa: BLE001 - boundary: any n8n failure becomes a delivery failure
            db.refresh(analysis)
            if analysis.email_delivery_status != "sent":
                analysis.email_delivery_status = "failed"
                analysis.email_delivery_error = redact_secrets(str(exc))
                analysis.pending_delivery_request_id = None
                db.add(analysis)
                db.commit()

        db.refresh(analysis)
        if analysis.email_delivery_status == "pending":
            analysis.email_delivery_status = "failed"
            analysis.email_delivery_error = "Delivery workflow did not complete dispatch"
            analysis.pending_delivery_request_id = None
            db.add(analysis)
            db.commit()
            db.refresh(analysis)

        return analysis

    def dispatch_email_internal(
        self, db: Session, payload: InternalEmailDispatchRequest
    ) -> Analysis:
        analysis = db.scalar(
            select(Analysis).where(Analysis.id == payload.analysis_id).with_for_update()
        )
        if analysis is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Analysis not found")

        if (
            analysis.email_delivery_status != "pending"
            or not analysis.pending_delivery_request_id
            or analysis.pending_delivery_request_id != payload.delivery_request_id
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Invalid or already-consumed delivery_request_id",
            )

        # Consume single-use delivery_request_id immediately
        analysis.pending_delivery_request_id = None
        db.add(analysis)
        db.commit()

        conn = db.scalar(
            select(EmailConnection).where(
                EmailConnection.customer_id == analysis.customer_id,
                EmailConnection.provider == "gmail",
                EmailConnection.status == "active",
            )
        )
        if conn is None:
            analysis.email_delivery_status = "failed"
            analysis.email_delivery_error = "No active email connection for owning customer"
            db.add(analysis)
            db.commit()
            db.refresh(analysis)
            return analysis

        subject = f"Competitive Analysis Report: {analysis.company_name}"
        result = self._email_sender.send_report(
            db=db,
            connection=conn,
            recipient_email=analysis.recipient_email,
            subject=subject,
            markdown_body=analysis.report_markdown or "",
            html_body=analysis.report_html or "",
        )

        if result.success:
            analysis.email_delivery_status = "sent"
            analysis.email_delivery_error = None
            analysis.sender_email_used = result.sender_email
            analysis.provider_message_id = result.provider_message_id
            analysis.sent_at = datetime.now(UTC)
        else:
            analysis.email_delivery_status = "failed"
            analysis.email_delivery_error = redact_secrets(
                result.error_message or "Email delivery failed"
            )
            analysis.sender_email_used = result.sender_email

        db.add(analysis)
        db.commit()
        db.refresh(analysis)
        return analysis
