#!/usr/bin/env bash
# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
# Exercise an already-built release image using loopback only, with no host ports.
set -euo pipefail
image=${1:?Usage: test_static_web.sh <local-web-image> [base-path]}
prefix=${2:-/}
docker image inspect "$image" >/dev/null
workspace="$(mktemp -d)"
container_id=""
cleanup() {
  if [[ -n "$container_id" ]]; then docker rm -f "$container_id" >/dev/null 2>&1 || true; fi
  rm -rf "$workspace"
}
trap cleanup EXIT
openssl req -x509 -newkey rsa:2048 -nodes -subj /CN=localhost -days 1 \
  -keyout "$workspace/server.key" -out "$workspace/server.pem" >/dev/null 2>&1
cat > "$workspace/upstream.conf" <<'NGINX'
worker_processes 1;
pid /tmp/test-upstream.pid;
events { worker_connections 64; }
http {
    access_log off;
    server {
        listen 127.0.0.1:5013;
        listen 127.0.0.1:9000;
        add_header X-Probe-Web-Base $http_x_nexent_web_base;
        return 200 "$request_uri|$http_host|$http_cookie|$http_authorization|$server_port|$http_upgrade|$http_connection";
    }
}
NGINX
share_url=$'public-"value\n\\path/测试'
for mode in disabled custom; do
  max_bytes=128
  if [[ "$mode" == custom ]]; then max_bytes=0; fi
  container_id=$(docker run --rm --network none -d \
    --add-host nexent-gateway:127.0.0.1 --add-host nexent-minio:127.0.0.1 \
    -v "$workspace:/etc/nginx/ssl:ro" \
    -v /mnt/nexent-data/logs/web \
    -e "NEXENT_HTTPS_MODE=$mode" -e "SHARE_BASE_URL=$share_url" \
    -e "NEXT_PUBLIC_BASE_PATH=$prefix" -e LOG_ROTATION_INTERVAL=3 \
    -e "LOG_MAX_BYTES=$max_bytes" -e LOG_BACKUP_COUNT=2 \
    "$image")
  for ((i=0; i<20; i++)); do
    if docker exec "$container_id" test -s /run/nginx.pid; then break; fi
    sleep .25
  done
  docker exec "$container_id" sh -ec '
    test "$(cat /proc/1/comm)" = nginx
    if command -v python3 || command -v python || command -v node; then
      echo "The Web runtime contains an unexpected interpreter" >&2
      exit 1
    fi
  '
  docker exec -d "$container_id" nginx -c /etc/nginx/ssl/upstream.conf -g 'daemon off;'
  docker exec -i "$container_id" sh -es <<'SH'
prefix=${NEXT_PUBLIC_BASE_PATH%/}
scheme=http
wrong=https
if [ "$NEXENT_HTTPS_MODE" != disabled ]; then scheme=https; wrong=http; fi
base="$scheme://127.0.0.1:3000"
log_dir=/mnt/nexent-data/logs/web
log="$log_dir/nexent_web.log"
initial_inode=$(stat -c %i "$log")
expect_status() {
    actual=$(curl -ksS -o /dev/null -w '%{http_code}' "$base$2")
    if [ "$actual" != "$1" ]; then
        echo "Unexpected status $actual for $2, expected $1" >&2; exit 1
    fi
}
expect_status 200 /healthz
expect_status 200 "$prefix/en/agents"
expect_status 200 "$prefix/index.html"
curl -kfSs "$base$prefix/en/agents" | grep -Fq "<base data-nexent-base href=\"$prefix/\""
asset_file=$(find /opt/web/assets -maxdepth 1 -type f -name '*.js' | head -n1)
test -n "$asset_file"
expect_status 200 "$prefix/assets/${asset_file##*/}"
expect_status 404 "$prefix/assets/unavailable.js"
expect_status 404 "$prefix/missing/no-route"
if [ -n "$prefix" ]; then
    for outside in /en/agents /index.html /api/frontend-config /api/voice/stt/ws /api/nb/v1/agents /nexent/attachments/file; do
        # The same path is inside the site when its first segments match the configured prefix.
        case "$outside" in "$prefix"/*) continue ;; esac
        expect_status 404 "$outside"
    done
    expect_status 404 "$prefix-unrelated/api/frontend-config"
    expect_status 404 "$prefix/healthz"
    if [ "$prefix" != /healthz ]; then
        site_redirect=$(curl -ksS -o /dev/null -w '%{http_code} %header{location}' -H 'Cookie: NEXT_LOCALE=en' "$base$prefix?hello=1")
        test "$site_redirect" = "307 $prefix/en/?hello=1"
    fi
fi
for path in /api /api/web_branding/assets /nexent/attachments; do
    slash_redirect=$(curl -ksS -o /dev/null -w '%{http_code} %header{location}' "$base$prefix$path?hello=a%2Fb")
    test "$slash_redirect" = "301 $prefix$path/?hello=a%2Fb"
done
redirect=$(curl -ksS -o /dev/null -w '%{http_code} %header{location}' -H 'Cookie: NEXT_LOCALE=en' "$base$prefix/agents?hello=1")
test "$redirect" = "307 $prefix/en/agents?hello=1"
test "$(curl -ksS -o /dev/null -w '%header{cache-control}' "$base$prefix/api/frontend-config")" = no-store
curl -kfSs "$base$prefix/api/frontend-config" > /tmp/test-public-config.json
jq -e --arg share "$SHARE_BASE_URL" '. == {shareBaseUrl: $share}' /tmp/test-public-config.json >/dev/null
curl -fsS --retry 5 --retry-connrefused http://127.0.0.1:5013/ >/dev/null
check_forward() {
    test "$(curl -kfSs -H 'Host: web.example:3000' "$base$prefix$1")" = "$2|web.example:3000|||$3||"
}
check_forward '/api/user/signin?q=a%2Fb' '/_web/api/user/signin?q=a%2Fb' 5013
check_forward /api/file/download/attachments/file.bin /_web/api/file/download/attachments/file.bin 5013
check_forward /api/agent/run /_web/api/agent/run 5013
check_forward /api/agent/nl2agent/run /_web/api/agent/nl2agent/run 5013
check_forward /api/skills/nl2skill/run /_web/api/skills/nl2skill/run 5013
check_forward /nb/v1/agents /nb/v1/agents 5013
check_forward /api/nb/v1/agents /nb/v1/agents 5013
for route in /nb /api/nb; do
    check_forward "$route/v1/monitoring/agents/summary?start_date=2026-12-23&end_date=2026-12-23" \
        '/nb/v1/monitoring/agents/summary?start_date=2026-12-23&end_date=2026-12-23' 5013
    check_forward "$route/v1/file/download/a%2Fb%20c?signature=A%2BB&key=x&key=y" \
        '/nb/v1/file/download/a%2Fb%20c?signature=A%2BB&key=x&key=y' 5013
    card="$route/a2a/example/.well-known/agent-card.json?key=a%2Fb"
    upstream_card='/nb/a2a/example/.well-known/agent-card.json?key=a%2Fb'
    for method in GET POST; do
        result=$(curl -kfSs -X "$method" -w '|%header{x-probe-web-base}' \
            -H 'Host: web.example:30000' -H 'X-Nexent-Web-Base: https://ignored.invalid' "$base$prefix$card")
        if [ "$method" = GET ]; then
            test "$result" = "/_web$upstream_card|web.example:30000|||5013|||$scheme://web.example:30000$prefix"
        else
            test "$result" = "$upstream_card|web.example:30000|||5013|||"
        fi
    done
    check_forward "$route/a2a/example/.well-known/agent-card.json/" /nb/a2a/example/.well-known/agent-card.json/ 5013
    check_forward "$route/a2a/example/message:send" /nb/a2a/example/message:send 5013
done
check_forward '/api/web_branding/assets/locales/en/custom.json?version=123' '/api/web_branding/assets/locales/en/custom.json?version=123' 5013
check_forward '/locales/en/custom.json?version=123' '/api/web_branding/assets/locales/en/custom.json?version=123' 5013
for resource in /api/web_branding/assets/modelengine-logo.png /modelengine-logo.png; do
    test "$(curl -ksS -X POST -o /dev/null -w '%{http_code}' "$base$prefix$resource")" = 405
done
check_upgrade() {
    test "$(curl -kfSs -H 'Host: web.example:3000' -H 'Connection: Upgrade' -H 'Upgrade: websocket' "$base$prefix$1")" \
        = "/_web$1|web.example:3000|||5013|$2"
}
check_upgrade /api/voice/stt/ws 'websocket|upgrade'
check_upgrade /api/user/info '|'
asset='/nexent/attachments/a%2Fb%20c?signature=A%2BB'
test "$(curl -kfSs -H 'Cookie: private=1' -H 'Authorization: Bearer test' "$base$prefix$asset")" = "$asset|nexent-minio:9000|||9000||"
if curl -kfsS --max-time 3 "$wrong://127.0.0.1:3000$prefix/en/agents" >/dev/null 2>&1; then
    echo "The wrong protocol served a page" >&2; exit 1
fi
grep -q 'GET 200 ' "$log"*
if grep -Eq 'signature=A|private=1|Bearer test' "$log"*; then
    echo "A request credential appeared in the access log" >&2
    exit 1
fi

state="$log_dir/.logrotate.status"
rotate() {
    /usr/local/bin/nexent-web-logrotate "$LOG_ROTATION_INTERVAL" "$log_dir"
}
set_rotation_age() {
    # A late previous rotation must still count the intervening local midnights.
    day=$(date -d "@$(($(date +%s) - $1 * 86400))" '+%Y-%m-%d-23:59:59')
    (umask 077; printf 'logrotate state -- version 2\n"%s" %s\n' "$log" "$day" > "$state")
}
if [ "$scheme" = http ]; then
    # Let the real scheduler rotate on size, before the three-day interval expires.
    for i in $(seq 1 75); do
        if [ -s "$log.1" ] && [ -f "$log" ] && [ -s "$state" ]; then break; fi
        sleep 1
    done
else
    # The HTTP check covers cron. Isolate simulated dates from its minute ticks here.
    kill "$(pidof crond)"
    set_rotation_age 1
    rotate
    test "$(stat -c %i "$log")" = "$initial_inode"
    test ! -e "$log.1"
    set_rotation_age 3
    rotate
fi

wait_for_new_log() {
    for i in $(seq 1 20); do
        if [ -f "$log" ] && [ "$(stat -c %i "$log")" != "$1" ]; then return 0; fi
        sleep .1
    done
    echo "Nginx did not reopen its access log" >&2
    return 1
}
wait_for_new_log "$initial_inode"
test "$(stat -c %i "$log.1")" = "$initial_inode"
grep -Fq "$log" "$state"
for rotation in 1 2; do
    inode=$(stat -c %i "$log")
    archived_inode=$(stat -c %i "$log.1")
    for i in $(seq 1 20); do
        curl -kfsS "$base/healthz" >/dev/null
        [ "$(wc -c < "$log")" -gt "$LOG_MAX_BYTES" ] && break
        sleep .1
    done
    test "$(wc -c < "$log")" -gt "$LOG_MAX_BYTES"
    if [ "$LOG_MAX_BYTES" = 0 ]; then set_rotation_age 3; fi
    rotate
    wait_for_new_log "$inode"
    test "$(stat -c %i "$log.1")" = "$inode"
    test "$(stat -c %i "$log.2")" = "$archived_inode"
    test ! -e "$log.3"
done
for i in $(seq 1 20); do
    curl -kfsS "$base/healthz" >/dev/null
    [ -s "$log" ] && break
    sleep .1
done
grep -q 'GET 200 ' "$log"
echo "Container logrotate passed with interval=3, max_bytes=$LOG_MAX_BYTES and two retained archives."
SH
  docker stop --time 3 "$container_id" >/dev/null
  container_id=""
done
container_id=$(docker run --network none -d \
    --add-host nexent-gateway:127.0.0.1 --add-host nexent-minio:127.0.0.1 \
    -e NEXENT_HTTPS_MODE=custom "$image")
for ((i=0; i<20; i++)); do
  if [[ "$(docker inspect --format '{{.State.Running}}' "$container_id")" == false ]]; then break; fi
  sleep .25
done
if [[ "$(docker inspect --format '{{.State.Status}}' "$container_id")" != exited ]] ||
   [[ "$(docker inspect --format '{{.State.ExitCode}}' "$container_id")" == 0 ]]; then
  echo "HTTPS without a certificate did not exit with an error" >&2
  exit 1
fi
echo 'Static Web image contract passed (HTTP, HTTPS, routes, origin, redaction, logs).'
