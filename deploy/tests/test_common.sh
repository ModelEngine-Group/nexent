#!/usr/bin/env bash
# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=/dev/null
source "$SCRIPT_DIR/../common/common.sh"
# shellcheck source=/dev/null
source "$SCRIPT_DIR/../common/version.sh"
# shellcheck source=/dev/null
source "$SCRIPT_DIR/../k8s/env.sh"

TMP_DIR="${TMPDIR:-/tmp}/nexent-deployment-test-$$"
mkdir -p "$TMP_DIR"
trap 'rm -rf "$TMP_DIR"' EXIT
DEPLOYMENT_ROOT_ENV="$TMP_DIR/root.env"
: > "$DEPLOYMENT_ROOT_ENV"
export DEPLOYMENT_LANG=en

SHARED_STORAGE_TEMPLATE="$(cat "$SCRIPT_DIR/../k8s/helm/nexent/charts/nexent-common/templates/shared-storage.yaml")"

assert_eq() {
  local expected="$1"
  local actual="$2"
  local message="$3"
  if [ "$expected" != "$actual" ]; then
    echo "FAIL: $message"
    echo "  expected: $expected"
    echo "  actual:   $actual"
    exit 1
  fi
}

assert_not_eq() {
  local first="$1"
  local second="$2"
  local message="$3"
  if [ "$first" = "$second" ]; then
    echo "FAIL: $message"
    echo "  both: $first"
    exit 1
  fi
}

assert_contains() {
  local haystack="$1"
  local needle="$2"
  local message="$3"
  if [[ "$haystack" != *"$needle"* ]]; then
    echo "FAIL: $message"
    echo "  missing: $needle"
    echo "  in: $haystack"
    exit 1
  fi
}

assert_not_contains() {
  local haystack="$1"
  local needle="$2"
  local message="$3"
  if [[ "$haystack" == *"$needle"* ]]; then
    echo "FAIL: $message"
    echo "  unexpected: $needle"
    echo "  in: $haystack"
    exit 1
  fi
}

assert_success() {
  local message="$1"
  shift
  if ! "$@"; then
    echo "FAIL: $message"
    exit 1
  fi
}

assert_contains "$SHARED_STORAGE_TEMPLATE" $'  capacity:\n    storage: {{ $skillsSize }}\n  accessModes:' "skills PV accessModes should be a sibling of capacity"
assert_not_contains "$SHARED_STORAGE_TEMPLATE" $'    storage: {{ $skillsSize }}\n    accessModes:' "skills PV accessModes should not be nested under capacity"

write_full_config() {
  local file="$1"
  {
    echo 'schemaVersion: "1"'
    echo 'appVersion: "latest"'
    echo 'components:'
    echo '  - infrastructure'
    echo '  - application'
    echo '  - data-process'
    echo '  - terminal'
    echo 'portPolicy: "development"'
    echo 'imageSource: "local-latest"'
    echo 'sandboxMode: "full"'
  } > "$file"
}

assert_eq "en" "$(DEPLOYMENT_LANG="" LC_ALL="" LC_MESSAGES="" LANGUAGE="" LANG="en_US.UTF-8" deployment_detect_language)" "English locale should select English"
assert_eq "zh" "$(DEPLOYMENT_LANG="" LC_ALL="" LC_MESSAGES="" LANGUAGE="" LANG="zh_CN.UTF-8" deployment_detect_language)" "Chinese LANG should select Chinese"
assert_eq "zh" "$(DEPLOYMENT_LANG="" LC_ALL="zh_CN.UTF-8" LC_MESSAGES="" LANGUAGE="" LANG="en_US.UTF-8" deployment_detect_language)" "LC_ALL should take priority over LANG"
assert_eq "en" "$(DEPLOYMENT_LANG="en" LC_ALL="" LC_MESSAGES="" LANGUAGE="" LANG="zh_CN.UTF-8" deployment_detect_language)" "DEPLOYMENT_LANG should force English"
assert_eq "zh" "$(DEPLOYMENT_LANG=zh bash -c 'source deploy/common/common.sh; printf "%s" "$DEPLOYMENT_LANGUAGE"')" "language initialization should cache Chinese"
assert_eq "en" "$(DEPLOYMENT_LANG=en LANG="zh_CN.UTF-8" bash -c 'source deploy/common/common.sh; printf "%s" "$DEPLOYMENT_LANGUAGE"')" "language initialization should cache forced English"

ZH_DEPLOY_HELP="$(DEPLOYMENT_LANG="" LANG="zh_CN.UTF-8" bash "$SCRIPT_DIR/../deploy.sh" --help)"
assert_contains "$ZH_DEPLOY_HELP" "用法：" "deploy wrapper help should follow Chinese locale"
assert_contains "$ZH_DEPLOY_HELP" "--defaults" "deploy wrapper help should document defaults mode"
EN_DEPLOY_HELP="$(DEPLOYMENT_LANG=en LANG="zh_CN.UTF-8" bash "$SCRIPT_DIR/../deploy.sh" --help)"
assert_contains "$EN_DEPLOY_HELP" "Usage:" "DEPLOYMENT_LANG should force English deploy wrapper help"
assert_contains "$EN_DEPLOY_HELP" "--defaults" "English deploy wrapper help should document defaults mode"
DOCKER_DEPLOY_HELP="$(DEPLOYMENT_LANG=en bash "$SCRIPT_DIR/../docker/deploy.sh" --help)"
assert_contains "$DOCKER_DEPLOY_HELP" "--sandbox-mode MODE" "Docker deploy help should document sandbox mode selection"
DOCKER_DEPLOY_CONTENT="$(cat "$SCRIPT_DIR/../docker/deploy.sh")"
assert_contains "$DOCKER_DEPLOY_CONTENT" 'DEPLOYMENT_SANDBOX_MODE_SELECTION_ENABLED="true"' "Docker deployment should enable the Sandbox selection step"
assert_contains "$DOCKER_DEPLOY_CONTENT" 'if [ "$DEPLOYMENT_SANDBOX_MODE" = "disabled" ]' "disabled Sandbox mode should skip image pulling"
assert_contains "$DOCKER_DEPLOY_CONTENT" 'update_env_var "NEXENT_SANDBOX_DEFAULT_LEVEL"' "Docker deployment should persist the selected execution level"
assert_contains "$DOCKER_DEPLOY_CONTENT" 'current_image" = "$NEXENT_SANDBOX_IMAGE"' "Docker deployment should retain a matching fixed Sandbox container"
assert_contains "$DOCKER_DEPLOY_CONTENT" 'docker rm -f "$container_name"' "Docker deployment should replace a stale fixed Sandbox container"

ZH_ROOT_DEPLOY_HELP="$(DEPLOYMENT_LANG="" LANG="zh_CN.UTF-8" bash "$SCRIPT_DIR/../../deploy.sh" --help)"
assert_contains "$ZH_ROOT_DEPLOY_HELP" "用法：" "root deploy help should follow Chinese locale"
assert_contains "$ZH_ROOT_DEPLOY_HELP" "自动识别首次安装和已有应用升级。" "root deploy help should describe forwarding in Chinese"
assert_contains "$ZH_ROOT_DEPLOY_HELP" "--defaults" "root deploy help should document defaults mode"

ZH_UNINSTALL_HELP="$(DEPLOYMENT_LANG="" LANG="zh_CN.UTF-8" bash "$SCRIPT_DIR/../uninstall.sh" --help)"
assert_contains "$ZH_UNINSTALL_HELP" "用法：" "uninstall wrapper help should follow Chinese locale"

ZH_ROOT_UNINSTALL_HELP="$(DEPLOYMENT_LANG="" LANG="zh_CN.UTF-8" bash "$SCRIPT_DIR/../../uninstall.sh" --help)"
assert_contains "$ZH_ROOT_UNINSTALL_HELP" "用法：" "root uninstall help should follow Chinese locale"
assert_contains "$ZH_ROOT_UNINSTALL_HELP" "此根入口只转发到目标专用卸载脚本。" "root uninstall help should describe forwarding in Chinese"

ZH_IMAGE_HELP="$(DEPLOYMENT_LANG="" LANG="zh_CN.UTF-8" bash "$SCRIPT_DIR/../images/build.sh" --help)"
assert_contains "$ZH_IMAGE_HELP" "用法：deploy/images/build.sh" "image build help should follow Chinese locale"

ZH_ROOT_BUILD_HELP="$(DEPLOYMENT_LANG="" LANG="zh_CN.UTF-8" bash "$SCRIPT_DIR/../../build.sh" --help)"
assert_contains "$ZH_ROOT_BUILD_HELP" "用法：" "root build help should follow Chinese locale"
assert_contains "$ZH_ROOT_BUILD_HELP" "bash build.sh --package" "root build help should document package mode"

ZH_OFFLINE_DRY_RUN="$(DEPLOYMENT_LANG="" LANG="zh_CN.UTF-8" bash "$SCRIPT_DIR/../offline/build_offline_package.sh" --version v2.2.0 --platform amd64 --components infrastructure,application --image-source general --target docker --dry-run)"
assert_contains "$ZH_OFFLINE_DRY_RUN" "=== DRY RUN 模式 ===" "offline dry-run should follow Chinese locale"
assert_contains "$ZH_OFFLINE_DRY_RUN" "目标：docker" "offline dry-run target label should follow Chinese locale"

for image_source in general mainland; do
  expected_minio="$(APP_VERSION=v2.2.0; source "$SCRIPT_DIR/../env/image-source.$image_source.env"; printf '%s' "$MINIO_IMAGE")"
  for target in docker k8s all; do
    LANGFUSE_OFFLINE_DRY_RUN="$(DEPLOYMENT_LANG=en bash "$SCRIPT_DIR/../offline/build_offline_package.sh" \
      --version v2.2.0 --platform amd64 --components monitoring --monitoring-provider langfuse \
      --image-source "$image_source" --image-registry-prefix registry.local/nexent --target "$target" --dry-run)"
    assert_eq '1' "$(grep -Fxc "registry.local/nexent/$expected_minio" <<< "$LANGFUSE_OFFLINE_DRY_RUN")" "offline $target should list the selected MinIO image once for $image_source"
    assert_not_contains "$LANGFUSE_OFFLINE_DRY_RUN" 'quay.io/minio/minio:' "offline $target should only use the selected mirror for $image_source"
  done
done

if DEPLOYMENT_LANG="" LANG="zh_CN.UTF-8" bash "$SCRIPT_DIR/../images/build.sh" --unknown >/tmp/nexent-image-build-zh-invalid.log 2>&1; then
  echo "FAIL: unknown image build option should fail"
  exit 1
fi
assert_contains "$(cat /tmp/nexent-image-build-zh-invalid.log)" "未知选项：--unknown" "invalid image build option should follow Chinese locale"

APP_VERSION="latest"
deployment_prepare_config --app-version latest
assert_eq "infrastructure,application" "$DEPLOYMENT_COMPONENTS" "default components include infrastructure and application"
assert_eq "lightweight" "$DEPLOYMENT_SANDBOX_MODE" "the lightweight Sandbox should be enabled by default"
assert_not_contains "$DEPLOYMENT_SELECTED_DOCKER_SERVICES" "data-process" "retired component should be ignored"
deployment_prepare_config --components infrastructure,application --port-policy production --image-source general --app-version latest
assert_eq "infrastructure,application" "$DEPLOYMENT_COMPONENTS" "components should come from CLI"
assert_eq "production" "$DEPLOYMENT_PORT_POLICY" "port policy should come from CLI"
assert_eq "general" "$DEPLOYMENT_IMAGE_SOURCE" "image source should come from CLI"
assert_contains "$DEPLOYMENT_SELECTED_DOCKER_SERVICES" "nexent-web" "application services should include web"
assert_contains "$DEPLOYMENT_SELECTED_DOCKER_SERVICES" "nexent-ops" "application services should include ops"
assert_contains "$DEPLOYMENT_SELECTED_HELM_CHARTS" "nexent-ops" "application selection should include the ops Helm chart"
DOCKER_SUMMARY="$(deployment_print_summary docker)"
assert_contains "$DOCKER_SUMMARY" "Deployment components: infrastructure,application" "docker summary should include selected components"
assert_contains "$DOCKER_SUMMARY" "Port policy: production" "docker summary should include selected port policy"
assert_contains "$DOCKER_SUMMARY" "Image source: general" "docker summary should include selected image source"
assert_contains "$DOCKER_SUMMARY" "Docker services: " "docker summary should include selected services"
if [[ "$DEPLOYMENT_SELECTED_DOCKER_SERVICES" == *"nexent-data-process"* ]]; then
  echo "FAIL: application should not include data-process"
  exit 1
fi
assert_contains "$DEPLOYMENT_DOCKER_PORTS" "3000" "production should expose web"
assert_contains "$DEPLOYMENT_DOCKER_PORTS" "5013" "production should expose northbound"
assert_contains "$DEPLOYMENT_DOCKER_PORTS" "5016" "production should expose ops"

OPS_PORT=15016
assert_contains "$(deployment_compute_docker_ports)" "15016" "production should use the configured ops port"
DEPLOYMENT_PORT_POLICY=development
assert_contains "$(deployment_compute_docker_ports)" "15016" "development should use the configured ops port"
unset OPS_PORT
assert_contains "$(deployment_compute_docker_ports)" "5016" "development should default to ops port 5016"
DEPLOYMENT_COMPONENTS=infrastructure
deployment_compute_selection
assert_not_contains "$DEPLOYMENT_SELECTED_DOCKER_SERVICES" "nexent-ops" "infrastructure-only should not start ops"
assert_not_contains "$DEPLOYMENT_SELECTED_HELM_CHARTS" "nexent-ops" "infrastructure-only should not select the ops Helm chart"
assert_not_contains "$DEPLOYMENT_DOCKER_PORTS" "5016" "infrastructure-only should not reserve the ops port"

unset NEXENT_SANDBOX_IMAGE NEXENT_SANDBOX_DEFAULT_LEVEL
deployment_prepare_config --components infrastructure,application --image-source general --sandbox-mode full --app-version v2.2.0
deployment_apply_image_source
assert_eq "docker" "$NEXENT_SANDBOX_DEFAULT_LEVEL" "full Sandbox mode should enable Docker isolation"
assert_eq "nexent/nexent-sandbox-full:v2.2.0" "$NEXENT_SANDBOX_IMAGE" "full Sandbox mode should select the full image"
FULL_SANDBOX_DOCKER_ENV="$TMP_DIR/full-sandbox-docker.env"
deployment_render_docker_env "$FULL_SANDBOX_DOCKER_ENV"
assert_contains "$(cat "$FULL_SANDBOX_DOCKER_ENV")" 'NEXENT_SANDBOX_DEFAULT_LEVEL="docker"' "Docker env should enable Docker isolation for full Sandbox mode"

unset NEXENT_SANDBOX_IMAGE NEXENT_SANDBOX_DEFAULT_LEVEL
deployment_prepare_config --components infrastructure,application --image-source general --sandbox-mode disabled --app-version v2.2.0
deployment_apply_image_source
assert_eq "local" "$NEXENT_SANDBOX_DEFAULT_LEVEL" "disabled Sandbox mode should use local execution"
assert_eq "nexent/nexent-sandbox:v2.2.0" "$NEXENT_SANDBOX_IMAGE" "disabled mode should retain a valid lightweight image reference"

if deployment_prepare_config --sandbox-mode unsupported --app-version latest 2>"$TMP_DIR/invalid-sandbox-mode.log"; then
  echo "FAIL: unsupported Sandbox mode should fail validation"
  exit 1
fi
assert_contains "$(cat "$TMP_DIR/invalid-sandbox-mode.log")" "Unsupported sandbox mode: unsupported" "invalid Sandbox mode should explain supported values"

unset NEXENT_SANDBOX_IMAGE NEXENT_SANDBOX_DEFAULT_LEVEL
deployment_prepare_config --components infrastructure,application --port-policy production --image-source general --app-version latest
deployment_apply_image_source
PRODUCTION_HELM_VALUES="$TMP_DIR/production-generated-values.yaml"
NEXENT_WEB_PUBLIC_ORIGIN="" deployment_render_helm_values "$PRODUCTION_HELM_VALUES"
PRODUCTION_HELM_CONTENT="$(cat "$PRODUCTION_HELM_VALUES")"
assert_contains "$PRODUCTION_HELM_CONTENT" 'webPublicOrigin: ""' "Helm should leave the public Web origin empty by default"
assert_contains "$PRODUCTION_HELM_CONTENT" $'services:\n    northbound:\n      type: "NodePort"\n      nodePort: 30013' "production k8s should expose northbound as NodePort"
assert_contains "$PRODUCTION_HELM_CONTENT" $'services:\n    web:\n      type: "NodePort"' "production k8s should expose Web through NodePort"

unset NEXENT_IMAGE NEXENT_WEB_IMAGE NEXENT_MCP_DOCKER_IMAGE
unset ELASTICSEARCH_IMAGE POSTGRESQL_IMAGE REDIS_IMAGE MINIO_IMAGE OPENSSH_SERVER_IMAGE
unset SUPABASE_KONG SUPABASE_GOTRUE SUPABASE_DB
deployment_prepare_config --components infrastructure,application --port-policy development --image-source local-latest --image-registry-prefix https://registry.local/nexent/ --app-version latest
assert_eq "registry.local/nexent" "$DEPLOYMENT_IMAGE_REGISTRY_PREFIX" "image registry prefix should be normalized"
deployment_apply_image_source
assert_eq "registry.local/nexent/nexent/nexent:latest" "$NEXENT_IMAGE" "image registry prefix should be applied to local latest backend image"
PREFIXED_DOCKER_ENV="$TMP_DIR/prefixed-docker.env"
deployment_render_docker_env "$PREFIXED_DOCKER_ENV"
assert_contains "$(cat "$PREFIXED_DOCKER_ENV")" 'NEXENT_IMAGE_REGISTRY_PREFIX="registry.local/nexent/"' "docker env should expose registry prefix for monitoring compose images"
PREFIXED_HELM_VALUES="$TMP_DIR/prefixed-generated-values.yaml"
NEXENT_WEB_PUBLIC_ORIGIN=https://chat.example.com:8443 deployment_render_helm_values "$PREFIXED_HELM_VALUES"
PREFIXED_HELM_CONTENT="$(cat "$PREFIXED_HELM_VALUES")"
assert_contains "$PREFIXED_HELM_CONTENT" 'webPublicOrigin: "https://chat.example.com:8443"' "Helm should preserve the configured public Web origin"
assert_contains "$PREFIXED_HELM_CONTENT" 'imageRegistryPrefix: "registry.local/nexent"' "helm values should record registry prefix"
assert_contains "$PREFIXED_HELM_CONTENT" 'repository: "registry.local/nexent/nexent/nexent-management"' "helm values should use prefixed Management repositories"
assert_contains "$(sed -n '/^nexent-mcp:$/,/^[^ ]/p' "$PREFIXED_HELM_VALUES")" 'repository: "registry.local/nexent/nexent/nexent-management"' "the MCP chart should use the prefixed Management image"
assert_contains "$PREFIXED_HELM_CONTENT" 'repository: "registry.local/nexent/nexent/nexent-ops"' "helm values should use prefixed Ops repositories"
assert_contains "$PREFIXED_HELM_CONTENT" 'pullPolicy: "IfNotPresent"' "prefixed local-latest images should be pulled from the registry"
unset NEXENT_IMAGE NEXENT_WEB_IMAGE NEXENT_MCP_DOCKER_IMAGE
unset ELASTICSEARCH_IMAGE POSTGRESQL_IMAGE REDIS_IMAGE MINIO_IMAGE OPENSSH_SERVER_IMAGE
unset SUPABASE_KONG SUPABASE_GOTRUE SUPABASE_DB

deployment_prepare_config --components infrastructure --port-policy development --app-version latest
assert_eq "infrastructure" "$DEPLOYMENT_COMPONENTS" "only infrastructure should be required and added"
if [[ "$DEPLOYMENT_SELECTED_DOCKER_SERVICES" == *"nexent-web"* ]]; then
  echo "FAIL: application should not be auto-added"
  exit 1
fi

deployment_prepare_config --components infrastructure,application --port-policy development --registry-profile mainland --app-version latest
assert_eq "mainland" "$DEPLOYMENT_IMAGE_SOURCE" "legacy registry profile should map to mainland image source"

DEPLOYMENT_APP_VERSION="v1.2.3"
assert_eq "nexent/nexent:v1.2.3" "$(deployment_image_source_example_tag general)" "general image source description should list backend image tag"
assert_eq "ccr.ccs.tencentyun.com/nexent-hub/nexent:v1.2.3" "$(deployment_image_source_example_tag mainland)" "mainland image source description should list mirrored backend image tag"
assert_eq "nexent/nexent:latest" "$(deployment_image_source_example_tag local-latest)" "local-latest image source description should list local backend image tag"

if deployment_prepare_config --components infrastructure,application --port-policy development --image-source pinned --app-version latest 2>/dev/null; then
  echo "FAIL: pinned image source should be rejected"
  exit 1
fi

DEPLOYMENT_VERSION="full"
DEPLOYMENT_MODE="development"
IS_MAINLAND="Y"
deployment_prepare_config --app-version latest
assert_eq "mainland" "$DEPLOYMENT_REGISTRY_PROFILE" "legacy mainland flag should map registry profile"
assert_eq "mainland" "$DEPLOYMENT_IMAGE_SOURCE" "legacy mainland flag should map image source"
unset DEPLOYMENT_VERSION DEPLOYMENT_MODE IS_MAINLAND

FULL_CONFIG="$TMP_DIR/full.yaml"
write_full_config "$FULL_CONFIG"

APP_VERSION="v2.2.2"
NEXENT_DEPLOY_CONFIG_MODE=defaults deployment_prepare_config --local-config "$FULL_CONFIG"
assert_eq "v2.2.2" "$DEPLOYMENT_APP_VERSION" "local config appVersion should not override current VERSION"
assert_not_contains "$DEPLOYMENT_COMPONENTS" "data-process" "retired component should be ignored"
assert_eq "full" "$DEPLOYMENT_SANDBOX_MODE" "local config should restore the selected Sandbox mode"
NEXENT_DEPLOY_CONFIG_MODE=defaults deployment_prepare_config --local-config "$FULL_CONFIG" --version v2.2.3
assert_eq "v2.2.3" "$DEPLOYMENT_APP_VERSION" "explicit --version should override current VERSION"
APP_VERSION="latest"

NEXENT_DEPLOY_CONFIG_MODE=defaults deployment_prepare_config --local-config "$FULL_CONFIG" --app-version latest
deployment_apply_image_source
assert_eq "nexent/nexent:latest" "$NEXENT_IMAGE" "local-latest image should be applied"
assert_not_contains "$DEPLOYMENT_SELECTED_HELM_CHARTS" "data-process" "retired component should be ignored"

NEXENT_DEPLOY_CONFIG_MODE=defaults deployment_prepare_config --local-config "$TMP_DIR/missing.yaml" --app-version latest
assert_eq "infrastructure,application" "$DEPLOYMENT_COMPONENTS" "defaults mode should use built-in defaults when local config is absent"
assert_eq "general" "$DEPLOYMENT_IMAGE_SOURCE" "defaults mode should use built-in image source when local config is absent"

deployment_prepare_config --defaults --local-config "$TMP_DIR/missing.yaml" --app-version latest
assert_eq "infrastructure,application" "$DEPLOYMENT_COMPONENTS" "--defaults should use built-in defaults when local config is absent"
assert_eq "general" "$DEPLOYMENT_IMAGE_SOURCE" "--defaults should use built-in image source when local config is absent"

deployment_prepare_config --local-config "$FULL_CONFIG" --defaults --image-source general --app-version latest
assert_eq "true" "$DEPLOYMENT_CONFIG_FILE_LOADED" "--defaults should load saved local config"
assert_not_contains "$DEPLOYMENT_COMPONENTS" "data-process" "retired component should be ignored"
assert_eq "development" "$DEPLOYMENT_PORT_POLICY" "--defaults should include saved port policy"
assert_eq "general" "$DEPLOYMENT_IMAGE_SOURCE" "explicit CLI image source should override --defaults local config"

if deployment_prepare_config --config "$FULL_CONFIG" --app-version latest 2>"$TMP_DIR/config-tui-error.log"; then
  echo "FAIL: --config should request interactive TUI and fail without a TTY"
  exit 1
fi
assert_contains "$(cat "$TMP_DIR/config-tui-error.log")" "Interactive deployment configuration requires a TTY." "--config should no longer load a config file path"
if deployment_prepare_config --defaults --config --app-version latest 2>"$TMP_DIR/defaults-config-tui-error.log"; then
  echo "FAIL: --config should override earlier --defaults and require a TTY"
  exit 1
fi
assert_contains "$(cat "$TMP_DIR/defaults-config-tui-error.log")" "Interactive deployment configuration requires a TTY." "--config should override earlier --defaults"
deployment_prepare_config --config --defaults --local-config "$FULL_CONFIG" --app-version latest
assert_eq "true" "$DEPLOYMENT_CONFIG_FILE_LOADED" "--defaults should override earlier --config when it appears later"
if NEXENT_DEPLOY_CONFIG_MODE=tui deployment_prepare_config --app-version latest 2>"$TMP_DIR/mode-tui-error.log"; then
  echo "FAIL: NEXENT_DEPLOY_CONFIG_MODE=tui should fail without a TTY"
  exit 1
fi
assert_contains "$(cat "$TMP_DIR/mode-tui-error.log")" "Interactive deployment configuration requires a TTY." "tui mode should require a TTY"

DEPLOYMENT_VERSION="speed"
DEPLOYMENT_MODE="production"
IS_MAINLAND="Y"
deployment_prepare_config --local-config "$FULL_CONFIG" --use-local-config --app-version latest
assert_not_contains "$DEPLOYMENT_COMPONENTS" "data-process" "retired component should be ignored"
assert_not_contains "$DEPLOYMENT_SELECTED_DOCKER_SERVICES" "data-process" "retired component should be ignored"
assert_eq "development" "$DEPLOYMENT_PORT_POLICY" "use local config should keep saved port policy over legacy mode"
assert_eq "full" "$DEPLOYMENT_VERSION" "legacy speed input must retain authentication"
assert_eq "local-latest" "$DEPLOYMENT_IMAGE_SOURCE" "use local config should keep saved image source over legacy mainland flag"
unset DEPLOYMENT_VERSION DEPLOYMENT_MODE IS_MAINLAND

LOCAL_HELM_VALUES="$TMP_DIR/local-generated-values.yaml"
deployment_render_helm_values "$LOCAL_HELM_VALUES"
LOCAL_HELM_CONTENT="$(cat "$LOCAL_HELM_VALUES")"
assert_contains "$(sed -n '/^nexent-mcp:$/,/^[^ ]/p' "$LOCAL_HELM_VALUES")" 'repository: "nexent/nexent-management"' "local-latest should render the shared Management image for MCP"
assert_contains "$LOCAL_HELM_CONTENT" "repository: \"nexent/nexent-ops\"" "local-latest should render the Ops image"
assert_contains "$LOCAL_HELM_CONTENT" "pullPolicy: \"Never\"" "local-latest should render mcp chart with local pull policy"
assert_contains "$LOCAL_HELM_CONTENT" "repository: \"nexent/nexent-mcp\"" "local-latest should keep common mcp docker image"

FAKE_DOCKER_DIR="$TMP_DIR/fake-docker"
FAKE_DOCKER_LOG="$TMP_DIR/fake-docker.log"
mkdir -p "$FAKE_DOCKER_DIR"
cat > "$FAKE_DOCKER_DIR/docker" <<'SH'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "$FAKE_DOCKER_LOG"

if [ "${1:-}" = "image" ] && [ "${2:-}" = "inspect" ]; then
  shift 2
  image=""
  while [ "$#" -gt 0 ]; do
    case "$1" in
      --format)
        shift 2
        ;;
      *)
        image="$1"
        shift
        ;;
    esac
  done
  [ "$image" = "missing/nexent:latest" ] && exit 1
  printf '%s\n' "${FAKE_DOCKER_IMAGE_ID:-sha256:fake-image-id}"
  exit 0
fi

echo "unexpected docker command: $*" >&2
exit 2
SH
chmod +x "$FAKE_DOCKER_DIR/docker"

(
  PATH="$FAKE_DOCKER_DIR:$PATH"
  export PATH FAKE_DOCKER_LOG
  FAKE_DOCKER_IMAGE_ID="sha256:first-local-image"
  export FAKE_DOCKER_IMAGE_ID

  first_image_checksum="$(deployment_image_rollout_checksum "nexent/nexent:latest")"
  first_rollout_checksums="$(
    NEXENT_IMAGE="nexent/nexent:latest" \
    NEXENT_WEB_IMAGE="nexent/nexent-web:latest" \
    OPENSSH_SERVER_IMAGE="nexent/nexent-ubuntu-terminal:latest" \
      deployment_render_image_rollout_checksums
  )"

  FAKE_DOCKER_IMAGE_ID="sha256:second-local-image"
  export FAKE_DOCKER_IMAGE_ID
  second_image_checksum="$(deployment_image_rollout_checksum "nexent/nexent:latest")"
  second_rollout_checksums="$(
    NEXENT_IMAGE="nexent/nexent:latest" \
    NEXENT_WEB_IMAGE="nexent/nexent-web:latest" \
    OPENSSH_SERVER_IMAGE="nexent/nexent-ubuntu-terminal:latest" \
      deployment_render_image_rollout_checksums
  )"

  assert_not_eq "$first_image_checksum" "$second_image_checksum" "local image ID changes should change image rollout checksum"
  assert_not_eq "$first_rollout_checksums" "$second_rollout_checksums" "rendered image rollout checksums should change when local image IDs change"
  assert_contains "$first_rollout_checksums" "backendImage:" "image rollout checksums should include backend image"
  assert_contains "$first_rollout_checksums" "webImage:" "image rollout checksums should include web image"
  assert_contains "$first_rollout_checksums" "sshImage:" "image rollout checksums should include ssh image"

  missing_checksum_a="$(deployment_image_rollout_checksum "missing/nexent:latest" 2>/dev/null)"
  FAKE_DOCKER_IMAGE_ID="sha256:third-local-image"
  export FAKE_DOCKER_IMAGE_ID
  missing_checksum_b="$(deployment_image_rollout_checksum "missing/nexent:latest" 2>/dev/null)"
  assert_eq "$missing_checksum_a" "$missing_checksum_b" "missing local image should use stable image reference fallback"
)

assert_contains "$(cat "$FAKE_DOCKER_LOG")" "image inspect --format {{.Id}} nexent/nexent:latest" "image fingerprint should inspect local Docker image"
if grep -Eq '(^| )(pull|manifest|buildx|imagetools)( |$)' "$FAKE_DOCKER_LOG"; then
  echo "FAIL: image fingerprint should not use remote Docker commands"
  cat "$FAKE_DOCKER_LOG"
  exit 1
fi

K8S_CHART_DIR="$SCRIPT_DIR/../k8s/helm/nexent"
assert_contains "$(cat "$K8S_CHART_DIR/charts/nexent-config/templates/deployment.yaml")" "checksum/nexent-backend-image" "config deployment should include backend image rollout annotation"
assert_contains "$(cat "$K8S_CHART_DIR/charts/nexent-config/templates/deployment.yaml")" "checksum/nexent-env" "config deployment should include env rollout annotation"
assert_not_contains "$(cat "$K8S_CHART_DIR/charts/nexent-config/templates/deployment.yaml")" "checksum/nexent-backend:" "config deployment should not keep removed backend rollout annotation"
assert_contains "$(cat "$K8S_CHART_DIR/charts/nexent-runtime/templates/deployment.yaml")" "checksum/nexent-backend-image" "runtime deployment should include backend image rollout annotation"
assert_contains "$(cat "$K8S_CHART_DIR/charts/nexent-runtime/templates/deployment.yaml")" "checksum/nexent-env" "runtime deployment should include env rollout annotation"
assert_not_contains "$(cat "$K8S_CHART_DIR/charts/nexent-runtime/templates/deployment.yaml")" "checksum/nexent-backend:" "runtime deployment should not keep removed backend rollout annotation"
assert_contains "$(cat "$K8S_CHART_DIR/charts/nexent-mcp/templates/deployment.yaml")" "checksum/nexent-backend-image" "mcp deployment should include backend image rollout annotation"
assert_contains "$(cat "$K8S_CHART_DIR/charts/nexent-mcp/templates/deployment.yaml")" "checksum/nexent-env" "mcp deployment should include env rollout annotation"
assert_not_contains "$(cat "$K8S_CHART_DIR/charts/nexent-mcp/templates/deployment.yaml")" "checksum/nexent-backend:" "mcp deployment should not keep removed backend rollout annotation"
assert_contains "$(cat "$K8S_CHART_DIR/charts/nexent-gateway/templates/deployment.yaml")" "checksum/nexent-gateway-image" "northbound deployment should include gateway image rollout annotation"
assert_contains "$(cat "$K8S_CHART_DIR/charts/nexent-gateway/templates/deployment.yaml")" "checksum/nexent-env" "northbound deployment should include env rollout annotation"
assert_not_contains "$(cat "$K8S_CHART_DIR/charts/nexent-gateway/templates/deployment.yaml")" "checksum/nexent-backend:" "northbound deployment should not keep removed backend rollout annotation"
assert_contains "$(cat "$K8S_CHART_DIR/charts/nexent-web/templates/deployment.yaml")" "checksum/nexent-web-image" "web deployment should include web image rollout annotation"
assert_contains "$(cat "$K8S_CHART_DIR/charts/nexent-web/templates/deployment.yaml")" "checksum/nexent-env" "web deployment should include env rollout annotation"
assert_contains "$(cat "$K8S_CHART_DIR/charts/nexent-common/templates/configmap.yaml")" "CAS_DEFAULT_TENANT_ID" "common configmap should expose the CAS default tenant"
assert_contains "$(cat "$K8S_CHART_DIR/charts/nexent-common/values.yaml")" "defaultTenantId: \"tenant_id\"" "common values should preserve the CAS default tenant"
assert_contains "$(cat "$K8S_CHART_DIR/charts/nexent-common/templates/configmap.yaml")" "CAS_DEFAULT_ROLE" "common configmap should expose the CAS default role"
assert_contains "$(cat "$K8S_CHART_DIR/charts/nexent-common/values.yaml")" "defaultRole: \"USER\"" "common values should preserve the CAS default role"
CAS_ENV_FILE="$TMP_DIR/cas.env"
printf 'CAS_DEFAULT_TENANT_ID=synthetic-tenant\nCAS_DEFAULT_ROLE=ADMIN\n' > "$CAS_ENV_FILE"
CAS_ENV_DATA="$(k8s_env_file_data "$CAS_ENV_FILE")"
assert_contains "$CAS_ENV_DATA" "CAS_DEFAULT_TENANT_ID: \"$(printf '%s' synthetic-tenant | base64 | tr -d '\r\n')\"" "k8s env Secret should preserve the configured CAS default tenant"
assert_contains "$CAS_ENV_DATA" "CAS_DEFAULT_ROLE: \"$(printf '%s' ADMIN | base64 | tr -d '\r\n')\"" "k8s env Secret should preserve the configured CAS default role"
assert_contains "$(cat "$SCRIPT_DIR/../env/.env.example")" "CAS_DEFAULT_ROLE=USER" "docker environment example should preserve the CAS default role"
assert_contains "$(cat "$K8S_CHART_DIR/charts/nexent-common/templates/configmap.yaml")" "CAS_HEARTBEAT_URL" "common configmap should expose the CAS heartbeat URL"
assert_contains "$(cat "$K8S_CHART_DIR/charts/nexent-common/templates/configmap.yaml")" "CAS_HEARTBEAT_INTERVAL_SECONDS" "common configmap should expose the CAS heartbeat interval"
assert_contains "$(cat "$K8S_CHART_DIR/charts/nexent-common/templates/configmap.yaml")" "CAS_HEARTBEAT_COOKIE_NAME" "common configmap should expose the CAS heartbeat cookie name"
assert_contains "$(cat "$K8S_CHART_DIR/charts/nexent-common/values.yaml")" "heartbeatIntervalSeconds: \"300\"" "common values should default the CAS heartbeat interval to five minutes"
assert_contains "$(cat "$K8S_CHART_DIR/charts/nexent-openssh/templates/deployment.yaml")" "checksum/nexent-ssh-image" "openssh deployment should include ssh image rollout annotation"
assert_contains "$(cat "$K8S_CHART_DIR/charts/nexent-openssh/templates/deployment.yaml")" "checksum/nexent-env" "openssh deployment should include env rollout annotation"
assert_contains "$(cat "$SCRIPT_DIR/../k8s/helm/nexent-infrastructure/charts/nexent-minio/templates/deployment.yaml")" "checksum/nexent-env" "minio deployment should include env rollout annotation"
assert_not_contains "$(cat "$K8S_CHART_DIR/charts/nexent-web/templates/deployment.yaml")" "checksum/nexent-web:" "web deployment should not keep component-named env checksum annotation"
assert_not_contains "$(cat "$K8S_CHART_DIR/charts/nexent-openssh/templates/deployment.yaml")" "checksum/nexent-ssh:" "openssh deployment should not keep component-named env checksum annotation"
assert_not_contains "$(cat "$SCRIPT_DIR/../k8s/helm/nexent-infrastructure/charts/nexent-minio/templates/deployment.yaml")" "checksum/nexent-minio" "minio deployment should not keep component-named env checksum annotation"

ENV_CHECKSUM_A="$TMP_DIR/env-checksum-a.env"
cat > "$ENV_CHECKSUM_A" <<'ENV'
# ignored comment

BETA=two
ALPHA=one
export GAMMA="three"
not an assignment
ENV
DEPLOYMENT_ROOT_ENV="$ENV_CHECKSUM_A"
ENV_CHECKSUM_PAYLOAD_A="$(deployment_env_values_payload)"
ENV_CHECKSUM_A_VALUE="$(deployment_env_values_checksum)"
assert_eq $'ALPHA=one\nBETA=two\nGAMMA="three"' "$ENV_CHECKSUM_PAYLOAD_A" "env checksum payload should normalize valid assignments by key"

ENV_CHECKSUM_B="$TMP_DIR/env-checksum-b.env"
cat > "$ENV_CHECKSUM_B" <<'ENV'

export GAMMA="three"
# another ignored comment
ALPHA=one
BETA=two
ENV
DEPLOYMENT_ROOT_ENV="$ENV_CHECKSUM_B"
ENV_CHECKSUM_B_VALUE="$(deployment_env_values_checksum)"
assert_eq "$ENV_CHECKSUM_A_VALUE" "$ENV_CHECKSUM_B_VALUE" "env checksum should ignore comments, blank lines, and assignment order"

ENV_CHECKSUM_C="$TMP_DIR/env-checksum-c.env"
cat > "$ENV_CHECKSUM_C" <<'ENV'
ALPHA=one
BETA=changed
GAMMA="three"
ENV
DEPLOYMENT_ROOT_ENV="$ENV_CHECKSUM_C"
ENV_CHECKSUM_C_VALUE="$(deployment_env_values_checksum)"
assert_not_eq "$ENV_CHECKSUM_A_VALUE" "$ENV_CHECKSUM_C_VALUE" "env checksum should change when any valid env value changes"

MONITORING_ROOT_ENV="$TMP_DIR/monitoring-root.env"
MONITORING_EXAMPLE_TMP="$TMP_DIR/monitoring.env.example"
MONITORING_ENV_TMP="$TMP_DIR/monitoring.env"
cp "$SCRIPT_DIR/../env/monitoring.env.example" "$MONITORING_EXAMPLE_TMP"
cat > "$MONITORING_ROOT_ENV" <<'ENV'
LANGSMITH_API_KEY=ls-root-fallback
MONITORING_PROVIDER=root-provider
ENV
DEPLOYMENT_ROOT_ENV="$MONITORING_ROOT_ENV"
deployment_source_env_file "$MONITORING_ROOT_ENV"
deployment_prepare_config --components infrastructure,application,monitoring --monitoring-provider langsmith --app-version latest
deployment_prepare_monitoring_env k8s
assert_eq "true" "$(deployment_get_env_var_file "$MONITORING_ENV_TMP" "ENABLE_TELEMETRY")" "monitoring.env should record selected monitoring enablement"
assert_eq "langsmith" "$(deployment_get_env_var_file "$MONITORING_ENV_TMP" "MONITORING_PROVIDER")" "monitoring.env should record selected provider"
assert_eq "https://smith.langchain.com/" "$(deployment_get_env_var_file "$MONITORING_ENV_TMP" "MONITORING_DASHBOARD_URL")" "monitoring.env should record K8s dashboard URL"
assert_eq "SU,SPEED" "$(deployment_get_env_var_file "$MONITORING_ENV_TMP" "MONITORING_DASHBOARD_ALLOWED_ROLES")" "monitoring.env should default dashboard roles compatibly"
assert_eq "http://nexent-otel-collector:4318" "$(deployment_get_env_var_file "$MONITORING_ENV_TMP" "OTEL_EXPORTER_OTLP_ENDPOINT")" "monitoring.env should record K8s OTLP endpoint"
assert_eq "otel-collector-langsmith-config.yml" "$(deployment_get_env_var_file "$MONITORING_ENV_TMP" "OTEL_COLLECTOR_CONFIG_FILE")" "monitoring.env should record K8s collector config file"
assert_eq "ls-root-fallback" "$(deployment_get_env_var_file "$MONITORING_ENV_TMP" "LANGSMITH_API_KEY")" "monitoring.env should migrate LangSmith key from root .env when missing"
MONITORING_PAYLOAD="$(deployment_env_values_payload)"
assert_contains "$MONITORING_PAYLOAD" 'MONITORING_PROVIDER="langsmith"' "monitoring.env should override duplicate root monitoring keys in checksum payload"
assert_not_contains "$MONITORING_PAYLOAD" "MONITORING_PROVIDER=root-provider" "root monitoring provider should not win over monitoring.env"
MONITORING_CHECKSUM_A="$(deployment_env_values_checksum)"
deployment_update_env_var_file "$MONITORING_ENV_TMP" "MONITORING_TRACE_MAX_CHARS" "1234"
MONITORING_CHECKSUM_B="$(deployment_env_values_checksum)"
assert_not_eq "$MONITORING_CHECKSUM_A" "$MONITORING_CHECKSUM_B" "env checksum should change when monitoring.env changes"
deployment_update_env_var_file "$MONITORING_ENV_TMP" "MONITORING_DASHBOARD_ALLOWED_ROLES" "SU,ADMIN,SPEED"
MONITORING_HELM_VALUES="$TMP_DIR/monitoring-generated-values.yaml"
deployment_render_helm_values "$MONITORING_HELM_VALUES"
MONITORING_HELM_CONTENT="$(cat "$MONITORING_HELM_VALUES")"
assert_contains "$MONITORING_HELM_CONTENT" 'provider: "langsmith"' "Helm values should render monitoring provider from monitoring.env"
assert_contains "$MONITORING_HELM_CONTENT" 'dashboardAllowedRoles: "SU,ADMIN,SPEED"' "Helm values should render dashboard roles from monitoring.env"
assert_contains "$MONITORING_HELM_CONTENT" 'langsmithApiKey: "ls-root-fallback"' "Helm values should pass LangSmith key to monitoring collector values"
assert_contains "$MONITORING_HELM_CONTENT" 'configFile: "otel-collector-langsmith-config.yml"' "Helm values should pass collector config from monitoring.env"
deployment_update_env_var_file "$MONITORING_ENV_TMP" "MONITORING_DASHBOARD_ALLOWED_ROLES" ""
deployment_render_helm_values "$MONITORING_HELM_VALUES"
MONITORING_HELM_CONTENT="$(cat "$MONITORING_HELM_VALUES")"
assert_contains "$MONITORING_HELM_CONTENT" 'dashboardAllowedRoles: ""' "Helm values should preserve an explicitly empty dashboard role list"
deployment_update_env_var_file "$MONITORING_ENV_TMP" "LANGFUSE_INIT_PROJECT_PUBLIC_KEY" "pk-test"
deployment_update_env_var_file "$MONITORING_ENV_TMP" "LANGFUSE_INIT_PROJECT_SECRET_KEY" "sk-test"
deployment_update_env_var_file "$MONITORING_ENV_TMP" "LANGFUSE_OTLP_AUTH_HEADER" "Basic stale"
deployment_update_env_var_file "$MONITORING_ENV_TMP" "MONITORING_DASHBOARD_URL" ""
deployment_prepare_config --components infrastructure,application,monitoring --monitoring-provider langfuse --app-version latest
deployment_prepare_monitoring_env docker
EXPECTED_LANGFUSE_AUTH_HEADER="Basic $(printf "%s:%s" "pk-test" "sk-test" | base64 | tr -d '\n')"
assert_eq "$EXPECTED_LANGFUSE_AUTH_HEADER" "$(deployment_get_env_var_file "$MONITORING_ENV_TMP" "LANGFUSE_OTLP_AUTH_HEADER")" "monitoring.env should refresh derived Langfuse OTLP auth header"
assert_eq "../assets/monitoring/otel-collector-langfuse-config.yml" "$(deployment_get_env_var_file "$MONITORING_ENV_TMP" "OTEL_COLLECTOR_CONFIG_FILE")" "monitoring.env should record Docker collector config file"
assert_eq "http://localhost:3001" "$(deployment_get_env_var_file "$MONITORING_ENV_TMP" "MONITORING_DASHBOARD_URL")" "empty monitoring dashboard URL should use the selected provider default"
deployment_update_env_var_file "$MONITORING_ENV_TMP" "MONITORING_DASHBOARD_URL" "https://monitor.example.com/custom"
deployment_prepare_config --components infrastructure,application,monitoring --monitoring-provider phoenix --app-version latest
deployment_prepare_monitoring_env docker
assert_eq "https://monitor.example.com/custom" "$(deployment_get_env_var_file "$MONITORING_ENV_TMP" "MONITORING_DASHBOARD_URL")" "explicit monitoring dashboard URL should be preserved"
deployment_prepare_config --components infrastructure,application --monitoring-provider phoenix --app-version latest
deployment_prepare_monitoring_env docker
assert_eq "" "$(deployment_get_env_var_file "$MONITORING_ENV_TMP" "MONITORING_DASHBOARD_URL")" "disabled monitoring should clear dashboard URL"
while IFS='=' read -r key _; do
  [[ "$key" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || continue
  unset "$key"
done < "$MONITORING_EXAMPLE_TMP"
unset DEPLOYMENT_MONITORING_PROVIDER

DEPLOYMENT_ROOT_ENV="$TMP_DIR/missing-env-file.env"
MISSING_ENV_CHECKSUM_A="$(deployment_env_values_checksum 2>/dev/null)"
MISSING_ENV_CHECKSUM_B="$(deployment_env_values_checksum 2>/dev/null)"
assert_eq "$MISSING_ENV_CHECKSUM_A" "$MISSING_ENV_CHECKSUM_B" "missing env file should use a stable empty checksum fallback"

K8S_DEPLOY_CHECKSUM_BLOCK="$(awk '/render_runtime_secret_values\(\) {/,/deployment_render_image_rollout_checksums/' "$SCRIPT_DIR/../k8s/deploy.sh")"
assert_contains "$K8S_DEPLOY_CHECKSUM_BLOCK" 'env_checksum="$(deployment_env_values_checksum)"' "k8s deploy should compute rollout checksum from root and monitoring env files"
assert_contains "$K8S_DEPLOY_CHECKSUM_BLOCK" "printf '    env: %s\\n'" "k8s deploy should render the combined env checksum under the env name"
assert_not_contains "$K8S_DEPLOY_CHECKSUM_BLOCK" "printf '    backend:" "k8s deploy should not render the removed backend rollout checksum"
assert_not_contains "$K8S_DEPLOY_CHECKSUM_BLOCK" "backend_checksum" "k8s deploy should not compute the removed backend rollout checksum"
assert_not_contains "$K8S_DEPLOY_CHECKSUM_BLOCK" 'ELASTICSEARCH_API_KEY' "k8s deploy should not enumerate backend env variables in rollout checksum"
assert_not_contains "$K8S_DEPLOY_CHECKSUM_BLOCK" "printf '    web:" "k8s deploy should not render component-named env checksum keys"

DEPLOYMENT_VERSION="speed"
if deployment_prepare_config --local-config "$FULL_CONFIG" --reconfigure --image-source general --app-version latest 2>"$TMP_DIR/reconfigure-tui-error.log"; then
  echo "FAIL: --reconfigure should request interactive TUI and fail without a TTY"
  exit 1
fi
assert_contains "$(cat "$TMP_DIR/reconfigure-tui-error.log")" "Interactive deployment configuration requires a TTY." "--reconfigure should require a TTY"
NEXENT_DEPLOY_CONFIG_MODE=defaults deployment_prepare_config --local-config "$FULL_CONFIG" --image-source general --app-version latest
assert_eq "true" "$DEPLOYMENT_CONFIG_FILE_LOADED" "defaults mode should load local config without entering TUI"
assert_not_contains "$DEPLOYMENT_COMPONENTS" "data-process" "retired component should be ignored"
assert_eq "development" "$DEPLOYMENT_PORT_POLICY" "defaults mode should include saved port policy"
assert_eq "general" "$DEPLOYMENT_IMAGE_SOURCE" "explicit image source should override defaults mode local config"
unset DEPLOYMENT_VERSION

HELM_VALUES="$TMP_DIR/generated-values.yaml"
deployment_render_helm_values "$HELM_VALUES"
assert_contains "$(sed -n '1,260p' "$HELM_VALUES")" "type: \"NodePort\"" "development policy should render NodePort values"
assert_contains "$(sed -n '1,260p' "$HELM_VALUES")" "enabled: true" "selected charts should be enabled"

DOCKER_ENV="$TMP_DIR/.env.generated"
deployment_render_docker_env "$DOCKER_ENV"
assert_contains "$(sed -n '1,120p' "$DOCKER_ENV")" "NEXENT_IMAGE=" "docker generated env should contain image variables"
assert_not_contains "$(sed -n '1,120p' "$DOCKER_ENV")" "ENABLE_TELEMETRY=" "docker generated env should not contain monitoring enablement"
assert_not_contains "$(sed -n '1,120p' "$DOCKER_ENV")" "MONITORING_PROVIDER=" "docker generated env should not contain monitoring provider"
assert_not_contains "$(sed -n '1,120p' "$DOCKER_ENV")" "MONITORING_DASHBOARD_URL=" "docker generated env should not contain monitoring dashboard URL"
if grep -Eq '^DEPLOYMENT_(SCHEMA_VERSION|COMPONENTS|PORT_POLICY|IMAGE_SOURCE|REGISTRY_PROFILE|APP_VERSION|MONITORING_PROVIDER|SELECTED_DOCKER_SERVICES|DOCKER_PORTS)=' "$DOCKER_ENV"; then
  echo "FAIL: docker generated env should not contain persisted deployment decisions"
  exit 1
fi

COMMON_MONITORING_CONFIG_BLOCK="$(awk '/deployment_monitoring_env_example_file\(\)/,/^deployment_sha256_string\(\)/' "$SCRIPT_DIR/../common/common.sh")"
assert_contains "$COMMON_MONITORING_CONFIG_BLOCK" 'deployment_prepare_monitoring_env()' "common deploy should prepare monitoring.env"
assert_contains "$COMMON_MONITORING_CONFIG_BLOCK" 'deployment_sync_env_defaults "$example_file" "$env_file"' "common deploy should sync monitoring.env defaults"
assert_contains "$COMMON_MONITORING_CONFIG_BLOCK" 'deployment_source_env_file "$env_file"' "common deploy should source generated monitoring.env"
assert_contains "$COMMON_MONITORING_CONFIG_BLOCK" 'deployment_update_monitoring_env_var "OTEL_EXPORTER_OTLP_ENDPOINT" "$otlp_endpoint"' "common deploy should persist target OTLP endpoint in monitoring.env"
assert_contains "$COMMON_MONITORING_CONFIG_BLOCK" 'deployment_update_monitoring_env_var "OTEL_COLLECTOR_CONFIG_FILE" "$collector_config_file"' "common deploy should persist monitoring collector config in monitoring.env"
assert_contains "$COMMON_MONITORING_CONFIG_BLOCK" 'otel-collector-phoenix-config.yml' "common deploy should map phoenix to its collector config"
assert_contains "$COMMON_MONITORING_CONFIG_BLOCK" 'otel-collector-langfuse-config.yml' "common deploy should map langfuse to its collector config"
assert_contains "$COMMON_MONITORING_CONFIG_BLOCK" 'otel-collector-langsmith-config.yml' "common deploy should map langsmith to its collector config"
assert_not_contains "$COMMON_MONITORING_CONFIG_BLOCK" 'update_env_var "OTEL_EXPORTER_OTLP_ENDPOINT"' "common monitoring prep should not write monitoring keys to deploy/env/.env"

DOCKER_MONITORING_CONFIG_BLOCK="$(awk '/docker_monitoring_active_services\(\)/,/^pull_mcp_image\(\)/' "$SCRIPT_DIR/../docker/deploy.sh")"
assert_contains "$DOCKER_MONITORING_CONFIG_BLOCK" 'deployment_prepare_monitoring_env docker' "docker deploy should use shared monitoring.env preparation"
assert_contains "$DOCKER_MONITORING_CONFIG_BLOCK" 'docker_monitoring_active_services()' "docker deploy should define active monitoring services"
assert_contains "$DOCKER_MONITORING_CONFIG_BLOCK" 'docker_monitoring_profile_services()' "docker deploy should enumerate monitoring profile services"
assert_contains "$DOCKER_MONITORING_CONFIG_BLOCK" 'docker_monitoring_container_names()' "docker deploy should enumerate monitoring containers for cleanup"
assert_contains "$DOCKER_MONITORING_CONFIG_BLOCK" 'stop_monitoring_services()' "docker deploy should define full monitoring stop cleanup"
assert_contains "$DOCKER_MONITORING_CONFIG_BLOCK" 'cleanup_stale_monitoring_services()' "docker deploy should define stale monitoring cleanup"
assert_contains "$DOCKER_MONITORING_CONFIG_BLOCK" 'langfuse-worker langfuse-web langfuse-clickhouse langfuse-minio langfuse-redis langfuse-postgres' "docker deploy should treat Langfuse services as one provider bundle"
assert_contains "$DOCKER_MONITORING_CONFIG_BLOCK" 'down --remove-orphans' "docker deploy should stop monitoring services when monitoring is disabled"
assert_contains "$DOCKER_MONITORING_CONFIG_BLOCK" 'rm -f "${stale_services[@]}"' "docker deploy should remove stale monitoring containers without deleting volumes"
assert_not_contains "$DOCKER_MONITORING_CONFIG_BLOCK" 'update_env_var "OTEL_EXPORTER_OTLP_ENDPOINT"' "docker deploy should not write monitoring keys to deploy/env/.env"
assert_not_contains "$DOCKER_MONITORING_CONFIG_BLOCK" "LANGFUSE_OLTP_AUTH_HEADER" "docker deploy should not use the misspelled Langfuse OLTP auth header alias"

if [ -e "$SCRIPT_DIR/../docker/start-monitoring.sh" ]; then
  echo "FAIL: standalone monitoring script should be removed"
  exit 1
fi
DOCKER_COMPOSE_FILE="$SCRIPT_DIR/../docker/compose/docker-compose.yml"
DOCKER_PROD_COMPOSE_FILE="$SCRIPT_DIR/../docker/compose/docker-compose.prod.yml"
DOCKER_DEV_COMPOSE_FILE="$SCRIPT_DIR/../docker/compose/docker-compose.dev.yml"
for compose_file in "$DOCKER_COMPOSE_FILE" "$DOCKER_PROD_COMPOSE_FILE"; do
  CONFIG_COMPOSE_BLOCK="$(awk '/^  nexent-management:/,/^  nexent-runtime:/' "$compose_file")"
  RUNTIME_COMPOSE_BLOCK="$(awk '/^  nexent-runtime:/,/^  nexent-mcp:/' "$compose_file")"
  WEB_COMPOSE_BLOCK="$(awk '/^  nexent-web:/,/^  redis:/' "$compose_file")"
  assert_contains "$CONFIG_COMPOSE_BLOCK" $'env_file:\n      - ../../env/.env\n      - ../../env/monitoring.env' "docker config service should load monitoring.env after root .env"
  assert_contains "$RUNTIME_COMPOSE_BLOCK" $'env_file:\n      - ../../env/.env\n      - ../../env/monitoring.env' "docker runtime service should load monitoring.env after root .env"
  assert_contains "$CONFIG_COMPOSE_BLOCK" '${ROOT_DIR}/memory-provider-plugins:/mnt/nexent-data/memory-provider-plugins' "docker config service should mount external memory provider plugins"
  assert_contains "$RUNTIME_COMPOSE_BLOCK" '${ROOT_DIR}/memory-provider-plugins:/mnt/nexent-data/memory-provider-plugins' "docker runtime service should mount external memory provider plugins"
  assert_contains "$CONFIG_COMPOSE_BLOCK" '${ROOT_DIR}/official-skills-zip:/mnt/nexent/official-skills-zip:ro' "Config should read bundled Skills from ROOT_DIR"
  assert_contains "$CONFIG_COMPOSE_BLOCK" '${ROOT_DIR}/official-agents:/mnt/nexent/official-agents' "Config should persist official Agents under ROOT_DIR"
  assert_not_contains "$(cat "$compose_file")" 'NEXENT_USER_DIR' "legacy workspace settings should be ignored"
  if grep -Eq ':/mnt/nexent(:|[[:space:]]|$)' "$compose_file"; then
    echo "FAIL: Compose must mount only the required workspace subdirectories" >&2
    exit 1
  fi
  assert_contains "$RUNTIME_COMPOSE_BLOCK" '${ROOT_DIR}/agent-workspace:/mnt/nexent/workdir' "docker runtime should bind its workspace under ROOT_DIR"
  assert_contains "$RUNTIME_COMPOSE_BLOCK" 'NEXENT_SANDBOX_DOCKER_WORKSPACE_SOURCE: "${ROOT_DIR}/agent-workspace"' "docker runtime should pass the workspace host path to the sandbox"
  assert_not_contains "$(cat "$compose_file")" $'\nvolumes:' "docker compose should define workspace mounts on the runtime service"
  assert_not_contains "$(awk '/^  nexent-mcp:/,/^  nexent-gateway:/' "$compose_file")" "monitoring.env" "docker mcp service should not receive monitoring.env"
  assert_not_contains "$(awk '/^  nexent-gateway:/,/^  nexent-web:/' "$compose_file")" "monitoring.env" "docker northbound service should not receive monitoring.env"
  assert_contains "$CONFIG_COMPOSE_BLOCK" '${ROOT_DIR}/project-config:/mnt/nexent-data/project-config' "Management must own brand storage"
  assert_contains "$CONFIG_COMPOSE_BLOCK" 'FILE_UPLOAD_SIZE_LIMIT: "${FILE_UPLOAD_SIZE_LIMIT:-10}"' "Management must initialize the upload limit"
  assert_not_contains "$WEB_COMPOSE_BLOCK" 'project-config:' "static Web must not mount brand storage"
  assert_not_contains "$WEB_COMPOSE_BLOCK" '../../env/.env' "static Web must not receive application secrets"
  assert_contains "$WEB_COMPOSE_BLOCK" '"3000:3000"' "Web port must be fixed"
  assert_contains "$WEB_COMPOSE_BLOCK" 'com.nexent.web.tls-cert-sha256: "${NEXENT_WEB_TLS_CERT_SHA256:-}"' "replacing the Web certificate should change its Compose service configuration"
  assert_not_contains "$(cat "$compose_file")" 'nexent-nginx:' "only the static Web container must be deployed"
  MINIO_COMPOSE_BLOCK="$(awk '/^  nexent-minio:/,/^  nexent-openssh-server:/' "$compose_file")"
  assert_contains "$MINIO_COMPOSE_BLOCK" '${ROOT_DIR}/minio/data:/data' "docker MinIO should bind the persistent host directory to the image data path"
  assert_contains "$MINIO_COMPOSE_BLOCK" "minio server /data" "docker MinIO should serve objects from the bind-mounted data path"
  assert_contains "$MINIO_COMPOSE_BLOCK" 'for attempt in $$(seq 1 30)' "docker MinIO should wait for readiness during fresh installation"
  assert_contains "$MINIO_COMPOSE_BLOCK" '$${MINIO_ROOT_PASSWORD}' "docker MinIO should expand credentials inside the container instead of Compose configuration"
  assert_contains "$MINIO_COMPOSE_BLOCK" 'USER_INFO="$$(mc admin user info' "docker MinIO should avoid reattaching an existing user policy"
  assert_contains "$MINIO_COMPOSE_BLOCK" 'mc stat myadmin/$${MINIO_DEFAULT_BUCKET}' "docker MinIO should avoid recreating an existing bucket"
  assert_contains "$MINIO_COMPOSE_BLOCK" "--expire-days 7" "docker MinIO should use the lifecycle flag supported by the pinned client"
  assert_contains "$MINIO_COMPOSE_BLOCK" 'ILM_RULES="$$(mc ilm rule ls' "docker MinIO should avoid duplicate lifecycle rules during redeployment"
  assert_not_contains "$MINIO_COMPOSE_BLOCK" "--expiry-days" "docker MinIO should not use the unsupported lifecycle flag"
  assert_not_contains "$MINIO_COMPOSE_BLOCK" "/etc/minio/data" "docker MinIO should not retain the obsolete data mount"
  assert_not_contains "$MINIO_COMPOSE_BLOCK" "command: server /data" "docker MinIO should not keep the old unused image command override"
done
assert_contains "$(awk '/^prepare_directory_and_data\(\)/,/^deploy_core_services\(\)/' "$SCRIPT_DIR/../docker/deploy.sh")" 'create_dir_with_permission "$ROOT_DIR/minio/data" 775' "docker deploy should initialize the exact MinIO bind-mount directory"
DOCKER_PREPARE_DATA_BLOCK="$(awk '/^prepare_directory_and_data\(\)/,/^deploy_core_services\(\)/' "$SCRIPT_DIR/../docker/deploy.sh")"
(
  eval "$(awk '/^prepare_core_service_deployment\(\)/,/^}/' "$SCRIPT_DIR/../docker/deploy.sh")"
  docker_compose_command=mock_compose
  ROOT_ENV_FILE="$DEPLOYMENT_ROOT_ENV"
  COMPOSE_DIR="$TMP_DIR"
  COMPOSE_FILE_SUFFIX=".yml"
  DEPLOYMENT_IMAGE_SOURCE=registry
  NEXENT_IMAGE=example.com/legacy/backend:v1
  NEXENT_MANAGEMENT_IMAGE=example.com/roles/management:v2
  NEXENT_RUNTIME_IMAGE=example.com/roles/runtime:v3
  inspected=()
  pulled=()
  mock_compose() {
    case " $* " in
      *" config --quiet "*|*" run --rm --no-deps "*) return 0 ;;
      *) return 1 ;;
    esac
  }
  docker() {
    case "$1" in
      image) inspected+=("$3"); return 1 ;;
      pull) pulled+=("$2"); return 0 ;;
      *) return 1 ;;
    esac
  }
  prepare_core_service_deployment nexent-management nexent-runtime nexent-management nexent-mcp
  assert_eq "$NEXENT_MANAGEMENT_IMAGE $NEXENT_RUNTIME_IMAGE" "${inspected[*]}" "preflight must inspect each Compose role image exactly once"
  assert_eq "${inspected[*]}" "${pulled[*]}" "preflight must pull each missing role image before recreation"

  inspected=()
  pulled=()
  DEPLOYMENT_IMAGE_SOURCE=local-latest
  unset NEXENT_MANAGEMENT_IMAGE NEXENT_RUNTIME_IMAGE
  DEPLOYMENT_SANDBOX_MODE=disabled
  deployment_apply_image_source
  if prepare_core_service_deployment nexent-runtime 2>"$TMP_DIR/runtime-image-error"; then
    echo "FAIL: preflight accepted a missing local Runtime image" >&2
    exit 1
  fi
  assert_eq "nexent/nexent-runtime:latest" "${inspected[*]}" "local preflight must inspect the Compose default Runtime image"
  assert_eq "" "${pulled[*]}" "local preflight must stop without pulling the missing Runtime image"
)

assert_contains "$DOCKER_PREPARE_DATA_BLOCK" 'prepare_project_config_dir || return 1' "docker deploy should initialize the project configuration bind-mount directory"
(
  eval "$(awk '/^prepare_project_config_dir\(\)/,/^}/' "$SCRIPT_DIR/../docker/deploy.sh")"
  ROOT_DIR="$TMP_DIR/docker-project-config"
  prepare_project_config_dir
  printf 'keep-me' > "$ROOT_DIR/project-config/custom.json"
  chmod 600 "$ROOT_DIR/project-config/custom.json"
  prepare_project_config_dir
  assert_eq "keep-me" "$(cat "$ROOT_DIR/project-config/custom.json")" "repeated deployment must preserve branding data"
  [ ! -x "$ROOT_DIR/project-config/custom.json" ] || { echo "FAIL: branding files must retain their permissions"; exit 1; }
)

assert_not_contains "$(cat "$DOCKER_DEV_COMPOSE_FILE")" '${ROOT_DIR}:' "dev Management must not mount the whole data root"
assert_contains "$(cat "$DOCKER_DEV_COMPOSE_FILE")" '${ROOT_DIR}/logs:/mnt/nexent-data/logs' "dev Management should share logs"
assert_not_contains "$(cat "$DOCKER_DEV_COMPOSE_FILE")" "monitoring.env" "docker dev Management compose should not receive monitoring.env"
assert_contains "$(cat "$SCRIPT_DIR/../docker/compose/docker-compose-monitoring.yml")" 'LANGFUSE_OTLP_AUTH_HEADER: ${LANGFUSE_OTLP_AUTH_HEADER:-}' "docker monitoring compose should pass Langfuse OTLP auth header to the collector"
assert_not_contains "$(cat "$SCRIPT_DIR/../docker/compose/docker-compose-monitoring.yml")" "LANGFUSE_OLTP_AUTH_HEADER" "docker monitoring compose should not pass the misspelled Langfuse auth header alias"
assert_contains "$(cat "$SCRIPT_DIR/../k8s/helm/nexent/charts/nexent-monitoring/templates/otel-collector.yaml")" "LANGFUSE_OTLP_AUTH_HEADER" "k8s collector should pass Langfuse OTLP auth header"
assert_not_contains "$(cat "$SCRIPT_DIR/../k8s/helm/nexent/charts/nexent-monitoring/templates/otel-collector.yaml")" "LANGFUSE_OLTP_AUTH_HEADER" "k8s collector should not pass the misspelled Langfuse auth header alias"

DOCKER_DEPLOY_MONITORING_BLOCK="$(awk '/deploy_monitoring\(\)/,/^configure_root_dir_from_env\(\)/' "$SCRIPT_DIR/../docker/deploy.sh")"
assert_contains "$DOCKER_DEPLOY_MONITORING_BLOCK" 'stop_monitoring_services || return 1' "docker deploy should stop monitoring services when the component is disabled"
assert_contains "$DOCKER_DEPLOY_MONITORING_BLOCK" 'LANGSMITH_API_KEY is required' "docker deploy should fail fast when LangSmith API key is missing"
assert_contains "$DOCKER_DEPLOY_MONITORING_BLOCK" 'profile_args+=(--profile "$DEPLOYMENT_MONITORING_PROVIDER")' "docker deploy should keep provider-specific compose profiles"
assert_contains "$DOCKER_DEPLOY_MONITORING_BLOCK" 'cleanup_stale_monitoring_services || return 1' "docker deploy should remove stale monitoring provider services before starting selected provider"
assert_contains "$DOCKER_DEPLOY_MONITORING_BLOCK" '--env-file "$ROOT_ENV_FILE" --env-file "$MONITORING_ENV_FILE"' "docker deploy should load generated monitoring.env for monitoring compose"

DOCKER_UNINSTALL_CONTENT="$(cat "$SCRIPT_DIR/../docker/uninstall.sh")"
assert_contains "$DOCKER_UNINSTALL_CONTENT" 'MONITORING_ENV_FILE="$PROJECT_ROOT/deploy/env/monitoring.env"' "docker uninstall should know the generated monitoring env file"
assert_contains "$DOCKER_UNINSTALL_CONTENT" 'env_file_args+=(--env-file "$MONITORING_ENV_FILE")' "docker uninstall should load generated monitoring.env when downing monitoring compose"
assert_contains "$DOCKER_UNINSTALL_CONTENT" 'docker_compose_down_file "$COMPOSE_DIR/docker-compose-monitoring.yml" false "$remove_volumes"' "docker uninstall should down the monitoring compose file"
assert_contains "$DOCKER_UNINSTALL_CONTENT" 'remove_docker_containers_by_name < <(monitoring_container_names)' "docker uninstall should remove monitoring containers by name as a fallback"
assert_contains "$DOCKER_UNINSTALL_CONTENT" 'nexent-otel-collector' "docker uninstall should include the collector container in fallback cleanup"
assert_contains "$DOCKER_UNINSTALL_CONTENT" 'nexent-langfuse-web' "docker uninstall should include Langfuse containers in fallback cleanup"
assert_contains "$DOCKER_UNINSTALL_CONTENT" 'nexent-grafana' "docker uninstall should include Grafana containers in fallback cleanup"
assert_contains "$DOCKER_UNINSTALL_CONTENT" 'nexent-zipkin' "docker uninstall should include Zipkin containers in fallback cleanup"
assert_contains "$DOCKER_UNINSTALL_CONTENT" 'monitor_langfuse-postgres-data' "docker uninstall should include monitoring volumes in delete-all cleanup"
assert_contains "$DOCKER_UNINSTALL_CONTENT" 'remove_docker_volumes_by_name < <(monitoring_volume_names)' "docker uninstall should remove monitoring volumes when delete-volumes is enabled"
assert_contains "$DOCKER_UNINSTALL_CONTENT" '"$root_dir/project-config"' "docker uninstall should delete project configuration only with persistent data cleanup"
assert_contains "$(awk '/^remove_nexent_data_dirs\(\)/,/^\}/' "$SCRIPT_DIR/../docker/uninstall.sh")" '"$root_dir/agent-workspace"' "docker uninstall should include the agent workspace in persistent data cleanup"

K8S_UNINSTALL_CONTENT="$(cat "$SCRIPT_DIR/../k8s/uninstall.sh")"
assert_contains "$K8S_UNINSTALL_CONTENT" "cleanup_leftover_monitoring_resources()" "k8s uninstall should define monitoring fallback cleanup"
assert_contains "$K8S_UNINSTALL_CONTENT" "deployment,service,configmap,rs,pod" "k8s monitoring fallback should remove workloads and service resources"
assert_contains "$K8S_UNINSTALL_CONTENT" "nexent-otel-collector" "k8s monitoring fallback should include the collector"
assert_contains "$K8S_UNINSTALL_CONTENT" "nexent-langfuse-web" "k8s monitoring fallback should include Langfuse"
assert_contains "$K8S_UNINSTALL_CONTENT" "nexent-grafana" "k8s monitoring fallback should include Grafana"
assert_contains "$K8S_UNINSTALL_CONTENT" "nexent-zipkin" "k8s monitoring fallback should include Zipkin"
assert_contains "$K8S_UNINSTALL_CONTENT" "cleanup_leftover_nexent_resources" "k8s uninstall should use shared leftover cleanup"

MONITORING_EXAMPLE_FILE="$SCRIPT_DIR/../env/monitoring.env.example"
MONITORING_COMPOSE_FILE="$SCRIPT_DIR/../docker/compose/docker-compose-monitoring.yml"
MONITORING_COMPOSE_DEFAULTS="$TMP_DIR/docker-compose-monitoring-defaults.txt"
awk '
  {
    line = $0
    while (match(line, /\$\{[A-Za-z_][A-Za-z0-9_]*:-[^}]*\}/)) {
      expr = substr(line, RSTART + 2, RLENGTH - 3)
      key = expr
      sub(/:-.*/, "", key)
      value = expr
      sub(/^[^:]*:-/, "", value)
      print key "=" value
      line = substr(line, RSTART + RLENGTH)
    }
  }
' "$MONITORING_COMPOSE_FILE" | sort -u > "$MONITORING_COMPOSE_DEFAULTS"
while IFS='=' read -r key compose_default; do
  [ -n "$key" ] || continue
  case "$key" in
    OTEL_COLLECTOR_CONFIG_FILE)
      continue
      ;;
  esac
  if example_default="$(deployment_get_env_var_file "$MONITORING_EXAMPLE_FILE" "$key" 2>/dev/null)"; then
    assert_eq "$example_default" "$compose_default" "docker compose fallback for $key should match monitoring.env.example"
  fi
done < "$MONITORING_COMPOSE_DEFAULTS"

if [ -f "$SCRIPT_DIR/../docker/assets/monitoring/monitoring.env.example" ]; then
  echo "FAIL: monitoring.env.example should live under deploy/env"
  exit 1
fi
if [ -f "$SCRIPT_DIR/../docker/assets/monitoring/monitoring.env" ]; then
  echo "FAIL: monitoring.env should live under deploy/env"
  exit 1
fi
ROOT_ENV_EXAMPLE_CONTENT="$(cat "$SCRIPT_DIR/../env/.env.example")"
assert_not_contains "$ROOT_ENV_EXAMPLE_CONTENT" "ENABLE_TELEMETRY=" "root .env.example should not contain monitoring enablement"
assert_not_contains "$ROOT_ENV_EXAMPLE_CONTENT" "MONITORING_PROVIDER=" "root .env.example should not contain monitoring provider"
assert_not_contains "$ROOT_ENV_EXAMPLE_CONTENT" "OTEL_EXPORTER_OTLP_ENDPOINT=" "root .env.example should not contain OTLP endpoint"
assert_not_contains "$ROOT_ENV_EXAMPLE_CONTENT" "TELEMETRY_SAMPLE_RATE=" "root .env.example should not contain telemetry sampling"
assert_contains "$(cat "$MONITORING_EXAMPLE_FILE")" "LANGFUSE_POSTGRES_PASSWORD=nexent@4321" "docker monitoring defaults should define Langfuse postgres password"
assert_contains "$(cat "$SCRIPT_DIR/../docker/compose/docker-compose-monitoring.yml")" 'LANGFUSE_POSTGRES_PASSWORD:-nexent@4321' "docker compose Langfuse postgres password fallback should match monitoring.env.example"
assert_contains "$(cat "$SCRIPT_DIR/../k8s/helm/nexent/charts/nexent-monitoring/values.yaml")" "password: nexent@4321" "k8s monitoring Langfuse postgres password should match docker monitoring default"
assert_contains "$(cat "$MONITORING_EXAMPLE_FILE")" "LANGFUSE_INIT_USER_PASSWORD=nexent@4321" "docker monitoring defaults should define Langfuse init user password"
assert_contains "$(cat "$SCRIPT_DIR/../docker/compose/docker-compose-monitoring.yml")" 'LANGFUSE_INIT_USER_PASSWORD: ${LANGFUSE_INIT_USER_PASSWORD:-nexent@4321}' "docker compose Langfuse init user password fallback should match monitoring.env.example"
assert_contains "$(cat "$SCRIPT_DIR/../k8s/helm/nexent/charts/nexent-monitoring/values.yaml")" "userPassword: nexent@4321" "k8s monitoring Langfuse init user password should match docker monitoring default"
assert_contains "$(cat "$MONITORING_EXAMPLE_FILE")" "LANGFUSE_CLICKHOUSE_CLUSTER_ENABLED=false" "docker monitoring defaults should include all compose Langfuse clickhouse settings"
assert_contains "$(cat "$SCRIPT_DIR/../docker/compose/docker-compose-monitoring.yml")" 'CLICKHOUSE_CLUSTER_ENABLED: ${LANGFUSE_CLICKHOUSE_CLUSTER_ENABLED:-false}' "docker compose Langfuse clickhouse cluster fallback should match monitoring.env.example"
assert_eq '    image: ${MINIO_IMAGE}' "$(grep -A1 '^  langfuse-minio:$' "$SCRIPT_DIR/../docker/compose/docker-compose-monitoring.yml" | tail -n 1)" "docker compose Langfuse should use the core MinIO image reference"
assert_contains "$(cat "$SCRIPT_DIR/../k8s/helm/nexent/charts/nexent-monitoring/values.yaml")" "repository: nexent/minio" "standalone Helm Langfuse should default to the general MinIO mirror"

LOCAL_CONFIG="$TMP_DIR/local-config.yaml"
DEPLOYMENT_IMAGE_REGISTRY_PREFIX="registry.local/nexent"
deployment_persist_local_config "$LOCAL_CONFIG"
if grep -Eq 'PASSWORD|TOKEN|JWT|SECRET|KEY' "$LOCAL_CONFIG"; then
  echo "FAIL: persisted local config should not contain secret-looking fields"
  exit 1
fi
if grep -q 'registryProfile' "$LOCAL_CONFIG"; then
  echo "FAIL: persisted local config should not contain registryProfile"
  exit 1
fi
if grep -q 'appVersion' "$LOCAL_CONFIG"; then
  echo "FAIL: persisted local config should not contain appVersion"
  exit 1
fi
assert_contains "$(cat "$LOCAL_CONFIG")" 'imageRegistryPrefix: "registry.local/nexent"' "persisted local config should include image registry prefix"
assert_contains "$(cat "$LOCAL_CONFIG")" 'sandboxMode: "' "persisted local config should include the Sandbox mode"

DEPLOY_OPTIONS_FILE="$TMP_DIR/deploy.options"
deployment_init_defaults
assert_eq "$TMP_DIR/deploy.options" "$DEPLOYMENT_LOCAL_CONFIG_PATH" "default local config should use deploy.options"
unset DEPLOY_OPTIONS_FILE

K8S_DEPLOY_OPTIONS_BLOCK="$(awk '/persist_deploy_options\(\) {/,/^}/' "$SCRIPT_DIR/../k8s/deploy.sh")"
K8S_DEPLOY_HEADER="$(sed -n '1,60p' "$SCRIPT_DIR/../k8s/deploy.sh")"
assert_contains "$K8S_DEPLOY_HEADER" 'DEPLOY_OPTIONS_FILE="$SCRIPT_DIR/deploy.options"' "k8s deploy config should use deploy.options"
assert_contains "$K8S_DEPLOY_OPTIONS_BLOCK" 'deployment_persist_local_config "$DEPLOY_OPTIONS_FILE"' "k8s deploy options should include shared local config"
assert_contains "$K8S_DEPLOY_OPTIONS_BLOCK" "printf 'k8s:\\n'" "k8s deploy options should include a k8s section"
assert_contains "$K8S_DEPLOY_OPTIONS_BLOCK" "persistenceMode:" "k8s deploy options should persist persistence mode"
assert_contains "$K8S_DEPLOY_OPTIONS_BLOCK" "storageClassName:" "k8s deploy options should persist storage class"
assert_contains "$K8S_DEPLOY_OPTIONS_BLOCK" "localPath:" "k8s deploy options should persist local path"
assert_contains "$K8S_DEPLOY_OPTIONS_BLOCK" "existingClaimPrefix:" "k8s deploy options should persist existing claim prefix"
assert_not_contains "$K8S_DEPLOY_OPTIONS_BLOCK" 'LOCAL_NODE_NAME=' "k8s deploy options should not persist deprecated local node name"
assert_not_contains "$K8S_DEPLOY_OPTIONS_BLOCK" 'K8S_WAIT_TIMEOUT_SECONDS=' "k8s deploy options should not persist one-time wait timeout"
if echo "$K8S_DEPLOY_OPTIONS_BLOCK" | grep -Eq 'PASSWORD|TOKEN|JWT|SECRET|KEY'; then
  echo "FAIL: k8s deploy options should not persist secret-looking fields"
  exit 1
fi

assert_success "b should be treated as TUI back key" deployment_tui_is_back_key "b"
assert_success "Backspace should be treated as TUI back key" deployment_tui_is_back_key $'\177'
if deployment_tui_is_back_key "q"; then
  echo "FAIL: q should remain the TUI quit key"
  exit 1
fi

deployment_tui_step_should_run() {
  case "$1" in
    0|1|2|3)
      return 0
      ;;
    4)
      return 1
      ;;
  esac
  return 1
}
assert_eq "1" "$(deployment_tui_next_step 0)" "TUI next step should advance to the next runnable step"
assert_eq "3" "$(deployment_tui_next_step 2)" "TUI should select Sandbox mode immediately after image source"
assert_eq "6" "$(deployment_tui_next_step 3)" "TUI next step should skip non-runnable monitoring and HTTPS steps"
assert_eq "3" "$(deployment_tui_previous_step 4)" "TUI previous step should return to Sandbox mode"

assert_eq "$(sed -n '1p' "$SCRIPT_DIR/../../VERSION")" "$(deployment_read_version "")" "deployment version should come from root VERSION"
assert_eq "v-test" "$(deployment_read_version "v-test")" "explicit deployment version should win"

assert_success "password validation should accept frontend-compatible passwords" deployment_validate_password "Nexent123"
if NEXENT_DEPLOYMENT_OFFLINE=true NEXENT_DEPLOY_CONFIG_MODE=defaults deployment_should_prompt_root_dir; then
  echo "FAIL: default offline deployment should not prompt for ROOT_DIR"
  exit 1
fi
assert_success "offline --config should prompt for ROOT_DIR on first deployment" env NEXENT_DEPLOYMENT_OFFLINE=true NEXENT_DEPLOY_CONFIG_MODE=tui bash -c 'source deploy/common/common.sh; deployment_should_prompt_root_dir'
assert_success "online deployment should retain the ROOT_DIR prompt" env NEXENT_DEPLOYMENT_OFFLINE=false NEXENT_DEPLOY_CONFIG_MODE=defaults bash -c 'source deploy/common/common.sh; deployment_should_prompt_root_dir'
if deployment_validate_password "nexent123"; then
  echo "FAIL: password without uppercase letters should be rejected"
  exit 1
fi
if deployment_validate_password "NEXENT123"; then
  echo "FAIL: password without lowercase letters should be rejected"
  exit 1
fi
if deployment_validate_password "NexentPwd"; then
  echo "FAIL: password without numbers should be rejected"
  exit 1
fi
if deployment_validate_password "Nex123"; then
  echo "FAIL: password shorter than 8 characters should be rejected"
  exit 1
fi

unset NEXENT_SUPER_ADMIN_PASSWORD NEXENT_DEPLOYMENT_OFFLINE NEXENT_DEPLOY_CONFIG_MODE
assert_eq "Nexent@123" "$(deployment_super_admin_password)" "super admin password should use the built-in default"
NEXENT_SUPER_ADMIN_PASSWORD="CustomAdmin123"
assert_eq "CustomAdmin123" "$(deployment_super_admin_password)" "configured super admin password should override the default"
unset NEXENT_SUPER_ADMIN_PASSWORD

if deployment_should_prompt_super_admin_password; then
  echo "FAIL: online deployments should not prompt for the super admin password"
  exit 1
fi
NEXENT_DEPLOY_CONFIG_MODE="tui"
if deployment_should_prompt_super_admin_password; then
  echo "FAIL: online --config deployments should not prompt for the super admin password"
  exit 1
fi
NEXENT_DEPLOYMENT_OFFLINE="true"
assert_success "offline --config deployments should prompt for the super admin password" deployment_should_prompt_super_admin_password
NEXENT_DEPLOY_CONFIG_MODE="defaults"
if deployment_should_prompt_super_admin_password; then
  echo "FAIL: offline defaults deployments should not prompt for the super admin password"
  exit 1
fi
unset NEXENT_DEPLOYMENT_OFFLINE NEXENT_DEPLOY_CONFIG_MODE

DOCKER_SUPER_ADMIN_BLOCK="$(awk '/^create_default_super_admin_user\(\) {/{capture=1} capture{print} capture && /^}/{exit}' "$SCRIPT_DIR/../docker/deploy.sh")"
K8S_SUPER_ADMIN_BLOCK="$(cat "$SCRIPT_DIR/../k8s/create-suadmin.sh")"
assert_contains "$DOCKER_SUPER_ADMIN_BLOCK" "deployment_should_prompt_super_admin_password" "Docker super admin creation should use the shared prompt policy"
assert_contains "$DOCKER_SUPER_ADMIN_BLOCK" "deployment_super_admin_password" "Docker super admin creation should use the shared default password"
assert_contains "$DOCKER_SUPER_ADMIN_BLOCK" 'bash "$script_path" "$password" "$display_password"' "Docker super admin creation should pass the password display policy"
assert_contains "$DOCKER_SUPER_ADMIN_BLOCK" 'if bash "$script_path"; then' "Docker should reuse the normal creation path for an existing super admin"
DOCKER_CREATE_SU_CONTENT="$(cat "$SCRIPT_DIR/../docker/create-su.sh")"
K8S_CREATE_SU_CONTENT="$(cat "$SCRIPT_DIR/../k8s/create-suadmin.sh")"
K8S_SUPER_ADMIN_FAILURE_BLOCK="$(awk '/if ! bash "\$CREATE_SUADMIN_SCRIPT"; then/{capture=1} capture{print} capture && /^[[:space:]]+fi$/{exit}' "$SCRIPT_DIR/../k8s/deploy.sh")"
assert_contains "$K8S_SUPER_ADMIN_FAILURE_BLOCK" 'deployment_error "Super admin user creation failed. Deployment aborted."' "K8s deployment should log super admin initialization failures"
assert_contains "$K8S_SUPER_ADMIN_FAILURE_BLOCK" 'exit 1' "K8s deployment should stop when super admin initialization fails"
assert_contains "$(cat "$SCRIPT_DIR/../env/.env.example")" "NEXENT_SUPER_ADMIN_PASSWORD=Nexent@123" "deployment env example should define the default super admin password"

ENV_TEST_ROOT="$TMP_DIR/env-root"
mkdir -p "$ENV_TEST_ROOT/docker" "$ENV_TEST_ROOT/deploy/env"
printf 'FROM_ROOT_SHOULD_NOT_COPY=yes\n' > "$ENV_TEST_ROOT/.env"
printf 'FROM_ROOT_EXAMPLE_SHOULD_NOT_COPY=yes\n' > "$ENV_TEST_ROOT/.env.example"
printf 'FROM_DOCKER=yes\n' > "$ENV_TEST_ROOT/docker/.env"
printf 'FROM_EXAMPLE=yes\n' > "$ENV_TEST_ROOT/deploy/env/.env.example"
deployment_ensure_root_env "$ENV_TEST_ROOT" "$ENV_TEST_ROOT/docker"
assert_contains "$(cat "$ENV_TEST_ROOT/deploy/env/.env")" "FROM_DOCKER=yes" "deploy/env/.env should migrate from docker/.env first"
assert_contains "$(cat "$ENV_TEST_ROOT/deploy/env/.env")" "FROM_EXAMPLE=yes" "docker/.env migration should merge current template variables"
if grep -q "FROM_ROOT_SHOULD_NOT_COPY" "$ENV_TEST_ROOT/deploy/env/.env"; then
  echo "FAIL: deploy/env/.env should not migrate from root .env"
  exit 1
fi

DOCKER_EXAMPLE_ONLY_ROOT="$TMP_DIR/docker-example-only-root"
mkdir -p "$DOCKER_EXAMPLE_ONLY_ROOT/docker" "$DOCKER_EXAMPLE_ONLY_ROOT/deploy/env"
printf 'FROM_DOCKER_EXAMPLE_SHOULD_NOT_COPY=yes\n' > "$DOCKER_EXAMPLE_ONLY_ROOT/docker/.env.example"
if deployment_ensure_root_env "$DOCKER_EXAMPLE_ONLY_ROOT" "$DOCKER_EXAMPLE_ONLY_ROOT/docker" 2>/dev/null; then
  echo "FAIL: deploy/env/.env should not migrate from docker/.env.example"
  exit 1
fi
if [ -f "$DOCKER_EXAMPLE_ONLY_ROOT/deploy/env/.env" ]; then
  echo "FAIL: docker/.env.example should not create deploy/env/.env"
  exit 1
fi

printf 'ROOT_ONLY=yes\n' > "$ENV_TEST_ROOT/deploy/env/.env"
deployment_ensure_root_env "$ENV_TEST_ROOT" "$ENV_TEST_ROOT/docker"
assert_contains "$(cat "$ENV_TEST_ROOT/deploy/env/.env")" "ROOT_ONLY=yes" "existing deploy/env/.env should not be overwritten"
assert_contains "$(cat "$ENV_TEST_ROOT/deploy/env/.env")" "FROM_EXAMPLE=yes" "existing deploy/env/.env should receive variables missing from the current template"

MERGE_ENV_ROOT="$TMP_DIR/merge-env-root"
mkdir -p "$MERGE_ENV_ROOT/docker" "$MERGE_ENV_ROOT/deploy/env"
cat > "$MERGE_ENV_ROOT/deploy/env/.env" <<'EOF'
# Existing comment remains in place
PASSWORD=custom
OLD_OPTION=true
# COMMENTED_ONLY=old-commented-value
EMPTY_VALUE=
DUPLICATE=first
DUPLICATE=second
export EXPORTED_VALUE=custom
  LEADING_SPACE_VALUE=custom
SPECIAL_EXISTING='literal $EXISTING # value \\ path'
TOKEN='legacy $MCP_FIXTURE # token'
EOF
MERGE_SIDE_EFFECT="$TMP_DIR/merge-side-effect"
{
  printf '%s\n' 'PASSWORD=default'
  printf '%s\n' 'EMPTY_VALUE=template-default'
  printf '%s\n' 'DUPLICATE=template-default'
  printf '%s\n' 'EXPORTED_VALUE=template-default'
  printf '%s\n' 'LEADING_SPACE_VALUE=template-default'
  printf '%s\n' 'COMMENTED_ONLY=active-default'
  printf '%s\n' 'NEW_FIRST="  literal $NEW_VALUE # hash \\ path  "'
  printf '%s\n' "NEW_COMMAND=\"\$(touch $MERGE_SIDE_EFFECT)\""
  printf '%s\n' 'NEW_DUPLICATE=first-default'
  printf '%s\n' 'NEW_DUPLICATE=second-default'
  printf '%s\n' 'NEW_EMPTY='
  printf '%s\n' 'NEXENT_MCP_INTERNAL_TOKEN=template-default'
} > "$MERGE_ENV_ROOT/deploy/env/.env.example"
cp "$MERGE_ENV_ROOT/deploy/env/.env" "$MERGE_ENV_ROOT/original.env"
MERGE_OUTPUT="$(deployment_ensure_root_env "$MERGE_ENV_ROOT" "$MERGE_ENV_ROOT/docker")"
original_size="$(wc -c < "$MERGE_ENV_ROOT/original.env" | tr -d '[:space:]')"
head -c "$original_size" "$MERGE_ENV_ROOT/deploy/env/.env" > "$MERGE_ENV_ROOT/preserved-prefix.env"
cmp -s "$MERGE_ENV_ROOT/original.env" "$MERGE_ENV_ROOT/preserved-prefix.env" || {
  echo "FAIL: .env merge should preserve all existing bytes before appended variables"
  exit 1
}
MERGED_ENV_CONTENT="$(cat "$MERGE_ENV_ROOT/deploy/env/.env")"
assert_not_contains "$MERGED_ENV_CONTENT" "PASSWORD=default" "existing values should override template defaults"
assert_not_contains "$MERGED_ENV_CONTENT" "EMPTY_VALUE=template-default" "an existing empty value should count as configured"
assert_not_contains "$MERGED_ENV_CONTENT" "DUPLICATE=template-default" "existing duplicate assignments should prevent template defaults from being appended"
assert_not_contains "$MERGED_ENV_CONTENT" "EXPORTED_VALUE=template-default" "export assignments should count as existing variables"
assert_not_contains "$MERGED_ENV_CONTENT" "LEADING_SPACE_VALUE=template-default" "indented active assignments should count as existing variables"
assert_contains "$MERGED_ENV_CONTENT" "# COMMENTED_ONLY=old-commented-value" "commented assignments should remain unchanged"
assert_contains "$MERGED_ENV_CONTENT" "COMMENTED_ONLY=active-default" "commented assignments should not count as existing variables"
assert_contains "$MERGED_ENV_CONTENT" '# Added automatically from the current deploy/env/.env.example' "new variables should follow the English merge separator"
assert_contains "$MERGED_ENV_CONTENT" 'NEW_FIRST="  literal $NEW_VALUE # hash \\ path  "' "special characters should remain unexpanded and byte-preserved"
assert_contains "$MERGED_ENV_CONTENT" "NEW_COMMAND=\"\$(touch $MERGE_SIDE_EFFECT)\"" "command substitutions should be appended without execution"
assert_contains "$MERGED_ENV_CONTENT" $'NEW_DUPLICATE=first-default\nNEW_DUPLICATE=second-default\nNEW_EMPTY=' "new template assignments should retain template order and duplicates"
assert_not_contains "$MERGE_OUTPUT" "custom" "merge logs should not expose environment values"
assert_contains "$MERGED_ENV_CONTENT" "NEXENT_MCP_INTERNAL_TOKEN='legacy \$MCP_FIXTURE # token'" "upgrade should preserve the existing MCP token and its quoting"
assert_not_contains "$MERGED_ENV_CONTENT" 'NEXENT_MCP_INTERNAL_TOKEN=template-default' "upgrade should prefer the existing token over the template default"
assert_not_contains "$MERGE_OUTPUT" 'legacy $MCP_FIXTURE' "upgrade logs should not expose the token"
[ ! -e "$MERGE_SIDE_EFFECT" ] || {
  echo "FAIL: .env merge should never execute template values"
  exit 1
}

cp "$MERGE_ENV_ROOT/deploy/env/.env" "$MERGE_ENV_ROOT/merged-snapshot.env"
deployment_ensure_root_env "$MERGE_ENV_ROOT" "$MERGE_ENV_ROOT/docker" >/dev/null
cmp -s "$MERGE_ENV_ROOT/merged-snapshot.env" "$MERGE_ENV_ROOT/deploy/env/.env" || {
  echo "FAIL: .env merge should not rewrite files when no variables are missing"
  exit 1
}

printf '%s\n' 'TOKEN=legacy' 'NEXENT_MCP_INTERNAL_TOKEN=' > "$MERGE_ENV_ROOT/deploy/env/.env"
deployment_ensure_root_env "$MERGE_ENV_ROOT" "$MERGE_ENV_ROOT/docker" >/dev/null
assert_eq 'NEXENT_MCP_INTERNAL_TOKEN=' "$(grep '^NEXENT_MCP_INTERNAL_TOKEN=' "$MERGE_ENV_ROOT/deploy/env/.env")" "the dedicated key should win even when explicitly empty"

SPECIAL_ENV_ROOT="$TMP_DIR/special-env-root"
mkdir -p "$SPECIAL_ENV_ROOT/docker" "$SPECIAL_ENV_ROOT/deploy/env"
cat > "$SPECIAL_ENV_ROOT/deploy/env/.env.example" <<'EOF'
SPECIAL_QUOTE=template
SPECIAL_TRAILING=template
SPECIAL_BACKTICK=template
SPECIAL_BOTH=template
EOF
printf 'KEEP=yes\n' > "$SPECIAL_ENV_ROOT/deploy/env/.env"
SPECIAL_QUOTE="single'quote only" \
SPECIAL_TRAILING='ends-with-backslash\' \
SPECIAL_BACKTICK='only`backtick $x \ y' \
SPECIAL_BOTH='it'"'"'s `b` $x "q" \ # hash' \
  deployment_ensure_root_env "$SPECIAL_ENV_ROOT" "$SPECIAL_ENV_ROOT/docker" >/dev/null
SPECIAL_ENV_FILE="$SPECIAL_ENV_ROOT/deploy/env/.env"
SPECIAL_ENV_CONTENT="$(cat "$SPECIAL_ENV_FILE")"
assert_eq "NEXENT_DOTENV_BACKTICK='\`'" "$(head -n 1 "$SPECIAL_ENV_FILE")" "special character values should define the reserved backtick helper first"
assert_eq "1" "$(grep -c '^NEXENT_DOTENV_BACKTICK=' "$SPECIAL_ENV_FILE")" "the reserved backtick helper should be written once"
assert_contains "$SPECIAL_ENV_CONTENT" $'SPECIAL_QUOTE="single\'quote only"' "a value with a single quote should use double quotes"
assert_contains "$SPECIAL_ENV_CONTENT" 'SPECIAL_TRAILING="ends-with-backslash\\"' "a trailing backslash should use double quotes for Compose compatibility"
assert_contains "$SPECIAL_ENV_CONTENT" 'SPECIAL_BACKTICK='"'"'only`backtick $x \ y'"'"'' "a backtick without a single quote should stay single-quoted"
assert_contains "$SPECIAL_ENV_CONTENT" 'SPECIAL_BOTH="it'"'"'s ${NEXENT_DOTENV_BACKTICK}b${NEXENT_DOTENV_BACKTICK} \$x \"q\" \\ # hash"' "a value with a single quote and backticks should reference the backtick helper"
(
  set -a
  # shellcheck source=/dev/null
  source "$SPECIAL_ENV_FILE"
  set +a
  assert_eq "single'quote only" "$SPECIAL_QUOTE" "sourced single quote value should match the original"
  assert_eq 'ends-with-backslash\' "$SPECIAL_TRAILING" "sourced trailing backslash value should match the original"
  assert_eq 'only`backtick $x \ y' "$SPECIAL_BACKTICK" "sourced backtick value should match the original"
  assert_eq 'it'"'"'s `b` $x "q" \ # hash' "$SPECIAL_BOTH" "sourced single quote and backtick value should match the original"
)
cp "$SPECIAL_ENV_FILE" "$SPECIAL_ENV_ROOT/snapshot.env"
deployment_ensure_root_env "$SPECIAL_ENV_ROOT" "$SPECIAL_ENV_ROOT/docker" >/dev/null
cmp -s "$SPECIAL_ENV_ROOT/snapshot.env" "$SPECIAL_ENV_FILE" || {
  echo "FAIL: special character .env preparation should be idempotent"
  exit 1
}

EMPTY_ENV_ROOT="$TMP_DIR/empty-env-root"
mkdir -p "$EMPTY_ENV_ROOT/deploy/env"
: > "$EMPTY_ENV_ROOT/deploy/env/.env"
printf 'ADDED_TO_EMPTY=yes\n' > "$EMPTY_ENV_ROOT/deploy/env/.env.example"
deployment_ensure_root_env "$EMPTY_ENV_ROOT" "$EMPTY_ENV_ROOT/docker" >/dev/null
assert_eq $'# Added automatically from the current deploy/env/.env.example\nADDED_TO_EMPTY=yes' "$(cat "$EMPTY_ENV_ROOT/deploy/env/.env")" "an empty .env should receive current template variables"

MISSING_TEMPLATE_ROOT="$TMP_DIR/missing-template-root"
mkdir -p "$MISSING_TEMPLATE_ROOT/deploy/env"
printf 'EXISTING_VALUE=preserved\n' > "$MISSING_TEMPLATE_ROOT/deploy/env/.env"
if deployment_ensure_root_env "$MISSING_TEMPLATE_ROOT" "$MISSING_TEMPLATE_ROOT/docker" >"$TMP_DIR/missing-template.log" 2>&1; then
  echo "FAIL: environment initialization should require deploy/env/.env.example"
  exit 1
fi
assert_contains "$(cat "$TMP_DIR/missing-template.log")" "deploy/env/.env.example" "missing template errors should identify the required file"

deployment_update_env_var_file "$ENV_TEST_ROOT/deploy/env/.env" "ROOT_ONLY" "updated"
assert_contains "$(cat "$ENV_TEST_ROOT/deploy/env/.env")" 'ROOT_ONLY="updated"' "env updater should update deploy env values"
assert_eq "true" "$DEPLOYMENT_LAST_ENV_WRITE_CHANGED" "env updater should mark changed writes"

ENV_CONTENT_BEFORE="$(cat "$ENV_TEST_ROOT/deploy/env/.env")"
deployment_update_env_var_file "$ENV_TEST_ROOT/deploy/env/.env" "ROOT_ONLY" "updated"
assert_eq "false" "$DEPLOYMENT_LAST_ENV_WRITE_CHANGED" "env updater should mark identical writes unchanged"
assert_eq "$ENV_CONTENT_BEFORE" "$(cat "$ENV_TEST_ROOT/deploy/env/.env")" "env updater should not rewrite identical quoted values"

printf 'UNQUOTED=value\nSINGLE_QUOTED='\''value2'\''\n' >> "$ENV_TEST_ROOT/deploy/env/.env"
assert_eq "value" "$(deployment_get_env_var_file "$ENV_TEST_ROOT/deploy/env/.env" "UNQUOTED")" "env getter should read unquoted values"
assert_eq "value2" "$(deployment_get_env_var_file "$ENV_TEST_ROOT/deploy/env/.env" "SINGLE_QUOTED")" "env getter should read single-quoted values"
deployment_update_env_var_file "$ENV_TEST_ROOT/deploy/env/.env" "UNQUOTED" "value"
assert_eq "false" "$DEPLOYMENT_LAST_ENV_WRITE_CHANGED" "env updater should normalize unquoted identical values"

GENERATE_ENV_TEST_ROOT="$TMP_DIR/generate-env-root"
mkdir -p "$GENERATE_ENV_TEST_ROOT/docker" "$GENERATE_ENV_TEST_ROOT/deploy/env"
printf 'FROM_GENERATE_ROOT_SHOULD_NOT_COPY=yes\n' > "$GENERATE_ENV_TEST_ROOT/.env"
printf 'FROM_GENERATE_ROOT_EXAMPLE_SHOULD_NOT_COPY=yes\n' > "$GENERATE_ENV_TEST_ROOT/.env.example"
printf 'FROM_GENERATE_DOCKER=yes\n' > "$GENERATE_ENV_TEST_ROOT/docker/.env"
printf 'FROM_GENERATE_EXAMPLE=yes\n' > "$GENERATE_ENV_TEST_ROOT/deploy/env/.env.example"
(
  NEXENT_GENERATE_ENV_SKIP_MAIN=true
  # shellcheck source=/dev/null
  source "$SCRIPT_DIR/../docker/generate_env.sh"
  ENV_FILE="$GENERATE_ENV_TEST_ROOT/deploy/env/.env"
  ENV_EXAMPLE="$GENERATE_ENV_TEST_ROOT/deploy/env/.env.example"
  DOCKER_ENV="$GENERATE_ENV_TEST_ROOT/docker/.env"
  prepare_env_file >/dev/null
)
assert_contains "$(cat "$GENERATE_ENV_TEST_ROOT/deploy/env/.env")" "FROM_GENERATE_DOCKER=yes" "generate_env should migrate docker/.env before deploy/env/.env.example"
if grep -q "FROM_GENERATE_ROOT_SHOULD_NOT_COPY" "$GENERATE_ENV_TEST_ROOT/deploy/env/.env"; then
  echo "FAIL: generate_env should not migrate from root .env"
  exit 1
fi

GENERATE_DOCKER_EXAMPLE_ONLY_ROOT="$TMP_DIR/generate-docker-example-only-root"
mkdir -p "$GENERATE_DOCKER_EXAMPLE_ONLY_ROOT/docker" "$GENERATE_DOCKER_EXAMPLE_ONLY_ROOT/deploy/env"
printf 'FROM_GENERATE_DOCKER_EXAMPLE_SHOULD_NOT_COPY=yes\n' > "$GENERATE_DOCKER_EXAMPLE_ONLY_ROOT/docker/.env.example"
if (
  NEXENT_GENERATE_ENV_SKIP_MAIN=true
  # shellcheck source=/dev/null
  source "$SCRIPT_DIR/../docker/generate_env.sh"
  ENV_FILE="$GENERATE_DOCKER_EXAMPLE_ONLY_ROOT/deploy/env/.env"
  ENV_EXAMPLE="$GENERATE_DOCKER_EXAMPLE_ONLY_ROOT/deploy/env/.env.example"
  DOCKER_ENV="$GENERATE_DOCKER_EXAMPLE_ONLY_ROOT/docker/.env"
  prepare_env_file >/dev/null 2>&1
); then
  echo "FAIL: generate_env should not migrate from docker/.env.example"
  exit 1
fi
if [ -f "$GENERATE_DOCKER_EXAMPLE_ONLY_ROOT/deploy/env/.env" ]; then
  echo "FAIL: generate_env should not create deploy/env/.env from docker/.env.example"
  exit 1
fi
# ---------------------------------------------------------------------------
# HTTPS option tests
# ---------------------------------------------------------------------------

HTTPS_TEST_DIR="$TMP_DIR/https"
mkdir -p "$HTTPS_TEST_DIR/certs" "$HTTPS_TEST_DIR/ssl-root/nginx/ssl"

# Fixture: valid cert/key pair (unencrypted)
openssl req -x509 -newkey rsa:2048 -sha256 -nodes -days 365 \
  -keyout "$HTTPS_TEST_DIR/certs/valid.key" -out "$HTTPS_TEST_DIR/certs/valid.pem" \
  -subj "/CN=localhost" >/dev/null 2>&1

# Fixture: encrypted key (correct passphrase: secret123)
openssl req -x509 -newkey rsa:2048 -sha256 -nodes -days 365 \
  -keyout "$HTTPS_TEST_DIR/certs/plain.key" -out "$HTTPS_TEST_DIR/certs/plain.pem" \
  -subj "/CN=encrypted" >/dev/null 2>&1
openssl rsa -aes256 -in "$HTTPS_TEST_DIR/certs/plain.key" -out "$HTTPS_TEST_DIR/certs/enc.key" \
  -passout pass:secret123 >/dev/null 2>&1

# Fixture: another cert (for mismatch test)
openssl req -x509 -newkey rsa:2048 -sha256 -nodes -days 365 \
  -keyout "$HTTPS_TEST_DIR/certs/other.key" -out "$HTTPS_TEST_DIR/certs/other.pem" \
  -subj "/CN=other" >/dev/null 2>&1

deployment_prepare_config --components infrastructure,application --port-policy development --app-version latest
assert_eq "disabled" "$DEPLOYMENT_HTTPS_MODE" "HTTPS mode should default to disabled"

# Invalid mode must be rejected
if deployment_prepare_config --components infrastructure --https-mode invalid --app-version latest >/dev/null 2>&1; then
  echo "FAIL: invalid HTTPS mode should be rejected"
  exit 1
fi

# SAN entry classification: IP vs DNS
assert_eq "10.0.0.5|IP:10.0.0.5,DNS:example.com" \
  "$(deployment_https_build_san_entries "10.0.0.5, example.com")" \
  "SAN builder should classify IPv4/DNS and strip spaces"
assert_eq "example.com|DNS:example.com,DNS:api.example.com" \
  "$(deployment_https_build_san_entries "example.com,api.example.com")" \
  "SAN builder should use the first entry as CN"

# Cert validation: valid pair
DEPLOYMENT_HTTPS_CERT_FILE="$HTTPS_TEST_DIR/certs/valid.pem"
DEPLOYMENT_HTTPS_KEY_FILE="$HTTPS_TEST_DIR/certs/valid.key"
DEPLOYMENT_HTTPS_KEY_PASSPHRASE=""
deployment_https_validate_cert_pair || {
  echo "FAIL: valid cert pair should pass validation"
  exit 1
}

# Cert validation: mismatched pair
DEPLOYMENT_HTTPS_CERT_FILE="$HTTPS_TEST_DIR/certs/other.pem"
DEPLOYMENT_HTTPS_KEY_FILE="$HTTPS_TEST_DIR/certs/valid.key"
if deployment_https_validate_cert_pair >/dev/null 2>&1; then
  echo "FAIL: mismatched cert pair should fail validation"
  exit 1
fi

# Cert validation: invalid PEM content
printf 'not a certificate\n' > "$HTTPS_TEST_DIR/certs/bad.pem"
DEPLOYMENT_HTTPS_CERT_FILE="$HTTPS_TEST_DIR/certs/bad.pem"
DEPLOYMENT_HTTPS_KEY_FILE="$HTTPS_TEST_DIR/certs/valid.key"
if deployment_https_validate_cert_pair >/dev/null 2>&1; then
  echo "FAIL: invalid PEM certificate should fail validation"
  exit 1
fi

# Cert validation: encrypted key with correct passphrase
DEPLOYMENT_HTTPS_CERT_FILE="$HTTPS_TEST_DIR/certs/plain.pem"
DEPLOYMENT_HTTPS_KEY_FILE="$HTTPS_TEST_DIR/certs/enc.key"
DEPLOYMENT_HTTPS_KEY_PASSPHRASE="secret123"
deployment_https_validate_cert_pair || {
  echo "FAIL: encrypted key with correct passphrase should pass validation"
  exit 1
}

# Cert validation: encrypted key with wrong passphrase
DEPLOYMENT_HTTPS_KEY_PASSPHRASE="wrong"
if deployment_https_validate_cert_pair >/dev/null 2>&1; then
  echo "FAIL: wrong passphrase should fail validation"
  exit 1
fi
assert_contains "$(deployment_https_validate_cert_pair 2>&1 >/dev/null || true)" \
  "Wrong private key passphrase" "wrong passphrase should be reported as such"

# Cert validation: encrypted key without passphrase must demand one without
# prompting OpenSSL on the controlling terminal (a TTY-attached run used to
# block on "Enter pass phrase for ...").
DEPLOYMENT_HTTPS_KEY_PASSPHRASE=""
if deployment_https_validate_cert_pair >/dev/null 2>&1; then
  echo "FAIL: encrypted key without passphrase should fail validation"
  exit 1
fi
assert_contains "$(deployment_https_validate_cert_pair 2>&1 >/dev/null || true)" \
  "passphrase-protected" "encrypted key without passphrase should ask for the passphrase"

# Custom mode: missing cert file must fail with a clear error
if deployment_prepare_config --components infrastructure --https-mode custom \
  --https-cert-file "$HTTPS_TEST_DIR/certs/missing.pem" \
  --https-key-file "$HTTPS_TEST_DIR/certs/valid.key" --app-version latest >/dev/null 2>&1; then
  echo "FAIL: custom mode with missing cert file should fail"
  exit 1
fi

# Self-signed cert generation: explicit SAN, first run creates the pair
DEPLOYMENT_HTTPS_MODE="self-signed"
DEPLOYMENT_HTTPS_SAN="10.1.2.3,example.internal"
ROOT_DIR="$HTTPS_TEST_DIR/ssl-root"
deployment_https_ensure_self_signed_cert "$ROOT_DIR/nginx/ssl" || {
  echo "FAIL: self-signed cert generation should succeed"
  exit 1
}
assert_contains "$(openssl x509 -in "$ROOT_DIR/nginx/ssl/server.pem" -noout -text 2>/dev/null)" \
  "IP Address:10.1.2.3" "generated cert should include the explicit IP SAN"
assert_contains "$(openssl x509 -in "$ROOT_DIR/nginx/ssl/server.pem" -noout -text 2>/dev/null)" \
  "DNS:example.internal" "generated cert should include the explicit DNS SAN"

# Self-signed cert reuse: a second run must not change the certificate
HTTPS_CERT_BEFORE="$(openssl x509 -in "$ROOT_DIR/nginx/ssl/server.pem" -noout -fingerprint -sha256 2>/dev/null)"
DEPLOYMENT_HTTPS_SAN=""  # force re-detection path; existing pair must still be reused
deployment_https_ensure_self_signed_cert "$ROOT_DIR/nginx/ssl" || {
  echo "FAIL: self-signed cert reuse should succeed"
  exit 1
}
assert_eq "$HTTPS_CERT_BEFORE" \
  "$(openssl x509 -in "$ROOT_DIR/nginx/ssl/server.pem" -noout -fingerprint -sha256 2>/dev/null)" \
  "existing valid cert pair should be reused without regeneration"

# Self-signed cert regeneration: a corrupted cert must trigger regeneration
printf 'broken' > "$ROOT_DIR/nginx/ssl/server.pem"
deployment_https_ensure_self_signed_cert "$ROOT_DIR/nginx/ssl" || {
  echo "FAIL: self-signed cert regeneration should succeed"
  exit 1
}
if openssl x509 -in "$ROOT_DIR/nginx/ssl/server.pem" -noout >/dev/null 2>&1; then
  assert_not_eq "$HTTPS_CERT_BEFORE" \
    "$(openssl x509 -in "$ROOT_DIR/nginx/ssl/server.pem" -noout -fingerprint -sha256 2>/dev/null)" \
    "corrupted cert should be regenerated"
else
  echo "FAIL: regenerated cert should be valid PEM"
  exit 1
fi
unset ROOT_DIR

# Package defaults come from its manifest even in a clean guest shell.
(
  PROJECT_ROOT="$TMP_DIR/offline-defaults"
  mkdir -p "$PROJECT_ROOT"
  printf 'version: "test-release"\ncomponents: "infrastructure,application"\nimageSource: "general"\nincludeSandbox: "false"\n' > "$PROJECT_ROOT/manifest.yaml"
  NEXENT_DEPLOYMENT_OFFLINE=true
  deployment_init_defaults
  assert_eq test-release "$DEPLOYMENT_APP_VERSION" "use the archive release tag"
  assert_eq infrastructure,application "$DEPLOYMENT_COMPONENTS" "do not start an unpackaged component"
  assert_eq disabled "$DEPLOYMENT_SANDBOX_MODE" "do not pull an omitted optional sandbox image"
)

# Both port policies publish HTTP and HTTPS through the same Web NodePort.
for policy in development production; do
  for mode in disabled self-signed; do
    deployment_prepare_config --components infrastructure,application --port-policy "$policy" --https-mode "$mode" --app-version latest
    ports="$(deployment_render_k8s_port_values)"
    assert_contains "$ports" $'nexent-web:\n  services:\n    web:\n      type: "NodePort"' "Web must use NodePort"
    assert_not_contains "$ports" 'nexent-nginx' "TLS must not create a second frontend service"
    if [ "$mode" = self-signed ]; then
      assert_contains "$(deployment_print_summary k8s)" 'https://<node-ip>:30000' "Kubernetes summary should show the node port"
      assert_contains "$(deployment_print_summary docker)" 'https://<host>:3000' "Docker summary should show the published port"
    fi
  done
done
if NEXENT_WEB_PORT=30000 deployment_validate_web_ports >/dev/null 2>&1; then
  echo "FAIL: a legacy port override was silently accepted"
  exit 1
fi

# Custom mode with an encrypted key: prepare must materialize a decrypted copy
deployment_prepare_config --components infrastructure --https-mode custom \
  --https-cert-file "$HTTPS_TEST_DIR/certs/plain.pem" \
  --https-key-file "$HTTPS_TEST_DIR/certs/enc.key" \
  --https-key-passphrase secret123 --app-version latest >/dev/null 2>&1 || {
  echo "FAIL: custom mode with encrypted key should pass prepare config"
  exit 1
}
ROOT_DIR="$HTTPS_TEST_DIR/custom-root"
deployment_https_prepare || {
  echo "FAIL: deployment_https_prepare should succeed with an encrypted custom key"
  exit 1
}
assert_contains "$DEPLOYMENT_HTTPS_KEY_PATH" "$HTTPS_TEST_DIR/custom-root/nginx/ssl/server.key" \
  "custom key path should point at the materialized copy"
if ! openssl pkey -in "$DEPLOYMENT_HTTPS_KEY_PATH" -noout -passin pass: </dev/null >/dev/null 2>&1; then
  echo "FAIL: materialized key should load without a passphrase"
  exit 1
fi
if grep -q "ENCRYPTED" "$DEPLOYMENT_HTTPS_KEY_PATH" 2>/dev/null; then
  echo "FAIL: materialized key should be unencrypted"
  exit 1
fi
if ! grep -q "ENCRYPTED" "$HTTPS_TEST_DIR/certs/enc.key"; then
  echo "FAIL: original encrypted key file must not be modified"
  exit 1
fi
if [ "$(openssl x509 -in "$DEPLOYMENT_HTTPS_CERT_PATH" -noout -fingerprint -sha256 2>/dev/null)" != \
     "$(openssl x509 -in "$HTTPS_TEST_DIR/certs/plain.pem" -noout -fingerprint -sha256 2>/dev/null)" ]; then
  echo "FAIL: materialized cert should match the source cert"
  exit 1
fi
unset ROOT_DIR

# Custom mode with a wrong passphrase: config validation must reject it
if deployment_prepare_config --components infrastructure --https-mode custom \
  --https-cert-file "$HTTPS_TEST_DIR/certs/plain.pem" \
  --https-key-file "$HTTPS_TEST_DIR/certs/enc.key" \
  --https-key-passphrase wrongpass --app-version latest >/dev/null 2>&1; then
  echo "FAIL: wrong passphrase should fail config validation"
  exit 1
fi

HTTPS_HELM_VALUES="$TMP_DIR/https-generated-values.yaml"
# Helm chart values: enabled renders the nginx block with certificate content
deployment_prepare_config --components infrastructure,application --port-policy production --https-mode self-signed --app-version latest >/dev/null 2>&1
ROOT_DIR="$HTTPS_TEST_DIR/ssl-root"
deployment_https_prepare || {
  echo "FAIL: deployment_https_prepare should succeed for self-signed mode"
  exit 1
}
deployment_render_helm_chart_values > "$HTTPS_HELM_VALUES"
assert_contains "$(cat "$HTTPS_HELM_VALUES")" $'  tls:\n    cert: |' "Web must receive the prepared certificate"
assert_not_contains "$(cat "$HTTPS_HELM_VALUES")" 'nexent-nginx:' "Web must own the TLS listener"
assert_contains "$(cat "$HTTPS_HELM_VALUES")" "BEGIN CERTIFICATE" "helm values should embed the certificate content"

# Preparing Kubernetes TLS must preserve the operator's cookie policy for later deployments.
(
  DEPLOYMENT_ROOT_ENV="$HTTPS_TEST_DIR/.env"
  printf 'NEXENT_AUTH_COOKIE_SECURE=false\n' > "$DEPLOYMENT_ROOT_ENV"
  deployment_https_prepare k8s
  assert_eq false "$(deployment_get_env_var_file "$DEPLOYMENT_ROOT_ENV" NEXENT_AUTH_COOKIE_SECURE)" "Kubernetes HTTPS must preserve the configured HTTP cookie setting"
  DEPLOYMENT_HTTPS_MODE=disabled
  deployment_update_env_var_file "$DEPLOYMENT_ROOT_ENV" NEXENT_AUTH_COOKIE_SECURE true
  deployment_https_prepare k8s
  assert_eq true "$(deployment_get_env_var_file "$DEPLOYMENT_ROOT_ENV" NEXENT_AUTH_COOKIE_SECURE)" "Kubernetes HTTP must preserve Secure cookies behind a TLS proxy"
)

# Reset to disabled for the summary path
deployment_prepare_config --components infrastructure,application --port-policy production --app-version latest
assert_eq "disabled" "$DEPLOYMENT_HTTPS_MODE" "HTTPS mode should reset to disabled after re-prepare"


assert_not_contains "$DEPLOYMENT_SELECTED_HELM_CHARTS" "nexent-supabase" "selected deployment must not start retired auth services"
assert_contains "$(cat "$K8S_CHART_DIR/charts/nexent-common/templates/secrets.yaml")" ".Values.secrets.jwtSecret" "JWT signing secret must be independent of optional components"
assert_contains "$K8S_SUPER_ADMIN_BLOCK" "python -m deploy.common.bootstrap.account bootstrap-su" "K8s bootstrap must use local accounts"

assert_not_contains "$DOCKER_CREATE_SU_CONTENT" 'echo "   🔏 Password:' "bootstrap should not print plaintext credentials"
assert_not_contains "$K8S_CREATE_SU_CONTENT" 'echo "   🔏 Password:' "K8s bootstrap should not print plaintext credentials"

DEPLOYMENT_VERSION=""
deployment_prepare_config --components infrastructure,supabase --port-policy development --app-version latest
assert_eq "infrastructure,application" "$DEPLOYMENT_COMPONENTS" "legacy authentication component must use application local accounts"
assert_eq "full" "$DEPLOYMENT_VERSION" "legacy authentication selection must keep auth enabled"
assert_not_contains "$DEPLOYMENT_SELECTED_DOCKER_SERVICES" "kong" "legacy input must not start GoTrue/Kong"
# The host hook delegates to Shell without looking up any Python interpreter.
export AUTH_HOOK_ARGUMENTS="$TMP_DIR/auth-hook-arguments"
bash() { printf '%s\n' "$NEXENT_IMAGE" "$@" > "$AUTH_HOOK_ARGUMENTS"; return "${AUTH_HOOK_EXIT:-0}"; }
deployment_upgrade_local_accounts docker
assert_eq "$NEXENT_MANAGEMENT_IMAGE" "$(head -n 1 "$AUTH_HOOK_ARGUMENTS")" "deployment must select Management for the migration worker"
assert_contains "$(cat "$AUTH_HOOK_ARGUMENTS")" "migrate.sh" "deployment must use the Shell migration coordinator"
assert_contains "$(cat "$AUTH_HOOK_ARGUMENTS")" "$DEPLOYMENT_ROOT_ENV" "deployment must pass its actual root environment path"
assert_contains "$(cat "$AUTH_HOOK_ARGUMENTS")" "--apply" "deployment must complete migration before rollout"
deployment_upgrade_local_accounts kubernetes custom-namespace
assert_contains "$(cat "$AUTH_HOOK_ARGUMENTS")" "kubernetes" "Kubernetes must select its Shell transport"
assert_contains "$(cat "$AUTH_HOOK_ARGUMENTS")" "custom-namespace" "Kubernetes hook must preserve the namespace"
assert_not_contains "$(cat "$AUTH_HOOK_ARGUMENTS")" "python" "host hook must not invoke Python"

# Guard the real deployment call sites, including HTTPS and bootstrap paths
# which can start Config and execute SQL indirectly.
assert_call_before() {
  local script="$1" first="$2" second="$3"
  local content before_first before_second
  content="$(cat "$script")"
  assert_contains "$content" "$first" "required deployment call is missing"
  assert_contains "$content" "$second" "required deployment boundary is missing"
  before_first="${content%%"$first"*}"
  before_second="${content%%"$second"*}"
  [ "${#before_first}" -lt "${#before_second}" ] || {
    echo "FAIL: $first must run before $second"
    exit 1
  }
}
DOCKER_ACCOUNT_CALL='deployment_upgrade_local_accounts docker nexent nexent-postgresql nexent-management || exit 1'
K8S_ACCOUNT_CALL='deployment_upgrade_local_accounts kubernetes "$NAMESPACE" || exit 1'
assert_call_before "$SCRIPT_DIR/../docker/deploy.sh" '  deploy_infrastructure ||' "$DOCKER_ACCOUNT_CALL"
assert_call_before "$SCRIPT_DIR/../docker/deploy.sh" "$DOCKER_ACCOUNT_CALL" '    deployment_https_prepare || exit 1'
assert_call_before "$SCRIPT_DIR/../docker/deploy.sh" "$DOCKER_ACCOUNT_CALL" 'elif ! deploy_core_services; then'
assert_call_before "$SCRIPT_DIR/../common/upgrade.sh" 'deployment_run_logged deployment_upgrade_local_accounts' '  "$bootstrap" ||'
assert_call_before "$SCRIPT_DIR/../common/upgrade.sh" '  "$bootstrap" ||' '  "$activate" ||'
assert_call_before "$SCRIPT_DIR/../k8s/deploy.sh" "$K8S_ACCOUNT_CALL" $'\n    render_runtime_secret_values\n'
if grep -Fq 'deploy_application_release()' "$SCRIPT_DIR/../k8s/deploy.sh"; then
  assert_call_before "$SCRIPT_DIR/../k8s/deploy.sh" "$K8S_ACCOUNT_CALL" '    if ! deploy_application_release; then'
  assert_call_before "$SCRIPT_DIR/../k8s/deploy.sh" '            helm_upgrade_application_release true ' '            run_system_agent_bootstrap '
else
  assert_call_before "$SCRIPT_DIR/../k8s/deploy.sh" "$K8S_ACCOUNT_CALL" '    helm_upgrade_application_release'
fi
assert_not_contains "$(cat "$SCRIPT_DIR/../sql/init.sql")" 'user_account_t' "database bootstrap must not pre-create the account completion marker"
assert_not_contains "$(cat "$SCRIPT_DIR/../k8s/helm/nexent-infrastructure/charts/nexent-postgresql/templates/deployment.yaml")" '/docker-entrypoint-initdb.d/' "PostgreSQL must leave application SQL initialization to Management"
for renderer in yaml_quote env_or_default render_yaml_literal_file sql_files_checksum render_infrastructure_runtime_values render_k8s_runtime_config_values; do
  eval "$(awk "/^${renderer}\\(\\)/,/^}/" "$SCRIPT_DIR/../k8s/deploy.sh")"
done
SQL_INIT_FILE="$SCRIPT_DIR/../sql/init.sql"
DEPLOY_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
render_infrastructure_runtime_values "$TMP_DIR/account-bootstrap-values.yaml"
assert_not_contains "$(cat "$TMP_DIR/account-bootstrap-values.yaml")" 'init: |' "infrastructure must not render application initialization SQL"
assert_not_contains "$(cat "$TMP_DIR/account-bootstrap-values.yaml")" 'user_account_t' "rendered infrastructure SQL must not pre-create the completion marker"
assert_not_contains "$(cat "$TMP_DIR/account-bootstrap-values.yaml")" 'migrations:' "rendered infrastructure must exclude versioned account SQL"
render_k8s_runtime_config_values "$TMP_DIR/application-sql-values.yaml"
assert_contains "$(cat "$TMP_DIR/application-sql-values.yaml")" 'init: |' "Management values must include baseline SQL"
assert_contains "$(cat "$TMP_DIR/application-sql-values.yaml")" 'CREATE SCHEMA IF NOT EXISTS nexent;' "Management values must include the real baseline"
assert_contains "$(cat "$TMP_DIR/application-sql-values.yaml")" 'migrations:' "Management values must include versioned SQL"
original_sql_checksum="$(sql_files_checksum)"
cp "$SQL_INIT_FILE" "$TMP_DIR/init-checksum.sql"
printf '\n-- initialization checksum regression\n' >> "$TMP_DIR/init-checksum.sql"
SQL_INIT_FILE="$TMP_DIR/init-checksum.sql"
assert_not_eq "$original_sql_checksum" "$(sql_files_checksum)" "Management rollout checksum must include init.sql"
SQL_INIT_FILE="$SCRIPT_DIR/../sql/init.sql"

export AUTH_HOOK_EXIT=17
if deployment_upgrade_local_accounts docker; then
  echo "FAIL: a migration error must propagate to the deployment caller"
  exit 1
fi
unset AUTH_HOOK_EXIT

echo "All deployment common tests passed."

unset -f bash
bash "$SCRIPT_DIR/test_account_migration.sh"
