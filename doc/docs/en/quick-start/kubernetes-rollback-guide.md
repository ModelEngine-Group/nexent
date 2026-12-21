# Nexent Kubernetes Rollback Guide

## One-command rollback

**Pause writes, scheduled tasks and traffic first. This command overwrites selected data without prompting or saving the new data.** Run it from the new checkout or offline package in the original deployment context with access to the recovery files. This works even when the new Config service fails to start.

```bash
bash deploy.sh --rollback k8s
```

By default, rollback scans only the current user's `~/nexent-backups/`. It selects the latest point for this platform and instance by the UTC timestamp in the upgrade directory name. An incomplete, corrupt or already used point stops rollback. If several matching points share the latest timestamp, select one explicitly.

**For a custom backup location, pass the exact upgrade directory to `--backup-dir`.** Omitting the option can select an earlier upgrade in the default directory. Combine the following options as needed.

```bash
bash deploy.sh --rollback k8s --backup-dir /backup/upgrade-k8s-20261221-080000-AbCdEf --reuse-from /opt/nexent/previous --verify-script /opt/check-nexent
```

- `--backup-dir` selects the entire upgrade directory containing `config/rollback.json`. Recover historical or standalone backups manually as described below.
- `--reuse-from` defaults to the recorded original deployment root. Keep a writable copy with the matching VERSION, deployment files and official Skill archives. Prepare the matching release separately for in-place code updates.
- `--verify-script` receives `k8s`. A nonzero exit fails acceptance. If omitted, verify login, conversations, attachments, knowledge bases, tools and Workbench manually before reopening traffic.

The seven steps select the recovery point, validate and display the overwrite scope, stop writers and application PostgreSQL, restore data, restore configuration, start the previous release and check readiness and acceptance. Recovery replaces PostgreSQL, Skills and backed-up project configuration. It reloads official Skill archives from the old package. Changes to Elasticsearch, MinIO, Redis, logs, trajectories, user workspaces and retained Supabase storage persist.

Keep the original nexent namespace, Helm releases and PVC/PV bindings. Helm must support server dry runs. Allow temporary Pods, PV reads, Deployment scaling and Helm upgrades. Provide enough emptyDir space for the entire PostgreSQL backup. Rollback checks the original charts and values, waits for writers to terminate, restores by original claim name, starts infrastructure before application replicas and retains newer persistent storage.

See `rollback.log` in the recovery point. Preflight failure leaves services running. After shutdown starts, failure triggers an attempt to stop writers. Keep writes paused, check service state, correct the fault and repeat the same command. A successful rollback blocks another overwrite from the same point. Protect the recovery directory containing secrets and keep the backup and state files intact.

## Manual recovery for standalone and historical backups

Locate the pre-upgrade backup directory, `k8s-<timestamp>/`, and the deployment directory used for that version. The deployment directory should contain the original `deploy.sh`, `VERSION`, Helm chart, `deploy/env/.env`, `deploy/k8s/deploy.options`, and the `deploy/env/monitoring.env` used at the time. See the [Kubernetes Upgrade Guide](./kubernetes-upgrade-guide) for backup instructions.

### 1. Stop writes

Confirm that `kubectl` points to the original cluster and the intended namespace. Pause user requests and scheduled tasks, wait for work in progress to finish, and save any data created since the backup that you need to keep. Stop workloads that write to the target volumes and confirm their Pods have stopped writing. You can restore data after the original application Pods have been removed. Deployment recreates them.

### 2. Restore the backup to the corresponding persistent volumes

Automatic upgrades save files under `~/nexent-backups/upgrade-k8s-*/k8s-<timestamp>/` on the machine running the command. Keep the entire recovery directory with its original configuration, image inventory and progress log. Standalone backups create `k8s-<timestamp>/` directly under `~/nexent-backups/`. Both commands accept `--backup-dir` to change the parent directory. The example below shows a standalone backup with `--backup-dir /mnt/backup/nexent`.

```text
/mnt/backup/nexent/
└── k8s-20261126-010000/
    ├── nexent-postgresql/
    ├── nexent-project-config/
    └── nexent-skills/
```

**Restore only paths present in the completed backup.** For automatic upgrades, `config/backup-paths.tsv` maps each backup subdirectory to its original path. Work from a copy and retain the original. Match the actual PVC names and original PV bindings. Restore Skills and project configuration individually. Leave all other claims intact. Verify that the original Supabase claim still points to its original volume before starting legacy authentication. Preserve hidden files, ownership and modes. Leave workspaces, ES, MinIO, Redis, logs, trajectories and monitoring data in place. Use separate recovery points for any storage upgraded independently.

**Stop PostgreSQL before restoring it.** For new physical backups, run the matching `pg_verifybackup` against the directory containing `backup_manifest`. Save the current data, then restore the complete backup into the empty original PGDATA location. Preserve the mount point and restore database ownership and permissions (normally 0700). Start and verify the same PostgreSQL major version. For older live file copies, use a separately verified database backup.

### 3. Redeploy from the old deployment directory

Check the namespace, storage mode, and PVCs in the old configuration. Confirm that `VERSION` in the old directory matches the pre-upgrade image tag and that the cluster nodes can obtain that image. Run the deployment script from the directory that contains the old `deploy.sh` and Helm chart. Replace the example path with your own.

```bash
cd /opt/nexent/previous && bash deploy.sh k8s
```

To select the old image tag explicitly, append `--version X.Y.Z` and replace `X.Y.Z` with that tag. On a single-node cluster with the Docker runtime, you can load the old offline package images by running `bash deploy.sh --load-images --defaults k8s` from the package root. For other runtimes or multi-node clusters, prepare the old images as described in [Kubernetes Offline Deployment](./kubernetes-installation#offline-deployment).

After deployment, run `kubectl -n nexent get deploy,pods,pvc` to check that the applications are ready and the volumes are bound. Substitute your namespace for `nexent`. Sign in and open a conversation or attachment that predates the backup. Resume traffic and scheduled tasks after confirming that the restored data is readable.
