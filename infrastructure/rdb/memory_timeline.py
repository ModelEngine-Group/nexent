# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Order Memory inserts and Dreaming cutoffs within a user scope."""

import json

from sqlalchemy import func, text


def lock_memory_timeline(session, tenant_id: str, user_id: str, *, shared: bool = False) -> None:
    """Writers share the lock until commit. A cutoff briefly takes it exclusively."""
    key = json.dumps(["memory-timeline", tenant_id, user_id], ensure_ascii=False, separators=(",", ":"))
    statement = (
        "SELECT pg_advisory_xact_lock_shared(hashtextextended(:key, 0))"
        if shared else "SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"
    )
    session.execute(text(statement), {"key": key})


def memory_database_time():
    """Use the database wall clock after the lock, in the schema's naive UTC format."""
    return func.timezone("UTC", func.clock_timestamp())
