# Changelog

All notable changes to this project will be documented in this file.

## [0.1.0] - 2026-12-16

### Added
- FastAPI + PostgreSQL backend with Alembic migrations (`customers`, `email_connections`, `oauth_states`, `analyses`).
- Server-side API-key authentication (`Bearer` / `X-API-Key`) with strict tenant isolation.
- Per-customer Gmail OAuth 2.0 connection endpoints (`start`, `callback`, `connection`, `DELETE connection`) with `Fernet` token encryption at rest and `EmailSender` protocol abstraction.
- Single reusable `n8n` workflow (`n8n/workflows/competitive-analysis.json`) supporting `analyze` (async 202 ACK + public web evidence gathering + Google Gemini structured JSON synthesis + Markdown/HTML report assembly + callback) and `deliver` (sync per-customer email dispatch via authenticated internal backend endpoint with zero OAuth tokens in `n8n`).
- Distinct `analysis_status` (`queued` / `running` / `completed` / `failed`, including stale-running timeout) and `email_delivery_status` (`not_requested` / `pending` / `sent` / `failed`) state tracking.
- SSRF/internal-host URL validation and secret log redaction.
- Automated `pytest` suite (35 tests, 86% coverage), customer seeding script, demo curl walkthrough, `README.md`, and `IMPLEMENTATION_NOTE.md`.
