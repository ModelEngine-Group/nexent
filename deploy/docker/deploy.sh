#!/bin/bash
# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

# Ensure the script is executed with bash (required for arrays and [[ ]])
if [ -z "$BASH_VERSION" ]; then
  echo "❌ This script must be run with bash. Please use: bash deploy.sh or ./deploy.sh"
  exit 1
fi

# Exit immediately if a command exits with a non-zero status
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEPLOY_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
CONST_FILE="$PROJECT_ROOT/backend/contracts/constants/environment.py"
DEPLOY_OPTIONS_FILE="$SCRIPT_DIR/deploy.options"
DEPLOYMENT_COMMON="$DEPLOY_ROOT/common/common.sh"
VERSION_HELPER="$DEPLOY_ROOT/common/version.sh"
ORIGINAL_ARGS=("$@")
DEPLOYMENT_SANDBOX_MODE_SELECTION_ENABLED="true"
ROOT_ENV_FILE="$DEPLOY_ROOT/env/.env"
COMPOSE_DIR="$SCRIPT_DIR/compose"
DOCKER_ASSETS_DIR="$SCRIPT_DIR/assets"
MONITORING_ENV_FILE="$DEPLOY_ROOT/env/monitoring.env"
SQL_DIR="$DEPLOY_ROOT/sql"

if [ -f "$DEPLOYMENT_COMMON" ]; then
  # shellcheck source=/dev/null
  source "$DEPLOYMENT_COMMON"
else
  echo "❌ Shared deployment helper not found: $DEPLOYMENT_COMMON"
  exit 1
fi

if [ -f "$VERSION_HELPER" ]; then
  # shellcheck source=/dev/null
  source "$VERSION_HELPER"
fi

if [ -n "${NEXENT_UPGRADE_DIR:-}" ]; then
  source "$DEPLOY_ROOT/common/upgrade.sh"
fi

MODE_CHOICE_SAVED=""
VERSION_CHOICE_SAVED=""
IS_MAINLAND_SAVED=""
ENABLE_SKILLS_SAVED="Y"
ENABLE_TERMINAL_SAVED="N"
TERMINAL_MOUNT_DIR_SAVED="${TERMINAL_MOUNT_DIR:-}"
APP_VERSION=""

DOCKER_DEPLOY_CALLER_DIR="$(pwd -P)"
cd "$SCRIPT_DIR"

deployment_start_log "$PROJECT_ROOT" "$@" || exit 1
case "${1:-}" in
  --help|-h) ;;
  *) deployment_source_root_env "$PROJECT_ROOT" "$PROJECT_ROOT/docker" || exit 1 ;;
esac

# Parse arg
MODE_CHOICE=""
IS_MAINLAND=""
ENABLE_TERMINAL=""
VERSION_CHOICE=""
ROOT_DIR_PARAM=""

# Suppress the orphan warning
export COMPOSE_IGNORE_ORPHANS=True

print_docker_deploy_usage() {
  if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
    echo "用法：$0 [选项]"
    echo ""
    echo "部署选项："
    echo "  --components LIST          要部署的组件列表"
    echo "  --port-policy POLICY       development 或 production"
    echo "  --image-source SOURCE      general、mainland 或 local-latest"
    echo "  --sandbox-mode MODE        disabled、lightweight 或 full（默认 lightweight）"
    echo "  --registry-profile NAME    兼容旧参数，映射为 general/mainland 镜像源"
    echo "  --image-registry-prefix P  镜像仓库前缀，例如 registry.example.com/nexent"
    echo "  --monitoring-provider NAME 选中 monitoring 组件时使用的监控 provider"
    echo "  --version VERSION          指定应用版本（未设置时自动检测）"
    echo "  --defaults                 复用保存配置或内置默认值并跳过交互界面"
    echo "  --use-local-config         复用保存的本地部署配置并跳过交互界面"
    echo "  --reconfigure              使用保存配置作为默认值并进入交互式配置界面"
    echo "  --rotate-secrets           强制轮换部署密钥"
    echo "  --refresh-es-key           强制重新创建 ELASTICSEARCH_API_KEY"
    echo "  --config                   进入交互式部署配置界面"
    echo "  --root-dir PATH            Docker 数据和运行文件根目录"
    echo "  --help, -h                 显示帮助信息"
    echo ""
    echo "卸载：bash uninstall.sh"
    return
  fi

  echo "Usage: $0 [options]"
  echo ""
  echo "Deploy options:"
  echo "  --components LIST          Components to deploy"
  echo "  --port-policy POLICY       development or production"
  echo "  --image-source SOURCE      general, mainland, or local-latest"
  echo "  --sandbox-mode MODE        disabled, lightweight, or full (default: lightweight)"
  echo "  --registry-profile NAME    Legacy alias for image source general/mainland"
  echo "  --image-registry-prefix P  Image registry prefix, e.g. registry.example.com/nexent"
  echo "  --monitoring-provider NAME Monitoring provider when monitoring is selected"
  echo "  --version VERSION          Specify app version (auto-detected if not set)"
  echo "  --defaults                 Use saved config or built-in defaults and skip TUI"
  echo "  --use-local-config         Reuse saved local deployment config and skip TUI"
  echo "  --reconfigure              Open TUI using saved local config as defaults"
  echo "  --rotate-secrets           Force rotation of deployment secrets"
  echo "  --refresh-es-key           Force recreation of ELASTICSEARCH_API_KEY"
  echo "  --config                   Open the interactive deployment configuration"
  echo "  --root-dir PATH            Root directory for Docker data and runtime files"
  echo "  --help, -h                 Show this help message"
  echo ""
  echo "Uninstall: bash uninstall.sh"
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    delete|delete-all|--delete-volumes|--remove-volumes|--keep-volumes)
      if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
        echo "❌ Docker 卸载已迁移到 uninstall.sh。请使用：bash uninstall.sh"
      else
        echo "❌ Docker uninstall has moved to uninstall.sh. Use: bash uninstall.sh"
      fi
      exit 1
      ;;
    --backup-dir|--verify-script)
      deployment_error "Run upgrades using the root deploy.sh entry point."
      exit 1 ;;
    --help|-h)
      print_docker_deploy_usage
      exit 0
      ;;
    --mode)
      MODE_CHOICE="$2"
      shift 2
      ;;
    --is-mainland)
      IS_MAINLAND="$2"
      shift 2
      ;;
    --enable-terminal)
      ENABLE_TERMINAL="$2"
      shift 2
      ;;
    --version)
      VERSION_CHOICE="$2"
      shift 2
      ;;
    --root-dir)
      ROOT_DIR_PARAM="$2"
      shift 2
      ;;
    *)
      shift
      ;;
  esac
done

sanitize_input() {
  local input="$1"
  printf "%s" "$input" | tr -d '\r'
}

is_windows_env() {
  # Detect Windows Git Bash / MSYS / MINGW environment
  local os_name
  os_name=$(uname -s 2>/dev/null | tr '[:upper:]' '[:lower:]')
  if [[ "$os_name" == mingw* || "$os_name" == msys* ]]; then
    return 0
  fi
  return 1
}

configure_windows_env_path_conv() {
  # Prevent Git Bash (MSYS2) from rewriting POSIX-path-looking exported .env
  # values (such as MAILER_URLPATHS_*=/auth/v1/verify) when launching native
  # Windows executables like docker.exe, while preserving host-path conversion
  # for CLI arguments such as --env-file and -f.
  if is_windows_env; then
    export MSYS2_ENV_CONV_EXCL='*'
  fi
}
configure_windows_env_path_conv

is_port_in_use() {
  # Check if a TCP port is already in use (Linux/macOS/Windows Git Bash)
  local port="$1"

  # Prefer lsof when available (typically on Linux/macOS)
  if command -v lsof >/dev/null 2>&1 && ! is_windows_env; then
    if lsof -iTCP:"$port" -sTCP:LISTEN -P -n >/dev/null 2>&1; then
      return 0
    fi
    return 1
  fi

  # Fallback to ss if available
  if command -v ss >/dev/null 2>&1; then
    if ss -ltn 2>/dev/null | awk '{print $4}' | grep -qE "[:\.]${port}$"; then
      return 0
    fi
    return 1
  fi

  # Fallback to netstat (works on Windows and many Linux distributions)
  if command -v netstat >/dev/null 2>&1; then
    if netstat -an 2>/dev/null | grep -qE "[:\.]${port}[[:space:]]"; then
      return 0
    fi
    return 1
  fi

  # If no inspection tool is available, assume the port is free
  return 1
}

is_nexent_container_name() {
  local container_name="$1"

  case "$container_name" in
    nexent-*|nexent_*|supabase-*-mini)
      return 0
      ;;
    *)
      return 1
      ;;
  esac
}

docker_containers_using_host_port() {
  local port="$1"

  if ! command -v docker >/dev/null 2>&1; then
    return 0
  fi

  while IFS=$'\t' read -r container_name published_ports; do
    if [ -n "$container_name" ] && [[ "$published_ports" == *":${port}->"* ]]; then
      echo "$container_name"
    fi
  done < <(docker ps --format '{{.Names}}\t{{.Ports}}' 2>/dev/null)
}

is_port_used_by_nexent_only() {
  local port="$1"
  local container_name
  local found="false"

  while IFS= read -r container_name; do
    [ -n "$container_name" ] || continue
    found="true"
    if ! is_nexent_container_name "$container_name"; then
      return 1
    fi
  done < <(docker_containers_using_host_port "$port")

  [ "$found" = "true" ]
}

add_port_if_new() {
  # Helper to add a port to global arrays only if not already present
  local port="$1"
  local source="$2"
  local existing_port

  for existing_port in "${PORTS_TO_CHECK[@]}"; do
    if [ "$existing_port" = "$port" ]; then
      return 0
    fi
  done

  PORTS_TO_CHECK+=("$port")
  PORT_SOURCES+=("$source")
}

collect_ports_from_env_file() {
  # Collect ports from a single env file, based on addresses and *_PORT style variables
  local env_file="$1"

  if [ ! -f "$env_file" ]; then
    return 0
  fi

  # 1) Address-style values containing :PORT (for example http://host:3000)
  #    We only care about the numeric port part.
  while IFS= read -r match; do
    local port="${match#:}"
    port=$(echo "$port" | tr -d '[:space:]')
    if [[ "$port" =~ ^[0-9]{2,5}$ ]]; then
      add_port_if_new "$port" "$env_file (address)"
    fi
  done < <(grep -Eo ':[0-9]{2,5}' "$env_file" 2>/dev/null | sort -u)

  # 2) Variables that explicitly define a port, for example FOO_PORT=3000
  while IFS= read -r line; do
    # Strip inline comments
    line="${line%%#*}"
    # Extract value part after '='
    local value="${line#*=}"
    value=$(echo "$value" | tr -d '[:space:]"'\''')
    if [[ "$value" =~ ^[0-9]{2,5}$ ]]; then
      add_port_if_new "$value" "$env_file (PORT variable)"
    fi
  done < <(grep -E '^[A-Za-z_][A-Za-z0-9_]*_PORT *= *[0-9]{2,5}' "$env_file" 2>/dev/null)
}

check_ports_in_env_files() {
  # Preflight check: ensure all ports referenced in env files are free
  PORTS_TO_CHECK=()
  PORT_SOURCES=()

  # Always include the deploy/env/.env if present, plus image-source env variants.
  local env_files=()
  if [ -f "$ROOT_ENV_FILE" ]; then
    env_files+=("$ROOT_ENV_FILE")
  fi

  # Include image-source env variants.
  local f
  for f in "$DEPLOY_ROOT"/env/image-source.*.env; do
    if [ -f "$f" ]; then
      env_files+=("$f")
    fi
  done

  # Collect ports from all discovered env files
  for f in "${env_files[@]}"; do
    collect_ports_from_env_file "$f"
  done

  if [ ${#PORTS_TO_CHECK[@]} -eq 0 ]; then
    echo "🔍 No port definitions found in environment files, skipping port availability check."
    echo ""
    echo "--------------------------------"
    echo ""
    return 0
  fi

  echo "🔍 Checking port availability defined in environment files..."
  local occupied_ports=()
  local occupied_sources=()
  local ignored_nexent_ports=0
  local free_ports=0

  local idx
  for idx in "${!PORTS_TO_CHECK[@]}"; do
    local port="${PORTS_TO_CHECK[$idx]}"
    local source="${PORT_SOURCES[$idx]}"

    if is_port_in_use "$port"; then
      if is_port_used_by_nexent_only "$port"; then
        ignored_nexent_ports=$((ignored_nexent_ports + 1))
        continue
      fi
      occupied_ports+=("$port")
      occupied_sources+=("$source")
      echo "   ❌ Port $port is already in use."
    else
      free_ports=$((free_ports + 1))
    fi
  done

  if [ "$free_ports" -gt 0 ]; then
    echo "   ✅ $free_ports port(s) available."
  fi

  if [ "$ignored_nexent_ports" -gt 0 ]; then
    echo "   ↺ Ignored $ignored_nexent_ports port(s) already used by Nexent containers."
  fi

  if [ ${#occupied_ports[@]} -gt 0 ]; then
    echo ""
    echo "❌ Port conflict detected. The following ports required by Nexent are already in use:"
    local i
    for i in "${!occupied_ports[@]}"; do
      echo "   - Port ${occupied_ports[$i]}"
    done
    echo ""
    echo "Please free these ports or update the corresponding .env files."
    echo ""

    # Ask user whether to continue deployment even if some ports are occupied
    local confirm_continue
    read -p "👉 Do you still want to continue deployment even though some ports are in use? [y/N]: " confirm_continue
    confirm_continue=$(sanitize_input "$confirm_continue")
    if ! [[ "$confirm_continue" =~ ^[Yy]$ ]]; then
      echo "🚫 Deployment aborted due to port conflicts."
      exit 1
    fi

    echo "⚠️  Continuing deployment even though some required ports are already in use."
  fi

  echo ""
  echo "--------------------------------"
  echo ""
}

check_deployment_ports() {
  PORTS_TO_CHECK=()
  PORT_SOURCES=()

  local port
  for port in $DEPLOYMENT_DOCKER_PORTS; do
    add_port_if_new "$port" "deployment port policy: $DEPLOYMENT_PORT_POLICY"
  done

  if [ ${#PORTS_TO_CHECK[@]} -eq 0 ]; then
    echo "🔍 No host ports are published by the selected deployment configuration."
    echo ""
    echo "--------------------------------"
    echo ""
    return 0
  fi

  echo "🔍 Checking port availability for selected deployment policy..."
  local occupied_ports=()
  local ignored_nexent_ports=0
  local free_ports=0
  local idx
  for idx in "${!PORTS_TO_CHECK[@]}"; do
    local selected_port="${PORTS_TO_CHECK[$idx]}"
    if is_port_in_use "$selected_port"; then
      if is_port_used_by_nexent_only "$selected_port"; then
        ignored_nexent_ports=$((ignored_nexent_ports + 1))
        continue
      fi
      occupied_ports+=("$selected_port")
      echo "   ❌ Port $selected_port is already in use."
    else
      free_ports=$((free_ports + 1))
    fi
  done

  if [ "$free_ports" -gt 0 ]; then
    echo "   ✅ $free_ports port(s) available."
  fi

  if [ "$ignored_nexent_ports" -gt 0 ]; then
    echo "   ↺ Ignored $ignored_nexent_ports port(s) already used by Nexent containers."
  fi

  if [ ${#occupied_ports[@]} -gt 0 ]; then
    echo ""
    echo "❌ Port conflict detected for selected deployment policy:"
    local occupied
    for occupied in "${occupied_ports[@]}"; do
      echo "   - Port $occupied"
    done
    echo ""
    local confirm_continue
    read -p "👉 Do you still want to continue deployment even though some ports are in use? [y/N]: " confirm_continue
    confirm_continue=$(sanitize_input "$confirm_continue")
    if ! [[ "$confirm_continue" =~ ^[Yy]$ ]]; then
      echo "🚫 Deployment aborted due to port conflicts."
      exit 1
    fi
  fi

  echo ""
  echo "--------------------------------"
  echo ""
}

trim_quotes() {
  local value="$1"
  value="${value%$'\r'}"
  value="${value%\"}"
  value="${value#\"}"
  echo "$value"
}

get_app_version() {
  if declare -F deployment_read_version >/dev/null 2>&1; then
    deployment_read_version ""
    return 0
  fi

  if [ ! -f "$CONST_FILE" ]; then
    echo ""
    return
  fi
  local line
  line=$(grep -E 'APP_VERSION' "$CONST_FILE" | tail -n 1 || true)
  line="${line##*=}"
  line="$(echo "$line" | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')"
  local value
  value="$(trim_quotes "$line")"
  echo "$value"
}

persist_deploy_options() {
  {
    echo "APP_VERSION=\"${APP_VERSION}\""
    echo "ROOT_DIR=\"${ROOT_DIR}\""
    echo "MODE_CHOICE=\"${MODE_CHOICE_SAVED}\""
    echo "VERSION_CHOICE=\"${VERSION_CHOICE_SAVED}\""
    echo "IS_MAINLAND=\"${IS_MAINLAND_SAVED}\""
    echo "ENABLE_SKILLS=\"${ENABLE_SKILLS_SAVED}\""
    echo "ENABLE_TERMINAL=\"${ENABLE_TERMINAL_SAVED}\""
    echo "TERMINAL_MOUNT_DIR=\"${TERMINAL_MOUNT_DIR_SAVED}\""
  } > "$DEPLOY_OPTIONS_FILE"
}

# Keep the saved Docker configuration aligned with the container log mount.
persist_log_dir() {
  local log_dir="/mnt/nexent-data/logs"
  if [ "$(deployment_get_env_var_file "$ROOT_ENV_FILE" LOG_DIR || true)" = "$log_dir" ]; then
    return 0
  fi
  deployment_update_env_var_file "$ROOT_ENV_FILE" LOG_DIR "$log_dir"
}

# Ensure the host-side log directory exists with the right ownership/permissions
# so that the container's backend process (running as root inside the image) can
# create category subdirectories on first write.
prepare_log_dir_on_host() {
  if [ -z "${ROOT_DIR:-}" ]; then
    return 0
  fi
  create_dir_with_permission "$ROOT_DIR/logs" 775
}

generate_minio_ak_sk() {
  if [ "${DEPLOYMENT_ROTATE_SECRETS:-false}" != "true" ] && [ -n "${MINIO_ACCESS_KEY:-}" ] && [ -n "${MINIO_SECRET_KEY:-}" ]; then
    echo "   MinIO credentials unchanged; reusing deploy/env/.env values"
    export MINIO_ACCESS_KEY
    export MINIO_SECRET_KEY
    return 0
  fi

  if [ "${DEPLOYMENT_ROTATE_SECRETS:-false}" = "true" ]; then
    echo "🔁 Rotating MinIO keys..."
  else
    echo "🔑 Generating missing MinIO keys..."
  fi

  if [ "$(uname -s | tr '[:upper:]' '[:lower:]')" = "mingw" ] || [ "$(uname -s | tr '[:upper:]' '[:lower:]')" = "msys" ]; then
    # Windows
    ACCESS_KEY=$(powershell -Command "[System.Convert]::ToBase64String([System.Guid]::NewGuid().ToByteArray()) -replace '[^a-zA-Z0-9]', '' -replace '=.+$', '' | Select-Object -First 12")
    SECRET_KEY=$(powershell -Command '$rng = [System.Security.Cryptography.RandomNumberGenerator]::Create(); $bytes = New-Object byte[] 32; $rng.GetBytes($bytes); [System.Convert]::ToBase64String($bytes)')
  else
    # Linux/Mac
    # Generate a random AK (12-character alphanumeric)
    ACCESS_KEY=$(openssl rand -hex 12 | tr -d '\r\n' | sed 's/[^a-zA-Z0-9]//g')

    # Generate a random SK (32-character high-strength random string)
    SECRET_KEY=$(openssl rand -base64 32 | tr -d '\r\n' | sed 's/[^a-zA-Z0-9+/=]//g')
  fi

  if [ -z "$ACCESS_KEY" ] || [ -z "$SECRET_KEY" ]; then
    echo "   ❌ ERROR Failed to generate MinIO access keys"
    return 1
  fi

  export MINIO_ACCESS_KEY=$ACCESS_KEY
  export MINIO_SECRET_KEY=$SECRET_KEY

  update_env_var "MINIO_ACCESS_KEY" "$ACCESS_KEY"
  update_env_var "MINIO_SECRET_KEY" "$SECRET_KEY"

  echo "   ✅ MinIO keys generated successfully"
}


generate_auth_keys() {
  if [ "${DEPLOYMENT_ROTATE_SECRETS:-false}" = "true" ] || [ -z "${JWT_SECRET:-}" ]; then
    export JWT_SECRET="$(openssl rand -base64 32 | tr -d '[:space:]')"
    update_env_var "JWT_SECRET" "$JWT_SECRET"
  fi
}

validate_elasticsearch_api_key() {
  local api_key="$1"
  local http_code
  [ -n "$api_key" ] || return 1
  http_code=$(docker exec nexent-elasticsearch curl -s -o /dev/null -w "%{http_code}" \
    -H "Authorization: ApiKey $api_key" \
    "http://localhost:9200/_security/_authenticate" 2>/dev/null || true)
  [ "$http_code" = "200" ]
}

generate_elasticsearch_api_key() {
  # Function to generate Elasticsearch API key
  wait_for_elasticsearch_healthy || { echo "   ❌ Elasticsearch health check failed"; return 0; }

  if [ "${DEPLOYMENT_ROTATE_SECRETS:-false}" != "true" ] \
    && [ "${DEPLOYMENT_REFRESH_ES_KEY:-false}" != "true" ] \
    && [ -n "${ELASTICSEARCH_API_KEY:-}" ]; then
    echo "🔑 Validating existing ELASTICSEARCH_API_KEY..."
    if validate_elasticsearch_api_key "$ELASTICSEARCH_API_KEY"; then
      echo "   ELASTICSEARCH_API_KEY unchanged; existing key is valid"
      return 0
    fi
    echo "   Existing ELASTICSEARCH_API_KEY is invalid; generating a replacement"
  elif [ "${DEPLOYMENT_ROTATE_SECRETS:-false}" = "true" ] || [ "${DEPLOYMENT_REFRESH_ES_KEY:-false}" = "true" ]; then
    echo "🔁 Refreshing ELASTICSEARCH_API_KEY by request..."
  fi

  # Generate API key
  deployment_run_logged printf '%s\n' 'Generating ELASTICSEARCH_API_KEY...'
  API_KEY_JSON=$(docker exec nexent-elasticsearch curl -s -u "elastic:${ELASTIC_PASSWORD:-nexent@2025}" "http://localhost:9200/_security/api_key" -H "Content-Type: application/json" -d '{"name":"my_api_key","role_descriptors":{"my_role":{"cluster":["all"],"index":[{"names":["*"],"privileges":["all"]}]}}}')

  # Extract API key and add to .env
  ELASTICSEARCH_API_KEY=$(echo "$API_KEY_JSON" | grep -o '"encoded":"[^"]*"' | awk -F'"' '{print $4}')
  if [ -n "$ELASTICSEARCH_API_KEY" ]; then
    update_env_var "ELASTICSEARCH_API_KEY" "$ELASTICSEARCH_API_KEY"
    deployment_log "Elasticsearch API key saved to deploy/env/.env."
  fi
}

generate_env_for_infrastructure() {
  # Function to generate complete environment file for infrastructure mode using generate_env.sh
  echo "🔑 Updating deploy/env/.env for infrastructure mode..."
  echo "   🚀 Running generate_env.sh..."

  # Check if generate_env.sh exists
  if [ ! -f "$SCRIPT_DIR/generate_env.sh" ]; then
      echo "   ❌ ERROR generate_env.sh not found in deploy/docker directory"
      return 1
  fi

  # Make sure the script is executable and run it
  chmod +x "$SCRIPT_DIR/generate_env.sh"

  # Export DEPLOYMENT_VERSION to ensure generate_env.sh can access it
  export DEPLOYMENT_VERSION

  if DEPLOYMENT_ROOT_ENV="$ROOT_ENV_FILE" deployment_run_logged bash "$SCRIPT_DIR/generate_env.sh"; then
      echo "   ✅ deploy/env/.env updated successfully for infrastructure mode!"
      if [ -f "$ROOT_ENV_FILE" ]; then
          set -a
          source "$ROOT_ENV_FILE"
          set +a
          echo "   ✅ Environment variables loaded from deploy/env/.env"
      else
          echo "   ⚠️  Warning: deploy/env/.env file not found after generation"
          return 1
      fi
  else
      echo "   ❌ ERROR Failed to generate environment file"
      return 1
  fi

  echo ""
  echo "--------------------------------"
  echo ""
}

get_compose_version() {
  # Function to get the version of docker compose
  if command -v docker &> /dev/null; then
      version_output=$(docker compose version 2>/dev/null)
      if [[ $version_output =~ v?([0-9]+\.[0-9]+\.[0-9]+) ]]; then
          echo "v2 ${BASH_REMATCH[1]}"
          return 0
      fi
  fi

  if command -v docker-compose &> /dev/null; then
      version_output=$(docker-compose --version 2>/dev/null)
      if [[ $version_output =~ ([0-9]+\.[0-9]+\.[0-9]+) ]]; then
          echo "v1 ${BASH_REMATCH[1]}"
          return 0
      fi
  fi

  echo "unknown"
  return 0
}

docker_monitoring_active_services() {
  printf '%s\n' otel-collector

  case "$DEPLOYMENT_MONITORING_PROVIDER" in
    phoenix)
      printf '%s\n' phoenix
      ;;
    langfuse)
      printf '%s\n' langfuse-worker langfuse-web langfuse-clickhouse langfuse-minio langfuse-redis langfuse-postgres
      ;;
  esac
}

docker_monitoring_profile_services() {
  printf '%s\n' \
    phoenix \
    langfuse-worker \
    langfuse-web \
    langfuse-clickhouse \
    langfuse-minio \
    langfuse-redis \
    langfuse-postgres
}

docker_monitoring_container_names() {
  printf '%s\n' \
    nexent-otel-collector \
    nexent-phoenix \
    nexent-langfuse-worker \
    nexent-langfuse-web \
    nexent-langfuse-clickhouse \
    nexent-langfuse-minio \
    nexent-langfuse-redis \
    nexent-langfuse-postgres
}

docker_monitoring_containers_exist() {
  command -v docker >/dev/null 2>&1 || return 1

  local container
  while IFS= read -r container; do
    [ -n "$container" ] || continue
    if docker container inspect "$container" >/dev/null 2>&1; then
      return 0
    fi
  done < <(docker_monitoring_container_names)

  return 1
}

stop_monitoring_services() {
  local all_profile_args=(--profile phoenix --profile langfuse)

  [ -f "$COMPOSE_DIR/docker-compose-monitoring.yml" ] || return 0
  docker_monitoring_containers_exist || return 0

  echo "🔭 Stopping monitoring services..."
  if ! deployment_run_compose --env-file "$ROOT_ENV_FILE" --env-file "$MONITORING_ENV_FILE" "${all_profile_args[@]}" -f "$COMPOSE_DIR/docker-compose-monitoring.yml" down --remove-orphans; then
    echo "   ❌ ERROR Failed to stop monitoring services"
    return 1
  fi
}

cleanup_stale_monitoring_services() {
  local all_profile_args=(--profile phoenix --profile langfuse)
  local active_services
  local service
  local stale_services=()

  active_services="$(docker_monitoring_active_services)"
  while IFS= read -r service; do
    [ -n "$service" ] || continue
    if ! printf '%s\n' "$active_services" | grep -Fxq "$service"; then
      stale_services+=("$service")
    fi
  done < <(docker_monitoring_profile_services)

  [ "${#stale_services[@]}" -gt 0 ] || return 0

  echo "   🧹 Removing stale monitoring provider services..."
  deployment_run_compose --env-file "$ROOT_ENV_FILE" --env-file "$MONITORING_ENV_FILE" "${all_profile_args[@]}" -f "$COMPOSE_DIR/docker-compose-monitoring.yml" stop "${stale_services[@]}" || true
  if ! deployment_run_compose --env-file "$ROOT_ENV_FILE" --env-file "$MONITORING_ENV_FILE" "${all_profile_args[@]}" -f "$COMPOSE_DIR/docker-compose-monitoring.yml" rm -f "${stale_services[@]}"; then
    echo "   ❌ ERROR Failed to remove stale monitoring services"
    return 1
  fi
}

sync_monitoring_env_vars() {
  deployment_prepare_monitoring_env docker || return 1
}

pull_mcp_image() {
  if [ "$DEPLOYMENT_IMAGE_SOURCE" = "local-latest" ] || { [ "${NEXENT_DEPLOYMENT_OFFLINE:-false}" = true ] && [ -z "${DEPLOYMENT_IMAGE_REGISTRY_PREFIX:-}" ]; }; then
    echo "🔄 Skipping MCP image pull because image source is local-latest."
    echo ""
    echo "--------------------------------"
    echo ""
    return 0
  fi

  echo "🔄 Checking MCP Docker image..."

  # Get MCP image name from environment or use default
  MCP_IMAGE_NAME=${NEXENT_MCP_DOCKER_IMAGE:-nexent/nexent-mcp:latest}
  echo "   📦 Image: ${MCP_IMAGE_NAME}"

  # Check if image already exists locally
  if docker image inspect "${MCP_IMAGE_NAME}" >/dev/null 2>&1; then
    echo "   ✅ MCP image already exists locally"
    echo "   💡 Skipping pull, using existing image"
  else
    echo "   📥 MCP image not found locally, pulling..."
    if deployment_run_visible docker pull "${MCP_IMAGE_NAME}"; then
      echo "   ✅ MCP image pulled successfully"
      echo "   💡 The image will be available when you need to start MCP services"
    else
      echo "   ⚠️  Failed to pull MCP image, but deployment continues"
      echo "   💡 You can manually pull the image later: docker pull ${MCP_IMAGE_NAME}"
    fi
  fi

  echo ""
  echo "--------------------------------"
  echo ""
}

pull_sandbox_image() {
  if [ "$DEPLOYMENT_SANDBOX_MODE" = "disabled" ]; then
    echo "🔄 Sandbox is disabled; skipping sandbox image pull."
    echo ""
    echo "--------------------------------"
    echo ""
    return 0
  fi

  if [ "$DEPLOYMENT_IMAGE_SOURCE" = "local-latest" ] || { [ "${NEXENT_DEPLOYMENT_OFFLINE:-false}" = true ] && [ -z "${DEPLOYMENT_IMAGE_REGISTRY_PREFIX:-}" ]; }; then
    echo "🔄 Skipping sandbox image pull because image source is local-latest."
    echo ""
    echo "--------------------------------"
    echo ""
    return 0
  fi

  echo "🔄 Checking sandbox Docker image..."

  SANDBOX_IMAGE_NAME=${NEXENT_SANDBOX_IMAGE:-nexent/nexent-sandbox:latest}
  echo "   📦 Image: ${SANDBOX_IMAGE_NAME}"

  if docker image inspect "${SANDBOX_IMAGE_NAME}" >/dev/null 2>&1; then
    echo "   ✅ Sandbox image already exists locally"
    echo "   💡 Skipping pull, using existing image"
  else
    echo "   📥 Sandbox image not found locally, pulling..."
    if deployment_run_visible docker pull "${SANDBOX_IMAGE_NAME}"; then
      echo "   ✅ Sandbox image pulled successfully"
      echo "   💡 The image will be available when agent sandbox runs are executed"
    else
      echo "   ⚠️  Failed to pull sandbox image, but deployment continues"
      echo "   💡 You can manually pull the image later: docker pull ${SANDBOX_IMAGE_NAME}"
    fi
  fi

  echo ""
  echo "--------------------------------"
  echo ""
}

reconcile_sandbox_container() {
  local container_name="nexent-runtime-sandbox"
  local current_image=""

  if ! docker container inspect "$container_name" >/dev/null 2>&1; then
    return 0
  fi

  current_image="$(docker container inspect --format '{{.Config.Image}}' "$container_name" 2>/dev/null || true)"
  if [ "$DEPLOYMENT_SANDBOX_MODE" != "disabled" ] && [ "$current_image" = "$NEXENT_SANDBOX_IMAGE" ]; then
    return 0
  fi

  if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
    echo "🔄 沙箱模式或镜像已变更，正在重建固定沙箱容器（工作区卷会保留）..."
  else
    echo "🔄 Sandbox mode or image changed; recreating the fixed Sandbox container (workspace volume is preserved)..."
  fi
  deployment_run_visible docker rm -f "$container_name" || {
    if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
      echo "❌ 无法移除旧的固定沙箱容器：$container_name"
    else
      echo "❌ Failed to remove the previous fixed Sandbox container: $container_name"
    fi
    return 1
  }
}

select_deployment_mode() {
  echo "🎛️  Please select deployment mode:"
  echo "   1) 🛠️  Development mode - Expose all service ports for debugging"
  echo "   2) 🏗️  Infrastructure mode - Only start infrastructure services"
  echo "   3) 🚀 Production mode - Only expose port 3000 for security"

  if [ -n "$MODE_CHOICE" ]; then
    mode_choice="$MODE_CHOICE"
    echo "👉 Using mode_choice from argument: $mode_choice"
  else
    read -p "👉 Enter your choice [1/2/3] (default: 1): " mode_choice
  fi

  # Sanitize potential Windows CR in input
  mode_choice=$(sanitize_input "$mode_choice")
  MODE_CHOICE_SAVED="$mode_choice"

  case $mode_choice in
      2|"infrastructure")
          export DEPLOYMENT_MODE="infrastructure"
          export COMPOSE_FILE_SUFFIX=".yml"
          echo "✅ Selected infrastructure mode 🏗️"
          ;;
      3|"production")
          export DEPLOYMENT_MODE="production"
          export COMPOSE_FILE_SUFFIX=".prod.yml"
          echo "✅ Selected production mode 🚀"
          ;;
      1|"development"|*)
          export DEPLOYMENT_MODE="development"
          export COMPOSE_FILE_SUFFIX=".yml"
          echo "✅ Selected development mode 🛠️"
          ;;
  esac
  echo ""

  if [ -n "$ROOT_DIR_PARAM" ]; then
  # Check if root-dir parameter is provided (highest priority)
    ROOT_DIR="$ROOT_DIR_PARAM"
    echo "   📁 Using ROOT_DIR from parameter: $ROOT_DIR"
    # Write to .env file
    if grep -q "^ROOT_DIR=" "$ROOT_ENV_FILE"; then
      # Update existing ROOT_DIR in .env
      update_env_var "ROOT_DIR" "$ROOT_DIR"
    else
      # Add new ROOT_DIR to .env
      update_env_var "ROOT_DIR" "$ROOT_DIR"
    fi
    persist_log_dir
  elif grep -q "^ROOT_DIR=" "$ROOT_ENV_FILE"; then
  # Check if ROOT_DIR already exists in .env (second priority)
    # Extract existing ROOT_DIR value from .env
    env_root_dir=$(grep "^ROOT_DIR=" "$ROOT_ENV_FILE" | cut -d'=' -f2 | sed 's/^"//;s/"$//')
    ROOT_DIR="$env_root_dir"
    echo "   📁 Use existing ROOT_DIR path: $env_root_dir"
    persist_log_dir

  else
  # Use default value and prompt user input (lowest priority)
    default_root_dir="$HOME/nexent-data"
    read -p "   📁 Enter ROOT_DIR path (default: $default_root_dir): " user_root_dir
    ROOT_DIR="${user_root_dir:-$default_root_dir}"

    update_env_var "ROOT_DIR" "$ROOT_DIR"
    persist_log_dir
  fi
  echo ""
  echo "--------------------------------"
  echo ""
}

clean() {
  export MINIO_ACCESS_KEY=
  export MINIO_SECRET_KEY=
  export DEPLOYMENT_MODE=
  export COMPOSE_FILE_SUFFIX=
  export DEPLOYMENT_VERSION=

  rm -f "$ROOT_ENV_FILE.bak" ".env.bak"
}

update_env_var() {
  # Function to update or add a key-value pair to deploy/env/.env
  local key="$1"
  local value="$2"
  deployment_update_env_var_file "$ROOT_ENV_FILE" "$key" "$value"
  if [ "${DEPLOYMENT_LAST_ENV_WRITE_CHANGED:-false}" = "true" ]; then
    deployment_run_logged printf '.env updated: %s\n' "$key"
  else
    deployment_run_logged printf '.env unchanged: %s\n' "$key"
  fi
}

create_dir_with_permission() {
  # Function to create a directory and set permissions
  local dir_path="$1"
  local permission="$2"

  # Check if parameters are provided
  if [ -z "$dir_path" ] || [ -z "$permission" ]; then
      echo "   ❌ ERROR Directory path and permission parameters are required." >&2
      return 1
  fi

  # Reused storage must retain its original ownership and access modes.
  [ ! -d "$dir_path" ] || return 0

  if ! mkdir -p -- "$dir_path"; then
      echo "   ❌ ERROR Failed to create directory $dir_path." >&2
      return 1
  fi

  if chmod "$permission" "$dir_path" 2>/dev/null; then
      echo "   📁 Directory $dir_path has been created and permissions set to $permission."
  fi
}

prepare_project_config_dir() {
  local target_dir="$ROOT_DIR/project-config"

  if ! mkdir -p "$target_dir" || ! chmod 775 "$target_dir"; then
    echo "   ❌ ERROR Failed to prepare project configuration directory $target_dir." >&2
    return 1
  fi
  echo "   📁 Directory $target_dir has been created and permissions set to 775."
}

prepare_agent_workspace() {
  local workspace="$ROOT_DIR/agent-workspace"
  mkdir -p -- "$workspace" || return 1

  # The sandbox user needs to traverse the bind root to reach its run directory.
  [ -n "$(find -H "$workspace" -maxdepth 0 -perm -111 -print)" ] || chmod -- a+x "$workspace"
}

prepare_directory_and_data() {
  # Initialize the sql script permission
  chmod 644 "$SQL_DIR/init.sql" || return 1

  echo "🔧 Creating directory with permission..."
  create_dir_with_permission "$ROOT_DIR/elasticsearch" 775
  create_dir_with_permission "$ROOT_DIR/postgresql" 775
  create_dir_with_permission "$ROOT_DIR/minio/data" 775
  create_dir_with_permission "$ROOT_DIR/redis" 775
  create_dir_with_permission "$ROOT_DIR/memory-provider-plugins" 775
  prepare_agent_workspace || return 1
  create_dir_with_permission "$ROOT_DIR/official-agents" 775 || return 1
  create_dir_with_permission "$ROOT_DIR/official-skills-zip" 775 || return 1
  prepare_project_config_dir || return 1

  # A retained Supabase cluster must keep its original files and permissions.
  if [ -z "${NEXENT_UPGRADE_DIR:-}" ] && [ ! -d "$ROOT_DIR/volumes" ]; then
    cp -rn "$DOCKER_ASSETS_DIR/volumes" "$ROOT_DIR"
    chmod -R 775 "$ROOT_DIR/volumes"
    echo "   📁 Directory $ROOT_DIR/volumes has been created and permissions set to 775."
  fi

  # Copy maintenance scripts for container access
  cp -rn "$DOCKER_ASSETS_DIR/scripts" "$ROOT_DIR"
  chmod 644 "$ROOT_DIR/scripts/"*.py
  echo "   📁 update scripts copied to $ROOT_DIR"

  if [ -z "${NEXENT_UPGRADE_DIR:-}" ]; then
    refresh_official_skills || return 1
  fi

  echo ""
  echo "--------------------------------"
  echo ""
}

refresh_official_skills() {
  # Refresh bundled official skills while preserving additional target files.
  if [ -d "$DOCKER_ASSETS_DIR/official-skills-zip" ]; then
    mkdir -p "$ROOT_DIR/official-skills-zip" || return 1
    cp -rf "$DOCKER_ASSETS_DIR/official-skills-zip/." "$ROOT_DIR/official-skills-zip/" || return 1
    chmod -R 775 "$ROOT_DIR/official-skills-zip" || return 1
    echo "   📦 Official skills refreshed at $ROOT_DIR/official-skills-zip"
  else
    [ -z "${NEXENT_UPGRADE_DIR:-}" ] || return 1
    echo "   ⚠️ official-skills-zip directory not found, skipping skills copy"
  fi
}

cleanup_legacy_sql_migrations() {
  local ids id state
  # The old Compose service is now an orphan. Never remove unrelated services or volumes.
  ids="$(docker ps -aq --no-trunc \
    --filter label=com.docker.compose.project=nexent \
    --filter label=com.docker.compose.service=nexent-sql-migrate)" || return 1
  while IFS= read -r id; do
    [ -n "$id" ] || continue
    state="$(docker inspect --type container --format '{{.State.Status}}:{{.State.ExitCode}}' "$id")" || return 1
    case "$state" in
      exited:0)
        deployment_run_logged docker rm "$id" || return 1
        ;;
      exited:*)
        deployment_warn "Keeping failed SQL migration container ($state). Check docker logs $id."
        ;;
      *)
        deployment_error "Previous SQL migration container $id is not finished ($state). Check it before retrying."
        return 1
        ;;
    esac
  done <<< "$ids"
}

retire_legacy_northbound_container() {
  # Remove only this project's old service; preserve images and volumes.
  local legacy_identity
  legacy_identity="$(docker inspect --format '{{ index .Config.Labels "com.docker.compose.project" }}/{{ index .Config.Labels "com.docker.compose.service" }}' nexent-northbound 2>/dev/null)" || return 0
  if [ "$legacy_identity" != "nexent/nexent-northbound" ]; then
    echo "ERROR: nexent-northbound is not the expected legacy Compose service; inspect it before upgrading."
    return 1
  fi
  deployment_run_visible docker update --restart=no nexent-northbound || return 1
  deployment_run_visible docker stop -t 30 nexent-northbound || return 1
  deployment_run_visible docker rm nexent-northbound || return 1
}

prepare_core_service_deployment() {
  local service image
  local prepared_images=" "
  local management_url="${MANAGEMENT_AGENTOS_URL:-}"
  if [ "${management_url%/}" = "http://nexent-config:5010" ]; then
    management_url="http://nexent-management:5010"
    deployment_update_env_var_file "$ROOT_ENV_FILE" MANAGEMENT_AGENTOS_URL "$management_url" || return 1
    export MANAGEMENT_AGENTOS_URL="$management_url"
  fi
  if ! deployment_run_compose --env-file "$ROOT_ENV_FILE" -p nexent -f "$COMPOSE_DIR/docker-compose${COMPOSE_FILE_SUFFIX}" config --quiet; then
    echo "Error: invalid Compose configuration; existing business services remain running." >&2
    return 1
  fi

  for service in "$@"; do
    case "$service" in
      nexent-management|nexent-mcp) image="${NEXENT_MANAGEMENT_IMAGE:-}" ;;
      nexent-runtime) image="${NEXENT_RUNTIME_IMAGE:-}" ;;
      nexent-ops) image="${NEXENT_OPS_IMAGE:-}" ;;
      nexent-gateway) image="${NEXENT_GATEWAY_IMAGE:-}" ;;
      nexent-web) image="${NEXENT_WEB_IMAGE:-}" ;;
      *) image="${NEXENT_IMAGE:-}" ;;
    esac
    if [ -z "$image" ]; then
      echo "Error: no image configured for $service." >&2
      return 1
    fi
    case "$prepared_images" in *" $image "*) continue ;; esac
    if ! docker image inspect "$image" >/dev/null 2>&1; then
      if [ "${DEPLOYMENT_IMAGE_SOURCE:-}" = "local-latest" ] || { [ "${NEXENT_DEPLOYMENT_OFFLINE:-false}" = true ] && [ -z "${DEPLOYMENT_IMAGE_REGISTRY_PREFIX:-}" ]; }; then
        echo "Error: local image $image is missing; build it before deploying." >&2
        return 1
      fi
      deployment_run_visible docker pull "$image" || return 1
    fi
    prepared_images="$prepared_images$image "
  done
}

stop_legacy_workbench_writers() {
  local matches container_id capability state
  local writers=()
  # Before shared Workbench, Config created tenant drafts from Agent and tenant requests.
  matches="$(docker ps -q \
    --filter "label=com.docker.compose.project=nexent" \
    --filter "name=^/nexent-(management|config)$")" || return 1
  while IFS= read -r container_id; do
    [ -n "$container_id" ] || continue
    if ! capability="$(docker exec "$container_id" sh -c '
      if [ -r /opt/backend/management/services/agent/system/initialize.py ] &&
         [ -r /opt/backend/management/services/agent/system/release.py ]; then
        printf shared
      else
        printf legacy
      fi')"; then
      echo "Error: could not inspect the running Config service; migration will not run." >&2
      return 1
    fi
    case "$capability" in
      shared) ;;
      legacy) writers+=("$container_id") ;;
      *) echo "Error: unexpected Config capability; migration will not run." >&2; return 1 ;;
    esac
  done <<< "$matches"
  [ "${#writers[@]}" -gt 0 ] || return 0

  # Use the planned Config service's connection settings without its migration entrypoint.
  if ! state="$(
    ${docker_compose_command} --env-file "$ROOT_ENV_FILE" -p nexent -f "$COMPOSE_DIR/docker-compose${COMPOSE_FILE_SUFFIX}" \
      run --rm --no-deps -T --entrypoint sh nexent-management -ec '
        PGPASSWORD="${NEXENT_POSTGRES_PASSWORD:-${POSTGRES_PASSWORD:-}}" PGCONNECT_TIMEOUT=5 \
          exec psql -XqAt -v ON_ERROR_STOP=1 -h "${POSTGRES_HOST:-nexent-postgresql}" \
            -p "${POSTGRES_PORT:-5432}" -U "${POSTGRES_USER:-root}" -d "${POSTGRES_DB:-nexent}"
      ' < "$SCRIPT_DIR/../sql/tools/check_shared_workbench.sql"
  )"; then
    echo "Error: could not check shared Workbench migration state." >&2
    return 1
  fi
  case "$state" in
    complete) return 0 ;;
    pending) ;;
    *) echo "Error: unexpected shared Workbench migration state." >&2; return 1 ;;
  esac
  echo "Stopping legacy Config writers for the pending shared Workbench migration..."
  if ! deployment_run_visible docker stop -t 60 "${writers[@]}"; then
    echo "Error: legacy Config writers could not be stopped; migration will not run." >&2
    return 1
  fi
}

retire_data_process_service() {
  # Compose up leaves orphaned workers running against shared storage.
  local matches container
  matches="$(docker ps -aq \
    --filter "label=com.docker.compose.project=nexent" \
    --filter "label=com.docker.compose.service=nexent-data-process")" || return 1
  while IFS= read -r container; do
    [ -n "$container" ] || continue
    docker stop -t 30 "$container" >/dev/null || return 1
    docker rm "$container" >/dev/null || return 1
  done <<< "$matches"
}

retire_renamed_management_service() {
  # A container from the old Compose service can already own the new name.
  local matches container
  matches="$(docker ps -a --format '{{.Names}}' \
    --filter "label=com.docker.compose.project=nexent" \
    --filter "label=com.docker.compose.service=nexent-config")" || return 1
  while IFS= read -r container; do
    case "$container" in
      nexent-config|nexent-management)
        docker stop -t 30 "$container" >/dev/null || return 1
        docker rm "$container" >/dev/null || return 1
        ;;
    esac
  done <<< "$matches"
}

publish_shared_workbench() {
  # A completed legacy import has already applied the ordered SQL plan. Workbench setup still runs.
  case " $DEPLOYMENT_SELECTED_DOCKER_SERVICES " in
    *" nexent-management "*) ;;
    *) return 0 ;;
  esac

  deployment_log "Applying database migrations and publishing shared Workbench..."
  # Keep the attached container's SQL and Python output in the deployment log.
  # Keep container paths literal in Git Bash while retaining host-path conversion.
  if ! MSYS2_ARG_CONV_EXCL="${MSYS2_ARG_CONV_EXCL:+$MSYS2_ARG_CONV_EXCL;}/opt/" \
    deployment_run_logged ${docker_compose_command} --env-file "$ROOT_ENV_FILE" -p nexent -f "$COMPOSE_DIR/docker-compose${COMPOSE_FILE_SUFFIX}" \
    run --rm --no-deps --workdir /opt/backend -T \
    --env NEXENT_SQL_STARTUP_MODE=migrate \
    --env NEXENT_SQL_SKIP_IF_CURRENT=true \
    --entrypoint /opt/nexent/scripts/start-backend.sh nexent-management \
    sh -c 'python -m management.services.agent.system.initialize && python -m management.services.agent.system.release'; then
    deployment_error "Shared Workbench initialization or publication failed."
    return 1
  fi
}

docker_upgrade_ready() {
  local service state
  for service in "$@"; do
    state=$(docker inspect --format '{{if .State.Running}}{{if .State.Health}}{{.State.Health.Status}}{{else}}running{{end}}{{else}}stopped{{end}}' "$service") || return 1
    case "$state" in healthy|running) ;; *) return 1 ;; esac
    case "$service" in
      nexent-postgresql)
        docker exec "$service" sh -ec 'pg_isready -q -U "$POSTGRES_USER" -d "$POSTGRES_DB"' || return 1 ;;
      nexent-minio)
        docker exec "${UPGRADE_MANAGEMENT_CONTAINER:-nexent-management}" curl --noproxy '*' -fsS --max-time 3 http://nexent-minio:9000/minio/health/ready || return 1 ;;
      nexent-runtime)
        docker exec "$service" curl --noproxy '*' -fsS --max-time 3 http://127.0.0.1:5014/health/ready || return 1 ;;
      nexent-mcp)
        docker exec "$service" python -c 'import socket; socket.create_connection(("127.0.0.1", 5011), 3).close()' || return 1 ;;
    esac
  done
}

wait_for_upgrade_containers() {
  local deadline=$((SECONDS + 600))
  until docker_upgrade_ready "$@" >/dev/null 2>&1; do
    if [ "$SECONDS" -ge "$deadline" ]; then
      deployment_error "Timed out waiting for upgraded containers: $*"
      return 1
    fi
    sleep 2
  done
}

bootstrap_docker_upgrade() {
  refresh_official_skills || return 1
  publish_shared_workbench || return 1
}

activate_docker_upgrade() {
  reconcile_sandbox_container || return 1
  deploy_monitoring || return 1
  deploy_core_services || return 1
}

deploy_core_services() {
  # Function to deploy core services
  local core_services=()
  local service
  for service in $DEPLOYMENT_SELECTED_DOCKER_SERVICES; do
    case "$service" in
      nexent-management|nexent-runtime|nexent-mcp|nexent-gateway|nexent-web|nexent-ops)
        core_services+=("$service")
        ;;
    esac
  done

  if [ ${#core_services[@]} -eq 0 ]; then
    echo "👀 No core services selected, skipping core service startup."
    return 0
  fi

  if [ "${1:-}" = --preflight ]; then
    prepare_core_service_deployment "${core_services[@]}" || return 1
    return 0
  fi
  if [ -z "${NEXENT_UPGRADE_DIR:-}" ]; then
    prepare_core_service_deployment "${core_services[@]}" || return 1
    case " ${core_services[*]} " in
      *" nexent-management "*) stop_legacy_workbench_writers || return 1 ;;
    esac
  fi
  case " $DEPLOYMENT_SELECTED_DOCKER_SERVICES " in
    *" nexent-management "*|*" nexent-runtime "*) retire_data_process_service || return 1 ;;
  esac
  if [ -z "${NEXENT_UPGRADE_DIR:-}" ]; then
    publish_shared_workbench || return 1
  fi
  case " ${core_services[*]} " in
    *" nexent-management "*) retire_renamed_management_service || return 1 ;;
  esac

  deployment_log "Starting core services: ${core_services[*]}"
  if [[ " ${core_services[*]} " == *" nexent-gateway "* ]]; then
    # Validate required secrets and the full composition before retiring a live entry.
    if ! deployment_run_compose --env-file "$ROOT_ENV_FILE" -p nexent -f "$COMPOSE_DIR/docker-compose${COMPOSE_FILE_SUFFIX}" config --quiet; then
      echo "ERROR: Invalid Gateway deployment configuration; the legacy container was left unchanged."
      return 1
    fi
    retire_legacy_northbound_container || return 1
  fi
  if ! deployment_run_compose --env-file "$ROOT_ENV_FILE" -p nexent -f "$COMPOSE_DIR/docker-compose${COMPOSE_FILE_SUFFIX}" up -d "${core_services[@]}"; then
    echo "   ❌ ERROR Failed to start core services"
    return 1
  fi
  if [[ " ${core_services[*]} " == *" nexent-web "* ]]; then
    verify_web_activation || return 1
  fi
  if [ -n "${NEXENT_UPGRADE_DIR:-}" ]; then
    wait_for_upgrade_containers "${core_services[@]}" || return 1
  fi
}

verify_web_activation() {
  local scheme=http attempt
  [ "${DEPLOYMENT_HTTPS_MODE:-disabled}" = disabled ] || scheme=https
  for ((attempt=0; attempt<30; attempt++)); do
    if docker exec nexent-web curl --noproxy '*' -kfSs --max-time 2 "$scheme://127.0.0.1:3000/healthz" >/dev/null 2>&1; then
      return 0
    fi
    sleep 1
  done
  deployment_error "Web failed its $scheme readiness probe on port 3000. Check the Web container logs, correct the cause and run the deployment again."
  return 1
}

deploy_infrastructure() {
  # Start infrastructure services (basic services only)
  deployment_log "Starting infrastructure services..."
  INFRA_SERVICES=""

  if deployment_csv_contains "$DEPLOYMENT_COMPONENTS" "infrastructure"; then
    INFRA_SERVICES="nexent-elasticsearch nexent-postgresql nexent-minio redis"
  fi

  # Add openssh-server if Terminal tool container is enabled
  if deployment_csv_contains "$DEPLOYMENT_COMPONENTS" "terminal"; then
    INFRA_SERVICES="$INFRA_SERVICES nexent-openssh-server"
    echo "🔧 Terminal tool container enabled - openssh-server will be included in infrastructure"
  fi

  if [ -n "$INFRA_SERVICES" ]; then
    if [ "${NEXENT_DEPLOYMENT_OFFLINE:-false}" = true ] && [ -z "${DEPLOYMENT_IMAGE_REGISTRY_PREFIX:-}" ]; then
      local service image
      for service in $INFRA_SERVICES; do
        case "$service" in
          nexent-elasticsearch) image="$ELASTICSEARCH_IMAGE" ;;
          nexent-postgresql) image="$POSTGRESQL_IMAGE" ;;
          nexent-minio) image="$MINIO_IMAGE" ;;
          redis) image="$REDIS_IMAGE" ;;
          nexent-openssh-server) image="$OPENSSH_SERVER_IMAGE" ;;
        esac
        docker image inspect "$image" >/dev/null 2>&1 || { deployment_error "Load offline image $image before starting $service"; return 1; }
      done
    fi
    if ! deployment_run_compose --env-file "$ROOT_ENV_FILE" -p nexent -f "$COMPOSE_DIR/docker-compose${COMPOSE_FILE_SUFFIX}" up -d $INFRA_SERVICES; then
      echo "   ❌ ERROR Failed to start infrastructure services"
      return 1
    fi
  else
    echo "🔧 No infrastructure services selected, skipping infrastructure startup."
  fi

  if deployment_csv_contains "$DEPLOYMENT_COMPONENTS" "terminal"; then
    echo "🔧 Terminal tool container (openssh-server) is now available for AI agents"
  fi


  echo "   ✅ Infrastructure services started successfully"
}

deploy_monitoring() {
  if ! deployment_csv_contains "$DEPLOYMENT_COMPONENTS" "monitoring"; then
    stop_monitoring_services || return 1
    return 0
  fi

  if [ ! -f "$COMPOSE_DIR/docker-compose-monitoring.yml" ]; then
    echo "   ❌ ERROR Monitoring compose file not found: $COMPOSE_DIR/docker-compose-monitoring.yml"
    return 1
  fi

  if [ "$DEPLOYMENT_MONITORING_PROVIDER" = "langsmith" ] && [ -z "${LANGSMITH_API_KEY:-}" ]; then
    echo "   ❌ ERROR LANGSMITH_API_KEY is required when --monitoring-provider langsmith is selected"
    return 1
  fi

  local profile_args=()
  case "$DEPLOYMENT_MONITORING_PROVIDER" in
    phoenix|langfuse)
      profile_args+=(--profile "$DEPLOYMENT_MONITORING_PROVIDER")
      ;;
  esac

  deployment_log "Starting monitoring services..."
  cleanup_stale_monitoring_services || return 1
  if ! deployment_run_compose --env-file "$ROOT_ENV_FILE" --env-file "$MONITORING_ENV_FILE" "${profile_args[@]}" -f "$COMPOSE_DIR/docker-compose-monitoring.yml" up -d; then
    echo "   ❌ ERROR Failed to start monitoring services"
    return 1
  fi
}

resolve_docker_root_dir() {
  local path="$1" base_dir="$2"
  [ -n "$path" ] || return 1
  [ "$path" != "-" ] || path="./-"
  (
    unset CDPATH
    cd -- "$base_dir" && mkdir -p -- "$path" && cd -P -- "$path" || exit 1
    if is_windows_env; then
      pwd -W
    else
      pwd -P
    fi
  )
}

configure_root_dir_from_env() {
  local root_dir root_dir_base="$DOCKER_DEPLOY_CALLER_DIR"
  if [ -n "$ROOT_DIR_PARAM" ]; then
    root_dir="$ROOT_DIR_PARAM"
    echo "   📁 Using ROOT_DIR from parameter: $root_dir"
  elif root_dir="$(deployment_get_env_var_file "$ROOT_ENV_FILE" ROOT_DIR)"; then
    # Preserve the host location of bind mounts from an existing relative value.
    root_dir_base="$COMPOSE_DIR"
    echo "   📁 Use existing ROOT_DIR path: $root_dir"
  else
    local default_root_dir="$HOME/nexent-data"
    if deployment_should_prompt_root_dir && [ -t 0 ]; then
      local user_root_dir
      IFS= read -r -p "   📁 Enter ROOT_DIR path (default: $default_root_dir): " user_root_dir
      root_dir="${user_root_dir:-$default_root_dir}"
      # A location entered here was unknown during the wrapper's initial checks.
      if [ -n "$user_root_dir" ]; then
        source "$DEPLOY_ROOT/common/upgrade.sh" || return 1
        (cd -- "$root_dir_base" && upgrade_check_directory "$root_dir") || return 1
      fi
    else
      root_dir="$default_root_dir"
    fi
  fi
  ROOT_DIR="$(resolve_docker_root_dir "$root_dir" "$root_dir_base")" || return 1
  update_env_var "ROOT_DIR" "$ROOT_DIR" || return 1
  persist_log_dir || return 1
  prepare_log_dir_on_host || return 1
  export ROOT_DIR
  echo ""
  echo "--------------------------------"
  echo ""
}

apply_deployment_common_config() {
  deployment_prepare_config "${ORIGINAL_ARGS[@]}" || return 1

  export DEPLOYMENT_VERSION="${DEPLOYMENT_VERSION:-full}"
  update_env_var "DEPLOYMENT_VERSION" "$DEPLOYMENT_VERSION"

  if [ "$DEPLOYMENT_PORT_POLICY" = "production" ]; then
    export DEPLOYMENT_MODE="production"
    export COMPOSE_FILE_SUFFIX=".prod.yml"
  elif [ "$DEPLOYMENT_COMPONENTS" = "infrastructure" ]; then
    export DEPLOYMENT_MODE="infrastructure"
    export COMPOSE_FILE_SUFFIX=".yml"
  else
    export DEPLOYMENT_MODE="development"
    export COMPOSE_FILE_SUFFIX=".yml"
  fi

  if deployment_csv_contains "$DEPLOYMENT_COMPONENTS" "terminal"; then
    ENABLE_TERMINAL_SAVED="Y"
    export ENABLE_TERMINAL_TOOL_CONTAINER="true"
    export COMPOSE_PROFILES="${COMPOSE_PROFILES:+$COMPOSE_PROFILES,}terminal"
  else
    ENABLE_TERMINAL_SAVED="N"
    export ENABLE_TERMINAL_TOOL_CONTAINER="false"
  fi

  export APP_VERSION="$DEPLOYMENT_APP_VERSION"
  case "$DEPLOYMENT_REGISTRY_PROFILE" in
    mainland)
      IS_MAINLAND_SAVED="Y"
      source "$DEPLOY_ROOT/env/image-source.mainland.env"
      ;;
    general|local-latest)
      IS_MAINLAND_SAVED="N"
      source "$DEPLOY_ROOT/env/image-source.general.env"
      ;;
  esac

  deployment_apply_image_source
  deployment_render_docker_env "$SCRIPT_DIR/.env.generated"
  set -a
  source "$SCRIPT_DIR/.env.generated"
  set +a
  sync_monitoring_env_vars
  deployment_print_summary docker
}

select_deployment_version() {
  # Function to select deployment version
  echo "🚀 Please select deployment version:"
  echo "   1) ⚡️  Speed version - Lightweight deployment with essential features"
  echo "   2) 🎯  Full version - Full-featured deployment with all capabilities"
  if [ -n "$VERSION_CHOICE" ]; then
    version_choice="$VERSION_CHOICE"
    echo "👉 Using version_choice from argument: $version_choice"
  else
    read -p "👉 Enter your choice [1/2] (default: 1): " version_choice
  fi

  # Sanitize potential Windows CR in input
  version_choice=$(sanitize_input "$version_choice")
  VERSION_CHOICE_SAVED="${version_choice}"
  case $version_choice in
      2|"full")
          export DEPLOYMENT_VERSION="full"
          echo "✅ Selected complete version 🎯"
          ;;
      1|"speed"|*)
          export DEPLOYMENT_VERSION="speed"
          echo "✅ Selected speed version ⚡️"
          ;;
  esac

  update_env_var "DEPLOYMENT_VERSION" "$DEPLOYMENT_VERSION"

  echo ""
  echo "--------------------------------"
  echo ""
}

setup_package_install_script() {
  # Function to setup package installation script
  echo "📝 Setting up package installation script..."
  mkdir -p "openssh-server/config/custom-cont-init.d"

  # Copy the fixed installation script
  if [ -f "$SCRIPT_DIR/openssh-install-script.sh" ]; then
      cp "$SCRIPT_DIR/openssh-install-script.sh" "openssh-server/config/custom-cont-init.d/openssh-start-script"
      chmod +x "openssh-server/config/custom-cont-init.d/openssh-start-script"
      echo "   ✅ Package installation script created/updated"
  else
      echo "   ❌ ERROR openssh-install-script.sh not found"
      return 1
  fi
}

wait_for_elasticsearch_healthy() {
  # Function to wait for Elasticsearch to become healthy
  local retries=0
  local max_retries=${1:-60}  # Default 10 minutes, can be overridden
  while ! ${docker_compose_command} --env-file "$ROOT_ENV_FILE" -p nexent -f "$COMPOSE_DIR/docker-compose${COMPOSE_FILE_SUFFIX}" ps nexent-elasticsearch | grep -q "healthy" && [ $retries -lt $max_retries ]; do
      deployment_run_logged printf 'Waiting for Elasticsearch (attempt %s/%s)\n' "$((retries + 1))" "$max_retries"
      sleep 10
      retries=$((retries + 1))
  done

  if [ $retries -eq $max_retries ]; then
      deployment_warn "Elasticsearch did not become healthy within the expected time."
      return 0
  else
      deployment_run_logged printf '%s\n' 'Elasticsearch is healthy.'
      return 0
  fi
}


select_terminal_tool() {
    # Function to ask if user wants to create Terminal tool container
    echo "🔧 Terminal Tool Container Setup:"
    echo "    Terminal tool allows AI agents to execute shell commands via SSH."
    echo "    This will create an openssh-server container for secure command execution."
    if [ -n "$ENABLE_TERMINAL" ]; then
        enable_terminal="$ENABLE_TERMINAL"
    else
        read -p "👉 Do you want to create Terminal tool container? [Y/N] (default: N): " enable_terminal
    fi

    # Sanitize potential Windows CR in input
    enable_terminal=$(sanitize_input "$enable_terminal")

    if [[ "$enable_terminal" =~ ^[Yy]$ ]]; then
        ENABLE_TERMINAL_SAVED="Y"
        export ENABLE_TERMINAL_TOOL_CONTAINER="true"
        export COMPOSE_PROFILES="${COMPOSE_PROFILES:+$COMPOSE_PROFILES,}terminal"
        echo "✅ Terminal tool container will be created 🔧"
        echo "   🔧 Creating openssh-server container for secure command execution"

        # Ask user to specify directory mapping for container
        default_terminal_dir="/opt/terminal"
        echo "   📁 Terminal container directory mapping:"
        echo "      • Container path: /opt/terminal (fixed)"
        echo "      • Host path: You can specify any directory on your host machine"
        echo "      • Default host path: /opt/terminal (recommended)"
        echo ""
        read -p "   📁 Enter host directory to mount to container (default: /opt/terminal): " terminal_mount_dir
        terminal_mount_dir=$(sanitize_input "$terminal_mount_dir")
        TERMINAL_MOUNT_DIR="${terminal_mount_dir:-$default_terminal_dir}"
        TERMINAL_MOUNT_DIR_SAVED="$TERMINAL_MOUNT_DIR"

        # Save to environment variables
        export TERMINAL_MOUNT_DIR
        update_env_var "TERMINAL_MOUNT_DIR" "$TERMINAL_MOUNT_DIR"

        echo "   📁 Terminal mount configuration:"
        echo "      • Host: $TERMINAL_MOUNT_DIR"
        echo "      • Container: /opt/terminal"
        echo "      • This directory will be created if it doesn't exist"
        echo ""

        # Setup SSH credentials for Terminal tool container
        echo "🔐 Setting up SSH credentials for Terminal tool container..."

        # Check if SSH credentials are already set
        if [ -n "$SSH_USERNAME" ] && [ -n "$SSH_PASSWORD" ]; then
            echo "🚧 SSH credentials already configured, skipping setup..."
            echo "👤 Username: $SSH_USERNAME"
            echo "🔑 Password: [HIDDEN]"
        else
            # Prompt for SSH credentials
            echo "Please enter SSH credentials for Terminal tool container:"
            echo ""

            # Get SSH username
            if [ -z "$SSH_USERNAME" ]; then
                read -p "SSH Username (default: root): " input_username
                SSH_USERNAME=${input_username:-root}
            fi

            # Get SSH password
            if [ -z "$SSH_PASSWORD" ]; then
                echo "SSH Password (will be hidden): "
                read -s input_password
                echo ""
                if [ -z "$input_password" ]; then
                    echo "❌ SSH password cannot be empty"
                    return 1
                fi
                SSH_PASSWORD="$input_password"
            fi

            # Validate credentials
            if [ -z "$SSH_USERNAME" ] || [ -z "$SSH_PASSWORD" ]; then
                echo "❌ Both username and password are required"
                return 1
            fi

            # Export environment variables
            export SSH_USERNAME
            export SSH_PASSWORD

            # Add to .env file
            update_env_var "SSH_USERNAME" "$SSH_USERNAME"
            update_env_var "SSH_PASSWORD" "$SSH_PASSWORD"

            echo "   ✅ SSH credentials configured successfully!"
            echo "      👤 Username: $SSH_USERNAME"
            echo "      🔑 Password: [HIDDEN]"
            echo "      ⚙️  Authentication: Password-based"
        fi
        echo ""
    else
        ENABLE_TERMINAL_SAVED="N"
        export ENABLE_TERMINAL_TOOL_CONTAINER="false"
        echo "🚫 Terminal tool container disabled"
    fi
    echo ""
    echo "--------------------------------"
    echo ""
}

check_super_admin_user_exists() {
  deployment_run_logged docker exec nexent-management python -m deploy.common.bootstrap.account bootstrap-su --check >/dev/null
}

prompt_super_admin_password() {
  # Prompt user to enter password for super admin user with confirmation
  # Note: All prompts go to stderr, only password is returned via stdout
  local password=""
  local password_confirm=""
  local max_attempts=3
  local attempts=0

  echo "" >&2
  echo "🔐 Super Admin User Password Setup" >&2
  echo "   Email: suadmin@nexent.com" >&2
  echo "   Requirement: $(deployment_password_validation_message)" >&2
  echo "" >&2

  while [ $attempts -lt $max_attempts ]; do
    # First password input
    echo "   🔐 Please enter password for super admin user:" >&2
    read -s password
    echo "" >&2

    # Check if password is empty
    if [ -z "$password" ]; then
      echo "   ❌ Password cannot be empty. Please try again." >&2
      attempts=$((attempts + 1))
      continue
    fi

    if ! deployment_validate_password "$password"; then
      echo "   ❌ $(deployment_password_validation_message)" >&2
      attempts=$((attempts + 1))
      continue
    fi

    # Confirm password input
    echo "   🔐 Please confirm the password:" >&2
    read -s password_confirm
    echo "" >&2

    # Check if passwords match
    if [ "$password" != "$password_confirm" ]; then
      echo "   ❌ Passwords do not match. Please try again." >&2
      attempts=$((attempts + 1))
      continue
    fi

    # Passwords match, return the password via stdout
    echo "$password"
    return 0
  done

  # Max attempts reached
  echo "   ❌ Maximum attempts reached. Failed to set password." >&2
  return 1
}

create_default_super_admin_user() {
  # Call the dedicated script for creating super admin user
  local script_path="$SCRIPT_DIR/create-su.sh"
  local email="suadmin@nexent.com"

  if [ ! -f "$script_path" ]; then
    echo "   ❌ ERROR create-su.sh not found at $script_path"
    return 1
  fi

  # Make sure the script is executable
  chmod +x "$script_path"

  # Export the database configuration before either the create or repair path.
  export POSTGRES_USER
  export POSTGRES_DB
  export DEPLOYMENT_VERSION
  export DEPLOYMENT_MODE

  # Check if super admin user already exists
  echo ""
  echo "🔍 Checking if super admin user exists..."
  local check_result
  check_super_admin_user_exists
  check_result=$?

  if [ $check_result -eq 0 ]; then
    echo "   ✅ Super admin user (${email}) already exists."
    echo "   🔧 Ensuring the tenant relationship exists."
    if bash "$script_path"; then
      return 0
    fi
    return 1
  elif [ $check_result -eq 3 ]; then
    echo "   ℹ️  Super admin user (${email}) does not exist. Proceeding with creation..."
  else
    echo "   Super administrator check failed. Inspect the command output above before retrying."
    return 1
  fi

  local password
  local display_password="true"
  if deployment_should_prompt_super_admin_password; then
    password="$(prompt_super_admin_password)" || {
      echo "   ❌ Failed to get password from user."
      return 1
    }
    display_password="false"
  else
    password="$(deployment_super_admin_password)"
  fi

  # Execute the script with password as argument
  if bash "$script_path" "$password" "$display_password"; then
    unset password
    return 0
  else
    unset password
    return 1
  fi
}

choose_image_env() {
  if [ -n "$IS_MAINLAND" ]; then
    is_mainland="$IS_MAINLAND"
    echo "🌏 Using is_mainland from argument: $is_mainland"
  else
    read -p "🌏 Is your server network located in mainland China? [Y/N] (default N): " is_mainland
  fi

  # Sanitize potential Windows CR in input
  is_mainland=$(sanitize_input "$is_mainland")
  if [[ "$is_mainland" =~ ^[Yy]$ ]]; then
    IS_MAINLAND_SAVED="Y"
    echo "🌐 Detected mainland China network, using image-source.mainland.env for image sources."
    source "$DEPLOY_ROOT/env/image-source.mainland.env"
  else
    IS_MAINLAND_SAVED="N"
    echo "🌐 Using general image sources from image-source.general.env."
    source "$DEPLOY_ROOT/env/image-source.general.env"
  fi

  echo ""
  echo "--------------------------------"
  echo ""
}

main_deploy() {
  # Main deployment function
  if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
    echo "🚀 Nexent 部署脚本 🚀"
  else
    echo "🚀 Nexent Deployment Script 🚀"
  fi
  echo ""
  echo "--------------------------------"
  echo ""

  APP_VERSION="$(get_app_version)"
  if [ -z "$APP_VERSION" ]; then
    if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
      echo "❌ 获取应用版本失败，请检查 VERSION 或 backend/contracts/constants/environment.py"
    else
      echo "❌ Failed to get app version, please check VERSION or backend/contracts/constants/environment.py"
    fi
    exit 1
  fi
  if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
    deployment_log "应用版本：$APP_VERSION"
  else
    deployment_log "Application version: $APP_VERSION"
  fi

  # Select deployment components, port policy, image source, and Sandbox mode via shared config.
  apply_deployment_common_config || {
    if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
      echo "❌ 部署配置失败"
    else
      echo "❌ Deployment configuration failed"
    fi
    exit 1
  }

  if [ -z "${NEXENT_UPGRADE_DIR:-}" ]; then
    deployment_persist_local_config
  elif ! deployment_csv_contains "$DEPLOYMENT_COMPONENTS" application; then
    deployment_error "Upgrading an existing deployment requires the application component."
    exit 1
  fi

  # Check only the ports published by the selected deployment configuration.
  check_deployment_ports

  configure_root_dir_from_env || {
    if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
      echo "❌ ROOT_DIR 配置失败"
    else
      echo "❌ ROOT_DIR configuration failed"
    fi
    exit 1
  }

  if deployment_csv_contains "$DEPLOYMENT_COMPONENTS" application; then
    cleanup_legacy_sql_migrations || exit 1
  fi

  if [ -n "${NEXENT_UPGRADE_DIR:-}" ]; then
    compgen -G "$DOCKER_ASSETS_DIR/official-skills-zip/*.zip" >/dev/null || {
      deployment_error "Missing official Skills archives."
      exit 1
    }
    # Compose requires the Gateway JWT during configuration validation.
    generate_auth_keys || exit 1
    deploy_core_services --preflight || exit 1
    upgrade_backup docker || exit 1
  fi

  # Set NEXENT_MCP_DOCKER_IMAGE in .env file
  if [ -n "${NEXENT_MCP_DOCKER_IMAGE:-}" ]; then
    update_env_var "NEXENT_MCP_DOCKER_IMAGE" "${NEXENT_MCP_DOCKER_IMAGE}"
  else
    deployment_run_logged printf '%s\n' 'NEXENT_MCP_DOCKER_IMAGE is unset. Using the default image.'
  fi

  # Set NEXENT_SANDBOX_DOCKER_IMAGE in .env file
  if [ -n "${NEXENT_SANDBOX_IMAGE:-}" ]; then
    update_env_var "NEXENT_SANDBOX_DOCKER_IMAGE" "${NEXENT_SANDBOX_IMAGE}"
  else
    deployment_run_logged printf '%s\n' 'NEXENT_SANDBOX_IMAGE is unset. Using the default image.'
  fi

  update_env_var "NEXENT_SANDBOX_DEFAULT_LEVEL" "${NEXENT_SANDBOX_DEFAULT_LEVEL}"
  deployment_run_logged printf 'Sandbox execution level: %s\n' "$NEXENT_SANDBOX_DEFAULT_LEVEL"

  # Add permission
  deployment_log "Preparing deployment directories and data..."
  deployment_run_logged prepare_directory_and_data || {
    if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
      echo "❌ 权限设置失败"
    else
      echo "❌ Permission setup failed"
    fi
    exit 1
  }
  generate_minio_ak_sk || {
    if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
      echo "❌ MinIO key 生成失败"
    else
      echo "❌ MinIO key generation failed"
    fi
    exit 1
  }


  # Generate JWT signing key
  if [ -z "${NEXENT_UPGRADE_DIR:-}" ] && ! generate_auth_keys; then
    if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
      echo "❌ JWT signing key 生成失败"
    else
      echo "❌ JWT signing key generation failed"
    fi
    exit 1
  fi

  if [ -z "${NEXENT_UPGRADE_DIR:-}" ]; then
    reconcile_sandbox_container || exit 1
  fi

  # Deploy infrastructure services
  deploy_infrastructure || {
    if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
      echo "❌ 基础设施部署失败"
    else
      echo "❌ Infrastructure deployment failed"
    fi
    exit 1
  }

  if [ -z "${NEXENT_UPGRADE_DIR:-}" ] && ! deploy_monitoring; then
    if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
      echo "❌ 监控部署失败"
    else
      echo "❌ Monitoring deployment failed"
    fi
    exit 1
  fi

  if [ -n "${NEXENT_UPGRADE_DIR:-}" ]; then
    wait_for_upgrade_containers nexent-postgresql nexent-redis nexent-elasticsearch nexent-minio || exit 1
  fi

  # Generate Elasticsearch API key
  deployment_log "Checking Elasticsearch and its API key..."
  generate_elasticsearch_api_key || {
    if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
      echo "❌ Elasticsearch API key 生成失败"
    else
      echo "❌ Elasticsearch API key generation failed"
    fi
    exit 1
  }

  echo ""
  echo "--------------------------------"
  echo ""

  # Special handling for infrastructure mode
  if [ "$DEPLOYMENT_MODE" = "infrastructure" ]; then
    generate_env_for_infrastructure || {
      if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
        echo "❌ 环境变量生成失败"
      else
        echo "❌ Environment generation failed"
      fi
      exit 1
    }

    # Bootstrap requires the application image and its completed migrations.
    # Infrastructure-only deployments provision identities when the app is deployed.


    if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
      deployment_log "基础设施部署完成。"
      echo "     现在可以使用 dev containers 手动启动核心服务"
      echo "     环境变量文件：$ROOT_ENV_FILE"
      echo "💡 在项目根目录执行 'source deploy/env/.env' 可加载环境变量"
    else
      deployment_log "Infrastructure deployment completed successfully."
      echo "     You can now start the core services manually using dev containers"
      echo "     Environment file available at: $ROOT_ENV_FILE"
      echo "💡 Use 'source deploy/env/.env' from the project root to load environment variables"
    fi

    # Pull MCP image for later use
    pull_mcp_image

    # Pull sandbox image for agent sandbox runs
    pull_sandbox_image

    persist_deploy_options
    deployment_persist_local_config
    return 0
  fi

  # Run ordered SQL with historical credentials when upgrading an existing volume.
  if [ -z "${NEXENT_UPGRADE_DIR:-}" ] && deployment_csv_contains "$DEPLOYMENT_COMPONENTS" application; then
    deployment_log "Checking for historical accounts to migrate..."
    deployment_run_logged deployment_upgrade_local_accounts docker nexent nexent-postgresql nexent-management || exit 1
  fi

  # Prepare optional route fragments and TLS before starting the Web service.
  if deployment_csv_contains "$DEPLOYMENT_COMPONENTS" application; then
    if ! mkdir -p "$ROOT_DIR/nginx/routes.d"; then
      echo "Error: failed to create web route directory $ROOT_DIR/nginx/routes.d." >&2
      exit 1
    fi
    deployment_https_prepare || exit 1
    export NEXENT_HTTPS_MODE="$DEPLOYMENT_HTTPS_MODE"
    # Compose recreates Web when its mounted certificate changes.
    NEXENT_WEB_TLS_CERT_SHA256=""
    if [ "$NEXENT_HTTPS_MODE" != disabled ]; then
      NEXENT_WEB_TLS_CERT_SHA256="$(deployment_sha256_file "$DEPLOYMENT_HTTPS_CERT_PATH")" || exit 1
    fi
    export NEXENT_WEB_TLS_CERT_SHA256
    NEXENT_AUTH_COOKIE_SECURE=true
    [ "$DEPLOYMENT_HTTPS_MODE" != disabled ] || NEXENT_AUTH_COOKIE_SECURE=false
    export NEXENT_AUTH_COOKIE_SECURE
  fi

  # Start core services
  if [ -n "${NEXENT_UPGRADE_DIR:-}" ]; then
    validate_elasticsearch_api_key "${ELASTICSEARCH_API_KEY:-}" || {
      deployment_error "Elasticsearch API key verification failed."
      exit 1
    }
    upgrade_application docker bootstrap_docker_upgrade activate_docker_upgrade || exit 1
  elif ! deploy_core_services; then
    if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
      echo "❌ 核心服务部署失败"
    else
      echo "❌ Core services deployment failed"
    fi
    exit 1
  fi

  if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
    echo "   ✅ 核心服务启动成功"
  else
    echo "   ✅ Core services started successfully"
  fi
  echo ""
  echo "--------------------------------"
  echo ""


  # Create default super admin user
  if [ "$DEPLOYMENT_VERSION" = "full" ]; then
    deployment_log "Initializing the super administrator..."
    create_default_super_admin_user || {
      if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
        echo "❌ 默认超级管理员创建失败"
      else
        echo "❌ Default super admin user creation failed"
      fi
      exit 1
    }
  fi

  if [ -n "${NEXENT_UPGRADE_DIR:-}" ]; then
    upgrade_verify docker || exit 1
  fi
  persist_deploy_options
  deployment_persist_local_config

  # Pull MCP image for later use
  pull_mcp_image

  # Pull sandbox image for agent sandbox runs
  pull_sandbox_image

  local web_scheme=http
  [ "$DEPLOYMENT_HTTPS_MODE" = disabled ] || web_scheme=https
  if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
    deployment_log "部署完成。应用地址：$web_scheme://localhost:3000"
  else
    deployment_log "Deployment completed. Application URL: $web_scheme://localhost:3000"
  fi
}

# get docker compose version
version_info=$(get_compose_version)
if [[ $version_info == "unknown" ]]; then
    if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
        echo "错误：未找到 Docker Compose 或版本检测失败"
    else
        echo "Error: Docker Compose not found or version detection failed"
    fi
    exit 1
fi

# extract version
version_type=$(echo "$version_info" | awk '{print $1}')
version_number=$(echo "$version_info" | awk '{print $2}')

# define docker compose command
docker_compose_command=""
case $version_type in
    "v1")
        if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
            echo "检测到 Docker Compose V1，版本：$version_number"
        else
            echo "Detected Docker Compose V1, version: $version_number"
        fi
        # The version 1.28.0 is the minimum requirement in Docker Compose v1 for default interpolation syntax.
        if [[ $version_number < "1.28.0" ]]; then
            if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
                echo "警告：V1 版本过旧，建议升级到 V2"
            else
                echo "Warning: V1 version is too old, consider upgrading to V2"
            fi
            exit 1
        fi
        docker_compose_command="docker-compose"
        ;;
    "v2")
        if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
            echo "检测到 Docker Compose V2，版本：$version_number"
        else
            echo "Detected Docker Compose V2, version: $version_number"
        fi
        docker_compose_command="docker compose"
        ;;
    *)
        if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
            echo "错误：未知 Docker Compose 版本类型。"
        else
            echo "Error: Unknown docker compose version type."
        fi
        exit 1
        ;;
esac

# Execute main deployment with error handling
if ! main_deploy; then
  if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
    echo "❌ 部署失败。请检查上面的错误信息后重试。"
  else
    echo "❌ Deployment failed. Please check the error messages above and try again."
  fi
  exit 1
fi

clean
