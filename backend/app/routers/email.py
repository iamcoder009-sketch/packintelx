"""Customer email connection and Gmail OAuth 2.0 endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from backend.app.auth import get_current_customer
from backend.app.config import Settings, get_settings
from backend.app.database import get_db
from backend.app.models import Customer
from backend.app.schemas import EmailConnectionResponse, EmailOAuthStartResponse
from backend.app.services.oauth_service import GoogleOAuthService

router = APIRouter(prefix="/api/v1/email", tags=["email"])


@router.get("/oauth/start", response_model=EmailOAuthStartResponse)
def start_gmail_oauth(
    customer: Customer = Depends(get_current_customer),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> EmailOAuthStartResponse:
    service = GoogleOAuthService(settings)
    auth_url = service.start_oauth(db, customer.id)
    return EmailOAuthStartResponse(authorization_url=auth_url)


@router.get("/oauth/callback", response_model=EmailConnectionResponse)
def gmail_oauth_callback(
    code: str = Query(..., min_length=1),
    state: str = Query(..., min_length=1),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> EmailConnectionResponse:
    service = GoogleOAuthService(settings)
    conn = service.handle_callback(db, code=code, state=state)
    return EmailConnectionResponse(
        connected=True,
        provider=conn.provider,
        sender_email=conn.sender_email,
        status=conn.status,
        updated_at=conn.updated_at,
    )


@router.get("/connection", response_model=EmailConnectionResponse)
def get_email_connection(
    customer: Customer = Depends(get_current_customer),
    db: Session = Depends(get_db),
) -> EmailConnectionResponse:
    conn = GoogleOAuthService.get_connection(db, customer.id)
    if conn is None:
        return EmailConnectionResponse(connected=False)
    return EmailConnectionResponse(
        connected=True,
        provider=conn.provider,
        sender_email=conn.sender_email,
        status=conn.status,
        updated_at=conn.updated_at,
    )


@router.delete("/connection", response_model=EmailConnectionResponse)
def delete_email_connection(
    customer: Customer = Depends(get_current_customer),
    db: Session = Depends(get_db),
) -> EmailConnectionResponse:
    GoogleOAuthService.disconnect(db, customer.id)
    return EmailConnectionResponse(connected=False)
