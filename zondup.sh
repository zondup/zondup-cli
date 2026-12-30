#!/usr/bin/env bash
# Zondup Linux/macOS metrics sender. Run with --help for configuration.
set -uo pipefail
export LC_ALL=C

usage() {
    cat <<'HELP'
Usage: bash zondup.sh [--url URL] [--instance NAME] [--interval SECONDS] [--once [--demo]]

Send Linux or macOS CPU, memory and root disk usage to Zondup every 30 seconds.
Environment: API_URL, INSTANCE_NAME, COLLECT_INTERVAL, TOKEN_FILE or API_TOKEN.
Without a configured token, prompt in an interactive terminal.
--once  Send one batch and verify the receipt. At most three attempts.
--demo  Use synthetic values with --once. Only use in a test workspace (not for monitoring).
Requires curl 7.55+ (jq optional).
HELP
}

warn() { printf '%s\n' "$*" >&2; }
configuration_error() { warn "$*"; return 2; }

mono_seconds() {
    local uptime
    if IFS=' ' read -r uptime _ 2>/dev/null </proc/uptime; then
        printf '%s\n' "${uptime%%.*}"
    else
        printf '%s\n' "$SECONDS"
    fi
}

epoch_seconds() { date +%s; }

read_cpu() {
    local entry user nice system idle wait irq softirq steal
    read -r entry user nice system idle wait irq softirq steal _ </proc/stat || return 1
    [[ $entry == cpu && $steal =~ ^[0-9]+$ ]] || return 1
    cpu_idle=$((idle + wait))
    cpu_total=$((user + nice + system + irq + softirq + steal + cpu_idle))
}

sample_macos() {
    local percent memory disk total_mem
    percent=$(top -l 2 -n 0 2>/dev/null | awk '
        /idle/ {
            if (match($0, /[0-9]+(\.[0-9]+)?%[[:space:]]+idle/)) {
                s = substr($0, RSTART, RLENGTH)
                sub(/%.*/, "", s)
                idle = s + 0
                found = 1
            }
        }
        END {
            if (!found) exit 1
            u = 100 - idle
            if (u < 0) u = 0
            if (u > 100) u = 100
            printf "%.2f", u
        }
    ') || return 1
    total_mem=$(sysctl -n hw.memsize 2>/dev/null) || return 1
    [[ $total_mem =~ ^[0-9]+$ && $total_mem -gt 0 ]] || return 1
    memory=$(vm_stat 2>/dev/null | awk -v total="$total_mem" '
        /page size of [0-9]+ bytes/ {
            if (match($0, /page size of [0-9]+ bytes/)) {
                s = substr($0, RSTART, RLENGTH)
                gsub(/[^0-9]/, "", s)
                ps = s + 0
            }
        }
        /^Pages (free|inactive|speculative|purgeable):/ {
            v = $NF
            gsub(/[^0-9]/, "", v)
            avail_pages += v + 0
        }
        END {
            if (ps <= 0 || total <= 0) exit 1
            u = 100 * (total - avail_pages * ps) / total
            if (u < 0) u = 0
            if (u > 100) u = 100
            printf "%.2f", u
        }
    ') || return 1
    disk=$(df -Pk / 2>/dev/null | awk '
        NR == 2 && $2 > 0 {
            u = 100 * ($2 - $4) / $2
            if (u < 0) u = 0
            if (u > 100) u = 100
            printf "%.2f", u
            found = 1
        }
        END {if (!found) exit 1}
    ') || return 1
    values=("$percent" "$memory" "$disk")
}

sample_metrics() {
    local old_total=$cpu_total old_idle=$cpu_idle percent memory disk
    if (( demo )); then
        values=(42.00 56.00 31.00)
        return
    fi
    if [[ ${os_kind:-linux} == darwin ]]; then
        sample_macos
        return
    fi
    read_cpu || return 1
    percent=$(awk -v total="$((cpu_total - old_total))" -v idle="$((cpu_idle - old_idle))" '
        BEGIN {
            if (total <= 0) exit 1
            usage = 100 * (total - idle) / total
            printf "%.2f", usage < 0 ? 0 : (usage > 100 ? 100 : usage)
        }
    ') || return 1
    memory=$(awk '
        $1 == "MemTotal:" {total = $2}
        $1 == "MemAvailable:" {available = $2; found = 1}
        END {
            if (total <= 0 || !found || available > total) exit 1
            printf "%.2f", 100 * (total - available) / total
        }
    ' /proc/meminfo) || return 1
    disk=$(df -Pk / | awk '
        NR == 2 && $2 > 0 {printf "%.2f", 100 * $3 / $2; found = 1}
        END {if (!found) exit 1}
    ') || return 1
    values=("$percent" "$memory" "$disk")
}

retry_after() {
    local hint=$1 epoch delay=0
    if [[ $hint =~ ^[0-9]{1,10}$ ]]; then
        delay=$((10#$hint))
    elif [[ $hint =~ ^[A-Za-z]{3},[[:space:]] && $hint == *' GMT' ]]; then
        epoch=$(date -ud "$hint" +%s 2>/dev/null) ||
            epoch=$(date -ujf '%a, %d %b %Y %T GMT' "$hint" +%s 2>/dev/null) || epoch=0
        delay=$((epoch - $(epoch_seconds)))
    fi
    (( delay > 0 )) || delay=0
    printf '%s\n' "$delay"
}

use_jq() {
    [[ ${NO_JQ:-0} != 1 ]] && command -v jq >/dev/null 2>&1
}

has_rejected_receipt() {
    local receipt=$1
    if use_jq; then
        jq -e 'type == "object" and has("rejected")' <<< "$receipt" >/dev/null 2>&1
        return
    fi
    awk '
        BEGIN { body = "" }
        { body = body $0 }
        END {
            gsub(/^[[:space:]]+|[[:space:]]+$/, "", body)
            if (substr(body, 1, 1) != "{" || substr(body, length(body), 1) != "}") exit 1
            if (body !~ /"rejected"[[:space:]]*:[[:space:]]*\[/) exit 1
            exit 0
        }
    ' <<< "$receipt"
}

check_receipt_awk() {
    local receipt=$1 payload=$2 expected=$3
    awk -v expected="$expected" -v receipt="$receipt" '
        NF > 0 {
            n = split($0, parts, " ")
            ts = parts[n]
            m = $0
            sub(/\{.*/, "", m)
            if (m != "" && ts ~ /^[0-9]+$/) pts[m SUBSEP ts] = 1
        }
        END {
            r = receipt
            gsub(/\r|\n/, " ", r)
            gsub(/^[[:space:]]+|[[:space:]]+$/, "", r)
            if (substr(r, 1, 1) != "{" || substr(r, length(r), 1) != "}") exit 1
            if (!match(r, /"accepted"[[:space:]]*:[[:space:]]*[0-9]+([[:space:]]*[,}])/)) exit 1
            acc_str = substr(r, RSTART, RLENGTH)
            gsub(/[^0-9]/, "", acc_str)
            accepted = acc_str + 0
            if (!match(r, /"rejected"[[:space:]]*:[[:space:]]*\[/)) exit 1
            rest = substr(r, RSTART + RLENGTH)
            end_arr = index(rest, "]")
            if (end_arr == 0) exit 1
            arr = substr(rest, 1, end_arr - 1)
            gsub(/^[[:space:]]+|[[:space:]]+$/, "", arr)
            rej_count = 0
            if (arr != "") {
                while (match(arr, /\{[^{}]*\}/)) {
                    obj = substr(arr, RSTART, RLENGTH)
                    arr = substr(arr, RSTART + RLENGTH)
                    if (!match(obj, /"metric"[[:space:]]*:[[:space:]]*"[^"]+"/)) exit 1
                    m = substr(obj, RSTART, RLENGTH)
                    sub(/^[^:]*:[[:space:]]*"/, "", m); sub(/"$/, "", m)
                    if (!match(obj, /"timestamp"[[:space:]]*:[[:space:]]*[0-9]+/)) exit 1
                    ts = substr(obj, RSTART, RLENGTH)
                    gsub(/[^0-9]/, "", ts)
                    if (!match(obj, /"reason"[[:space:]]*:[[:space:]]*"[^"]*"/)) exit 1
                    reason = substr(obj, RSTART, RLENGTH)
                    sub(/^[^:]*:[[:space:]]*"/, "", reason); sub(/"$/, "", reason)
                    key = m SUBSEP ts
                    if (!(key in pts) || (key in seen)) exit 1
                    seen[key] = 1
                    rej_count++
                    rcount[reason]++
                    if (!((reason SUBSEP m) in rmet_seen)) {
                        rmet_seen[reason SUBSEP m] = 1
                        rmet[reason] = (reason in rmet ? rmet[reason] ", " m : m)
                    }
                }
                gsub(/[[:space:],]/, "", arr)
                if (arr != "") exit 1
            }
            if (accepted + rej_count != expected) exit 1
            print accepted
            for (reason in rcount) {
                printf "%d\t%s\t%s\n", rcount[reason], reason, rmet[reason]
            }
        }
    ' <<< "$payload"
}

check_receipt() {
    local receipt=$1 payload=$2 expected=$3
    if use_jq; then
        jq -ce --argjson count "$expected" --rawfile batch <(printf '%s' "$payload") '
            ($batch | split("\n") | map(select(length > 0) | [split("{")[0], (split(" ")[-1] | tonumber)])) as $points
            | if type != "object" or (.accepted | type != "number" or . < 0 or . != floor)
                or (.rejected | type != "array") or (.accepted + (.rejected | length) != $count)
              then error("incomplete receipt")
              else . end
            | (.rejected | map([.metric, .timestamp])) as $rejected
            | if ($rejected | unique | length) != ($rejected | length)
                or ($rejected - $points | length) != 0
                or any(.rejected[]; (.reason | type != "string"))
              then error("invalid rejected sample")
              else . end
            | [.accepted, (
                .rejected | group_by(.reason)[] | [length, .[0].reason, (map(.metric) | unique | join(", "))] | @tsv
            )] | .[]
        ' -r <<< "$receipt" 2>/dev/null
    else
        check_receipt_awk "$receipt" "$payload" "$expected"
    fi
}

send_batch() {
    local payload=$1 expected=$2 demo_batch=$3 result code status hint receipt report accepted count reason metrics advice hdr_file
    local sample_kind=source
    if (( demo_batch )); then sample_kind=demo; fi
    retry_delay=0
    send_uncertain=0
    hdr_file=$(mktemp "${TMPDIR:-/tmp}/collector-hdr.XXXXXX") || {
        send_uncertain=1; retry_message="Could not create temporary header file."; return 1
    }
    result=$(printf '%s' "$payload" | curl --disable --silent --globoff --proto '=http,https' \
        --connect-timeout 5 --max-time 10 --max-filesize 1048576 \
        --dump-header "$hdr_file" \
        --header @<(printf 'X-API-Token: %s\n' "$api_token") \
        --header 'Content-Type: text/plain' --header "X-Sample-Mode: $sample_kind" --data-binary @- \
        --write-out $'\n%{http_code}' "$url/v1/metrics")
    code=$?
    hint=$(awk '
        { sub(/\r$/, "") }
        tolower($0) ~ /^retry-after:[[:space:]]*/ {
            sub(/^[^:]*:[[:space:]]*/, "")
            sub(/[[:space:]]+$/, "")
            val = $0
        }
        END { printf "%s", val }
    ' "$hdr_file" 2>/dev/null)
    rm -f "$hdr_file"
    if (( code != 0 )); then
        case "$code" in
            1|2|3|4|43|48) warn "curl could not prepare the request (exit $code). Check the Zondup URL and curl version."; return 78 ;;
            35|51|58|59|60|66|77|82|83|90|91) warn "TLS failed (curl exit $code). Check the Zondup URL, CA certificates and system clock."; return 78 ;;
            63) warn "Zondup returned an unexpectedly large response. Check the URL."; return 78 ;;
            *) send_uncertain=1; retry_message="Network error (curl exit $code). Delivery could not be confirmed."; return 1 ;;
        esac
    fi
    status=${result##*$'\n'}
    receipt=${result%$'\n'*}
    case "$status" in
        200|429)
            if [[ $status == 429 ]] && ! has_rejected_receipt "$receipt"; then
                retry_delay=$(retry_after "$hint")
                (( retry_delay > 0 )) || retry_delay=30
                retry_message="HTTP 429. Zondup throttled the request."
                return 1
            fi
            report=$(check_receipt "$receipt" "$payload" "$expected") || {
                warn "HTTP $status. Zondup returned an invalid metrics receipt. Check the URL. Delivery could not be confirmed."
                return 78
            }
            {
                read -r accepted
                rejected=$((expected - accepted))
                if (( accepted > 0 )); then
                    printf 'Zondup confirmed %s samples.\n' "$accepted"
                fi
                while IFS=$'\t' read -r count reason metrics; do
                    case "$reason" in
                        outside_history) advice="These samples are older than the account's history window." ;;
                        metric_limit) advice="The metric name limit is reached. Check the plan and the Metrics page." ;;
                        series_limit) advice="The active series limit is reached. Check the plan and the Metrics page." ;;
                        interval_30s)
                            advice="Run one collector per instance label and leave at least 30 seconds between samples."
                            if (( uncertain )); then
                                advice="An earlier request may already have written these samples. Check Metrics for the original timestamps."
                            fi
                            ;;
                        *) advice="Zondup returned an unknown rejection reason. Check the Metrics page." ;;
                    esac
                    warn "Zondup rejected $count samples ($metrics). $advice"
                done
            } <<< "$report"
            return 0
            ;;
        408|5[0-9][0-9])
            retry_delay=$(retry_after "$hint")
            if [[ $status == 503 ]] && (( retry_delay == 0 )); then retry_delay=30; fi
            retry_message="HTTP $status. Zondup could not confirm the batch."
            send_uncertain=1
            return 1
            ;;
        301|302|303|307|308) warn "HTTP $status. Use the final Zondup URL. The token was not forwarded." ;;
        400) warn "HTTP 400. Zondup rejected the batch. Check the source clock and instance label." ;;
        401|403) warn "HTTP $status. Check that the token is active and belongs to this Zondup address." ;;
        *) warn "HTTP $status. Check the Zondup URL and the /v1/metrics endpoint." ;;
    esac
    return 78
}

stop_collector() {
    if (( tail - head > 0 )); then
        warn "Zondup stopped with $((3 * (tail - head))) unconfirmed samples in memory."
    fi
}

run_collector() {
    local start now next_sample retry_at timestamp last_timestamp=0 attempts=0 dropped
    local flight_end=0 head=0 tail=0 uncertain=0 retry_delay send_uncertain retry_message rejected
    local index payload code delay wake
    local -a batches capture_times values
    local -a backoff=(5 10 20 40 60)
    start=$(mono_seconds)
    next_sample=$((start + 1 - demo))
    retry_at=$start
    trap 'stop_collector; exit 0' TERM INT
    while true; do
        now=$(mono_seconds)
        if (( now >= next_sample )); then
            timestamp=$(($(epoch_seconds) * 1000))
            if (( timestamp < last_timestamp + 30000 )); then
                if (( timestamp < last_timestamp )); then
                    warn "The source clock moved backward. Check its time synchronization."
                fi
                next_sample=$((now + 5))
            elif sample_metrics; then
                printf -v payload 'cpu_usage_percent{instance="%s"} %s %s\nmemory_usage_percent{instance="%s"} %s %s\ndisk_usage_percent{instance="%s"} %s %s\n' \
                    "$instance" "${values[0]}" "$timestamp" "$instance" "${values[1]}" "$timestamp" "$instance" "${values[2]}" "$timestamp"
                batches[tail]=$payload
                capture_times[tail]=$now
                ((tail += 1))
                last_timestamp=$timestamp
                next_sample=$((now + interval))
                if (( once )); then next_sample=$((start + 121)); fi
            else
                if [[ ${os_kind:-linux} == darwin ]]; then
                    warn "Cannot read macOS metrics. Check top, vm_stat, sysctl and df -Pk /."
                else
                    warn "Cannot read Linux metrics. Check /proc/stat, /proc/meminfo and df -Pk /."
                fi
                return 1
            fi
        fi

        dropped=0
        while (( head < tail )); do
            if (( tail - head <= 30 && now - capture_times[head] < 900 )); then break; fi
            unset 'batches[head]' 'capture_times[head]'
            ((head += 1, dropped += 1))
        done
        if (( dropped > 0 )); then
            warn "Zondup discarded $((3 * dropped)) unconfirmed samples after reaching the buffer limit."
        fi
        if (( now >= retry_at && head < tail )); then
            if (( head >= flight_end )); then
                flight_end=$tail
                uncertain=0
            fi
            payload=
            for (( index=head; index<flight_end; index++ )); do
                payload+=${batches[index]}
            done
            send_batch "$payload" "$((3 * (flight_end - head)))" "$demo"
            code=$?
            case "$code" in
                0)
                    while (( head < flight_end )); do
                        unset 'batches[head]' 'capture_times[head]'
                        ((head += 1))
                    done
                    attempts=0
                    if (( once )); then
                        (( rejected == 0 ))
                        return
                    fi
                    ;;
                1)
                    ((uncertain |= send_uncertain))
                    delay=${backoff[attempts]}
                    (( retry_delay <= delay )) || delay=$retry_delay
                    (( attempts >= 4 )) || ((attempts += 1))
                    retry_at=$(($(mono_seconds) + delay))
                    if (( once && (attempts >= 3 || retry_at > start + 110) )); then
                        warn "$retry_message Test batch delivery could not be confirmed."
                        stop_collector
                        return 1
                    fi
                    warn "$retry_message Retrying in ${delay}s. $((tail - head)) batches buffered."
                    ;;
                78) stop_collector; return 78 ;;
            esac
        fi
        wake=$next_sample
        if (( head < tail && retry_at < wake )); then wake=$retry_at; fi
        delay=$((wake - $(mono_seconds)))
        if (( delay > 0 )); then sleep "$delay"; fi
    done
}

main() {
    local url=${API_URL:-} instance=${INSTANCE_NAME:-} interval=${COLLECT_INTERVAL:-30}
    local once=0 demo=0 api_token=${API_TOKEN:-} cpu_total=0 cpu_idle=0 os_kind=linux
    local origin='^https?://([A-Za-z0-9.-]+|\[[0-9A-Fa-f:.]+\])(:[0-9]{1,5})?/?$'
    local curl_version token_format='^[!-~]+$' uname_s
    while (( $# )); do
        case "$1" in
            --url|--instance|--interval)
                if (( $# < 2 )) || [[ $2 == --* ]]; then configuration_error "Missing value for $1."; return; fi
                case "$1" in
                    --url) url=$2 ;;
                    --instance) instance=$2 ;;
                    --interval) interval=$2 ;;
                esac
                shift
                ;;
            --once) once=1 ;;
            --demo) demo=1 ;;
            --help|-h) usage; return ;;
            *) configuration_error "Unknown option $1. Use --help."; return ;;
        esac
        shift
    done
    if [[ ! $url =~ $origin ]]; then
        configuration_error "Set API_URL or --url to the Zondup site address without a token or path."; return
    fi
    url=${url%/}
    if [[ ! $interval =~ ^[0-9]{1,9}$ ]] || (( 10#$interval < 30 )); then
        configuration_error "The interval must be an integer of at least 30 seconds."; return
    fi
    interval=$((10#$interval))
    if (( demo && !once )); then configuration_error "Use --demo with --once."; return; fi
    uname_s=$(uname -s 2>/dev/null || echo unknown)
    if (( !demo )); then
        if [[ -r /proc/stat && -r /proc/meminfo ]]; then
            os_kind=linux
        elif [[ $uname_s == Darwin ]]; then
            os_kind=darwin
        else
            configuration_error "Collection supports Linux and macOS. Use --once --demo only to test the API."; return
        fi
    fi
    if [[ -z $instance ]]; then
        if (( demo )); then instance=demo-web-01; else instance=$(hostname); fi
    fi
    if [[ $instance != *[![:space:]]* || $instance == *[[:cntrl:]]* ]] || (( ${#instance} > 300 )); then
        configuration_error "The instance label must contain 1–300 bytes without control characters."; return
    fi
    instance=${instance//\\/\\\\}
    instance=${instance//\"/\\\"}
    curl_version=$(curl --version 2>/dev/null) || { configuration_error "Install curl 7.55 or newer."; return; }
    if [[ ! $curl_version =~ ^curl[[:space:]]([0-9]+)\.([0-9]+) ]] ||
        (( BASH_REMATCH[1] < 7 || (BASH_REMATCH[1] == 7 && BASH_REMATCH[2] < 55) )); then
        configuration_error "Install curl 7.55 or newer."; return
    fi
    if [[ -n ${TOKEN_FILE:-} ]]; then
        if [[ ! -f $TOKEN_FILE || ! -r $TOKEN_FILE ]]; then
            configuration_error "Point TOKEN_FILE to a readable token file."; return
        fi
        api_token=$(< "$TOKEN_FILE")
    elif [[ -z $api_token && -t 0 ]]; then
        read -rs -p 'Zondup API token: ' api_token
        printf '\n' >&2
    fi
    unset API_TOKEN
    if [[ ! $api_token =~ $token_format ]]; then
        configuration_error "Set TOKEN_FILE or API_TOKEN to one Zondup API token without spaces or line breaks."; return
    fi
    if (( !demo )) && [[ $os_kind == linux ]] && ! read_cpu; then
        configuration_error "Cannot read CPU counters from /proc/stat."; return
    fi
    printf 'Sending %s metrics for %s to %s every %ss.\n' "$os_kind" "$instance" "$url" "$interval"
    run_collector
}

if [[ ${BASH_SOURCE[0]} == "$0" ]]; then
    main "$@"
fi
