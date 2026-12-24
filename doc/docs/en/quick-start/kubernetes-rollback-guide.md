# Nexent Kubernetes Rollback Guide

## One-command rollback

**Pause writes, scheduled tasks and traffic first. This command overwrites selected data without prompting or saving the new data.** Run it from the new checkout or offline package in the original deployment context with access to the recovery files. This works even when the new Management service fails to start.

```bash
bash deploy.sh --rollback k8s
```

### Select a recovery point

**One-command rollback to `latest` is unsupported.** If the pre-upgrade Management image (Config on older releases) was tagged `latest`, the wrapper records the UTC time of the skipped backup in `~/nexent-backups/.no-backup-k8s-*.json` for this instance. If the default directory has no newer recovery point for the instance, default rollback exits before stopping services. Use `--backup-dir` to restore data to another valid point in time. Neither `--backup-dir` nor `--reuse-from` enables one-command rollback to a historical point that records a `latest` image.

By default, rollback scans only the current user's `~/nexent-backups/`. It identifies the instance by the UID of the `nexent` namespace and selects the latest upgrade by the UTC timestamp in the directory name. Rollback stops if the latest point is incomplete, corrupt or already restored. Select a point explicitly if several match the latest timestamp.

**During upgrade, `--backup-dir` selects the parent directory. During rollback, it selects one complete upgrade directory.** If you used a custom location, omitting this option can select an earlier backup under the default path. Replace the example paths with the actual recovery point printed during upgrade and your previous release directory.

```bash
point=/mnt/backup/nexent/upgrade-k8s-20261221-080000-AbCdEf
test -f "$point/config/rollback.json" && \
  bash deploy.sh --rollback k8s --backup-dir "$point" --reuse-from /opt/nexent/previous
```

- `--backup-dir` points to the outer directory containing `config/rollback.json`. The nested `k8s-<timestamp>/` holds only the data. Restore standalone and historical backups manually as described below.
- `--reuse-from` defaults to the original deployment directory recorded during upgrade. Rollback writes the saved configuration there. For an in-place upgrade, specify a separate writable copy of the previous release with its matching `VERSION`, deployment files and official Skill archives.
- Optionally append `--verify-script /opt/check-nexent`. The executable receives `k8s` as its only argument. A nonzero exit fails rollback verification.

Keep the original `nexent` namespace, both Helm releases, previous charts and values, and PVC/PV bindings. Helm must support server-side dry runs. Allow temporary Pod creation, PV reads, Deployment scaling and Helm upgrades. Provide enough `emptyDir` space for the PostgreSQL backup and make sure nodes can obtain the original images.

### Seven stages and failure handling

1. Select the recovery point and match the instance.
2. Check the previous version, backup integrity, storage and images. Print the target version and overwrite scope. Failure in either of the first two steps leaves services running.
3. Stop writers and the application’s PostgreSQL instance.
4. Restore the backed-up PostgreSQL data, Skills and project configuration. Reload official Skill archives from the old package.
5. Write the saved environment files and deployment options to the old deployment directory.
6. Restore infrastructure first, then the application and its original replica counts. Keep persistent volumes added by the newer version.
7. Check PVC/PV bindings, replica counts and image IDs. Run the optional verification script.

Elasticsearch, MinIO, Redis, logs, traces, workspaces and legacy Supabase storage stay in place. Changes to those stores persist. Restoring PostgreSQL cannot recover deleted attachments or indexes.

From stage 3 onward, a failure, including a failed verification script, triggers an attempt to stop writers. Keep writes paused. Check service status and `rollback.log` in the recovery directory. If `rollback-state.json` reads `restoring` or `failed`, confirm that the previous process has exited, fix the fault and retry with **the same recovery point**. A state of `done` prevents a second overwrite.

Before resuming traffic and scheduled tasks, sign in with an existing account, open an old conversation and attachment, retrieve a known document, and check tool calls and Workbench. Restrict access to the recovery directory because it contains secrets. Preserve the original files and state records.

## Manual recovery for standalone and historical backups

Locate the pre-upgrade backup directory, `k8s-<timestamp>/`, and the deployment directory used for that version. The deployment directory should contain the original `deploy.sh`, `VERSION`, Helm chart, `deploy/env/.env`, `deploy/k8s/deploy.options`, and the `deploy/env/monitoring.env` used at the time. See the [Kubernetes Upgrade Guide](./kubernetes-upgrade-guide) for backup instructions.

### 1. Stop writes

Confirm that `kubectl` points to the original cluster and the intended namespace. Pause user requests and scheduled tasks, wait for work in progress to finish, and save any data created since the backup that you need to keep. Stop workloads that write to the target volumes and confirm their Pods have stopped writing. You can restore data after the original application Pods have been removed. Deployment recreates them.

### 2. Restore the backup to the corresponding persistent volumes

Normal upgrades save files under `~/nexent-backups/upgrade-k8s-*/k8s-<timestamp>/` on the machine running the command. Keep the entire recovery directory with its original configuration, image inventory and progress log. Standalone backups create `k8s-<timestamp>/` directly under `~/nexent-backups/`. Both commands accept `--backup-dir` to change the parent directory. The example below shows a standalone backup with `--backup-dir /mnt/backup/nexent`.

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
