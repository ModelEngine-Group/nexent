#!/bin/bash
# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
set -eu

fail() {
    printf '%s\n' "$1" >&2
    exit 1
}

trim() {
    local value=$1
    value=${value#"${value%%[![:space:]]*}"}
    printf '%s' "${value%"${value##*[![:space:]]}"}"
}

valid_uint() {
    [[ $1 =~ ^(0|[1-9][0-9]*)$ ]] && [ "$1" -le "$2" ] 2>/dev/null
}

timeout_ms() {
    local value
    value=$(trim "$1")
    [[ $value =~ ^[+]?0*([1-9][0-9]*)$ ]] || fail 'Proxy timeout must be a positive integer'
    value=${BASH_REMATCH[1]}
    [ "$value" -le 9007199254740991 ] 2>/dev/null || fail 'Proxy timeout must be a positive integer'
    printf '%sms' "$value"
}

render_logrotate() {
    local runtime=$1 log_dir=/mnt/nexent-data/logs/web suffix rotation_end
    local interval=${LOG_ROTATION_INTERVAL:-1} size=${LOG_MAX_BYTES:-52428800} keep=${LOG_BACKUP_COUNT:-30}
    valid_uint "$interval" 9007199254740991 && [[ $interval != 0 ]] ||
        fail 'LOG_ROTATION_INTERVAL must be a positive integer'
    valid_uint "$size" 9007199254740991 && valid_uint "$keep" 2147483647 ||
        fail 'Invalid LOG_MAX_BYTES or LOG_BACKUP_COUNT'

    # Use the largest logrotate threshold when only calendar rotation is enabled.
    [[ $size != 0 ]] || size=9223372036854775807
    [[ $keep != 0 ]] || keep=-1
    mkdir -p "$runtime/cron"
    : > "$runtime/cron/root"
    for suffix in '' _error _crond; do
        if [[ $suffix == _crond ]]; then
            rotation_end='    create'
        else
            rotation_end='    nocreate
    postrotate
        kill -USR1 "$(cat /run/nginx.pid)"
    endscript'
        fi
        cat > "$runtime/logrotate$suffix.conf" <<EOF
"$log_dir/nexent_web$suffix.log" {
    size $size
    rotate $keep
    missingok
    notifempty
    su root root
$rotation_end
}
EOF
        # Nginx must be running before rotation can signal it to reopen its logs.
        printf '* * * * * { [ "$(cat /proc/1/comm)" = nginx ] && nexent-web-logrotate %s %s%s; } >>%s/nexent_web_crond.log 2>&1\n' \
            "$interval" "$log_dir" "${suffix:+ $suffix}" "$log_dir" >> "$runtime/cron/root"
    done
}

render_config() {
    local config=$1 runtime=$2 site=$3
    local prefix listen_ssl='' tls_config='' proxy_timeout northbound_timeout northbound_url
    prefix=$(trim "${NEXT_PUBLIC_BASE_PATH:-}")
    [[ $prefix != / ]] || prefix=''
    [[ -z $prefix || $prefix =~ ^(/[a-zA-Z0-9_~-]+)+$ ]] || fail 'Invalid NEXT_PUBLIC_BASE_PATH'
    grep -Fq '<base data-nexent-base href="./"' "$site/index.html" ||
        fail 'The Web entry page is missing its relative base tag'

    case "${NEXENT_HTTPS_MODE:-disabled}" in
        disabled) ;;
        self-signed|custom)
            listen_ssl=' ssl'
            tls_config='ssl_certificate /etc/nginx/ssl/server.pem;
    ssl_certificate_key /etc/nginx/ssl/server.key;
    ssl_protocols TLSv1.2 TLSv1.3;'
            ;;
        *) fail 'Invalid NEXENT_HTTPS_MODE' ;;
    esac
    proxy_timeout=$(timeout_ms "${PROXY_TIMEOUT_MS:-600000}")
    northbound_timeout=$(timeout_ms "${SSE_PROXY_TIMEOUT_MS:-${proxy_timeout%ms}}")
    render_logrotate "$runtime"

    WEB_PREFIX=$prefix WEB_LISTEN_SSL=$listen_ssl WEB_TLS_CONFIG=$tls_config \
        WEB_PROXY_TIMEOUT=$proxy_timeout WEB_NORTHBOUND_TIMEOUT=$northbound_timeout \
        envsubst '${WEB_PREFIX} ${WEB_LISTEN_SSL} ${WEB_TLS_CONFIG} ${WEB_PROXY_TIMEOUT} ${WEB_NORTHBOUND_TIMEOUT}' \
        < "$config/site.conf.template" > "$runtime/site.conf"
    sed "s|<base data-nexent-base href=\"\./\"|<base data-nexent-base href=\"$prefix/\"|" \
        "$site/index.html" > "$runtime/index.html"

    northbound_url=$(trim "${NORTHBOUND_EXTERNAL_URL:-}")
    while [[ $northbound_url == */ ]]; do northbound_url=${northbound_url%/}; done
    jq -n --arg share_url "${SHARE_BASE_URL:-${NEXT_PUBLIC_SHARE_BASE_URL:-}}" --arg northbound_url "$northbound_url" \
        '{shareBaseUrl: $share_url} + (if $northbound_url == "" then {} else {northboundBaseUrl: $northbound_url} end)' \
        > "$runtime/frontend-config.tmp"
    mv "$runtime/frontend-config.tmp" "$runtime/frontend-config.json"
}

main() {
    local log_dir=/mnt/nexent-data/logs/web
    render_config /etc/nexent-web /run/nexent-web /opt/web
    if [[ ${NEXENT_HTTPS_MODE:-disabled} != disabled ]]; then
        openssl x509 -in /etc/nginx/ssl/server.pem -noout -checkend 0
    fi
    mkdir -p "$log_dir"
    : >> "$log_dir/nexent_web_crond.log"
    crond -f -c /run/nexent-web/cron -L "$log_dir/nexent_web_crond.log" &
}

if [[ ${BASH_SOURCE[0]} == "$0" ]]; then
    main
fi
