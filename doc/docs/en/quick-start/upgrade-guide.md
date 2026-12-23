# Nexent Docker Upgrade Guide

This guide applies to Nexent deployments managed with Docker Compose. Run the upgrade during an idle or low-traffic window whenever possible. Business writes must stop before the backup starts, but the containers do not need to be stopped.

Upgrade and rollback require Python 3.9+ and tar on the host. Keep the previous deployment directory, configuration and images. Run `bash deploy.sh --rollback docker` from the new release to restore the latest point for this instance in the default backup directory. For a custom backup location, pass the exact directory created by that upgrade to `--backup-dir` during rollback. See the [Docker Rollback Guide](./rollback-guide).

> ⚠️ This selective backup assumes paused writes and compatible storage that remains available in place. It skips Elasticsearch, MinIO, Redis, logs, trajectories, monitoring, workspaces, plugins and legacy Supabase data. Before changing storage versions, paths or formats, create and verify separate recovery points for affected data.

## 1. Pre-upgrade Check and Backup

Check the Docker context and the running `nexent-management` container (`nexent-config` on older releases). Keep the backup destination outside `ROOT_DIR`. Retain the original release, images and `deploy/env/.env`. Pause user and API writes and scheduled jobs, then drain requests. Keep the original storage, mount information and release package with its official Skill archives.

When the commands in section 2 detect an existing application, they warn about concurrent writes and start the file backup without a confirmation prompt. You control traffic and resume writes manually. Run the following standalone command only if you also want a separate copy.

```bash
bash deploy/docker/backup.sh
```

The script checks the PostgreSQL mount against `ROOT_DIR/postgresql/data`. It keeps the original basename of `ROOT_DIR` and the relative paths `postgresql/data/`, `skills/` and, when present, `project-config/` and `nginx/`. The backup excludes official resources, the runtime workspace and other named volumes. The upgrade refreshes official Skills from the new release and leaves the old `$HOME/nexent` directory untouched. Redeploy any required official agent profiles after the upgrade. Local Supabase account migration checks persistent storage before removing the legacy containers and preserves their data.

Space estimates cover selected data only. Allow extra space for WAL and filesystem overhead. The database container streams an online physical backup with `pg_basebackup` to local `tar`. This requires local replication access and enough WAL retention. Additional tablespaces are unsupported. Database backup failure stops the upgrade without falling back to live file copies.

The standalone script writes to `~/nexent-backups/docker-<timestamp>/` by default. Keep the entire directory identified by `[PASS] Backup complete`. Never restore a `.partial` backup.

## 2. Perform the Upgrade

The wrapper checks the `nexent-management` or legacy `nexent-config` container in the `nexent` Compose project. It upgrades a running container if its health check passes or no health check is configured. With no application, it also checks the project containers, named volumes and data root. An empty environment starts a fresh installation without a backup. An `.env` file alone does not trigger an upgrade. A healthy deployment follows the upgrade path even at the same version. An unhealthy application, unexpected leftover resources or a failed query stops the command.

During an upgrade, existing application instances continue running through bootstrap. A temporary Management container runs the target Management image. Compose updates the selected application containers only after this step succeeds. Leave the current containers running. Infrastructure updates and instance replacement can briefly interrupt service.

1. Check the active installation, record its settings and image references, and prepare the target configuration and images.
2. Warn about concurrent writes, copy persistent files and check the backup result.
3. Check or update infrastructure, wait for dependencies, and prepare credentials.
4. Initialize the application. If a required step fails, the upgrade stops before activation.
   - Inspect the application database. If it has only the legacy membership table, locate the original Supabase database and start it if needed. Keep the membership email and role columns intact.
   - If the old accounts need importing, a temporary Management container runs the initialization SQL and applies migrations in version-aware filename order. At v2.9.0, it migrates accounts, roles and credentials in one transaction. Only after all SQL succeeds does the wrapper remove the managed Supabase workloads, retaining their storage.
   - Synchronize official Skill archives and import environment settings (warning only on failure). Acquire the SQL lock, check the initialization and migration records, skip completed SQL with matching checksums, and apply pending migrations.
   - Load system configuration, register built-in tools, install and validate missing official Skills, create or reuse Workbench, and publish or verify its existing release.
5. Update the application, wait for readiness, and initialize the super administrator if needed.
6. Run any configured acceptance script and save deployment options. By default, complete the manual checks in section 3 after the command exits, then resume writes yourself.

Web marks authentication cookies `Secure` by default. If users still connect directly over HTTP on an isolated network, set `NEXENT_AUTH_COOKIE_SECURE=false` in `deploy/env/.env` before upgrading so browsers can store the session. Keep the default `true` for HTTPS reverse proxies, including those that forward requests to Web over HTTP.

### 2.1 Online Upgrade

In an environment that can reach GitHub and the required image registries, perform an online upgrade from the current Nexent repository. Confirm the current branch and target version, then update with fast-forward only. Do not use an unrecorded `latest` value in place of a specific version.

```bash
git branch --show-current
git pull --ff-only
bash deploy.sh docker
```

Upgrades reuse saved options and skip the interactive menu by default. To select a specific image tag or another backup disk, append `--version X.Y.Z` or `--backup-dir /mnt/backup/nexent` to the deployment command. Standalone backups accept the same backup directory option. Before upgrading, verify that the components, port policy, and image source in `deploy/docker/deploy.options` match the current deployment. See [Docker Installation and Deployment](./installation.md#online-deployment).

If the two versions are in separate directories, run the following command from the new source checkout in place of the deployment command above.

```bash
bash deploy.sh docker --reuse-from /path/to/previous/nexent
```

The previous directory must contain `deploy/env/.env`. The script overwrites the local `.env` and imports `monitoring.env` and the selected platform’s `deploy.options` when present, replacing their local copies. The previous configuration stays unchanged. Online upgrades do not require `--load-images`.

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

During the upgrade, `nexent-management` runs automatic database migrations. The other backend containers wait for Management to become ready. Add new migrations to change the schema and preserve existing merged SQL files.

## 3. Post-upgrade Checks

In the recovery directory printed by the wrapper (default `~/nexent-backups/upgrade-docker-*/`), find the original configuration and `images.txt` under `config/`, and the persistent files under `docker-*/`. Keep the previous images separately. The inventory contains only image references. Restrict access because backups contain secrets. Check `progress.log` for the stage and result and `logs/deploy/` for details.

Optionally add `--verify-script /absolute/path/check.sh`. Supply a trusted executable that accepts a single argument, `docker`. A nonzero exit fails the upgrade. Without a script the result is `pending-manual-verification`. Test an existing login, a historical conversation, an attachment, Workbench and a tool call before resuming writes.

**Keep writes paused on failure.** Failures before step 6 leave the application instances in place. Database and shared file changes may already have committed. There is no automatic rollback after activation either. Review the migrations and backups before retrying or restoring. A retry creates a new backup directory. Retain the original recovery point.

Docker upgrade and rollback share `<ROOT_DIR>/.nexent-upgrade.lock` in the original data directory. Only one operation can run at a time. The system releases the lock when all processes holding it exit. Leave the empty file in place. Deleting it during an operation can allow a second operation to run concurrently.

Check the health of the containers in the Nexent and optional monitoring projects.

```bash
docker ps -a --filter label=com.docker.compose.project=nexent \
  --format 'table {{.Names}}\t{{.Status}}'
docker ps -a --filter label=com.docker.compose.project=monitor \
  --format 'table {{.Names}}\t{{.Status}}'
```

Wait for containers with a configured health check to report `healthy`. If any report `unhealthy`, inspect the deployment log and that container's logs. Sign in with an existing account and open a conversation from before the upgrade to confirm the application can read the original data.
