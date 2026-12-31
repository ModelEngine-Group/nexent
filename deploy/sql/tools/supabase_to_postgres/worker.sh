#!/usr/bin/env bash
# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
# Run the same psql plan in the Management container and the Kubernetes Job.
set -euo pipefail
set +x
umask 077
export NEXENT_ACCOUNT_TOOLS="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export NEXENT_ACCOUNT_WAIT_SECONDS=300
apply=false deploy=false
while [ "$#" -gt 0 ]; do
  case "$1" in
    --apply) apply=true; shift ;;
    --deploy) deploy=true; shift ;;
    --wait-timeout) NEXENT_ACCOUNT_WAIT_SECONDS="$2"; shift 2 ;;
    *) echo 'Invalid account worker argument.' >&2; exit 2 ;;
  esac
done
if ! [[ "$NEXENT_ACCOUNT_WAIT_SECONDS" =~ ^[1-9][0-9]{0,2}$ ]] || ((NEXENT_ACCOUNT_WAIT_SECONDS > 300)); then
  echo 'Readiness timeout must be between 1 and 300.' >&2
  exit 2
fi
for port in "${POSTGRES_PORT:-5432}" "${SUPABASE_POSTGRES_PORT:-5432}"; do
  if ! [[ "$port" =~ ^[1-9][0-9]{0,4}$ ]] || ((port > 65535)); then
    echo 'Database port must be between 1 and 65535.' >&2
    exit 2
  fi
done
if [ -z "${POSTGRES_HOST:-}" ] || [ -z "${NEXENT_POSTGRES_PASSWORD:-}" ]; then
  echo 'Target database host/password is missing.' >&2
  exit 1
fi
export SUPABASE_POSTGRES_PORT="${SUPABASE_POSTGRES_PORT:-5432}"
export SUPABASE_POSTGRES_USER="${SUPABASE_POSTGRES_USER:-postgres}"
export SUPABASE_POSTGRES_DB="${SUPABASE_POSTGRES_DB:-supabase}"
runner="$NEXENT_ACCOUNT_TOOLS/../../../common/run-sql-migrations.sh"
if [ -f "$runner" ]; then
  # Source checkouts use their adjacent SQL tree; installed images use runner defaults.
  sql_dir="$(cd "$NEXENT_ACCOUNT_TOOLS/../.." && pwd)"
  export NEXENT_SQL_MIGRATION_DIR="${NEXENT_SQL_MIGRATION_DIR:-$sql_dir/migrations}"
  export NEXENT_SQL_INIT_FILE="${NEXENT_SQL_INIT_FILE:-$sql_dir/init.sql}"
else
  runner=/opt/nexent/scripts/run-sql-migrations.sh
fi
mode=--preview-accounts
if [ "$deploy" = true ]; then
  [ "$apply" = true ] || { echo 'Deployment requires apply.' >&2; exit 2; }
  mode=--migrate-with-accounts
elif [ "$apply" = true ]; then
  mode=--apply-accounts
fi

# Driver errors can include COPY data or the failing tuple. Allow only safe
# progress, structured account warnings and the final transaction receipt.
result=$(bash "$runner" "$mode" 2>&1 | awk '
  /^NEXENT_ACCOUNT_RESULT=\{/ { sub(/^NEXENT_ACCOUNT_RESULT=/, ""); result=$0; next }
  /^\[sql-migrations\] (apply |reapply |skip |ERROR:)/ ||
  /^Original Supabase is unavailable\.|^Supabase account snapshot failed\./ ||
  /^psql:.*:[0-9]+: WARNING:  (\[account-migration\]\[warning\]|Conflicting legacy membership email|Conflicting local account emails)/ {
      print > "/dev/stderr"; next
  }
  /^psql:.*:[0-9]+: ERROR:  NEXENT_ACCOUNT_CONFLICT=\[("[a-zA-Z0-9._:@-]+"(, )?)+\]$/ {
      sub(/^.*NEXENT_ACCOUNT_CONFLICT=/, "Account migration conflict IDs: "); print > "/dev/stderr"; next
  }
  /^psql:.*:[0-9]+: ERROR:  (Unsupported Supabase identity|Unsupported Supabase password format|Supabase account metadata exceeds the import limit|Incomplete Supabase account snapshot)$/ {
      print > "/dev/stderr"; next
  }
  /^psql:.*:[0-9]+: (ERROR|FATAL):/ { sub(/: (ERROR|FATAL):.*/, ": database error"); print > "/dev/stderr" }
  END { if (result) print result }
') || { echo 'Account SQL failed. Original source retained.' >&2; exit 1; }
[ -n "$result" ] || { echo 'Account SQL produced no result. Original source retained.' >&2; exit 1; }
printf '%s\n' "$result"
