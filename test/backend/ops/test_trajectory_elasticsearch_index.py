# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Elasticsearch step projection, exact-match and completeness contracts."""

from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from elasticsearch import BadRequestError, NotFoundError

from infrastructure.trajectory_index.base import (
    IndexUnavailable,
    StepDocument,
    StepFilter,
    StepIndex,
    StepKey,
)
from infrastructure.trajectory_index.elasticsearch import ElasticsearchStepIndex

NAME = "nexent-trajectory-steps-v1"
RUN = "84681a93-d868-4c2f-9288-cb21eeab1728"
OTHER = "43b76b29-ef12-4de4-a172-16a3b93b6630"
KEY = StepKey(tenant_id="t1", trajectory_id=RUN, revision="revision-1")
START = datetime(1970, 1, 1, 8, 0, 1, 123456, tzinfo=timezone(timedelta(hours=8)))
FILTER = StepFilter(
    agent_id=42,
    agent_version_no=0,
    tool_name="lookup",
    started_from=START,
    started_to=START + timedelta(microseconds=1),
    behavior="all",
)
STEP = StepDocument(
    step_id="one",
    agent_id=42,
    agent_version_no=0,
    tool_name="lookup",
    started_at=START,
    dispatched=True,
    step_status="completed",
    recovered=False,
    same_target=None,
    parameters_changed=None,
    result_changed=False,
)


def _missing():
    return NotFoundError(
        "not found", meta=SimpleNamespace(status=404), body={"error": {"type": "index_not_found_exception"}}
    )


@pytest.fixture
def es(mocker):
    client = mocker.Mock()
    client.options.return_value = client
    indices = {}

    def get(**kwargs):
        if kwargs["index"] not in indices:
            raise _missing()
        return deepcopy(indices)

    def create(*, index, mappings, **kwargs):
        indices[index] = {"mappings": mappings, "settings": {"index": {"uuid": "generation-a"}}}
        return {"acknowledged": True}

    client.indices.get.side_effect = get
    client.indices.create.side_effect = create
    client.indices.refresh.return_value = {"_shards": {"total": 1, "successful": 1, "failed": 0}}
    return client


@pytest.fixture
def backend(es):
    index = ElasticsearchStepIndex(es, NAME)
    assert index.generation(create=True) == "generation-a"
    return index


@pytest.mark.parametrize(
    "name",
    [
        "",
        "knowledge-base",
        "nexent-trajectory-steps-*",
        NAME + ",other",
        NAME + "/_all",
        NAME + ":foreign",
        NAME.upper(),
        NAME + "x" * 255,
    ],
)
def test_rejects_unowned_and_non_concrete_indices(es, name):
    with pytest.raises(ValueError):
        ElasticsearchStepIndex(es, name)
    es.indices.create.assert_not_called()


def test_generation_probe_never_creates_an_index_for_a_reader(es):
    index = ElasticsearchStepIndex(es, NAME)
    with pytest.raises(IndexUnavailable):
        index.generation()
    es.indices.create.assert_not_called()


def test_strict_schema_restart_and_resource_lifetime(es, backend):
    assert isinstance(backend, StepIndex)
    es.options.assert_called_once_with(request_timeout=5, max_retries=0, retry_on_timeout=False)
    mapping = es.indices.create.call_args.kwargs["mappings"]
    assert mapping["dynamic"] == "strict" and mapping["_meta"]
    assert mapping["properties"]["started_us"] == {"type": "long"}
    assert mapping["properties"]["tool_name"] == {"type": "keyword"}
    assert not {"input", "output", "question", "answer", "credentials"}.intersection(mapping["properties"])
    current = es.indices.get(index=NAME)
    current[NAME]["settings"]["index"]["uuid"] = "generation-b"
    es.indices.get.side_effect = None
    es.indices.get.return_value = current
    assert backend.generation() == "generation-b"
    es.indices.create.assert_called_once()
    backend.close()
    es.close.assert_called_once()


def test_concurrent_creation_verifies_winner(es, backend):
    actual = es.indices.get(index=NAME)
    es.indices.get.side_effect = [_missing(), actual]
    es.indices.create.side_effect = BadRequestError(
        "exists", meta=SimpleNamespace(status=400), body={"error": {"type": "resource_already_exists_exception"}}
    )
    assert backend.generation(create=True) == "generation-a"


@pytest.mark.parametrize("kind", ["alias", "foreign", "bad_type", "pipeline"])
def test_incompatible_index_never_receives_writes(es, backend, kind):
    existing = es.indices.get(index=NAME)
    if kind == "alias":
        existing = {"other": existing[NAME]}
    elif kind == "foreign":
        existing[NAME]["mappings"].pop("_meta")
    elif kind == "bad_type":
        existing[NAME]["mappings"]["properties"]["started_us"] = {"type": "date"}
    else:
        existing[NAME]["settings"]["index"]["default_pipeline"] = "external"
    es.indices.get.side_effect = None
    es.indices.get.return_value = existing
    with pytest.raises(IndexUnavailable):
        backend.generation()
    with pytest.raises(IndexUnavailable):
        backend.upsert(KEY, [STEP])
    with pytest.raises(IndexUnavailable):
        backend.delete(KEY)
    es.bulk.assert_not_called()
    es.delete_by_query.assert_not_called()


def _bulk_result(status=201, failed=0):
    return {"errors": False, "items": [{"index": {"status": status, "_shards": {"failed": failed}}}]}


def test_upsert_uses_idempotent_revision_scoped_ids_and_exact_microseconds(es, backend):
    es.bulk.return_value = _bulk_result()
    keys = [
        KEY,
        KEY,
        replace(KEY, tenant_id="t2"),
        replace(KEY, revision="revision-2"),
        replace(KEY, trajectory_id=OTHER),
    ]
    for key in keys:
        backend.upsert(key, [STEP])
    batches = [call.kwargs["operations"] for call in es.bulk.call_args_list]
    assert batches[0] == batches[1]
    assert len({batch[0]["index"]["_id"] for batch in batches}) == 4
    row = batches[0][1]
    assert row["started_us"] == 1_123_456
    assert row["tenant_id"] == KEY.tenant_id and row["trajectory_id"] == RUN and row["revision"] == KEY.revision
    assert row["agent_version_no"] == 0 and row["same_target"] is None and row["result_changed"] is False
    assert set(row) == set(es.indices.create.call_args.kwargs["mappings"]["properties"])
    assert es.bulk.call_args.kwargs.get("refresh") in (True, "wait_for") or es.indices.refresh.called


@pytest.mark.parametrize(
    "result",
    [
        {"errors": False, "items": []},
        {"errors": True, "items": _bulk_result()["items"]},
        _bulk_result(status=429),
        _bulk_result(failed=1),
    ],
)
def test_incomplete_bulk_is_never_acknowledged(es, backend, result):
    es.bulk.return_value = result
    with pytest.raises(IndexUnavailable):
        backend.upsert(KEY, [STEP])


def test_large_batches_are_split_and_failure_stops_following_writes(es, backend):
    documents = [replace(STEP, step_id=str(i)) for i in range(1001)]
    es.bulk.side_effect = [
        {"errors": False, "items": _bulk_result()["items"] * 500},
        {"errors": False, "items": _bulk_result()["items"] * 499 + _bulk_result(status=429)["items"]},
    ]
    with pytest.raises(IndexUnavailable):
        backend.upsert(KEY, documents)
    assert [len(call.kwargs["operations"]) for call in es.bulk.call_args_list] == [1000, 1000]


def _response():
    return {
        "timed_out": False,
        "_shards": {"total": 1, "successful": 1, "failed": 0},
        "aggregations": {
            "runs": {
                "sum_other_doc_count": 0,
                "doc_count_error_upper_bound": 0,
                "buckets": [{"key": RUN, "doc_count": 2}],
            }
        },
    }


@pytest.mark.parametrize(
    ("behavior", "extra"),
    [
        ("all", []),
        ("rejected", [{"term": {"step_status": "rejected"}}]),
        ("failed", [{"term": {"dispatched": True}}, {"terms": {"step_status": ["error", "failed"]}}]),
        ("recovered", [{"term": {"recovered": True}}]),
        (
            "repeated",
            [
                {"term": {"dispatched": True}},
                {"term": {"same_target": True}},
                {"term": {"parameters_changed": False}},
                {"term": {"result_changed": False}},
            ],
        ),
    ],
)
def test_filter_behavior_and_aggregate_complete_runs(es, backend, behavior, extra):
    es.search.return_value = _response()
    assert backend.search("t1", replace(FILTER, behavior=behavior), limit=10_000) == [RUN]
    request = es.search.call_args.kwargs
    assert request["index"] == NAME and request["size"] == 0 and request["allow_partial_search_results"] is False
    assert request["aggs"]["runs"]["terms"] == {"field": "trajectory_id", "size": 10_001, "order": {"_key": "asc"}}
    filters = request["query"]["bool"]["filter"]
    expected = [
        {"term": {"tenant_id": "t1"}},
        {"term": {"agent_id": 42}},
        {"term": {"agent_version_no": 0}},
        {"term": {"tool_name": "lookup"}},
        {"range": {"started_us": {"gte": 1_123_456, "lt": 1_123_457}}},
        *extra,
    ]
    assert len(filters) == len(expected) and all(clause in filters for clause in expected)


def test_all_versions_and_negative_epoch_do_not_round(es, backend):
    es.search.return_value = _response()
    start = datetime(1969, 12, 31, 23, 59, 59, 999999, tzinfo=UTC)
    backend.search("t1", replace(FILTER, agent_version_no=None, started_from=start), limit=1)
    filters = es.search.call_args.kwargs["query"]["bool"]["filter"]
    assert all("agent_version_no" not in f.get("term", {}) for f in filters)
    assert {"range": {"started_us": {"gte": -1, "lt": 1_123_457}}} in filters


@pytest.mark.parametrize(
    "failure",
    ["timeout", "early", "shard", "truncated", "approximate", "unknown", "limit", "invalid_id", "missing", "offline"],
)
def test_search_rejects_incomplete_results_without_disclosing_request(es, backend, failure):
    response = _response()
    runs = response["aggregations"]["runs"]
    if failure == "timeout":
        response["timed_out"] = True
    elif failure == "early":
        response["terminated_early"] = True
    elif failure == "shard":
        response["_shards"]["failed"] = 1
    elif failure == "truncated":
        runs["sum_other_doc_count"] = 1
    elif failure == "approximate":
        runs["doc_count_error_upper_bound"] = 1
    elif failure == "unknown":
        runs["doc_count_error_upper_bound"] = None
    elif failure == "limit":
        runs["buckets"].append({"key": OTHER, "doc_count": 1})
    elif failure == "invalid_id":
        runs["buckets"][0]["key"] = "private-url-and-key"
    elif failure == "missing":
        response.pop("aggregations")
    else:
        es.search.side_effect = RuntimeError("private-url-and-key")
    es.search.return_value = response
    with pytest.raises(IndexUnavailable) as exc:
        backend.search("t1", FILTER, limit=1)
    assert "private-url-and-key" not in str(exc.value)


def test_query_never_creates_a_missing_index(es):
    index = ElasticsearchStepIndex(es, NAME)
    with pytest.raises(IndexUnavailable):
        index.search("t1", FILTER, limit=1)
    es.indices.create.assert_not_called()


@pytest.mark.parametrize("failure", [None, "timeout", "conflict", "partial", "failed"])
def test_delete_matches_the_complete_revision_and_checks_all_failures(es, backend, failure):
    response = {"total": 2, "deleted": 2, "version_conflicts": 0, "timed_out": False, "failures": []}
    if failure == "timeout":
        response["timed_out"] = True
    elif failure == "conflict":
        response["version_conflicts"] = 1
    elif failure == "partial":
        response["deleted"] = 1
    elif failure == "failed":
        response["failures"] = [{"reason": "unavailable"}]
    es.delete_by_query.return_value = response
    if failure is None:
        backend.delete(KEY)
    else:
        with pytest.raises(IndexUnavailable):
            backend.delete(KEY)
    request = es.delete_by_query.call_args.kwargs
    assert request["index"] == NAME and request["refresh"] is True
    filters = request["query"]["bool"]["filter"]
    assert {k: v for f in filters for k, v in f["term"].items()} == {
        "tenant_id": KEY.tenant_id,
        "trajectory_id": RUN,
        "revision": KEY.revision,
    }
