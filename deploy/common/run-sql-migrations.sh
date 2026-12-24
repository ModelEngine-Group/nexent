#!/usr/bin/env bash
# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

set -euo pipefail

MIGRATION_DIR="${NEXENT_SQL_MIGRATION_DIR:-/opt/nexent/sql/migrations}"
INIT_SQL_FILE="${NEXENT_SQL_INIT_FILE:-/opt/nexent/sql/init.sql}"
MIGRATION_TABLE="${NEXENT_SQL_MIGRATION_TABLE:-nexent.schema_migrations}"
LOCK_KEY="${NEXENT_SQL_MIGRATION_LOCK_KEY:-nexent_sql_migrations}"
MANIFEST_SEPARATOR=$'\037'

POSTGRES_HOST="${POSTGRES_HOST:-nexent-postgresql}"
POSTGRES_PORT="${POSTGRES_PORT:-5432}"
POSTGRES_USER="${POSTGRES_USER:-root}"
POSTGRES_DB="${POSTGRES_DB:-nexent}"
POSTGRES_PASSWORD="${NEXENT_POSTGRES_PASSWORD:-${POSTGRES_PASSWORD:-}}"

MODE="${NEXENT_SQL_STARTUP_MODE:-migrate}"
case "${1:-}" in
  --migrate)
    MODE="migrate"
    shift
    ;;
  --wait)
    MODE="wait"
    shift
    ;;
  --off)
    MODE="off"
    shift
    ;;
esac

log() {
  printf '[sql-migrations] %s\n' "$*"
}

sha256_file() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" | awk '{print $1}'
  elif command -v shasum >/dev/null 2>&1; then
    shasum -a 256 "$1" | awk '{print $1}'
  else
    log "ERROR: sha256sum or shasum is required"
    exit 1
  fi
}

psql_base() {
  PGPASSWORD="$POSTGRES_PASSWORD" psql \
    -h "$POSTGRES_HOST" \
    -p "$POSTGRES_PORT" \
    -U "$POSTGRES_USER" \
    -d "$POSTGRES_DB" \
    -v ON_ERROR_STOP=1 \
    "$@"
}

escape_sql_literal() {
  printf "%s" "$1" | sed "s/'/''/g"
}

split_migration_table() {
  MIGRATION_SCHEMA="${MIGRATION_TABLE%.*}"
  MIGRATION_TABLE_NAME="${MIGRATION_TABLE##*.}"
  if [ "$MIGRATION_SCHEMA" = "$MIGRATION_TABLE_NAME" ]; then
    MIGRATION_SCHEMA="public"
  fi
  SQL_SEARCH_PATH="\"$MIGRATION_SCHEMA\", public"
  if [ "$MIGRATION_SCHEMA" != "nexent" ]; then
    SQL_SEARCH_PATH="\"nexent\", $SQL_SEARCH_PATH"
  fi
}

detect_app_version() {
  if [ -n "${NEXENT_APP_VERSION:-}" ]; then
    printf "%s" "$NEXENT_APP_VERSION"
  elif [ -n "${APP_VERSION:-}" ]; then
    printf "%s" "$APP_VERSION"
  elif [ -f /opt/nexent/VERSION ]; then
    sed -n '1p' /opt/nexent/VERSION
  else
    printf ""
  fi
}

wait_for_postgres() {
  local timeout="${NEXENT_SQL_WAIT_TIMEOUT_SECONDS:-120}"
  local start
  start="$(date +%s)"
  until psql_base -Atqc "SELECT 1" >/dev/null 2>&1; do
    if [ $(( $(date +%s) - start )) -ge "$timeout" ]; then
      log "ERROR: PostgreSQL did not become ready within ${timeout}s"
      return 1
    fi
    sleep 2
  done
}

append_manifest_entry() {
  local migration_id="$1"
  local checksum="$2"
  local source_file="$3"
  printf '%s%s%s%s%s\n' "$migration_id" "$MANIFEST_SEPARATOR" "$checksum" "$MANIFEST_SEPARATOR" "$source_file" >> "$MIGRATION_MANIFEST_FILE"
}

collect_one_migration() {
  local file="$1"
  local migration_id checksum
  migration_id="$(basename "$file")"
  checksum="$(sha256_file "$file")"
  append_manifest_entry "$migration_id" "$checksum" "$file"
}

collect_manifest() {
  MIGRATION_MANIFEST_FILE="$(mktemp /tmp/nexent-sql-migration-manifest.XXXXXX)"
  : > "$MIGRATION_MANIFEST_FILE"

  if [ -d "$MIGRATION_DIR" ]; then
    local file
    while IFS= read -r file; do
      [ -n "$file" ] || continue
      collect_one_migration "$file"
    done < <(find -H "$MIGRATION_DIR" -maxdepth 1 -type f -name '*.sql' -print | sort -V)
  else
    log "migration directory not found: $MIGRATION_DIR"
  fi
}

append_migration_table_sql() {
  cat >> "$MIGRATION_PLAN_FILE" <<SQL
CREATE SCHEMA IF NOT EXISTS "$MIGRATION_SCHEMA";
CREATE TABLE IF NOT EXISTS "$MIGRATION_SCHEMA"."$MIGRATION_TABLE_NAME" (
  migration_id text PRIMARY KEY,
  checksum text NOT NULL,
  status text NOT NULL DEFAULT 'applied',
  executed_at timestamptz NOT NULL DEFAULT now(),
  app_version text,
  source_file text
);
ALTER TABLE "$MIGRATION_SCHEMA"."$MIGRATION_TABLE_NAME" ADD COLUMN IF NOT EXISTS status text;
ALTER TABLE "$MIGRATION_SCHEMA"."$MIGRATION_TABLE_NAME" ADD COLUMN IF NOT EXISTS executed_at timestamptz;
ALTER TABLE "$MIGRATION_SCHEMA"."$MIGRATION_TABLE_NAME" ADD COLUMN IF NOT EXISTS app_version text;
ALTER TABLE "$MIGRATION_SCHEMA"."$MIGRATION_TABLE_NAME" ADD COLUMN IF NOT EXISTS source_file text;
UPDATE "$MIGRATION_SCHEMA"."$MIGRATION_TABLE_NAME"
SET status = 'applied'
WHERE status IS NULL;
UPDATE "$MIGRATION_SCHEMA"."$MIGRATION_TABLE_NAME"
SET executed_at = now()
WHERE executed_at IS NULL;
ALTER TABLE "$MIGRATION_SCHEMA"."$MIGRATION_TABLE_NAME" ALTER COLUMN status SET DEFAULT 'applied';
ALTER TABLE "$MIGRATION_SCHEMA"."$MIGRATION_TABLE_NAME" ALTER COLUMN status SET NOT NULL;
ALTER TABLE "$MIGRATION_SCHEMA"."$MIGRATION_TABLE_NAME" ALTER COLUMN executed_at SET DEFAULT now();
ALTER TABLE "$MIGRATION_SCHEMA"."$MIGRATION_TABLE_NAME" ALTER COLUMN executed_at SET NOT NULL;
DO \$\$
BEGIN
  IF NOT EXISTS (
    SELECT 1
    FROM pg_constraint
    WHERE conname = '${MIGRATION_TABLE_NAME}_status_check'
      AND conrelid = '"$MIGRATION_SCHEMA"."$MIGRATION_TABLE_NAME"'::regclass
  ) THEN
    ALTER TABLE "$MIGRATION_SCHEMA"."$MIGRATION_TABLE_NAME"
      ADD CONSTRAINT "${MIGRATION_TABLE_NAME}_status_check"
      CHECK (status IN ('applied', 'baselined'));
  END IF;
END
\$\$;
SQL
}

append_init_sql() {
  local init_checksum init_file_escaped app_version_escaped
  if [ ! -f "$INIT_SQL_FILE" ]; then
    cat >> "$MIGRATION_PLAN_FILE" <<SQL
DO \$\$
BEGIN
  RAISE EXCEPTION 'init SQL file was not found: %', '$(escape_sql_literal "$INIT_SQL_FILE")';
END
\$\$;
SQL
    return 0
  fi

  init_checksum="$(sha256_file "$INIT_SQL_FILE")"
  init_file_escaped="$(escape_sql_literal "$INIT_SQL_FILE")"
  app_version_escaped="$(escape_sql_literal "$APP_VERSION_VALUE")"

  cat >> "$MIGRATION_PLAN_FILE" <<SQL
\echo [sql-migrations] apply __init.sql
\i '$init_file_escaped'
INSERT INTO "$MIGRATION_SCHEMA"."$MIGRATION_TABLE_NAME" (migration_id, checksum, status, app_version, source_file)
VALUES ('__init.sql', '$(escape_sql_literal "$init_checksum")', 'applied', '$app_version_escaped', '$init_file_escaped')
ON CONFLICT (migration_id) DO UPDATE SET
  checksum = EXCLUDED.checksum,
  status = EXCLUDED.status,
  executed_at = now(),
  app_version = EXCLUDED.app_version,
  source_file = EXCLUDED.source_file;
SQL
}

prepare_account_migration_bundle() {
  local source_file="$1"
  local legacy_email_sql="${source_file%/*}/../tools/supabase_to_postgres/preserve_legacy_emails.sql"
  local before_account after_account
  if [ ! -f "$legacy_email_sql" ]; then
    legacy_email_sql='/opt/deploy/sql/tools/supabase_to_postgres/preserve_legacy_emails.sql'
  fi
  before_account="$(cat <<SQL
BEGIN;
SET LOCAL nexent.account_import='on';
\i '$(escape_sql_literal "$legacy_email_sql")'
SELECT pg_temp.prepare_legacy_account_emails();
SQL
)"
  after_account="$(cat <<'SQL'
SELECT pg_temp.restore_legacy_account_emails();
DO $account_email_warnings$
DECLARE account record;
BEGIN
  FOR account IN
    SELECT user_id,user_email FROM nexent.user_account_t
    WHERE delete_flag='N' AND lower(trim(user_email)) IN (
      SELECT lower(trim(user_email)) FROM nexent.user_account_t
      WHERE delete_flag='N' AND user_email IS NOT NULL
      GROUP BY lower(trim(user_email)) HAVING count(*)>1
    ) ORDER BY user_id
  LOOP
    RAISE WARNING 'Duplicate active account email %', row_to_json(account);
  END LOOP;
END
$account_email_warnings$;
COMMIT;
SQL
)"
  # Wrap only the account section. Keep the role grants in normal startup mode
  # and use the immutable bundle's path and checksum for the migration ledger.
  MIGRATION_ACCOUNT_BUNDLE="$(mktemp /tmp/nexent-account-bundle.XXXXXX.sql)"
  NEXENT_BEFORE_ACCOUNT="$before_account" NEXENT_AFTER_ACCOUNT="$after_account" awk '
    /^-- Source migration: / && in_account {
      print ENVIRON["NEXENT_AFTER_ACCOUNT"]
      in_account = 0
    }
    $0 == "-- Source migration: v2.9.0_001_local_user_accounts.sql" {
      print ENVIRON["NEXENT_BEFORE_ACCOUNT"]
      in_account = 1
      found = 1
    }
    # A cascading replay reaches this legacy CHECK before the network migration.
    # Keep existing policy objects valid without editing the immutable SQL file.
    /^ALTER TABLE nexent.sys_configuration_t ADD CONSTRAINT ck_sys_configuration_value_type CHECK \($/ {
      print
      print "    (configuration_key = \047SANDBOX_NETWORK_ALLOWLIST\047 AND jsonb_typeof(configuration_value) = \047object\047) OR"
      next
    }
    { print }
    END {
      if (in_account) print ENVIRON["NEXENT_AFTER_ACCOUNT"]
      if (!found) exit 1
    }
  ' "$source_file" > "$MIGRATION_ACCOUNT_BUNDLE"
}

LEGACY_MCP_DEFAULT="FROM normalized WHERE resource_type = 'mcp' AND groups = ''"

render_permission_migration() {
  # The old INSERT loses the distinction between NULL and empty MCP groups.
  # Only seed models on a fresh installation. A cascade on develop can
  # replay the recorded permission migration before the new marker exists.
  local guard="WHERE p.resource_type = 'model'
      AND NOT EXISTS (
          SELECT 1 FROM \"$MIGRATION_SCHEMA\".\"$MIGRATION_TABLE_NAME\"
          WHERE migration_id = '__once_tenant_resource_grants_v1'
             OR migration_id = 'v2.9.1_023_permission_evolution.sql'
      )
      AND NOT EXISTS ("
  awk -v predicate="$LEGACY_MCP_DEFAULT" -v guard="$guard" '
    index($0, predicate) { legacy = 1 }
    legacy && /^FROM proposed AS p$/ { proposed = 1 }
    proposed && /^WHERE NOT EXISTS [(]$/ { print guard; matches++; legacy = proposed = 0; next }
    { print }
    END {
      if (matches != 1) {
        print "Expected one legacy MCP default in permission migration" > "/dev/stderr"
        exit 1
      }
    }
  ' "$1"
}

append_one_migration_sql() {
  local migration_id="$1"
  local checksum="$2"
  local source_file="$3"
  local migration_id_escaped checksum_escaped source_file_escaped app_version_escaped execution_sql

  migration_id_escaped="$(escape_sql_literal "$migration_id")"
  checksum_escaped="$(escape_sql_literal "$checksum")"
  source_file_escaped="$(escape_sql_literal "$source_file")"
  app_version_escaped="$(escape_sql_literal "$APP_VERSION_VALUE")"
  local execution_file="$source_file"
  if [ "$migration_id" = 'v2.9.0_merged_migrations.sql' ]; then
    prepare_account_migration_bundle "$source_file"
    execution_file="$MIGRATION_ACCOUNT_BUNDLE"
  fi
  # The legacy INSERT may be part of a release bundle under a different name.
  if grep -Fq "$LEGACY_MCP_DEFAULT" "$execution_file"; then
    execution_sql="$(render_permission_migration "$execution_file")"
  else
    execution_sql="\i '$(escape_sql_literal "$execution_file")'"
  fi

  if [ "${NEXENT_SQL_MIGRATION_TIMING:-false}" = "true" ]; then
    cat >> "$MIGRATION_PLAN_FILE" <<SQL
SELECT clock_timestamp() AS migration_file_started \gset
SQL
  fi

  cat >> "$MIGRATION_PLAN_FILE" <<SQL
\echo [sql-migrations] check $migration_id
-- Refresh cascade flag from the prior file's stored value, then decide whether
-- this file is still a no-op. A file is skipped only when:
--   1. its checksum still matches the recorded value, AND
--   2. no earlier file in this session was re-applied.
-- Either condition failing means we must execute it again so the schema state
-- stays consistent with the cumulative history of applied migrations.
SELECT :'migration_force_rerun' AS migration_force_rerun_prev \gset
SELECT CASE
  WHEN :'migration_force_rerun_prev' = 'true' THEN 'false'
  WHEN EXISTS (
    SELECT 1 FROM "$MIGRATION_SCHEMA"."$MIGRATION_TABLE_NAME"
    WHERE migration_id = '$migration_id_escaped' AND checksum = '$checksum_escaped'
  ) THEN 'true'
  ELSE 'false'
END AS migration_skip_eligible \gset

\if :migration_skip_eligible
  \echo [sql-migrations] skip $migration_id
\else
  SELECT CASE WHEN EXISTS (
    SELECT 1 FROM "$MIGRATION_SCHEMA"."$MIGRATION_TABLE_NAME"
    WHERE migration_id = '$migration_id_escaped'
  ) THEN 'true' ELSE 'false' END AS migration_recorded \gset
  \if :migration_recorded
    \echo [sql-migrations] reapply $migration_id
  \else
    \echo [sql-migrations] apply $migration_id
  \endif
  $execution_sql
  INSERT INTO "$MIGRATION_SCHEMA"."$MIGRATION_TABLE_NAME" (migration_id, checksum, status, app_version, source_file)
  VALUES ('$migration_id_escaped', '$checksum_escaped', 'applied', '$app_version_escaped', '$source_file_escaped')
  ON CONFLICT (migration_id) DO UPDATE SET
    checksum = EXCLUDED.checksum,
    status = EXCLUDED.status,
    executed_at = now(),
    app_version = EXCLUDED.app_version,
    source_file = EXCLUDED.source_file;
  -- Flip the cascade flag so every subsequent file force-runs regardless of
  -- its own checksum. Once tripped, it stays tripped for the rest of this
  -- session; only a fresh deployment with no diffs clears it.
  SELECT 'true' AS migration_force_rerun \gset
\endif
SQL
  if [ "${NEXENT_SQL_MIGRATION_TIMING:-false}" = "true" ]; then
    cat >> "$MIGRATION_PLAN_FILE" <<SQL
SELECT round(1000 * extract(epoch FROM clock_timestamp() - :'migration_file_started'::timestamptz)) AS migration_elapsed_ms \gset
\echo [sql-migrations] timing $migration_id :migration_elapsed_ms
SQL
  fi
}

append_all_migrations_sql() {
  local migration_id checksum source_file
  while IFS="$MANIFEST_SEPARATOR" read -r migration_id checksum source_file; do
    [ -n "${migration_id:-}" ] || continue
    append_one_migration_sql "$migration_id" "$checksum" "$source_file"
  done < "$MIGRATION_MANIFEST_FILE"
}

manifest_count() {
  local count
  count="$(wc -l < "$MIGRATION_MANIFEST_FILE" | tr -d '[:space:]')"
  printf "%s" "$count"
}

expected_values_sql() {
  local init_checksum migration_id checksum source_file first=true
  init_checksum="$(sha256_file "$INIT_SQL_FILE")"
  printf "('__init.sql', '%s')" "$(escape_sql_literal "$init_checksum")"
  while IFS="$MANIFEST_SEPARATOR" read -r migration_id checksum source_file; do
    [ -n "${migration_id:-}" ] || continue
    if [ "$first" = true ]; then
      first=false
    fi
    printf ", ('%s', '%s')" "$(escape_sql_literal "$migration_id")" "$(escape_sql_literal "$checksum")"
  done < "$MIGRATION_MANIFEST_FILE"
}

append_current_migrations_check() {
  local table_name values
  table_name="$(escape_sql_literal "\"$MIGRATION_SCHEMA\".\"$MIGRATION_TABLE_NAME\"")"
  values="$(expected_values_sql)"
  cat >> "$MIGRATION_PLAN_FILE" <<SQL
-- Older databases can have a migration table without a status column.
SELECT EXISTS (
  SELECT 1 FROM pg_attribute
  WHERE attrelid = to_regclass('$table_name') AND attname = 'status' AND NOT attisdropped
) AS migration_table_has_status \gset
\if :migration_table_has_status
  WITH expected(migration_id, checksum) AS (VALUES $values)
  SELECT NOT EXISTS (
    SELECT 1 FROM expected
    WHERE NOT EXISTS (
      SELECT 1 FROM "$MIGRATION_SCHEMA"."$MIGRATION_TABLE_NAME" AS recorded
      WHERE recorded.migration_id = expected.migration_id
        AND recorded.checksum = expected.checksum
        AND recorded.status IN ('applied', 'baselined')
    )
  ) AS migrations_current \gset
\else
  \set migrations_current false
\endif
\if :migrations_current
  \echo [sql-migrations] migration target is current. Skipping application SQL.
\else
SQL
}

read_migration_status() {
  local table_name="$1" values="$2"
  psql_base -qAt -f - <<SQL
SELECT EXISTS (
  SELECT 1 FROM pg_attribute
  WHERE attrelid = to_regclass('$table_name') AND attname = 'status' AND NOT attisdropped
) AS migration_table_has_status \gset
\if :migration_table_has_status
  WITH expected(migration_id, checksum) AS (VALUES $values)
  SELECT CASE WHEN NOT EXISTS (
    SELECT 1 FROM expected
    WHERE NOT EXISTS (
      SELECT 1 FROM "$MIGRATION_SCHEMA"."$MIGRATION_TABLE_NAME" AS recorded
      WHERE recorded.migration_id = expected.migration_id
        AND recorded.checksum = expected.checksum
        AND recorded.status IN ('applied', 'baselined')
    )
  ) THEN 'ready' ELSE 'waiting' END;
\else
  SELECT 'waiting';
\endif
SQL
}

run_wait_mode() {
  local timeout="${NEXENT_SQL_MIGRATION_WAIT_TIMEOUT_SECONDS:-${NEXENT_SQL_WAIT_TIMEOUT_SECONDS:-300}}"
  local interval="${NEXENT_SQL_MIGRATION_WAIT_INTERVAL_SECONDS:-2}"
  local start status table_name values

  if [ ! -f "$INIT_SQL_FILE" ]; then
    log "ERROR: init SQL file was not found: $INIT_SQL_FILE"
    return 1
  fi

  values="$(expected_values_sql)"
  table_name="$(escape_sql_literal "\"$MIGRATION_SCHEMA\".\"$MIGRATION_TABLE_NAME\"")"
  start="$(date +%s)"
  while true; do
    status="$(read_migration_status "$table_name" "$values" | tr -d '[:space:]')"
    case "$status" in
      ready)
        log "migration target is ready"
        return 0
        ;;
      waiting|"")
        ;;
      *)
        log "ERROR: unexpected wait status from PostgreSQL: $status"
        return 1
        ;;
    esac

    if [ $(( $(date +%s) - start )) -ge "$timeout" ]; then
      log "ERROR: migrations did not reach target state within ${timeout}s"
      return 1
    fi
    sleep "$interval"
  done
}

run_migrate_mode() {
  local skip_if_current=false
  MIGRATION_PLAN_FILE="$(mktemp /tmp/nexent-sql-migrations.XXXXXX.sql)"
  {
    echo "SELECT pg_advisory_lock(hashtext('$(escape_sql_literal "$LOCK_KEY")'));"
  } > "$MIGRATION_PLAN_FILE"
  if [ "${NEXENT_SQL_SKIP_IF_CURRENT:-false}" = "true" ] && [ -f "$INIT_SQL_FILE" ]; then
    skip_if_current=true
    append_current_migrations_check
  fi
  append_migration_table_sql
  cat >> "$MIGRATION_PLAN_FILE" <<SQL
SET search_path TO $SQL_SEARCH_PATH;

-- Cascade flag: flipped to 'true' the first time a file is re-applied after its
-- checksum changed. While true, every subsequent file is force-executed even
-- if its own checksum still matches the recorded value, because prior
-- destructive operations (DROP COLUMN / DROP TABLE / etc.) may have rolled
-- the schema back to a state the later files were compensating against.
SELECT 'false' AS migration_force_rerun \gset
SQL
  append_init_sql
  append_all_migrations_sql
  if [ "$skip_if_current" = "true" ]; then
    echo '\endif' >> "$MIGRATION_PLAN_FILE"
  fi
  echo "SELECT pg_advisory_unlock(hashtext('$(escape_sql_literal "$LOCK_KEY")'));" >> "$MIGRATION_PLAN_FILE"

  psql_base -f "$MIGRATION_PLAN_FILE"

  if [ "$(manifest_count)" = "0" ]; then
    log "no migration files found in $MIGRATION_DIR"
  fi
  log "migration check complete"
}

cleanup() {
  if [ -n "${MIGRATION_ACCOUNT_BUNDLE:-}" ]; then
    rm -f "$MIGRATION_ACCOUNT_BUNDLE"
  fi
  if [ -n "${MIGRATION_PLAN_FILE:-}" ]; then
    rm -f "$MIGRATION_PLAN_FILE"
  fi
  if [ -n "${MIGRATION_MANIFEST_FILE:-}" ]; then
    rm -f "$MIGRATION_MANIFEST_FILE"
  fi
}

main() {
  case "$MODE" in
    off)
      log "SQL migration startup mode is off"
      return 0
      ;;
    migrate|wait)
      ;;
    *)
      log "ERROR: unsupported NEXENT_SQL_STARTUP_MODE: $MODE"
      return 1
      ;;
  esac

  wait_for_postgres
  split_migration_table
  APP_VERSION_VALUE="$(detect_app_version)"
  collect_manifest
  trap cleanup EXIT

  case "$MODE" in
    migrate)
      run_migrate_mode
      ;;
    wait)
      run_wait_mode
      ;;
  esac
}

main "$@"
