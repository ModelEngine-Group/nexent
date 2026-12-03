#!/usr/bin/env bash
# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

set -euo pipefail

directory=$(mktemp -d)
trap 'rm -rf "$directory"' EXIT
bundle="$directory/bundle"
mkdir -p "$bundle/images" "$directory/bin"
cp "$(dirname "$0")/../offline/load-images.sh" "$bundle/"
touch "$bundle/images/sample.tar"
export PATH="$directory/bin:$PATH"
export COMMANDS="$directory/commands" CTR_HELP="$directory/help"
cat > "$directory/bin/ctr" <<'STUB'
#!/bin/sh
if [ "${5:-}" = --help ]; then cat "$CTR_HELP"; exit 0; fi
echo "ctr $*" >> "$COMMANDS"
exit "${IMPORT_EXIT:-0}"
STUB
cat > "$directory/bin/docker" <<'STUB'
#!/bin/sh
echo "docker $*" >> "$COMMANDS"
STUB
cat > "$directory/bin/id" <<'STUB'
#!/bin/sh
echo 0
STUB
cat > "$directory/bin/uname" <<'STUB'
#!/bin/sh
echo x86_64
STUB
chmod +x "$directory/bin/"*

check() {
  local target="$1" expected="$2"
  : > "$COMMANDS"
  bash "$bundle/load-images.sh" "$target" > "$directory/output"
  [[ "$(cat "$COMMANDS")" == "$expected $bundle/images/sample.tar" ]]
}

printf 'platform: "arm64"\n' > "$bundle/manifest.yaml"
printf '   --local   Import locally\n   --platform value  Set platform\n   --snapshotter value  Set snapshotter\n' > "$CTR_HELP"
export CONTAINERD_SNAPSHOTTER=native
check k8s 'ctr -n k8s.io images import --local --platform linux/arm64 --snapshotter native'
check docker 'docker load -i'

# Older containerd can select a platform without accepting --local.
printf '   --platform value  Set platform\n' > "$CTR_HELP"
check k8s 'ctr -n k8s.io images import --platform linux/arm64'
rm "$bundle/manifest.yaml"
check k8s 'ctr -n k8s.io images import --platform linux/amd64'

# Old ctr releases without either flag retain their supported invocation.
printf '   --all-platforms  Import all platforms\n' > "$CTR_HELP"
check k8s 'ctr -n k8s.io images import'
export IMPORT_EXIT=1
if bash "$bundle/load-images.sh" k8s > "$directory/output"; then
  echo "An import failure must fail the offline loader" >&2
  exit 1
fi
echo "Offline image loader checks passed"
