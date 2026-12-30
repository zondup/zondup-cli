#!/usr/bin/env bash
# Example 1: Monitor a Linux/macOS VPS (CPU, RAM, disk every 30s)
set -euo pipefail

export API_URL="${API_URL:-https://zondup.ru}"
export TOKEN_FILE="${TOKEN_FILE:-./.api-token}"
INSTANCE="${1:-$(hostname)}"

if [ ! -f "$TOKEN_FILE" ]; then
  python3 zondup.py guest
  echo "Dashboard URL: $(cat ./.owner-url)"
fi

exec python3 zondup.py collect --instance "$INSTANCE"
