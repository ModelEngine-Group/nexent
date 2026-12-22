# Nexent Docker Rollback Guide

## One-command rollback

**Pause writes, scheduled tasks and traffic first. This command overwrites selected data without prompting or saving the new data.** Run it from the new checkout or offline package in the original deployment context with access to the recovery files. This works even when the new Config service fails to start.

```bash
bash deploy.sh --rollback docker
```

By default, rollback scans only the current user's `~/nexent-backups/`. It selects the latest point for this platform and instance by the UTC timestamp in the upgrade directory name. An incomplete, corrupt or already used point stops rollback. If several matching points share the latest timestamp, select one explicitly.

**For a custom backup location, pass the exact upgrade directory to `--backup-dir`.** Omitting the option can select an earlier upgrade in the default directory. Combine the following options as needed.

```bash
bash deploy.sh --rollback docker --backup-dir /backup/upgrade-docker-20261221-080000-AbCdEf --reuse-from /opt/nexent/previous --verify-script /opt/check-nexent
```

- `--backup-dir` selects the entire upgrade directory containing `config/rollback.json`. Recover historical or standalone backups manually as described below.
- `--reuse-from` defaults to the recorded original deployment root. Keep a writable copy with the matching VERSION, deployment files and official Skill archives. Prepare the matching release separately for in-place code updates.
- `--verify-script` receives `docker`. A nonzero exit fails acceptance. If omitted, verify login, conversations, attachments, knowledge bases, tools and Workbench manually before reopening traffic.

The seven steps select the recovery point, validate and display the overwrite scope, stop writers and application PostgreSQL, restore data, restore configuration, start the previous release and check readiness and acceptance. Recovery replaces PostgreSQL, Skills and backed-up project configuration and nginx directories. It reloads official Skill archives from the old package. Changes to Elasticsearch, MinIO, Redis, logs, trajectories, user workspaces and retained Supabase storage persist.

Keep the original local images and mounts. Compose must support JSON configuration, `--no-env-resolution` and `--pull never`. Rollback checks local image IDs, starts the original service selection and reuses running Elasticsearch, MinIO and Redis. Legacy authentication services reuse their database and configuration volume.

During startup and final verification, the script checks Config and Runtime in addition to the original Compose health checks. Both services must return HTTP 200 on `/docs` inside the container for v2.4.x and v2.5.x, or on `/health/ready` for v2.6.0 and later. The rollback log identifies the failing service and check on timeout.

See `rollback.log` in the recovery point. Preflight failure leaves services running. After shutdown starts, failure triggers an attempt to stop writers. Keep writes paused, check service state, correct the fault and repeat the same command. A successful rollback blocks another overwrite from the same point. Protect the recovery directory containing secrets and keep the backup and state files intact.

## Manual recovery for standalone and historical backups

Locate the pre-upgrade backup directory, `docker-<timestamp>/`, and the deployment directory used for that version. The deployment directory should contain the original `deploy.sh`, `VERSION`, `deploy/env/.env`, `deploy/docker/deploy.options`, and the `deploy/env/monitoring.env` used at the time. See the [Docker Upgrade Guide](./upgrade-guide) for backup instructions.

### 1. Stop writes

Pause user requests and scheduled tasks, wait for work in progress to finish, and save any data created since the backup that you need to keep. If the application containers are still running, stop every container that writes to the target directories or volumes. If the containers have already been removed, restore the data and recreate them with the script in the old deployment directory.

### 2. Restore the backup to the original mounts

Automatic upgrades save files under `~/nexent-backups/upgrade-docker-*/docker-<timestamp>/` on the machine running the command. Keep the entire recovery directory with its original configuration, image inventory and progress log. Standalone backups create `docker-<timestamp>/` directly under `~/nexent-backups/`. Both commands accept `--backup-dir` to change the parent directory. The example below shows a standalone backup with `--backup-dir /mnt/backup/nexent`.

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
