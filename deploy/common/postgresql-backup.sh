#!/usr/bin/env bash
# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

# Use the original PostgreSQL container's client. Fetch WAL into the same
# uncompressed stream. Missing WAL or extra tablespaces must fail the backup.
backup_postgresql() {
  local destination="$1"
  shift
  mkdir -p "$destination" && chmod 700 "$destination" || return 1
  (
    set -o pipefail
    "$@" sh -ec '
      export PGPASSWORD="$POSTGRES_PASSWORD"
      exec pg_basebackup -h /var/run/postgresql -U "$POSTGRES_USER" --no-password \
        --pgdata=- --format=tar --wal-method=fetch --checkpoint=fast
    ' | tar -xf - -C "$destination"
  ) || return 1
  [ -s "$destination/PG_VERSION" ] && [ -s "$destination/global/pg_control" ] &&
    [ -s "$destination/backup_label" ] && [ -s "$destination/backup_manifest" ]
}
