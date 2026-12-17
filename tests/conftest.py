"""Shared pytest fixtures for PackIntelX backend tests."""

from __future__ import annotations

from collections.abc import Generator

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.config import Settings, get_settings
from backend.app.database import Base, get_db
from backend.app.main import create_app
from backend.app.models import Customer
from backend.app.security import hash_api_key


@pytest.fixture()
def test_settings() -> Settings:
    return Settings(
        app_env="test",
        database_url="sqlite+pysqlite:///:memory:",
        token_encryption_key=Fernet.generate_key().decode(),
        n8n_webhook_url="http://n8n.test/webhook/competitive-analysis",
        n8n_webhook_secret="test-webhook-secret",
        internal_callback_secret="test-internal-secret",
        backend_internal_base_url="http://backend.test:8000",
        analysis_running_timeout_seconds=300,
        google_client_id="test-google-client-id",
        google_client_secret="test-google-client-secret",
        google_oauth_redirect_uri="http://localhost:8000/api/v1/email/oauth/callback",
    )


@pytest.fixture()
def db_session() -> Generator[Session, None, None]:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    TestingSessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(bind=engine)


@pytest.fixture()
def seeded_customers(db_session: Session) -> dict[str, dict[str, str]]:
    key_a = "pk_test_customer_a_key"
    key_b = "pk_test_customer_b_key"
    customer_a = Customer(name="Customer A", api_key_hash=hash_api_key(key_a))
    customer_b = Customer(name="Customer B", api_key_hash=hash_api_key(key_b))
    db_session.add_all([customer_a, customer_b])
    db_session.commit()
    db_session.refresh(customer_a)
    db_session.refresh(customer_b)
    return {
        "a": {"id": customer_a.id, "api_key": key_a, "name": customer_a.name},
        "b": {"id": customer_b.id, "api_key": key_b, "name": customer_b.name},
    }


@pytest.fixture()
def client(db_session: Session, test_settings: Settings) -> Generator[TestClient, None, None]:
    app = create_app(test_settings)

    def _override_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_settings] = lambda: test_settings

    with TestClient(app) as test_client:
        yield test_client
