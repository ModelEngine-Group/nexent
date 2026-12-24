#!/usr/bin/env bash
# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
# stdout is a COPY stream. Never mix diagnostics or readiness output into it.
set -euo pipefail
set +x
if [ -z "${SUPABASE_POSTGRES_HOST:-}" ] || [ -z "${SUPABASE_POSTGRES_PASSWORD:-}" ]; then
  echo 'Original Supabase is unavailable. Source host/password is missing.' >&2
  exit 1
fi
export PGPASSWORD="$SUPABASE_POSTGRES_PASSWORD" PGCONNECT_TIMEOUT=5
source_psql=(psql -X -w -qAt -v ON_ERROR_STOP=1 -h "$SUPABASE_POSTGRES_HOST"
  -p "$SUPABASE_POSTGRES_PORT" -U "$SUPABASE_POSTGRES_USER" -d "$SUPABASE_POSTGRES_DB")
deadline=$((SECONDS + NEXENT_ACCOUNT_WAIT_SECONDS))
until "${source_psql[@]}" -c 'SELECT 1' >/dev/null 2>&1; do
  if [ "$SECONDS" -ge "$deadline" ]; then
    echo 'Original Supabase is unavailable. Check source readiness and credentials.' >&2
    exit 1
  fi
  sleep 1
done
"${source_psql[@]}" -f "$NEXENT_ACCOUNT_TOOLS/export_accounts.sql" 2>/dev/null || {
  echo 'Supabase account snapshot failed.' >&2
  exit 1
}
# A pipe closed after the last data row must not look like a successful export.
printf '%s\n' '{"complete":true}'
