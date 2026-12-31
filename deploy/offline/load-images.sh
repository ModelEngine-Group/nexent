#!/bin/bash
# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
IMAGES_DIR="$SCRIPT_DIR/images"

TARGET="${1:-docker}"

if [[ "$TARGET" != "docker" && "$TARGET" != "k8s" ]]; then
  echo "Error: target must be 'docker' or 'k8s': $TARGET" >&2
  exit 1
fi

loader=(docker load -i)
loader_name="Docker"
if [ "$TARGET" = "k8s" ]; then
  if command -v ctr >/dev/null 2>&1; then
    loader=(ctr -n k8s.io images import)
    if [ "$(id -u)" -ne 0 ]; then
      if command -v sudo >/dev/null 2>&1 && sudo -n ctr -n k8s.io namespaces list >/dev/null 2>&1; then
        loader=(sudo -n ctr -n k8s.io images import)
      elif ! ctr -n k8s.io namespaces list >/dev/null 2>&1; then
        echo "Error: ctr is installed but the containerd socket is not accessible." >&2
        echo "Run this command as root or grant non-interactive sudo access to ctr." >&2
        exit 1
      fi
    fi
    import_help=$("${loader[@]}" --help)
    # containerd 2 defaults to the transfer API, whose unpacker may not be configured.
    if grep -Eq '^[[:space:]]*--local([ ,=]|$)' <<< "$import_help"; then
      loader+=(--local)
    fi
    # Docker save can retain the multi-platform index while exporting only one platform's blobs.
    if grep -Eq '^[[:space:]]*--platform([ ,=]|$)' <<< "$import_help"; then
      platform=""
      if [[ -f "$SCRIPT_DIR/manifest.yaml" ]]; then
        platform=$(awk '$1 == "platform:" { gsub(/"/, "", $2); print $2; exit }' "$SCRIPT_DIR/manifest.yaml")
      fi
      platform=${platform:-$(uname -m)}
      case "$platform" in
        arm64|aarch64) loader+=(--platform linux/arm64) ;;
        amd64|x86_64) loader+=(--platform linux/amd64) ;;
        *) echo "Error: unsupported offline image platform: $platform" >&2; exit 1 ;;
      esac
    fi
    if [[ -n "${CONTAINERD_SNAPSHOTTER:-}" ]] && grep -Eq '^[[:space:]]*--snapshotter([ ,=]|$)' <<< "$import_help"; then
      loader+=(--snapshotter "$CONTAINERD_SNAPSHOTTER")
    fi
    loader_name="containerd (k8s.io namespace)"
  else
    echo "Warning: ctr is unavailable; falling back to Docker image loading." >&2
    echo "Warning: verify that the Kubernetes container runtime can access Docker-loaded images." >&2
  fi
fi

echo "Loading images into $loader_name from $IMAGES_DIR..."

for tar_file in "$IMAGES_DIR"/*.tar; do
  if [[ -f "$tar_file" ]]; then
    echo "Loading: $tar_file"
    "${loader[@]}" "$tar_file"
  fi
done

echo ""
echo "✅ All images loaded successfully"
