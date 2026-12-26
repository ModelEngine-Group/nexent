#!/usr/bin/env bash
# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEPLOYMENT_COMMON="$SCRIPT_DIR/deploy/common/common.sh"

if [ -f "$DEPLOYMENT_COMMON" ]; then
  # shellcheck source=/dev/null
  source "$DEPLOYMENT_COMMON"
else
  echo "Error: shared deployment helper not found: $DEPLOYMENT_COMMON" >&2
  exit 1
fi
[ -n "${DEPLOYMENT_LANGUAGE:-}" ] || DEPLOYMENT_LANGUAGE="en"
DEPLOY_WRAPPER_DEFAULT_CONFIG_MODE=""

usage() {
  if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
    cat <<'USAGE'
用法：
  bash deploy.sh --rollback docker|k8s [--backup-dir POINT] [--reuse-from DIR] [--verify-script PATH]
  bash deploy.sh [--backup-dir PATH] [--load-images] [--push-images] [--reuse-from DIR] [--image-registry-prefix PREFIX] [--config|--defaults] docker [Docker 部署选项]
  bash deploy.sh [--backup-dir PATH] [--load-images] [--push-images] [--reuse-from DIR] [--image-registry-prefix PREFIX] [--config|--defaults] k8s [K8s 部署选项]

USAGE
    if [ "$DEPLOY_WRAPPER_DEFAULT_CONFIG_MODE" = "defaults" ]; then
      cat <<'USAGE'
此离线包入口默认复用保存配置或内置默认值部署，不进入交互界面。
添加 --config 可进入交互式部署配置界面。
实现：deploy/deploy.sh

USAGE
    else
      cat <<'USAGE'
自动识别首次安装和已有应用升级。
实现：deploy/deploy.sh

USAGE
    fi
    cat <<'USAGE'
选项：
  --rollback       默认从 ~/nexent-backups 查找当前实例最近的升级备份，直接覆盖，不另存新版数据。
                   自定义位置需用 --backup-dir 指定包含 config/rollback.json 的具体升级目录。
  --backup-dir PATH  可选，升级备份目录默认为 ~/nexent-backups。首次安装不备份。
                   升级前的 Management/Config 镜像为 :latest 时跳过自动备份，不支持回退到 :latest。
                   升级前请暂停写入。仅备份 PostgreSQL、技能和必要配置，其他存储原地保留。
  --verify-script PATH  使用可执行脚本验收升级，默认由运维手动验收。
  --load-images    部署前从 ./images 加载 Docker 镜像 tar 文件。
                   默认关闭。
  --push-images    部署前调用 push-images.sh 推送镜像。
  --reuse-from DIR 从旧部署根目录复用 .env、monitoring.env 和目标平台的 deploy.options。
                   源码和离线包均支持，会覆盖当前目录中的对应文件。
                   导入的 .env 会自动补充当前 .env.example 中的新变量。
  --image-registry-prefix PREFIX
                   镜像仓库前缀，例如 registry.example.com/nexent。
                   使用 --push-images 且未传入时会交互询问。
  --config         进入交互式部署配置界面。
  --defaults       复用保存配置或内置默认值，跳过交互界面。
USAGE
    return
  fi

  cat <<'USAGE'
Usage:
  bash deploy.sh --rollback docker|k8s [--backup-dir POINT] [--reuse-from DIR] [--verify-script PATH]
  bash deploy.sh [--backup-dir PATH] [--load-images] [--push-images] [--reuse-from DIR] [--image-registry-prefix PREFIX] [--config|--defaults] docker [docker deploy options]
  bash deploy.sh [--backup-dir PATH] [--load-images] [--push-images] [--reuse-from DIR] [--image-registry-prefix PREFIX] [--config|--defaults] k8s [k8s deploy options]

USAGE
  if [ "$DEPLOY_WRAPPER_DEFAULT_CONFIG_MODE" = "defaults" ]; then
    cat <<'USAGE'
This offline entrypoint deploys with saved configuration or built-in defaults by default.
Add --config to open the interactive deployment configuration.
Implementation: deploy/deploy.sh

USAGE
  else
    cat <<'USAGE'
Automatically detect a fresh installation or an existing application upgrade.
Implementation: deploy/deploy.sh

USAGE
  fi
  cat <<'USAGE'
Options:
  --rollback       Restore this instance's latest upgrade in ~/nexent-backups without saving new data.
                   For custom locations, pass the exact directory containing config/rollback.json to --backup-dir.
  --backup-dir PATH  Optional upgrade backup directory (default: ~/nexent-backups). Fresh installs skip backup.
                   Upgrades from Management/Config :latest skip automatic backup. Rollback to :latest is unsupported.
                   Pause writes. Only PostgreSQL, Skills and selected configuration are backed up.
  --verify-script PATH  Executable acceptance check for upgrades (default: manual verification).
  --load-images    Load Docker image tar files from ./images before deploying.
                   Defaults to off.
  --push-images    Run push-images.sh before deploying.
  --reuse-from DIR Import .env, monitoring.env and platform deploy.options from a previous deployment root.
                   Available in source checkouts and offline packages. Overwrites matching local files.
                   The imported .env receives new variables from the current template.
  --image-registry-prefix PREFIX
                   Image registry prefix, e.g. registry.example.com/nexent.
                   Prompts when --push-images is used and no prefix is provided.
  --config         Open the interactive deployment configuration.
  --defaults       Use saved configuration or built-in defaults and skip TUI.
USAGE
}

if [ "${1:-}" = "--help" ] || [ "${1:-}" = "-h" ] || [ $# -eq 0 ]; then
  usage
  exit 0
fi

# Git Bash can expose a Store alias for python3 alongside a working python.
recovery_python() {
  local candidate
  for candidate in python3 python; do
    if "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 9))' >/dev/null 2>&1; then
      printf '%s' "$candidate"
      return 0
    fi
  done
  deployment_error "Upgrade and rollback require Python 3.9 or later."
  return 1
}

for argument in "$@"; do
  if [ "$argument" = --rollback ]; then
    export DEPLOYMENT_LANGUAGE
    interpreter=$(recovery_python)
    exec "$interpreter" -B "$SCRIPT_DIR/deploy/common/rollback.py" restore "$@"
  fi
done

UPGRADE=false
UPGRADE_BACKUP_DIR=""
UPGRADE_DATA_DIR=""
unset NEXENT_UPGRADE_DIR NEXENT_UPGRADE_VERIFY_SCRIPT NEXENT_UPGRADE_SKIP_BACKUP UPGRADE_CONFIG_SAVED
LOAD_IMAGES="false"
PUSH_IMAGES="false"
REUSE_FROM=""
IMAGE_REGISTRY_PREFIX="${IMAGE_REGISTRY_PREFIX:-}"
DEPLOY_CONFIG_MODE="$DEPLOY_WRAPPER_DEFAULT_CONFIG_MODE"
DEPLOYMENT_OFFLINE="false"
[ "$DEPLOY_WRAPPER_DEFAULT_CONFIG_MODE" = "defaults" ] && DEPLOYMENT_OFFLINE="true"
FORWARD_ARGS=()

while [ $# -gt 0 ]; do
  case "$1" in
    --backup-dir=*)
      UPGRADE_BACKUP_DIR="${1#*=}"
      [ -n "$UPGRADE_BACKUP_DIR" ] || { deployment_error "--backup-dir requires a path"; exit 1; }
      shift ;;
    --backup-dir|--verify-script)
      if [ -z "${2:-}" ] || [[ "$2" == --* ]]; then
        deployment_error "$1 requires a path"
        exit 1
      fi
      if [ "$1" = --backup-dir ]; then
        UPGRADE_BACKUP_DIR="$2"
      else
        [ -f "$2" ] && [ -x "$2" ] || { deployment_error "Expected an executable verification script"; exit 1; }
        NEXENT_UPGRADE_VERIFY_SCRIPT="$(cd "$(dirname "$2")" && pwd -P)/$(basename "$2")"
        export NEXENT_UPGRADE_VERIFY_SCRIPT
      fi
      shift 2 ;;
    --load-images)
      LOAD_IMAGES="true"
      shift
      ;;
    --push-images)
      PUSH_IMAGES="true"
      shift
      ;;
    --reuse-from)
      if [ -z "${2:-}" ] || [[ "$2" == --* ]]; then
        if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
          echo "错误：--reuse-from 需要一个目录" >&2
        else
          echo "Error: --reuse-from requires a directory" >&2
        fi
        exit 1
      fi
      REUSE_FROM="$2"
      shift 2
      ;;
    --image-registry-prefix|--registry-prefix|--image-registry)
      if [ $# -lt 2 ]; then
        if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
          echo "错误：$1 需要一个值" >&2
        else
          echo "Error: $1 requires a value" >&2
        fi
        exit 1
      fi
      IMAGE_REGISTRY_PREFIX="$2"
      shift 2
      ;;
    --config)
      DEPLOY_CONFIG_MODE="tui"
      shift
      ;;
    --defaults)
      DEPLOY_CONFIG_MODE="defaults"
      shift
      ;;
    *)
      FORWARD_ARGS+=("$1")
      shift
      ;;
  esac
done

normalize_image_registry_prefix() {
  if declare -F deployment_normalize_image_registry_prefix_value >/dev/null 2>&1; then
    deployment_normalize_image_registry_prefix_value "$1"
    return 0
  fi

  local prefix="$1"
  prefix="${prefix#"${prefix%%[![:space:]]*}"}"
  prefix="${prefix%"${prefix##*[![:space:]]}"}"
  prefix="${prefix#http://}"
  prefix="${prefix#https://}"
  while [[ "$prefix" == */ ]]; do
    prefix="${prefix%/}"
  done
  printf '%s' "$prefix"
}

require_image_registry_prefix() {
  if [ -z "$IMAGE_REGISTRY_PREFIX" ]; then
    if [ -t 0 ]; then
      if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
        read -r -p "请输入镜像仓库前缀（例如 registry.example.com/nexent）: " IMAGE_REGISTRY_PREFIX
      else
        read -r -p "Enter image registry prefix (e.g. registry.example.com/nexent): " IMAGE_REGISTRY_PREFIX
      fi
    else
      if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
        echo "错误：--push-images 需要 --image-registry-prefix，或设置 IMAGE_REGISTRY_PREFIX。" >&2
      else
        echo "Error: --push-images requires --image-registry-prefix or IMAGE_REGISTRY_PREFIX." >&2
      fi
      exit 1
    fi
  fi

  IMAGE_REGISTRY_PREFIX="$(normalize_image_registry_prefix "$IMAGE_REGISTRY_PREFIX")"
  if [ -z "$IMAGE_REGISTRY_PREFIX" ]; then
    if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
      echo "错误：镜像仓库前缀不能为空。" >&2
    else
      echo "Error: image registry prefix cannot be empty." >&2
    fi
    exit 1
  fi
}

detect_deployment_target() {
  local arg
  for arg in "${FORWARD_ARGS[@]}"; do
    case "$arg" in
      docker)
        printf 'docker'
        return 0
        ;;
      k8s|kubernetes|helm)
        printf 'k8s'
        return 0
        ;;
    esac
  done
  return 1
}

reuse_deployment_files() {
  local source_input="$1"
  local target="$2"
  local source_root
  local current_root
  local relative_path
  local source_file
  local destination_file
  local optional_files=(
    "deploy/env/monitoring.env"
    "deploy/$target/deploy.options"
  )

  deployment_require_env_example "$SCRIPT_DIR/deploy/env/.env.example" || return 1

  if [ ! -d "$source_input" ]; then
    if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
      echo "错误：旧部署目录不存在或不是目录：$source_input" >&2
    else
      echo "Error: previous deployment directory does not exist or is not a directory: $source_input" >&2
    fi
    return 1
  fi

  source_root="$(cd "$source_input" 2>/dev/null && pwd -P)" || {
    if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
      echo "错误：无法读取旧部署目录：$source_input" >&2
    else
      echo "Error: cannot read previous deployment directory: $source_input" >&2
    fi
    return 1
  }
  current_root="$(cd "$SCRIPT_DIR" && pwd -P)"
  if [ "$source_root" = "$current_root" ]; then
    if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
      echo "错误：旧部署目录不能与当前部署目录相同。" >&2
    else
      echo "Error: previous deployment directory must differ from the current deployment directory." >&2
    fi
    return 1
  fi

  source_file="$source_root/deploy/env/.env"
  if [ ! -f "$source_file" ] || [ ! -r "$source_file" ]; then
    if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
      echo "错误：旧部署中缺少可读的 deploy/env/.env：$source_root" >&2
    else
      echo "Error: previous deployment does not contain a readable deploy/env/.env: $source_root" >&2
    fi
    return 1
  fi

  for relative_path in "${optional_files[@]}"; do
    source_file="$source_root/$relative_path"
    if [ -e "$source_file" ] && { [ ! -f "$source_file" ] || [ ! -r "$source_file" ]; }; then
      if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
        echo "错误：旧部署文件不可读：$relative_path" >&2
      else
        echo "Error: previous deployment file is not readable: $relative_path" >&2
      fi
      return 1
    fi
  done

  mkdir -p "$SCRIPT_DIR/deploy/env" "$SCRIPT_DIR/deploy/$target"
  cp -p "$source_root/deploy/env/.env" "$SCRIPT_DIR/deploy/env/.env"
  if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
    echo "已复用旧部署文件：deploy/env/.env"
  else
    echo "Reused previous deployment file: deploy/env/.env"
  fi
  deployment_merge_env_from_example \
    "$SCRIPT_DIR/deploy/env/.env" \
    "$SCRIPT_DIR/deploy/env/.env.example" || return 1

  for relative_path in "${optional_files[@]}"; do
    source_file="$source_root/$relative_path"
    destination_file="$SCRIPT_DIR/$relative_path"
    if [ -f "$source_file" ]; then
      mkdir -p "$(dirname "$destination_file")"
      cp -p "$source_file" "$destination_file"
      if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
        echo "已复用旧部署文件：$relative_path"
      else
        echo "Reused previous deployment file: $relative_path"
      fi
    elif [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
      echo "警告：旧部署中未找到可选文件：$relative_path" >&2
    else
      echo "Warning: optional file not found in previous deployment: $relative_path" >&2
    fi
  done
}

if ! DEPLOYMENT_TARGET="$(detect_deployment_target)"; then
  if [ -n "$REUSE_FROM" ]; then
    deployment_error "--reuse-from requires a docker or k8s deployment target."
  fi
  usage >&2
  exit 1
fi
for argument in "${FORWARD_ARGS[@]}"; do
  case "$argument" in
    --help|-h)
      usage
      if [ -f "$SCRIPT_DIR/deploy/$DEPLOYMENT_TARGET/deploy.sh" ]; then
        bash "$SCRIPT_DIR/deploy/$DEPLOYMENT_TARGET/deploy.sh" --help
      fi
      exit 0 ;;
  esac
done
deployment_start_log "$SCRIPT_DIR" "${FORWARD_ARGS[@]}"
source "$SCRIPT_DIR/deploy/common/upgrade.sh"
if ! upgrade_detect "$DEPLOYMENT_TARGET" "${REUSE_FROM:-$SCRIPT_DIR}" "${FORWARD_ARGS[@]}"; then
  deployment_error "Cannot determine a safe deployment mode. Check the $DEPLOYMENT_TARGET context, permissions and existing resources."
  exit 1
fi
if [ "$UPGRADE" = true ]; then
  NEXENT_RECOVERY_PYTHON=$(recovery_python)
  export NEXENT_RECOVERY_PYTHON
  upgrade_begin "$DEPLOYMENT_TARGET" "${REUSE_FROM:-$SCRIPT_DIR}" "$UPGRADE_BACKUP_DIR" "${FORWARD_ARGS[@]}"
  DEPLOY_CONFIG_MODE="${DEPLOY_CONFIG_MODE:-defaults}"
elif [ -n "$UPGRADE_BACKUP_DIR${NEXENT_UPGRADE_VERIFY_SCRIPT:-}" ]; then
  deployment_warn "Skipping upgrade backup and verification options for this operation."
fi

if [ -n "$REUSE_FROM" ]; then
  reuse_deployment_files "$REUSE_FROM" "$DEPLOYMENT_TARGET"
fi

deployment_ensure_root_env "$SCRIPT_DIR" "$SCRIPT_DIR/docker" || exit 1
if [ "$DEPLOYMENT_TARGET" = docker ] && [ -n "$UPGRADE_DATA_DIR" ]; then
  deployment_update_env_var_file "$SCRIPT_DIR/deploy/env/.env" ROOT_DIR "$UPGRADE_DATA_DIR"
fi

if [ "$LOAD_IMAGES" = "true" ] && [ "$PUSH_IMAGES" != "true" ]; then
  LOAD_SCRIPT="$SCRIPT_DIR/load-images.sh"
  if [ ! -f "$LOAD_SCRIPT" ]; then
    if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
      echo "错误：--load-images 需要 $LOAD_SCRIPT" >&2
    else
      echo "Error: --load-images requires $LOAD_SCRIPT" >&2
    fi
    exit 1
  fi
  deployment_log "Loading offline images for $DEPLOYMENT_TARGET..."
  deployment_run_visible bash "$LOAD_SCRIPT" "$DEPLOYMENT_TARGET"
fi

if [ "$PUSH_IMAGES" = "true" ]; then
  PUSH_SCRIPT="$SCRIPT_DIR/push-images.sh"
  if [ ! -f "$PUSH_SCRIPT" ]; then
    if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
      echo "错误：--push-images 需要 $PUSH_SCRIPT" >&2
    else
      echo "Error: --push-images requires $PUSH_SCRIPT" >&2
    fi
    exit 1
  fi

  require_image_registry_prefix
  deployment_log "Loading and pushing offline images..."
  deployment_run_visible bash "$PUSH_SCRIPT" --image-registry-prefix "$IMAGE_REGISTRY_PREFIX" --load-images
fi

if [ -n "$IMAGE_REGISTRY_PREFIX" ]; then
  IMAGE_REGISTRY_PREFIX="$(normalize_image_registry_prefix "$IMAGE_REGISTRY_PREFIX")"
  if [ -n "$IMAGE_REGISTRY_PREFIX" ]; then
    FORWARD_ARGS+=("--image-registry-prefix" "$IMAGE_REGISTRY_PREFIX")
  fi
fi

if [ "$UPGRADE" = true ]; then
  # Keep the wrapper alive to release the cross-process lock on every exit.
  NEXENT_DEPLOYMENT_OFFLINE="$DEPLOYMENT_OFFLINE" NEXENT_DEPLOY_CONFIG_MODE="$DEPLOY_CONFIG_MODE" \
    bash "$SCRIPT_DIR/deploy/deploy.sh" "${FORWARD_ARGS[@]}"
  exit $?
fi

if [ -n "$DEPLOY_CONFIG_MODE" ]; then
  NEXENT_DEPLOYMENT_OFFLINE="$DEPLOYMENT_OFFLINE" \
    NEXENT_DEPLOY_CONFIG_MODE="$DEPLOY_CONFIG_MODE" \
    exec bash "$SCRIPT_DIR/deploy/deploy.sh" "${FORWARD_ARGS[@]}"
fi

NEXENT_DEPLOYMENT_OFFLINE="$DEPLOYMENT_OFFLINE" \
  exec bash "$SCRIPT_DIR/deploy/deploy.sh" "${FORWARD_ARGS[@]}"
