# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
from test.common.contract_stubs import install_shared_contract_stub
from test.common.contract_stubs import install_business_constant_stubs
import sys
import os
import types
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../.."))

import pytest
from unittest.mock import MagicMock

# First mock the consts package to avoid ModuleNotFoundError.
# ``consts`` must be a real package-like module (i.e. carry ``__path__``) so
# that child imports such as ``from contracts.errors.exceptions import ...`` resolve
# through sys.modules instead of failing with "not a package". ``const``
# stays a MagicMock so tests can attach whatever constants they need.
from types import ModuleType

consts_mock = ModuleType("consts")
consts_mock.__path__ = []
consts_mock.const = MagicMock()
# Set required constants in contracts.constants.environment
consts_mock.const.MINIO_ENDPOINT = "http://localhost:9000"
consts_mock.const.MINIO_ACCESS_KEY = "test_access_key"
consts_mock.const.MINIO_SECRET_KEY = "test_secret_key"
consts_mock.const.MINIO_REGION = "us-east-1"
consts_mock.const.MINIO_DEFAULT_BUCKET = "test-bucket"
consts_mock.const.POSTGRES_HOST = "localhost"
consts_mock.const.POSTGRES_USER = "test_user"
consts_mock.const.NEXENT_POSTGRES_PASSWORD = "test_password"
consts_mock.const.POSTGRES_DB = "test_db"
consts_mock.const.POSTGRES_PORT = 5432
consts_mock.const.DEFAULT_TENANT_ID = "default_tenant"
consts_mock.const.TENANT_ID = "tenant_id"

# Provide the exceptions submodule used by tenant_config_db at import time.
consts_exceptions_mock = ModuleType("contracts.errors.exceptions")


class TenantResourceLimitError(Exception):
    pass


consts_exceptions_mock.TenantResourceLimitError = TenantResourceLimitError

# Add the mocked consts module to sys.modules
sys.modules['consts'] = consts_mock
sys.modules['contracts.constants.environment'] = consts_mock.const
install_business_constant_stubs(consts_mock.const)
install_shared_contract_stub(consts_exceptions_mock, 'exceptions')

exceptions_mock = types.ModuleType("contracts.errors.exceptions")


class MockTenantResourceLimitError(Exception):
    pass


exceptions_mock.TenantResourceLimitError = MockTenantResourceLimitError
install_shared_contract_stub(exceptions_mock, 'exceptions')

# Mock utils module
utils_mock = MagicMock()
utils_mock.auth_utils = MagicMock()
utils_mock.auth_utils.get_current_user_id_from_token = MagicMock(return_value="test_user_id")

# Add the mocked utils module to sys.modules
sys.modules['utils'] = utils_mock
sys.modules['management.services.permission.identity.session'] = utils_mock.auth_utils

# Mock the entire client module
client_mock = MagicMock()
client_mock.MinioClient = MagicMock()
client_mock.PostgresClient = MagicMock()
client_mock.db_client = MagicMock()
client_mock.get_db_session = MagicMock()
client_mock.as_dict = MagicMock()
client_mock.filter_property = MagicMock()

# Add the mocked client module to sys.modules
sys.modules['infrastructure.rdb.client'] = client_mock
sys.modules["infrastructure.object_storage.client"] = sys.modules["infrastructure.rdb.client"]
from test.common.database_stubs import install_serialization_stub
install_serialization_stub(sys.modules["infrastructure.rdb.client"])
from test.common.database_stubs import install_serialization_stub
install_serialization_stub(sys.modules["infrastructure.rdb.client"])
sys.modules['infrastructure.rdb.client'] = client_mock
sys.modules["infrastructure.object_storage.client"] = sys.modules["infrastructure.rdb.client"]
from test.common.database_stubs import install_serialization_stub
install_serialization_stub(sys.modules["infrastructure.rdb.client"])

# Mock db_models module
db_models_mock = MagicMock()
db_models_mock.TenantConfig = MagicMock()

class MockTenantConfig:
    def __init__(self, **kwargs):
        self.tenant_config_id = kwargs.get('tenant_config_id', 1)
        self.tenant_id = kwargs.get('tenant_id', 'test_tenant')
        self.user_id = kwargs.get('user_id', 'test_user')
        self.config_key = kwargs.get('config_key', 'test_key')
        self.config_value = kwargs.get('config_value', 'test_value')
        self.created_by = kwargs.get('created_by', 'test_user')
        self.updated_by = kwargs.get('updated_by', 'test_user')
        self.delete_flag = kwargs.get('delete_flag', 'N')
        self.create_time = kwargs.get('create_time', '2024-01-01 00:00:00')
        self.update_time = kwargs.get('update_time', '2024-01-01 00:00:00')

# Add the mocked db_models module to sys.modules
sys.modules['management.db.models'] = db_models_mock
sys.modules['management.db.models'] = db_models_mock

# Mock sqlalchemy module
sqlalchemy_mock = MagicMock()
sqlalchemy_mock.exc = MagicMock()

class MockSQLAlchemyError(Exception):
    pass

sqlalchemy_mock.exc.SQLAlchemyError = MockSQLAlchemyError

# Add the mocked sqlalchemy module to sys.modules
sys.modules['sqlalchemy'] = sqlalchemy_mock
sys.modules['sqlalchemy.exc'] = sqlalchemy_mock.exc

# Mock the group database module for the import below. Tenant creation hands
# its default group to add_group, and importing the real module needs the
# SQLAlchemy dialects that were just replaced by a mock.
group_db_mock = MagicMock()
group_db_mock.add_group = MagicMock(name="add_group")
_real_group_db_module = sys.modules.get("management.db.identity.group")
sys.modules["management.db.identity.group"] = group_db_mock

# Now we can safely import the module under test
from management.db.configuration.tenant import get_all_configs_by_tenant_id, get_configs_by_tenant_id_and_keys, get_tenant_config_info, get_single_config_info, insert_config, delete_config_by_tenant_config_id, delete_config, update_config_by_tenant_config_id, update_config_by_tenant_config_id_and_data, get_all_tenant_ids, create_tenant_with_default_group, tenant_exists, get_existing_tenant_ids

# The double is meant for the module under test only. Give the entry back so
# that files collected later still import the real group database module.
if _real_group_db_module is None:
    sys.modules.pop("management.db.identity.group", None)
else:
    sys.modules["management.db.identity.group"] = _real_group_db_module


def test_get_existing_tenant_ids_returns_live_identity_rows(monkeypatch, mock_session):
    """One batched query answers existence for the whole id list."""
    session, query = mock_session

    mock_distinct = MagicMock()
    mock_distinct.all.return_value = [("tenant1",), ("tenant2",)]
    mock_filter = MagicMock()
    mock_filter.distinct.return_value = mock_distinct
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.configuration.tenant.get_db_session", lambda: mock_ctx)

    result = get_existing_tenant_ids(["tenant1", "ghost", "tenant2"])

    assert result == ["tenant1", "tenant2"]
    query.filter.assert_called_once()


def test_get_existing_tenant_ids_empty_list_skips_session(monkeypatch):
    """An empty id list must not open a database session."""
    get_db_session = MagicMock()
    monkeypatch.setattr("management.db.configuration.tenant.get_db_session", get_db_session)

    assert get_existing_tenant_ids([]) == []
    get_db_session.assert_not_called()


def test_get_configs_by_tenant_id_and_keys_success(monkeypatch, mock_session):
    """Return only active configuration values for the requested keys."""
    session, query = mock_session
    mock_config = MockTenantConfig(
        config_key="PERSONAL_KB_QUOTA_user-1",
        config_value="1024",
    )
    mock_filter = MagicMock()
    mock_filter.all.return_value = [mock_config]
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.configuration.tenant.get_db_session", lambda: mock_ctx)

    result = get_configs_by_tenant_id_and_keys(
        "test_tenant",
        ["PERSONAL_KB_QUOTA_DEFAULT", "PERSONAL_KB_QUOTA_user-1"],
    )

    assert result == {"PERSONAL_KB_QUOTA_user-1": "1024"}


def test_get_configs_by_tenant_id_and_keys_empty_keys(monkeypatch):
    """Avoid opening a database session when no keys are requested."""
    get_db_session = MagicMock()
    monkeypatch.setattr("management.db.configuration.tenant.get_db_session", get_db_session)

    assert get_configs_by_tenant_id_and_keys("test_tenant", []) == {}
    get_db_session.assert_not_called()


@pytest.fixture
def mock_session():
    """Create mock database session"""
    mock_session = MagicMock()
    mock_query = MagicMock()
    mock_session.query.return_value = mock_query
    return mock_session, mock_query


def _system_config_snapshot(**changes):
    from test.backend.configuration.helpers import system_config_snapshot

    return system_config_snapshot(**changes)


@pytest.fixture(autouse=True)
def _default_system_configuration(monkeypatch):
    monkeypatch.setattr(
        "management.db.configuration.tenant.get_config_snapshot",
        _system_config_snapshot,
    )


def test_get_all_configs_by_tenant_id_success(monkeypatch, mock_session):
    """Test successfully retrieving all configs for a tenant"""
    session, query = mock_session

    mock_config1 = MockTenantConfig(
        tenant_config_id=1,
        config_key="key1",
        config_value="value1",
        update_time="2024-01-01 10:00:00"
    )
    mock_config2 = MockTenantConfig(
        tenant_config_id=2,
        config_key="key2",
        config_value="value2",
        update_time="2024-01-01 11:00:00"
    )

    mock_filter = MagicMock()
    mock_filter.all.return_value = [mock_config1, mock_config2]
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.configuration.tenant.get_db_session", lambda: mock_ctx)

    result = get_all_configs_by_tenant_id("test_tenant")

    assert len(result) == 2
    assert result[0]["config_key"] == "key1"
    assert result[0]["config_value"] == "value1"
    assert result[1]["config_key"] == "key2"
    assert result[1]["config_value"] == "value2"


def test_get_all_configs_by_tenant_id_empty(monkeypatch, mock_session):
    """Test retrieving configs when none exist"""
    session, query = mock_session

    mock_filter = MagicMock()
    mock_filter.all.return_value = []
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.configuration.tenant.get_db_session", lambda: mock_ctx)

    result = get_all_configs_by_tenant_id("test_tenant")

    assert result == []


def test_get_tenant_config_info_success(monkeypatch, mock_session):
    """Test successfully retrieving tenant config info for user and key"""
    session, query = mock_session

    mock_config = MockTenantConfig(
        config_value="test_value",
        tenant_config_id=123
    )

    mock_filter = MagicMock()
    mock_filter.all.return_value = [mock_config]
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.configuration.tenant.get_db_session", lambda: mock_ctx)

    result = get_tenant_config_info("test_tenant", "test_user", "test_key")

    assert len(result) == 1
    assert result[0]["config_value"] == "test_value"
    assert result[0]["tenant_config_id"] == 123


def test_get_tenant_config_info_not_found(monkeypatch, mock_session):
    """Test retrieving tenant config info when not found"""
    session, query = mock_session

    mock_filter = MagicMock()
    mock_filter.all.return_value = []
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.configuration.tenant.get_db_session", lambda: mock_ctx)

    result = get_tenant_config_info("test_tenant", "test_user", "test_key")

    assert result == []


def test_get_single_config_info_success(monkeypatch, mock_session):
    """Test successfully retrieving single config info"""
    session, query = mock_session

    mock_config = MockTenantConfig(
        config_value="single_value",
        tenant_config_id=456
    )

    mock_filter = MagicMock()
    mock_filter.first.return_value = mock_config
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.configuration.tenant.get_db_session", lambda: mock_ctx)

    result = get_single_config_info("test_tenant", "test_key")

    assert result["config_value"] == "single_value"
    assert result["tenant_config_id"] == 456


def test_get_single_config_info_not_found(monkeypatch, mock_session):
    """Test retrieving single config info when not found"""
    session, query = mock_session

    mock_filter = MagicMock()
    mock_filter.first.return_value = None
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.configuration.tenant.get_db_session", lambda: mock_ctx)

    result = get_single_config_info("test_tenant", "test_key")

    assert result == {}


def test_tenant_exists_true_when_identity_row_present(monkeypatch, mock_session):
    """A live TENANT_ID identity row marks the tenant as existing."""
    session, query = mock_session

    mock_filter = MagicMock()
    mock_filter.first.return_value = MockTenantConfig(
        tenant_id="test_tenant",
        config_key="TENANT_ID",
        config_value="test_tenant",
    )
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.configuration.tenant.get_db_session", lambda: mock_ctx)

    assert tenant_exists("test_tenant") is True


def test_tenant_exists_false_when_identity_row_missing(monkeypatch, mock_session):
    """A soft-deleted or absent identity row means the tenant does not exist."""
    session, query = mock_session

    mock_filter = MagicMock()
    mock_filter.first.return_value = None
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.configuration.tenant.get_db_session", lambda: mock_ctx)

    assert tenant_exists("ghost_tenant") is False


def test_insert_config_success(monkeypatch, mock_session):
    """Test successfully inserting config"""
    session, _ = mock_session
    session.add = MagicMock()
    session.commit = MagicMock()

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.configuration.tenant.get_db_session", lambda: mock_ctx)

    insert_data = {
        "tenant_id": "test_tenant",
        "user_id": "test_user",
        "config_key": "test_key",
        "config_value": "test_value"
    }

    result = insert_config(insert_data)

    assert result is True
    session.add.assert_called_once()
    session.commit.assert_called_once()


def test_insert_config_failure(monkeypatch, mock_session):
    """Test inserting config with database error"""
    session, _ = mock_session
    session.add = MagicMock()
    session.commit = MagicMock(side_effect=MockSQLAlchemyError("Insert failed"))
    session.rollback = MagicMock()

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.configuration.tenant.get_db_session", lambda: mock_ctx)

    insert_data = {
        "tenant_id": "test_tenant",
        "user_id": "test_user",
        "config_key": "test_key",
        "config_value": "test_value"
    }

    result = insert_config(insert_data)

    assert result is False
    session.rollback.assert_called_once()


def test_delete_config_by_tenant_config_id_success(monkeypatch, mock_session):
    """Test successfully deleting config by tenant config ID"""
    session, query = mock_session

    mock_update = MagicMock()
    mock_update.return_value = 1  # 1 row affected
    mock_filter = MagicMock()
    mock_filter.update = mock_update
    query.filter.return_value = mock_filter

    session.commit = MagicMock()

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.configuration.tenant.get_db_session", lambda: mock_ctx)

    result = delete_config_by_tenant_config_id(123)

    assert result is True
    session.commit.assert_called_once()


def test_delete_config_by_tenant_config_id_failure(monkeypatch, mock_session):
    """Test deleting config by tenant config ID with database error"""
    session, query = mock_session

    mock_filter = MagicMock()
    mock_filter.update = MagicMock(side_effect=MockSQLAlchemyError("Delete failed"))
    query.filter.return_value = mock_filter

    session.rollback = MagicMock()

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.configuration.tenant.get_db_session", lambda: mock_ctx)

    result = delete_config_by_tenant_config_id(123)

    assert result is False
    session.rollback.assert_called_once()


def test_delete_config_success(monkeypatch, mock_session):
    """Test successfully deleting config"""
    session, query = mock_session

    mock_update = MagicMock()
    mock_update.return_value = 1  # 1 row affected
    mock_filter = MagicMock()
    mock_filter.update = mock_update
    query.filter.return_value = mock_filter

    session.commit = MagicMock()

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.configuration.tenant.get_db_session", lambda: mock_ctx)

    result = delete_config("test_tenant", "test_user", "test_key", "test_value")

    assert result is True
    session.commit.assert_called_once()


def test_delete_config_failure(monkeypatch, mock_session):
    """Test deleting config with database error"""
    session, query = mock_session

    mock_filter = MagicMock()
    mock_filter.update = MagicMock(side_effect=MockSQLAlchemyError("Delete failed"))
    query.filter.return_value = mock_filter

    session.rollback = MagicMock()

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.configuration.tenant.get_db_session", lambda: mock_ctx)

    result = delete_config("test_tenant", "test_user", "test_key", "test_value")

    assert result is False
    session.rollback.assert_called_once()


def test_update_config_by_tenant_config_id_success(monkeypatch, mock_session):
    """Test successfully updating config by tenant config ID"""
    session, query = mock_session

    mock_update = MagicMock()
    mock_update.return_value = 1  # 1 row affected
    mock_filter = MagicMock()
    mock_filter.update = mock_update
    query.filter.return_value = mock_filter

    session.commit = MagicMock()

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.configuration.tenant.get_db_session", lambda: mock_ctx)

    result = update_config_by_tenant_config_id(123, "new_value")

    assert result is True
    session.commit.assert_called_once()


def test_update_config_by_tenant_config_id_failure(monkeypatch, mock_session):
    """Test updating config by tenant config ID with database error"""
    session, query = mock_session

    mock_filter = MagicMock()
    mock_filter.update = MagicMock(side_effect=MockSQLAlchemyError("Update failed"))
    query.filter.return_value = mock_filter

    session.rollback = MagicMock()

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.configuration.tenant.get_db_session", lambda: mock_ctx)

    result = update_config_by_tenant_config_id(123, "new_value")

    assert result is False
    session.rollback.assert_called_once()


def test_update_config_by_tenant_config_id_and_data_success(monkeypatch, mock_session):
    """Test successfully updating config by tenant config ID and data"""
    session, query = mock_session

    mock_update = MagicMock()
    mock_update.return_value = 1  # 1 row affected
    mock_filter = MagicMock()
    mock_filter.update = mock_update
    query.filter.return_value = mock_filter

    session.commit = MagicMock()

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.configuration.tenant.get_db_session", lambda: mock_ctx)

    update_data = {"config_value": "new_value", "updated_by": "test_user"}
    result = update_config_by_tenant_config_id_and_data(123, update_data)

    assert result is True
    session.commit.assert_called_once()


def test_update_config_by_tenant_config_id_and_data_failure(monkeypatch, mock_session):
    """Test updating config by tenant config ID and data with database error"""
    session, query = mock_session

    mock_filter = MagicMock()
    mock_filter.update = MagicMock(side_effect=MockSQLAlchemyError("Update failed"))
    query.filter.return_value = mock_filter

    session.rollback = MagicMock()

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.configuration.tenant.get_db_session", lambda: mock_ctx)

    update_data = {"config_value": "new_value", "updated_by": "test_user"}
    result = update_config_by_tenant_config_id_and_data(123, update_data)

    assert result is False
    session.rollback.assert_called_once()


def test_get_all_tenant_ids_success(monkeypatch, mock_session):
    """Test successfully retrieving all tenant IDs"""
    session, _ = mock_session

    # Create a mock query chain that returns tenant IDs
    mock_distinct = MagicMock()
    mock_distinct.all.return_value = [("tenant1",), ("tenant2",), ("tenant3",)]

    mock_filter = MagicMock()
    mock_filter.distinct.return_value = mock_distinct

    mock_specific_query = MagicMock()
    mock_specific_query.filter.return_value = mock_filter

    def mock_query_func(*args, **kwargs):
        return mock_specific_query

    session.query = mock_query_func

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.configuration.tenant.get_db_session", lambda: mock_ctx)

    result = get_all_tenant_ids()

    assert result == []


def test_get_all_tenant_ids_empty(monkeypatch, mock_session):
    """Test retrieving tenant IDs when none exist"""
    session, _ = mock_session

    # Create a mock query that returns empty result
    mock_specific_query = MagicMock()
    mock_filter = MagicMock()
    mock_filter.all.return_value = []
    mock_specific_query.filter.return_value = mock_filter

    def mock_query_func(*args, **kwargs):
        return mock_specific_query

    session.query = mock_query_func

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.configuration.tenant.get_db_session", lambda: mock_ctx)

    result = get_all_tenant_ids()

    assert result == []


def test_database_error_handling(monkeypatch, mock_session):
    """Test database error handling across functions"""
    session, query = mock_session
    query.filter.side_effect = MockSQLAlchemyError("Database error")

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.configuration.tenant.get_db_session", lambda: mock_ctx)

    with pytest.raises(MockSQLAlchemyError, match="Database error"):
        get_all_configs_by_tenant_id("test_tenant")


def test_insert_tenant_id_config_rejects_platform_tenant_limit(monkeypatch, mock_session):
    """Writing a new tenant identity is rejected at the platform tenant limit."""
    from management.db.configuration import tenant as module

    class ResourceLimitError(Exception):
        pass

    session, query = mock_session
    query.filter.return_value.distinct.return_value.count.return_value = 1
    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr(module, "get_db_session", lambda: mock_ctx)
    monkeypatch.setattr(module, "TenantResourceLimitError", ResourceLimitError)
    monkeypatch.setattr(module, "TENANT_ID", "TENANT_ID")
    monkeypatch.setattr(
        module,
        "get_config_snapshot",
        lambda: _system_config_snapshot(MAX_TENANT_COUNT=1),
    )

    with pytest.raises(ResourceLimitError, match="Tenant limit"):
        module.insert_config({"tenant_id": "tenant-101", "config_key": "TENANT_ID"})


@pytest.mark.parametrize("current_count, should_reject", [(0, False), (1, True), (2, True)])
def test_tenant_limit_boundaries(monkeypatch, mock_session, current_count, should_reject):
    """Tenant identity creation is allowed below the cap and rejected at or above it."""
    from management.db.configuration import tenant as module

    class ResourceLimitError(Exception):
        pass

    session, query = mock_session
    query.filter.return_value.distinct.return_value.count.return_value = current_count
    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr(module, "get_db_session", lambda: mock_ctx)
    monkeypatch.setattr(module, "TenantResourceLimitError", ResourceLimitError)
    monkeypatch.setattr(module, "TENANT_ID", "TENANT_ID")
    monkeypatch.setattr(
        module,
        "get_config_snapshot",
        lambda: _system_config_snapshot(MAX_TENANT_COUNT=1),
    )

    if should_reject:
        with pytest.raises(ResourceLimitError):
            module.insert_config({"tenant_id": "tenant-101", "config_key": "TENANT_ID"})
    else:
        assert module.insert_config({"tenant_id": "tenant-1", "config_key": "TENANT_ID"}) is True


def test_create_tenant_provisions_default_tag_libraries(monkeypatch, mock_session):
    from management.db.configuration import tenant as module

    session, _ = mock_session
    manager = MagicMock()
    manager.__enter__.return_value = session
    monkeypatch.setattr(module, "get_db_session", lambda: manager)
    monkeypatch.setattr(module, "_count_real_tenants", lambda _: 0)
    monkeypatch.setattr(module, "get_config_snapshot", lambda: _system_config_snapshot(MAX_TENANT_COUNT=1))
    add_group = MagicMock(return_value=23)
    monkeypatch.setattr(module, "add_group", add_group)
    monkeypatch.setattr(module, "text", lambda statement: statement)

    assert create_tenant_with_default_group("tenant-new", "New tenant", "operator") == 23
    add_group.assert_called_once()
    assert add_group.call_args.kwargs["db_session"] is session
    assert add_group.call_args.kwargs["tenant_id"] == "tenant-new"
    session.execute.assert_any_call(
        "SELECT nexent.provision_unified_tag_management(:tenant_id, :actor)",
        {"tenant_id": "tenant-new", "actor": "operator"},
    )


def test_create_tenant_with_default_group_rejects_platform_tenant_limit(monkeypatch, mock_session):
    """Atomic tenant creation rejects the platform cap before adding records."""
    from management.db.configuration import tenant as module

    class ResourceLimitError(Exception):
        pass

    session, query = mock_session
    query.filter.return_value.distinct.return_value.count.return_value = 1
    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr(module, "get_db_session", lambda: mock_ctx)
    monkeypatch.setattr(module, "TenantResourceLimitError", ResourceLimitError)
    monkeypatch.setattr(module, "TENANT_ID", "TENANT_ID")
    monkeypatch.setattr(
        module,
        "get_config_snapshot",
        lambda: _system_config_snapshot(MAX_TENANT_COUNT=1),
    )

    with pytest.raises(ResourceLimitError, match="Tenant limit"):
        create_tenant_with_default_group("tenant-101", "Tenant 101", "admin-1")

    session.add.assert_not_called()


@pytest.mark.parametrize("already_saved", [False, True])
def test_update_tenant_memory_setting_serializes_and_preserves_existing_row(monkeypatch, mock_session, already_saved):
    from management.db.configuration import tenant

    session, query = mock_session
    saved = MockTenantConfig(config_value="N", created_by="original") if already_saved else None
    query.filter_by.return_value.first.return_value = saved
    manager = MagicMock()
    manager.__enter__.return_value = session
    monkeypatch.setattr(tenant, "get_db_session", lambda: manager)
    monkeypatch.setattr(tenant, "TenantConfig", MockTenantConfig)

    tenant.upsert_single_tenant_setting("tenant-1", "TENANT_MEMORY_SWITCH", "Y", "current-admin")

    assert session.execute.call_args.args[1] == {"setting": "tenant-config:tenant-1:TENANT_MEMORY_SWITCH"}
    query.filter_by.assert_called_once_with(tenant_id="tenant-1", config_key="TENANT_MEMORY_SWITCH", delete_flag="N")
    if saved is None:
        row = session.add.call_args.args[0]
        assert row.created_by == "current-admin"
    else:
        row = saved
        session.add.assert_not_called()
        assert row.created_by == "original"
    assert row.config_value == "Y"
    assert row.user_id == row.updated_by == "current-admin"
