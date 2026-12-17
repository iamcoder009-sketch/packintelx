# Competitive Analysis

A customer sends a company and two competitors. The app reads their public websites, writes a report, and emails it.

The email goes out from that customer's own Gmail account.

## How it works

1. The customer calls the API with an API key.
2. The backend saves the job and asks n8n to start.
3. n8n reads the public websites and asks Gemini to write the report.
4. n8n sends the report back to the backend.
5. The customer asks to send the email.
6. The backend sends it through that customer's Gmail.

Each customer can only see their own jobs. The Gmail tokens stay in the database, encrypted. n8n never sees them.

For the design details (sources, Gemini, workflow, customer separation, sender and recipient rules, token storage, and error handling), read [IMPLEMENTATION_NOTE.md](IMPLEMENTATION_NOTE.md).

## What we used

- FastAPI for the API
- PostgreSQL for the data
- n8n for the workflow
- Gemini for the report
- Gmail (OAuth) to send the email
- Docker to run it all

## What you need

- Docker Desktop
- A Google Cloud project with the Gmail API on
- An OAuth Web client (Client ID and Client Secret)
- The Gmail account you will send from, added as a test user
- A Gemini API key

## Setup (short)

1. Copy `.env.example` to `.env` and fill in the values.
2. In Google Cloud, add this redirect URI (change the port if yours is not 8000):

   `http://localhost:8000/api/v1/email/oauth/callback`

3. Start the app:

   ```bash
   docker compose up -d --build
   ```

4. Open `http://localhost:8000/health`. You should see `"status": "ok"`.

The default port is 8000. If that port is busy, set `BACKEND_PORT` in `.env` and use the same port in the Google redirect URI.

## n8n

1. Open `http://localhost:5678` and create the owner account.
2. Import `n8n/workflows/competitive-analysis.json`.
3. Add three Header Auth credentials:

   - `PackIntelX Webhook Auth` — header `X-Webhook-Secret`, value is `N8N_WEBHOOK_SECRET`
   - `PackIntelX Internal Callback Auth` — header `X-Internal-Secret`, value is `INTERNAL_CALLBACK_SECRET`
   - `Google Gemini API` — header `x-goog-api-key`, value is `GEMINI_API_KEY`

4. On each node that asks for a credential, pick the matching one above.
5. Save, then turn the workflow on.

## Demo

We already ran one full test. The files are in `demo/`.

| Folder | What is in it |
| --- | --- |
| [demo/testing-steps.md](demo/testing-steps.md) | Steps to run the test yourself |
| [demo/test-files](demo/test-files) | The sample request |
| [demo/results](demo/results) | The email screenshot and the report PDF |
| [demo/n8n-workflow-screenshots](demo/n8n-workflow-screenshots) | The n8n workflow and a finished run |

The steps in `demo/testing-steps.md` use port **8001**, because that is the port we used. If your port is different, change `8001` in those steps.

## Tests

The automated tests do not need Docker or Google.

```bash
uv sync --extra dev
uv run pytest
```

## Stop

```bash
docker compose down
```
