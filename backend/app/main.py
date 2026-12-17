"""FastAPI application entrypoint."""

from __future__ import annotations

import logging

from fastapi import FastAPI

from backend.app import __version__
from backend.app.config import Settings
from backend.app.routers import analyses, email, health, internal
from backend.app.security import SecretRedactionFilter


def _configure_logging() -> None:
    root_logger = logging.getLogger()
    redaction_filter = SecretRedactionFilter()
    for handler in root_logger.handlers:
        handler.addFilter(redaction_filter)
    root_logger.addFilter(redaction_filter)


def create_app(settings: Settings | None = None) -> FastAPI:
    _configure_logging()
    app = FastAPI(
        title="PackIntelX — Competitive Analysis Workflow API",
        version=__version__,
        description=(
            "AI-powered Competitive Analysis PoC integrating FastAPI, PostgreSQL, "
            "a single reusable n8n workflow, Google Gemini, and per-customer Gmail OAuth 2.0."
        ),
    )
    app.include_router(health.router)
    app.include_router(email.router)
    app.include_router(analyses.router)
    app.include_router(internal.router)
    return app


app = create_app()
