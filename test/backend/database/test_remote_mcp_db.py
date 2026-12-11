# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""
Unit tests for backend/management/db/mcp/remote.py

Tests all MCP record database operations with comprehensive coverage.
Uses mocked database sessions to avoid real DB connections.
"""

from test.common.contract_stubs import install_shared_contract_stub
from test.common.contract_stubs import install_business_constant_stubs
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../../backend"))

import pytest
from unittest.mock import MagicMock


@pytest.fixture(autouse=True)
def _default_system_configuration(monkeypatch):
    from management.db.mcp import remote
    from test.backend.configuration.helpers import system_config_snapshot

    monkeypatch.setattr(remote, "get_config_snapshot", lambda: system_config_snapshot())

# First mock the consts module to avoid ModuleNotFoundError
consts_mock = MagicMock()
consts_mock.const = MagicMock()
# Set constants needed in contracts.constants.environment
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

# Add the mocked consts module to sys.modules
sys.modules['consts'] = consts_mock
sys.modules['contracts.constants.environment'] = consts_mock.const
install_business_constant_stubs(consts_mock.const)

# Mock utils
utils_mock = MagicMock()
utils_mock.auth_utils = MagicMock()
utils_mock.auth_utils.get_current_user_id_from_token = MagicMock(return_value="test_user_id")
sys.modules['utils'] = utils_mock
sys.modules['management.services.permission.identity.session'] = utils_mock.auth_utils

# Mock boto3
boto3_mock = MagicMock()
sys.modules['boto3'] = boto3_mock

# Mock client module
client_mock = MagicMock()
client_mock.MinioClient = MagicMock()
client_mock.PostgresClient = MagicMock()
client_mock.db_client = MagicMock()
client_mock.get_db_session = MagicMock()
client_mock.as_dict = MagicMock()
client_mock.filter_property = MagicMock()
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

# Mock db_models
db_models_mock = MagicMock()
db_models_mock.McpRecord = MagicMock()
sys.modules['management.db.models'] = db_models_mock
sys.modules['management.db.models'] = db_models_mock

# Mock exceptions
exceptions_mock = MagicMock()
install_shared_contract_stub(exceptions_mock, 'exceptions')
install_shared_contract_stub(exceptions_mock, 'exceptions')

# Now import the functions to be tested
from management.db.mcp.remote import create_mcp_record, delete_mcp_record_by_name_and_url, delete_mcp_record_by_container_id, update_mcp_status_by_name_and_url, update_mcp_record_by_name_and_url, update_mcp_record_manage_fields_by_id, update_mcp_record_enabled_by_id, update_mcp_record_status_by_id, update_mcp_record_container_fields_by_id, delete_mcp_record_by_id, get_mcp_records_by_tenant, get_mcp_records_by_container_port, get_mcp_server_by_name_and_tenant, get_mcp_authorization_token_by_name_and_url, get_mcp_record_by_id_and_tenant, get_mcp_custom_headers_by_name_and_url, get_mcp_ssl_verify_by_name_and_url, check_mcp_name_exists, check_enabled_mcp_name_exists, update_mcp_record_market_id_by_id, clear_mcp_record_market_id, update_mcp_record_registry_json_by_id
from management.db.mcp import remote as remote_mcp_db


class MockMcpRecord:
    def __init__(self):
        self.mcp_id = 1
        self.mcp_name = "test_mcp"
        self.mcp_server = "http://test.server.com"
        self.tenant_id = "tenant1"
        self.user_id = "user1"
        self.status = True
        self.delete_flag = "N"
        self.container_id = "container-1"
        self.authorization_token = "test_token_123"
        self.custom_headers = None
        self.create_time = "2024-01-01 00:00:00"
        self.__dict__ = {
            "mcp_id": 1,
            "mcp_name": "test_mcp",
            "mcp_server": "http://test.server.com",
            "tenant_id": "tenant1",
            "user_id": "user1",
            "status": True,
            "delete_flag": "N",
            "container_id": "container-1",
            "authorization_token": "test_token_123",
            "custom_headers": None,
            "create_time": "2024-01-01 00:00:00",
        }


@pytest.fixture
def mock_session():
    mock_session = MagicMock()
    mock_query = MagicMock()
    mock_session.query.return_value = mock_query
    return mock_session, mock_query


# ============================================================================
# create_mcp_record
# ============================================================================

def test_create_mcp_record_success(monkeypatch, mock_session):
    session, _ = mock_session
    session.add = MagicMock()
    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr("management.db.mcp.remote.filter_property", lambda data, model: data)
    record = MagicMock(mcp_id=None)
    session.flush.side_effect = lambda: setattr(record, "mcp_id", 42)
    monkeypatch.setattr("management.db.mcp.remote.McpRecord", lambda **kwargs: record)

    mcp_data = {"mcp_name": "test_mcp", "mcp_server": "http://test.server.com", "status": True}
    assert create_mcp_record(mcp_data, "tenant1", "user1") == 42
    session.add.assert_called_once_with(record)
    session.flush.assert_called_once()
    mock_ctx.__exit__.assert_called_once_with(None, None, None)


def test_create_mcp_record_with_custom_headers(monkeypatch, mock_session):
    """Test that custom_headers is included in the allowed fields (line 29 coverage)"""
    session, _ = mock_session
    session.add = MagicMock()
    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr("management.db.mcp.remote.filter_property", lambda data, model: data)

    captured_kwargs = {}

    def mock_mcp_record(**kwargs):
        captured_kwargs.update(kwargs)
        return MagicMock()

    monkeypatch.setattr("management.db.mcp.remote.McpRecord", mock_mcp_record)

    custom_headers = {"X-Custom-Auth": "Bearer token123", "X-Api-Key": "apikey"}
    mcp_data = {
        "mcp_name": "test_mcp",
        "mcp_server": "http://test.server.com",
        "status": True,
        "custom_headers": custom_headers,
    }
    create_mcp_record(mcp_data, "tenant1", "user1")

    assert captured_kwargs.get("custom_headers") == custom_headers


def test_create_mcp_record_with_ssl_verify(monkeypatch, mock_session):
    """ssl_verify is an allowed insert field for both True and False values."""
    session, _ = mock_session
    session.add = MagicMock()
    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr("management.db.mcp.remote.filter_property", lambda data, model: data)

    captured_kwargs = {}

    def mock_mcp_record(**kwargs):
        captured_kwargs.update(kwargs)
        return MagicMock()

    monkeypatch.setattr("management.db.mcp.remote.McpRecord", mock_mcp_record)

    create_mcp_record(
        {"mcp_name": "test_mcp", "mcp_server": "http://test.server.com", "ssl_verify": False},
        "tenant1", "user1",
    )
    assert captured_kwargs.get("ssl_verify") is False

    captured_kwargs.clear()
    create_mcp_record(
        {"mcp_name": "test_mcp", "mcp_server": "http://test.server.com", "ssl_verify": True},
        "tenant1", "user1",
    )
    assert captured_kwargs.get("ssl_verify") is True


def test_create_mcp_record_failure(monkeypatch, mock_session):
    from sqlalchemy.exc import SQLAlchemyError

    session, _ = mock_session
    session.add = MagicMock(side_effect=SQLAlchemyError("Database error"))
    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr("management.db.mcp.remote.filter_property", lambda data, model: data)
    monkeypatch.setattr("management.db.mcp.remote.McpRecord", lambda **kwargs: MagicMock())

    with pytest.raises(SQLAlchemyError):
        create_mcp_record({"mcp_name": "test_mcp"}, "tenant1", "user1")


def test_create_mcp_record_rejects_tenant_limit(monkeypatch, mock_session):
    """The database write enforces the quota atomically at the boundary."""
    session, query = mock_session
    query.filter.return_value.count.return_value = 1
    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)
    from test.backend.configuration.helpers import system_config_snapshot

    monkeypatch.setattr(
        "management.db.mcp.remote.get_config_snapshot",
        lambda: system_config_snapshot(MAX_MCP_SERVICES_PER_TENANT=1),
    )

    class LimitReached(Exception):
        def __init__(self, message, **kwargs):
            super().__init__(message)
            self.details = kwargs

    monkeypatch.setattr(remote_mcp_db, "TenantResourceLimitError", LimitReached)

    with pytest.raises(LimitReached, match="maximum 1 MCP services per tenant"):
        create_mcp_record({"mcp_name": "over-limit"}, "tenant1", "user1")
    session.add.assert_not_called()


# ============================================================================
# delete_mcp_record_by_name_and_url
# ============================================================================

def test_delete_mcp_record_by_name_and_url_success(monkeypatch, mock_session):
    session, query = mock_session
    mock_update = MagicMock()
    mock_filter = MagicMock()
    mock_filter.update = mock_update
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)

    delete_mcp_record_by_name_and_url("test_mcp", "http://test.server.com", "tenant1", "user1")
    mock_update.assert_called_once_with({"delete_flag": "Y", "updated_by": "user1"})


# ============================================================================
# delete_mcp_record_by_container_id
# ============================================================================

def test_delete_mcp_record_by_container_id_success(monkeypatch, mock_session):
    session, query = mock_session
    mock_update = MagicMock()
    mock_filter = MagicMock()
    mock_filter.update = mock_update
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)

    delete_mcp_record_by_container_id("container-1", "tenant1", "user1")
    mock_update.assert_called_once_with({"delete_flag": "Y", "updated_by": "user1"})


# ============================================================================
# update_mcp_status_by_name_and_url
# ============================================================================

def test_update_mcp_status_by_name_and_url_success(monkeypatch, mock_session):
    session, query = mock_session
    mock_update = MagicMock()
    mock_filter = MagicMock()
    mock_filter.update = mock_update
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)

    update_mcp_status_by_name_and_url("test_mcp", "http://test.server.com", "tenant1", "user1", False)
    mock_update.assert_called_once_with({"status": False, "updated_by": "user1"})


# ============================================================================
# get_mcp_records_by_tenant
# ============================================================================

def test_get_mcp_records_by_tenant_success(monkeypatch, mock_session):
    session, query = mock_session
    mock_mcp1 = MockMcpRecord()
    mock_mcp2 = MockMcpRecord()
    mock_mcp2.mcp_name = "test_mcp2"
    mock_mcp2.__dict__["mcp_name"] = "test_mcp2"

    mock_order_by = MagicMock()
    mock_order_by.all.return_value = [mock_mcp1, mock_mcp2]
    mock_filter = MagicMock()
    mock_filter.order_by.return_value = mock_order_by
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr("management.db.mcp.remote.as_dict", lambda obj: obj.__dict__)

    result = get_mcp_records_by_tenant("tenant1")
    assert len(result) == 2
    assert result[0]["mcp_name"] == "test_mcp"


def test_get_mcp_records_by_tenant_with_tag(monkeypatch, mock_session):
    session, query = mock_session
    mock_mcp = MockMcpRecord()

    mock_order_by = MagicMock()
    mock_order_by.all.return_value = [mock_mcp]
    mock_filter2 = MagicMock()
    mock_filter2.order_by.return_value = mock_order_by
    mock_filter = MagicMock()
    mock_filter.filter.return_value = mock_filter2
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr("management.db.mcp.remote.as_dict", lambda obj: obj.__dict__)

    result = get_mcp_records_by_tenant("tenant1", tag="test-tag")
    assert len(result) == 1


# ============================================================================
# get_mcp_records_by_container_port (NEW)
# ============================================================================

def test_get_mcp_records_by_container_port_found(monkeypatch, mock_session):
    session, query = mock_session
    mock_mcp = MockMcpRecord()

    mock_order_by = MagicMock()
    mock_order_by.all.return_value = [mock_mcp]
    mock_filter = MagicMock()
    mock_filter.order_by.return_value = mock_order_by
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr("management.db.mcp.remote.as_dict", lambda obj: obj.__dict__)

    result = get_mcp_records_by_container_port(8080)
    assert len(result) == 1


def test_get_mcp_records_by_container_port_empty(monkeypatch, mock_session):
    session, query = mock_session

    mock_order_by = MagicMock()
    mock_order_by.all.return_value = []
    mock_filter = MagicMock()
    mock_filter.order_by.return_value = mock_order_by
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)

    result = get_mcp_records_by_container_port(8080)
    assert len(result) == 0


# ============================================================================
# update_mcp_record_manage_fields_by_id (NEW)
# ============================================================================

def test_update_mcp_record_manage_fields_by_id_success(monkeypatch, mock_session):
    session, query = mock_session
    mock_update = MagicMock()
    mock_filter = MagicMock()
    mock_filter.update = mock_update
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)

    update_mcp_record_manage_fields_by_id(
        mcp_id=1, tenant_id="tid", user_id="uid",
        name="new-name", server_url="http://new.url",
        description="desc", tags=["a"], source="local",
        authorization_token="tok", custom_headers=None, config_json={"key": "val"},
        market_id=None,
    )
    mock_update.assert_called_once()
    call_args = mock_update.call_args[0][0]
    assert call_args["mcp_name"] == "new-name"
    assert call_args["mcp_server"] == "http://new.url"
    assert call_args["tags"] == ["a"]
    assert call_args["config_json"] == {"key": "val"}


def test_update_mcp_record_manage_fields_by_id_none_tags(monkeypatch, mock_session):
    session, query = mock_session
    mock_update = MagicMock()
    mock_filter = MagicMock()
    mock_filter.update = mock_update
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)

    update_mcp_record_manage_fields_by_id(
        mcp_id=1, tenant_id="tid", user_id="uid",
        name="n", server_url="u", description=None,
        tags=None, source="local", authorization_token=None,
        custom_headers=None, config_json=None,
        market_id=None,
    )
    call_args = mock_update.call_args[0][0]
    assert call_args["tags"] == []


def test_update_mcp_record_manage_fields_by_id_with_custom_headers(monkeypatch, mock_session):
    """Test custom_headers parameter in update_mcp_record_manage_fields_by_id (lines 146, 162)"""
    session, query = mock_session
    mock_update = MagicMock()
    mock_filter = MagicMock()
    mock_filter.update = mock_update
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)

    custom_headers = {"X-Custom-Header": "value123", "Authorization": "Bearer token"}
    update_mcp_record_manage_fields_by_id(
        mcp_id=1, tenant_id="tid", user_id="uid",
        name="new-name", server_url="http://new.url",
        description="updated description", tags=["tag1", "tag2"],
        source="community", authorization_token="new_token",
        custom_headers=custom_headers,
        config_json={"timeout": 30},
        market_id=None,
    )
    mock_update.assert_called_once()
    call_args = mock_update.call_args[0][0]
    assert call_args["custom_headers"] == custom_headers
    assert call_args["mcp_name"] == "new-name"
    assert call_args["authorization_token"] == "new_token"


def test_update_mcp_record_manage_fields_by_id_with_group_permissions(monkeypatch, mock_session):
    """Test group_ids and ingroup_permission in update_mcp_record_manage_fields_by_id."""
    session, query = mock_session
    mock_update = MagicMock()
    mock_filter = MagicMock()
    mock_filter.update = mock_update
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)

    update_mcp_record_manage_fields_by_id(
        mcp_id=1, tenant_id="tid", user_id="uid",
        name="n", server_url="u", description=None,
        tags=None, source="local", authorization_token=None,
        custom_headers=None, config_json=None,
        market_id=None,
        group_ids="2,4",
        ingroup_permission="EDIT",
    )
    call_args = mock_update.call_args[0][0]
    assert call_args["group_ids"] == "2,4"
    assert call_args["ingroup_permission"] == "EDIT"


def test_update_mcp_record_manage_fields_by_id_with_shared_fields(monkeypatch, mock_session):
    """Test shared_fields in update_mcp_record_manage_fields_by_id."""
    session, query = mock_session
    mock_update = MagicMock()
    mock_filter = MagicMock()
    mock_filter.update = mock_update
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)

    shared = {"serverUrl": True, "authorizationToken": False}
    update_mcp_record_manage_fields_by_id(
        mcp_id=1, tenant_id="tid", user_id="uid",
        name="n", server_url="u", description=None,
        tags=None, source="local", authorization_token=None,
        custom_headers=None, config_json=None,
        market_id=None,
        group_ids="2", ingroup_permission="READ_ONLY",
        shared_fields=shared,
    )
    call_args = mock_update.call_args[0][0]
    assert call_args["group_ids"] == "2"
    assert call_args["ingroup_permission"] == "READ_ONLY"
    assert call_args["shared_fields"] == shared


@pytest.mark.parametrize("value", [True, False])
def test_update_mcp_record_manage_fields_by_id_with_ssl_verify(monkeypatch, mock_session, value):
    """An explicit ssl_verify overwrites the stored value."""
    session, query = mock_session
    mock_update = MagicMock()
    mock_filter = MagicMock()
    mock_filter.update = mock_update
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)

    update_mcp_record_manage_fields_by_id(
        mcp_id=1, tenant_id="tid", user_id="uid",
        name="n", server_url="u", description=None,
        tags=None, source="local", authorization_token=None,
        custom_headers=None, config_json=None,
        market_id=None, ssl_verify=value,
    )
    call_args = mock_update.call_args[0][0]
    assert call_args["ssl_verify"] is value


def test_update_mcp_record_manage_fields_by_id_keeps_ssl_verify_when_none(monkeypatch, mock_session):
    """Omitting ssl_verify keeps the stored value (key absent from the update)."""
    session, query = mock_session
    mock_update = MagicMock()
    mock_filter = MagicMock()
    mock_filter.update = mock_update
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)

    update_mcp_record_manage_fields_by_id(
        mcp_id=1, tenant_id="tid", user_id="uid",
        name="n", server_url="u", description=None,
        tags=None, source="local", authorization_token=None,
        custom_headers=None, config_json=None,
        market_id=None,
    )
    call_args = mock_update.call_args[0][0]
    assert "ssl_verify" not in call_args


# ============================================================================
# update_mcp_record_enabled_by_id (NEW)
# ============================================================================

def test_update_mcp_record_enabled_by_id(monkeypatch, mock_session):
    session, query = mock_session
    mock_update = MagicMock()
    mock_filter = MagicMock()
    mock_filter.update = mock_update
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)

    update_mcp_record_enabled_by_id(mcp_id=1, tenant_id="tid", user_id="uid", enabled=True)
    mock_update.assert_called_once_with({"enabled": True, "updated_by": "uid"})

    update_mcp_record_enabled_by_id(mcp_id=2, tenant_id="tid", user_id="uid", enabled=False)
    assert mock_update.call_count == 2


# ============================================================================
# update_mcp_record_status_by_id (NEW)
# ============================================================================

def test_update_mcp_record_status_by_id(monkeypatch, mock_session):
    session, query = mock_session
    mock_update = MagicMock()
    mock_filter = MagicMock()
    mock_filter.update = mock_update
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)

    update_mcp_record_status_by_id(mcp_id=1, tenant_id="tid", user_id="uid", status=True)
    mock_update.assert_called_once_with({"status": True, "updated_by": "uid"})


# ============================================================================
# update_mcp_record_container_fields_by_id (NEW)
# ============================================================================

def test_update_mcp_record_container_fields_by_id(monkeypatch, mock_session):
    session, query = mock_session
    mock_update = MagicMock()
    mock_filter = MagicMock()
    mock_filter.update = mock_update
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)

    update_mcp_record_container_fields_by_id(
        mcp_id=1, tenant_id="tid", user_id="uid",
        container_id="cid", container_port=8080,
        mcp_server="http://srv/mcp", status=True,
    )
    mock_update.assert_called_once()
    call_args = mock_update.call_args[0][0]
    assert call_args["container_id"] == "cid"
    assert call_args["container_port"] == 8080
    assert call_args["mcp_server"] == "http://srv/mcp"
    assert call_args["status"] is True


def test_update_mcp_record_container_fields_by_id_none_values(monkeypatch, mock_session):
    session, query = mock_session
    mock_update = MagicMock()
    mock_filter = MagicMock()
    mock_filter.update = mock_update
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)

    update_mcp_record_container_fields_by_id(
        mcp_id=1, tenant_id="tid", user_id="uid",
        container_id=None, container_port=None,
        mcp_server="http://srv/mcp", status=None,
    )
    call_args = mock_update.call_args[0][0]
    assert call_args["container_id"] is None
    assert call_args["status"] is None


# ============================================================================
# delete_mcp_record_by_id (NEW)
# ============================================================================

def test_delete_mcp_record_by_id(monkeypatch, mock_session):
    session, query = mock_session
    mock_update = MagicMock()
    mock_filter = MagicMock()
    mock_filter.update = mock_update
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)

    delete_mcp_record_by_id(mcp_id=1, tenant_id="tid", user_id="uid")
    mock_update.assert_called_once_with({"delete_flag": "Y", "updated_by": "uid"})


# ============================================================================
# get_mcp_server_by_name_and_tenant
# ============================================================================

def test_get_mcp_server_by_name_and_tenant_success(monkeypatch, mock_session):
    session, query = mock_session
    mock_mcp = MockMcpRecord()

    mock_first = MagicMock()
    mock_first.return_value = mock_mcp
    mock_filter = MagicMock()
    mock_filter.first = mock_first
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)

    result = get_mcp_server_by_name_and_tenant("test_mcp", "tenant1")
    assert result == "http://test.server.com"


def test_get_mcp_server_by_name_and_tenant_not_found(monkeypatch, mock_session):
    session, query = mock_session

    mock_first = MagicMock()
    mock_first.return_value = None
    mock_filter = MagicMock()
    mock_filter.first = mock_first
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)

    result = get_mcp_server_by_name_and_tenant("nonexistent", "tenant1")
    assert result == ""


# ============================================================================
# get_mcp_authorization_token_by_name_and_url
# ============================================================================

def test_get_mcp_authorization_token_success(monkeypatch, mock_session):
    session, query = mock_session
    mock_mcp = MockMcpRecord()
    mock_mcp.authorization_token = "bearer_token_123"

    mock_first = MagicMock()
    mock_first.return_value = mock_mcp
    mock_filter = MagicMock()
    mock_filter.first = mock_first
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)

    result = get_mcp_authorization_token_by_name_and_url("test_mcp", "http://test.server.com", "tenant1")
    assert result == "bearer_token_123"


def test_get_mcp_authorization_token_not_found(monkeypatch, mock_session):
    session, query = mock_session

    mock_first = MagicMock()
    mock_first.return_value = None
    mock_filter = MagicMock()
    mock_filter.first = mock_first
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)

    result = get_mcp_authorization_token_by_name_and_url("nonexistent", "http://test.server.com", "tenant1")
    assert result is None


# ============================================================================
# get_mcp_custom_headers_by_name_and_url (NEW - lines 277-294)
# ============================================================================

def test_get_mcp_custom_headers_by_name_and_url_success(monkeypatch, mock_session):
    """Test get_mcp_custom_headers_by_name_and_url when record exists (lines 277-294)"""
    session, query = mock_session
    mock_mcp = MockMcpRecord()
    expected_headers = {"X-Custom-Auth": "Bearer token123", "X-Api-Key": "apikey"}
    mock_mcp.custom_headers = expected_headers

    mock_first = MagicMock()
    mock_first.return_value = mock_mcp
    mock_filter = MagicMock()
    mock_filter.first = mock_first
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)

    result = get_mcp_custom_headers_by_name_and_url("test_mcp", "http://test.server.com", "tenant1")
    assert result == expected_headers


def test_get_mcp_custom_headers_by_name_and_url_not_found(monkeypatch, mock_session):
    """Test get_mcp_custom_headers_by_name_and_url when record does not exist (lines 277-294)"""
    session, query = mock_session

    mock_first = MagicMock()
    mock_first.return_value = None
    mock_filter = MagicMock()
    mock_filter.first = mock_first
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)

    result = get_mcp_custom_headers_by_name_and_url("nonexistent", "http://test.server.com", "tenant1")
    assert result is None


def test_get_mcp_custom_headers_by_name_and_url_empty_headers(monkeypatch, mock_session):
    """Test get_mcp_custom_headers_by_name_and_url when custom_headers is None (lines 277-294)"""
    session, query = mock_session
    mock_mcp = MockMcpRecord()
    mock_mcp.custom_headers = None

    mock_first = MagicMock()
    mock_first.return_value = mock_mcp
    mock_filter = MagicMock()
    mock_filter.first = mock_first
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)

    result = get_mcp_custom_headers_by_name_and_url("test_mcp", "http://test.server.com", "tenant1")
    assert result is None


# ============================================================================
# get_mcp_ssl_verify_by_name_and_url
# ============================================================================

@pytest.mark.parametrize("value", [True, False])
def test_get_mcp_ssl_verify_by_name_and_url_success(monkeypatch, mock_session, value):
    """The stored verification flag is returned for an existing record."""
    session, query = mock_session
    mock_mcp = MockMcpRecord()
    mock_mcp.ssl_verify = value

    mock_first = MagicMock()
    mock_first.return_value = mock_mcp
    mock_filter = MagicMock()
    mock_filter.first = mock_first
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)

    result = get_mcp_ssl_verify_by_name_and_url("test_mcp", "http://test.server.com", "tenant1")
    assert result is value


def test_get_mcp_ssl_verify_by_name_and_url_not_found(monkeypatch, mock_session):
    """A missing record fails safe to verification enabled."""
    session, query = mock_session

    mock_first = MagicMock()
    mock_first.return_value = None
    mock_filter = MagicMock()
    mock_filter.first = mock_first
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)

    result = get_mcp_ssl_verify_by_name_and_url("nonexistent", "http://test.server.com", "tenant1")
    assert result is True


# ============================================================================
# get_mcp_record_by_id_and_tenant
# ============================================================================

def test_get_mcp_record_by_id_and_tenant_success(monkeypatch, mock_session):
    session, query = mock_session
    mock_mcp = MockMcpRecord()
    mock_mcp.mcp_id = 123

    mock_first = MagicMock()
    mock_first.return_value = mock_mcp
    mock_filter = MagicMock()
    mock_filter.first = mock_first
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr("management.db.mcp.remote.as_dict", lambda obj: obj.__dict__)

    result = get_mcp_record_by_id_and_tenant(123, "tenant1")
    assert result is not None
    assert result["mcp_id"] == 123


def test_get_mcp_record_by_id_and_tenant_not_found(monkeypatch, mock_session):
    session, query = mock_session

    mock_first = MagicMock()
    mock_first.return_value = None
    mock_filter = MagicMock()
    mock_filter.first = mock_first
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)

    result = get_mcp_record_by_id_and_tenant(999, "tenant1")
    assert result is None


# ============================================================================
# check_mcp_name_exists
# ============================================================================

def test_check_mcp_name_exists_true(monkeypatch, mock_session):
    session, query = mock_session
    mock_mcp = MockMcpRecord()

    mock_first = MagicMock()
    mock_first.return_value = mock_mcp
    mock_filter = MagicMock()
    mock_filter.first = mock_first
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)

    result = check_mcp_name_exists("test_mcp", "tenant1")
    assert result is True


def test_check_mcp_name_exists_false(monkeypatch, mock_session):
    session, query = mock_session

    mock_first = MagicMock()
    mock_first.return_value = None
    mock_filter = MagicMock()
    mock_filter.first = mock_first
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)

    result = check_mcp_name_exists("nonexistent", "tenant1")
    assert result is False


# ============================================================================
# check_enabled_mcp_name_exists (NEW)
# ============================================================================

def test_check_enabled_mcp_name_exists_true(monkeypatch, mock_session):
    session, query = mock_session
    mock_mcp = MockMcpRecord()

    mock_first = MagicMock()
    mock_first.return_value = mock_mcp
    mock_filter = MagicMock()
    mock_filter.first = mock_first
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)

    result = check_enabled_mcp_name_exists("test_mcp", "tenant1")
    assert result is True


def test_check_enabled_mcp_name_exists_false(monkeypatch, mock_session):
    session, query = mock_session

    mock_first = MagicMock()
    mock_first.return_value = None
    mock_filter = MagicMock()
    mock_filter.first = mock_first
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)

    result = check_enabled_mcp_name_exists("nonexistent", "tenant1")
    assert result is False


# ============================================================================
# update_mcp_record_by_name_and_url
# ============================================================================

class MockMCPUpdateRequest:
    def __init__(self, current_service_name, current_mcp_url, new_service_name, new_mcp_url, new_authorization_token=None, custom_headers=None):
        self.current_service_name = current_service_name
        self.current_mcp_url = current_mcp_url
        self.new_service_name = new_service_name
        self.new_mcp_url = new_mcp_url
        self.new_authorization_token = new_authorization_token
        self.custom_headers = custom_headers


def test_update_mcp_record_by_name_and_url_success(monkeypatch, mock_session):
    session, query = mock_session
    mock_update = MagicMock()
    mock_filter = MagicMock()
    mock_filter.update = mock_update
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)

    update_data = MockMCPUpdateRequest("old", "http://old.url", "new", "http://new.url")
    update_mcp_record_by_name_and_url(update_data=update_data, tenant_id="tenant1", user_id="user1", status=True)

    mock_update.assert_called_once_with({
        "mcp_name": "new", "mcp_server": "http://new.url",
        "updated_by": "user1", "status": True, "authorization_token": None,
        "custom_headers": None,
    })


def test_update_mcp_record_by_name_and_url_without_status(monkeypatch, mock_session):
    session, query = mock_session
    mock_update = MagicMock()
    mock_filter = MagicMock()
    mock_filter.update = mock_update
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)

    update_data = MockMCPUpdateRequest("old", "http://old.url", "new", "http://new.url")
    update_mcp_record_by_name_and_url(update_data=update_data, tenant_id="tenant1", user_id="user1")

    mock_update.assert_called_once_with({
        "mcp_name": "new", "mcp_server": "http://new.url",
        "updated_by": "user1", "authorization_token": None,
        "custom_headers": None,
    })


def test_update_mcp_record_by_name_and_url_with_token(monkeypatch, mock_session):
    session, query = mock_session
    mock_update = MagicMock()
    mock_filter = MagicMock()
    mock_filter.update = mock_update
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)

    update_data = MockMCPUpdateRequest("old", "http://old.url", "new", "http://new.url", "new_token_456")
    update_mcp_record_by_name_and_url(update_data=update_data, tenant_id="tenant1", user_id="user1", status=True)

    mock_update.assert_called_once_with({
        "mcp_name": "new", "mcp_server": "http://new.url",
        "updated_by": "user1", "status": True, "authorization_token": "new_token_456",
        "custom_headers": None,
    })


def test_update_mcp_record_by_name_and_url_with_custom_headers(monkeypatch, mock_session):
    """Test custom_headers handling in update_mcp_record_by_name_and_url (lines 324-327)"""
    session, query = mock_session
    mock_update = MagicMock()
    mock_filter = MagicMock()
    mock_filter.update = mock_update
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)

    custom_headers = {"X-Custom-Auth": "Bearer token123", "X-Api-Key": "apikey"}
    update_data = MockMCPUpdateRequest(
        "old", "http://old.url", "new", "http://new.url",
        custom_headers=custom_headers
    )
    update_mcp_record_by_name_and_url(update_data=update_data, tenant_id="tenant1", user_id="user1", status=True)

    mock_update.assert_called_once()
    call_args = mock_update.call_args[0][0]
    assert call_args["custom_headers"] == custom_headers
    assert call_args["mcp_name"] == "new"


def test_update_mcp_record_by_name_and_url_with_token_and_custom_headers(monkeypatch, mock_session):
    """Test both authorization_token and custom_headers in update_mcp_record_by_name_and_url (lines 320-326)"""
    session, query = mock_session
    mock_update = MagicMock()
    mock_filter = MagicMock()
    mock_filter.update = mock_update
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)

    custom_headers = {"X-Header": "value"}
    update_data = MockMCPUpdateRequest(
        "old", "http://old.url", "new", "http://new.url",
        new_authorization_token="new_token",
        custom_headers=custom_headers
    )
    update_mcp_record_by_name_and_url(update_data=update_data, tenant_id="tenant1", user_id="user1", status=True)

    mock_update.assert_called_once()
    call_args = mock_update.call_args[0][0]
    assert call_args["authorization_token"] == "new_token"
    assert call_args["custom_headers"] == custom_headers


def test_update_mcp_record_by_name_and_url_with_none_custom_headers(monkeypatch, mock_session):
    """Test update_mcp_record_by_name_and_url when custom_headers attribute exists but is None (line 325)"""
    session, query = mock_session
    mock_update = MagicMock()
    mock_filter = MagicMock()
    mock_filter.update = mock_update
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)

    update_data = MockMCPUpdateRequest("old", "http://old.url", "new", "http://new.url", custom_headers=None)
    update_mcp_record_by_name_and_url(update_data=update_data, tenant_id="tenant1", user_id="user1", status=True)

    mock_update.assert_called_once()
    call_args = mock_update.call_args[0][0]
    assert call_args.get("custom_headers") is None


# ============================================================================
# Integration: MCP record lifecycle
# ============================================================================

def test_mcp_record_lifecycle(monkeypatch, mock_session):
    session, query = mock_session

    session.add = MagicMock()

    mock_mcp = MockMcpRecord()
    mock_first = MagicMock()
    mock_first.return_value = mock_mcp
    mock_filter = MagicMock()
    mock_filter.first = mock_first
    mock_filter.update = MagicMock()
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr("management.db.mcp.remote.filter_property", lambda data, model: data)
    monkeypatch.setattr("management.db.mcp.remote.McpRecord", MagicMock())

    # 1. Create
    mcp_data = {"mcp_name": "test_mcp", "mcp_server": "http://test.server.com", "status": True}
    create_mcp_record(mcp_data, "tenant1", "user1")

    # 2. Check exists
    assert check_mcp_name_exists("test_mcp", "tenant1") is True

    # 3. Get by ID
    monkeypatch.setattr("management.db.mcp.remote.as_dict", lambda obj: obj.__dict__)
    record = get_mcp_record_by_id_and_tenant(1, "tenant1")
    assert record is not None

    # 4. Update enabled
    update_mcp_record_enabled_by_id(mcp_id=1, tenant_id="tenant1", user_id="user1", enabled=True)

    # 5. Delete by ID
    delete_mcp_record_by_id(mcp_id=1, tenant_id="tenant1", user_id="user1")


# ============================================================================
# update_mcp_record_market_id_by_id (NEW)
# ============================================================================

def test_update_mcp_record_market_id_by_id(monkeypatch, mock_session):
    session, query = mock_session
    mock_update = MagicMock()
    mock_filter = MagicMock()
    mock_filter.update = mock_update
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)

    update_mcp_record_market_id_by_id(mcp_id=1, tenant_id="tid", user_id="uid", market_id=100)
    mock_update.assert_called_once_with({"market_id": 100, "updated_by": "uid"})

    update_mcp_record_market_id_by_id(mcp_id=2, tenant_id="tid", user_id="uid", market_id=None)
    assert mock_update.call_count == 2


# ============================================================================
# clear_mcp_record_market_id (NEW)
# ============================================================================

def test_clear_mcp_record_market_id(monkeypatch, mock_session):
    session, query = mock_session
    mock_update = MagicMock()
    mock_filter = MagicMock()
    mock_filter.update = mock_update
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)

    clear_mcp_record_market_id(tenant_id="tid", user_id="uid", market_id=100)
    mock_update.assert_called_once_with({"market_id": None, "updated_by": "uid"})


# ============================================================================
# update_mcp_record_registry_json_by_id (NEW)
# ============================================================================

def test_update_mcp_record_registry_json_by_id(monkeypatch, mock_session):
    session, query = mock_session
    mock_update = MagicMock()
    mock_filter = MagicMock()
    mock_filter.update = mock_update
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.mcp.remote.get_db_session", lambda: mock_ctx)

    registry_json = {"tools": [{"name": "tool1", "description": "desc1"}]}
    update_mcp_record_registry_json_by_id(mcp_id=1, tenant_id="tid", user_id="uid", registry_json=registry_json)
    mock_update.assert_called_once_with({
        "registry_json": registry_json,
        "updated_by": "uid",
    })


# ============================================================================
# Grants written next to the record
# ============================================================================

from contracts.constants.constants import PERMISSION_EDIT, PERMISSION_PRIVATE, PERMISSION_READ
from infrastructure.mcp_access import mcp_grant_summary
from permissions.grants import ResourceType
from types import SimpleNamespace


class GrantRejected(Exception):
    """The grant table refused the groups of a request."""


class TestGrantsNextToTheRecord:
    """The grant rows follow the record: written with it and removed with it, in the same transaction."""

    ITEMS = [(7, "edit"), (8, "view")]

    @pytest.fixture
    def table(self, monkeypatch, mock_session):
        """One session of the caller; the grant writers record what the table layer hands them."""
        session, query = mock_session
        self.session, self.query = session, query
        self.context = MagicMock()
        self.context.__enter__.return_value = session
        self.context.__exit__.return_value = None
        # The row the update locks before it writes a grant; it exists unless a test says otherwise.
        self.locked_row = self.query.filter.return_value.with_for_update.return_value
        self.locked_row.first.return_value = object()
        # The writer reports the summary of the items it is handed, as the real one does.
        self.replace = MagicMock(side_effect=lambda _session, *, items, **_options: mcp_grant_summary(items))
        self.share = MagicMock()
        self.remove_grant = MagicMock()
        self.monkeypatch = monkeypatch
        monkeypatch.setattr(remote_mcp_db, "get_db_session", lambda: self.context)
        monkeypatch.setattr(remote_mcp_db, "replace_mcp_grant", self.replace)
        monkeypatch.setattr(remote_mcp_db, "share_mcp_with_tenant", self.share)
        monkeypatch.setattr(remote_mcp_db.grant_storage, "delete", self.remove_grant)
        return self

    def create(self, grant_items=None, **options):
        """Create a record that receives id 42 when it is flushed; return the columns written for it."""
        self.fields = {}
        record = MagicMock(mcp_id=None)
        self.session.add = MagicMock()
        self.session.flush.side_effect = lambda: setattr(record, "mcp_id", 42)

        def new_record(**columns):
            self.fields.update(columns)
            return record

        self.monkeypatch.setattr(remote_mcp_db, "McpRecord", new_record)
        create_mcp_record(
            {"mcp_name": "svc", "mcp_server": "http://srv/mcp"}, "tenant1", "user1", grant_items, **options,
        )
        return self.fields

    def update(self, **options):
        """Update record 7; return the columns of the update."""
        arguments = {
            "mcp_id": 7, "tenant_id": "tid", "user_id": "uid", "name": "svc", "server_url": "http://srv/mcp",
            "description": None, "tags": None, "source": "local", "authorization_token": None,
            "custom_headers": None, "config_json": None, "market_id": None,
        }
        update = self.query.filter.return_value.update
        update_mcp_record_manage_fields_by_id(**{**arguments, **options})
        return update.call_args[0][0] if update.call_args else None

    def removed_grants(self):
        return [call.kwargs["resource_id"] for call in self.remove_grant.call_args_list]

    # --- create ---

    def test_a_record_created_without_grant_information_gets_no_grant(self, table):
        fields = self.create()

        assert not {"group_ids", "ingroup_permission"} & fields.keys()
        self.replace.assert_not_called()
        self.share.assert_not_called()

    def test_group_grants_are_written_in_the_transaction_of_the_new_record(self, table):
        fields = self.create(grant_items=self.ITEMS)

        # The record has its id when its grants are written, and the caller is the grant actor.
        self.replace.assert_called_once_with(
            self.session, mcp_id=42, tenant_id="tenant1", actor_id="user1", items=self.ITEMS,
        )
        self.share.assert_not_called()
        assert (fields["group_ids"], fields["ingroup_permission"]) == ("7,8", PERMISSION_READ)

    def test_an_empty_grant_leaves_the_new_record_private(self, table):
        fields = self.create(grant_items=[])

        self.replace.assert_called_once_with(self.session, mcp_id=42, tenant_id="tenant1", actor_id="user1", items=[])
        assert (fields["group_ids"], fields["ingroup_permission"]) == ("", PERMISSION_PRIVATE)

    def test_a_platform_service_is_shared_with_its_tenant_instead_of_groups(self, table):
        fields = self.create(grant_items=self.ITEMS, tenant_wide=True)

        self.share.assert_called_once_with(self.session, mcp_id=42, tenant_id="tenant1", actor_id="user1")
        self.replace.assert_not_called()
        assert (fields["group_ids"], fields["ingroup_permission"]) == ("7,8", PERMISSION_READ)

    def test_a_refused_grant_ends_the_create_with_an_error(self, table):
        self.replace.side_effect = GrantRejected("unknown group")

        with pytest.raises(GrantRejected, match="unknown group"):
            self.create(grant_items=self.ITEMS)

        # The session's context manager receives the error, which rolls the record back with the grant.
        assert isinstance(self.context.__exit__.call_args.args[1], GrantRejected)

    # --- update ---

    def test_an_update_without_grant_information_leaves_the_grants_alone(self, table):
        fields = self.update(group_ids="2,4", ingroup_permission="EDIT")

        self.query.with_for_update.assert_not_called()
        self.replace.assert_not_called()
        assert (fields["group_ids"], fields["ingroup_permission"]) == ("2,4", "EDIT")

    def test_the_grants_are_replaced_after_the_row_is_locked(self, table):
        steps = MagicMock()
        steps.attach_mock(self.locked_row.first, "lock_row")
        steps.attach_mock(self.replace, "write_grant")

        fields = self.update(grant_items=[(9, "edit")])

        assert [name for name, _args, _kwargs in steps.mock_calls] == ["lock_row", "write_grant"]
        assert self.replace.call_args.kwargs == {
            "mcp_id": 7, "tenant_id": "tid", "actor_id": "uid", "items": [(9, "edit")],
        }
        assert self.replace.call_args.args == (self.session,)
        assert (fields["group_ids"], fields["ingroup_permission"]) == ("9", PERMISSION_EDIT)

    def test_the_grant_summary_replaces_the_legacy_fields_of_the_same_request(self, table):
        fields = self.update(grant_items=[(9, "view")], group_ids="2,4", ingroup_permission="EDIT")

        assert (fields["group_ids"], fields["ingroup_permission"]) == ("9", PERMISSION_READ)

    def test_no_grant_is_written_for_a_record_that_does_not_exist(self, table):
        self.locked_row.first.return_value = None

        assert self.update(grant_items=[(9, "edit")]) is None

        self.replace.assert_not_called()
        self.query.filter.return_value.update.assert_not_called()

    def test_a_refused_grant_changes_no_field_of_the_record(self, table):
        self.replace.side_effect = GrantRejected("unknown group")

        with pytest.raises(GrantRejected, match="unknown group"):
            self.update(grant_items=self.ITEMS)

        self.query.filter.return_value.update.assert_not_called()

    # --- delete ---

    def test_deleting_a_record_removes_its_grants(self, table):
        delete_mcp_record_by_id(mcp_id=7, tenant_id="tid", user_id="uid")

        self.remove_grant.assert_called_once_with(
            self.session, tenant_id="tid", resource_type=ResourceType.MCP, resource_id="7",
        )
        self.query.filter.return_value.update.assert_called_once_with({"delete_flag": "Y", "updated_by": "uid"})

    def test_deleting_by_name_and_url_removes_the_grants_of_every_matching_record(self, table):
        rows = self.query.filter.return_value
        rows.all.return_value = [SimpleNamespace(mcp_id=3), SimpleNamespace(mcp_id=5)]

        delete_mcp_record_by_name_and_url("svc", "http://srv/mcp", "tid", "uid")

        assert self.removed_grants() == ["3", "5"]
        assert all(call.kwargs["tenant_id"] == "tid" for call in self.remove_grant.call_args_list)
        rows.update.assert_called_once_with({"delete_flag": "Y", "updated_by": "uid"})

    def test_deleting_by_container_removes_the_grants_of_every_matching_record(self, table):
        rows = self.query.filter.return_value
        rows.all.return_value = [SimpleNamespace(mcp_id=3), SimpleNamespace(mcp_id=5)]

        delete_mcp_record_by_container_id("cid", "tid", "uid")

        assert self.removed_grants() == ["3", "5"]
        rows.update.assert_called_once_with({"delete_flag": "Y", "updated_by": "uid"})

    def test_a_delete_that_matches_no_record_removes_no_grant(self, table):
        self.query.filter.return_value.all.return_value = []

        delete_mcp_record_by_name_and_url("svc", "http://srv/mcp", "tid", "uid")
        delete_mcp_record_by_container_id("cid", "tid", "uid")

        self.remove_grant.assert_not_called()


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
