# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Owned tenant-scoped handles for KB cleansing admission and authorization."""

from contextlib import contextmanager

from nexent.storage.models import StorageScope

from infrastructure.rdb.cleanse_dispatch import bind_cleanse_dispatch
from infrastructure.rdb.cleanse_jobs import DATASET, bind_cleanse_jobs
from infrastructure.rdb.cleanse_resources import TABLES, bind_cleanse_resources
from infrastructure.rdb.composition import close_owned, record_engine


@contextmanager
def knowledge_cleanse_ports(tenant_id, user_id, *, context, resource_namespaces=None):
    job_scope = StorageScope("management", tenant_id, user_id, {DATASET})
    resource_scope = StorageScope(
        "management", tenant_id, user_id,
        set(TABLES) if resource_namespaces is None else frozenset(resource_namespaces),
    )
    engine = record_engine(context)
    jobs = resources = None
    try:
        jobs = bind_cleanse_jobs(job_scope, engine)
        resources = bind_cleanse_resources(resource_scope, engine)
        yield jobs, resources
    finally:
        callbacks = [engine.dispose]
        if jobs is not None:
            callbacks.insert(0, jobs.close)
        if resources is not None:
            callbacks.insert(0, resources.close)
        close_owned(context, callbacks)


@contextmanager
def cleanse_dispatch_ports(*, context):
    engine = record_engine(context)
    records = None
    try:
        records = bind_cleanse_dispatch(engine)
        yield records
    finally:
        callbacks = [engine.dispose]
        if records is not None:
            callbacks.insert(0, records.close)
        close_owned(context, callbacks)


@contextmanager
def knowledge_resource_ports(tenant_id, user_id, *, context, include_files=False):
    engine, resources = record_engine(context), None
    try:
        namespaces = set(TABLES) - {"cleanse_files", "knowledge_file_history"}
        if include_files:
            namespaces.add("cleanse_files")
        resources = bind_cleanse_resources(StorageScope("management", tenant_id, user_id, namespaces), engine)
        yield resources
    finally:
        close_owned(context, ([resources.close] if resources is not None else []) + [engine.dispose])
