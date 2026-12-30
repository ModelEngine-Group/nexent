# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Seed legacy lifecycle rows that current upload APIs cannot produce."""

from uuid import uuid4

from infrastructure.rdb.client import get_db_session
from infrastructure.rdb.knowledge_file_record import KnowledgeFileLifecycle


def seed_lifecycle(*, file_id=None, **fields):
    key = file_id or uuid4().hex
    with get_db_session() as session:
        session.add(KnowledgeFileLifecycle(file_id=key, version=0, delete_flag="N", **fields))
        session.flush()
    return key


def remove_lifecycle(*file_ids):
    with get_db_session() as session:
        session.query(KnowledgeFileLifecycle).filter(
            KnowledgeFileLifecycle.file_id.in_(file_ids)
        ).delete(synchronize_session=False)
