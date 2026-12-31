# Zondup CLI & MCP Server — No-Server Prometheus Charts in 1 curl

[Русская версия (README.ru.md)](README.ru.md) · [English Website](https://zondup.ru/en/) · [AI Agent Guide (`/llms.txt`)](https://zondup.ru/llms.txt) · [APIs.json](https://zondup.ru/apis.json)

Push any numeric metric (CPU, RAM, disk, API latency, prices, sales, weather, cron/n8n heartbeats) with a **single plain-text `curl`** or through an **AI agent (CLI / hosted MCP)** and open a clean **mobile dashboard with PromQL charts, Web Push, and Pro Telegram alerts** in under 60 seconds.

- **Zero-registration guest API (`POST /v1/guest`):** your AI coding agent (Claude Code, Cursor, Codex, Windsurf, Hermes) can spin up a live workspace and return a working mobile URL in ~20 seconds — no manual signup or API-key copy-paste required.
- **Plain-text Prometheus ingestion (`POST /v1/metrics`):** no Grafana Alloy, no Snappy-protobuf `remote_write`, no extra monitoring VPS to maintain.
- **Commercial-friendly Free tier:** unlike non-commercial IoT tiers (ThingSpeak Free, Ubidots STEM), Zondup Free allows commercial projects (20 active panels, 40 active series, 5 alerts, 5 read-only share links, 3-day history).
- **Zero dependencies:** `zondup.py` uses Python 3.8+ standard library only; `zondup.sh` uses pure Bash + `curl`.
- **Built-in MCP server:** `python3 zondup.py mcp` exposes Zondup tools over standard MCP `stdio` for Claude Desktop, Claude Code, Cursor, Windsurf, and other MCP clients.

---

## 1. Quickstart: Zero-Registration Guest Workspace + 1-curl Chart

```bash
# 1. Download standalone CLI (Python 3.8+, stdlib only)
curl -fsSL https://zondup.ru/zondup.py -o zondup.py

# 2. Create a guest workspace (saves ./.api-token and ./.owner-url with 0600 permissions)
API_URL=https://zondup.ru TOKEN_FILE=./.api-token python3 zondup.py guest

# 3. Push any custom Prometheus metric with 1 curl
API_TOKEN=$(cat ./.api-token)
curl -fsS -X POST https://zondup.ru/v1/metrics \
  -H "X-API-Token: $API_TOKEN" \
  -H "Content-Type: text/plain" \
  --data-binary $'orders_today 42\nresponse_ms{route="checkout"} 118\n'

# 4. Open your live mobile dashboard URL
cat ./.owner-url
```

> **Note:** Guest mode includes 3 active panels, 3 metrics, 1 alert, and 15 minutes of history. Click **Sign up** inside the dashboard (free email OTP) to keep the same workspace with **20 panels, 40 active series, 5 alerts, and 3 days of history**.

---

## 2. Monitor Multiple VPS & Linux / macOS Hosts

Run the collector on each host with the same workspace token and a distinct `--instance` label:

```bash
# Python collector (Linux & macOS — CPU, RAM, filesystem disk usage every 30s)
API_URL=https://zondup.ru TOKEN_FILE=./.api-token \
  python3 zondup.py collect --instance web-01

# Pure Bash collector (Linux without Python — requires curl 7.55+)
curl -fsSL https://zondup.ru/zondup.sh -o zondup.sh
API_URL=https://zondup.ru TOKEN_FILE=./.api-token \
  bash zondup.sh collect --instance db-02
```

For reboot persistence on Linux, see [`deploy/zondup-collector.service`](deploy/zondup-collector.service).

---

## 3. Cron, Backup & n8n Heartbeat Monitoring (Plus Real Numbers)

Push both a heartbeat and useful numbers (duration, archive size, rows processed) in one HTTP call — then alert on missed runs with `absent_over_time(backup_ok{job="pg_nightly"}[26h])` or anomalous sizes with `backup_size_mb < 10`:

```bash
printf 'backup_ok{job="pg_nightly"} 1\nbackup_duration_sec{job="pg_nightly"} 47\nbackup_size_mb{job="pg_nightly"} 812\n' | \
  curl -fsS -X POST https://zondup.ru/v1/metrics \
    -H "X-API-Token: $API_TOKEN" --data-binary @-
```

---

## 4. MCP Server: Hosted Remote (`https://zondup.ru/mcp`) & Local `stdio`

### Option A · Hosted Remote MCP (Streamable HTTP — no Python required)

Connect directly from ChatGPT, Claude, Cursor, Windsurf, or MCP Inspector:

- **Endpoint:** `https://zondup.ru/mcp` (`streamable-http`)
- **Authentication:** optional `Authorization: Bearer <API_TOKEN>` or `X-API-Token: <API_TOKEN>` header — or connect keyless and let the agent call `zondup_create_guest` for an instant zero-registration workspace.

```json
{
  "mcpServers": {
    "zondup": {
      "url": "https://zondup.ru/mcp"
    }
  }
}
```

### Option B · Local `stdio` MCP (`python3 zondup.py mcp`)

Zondup also ships with a zero-dependency **Model Context Protocol (MCP)** stdio server built directly into `zondup.py`.

Add it to **Claude Desktop**, **Claude Code**, **Cursor**, or **Windsurf** (see [`examples/04-mcp-claude-cursor.json`](examples/04-mcp-claude-cursor.json)):

```json
{
  "mcpServers": {
    "zondup": {
      "command": "python3",
      "args": ["/absolute/path/to/zondup.py", "mcp"],
      "env": {
        "API_URL": "https://zondup.ru",
        "TOKEN_FILE": "/absolute/path/to/.api-token"
      }
    }
  }
}
```

### Exposed MCP capabilities
- Create/inspect workspace & check limits (`guest`, `me`, `preview`)
- Push Prometheus metrics (`metrics`) and test PromQL queries (`query`)
- Create and manage dashboards, sections, panels, Overview pins, and layouts
- Create, toggle, and inspect PromQL threshold & `absent_over_time` missed-run alerts

### Glama MCP Server Listing

Zondup MCP Server is listed on the [Glama MCP Server Directory](https://glama.ai/mcp/servers/zondup/zondup-cli), where you can:
- browse the server's tools and check its quality score
- test the server online using [MCP Inspector](https://glama.ai/mcp/inspector) before installing it

[![Zondup MCP server](https://glama.ai/mcp/servers/zondup/zondup-cli/badges/card.svg)](https://glama.ai/mcp/servers/zondup/zondup-cli)

---

## 5. Honest Comparisons

- [Zondup vs ThingSpeak, Ubidots & Blynk](https://zondup.ru/en/compare/thingspeak-ubidots-blynk/) — commercial-friendly custom HTTP charts with PromQL & zero signup
- [Zondup vs Grafana Cloud](https://zondup.ru/en/compare/grafana-cloud/) — 1 plain-text `curl` without Grafana Alloy or Snappy protobuf `remote_write`
- [Zondup vs Healthchecks.io](https://zondup.ru/en/compare/healthchecks/) — cron & backup heartbeats plus numeric trend charts
- [Zondup vs Uptime Kuma & Better Stack](https://zondup.ru/en/compare/uptime-kuma-better-stack/) — hosted custom metrics without maintaining a monitoring VPS

---

## Pricing & International Pro Waitlist

- **Guest ($0, zero signup):** 1 dashboard, 3 panels, 3 metrics, 1 alert, 15m retention.
- **Free ($0, commercial use allowed):** 1 dashboard, 20 panels, 20 metrics, 40 active series, 5 alerts, 5 read-only share links, 3-day retention.
- **Pro (93-day retention, 10 dashboards, 100 metrics, 200 series, 50 alerts, Telegram notifications):** online checkout currently supports Russian cards & SBP. Need Pro with an international card? Join the waitlist at [zondup.ru/en/#waitlist](https://zondup.ru/en/#waitlist) or email `support@zondup.ru`.

## License

MIT — see [`LICENSE`](LICENSE).
