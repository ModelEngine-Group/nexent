# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Elasticsearch 8 projection of immutable, tenant-scoped trajectory step revisions."""

import json
import re
from collections.abc import Sequence
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from uuid import UUID

from elasticsearch import BadRequestError, Elasticsearch, NotFoundError

from .base import IndexUnavailable, StepDocument, StepFilter, StepKey

_INDEX = re.compile(r"nexent-trajectory-steps-[a-z0-9][a-z0-9_-]*")
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_MICROSECOND = timedelta(microseconds=1)
_BATCH_SIZE = 500
_TYPES = {
    **dict.fromkeys(("tenant_id", "trajectory_id", "revision", "step_id", "tool_name", "step_status"), "keyword"),
    **dict.fromkeys(("agent_id", "agent_version_no"), "integer"),
    **dict.fromkeys(("dispatched", "recovered", "same_target", "parameters_changed", "result_changed"), "boolean"),
    "started_us": "long",
}
_MAPPING = {
    "_meta": {"nexent_trajectory_steps": 1},
    "dynamic": "strict",
    "properties": {field: {"type": kind} for field, kind in _TYPES.items()},
}


@contextmanager
def _operation():
    try:
        yield
    except IndexUnavailable:
        raise
    except Exception:  # noqa: BLE001 - Transport failures and malformed responses can contain sensitive details.
        raise IndexUnavailable("Elasticsearch step index unavailable") from None


def _micros(value: datetime) -> int:
    # Preserve PostgreSQL's exact, half-open time interval, including dates before 1970.
    return (value - _EPOCH) // _MICROSECOND


def _document(key: StepKey, step: StepDocument) -> dict:
    return {
        "tenant_id": key.tenant_id,
        "trajectory_id": key.trajectory_id,
        "revision": key.revision,
        "step_id": step.step_id,
        "agent_id": step.agent_id,
        "agent_version_no": step.agent_version_no,
        "tool_name": step.tool_name,
        "started_us": _micros(step.started_at),
        "dispatched": step.dispatched,
        "step_status": step.step_status,
        "recovered": step.recovered,
        "same_target": step.same_target,
        "parameters_changed": step.parameters_changed,
        "result_changed": step.result_changed,
    }


def _query(tenant_id: str, filters: StepFilter) -> dict:
    terms = {"tenant_id": tenant_id, "agent_id": filters.agent_id, "tool_name": filters.tool_name}
    if filters.agent_version_no is not None:
        terms["agent_version_no"] = filters.agent_version_no
    clauses = [{"range": {"started_us": {"gte": _micros(filters.started_from), "lt": _micros(filters.started_to)}}}]
    if filters.behavior == "rejected":
        terms.update(step_status="rejected")
    elif filters.behavior == "failed":
        terms.update(dispatched=True)
        clauses.append({"terms": {"step_status": ["error", "failed"]}})
    elif filters.behavior == "recovered":
        terms.update(recovered=True)
    elif filters.behavior == "repeated":
        terms.update(dispatched=True, same_target=True, parameters_changed=False, result_changed=False)
    elif filters.behavior != "all":
        raise IndexUnavailable("Unknown step behavior")
    clauses.extend({"term": {field: value}} for field, value in terms.items())
    return {"bool": {"filter": clauses}}


class ElasticsearchStepIndex:
    """A candidate index only. Source permissions and final counts stay in PostgreSQL."""

    def __init__(self, client: Elasticsearch, index: str = "nexent-trajectory-steps-v1"):
        if not isinstance(index, str) or len(index) > 255 or not _INDEX.fullmatch(index):
            raise ValueError("Invalid Elasticsearch step index name")
        self._index = index
        self._client = client.options(request_timeout=5, max_retries=0, retry_on_timeout=False)

    def _physical_generation(self) -> str:
        response = self._client.indices.get(
            index=self._index,
            allow_no_indices=False,
            ignore_unavailable=False,
            expand_wildcards="none",
            master_timeout="3s",
        )
        if set(response) != {self._index}:
            raise IndexUnavailable("Expected one physical step index")
        metadata = response[self._index]
        settings = metadata["settings"]["index"]
        if (
            metadata.get("data_stream")
            or metadata["mappings"] != _MAPPING
            or any(settings.get(field, "_none") != "_none" for field in ("default_pipeline", "final_pipeline"))
            or not isinstance(settings["uuid"], str)
            or not settings["uuid"]
        ):
            raise IndexUnavailable("Incompatible Elasticsearch step index")
        return settings["uuid"]

    def generation(self, *, create: bool = False) -> str:
        """Initialize only when missing. Recheck the physical mapping after concurrent creation."""
        with _operation():
            try:
                return self._physical_generation()
            except NotFoundError as error:
                if not create or error.body["error"]["type"] != "index_not_found_exception":
                    raise
            try:
                created = self._client.indices.create(
                    index=self._index, mappings=_MAPPING, master_timeout="3s", timeout="3s"
                )
                if created["acknowledged"] is not True:
                    raise IndexUnavailable("Unacknowledged step index creation")
            except BadRequestError as error:
                if error.body["error"]["type"] != "resource_already_exists_exception":
                    raise
            return self._physical_generation()

    def upsert(self, key: StepKey, documents: Sequence[StepDocument]) -> None:
        if not documents:
            return
        with _operation():
            self._physical_generation()
            for start in range(0, len(documents), _BATCH_SIZE):
                batch = documents[start : start + _BATCH_SIZE]
                operations = []
                for step in batch:
                    identity = json.dumps([key.tenant_id, key.trajectory_id, key.revision, step.step_id])
                    action = {"_index": self._index, "_id": sha256(identity.encode()).hexdigest()}
                    operations.extend(({"index": action}, _document(key, step)))
                result = self._client.bulk(operations=operations, refresh=True, timeout="3s")
                if result["errors"] is not False or len(result["items"]) != len(batch):
                    raise IndexUnavailable("Incomplete Elasticsearch step batch")
                for entry in result["items"]:
                    item = entry["index"]
                    if not 200 <= item["status"] < 300 or item["_shards"]["failed"] != 0:
                        raise IndexUnavailable("Unacknowledged Elasticsearch step")

    def delete(self, key: StepKey) -> None:
        """A late removal of an old publication cannot delete a replacement revision."""
        with _operation():
            self._physical_generation()
            filters = [
                {"term": {"tenant_id": key.tenant_id}},
                {"term": {"trajectory_id": key.trajectory_id}},
                {"term": {"revision": key.revision}},
            ]
            result = self._client.delete_by_query(
                index=self._index,
                query={"bool": {"filter": filters}},
                refresh=True,
                conflicts="abort",
                timeout="3s",
                search_timeout="2s",
                allow_no_indices=False,
            )
            if (
                result["timed_out"] is not False
                or result["failures"] != []
                or result["version_conflicts"] != 0
                or result["total"] < 0
                or result["deleted"] != result["total"]
            ):
                raise IndexUnavailable("Incomplete Elasticsearch step deletion")

    def search(self, tenant_id: str, filters: StepFilter, *, limit: int) -> list[str]:
        """Use one key-ordered aggregation and reject incomplete or oversized candidate sets."""
        with _operation():
            self._physical_generation()
            # Key ordering avoids popularity-based sampling. The extra bucket detects overflow.
            result = self._client.search(
                index=self._index,
                size=0,
                query=_query(tenant_id, filters),
                aggs={"runs": {"terms": {"field": "trajectory_id", "size": limit + 1, "order": {"_key": "asc"}}}},
                allow_partial_search_results=False,
                allow_no_indices=False,
                timeout="2s",
            )
            shards = result["_shards"]
            runs = result["aggregations"]["runs"]
            if (
                result["timed_out"] is not False
                or result.get("terminated_early")
                or shards["failed"] != 0
                or shards["total"] <= 0
                or shards["successful"] != shards["total"]
                or runs["sum_other_doc_count"] != 0
                or runs["doc_count_error_upper_bound"] != 0
                or not isinstance(runs["buckets"], list)
                or len(runs["buckets"]) > limit
            ):
                raise IndexUnavailable("Incomplete Elasticsearch step search")
            return [str(UUID(bucket["key"])) for bucket in runs["buckets"]]

    def close(self) -> None:
        with _operation():
            self._client.close()
