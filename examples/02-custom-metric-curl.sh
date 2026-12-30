#!/usr/bin/env bash
# Example 2: Push custom numeric metrics with a single curl (commercial-friendly)
set -euo pipefail

API_URL="${API_URL:-https://zondup.ru}"
TOKEN_FILE="${TOKEN_FILE:-./.api-token}"

if [ ! -f "$TOKEN_FILE" ]; then
  API_URL="$API_URL" TOKEN_FILE="$TOKEN_FILE" python3 zondup.py guest
  echo "Dashboard URL: $(cat ./.owner-url)"
fi

API_TOKEN="$(cat "$TOKEN_FILE")"
printf 'orders_today 42\napi_latency_ms{route="checkout"} 118\n' | \
  curl -fsS -X POST "${API_URL%/}/v1/metrics" \
    -H "X-API-Token: ${API_TOKEN}" \
    -H "Content-Type: text/plain" \
    --data-binary @-
echo ""
