# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Database layer of the batch member removal: one transaction, the selected memberships only."""
import importlib.machinery
import sys
import types
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

# Mock external dependencies before importing
sys.modules['psycopg2'] = MagicMock()
boto3_module = types.ModuleType("boto3")
boto3_module.client = MagicMock()
boto3_module.resource = MagicMock()
boto3_module.__spec__ = importlib.machinery.ModuleSpec("boto3", loader=None)
sys.modules['boto3'] = boto3_module

# Patch storage factory and MinIO config validation to avoid errors during initialization
storage_client_mock = MagicMock()
minio_client_mock = MagicMock()
patch('nexent.storage.storage_client_factory.create_storage_client_from_config',
      return_value=storage_client_mock).start()
patch('nexent.storage.minio_config.MinIOStorageConfig.validate',
      lambda self: None).start()
patch('infrastructure.object_storage.client.MinioClient',
      return_value=minio_client_mock).start()

from management.db.identity import group as group_db  # noqa: E402


class _Column:
    """Column proxy that reports a comparison or an IN list as plain values."""

    def __init__(self, name):
        self.name = name

    def __eq__(self, other):
        return ("eq", self.name, other)

    def __hash__(self):
        return hash(self.name)

    def in_(self, values):
        return ("in", self.name, list(values))


def _membership_update(updated):
    """Build one session.query() result whose filter chain ends in the membership UPDATE."""
    query = MagicMock(name="membership_query")
    filtered = query.filter.return_value
    filtered.filter.return_value = filtered
    filtered.update.return_value = updated
    return query


@pytest.fixture
def db(monkeypatch):
    """Replace the membership model with recording columns and give the module one session."""
    member_model = SimpleNamespace(
        group_id=_Column("group_id"), user_id=_Column("user_id"), delete_flag=_Column("delete_flag")
    )
    monkeypatch.setattr(group_db, "TenantGroupUser", member_model)
    session = MagicMock(name="session")
    owned = MagicMock(name="owned_session")
    owned.__enter__.return_value = session
    owned.__exit__.return_value = None
    requested_sessions = []

    def _get_db_session(db_session=None):
        requested_sessions.append(db_session)
        return owned if db_session is None else nullcontext(db_session)

    monkeypatch.setattr(group_db, "get_db_session", _get_db_session)
    return SimpleNamespace(session=session, requested_sessions=requested_sessions, model=member_model)


def test_selected_active_memberships_are_soft_deleted_in_one_transaction(db):
    """One UPDATE ends the memberships of the named users of the named group, and nothing else."""
    update = _membership_update(updated=2)
    db.session.query.side_effect = [update]

    removed = group_db.remove_users_from_group(7, ["u1", "u2"], updated_by="admin-a")

    assert removed == 2
    # The function owns the transaction: one session, no second one for a count or a lookup.
    assert db.requested_sessions == [None]
    db.session.query.assert_called_once_with(db.model)
    # The rows are selected by group, by exactly the requested users and by
    # being active. A member who is not named here is not matched, and neither
    # is a membership that was already ended by someone else.
    assert update.filter.call_args.args == (
        ("eq", "group_id", 7),
        ("in", "user_id", ["u1", "u2"]),
        ("eq", "delete_flag", "N"),
    )
    update.filter.return_value.update.assert_called_once_with(
        {"delete_flag": "Y", "updated_by": "admin-a"}, synchronize_session=False
    )


def test_only_the_delete_flag_is_written_without_an_operator(db):
    update = _membership_update(updated=1)
    db.session.query.side_effect = [update]

    assert group_db.remove_users_from_group(7, ["u1"]) == 1

    update.filter.return_value.update.assert_called_once_with(
        {"delete_flag": "Y"}, synchronize_session=False
    )


def test_a_selection_without_any_active_membership_reports_zero(db):
    """Nobody left to remove is an empty result, not an error."""
    db.session.query.side_effect = [_membership_update(updated=0)]

    assert group_db.remove_users_from_group(7, ["u9"], updated_by="admin-a") == 0


def test_nothing_is_opened_for_an_empty_selection(db):
    """A call without users has nothing to write and does not open a transaction."""

    assert group_db.remove_users_from_group(7, []) == 0

    assert db.requested_sessions == []
    db.session.query.assert_not_called()
