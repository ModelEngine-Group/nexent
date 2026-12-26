#!/bin/bash
# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

# Helm Deployment Script for Nexent
# Usage: ./deploy.sh [apply] [options]
#
# Deploy only. Use uninstall.sh for uninstall and cleanup commands.

set -e

# Use absolute path relative to the script location
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEPLOY_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
APPLICATION_CHART_DIR="$SCRIPT_DIR/helm/nexent"
INFRASTRUCTURE_CHART_DIR="$SCRIPT_DIR/helm/nexent-infrastructure"
CHART_DIR="$APPLICATION_CHART_DIR"
COMMON_VALUES="$APPLICATION_CHART_DIR/charts/nexent-common/values.yaml"
NAMESPACE="nexent"
APPLICATION_RELEASE_NAME="nexent"
INFRASTRUCTURE_RELEASE_NAME="nexent-infrastructure"
RELEASE_SCOPE="all"
DEPLOYMENT_COMMON="$DEPLOY_ROOT/common/common.sh"
VERSION_HELPER="$DEPLOY_ROOT/common/version.sh"

# Constants for deployment options
K8S_ROOT="$SCRIPT_DIR"
CONST_FILE="$PROJECT_ROOT/backend/contracts/constants/environment.py"
DEPLOY_OPTIONS_FILE="$SCRIPT_DIR/deploy.options"
GENERATED_VALUES="$APPLICATION_CHART_DIR/generated-values.yaml"
GENERATED_RUNTIME_VALUES="$APPLICATION_CHART_DIR/generated-runtime-values.yaml"
GENERATED_SECRETS_VALUES="$APPLICATION_CHART_DIR/generated-secrets-values.yaml"
GENERATED_PERSISTENCE_VALUES="$APPLICATION_CHART_DIR/generated-persistence-values.yaml"
INFRASTRUCTURE_GENERATED_VALUES="$INFRASTRUCTURE_CHART_DIR/generated-values.yaml"
INFRASTRUCTURE_GENERATED_RUNTIME_VALUES="$INFRASTRUCTURE_CHART_DIR/generated-runtime-values.yaml"
INFRASTRUCTURE_GENERATED_SECRETS_VALUES="$INFRASTRUCTURE_CHART_DIR/generated-secrets-values.yaml"
INFRASTRUCTURE_GENERATED_PERSISTENCE_VALUES="$INFRASTRUCTURE_CHART_DIR/generated-persistence-values.yaml"
ROOT_ENV_FILE="$DEPLOY_ROOT/env/.env"
SQL_INIT_FILE="$DEPLOY_ROOT/sql/init.sql"
OFFICIAL_SKILLS_SOURCE_DIR="$DEPLOY_ROOT/docker/assets/official-skills-zip"
OFFICIAL_SKILLS_TARGET_DIR="/mnt/nexent/official-skills-zip"

if [ -f "$DEPLOYMENT_COMMON" ]; then
    # shellcheck source=/dev/null
    source "$DEPLOYMENT_COMMON"
else
    echo "Error: shared deployment helper not found: $DEPLOYMENT_COMMON"
    exit 1
fi

if [ -f "$VERSION_HELPER" ]; then
    # shellcheck source=/dev/null
    source "$VERSION_HELPER"
fi

# shellcheck source=env.sh
source "$SCRIPT_DIR/env.sh"
if [ -n "${NEXENT_UPGRADE_DIR:-}" ]; then
    source "$DEPLOY_ROOT/common/upgrade.sh"
fi

# Global variables for deployment options
IS_MAINLAND=""
APP_VERSION=""
DEPLOYMENT_VERSION=""
VERSION_CHOICE_SAVED=""
PERSISTENCE_MODE="dynamic"
STORAGE_CLASS_NAME=""
LOCAL_PATH="/var/lib/nexent-data"
LOCAL_NODE_NAME=""
EXISTING_CLAIM_PREFIX=""
RUNTIME_REPLICAS="1"
SAVED_RUNTIME_CHART_REPLICAS=""
DIRECT_UPGRADE="false"
# Confirmation applies only to this invocation and must not follow saved options to another cluster.
SANDBOX_POLICY_ARGS=()
K8S_WAIT_TIMEOUT_SECONDS="${NEXENT_K8S_WAIT_TIMEOUT_SECONDS:-600}"

# Parse command line arguments. The optional "apply" command is kept as a deploy alias.
COMMAND="apply"
case "${1:-}" in
  --help|-h)
    COMMAND="help"
    shift
    ;;
  ""|--*)
    ;;
  apply|deploy)
    COMMAND="apply"
    shift
    ;;
  delete|delete-all|clean)
    if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
      echo "K8s 卸载和清理已迁移到 uninstall.sh。"
      echo "请使用：bash uninstall.sh ${1}"
    else
      echo "K8s uninstall and cleanup have moved to uninstall.sh."
      echo "Use: bash uninstall.sh ${1}"
    fi
    exit 1
    ;;
  *)
    if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
      echo "未知命令：$1"
      echo "用法：$0 [apply] [选项]"
      echo "卸载：bash uninstall.sh"
    else
      echo "Unknown command: $1"
      echo "Usage: $0 [apply] [options]"
      echo "Uninstall: bash uninstall.sh"
    fi
    exit 1
    ;;
esac
if [ "$COMMAND" = "apply" ] && { [ "${1:-}" = "--help" ] || [ "${1:-}" = "-h" ]; }; then
  COMMAND="help"
  shift
fi
ORIGINAL_ARGS=("$@")

while [[ $# -gt 0 ]]; do
  case "$1" in
    --is-mainland)
      IS_MAINLAND="$2"
      K8S_IS_MAINLAND_EXPLICIT="true"
      shift 2
      ;;
    --version)
      APP_VERSION="$2"
      K8S_APP_VERSION_EXPLICIT="true"
      shift 2
      ;;
    --deployment-version)
      DEPLOYMENT_VERSION="$2"
      K8S_DEPLOYMENT_VERSION_EXPLICIT="true"
      shift 2
      ;;
    --persistence-mode)
      PERSISTENCE_MODE="$2"
      K8S_PERSISTENCE_MODE_EXPLICIT="true"
      shift 2
      ;;
    --storage-class|--storageclass|--storage-class-name|--sc)
      STORAGE_CLASS_NAME="$2"
      K8S_STORAGE_CLASS_NAME_EXPLICIT="true"
      shift 2
      ;;
    --local-path)
      LOCAL_PATH="$2"
      K8S_LOCAL_PATH_EXPLICIT="true"
      shift 2
      ;;
    --local-node-name)
      LOCAL_NODE_NAME="$2"
      shift 2
      ;;
    --existing-claim-prefix)
      EXISTING_CLAIM_PREFIX="$2"
      K8S_EXISTING_CLAIM_PREFIX_EXPLICIT="true"
      shift 2
      ;;
    --runtime-replicas)
      if [ $# -lt 2 ]; then
        echo "Error: --runtime-replicas requires a replica count." >&2
        exit 1
      fi
      RUNTIME_REPLICAS="$2"
      K8S_RUNTIME_REPLICAS_EXPLICIT="true"
      shift 2
      ;;
    --backup-dir|--verify-script)
      deployment_error "Run upgrades using the root deploy.sh entry point."
      exit 1 ;;
    --sandbox-network-policy-verified)
      SANDBOX_POLICY_ARGS=(--set global.sandboxNetworkPolicyVerified=true)
      shift
      ;;
    --direct-upgrade)
      DIRECT_UPGRADE="true"
      shift
      ;;
    --retry-runtime-maintenance)
      echo "Error: --retry-runtime-maintenance was removed. Rerun the application deployment during an idle window." >&2
      exit 1
      ;;
    --wait-timeout)
      K8S_WAIT_TIMEOUT_SECONDS="$2"
      shift 2
      ;;
    --release-scope)
      RELEASE_SCOPE="$2"
      shift 2
      ;;
    --rotate-secrets|--refresh-es-key)
      shift
      ;;
    *)
      shift
      ;;
  esac
done

case "$RELEASE_SCOPE" in
  all|infrastructure|nexent) ;;
  *)
    echo "Error: --release-scope must be all, infrastructure, or nexent."
    exit 1
    ;;
esac

cd "$SCRIPT_DIR"
if [ "$COMMAND" != "help" ]; then
    deployment_start_log "$PROJECT_ROOT" || exit 1
    deployment_source_root_env "$PROJECT_ROOT" "$PROJECT_ROOT/docker" || exit 1
fi

# Helper function to sanitize input (remove Windows CR)
sanitize_input() {
  local input="$1"
  printf "%s" "$input" | tr -d '\r'
}

apply_deployment_common_config() {
    load_deploy_options

    if [ -z "$APP_VERSION" ]; then
        APP_VERSION=$(get_app_version)
    fi
    if [ -n "$APP_VERSION" ]; then
        export APP_VERSION
    fi

    deployment_prepare_config "${ORIGINAL_ARGS[@]}" || return 1

    DEPLOYMENT_VERSION="${DEPLOYMENT_VERSION:-full}"

    APP_VERSION="$DEPLOYMENT_APP_VERSION"
    VERSION_CHOICE_SAVED="$DEPLOYMENT_VERSION"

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

    validate_persistence_mode || return 1
    if release_scope_includes_nexent && deployment_csv_contains "$DEPLOYMENT_COMPONENTS" "application"; then
        resolve_runtime_replicas || return 1
    fi
    validate_runtime_replica_options || return 1
    deployment_print_summary k8s
    echo "Helm release scope: $RELEASE_SCOPE"
    case "$RELEASE_SCOPE" in
      all) echo "Helm releases: $INFRASTRUCTURE_RELEASE_NAME -> $APPLICATION_RELEASE_NAME" ;;
      infrastructure) echo "Helm release: $INFRASTRUCTURE_RELEASE_NAME" ;;
      nexent) echo "Helm release: $APPLICATION_RELEASE_NAME (requires $INFRASTRUCTURE_RELEASE_NAME)" ;;
    esac
}


persistence_existing_claim() {
  local component="$1"
  if [ -n "$EXISTING_CLAIM_PREFIX" ]; then
    printf '%s-%s' "$EXISTING_CLAIM_PREFIX" "$component"
  fi
}

render_one_persistence_values() {
  local output_file="$1"
  local chart="$2"
  local component="$3"
  local size="$4"
  local storage_class="$STORAGE_CLASS_NAME"
  [ -n "$storage_class" ] || storage_class="nexent-local"
  [ "$PERSISTENCE_MODE" = "dynamic" ] && [ "$STORAGE_CLASS_NAME" = "" ] && storage_class=""

  {
    printf '%s:\n' "$chart"
    printf '  persistence:\n'
    printf '    mode: "%s"\n' "$PERSISTENCE_MODE"
    printf '    storageClassName: "%s"\n' "$storage_class"
    printf '    accessModes:\n'
    printf '      - ReadWriteMany\n'
    printf '    localPath: "%s/%s"\n' "$LOCAL_PATH" "$component"
    printf '    existingClaim: "%s"\n' "$(persistence_existing_claim "$component")"
    printf '  storage:\n'
    printf '    size: "%s"\n' "$size"
  } >> "$output_file"
}

render_monitoring_persistence_values() {
  local output_file="$1"
  local storage_class="$STORAGE_CLASS_NAME"
  [ -n "$storage_class" ] || storage_class="nexent-local"
  [ "$PERSISTENCE_MODE" = "dynamic" ] && [ "$STORAGE_CLASS_NAME" = "" ] && storage_class=""

  {
    printf 'nexent-monitoring:\n'
    printf '  persistence:\n'
    printf '    enabled: true\n'
    printf '    mode: "%s"\n' "$PERSISTENCE_MODE"
    printf '    storageClassName: "%s"\n' "$storage_class"
    printf '    accessModes:\n'
    printf '      - ReadWriteMany\n'
    printf '    localPath: "%s"\n' "$LOCAL_PATH"
    printf '    existingClaimPrefix: "%s"\n' "$EXISTING_CLAIM_PREFIX"
  } >> "$output_file"
}

render_shared_storage_persistence_values() {
  local output_file="$1"
  local storage_class="$STORAGE_CLASS_NAME"
  [ -n "$storage_class" ] || storage_class="nexent-local"
  [ "$PERSISTENCE_MODE" = "dynamic" ] && [ "$STORAGE_CLASS_NAME" = "" ] && storage_class=""

  {
    printf 'global:\n'
    printf '  sharedStorage:\n'
    printf '    mode: "%s"\n' "$PERSISTENCE_MODE"
    printf '    storageClassName: "%s"\n' "$storage_class"
    printf '    accessModes:\n'
    printf '      - ReadWriteMany\n'
    printf '    workspace:\n'
    printf '      size: "10Gi"\n'
    printf '      localPath: "/var/lib/nexent"\n'
    printf '      existingClaim: "%s"\n' "$(persistence_existing_claim "nexent-workspace")"
    printf '    skills:\n'
    printf '      size: "5Gi"\n'
    printf '      localPath: "%s/skills"\n' "$LOCAL_PATH"
    printf '      existingClaim: "%s"\n' "$(persistence_existing_claim "nexent-skills")"
    printf '    logs:\n'
    printf '      size: "5Gi"\n'
    printf '      localPath: "%s/logs"\n' "$LOCAL_PATH"
    printf '      existingClaim: "%s"\n' "$(persistence_existing_claim "nexent-logs")"
    printf '    projectConfig:\n'
    printf '      size: "1Gi"\n'
    printf '      localPath: "%s/project-config"\n' "$LOCAL_PATH"
    printf '      existingClaim: "%s"\n' "$(persistence_existing_claim "nexent-project-config")"
    printf '    sshKeys:\n'
    printf '      localPath: %s\n' "$(yaml_quote "${LOCAL_PATH%/}/nexent-ssh-keys")"
    if [ "$PERSISTENCE_MODE" = "existing" ]; then
      printf '      existingClaim: %s\n' "$(yaml_quote "$(persistence_existing_claim "nexent-ssh-keys")")"
    fi
  } >> "$output_file"
}

validate_persistence_mode() {
  case "$PERSISTENCE_MODE" in
    local|dynamic|existing) ;;
    *)
      echo "Unsupported persistence mode: $PERSISTENCE_MODE"
      echo "Use local, dynamic, or existing."
      return 1
      ;;
  esac
}

read_runtime_chart_replicas() (
    local reader_chart
    reader_chart=$(mktemp -d) || return 1
    trap 'rm -rf -- "$reader_chart"' EXIT
    mkdir "$reader_chart/templates" || return 1
    printf 'apiVersion: v2\nname: nexent-runtime-values\nversion: 0.1.0\n' > "$reader_chart/Chart.yaml" || return 1
    cat > "$reader_chart/templates/replicas.yaml" <<'EOF' || return 1
{{- if and (eq .Values.global.sandboxProvider "kubernetes") (ne .Values.global.sandboxMode "disabled") -}}
{{- if or (not (kindIs "bool" .Values.global.sandboxNetworkPolicyVerified)) (not .Values.global.sandboxNetworkPolicyVerified) -}}
{{- fail "Verify NetworkPolicy enforcement on this cluster (including restricted UDP/TCP DNS denial) before passing --sandbox-network-policy-verified" -}}
{{- end -}}
{{- end -}}
{{- $runtime := get .Values "nexent-runtime" -}}
{{- if not (hasKey .Values "nexent-runtime") }}
replicaCount: unset
{{- else if not (kindIs "map" $runtime) }}
replicaCount: invalid
{{- else if not (hasKey $runtime "replicaCount") }}
replicaCount: unset
{{- else }}
{{- $count := get $runtime "replicaCount" | toJson }}
replicaCount: {{ ternary $count "invalid" (and (regexMatch "^[1-9][0-9]{0,9}$" $count) (le (int64 $count) 2147483647)) }}
{{- end }}
EOF
    local rendered
    rendered=$(helm template nexent-runtime-values "$reader_chart" -f "$APPLICATION_CHART_DIR/values.yaml" \
        --set-string "global.sandboxMode=${DEPLOYMENT_SANDBOX_MODE:-lightweight}" "${SANDBOX_POLICY_ARGS[@]}") || return 1
    sed -n 's/^replicaCount: //p' <<< "$rendered"
)

resolve_runtime_replicas() {
    local chart_replicas
    chart_replicas=$(read_runtime_chart_replicas) || return 1
    if [ -z "$chart_replicas" ]; then
        echo "Error: unable to read nexent-runtime.replicaCount from the application chart values.yaml." >&2
        return 1
    fi
    # Keep the previous chart count separate from the effective count saved by the deployment.
    # Older options predate this field and use the original chart default as their baseline.
    local previous_chart_replicas="${SAVED_RUNTIME_CHART_REPLICAS:-1}"
    if [ -z "${K8S_RUNTIME_REPLICAS_EXPLICIT:-}" ] && [ "$chart_replicas" != "unset" ] &&
        { [ "$chart_replicas" = "invalid" ] || [ "$chart_replicas" != "$previous_chart_replicas" ]; }; then
        RUNTIME_REPLICAS="$chart_replicas"
    fi
    SAVED_RUNTIME_CHART_REPLICAS="$chart_replicas"
}

validate_runtime_replica_options() {
    if [[ ! "$RUNTIME_REPLICAS" =~ ^[1-9][0-9]{0,9}$ ]] || [ "$RUNTIME_REPLICAS" -gt 2147483647 ]; then
        echo "Error: Runtime replica count (--runtime-replicas or nexent-runtime.replicaCount in values.yaml) must be a positive integer no greater than 2147483647." >&2
        return 1
    fi
    if ! release_scope_includes_nexent || ! deployment_csv_contains "$DEPLOYMENT_COMPONENTS" "application"; then
        return 0
    fi
    if [ "$RUNTIME_REPLICAS" -gt 1 ]; then
        if [ "$PERSISTENCE_MODE" = "local" ]; then
            echo "Error: multiple Runtime replicas require dynamic or existing shared RWX storage, not local hostPath." >&2
            return 1
        fi
        if [ "$PERSISTENCE_MODE" = "dynamic" ] && [ "$STORAGE_CLASS_NAME" = "nexent-local" ]; then
            echo "Error: multiple Runtime replicas in dynamic mode require an RWX StorageClass. The nexent-local class is for static volumes." >&2
            return 1
        fi
    fi
}

render_persistence_values() {
  validate_persistence_mode || exit 1

  echo "# Generated application persistence overrides" > "$GENERATED_PERSISTENCE_VALUES"
  render_shared_storage_persistence_values "$GENERATED_PERSISTENCE_VALUES"
  if deployment_csv_contains "$DEPLOYMENT_COMPONENTS" "monitoring"; then
    render_monitoring_persistence_values "$GENERATED_PERSISTENCE_VALUES"
  fi

  echo "# Generated infrastructure persistence overrides" > "$INFRASTRUCTURE_GENERATED_PERSISTENCE_VALUES"
  render_one_persistence_values "$INFRASTRUCTURE_GENERATED_PERSISTENCE_VALUES" "nexent-elasticsearch" "nexent-elasticsearch" "20Gi"
  render_one_persistence_values "$INFRASTRUCTURE_GENERATED_PERSISTENCE_VALUES" "nexent-postgresql" "nexent-postgresql" "10Gi"
  render_one_persistence_values "$INFRASTRUCTURE_GENERATED_PERSISTENCE_VALUES" "nexent-redis" "nexent-redis" "5Gi"
  render_one_persistence_values "$INFRASTRUCTURE_GENERATED_PERSISTENCE_VALUES" "nexent-minio" "nexent-minio" "20Gi"
}

yaml_quote() {
  local value="$1"
  value="${value//\\/\\\\}"
  value="${value//\"/\\\"}"
  printf '"%s"' "$value"
}

env_or_default() {
  local key="$1"
  local default_value="$2"
  if [ "${!key+x}" = "x" ]; then
    printf '%s' "${!key}"
  else
    printf '%s' "$default_value"
  fi
}

render_yaml_literal_file() {
  local key="$1"
  local file="$2"
  local key_indent="$3"
  local content_indent="$4"
  local key_padding
  local content_padding

  if [ ! -f "$file" ]; then
    echo "Error: SQL file not found: $file"
    exit 1
  fi

  key_padding="$(printf '%*s' "$key_indent" '')"
  content_padding="$(printf '%*s' "$content_indent" '')"
  printf '%s%s: |\n' "$key_padding" "$key"
  sed "s/^/${content_padding}/" "$file"
  printf '\n'
}

sql_files_checksum() {
  local payload=""
  local file rel checksum
  if [ -f "$SQL_INIT_FILE" ]; then
    checksum="$(deployment_sha256_file "$SQL_INIT_FILE")"
    payload="init.sql:${checksum}"$'\n'
  fi
  if [ -d "$DEPLOY_ROOT/sql/migrations" ]; then
    while IFS= read -r file; do
      [ -n "$file" ] || continue
      rel="${file#"$DEPLOY_ROOT/sql/"}"
      checksum="$(deployment_sha256_file "$file")"
      payload="${payload}${rel}:${checksum}"$'\n'
    done < <(find "$DEPLOY_ROOT/sql/migrations" -maxdepth 1 -type f -name '*.sql' -print | sort -V)
  fi
  deployment_sha256_string "$payload"
}

render_infrastructure_runtime_values() {
  local output_file="$1"
  printf '{}\n' > "$output_file"
}

render_k8s_runtime_config_values() {
  local output_file="$1"
  local file
  if [ ! -f "$SQL_INIT_FILE" ]; then
    echo "Error: SQL init file not found: $SQL_INIT_FILE"
    exit 1
  fi
  if [ ! -d "$DEPLOY_ROOT/sql/migrations" ]; then
    echo "Error: SQL migrations directory not found: $DEPLOY_ROOT/sql/migrations"
    exit 1
  fi
  {
    echo "global:"
    echo "  sqlFileNames:"
    echo "    migrations:"
    while IFS= read -r file; do
      [ -n "$file" ] || continue
      printf '      - %s\n' "$(yaml_quote "$(basename "$file")")"
    done < <(find "$DEPLOY_ROOT/sql/migrations" -maxdepth 1 -type f -name '*.sql' -print | sort -V)
    echo "nexent-common:"
    echo "  sqlFiles:"
    render_yaml_literal_file "init" "$SQL_INIT_FILE" 4 6
    echo "    migrations:"
    while IFS= read -r file; do
      [ -n "$file" ] || continue
      render_yaml_literal_file "$(basename "$file")" "$file" 6 8
    done < <(find "$DEPLOY_ROOT/sql/migrations" -maxdepth 1 -type f -name '*.sql' -print | sort -V)
    echo "  config:"
    printf '    timezone: %s\n' "$(yaml_quote "${TZ:-Asia/Shanghai}")"
    echo "    postgres:"
    printf '      host: %s\n' "$(yaml_quote "${POSTGRES_HOST:-nexent-postgresql}")"
    printf '      port: %s\n' "$(yaml_quote "${POSTGRES_PORT:-5432}")"
    printf '      db: %s\n' "$(yaml_quote "${POSTGRES_DB:-nexent}")"
    printf '      user: %s\n' "$(yaml_quote "${POSTGRES_USER:-root}")"
    # These inputs also supply defaults for runtime state and worker concurrency.
    echo "    redis:"
    printf '      url: %s\n' "$(yaml_quote "$(env_or_default REDIS_URL "redis://nexent-redis:6379/0")")"
    echo "nexent-web:"
    echo "  config:"
    printf '    authCookieSecure: %s\n' "$(yaml_quote "${NEXENT_AUTH_COOKIE_SECURE:-true}")"
    printf '    shareBaseUrl: %s\n' "$(yaml_quote "${SHARE_BASE_URL:-}")"
    printf '    nextPublicShareBaseUrl: %s\n' "$(yaml_quote "${NEXT_PUBLIC_SHARE_BASE_URL:-}")"
    echo "nexent-config:"
    echo "  config:"
    printf '    fileUploadSizeLimit: %s\n' "$(yaml_quote "$(env_or_default FILE_UPLOAD_SIZE_LIMIT "10")")"

  } > "$output_file"
}

# Read the current repository VERSION through the shared resolver.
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
  value="$(printf "%s" "$line" | tr -d '"' | tr -d "'")"
  echo "$value"
}

# Persist deployment options to file
persist_deploy_options() {
  deployment_persist_local_config "$DEPLOY_OPTIONS_FILE"
  {
    printf 'k8s:\n'
    printf '  isMainland: %s\n' "$(yaml_quote "$IS_MAINLAND_SAVED")"
    printf '  deploymentVersion: %s\n' "$(yaml_quote "$VERSION_CHOICE_SAVED")"
    printf '  persistenceMode: %s\n' "$(yaml_quote "$PERSISTENCE_MODE")"
    printf '  storageClassName: %s\n' "$(yaml_quote "$STORAGE_CLASS_NAME")"
    printf '  localPath: %s\n' "$(yaml_quote "$LOCAL_PATH")"
    printf '  existingClaimPrefix: %s\n' "$(yaml_quote "$EXISTING_CLAIM_PREFIX")"
    printf '  runtimeReplicas: %s\n' "$RUNTIME_REPLICAS"
    if [ -n "$SAVED_RUNTIME_CHART_REPLICAS" ]; then
      printf '  runtimeChartReplicas: %s\n' "$(yaml_quote "$SAVED_RUNTIME_CHART_REPLICAS")"
    fi
  } >> "$DEPLOY_OPTIONS_FILE"
}

deploy_options_unquote() {
  local value
  value="$(deployment_trim "$1")"
  value="${value%$'\r'}"
  value="${value%%#*}"
  value="$(deployment_trim "$value")"
  value="${value%\"}"
  value="${value#\"}"
  value="${value%\'}"
  value="${value#\'}"
  printf '%s' "$value"
}

apply_loaded_deploy_option() {
  local key="$1"
  local value="$2"
  case "$key" in
    APP_VERSION|appVersion)
      # Saved release versions must not pin subsequent deployments.
      return 0
      ;;
    IS_MAINLAND|isMainland)
      [ -n "${K8S_IS_MAINLAND_EXPLICIT:-}" ] || IS_MAINLAND="$value"
      ;;
    DEPLOYMENT_VERSION|deploymentVersion)
      [ -n "${K8S_DEPLOYMENT_VERSION_EXPLICIT:-}" ] || DEPLOYMENT_VERSION="$value"
      ;;
    PERSISTENCE_MODE|persistenceMode)
      [ -n "${K8S_PERSISTENCE_MODE_EXPLICIT:-}" ] || PERSISTENCE_MODE="$value"
      ;;
    STORAGE_CLASS_NAME|storageClassName)
      [ -n "${K8S_STORAGE_CLASS_NAME_EXPLICIT:-}" ] || STORAGE_CLASS_NAME="$value"
      ;;
    LOCAL_PATH|localPath)
      [ -n "${K8S_LOCAL_PATH_EXPLICIT:-}" ] || LOCAL_PATH="$value"
      ;;
    EXISTING_CLAIM_PREFIX|existingClaimPrefix)
      [ -n "${K8S_EXISTING_CLAIM_PREFIX_EXPLICIT:-}" ] || EXISTING_CLAIM_PREFIX="$value"
      ;;
    RUNTIME_REPLICAS|runtimeReplicas)
      [ -n "${K8S_RUNTIME_REPLICAS_EXPLICIT:-}" ] || RUNTIME_REPLICAS="$value"
      ;;
    runtimeChartReplicas)
      SAVED_RUNTIME_CHART_REPLICAS="$value"
      ;;
  esac
}

# Load deployment options from file if exists
load_deploy_options() {
  local line trimmed key value in_k8s_section
  if [ -f "$DEPLOY_OPTIONS_FILE" ]; then
    in_k8s_section="false"
    while IFS= read -r line || [ -n "$line" ]; do
      trimmed="$(deployment_trim "${line%%#*}")"
      [ -z "$trimmed" ] && continue

      if [[ "$trimmed" =~ ^([A-Z_][A-Z0-9_]*)=(.*)$ ]]; then
        key="${BASH_REMATCH[1]}"
        value="$(deploy_options_unquote "${BASH_REMATCH[2]}")"
        apply_loaded_deploy_option "$key" "$value"
        continue
      fi

      if [[ "$trimmed" =~ ^k8s:[[:space:]]*$ ]]; then
        in_k8s_section="true"
        continue
      fi

      if [[ "$line" =~ ^[A-Za-z][A-Za-z0-9_]*:[[:space:]]* ]]; then
        in_k8s_section="false"
        continue
      fi

      if [ "$in_k8s_section" = "true" ] && [[ "$line" =~ ^[[:space:]]+([A-Za-z][A-Za-z0-9_]*):[[:space:]]*(.*)$ ]]; then
        key="${BASH_REMATCH[1]}"
        value="$(deploy_options_unquote "${BASH_REMATCH[2]}")"
        apply_loaded_deploy_option "$key" "$value"
      fi
    done < "$DEPLOY_OPTIONS_FILE"
  fi
}

# Choose image environment (mainland China or general)
choose_image_env() {
  echo "=========================================="
  echo "  Image Source Selection"
  echo "=========================================="

  if [ -n "$IS_MAINLAND" ]; then
    is_mainland="$IS_MAINLAND"
    echo "Using is_mainland from argument: $is_mainland"
  else
    load_deploy_options
    if [ -n "$IS_MAINLAND" ]; then
      is_mainland="$IS_MAINLAND"
      echo "Using saved is_mainland: $is_mainland"
    else
      read -p "Is your server network located in mainland China? [Y/N] (default N): " is_mainland
    fi
  fi

  is_mainland=$(sanitize_input "$is_mainland")
  if [[ "$is_mainland" =~ ^[Yy]$ ]]; then
    IS_MAINLAND_SAVED="Y"
    echo "Detected mainland China network, using image-source.mainland.env for image sources."
    source "$DEPLOY_ROOT/env/image-source.mainland.env"
  else
    IS_MAINLAND_SAVED="N"
    echo "Using general image sources from image-source.general.env."
    source "$DEPLOY_ROOT/env/image-source.general.env"
  fi

  echo ""
  echo "--------------------------------"
  echo ""
}

# Render image tags into generated Helm values based on loaded environment variables
update_values_yaml() {
  deployment_log "Preparing Helm configuration and storage settings..."

  # Get APP_VERSION if not already set
  if [ -z "$APP_VERSION" ]; then
    APP_VERSION=$(get_app_version)
  fi

  if [ -z "$APP_VERSION" ]; then
    echo "Failed to determine APP_VERSION from VERSION, using 'latest'"
    APP_VERSION="latest"
  fi
  deployment_log "Application version: $APP_VERSION"

  deployment_apply_image_source
  deployment_prepare_monitoring_env k8s || exit 1
  deployment_https_prepare k8s || exit 1
  deployment_render_helm_values "$GENERATED_VALUES"
  deployment_render_helm_values "$INFRASTRUCTURE_GENERATED_VALUES"
  render_k8s_runtime_config_values "$GENERATED_RUNTIME_VALUES"
  render_infrastructure_runtime_values "$INFRASTRUCTURE_GENERATED_RUNTIME_VALUES"
  render_persistence_values
  deployment_run_logged printf 'Generated Helm values: %s\n' \
      "$GENERATED_VALUES" "$INFRASTRUCTURE_GENERATED_VALUES" \
      "$GENERATED_RUNTIME_VALUES" "$INFRASTRUCTURE_GENERATED_RUNTIME_VALUES" \
      "$GENERATED_PERSISTENCE_VALUES" "$INFRASTRUCTURE_GENERATED_PERSISTENCE_VALUES"
}

ensure_namespace() {
    if kubectl get namespace "$NAMESPACE" >/dev/null 2>&1; then
        echo "Namespace '$NAMESPACE' already exists."
    else
        echo "Creating namespace '$NAMESPACE'..."
        deployment_run_visible kubectl create namespace "$NAMESPACE"
    fi
}

helm_application_chart() {
    local paused="$1" bootstrap_run_id="$2"
    shift 2
    helm "$@" "$APPLICATION_RELEASE_NAME" "$APPLICATION_CHART_DIR" \
        --namespace "$NAMESPACE" \
        -f "$GENERATED_VALUES" \
        -f "$GENERATED_RUNTIME_VALUES" \
        -f "$GENERATED_PERSISTENCE_VALUES" \
        -f "$GENERATED_SECRETS_VALUES" \
        "${SANDBOX_POLICY_ARGS[@]}" \
        --set global.businessPaused="$paused" \
        --set-string global.bootstrapRunId="$bootstrap_run_id" \
        --set nexent-runtime.replicaCount="$RUNTIME_REPLICAS" \
        --set global.systemBootstrapTimeoutSeconds="$((K8S_WAIT_TIMEOUT_SECONDS * 3))" \
        --set nexent-openssh.enabled="$ENABLE_OPENSSH" \
        --set nexent-common.secrets.ssh.username="$SSH_USERNAME" \
        --set nexent-common.secrets.ssh.password="$SSH_PASSWORD"
}

helm_upgrade_application_release() {
    deployment_run_visible helm_application_chart "$1" "$2" upgrade --install
}

validate_application_release() {
    local bootstrap_run_id="$1" paused
    for paused in true false; do
        helm_application_chart "$paused" "$bootstrap_run_id" template >/dev/null || return 1
    done
}

stop_runtime_deploy_lock() {
    if [ -n "${deployment_db_write:-}" ]; then
        exec {deployment_db_write}>&-
    fi
    if [ -n "${deployment_db_read:-}" ]; then
        exec {deployment_db_read}<&-
    fi
    kill "$deployment_db_pid" 2>/dev/null || true
    wait "$deployment_db_pid" 2>/dev/null || true
}

runtime_deploy_db_query() {
    local result
    printf '%s\n' "$1" >&"$deployment_db_write" &&
        IFS= read -r -t "$K8S_WAIT_TIMEOUT_SECONDS" -u "$deployment_db_read" result &&
        printf '%s\n' "$result"
}

start_runtime_deploy_lock() {
    local password
    password=$(env_or_default NEXENT_POSTGRES_PASSWORD "nexent@4321") || return 1
    coproc RUNTIME_DEPLOY_DB {
        exec kubectl exec -i -n "$NAMESPACE" deployment/nexent-postgresql -c postgresql -- \
            sh -c 'IFS= read -r PGPASSWORD || exit 1; export PGPASSWORD PGCONNECT_TIMEOUT=10; exec "$@"' \
            runtime-deploy-lock psql -X -qAt -w -v ON_ERROR_STOP=1 \
            -h "${POSTGRES_HOST:-nexent-postgresql}" -p "${POSTGRES_PORT:-5432}" \
            -U "${POSTGRES_USER:-root}" -d "${POSTGRES_DB:-nexent}"
    }
    deployment_db_pid="${RUNTIME_DEPLOY_DB_PID:-}"
    [ -n "$deployment_db_pid" ] || return 1
    trap 'stop_runtime_deploy_lock' EXIT
    trap 'exit 1' HUP INT TERM
    trap '' PIPE
    exec {deployment_db_write}>&"${RUNTIME_DEPLOY_DB[1]}" || return 1
    exec {deployment_db_read}<&"${RUNTIME_DEPLOY_DB[0]}" || return 1

    [[ "$password" != *$'\n'* ]] && printf '%s\n' "$password" >&"$deployment_db_write" || return 1
    if ! deployment_db_owner=$(runtime_deploy_db_query "SELECT CASE WHEN pg_try_advisory_lock(hashtextextended('nexent:runtime:deployment', 0)) THEN pg_backend_pid()::text ELSE 'busy' END;"); then
        echo "Error: could not establish the Runtime deployment lock." >&2
        return 1
    fi
    if ! [[ "$deployment_db_owner" =~ ^[0-9]+$ ]]; then
        echo "Error: another application deployment holds the Runtime deployment lock." >&2
        return 1
    fi
}

require_runtime_deploy_lock() {
    local owner
    if ! owner=$(runtime_deploy_db_query "SELECT pg_backend_pid() WHERE EXISTS (SELECT 1 FROM pg_locks WHERE locktype = 'advisory' AND pid = pg_backend_pid() AND granted);") ||
        [ "$owner" != "$deployment_db_owner" ]; then
        echo "Error: Runtime deployment lock could not be verified." >&2
        return 1
    fi
}

require_previous_deployment_jobs_stopped() {
    # An older release may still have a maintenance Job writing shared data.
    local selector="app in (nexent-system-bootstrap,nexent-runtime-maintenance),app.kubernetes.io/instance=$APPLICATION_RELEASE_NAME"
    if [ -n "${NEXENT_UPGRADE_DIR:-}" ]; then
        selector="app in (nexent-system-bootstrap,nexent-runtime-maintenance,nexent-sql-migrate),app.kubernetes.io/instance=$APPLICATION_RELEASE_NAME"
    fi
    local jobs pods name complete failed phase
    jobs=$(kubectl get jobs -n "$NAMESPACE" -l "$selector" -o \
        'jsonpath={range .items[*]}{.metadata.name}{":"}{.status.conditions[?(@.type=="Complete")].status}{":"}{.status.conditions[?(@.type=="Failed")].status}{"\n"}{end}') || return 1
    while IFS=: read -r name complete failed; do
        if [ -n "$name" ] && [ "$complete" != True ] && [ "$failed" != True ]; then
            echo "Error: previous deployment Job $NAMESPACE/$name is not terminal." >&2
            return 1
        fi
    done <<< "$jobs"

    pods=$(kubectl get pods -n "$NAMESPACE" -l "$selector" -o \
        'jsonpath={range .items[*]}{.metadata.name}{":"}{.status.phase}{"\n"}{end}') || return 1
    while IFS=: read -r name phase; do
        if [ -n "$name" ] && [ "$phase" != Succeeded ] && [ "$phase" != Failed ]; then
            echo "Error: previous deployment Pod $NAMESPACE/$name is not terminal." >&2
            return 1
        fi
    done <<< "$pods"
}

stop_old_business_workloads() {
    local deployment found pods elapsed state generation observed desired replicas reconciled
    local business=(nexent-gateway nexent-web nexent-northbound nexent-config nexent-runtime nexent-mcp nexent-data-process)
    local -A existing=()
    for deployment in "${business[@]}"; do
        found=$(kubectl get deployment "$deployment" -n "$NAMESPACE" --ignore-not-found -o name) || return 1
        [ -z "$found" ] || existing[$deployment]=1
    done
    for deployment in "${business[@]}"; do
        [ -n "${existing[$deployment]:-}" ] || continue
        deployment_run_visible kubectl scale "deployment/$deployment" -n "$NAMESPACE" --replicas=0 || return 1
    done
    for deployment in "${business[@]}"; do
        elapsed=0
        while true; do
            reconciled=true
            if [ -n "${existing[$deployment]:-}" ]; then
                state=$(kubectl get deployment "$deployment" -n "$NAMESPACE" -o \
                    'jsonpath={.metadata.generation}:{.status.observedGeneration}:{.spec.replicas}:{.status.replicas}') || return 1
                IFS=: read -r generation observed desired replicas <<< "$state"
                if ! [[ "$generation" =~ ^[1-9][0-9]*$ && "$observed" = "$generation" &&
                    "$desired" = 0 && "${replicas:-0}" = 0 ]]; then
                    reconciled=false
                fi
            fi
            if [ "$reconciled" = true ]; then
                pods=$(kubectl get pods -n "$NAMESPACE" -l "app=$deployment" -o name) || return 1
                [ -n "$pods" ] || break
            fi
            if [ "$elapsed" -ge "$K8S_WAIT_TIMEOUT_SECONDS" ]; then
                echo "Error: old $deployment Pods did not stop; migration will not run until scale-to-zero is reconciled and no Pods remain." >&2
                return 1
            fi
            sleep 2
            elapsed=$((elapsed + 2))
        done
    done
}

bootstrap_job_failed() {
    local job="$1"
    deployment_run_logged kubectl logs -n "$NAMESPACE" "job/$job" --all-containers=true \
        --request-timeout="${K8S_WAIT_TIMEOUT_SECONDS}s" >&2 || true
    deployment_run_visible kubectl delete job "$job" -n "$NAMESPACE" --wait=true --timeout="${K8S_WAIT_TIMEOUT_SECONDS}s" || true
    if [ -n "${NEXENT_UPGRADE_DIR:-}" ]; then
        deployment_error "System Agent bootstrap failed. The existing application release was not replaced."
    else
        deployment_error "Error: system Agent bootstrap failed. Business workloads remain paused."
    fi
    return 1
}

run_system_agent_bootstrap() {
    local bootstrap_run_id="$1" replicas="${2:-1}" jobs job pod status elapsed
    jobs=$(kubectl get jobs -n "$NAMESPACE" \
        -l "app=nexent-system-bootstrap,app.kubernetes.io/instance=$APPLICATION_RELEASE_NAME,nexent.io/bootstrap-run-id=$bootstrap_run_id" \
        --sort-by=.metadata.creationTimestamp \
        -o 'jsonpath={range .items[*]}{.metadata.name}{"\n"}{end}') || return 1
    job=$(printf '%s\n' "$jobs" | sed -n '$p')
    if [ -z "$job" ]; then
        echo "Error: no system Agent bootstrap Job was created." >&2
        return 1
    fi
    elapsed=0
    while true; do
        status=$(kubectl get job "$job" -n "$NAMESPACE" -o 'jsonpath={.status.failed}') || { bootstrap_job_failed "$job"; return 1; }
        if [ "${status:-0}" -gt 0 ] || [ "$elapsed" -ge "$K8S_WAIT_TIMEOUT_SECONDS" ]; then
            bootstrap_job_failed "$job"
            return 1
        fi
        pod=$(kubectl get pods -n "$NAMESPACE" -l "job-name=$job" \
            -o 'jsonpath={range .items[?(@.status.containerStatuses[0].ready==true)]}{.metadata.name}{"\n"}{end}') || { bootstrap_job_failed "$job"; return 1; }
        pod=$(printf '%s\n' "$pod" | sed -n '$p')
        [ -z "$pod" ] || break
        sleep 2
        elapsed=$((elapsed + 2))
    done
    if [ "$replicas" -gt 1 ]; then
        require_runtime_shared_storage || { bootstrap_job_failed "$job"; return 1; }
    fi
    deployment_log "Synchronizing official skills and initializing the database and system Agents..."
    require_runtime_deploy_lock || return 1
    sync_official_skills_to_workspace "$pod" || { bootstrap_job_failed "$job"; return 1; }
    require_runtime_deploy_lock || return 1
    deployment_run_visible kubectl exec -n "$NAMESPACE" "$pod" -c nexent-management -- \
        sh -c ': > /tmp/nexent-bootstrap-start' || { bootstrap_job_failed "$job"; return 1; }
    elapsed=0
    while true; do
        status=$(kubectl get job "$job" -n "$NAMESPACE" -o 'jsonpath={.status.succeeded}:{.status.failed}') || { bootstrap_job_failed "$job"; return 1; }
        case "$status" in
            1:*)
                if [ -n "${NEXENT_DEPLOY_LOG_FILE:-}" ]; then
                    deployment_run_logged kubectl logs -n "$NAMESPACE" "job/$job" --all-containers=true \
                        --request-timeout="${K8S_WAIT_TIMEOUT_SECONDS}s" ||
                        deployment_warn "Could not collect the completed bootstrap Job logs for $job."
                fi
                return 0
                ;;
            *:[1-9]*) bootstrap_job_failed "$job"; return 1 ;;
        esac
        if [ "$elapsed" -ge "$K8S_WAIT_TIMEOUT_SECONDS" ]; then
            bootstrap_job_failed "$job"
            return 1
        fi
        sleep 2
        elapsed=$((elapsed + 2))
    done
}

require_runtime_rwx_claim() {
    local claim="$1" pvc pv volume pvc_modes pv_modes volume_mode phase local_path
    if ! pvc=$(kubectl get pvc "$claim" -n "$NAMESPACE" -o \
        'jsonpath={.status.phase}:{.spec.volumeName}:{range .spec.accessModes[*]}{@}{","}{end}:{.spec.volumeMode}'); then
        echo "Error: cannot inspect shared Runtime claim $NAMESPACE/$claim." >&2
        return 1
    fi
    IFS=: read -r phase volume pvc_modes volume_mode <<< "$pvc"
    if [ "$phase" != "Bound" ] || [ -z "$volume" ] || [[ ",$pvc_modes" != *,ReadWriteMany,* ]] || \
        [ "${volume_mode:-Filesystem}" != "Filesystem" ]; then
        echo "Error: Runtime claim $NAMESPACE/$claim must be Bound with ReadWriteMany access and Filesystem volume mode." >&2
        return 1
    fi
    if ! pv=$(kubectl get pv "$volume" -o \
        'jsonpath={.status.phase}:{range .spec.accessModes[*]}{@}{","}{end}:{.spec.volumeMode}:{.spec.local.path}'); then
        echo "Error: cannot inspect volume $volume bound to Runtime claim $NAMESPACE/$claim." >&2
        return 1
    fi
    IFS=: read -r phase pv_modes volume_mode local_path <<< "$pv"
    if [ "$phase" != "Bound" ] || [[ ",$pv_modes" != *,ReadWriteMany,* ]] || \
        [ "${volume_mode:-Filesystem}" != "Filesystem" ]; then
        echo "Error: Runtime volume $volume must be Bound with ReadWriteMany access and Filesystem volume mode." >&2
        return 1
    fi
    if [ -n "$local_path" ]; then
        echo "Error: Runtime volume $volume uses spec.local. Select a shared RWX volume." >&2
        return 1
    fi
}

require_runtime_shared_storage() {
    local claim configured_claim
    for claim in nexent-workspace nexent-skills nexent-logs nexent-memory-plugins nexent-trajectory; do
        configured_claim="$claim"
        case "$claim" in
            nexent-workspace|nexent-skills|nexent-logs)
                configured_claim=$(persistence_existing_claim "$claim")
                configured_claim="${configured_claim:-$claim}"
                ;;
        esac
        require_runtime_rwx_claim "$configured_claim" || return 1
    done
}

# Render only per-run inputs. The live release, its Secrets and its mounted
# SQL manifest remain unchanged until the Job has completed successfully.
render_upgrade_job() {
    local run_id="$1"
    helm_application_chart false "$run_id" template \
        --set-string "global.upgradeSuffix=-$run_id" \
        --show-only charts/nexent-common/templates/configmap.yaml \
        --show-only charts/nexent-common/templates/init-sql-configmap.yaml \
        --show-only charts/nexent-common/templates/env-secrets.yaml \
        --show-only charts/nexent-common/templates/secrets.yaml \
        --show-only charts/nexent-config/templates/bootstrap-job.yaml
}

cleanup_upgrade_job() {
    local manifest="$1" status="$2"
    if ! kubectl delete -n "$NAMESPACE" -f "$manifest" --ignore-not-found --wait=true --timeout="${K8S_WAIT_TIMEOUT_SECONDS}s" >/dev/null; then
        deployment_error "Check remaining bootstrap resources, including Secrets, for $bootstrap_run_id."
        status=1
    fi
    rm -f -- "$manifest"
    exit "$status"
}

run_upgrade_job() {
    (
        local manifest
        manifest=$(mktemp) || return 1
        trap 'rm -f -- "$manifest"' EXIT
        render_upgrade_job "$bootstrap_run_id" > "$manifest" || return 1
        require_runtime_deploy_lock || return 1
        # kubectl create may have created a subset of the uniquely named inputs.
        trap 'cleanup_upgrade_job "$manifest" "$?"' EXIT
        trap 'exit 1' HUP INT TERM
        kubectl create -n "$NAMESPACE" -f "$manifest" || return 1
        run_system_agent_bootstrap "$bootstrap_run_id" "$RUNTIME_REPLICAS" || return 1
        require_runtime_deploy_lock || return 1
    )
}

activate_upgrade_release() {
    require_runtime_deploy_lock || return 1
    recreate_legacy_nexent_secret_for_helm_management || return 1
    deployment_run_visible helm_application_chart false "" upgrade || return 1
    require_runtime_deploy_lock || return 1
    wait_for_nexent_ready || return 1
    require_runtime_deploy_lock || return 1
}

deploy_application_release() {
    (
        set -o pipefail
        local bootstrap_run_id='' deployment_db_read deployment_db_write deployment_db_pid deployment_db_owner
        if [ "${DIRECT_UPGRADE:-false}" = "true" ] && deployment_csv_contains "$DEPLOYMENT_COMPONENTS" "application"; then
            helm_application_chart false "" template >/dev/null || return 1
            start_runtime_deploy_lock || return 1
            require_direct_upgrade_target || return 1
            require_previous_deployment_jobs_stopped || return 1
            if [ "$RUNTIME_REPLICAS" -gt 1 ]; then
                require_runtime_shared_storage || return 1
            fi
            require_runtime_deploy_lock || return 1
            deployment_run_visible helm_application_chart false "" upgrade || return 1
            deployment_log "Waiting for the application workloads..."
            require_runtime_deploy_lock || return 1
            wait_for_nexent_ready || return 1
            require_runtime_deploy_lock || return 1
            return 0
        fi
        if deployment_csv_contains "$DEPLOYMENT_COMPONENTS" "application"; then
            if ! IFS= read -r bootstrap_run_id < /proc/sys/kernel/random/uuid; then
                bootstrap_run_id=$(uuidgen | tr '[:upper:]' '[:lower:]') || return 1
            fi
        fi
        if [ -n "${NEXENT_UPGRADE_DIR:-}" ]; then
            helm_application_chart false "" template >/dev/null || return 1
            render_upgrade_job "$bootstrap_run_id" >/dev/null || return 1
            start_runtime_deploy_lock || return 1
            require_direct_upgrade_target || return 1
            require_previous_deployment_jobs_stopped || return 1
            if [ "$RUNTIME_REPLICAS" -gt 1 ]; then
                require_runtime_shared_storage || return 1
            fi
            require_runtime_deploy_lock || return 1
            upgrade_application kubernetes run_upgrade_job activate_upgrade_release || return 1
            return 0
        fi
        validate_application_release "$bootstrap_run_id" || return 1
        if [ -n "$bootstrap_run_id" ]; then
            start_runtime_deploy_lock || return 1
            require_previous_deployment_jobs_stopped || return 1
            require_runtime_deploy_lock || return 1
            if [ "$RUNTIME_REPLICAS" -gt 1 ] && [ "$PERSISTENCE_MODE" = "existing" ]; then
                require_runtime_shared_storage || return 1
                require_runtime_deploy_lock || return 1
            fi
            deployment_log "Stopping old application workloads for bootstrap..."
            stop_old_business_workloads || return 1
            require_runtime_deploy_lock || return 1
            helm_upgrade_application_release true "$bootstrap_run_id" || return 1
            require_runtime_deploy_lock || return 1
            run_system_agent_bootstrap "$bootstrap_run_id" "$RUNTIME_REPLICAS" || return 1
            require_runtime_deploy_lock || return 1
        fi
        helm_upgrade_application_release false "" || return 1
        if [ -n "$bootstrap_run_id" ]; then
            require_runtime_deploy_lock || return 1
        fi
        deployment_log "Waiting for the application workloads..."
        wait_for_nexent_ready || return 1
    )
}

helm_upgrade_infrastructure_release() {
    local deployment=nexent-elasticsearch state owner owner_namespace strategy uid patch
    state=$(kubectl get deployment "$deployment" -n "$NAMESPACE" --ignore-not-found -o \
        'jsonpath={.metadata.annotations.meta\.helm\.sh/release-name}:{.metadata.annotations.meta\.helm\.sh/release-namespace}:{.spec.strategy.type}:{.metadata.uid}') || return 1
    IFS=: read -r owner owner_namespace strategy uid <<< "$state"
    if [[ "$owner" == "$INFRASTRUCTURE_RELEASE_NAME" && "$owner_namespace" == "$NAMESPACE" && "$strategy" == RollingUpdate ]]; then
        # Server-side apply can retain API-defaulted rollingUpdate fields, which are invalid for Recreate.
        patch=$(printf '{"metadata":{"uid":"%s"},"spec":{"strategy":{"type":"Recreate","rollingUpdate":null}}}' "$uid")
        deployment_run_visible kubectl patch deployment "$deployment" -n "$NAMESPACE" \
            --type=merge --field-manager=helm -p "$patch" || return 1
    fi
    deployment_run_visible helm upgrade --install "$INFRASTRUCTURE_RELEASE_NAME" "$INFRASTRUCTURE_CHART_DIR" \
        --namespace "$NAMESPACE" \
        -f "$INFRASTRUCTURE_GENERATED_VALUES" \
        -f "$INFRASTRUCTURE_GENERATED_RUNTIME_VALUES" \
        -f "$INFRASTRUCTURE_GENERATED_PERSISTENCE_VALUES" \
        -f "$INFRASTRUCTURE_GENERATED_SECRETS_VALUES"
}

wait_for_deployment_ready() {
    local deployment="$1"
    deployment_run_visible kubectl rollout status "deployment/${deployment}" -n "$NAMESPACE" --timeout="${K8S_WAIT_TIMEOUT_SECONDS}s"
}

release_scope_includes_infrastructure() {
    [ "$RELEASE_SCOPE" = "all" ] || [ "$RELEASE_SCOPE" = "infrastructure" ]
}

release_scope_includes_nexent() {
    [ "$RELEASE_SCOPE" = "all" ] || [ "$RELEASE_SCOPE" = "nexent" ]
}

validate_official_skills_source() {
    local archive
    local archive_count=0

    if [ ! -d "$OFFICIAL_SKILLS_SOURCE_DIR" ]; then
        echo "Error: official skills directory not found: $OFFICIAL_SKILLS_SOURCE_DIR"
        return 1
    fi

    for archive in "$OFFICIAL_SKILLS_SOURCE_DIR"/*.zip; do
        [ -f "$archive" ] || continue
        if [ ! -r "$archive" ]; then
            echo "Error: official skill archive is not readable: $archive"
            return 1
        fi
        archive_count=$((archive_count + 1))
    done

    if [ "$archive_count" -eq 0 ]; then
        echo "Error: no official skill archives found in $OFFICIAL_SKILLS_SOURCE_DIR"
        return 1
    fi
}

official_skills_source_manifest() {
    (
        cd "$OFFICIAL_SKILLS_SOURCE_DIR" || exit 1
        sha256sum ./*.zip | LC_ALL=C sort
    )
}

find_ready_config_pod() {
    local ready_pods

    ready_pods=$(kubectl get pods -n "$NAMESPACE" \
        -l app=nexent-config \
        --field-selector=status.phase=Running \
        --sort-by=.metadata.creationTimestamp \
        -o 'jsonpath={range .items[?(@.status.containerStatuses[0].ready==true)]}{.metadata.name}{"\n"}{end}' \
        2>/dev/null) || return 1
    printf '%s\n' "$ready_pods" | sed -n '$p'
}

publish_shared_workbench() {
    # Explicit/manual publication helper; normal deployment uses the bootstrap Job.
    local config_pod
    config_pod=$(find_ready_config_pod) || return 1
    if [ -z "$config_pod" ]; then
        echo "Error: no Ready nexent-config pod is available for Workbench publication." >&2
        return 1
    fi

    # A Ready config pod has completed SQL migrations; use its release environment.
    echo "Initializing and publishing shared Workbench..."
    if ! kubectl exec -n "$NAMESPACE" "$config_pod" -c nexent-management -- sh -c \
        'cd /opt/backend && python -m management.services.agent.system.initialize && python -m management.services.agent.system.release'; then
        echo "Error: shared Workbench initialization or publication failed." >&2
        return 1
    fi
}

sync_official_skills_to_workspace() {
    local config_pod
    local expected_manifest
    local actual_manifest
    local staging_dir="/mnt/nexent/.official-skills-zip.staging"
    local backup_dir="/mnt/nexent/.official-skills-zip.backup"

    config_pod="${1:-}"
    if [ -z "$config_pod" ]; then
        config_pod=$(find_ready_config_pod) || return 1
    fi
    if [ -z "$config_pod" ]; then
        echo "Error: no Ready nexent-config pod is available for official skills synchronization."
        return 1
    fi

    expected_manifest=$(official_skills_source_manifest) || {
        echo "Error: failed to calculate the official skills source manifest."
        return 1
    }

    if ! deployment_run_visible kubectl exec -n "$NAMESPACE" "$config_pod" -- sh -c '
        set -e
        staging_dir="$1"
        target_dir="$2"
        backup_dir="$3"
        rm -rf "$staging_dir"
        if [ -e "$backup_dir" ] || [ -L "$backup_dir" ]; then
            if [ -e "$target_dir" ] || [ -L "$target_dir" ]; then
                rm -rf "$backup_dir"
            else
                mv "$backup_dir" "$target_dir"
            fi
        fi
        mkdir -p "$staging_dir"
    ' _ "$staging_dir" "$OFFICIAL_SKILLS_TARGET_DIR" "$backup_dir"; then
        echo "Error: failed to prepare the official skills staging directory."
        return 1
    fi

    if ! deployment_run_visible kubectl cp "$OFFICIAL_SKILLS_SOURCE_DIR/." \
        "$NAMESPACE/$config_pod:$staging_dir"; then
        kubectl exec -n "$NAMESPACE" "$config_pod" -- rm -rf "$staging_dir" "$backup_dir" >/dev/null 2>&1 || true
        echo "Error: failed to copy official skills to the workspace PVC."
        return 1
    fi

    if ! deployment_run_visible kubectl exec -n "$NAMESPACE" "$config_pod" -- sh -c '
        find "$1" -mindepth 1 -maxdepth 1 \( ! -type f -o ! -name "*.zip" \) -exec rm -rf {} +
        chmod 0755 "$1"
        chmod 0644 "$1"/*.zip
    ' _ "$staging_dir"; then
        kubectl exec -n "$NAMESPACE" "$config_pod" -- rm -rf "$staging_dir" "$backup_dir" >/dev/null 2>&1 || true
        echo "Error: failed to set permissions on the copied official skills."
        return 1
    fi

    actual_manifest=$(kubectl exec -n "$NAMESPACE" "$config_pod" -- sh -c \
        'cd "$1" && sha256sum ./*.zip | LC_ALL=C sort' \
        _ "$staging_dir") || {
        kubectl exec -n "$NAMESPACE" "$config_pod" -- rm -rf "$staging_dir" "$backup_dir" >/dev/null 2>&1 || true
        echo "Error: failed to calculate the copied official skills manifest."
        return 1
    }

    if [ "$actual_manifest" != "$expected_manifest" ]; then
        kubectl exec -n "$NAMESPACE" "$config_pod" -- rm -rf "$staging_dir" "$backup_dir" >/dev/null 2>&1 || true
        echo "Error: copied official skills failed SHA-256 verification."
        return 1
    fi

    if ! deployment_run_visible kubectl exec -n "$NAMESPACE" "$config_pod" -- sh -c '
        set -e
        staging_dir="$1"
        target_dir="$2"
        backup_dir="$3"
        rm -rf "$backup_dir"
        if [ -e "$target_dir" ] || [ -L "$target_dir" ]; then
            mv "$target_dir" "$backup_dir"
        fi
        if mv "$staging_dir" "$target_dir"; then
            rm -rf "$backup_dir" || true
        else
            if [ -e "$backup_dir" ] || [ -L "$backup_dir" ]; then
                mv "$backup_dir" "$target_dir"
            fi
            exit 1
        fi
    ' _ "$staging_dir" "$OFFICIAL_SKILLS_TARGET_DIR" "$backup_dir"; then
        kubectl exec -n "$NAMESPACE" "$config_pod" -- rm -rf "$staging_dir" >/dev/null 2>&1 || true
        echo "Error: failed to activate the copied official skills; the previous version was preserved."
        return 1
    fi

    echo "Official skills synchronized to $OFFICIAL_SKILLS_TARGET_DIR ($config_pod)."
}

helm_release_exists() {
    local release_name="$1"
    helm status "$release_name" --namespace "$NAMESPACE" >/dev/null 2>&1
}

require_direct_upgrade_target() {
    local state owner owner_namespace replicas upgrade_flag=--direct-upgrade
    if [ -n "${NEXENT_UPGRADE_DIR:-}" ]; then upgrade_flag="An upgrade"; fi
    if ! helm_release_exists "$APPLICATION_RELEASE_NAME"; then
        echo "Error: $upgrade_flag requires an existing '$APPLICATION_RELEASE_NAME' Helm release. Use the default deployment for initial setup." >&2
        return 1
    fi

    if state=$(kubectl get deployment nexent-config -n "$NAMESPACE" -o \
        'jsonpath={.metadata.annotations.meta\.helm\.sh/release-name}:{.metadata.annotations.meta\.helm\.sh/release-namespace}:{.spec.replicas}'); then
        IFS=: read -r owner owner_namespace replicas <<< "$state"
        if [[ "$owner" = "$APPLICATION_RELEASE_NAME" && "$owner_namespace" = "$NAMESPACE" && "$replicas" =~ ^[1-9][0-9]*$ ]]; then
            return 0
        fi
    fi
    echo "Error: $upgrade_flag requires an active nexent-config Deployment owned by the '$APPLICATION_RELEASE_NAME' Helm release. Use the default deployment to complete bootstrap." >&2
    return 1
}

reject_legacy_single_release() {
    local manifest
    if ! helm_release_exists "$APPLICATION_RELEASE_NAME"; then
        return 0
    fi

    if ! manifest="$(helm get manifest "$APPLICATION_RELEASE_NAME" --namespace "$NAMESPACE" 2>/dev/null)"; then
        echo "Error: unable to inspect the existing '$APPLICATION_RELEASE_NAME' release for legacy infrastructure ownership."
        return 1
    fi
    if printf '%s\n' "$manifest" | grep -Eq '^[[:space:]]*name:[[:space:]]+nexent-elasticsearch[[:space:]]*$'; then
        echo "Error: the existing '$APPLICATION_RELEASE_NAME' release still manages infrastructure resources."
        echo "Automatic migration from the legacy single release is not supported; use a fresh deployment."
        return 1
    fi
}

require_infrastructure_release() {
    if helm_release_exists "$INFRASTRUCTURE_RELEASE_NAME"; then
        return 0
    fi
    echo "Error: infrastructure release '$INFRASTRUCTURE_RELEASE_NAME' does not exist in namespace '$NAMESPACE'."
    echo "Deploy it first with --release-scope infrastructure or --release-scope all."
    return 1
}

wait_for_infrastructure_ready() {
    local deployment
    for deployment in nexent-elasticsearch nexent-postgresql nexent-redis nexent-minio; do
        deployment_run_logged printf 'Waiting for %s...\n' "$deployment"
        if ! wait_for_deployment_ready "$deployment"; then
            deployment_error "$deployment did not become ready within ${K8S_WAIT_TIMEOUT_SECONDS}s."
            return 1
        fi
        deployment_run_logged printf '%s is ready.\n' "$deployment"
    done
}

wait_for_nexent_ready() {
    local deployments=""
    local deployment

    if deployment_csv_contains "$DEPLOYMENT_COMPONENTS" "application"; then
        deployments="nexent-config nexent-runtime nexent-mcp nexent-gateway nexent-web nexent-ops"
    fi
    if deployment_csv_contains "$DEPLOYMENT_COMPONENTS" "terminal"; then
        deployments="$deployments nexent-openssh"
    fi
    if deployment_csv_contains "$DEPLOYMENT_COMPONENTS" "monitoring"; then
        deployments="$deployments nexent-otel-collector"
        case "$DEPLOYMENT_MONITORING_PROVIDER" in
            phoenix) deployments="$deployments nexent-phoenix" ;;
            langfuse) deployments="$deployments nexent-langfuse-postgres nexent-langfuse-clickhouse nexent-langfuse-minio nexent-langfuse-redis nexent-langfuse-web nexent-langfuse-worker" ;;
        esac
    fi

    for deployment in $deployments; do
        deployment_run_logged printf 'Waiting for %s...\n' "$deployment"
        if ! wait_for_deployment_ready "$deployment"; then
            deployment_error "$deployment did not become ready within ${K8S_WAIT_TIMEOUT_SECONDS}s."
            return 1
        fi
        deployment_run_logged printf '%s is ready.\n' "$deployment"
    done
}

recreate_legacy_nexent_secret_for_helm_management() {
    local managers
    if ! kubectl get secret nexent-secrets -n "$NAMESPACE" >/dev/null 2>&1; then
        return 0
    fi

    managers=$(kubectl get secret nexent-secrets -n "$NAMESPACE" -o jsonpath='{range .metadata.managedFields[*]}{.manager}{"\n"}{end}' 2>/dev/null || true)
    if printf '%s\n' "$managers" | grep -qx 'kubectl-patch'; then
        echo "Recreating legacy nexent-secrets so Helm owns all Secret fields..."
        deployment_run_visible kubectl delete secret nexent-secrets -n "$NAMESPACE"
    fi
}

# Select deployment version (speed or full)
select_deployment_version() {
    echo "=========================================="
    echo "  Deployment Version Selection"
    echo "=========================================="
    echo "Please select deployment version:"
    echo "   1) Speed version - Explicit unauthenticated demo mode"
    echo "   2) Full version - Local account authentication enabled"

    if [ -n "$DEPLOYMENT_VERSION" ]; then
        version_choice="$DEPLOYMENT_VERSION"
        echo "Using deployment-version from argument: $version_choice"
    else
        load_deploy_options
        if [ -n "$DEPLOYMENT_VERSION" ]; then
            version_choice="$DEPLOYMENT_VERSION"
            echo "Using saved deployment-version: $version_choice"
        else
            read -p "Enter your choice [1/2] (default: 1): " version_choice
        fi
    fi

    version_choice=$(sanitize_input "$version_choice")
    VERSION_CHOICE_SAVED="${version_choice}"

    case $version_choice in
        2|"full")
            export DEPLOYMENT_VERSION="full"
            echo "Selected complete version"
            ;;
        1|"speed"|*)
            export DEPLOYMENT_VERSION="speed"
            echo "Selected speed version"
            ;;
    esac

    # Legacy helper retained for compatibility; generated values carry the effective version.

    echo ""
    echo "--------------------------------"
    echo ""
}

# Local JWT authentication helpers

decode_base64() {
    if base64 --help 2>&1 | grep -q -- '--decode'; then
        base64 --decode
    else
        base64 -D
    fi
}

get_existing_secret_value() {
    local key="$1"
    local secret_name="${2:-nexent-secrets}"
    local encoded_value
    encoded_value=$(kubectl get secret "$secret_name" -n "$NAMESPACE" -o jsonpath="{.data.${key}}" 2>/dev/null || true)
    if [ -z "$encoded_value" ]; then
        return 1
    fi

    printf '%s' "$encoded_value" | decode_base64
}


load_existing_minio_secrets() {
    local existing_access_key
    local existing_secret_key

    existing_access_key="$(get_existing_secret_value "MINIO_ACCESS_KEY" "nexent-infrastructure-secrets")" || return 1
    existing_secret_key="$(get_existing_secret_value "MINIO_SECRET_KEY" "nexent-infrastructure-secrets")" || return 1

    if [ -z "$existing_access_key" ] || [ -z "$existing_secret_key" ]; then
        return 1
    fi

    MINIO_ACCESS_KEY="$existing_access_key"
    MINIO_SECRET_KEY="$existing_secret_key"
    return 0
}

load_existing_elasticsearch_api_key() {
    local existing_api_key
    existing_api_key="$(get_existing_secret_value "ELASTICSEARCH_API_KEY")" || return 1
    [ -n "$existing_api_key" ] || return 1
    ELASTICSEARCH_API_KEY="$existing_api_key"
    return 0
}

# Generate or reuse the independent application JWT signing key
generate_auth_secret() {
    if [ "${DEPLOYMENT_ROTATE_SECRETS:-false}" = "true" ]; then
        JWT_SECRET="$(openssl rand -base64 32 | tr -d '[:space:]')"
    fi
    if [ -z "${JWT_SECRET:-}" ]; then
        JWT_SECRET="$(get_existing_secret_value JWT_SECRET)" || true
    fi
    if [ -z "${JWT_SECRET:-}" ]; then
        JWT_SECRET="$(openssl rand -base64 32 | tr -d '[:space:]')"
    fi
    export JWT_SECRET
}

# Pull MCP Docker image to local host (best-effort)
pull_mcp_image() {
    # Locally imported Kubernetes images may exist only in containerd.
    if [ "${NEXENT_DEPLOYMENT_OFFLINE:-false}" = true ] && [ -z "${DEPLOYMENT_IMAGE_REGISTRY_PREFIX:-}" ]; then
        return 0
    fi
    echo "=========================================="
    echo "  MCP Image Pull"
    echo "=========================================="

    # Use image from environment, fallback to default image
    local image="${NEXENT_MCP_DOCKER_IMAGE:-nexent/nexent-mcp}"
    local image_tail="${image##*/}"
    local mcp_image_name="$image"
    if [[ "$image_tail" != *:* ]]; then
        mcp_image_name="${image}:${APP_VERSION:-latest}"
    fi
    deployment_run_logged printf 'Checking MCP image: %s\n' "$mcp_image_name"

    if ! command -v docker >/dev/null 2>&1; then
        echo "Warning: Docker is not installed or not in PATH, skipping MCP image pull."
        echo ""
        echo "--------------------------------"
        echo ""
        return 0
    fi

    # Pull image only when not present locally
    if docker image inspect "${mcp_image_name}" >/dev/null 2>&1; then
        echo "MCP image already exists locally, skipping pull."
    elif [ "$DEPLOYMENT_IMAGE_SOURCE" = "local-latest" ]; then
        echo "Warning: MCP local image not found: ${mcp_image_name}"
        echo "Build or load it locally before using --image-source local-latest."
    else
        echo "MCP image not found locally, pulling..."
        if deployment_run_visible docker pull "${mcp_image_name}"; then
            echo "MCP image pulled successfully."
        else
            echo "Warning: Failed to pull MCP image, but deployment will continue."
            echo "You can pull it manually later: docker pull ${mcp_image_name}"
        fi
    fi

    echo ""
    echo "--------------------------------"
    echo ""
}

# Pull sandbox Docker image to local host (best-effort)
pull_sandbox_image() {
    # Locally imported Kubernetes images may exist only in containerd.
    if [ "${NEXENT_DEPLOYMENT_OFFLINE:-false}" = true ] && [ -z "${DEPLOYMENT_IMAGE_REGISTRY_PREFIX:-}" ]; then
        return 0
    fi
    echo "=========================================="
    echo "  Sandbox Image Pull"
    echo "=========================================="

    local image="${NEXENT_SANDBOX_IMAGE:-nexent/nexent-sandbox}"
    local image_tail="${image##*/}"
    local sandbox_image_name="$image"
    if [[ "$image_tail" != *:* ]]; then
        sandbox_image_name="${image}:${APP_VERSION:-latest}"
    fi
    deployment_run_logged printf 'Checking sandbox image: %s\n' "$sandbox_image_name"

    if ! command -v docker >/dev/null 2>&1; then
        echo "Warning: Docker is not installed or not in PATH, skipping sandbox image pull."
        echo ""
        echo "--------------------------------"
        echo ""
        return 0
    fi

    if docker image inspect "${sandbox_image_name}" >/dev/null 2>&1; then
        echo "Sandbox image already exists locally, skipping pull."
    elif [ "$DEPLOYMENT_IMAGE_SOURCE" = "local-latest" ]; then
        echo "Warning: Sandbox local image not found: ${sandbox_image_name}"
        echo "Build or load it locally before using --image-source local-latest."
    else
        echo "Sandbox image not found locally, pulling..."
        if deployment_run_visible docker pull "${sandbox_image_name}"; then
            echo "Sandbox image pulled successfully."
        else
            echo "Warning: Failed to pull sandbox image, but deployment will continue."
            echo "You can pull it manually later: docker pull ${sandbox_image_name}"
        fi
    fi

    echo ""
    echo "--------------------------------"
    echo ""
}

render_runtime_secret_values() {
    local env_checksum
    local sql_checksum
    local root_env_data
    local monitoring_env_data="      {}"
    local monitoring_env_file

    local web_scheme=http
    if [ "${DEPLOYMENT_HTTPS_MODE:-disabled}" != disabled ]; then
        web_scheme=https
    fi
    local web_prefix="${NEXT_PUBLIC_BASE_PATH:-}"
    local web_callback_base="${web_scheme}://localhost:30000${web_prefix%/}"
    root_env_data="$(OAUTH_CALLBACK_BASE_URL="$web_callback_base" CAS_CALLBACK_BASE_URL="$web_callback_base" \
        k8s_env_file_data "$ROOT_ENV_FILE" 6)" || return 1
    monitoring_env_file="$(deployment_monitoring_env_file)"
    if [ -f "$monitoring_env_file" ]; then
        monitoring_env_data="$(k8s_env_file_data "$monitoring_env_file" 6)" || return 1
    fi

    env_checksum="$(deployment_env_values_checksum)"
    env_checksum="$(deployment_sha256_string "${env_checksum}|root=${root_env_data}|monitoring=${monitoring_env_data}|sandboxMode=${DEPLOYMENT_SANDBOX_MODE:-lightweight}|mcp=${NEXENT_MCP_DOCKER_IMAGE:-}|sandbox=${NEXENT_SANDBOX_IMAGE:-}")"
    sql_checksum="$(sql_files_checksum)"

    {
        echo "global:"
        echo "  rolloutChecksums:"
        printf '    env: %s\n' "$(yaml_quote "$env_checksum")"
        printf '    sql: %s\n' "$(yaml_quote "$sql_checksum")"
        printf '    authSecret: %s\n' "$(yaml_quote "$(deployment_sha256_string "$JWT_SECRET")")"
        printf '    postgresSecret: %s\n' "$(yaml_quote "$(deployment_sha256_string "$(env_or_default NEXENT_POSTGRES_PASSWORD "nexent@4321")")")"
        deployment_render_image_rollout_checksums
        echo "nexent-common:"
        echo "  envFiles:"
        echo "    rootData:"
        printf '%s\n' "$root_env_data"
        echo "    monitoringData:"
        printf '%s\n' "$monitoring_env_data"
        echo "  secrets:"
        printf '    elasticsearchApiKey: %s\n' "$(yaml_quote "$(env_or_default ELASTICSEARCH_API_KEY "")")"
        printf '    postgresPassword: %s\n' "$(yaml_quote "$(env_or_default NEXENT_POSTGRES_PASSWORD "nexent@4321")")"
        echo "    minio:"
        printf '      rootUser: %s\n' "$(yaml_quote "$(env_or_default MINIO_ROOT_USER "nexent")")"
        printf '      rootPassword: %s\n' "$(yaml_quote "$(env_or_default MINIO_ROOT_PASSWORD "nexent@4321")")"
        printf '      accessKey: %s\n' "$(yaml_quote "$MINIO_ACCESS_KEY")"
        printf '      secretKey: %s\n' "$(yaml_quote "$MINIO_SECRET_KEY")"
        echo "    ssh:"
        printf '      username: %s\n' "$(yaml_quote "$(env_or_default SSH_USERNAME "nexent")")"
        printf '      password: %s\n' "$(yaml_quote "$(env_or_default SSH_PASSWORD "nexent@2025")")"
        printf '    jwtSecret: %s\n' "$(yaml_quote "$JWT_SECRET")"
    } | k8s_write_private_values "$GENERATED_SECRETS_VALUES"
}

render_infrastructure_secret_values() {
    local infrastructure_secret_checksum
    infrastructure_secret_checksum="$(deployment_sha256_string "elastic=$(env_or_default ELASTIC_PASSWORD "nexent@2025")|postgres=$(env_or_default NEXENT_POSTGRES_PASSWORD "nexent@4321")|minioRoot=$(env_or_default MINIO_ROOT_PASSWORD "nexent@4321")|minioAccess=${MINIO_ACCESS_KEY}|minioSecret=${MINIO_SECRET_KEY}")"

    {
        echo "global:"
        echo "  rolloutChecksums:"
        printf '    env: %s\n' "$(yaml_quote "$infrastructure_secret_checksum")"
        echo "nexent-infrastructure-common:"
        echo "  secrets:"
        printf '    elasticPassword: %s\n' "$(yaml_quote "$(env_or_default ELASTIC_PASSWORD "nexent@2025")")"
        printf '    postgresPassword: %s\n' "$(yaml_quote "$(env_or_default NEXENT_POSTGRES_PASSWORD "nexent@4321")")"
        echo "    minio:"
        printf '      rootUser: %s\n' "$(yaml_quote "$(env_or_default MINIO_ROOT_USER "nexent")")"
        printf '      rootPassword: %s\n' "$(yaml_quote "$(env_or_default MINIO_ROOT_PASSWORD "nexent@4321")")"
        printf '      accessKey: %s\n' "$(yaml_quote "$MINIO_ACCESS_KEY")"
        printf '      secretKey: %s\n' "$(yaml_quote "$MINIO_SECRET_KEY")"
    } > "$INFRASTRUCTURE_GENERATED_SECRETS_VALUES"
}

apply() {
    if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
        deployment_log "正在使用 Helm 部署 Nexent..."
    else
        deployment_log "Deploying Nexent using Helm..."
    fi

    # Step 1: Select deployment components, port policy and image source.
    apply_deployment_common_config

    if [ "$DIRECT_UPGRADE" = "true" ] && release_scope_includes_nexent &&
        deployment_csv_contains "$DEPLOYMENT_COMPONENTS" "application"; then
        require_direct_upgrade_target || exit 1
    fi

    # Step 2: Render release-specific values with image tags and persistence settings.
    update_values_yaml
    if [ "$DIRECT_UPGRADE" = "false" ] && release_scope_includes_nexent &&
        deployment_csv_contains "$DEPLOYMENT_COMPONENTS" "application"; then
        validate_official_skills_source || exit 1
    fi
    reject_legacy_single_release || exit 1
    if [ -n "${NEXENT_UPGRADE_DIR:-}" ]; then
        if ! release_scope_includes_nexent || ! deployment_csv_contains "$DEPLOYMENT_COMPONENTS" application; then
            deployment_error "Upgrading an existing deployment requires the application component and release."
            exit 1
        fi
        require_direct_upgrade_target || exit 1
        require_previous_deployment_jobs_stopped || exit 1
        upgrade_backup k8s || exit 1
    else
        persist_deploy_options
    fi

    if [ "$RELEASE_SCOPE" = "infrastructure" ] && [ "${DEPLOYMENT_REFRESH_ES_KEY:-false}" = "true" ]; then
        echo "Error: --refresh-es-key requires --release-scope all or --release-scope nexent."
        exit 1
    fi
    if [ "$RELEASE_SCOPE" = "infrastructure" ] && [ "${DEPLOYMENT_ROTATE_SECRETS:-false}" = "true" ] && helm_release_exists "$APPLICATION_RELEASE_NAME"; then
        echo "Error: rotating infrastructure credentials while the Nexent release exists is unsafe."
        echo "Use --release-scope all so application credentials are updated in the same deployment."
        exit 1
    fi

    # Step 3: Generate or reuse stable MinIO credentials for both releases.
    deployment_log "Preparing MinIO credentials..."
    if [ -n "${MINIO_ACCESS_KEY:-}" ] && [ -n "${MINIO_SECRET_KEY:-}" ]; then
        echo "Using MinIO credentials from deploy/env/.env."
    elif load_existing_minio_secrets; then
        echo "Reusing existing MinIO credentials from Kubernetes secret."
    elif grep -q "minio:" "$COMMON_VALUES" && grep -q "accessKey:" "$COMMON_VALUES"; then
        MINIO_ACCESS_KEY=$(grep "accessKey:" "$COMMON_VALUES" | head -1 | sed 's/.*accessKey: *//' | tr -d '"' | tr -d "'" | xargs)
        MINIO_SECRET_KEY=$(grep "secretKey:" "$COMMON_VALUES" | head -1 | sed 's/.*secretKey: *//' | tr -d '"' | tr -d "'" | xargs)
    fi

    if [ -z "$MINIO_ACCESS_KEY" ] || [ "$MINIO_ACCESS_KEY" = "" ]; then
        echo "Generating new MinIO Access Key and Secret Key..."
        MINIO_ACCESS_KEY="nexent-$(head -c 8 /dev/urandom | base64 | tr -dc 'a-z0-9' | head -c 12)"
        MINIO_SECRET_KEY=$(head -c 32 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 24)

        echo "MinIO credentials generated for generated Helm values"
    else
        echo "MinIO credentials already exist"
    fi
    echo ""

    # Step 4: Clean up stale PVs owned by the selected release scope.
    if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
        echo "正在检查残留 PersistentVolumes..."
    else
        echo "Checking for stale PersistentVolumes..."
    fi
    local stale_pvs=""
    if [ -z "${NEXENT_UPGRADE_DIR:-}" ] && [ "$PERSISTENCE_MODE" = "local" ] && release_scope_includes_infrastructure; then
        stale_pvs="nexent-elasticsearch-pv nexent-postgresql-pv nexent-redis-pv nexent-minio-pv"
    fi
    if [ -z "${NEXENT_UPGRADE_DIR:-}" ] && [ "$PERSISTENCE_MODE" = "local" ] && release_scope_includes_nexent; then
        stale_pvs="$stale_pvs nexent-workspace-pv nexent-skills-pv nexent-project-config-pv"
        if deployment_csv_contains "$DEPLOYMENT_COMPONENTS" "application"; then
            stale_pvs="$stale_pvs nexent-ssh-keys-pv"
        fi
    fi
    for pv in $stale_pvs; do
        pv_status=$(kubectl get pv "$pv" -o jsonpath='{.status.phase}' 2>/dev/null || echo "NotFound")
        if [ "$pv_status" = "Released" ]; then
            echo "  Cleaning up stale PV: $pv"
            deployment_run_visible kubectl delete pv "$pv" --ignore-not-found=true || true
        fi
    done

    if [ -z "${NEXENT_UPGRADE_DIR:-}" ]; then
        ensure_namespace
    fi

    # Step 5: Install or upgrade infrastructure and wait for all four dependencies.
    if release_scope_includes_infrastructure; then
        render_infrastructure_secret_values
        if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
            deployment_log "正在部署基础设施 Helm release '$INFRASTRUCTURE_RELEASE_NAME'..."
        else
            deployment_log "Deploying infrastructure Helm release '$INFRASTRUCTURE_RELEASE_NAME'..."
        fi
        helm_upgrade_infrastructure_release
    else
        require_infrastructure_release || exit 1
    fi

    if release_scope_includes_infrastructure || [ "$RELEASE_SCOPE" = "nexent" ]; then
        deployment_log "Waiting for Elasticsearch, PostgreSQL, Redis, and MinIO..."
        if ! wait_for_infrastructure_ready; then
            echo "Infrastructure is not ready; the Nexent release was not installed or upgraded."
            exit 1
        fi
    fi

    if [ "$RELEASE_SCOPE" = "infrastructure" ]; then
        persist_deploy_options
        if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
            deployment_log "基础设施 release 部署完成。"
        else
            deployment_log "Infrastructure release deployed successfully."
        fi
        return 0
    fi

    # Step 6: Prepare application-only secrets after infrastructure is healthy.
    generate_auth_secret
    if [ "${DEPLOYMENT_REFRESH_ES_KEY:-false}" != "true" ] && [ "${DEPLOYMENT_ROTATE_SECRETS:-false}" != "true" ]; then
        if [ -n "${ELASTICSEARCH_API_KEY:-}" ]; then
            echo "Using ELASTICSEARCH_API_KEY from deploy/env/.env."
        elif load_existing_elasticsearch_api_key; then
            echo "Reusing existing ELASTICSEARCH_API_KEY from Kubernetes secret."
        fi
    fi

    deployment_log "Checking Elasticsearch and its API key..."
    local es_key_output_file
    es_key_output_file="$(mktemp "${TMPDIR:-/tmp}/nexent-es-key.XXXXXX")"
    if ! ROOT_ENV_FILE="$ROOT_ENV_FILE" \
        ELASTICSEARCH_API_KEY_OUTPUT_FILE="$es_key_output_file" \
        ELASTICSEARCH_API_KEY="${ELASTICSEARCH_API_KEY:-}" \
        NEXENT_ES_INIT_TIMEOUT_SECONDS="$K8S_WAIT_TIMEOUT_SECONDS" \
        DEPLOYMENT_REFRESH_ES_KEY="${DEPLOYMENT_REFRESH_ES_KEY:-false}" \
        DEPLOYMENT_ROTATE_SECRETS="${DEPLOYMENT_ROTATE_SECRETS:-false}" \
        deployment_run_logged bash "$SCRIPT_DIR/init-elasticsearch.sh"; then
        rm -f "$es_key_output_file"
        echo "Error: Elasticsearch API key initialization failed; the Nexent release was not installed or upgraded."
        exit 1
    fi
    if [ ! -s "$es_key_output_file" ]; then
        rm -f "$es_key_output_file"
        echo "Error: Elasticsearch API key initialization returned an empty key."
        exit 1
    fi
    ELASTICSEARCH_API_KEY="$(cat "$es_key_output_file")"
    rm -f "$es_key_output_file"

    # Step 7: Configure the optional terminal before rendering the application Secret.
    if deployment_csv_contains "$DEPLOYMENT_COMPONENTS" "terminal"; then
        ENABLE_OPENSSH="true"
        if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
            echo "将启用终端工具。"
            read -p "SSH 用户名（默认：nexent）：" ssh_username
        else
            echo "Terminal tool will be enabled."
            read -p "SSH Username (default: nexent): " ssh_username
        fi
        SSH_USERNAME="${ssh_username:-nexent}"
        if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
            read -s -p "SSH 密码（默认：nexent@2025）：" ssh_password
        else
            read -s -p "SSH Password (default: nexent@2025): " ssh_password
        fi
        echo ""
        SSH_PASSWORD="${ssh_password:-nexent@2025}"
    else
        ENABLE_OPENSSH="false"
        SSH_USERNAME="${SSH_USERNAME:-nexent}"
        SSH_PASSWORD="${SSH_PASSWORD:-nexent@2025}"
    fi

    # Run ordered SQL with historical credentials before replacing source Secrets.
    if [ -z "${NEXENT_UPGRADE_DIR:-}" ] && deployment_csv_contains "$DEPLOYMENT_COMPONENTS" application; then
        deployment_log "Checking for historical accounts to migrate..."
        deployment_run_logged deployment_upgrade_local_accounts kubernetes "$NAMESPACE" || exit 1
    fi

    render_runtime_secret_values
    if [ -z "${NEXENT_UPGRADE_DIR:-}" ]; then
        recreate_legacy_nexent_secret_for_helm_management
    fi

    # Step 8: Deploy the application release using the selected upgrade flow.
    if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
        deployment_log "正在部署应用 Helm release '$APPLICATION_RELEASE_NAME'..."
    else
        deployment_log "Deploying application Helm release '$APPLICATION_RELEASE_NAME'..."
    fi
    if ! deploy_application_release; then
        deployment_error "Application deployment failed."
        exit 1
    fi



    # Step 9: Create the super admin user after local account migrations.
    CREATE_SUADMIN_SCRIPT="$SCRIPT_DIR/create-suadmin.sh"
    if deployment_csv_contains "$DEPLOYMENT_COMPONENTS" "application"; then
        if [ -f "$CREATE_SUADMIN_SCRIPT" ]; then
            deployment_log "Initializing the super administrator..."
            if ! bash "$CREATE_SUADMIN_SCRIPT"; then
                deployment_error "Super admin user creation failed. Deployment aborted."
                exit 1
            fi
        else
            echo "Error: create-suadmin.sh not found at $CREATE_SUADMIN_SCRIPT"
            exit 1
        fi
    fi

    if [ -n "${NEXENT_UPGRADE_DIR:-}" ]; then
        upgrade_verify k8s || exit 1
    fi
    # Save deployment options and prepare local helper images.
    persist_deploy_options
    pull_mcp_image
    pull_sandbox_image

    if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
        deployment_log "请使用选定的协议，通过节点 IP 的 30000 端口访问 nexent-web。"
    else
        deployment_log "Access nexent-web on port 30000 of a cluster node using the selected protocol."
    fi
    if [ "$ENABLE_OPENSSH" = "true" ]; then
        if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
            echo "SSH Terminal 地址：localhost:30022"
        else
            echo "SSH Terminal at: localhost:30022"
        fi
    fi
}

print_usage() {
    if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
        echo "用法：$0 [apply] [选项]"
        echo ""
        echo "使用 Helm 部署 Nexent K8s 资源。"
        echo ""
        echo "选项："
        echo "  --release-scope SCOPE     all、infrastructure 或 nexent（默认：all）"
        echo "  --components LIST          要部署的组件"
        echo "  --port-policy POLICY       development 或 production"
        echo "  --image-source SOURCE      general、mainland 或 local-latest"
        echo "  --image-registry-prefix P  镜像仓库前缀，例如 registry.example.com/nexent"
        echo "  --is-mainland Y|N          兼容旧参数，映射为 mainland/general 镜像源"
        echo "  --version VERSION          指定应用版本（未设置时读取当前仓库 VERSION）"
        echo "  --defaults                 复用保存配置或内置默认值并跳过交互界面"
        echo "  --deployment-version VER   兼容旧部署版本：speed 或 full"
        echo "  --persistence-mode MODE    dynamic（默认）、local 或 existing"
        echo "  --runtime-replicas COUNT   设置 Runtime 固定副本数"
        echo "  --sandbox-network-policy-verified  仅在目标集群通过网络隔离验证后使用，本次部署有效"
        echo "  --direct-upgrade           直接更新现有应用，跳过全局缩零和系统初始化 Job"
        echo "  --storage-class NAME       用于 PV/PVC 绑定的 StorageClass（别名：--storageclass、--storage-class-name、--sc）"
        echo "  --local-path PATH          本地 PV 基础路径"
        echo "  --local-node-name NAME     已废弃；local 模式使用 hostPath，不需要 nodeAffinity"
        echo "  --existing-claim-prefix P  现有 PVC 前缀，渲染为 P-<component>"
        echo "  --wait-timeout SECONDS     Kubernetes 部署等待超时（默认：600）"
        echo "  --rotate-secrets           强制轮换部署密钥"
        echo "  --refresh-es-key           强制重新创建 ELASTICSEARCH_API_KEY"
        echo "  --config                   进入交互式部署配置界面"
        echo "  --help, -h                 显示帮助信息"
        echo ""
        echo "示例："
        echo "  bash deploy.sh --release-scope all"
        echo "  bash deploy.sh --release-scope infrastructure"
        echo "  bash deploy.sh --release-scope nexent"
        echo ""
        echo "卸载：bash uninstall.sh"
        return
    fi

    echo "Usage: $0 [apply] [options]"
    echo ""
    echo "Deploy Nexent K8s resources using Helm."
    echo ""
    echo "Options:"
    echo "  --release-scope SCOPE     all, infrastructure, or nexent (default: all)"
    echo "  --components LIST          Components to deploy"
    echo "  --port-policy POLICY       development or production"
    echo "  --image-source SOURCE      general, mainland, or local-latest"
    echo "  --image-registry-prefix P  Image registry prefix, e.g. registry.example.com/nexent"
    echo "  --is-mainland Y|N          Legacy alias for image source mainland/general"
    echo "  --version VERSION          Specify app version (defaults to the current repository VERSION)"
    echo "  --defaults                 Use saved config or built-in defaults and skip TUI"
    echo "  --deployment-version VER   Legacy deployment version: speed or full"
    echo "  --persistence-mode MODE    dynamic (default), local, or existing"
    echo "  --runtime-replicas COUNT   Set the fixed Runtime replica count"
    echo "  --sandbox-network-policy-verified  Confirm isolation probes passed on this cluster for this deployment"
    echo "  --direct-upgrade           Upgrade an existing application without scaling to zero or running bootstrap"
    echo "  --storage-class NAME       StorageClass for PV/PVC binding (aliases: --storageclass, --storage-class-name, --sc)"
    echo "  --local-path PATH          Base path for local PVs"
    echo "  --local-node-name NAME     Deprecated; local mode uses hostPath and does not require nodeAffinity"
    echo "  --existing-claim-prefix P  Existing PVC prefix, rendered as P-<component>"
    echo "  --wait-timeout SECONDS    Kubernetes deployment wait timeout (default: 600)"
    echo "  --rotate-secrets           Force rotation of deployment secrets"
    echo "  --refresh-es-key           Force recreation of ELASTICSEARCH_API_KEY"
    echo "  --config                   Open the interactive deployment configuration"
    echo "  --help, -h                 Show this help message"
    echo ""
    echo "Examples:"
    echo "  bash deploy.sh --release-scope all"
    echo "  bash deploy.sh --release-scope infrastructure"
    echo "  bash deploy.sh --release-scope nexent"
    echo ""
    echo "Uninstall: bash uninstall.sh"
}

case "$COMMAND" in
help)
    print_usage
    ;;
apply)
    apply
    ;;
esac
