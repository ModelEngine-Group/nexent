#!/usr/bin/env bash
# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKUP_SCRIPT="$SCRIPT_DIR/../docker/backup.sh"
TEST_DIR="${TMPDIR:-/tmp}/nexent-docker-backup-test-$$"

cleanup() {
  rm -rf "$TEST_DIR"
}

trap cleanup EXIT

fail() {
  printf 'FAIL: %s\n' "$1" >&2
  exit 1
}

assert_contains() {
  local content="$1"
  local expected="$2"
  local message="$3"
  [[ "$content" == *"$expected"* ]] || fail "$message"
}

assert_not_contains() {
  local content="$1"
  local unexpected="$2"
  local message="$3"
  [[ "$content" != *"$unexpected"* ]] || fail "$message"
}

assert_file_exists() {
  [ -f "$1" ] || fail "$2"
}

assert_path_not_exists() {
  [ ! -e "$1" ] || fail "$2"
}

mkdir -p \
  "$TEST_DIR/bin" \
  "$TEST_DIR/workspace/deploy/docker" \
  "$TEST_DIR/workspace/deploy/env" \
  "$TEST_DIR/root" \
  "$TEST_DIR/nexent-user"
mkdir -p "$TEST_DIR/workspace/deploy/common" "$TEST_DIR/physical/global" \
  "$TEST_DIR/root"/{postgresql/data,skills,trajectory,logs,volumes/db/data,official-skills-zip,official-agents,agent-workspace}
cp "$SCRIPT_DIR/../common/postgresql-backup.sh" "$TEST_DIR/workspace/deploy/common/"
export FAKE_PHYSICAL="$TEST_DIR/physical"
for f in PG_VERSION global/pg_control backup_label backup_manifest; do
  printf 'pg\n' > "$FAKE_PHYSICAL/$f"
done
cp "$BACKUP_SCRIPT" "$TEST_DIR/workspace/deploy/docker/backup.sh"
{
  printf 'ROOT_DIR="%s"\n' "$TEST_DIR/root"
  printf 'NEXENT_USER_DIR="%s"\n' "$TEST_DIR/success"
} > "$TEST_DIR/workspace/deploy/env/.env"
printf 'root-data\n' > "$TEST_DIR/root/skills/data.txt"
printf 'user-data\n' > "$TEST_DIR/nexent-user/user-data.txt"


cat > "$TEST_DIR/bin/docker" <<'FAKE_DOCKER'
#!/usr/bin/env bash

set -euo pipefail

printf '%s\n' "$*" >> "$FAKE_DOCKER_LOG"

case "${1:-}" in
  info)
    exit 0
    ;;
  inspect)
    case "$*" in
      *'{{.State.Running}}'*) printf 'true\n' ;;
      *Mounts*) printf '%s\n' "$ROOT_DIR/postgresql/data" ;;
      *) exit 1 ;;
    esac
    ;;
  exec)
    case "$*" in
      *'du -sk'*) printf '8\t/data\n' ;;
      *pg_basebackup*)
        [ "${FAKE_COPY_FAIL:-0}" != "1" ] || exit 9
        exec tar -cf - -C "$FAKE_PHYSICAL" .
        ;;
      *) exit 1 ;;
    esac
    ;;
  *)
    exit 1
    ;;
esac
FAKE_DOCKER
chmod +x "$TEST_DIR/bin/docker"

cat > "$TEST_DIR/bin/du" <<'FAKE_DU'
#!/usr/bin/env bash

set -euo pipefail

last_argument="${!#}"
case "$last_argument" in
  */skills/) size_kib="${FAKE_ROOT_SIZE_KIB:-8}" ;;
  */project-config/|*/nginx/) size_kib=1 ;;
  *) echo "unexpected du $last_argument" >&2; exit 33 ;;
esac
printf '%s\t%s\n' "$size_kib" "$last_argument"
FAKE_DU
chmod +x "$TEST_DIR/bin/du"

cat > "$TEST_DIR/bin/df" <<'FAKE_DF'
#!/usr/bin/env bash

set -euo pipefail

printf 'Filesystem 1024-blocks Used Available Capacity Mounted on\n'
printf 'fake 100000 1 %s 1%% /fake\n' "${FAKE_AVAILABLE_SIZE_KIB:-1000}"
FAKE_DF
chmod +x "$TEST_DIR/bin/df"

export PATH="$TEST_DIR/bin:$PATH"
export FAKE_DOCKER_LOG="$TEST_DIR/docker.log"


HELP_OUTPUT="$(bash "$TEST_DIR/workspace/deploy/docker/backup.sh" --help)"
assert_contains "$HELP_OUTPUT" "--backup-dir PATH" "help should document the backup directory"
assert_not_contains "$HELP_OUTPUT" "--confirm-writes-stopped" "help should not expose a write-confirmation option"

if bash "$TEST_DIR/workspace/deploy/docker/backup.sh" --backup-dir > "$TEST_DIR/missing.out" 2>&1; then
  fail "an explicit --backup-dir must include a path"
fi
assert_contains "$(cat "$TEST_DIR/missing.out")" "--backup-dir requires a path" "missing path should be explicit"

HOME="$TEST_DIR/default-home" bash "$TEST_DIR/workspace/deploy/docker/backup.sh" > "$TEST_DIR/default.out" 2>&1
assert_file_exists "$TEST_DIR/default-home/nexent-backups/"docker-*/root/skills/data.txt "default backup should retain data"
: > "$FAKE_DOCKER_LOG"

if bash "$TEST_DIR/workspace/deploy/docker/backup.sh" --unknown \
  > "$TEST_DIR/unknown.out" 2>&1; then
  fail "unknown option should fail"
fi
assert_contains "$(cat "$TEST_DIR/unknown.out")" "Unknown option: --unknown" "unknown option error should be explicit"

if bash "$TEST_DIR/workspace/deploy/docker/backup.sh" \
  --backup-dir "$TEST_DIR/removed-option" --confirm-writes-stopped \
  > "$TEST_DIR/removed-option.out" 2>&1; then
  fail "removed --confirm-writes-stopped option should fail"
fi
assert_contains \
  "$(cat "$TEST_DIR/removed-option.out")" \
  "Unknown option: --confirm-writes-stopped" \
  "removed confirmation option should be reported as unknown"

if bash "$TEST_DIR/workspace/deploy/docker/backup.sh" \
  --backup-dir "$TEST_DIR/root/backup" \
  > "$TEST_DIR/nested.out" 2>&1; then
  fail "backup directory under ROOT_DIR should fail"
fi
assert_contains "$(cat "$TEST_DIR/nested.out")" "must be outside ROOT_DIR" "nested backup path should be rejected"

# Force a predictable name collision without waiting on the wall clock.
printf '%s\n' '#!/usr/bin/env bash' 'echo 20261201-000000' > "$TEST_DIR/bin/date"
chmod +x "$TEST_DIR/bin/date"
mkdir -p "$TEST_DIR/collision/docker-20261201-000000"
if bash "$TEST_DIR/workspace/deploy/docker/backup.sh" --backup-dir "$TEST_DIR/collision" \
  > "$TEST_DIR/collision.out" 2>&1; then
  fail "a completed backup must not be overwritten"
fi
assert_contains "$(cat "$TEST_DIR/collision.out")" "Backup directory already exists" "backup collision must be explicit"
assert_not_contains "$(cat "$FAKE_DOCKER_LOG")" "pg_basebackup" "invalid options and conflicts must not copy data"

mkdir -p "$TEST_DIR/insufficient"
if FAKE_ROOT_SIZE_KIB=100 FAKE_AVAILABLE_SIZE_KIB=50 \
  bash "$TEST_DIR/workspace/deploy/docker/backup.sh" \
    --backup-dir "$TEST_DIR/insufficient" \
    > "$TEST_DIR/insufficient.out" 2>&1; then
  fail "insufficient space should fail"
fi
INSUFFICIENT_OUTPUT="$(cat "$TEST_DIR/insufficient.out")"
assert_contains "$INSUFFICIENT_OUTPUT" "[ERROR] Insufficient space" "space failure should be logged"
assert_not_contains "$(cat "$FAKE_DOCKER_LOG")" "pg_basebackup" "space failure must occur before copying"

: > "$FAKE_DOCKER_LOG"
# A stale workspace setting must not restrict backups outside ROOT_DIR.
mkdir -p "$TEST_DIR/success"
SUCCESS_OUTPUT="$(FAKE_AVAILABLE_SIZE_KIB=16 bash "$TEST_DIR/workspace/deploy/docker/backup.sh" \
  --backup-dir "$TEST_DIR/success" 2>&1)"
FINAL_BACKUP_DIR="$(find "$TEST_DIR/success" -mindepth 1 -maxdepth 1 -type d -name 'docker-*' | head -n 1)"
[ -n "$FINAL_BACKUP_DIR" ] || fail "successful backup should create a final directory"
assert_file_exists "$FINAL_BACKUP_DIR/root/skills/data.txt" "ROOT_DIR file should use its original directory name"
assert_file_exists "$FINAL_BACKUP_DIR/root/postgresql/data/backup_label" "original PGDATA layout should be retained"
assert_path_not_exists "$FINAL_BACKUP_DIR/nexent-user" "user workspace should not be copied"
for name in trajectory logs volumes project-config nginx official-skills-zip official-agents agent-workspace; do
  assert_path_not_exists "$FINAL_BACKUP_DIR/root/$name" "excluded and absent directories should not be created"
done
assert_not_contains "$(cat "$FAKE_DOCKER_LOG")" "volume ls" "backup must not enumerate Docker volumes"
assert_contains "$SUCCESS_OUTPUT" "16 KiB" "only selected data should count towards preflight"
assert_contains "$SUCCESS_OUTPUT" "[PASS] Pre-upgrade space check passed" "space check should pass before copying"
assert_contains "$SUCCESS_OUTPUT" "[WARN] Stop user actions" "business-write warning should remain visible"
assert_contains "$SUCCESS_OUTPUT" "[PASS] Backup complete:" "success log should include the final path"
assert_not_contains "$(cat "$FAKE_DOCKER_LOG")" "stop " "backup should not stop services"

mkdir -p "$TEST_DIR/root/project-config" "$TEST_DIR/root/nginx/ssl"
printf 'brand\n' > "$TEST_DIR/root/project-config/.brand"
printf 'config\n' > "$TEST_DIR/root/nginx/ssl/example"
bash "$TEST_DIR/workspace/deploy/docker/backup.sh" --backup-dir "$TEST_DIR/configured" > "$TEST_DIR/configured.out" 2>&1
assert_file_exists "$TEST_DIR/configured/"docker-*/root/project-config/.brand "hidden configuration should survive"
assert_file_exists "$TEST_DIR/configured/"docker-*/root/nginx/ssl/example "nested nginx paths should survive"

mkdir -p "$TEST_DIR/copy-failure"
if FAKE_COPY_FAIL=1 bash "$TEST_DIR/workspace/deploy/docker/backup.sh" \
  --backup-dir "$TEST_DIR/copy-failure" \
  > "$TEST_DIR/copy-failure.out" 2>&1; then
  fail "PostgreSQL backup failure should fail"
fi
COPY_FAILURE_OUTPUT="$(cat "$TEST_DIR/copy-failure.out")"
assert_contains "$COPY_FAILURE_OUTPUT" "PostgreSQL physical backup failed" "copy failure should identify the database"
assert_contains "$COPY_FAILURE_OUTPUT" "Backup is incomplete" "copy failure should identify the partial backup"
if find "$TEST_DIR/copy-failure" -mindepth 1 -maxdepth 1 -type d -name 'docker-*' ! -name '*.partial' | grep -q .; then
  fail "copy failure should not create a final backup directory"
fi

SCRIPT_CONTENT="$(cat "$BACKUP_SCRIPT")"
assert_not_contains "$SCRIPT_CONTENT" "sudo " "backup script must not use sudo"
assert_not_contains "$SCRIPT_CONTENT" "tar " "backup script must not create tar archives"
assert_not_contains "$SCRIPT_CONTENT" "sha256" "backup script must not create SHA-256 files"
assert_not_contains "$SCRIPT_CONTENT" "Have all business writes stopped" "backup script must not prompt for confirmation"
assert_not_contains "$SCRIPT_CONTENT" "--confirm-writes-stopped" "backup script must not require a confirmation option"

printf 'PASS: Docker pre-upgrade backup script tests completed successfully.\n'
