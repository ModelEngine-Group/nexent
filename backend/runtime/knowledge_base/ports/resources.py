# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Owned Runtime-only record ports; Management metadata is obtained over AgentOS."""

from contextlib import contextmanager

from agentos.knowledge.protocol import KnowledgeChunksGrant, KnowledgeSearchGrant
from contracts.constants.constants import ASSET_OWNER_TENANT_ID
from nexent.storage.errors import ScopeDenied
from nexent.storage.models import StorageScope

from infrastructure.object_storage.knowledge import bind_knowledge_objects
from infrastructure.vdb.knowledge_layout import bind_knowledge_vectors
from infrastructure.rdb.composition import close_owned, record_engine
from infrastructure.rdb.knowledge_dispatch import bind_knowledge_dispatch
from infrastructure.rdb.knowledge_jobs import (
    FILES,
    JOBS,
    bind_knowledge_jobs,
    bind_knowledge_manifest,
)
from infrastructure.rdb.knowledge_lifecycle import bind_knowledge_lifecycle
from infrastructure.vdb.native_knowledge import native_generation_ports


@contextmanager
def knowledge_dispatch_ports(*, context):
    engine, records = record_engine(context), None
    try:
        records = bind_knowledge_dispatch(engine)
        yield records
    finally:
        close_owned(
            context, ([records.close] if records is not None else []) + [engine.dispose]
        )


@contextmanager
def knowledge_runtime_ports(actor, *, context):
    engine, records = record_engine(context), None
    try:
        scope = StorageScope("runtime", actor.tenant_id, actor.user_id, {FILES, JOBS})
        records = bind_knowledge_jobs(scope, engine)
        yield records
    finally:
        close_owned(
            context, ([records.close] if records is not None else []) + [engine.dispose]
        )


@contextmanager
def knowledge_manifest_ports(actor, knowledge_id, *, context):
    engine, records = record_engine(context), None
    try:
        records = bind_knowledge_manifest(StorageScope('runtime', actor.tenant_id, actor.user_id, {FILES}), knowledge_id, engine)
        yield records
    finally:
        close_owned(context, ([records.close] if records is not None else []) + [engine.dispose])


@contextmanager
def knowledge_execution_ports(actor, grant, dimensions, *, context):
    objects = vectors = None
    try:
        objects = bind_knowledge_objects(actor, grant, context=context)
        vectors = bind_knowledge_vectors(actor, grant.collection, dimensions)
        yield objects, vectors
    finally:
        callbacks = ([objects.close] if objects is not None else []) + (
            [vectors.close] if vectors is not None else []
        )
        close_owned(context, callbacks)


@contextmanager
def knowledge_native_execution_ports(actor, grant, dimensions, *, context):
    with native_generation_ports(actor, grant, dimensions, context=context) as vectors:
        objects = bind_knowledge_objects(actor, grant, context=context)
        try:
            yield objects, vectors
        finally:
            close_owned(context, [objects.close])


@contextmanager
def knowledge_deletion_ports(actor, grant, *, context):
    context.remaining()
    if grant.action != "delete":
        raise ScopeDenied()
    vectors = bind_knowledge_vectors(actor, grant.collection, None)
    try:
        yield vectors
    finally:
        close_owned(context, [vectors.close])


@contextmanager
def knowledge_search_ports(actor, grant, dimensions, *, context):
    if (not isinstance(grant, KnowledgeSearchGrant)
        or any(r.resource_tenant_id not in {actor.tenant_id, ASSET_OWNER_TENANT_ID} for r in grant.knowledge_bases)
        or len({r.knowledge_id for r in grant.knowledge_bases}) != len(grant.knowledge_bases)
        or len({r.collection for r in grant.knowledge_bases}) != len(grant.knowledge_bases)):
        raise ScopeDenied()
    vectors, records, tenants = {}, {}, {}
    for resource in grant.knowledge_bases:
        tenants.setdefault(resource.resource_tenant_id, []).append(resource.knowledge_id)
    engine, owned = record_engine(context), []
    try:
        for tenant, knowledge_ids in tenants.items():
            scope = StorageScope("runtime", tenant, actor.user_id, {FILES, JOBS})
            port = bind_knowledge_lifecycle(scope, engine, mode="read", knowledge_ids=tuple(knowledge_ids))
            owned.append(port)
            records.update({knowledge_id: port for knowledge_id in knowledge_ids})
        for resource in grant.knowledge_bases:
            vectors[resource.collection] = bind_knowledge_vectors(actor, resource.collection, dimensions, writable=False,
                resource_tenant_id=resource.resource_tenant_id)
        yield records, vectors
    finally:
        close_owned(context, [port.close for port in vectors.values()] + [port.close for port in reversed(owned)] + [engine.dispose])


@contextmanager
def knowledge_chunks_ports(actor, grant, *, context):
    if not isinstance(grant, KnowledgeChunksGrant) or grant.resource_tenant_id not in {actor.tenant_id, ASSET_OWNER_TENANT_ID}:
        raise ScopeDenied()
    engine, records, vectors = record_engine(context), None, None
    try:
        scope = StorageScope('runtime', grant.resource_tenant_id, actor.user_id, {FILES, JOBS})
        records = bind_knowledge_lifecycle(scope, engine, mode="read", knowledge_ids=(grant.knowledge_id,))
        vectors = bind_knowledge_vectors(actor, grant.collection, None, writable=False, resource_tenant_id=grant.resource_tenant_id)
        yield records, vectors
    finally:
        close_owned(context, ([vectors.close] if vectors is not None else []) + ([records.close] if records is not None else []) + [engine.dispose])
