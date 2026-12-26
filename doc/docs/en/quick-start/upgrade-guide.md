# Nexent Docker Upgrade Guide

This guide applies to Nexent deployments managed with Docker Compose. Run the upgrade during an idle or low-traffic window whenever possible. Business writes must stop before the backup starts, but the containers do not need to be stopped.

Upgrade and rollback require Python 3.9+ and tar on the host. Keep the previous deployment directory, configuration and images. If a recovery point is available, run `bash deploy.sh --rollback docker` from the new release to restore the latest point for this instance in the default backup directory. For a custom backup location, pass the exact directory created by that upgrade to `--backup-dir` during rollback. See the [Docker Rollback Guide](./rollback-guide).

> ⚠️ This selective backup assumes paused writes and compatible storage that remains available in place. It skips Elasticsearch, MinIO, Redis, logs, trajectories, monitoring, workspaces, plugins and legacy Supabase data. Before changing storage versions, paths or formats, create and verify separate recovery points for affected data.

## 1. Pre-upgrade Check and Backup

Check the Docker context and the running `nexent-management` container (`nexent-config` on older releases). Keep the backup destination outside `ROOT_DIR`. Retain the original release, images and `deploy/env/.env`. Pause user and API writes and scheduled jobs, then drain requests. Keep the original storage, mount information and release package with its official Skill archives.

```bash
docker context show
docker ps -a --filter label=com.docker.compose.project=nexent
```

**Check the Management image tag before upgrading** (Config on older releases). Only a current tag of `latest`, including `:latest@sha256:…`, triggers a local development upgrade. This skips automatic configuration and data backups and creates no recovery point for one-command rollback, even with `--backup-dir`. All other tags, including custom tags, follow the normal backup process. For example, upgrading from `v2.8.3` to `latest` creates a backup. Upgrading from `latest` to `v2.9.2` skips it. Other services’ tags have no effect.

Development upgrades need write access to `~/nexent-backups/` to record when the backup was skipped. This prevents default rollback from selecting an older backup.

A normal upgrade warns about concurrent writes and starts the backup without a confirmation prompt. You control traffic and resume writes manually. For any version, you can run the standalone command below in advance to make a copy for manual recovery.

```bash
bash deploy/docker/backup.sh
```

The script checks the PostgreSQL mount against `ROOT_DIR/postgresql/data`. It keeps the original basename of `ROOT_DIR` and the relative paths `postgresql/data/`, `skills/` and, when present, `project-config/` and `nginx/`. The backup excludes official resources, the runtime workspace and other named volumes. The upgrade refreshes official Skills from the new release and leaves the old `$HOME/nexent` directory untouched. Redeploy any required official agent profiles after the upgrade. Local Supabase account migration checks persistent storage before removing the legacy containers and preserves their data.

Space estimates cover selected data only. Allow extra space for WAL and filesystem overhead. The database container streams an online physical backup with `pg_basebackup` to local `tar`. This requires local replication access and enough WAL retention. Additional tablespaces are unsupported. Database backup failure stops the upgrade without falling back to live file copies.

The standalone script writes to `~/nexent-backups/docker-<timestamp>/` by default. Keep the entire directory identified by `[PASS] Backup complete`. Never restore a `.partial` backup.

## 2. Perform the Upgrade

The wrapper checks the `nexent-management` or legacy `nexent-config` container in the `nexent` Compose project. A container in the `running` state qualifies for an upgrade even at the same version or when its health status is `starting` or `unhealthy`. This lets the upgrade run migrations that the existing service is waiting for. The command stops if an existing management container is not running, both names are present, ownership conflicts, or a Docker query fails. The wrapper still checks service readiness after activation.

If neither management container exists and the project has no named volumes, rerunning `bash deploy.sh docker` starts installation and reuses the existing `ROOT_DIR`, even when other containers are still running. Keep the original settings and credentials. With `--reuse-from`, relative paths to existing data resolve from the original Compose directory. **Installation skips automatic backup and may still modify the database during initialization.** If the data directory contains an upgrade or rollback lock, check the operation before proceeding.

During an upgrade, existing application instances continue running through bootstrap. A temporary Management container runs the target Management image. Compose updates the selected application containers only after this step succeeds. Leave the current containers running. Infrastructure updates and instance replacement can briefly interrupt service.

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

Web HTTPS enables the `Secure` attribute on login cookies. The Docker installer disables it for HTTP. If a proxy terminates TLS, check `NEXENT_WEB_PUBLIC_ORIGIN` in the [installation guide](./installation).

### 2.1 Online Upgrade

Keep the previous deployment directory intact for rollback. From the new release root, replace the example paths with the previous root and the backup parent directory. Omit `--backup-dir` to use `~/nexent-backups/`.

```bash
cat VERSION
bash deploy.sh docker --reuse-from /opt/nexent/previous --backup-dir /mnt/backup/nexent
```

The previous directory must contain `deploy/env/.env`. The script overwrites the local `.env` and imports `monitoring.env` and the selected platform’s `deploy.options` when present, replacing their local copies. The previous configuration stays unchanged. Online upgrades do not require `--load-images`.

For an in-place update, save a complete copy of the old deployment and record its image versions first. After switching to the target release, run `bash deploy.sh docker`. During rollback, pass the saved old root to `--reuse-from`.

Upgrades reuse saved options and skip the interactive menu by default. Append `--version X.Y.Z` to select a specific image tag. Standalone backups also accept `--backup-dir` to set the parent directory. Before upgrading, verify that the components, port policy, and image source in `deploy/docker/deploy.options` match the current deployment. See [Docker Installation and Deployment](./installation.md#online-deployment).

### 2.2 Offline Upgrade

When the target host cannot access public image registries, follow [Docker Offline Deployment](./installation.md#offline-deployment) to download a target-version package matching the server architecture, copy it to the target host, and extract it into a new directory:

```bash
unzip 'nexent-<version>-amd64.zip' -d 'nexent-<version>'
cd 'nexent-<version>'
bash deploy.sh \
  --reuse-from /path/to/previous/nexent \
  --load-images \
  --defaults \
  docker
```

`/path/to/previous/nexent` must be the root of the previous source checkout or extracted deployment package and contain `deploy/env/.env`. `--reuse-from` reuses its `.env`, `monitoring.env`, and Docker deployment options, while `--load-images` loads images from the new package. Use the corresponding `arm64` package name on an ARM64 server.

During activation the installer retires superseded managed containers such as `nexent-config`, `nexent-data-process` and `nexent-northbound`. Both main Compose files include Gateway and Ops.

## 3. Post-upgrade Checks

For a development upgrade, check the deployment logs under `logs/deploy/`. For a normal upgrade, also check the recovery directory printed by the wrapper (default `~/nexent-backups/upgrade-docker-*/`). Find the original configuration and `images.txt` under `config/`, and the persistent files under `docker-*/`. Keep the previous images separately. The inventory contains only image references. Restrict access because backups contain secrets. Check `progress.log` for the stage and result and `logs/deploy/` for details.

Optionally add `--verify-script /absolute/path/check.sh`. Supply a trusted executable that accepts a single argument, `docker`. A nonzero exit fails the upgrade. Without a script the result is `pending-manual-verification`. Test an existing login, a historical conversation, an attachment, Workbench and a tool call before resuming writes.

For releases with the v2.9.2 username migration, existing usernames stay unchanged. Missing usernames use the valid part of the email before `@`. Duplicate or occupied prefixes remain blank after a case-insensitive comparison. Users can still sign in by email. Check historical accounts, model connectivity and system parameters, then test retrieval and a follow-up question against a known document.

**Keep writes paused on failure.** Before stage 5, application replacement has not started, but database and shared file changes may already have committed. From stage 5 onward, some or all services may already be updated. Development upgrades save no configuration or data copy. Recovery after a failed migration requires a separate backup. If a normal in-place upgrade fails before activation, the installer attempts to restore saved environment files and deployment options. Data rollback is never automatic. Check the deployment logs and running services before retrying or [rolling back](./rollback-guide). Each retry checks the current image tag again. If the first attempt created a recovery point, select that directory explicitly to restore the pre-upgrade state.

Docker upgrade and rollback share the directory lock `<ROOT_DIR>/.nexent-upgrade.lock.d/` in the original data directory. The owner releases it on success, failure or a handled Ctrl+C. Avoid running different versions of the scripts on the same instance at once. Older scripts use an independent `.nexent-upgrade.lock` file.

A power outage or forced termination can leave a lock behind. Check `owner.json` for the operation, host, process ID and UTC start time. Even if the file is missing or damaged, confirm all upgrade, rollback and migration tasks have stopped on the relevant hosts before manually removing the lock directory and retrying. Locks never expire automatically.

Check the health of the containers in the Nexent and optional monitoring projects.

```bash
docker ps -a --filter label=com.docker.compose.project=nexent \
  --format 'table {{.Names}}\t{{.Status}}'
docker ps -a --filter label=com.docker.compose.project=monitor \
  --format 'table {{.Names}}\t{{.Status}}'
```

Wait for containers with a configured health check to report `healthy`. If any report `unhealthy`, inspect the deployment log and that container's logs. Sign in with an existing account and open a conversation from before the upgrade to confirm the application can read the original data.
