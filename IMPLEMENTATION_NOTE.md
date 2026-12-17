# Implementation Note

This note explains how the project is built and why we made these choices.

## Architecture

- **FastAPI (Python):** handles API requests, auth, database writes, Gmail OAuth, and sending emails.
- **PostgreSQL:** stores customers, encrypted Gmail tokens, analysis jobs, and finished reports. We chose Postgres because it is reliable, supports transactions and row locks, and runs easily in Docker.
- **n8n (self-hosted):** runs the research and report workflow. It talks to the backend over internal Docker networking.
- **Gemini:** reads the collected web pages and writes the comparison report.

Everything runs together with `docker compose up -d`.

## Research sources and limits

n8n fetches public web pages from the company and competitor URLs in the request (main page and common public pages like pricing or features). It does not log in, bypass paywalls, or scrape blocked pages, and it does not follow unsafe redirects.

**Limits:** some sites block bots, load content only with JavaScript, or do not list prices publicly. When a fact is missing, the workflow tells Gemini to mark it as `"Unavailable"` instead of guessing.

## LLM approach

We use Google Gemini (`gemini-3.8-flash`) with JSON output mode. The prompt passes the customer input and the fetched public page text, and asks for:

- `executive_summary`
- `comparison_table` with `source_urls`
- short `profiles` for the company and both competitors
- `ai_interpretation` (differentiators, strengths, weaknesses, opportunities, threats, prioritized recommendations)
- `sources_used` and `source_limitations`

Facts from websites are kept separate from AI interpretation, and factual claims include their source URLs. From the JSON, n8n also builds readable Markdown and HTML reports.

## One shared workflow

All customers use the same n8n workflow (`n8n/workflows/competitive-analysis.json`). There are no per-customer copies.

The workflow has one webhook with two modes:

- `analyze`: returns `202 Accepted` right away, fetches public pages, calls Gemini, builds the report, and posts the result back to the backend callback URL.
- `deliver`: calls the backend's internal email dispatch endpoint with a single-use `delivery_request_id`.

## Customer data separation

- Each customer has an API key. The backend stores only its SHA-256 hash and checks it in constant time.
- The backend gets `customer_id` from the authenticated API key, never from the request body.
- Every read, report fetch, and delivery query filters by `customer_id`. If Customer A asks for Customer B's analysis ID, the API returns `404`.

## Sender and recipient handling

- Each customer connects their own Gmail account via Google OAuth (`gmail.send` and `userinfo.email` scopes).
- Each analysis has a `recipient_email` (and `/deliver` can also override it).
- The backend blocks delivery if the customer has no active Gmail connection, or if the recipient email is the same as the customer's connected sender email.
- When `/deliver` runs, the backend looks up the Gmail connection belonging to the analysis's owning `customer_id` and sends the email from that account.

## Credential and token protection

- Gmail OAuth access and refresh tokens are encrypted with Fernet (`TOKEN_ENCRYPTION_KEY`) before being saved in Postgres.
- n8n never receives Gmail tokens or customer API keys. All n8n secrets (webhook secret, internal callback secret, Gemini API key) live in native n8n Header Auth credentials, not inside the exported workflow file.
- Secrets and tokens are redacted from error messages and logs. `.env` is ignored by git.
- **Google OAuth testing limit:** while the Google Cloud app is in Testing mode, only Gmail accounts added as Test Users can connect, and refresh tokens can expire after 7 days.

## Error and status handling

We track two separate statuses on every analysis:

- `analysis_status`: `queued`, `running`, `completed`, or `failed`.
- `email_delivery_status`: `not_requested`, `pending`, `sent`, or `failed`.

If n8n or Gemini fails, the workflow calls the backend failure callback and marks `analysis_status` as `failed` with a clean error message. If a job gets stuck in `running`, a timeout marks it `failed`.

If email delivery fails (for example, missing Gmail scope or revoked token), `analysis_status` stays `completed` and `email_delivery_status` becomes `failed` — it is never marked `sent`. Delivery can be retried after fixing the connection, and already-sent or in-progress deliveries return `409`.
