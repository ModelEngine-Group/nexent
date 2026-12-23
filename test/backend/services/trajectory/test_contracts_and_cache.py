# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Parameter boundaries, publication retention and bounded cache failures."""

from unittest.mock import MagicMock, Mock

import pytest
from contracts.system.trajectory import CleanupRequest, RecordsQuery
from ops.services.trajectory.archive import Archive, storage_error
from ops.services.trajectory.cache import ByteCache
from pydantic import ValidationError

from nexent.monitor.trajectory.io import (
    TrajectoryConflict,
    TrajectoryCorrupt,
)


@pytest.mark.parametrize(
    "params",
    [
        {"conversation_id": "01"},
        {"conversation_id": "2147483648"},
        {"agent_id": "-1"},
        {"page_size": 101},
        {"started_from": "2026-11-01T00:00:00"},
        {"started_from": "2026-11-02T00:00:00Z", "started_to": "2026-11-01T00:00:00Z"},
        {"sort_by": "secret"},
        {"unknown": "value"},
        {"view": "conversation", "status": ["invalid", "success"]},
        {"status": ["expired", "success"]},
        {"status": ["success", "not_captured"]},
        {"model": ["x" * 201, "valid"]},
        {"id_query": "x" * 201},
        {"conversation_query": "月" * 201},
    ],
)
def test_invalid_collection_parameters(params):
    with pytest.raises(ValidationError):
        RecordsQuery(**params)


def test_multiselect_values_are_validated_individually_and_deduplicated():
    filters = RecordsQuery(
        view="conversation", status=["error", "expired", "error"], model=["x,y", "model + /", "x,y"]
    ).filters
    assert filters["status"] == ["error", "expired"]
    assert filters["model"] == ["x,y", "model + /"]


def test_reply_selection_preserves_model_and_status_multiselect():
    filters = RecordsQuery(
        view="conversation", include_replies=True, agent_id="7", agent_version_no=0, has_comment=False,
        status=["error", "expired", "error"], model=["a,b", "c"],
    ).filters
    assert filters["status"] == ["error", "expired"]
    assert filters["model"] == ["a,b", "c"]
    assert filters["agent_version_no"] == 0
    assert filters["has_comment"] is False
    with pytest.raises(ValidationError):
        RecordsQuery(view="conversation", include_replies=True, agent_version_no=0, status=["success", "error"])


def test_conversation_search_is_optional_and_does_not_replace_id_filters():
    assert "conversation_query" not in RecordsQuery().filters
    filters = RecordsQuery(conversation_query="  对账  ", id_query="61", conversation_id="61").filters
    assert filters["conversation_query"] == "对账"
    assert filters["id_query"] == filters["conversation_id"] == "61"
    assert not RecordsQuery(conversation_query="   ").filters.get("conversation_query")


def test_utc_normalization_and_semantically_equal_time_boundaries():
    query = RecordsQuery(
        started_from="2026-11-01T08:00:00+08:00",
        started_to="2026-11-01T00:00:00Z",
        id_query=" A ",
    )
    assert query.started_from == query.started_to == "2026-11-01T00:00:00Z"
    assert query.filters["id_query"] == "a"


@pytest.mark.parametrize("view", ["conversation", "execution"])
def test_unarchived_filter_is_accepted_without_accepting_unknown_states(view):
    assert RecordsQuery(view=view, status="unarchived").filters["status"] == "unarchived"
    with pytest.raises(ValidationError):
        RecordsQuery(view=view, status="unarchive")


@pytest.mark.parametrize("value", [0, -1, True, 7.0, "7", 366])
def test_cleanup_requires_strict_integer_days(value):
    with pytest.raises(ValidationError):
        CleanupRequest(before_days=value)


@pytest.mark.parametrize("value", [1, 30, 31, 365])
def test_cleanup_days_boundaries(value):
    assert CleanupRequest(before_days=value).before_days == value


def test_cache_hard_byte_limit_lru_and_expiry(mocker):
    now = mocker.patch(
        "ops.services.trajectory.cache.time.monotonic", return_value=0
    )
    cache = ByteCache(max_bytes=10, ttl=10)
    assert not cache.put("large", object(), 11)
    assert cache.put("a", 1, 6) and cache.put("b", 2, 4)
    assert cache.get("a") == 1
    cache.put("c", 3, 4)
    assert cache.get("b") is None and cache.size == 10
    now.return_value = 10
    assert cache.get("a") is None and cache.size == 4


@pytest.mark.parametrize(
    "error,code,status",
    [
        (
            TrajectoryConflict(
                "Trajectory ownership differs from trusted capture identity"
            ),
            "trajectory_not_found",
            404,
        ),
        (
            TrajectoryConflict("Trajectory ownership lookup budget exhausted"),
            "lookup_unavailable",
            503,
        ),
        (TrajectoryCorrupt("private path"), "trajectory_corrupt", 503),
        (OSError("/private/path"), "storage_unavailable", 503),
    ],
)
def test_safe_storage_error_mapping(error, code, status):
    result = storage_error(error)
    assert result.code == code and result.status == status
    assert "/private/path" not in str(result)


def test_read_does_not_rewrite_archive_when_retention_setting_changes():
    store, directory = MagicMock(), MagicMock()
    store._session.return_value.__enter__ = Mock(return_value=directory)
    store._session.return_value.__exit__ = Mock(return_value=False)
    row = {"tenant_id": "t", "user_id": "u", "conversation_id": "1", "agent_id": "7"}
    meta = {
        "runs": [
            {
                "trajectory_id": "00000000-0000-0000-0000-000000000001",
                "finished_at": "2026-11-01T00:00:00Z",
                "expires_at": "2026-12-01T00:00:00Z",
            }
        ]
    }
    directory.read_json.return_value = meta
    archive = Archive(store)
    for days in (7, 30):
        store.retention_days = days
        manifest = archive.manifest(row)
        assert manifest["runs"][0]["expires_at"] == "2026-12-01T00:00:00Z"
    store._save_manifest.assert_not_called()


def test_fractional_second_range_compares_instants():
    with pytest.raises(ValidationError):
        RecordsQuery(
            started_from="2026-11-01T00:00:00.1Z", started_to="2026-11-01T00:00:00Z"
        )
    assert RecordsQuery(
        started_from="2026-11-01T00:00:00Z", started_to="2026-11-01T00:00:00.1Z"
    ).started_to.endswith("100000Z")


def test_read_configuration_is_independent_and_shared_per_process(
    tmp_path, monkeypatch
):
    from contracts.constants import environment
    from nexent.monitor.trajectory.store import TrajectoryFileStore
    from ops.services.trajectory import dependencies as runtime
    from ops.services.trajectory.primitives import QueryError

    from nexent.monitor.trajectory.store import TrajectoryFileStore

    monkeypatch.setattr(runtime, "_service", None)
    monkeypatch.setattr(environment, "TRAJECTORY_READ_ENABLED", False)
    with pytest.raises(QueryError, match="trajectory_read_disabled"):
        runtime.get_service()
    TrajectoryFileStore.provision(tmp_path)
    monkeypatch.setattr(environment, "ENABLE_TELEMETRY", False)
    monkeypatch.setattr(environment, "TRAJECTORY_READ_ENABLED", True)
    monkeypatch.setattr(environment, "TRAJECTORY_ROOT_DIR", str(tmp_path))
    import fakeredis
    from ops.services.trajectory import redis_cache

    server = fakeredis.FakeServer()
    monkeypatch.setattr(environment, "REDIS_BACKEND_URL", "redis://test/1")
    monkeypatch.setattr(redis_cache.Redis, "from_url", lambda *a, **kw: fakeredis.FakeRedis(server=server))
    service = runtime.get_service()
    assert service is runtime.get_service()
    assert service.max_bytes == environment.TRAJECTORY_QUERY_MAX_BYTES
    assert service.seconds == 30
    assert service.max_candidates == environment.TRAJECTORY_QUERY_MAX_CANDIDATES
    monkeypatch.setattr(runtime, "_service", None)
    fresh = runtime.get_service()
    assert fresh is not service
    reference = service.references.issue("snapshot", {"actor": "admin"})
    assert fresh.references.resolve(reference, "snapshot")["actor"] == "admin"
    runtime.reset_service()


@pytest.mark.parametrize(
    "availability", ["not_captured", "serialization_failed", "redacted"]
)
def test_missing_body_preserves_capture_availability(availability):
    from ops.services.trajectory.primitives import ReferenceStore
    from ops.services.trajectory.inspection import TrajectoryService

    service = TrajectoryService(Mock(), Mock(), ReferenceStore())
    body = service._body(
        None,
        None,
        None,
        None,
        {"_availability": {"reasoning": availability}},
        "reasoning",
        None,
        None,
        None,
    )
    assert body["availability"] == availability and body["text"] is None
    assert body["content_id"] is None and not body["complete"]
