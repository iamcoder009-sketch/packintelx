"""Initial schema: customers, email_connections, oauth_states, analyses.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-16
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0001_initial_schema"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "customers",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("api_key_hash", sa.String(length=64), nullable=False, unique=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_customers_api_key_hash", "customers", ["api_key_hash"], unique=True)

    op.create_table(
        "email_connections",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "customer_id",
            sa.String(length=36),
            sa.ForeignKey("customers.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("sender_email", sa.String(length=320), nullable=False),
        sa.Column("encrypted_access_token", sa.Text(), nullable=False),
        sa.Column("encrypted_refresh_token", sa.Text(), nullable=False),
        sa.Column("token_expiry", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("customer_id", "provider", name="uq_customer_provider"),
    )
    op.create_index("ix_email_connections_customer_id", "email_connections", ["customer_id"])

    op.create_table(
        "oauth_states",
        sa.Column("state_hash", sa.String(length=64), primary_key=True),
        sa.Column(
            "customer_id",
            sa.String(length=36),
            sa.ForeignKey("customers.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_oauth_states_customer_id", "oauth_states", ["customer_id"])

    op.create_table(
        "analyses",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "customer_id",
            sa.String(length=36),
            sa.ForeignKey("customers.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("company_name", sa.String(length=200), nullable=False),
        sa.Column("company_website", sa.String(length=500), nullable=True),
        sa.Column("company_description", sa.Text(), nullable=True),
        sa.Column("competitors_json", sa.JSON(), nullable=False),
        sa.Column("priorities_json", sa.JSON(), nullable=False),
        sa.Column("recipient_email", sa.String(length=320), nullable=False),
        sa.Column("analysis_status", sa.String(length=32), nullable=False),
        sa.Column("analysis_error", sa.Text(), nullable=True),
        sa.Column("n8n_execution_id", sa.String(length=128), nullable=True),
        sa.Column("running_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("report_json", sa.JSON(), nullable=True),
        sa.Column("report_markdown", sa.Text(), nullable=True),
        sa.Column("report_html", sa.Text(), nullable=True),
        sa.Column("email_delivery_status", sa.String(length=32), nullable=False),
        sa.Column("email_delivery_error", sa.Text(), nullable=True),
        sa.Column("pending_delivery_request_id", sa.String(length=64), nullable=True),
        sa.Column("sender_email_used", sa.String(length=320), nullable=True),
        sa.Column("provider_message_id", sa.String(length=256), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_analyses_customer_id", "analyses", ["customer_id"])
    op.create_index("ix_analyses_analysis_status", "analyses", ["analysis_status"])
    op.create_index("ix_analyses_email_delivery_status", "analyses", ["email_delivery_status"])


def downgrade() -> None:
    op.drop_table("analyses")
    op.drop_table("oauth_states")
    op.drop_table("email_connections")
    op.drop_table("customers")
