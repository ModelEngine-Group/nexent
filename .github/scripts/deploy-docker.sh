#!/usr/bin/env bash
# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

# Invoked by docker-deploy.yml after checking the local image IDs.
set -euo pipefail

: "${HOME:?}" "${GITHUB_WORKSPACE:?}" "${GITHUB_SHA:?}" "${APP_VERSION:?}"
case "${DEPLOYMENT_MODE:-}" in
  development|production) data="$HOME/nexent-$DEPLOYMENT_MODE-data" ;;
  *) echo "::error::Unknown deployment mode." >&2; exit 1 ;;
esac

active="$HOME/nexent"
releases="$HOME/nexent-releases"
settings="$active/deploy/env/.env"
options="$active/deploy/docker/deploy.options"

# The matrix verified unprefixed local images. Reject a different image source
# before touching the current deployment, using the platform's options parser.
(
  # shellcheck source=deploy/common/common.sh
  source "$GITHUB_WORKSPACE/deploy/common/common.sh"
  if [[ -f "$options" ]]; then
    deployment_load_config_file "$options"
    deployment_normalize_image_registry_prefix
  fi
  if [[ -n "${IMAGE_REGISTRY_PREFIX:-}" || -n "$DEPLOYMENT_IMAGE_REGISTRY_PREFIX" ]]; then
    echo "::error::Clear the registry prefix in IMAGE_REGISTRY_PREFIX or deploy/docker/deploy.options before deploying local images." >&2
    exit 1
  fi
)

# A missing configuration in an existing deployment must never trigger a reset.
previous=""
if [[ -e "$active" || -L "$active" ]]; then
  if [[ ! -f "$settings" || ! -r "$settings" ]]; then
    echo "::error::Restore the previous deploy/env/.env in $active before retrying." >&2
    exit 1
  fi
  # Match the wrapper's legacy TOKEN migration. An explicitly empty dedicated
  # key takes precedence and must be repaired, never silently rotated.
  if ! awk '
    { sub(/^[[:space:]]*(export[[:space:]]+)?/, "") }
    /^(NEXENT_MCP_INTERNAL_TOKEN|TOKEN)[[:space:]]*=/ {
      key = $0
      sub(/[[:space:]]*=.*/, "", key)
      sub(/^[^=]*=/, "")
      sub(/[[:space:]]+#.*/, "")
      gsub(/[[:space:]"\047]/, "")
      valid[key] = length($0) > 0
    }
    END { exit !("NEXENT_MCP_INTERNAL_TOKEN" in valid ? valid["NEXENT_MCP_INTERNAL_TOKEN"] : valid["TOKEN"]) }
  ' "$settings"; then
    echo "::error::Restore a nonempty NEXENT_MCP_INTERNAL_TOKEN in $settings before retrying." >&2
    exit 1
  fi
  previous=$(cd "$active" && pwd -P)
fi

# Compose bind-mounts SQL from this path. Never move a release after activation.
# Export the selected revision without any local settings left on the runner.
mkdir -p "$releases"
release=$(mktemp -d "$releases/release.XXXXXXXX")
echo "Docker deployment directory: $release"
git -C "$GITHUB_WORKSPACE" archive "$GITHUB_SHA" -- deploy deploy.sh uninstall.sh VERSION | tar -x -C "$release"
cd "$release"

reuse=()
if [[ -n "$previous" ]]; then
  # Convert the original checkout once. Rollback records the physical source
  # directory, so it must remain available after the active link changes.
  if [[ ! -L "$active" ]]; then
    previous="$(mktemp -d "$releases/legacy.XXXXXXXX")/source"
    mv -T -- "$active" "$previous"
    if ! ln -sT -- "$previous" "$active"; then
      mv -T -- "$previous" "$active"
      exit 1
    fi
  fi
  reuse=(--reuse-from "$previous")
else
  # The root entrypoint merges the remaining template settings on first install.
  (
    umask 077
    token=$(openssl rand -hex 32)
    [[ "$token" =~ ^[0-9a-f]{64}$ ]]
    printf 'NEXENT_MCP_INTERNAL_TOKEN=%s\n' "$token" > deploy/env/.env
  )
fi

bash ./deploy.sh --defaults "${reuse[@]}" docker \
  --port-policy "$DEPLOYMENT_MODE" --components infrastructure,application \
  --sandbox-mode lightweight --app-version "$APP_VERSION" --image-source general --root-dir "$data"

# Only publish a release after the deployment and its readiness checks succeed.
ln -s -- "$release" "$release/.next"
mv -Tf -- "$release/.next" "$active"
