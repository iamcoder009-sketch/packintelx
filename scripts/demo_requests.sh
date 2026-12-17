#!/usr/bin/env bash
# Non-sensitive API walkthrough script for Customer A, Customer B, tenant isolation, and failure demo.
# Usage:
#   export BASE_URL=http://localhost:8000
#   export CUSTOMER_A_KEY=pk_live_...
#   export CUSTOMER_B_KEY=pk_live_...
#   export RECIPIENT_A=recipient-a@example.com
#   export RECIPIENT_B=recipient-b@example.com
#   bash scripts/demo_requests.sh

set -euo pipefail

BASE_URL="${BASE_URL:-http://localhost:8000}"

echo "=== 1. Health Check ==="
curl -sS "${BASE_URL}/health" && echo ""

echo "=== 2. Check Customer A & B Gmail Connections ==="
curl -sS -H "Authorization: Bearer ${CUSTOMER_A_KEY}" "${BASE_URL}/api/v1/email/connection" && echo ""
curl -sS -H "Authorization: Bearer ${CUSTOMER_B_KEY}" "${BASE_URL}/api/v1/email/connection" && echo ""

echo "=== 3. Submit Competitive Analysis for Customer A ==="
ANALYSIS_A_ID=$(curl -sS -X POST "${BASE_URL}/api/v1/analyses" \
  -H "Authorization: Bearer ${CUSTOMER_A_KEY}" \
  -H "Content-Type: application/json" \
  -d "{
    \"company_name\": \"Linear\",
    \"company_website\": \"https://linear.app\",
    \"company_description\": \"Issue tracking and product planning for software teams\",
    \"competitors\": [
      {\"name\": \"Jira\", \"website\": \"https://www.atlassian.com/software/jira\"},
      {\"name\": \"Shortcut\", \"website\": \"https://www.shortcut.com\"}
    ],
    \"priorities\": [\"pricing\", \"features\", \"positioning\"],
    \"recipient_email\": \"${RECIPIENT_A}\"
  }" | python3 -c "import sys, json; print(json.load(sys.stdin)['id'])")
echo "Customer A analysis_id=${ANALYSIS_A_ID}"

echo "=== 4. Submit Competitive Analysis for Customer B ==="
ANALYSIS_B_ID=$(curl -sS -X POST "${BASE_URL}/api/v1/analyses" \
  -H "Authorization: Bearer ${CUSTOMER_B_KEY}" \
  -H "Content-Type: application/json" \
  -d "{
    \"company_name\": \"Supabase\",
    \"company_website\": \"https://supabase.com\",
    \"company_description\": \"Open-source Postgres developer platform\",
    \"competitors\": [
      {\"name\": \"Firebase\", \"website\": \"https://firebase.google.com\"},
      {\"name\": \"Neon\", \"website\": \"https://neon.tech\"}
    ],
    \"priorities\": [\"pricing\", \"target customers\", \"differentiators\"],
    \"recipient_email\": \"${RECIPIENT_B}\"
  }" | python3 -c "import sys, json; print(json.load(sys.stdin)['id'])")
echo "Customer B analysis_id=${ANALYSIS_B_ID}"

echo "=== 5. Verify Cross-Tenant Isolation (Customer A trying to read Customer B) ==="
curl -sS -o /dev/null -w "HTTP %{http_code} (expected 404)\n" \
  -H "Authorization: Bearer ${CUSTOMER_A_KEY}" \
  "${BASE_URL}/api/v1/analyses/${ANALYSIS_B_ID}"

echo "=== 6. Poll Status & Deliver (run once analysis_status == completed) ==="
echo "Check status A: curl -H 'Authorization: Bearer \$CUSTOMER_A_KEY' ${BASE_URL}/api/v1/analyses/${ANALYSIS_A_ID}"
echo "Deliver A:      curl -X POST -H 'Authorization: Bearer \$CUSTOMER_A_KEY' ${BASE_URL}/api/v1/analyses/${ANALYSIS_A_ID}/deliver"
echo "Deliver B:      curl -X POST -H 'Authorization: Bearer \$CUSTOMER_B_KEY' ${BASE_URL}/api/v1/analyses/${ANALYSIS_B_ID}/deliver"
