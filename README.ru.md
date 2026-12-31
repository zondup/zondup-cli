# Zondup CLI и MCP-сервер — графики Prometheus и мобильные дашборды в один curl

[English version (README.md)](README.md) · [Сайт Zondup](https://zondup.ru/) · [Инструкция для ИИ-агентов (`/llms.txt`)](https://zondup.ru/llms.txt)

Отправляйте любые числа (CPU, RAM, диск VPS, задержку API, заказы, погоду, heartbeat задач cron/n8n) **одним текстовым `curl`** или через **ИИ-агента (CLI / удалённый MCP)** и получайте **мобильный дашборд с PromQL-графиками, Web Push и Telegram-уведомлениями (Pro)** за минуту.

- **Гостевой API без регистрации (`POST /v1/guest`):** ИИ-агент (Claude Code, Cursor, Codex, Hermes) сам создаёт рабочий кабинет и возвращает живую ссылку на телефон за ~20 секунд.
- **Текстовый Prometheus (`POST /v1/metrics`):** без Grafana Alloy, protobuf `remote_write` и отдельного VPS под мониторинг.
- **Коммерческое использование на Free:** до 20 активных панелей, 40 рядов, 5 алертов и 3 дня истории.
- **Ноль зависимостей:** `zondup.py` работает на стандартной библиотеке Python 3.8+; `zondup.sh` — чистый Bash + `curl`.
- **Встроенный MCP-сервер:** `python3 zondup.py mcp` (стандартный `stdio` для Claude Desktop, Claude Code, Cursor, Windsurf).

## Быстрый старт

```bash
curl -fsSL https://zondup.ru/zondup.py -o zondup.py
API_URL=https://zondup.ru TOKEN_FILE=./.api-token python3 zondup.py guest

# Отправка кастомной метрики одним curl
API_TOKEN=$(cat ./.api-token)
curl -fsS -X POST https://zondup.ru/v1/metrics \
  -H "X-API-Token: $API_TOKEN" \
  -H "Content-Type: text/plain" \
  --data-binary $'orders_today 42\nresponse_ms{route="checkout"} 118\n'

# Ссылка на мобильный дашборд
cat ./.owner-url
```

## Сборщик для VPS и Linux

```bash
API_URL=https://zondup.ru TOKEN_FILE=./.api-token \
  python3 zondup.py collect --instance web-01
```

Без Python — используйте `zondup.sh` (`bash zondup.sh collect --instance db-02`). Пример `systemd`-сервиса — в [`deploy/zondup-collector.service`](deploy/zondup-collector.service).

## Подключение MCP-сервера

- **Удалённый MCP (Streamable HTTP, без установки Python):** `https://zondup.ru/mcp` — работает без ключа (через `zondup_create_guest`) или с заголовком `X-API-Token` / `Authorization: Bearer`.
- **Локальный `stdio` MCP (`python3 zondup.py mcp`):** готовый конфиг в [`examples/04-mcp-claude-cursor.json`](examples/04-mcp-claude-cursor.json).

## Гайды и сравнения

- [Мониторинг VPS и Linux](https://zondup.ru/guides/vps-monitoring/)
- [Мониторинг cron, бэкапов, n8n и Hermes](https://zondup.ru/guides/workflow-monitoring/)
- [Сравнение с ThingSpeak, Ubidots и Blynk](https://zondup.ru/compare/thingspeak-ubidots-blynk/)
- [Сравнение с Grafana Cloud](https://zondup.ru/compare/grafana-cloud/)
- [Сравнение с Healthchecks.io](https://zondup.ru/compare/healthchecks/)
- [Сравнение с Uptime Kuma и Better Stack](https://zondup.ru/compare/uptime-kuma-better-stack/)

## Лицензия

MIT — см. [`LICENSE`](LICENSE).
