# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Bounded-memory snapshots of pre-existing records in deployed Jiuwen probes."""

import hashlib
import json

from sqlalchemy import select


def record_digest(session, model, condition, *, batch_size=1000):
    """Match json.dumps(list_of_rows, sort_keys=True, default=str) byte for byte."""
    table = model.__table__
    names = [column.name for column in table.columns]
    query = select(table).where(condition).order_by(*table.primary_key.columns)
    digest = hashlib.sha256(b"[")
    # yield_per enables a server-side cursor on PostgreSQL. Keep one ordered
    # query per table so inserts cannot shift page boundaries between fetches.
    with session.execute(query.execution_options(yield_per=batch_size)) as rows:
        for index, row in enumerate(rows):
            if index:
                digest.update(b", ")
            record = dict(zip(names, row, strict=True))
            digest.update(json.dumps(record, sort_keys=True, default=str).encode())
    digest.update(b"]")
    return digest.hexdigest()


def history_digests(session, conversation_ids):
    from management.db.models import ConversationMessage, ConversationMessageUnit, ConversationRecord

    return {
        model.__name__: record_digest(session, model, model.conversation_id.in_(conversation_ids))
        for model in (ConversationRecord, ConversationMessage, ConversationMessageUnit)
    }
