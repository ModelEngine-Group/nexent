# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Preview or populate verified historical references in the configured business database."""

import argparse
import json

from contracts.constants import environment as config
from infrastructure.rdb.trajectory.repository import ExecutionRepository
from infrastructure.trace.trajectory_runtime import authorize_capture
from infrastructure.trace.trajectory_store import TrajectoryFileStore, business_id
from ops.services.trajectory.legacy_feedback import backfill_identity


def backfill(store, repository, *, tenant, conversation=None, apply=False):
    summary = {"apply": apply, "conversations": 0, "links": 0, "unavailable": 0}
    for identity in store.identities(
        tenant_ids={tenant}, conversation_ids={conversation} if conversation else None,
    ):
        try:
            summary["links"] += backfill_identity(store, repository, identity, apply=apply)
            summary["conversations"] += 1
        except (PermissionError, FileNotFoundError):
            summary["unavailable"] += 1
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant", required=True, help="Exact tenant ID")
    parser.add_argument("--conversation", type=business_id, help="Optional conversation ID")
    parser.add_argument("--apply", action="store_true", help="Commit links. The default is a dry run.")
    args = parser.parse_args()
    store = TrajectoryFileStore(
        config.TRAJECTORY_ROOT_DIR, authorize=authorize_capture, initialize_storage=False,
        storage_mode=config.TRAJECTORY_STORAGE_MODE, retention_days=config.TRAJECTORY_RETENTION_DAYS,
    )
    result = backfill(store, ExecutionRepository(), **vars(args))
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
