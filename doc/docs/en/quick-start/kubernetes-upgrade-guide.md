# Nexent Kubernetes Upgrade Guide

This guide applies to Nexent deployments managed with Helm. Run the upgrade during an idle or low-traffic window whenever possible. Business writes must stop before the backup starts, but the Pods do not need to be stopped.

Upgrade and rollback require Python 3.9+ and tar on the host. Keep the previous deployment directory, configuration and images. If a recovery point is available, run `bash deploy.sh --rollback k8s` from the new release to restore the latest point for this instance in the default backup directory. For a custom backup location, pass the exact directory created by that upgrade to `--backup-dir` during rollback. See the [Kubernetes Rollback Guide](./kubernetes-rollback-guide).

> ⚠️ This selective backup assumes paused writes and compatible storage that remains available in place. It skips Elasticsearch, MinIO, Redis, logs, trajectories, monitoring, workspaces, plugins and legacy Supabase data. Before changing storage versions, paths or formats, create and verify separate recovery points for affected data.

## 1. Pre-upgrade Check and Backup

If Kubernetes sandboxes are enabled (the default), verify network isolation on the target cluster as described in the [installation guide](./kubernetes-installation#use-kubernetes-system-sandboxes). After verification, add `--sandbox-network-policy-verified` to the online or offline upgrade command. Reusing previous deployment options does not carry over this confirmation.

Check the kubectl context, the separate `nexent` and `nexent-infrastructure` releases in namespace `nexent`, and the running Config Deployment. Backups go to the machine running kubectl. The bootstrap Job needs concurrent access to the existing PVCs. Retain the original release, images and `deploy/env/.env`. Pause user and API writes and scheduled jobs, then drain requests. Keep the original storage, mount information and release package with its official Skill archives.

```bash
kubectl config current-context
helm list -n nexent
kubectl -n nexent get deploy,pods,pvc
```

**Check the Management image tag before upgrading** (Config on older releases). Only a current tag of `latest`, including `:latest@sha256:…`, triggers a local development upgrade. This skips automatic configuration and data backups and creates no recovery point for one-command rollback, even with `--backup-dir`. All other tags, including custom tags, follow the normal backup process. For example, upgrading from `v2.8.3` to `latest` creates a backup. Upgrading from `latest` to `v2.9.2` skips it. Other services’ tags have no effect.

Development upgrades need write access to `~/nexent-backups/` to record when the backup was skipped. This prevents default rollback from selecting an older backup. Wait for any ongoing `nexent-config` rollout to finish before upgrading.

A normal upgrade warns about concurrent writes and starts the backup without a confirmation prompt. You control traffic and resume writes manually. For any version, you can run the standalone command below in advance to make a copy for manual recovery.

```bash
bash deploy/k8s/backup.sh --namespace nexent
```

The script selects the database, Skills and project configuration PVCs mounted by the running PostgreSQL, Config and Web Pods. It preserves their actual names. Selected claims must be `Bound` and mounted in full without `subPath`. Unrelated claims do not affect backup. For ordinary files, the script tries `kubectl cp`, then streaming, with a Bash per-file fallback for images without tar. Retain the original Helm values, Secrets and PVC/PV bindings.

Space estimates cover selected data only. Allow extra space for WAL and filesystem overhead. The database container streams an online physical backup with `pg_basebackup` to local `tar`. This requires local replication access and enough WAL retention. Additional tablespaces are unsupported. Database backup failure stops the upgrade without falling back to live file copies.

The standalone script writes to `~/nexent-backups/k8s-<timestamp>/` by default. Keep the entire directory identified by `[PASS] Backup complete`. Never restore a `.partial` backup.

## 2. Perform the Upgrade

The wrapper checks the Helm release and the `nexent-config` Deployment in the `nexent` namespace. It upgrades a deployed release when all desired Config replicas are ready and the desired count is positive. With no application release, it also lists Deployments, PVCs and cluster PVs to check for leftover data. A first installation can reuse separate infrastructure. For pre-provisioned claims, specify `--persistence-mode existing` and add `--existing-claim-prefix <prefix>` if applicable. An empty environment starts a fresh installation without a backup. An `.env` file alone does not trigger an upgrade. A healthy deployment follows the upgrade path even at the same version. An unhealthy application, unexpected leftover resources or a failed query stops the command.

During an upgrade, existing application instances continue running through bootstrap. A standalone Job uses run-specific ConfigMaps and Secrets with the existing PVCs. After successful bootstrap and cleanup, the script upgrades the application release once. The default scope also updates infrastructure. Use `--release-scope nexent` to check existing infrastructure only. Explicit `--direct-upgrade` skips automatic backup and the system bootstrap Job. Use it only for initialized applications that do not need bootstrap. Infrastructure updates and instance replacement can briefly interrupt service.

The terminal reports these six stages as `[upgrade N/6]`.

1. **Check the deployment.** Acquire the lock and check the current image. Normal upgrades save the original configuration, image inventory and instance identity. Both modes prepare the target configuration and images.
2. **Back up and validate.** Development upgrades report that backup was skipped and continue to stage 3. Normal upgrades save PostgreSQL, Skills and selected configuration, record the mount mapping and check the files. Only then does `status` in `config/rollback.json` become `complete`.
3. **Prepare infrastructure.** Update or check dependencies for the selected scope, wait for readiness and check credentials.
4. **Initialize the application.** All required steps must succeed before activation.
   - Check historical accounts and resource review data. Complete accounts skip Supabase. If an existing account table has incomplete coverage, the installer warns and continues. Check affected accounts before resuming writes.
   - If the deployment needs legacy Supabase accounts, a temporary worker runs initialization SQL followed by migrations in version order. The v2.9.0 migration imports accounts, roles and credentials in one transaction. The installer removes managed legacy authentication workloads only after success and retains their storage.
   - Prepare official Skill archives and attempt to import managed environment settings. Import failures generate warnings. Bootstrap takes the database lock and checks SQL records and checksums. If account migration already completed the entire SQL plan, bootstrap skips it. Otherwise it applies the required migrations.
   - Load system settings, register built-in tools, install and check official Skills, then create or reuse Workbench and verify its published version.
5. **Activate the application.** Update selected services, wait for readiness and initialize the super administrator if needed.
6. **Verify the deployment.** Run `--verify-script` if supplied. Save deployment options after success or when no script was supplied. In the latter case, complete the manual checks in section 3 before resuming writes.

**Keep the existing cluster's storage mode and volumes.** When no storage mode is saved or specified, the current script uses `dynamic`. If you omit `--storage-class`, it uses the cluster's default StorageClass. Before upgrading, check `deploy/k8s/deploy.options`, the target namespace, and the existing PVCs. If the previous deployment uses static hostPath storage and has no saved storage mode, add `--persistence-mode local` to the deployment command. If it uses pre-created PVCs, retain the original `existing` setting and claim names.

Web HTTPS enables the `Secure` attribute on login cookies. For direct HTTP access, check that `NEXENT_AUTH_COOKIE_SECURE=false` in `deploy/env/.env`.

### 2.1 Online Upgrade

Keep the previous deployment directory intact for rollback. From the new release root, replace the example paths with the previous root and the backup parent directory. Omit `--backup-dir` to use `~/nexent-backups/`.

```bash
cat VERSION
bash deploy.sh k8s --reuse-from /opt/nexent/previous --backup-dir /mnt/backup/nexent
```

The previous directory must contain `deploy/env/.env`. The script overwrites the local `.env` and imports `monitoring.env` and the selected platform’s `deploy.options` when present, replacing their local copies. The previous configuration stays unchanged. Online upgrades do not require `--load-images`.

For an in-place update, save a complete copy of the old deployment and record its image versions first. After switching to the target release, run `bash deploy.sh k8s`. During rollback, pass the saved old root to `--reuse-from`.

Upgrades reuse saved options and skip the interactive menu by default. Append `--version X.Y.Z` to select a specific image tag. Standalone backups also accept `--backup-dir` to set the parent directory. If you omit `--version`, the script reads `VERSION` from the current deployment directory. The version selected for this run takes precedence over any application version in an old options file. See [Kubernetes Installation and Deployment](./kubernetes-installation.md#online-deployment).

### 2.2 Offline Upgrade

When the target cluster cannot access public image registries, follow [Kubernetes Offline Deployment](./kubernetes-installation.md#offline-deployment) to download a target-version package matching the cluster node architecture, copy it to a management host that can reach the cluster, and extract it:

```bash
unzip 'nexent-<version>-amd64.zip' -d 'nexent-<version>'
cd 'nexent-<version>'
```

For a single-node cluster backed by the Docker container runtime, load the new package images directly and upgrade:

```bash
bash deploy.sh \
  --reuse-from /path/to/previous/nexent \
  --load-images \
  --defaults \
  k8s
```

For other single-node or multi-node clusters, push the new package images to an internal registry accessible to the cluster:

```bash
bash deploy.sh \
  --reuse-from /path/to/previous/nexent \
  --push-images \
  --image-registry-prefix registry.example.com/nexent \
  --defaults \
  k8s
```

`/path/to/previous/nexent` must be the root of the previous source checkout or extracted deployment package and contain `deploy/env/.env`. `--reuse-from` reuses its `.env`, `monitoring.env`, and Kubernetes deployment options. Use the corresponding `arm64` package name for ARM64 cluster nodes.

## 3. Post-upgrade Checks

For a development upgrade, check the deployment logs under `logs/deploy/`. For a normal upgrade, also check the recovery directory printed by the wrapper (default `~/nexent-backups/upgrade-k8s-*/`). Find the original configuration and `images.txt` under `config/`, and the persistent files under `k8s-*/`. Keep the previous images separately. The inventory contains only image references. Restrict access because backups contain secrets. Check `progress.log` for the stage and result and `logs/deploy/` for details.

Optionally add `--verify-script /absolute/path/check.sh`. Supply a trusted executable that accepts a single argument, `k8s`. A nonzero exit fails the upgrade. Without a script the result is `pending-manual-verification`. Test an existing login, a historical conversation, an attachment, Workbench and a tool call before resuming writes.

For releases with the v2.9.2 username migration, existing usernames stay unchanged. Missing usernames use the valid part of the email before `@`. Duplicate or occupied prefixes remain blank after a case-insensitive comparison. Users can still sign in by email. Check historical accounts, model connectivity and system parameters, then test retrieval and a follow-up question against a known document.

**Keep writes paused on failure.** Before stage 5, application replacement has not started, but database and shared file changes may already have committed. From stage 5 onward, some or all services may already be updated. Development upgrades save no configuration or data copy. Recovery after a failed migration requires a separate backup. If a normal in-place upgrade fails before activation, the installer attempts to restore saved environment files and deployment options. Data rollback is never automatic. Check the deployment logs and running services before retrying or [rolling back](./kubernetes-rollback-guide). Each retry checks the current image tag again. If the first attempt created a recovery point, select that directory explicitly to restore the pre-upgrade state.

The wrapper releases `nexent-upgrade-lock` on exit. A forced termination can leave the lock behind as a ConfigMap in the `nexent` namespace. Check that no upgrade, bootstrap or migration is still running before clearing a stale lock.

Check the application and its storage in the target namespace. This example uses the default namespace, `nexent`.

```bash
kubectl get pods -n nexent -o wide
```

Confirm that each application Deployment has the expected number of ready replicas and that the original PVCs are still `Bound` to the expected PVs. If a Pod stays `Pending`, check PVC events and the StorageClass. Finally, sign in with an existing account and open a conversation or attachment from before the upgrade to confirm the application is reading the original data.
