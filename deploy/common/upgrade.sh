#!/usr/bin/env bash
# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

# The wrapper reads the platform process's progress log to decide whether
# activation has started and the original settings may still be restored.
UPGRADE_ACTIVATION_STAGE=5
UPGRADE_STAGE_COUNT=6

# Platform entrypoints load this file before sourcing the saved deployment
# settings. Only the wrapper's decision can opt an upgrade out of backup.
if [ -n "${NEXENT_UPGRADE_DIR:-}" ]; then
  readonly UPGRADE_SKIP_BACKUP="${NEXENT_UPGRADE_SKIP_BACKUP:-false}"
fi

# Bind-mounted data can outlive the Compose project. Reuse it in place.
upgrade_check_directory() {
  local path="$1" lock="$1/.nexent-upgrade.lock.d"
  [ -e "$path" ] || [ -L "$path" ] || return 0
  if [ ! -d "$path" ] || [ ! -r "$path" ] || [ ! -x "$path" ]; then
    deployment_error "Cannot inspect the deployment directory: $path"
    return 1
  fi
  if [ -e "$lock" ] || [ -L "$lock" ]; then
    deployment_error "Found an upgrade or rollback lock at $lock. Check the existing operation before deploying."
    return 1
  fi
}

upgrade_detect_docker() {
  local source="$1" requested_root="$2" containers name project state volumes
  local config="" data env_file="$source/deploy/env/.env"
  containers=$(docker ps -a --format '{{.Names}} {{.Label "com.docker.compose.project"}}') || return 1
  while read -r name project; do
    if [ "$name" = nexent-config ] || [ "$name" = nexent-management ]; then
      if [ "$project" != nexent ]; then
        deployment_error "$name does not belong to the nexent Compose project."
        return 1
      fi
      if [ -n "$config" ]; then
        deployment_error "Both legacy and current Management containers exist. Check the existing deployment."
        return 1
      fi
      config="$name"
    fi
  done <<< "$containers"
  if [ -n "$config" ]; then
    if [ -n "$requested_root" ]; then
      data=$(deployment_get_env_var_file "$env_file" ROOT_DIR) || return 1
      case "$data" in /*|?:/*) ;; *) data="$source/deploy/docker/compose/$data" ;; esac
      if ! [ "$data" -ef "$requested_root" ]; then
        deployment_error "Cannot change --root-dir during an upgrade. Use the existing data directory."
        return 1
      fi
    fi
    # The existing process may be waiting for migrations that this upgrade applies.
    state=$(docker inspect --format '{{.State.Status}}' "$config") || return 1
    if [ "$state" != running ]; then
      deployment_error "$config is not running ($state). Check the existing deployment."
      return 1
    fi
    export UPGRADE_MANAGEMENT_CONTAINER="$config"
    UPGRADE=true
    return 0
  fi

  # An interrupted installation can leave infrastructure running without Management.
  volumes=$(docker volume ls --filter label=com.docker.compose.project=nexent --format '{{.Name}}') || return 1
  if [ -n "$volumes" ]; then
    deployment_error "Found existing Nexent volumes without a deployment. Check the data before installing."
    return 1
  fi
  # The installer imports docker/.env when the current file is absent.
  if [ ! -f "$env_file" ] && [ -f "$source/docker/.env" ]; then
    env_file="$source/docker/.env"
  fi
  data=$(deployment_get_env_var_file "$env_file" ROOT_DIR || true)
  data="${data:-$HOME/nexent-data}"
  # Relative saved paths follow Compose. CLI paths follow the invoking shell.
  if [ -n "$requested_root" ]; then
    data="$requested_root"
  elif [[ "$data" != /* && "$data" != ?:/* ]]; then
    data="$source/deploy/docker/compose/$data"
    # Copying a relative ROOT_DIR to another checkout must not switch storage.
    if [ -n "${REUSE_FROM:-}" ] && [ -d "$data" ]; then
      UPGRADE_DATA_DIR=$(cd -- "$data" && pwd -P) || return 1
    fi
  fi
  upgrade_check_directory "$data"
}

upgrade_is_external_claim() {
  local mode="$1" prefix="$2" claim="$3"
  [ "$mode" = existing ] || return 1
  # These two shared claims always use their chart names, even with a prefix.
  case "$claim" in nexent-memory-plugins|nexent-trajectory) return 0 ;; esac
  if [ -n "$prefix" ]; then
    [[ "$claim" = "$prefix"-* ]] || return 1
    claim="${claim#"$prefix"-}"
  fi
  case "$claim" in
    nexent-workspace|nexent-skills|nexent-logs|nexent-project-config|nexent-ssh-keys|\
    nexent-postgresql|nexent-elasticsearch|nexent-redis|nexent-minio|nexent-phoenix|\
    nexent-langfuse-postgres|nexent-langfuse-clickhouse|nexent-langfuse-minio|nexent-langfuse-redis) return 0 ;;
    *) return 1 ;;
  esac
}

upgrade_detect_k8s() {
  local mode="$1" prefix="$2" releases inactive state owner namespace replicas ready
  local objects kind name volumes claim phase infrastructure=false
  # Helm 3 and 4 have different default status filters. Ask for each group explicitly.
  releases=$(helm list -n nexent --short --deployed --filter '^nexent(-infrastructure)?$') || return 1
  if grep -qx nexent <<< "$releases"; then
    state=$(kubectl get deployment nexent-config -n nexent -o \
      'jsonpath={.metadata.annotations.meta\.helm\.sh/release-name}:{.metadata.annotations.meta\.helm\.sh/release-namespace}:{.spec.replicas}:{.status.readyReplicas}') || return 1
    IFS=: read -r owner namespace replicas ready <<< "$state"
    if [[ "$owner" != nexent || "$namespace" != nexent || ! "$replicas" =~ ^[1-9][0-9]*$ || "$ready" != "$replicas" ]]; then
      deployment_error "The nexent release has no ready, release-owned nexent-config Deployment."
      return 1
    fi
    UPGRADE=true
    return 0
  fi
  inactive=$(helm list -n nexent --short --failed --pending --uninstalling --uninstalled --superseded --filter '^nexent$') || return 1
  if [ -n "$inactive" ]; then
    deployment_error "The existing nexent release is not deployed. Inspect Helm status before retrying."
    return 1
  fi

  # A separately installed infrastructure release and explicitly supplied
  # external claims are valid prerequisites for a new application.
  if grep -qx nexent-infrastructure <<< "$releases"; then infrastructure=true; fi
  objects=$(kubectl get deployments,pvc -n nexent -o \
    'jsonpath={range .items[*]}{.kind}{"|"}{.metadata.name}{"|"}{.metadata.annotations.meta\.helm\.sh/release-name}{"\n"}{end}') || return 1
  while IFS='|' read -r kind name owner; do
    [ -n "$name" ] || continue
    if [ "$infrastructure" = true ] && [ "$owner" = nexent-infrastructure ]; then continue; fi
    if [[ "$kind" = PersistentVolumeClaim && -z "$owner" ]] && upgrade_is_external_claim "$mode" "$prefix" "$name"; then continue; fi
    if [[ "$name" = nexent-* || "$owner" = nexent || "$kind" = PersistentVolumeClaim ]]; then
      deployment_error "Found $kind/$name without the nexent release. Check the existing deployment and storage."
      return 1
    fi
  done <<< "$objects"
  volumes=$(kubectl get pv -o \
    'jsonpath={range .items[*]}{.metadata.name}{"|"}{.spec.claimRef.namespace}{"|"}{.spec.claimRef.name}{"|"}{.status.phase}{"\n"}{end}') || return 1
  while IFS='|' read -r name namespace claim phase; do
    [ -n "$name" ] || continue
    if [[ "$namespace" = nexent && "$phase" = Bound ]]; then
      if [ "$infrastructure" = true ]; then
        case "$claim" in nexent-postgresql|nexent-elasticsearch|nexent-redis|nexent-minio) continue ;; esac
      fi
      if upgrade_is_external_claim "$mode" "$prefix" "$claim"; then continue; fi
    fi
    if [[ "$namespace" = nexent || ( -z "$namespace" && "$name" = nexent-*-pv ) ]]; then
      deployment_error "Found retained Nexent volume $name. Check the data before installing."
      return 1
    fi
  done <<< "$volumes"
}

upgrade_detect() {
  local target="$1" source="$2" scope=all components="" root="" mode="" prefix="" direct=false
  shift 2
  while [ "$#" -gt 0 ]; do
    case "$1" in
      --direct-upgrade) direct=true ;;
      --release-scope) scope="${2:-}" ;;
      --components) components="${2:-}" ;;
      --root-dir) root="${2:-}" ;;
      --persistence-mode) mode="${2:-}" ;;
      --existing-claim-prefix) prefix="${2:-}" ;;
    esac
    shift
  done
  if [ "$target" = k8s ]; then
    if [ "$direct" = true ] || [ "$scope" = infrastructure ]; then return 0; fi
    upgrade_detect_k8s "$mode" "$prefix" || return 1
  else
    if [ "$direct" = true ]; then
      deployment_error "--direct-upgrade is supported only on Kubernetes."
      return 1
    fi
    if [ "$components" = infrastructure ]; then return 0; fi
    upgrade_detect_docker "$source" "$root" || return 1
  fi
  if [ "$UPGRADE" = true ]; then
    deployment_log "Detected an active Nexent application. Starting upgrade."
  else
    deployment_log "No existing Nexent application detected. Starting installation."
  fi
}

upgrade_stage() {
  local stage="$1" description="$2"
  printf '%s %s\n' "$stage" "$description" >> "$NEXENT_UPGRADE_DIR/progress.log" || return 1
  deployment_log "[upgrade $stage/$UPGRADE_STAGE_COUNT] $description"
}

# Resolve bind mounts against the original Compose file, including when the
# target is in a different directory.
upgrade_docker_paths() {
  local source="$1"
  NEXENT_UPGRADE_COMPOSE_DIR="$(cd "$source/deploy/docker/compose" && pwd -P)" || return 1
  export NEXENT_UPGRADE_COMPOSE_DIR
  UPGRADE_DATA_DIR=$(deployment_get_env_var_file "$source/deploy/env/.env" ROOT_DIR) || return 1
  [ -n "$UPGRADE_DATA_DIR" ] || return 1
  UPGRADE_DATA_DIR=$(cd "$NEXENT_UPGRADE_COMPOSE_DIR" && cd -- "$UPGRADE_DATA_DIR" && pwd -P) || return 1
}

# Read the original management image under the upgrade lock, before loading
# target images or reusing configuration. Ignore unrelated Pod sidecars.
upgrade_management_image() {
  local target="$1" containers name image current=""
  if [ "$target" = docker ]; then
    current=$(docker inspect --format '{{.Config.Image}}' "$UPGRADE_MANAGEMENT_CONTAINER") || return 1
  else
    local query generation observed desired replicas updated ready
    query='{.metadata.generation}{":"}{.status.observedGeneration}{":"}{.spec.replicas}{":"}'
    query+='{.status.replicas}{":"}{.status.updatedReplicas}{":"}{.status.readyReplicas}{"\n"}'
    query+='{range .spec.template.spec.containers[*]}{.name}{"="}{.image}{"\n"}{end}'
    containers=$(kubectl get deployment nexent-config -n nexent -o "jsonpath=$query") || return 1
    # The template can already say :latest while the previous Pods are still ready.
    IFS=: read -r generation observed desired replicas updated ready <<< "$containers"
    if [[ ! "$generation" =~ ^[1-9][0-9]*$ || "$generation" != "$observed" ||
          ! "$desired" =~ ^[1-9][0-9]*$ || "$replicas" != "$desired" ||
          "$updated" != "$desired" || "$ready" != "$desired" ]]; then
      deployment_error "The nexent-config rollout is incomplete. Wait for the current revision to become ready."
      return 1
    fi
    while IFS='=' read -r name image; do
      case "$name" in
        nexent-management|nexent-config)
          [ -z "$current" ] && [ -n "$image" ] || return 1
          current="$image" ;;
      esac
    done <<< "$containers"
  fi
  [[ -n "$current" && "$current" != *[[:space:]]* ]] || return 1
  printf '%s\n' "$current"
}

# The root wrapper owns the run directory and platform lock. Backup and
# activation run in the platform process with its resolved configuration.
upgrade_begin() {
  local target="$1" source="$2" base="$3" file image
  shift 3
  for file in "$@"; do
    case "$file" in
      --direct-upgrade|--rotate-secrets|--namespace|--local-config)
        deployment_error "$file cannot be used when upgrading a running application."
        return 1 ;;
    esac
  done
  if [ ! -r "$source/deploy/env/.env" ]; then
    deployment_error "An existing deployment requires its original deploy/env/.env. If the previous deployment is in another directory, specify --reuse-from DIR."
    return 1
  fi
  case "$target" in
    docker)
      upgrade_docker_paths "$source" || {
        deployment_error "Check the original Docker data path."
        return 1
      }
      [ "$(docker inspect --format '{{.State.Running}}' "${UPGRADE_MANAGEMENT_CONTAINER:-nexent-config}")" = true ] || {
        deployment_error "An active Management container is required."
        return 1
      }
      UPGRADE_LOCK=$("$NEXENT_RECOVERY_PYTHON" -B "$SCRIPT_DIR/deploy/common/upgrade_lock.py" \
        acquire "$UPGRADE_DATA_DIR" "$$") || return 1
      ;;
    k8s)
      helm status nexent --namespace nexent >/dev/null || return 1
      UPGRADE_LOCK=$(kubectl create configmap nexent-upgrade-lock -n nexent --from-literal="started=$(date -u +%FT%TZ)" -o name) || return 1
      ;;
  esac
  [ -n "$UPGRADE_LOCK" ] || return 1
  trap 'upgrade_finish "$?"' EXIT
  trap 'exit 1' HUP INT TERM
  image=$(upgrade_management_image "$target") || {
    deployment_error "Cannot identify a single running Management/Config image. Check the existing deployment."
    return 1
  }
  if [[ "${image%%@*}" == *:latest ]]; then
    export NEXENT_UPGRADE_SKIP_BACKUP=true
    # A nonempty work directory keeps both platform scripts in upgrade mode.
    NEXENT_UPGRADE_DIR=$(mktemp -d "${TMPDIR:-/tmp}/nexent-upgrade-$target-XXXXXX") || return 1
    export NEXENT_UPGRADE_DIR
    upgrade_stage 1 "Checking the running $target deployment for a :latest development upgrade." || return 1
    if [ "${DEPLOYMENT_LANGUAGE:-en}" = zh ]; then
      deployment_warn "当前管理镜像使用 :latest 标签。本地开发版本自升级跳过自动备份，忽略 --backup-dir，无法回退到本次升级前的状态。"
    else
      deployment_warn "The current Management image uses :latest. This development upgrade skips automatic backup, ignores --backup-dir and cannot be rolled back."
    fi
    deployment_run_visible "$NEXENT_RECOVERY_PYTHON" -B "$SCRIPT_DIR/deploy/common/rollback.py" skip \
      "$target" "${UPGRADE_DATA_DIR:-}" || return 1
    return 0
  fi
  base="${base:-${HOME:+$HOME/nexent-backups}}"
  if [ -z "$base" ]; then
    deployment_error "Set HOME or provide a nonempty --backup-dir path."
    return 1
  fi
  (umask 077; mkdir -p -- "$base") || return 1
  base=$(cd "$base" && pwd -P) || return 1
  if [ "$target" = docker ] && [[ "$base/" == "$UPGRADE_DATA_DIR/"* ]]; then
    deployment_error "Backup directory must be outside $UPGRADE_DATA_DIR"
    return 1
  fi
  NEXENT_UPGRADE_DIR=$(mktemp -d "$base/upgrade-$target-$(date -u +%Y%m%d-%H%M%S)-XXXXXX") || return 1
  export NEXENT_UPGRADE_DIR
  deployment_log "Upgrade recovery directory: $NEXENT_UPGRADE_DIR"
  upgrade_stage 1 "Checking the running $target deployment and saving its configuration." || return 1
  local config="$NEXENT_UPGRADE_DIR/config"
  (umask 077; mkdir "$config") || return 1
  for file in "$source/deploy/env/.env" "$source/deploy/env/monitoring.env" "$source/deploy/$target/deploy.options" "$source/VERSION"; do
    if [ -f "$file" ]; then
      cp -p "$file" "$config/" || return 1
    fi
  done
  if [ "$target" = docker ]; then
    docker ps -a --filter label=com.docker.compose.project=nexent --format '{{.Names}} {{.Image}}' > "$config/images.txt" || return 1
  else
    kubectl get deployments -n nexent -o 'custom-columns=NAME:.metadata.name,IMAGE:.spec.template.spec.containers[*].image' > "$config/images.txt" || return 1
  fi
  [ -s "$config/images.txt" ] || return 1
  if [ "$target" = docker ] && [ -f "$source/deploy/docker/.env.generated" ]; then
    cp -p "$source/deploy/docker/.env.generated" "$config/" || return 1
  fi
  deployment_run_visible "$NEXENT_RECOVERY_PYTHON" -B "$SCRIPT_DIR/deploy/common/rollback.py" capture \
    "$target" "$NEXENT_UPGRADE_DIR" "$source" "${UPGRADE_DATA_DIR:-}" || return 1
  UPGRADE_CONFIG_SAVED=true
}

upgrade_finish() {
  local status="$1" file result=verified
  if [ "$status" -ne 0 ]; then
    result=failed
    # Restore only the original in-place configuration before activation.
    # Cross-directory upgrades leave the previous deployment configuration untouched.
    if [ "${UPGRADE_CONFIG_SAVED:-}" = true ] && [ -z "$REUSE_FROM" ] &&
        ! grep -q "^$UPGRADE_ACTIVATION_STAGE " "$NEXENT_UPGRADE_DIR/progress.log"; then
      for file in "env/.env" "env/monitoring.env" "$DEPLOYMENT_TARGET/deploy.options"; do
        if [ -f "$NEXENT_UPGRADE_DIR/config/${file##*/}" ]; then
          cp -p "$NEXENT_UPGRADE_DIR/config/${file##*/}" "$SCRIPT_DIR/deploy/$file" ||
            deployment_warn "Restore $file from the recovery directory."
        fi
      done
    fi
  elif [ -z "${NEXENT_UPGRADE_VERIFY_SCRIPT:-}" ]; then
    result=pending-manual-verification
    deployment_warn "Keep writes paused until manual acceptance checks pass."
  fi
  if [ -n "${NEXENT_UPGRADE_DIR:-}" ] && [ "${NEXENT_UPGRADE_SKIP_BACKUP:-}" = true ]; then
    rm -f -- "$NEXENT_UPGRADE_DIR/progress.log" && rmdir -- "$NEXENT_UPGRADE_DIR" ||
      deployment_warn "Check the temporary upgrade directory: $NEXENT_UPGRADE_DIR"
  elif [ -n "${NEXENT_UPGRADE_DIR:-}" ]; then
    printf 'result=%s\n' "$result" >> "$NEXENT_UPGRADE_DIR/progress.log" || deployment_warn "Could not record the upgrade result."
  fi
  if [ -n "${UPGRADE_LOCK:-}" ]; then
    if [ "$DEPLOYMENT_TARGET" = docker ]; then
      "$NEXENT_RECOVERY_PYTHON" -B "$SCRIPT_DIR/deploy/common/upgrade_lock.py" \
        release "$UPGRADE_DATA_DIR" "$UPGRADE_LOCK" || deployment_warn "Check the Docker upgrade lock in $UPGRADE_DATA_DIR."
    else
      kubectl delete "$UPGRADE_LOCK" -n nexent --ignore-not-found >/dev/null || deployment_warn "Check the nexent-upgrade-lock ConfigMap."
    fi
  fi
  if [ "$status" -ne 0 ] && [ "${NEXENT_UPGRADE_SKIP_BACKUP:-}" = true ]; then
    deployment_error "Development upgrade failed. Keep writes paused. No recovery point was created for :latest. Check the deployment log before retrying."
  elif [ "$status" -ne 0 ]; then
    deployment_error "Upgrade failed. Keep writes paused. Review the deployment log and recovery data before retry or rollback."
  fi
  deployment_finish_log "$status"
}

upgrade_backup() {
  if [ "${UPGRADE_SKIP_BACKUP:-}" = true ]; then
    upgrade_stage 2 "Skipping automatic backup for the :latest development upgrade." || return 1
  else
    upgrade_create_backup "$1" || return 1
  fi
  upgrade_stage 3 "Checking infrastructure and credentials."
}

upgrade_create_backup() {
  local target="$1" dir="$NEXENT_UPGRADE_DIR"
  local args=(--backup-dir "$dir")
  [ "$target" != k8s ] || args+=(--namespace "$NAMESPACE")
  upgrade_stage 2 "Backing up PostgreSQL, Skills and deployment-specific configuration." || return 1
  if [ "${DEPLOYMENT_LANGUAGE:-en}" = zh ]; then
    deployment_warn "备份期间写入可能导致数据不一致。请暂停业务写入和定时任务。仅备份 PostgreSQL、技能和选中配置，其他存储请保留原地。"
  else
    deployment_warn "Writes during backup can cause inconsistent data. Pause writes and scheduled jobs. Keep other storage in place. Only PostgreSQL, Skills and selected configuration are backed up."
  fi
  (
    [ "$target" != docker ] || cd "$NEXENT_UPGRADE_COMPOSE_DIR" || exit 1
    NEXENT_BACKUP_ENV_FILE="$dir/config/.env" deployment_run_visible bash "$DEPLOY_ROOT/$target/backup.sh" "${args[@]}"
  ) || return 1
  deployment_run_visible "$NEXENT_RECOVERY_PYTHON" -B "$DEPLOY_ROOT/common/rollback.py" complete "$target" "$dir" || return 1
}

upgrade_application() {
  local platform="$1" bootstrap="$2" activate="$3"
  upgrade_stage 4 "Initializing accounts, applying SQL in version order, preparing Skills and settings, and publishing Workbench." || return 1
  deployment_run_logged deployment_upgrade_local_accounts "$platform" "${NAMESPACE:-nexent}" || return 1
  "$bootstrap" || return 1
  upgrade_stage "$UPGRADE_ACTIVATION_STAGE" "Updating application services." || return 1
  "$activate" || return 1
}

upgrade_verify() {
  upgrade_stage "$UPGRADE_STAGE_COUNT" "Verify login, history, attachments, Workbench and tools before resuming writes." || return 1
  if [ -n "${NEXENT_UPGRADE_VERIFY_SCRIPT:-}" ]; then
    "$NEXENT_UPGRADE_VERIFY_SCRIPT" "$1" || return 1
  fi
}
