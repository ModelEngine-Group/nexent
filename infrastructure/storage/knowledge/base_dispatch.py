# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Own the bounded read-only handle for existing KB cleanup discovery."""

from contextlib import closing, contextmanager

from nexent.storage.models import Comparison, PageRequest, RecordQuery, Sort

from infrastructure.rdb.composition import close_owned, record_engine
from infrastructure.rdb.knowledge_base_dispatch import STATUS, bind_base_deletion_status, bind_base_dispatch


@contextmanager
def base_dispatch_ports(*, context):
    engine, records = record_engine(context), None
    try:
        records = bind_base_dispatch(engine)
        yield records
    finally:
        close_owned(context, ([records.close] if records is not None else []) + [engine.dispose])


def read_base_deletion_status(actor, knowledge_id, *, context):
    engine = record_engine(context)
    try:
        with closing(bind_base_deletion_status(actor, engine)) as records:
            return records.get(STATUS, knowledge_id, context=context)
    finally:
        engine.dispose()


def list_base_deletions(actor, *, context):
    engine = record_engine(context)
    try:
        with closing(bind_base_deletion_status(actor, engine, include_name=True)) as records:
            query = RecordQuery(where=Comparison('delete_flag', 'eq', 'N'),
                                order_by=(Sort('knowledge_id', descending=True),))
            rows, cursor = [], None
            while True:
                page = records.query(STATUS, query, PageRequest(limit=100, cursor=cursor), context=context)
                rows.extend(page.items)
                if page.next_cursor is None:
                    return rows
                cursor = page.next_cursor
    finally:
        engine.dispose()
