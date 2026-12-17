"""Internal authenticated endpoints invoked by the reusable n8n workflow."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from backend.app.auth import verify_internal_secret
from backend.app.config import Settings, get_settings
from backend.app.database import get_db
from backend.app.schemas import (
    InternalEmailDispatchRequest,
    InternalEmailDispatchResponse,
    N8nCallbackRequest,
)
from backend.app.services.analysis_service import AnalysisService

router = APIRouter(
    prefix="/api/v1/internal",
    tags=["internal"],
    dependencies=[Depends(verify_internal_secret)],
)


@router.post("/n8n/callback")
def n8n_analysis_callback(
    payload: N8nCallbackRequest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, str]:
    service = AnalysisService(settings)
    analysis = service.handle_n8n_callback(db, payload)
    return {
        "analysis_id": analysis.id,
        "analysis_status": analysis.analysis_status,
    }


@router.post("/email/dispatch", response_model=InternalEmailDispatchResponse)
def internal_email_dispatch(
    payload: InternalEmailDispatchRequest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> InternalEmailDispatchResponse:
    service = AnalysisService(settings)
    analysis = service.dispatch_email_internal(db, payload)
    return InternalEmailDispatchResponse(
        analysis_id=analysis.id,
        email_delivery_status=analysis.email_delivery_status,  # type: ignore[arg-type]
        sender_email_used=analysis.sender_email_used,
        recipient_email=analysis.recipient_email,
        provider_message_id=analysis.provider_message_id,
        email_delivery_error=analysis.email_delivery_error,
        sent_at=analysis.sent_at,
    )
