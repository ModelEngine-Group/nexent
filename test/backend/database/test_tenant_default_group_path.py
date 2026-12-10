# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""A tenant's default group is created with the canonical path of a top-level group."""

import importlib.machinery
import sys
import types
from contextlib import contextmanager, nullcontext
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

from contracts.constants.constants import DEFAULT_GROUP_ID, TENANT_ID, TENANT_NAME  # noqa: E402
from management.db.configuration import tenant as tenant_db  # noqa: E402
from management.db.identity import group as group_db  # noqa: E402

TENANT = "tenant-9"
# The sequence hands this ID to the first group a session inserts.
FIRST_GROUP_ID = 41


class _GroupRow:
    """TenantGroupInfo double. Its ID arrives with the first flush, as the sequence issues it.

    The class attributes stand in for the mapped columns, which add_group
    reads as expressions before the session filter ignores them.
    """

    tenant_id = MagicMock(name="TenantGroupInfo.tenant_id")
    group_name = MagicMock(name="TenantGroupInfo.group_name")
    parent_group_id = MagicMock(name="TenantGroupInfo.parent_group_id")
    delete_flag = MagicMock(name="TenantGroupInfo.delete_flag")

    def __init__(self, **columns):
        self.group_id = None
        self.parent_group_id = None
        self.group_path = None
        self.__dict__.update(columns)


class _ConfigRow:
    """TenantConfig double that keeps the columns it was created with.

    The class attributes stand in for the mapped columns, which the tenant
    count reads as expressions before the session filter ignores them.
    """

    config_key = MagicMock(name="TenantConfig.config_key")
    tenant_id = MagicMock(name="TenantConfig.tenant_id")
    delete_flag = MagicMock(name="TenantConfig.delete_flag")

    def __init__(self, **columns):
        self.__dict__.update(columns)


class _Session:
    """Session double: a flush assigns group IDs, and every lookup answers "nothing there"."""

    def __init__(self):
        self.rows = []
        self.next_group_id = FIRST_GROUP_ID
        self.execute = MagicMock(name="execute")
        self.query = MagicMock(name="query")
        # Every query(Model) answers the same chain: no row found, count zero.
        chain = self.query.return_value.filter.return_value
        chain.filter.return_value = chain
        chain.first.return_value = None
        chain.count.return_value = 0
        chain.distinct.return_value.count.return_value = 0

    def add(self, row):
        self.rows.append(row)

    def add_all(self, rows):
        self.rows.extend(rows)

    def flush(self):
        for row in self.rows:
            if isinstance(row, _GroupRow) and row.group_id is None:
                row.group_id = self.next_group_id
                self.next_group_id += 1

    @property
    def groups(self):
        return [row for row in self.rows if isinstance(row, _GroupRow)]

    @property
    def configs(self):
        return [row for row in self.rows if isinstance(row, _ConfigRow)]


@pytest.fixture
def db(monkeypatch):
    """Give the tenant and the group database modules one session and recording models."""
    session = _Session()

    @contextmanager
    def _owned_session():
        yield session

    monkeypatch.setattr(tenant_db, "get_db_session", _owned_session)
    monkeypatch.setattr(tenant_db, "TenantConfig", _ConfigRow)
    monkeypatch.setattr(tenant_db, "TenantGroupInfo", _GroupRow)
    monkeypatch.setattr(tenant_db, "get_config_snapshot", lambda: {"MAX_TENANT_COUNT": 5})
    # add_group borrows the same session instead of opening one of its own.
    monkeypatch.setattr(group_db, "get_db_session", lambda db_session=None: nullcontext(db_session))
    monkeypatch.setattr(group_db, "TenantGroupInfo", _GroupRow)
    monkeypatch.setattr(group_db, "get_config_snapshot", lambda: {"MAX_GROUPS_PER_TENANT": 100})
    return session


def test_default_group_is_created_with_the_path_of_a_top_level_group(db):
    """The default group is stored with the path built from its own ID.

    A group's path is what every subtree query selects by. Without it, the
    groups created below the default group skipped its ID, and neither a move
    nor a batch delete of the default group could find them.
    """
    group_id = tenant_db.create_tenant_with_default_group(TENANT, "Tenant 9", "admin-1")

    default_group = db.groups[0]
    assert group_id == default_group.group_id == FIRST_GROUP_ID
    assert default_group.group_path == f"/{FIRST_GROUP_ID}/"
    assert default_group.parent_group_id is None
    assert default_group.tenant_id == TENANT


def test_tenant_still_points_at_its_default_group(db):
    """Writing the path leaves the rest of the tenant creation as it was."""
    group_id = tenant_db.create_tenant_with_default_group(TENANT, "Tenant 9", "admin-1")

    configs = {row.config_key: row.config_value for row in db.configs}
    assert configs == {
        TENANT_ID: TENANT,
        TENANT_NAME: "Tenant 9",
        DEFAULT_GROUP_ID: str(group_id),
    }
    assert {row.created_by for row in db.rows} == {"admin-1"}


def test_default_group_gets_the_same_path_add_group_gives_a_top_level_group(db):
    """Both places that insert a group write the same path for a group without a parent.

    The default group is written by tenant creation and every other group by
    add_group. Two writers of one column can drift apart, so the two paths are
    compared here instead of trusting each to follow the same convention.
    """
    tenant_db.create_tenant_with_default_group(TENANT, "Tenant 9", "admin-1")
    default_group = db.groups[0]

    # Issue the same ID twice, so the two paths are comparable as they are.
    db.next_group_id = FIRST_GROUP_ID
    group_db.add_group(tenant_id=TENANT, group_name="Plain", created_by="admin-1", db_session=db)
    plain_group = db.groups[1]

    assert plain_group.group_id == default_group.group_id
    assert default_group.group_path == plain_group.group_path == f"/{FIRST_GROUP_ID}/"
