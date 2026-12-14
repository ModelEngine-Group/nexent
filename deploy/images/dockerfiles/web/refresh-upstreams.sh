#!/bin/sh
# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
# Reload Nginx when an upstream container address changes.
#
# Nginx resolves `upstream ... server <name>:<port>` once at startup and keeps that
# address for the lifetime of the worker. Compose starts Web alongside its
# upstreams, so a recreated Gateway or MinIO leaves Web proxying to an address
# that no longer exists and every API call answers 502 until Nginx is reloaded.
# Comparing the resolved addresses against the ones last seen keeps the reload
# conditional: a steady deployment never reloads.
set -eu

state_dir=${NEXENT_WEB_UPSTREAM_STATE_DIR:-/run/nexent-web}
state="$state_dir/upstream-addresses"
hosts=${NEXENT_WEB_UPSTREAM_HOSTS:-nexent-gateway nexent-minio}

resolved=''
for host in $hosts; do
    # A name that does not resolve yet is skipped: the next run picks it up once
    # the container is attached, and an empty answer never forces a reload.
    addresses=$(getent hosts "$host" 2>/dev/null | awk '{print $1}' | sort | tr '\n' ',' || true)
    resolved="$resolved$host=$addresses
"
done

[ -n "$resolved" ] || exit 0

# Compare against a candidate file: command substitution strips trailing newlines,
# which would make the comparison fail on every run.
candidate="$state.tmp"
printf '%s' "$resolved" > "$candidate"
if cmp -s "$candidate" "$state" 2>/dev/null; then
    rm -f "$candidate"
    exit 0
fi

# Publish the addresses only after a successful reload so a failed attempt retries.
if nginx -t >/dev/null 2>&1 && nginx -s reload >/dev/null 2>&1; then
    mv "$candidate" "$state"
    printf '%s upstream addresses changed, nginx reloaded\n' "$(date '+%Y/%m/%d %H:%M:%S')"
else
    rm -f "$candidate"
fi