# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Verify the shared Elasticsearch batch retains per-index scope and outcomes."""

from time import monotonic
from types import SimpleNamespace

import pytest
import sqlalchemy as sa

from nexent.storage.errors import Conflict, Unavailable
from nexent.storage.models import OperationContext, VectorSummaryField

from infrastructure.rdb.knowledge_storage_record import KnowledgeStorageObject
from infrastructure.vdb import native_analytics, native_knowledge


def test_stats_batches_metadata_and_limits_independent_aggregations(mocker, caplog):
    context = OperationContext("batch", monotonic() + 10, trace_id="knowledge-list-" + "a" * 32)
    owners = {"one": "tenant-a", "two": "tenant-b"}
    reader = SimpleNamespace(
        client=object(), owners=owners, generations={"one": {"g1"}, "two": {"g2"}},
        statistics_foreign_sources={"one": ("foreign/document",), "two": ()},
        mappings={"one": {"path_or_url": {"type": "keyword"}}},
    )
    actor = SimpleNamespace(user_id="reader")
    ports = [
        native_analytics.NativeCollectionAnalytics(reader, actor, SimpleNamespace(
            collection=index, resource_tenant_id=tenant, knowledge_id=position
        ))
        for position, (index, tenant) in enumerate(owners.items(), start=1)
    ]
    primary = {"store": {"size_in_bytes": 10}, "search": {"query_total": 2}, "request_cache": {"hit_count": 1}}
    report = {"_shards": {"failed": 0}, "timed_out": False, "hits": {"total": {"value": 4, "relation": "eq"}},
              "aggregations": {"s0": {"value": 1}, "t1": {"buckets": [{"key": "parser", "doc_count": 4}]}}}
    call = mocker.patch.object(native_analytics.ElasticsearchVectorStore, "_call", side_effect=[
        {"took": 8, "responses": [{**report, "took": 4}, {"status": 503, "error": {"type": "unavailable_shards_exception"}}]},
        {"_shards": {"failed": 0}, "indices": {"one": {"primaries": primary}}},
        {"one": {"settings": {"index": {"creation_date": "100"}}}},
    ])
    with caplog.at_level("INFO"):
        fields = tuple(VectorSummaryField(name, ((name,),)) for name in ("source", "processor"))
        result = native_analytics.native_statistics(ports, fields, context=context)
    assert f"listing_id={context.trace_id}" in caplog.text
    assert "phase=es_msearch" in caplog.text and "es_took_ms=8" in caplog.text
    assert "child_took_ms=[4, None]" in caplog.text and "failed=1" in caplog.text

    assert result["one"].record_count == 4 and result["one"].source_count == 1
    assert result["one"].process_source == "parser"
    assert isinstance(result["two"], Unavailable)
    search, stats, settings = call.call_args_list
    assert stats.args[1] == "indices.stats" and stats.kwargs["index"] == ["one"]
    assert settings.args[1] == "indices.get_settings" and settings.kwargs["index"] == ["one"]
    assert search.args[1] == "msearch" and search.kwargs["max_concurrent_searches"] < 12
    header_one, query_one, header_two, query_two = search.kwargs["searches"]
    assert header_one["index"] == "one" and header_two["index"] == "two"
    assert query_one["query"]["bool"] == {
        "filter": [native_analytics._generation_filter({"one": {"g1"}})],
        "must_not": [{"terms": {"path_or_url": ("foreign/document",)}}],
    }
    assert query_two["query"]["bool"] == {"filter": [native_analytics._generation_filter({"two": {"g2"}})]}
    assert all("runtime_mappings" not in query for query in (query_one, query_two))
    assert set(query_one["aggregations"]) == {"s0", "t1"}
    assert query_one["aggregations"]["s0"] == {"cardinality": {"field": "path_or_url"}}
    assert query_one["aggregations"]["t1"]["terms"]["field"] == "process_source"


def test_single_catalog_statistics_handles_an_empty_collection(mocker):
    context = OperationContext("empty-catalog", monotonic() + 10)
    reader = SimpleNamespace(client=object(), owners={"empty": "tenant-a"},
                             generations={"empty": set()}, statistics_foreign_sources={})
    port = native_analytics.NativeCollectionAnalytics(reader, SimpleNamespace(user_id="reader"),
        SimpleNamespace(collection="empty", resource_tenant_id="tenant-a", knowledge_id=1))
    mocker.patch.object(native_analytics.ElasticsearchVectorStore, "_call", side_effect=[
        {"_shards": {"failed": 0}, "timed_out": False, "hits": {"total": {"value": 0, "relation": "eq"}},
         "aggregations": {"s0": {"value": 0}, "t1": {"buckets": []}}},
        {"_shards": {"failed": 0}, "indices": {"empty": {"primaries": {
            "store": {"size_in_bytes": 0}, "search": {"query_total": 0}, "request_cache": {"hit_count": 0},
        }}}},
        {"empty": {"settings": {"index": {"creation_date": "100"}}}},
    ])
    fields = tuple(VectorSummaryField(name, ((name,),)) for name in ("source", "processor"))

    result = port.catalog_statistics("empty", fields, context=context)

    assert (result.record_count, result.source_count, result.process_source) == (0, 0, "")


def test_confirmed_foreign_source_requires_an_exact_path_filter():
    reader = SimpleNamespace(
        generations={"one": set()}, mappings={"one": {"path_or_url": {"type": "text"}}},
        statistics_foreign_sources={"one": ("foreign/document",)},
    )
    port = native_analytics.NativeCollectionAnalytics(
        reader, SimpleNamespace(user_id="reader"),
        SimpleNamespace(collection="one", resource_tenant_id="tenant-a", knowledge_id=1),
    )
    with pytest.raises(Conflict):
        port._statistics_query((), catalog=True)


def test_statistics_source_ownership_reads_only_matching_ledger_indices():
    engine = sa.create_engine("sqlite://", execution_options={"schema_translate_map": {"nexent": None}})
    table = KnowledgeStorageObject.__table__
    actor = SimpleNamespace(user_id="reader")
    context = OperationContext("ledger-ownership", monotonic() + 5)
    try:
        table.create(engine)
        with engine.begin() as connection:
            for number, index, tenant, status in (
                (1, "one", "tenant-a", "COMMITTED"),
                (2, "one", "tenant-b", "DELETED"),
                (3, "two", "tenant-b", "COMMITTED"),
                (4, "other", "tenant-a", "COMMITTED"),
            ):
                connection.execute(table.insert().values(
                    storage_object_id=number, index_name=index, tenant_id=tenant, knowledge_id=number,
                    status=status, object_name=f"document-{number}", bucket_name="files", raw_bytes=1,
                ))
        assert native_knowledge._statistics_foreign_sources(
            actor, {"one": "tenant-a", "two": "tenant-b", "empty": "tenant-a"}, engine=engine, context=context,
        ) == {"one": ("/files/document-2", "document-2", "s3://files/document-2"), "two": (), "empty": ()}
    finally:
        engine.dispose()
