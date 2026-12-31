#!/usr/bin/env bash
# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
ROOT_ENV_FILE="${NEXENT_BACKUP_ENV_FILE:-$PROJECT_ROOT/deploy/env/.env}"

BACKUP_BASE="${HOME:+$HOME/nexent-backups}"
BACKUP_STARTED="false"
BACKUP_COMPLETED="false"
PARTIAL_BACKUP_DIR=""
ROOT_BACKUP_NAME=""
SELECTED_DIRS=()
source "$SCRIPT_DIR/../common/postgresql-backup.sh"

log_info() {
  printf '[INFO] %s\n' "$*"
}

log_warn() {
  printf '[WARN] %s\n' "$*" >&2
}

log_pass() {
  printf '[PASS] %s\n' "$*"
}

log_error() {
  printf '[ERROR] %s\n' "$*" >&2
}

fail() {
  log_error "$*"
  exit 1
}

print_usage() {
  cat <<'USAGE'
Usage: bash deploy/docker/backup.sh [options]

Back up PostgreSQL, Skills and existing project-config/nginx directories in their original layout.

Options:
  --backup-dir PATH  Local backup directory (default: ~/nexent-backups)
  --help, -h         Show this help message

Examples:
  bash deploy/docker/backup.sh --backup-dir /mnt/backup/nexent
USAGE
}

parse_args() {
  while [ "$#" -gt 0 ]; do
    case "$1" in
      --backup-dir)
        [[ -n "${2:-}" && "$2" != --* ]] || fail "--backup-dir requires a path."
        BACKUP_BASE="$2"
        shift 2
        ;;
      --backup-dir=*)
        BACKUP_BASE="${1#*=}"
        shift
        ;;
      --help|-h)
        print_usage
        exit 0
        ;;
      *)
        log_error "Unknown option: $1"
        print_usage >&2
        exit 1
        ;;
    esac
  done

  [ -n "$BACKUP_BASE" ] || fail "Set HOME or provide a nonempty --backup-dir path."
}

format_kib() {
  LC_ALL=C awk -v kib="$1" 'BEGIN {
    if (kib >= 1048576) {
      printf "%.2f GiB", kib / 1048576
    } else if (kib >= 1024) {
      printf "%.2f MiB", kib / 1024
    } else {
      printf "%d KiB", kib
    }
  }'
}

read_first_field() {
  local value="$1"
  local first_field
  read -r first_field _ <<< "$value"
  printf '%s\n' "$first_field"
}

measure_local_path_kib() {
  local path="$1"
  local size_output

  if size_output="$(du -sk --apparent-size "$path" 2>/dev/null)"; then
    read_first_field "$size_output"
    return
  fi

  if size_output="$(du -skA "$path" 2>/dev/null)"; then
    read_first_field "$size_output"
    return
  fi

  size_output="$(du -sk "$path")" || return 1
  read_first_field "$size_output"
}

on_exit() {
  local status="$?"
  if [ "$status" -ne 0 ] && [ "$BACKUP_STARTED" = "true" ] && [ "$BACKUP_COMPLETED" != "true" ]; then
    log_error "Backup is incomplete. Inspect but do not use: $PARTIAL_BACKUP_DIR"
  fi
}

trap on_exit EXIT

load_deployment_env() {
  [ -r "$ROOT_ENV_FILE" ] || fail "Deployment environment file is not readable: $ROOT_ENV_FILE"

  set -a
  # shellcheck source=/dev/null
  source "$ROOT_ENV_FILE"
  set +a

  [ -n "${ROOT_DIR:-}" ] || fail "ROOT_DIR is not set in $ROOT_ENV_FILE"
  [ -d "$ROOT_DIR" ] || fail "ROOT_DIR does not exist: $ROOT_DIR"
  [ -r "$ROOT_DIR" ] || fail "ROOT_DIR is not readable: $ROOT_DIR"
  ROOT_DIR="$(cd "$ROOT_DIR" && pwd -P)"
}

validate_backup_base() {
  (umask 077; mkdir -p -- "$BACKUP_BASE") || fail "Cannot create backup directory: $BACKUP_BASE"
  [ -d "$BACKUP_BASE" ] || fail "Backup path is not a directory: $BACKUP_BASE"
  [ -w "$BACKUP_BASE" ] || fail "Backup directory is not writable: $BACKUP_BASE"
  BACKUP_BASE="$(cd "$BACKUP_BASE" && pwd -P)"

  case "$BACKUP_BASE" in
    "$ROOT_DIR"|"$ROOT_DIR"/*)
      fail "Backup directory must be outside ROOT_DIR: $ROOT_DIR"
      ;;
  esac
}

validate_docker() {
  command -v docker >/dev/null 2>&1 || fail "Docker CLI is not installed."
  docker info >/dev/null 2>&1 || fail "Docker daemon is not available."

  local manager="${UPGRADE_MANAGEMENT_CONTAINER:-nexent-management}" config_running
  if ! config_running="$(docker inspect --format '{{.State.Running}}' "$manager" 2>/dev/null)"; then
    # Only standalone backups discover the legacy name. Discard stdout from the failed probe.
    [ -z "${UPGRADE_MANAGEMENT_CONTAINER:-}" ] || fail "Cannot inspect the selected container: $manager"
    manager=nexent-config
    config_running="$(docker inspect --format '{{.State.Running}}' "$manager" 2>/dev/null)" ||
      fail "Cannot inspect nexent-management or legacy nexent-config."
  fi
  [ "$config_running" = "true" ] || fail "The $manager container is not running."

  local mount
  mount=$(docker inspect --format '{{range .Mounts}}{{if eq .Destination "/var/lib/postgresql/data"}}{{.Source}}{{end}}{{end}}' nexent-postgresql) ||
    fail "Cannot inspect PostgreSQL mount."
  # Compare the WSL-visible bind by device and inode, even when Docker reports the VM path.
  case "$mount" in
    /run/desktop/mnt/host/wsl/docker-desktop-bind-mounts/*)
      mount="/mnt/wsl/${mount#/run/desktop/mnt/host/wsl/}" ;;
  esac
  if command -v cygpath >/dev/null 2>&1; then
    # Docker Desktop reports drive mounts through its Linux VM.
    case "$mount" in
      /run/desktop/mnt/host/[a-zA-Z]/*) mount="${mount#/run/desktop/mnt/host}" ;;
      /host_mnt/[a-zA-Z]/*) mount="${mount#/host_mnt}" ;;
    esac
    mount="$(cygpath -u "$mount")" || fail "Cannot resolve PostgreSQL mount."
  fi
  [ -n "$mount" ] && [ "$mount" -ef "$ROOT_DIR/postgresql/data" ] ||
    fail "PostgreSQL mount does not match ROOT_DIR/postgresql/data. Check the original deployment."
}

measure_sources() {
  local name size
  ROOT_BACKUP_NAME="${ROOT_DIR##*/}"
  [ -n "$ROOT_BACKUP_NAME" ] || fail "Cannot use the filesystem root as ROOT_DIR."
  TOTAL_SIZE_KIB=0
  log_info "Persistent data directory: $ROOT_DIR"
  log_info "Skipping logs, trajectory, workspace, monitoring, Supabase and other reusable storage."
  for name in postgresql/data skills project-config nginx; do
    if [ ! -e "$ROOT_DIR/$name" ] && [ ! -L "$ROOT_DIR/$name" ]; then
      case "$name" in
        nginx|project-config) log_info "Absent, skipping: $name"; continue ;;
        *) fail "Missing backup source: $ROOT_DIR/$name" ;;
      esac
    fi
    [ -d "$ROOT_DIR/$name" ] || fail "Invalid backup source: $ROOT_DIR/$name"
    if [ "$name" = postgresql/data ]; then
      size=$(MSYS_NO_PATHCONV=1 docker exec nexent-postgresql du -sk /var/lib/postgresql/data) ||
        fail "Cannot measure PostgreSQL data."
      size=$(read_first_field "$size")
    else
      size=$(measure_local_path_kib "$ROOT_DIR/$name/") || fail "Cannot measure $name."
    fi
    [[ "$size" =~ ^[0-9]+$ ]] || fail "Invalid size for $name: $size"
    SELECTED_DIRS+=("$name")
    TOTAL_SIZE_KIB=$((TOTAL_SIZE_KIB + size))
    log_info "Selected $name: $(format_kib "$size")"
  done
}

check_space() {
  local df_output
  df_output="$(df -Pk "$BACKUP_BASE")" || fail "Cannot inspect free space: $BACKUP_BASE"
  AVAILABLE_SIZE_KIB="$(printf '%s\n' "$df_output" | LC_ALL=C awk 'END {print $4}')"
  [[ "$AVAILABLE_SIZE_KIB" =~ ^[0-9]+$ ]] || fail "Cannot determine free space for: $BACKUP_BASE"

  log_info "Uncompressed source size: $(format_kib "$TOTAL_SIZE_KIB") ($TOTAL_SIZE_KIB KiB)"
  log_info "Backup destination: $BACKUP_BASE"
  log_info "Available space: $(format_kib "$AVAILABLE_SIZE_KIB") ($AVAILABLE_SIZE_KIB KiB)"

  if [ "$AVAILABLE_SIZE_KIB" -lt "$TOTAL_SIZE_KIB" ]; then
    fail "Insufficient space: $AVAILABLE_SIZE_KIB KiB available, $TOTAL_SIZE_KIB KiB required."
  fi

  log_pass "Pre-upgrade space check passed."
}

warn_writes_stopped() {
  log_warn "Stop user actions, API requests, scheduled jobs, and other business writes before copying."
  log_warn "PostgreSQL stays online. Keep separate recovery points for storage changes."
}

copy_files() {
  local stamp
  local final_backup_dir
  stamp="$(date -u +%Y%m%d-%H%M%S)"
  final_backup_dir="$BACKUP_BASE/docker-$stamp"
  PARTIAL_BACKUP_DIR="$final_backup_dir.partial"

  [ ! -e "$final_backup_dir" ] || fail "Backup directory already exists: $final_backup_dir"
  [ ! -e "$PARTIAL_BACKUP_DIR" ] || fail "Partial backup directory already exists: $PARTIAL_BACKUP_DIR"

  (umask 077; mkdir "$PARTIAL_BACKUP_DIR") || fail "Cannot create backup directory: $PARTIAL_BACKUP_DIR"
  BACKUP_STARTED="true"
  local name target
  for name in "${SELECTED_DIRS[@]}"; do
    target="$PARTIAL_BACKUP_DIR/$ROOT_BACKUP_NAME/$name"
    log_info "Backing up $ROOT_BACKUP_NAME/$name..."
    if [ "$name" = postgresql/data ]; then
      MSYS_NO_PATHCONV=1 backup_postgresql "$target" docker exec nexent-postgresql ||
        fail "PostgreSQL physical backup failed. Check pg_basebackup, replication access and WAL retention."
    else
      mkdir -p "$target" && cp -a "$ROOT_DIR/$name/." "$target/" ||
        fail "Failed to copy $name."
    fi
  done
  if [ -n "${NEXENT_UPGRADE_DIR:-}" ]; then
    # Capture the same native spelling as Python's pathlib for restore checks.
    local original
    for name in "${SELECTED_DIRS[@]}"; do
      original="$ROOT_DIR/$name"
      if command -v cygpath >/dev/null 2>&1; then
        original="$(cygpath -w "$original")" || fail "Cannot resolve backup path: $original"
      fi
      printf '%s\t%s\n' "$ROOT_BACKUP_NAME/$name" "$original"
    done > "$NEXENT_UPGRADE_DIR/config/backup-paths.tsv"
  fi
  mv "$PARTIAL_BACKUP_DIR" "$final_backup_dir" || fail "Cannot publish backup directory."
  BACKUP_COMPLETED="true"
  log_pass "Backup complete: $final_backup_dir"
}

main() {
  parse_args "$@"
  load_deployment_env
  validate_backup_base
  validate_docker
  measure_sources
  check_space
  warn_writes_stopped
  copy_files
}

main "$@"
