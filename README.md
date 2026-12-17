# Competitive Analysis Backend

This project takes a company and two competitors, looks at their public websites, writes a report, and emails it.

The email is sent from the customer's own Gmail account.

## What you need

- Docker Desktop
- A Google Cloud project with Gmail API turned on
- A Google OAuth Web client (Client ID and Client Secret)
- Two Gmail accounts for Customer A and Customer B (add both as test users)
- A Gemini API key

## 1. Make the .env file

Copy the example file:

```bash
cp .env.example .env
```

Open `.env` and fill in the blanks.

To make the encryption key, run:

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Put the result in `TOKEN_ENCRYPTION_KEY`.

For the other secrets, type any long random text.

Do not share or upload `.env`.

## 2. Google setup

In Google Cloud:

1. Turn on Gmail API.
2. Add both Gmail accounts as test users.
3. Make an OAuth Web client.
4. Add this redirect URI:

   `http://localhost:8000/api/v1/email/oauth/callback`

5. Copy the Client ID and Client Secret into `.env`.

## 3. Start the app

```bash
docker compose up -d --build
```

Wait a few minutes the first time.

Check it works:

```bash
curl http://localhost:8000/health
```

You should see `"status":"ok"`.

## 4. Make the two customers

```bash
docker compose exec backend python -m scripts.seed_customers
```

It prints two API keys. Copy them now. They are shown only once.

## 5. Set up n8n

1. Open http://localhost:5678 and make an account.
2. Go to Workflows, then Import from File, and pick `n8n/workflows/competitive-analysis.json`.
3. Make three Header Auth credentials:

   | Name | Header | Value |
   |------|--------|-------|
   | PackIntelX Webhook Auth | X-Webhook-Secret | your N8N_WEBHOOK_SECRET |
   | PackIntelX Internal Callback Auth | X-Internal-Secret | your INTERNAL_CALLBACK_SECRET |
   | Google Gemini API | x-goog-api-key | your GEMINI_API_KEY |

4. Open the workflow and pick the right credential for each step:
   - Webhook Entry: PackIntelX Webhook Auth
   - Gemini AI Synthesis: Google Gemini API
   - Callback Backend (Completed), Callback Backend (Failed), Dispatch Per-Customer Email via Backend: PackIntelX Internal Callback Auth
5. Save. Then switch the workflow to Active.

## 6. Connect Gmail for each customer

Use Customer A's key:

```bash
curl -H "Authorization: Bearer CUSTOMER_A_KEY" http://localhost:8000/api/v1/email/oauth/start
```

Copy the `authorization_url` from the answer and open it in your browser. Log in with Customer A's Gmail and allow access.

Do the same for Customer B in a private browser window.

## 7. Make a report

Use a recipient email that is different from the Gmail account.

```bash
curl -X POST http://localhost:8000/api/v1/analyses \
  -H "Authorization: Bearer CUSTOMER_A_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "company_name": "Linear",
    "company_website": "https://linear.app",
    "company_description": "Issue tracking for software teams",
    "competitors": [
      {"name": "Jira", "website": "https://www.atlassian.com/software/jira"},
      {"name": "Shortcut", "website": "https://www.shortcut.com"}
    ],
    "priorities": ["pricing", "features"],
    "recipient_email": "someone@example.com"
  }'
```

Copy the `id` from the answer.

Check the status every minute or two. Wait until it says `completed`:

```bash
curl -H "Authorization: Bearer CUSTOMER_A_KEY" http://localhost:8000/api/v1/analyses/ID
```

To read the report, add `?format=markdown` or `?format=html` at the end of this URL:

```
http://localhost:8000/api/v1/analyses/ID/report
```

## 8. Send the email

```bash
curl -X POST -H "Authorization: Bearer CUSTOMER_A_KEY" http://localhost:8000/api/v1/analyses/ID/deliver
```

Check the recipient inbox. The email comes from Customer A's Gmail.

Do the same for Customer B with their key.

## 9. Quick checks

Customer A cannot see Customer B's report. You should get 404:

```bash
curl -o /dev/null -w "%{http_code}\n" -H "Authorization: Bearer CUSTOMER_A_KEY" http://localhost:8000/api/v1/analyses/CUSTOMER_B_ID
```

No key gives 401:

```bash
curl -o /dev/null -w "%{http_code}\n" http://localhost:8000/api/v1/analyses
```

## 10. Run the tests

You need [uv](https://docs.astral.sh/uv/).

```bash
uv sync --extra dev
uv run pytest
```

Docker and Google are not needed for the tests.

## Stop the app

```bash
docker compose down
```


