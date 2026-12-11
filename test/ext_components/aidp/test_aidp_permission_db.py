# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Unit tests for ``aidp_permission_db`` CRUD functions.

These tests use a mocked SQLAlchemy ``Session`` rather than a real database
because CI does not provision PostgreSQL for unit tests and SQLite cannot
reproduce the production schema-prefixed table layout. We patch
``aidp_permission_db.get_db_session`` so the production code runs end-to-end
while the SQL it emits is intercepted by a MagicMock session.

The tests cover:
* Read helpers enforce ``tenant_id`` and ``delete_flag != 'Y'`` semantics.
* Active uniqueness on ``kb_id`` is reported via ``IntegrityError`` propagation.
* Soft delete sets ``delete_flag='Y'`` and ``resource_status='DELETE_PENDING'``.
* Group IDs are normalised into a JSONB-safe list of ints.
* A helper given ``db_session`` joins the caller's transaction and never
  commits, rolls back or closes that session.
"""
from __future__ import annotations

import contextlib
import os
import sys
from pathlib import Path
from types import ModuleType
from unittest.mock import MagicMock

import pytest

PROJECT_ROOT = str(Path(__file__).resolve().parents[3])
BACKEND_ROOT = str(Path(PROJECT_ROOT) / "backend")
if BACKEND_ROOT not in sys.path:
    sys.path.insert(0, BACKEND_ROOT)


# ---------------------------------------------------------------------------
# Stubs required to import backend modules without the SDK
# ---------------------------------------------------------------------------

if "nexent" not in sys.modules:
    nexent_pkg = ModuleType("nexent")
    nexent_pkg.__path__ = []
    sys.modules["nexent"] = nexent_pkg
    nexent_utils_pkg = ModuleType("nexent.utils")
    nexent_utils_pkg.__path__ = []
    sys.modules["nexent.utils"] = nexent_utils_pkg
    http_client_mod = ModuleType("nexent.utils.http_client_manager")
    http_client_mod.http_client_manager = MagicMock()
    sys.modules["nexent.utils.http_client_manager"] = http_client_mod
    nexent_storage_pkg = ModuleType("nexent.storage")
    nexent_storage_pkg.__path__ = []
    sys.modules["nexent.storage"] = nexent_storage_pkg
    storage_factory_mod = ModuleType("nexent.storage.storage_client_factory")
    storage_factory_mod.create_storage_client_from_config = MagicMock()

    class _MinIOStorageConfig:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    storage_factory_mod.MinIOStorageConfig = _MinIOStorageConfig
    sys.modules["nexent.storage.storage_client_factory"] = storage_factory_mod

for var in (
    "POSTGRES_HOST",
    "POSTGRES_USER",
    "POSTGRES_PASSWORD",
    "POSTGRES_DB",
    "POSTGRES_PORT",
    "NEXENT_POSTGRES_PASSWORD",
    "MINIO_ENDPOINT",
    "MINIO_ACCESS_KEY",
    "MINIO_SECRET_KEY",
    "MINIO_REGION",
    "MINIO_DEFAULT_BUCKET",
):
    os.environ.setdefault(var, "test")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


class _FakeSession:
    """Stand-in for a SQLAlchemy session.

    Captures statements, ``update()`` values, and ``add()`` records so tests
    can assert payload semantics without hitting a real database.
    """

    def __init__(self):
        self.added: list = []
        self.executed: list[tuple] = []
        self.execute_result = MagicMock()
        self.execute_result.rowcount = 1
        self.flush_raises: Exception | None = None
        self.committed = False
        self.rolled_back = False
        self.closed = False

    def add(self, record):
        # Assign a synthesised id so create_permission can return it.
        record.id = 99
        self.added.append(record)

    def execute(self, statement, params=None):  # noqa: ANN001
        # Capture the statement and parameter mapping for assertions.
        captured = (statement, params)
        self.executed.append(captured)
        # For update() statements we synthesise a result whose rowcount is
        # preset by the test fixture.
        return self.execute_result

    def flush(self):
        if self.flush_raises:
            raise self.flush_raises

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True

    def close(self):
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


@pytest.fixture
def fake_session(monkeypatch):
    """Provide a fresh fake session and patch ``get_db_session`` to use it."""
    import contextlib

    from backend.ext_components.aidp.database import aidp_permission_db as target_mod  # noqa: E402

    session = _FakeSession()

    @contextlib.contextmanager
    def _patched(_db_session=None):
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    monkeypatch.setattr(target_mod, "get_db_session", _patched)

    # ``infrastructure.rdb.orm.as_dict`` performs a non-trivial dispatch on ORM vs.
    # Row objects. Our fake session returns plain dicts, so replace it with a
    # simpler adapter for the duration of the test.
    def _passthrough_dict(obj):
        if isinstance(obj, dict):
            return obj
        if hasattr(obj, "_mapping"):
            return dict(obj._mapping)
        return obj

    monkeypatch.setattr(target_mod, "as_dict", _passthrough_dict)
    return session


@pytest.fixture
def aidp_permission_db():
    """Provide the production module under test."""
    from backend.ext_components.aidp.database import aidp_permission_db as mod  # noqa: E402
    return mod


# ---------------------------------------------------------------------------
# Read paths
# ---------------------------------------------------------------------------


def _row(payload: dict):
    """Return ``payload`` directly (as_dict adapter turns it into a dict)."""
    return payload


class TestReadHelpers:
    def test_list_builds_query_for_tenant(self, aidp_permission_db, fake_session):
        rows = [
            {
                "id": 1, "kb_id": "kb-1", "owner_user_id": "user-1",
                "tenant_id": "tenant-a", "ingroup_permission": "READ_ONLY",
                "group_ids": [], "resource_status": "ACTIVE",
                "delete_flag": "N",
            }
        ]
        fake_session.execute_result.scalars.return_value.all.return_value = [
            _row(r) for r in rows
        ]

        result = aidp_permission_db.list_permissions_by_tenant("tenant-a", page=2, page_size=5)

        assert result[0]["kb_id"] == "kb-1"
        assert result[0]["tenant_id"] == "tenant-a"
        # ``execute`` was invoked once for the SELECT.
        assert len(fake_session.executed) == 1
        assert fake_session.committed

    def test_count_returns_scalar(self, aidp_permission_db, fake_session):
        fake_session.execute_result.scalar_one.return_value = 3

        assert aidp_permission_db.count_permissions_by_tenant("tenant-a") == 3

    def test_get_permission_by_kb_id_returns_dict(self, aidp_permission_db, fake_session):
        payload = {
            "id": 1, "kb_id": "kb-1", "owner_user_id": "user-1",
            "tenant_id": "tenant-a", "ingroup_permission": "EDIT",
            "group_ids": [1, 2], "resource_status": "ACTIVE",
            "delete_flag": "N",
        }
        fake_session.execute_result.one_or_none.return_value = (_row(payload), "owner@example.test")

        result = aidp_permission_db.get_permission_by_kb_id("kb-1", "tenant-a")
        assert result["kb_id"] == "kb-1"
        assert result["ingroup_permission"] == "EDIT"
        assert result["group_ids"] == [1, 2]
        assert result["creator_name"] == "owner@example.test"

    def test_get_permission_by_kb_id_missing_returns_none(self, aidp_permission_db, fake_session):
        fake_session.execute_result.one_or_none.return_value = None

        assert aidp_permission_db.get_permission_by_kb_id("kb-missing", "tenant-a") is None

    def test_read_helpers_reject_empty_arguments(self, aidp_permission_db, fake_session):
        with pytest.raises(ValueError):
            aidp_permission_db.list_permissions_by_tenant("")
        with pytest.raises(ValueError):
            aidp_permission_db.count_permissions_by_tenant("")
        with pytest.raises(ValueError):
            aidp_permission_db.get_permission_by_kb_id("", "")
        # No SQL should have been issued for invalid arguments.
        assert fake_session.executed == []


# ---------------------------------------------------------------------------
# Write paths
# ---------------------------------------------------------------------------


class TestWriteHelpers:
    def test_create_permission_inserts_normalized_payload(self, aidp_permission_db, fake_session):
        new_id = aidp_permission_db.create_permission(
            kb_id="kb-1",
            owner_user_id="user-1",
            tenant_id="tenant-a",
            ingroup_permission="EDIT",
            group_ids=[1, "2", 3],
            resource_status="CREATING",
            created_by="user-1",
        )

        assert new_id == 99
        record = fake_session.added[0]
        assert record.kb_id == "kb-1"
        assert record.owner_user_id == "user-1"
        assert record.tenant_id == "tenant-a"
        assert record.ingroup_permission == "EDIT"
        assert record.resource_status == "CREATING"
        # group_ids are normalised to ints.
        assert record.group_ids == [1, 2, 3]
        assert record.delete_flag == "N"
        assert record.created_by == "user-1"
        assert record.updated_by == "user-1"
        assert fake_session.committed

    def test_create_permission_propagates_integrity_error(self, aidp_permission_db, fake_session):
        from sqlalchemy.exc import IntegrityError

        fake_session.flush_raises = IntegrityError("INSERT", {}, Exception("dup"))

        with pytest.raises(IntegrityError):
            aidp_permission_db.create_permission(
                kb_id="kb-1", owner_user_id="user-1", tenant_id="tenant-a"
            )

    def test_update_permission_applies_changes(self, aidp_permission_db, fake_session):
        fake_session.execute_result.rowcount = 1

        ok = aidp_permission_db.update_permission(
            kb_id="kb-1",
            tenant_id="tenant-a",
            ingroup_permission="PRIVATE",
            group_ids=[],
            updated_by="user-2",
        )

        assert ok is True
        # The update() statement should have been executed with the values.
        assert fake_session.executed
        assert fake_session.committed

    def test_update_permission_no_op_returns_true(self, aidp_permission_db, fake_session):
        ok = aidp_permission_db.update_permission(
            kb_id="kb-1", tenant_id="tenant-a"
        )
        assert ok is True
        # No SQL was issued because the values dict is empty.
        assert fake_session.executed == []

    def test_update_permission_reports_missing_row(self, aidp_permission_db, fake_session):
        fake_session.execute_result.rowcount = 0

        ok = aidp_permission_db.update_permission(
            kb_id="kb-missing", tenant_id="tenant-a", ingroup_permission="EDIT"
        )

        assert ok is False

    def test_soft_delete_permission_marks_pending(self, aidp_permission_db, fake_session):
        fake_session.execute_result.rowcount = 1

        ok = aidp_permission_db.soft_delete_permission(
            kb_id="kb-1", tenant_id="tenant-a", updated_by="user-2"
        )

        assert ok is True
        # Inspect the executed statement's values for the soft-delete payload.
        statement, _params = fake_session.executed[0]
        values = statement.compile().params
        assert values["delete_flag"] == "Y"
        assert values["resource_status"] == "DELETE_PENDING"
        assert values["updated_by"] == "user-2"

    def test_update_resource_status(self, aidp_permission_db, fake_session):
        fake_session.execute_result.rowcount = 1

        ok = aidp_permission_db.update_resource_status(
            kb_id="kb-1",
            tenant_id="tenant-a",
            status="UNAVAILABLE",
            updated_by="user-2",
        )

        assert ok is True
        statement, _params = fake_session.executed[0]
        values = statement.compile().params
        assert values["resource_status"] == "UNAVAILABLE"
        assert values["updated_by"] == "user-2"

    def test_update_resource_status_requires_arguments(self, aidp_permission_db, fake_session):
        with pytest.raises(ValueError):
            aidp_permission_db.update_resource_status(
                kb_id="", tenant_id="tenant-a", status="ACTIVE"
            )
        with pytest.raises(ValueError):
            aidp_permission_db.update_resource_status(
                kb_id="kb-1", tenant_id="tenant-a", status=""
            )


# ---------------------------------------------------------------------------
# Caller-owned sessions
# ---------------------------------------------------------------------------


class TestCallerOwnedSession:
    """A helper given ``db_session`` joins the caller's transaction."""

    @pytest.fixture
    def caller_session(self, monkeypatch, aidp_permission_db):
        session = _FakeSession()
        session.execute_result.rowcount = 1

        @contextlib.contextmanager
        def passthrough(db_session=None):
            # Fail when a helper opens its own session although the caller passed one.
            assert db_session is session
            yield session

        monkeypatch.setattr(aidp_permission_db, "get_db_session", passthrough)
        return session

    def test_write_helpers_leave_the_commit_to_the_caller(self, aidp_permission_db, caller_session):
        aidp_permission_db.create_permission(
            kb_id="kb-1", owner_user_id="user-1", tenant_id="tenant-a", db_session=caller_session,
        )
        assert aidp_permission_db.update_permission(
            kb_id="kb-1", tenant_id="tenant-a", updated_by="user-2", db_session=caller_session,
        ) is True
        assert aidp_permission_db.soft_delete_permission(
            kb_id="kb-1", tenant_id="tenant-a", db_session=caller_session,
        ) is True
        assert aidp_permission_db.update_resource_status(
            kb_id="kb-1", tenant_id="tenant-a", status="UNAVAILABLE", db_session=caller_session,
        ) is True

        assert len(caller_session.added) == 1
        assert len(caller_session.executed) == 3
        assert not (caller_session.committed or caller_session.rolled_back or caller_session.closed)

    def test_a_failed_insert_leaves_the_rollback_to_the_caller(self, aidp_permission_db, caller_session):
        from sqlalchemy.exc import IntegrityError

        caller_session.flush_raises = IntegrityError("INSERT", {}, Exception("dup"))

        with pytest.raises(IntegrityError):
            aidp_permission_db.create_permission(
                kb_id="kb-1", owner_user_id="user-1", tenant_id="tenant-a", db_session=caller_session,
            )

        assert not (caller_session.committed or caller_session.rolled_back or caller_session.closed)

    def test_owned_session_is_still_committed_by_the_session_scope(self, aidp_permission_db, fake_session):
        assert aidp_permission_db.update_permission(kb_id="kb-1", tenant_id="tenant-a", updated_by="user-2") is True

        assert fake_session.committed


# ---------------------------------------------------------------------------
# Normalisation
# ---------------------------------------------------------------------------


class TestGroupIdNormalization:
    @pytest.mark.parametrize(
        "raw,expected",
        [
            (None, []),
            ("", []),
            ("1,2,3", [1, 2, 3]),
            (" 4 , 5 ", [4, 5]),
            ([1, 2, 3], [1, 2, 3]),
            (["7", "8"], [7, 8]),
        ],
    )
    def test_normalize_group_ids(self, aidp_permission_db, raw, expected):
        assert aidp_permission_db._normalize_group_ids(raw) == expected

    def test_normalize_group_ids_rejects_non_integer(self, aidp_permission_db):
        with pytest.raises(ValueError):
            aidp_permission_db._normalize_group_ids([1, "abc"])


# ---------------------------------------------------------------------------
# list_all_permissions_by_tenant tests (lines 95-105)
# ---------------------------------------------------------------------------


class TestListAllPermissionsByTenant:
    def test_returns_all_active_rows_without_pagination(self, aidp_permission_db, fake_session):
        rows = [
            {"id": 1, "kb_id": "kb-1", "tenant_id": "tenant-a", "delete_flag": "N"},
            {"id": 2, "kb_id": "kb-2", "tenant_id": "tenant-a", "delete_flag": "N"},
        ]
        fake_session.execute_result.all.return_value = [
            (_row(rows[0]), "owner@example.test"), (_row(rows[1]), None),
        ]

        result = aidp_permission_db.list_all_permissions_by_tenant("tenant-a")

        assert len(result) == 2
        assert result[0]["kb_id"] == "kb-1"
        assert result[1]["kb_id"] == "kb-2"
        assert result[0]["creator_name"] == "owner@example.test"
        assert result[1]["creator_name"] is None
        assert len(fake_session.executed) == 1
        sql = str(fake_session.executed[0][0])
        assert "LEFT OUTER JOIN" in sql
        assert "user_tenant_t.user_id = nexent.aidp_kb_permission_t.owner_user_id" in sql
        assert "user_tenant_t.tenant_id = nexent.aidp_kb_permission_t.tenant_id" in sql
        assert "user_tenant_t.delete_flag" in sql
        assert "LIMIT" not in sql

    def test_rejects_empty_tenant_id(self, aidp_permission_db, fake_session):
        with pytest.raises(ValueError):
            aidp_permission_db.list_all_permissions_by_tenant("")
        assert fake_session.executed == []


# ---------------------------------------------------------------------------
# Argument validation gaps (lines 169, 215, 260)
# ---------------------------------------------------------------------------


class TestArgumentValidation:
    def test_create_permission_requires_all_three_ids(self, aidp_permission_db, fake_session):
        with pytest.raises(ValueError, match="kb_id, owner_user_id and tenant_id"):
            aidp_permission_db.create_permission(
                kb_id="", owner_user_id="u", tenant_id="t"
            )
        with pytest.raises(ValueError, match="kb_id, owner_user_id and tenant_id"):
            aidp_permission_db.create_permission(
                kb_id="kb", owner_user_id="", tenant_id="t"
            )
        with pytest.raises(ValueError, match="kb_id, owner_user_id and tenant_id"):
            aidp_permission_db.create_permission(
                kb_id="kb", owner_user_id="u", tenant_id=""
            )
        assert fake_session.executed == []

    def test_update_permission_requires_kb_and_tenant(self, aidp_permission_db, fake_session):
        with pytest.raises(ValueError, match="kb_id and tenant_id"):
            aidp_permission_db.update_permission(kb_id="", tenant_id="t")
        with pytest.raises(ValueError, match="kb_id and tenant_id"):
            aidp_permission_db.update_permission(kb_id="kb", tenant_id="")
        assert fake_session.executed == []

    def test_soft_delete_permission_requires_kb_and_tenant(self, aidp_permission_db, fake_session):
        with pytest.raises(ValueError, match="kb_id and tenant_id"):
            aidp_permission_db.soft_delete_permission(kb_id="", tenant_id="t")
        with pytest.raises(ValueError, match="kb_id and tenant_id"):
            aidp_permission_db.soft_delete_permission(kb_id="kb", tenant_id="")
        assert fake_session.executed == []

    def test_update_permission_rowcount_zero_returns_false(self, aidp_permission_db, fake_session):
        """When no active row matches, rowcount=0 and function returns False."""
        fake_session.execute_result.rowcount = 0
        ok = aidp_permission_db.update_permission(
            kb_id="kb-1", tenant_id="tenant-a", ingroup_permission="EDIT",
        )
        assert ok is False


# ---------------------------------------------------------------------------
# list_kds_name_to_id_map (lines 108-126)
# ---------------------------------------------------------------------------


class TestListKdsNameToIdMap:
    def test_returns_mapping_for_active_rows_for_tenant(self, aidp_permission_db, fake_session):
        """Rows with non-empty kds_name are returned as {kds_name: kb_id}."""
        from collections import namedtuple
        Row = namedtuple("Row", ["kds_name", "kb_id"])
        fake_session.execute_result.all.return_value = [
            Row(kds_name="KB Alpha", kb_id="kb-1"),
            Row(kds_name="KB Beta", kb_id="kb-2"),
        ]

        result = aidp_permission_db.list_kds_name_to_id_map("tenant-a")

        assert result == {"KB Alpha": "kb-1", "KB Beta": "kb-2"}
        assert len(fake_session.executed) == 1

    def test_skips_rows_with_empty_or_null_kds_name(self, aidp_permission_db, fake_session):
        """Rows with empty string or None kds_name are excluded from the map."""
        from collections import namedtuple
        Row = namedtuple("Row", ["kds_name", "kb_id"])
        fake_session.execute_result.all.return_value = [
            Row(kds_name="KB Alpha", kb_id="kb-1"),
            Row(kds_name="", kb_id="kb-2"),
            Row(kds_name=None, kb_id="kb-3"),
        ]

        result = aidp_permission_db.list_kds_name_to_id_map("tenant-a")

        assert result == {"KB Alpha": "kb-1"}

    def test_rejects_empty_tenant_id(self, aidp_permission_db, fake_session):
        """Empty tenant_id raises ValueError without issuing SQL."""
        with pytest.raises(ValueError, match="tenant_id is required"):
            aidp_permission_db.list_kds_name_to_id_map("")
        assert fake_session.executed == []

    def test_no_active_rows_returns_empty(self, aidp_permission_db, fake_session):
        """When no active rows match, returns empty dict."""
        fake_session.execute_result.all.return_value = []

        result = aidp_permission_db.list_kds_name_to_id_map("tenant-a")

        assert result == {}


# ---------------------------------------------------------------------------
# kds_name parameter in create/update permission (lines 173-269)
# ---------------------------------------------------------------------------


class TestKdsNameWriteHelpers:
    def test_create_permission_persists_kds_name(self, aidp_permission_db, fake_session):
        """Pass kds_name explicitly and verify it appears in the inserted record."""
        aidp_permission_db.create_permission(
            kb_id="kb-1",
            kds_name="My Knowledge Base",
            owner_user_id="user-1",
            tenant_id="tenant-a",
        )

        record = fake_session.added[0]
        assert record.kds_name == "My Knowledge Base"

    def test_create_permission_defaults_kds_name_to_empty_when_not_given(self, aidp_permission_db, fake_session):
        """When kds_name is not passed (None), payload uses empty string."""
        aidp_permission_db.create_permission(
            kb_id="kb-1",
            owner_user_id="user-1",
            tenant_id="tenant-a",
        )

        record = fake_session.added[0]
        assert record.kds_name == ""

    def test_update_permission_applies_kds_name(self, aidp_permission_db, fake_session):
        """Pass kds_name and verify update statement includes it."""
        fake_session.execute_result.rowcount = 1

        aidp_permission_db.update_permission(
            kb_id="kb-1",
            tenant_id="tenant-a",
            kds_name="New Name",
        )

        assert fake_session.executed
        statement, _params = fake_session.executed[0]
        values = statement.compile().params
        assert values["kds_name"] == "New Name"

    def test_update_permission_no_op_when_kds_name_none(self, aidp_permission_db, fake_session):
        """kds_name=None does not add kds_name to update values; other fields can still update."""
        fake_session.execute_result.rowcount = 1

        aidp_permission_db.update_permission(
            kb_id="kb-1",
            tenant_id="tenant-a",
            ingroup_permission="EDIT",
        )

        assert fake_session.executed
        statement, _params = fake_session.executed[0]
        values = statement.compile().params
        assert "kds_name" not in values
        assert values["ingroup_permission"] == "EDIT"
