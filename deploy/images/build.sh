#!/usr/bin/env bash
# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
VERSION_HELPER="$PROJECT_ROOT/deploy/common/version.sh"
DEPLOYMENT_COMMON="$PROJECT_ROOT/deploy/common/common.sh"
DOCKERFILE_DIR="$SCRIPT_DIR/dockerfiles"

# shellcheck source=/dev/null
source "$VERSION_HELPER"
# shellcheck source=/dev/null
source "$DEPLOYMENT_COMMON"

IMAGE="all"
IMAGES=""
COMPONENTS=""
PLATFORM=""
VERSION="$(deployment_read_version)"
REGISTRY="general"
REPO_PREFIX="nexent"
MAINLAND_REPO_PREFIX="ccr.ccs.tencentyun.com/nexent-hub"
DEPENDENCY_VARIANT="cpu"
TERMINAL_VARIANT="slim"
PUSH=false
LOAD=false
NO_CACHE=false
DRY_RUN=false
INTERACTIVE=false
ARGS_COUNT=$#
REQUESTED_IMAGES=()

if [ "$ARGS_COUNT" -eq 0 ] && [ -t 0 ]; then
  INTERACTIVE=true
fi

usage() {
  if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
    cat <<'USAGE'
用法：deploy/images/build.sh [选项]

选项：
  --images LIST              逗号分隔的镜像列表：all,management,runtime,ops,gateway,web,mcp,terminal,docs,sandbox,sandbox-full
  --image IMAGE              兼容参数，等同于只传一个 --images
  --all                      构建默认镜像集合
  --management               构建 nexent/nexent-management
  --runtime                  构建 nexent/nexent-runtime
  --mcp                      构建 Nexent MCP 后端和代理镜像
  --ops                      构建 Nexent Ops 后端
  --gateway                  构建 nexent/nexent-gateway
  --web                      构建 nexent/nexent-web
  --terminal                 构建 nexent/nexent-ubuntu-terminal
  --docs                     构建 nexent/nexent-docs
  --sandbox                  构建默认轻量沙箱 nexent/nexent-sandbox
  --sandbox-full             构建可选完整沙箱 nexent/nexent-sandbox-full
  --components LIST          将部署组件兼容映射为镜像列表
  --platform linux/amd64|linux/arm64|linux/amd64,linux/arm64
  --version VERSION          镜像 tag，例如 v2.2.1 或 latest。默认读取根目录 VERSION
  --registry general|mainland
  --dependency-variant cpu|gpu
                             Management 和 Runtime 模型依赖变体，默认 cpu
  --terminal-variant slim|conda
                             terminal 镜像变体，默认 slim
  --push
  --load
  --no-cache
  --dry-run
  --interactive              交互式选择镜像、版本和镜像源
USAGE
    return
  fi

  cat <<'USAGE'
Usage: deploy/images/build.sh [options]

Options:
  --images LIST              Comma-separated image list: all,management,runtime,ops,gateway,web,mcp,terminal,docs,sandbox,sandbox-full
  --image IMAGE              Compatibility alias for --images with one image
  --all                      Build the default image set
  --management               Build nexent/nexent-management
  --runtime                  Build nexent/nexent-runtime
  --mcp                      Build the Nexent MCP backend and proxy images
  --ops                      Build the Nexent Ops backend
  --gateway                  Build nexent/nexent-gateway
  --web                      Build nexent/nexent-web
  --terminal                 Build nexent/nexent-ubuntu-terminal
  --docs                     Build nexent/nexent-docs
  --sandbox                  Build the default lightweight nexent/nexent-sandbox image
  --sandbox-full             Build the optional nexent/nexent-sandbox-full image
  --components LIST          Compatibility mapping from deployment components to images.
  --platform linux/amd64|linux/arm64|linux/amd64,linux/arm64
  --version VERSION          Image tag, for example v2.2.1 or latest. Defaults to root VERSION.
  --registry general|mainland
  --dependency-variant cpu|gpu
                             Management and Runtime model dependency variant. Defaults to cpu.
  --terminal-variant slim|conda
                             terminal image variant. Defaults to slim.
  --push
  --load
  --no-cache
  --dry-run
  --interactive              Prompt for images, version, and registry.
USAGE
}

while [ $# -gt 0 ]; do
  case "$1" in
    --image) IMAGE="$2"; shift 2 ;;
    --images) IMAGES="$2"; shift 2 ;;
    --all) REQUESTED_IMAGES=(all); shift ;;
    --gateway) REQUESTED_IMAGES+=("gateway"); shift ;;
    --management) REQUESTED_IMAGES+=("management"); shift ;;
    --runtime) REQUESTED_IMAGES+=("runtime"); shift ;;
    --mcp) REQUESTED_IMAGES+=("management" "mcp"); shift ;;
    --ops) REQUESTED_IMAGES+=("ops"); shift ;;
    --web) REQUESTED_IMAGES+=("web"); shift ;;
    --terminal) REQUESTED_IMAGES+=("terminal"); shift ;;
    --docs) REQUESTED_IMAGES+=("docs"); shift ;;
    --sandbox) REQUESTED_IMAGES+=("sandbox"); shift ;;
    --sandbox-full) REQUESTED_IMAGES+=("sandbox-full"); shift ;;
    --components) COMPONENTS="$2"; shift 2 ;;
    --platform) PLATFORM="$2"; shift 2 ;;
    --version) VERSION="$2"; shift 2 ;;
    --registry) REGISTRY="$2"; shift 2 ;;
    --dependency-variant) DEPENDENCY_VARIANT="$2"; shift 2 ;;
    --terminal-variant) TERMINAL_VARIANT="$2"; shift 2 ;;
    --push) PUSH=true; shift ;;
    --load) LOAD=true; shift ;;
    --no-cache) NO_CACHE=true; shift ;;
    --dry-run) DRY_RUN=true; shift ;;
    --interactive) INTERACTIVE=true; shift ;;
    --help|-h) usage; exit 0 ;;
    *)
      if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
        echo "未知选项：$1" >&2
      else
        echo "Unknown option: $1" >&2
      fi
      usage >&2
      exit 1
      ;;
  esac
done

prompt_choice() {
  local prompt="$1"
  local default_value="$2"
  local value
  read -r -p "$prompt" value || value=""
  printf '%s' "${value:-$default_value}"
}

add_image_if_missing() {
  local image="$1"
  local existing
  for existing in "${SELECTED_IMAGES[@]}"; do
    [ "$existing" = "$image" ] && return 0
  done
  SELECTED_IMAGES+=("$image")
}

select_all_images() {
  SELECTED_IMAGES=(management runtime ops gateway web mcp terminal docs sandbox)
}

select_images_from_csv() {
  local images="$1"
  local old_ifs="$IFS"
  local image normalized

  SELECTED_IMAGES=()
  IFS=','
  for image in $images; do
    normalized="$(deployment_trim "$image")"
    case "$normalized" in
      "" )
        ;;
      all)
        select_all_images
        ;;
      management|runtime|ops|gateway|web|mcp|terminal|docs|sandbox|sandbox-full)
        add_image_if_missing "$normalized"
        ;;
      *)
        if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
          echo "不支持的镜像：$normalized" >&2
        else
          echo "Unsupported image: $normalized" >&2
        fi
        exit 1
        ;;
    esac
  done
  IFS="$old_ifs"
}

image_tui_multiselect() {
  [ -t 0 ] || return 1

  local images=(management runtime ops gateway web mcp terminal docs sandbox sandbox-full)
  local details=(
    "Independent Management API and configuration"
    "Independent AgentOS model and Agent execution Runtime"
    "Independent Operations backend"
    "Independent authentication and streaming Gateway"
    "$(deployment_i18n image_build.detail.web)"
    "$(deployment_i18n image_build.detail.data_process)"
    "$(deployment_i18n image_build.detail.mcp)"
    "$(deployment_i18n image_build.detail.terminal)"
    "$(deployment_i18n image_build.detail.docs)"
    "Sandbox runtime for LLM-generated Python execution"
    "Extended sandbox with Node, office, browser, and Anthropic skill dependencies"
  )
  local selected=(1 1 1 1 1 0 0 0 0 0 0)
  local cursor=0
  local i key key_tail selection

  image_tui_render() {
    printf '\033[2J\033[H'
    if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
      printf '选择要构建的镜像\n'
      printf '使用 Up/Down 或 j/k 移动，空格切换，Enter 确认，q 退出。\n\n'
    else
      printf 'Select images to build\n'
      printf 'Use Up/Down or j/k to move, Space to toggle, Enter to confirm, q to quit.\n\n'
    fi
    local row marker check
    for row in "${!images[@]}"; do
      marker=" "
      [ "$row" -eq "$cursor" ] && marker=">"
      check=" "
      [ "${selected[$row]}" = "1" ] && check="*"
      printf '%s [%s] %s - %s\n' "$marker" "$check" "${images[$row]}" "${details[$row]}"
    done
  }

  printf '\033[?25l'
  while true; do
    image_tui_render
    IFS= read -rsn1 key || key=""
    if [ -z "$key" ]; then
      selection=""
      for i in "${!images[@]}"; do
        if [ "${selected[$i]}" = "1" ]; then
          selection="$(deployment_join_csv "$selection" "${images[$i]}")"
        fi
      done
      if [ -n "$selection" ]; then
        IMAGES="$selection"
        break
      fi
      continue
    fi

    if [ "$key" = $'\033' ]; then
      IFS= read -rsn2 -t 0.1 key_tail || key_tail=""
      key="${key}${key_tail}"
    fi

    case "$key" in
      $'\033[A'|k|K)
        cursor=$((cursor - 1))
        [ "$cursor" -lt 0 ] && cursor=$((${#images[@]} - 1))
        ;;
      $'\033[B'|j|J)
        cursor=$((cursor + 1))
        [ "$cursor" -ge "${#images[@]}" ] && cursor=0
        ;;
      " ")
        if [ "${selected[$cursor]}" = "1" ]; then
          selected[$cursor]=0
        else
          selected[$cursor]=1
        fi
        ;;
      q|Q)
        printf '\033[?25h'
        printf '\033[2J\033[H'
        if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
          echo "已取消镜像构建配置。" >&2
        else
          echo "Image build configuration cancelled." >&2
        fi
        return 130
        ;;
    esac
  done
  printf '\033[?25h'
  printf '\033[2J\033[H'
}

run_interactive_configuration() {
  local root_version
  root_version="$(deployment_read_version)"

  if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
    echo "Nexent 镜像构建配置"
  else
    echo "Nexent image build configuration"
  fi
  echo ""

  if [ -z "$IMAGES" ] && [ "${#REQUESTED_IMAGES[@]}" -eq 0 ] && [ -z "$COMPONENTS" ] && [ "$IMAGE" = "all" ]; then
    if [ -t 0 ]; then
      image_tui_multiselect || return $?
    else
      if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
        echo "镜像："
      else
        echo "Images:"
      fi
      echo "  management, runtime, ops, gateway, web, mcp, terminal, docs, sandbox, sandbox-full"
      if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
        IMAGES="$(prompt_choice "请输入镜像（默认：management,runtime,ops,gateway,web）：" "management,runtime,ops,gateway,web")"
      else
        IMAGES="$(prompt_choice "Enter images (default: management,runtime,ops,gateway,web): " "management,runtime,ops,gateway,web")"
      fi
    fi
  fi

  if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
    echo "镜像版本："
  else
    echo "Image version:"
  fi
  echo "  1) latest"
  if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
    echo "  2) 根目录 VERSION ($root_version)"
  else
    echo "  2) Root VERSION ($root_version)"
  fi
  local version_choice
  if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
    version_choice="$(prompt_choice "选择版本 [1/2]（默认：1）：" "1")"
  else
    version_choice="$(prompt_choice "Choose version [1/2] (default: 1): " "1")"
  fi
  case "$version_choice" in
    1|latest|"") VERSION="latest" ;;
    2|root|version|VERSION) VERSION="$root_version" ;;
    *)
      if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
        echo "不支持的版本选择：$version_choice" >&2
      else
        echo "Unsupported version choice: $version_choice" >&2
      fi
      exit 1
      ;;
  esac

  echo ""
  if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
    echo "镜像源："
    echo "  1) general（公共镜像源）"
    echo "  2) mainland（中国大陆镜像源）"
  else
    echo "Image source:"
    echo "  1) general (public image sources)"
    echo "  2) mainland (mainland China image sources and build mirrors)"
  fi
  local registry_choice
  if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
    registry_choice="$(prompt_choice "选择镜像源 [1/2]（默认：1）：" "1")"
  else
    registry_choice="$(prompt_choice "Choose image source [1/2] (default: 1): " "1")"
  fi
  case "$registry_choice" in
    2|mainland) REGISTRY="mainland" ;;
    1|general|"") REGISTRY="general" ;;
    *) REGISTRY="$registry_choice" ;;
  esac

}

if [ "$INTERACTIVE" = true ]; then
  run_interactive_configuration
fi

case "$REGISTRY" in
  general)
    PY_MIRROR_ARGS=()
    WEB_MIRROR_ARGS=()
    NPM_MIRROR_ARGS=()
    TIKTOKEN_HF_ENDPOINT=https://huggingface.co
    ;;
  mainland)
    PY_MIRROR_ARGS=(--build-arg MIRROR=https://pypi.tuna.tsinghua.edu.cn/simple --build-arg APT_MIRROR=tsinghua)
    WEB_MIRROR_ARGS=(--build-arg MIRROR=https://repo.huaweicloud.com/repository/npm/ --build-arg APK_MIRROR=tsinghua)
    NPM_MIRROR_ARGS=(--build-arg NPM_MIRROR=https://repo.huaweicloud.com/repository/npm/)
    TIKTOKEN_HF_ENDPOINT=https://hf-mirror.com
    ;;
  *)
    if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
      echo "不支持的 registry：$REGISTRY" >&2
    else
      echo "Unsupported registry: $REGISTRY" >&2
    fi
    exit 1
    ;;
esac

case "$DEPENDENCY_VARIANT" in
  cpu|gpu) ;;
  *)
    if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
      echo "不支持的 Management 和 Runtime 模型依赖变体：$DEPENDENCY_VARIANT" >&2
    else
      echo "Unsupported Management and Runtime model dependency variant: $DEPENDENCY_VARIANT" >&2
    fi
    exit 1
    ;;
esac

case "$TERMINAL_VARIANT" in
  slim|conda) ;;
  *)
    if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
      echo "不支持的 terminal 变体：$TERMINAL_VARIANT" >&2
    else
      echo "Unsupported terminal variant: $TERMINAL_VARIANT" >&2
    fi
    exit 1
    ;;
esac

run_cmd() {
  printf '+'
  printf ' %q' "$@"
  printf '\n'
  if [ "$DRY_RUN" != true ]; then
    "$@"
  fi
}

model_asset_file() {
  [ -s "$1" ] && ! head -c 128 "$1" | LC_ALL=C grep -a -q '^version https://git-lfs.github.com/spec/'
}

model_assets_complete() {
  local model_assets_dir="$1"
  local role="$2"
  model_asset_file "$model_assets_dir/nltk_data/tokenizers/punkt_tab/english/collocations.tab" || return 1
  case "$role" in
    management)
      model_asset_file "$model_assets_dir/yolox/config.json" && \
      model_asset_file "$model_assets_dir/yolox/yolox_l0.05.onnx" && \
      if [ -e "$model_assets_dir/table-transformer-structure-recognition/model.safetensors" ]; then
        model_asset_file "$model_assets_dir/table-transformer-structure-recognition/model.safetensors"
      else
        model_asset_file "$model_assets_dir/table-transformer-structure-recognition/pytorch_model.bin"
      fi
      ;;
    runtime)
      model_asset_file "$model_assets_dir/clip-vit-base-patch32/config.json" && \
      model_asset_file "$model_assets_dir/clip-vit-base-patch32/pytorch_model.bin"
      ;;
    *) return 1 ;;
  esac
}

copy_model_asset_dirs() {
  local source_dir="$1"
  local destination_dir="$2"
  shift 2
  local asset_dir
  mkdir -p "$destination_dir"
  for asset_dir in "$@"; do
    cp -R "$source_dir/$asset_dir" "$destination_dir/"
  done
}

prepare_model_assets() {
  [ "$DRY_RUN" = true ] && return 0

  local role="$1"
  local project_model_assets="$PROJECT_ROOT/model-assets"
  local home_model_assets="${HOME:-}/model-assets"
  local model_assets_repo="${MODEL_ASSETS_REPO:-}"
  local asset_dirs=(nltk_data)

  case "$role" in
    management) asset_dirs+=(table-transformer-structure-recognition yolox) ;;
    runtime) asset_dirs+=(clip-vit-base-patch32) ;;
    *) echo "Unknown model asset role: $role" >&2; return 1 ;;
  esac

  if model_assets_complete "$project_model_assets" "$role"; then
    echo "Using existing model-assets at $project_model_assets"
    return 0
  fi

  if [ -n "${HOME:-}" ] && model_assets_complete "$home_model_assets" "$role"; then
    echo "Copying cached $role model assets from $home_model_assets"
    copy_model_asset_dirs "$home_model_assets" "$project_model_assets" "${asset_dirs[@]}"
    return 0
  fi

  command -v git >/dev/null 2>&1 || {
    echo "git is required to clone model-assets for $role builds." >&2
    exit 1
  }
  git lfs version >/dev/null 2>&1 || {
    echo "git-lfs is required to pull model-assets for $role builds." >&2
    exit 1
  }

  if [ -z "$model_assets_repo" ]; then
    if [ "$REGISTRY" = "mainland" ]; then
      model_assets_repo="https://hf-mirror.com/Nexent-AI/model-assets"
    else
      model_assets_repo="https://huggingface.co/Nexent-AI/model-assets"
    fi
  fi

  local include_patterns
  include_patterns="$(printf '%s/**,' "${asset_dirs[@]}")"
  (
    local tmp_model_assets
    tmp_model_assets="$(mktemp -d "$PROJECT_ROOT/model-assets.tmp.XXXXXXXX")"
    trap 'rm -rf -- "$tmp_model_assets"' EXIT
    echo "Downloading $role model assets from $model_assets_repo"
    GIT_LFS_SKIP_SMUDGE=1 git clone --depth 1 "$model_assets_repo" "$tmp_model_assets"
    git -C "$tmp_model_assets" lfs pull --include="${include_patterns%,}" --exclude=""
    if ! model_assets_complete "$tmp_model_assets" "$role"; then
      echo "Downloaded model assets are incomplete for $role." >&2
      exit 1
    fi
    copy_model_asset_dirs "$tmp_model_assets" "$project_model_assets" "${asset_dirs[@]}"
  )
}

add_model_source_contexts() {
  local asset_dir
  for asset_dir in "$@"; do
    model_contexts+=(--build-context "source-${asset_dir##*/}=$PROJECT_ROOT/$asset_dir")
  done
}

model_cache_image() {
  local dockerfile="$1"
  local stage="$2"
  shift 2
  local key

  key="$(
    {
      # Invalidate asset images when model preparation or asset content changes.
      sed -n '/^# Prepare model layers/,/^FROM base AS litellm-models/p' "$dockerfile"
      (
        cd "$PROJECT_ROOT"
        find "$@" \( -type f -o -type l \) -print0 | LC_ALL=C sort -z | xargs -0 sha256sum
      )
    } | sha256sum | cut -d ' ' -f 1
  )"
  MODEL_CACHE_IMAGE="nexent-local-cache/$stage:$key"

  if docker image inspect "$MODEL_CACHE_IMAGE" >/dev/null 2>&1; then
    echo "Using cached model image $MODEL_CACHE_IMAGE"
  else
    local model_contexts=()
    add_model_source_contexts "$@"
    run_cmd docker buildx build --pull=false --load --target "$stage" \
      "${model_contexts[@]}" -t "$MODEL_CACHE_IMAGE" -f "$dockerfile" "$PROJECT_ROOT"
  fi
}

can_use_local_model_cache() {
  [ "$DRY_RUN" = false ] && [ "$PUSH" = false ] && [ "$NO_CACHE" = false ] && [ -z "$PLATFORM" ] &&
    command -v sha256sum >/dev/null 2>&1 && sort -z </dev/null >/dev/null 2>&1 &&
    [ "$(docker buildx inspect 2>/dev/null | awk '$1 == "Driver:" {print $2}')" = docker ]
}

build_one() {
  local name="$1"
  local dockerfile="$2"
  shift 2
  local tag="$REPO_PREFIX/$name:$VERSION"
  if [ "$PUSH" = true ] && [ "$REGISTRY" = "mainland" ]; then
    tag="$MAINLAND_REPO_PREFIX/$name:$VERSION"
  fi
  local cmd=(docker buildx build)
  if [ -n "$PLATFORM" ]; then
    cmd+=(--platform "$PLATFORM")
  fi
  cmd+=(--pull=false)
  if [ "$NO_CACHE" = true ] || { [ "$REGISTRY" = "mainland" ] && [ "$name" = "nexent-web" ]; }; then
    cmd+=(--no-cache)
  fi
  cmd+=(-t "$tag" -f "$dockerfile")
  if [ "$PUSH" = true ]; then
    cmd+=(--push)
  elif [ "$LOAD" = true ]; then
    cmd+=(--load)
  fi
  cmd+=("$@" "$PROJECT_ROOT")
  run_cmd "${cmd[@]}"
}

build_selected_image() {
  case "$1" in
    gateway) build_one nexent-gateway "$DOCKERFILE_DIR/gateway/Dockerfile" "${PY_MIRROR_ARGS[@]}" ;;
    management|runtime)
      local role="$1"
      local image_name="nexent-$role"
      [ "$DEPENDENCY_VARIANT" = "gpu" ] && image_name="${image_name}-gpu"
      local dockerfile="$DOCKERFILE_DIR/main/Dockerfile"
      local model_contexts=()
      local MODEL_CACHE_IMAGE
      local role_model_dirs=()
      prepare_model_assets "$role"
      if [ "$role" = management ]; then
        role_model_dirs=(model-assets/table-transformer-structure-recognition model-assets/yolox)
      else
        role_model_dirs=(model-assets/clip-vit-base-patch32)
      fi
      if can_use_local_model_cache; then
        model_cache_image "$dockerfile" nltk-assets model-assets/nltk_data
        model_contexts+=(--build-context "nltk-assets=docker-image://$MODEL_CACHE_IMAGE")
        model_cache_image "$dockerfile" "$role-model-assets" "${role_model_dirs[@]}"
        model_contexts+=(--build-context "$role-model-assets=docker-image://$MODEL_CACHE_IMAGE")
      else
        add_model_source_contexts model-assets/nltk_data "${role_model_dirs[@]}"
      fi
      build_one "$image_name" "$dockerfile" --target "$role" "${model_contexts[@]}" \
        --build-arg TIKTOKEN_HF_ENDPOINT="$TIKTOKEN_HF_ENDPOINT" \
        --build-arg MODEL_DEPENDENCY_VARIANT="$DEPENDENCY_VARIANT" "${PY_MIRROR_ARGS[@]}"
      ;;
    ops) build_one "nexent-$1" "$DOCKERFILE_DIR/$1/Dockerfile" "${PY_MIRROR_ARGS[@]}" ;;
    web) build_one nexent-web "$DOCKERFILE_DIR/web/Dockerfile" \
      --build-arg MAX_KNOWLEDGE_FILE_SIZE_MB="${MAX_KNOWLEDGE_FILE_SIZE_MB:-100}" \
      "${WEB_MIRROR_ARGS[@]}" ;;
    docs) build_one nexent-docs "$DOCKERFILE_DIR/docs/Dockerfile" "${WEB_MIRROR_ARGS[@]}" ;;
    mcp) build_one nexent-mcp "$DOCKERFILE_DIR/mcp/Dockerfile" "${PY_MIRROR_ARGS[@]}" ;;
    terminal)
      local image_name="nexent-ubuntu-terminal"
      [ "$TERMINAL_VARIANT" = "conda" ] && image_name="nexent-ubuntu-terminal-conda"
      build_one "$image_name" "$DOCKERFILE_DIR/terminal/Dockerfile" --build-arg TERMINAL_VARIANT="$TERMINAL_VARIANT"
      ;;
    sandbox) build_one nexent-sandbox "$DOCKERFILE_DIR/sandbox/Dockerfile" "${PY_MIRROR_ARGS[@]}" ;;
    sandbox-full) build_one nexent-sandbox-full "$DOCKERFILE_DIR/sandbox-full/Dockerfile" "${PY_MIRROR_ARGS[@]}" "${NPM_MIRROR_ARGS[@]}" ;;
    *)
      if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
        echo "不支持的镜像：$1" >&2
      else
        echo "Unsupported image: $1" >&2
      fi
      exit 1
      ;;
  esac
}

select_images_from_components() {
  local components="$1"
  local old_ifs="$IFS"
  local component normalized

  SELECTED_IMAGES=()
  IFS=','
  for component in $components; do
    normalized="$(deployment_trim "$component")"
    case "$normalized" in
      ""|infrastructure|monitoring)
        ;;
      application)
        add_image_if_missing gateway
        add_image_if_missing management
        add_image_if_missing runtime
        add_image_if_missing ops
        add_image_if_missing web
        add_image_if_missing mcp
        ;;
      terminal)
        add_image_if_missing terminal
        ;;
      sandbox)
        add_image_if_missing sandbox
        ;;
      *)
        if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
          echo "镜像构建不支持该组件：$normalized" >&2
        else
          echo "Unsupported component for image build: $normalized" >&2
        fi
        exit 1
        ;;
    esac
  done
  IFS="$old_ifs"
}

select_images_from_image_arg() {
  SELECTED_IMAGES=()
  if [ "$IMAGE" = "all" ]; then
    select_all_images
  else
    select_images_from_csv "$IMAGE"
  fi
}

SELECTED_IMAGES=()
if [ "${#REQUESTED_IMAGES[@]}" -gt 0 ]; then
  select_images_from_csv "$(deployment_join_csv "${REQUESTED_IMAGES[@]}")"
elif [ -n "$IMAGES" ]; then
  select_images_from_csv "$IMAGES"
elif [ -n "$COMPONENTS" ]; then
  select_images_from_components "$COMPONENTS"
else
  select_images_from_image_arg
fi

if [ "${#SELECTED_IMAGES[@]}" -eq 0 ]; then
  if [ "$DEPLOYMENT_LANGUAGE" = "zh" ]; then
    echo "未选择任何 Nexent 镜像进行构建。"
  else
    echo "No Nexent images selected for build."
  fi
  exit 0
fi

for selected in "${SELECTED_IMAGES[@]}"; do
  build_selected_image "$selected"
done
