# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Materialize historical message references without manufacturing AgentOS run IDs."""

from collections import Counter

from infrastructure.trace.trajectory_store import business_id, uuid_string


def unique_receipts(runs):
    """Reject ambiguous attempts before excluding expired or unpublished records."""
    counts = Counter(r.get("source_message_id") for r in runs if isinstance(r.get("source_message_id"), str))
    receipts = []
    for run in runs:
        try:
            source = business_id(run.get("source_message_id"))
            tid = uuid_string(run.get("trajectory_id"))
        except ValueError:
            continue
        turn = run.get("turn_no")
        if (counts[source] != 1 or type(turn) is not int or not 0 < turn <= 2147483647
                or run.get("cleanup_reason") or run.get("publication_no") is None
                or run.get("capture_state") not in {"ready", "incomplete"}):
            continue
        receipts.append({"tid": tid, "turn_no": turn, "question_id": int(source)})
    return receipts


def backfill_identity(store, repository, identity, *, apply):
    """Pin the current manifest through the database transaction, just like summary publication."""
    with store._session(identity, read_only=not apply) as directory:
        receipts = unique_receipts(directory.read_json("meta.json")["runs"])
        if not receipts:
            return 0
        return repository.link_legacy_replies(identity, receipts, apply=apply)
