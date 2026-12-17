"""Customer-facing competitive analysis and report delivery endpoints."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Response, status
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from sqlalchemy.orm import Session

from backend.app.auth import get_current_customer
from backend.app.config import Settings, get_settings
from backend.app.database import get_db
from backend.app.models import Customer
from backend.app.schemas import (
    AnalysisCreateRequest,
    AnalysisDetailResponse,
    AnalysisSummaryResponse,
    DeliverReportRequest,
    DeliverReportResponse,
)
from backend.app.services.analysis_service import AnalysisService

router = APIRouter(prefix="/api/v1/analyses", tags=["analyses"])


@router.post("", response_model=AnalysisDetailResponse, status_code=status.HTTP_202_ACCEPTED)
def create_analysis(
    payload: AnalysisCreateRequest,
    customer: Customer = Depends(get_current_customer),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> AnalysisDetailResponse:
    service = AnalysisService(settings)
    analysis = service.create_and_trigger(db, customer.id, payload)
    return AnalysisDetailResponse.model_validate(analysis)


@router.get("", response_model=list[AnalysisSummaryResponse])
def list_analyses(
    customer: Customer = Depends(get_current_customer),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> list[AnalysisSummaryResponse]:
    service = AnalysisService(settings)
    rows = service.list_for_customer(db, customer.id)
    return [AnalysisSummaryResponse.model_validate(row) for row in rows]


@router.get("/{analysis_id}", response_model=AnalysisDetailResponse)
def get_analysis(
    analysis_id: str,
    customer: Customer = Depends(get_current_customer),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> AnalysisDetailResponse:
    service = AnalysisService(settings)
    analysis = service.get_for_customer(db, customer.id, analysis_id)
    return AnalysisDetailResponse.model_validate(analysis)


@router.get("/{analysis_id}/report")
def get_analysis_report(
    analysis_id: str,
    format: Literal["json", "markdown", "html"] = Query(default="json"),
    customer: Customer = Depends(get_current_customer),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> Response:
    service = AnalysisService(settings)
    analysis = service.get_for_customer(db, customer.id, analysis_id)

    if analysis.analysis_status != "completed":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Report not available while analysis_status is '{analysis.analysis_status}'",
        )

    if format == "json":
        return JSONResponse(content=analysis.report_json or {})
    if format == "markdown":
        return PlainTextResponse(content=analysis.report_markdown or "", media_type="text/markdown")
    return HTMLResponse(content=analysis.report_html or "")


@router.post("/{analysis_id}/deliver", response_model=DeliverReportResponse)
def deliver_analysis_report(
    analysis_id: str,
    payload: DeliverReportRequest | None = Body(default=None),
    customer: Customer = Depends(get_current_customer),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> DeliverReportResponse:
    service = AnalysisService(settings)
    analysis = service.request_delivery(db, customer.id, analysis_id, payload)
    return DeliverReportResponse(
        analysis_id=analysis.id,
        analysis_status=analysis.analysis_status,
        email_delivery_status=analysis.email_delivery_status,
        sender_email_used=analysis.sender_email_used,
        recipient_email=analysis.recipient_email,
        provider_message_id=analysis.provider_message_id,
        email_delivery_error=analysis.email_delivery_error,
        sent_at=analysis.sent_at,
    )
