#!/usr/bin/env python3
"""Zondup CLI, Linux/macOS metrics collector and MCP stdio adapter."""
import argparse
from collections import deque
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
import getpass
import gzip
from http.client import HTTPException
import json
import math
import os
from pathlib import Path
import re
import shutil
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

base = os.environ.get("API_URL", "http://127.0.0.1:8740").rstrip("/")
token = os.environ.get("API_TOKEN", "")
token_file = os.environ.get("TOKEN_FILE", "")
token_file_error = None
if token_file and not token and Path(token_file).exists():
    try:
        token = Path(token_file).read_text().strip()
    except (OSError, UnicodeError) as error:
        token_file_error = error
verbs = {"get", "post", "patch", "delete"}
get_ops = {"me", "settings", "folders", "dashboards", "panels", "overview",
           "alerts", "events", "tokens", "shares", "alerts/status", "health"}
METRICS_INPUT_HELP = "Pass Prometheus text on stdin. To list received metrics, run: python3 zondup.py get metrics."
CLI_HELP = """Zondup CLI (uses API_URL and TOKEN_FILE or API_TOKEN environment variables — do NOT pass --token).

Commands:
  guest                     Create a guest workspace (saves token to TOKEN_FILE)
                            Creation accepts $API_URL/terms/ (user agreement).
                            See $API_URL/privacy/ before creation. No Pro purchase.
  me | dashboards | overview | health
  get <path>                GET /v1/<path>   (e.g. get metrics, get dashboards/main)
  post <path> '<json>'      POST /v1/<path>  (e.g. post panels '{"dashboardId":"main",...}')
  patch <path> '<json>'     PATCH /v1/<path> (e.g. patch dashboards/main '{"revision":1,...}')
  delete <path> '<json>'    DELETE /v1/<path>
  metrics [--gzip]          POST Prometheus text from stdin to /v1/metrics
  collect --instance <name> Continuous Linux/macOS CPU, RAM, Disk collector
  mcp                       Start MCP stdio server

Example:
  API_URL=http://127.0.0.1:8740 TOKEN_FILE=./.api-token python3 zondup.py guest
  API_URL=http://127.0.0.1:8740 TOKEN_FILE=./.api-token python3 zondup.py get metrics
Full guide: $API_URL/llms.txt"""
ops = sorted(verbs | get_ops | {"guest", "preview", "metrics", "data", "query", "query/test", "query/preview", "event", "push/test"})


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class APIHTTPError(ValueError):
    def __init__(self, status, detail, retry_after=None):
        super().__init__(f"HTTP {status} {detail}")
        self.status = status
        self.detail = detail
        self.retry_after = retry_after


def call(op, payload=None, compress=False, session=None, path=None, timeout=60, demo=False):
    global token
    if op not in ops:
        raise ValueError("Available operations: " + ", ".join(ops))
    if op == "guest" and token:
        raise ValueError("Existing session configured. Use me or a separate environment.")
    if token_file_error and not token and not session:
        raise ValueError("Cannot read TOKEN_FILE. Check the file format and permissions.")
    if not token and op not in ("guest", "health"):
        raise ValueError("Set API_TOKEN or TOKEN_FILE, or create a guest first.")
    headers = {"X-API-Token": session or token, "Content-Type": "application/json"}
    method = "GET" if op in get_ops else "POST"
    endpoint = op
    if op in verbs:
        pattern = (r"(?:me|settings|folders|dashboards|panels|overview|alerts|metrics|events|tokens|shares|query|data|preview|event)"
                   r"(?:/[a-zA-Z0-9_:-]+){0,2}(?:\?[a-zA-Z0-9_=&:-]+)?")
        if not path or not re.fullmatch(pattern, path):
            raise ValueError("Provide a resource path like dashboards/main")
        method, endpoint = op.upper(), path
        if endpoint == "metrics" and method == "POST":
            raise ValueError("Send Prometheus text using the metrics operation")
    if op == "metrics":
        if not payload or not payload.strip():
            raise ValueError(METRICS_INPUT_HELP)
        data = payload.encode()
        headers["Content-Type"] = "text/plain"
        if demo:
            headers["X-Sample-Mode"] = "demo"
        if compress:
            data = gzip.compress(data)
            headers["Content-Encoding"] = "gzip"
    else:
        data = None if method == "GET" else json.dumps(payload or {}).encode()
    req = urllib.request.Request(base + "/v1/" + endpoint, data, headers, method=method)
    try:
        with urllib.request.build_opener(NoRedirect).open(req, timeout=timeout) as response:
            result = json.load(response)
    except urllib.error.HTTPError as error:
        with error:
            raise APIHTTPError(error.code, error.read().decode(errors="replace"), error.headers.get("Retry-After")) from None
    if op == "guest":
        token = result["token"]
        if token_file:
            with os.fdopen(os.open(token_file, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as out:
                out.write(token)
            if result.get("ownerUrl"):
                owner_path = os.environ.get("OWNER_URL_FILE") or str(Path(token_file).parent / ".owner-url")
                with os.fdopen(os.open(owner_path, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600), "w") as out:
                    out.write(result["ownerUrl"] + "\n")
            result.pop("token")
    elif (op == "preview" or (op == "post" and endpoint == "preview")) and token_file and result.get("ownerUrl"):
        owner_path = os.environ.get("OWNER_URL_FILE") or str(Path(token_file).parent / ".owner-url")
        with os.fdopen(os.open(owner_path, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600), "w") as out:
            out.write(result["ownerUrl"] + "\n")
    return result


def cpu_times():
    with Path("/proc/stat").open() as source:
        counters = [int(value) for value in source.readline().split()[1:9]]
    return sum(counters), counters[3] + counters[4]


class LinuxMetrics:
    def __init__(self):
        self.total, self.idle = cpu_times()

    def read(self):
        total, idle = cpu_times()
        elapsed = total - self.total
        busy = elapsed - (idle - self.idle)
        cpu = 100 * min(elapsed, max(0, busy)) / elapsed if elapsed > 0 else 0
        self.total, self.idle = total, idle
        memory = dict(line.split(":", 1) for line in Path("/proc/meminfo").read_text().splitlines())
        total_memory = int(memory["MemTotal"].split()[0])
        available_memory = int(memory["MemAvailable"].split()[0])
        disk = shutil.disk_usage("/")
        return {
            "cpu_usage_percent": cpu,
            "memory_usage_percent": 100 * (total_memory - available_memory) / total_memory,
            "disk_usage_percent": 100 * disk.used / disk.total,
        }


class MacOSMetrics:
    def read(self):
        top_out = subprocess.check_output(["top", "-l", "2", "-n", "0"], text=True)
        idles = re.findall(r"([0-9.]+)%\s+idle", top_out)
        if not idles:
            raise ValueError("Cannot parse CPU idle from top output")
        cpu = max(0.0, min(100.0, 100.0 - float(idles[-1])))
        vm = subprocess.check_output(["vm_stat"], text=True)
        page_match = re.search(r"page size of (\d+) bytes", vm)
        if not page_match:
            raise ValueError("Cannot parse page size from vm_stat output")
        page_size = int(page_match.group(1))
        total_memory = int(subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True).strip())

        def pages(label):
            match = re.search(rf"{re.escape(label)}:\s+(\d+)", vm)
            return int(match.group(1)) if match else 0

        available = (pages("Pages free") + pages("Pages inactive") + pages("Pages speculative") + pages("Pages purgeable")) * page_size
        memory = max(0.0, min(100.0, 100.0 * (total_memory - available) / total_memory))
        disk = shutil.disk_usage("/")
        return {
            "cpu_usage_percent": cpu,
            "memory_usage_percent": memory,
            "disk_usage_percent": 100.0 * disk.used / disk.total,
        }


BUFFER_SECONDS = 15 * 60
BUFFER_BATCHES = 30
ONCE_SECONDS = 120
DEMO_METRICS = {"cpu_usage_percent": 42.0, "memory_usage_percent": 56.0, "disk_usage_percent": 31.0}


@dataclass(frozen=True)
class MetricBatch:
    captured: float
    timestamp: int
    values: dict

    def encode(self, instance):
        return "".join(f'{name}{{instance="{instance}"}} {value:.2f} {self.timestamp}\n'
                       for name, value in self.values.items())


class RetryMetrics(Exception):
    def __init__(self, message, delay=0, uncertain=False):
        super().__init__(message)
        self.delay = delay
        self.uncertain = uncertain


class CollectorConfigurationError(ValueError):
    pass


def retry_delay(header):
    if not header:
        return 0
    try:
        value = float(header)
    except ValueError:
        try:
            value = parsedate_to_datetime(header).timestamp() - time.time()
        except (ValueError, OverflowError, OSError):
            return 0
    return max(0, value) if math.isfinite(value) else 0


def send_metrics(batches, instance, demo=False):
    payload = "".join(batch.encode(instance) for batch in batches)
    try:
        receipt = call("metrics", payload, timeout=10, demo=demo)
    except APIHTTPError as error:
        status = error.status
        if status in (401, 403):
            raise CollectorConfigurationError(f"HTTP {status}. Check that the token is active and allows sending metrics to this Zondup address.") from None
        if status == 429:
            try:
                receipt = json.loads(error.detail)
            except json.JSONDecodeError:
                receipt = None
            if not isinstance(receipt, dict) or "rejected" not in receipt:
                raise RetryMetrics("HTTP 429. Zondup is limiting requests.", retry_delay(error.retry_after) or 30) from None
        elif status == 408 or 500 <= status < 600:
            delay = retry_delay(error.retry_after) or (30 if status == 503 else 0)
            raise RetryMetrics(f"HTTP {status}. Zondup could not confirm the batch.", delay, uncertain=True) from None
        elif 300 <= status < 400:
            raise CollectorConfigurationError(f"HTTP {status}. Use the final Zondup URL (usually HTTPS). The token was not forwarded.") from None
        elif status == 400:
            raise CollectorConfigurationError("HTTP 400. Zondup rejected the batch. Check the source clock and instance label.") from None
        else:
            raise CollectorConfigurationError(f"HTTP {status}. Check the Zondup URL and the /v1/metrics endpoint.") from None
    except (OSError, HTTPException) as error:
        reason = getattr(error, "reason", error)
        if isinstance(reason, ssl.SSLError):
            raise CollectorConfigurationError("TLS failed. Check the Zondup URL and its certificate.") from None
        raise RetryMetrics("Network error. Zondup could not confirm the batch.", uncertain=True) from None
    except (json.JSONDecodeError, UnicodeError):
        raise CollectorConfigurationError("Zondup returned unreadable data. Check that the URL leads directly to Zondup.") from None

    if not isinstance(receipt, dict):
        raise CollectorConfigurationError("Zondup returned an invalid metrics receipt. Check the server URL.")
    accepted, rejected = receipt.get("accepted"), receipt.get("rejected")
    expected = {(name, batch.timestamp) for batch in batches for name in batch.values}
    if type(accepted) is not int or accepted < 0 or not isinstance(rejected, list) or accepted + len(rejected) != len(expected):
        raise CollectorConfigurationError("Zondup returned an incomplete metrics receipt. Delivery could not be confirmed.")
    reasons = {}
    for item in rejected:
        if not isinstance(item, dict) or not isinstance(item.get("metric"), str) or type(item.get("timestamp")) is not int:
            raise CollectorConfigurationError("Zondup returned an invalid rejected sample. Delivery could not be confirmed.")
        point = item["metric"], item["timestamp"]
        if point not in expected or not isinstance(item.get("reason"), str):
            raise CollectorConfigurationError("Zondup reported a rejection for an unknown sample. Delivery could not be confirmed.")
        expected.remove(point)
        reasons.setdefault(item["reason"], []).append(item["metric"])
    return accepted, reasons


def report_metrics(accepted, reasons, uncertain):
    print(f"Zondup confirmed {accepted} samples.", flush=True)
    advice = {
        "outside_history": "The samples are older than the account's history window.",
        "metric_limit": "The account's metric name limit is reached. Check the Metrics page and plan limits.",
        "series_limit": "The account's active series limit is reached. Check the Metrics page and plan limits.",
        "interval_30s": "Use one collector for each instance label and allow at least 30 seconds between samples.",
    }
    if uncertain:
        advice["interval_30s"] = "The interval is occupied after an unconfirmed request. Check Metrics for the original points. These samples will not be sent again."
    for reason, metrics in reasons.items():
        names = ", ".join(sorted(set(metrics)))
        message = advice.get(reason, "The reason was not recognized. Check the Metrics page.")
        print(f"Zondup rejected {len(metrics)} samples ({names}). {message}", file=sys.stderr, flush=True)


def run_collector(read_metrics, options):
    instance = options.instance.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')
    pending, sending = deque(), deque()
    start = time.monotonic()
    next_sample = start + (0 if options.demo else 1)
    retry_at, attempts, uncertain = start, 0, False
    last_timestamp = None
    try:
        while True:
            now = time.monotonic()
            if options.once and now > start + ONCE_SECONDS:
                raise ValueError("The test expired before Zondup confirmed the batch. Check connectivity and try again.")
            if now >= next_sample:
                timestamp = time.time_ns() // 1_000_000
                if last_timestamp is not None and timestamp - last_timestamp < 30000:
                    if timestamp < last_timestamp:
                        print("The source clock moved backward. Check its time synchronization.", file=sys.stderr, flush=True)
                    next_sample = now + min(options.interval, (30000 - timestamp + last_timestamp) / 1000)
                else:
                    pending.append(MetricBatch(now, timestamp, read_metrics()))
                    last_timestamp = timestamp
                    next_sample = math.inf if options.once else now + options.interval

            dropped = 0
            while sending or pending:
                oldest = sending if sending else pending
                if now - oldest[0].captured < BUFFER_SECONDS and len(sending) + len(pending) <= BUFFER_BATCHES:
                    break
                dropped += len(oldest.popleft().values)
            if dropped:
                print(f"Zondup discarded {dropped} unconfirmed samples after reaching the buffer limit.", file=sys.stderr, flush=True)

            if now >= retry_at and (sending or pending):
                if not sending:
                    sending, pending = pending, deque()
                    uncertain = False
                try:
                    accepted, reasons = send_metrics(sending, instance, options.demo)
                except RetryMetrics as error:
                    uncertain = uncertain or error.uncertain
                    delay = max(error.delay, (5, 10, 20, 40, 60)[min(attempts, 4)])
                    attempts += 1
                    retry_at = time.monotonic() + delay
                    if options.once and (attempts >= 3 or retry_at > start + ONCE_SECONDS):
                        raise ValueError(f"{error} Test batch delivery could not be confirmed. Run it again when Zondup is reachable.") from None
                    print(f"{error} Retrying in {math.ceil(delay)}s. {len(sending) + len(pending)} batches buffered.", file=sys.stderr, flush=True)
                else:
                    report_metrics(accepted, reasons, uncertain)
                    sending.clear()
                    attempts = 0
                    if options.once:
                        return 1 if reasons else 0
            wake = min(next_sample, retry_at) if pending or sending else next_sample
            time.sleep(max(0, wake - time.monotonic()))
    finally:
        if sending or pending:
            count = sum(len(batch.values) for queue in (sending, pending) for batch in queue)
            print(f"Zondup stopped with {count} unconfirmed samples in memory.", file=sys.stderr, flush=True)


def collect(args):
    global base, token
    parser = argparse.ArgumentParser(prog="zondup.py collect", description="Send Linux/macOS CPU, memory and disk metrics to Zondup.")
    parser.add_argument("--url", default=os.environ.get("API_URL"), help="Zondup site address, for example https://zondup.example.com")
    parser.add_argument("--interval", type=int, default=os.environ.get("COLLECT_INTERVAL", "30"), help="Seconds between batches, at least 30")
    parser.add_argument("--instance", default=os.environ.get("INSTANCE_NAME"), help="Stable source label, hostname by default (demo-web-01 in demo mode)")
    parser.add_argument("--once", action="store_true", help="Send and verify one batch, with at most three attempts")
    parser.add_argument("--demo", action="store_true", help="Use synthetic values with --once on any OS")
    options = parser.parse_args(args)
    address = (options.url or "").strip()
    try:
        url = urllib.parse.urlsplit(address)
        if url.port == 0:
            raise ValueError("invalid port")
    except ValueError:
        parser.error("The Zondup URL has an invalid host or port")
    if url.scheme not in ("http", "https") or not url.hostname or url.username is not None or url.path not in ("", "/") or url.query or url.fragment:
        parser.error("Set API_URL or --url to the Zondup site address, without /v1/metrics or a token")
    base = address.rstrip("/")
    if options.interval < 30:
        parser.error("--interval must be at least 30 seconds")
    if options.demo and not options.once:
        parser.error("Use --demo with --once to send a single synthetic batch")
    if not options.demo and sys.platform not in ("linux", "darwin"):
        parser.error("Collection supports Linux and macOS. On other OS send metrics to /v1/metrics (--once --demo only tests API connectivity, not real monitoring).")
    if options.instance is None:
        options.instance = "demo-web-01" if options.demo else socket.gethostname()
    if not options.instance.strip() or len(options.instance.encode()) > 300:
        parser.error("--instance must contain a source name of at most 300 bytes")
    if not token:
        if token_file or not sys.stdin.isatty():
            parser.error("Set API_TOKEN or point TOKEN_FILE to a readable, non-empty token file")
        token = getpass.getpass("Zondup API token: ").strip()
        if not token:
            parser.error("Zondup API token is required")
    token = token.strip()
    if not token or not token.isascii() or any(char.isspace() for char in token):
        parser.error("Provide one Zondup API token without spaces or line breaks")

    mode = "synthetic" if options.demo else ("macOS" if sys.platform == "darwin" else "Linux")
    print(f"Sending {mode} metrics for {options.instance!r} to {base}.", flush=True)
    if options.demo:
        return run_collector(lambda: DEMO_METRICS, options)
    if sys.platform == "darwin":
        try:
            return run_collector(MacOSMetrics().read, options)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            raise ValueError("Cannot read macOS metrics. Ensure top, vm_stat and sysctl are available.") from error
    try:
        return run_collector(LinuxMetrics().read, options)
    except (OSError, KeyError) as error:
        raise ValueError("Cannot read Linux metrics. Run the collector on Linux with /proc/stat and /proc/meminfo available.") from error


def copy_guest(board):
    source = os.environ.get("GUEST_TOKEN")
    if not source or not token:
        raise ValueError("Both GUEST_TOKEN and target API_TOKEN are required.")
    guest = call("me", session=source)
    target = call("me")
    if guest["plan"] != "guest" or target["plan"] == "guest" or guest["id"] == target["id"]:
        raise ValueError("Use a guest source and a separate registered destination.")
    panels = [p for p in call("panels", session=source)["panels"] if not p.get("system")]
    if not panels:
        raise ValueError("No custom panels in the guest workspace")
    present = call("get", path="panels?dashboardId="+board)["panels"]
    if len(present) + len(panels) > target["limits"]["panels"]:
        raise ValueError("Not enough free panel slots")
    if any(v["title"] == p["title"] for p in panels for v in present):
        raise ValueError("A panel with this title already exists")
    rev = target["revision"]
    if board == "main" and not target["initialized"]:
        rev = call("post", {"revision": rev, "title": "Основной"}, path="dashboards")["revision"]
    created = []
    for panel in panels:
        panel.pop("id")
        panel["dashboardId"] = board
        if present:
            panel.pop("layout", None)
        saved = call("post", {**panel, "revision": rev}, path="panels")
        rev = saved["revision"]
        created.append(saved["id"])
    return {"created": created, "url": base + "/#board/" + board}


def tool(name, args):
    if name == "zondup_help":
        guide = Path(__file__).with_name("web").joinpath("public", "llms.txt")
        if guide.is_file():
            return guide.read_text()
        if not os.environ.get("API_URL"):
            return "Set API_URL to the Zondup site address. For collector options, run python3 zondup.py collect --help."
        with urllib.request.build_opener(NoRedirect).open(base + "/llms.txt", timeout=15) as response:
            return response.read().decode()
    if name != "zondup":
        raise ValueError("Unknown tool")
    op = args["operation"]
    result = call(op, args.get("text") if op == "metrics" else args.get("body"), args.get("gzip"), path=args.get("path"))
    if op == "guest":
        result.pop("token", None)
        result["session"] = "TOKEN_FILE" if token_file else "in memory for this MCP process"
    return json.dumps(result, ensure_ascii=False)


def rpc(req):
    method = req["method"]
    params = req.get("params", {})
    if method == "initialize":
        versions = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
        version = params.get("protocolVersion")
        return {"protocolVersion": version if version in versions else versions[0],
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "zondup", "version": "0.1.0"}}
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": [
            {"name": "zondup_help", "description": "Zondup API, onboarding, limits, and examples",
             "inputSchema": {"type": "object", "properties": {}}},
            {"name": "zondup", "description": "Call Zondup. Read zondup_help first. Start with me. Before guest creation, show the user /terms/ and /privacy/ on this origin and obtain their instruction. Creation accepts the user agreement. For get, post, patch or delete pass path relative to /v1/. Supply text for metrics and body for JSON. Changes persist.",
             "inputSchema": {"type": "object", "required": ["operation"],
                             "properties": {"operation": {"type": "string", "enum": ops},
                                            "path": {"type": "string"}, "body": {"type": "object"}, "text": {"type": "string"},
                                            "gzip": {"type": "boolean"}}}}]}
    if method == "tools/call":
        try:
            content = tool(params["name"], params.get("arguments", {}))
            return {"content": [{"type": "text", "text": content}]}
        except Exception as exc:
            return {"isError": True, "content": [{"type": "text", "text": str(exc)}]}
    raise NotImplementedError(method)


def serve():
    for line in sys.stdin:
        reply = {"jsonrpc": "2.0", "id": None}
        try:
            req = json.loads(line)
            if "id" not in req:
                continue
            reply["id"] = req["id"]
            reply["result"] = rpc(req)
        except NotImplementedError:
            reply["error"] = {"code": -32601, "message": "Method not found"}
        except Exception as exc:
            reply["error"] = {"code": -32600, "message": str(exc)}
        print(json.dumps(reply, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    try:
        op = sys.argv[1] if len(sys.argv) > 1 else "help"
        if op == "mcp":
            serve()
        elif op == "collect":
            try:
                sys.exit(collect(sys.argv[2:]))
            except CollectorConfigurationError as exc:
                print(exc, file=sys.stderr, flush=True)
                sys.exit(78)
        elif op in ("help", "--help", "-h"):
            print(CLI_HELP)
        elif op.startswith("-"):
            raise ValueError(f"Unknown flag {op!r}. Pass API_URL and TOKEN_FILE (or API_TOKEN) as environment variables, not CLI flags. Run: python3 zondup.py --help")
        elif op in verbs:
            payload = json.loads(sys.argv[3]) if len(sys.argv)>3 else {}
            print(json.dumps(call(op, payload, path=sys.argv[2]), ensure_ascii=False, indent=2))
        elif op == "copy-guest":
            print(json.dumps(copy_guest(sys.argv[2] if len(sys.argv)>2 else "main")))
        else:
            if op == "metrics" and sys.stdin.isatty():
                raise ValueError(METRICS_INPUT_HELP)
            body = sys.stdin.read() if op == "metrics" else json.loads(sys.argv[2]) if len(sys.argv) > 2 else {}
            print(json.dumps(call(op, body, "--gzip" in sys.argv), ensure_ascii=False, indent=2))
    except KeyboardInterrupt:
        sys.exit(130)
    except Exception as exc:
        sys.exit(str(exc))

