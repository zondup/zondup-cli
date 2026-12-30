#!/usr/bin/env bash
# Example 3: Cron / backup / n8n heartbeat + numeric telemetry in one HTTP POST
set -euo pipefail

API_URL="${API_URL:-https://zondup.ru}"
API_TOKEN="${API_TOKEN:-$(cat ./.api-token)}"
JOB="${1:-pg_nightly}"
DURATION_SEC="${2:-47}"
SIZE_MB="${3:-812}"

printf 'backup_ok{job="%s"} 1\nbackup_duration_sec{job="%s"} %s\nbackup_size_mb{job="%s"} %s\n' \
  "$JOB" "$JOB" "$DURATION_SEC" "$JOB" "$SIZE_MB" | \
  curl -fsS -X POST "${API_URL%/}/v1/metrics" \
    -H "X-API-Token: ${API_TOKEN}" \
    -H "Content-Type: text/plain" \
    --data-binary @-
echo ""
