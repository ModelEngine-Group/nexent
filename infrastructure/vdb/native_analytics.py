# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Read metadata from the original ES index with published-generation visibility."""

import logging
from contextlib import contextmanager

from contracts.knowledge_collections import KnowledgeCollectionMetrics, KnowledgeVectorMedia
from nexent.storage.errors import (
    Conflict,
    InvalidInput,
    NotFound,
    ScopeDenied,
    Unavailable,
)
from nexent.storage.models import (
    StorageScope,
    VectorCollectionInfo,
    VectorCollectionStatistics,
)

from infrastructure.knowledge_listing_timing import listing_timing
from infrastructure.vdb.native_knowledge import (
    IMAGE_PROCESS_SOURCE,
    _generation_filter,
    _native_search_reader,
    _tenant_filter,
)
from infrastructure.vdb.vector_statistics import (
    SCALAR_SOURCE,
    _complete,
    _integer,
    _summaries,
)
from infrastructure.vdb.vector_store import ElasticsearchVectorStore

logger = logging.getLogger(__name__)


@contextmanager
def native_collection_analytics(actor, resource, *, context, statistics=True):
    with _native_search_reader(actor, (resource,), context=context, statistics_ownership=statistics) as (reader, _):
        yield NativeCollectionAnalytics(reader, actor, resource)


@contextmanager
def native_collections_analytics(actor, resources, *, context, statistics=True):
    with _native_search_reader(actor, resources, context=context, batch_revisions=True,
                               statistics_ownership=statistics) as (reader, _):
        yield {
            resource.knowledge_id: NativeCollectionAnalytics(reader, actor, resource)
            for resource in resources
        }


_SUMMARY_FIELDS = {"source": "path_or_url", "processor": "process_source"}
_SEARCH_CONCURRENCY = 4
_STATISTICS_ERRORS = (Unavailable, Conflict, NotFound, InvalidInput)


def native_statistics(collections, fields, *, context):
    if not collections:
        return {}
    client = collections[0].reader.client
    call = ElasticsearchVectorStore._call
    result, reports = {}, {}
    for start in range(0, len(collections), _SEARCH_CONCURRENCY):
        batch, searches = [], []
        timeout = f"{max(1, int(min(4, context.remaining()) * 1000))}ms"
        for port in collections[start:start + _SEARCH_CONCURRENCY]:
            try:
                query = port._statistics_query(fields, catalog=True)
            except _STATISTICS_ERRORS as error:
                result[port.index] = error
                continue
            batch.append(port)
            searches.extend((
                {"index": port.index, "ignore_unavailable": False},
                {**query, "timeout": timeout},
            ))
        if not batch:
            continue
        try:
            with listing_timing(logger, context, 'es_msearch', enabled=context.trace_id is not None,
                                batch=start // _SEARCH_CONCURRENCY + 1,
                                knowledge_ids=tuple(port.knowledge_id for port in batch)) as timing:
                response = call(client, "msearch", context, searches=searches,
                                max_concurrent_searches=_SEARCH_CONCURRENCY)
                items = response.get("responses")
                if not isinstance(items, list) or len(items) != len(batch):
                    raise Unavailable(operation_id=context.operation_id)
                timing.update(es_took_ms=_took(response), child_took_ms=[_took(item) for item in items],
                              timed_out=sum(isinstance(item, dict) and item.get('timed_out') is True for item in items),
                              failed=sum(isinstance(item, dict) and 'error' in item for item in items))
        except _STATISTICS_ERRORS as error:
            result.update(dict.fromkeys((port.index for port in batch), error))
            continue
        for port, report in zip(batch, items, strict=True):
            try:
                if isinstance(report, dict) and "error" in report:
                    kind = {400: InvalidInput, 401: ScopeDenied, 403: ScopeDenied,
                            404: NotFound, 409: Conflict}.get(report.get("status"), Unavailable)
                    raise kind(operation_id=context.operation_id)
                _complete(report, context, search=True)
                reports[port.index] = report
            except _STATISTICS_ERRORS as error:
                result[port.index] = error

    if not reports:
        return result
    names = list(reports)
    try:
        with listing_timing(logger, context, 'es_index_stats', enabled=context.trace_id is not None,
                            collections=len(names)):
            stats = call(client, "indices.stats", context, index=names)
            _complete(stats, context)
            indices = stats.get("indices")
            if not isinstance(indices, dict):
                raise Unavailable(operation_id=context.operation_id)
        with listing_timing(logger, context, 'es_index_settings', enabled=context.trace_id is not None,
                            collections=len(names)):
            settings = call(client, "indices.get_settings", context, index=names)
    except _STATISTICS_ERRORS as error:
        result.update(dict.fromkeys(names, error))
        return result
    if set(indices).difference(names) or set(settings).difference(names):
        raise ScopeDenied()
    for port in collections:
        if port.index in reports:
            try:
                result[port.index] = port._format_statistics(
                    reports[port.index], indices, settings, fields, context=context, catalog=True,
                )
            except _STATISTICS_ERRORS as error:
                result[port.index] = error
    return result


def _took(response):
    value = response.get('took') if hasattr(response, 'get') else None
    return value if type(value) is int and value >= 0 else None


class NativeCollectionAnalytics:
    def __init__(self, reader, actor, resource):
        self.reader, self.index = reader, resource.collection
        self.knowledge_id = resource.knowledge_id
        self.scope = StorageScope("runtime", resource.resource_tenant_id, actor.user_id, {self.index})

    def collection_exists(self, collection, *, context):
        context.remaining()
        if collection != self.index:
            raise ScopeDenied()
        return self.index in self.reader.owners

    def describe_collection(self, collection, *, context):
        if not self.collection_exists(collection, context=context):
            raise NotFound()
        embedding = self.reader.mappings[self.index].get("embedding")
        if embedding is None:
            return VectorCollectionInfo(collection, None, "cosine")
        dimensions = embedding.get("dims")
        if (type(dimensions) is not int or dimensions < 1 or embedding.get("type") != "dense_vector"
            or embedding.get("similarity", "cosine") != "cosine"):
            raise Conflict()
        return VectorCollectionInfo(collection, dimensions, "cosine")

    def _metric_query(self, runtime, aggregations):
        ownership, owned = _tenant_filter(self.scope.tenant_id)
        generations = {self.index: self.reader.generations[self.index]}
        return {
            "size": 0, "track_total_hits": True, "runtime_mappings": {**runtime, **ownership},
            "query": {"bool": {"filter": [owned, _generation_filter(generations)]}},
            "aggregations": aggregations,
        }

    def _metric_search(self, query, context):
        with listing_timing(logger, context, 'es_search', enabled=context.trace_id is not None) as timing:
            result = ElasticsearchVectorStore._call(self.reader.client, "search", context, index=self.index,
                **query, allow_partial_search_results=False, ignore_unavailable=False)
            timing.update(es_took_ms=_took(result), timed_out=result.get('timed_out') is True)
            _complete(result, context, search=True)
            return result

    def _statistics_query(self, fields, *, catalog=False):
        names = [field.name for field in fields]
        if len(names) != len(set(names)) or any(name not in _SUMMARY_FIELDS for name in names):
            raise InvalidInput()
        aggregations = {}
        for index, name in enumerate(names):
            field = _SUMMARY_FIELDS[name]
            if not catalog or name == "source":
                aggregations[f"s{index}"] = {"cardinality": {"field": field}}
            if not catalog or name != "source":
                aggregations[f"t{index}"] = {"terms": {"field": field, "size": 1 if catalog else 10,
                                                       "order": [{"_count": "desc"}, {"_key": "asc"}]}}
        filters = {"filter": [_generation_filter({self.index: self.reader.generations[self.index]})]}
        foreign = self.reader.statistics_foreign_sources.get(self.index, ())
        if foreign:
            mapping = self.reader.mappings[self.index].get("path_or_url", {})
            limit = mapping.get("ignore_above", 32766)
            if (mapping.get("type") != "keyword" or mapping.get("index", True) is not True
                or mapping.get("normalizer") is not None or type(limit) is not int
                or any(len(address.encode("utf-8")) > limit for address in foreign)):
                raise Conflict()
            filters["must_not"] = [
                {"terms": {"path_or_url": foreign[start:start + 1000]}}
                for start in range(0, len(foreign), 1000)
            ]
        return {"size": 0, "track_total_hits": True, "query": {"bool": filters}, "aggregations": aggregations}

    def statistics(self, collection, fields=(), *, context):
        return self._read_statistics(collection, fields, context=context)

    def catalog_statistics(self, collection, fields, *, context):
        return self._read_statistics(collection, fields, context=context, catalog=True)

    def _read_statistics(self, collection, fields, *, context, catalog=False):
        if not self.collection_exists(collection, context=context):
            raise NotFound()
        report = self._metric_search(self._statistics_query(fields, catalog=catalog), context)
        call, client = ElasticsearchVectorStore._call, self.reader.client
        with listing_timing(logger, context, 'es_index_stats', enabled=context.trace_id is not None):
            stats = call(client, "indices.stats", context, index=self.index)
            _complete(stats, context)
        with listing_timing(logger, context, 'es_index_settings', enabled=context.trace_id is not None):
            settings = call(client, "indices.get_settings", context, index=self.index)
        if set(stats["indices"]) != {self.index} or set(settings) != {self.index}:
            raise ScopeDenied()
        return self._format_statistics(report, stats["indices"], settings, fields, context=context, catalog=catalog)

    def _format_statistics(self, report, indices, settings, fields, *, context, catalog=False):
        try:
            primary = indices[self.index]["primaries"]
            created = settings[self.index]["settings"]["index"]["creation_date"]
            total = report["hits"]["total"]
            if total["relation"] != "eq" or not isinstance(created, str) or not created.isascii() or not created.isdecimal():
                raise ValueError("Invalid original collection statistics")
            metrics = dict(
                record_count=_integer(total["value"]), size_bytes=_integer(primary["store"]["size_in_bytes"]),
                created_at_ms=int(created), query_count=_integer(primary["search"]["query_total"]),
                cache_hit_count=_integer(primary["request_cache"]["hit_count"]),
            )
            if not catalog:
                return VectorCollectionStatistics(self.index, **metrics, summaries=_summaries(report, fields))
            aggregates = report["aggregations"]
            positions = {field.name: index for index, field in enumerate(fields)}

            def top(name):
                buckets = aggregates[f"t{positions[name]}"]["buckets"]
                if not isinstance(buckets, list) or len(buckets) > 1:
                    raise ValueError("Invalid top value")
                return buckets[0]["key"] if buckets else ""

            return KnowledgeCollectionMetrics(
                **metrics, source_count=_integer(aggregates[f"s{positions['source']}"]["value"], cardinality=True),
                process_source=top("processor"),
            )
        except (KeyError, TypeError, ValueError, OverflowError) as error:
            raise Unavailable(operation_id=context.operation_id) from error

    def vector_media(self, collection, *, context):
        if not self.collection_exists(collection, context=context):
            raise NotFound()
        field = "nexent_native_media"
        runtime = {field: {"type": "keyword", "script": {"source": SCALAR_SOURCE,
            "params": {"paths": [["process_source"]]}}}}
        marker = {"term": {field: IMAGE_PROCESS_SOURCE}}
        embedding, alternate = ({"exists": {"field": name}} for name in ("embedding", "multi_embedding"))
        query = self._metric_query(runtime, {
            "total": {"filter": {"bool": {"should": [embedding, alternate], "minimum_should_match": 1}}},
            "text": {"filter": {"bool": {"filter": embedding, "must_not": [marker, alternate]}}},
            "image": {"filter": {"bool": {"filter": [marker, alternate], "must_not": embedding}}},
        })
        result = self._metric_search(query, context)
        try:
            counts = result["aggregations"]
            total, text, image = (_integer(counts[name]["doc_count"]) for name in ("total", "text", "image"))
            if text + image > total:
                raise Conflict()
            return KnowledgeVectorMedia(text=text, image=image, unclassified=total - text - image)
        except (KeyError, TypeError, ValueError) as error:
            raise Unavailable(operation_id=context.operation_id) from error
