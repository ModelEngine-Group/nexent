# Nexent Kubernetes Upgrade Guide

This guide applies to Nexent deployments managed with Helm. Run the upgrade during an idle or low-traffic window whenever possible. Business writes must stop before the backup starts, but the Pods do not need to be stopped.

Upgrade and rollback require Python 3.9+ and tar on the host. Keep the previous deployment directory, configuration and images. Run `bash deploy.sh --rollback k8s` from the new release to restore the latest point for this instance in the default backup directory. For a custom backup location, pass the exact directory created by that upgrade to `--backup-dir` during rollback. See the [Kubernetes Rollback Guide](./kubernetes-rollback-guide).

> ⚠️ This selective backup assumes paused writes and compatible storage that remains available in place. It skips Elasticsearch, MinIO, Redis, logs, trajectories, monitoring, workspaces, plugins and legacy Supabase data. Before changing storage versions, paths or formats, create and verify separate recovery points for affected data.

## 1. Pre-upgrade Check and Backup

Check the kubectl context, the separate `nexent` and `nexent-infrastructure` releases in namespace `nexent`, and the running Config Deployment. Backups go to the machine running kubectl. The bootstrap Job needs concurrent access to the existing PVCs. Retain the original release, images and `deploy/env/.env`. Pause user and API writes and scheduled jobs, then drain requests. Keep the original storage, mount information and release package with its official Skill archives.

When the commands in section 2 detect an existing application, they warn about concurrent writes and start the file backup without a confirmation prompt. You control traffic and resume writes manually. Run the following standalone command only if you also want a separate copy.

```bash
bash deploy/k8s/backup.sh --namespace nexent
```

The script selects the database, Skills and project configuration PVCs mounted by the running PostgreSQL, Config and Web Pods. It preserves their actual names. Selected claims must be `Bound` and mounted in full without `subPath`. Unrelated claims do not affect backup. For ordinary files, the script tries `kubectl cp`, then streaming, with a Bash per-file fallback for images without tar. Retain the original Helm values, Secrets and PVC/PV bindings.

Space estimates cover selected data only. Allow extra space for WAL and filesystem overhead. The database container streams an online physical backup with `pg_basebackup` to local `tar`. This requires local replication access and enough WAL retention. Additional tablespaces are unsupported. Database backup failure stops the upgrade without falling back to live file copies.

The standalone script writes to `~/nexent-backups/k8s-<timestamp>/` by default. Keep the entire directory identified by `[PASS] Backup complete`. Never restore a `.partial` backup.

## 2. Perform the Upgrade

The wrapper checks the Helm release and the `nexent-config` Deployment in the `nexent` namespace. It upgrades a deployed release when all desired Config replicas are ready and the desired count is positive. With no application release, it also lists Deployments, PVCs and cluster PVs to check for leftover data. A first installation can reuse separate infrastructure. For pre-provisioned claims, specify `--persistence-mode existing` and add `--existing-claim-prefix <prefix>` if applicable. An empty environment starts a fresh installation without a backup. An `.env` file alone does not trigger an upgrade. A healthy deployment follows the upgrade path even at the same version. An unhealthy application, unexpected leftover resources or a failed query stops the command.

During an upgrade, existing application instances continue running through bootstrap. A standalone Job uses run-specific ConfigMaps and Secrets with the existing PVCs. After successful bootstrap and cleanup, the script upgrades the application release once. The default scope also updates infrastructure. Use `--release-scope nexent` to check existing infrastructure only. Explicit `--direct-upgrade` skips automatic backup and the system bootstrap Job. Use it only for initialized applications that do not need bootstrap. Infrastructure updates and instance replacement can briefly interrupt service.

1. Check the active installation, record its settings and image references, and prepare the target configuration and images.
2. Warn about concurrent writes, copy persistent files and check the backup result.
3. Check or update infrastructure, wait for dependencies, and prepare credentials.
4. Initialize the application. If a required step fails, the upgrade stops before activation.
   - Inspect the application database. If it has only the legacy membership table, locate the original Supabase database and start it if needed. Keep the membership email and role columns intact.
   - If the old accounts need importing, a temporary Management Job runs the initialization SQL and applies migrations in version-aware filename order. At v2.9.0, it migrates accounts, roles and credentials in one transaction. Only after all SQL succeeds does the wrapper remove the managed Supabase workloads, retaining their storage.
   - Synchronize official Skill archives and import environment settings (warning only on failure). Acquire the SQL lock, check the initialization and migration records, skip completed SQL with matching checksums, and apply pending migrations.
   - Load system configuration, register built-in tools, install and validate missing official Skills, create or reuse Workbench, and publish or verify its existing release.
5. Update the application, wait for readiness, and initialize the super administrator if needed.
6. Run any configured acceptance script and save deployment options. By default, complete the manual checks in section 3 after the command exits, then resume writes yourself.

**Keep the existing cluster's storage mode and volumes.** When no storage mode is saved or specified, the current script uses `dynamic`. If you omit `--storage-class`, it uses the cluster's default StorageClass. Before upgrading, check `deploy/k8s/deploy.options`, the target namespace, and the existing PVCs. If the previous deployment uses static hostPath storage and has no saved storage mode, add `--persistence-mode local` to the deployment command. If it uses pre-created PVCs, retain the original `existing` setting and claim names.

Web marks authentication cookies `Secure` by default. Use the configured HTTPS endpoint to verify login from another machine. For a local check, forward the Web port as described in [Access Your Installation](./kubernetes-installation#access-your-installation).

### 2.1 Online Upgrade

In an environment that can reach GitHub and the required image registries, perform an online upgrade from the current Nexent repository. Confirm the current branch and target version, then update with fast-forward only.

```bash
git branch --show-current
git pull --ff-only
bash deploy.sh k8s
```

Upgrades reuse saved options and skip the interactive menu by default. To select a specific image tag or another backup disk, append `--version X.Y.Z` or `--backup-dir /mnt/backup/nexent` to the deployment command. Standalone backups accept the same backup directory option. If you omit `--version`, the script reads `VERSION` from the current deployment directory. The version selected for this run takes precedence over any application version in an old options file. See [Kubernetes Installation and Deployment](./kubernetes-installation.md#online-deployment).

If the two versions are in separate directories, run the following command from the new source checkout in place of the deployment command above.

```bash
bash deploy.sh k8s --reuse-from /path/to/previous/nexent
```

The previous directory must contain `deploy/env/.env`. The script overwrites the local `.env` and imports `monitoring.env` and the selected platform’s `deploy.options` when present, replacing their local copies. The previous configuration stays unchanged. Online upgrades do not require `--load-images`.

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

In the recovery directory printed by the wrapper (default `~/nexent-backups/upgrade-k8s-*/`), find the original configuration and `images.txt` under `config/`, and the persistent files under `k8s-*/`. Keep the previous images separately. The inventory contains only image references. Restrict access because backups contain secrets. Check `progress.log` for the stage and result and `logs/deploy/` for details.

Optionally add `--verify-script /absolute/path/check.sh`. Supply a trusted executable that accepts a single argument, `k8s`. A nonzero exit fails the upgrade. Without a script the result is `pending-manual-verification`. Test an existing login, a historical conversation, an attachment, Workbench and a tool call before resuming writes.

**Keep writes paused on failure.** Failures before step 6 leave the application instances in place. Database and shared file changes may already have committed. There is no automatic rollback after activation either. Review the migrations and backups before retrying or restoring. A retry creates a new backup directory. Retain the original recovery point.

The wrapper releases `nexent-upgrade-lock` on exit. A forced termination can leave the lock behind as a ConfigMap in the `nexent` namespace. Check that no upgrade, bootstrap or migration is still running before clearing a stale lock.

Check the application and its storage in the target namespace. This example uses the default namespace, `nexent`.

```bash
kubectl get pods -n nexent -o wide
```

Confirm that each application Deployment has the expected number of ready replicas and that the original PVCs are still `Bound` to the expected PVs. If a Pod stays `Pending`, check PVC events and the StorageClass. Finally, sign in with an existing account and open a conversation or attachment from before the upgrade to confirm the application is reading the original data.
