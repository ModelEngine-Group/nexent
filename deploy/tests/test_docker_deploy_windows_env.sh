#!/usr/bin/env bash
# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEPLOY_SCRIPT="$SCRIPT_DIR/../docker/deploy.sh"
TEST_DIR="${TMPDIR:-/tmp}/nexent-docker-deploy-win-env-test-$$"

cleanup() {
  rm -rf "$TEST_DIR"
}

trap cleanup EXIT

fail() {
  printf 'FAIL: %s\n' "$1" >&2
  exit 1
}

assert_eq() {
  local actual="$1"
  local expected="$2"
  local message="$3"
  [ "$actual" = "$expected" ] || fail "$message (expected: '$expected', actual: '$actual')"
}

mkdir -p "$TEST_DIR/bin"

# Verify deploy.sh defines configure_windows_env_path_conv and invokes it at top level.
grep -q '^configure_windows_env_path_conv()' "$DEPLOY_SCRIPT" || fail "deploy.sh must define configure_windows_env_path_conv()"
grep -q '^configure_windows_env_path_conv$' "$DEPLOY_SCRIPT" || fail "deploy.sh must invoke configure_windows_env_path_conv"

# Extract is_windows_env and configure_windows_env_path_conv from deploy.sh and test both OS branches.
HELPER_FILE="$TEST_DIR/helpers.sh"
awk '
  /^is_windows_env\(\)/ { capture = 1 }
  capture { print }
  capture && /^configure_windows_env_path_conv$/ { exit }
' "$DEPLOY_SCRIPT" > "$HELPER_FILE"

# 1. Under Git Bash / MINGW, MSYS2_ENV_CONV_EXCL must be exported as "*"
#    without setting MSYS2_ARG_CONV_EXCL globally (preserving host path conversion).
cat > "$TEST_DIR/bin/uname" <<'EOF'
#!/usr/bin/env bash
echo "MINGW64_NT-10.0-22631"
EOF
chmod +x "$TEST_DIR/bin/uname"

win_result=$(
  env -u MSYS2_ENV_CONV_EXCL -u MSYS2_ARG_CONV_EXCL PATH="$TEST_DIR/bin:$PATH" bash -c '
    source "$1"
    printf "ENV=%s|ARG=%s" "${MSYS2_ENV_CONV_EXCL:-}" "${MSYS2_ARG_CONV_EXCL:-}"
  ' _ "$HELPER_FILE"
)
assert_eq "$win_result" "ENV=*|ARG=" "MINGW environment must export MSYS2_ENV_CONV_EXCL=* without overriding MSYS2_ARG_CONV_EXCL"

# 2. Under Linux, MSYS2_ENV_CONV_EXCL should remain unset.
cat > "$TEST_DIR/bin/uname" <<'EOF'
#!/usr/bin/env bash
echo "Linux"
EOF
chmod +x "$TEST_DIR/bin/uname"

linux_result=$(
  env -u MSYS2_ENV_CONV_EXCL -u MSYS2_ARG_CONV_EXCL PATH="$TEST_DIR/bin:$PATH" bash -c '
    source "$1"
    printf "ENV=%s|ARG=%s" "${MSYS2_ENV_CONV_EXCL:-}" "${MSYS2_ARG_CONV_EXCL:-}"
  ' _ "$HELPER_FILE"
)
assert_eq "$linux_result" "ENV=|ARG=" "Linux environment must leave MSYS2_ENV_CONV_EXCL unset"

echo "PASS: deploy.sh Windows MSYS2 env path conversion guard verified"
