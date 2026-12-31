# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Describe authorized physical collections without inference, writes or body access."""

import asyncio
import logging
from time import monotonic
from uuid import uuid4

from agentos.errors import RuntimeServiceTimeoutError, RuntimeUpstreamError
from agentos.knowledge.collections import (
    KnowledgeCollectionDescription,
    KnowledgeCollectionMetrics,
    KnowledgeCollectionsAuthorization,
    KnowledgeCollectionsDescribe,
    KnowledgeCollectionsDescribed,
    KnowledgeCollectionsGrant,
    KnowledgeVectorMedia,
)
from nexent.core.concurrency import run_blocking
from nexent.storage.errors import (
    CapabilityUnsupported,
    Conflict,
    DeadlineExceeded,
    InvalidInput,
    NotFound,
    ScopeDenied,
    Unavailable,
)
from nexent.storage.models import (
    Comparison,
    Junction,
    OperationContext,
    VectorCollectionInfo,
    VectorCollectionStatistics,
    VectorSummaryField,
)
from pydantic import ValidationError
from runtime.knowledge_base.ingestion.worker import cancellable_context

from infrastructure.storage.knowledge.collection_metadata import (
    collection_metadata_vector_ports,
)
from nexent.monitor.knowledge_listing_timing import listing_timing
from infrastructure.vdb.native_analytics import (
    native_collection_analytics,
    native_collections_analytics,
    native_statistics,
)

logger = logging.getLogger(__name__)
SUMMARY_FIELDS = tuple(VectorSummaryField(name, (('location', 'nexent_public_chunk_v1', field), ('location', field)))
    for name, field in (('source', 'path_or_url'), ('processor', 'process_source')))
STATISTICS_ERRORS = {Unavailable: 'unavailable', Conflict: 'conflict', NotFound: 'not_found',
                     CapabilityUnsupported: 'unsupported', InvalidInput: 'invalid_input'}


def _metrics(result, collection, context):
    if not isinstance(result, VectorCollectionStatistics) or result.collection != collection:
        raise Unavailable(operation_id=context.operation_id)
    fields = {field.name: field for field in result.summaries}
    if len(result.summaries) != 2 or set(fields) != {'source', 'processor'}:
        raise Unavailable(operation_id=context.operation_id)
    try:
        return KnowledgeCollectionMetrics(record_count=result.record_count, size_bytes=result.size_bytes,
            created_at_ms=result.created_at_ms, query_count=result.query_count, cache_hit_count=result.cache_hit_count,
            source_count=fields['source'].distinct_count,
            process_source=next(iter(fields['processor'].top_values), ''))
    except ValidationError as error:
        raise Unavailable(operation_id=context.operation_id) from error


def _vector_media(vectors, resource, *, context):
    collection = resource.collection
    scope = Comparison("knowledge_id", "eq", resource.knowledge_id)
    total = vectors.count(collection, scope, vectors_only=True, context=context)
    text, image = (vectors.count(collection,
        Junction("and", (scope, Comparison("media_kind", "eq", kind))),
        vectors_only=True, context=context) for kind in ("text", "image"))
    if text + image > total:
        raise Conflict(operation_id=context.operation_id)
    return KnowledgeVectorMedia(text=text, image=image, unclassified=total-text-image)


class KnowledgeCollectionMetadataService:
    def _collection_ports(self, request, actor, resource, *, context):
        if request.native_documents:
            return native_collection_analytics(
                actor, resource, context=context, statistics=getattr(request, "include_statistics", True),
            )
        return self.ports(actor, resource, context=context)

    def __init__(self, client, *, ports=collection_metadata_vector_ports, operation_seconds=30):
        if type(operation_seconds) not in {int, float} or not 0 < operation_seconds <= 180:
            raise InvalidInput()
        self.client, self.ports, self.seconds = client, ports, operation_seconds

    async def _grant(self, request, actor):
        grant = await self.client.authorize_collection_metadata(KnowledgeCollectionsAuthorization(
            knowledge_ids=request.knowledge_ids, view=request.view, native_documents=request.native_documents), actor.user_id, actor.tenant_id)
        if (not isinstance(grant, KnowledgeCollectionsGrant)
            or {g.knowledge_id for g in grant.knowledge_bases} != set(request.knowledge_ids)):
            raise ScopeDenied()
        grant = KnowledgeCollectionsGrant.model_validate(grant.model_dump())
        if any(request.expected_revisions[g.knowledge_id] != g.revision for g in grant.knowledge_bases):
            raise Conflict()
        return grant

    @staticmethod
    def _present(vectors, actor, resource, context):
        scope = vectors.scope
        if (scope.service_role != 'runtime' or scope.system or scope.resource_prefix
            or scope.tenant_id != resource.resource_tenant_id or scope.actor_id != actor.user_id
            or scope.namespaces != {resource.collection}):
            raise ScopeDenied()
        present = vectors.collection_exists(resource.collection, context=context)
        if type(present) is not bool:
            raise Unavailable(operation_id=context.operation_id)
        return present

    def _item(self, request, actor, resource, vectors, present, *, context, statistics=None):
        values = {}
        if present:
            info = vectors.describe_collection(resource.collection, context=context)
            if not isinstance(info, VectorCollectionInfo) or info.collection != resource.collection:
                raise Unavailable(operation_id=context.operation_id)
            values.update(dimensions=info.dimensions, metric=info.metric)
            if request.include_vector_media:
                values['vector_media'] = (vectors.vector_media(resource.collection, context=context)
                    if request.native_documents else _vector_media(vectors, resource, context=context))
            if request.include_statistics:
                try:
                    if statistics is not None:
                        report = statistics[resource.collection]
                    elif request.native_documents:
                        report = vectors.catalog_statistics(resource.collection, SUMMARY_FIELDS, context=context)
                    else:
                        report = vectors.statistics(resource.collection, SUMMARY_FIELDS, context=context)
                    if isinstance(report, Exception):
                        raise report
                    if request.native_documents:
                        if not isinstance(report, KnowledgeCollectionMetrics):
                            raise Unavailable(operation_id=context.operation_id)
                        values['statistics'] = report
                    else:
                        values['statistics'] = _metrics(report, resource.collection, context)
                except tuple(STATISTICS_ERRORS) as error:
                    values['statistics_error'] = next(code for kind, code in STATISTICS_ERRORS.items()
                                                     if isinstance(error, kind))
        try:
            return KnowledgeCollectionDescription(knowledge_id=resource.knowledge_id,
                expected_revision=resource.revision, present=present, **values)
        except ValidationError as error:
            raise Unavailable(operation_id=context.operation_id) from error

    def _read_native_batch(self, request, actor, resources, *, context):
        with native_collections_analytics(
            actor, resources, context=context, statistics=request.include_statistics,
        ) as ports:
            present = {resource.knowledge_id: self._present(ports[resource.knowledge_id], actor, resource, context)
                       for resource in resources}
            statistics = native_statistics(
                [ports[key] for key, exists in present.items() if exists], SUMMARY_FIELDS, context=context
            ) if request.include_statistics else None
            return [self._item(request, actor, resource, ports[resource.knowledge_id], present[resource.knowledge_id],
                               context=context, statistics=statistics) for resource in resources]

    def _timed_read(self, request, actor, grant, *, context, queued_at):
        with listing_timing(logger, context, 'runtime_read', enabled=context.trace_id is not None,
                            collections=len(request.knowledge_ids),
                            queue_ms=round((monotonic() - queued_at) * 1000, 1)):
            return self._read(request, actor, grant, context=context)

    def _read(self, request, actor, grant, *, context):
        resources = {item.knowledge_id: item for item in grant.knowledge_bases}
        ordered = [resources[key] for key in request.knowledge_ids]
        if request.native_documents and len(ordered) > 1 and not request.include_vector_media:
            return KnowledgeCollectionsDescribed(items=self._read_native_batch(request, actor, ordered, context=context))
        result = []
        for resource in ordered:
            context.remaining()
            with self._collection_ports(request, actor, resource, context=context) as vectors:
                present = self._present(vectors, actor, resource, context)
                result.append(self._item(request, actor, resource, vectors, present, context=context))
        return KnowledgeCollectionsDescribed(items=result)

    async def _describe(self, request, actor, schema, *, context=None):
        if type(request) is not schema:
            raise InvalidInput()
        request = schema.model_validate(request.model_dump())
        listing_id = request.listing_operation_id if isinstance(request, KnowledgeCollectionsDescribe) else None
        context = context or OperationContext('knowledge-collection-describe-' + uuid4().hex,
                                              monotonic() + self.seconds, trace_id=listing_id)
        context, cancelled = cancellable_context(context)
        phase = 'authorize_before'
        try:
            async with asyncio.timeout(context.remaining()):
                with listing_timing(logger, context, 'runtime_authorize_before', enabled=context.trace_id is not None,
                                    collections=len(request.knowledge_ids)):
                    grant = await self._grant(request, actor)
                phase = 'read'
                result = await run_blocking('knowledge-collection-describe', self._timed_read, request, actor, grant,
                    context=context, queued_at=monotonic(), lane='data-process', owner='runtime.knowledge_base')
                phase = 'authorize_after'
                with listing_timing(logger, context, 'runtime_authorize_after', enabled=context.trace_id is not None,
                                    collections=len(request.knowledge_ids)):
                    if await self._grant(request, actor) != grant:
                        raise Conflict()
                context.remaining()
                return result
        except (ScopeDenied, RuntimeUpstreamError) as error:
            if isinstance(error, ScopeDenied) or error.status_code == 403:
                logger.warning(
                    'knowledge_collection_describe_denied operation_id=%s phase=%s knowledge_ids=%s view=%s',
                    context.operation_id, phase, request.knowledge_ids, request.view, exc_info=True,
                )
            raise
        except (TimeoutError, DeadlineExceeded, RuntimeServiceTimeoutError) as error:
            logger.warning('knowledge_collection_describe_timeout operation_id=%s phase=metadata threshold_seconds=%s exception_type=%s',
                           context.operation_id, self.seconds, type(error).__name__)
            raise DeadlineExceeded(operation_id=context.operation_id) from error
        finally:
            cancelled.set()

    async def describe(self, request, actor, *, context=None):
        return await self._describe(request,actor,KnowledgeCollectionsDescribe,context=context)
