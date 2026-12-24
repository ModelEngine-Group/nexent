# Nexent Docker Rollback Guide

## One-command rollback

**Pause writes, scheduled tasks and traffic first. This command overwrites selected data without prompting or saving the new data.** Run it from the new checkout or offline package in the original deployment context with access to the recovery files. This works even when the new Management service fails to start.

```bash
bash deploy.sh --rollback docker
```

Upgrade and rollback share a lock in the data directory. If another operation holds it, follow the [upgrade guide](./upgrade-guide) to identify the owner and confirm all related tasks have stopped before clearing a stale lock.

### Select a recovery point

**One-command rollback to `latest` is unsupported.** If the pre-upgrade Management image (Config on older releases) was tagged `latest`, the wrapper records the UTC time of the skipped backup in `~/nexent-backups/.no-backup-docker-*.json` for this instance. If the default directory has no newer recovery point for the instance, default rollback exits before stopping services. Use `--backup-dir` to restore data to another valid point in time. Neither `--backup-dir` nor `--reuse-from` enables one-command rollback to a historical point that records a `latest` image.

By default, rollback scans only the current user's `~/nexent-backups/`. It identifies the instance by the Docker daemon ID and selects the latest upgrade by the UTC timestamp in the directory name. Rollback stops if the latest point is incomplete, corrupt or already restored. Select a point explicitly if several match the latest timestamp.

**During upgrade, `--backup-dir` selects the parent directory. During rollback, it selects one complete upgrade directory.** If you used a custom location, omitting this option can select an earlier backup under the default path. Replace the example paths with the actual recovery point printed during upgrade and your previous release directory.

```bash
point=/mnt/backup/nexent/upgrade-docker-20261221-080000-AbCdEf
test -f "$point/config/rollback.json" && \
  bash deploy.sh --rollback docker --backup-dir "$point" --reuse-from /opt/nexent/previous
```

- `--backup-dir` points to the outer directory containing `config/rollback.json`. The nested `docker-<timestamp>/` holds only the data. Restore standalone and historical backups manually as described below.
- `--reuse-from` defaults to the original deployment directory recorded during upgrade. Rollback writes the saved configuration there. For an in-place upgrade, specify a separate writable copy of the previous release with its matching `VERSION`, deployment files and official Skill archives.
- Optionally append `--verify-script /opt/check-nexent`. The executable receives `docker` as its only argument. A nonzero exit fails rollback verification.

Keep the old Compose files and local images. Image IDs must match those recorded before the upgrade. Compose must support JSON configuration, `--no-env-resolution` and `--pull never`. Elasticsearch, MinIO and Redis must still be running on their original mounts. Do not run `docker compose down` first.

### Seven stages and failure handling

1. Select the recovery point and match the instance.
2. Check the previous version, backup integrity, storage and images. Print the target version and overwrite scope. Failure in either of the first two steps leaves services running.
3. Stop writers and the application’s PostgreSQL instance.
4. Restore the backed-up PostgreSQL data, Skills, project configuration and nginx directories. Reload official Skill archives from the old package.
5. Write the saved environment files and deployment options to the old deployment directory.
6. Start the database, any previous authentication services and the application using the old Compose files and local images.
7. Check container health and the database cluster identity. Run the optional verification script.

In addition to the original Compose health checks, rollback probes Management (formerly Config) and Runtime inside their containers. Both must return HTTP 200 on `/docs` for v2.4.x and v2.5.x or `/health/ready` for v2.6.0 and later.

Elasticsearch, MinIO, Redis, logs, traces, workspaces and legacy Supabase storage stay in place. Changes to those stores persist. Restoring PostgreSQL cannot recover deleted attachments or indexes.

From stage 3 onward, a failure, including a failed verification script, triggers an attempt to stop writers. Keep writes paused. Check service status and `rollback.log` in the recovery directory. If `rollback-state.json` reads `restoring` or `failed`, confirm that the previous process has exited, fix the fault and retry with **the same recovery point**. A state of `done` prevents a second overwrite.

Before resuming traffic and scheduled tasks, sign in with an existing account, open an old conversation and attachment, retrieve a known document, and check tool calls and Workbench. Restrict access to the recovery directory because it contains secrets. Preserve the original files and state records.

## Manual recovery for standalone and historical backups

Locate the pre-upgrade backup directory, `docker-<timestamp>/`, and the deployment directory used for that version. The deployment directory should contain the original `deploy.sh`, `VERSION`, `deploy/env/.env`, `deploy/docker/deploy.options`, and the `deploy/env/monitoring.env` used at the time. See the [Docker Upgrade Guide](./upgrade-guide) for backup instructions.

### 1. Stop writes

Pause user requests and scheduled tasks, wait for work in progress to finish, and save any data created since the backup that you need to keep. If the application containers are still running, stop every container that writes to the target directories or volumes. If the containers have already been removed, restore the data and recreate them with the script in the old deployment directory.

### 2. Restore the backup to the original mounts

Normal upgrades save files under `~/nexent-backups/upgrade-docker-*/docker-<timestamp>/` on the machine running the command. Keep the entire recovery directory with its original configuration, image inventory and progress log. Standalone backups create `docker-<timestamp>/` directly under `~/nexent-backups/`. Both commands accept `--backup-dir` to change the parent directory. The example below shows a standalone backup with `--backup-dir /mnt/backup/nexent`.

```text
/mnt/backup/nexent/
└── docker-20261126-010000/
    └── nexent-data/
        ├── postgresql/data/
        ├── skills/
        ├── project-config/
        └── nginx/
```

**Restore only paths present in the completed backup.** For automatic upgrades, `config/backup-paths.tsv` maps each backup subdirectory to its original path. Work from a copy and retain the original. Match the old `ROOT_DIR` and replace only the backed-up Skills and configuration subdirectories. Never empty the data root or named volumes. Preserve `official-agents/` and `agent-workspace/`. Use the original release package to restore its official Skill archives. Reattach the original Supabase database directory and configuration volume for legacy authentication. Preserve hidden files, ownership and modes. Leave workspaces, ES, MinIO, Redis, logs, trajectories and monitoring data in place. Use separate recovery points for any storage upgraded independently.

**Stop PostgreSQL before restoring it.** For new physical backups, run the matching `pg_verifybackup` against the directory containing `backup_manifest`. Save the current data, then restore the complete backup into the empty original PGDATA location. Preserve the mount point and restore database ownership and permissions (normally 0700). Start and verify the same PostgreSQL major version. For older live file copies, use a separately verified database backup.

### 3. Redeploy from the old deployment directory

Confirm that the image version matches the version used before the upgrade. Run the deployment script from the directory that contains the old `deploy.sh`. Replace the example path with your own.

```bash
cd /opt/nexent/previous && bash deploy.sh docker
```

To select the old image tag explicitly, append `--version X.Y.Z` and replace `X.Y.Z` with that tag. If you need to reload images from the old offline package, run `bash deploy.sh --load-images --defaults docker` from the package root.

After deployment, check the containers with `docker ps -a --filter label=com.docker.compose.project=nexent`. Sign in and open a conversation or attachment that predates the backup. Resume traffic and scheduled tasks after confirming that the restored data is readable.
