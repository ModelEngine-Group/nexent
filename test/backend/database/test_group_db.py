# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
from test.common.contract_stubs import install_shared_contract_stub
from test.common.contract_stubs import install_business_constant_stubs
import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../.."))

import pytest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock, patch


@pytest.fixture(autouse=True)
def _default_system_configuration(monkeypatch):
    from management.db.identity import group
    from test.backend.configuration.helpers import system_config_snapshot

    monkeypatch.setattr(group, "get_config_snapshot", lambda: system_config_snapshot())

# First mock the consts module to avoid ModuleNotFoundError
consts_mock = MagicMock()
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

# Add the mocked consts module to sys.modules
sys.modules['consts'] = consts_mock
sys.modules['contracts.constants.environment'] = consts_mock.const
install_business_constant_stubs(consts_mock.const)

# Mock utils module
utils_mock = MagicMock()
utils_mock.auth_utils = MagicMock()
utils_mock.auth_utils.get_current_user_id_from_token = MagicMock(return_value="test_user_id")

# Mock str_utils module
str_utils_mock = MagicMock()


def mock_convert_string_to_list(s):
    """Mock implementation of convert_string_to_list that converts comma-separated string to int list"""
    if isinstance(s, str) and s:
        return [int(x.strip()) for x in s.split(',') if x.strip()]
    return []


str_utils_mock.convert_string_to_list = mock_convert_string_to_list
utils_mock.str_utils = str_utils_mock

# Add the mocked utils module to sys.modules
sys.modules['utils'] = utils_mock
sys.modules['management.services.permission.identity.session'] = utils_mock.auth_utils
sys.modules['management.utils.serialization'] = str_utils_mock

# Provide a stub for the `boto3` module so that it can be imported safely even
# if the testing environment does not have it available.
boto3_mock = MagicMock()
sys.modules['boto3'] = boto3_mock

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
db_models_mock.TenantGroupInfo = MagicMock()
db_models_mock.TenantGroupUser = MagicMock()

class MockTenantGroupInfo:
    def __init__(self, **kwargs):
        self.group_id = kwargs.get('group_id', 1)
        self.tenant_id = kwargs.get('tenant_id', 'test_tenant')
        self.group_name = kwargs.get('group_name', 'test_group')
        self.group_description = kwargs.get('group_description', 'test description')
        self.parent_group_id = kwargs.get('parent_group_id')
        self.group_path = kwargs.get('group_path')
        self.created_by = kwargs.get('created_by', 'test_user')
        self.updated_by = kwargs.get('updated_by', 'test_user')
        self.delete_flag = kwargs.get('delete_flag', 'N')
        self.create_time = kwargs.get('create_time', '2024-01-01 00:00:00')
        self.update_time = kwargs.get('update_time', '2024-01-01 00:00:00')

class MockTenantGroupUser:
    def __init__(self, **kwargs):
        self.group_user_id = kwargs.get('group_user_id', 1)
        self.group_id = kwargs.get('group_id', 1)
        self.user_id = kwargs.get('user_id', 'test_user')
        self.created_by = kwargs.get('created_by', 'test_user')
        self.updated_by = kwargs.get('updated_by', 'test_user')
        self.delete_flag = kwargs.get('delete_flag', 'N')
        self.create_time = kwargs.get('create_time', '2024-01-01 00:00:00')
        self.update_time = kwargs.get('update_time', '2024-01-01 00:00:00')


# Add the mocked db_models module to sys.modules
sys.modules['management.db.models'] = db_models_mock
sys.modules['infrastructure.rdb.account_record'] = db_models_mock

# Mock exceptions module, but keep the real exception classes reachable:
# later-collected test modules import contracts.errors.exceptions through this
# stub, and MagicMock exception attributes cannot be raised or caught.
import contracts.errors.exceptions as _real_exceptions
exceptions_mock = MagicMock()
for _name in dir(_real_exceptions):
    _obj = getattr(_real_exceptions, _name)
    if isinstance(_obj, type) and issubclass(_obj, BaseException):
        setattr(exceptions_mock, _name, _obj)
install_shared_contract_stub(exceptions_mock, 'exceptions')
install_shared_contract_stub(exceptions_mock, 'exceptions')

# Mock sqlalchemy module
sqlalchemy_mock = MagicMock()
sqlalchemy_mock.exc = MagicMock()

class MockSQLAlchemyError(Exception):
    pass

sqlalchemy_mock.exc.SQLAlchemyError = MockSQLAlchemyError

# Add the mocked sqlalchemy module to sys.modules
sys.modules['sqlalchemy'] = sqlalchemy_mock
sys.modules['sqlalchemy.exc'] = sqlalchemy_mock.exc

# Now we can safely import the module under test
from management.db.identity.group import query_groups, query_groups_by_tenant, add_group, modify_group, remove_group, remove_group_users, add_user_to_group, remove_user_from_group, remove_user_from_all_groups, query_group_users, query_groups_by_user, query_group_ids_by_user, check_user_in_group, count_group_users, check_group_name_exists, query_groups_by_users, query_group_ids_by_user_in_tenant, filter_tenant_group_ids, query_group_tree, check_sibling_name_exists, move_group_subtree, count_active_children, query_group_ids_by_users, remove_group_subtrees


@pytest.fixture
def hierarchy_errors(monkeypatch):
    """Bind real exception classes into the module for hierarchy rejections.

    The shared contract stub exposes MagicMock exception attributes, so tests
    follow the same local-class pattern as the tenant-limit tests.
    """
    from management.db.identity import group as module

    class NotFoundError(Exception):
        pass

    class ValidationFailure(Exception):
        pass

    monkeypatch.setattr(module, "NotFoundException", NotFoundError)
    monkeypatch.setattr(module, "ValidationError", ValidationFailure)
    return NotFoundError, ValidationFailure


def _make_query(first=None, count=0, update=0, all_rows=None):
    """Build a session.query() mock whose filter() chain serves one purpose.

    filter() is self-chaining because the code under test appends parent-scope
    and exclusion filters before calling first()/count()/update()/all().
    """
    query_obj = MagicMock()
    filtered = MagicMock()
    filtered.filter.return_value = filtered
    filtered.first.return_value = first
    filtered.count.return_value = count
    filtered.update.return_value = update
    filtered.all.return_value = all_rows if all_rows is not None else []
    filtered.order_by.return_value.all.return_value = all_rows if all_rows is not None else []
    query_obj.filter.return_value = filtered
    return query_obj, filtered


def _install_session(monkeypatch, session):
    """Route the module's get_db_session() to a mock context yielding session."""
    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.group.get_db_session", lambda: mock_ctx)
    return mock_ctx


@pytest.fixture
def mock_session():
    """Create mock database session"""
    mock_session = MagicMock()
    mock_query = MagicMock()
    mock_session.query.return_value = mock_query
    return mock_session, mock_query


def test_get_group_by_id_success(monkeypatch, mock_session):
    """Test successfully retrieving group by ID"""
    session, query = mock_session

    mock_group = MockTenantGroupInfo()
    mock_group.group_id = 123
    mock_group.group_name = "test_group"

    mock_filter = MagicMock()
    mock_filter.all.return_value = [mock_group]
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.group.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr("management.db.identity.group.as_dict", lambda obj: obj.__dict__)

    result = query_groups(123)

    assert result is not None
    assert result["group_id"] == 123
    assert result["group_name"] == "test_group"


def test_get_group_by_id_not_found(monkeypatch, mock_session):
    """Test retrieving non-existent group"""
    session, query = mock_session

    mock_filter = MagicMock()
    mock_filter.first.return_value = None
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.group.get_db_session", lambda: mock_ctx)

    result = query_groups(999)

    assert result is None


def test_get_group_by_id_with_string_input(monkeypatch, mock_session):
    """Test retrieving groups by comma-separated string"""
    session, query = mock_session

    mock_group1 = MockTenantGroupInfo(group_id=1, group_name="group1")
    mock_group2 = MockTenantGroupInfo(group_id=2, group_name="group2")

    mock_filter = MagicMock()
    mock_filter.all.return_value = [mock_group1, mock_group2]
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr(
        "management.db.identity.group.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr("management.db.identity.group.as_dict",
                        lambda obj: obj.__dict__)

    result = query_groups("1,2")

    assert len(result) == 2
    assert result[0]["group_id"] == 1
    assert result[1]["group_id"] == 2


def test_get_group_by_id_with_list_input(monkeypatch, mock_session):
    """Test retrieving groups by list of IDs"""
    session, query = mock_session

    mock_group1 = MockTenantGroupInfo(group_id=1, group_name="group1")
    mock_group2 = MockTenantGroupInfo(group_id=3, group_name="group3")

    mock_filter = MagicMock()
    mock_filter.all.return_value = [mock_group1, mock_group2]
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr(
        "management.db.identity.group.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr("management.db.identity.group.as_dict",
                        lambda obj: obj.__dict__)

    result = query_groups([1, 3])

    assert len(result) == 2
    assert result[0]["group_id"] == 1
    assert result[1]["group_id"] == 3


def test_get_group_by_id_empty_string(monkeypatch, mock_session):
    """Test retrieving groups with empty string"""
    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = None
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr(
        "management.db.identity.group.get_db_session", lambda: mock_ctx)

    result = query_groups("")

    assert result == []


def test_get_group_by_id_empty_list(monkeypatch, mock_session):
    """Test retrieving groups with empty list"""
    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = None
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr(
        "management.db.identity.group.get_db_session", lambda: mock_ctx)

    result = query_groups([])

    assert result == []


def test_get_group_by_id_invalid_type():
    """Test get_group_by_id with invalid input type"""
    import pytest

    with pytest.raises(ValueError, match="group_id must be int, str, or List\\[int\\]"):
        query_groups(1.5)  # float is not supported


def test_get_groups_by_tenant_success_with_pagination(monkeypatch, mock_session):
    """Test retrieving groups by tenant with pagination"""
    session, query = mock_session

    mock_group1 = MockTenantGroupInfo(group_id=1, group_name="group1")
    mock_group2 = MockTenantGroupInfo(group_id=2, group_name="group2")

    # Mock the count query
    mock_count_filter = MagicMock()
    mock_count_filter.count.return_value = 2

    # Mock the paginated query chain
    mock_paginated_filter = MagicMock()
    mock_paginated_order_by = MagicMock()
    mock_paginated_offset = MagicMock()
    mock_paginated_limit = MagicMock()
    mock_paginated_limit.all.return_value = [mock_group1, mock_group2]
    mock_paginated_offset.limit.return_value = mock_paginated_limit
    mock_paginated_order_by.offset.return_value = mock_paginated_offset
    mock_paginated_filter.order_by.return_value = mock_paginated_order_by

    # Mock session.query to return different objects for different calls
    call_count = 0
    def mock_query(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 1:  # First call for count
            mock_q = MagicMock()
            mock_q.filter.return_value = mock_count_filter
            return mock_q
        else:  # Second call for paginated results
            mock_q = MagicMock()
            mock_q.filter.return_value = mock_paginated_filter
            return mock_q

    session.query = mock_query

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.group.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr("management.db.identity.group.as_dict", lambda obj: obj.__dict__)

    result = query_groups_by_tenant("test_tenant", page=1, page_size=10, sort_by="created_at", sort_order="desc")

    assert result["total"] == 2
    assert len(result["groups"]) == 2
    assert result["groups"][0]["group_name"] == "group1"
    assert result["groups"][1]["group_name"] == "group2"
    # Verify pagination was applied
    mock_paginated_order_by.offset.assert_called_once_with(0)  # (page-1) * page_size = (1-1) * 10 = 0
    mock_paginated_offset.limit.assert_called_once_with(10)


def test_query_groups_by_tenant_with_search(monkeypatch, mock_session):
    """Test applying a group-name search before counting and pagination."""
    session, _ = mock_session
    count_query = MagicMock()
    count_query.filter.return_value.count.return_value = 1
    result_query = MagicMock()
    filtered = MagicMock()
    ordered = MagicMock()
    offset = MagicMock()
    limit = MagicMock()
    limit.all.return_value = [MockTenantGroupInfo(group_id=1, group_name="Engineering")]
    offset.limit.return_value = limit
    ordered.offset.return_value = offset
    filtered.order_by.return_value = ordered
    result_query.filter.return_value = filtered
    session.query = MagicMock(side_effect=[count_query, result_query])

    context = MagicMock()
    context.__enter__.return_value = session
    context.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.group.get_db_session", lambda: context)
    monkeypatch.setattr("management.db.identity.group.as_dict", lambda obj: obj.__dict__)

    result = query_groups_by_tenant("test_tenant", 1, 10, search="eng")

    assert result["total"] == 1
    assert result["groups"][0]["group_name"] == "Engineering"
    assert count_query.filter.call_args.args[-1] is not None


def test_get_groups_by_tenant_success_without_pagination(monkeypatch, mock_session):
    """Test retrieving groups by tenant without pagination (returns all data)"""
    session, query = mock_session

    mock_group1 = MockTenantGroupInfo(group_id=1, group_name="group1")
    mock_group2 = MockTenantGroupInfo(group_id=2, group_name="group2")
    mock_group3 = MockTenantGroupInfo(group_id=3, group_name="group3")

    # Mock the count query
    mock_count_filter = MagicMock()
    mock_count_filter.count.return_value = 3

    # Mock the query chain without pagination
    mock_filter = MagicMock()
    mock_order_by = MagicMock()
    mock_order_by.all.return_value = [mock_group1, mock_group2, mock_group3]
    mock_filter.order_by.return_value = mock_order_by

    # Mock session.query to return different objects for different calls
    call_count = 0
    def mock_query(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 1:  # First call for count
            mock_q = MagicMock()
            mock_q.filter.return_value = mock_count_filter
            return mock_q
        else:  # Second call for results
            mock_q = MagicMock()
            mock_q.filter.return_value = mock_filter
            return mock_q

    session.query = mock_query

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.group.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr("management.db.identity.group.as_dict", lambda obj: obj.__dict__)

    result = query_groups_by_tenant("test_tenant", page=None, page_size=None)

    assert result["total"] == 3
    assert len(result["groups"]) == 3
    assert result["groups"][0]["group_name"] == "group1"
    assert result["groups"][1]["group_name"] == "group2"
    assert result["groups"][2]["group_name"] == "group3"
    # Verify .all() was called (no pagination)
    mock_order_by.all.assert_called_once()


def test_get_groups_by_tenant_with_asc_sort(monkeypatch, mock_session):
    """Test retrieving groups by tenant with ascending sort order"""
    session, query = mock_session

    mock_group1 = MockTenantGroupInfo(group_id=1, group_name="group1")
    mock_group2 = MockTenantGroupInfo(group_id=2, group_name="group2")

    # Mock the count query
    mock_count_filter = MagicMock()
    mock_count_filter.count.return_value = 2

    # Mock the paginated query chain
    mock_paginated_filter = MagicMock()
    mock_paginated_order_by = MagicMock()
    mock_paginated_offset = MagicMock()
    mock_paginated_limit = MagicMock()
    mock_paginated_limit.all.return_value = [mock_group1, mock_group2]
    mock_paginated_offset.limit.return_value = mock_paginated_limit
    mock_paginated_order_by.offset.return_value = mock_paginated_offset
    mock_paginated_filter.order_by.return_value = mock_paginated_order_by

    # Mock session.query to return different objects for different calls
    call_count = 0
    def mock_query(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 1:  # First call for count
            mock_q = MagicMock()
            mock_q.filter.return_value = mock_count_filter
            return mock_q
        else:  # Second call for paginated results
            mock_q = MagicMock()
            mock_q.filter.return_value = mock_paginated_filter
            return mock_q

    session.query = mock_query

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.group.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr("management.db.identity.group.as_dict", lambda obj: obj.__dict__)

    result = query_groups_by_tenant("test_tenant", page=1, page_size=10, sort_by="created_at", sort_order="asc")

    assert result["total"] == 2
    assert len(result["groups"]) == 2
    # Verify order_by was called with asc
    mock_paginated_filter.order_by.assert_called_once()


def test_get_groups_by_tenant_with_only_page_none(monkeypatch, mock_session):
    """Test retrieving groups by tenant when page is None but page_size is provided"""
    session, query = mock_session

    mock_group1 = MockTenantGroupInfo(group_id=1, group_name="group1")
    mock_group2 = MockTenantGroupInfo(group_id=2, group_name="group2")

    # Mock the count query
    mock_count_filter = MagicMock()
    mock_count_filter.count.return_value = 2

    # Mock the query chain without pagination (since page is None)
    mock_filter = MagicMock()
    mock_order_by = MagicMock()
    mock_order_by.all.return_value = [mock_group1, mock_group2]
    mock_filter.order_by.return_value = mock_order_by

    # Mock session.query to return different objects for different calls
    call_count = 0
    def mock_query(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 1:  # First call for count
            mock_q = MagicMock()
            mock_q.filter.return_value = mock_count_filter
            return mock_q
        else:  # Second call for results
            mock_q = MagicMock()
            mock_q.filter.return_value = mock_filter
            return mock_q

    session.query = mock_query

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.group.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr("management.db.identity.group.as_dict", lambda obj: obj.__dict__)

    result = query_groups_by_tenant("test_tenant", page=None, page_size=10)

    assert result["total"] == 2
    assert len(result["groups"]) == 2
    # Verify .all() was called (no pagination when page is None)
    mock_order_by.all.assert_called_once()


def test_get_groups_by_tenant_with_only_page_size_none(monkeypatch, mock_session):
    """Test retrieving groups by tenant when page_size is None but page is provided"""
    session, query = mock_session

    mock_group1 = MockTenantGroupInfo(group_id=1, group_name="group1")
    mock_group2 = MockTenantGroupInfo(group_id=2, group_name="group2")

    # Mock the count query
    mock_count_filter = MagicMock()
    mock_count_filter.count.return_value = 2

    # Mock the query chain without pagination (since page_size is None)
    mock_filter = MagicMock()
    mock_order_by = MagicMock()
    mock_order_by.all.return_value = [mock_group1, mock_group2]
    mock_filter.order_by.return_value = mock_order_by

    # Mock session.query to return different objects for different calls
    call_count = 0
    def mock_query(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 1:  # First call for count
            mock_q = MagicMock()
            mock_q.filter.return_value = mock_count_filter
            return mock_q
        else:  # Second call for results
            mock_q = MagicMock()
            mock_q.filter.return_value = mock_filter
            return mock_q

    session.query = mock_query

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.group.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr("management.db.identity.group.as_dict", lambda obj: obj.__dict__)

    result = query_groups_by_tenant("test_tenant", page=1, page_size=None)

    assert result["total"] == 2
    assert len(result["groups"]) == 2
    # Verify .all() was called (no pagination when page_size is None)
    mock_order_by.all.assert_called_once()


def test_get_groups_by_tenant_with_empty_result(monkeypatch, mock_session):
    """Test retrieving groups by tenant when no groups exist"""
    session, query = mock_session

    # Mock the count query
    mock_count_filter = MagicMock()
    mock_count_filter.count.return_value = 0

    # Mock the query chain
    mock_filter = MagicMock()
    mock_order_by = MagicMock()
    mock_order_by.all.return_value = []
    mock_filter.order_by.return_value = mock_order_by

    # Mock session.query to return different objects for different calls
    call_count = 0
    def mock_query(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 1:  # First call for count
            mock_q = MagicMock()
            mock_q.filter.return_value = mock_count_filter
            return mock_q
        else:  # Second call for results
            mock_q = MagicMock()
            mock_q.filter.return_value = mock_filter
            return mock_q

    session.query = mock_query

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.group.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr("management.db.identity.group.as_dict", lambda obj: obj.__dict__)

    result = query_groups_by_tenant("test_tenant", page=1, page_size=10)

    assert result["total"] == 0
    assert len(result["groups"]) == 0


def test_create_group_success(monkeypatch, mock_session):
    """Test successfully creating a top-level group with computed path"""
    session, query = mock_session
    session.add = MagicMock()
    # Sibling name check finds nothing; tenant count stays below the limit.
    # filter() self-chains because the sibling check appends a parent filter.
    query.filter.return_value.filter.return_value = query.filter.return_value
    query.filter.return_value.first.return_value = None
    query.filter.return_value.count.return_value = 0

    mock_group = MockTenantGroupInfo()
    mock_group.group_id = 123

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.group.get_db_session", lambda: mock_ctx)

    from unittest.mock import patch
    with patch('management.db.identity.group.TenantGroupInfo', return_value=mock_group) as mock_model:
        result = add_group(
            tenant_id="test_tenant",
            group_name="test_group",
            group_description="test description",
            created_by="test_user"
        )

    assert result == 123
    session.add.assert_called_once_with(mock_group)
    # One flush to obtain the ID, one to persist the computed path.
    assert session.flush.call_count == 2
    assert mock_group.group_path == "/123/"
    assert mock_model.call_args.kwargs["parent_group_id"] is None


def test_update_group_success(monkeypatch, mock_session):
    """Test successfully updating group; rename re-checks siblings under the tenant lock"""
    session, query = mock_session

    group_row = MockTenantGroupInfo(group_id=123, tenant_id="test_tenant", parent_group_id=None)
    group_query, _ = _make_query(first=group_row)
    sibling_query, _ = _make_query(first=None)
    update_query, update_filtered = _make_query(update=1)
    query.filter.side_effect = None
    session.query.side_effect = [group_query, sibling_query, update_query]

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.group.get_db_session", lambda: mock_ctx)

    result = modify_group(
        group_id=123,
        updates={"group_name": "new_name", "group_description": "new description"},
        updated_by="test_user"
    )

    assert result is True
    # The tenant advisory lock is taken before the sibling check and update.
    session.execute.assert_called_once()
    update_filtered.update.assert_called_once()


def test_soft_delete_group_success(monkeypatch, mock_session):
    """Test successfully soft deleting group"""
    session, query = mock_session

    # Setup query filter().update() chain
    mock_update = MagicMock()
    mock_update.return_value = 1  # 1 row affected
    mock_filter = MagicMock()
    mock_filter.update = mock_update
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.group.get_db_session", lambda: mock_ctx)

    result = remove_group(group_id=123, updated_by="test_user")

    assert result is True


def test_add_user_to_group_success(monkeypatch, mock_session):
    """Test successfully adding user to group"""
    session, _ = mock_session
    session.add = MagicMock()

    mock_group_user = MockTenantGroupUser()
    mock_group_user.group_user_id = 456

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.group.get_db_session", lambda: mock_ctx)

    from unittest.mock import patch
    with patch('management.db.identity.group.TenantGroupUser', return_value=mock_group_user):
        result = add_user_to_group(
            group_id=123,
            user_id="test_user",
            created_by="test_user"
        )

    assert result == 456
    session.add.assert_called_once_with(mock_group_user)
    session.flush.assert_called_once()


def test_remove_user_from_group_success(monkeypatch, mock_session):
    """Test successfully removing user from group"""
    session, query = mock_session

    # Setup query filter().update() chain
    mock_update = MagicMock()
    mock_update.return_value = 1  # 1 row affected
    mock_filter = MagicMock()
    mock_filter.update = mock_update
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.group.get_db_session", lambda: mock_ctx)

    result = remove_user_from_group(
        group_id=123,
        user_id="test_user",
        updated_by="test_user"
    )

    assert result is True


def test_get_group_users_success(monkeypatch, mock_session):
    """Test retrieving users in a group"""
    session, query = mock_session

    mock_user1 = MockTenantGroupUser(group_user_id=1, user_id="user1")
    mock_user2 = MockTenantGroupUser(group_user_id=2, user_id="user2")

    mock_filter = MagicMock()
    mock_filter.all.return_value = [mock_user1, mock_user2]
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.group.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr("management.db.identity.group.as_dict", lambda obj: obj.__dict__)

    result = query_group_users(123)

    assert len(result) == 2
    assert result[0]["user_id"] == "user1"
    assert result[1]["user_id"] == "user2"


def test_get_groups_by_user_success(monkeypatch, mock_session):
    """Test retrieving groups for a user"""
    session, query = mock_session

    mock_group1 = MockTenantGroupInfo(group_id=1, group_name="group1")
    mock_group2 = MockTenantGroupInfo(group_id=2, group_name="group2")

    # Mock the join query
    mock_join = MagicMock()
    mock_filter = MagicMock()
    mock_filter.all.return_value = [mock_group1, mock_group2]
    mock_join.filter.return_value = mock_filter
    query.join.return_value = mock_join

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.group.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr("management.db.identity.group.as_dict", lambda obj: obj.__dict__)

    result = query_groups_by_user("test_user")

    assert len(result) == 2
    assert result[0]["group_name"] == "group1"
    assert result[1]["group_name"] == "group2"


def test_get_group_ids_by_user_success(monkeypatch, mock_session):
    """Test retrieving group IDs for a user"""
    session, _ = mock_session

    # Create a mock query that returns tuples of group_ids
    mock_specific_query = MagicMock()
    mock_filter = MagicMock()
    mock_filter.all.return_value = [(1,), (2,), (3,)]
    mock_specific_query.filter.return_value = mock_filter

    def mock_query_func(*args, **kwargs):
        return mock_specific_query

    session.query = mock_query_func

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr(
        "management.db.identity.group.get_db_session", lambda: mock_ctx)

    result = query_group_ids_by_user("test_user")

    assert result == [1, 2, 3]


def test_is_user_in_group_true(monkeypatch, mock_session):
    """Test checking if user is in group - user is in group"""
    session, query = mock_session

    mock_group_user = MockTenantGroupUser()

    mock_filter = MagicMock()
    mock_filter.first.return_value = mock_group_user
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.group.get_db_session", lambda: mock_ctx)

    result = check_user_in_group("test_user", 123)

    assert result is True


def test_is_user_in_group_false(monkeypatch, mock_session):
    """Test checking if user is in group - user is not in group"""
    session, query = mock_session

    mock_filter = MagicMock()
    mock_filter.first.return_value = None
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.group.get_db_session", lambda: mock_ctx)

    result = check_user_in_group("test_user", 123)

    assert result is False


def test_get_group_user_count_success(monkeypatch, mock_session):
    """Test getting group user count"""
    session, _ = mock_session

    # Create a mock query that returns count
    mock_specific_query = MagicMock()
    mock_filter = MagicMock()
    mock_filter.count.return_value = 5
    mock_specific_query.filter.return_value = mock_filter

    def mock_query_func(*args, **kwargs):
        return mock_specific_query

    session.query = mock_query_func

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.group.get_db_session", lambda: mock_ctx)

    result = count_group_users(123)

    assert result == 5


def test_query_groups_by_tenant_with_pagination_page_2(monkeypatch, mock_session):
    """Test retrieving groups by tenant with pagination (page 2)"""
    session, query = mock_session

    mock_group1 = MockTenantGroupInfo(group_id=1, group_name="group1")
    mock_group2 = MockTenantGroupInfo(group_id=2, group_name="group2")

    # Mock the count query
    mock_count_filter = MagicMock()
    mock_count_filter.count.return_value = 2

    # Mock the paginated query chain
    mock_paginated_filter = MagicMock()
    mock_paginated_order_by = MagicMock()
    mock_paginated_offset = MagicMock()
    mock_paginated_limit = MagicMock()
    mock_paginated_limit.all.return_value = [mock_group1, mock_group2]
    mock_paginated_offset.limit.return_value = mock_paginated_limit
    mock_paginated_order_by.offset.return_value = mock_paginated_offset
    mock_paginated_filter.order_by.return_value = mock_paginated_order_by

    # Mock session.query to return different objects for different calls
    call_count = 0
    def mock_query(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 1:  # First call for count
            mock_q = MagicMock()
            mock_q.filter.return_value = mock_count_filter
            return mock_q
        else:  # Second call for paginated results
            mock_q = MagicMock()
            mock_q.filter.return_value = mock_paginated_filter
            return mock_q

    session.query = mock_query

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.group.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr("management.db.identity.group.as_dict", lambda obj: obj.__dict__)

    result = query_groups_by_tenant("test_tenant", page=2, page_size=10, sort_by="created_at", sort_order="desc")

    # Verify pagination parameters were used correctly
    mock_paginated_order_by.offset.assert_called_with(10)  # (page-1) * page_size = (2-1) * 10 = 10
    mock_paginated_offset.limit.assert_called_with(10)

    assert result["total"] == 2
    assert len(result["groups"]) == 2
    assert result["groups"][0]["group_name"] == "group1"
    assert result["groups"][1]["group_name"] == "group2"


def test_modify_group_no_updates_provided(monkeypatch, mock_session):
    """Test modifying group with no updates provided"""
    session, query = mock_session

    mock_update = MagicMock()
    mock_update.return_value = 1
    mock_filter = MagicMock()
    mock_filter.update = mock_update
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.group.get_db_session", lambda: mock_ctx)

    result = modify_group(group_id=123, updates={})

    assert result is True


def test_modify_group_no_rows_affected(monkeypatch, mock_session):
    """Test modifying group when no rows are affected"""
    session, query = mock_session

    group_row = MockTenantGroupInfo(group_id=999, tenant_id="test_tenant", parent_group_id=None)
    group_query, _ = _make_query(first=group_row)
    sibling_query, _ = _make_query(first=None)
    update_query, _ = _make_query(update=0)
    session.query.side_effect = [group_query, sibling_query, update_query]

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.group.get_db_session", lambda: mock_ctx)

    result = modify_group(group_id=999, updates={"group_name": "new_name"})

    assert result is False


def test_remove_group_no_rows_affected(monkeypatch, mock_session):
    """Test removing group when no rows are affected"""
    session, query = mock_session

    # First query: TenantGroupInfo
    mock_group_filter = MagicMock()
    mock_group_filter.update.return_value = 0  # No rows affected for TenantGroupInfo
    mock_group_filter.filter.return_value = mock_group_filter

    # Second query: TenantGroupUser
    mock_user_filter = MagicMock()
    mock_user_filter.update.return_value = 0
    mock_user_filter.filter.return_value = mock_user_filter

    # Setup session.query() to return different mocks for different model classes
    query_call_count = [0]
    def query_call_side_effect(model_class):
        query_call_count[0] += 1
        if query_call_count[0] == 1:
            # First call: TenantGroupInfo
            return mock_group_filter
        else:
            # Second call: TenantGroupUser
            return mock_user_filter
    session.query.side_effect = query_call_side_effect

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.group.get_db_session", lambda: mock_ctx)

    result = remove_group(group_id=999, updated_by="test_user")

    assert result is False


def test_remove_group_success(monkeypatch, mock_session):
    """Test successfully removing group and its user relationships"""
    session, query = mock_session

    # First query: TenantGroupInfo - need filter() to return the same mock so update() works
    mock_group_filter = MagicMock()
    mock_group_filter.update.return_value = 1  # One row affected for TenantGroupInfo
    # Make filter() return the same mock so chained .update() works
    mock_group_filter.filter.return_value = mock_group_filter

    # Second query: TenantGroupUser
    mock_user_filter = MagicMock()
    mock_user_filter.update.return_value = 3  # Three user-group relationships removed
    mock_user_filter.filter.return_value = mock_user_filter

    # Setup session.query() to return different mocks for different model classes
    query_call_count = [0]
    def query_call_side_effect(model_class):
        query_call_count[0] += 1
        if query_call_count[0] == 1:
            # First call: TenantGroupInfo
            return mock_group_filter
        else:
            # Second call: TenantGroupUser
            return mock_user_filter
    session.query.side_effect = query_call_side_effect

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.group.get_db_session", lambda: mock_ctx)

    result = remove_group(group_id=123, updated_by="admin_user")

    assert result is True


def test_remove_user_from_group_no_rows_affected(monkeypatch, mock_session):
    """Test removing user from group when no rows are affected"""
    session, query = mock_session

    mock_update = MagicMock()
    mock_update.return_value = 0  # No rows affected
    mock_filter = MagicMock()
    mock_filter.update = mock_update
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.group.get_db_session", lambda: mock_ctx)

    result = remove_user_from_group(group_id=999, user_id="nonexistent_user", updated_by="test_user")

    assert result is False


def test_query_groups_by_user_no_groups(monkeypatch, mock_session):
    """Test retrieving groups for user when user has no groups"""
    session, query = mock_session

    mock_join = MagicMock()
    mock_filter = MagicMock()
    mock_filter.all.return_value = []
    mock_join.filter.return_value = mock_filter
    query.join.return_value = mock_join

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.group.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr("management.db.identity.group.as_dict", lambda obj: obj.__dict__)

    result = query_groups_by_user("user_with_no_groups")

    assert result == []


def test_query_group_ids_by_user_no_groups(monkeypatch, mock_session):
    """Test retrieving group IDs for user when user has no groups"""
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
    monkeypatch.setattr("management.db.identity.group.get_db_session", lambda: mock_ctx)

    result = query_group_ids_by_user("user_with_no_groups")

    assert result == []


def test_remove_user_from_all_groups_success(monkeypatch, mock_session):
    """Test successfully removing user from all groups"""
    session, query = mock_session

    # Setup query.filter().update() chain for TenantGroupUser
    mock_update = MagicMock()
    mock_update.return_value = 3  # 3 group memberships removed
    mock_filter = MagicMock()
    mock_filter.update = mock_update
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.group.get_db_session", lambda: mock_ctx)

    result = remove_user_from_all_groups(
        user_id="test_user",
        removed_by="admin_user"
    )

    assert result == 3
    # Verify the filter was called
    query.filter.assert_called_once()
    # Verify update was called with correct parameters
    mock_update.assert_called_once_with({
        "delete_flag": "Y",
        "updated_by": "admin_user",
        "update_time": "NOW()"
    })


def test_remove_user_from_all_groups_no_memberships(monkeypatch, mock_session):
    """Test removing user from all groups when user has no group memberships"""
    session, query = mock_session

    # Setup query.filter().update() chain
    mock_update = MagicMock()
    mock_update.return_value = 0  # No rows affected
    mock_filter = MagicMock()
    mock_filter.update = mock_update
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.group.get_db_session", lambda: mock_ctx)

    result = remove_user_from_all_groups(
        user_id="user_with_no_groups",
        removed_by="admin_user"
    )

    assert result == 0
    # Verify update was still called even with 0 affected rows
    mock_update.assert_called_once_with({
        "delete_flag": "Y",
        "updated_by": "admin_user",
        "update_time": "NOW()"
    })


def test_remove_user_from_all_groups_database_error(monkeypatch, mock_session):
    """Test database error handling for remove_user_from_all_groups"""
    session, query = mock_session

    # Setup query.filter() to raise an error
    query.filter.side_effect = MockSQLAlchemyError("Database connection failed")

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.group.get_db_session", lambda: mock_ctx)

    with pytest.raises(MockSQLAlchemyError, match="Database connection failed"):
        remove_user_from_all_groups(
            user_id="test_user",
            removed_by="admin_user"
        )


def test_database_error_handling(monkeypatch, mock_session):
    """Test database error handling"""
    session, query = mock_session
    query.filter.side_effect = MockSQLAlchemyError("Database error")

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.group.get_db_session", lambda: mock_ctx)

    with pytest.raises(MockSQLAlchemyError, match="Database error"):
        query_groups(123)


def test_check_group_name_exists_found(monkeypatch, mock_session):
    """Test checking group name exists - name found"""
    session, query = mock_session

    # Mock finding a group with the same name
    mock_group = MockTenantGroupInfo(group_id=1, group_name="test_group")

    mock_filter = MagicMock()
    mock_filter.first.return_value = mock_group
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.group.get_db_session", lambda: mock_ctx)

    result = check_group_name_exists("test_tenant", "test_group")

    assert result is True
    # Verify the filter was called
    query.filter.assert_called_once()


def test_check_group_name_exists_not_found(monkeypatch, mock_session):
    """Test checking group name exists - name not found"""
    session, query = mock_session

    # Mock not finding any group with the same name
    mock_filter = MagicMock()
    mock_filter.first.return_value = None
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.group.get_db_session", lambda: mock_ctx)

    result = check_group_name_exists("test_tenant", "new_group")

    assert result is False


def test_check_group_name_exists_with_exclusion(monkeypatch, mock_session):
    """Test checking group name exists - exclude specific group ID"""
    session, query = mock_session

    # Pin the module's model reference to the test double: in combined runs an
    # earlier test module may already have imported the real ORM class, and the
    # exclusion-expression assertion below compares against the double.
    monkeypatch.setattr("management.db.identity.group.TenantGroupInfo", db_models_mock.TenantGroupInfo)

    # Mock not finding any group (because the found group is excluded)
    mock_filter = MagicMock()
    mock_filter.first.return_value = None

    # Mock the chain for .filter().filter()
    mock_inner_filter = MagicMock()
    mock_inner_filter.first.return_value = None
    mock_filter.filter.return_value = mock_inner_filter

    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.group.get_db_session", lambda: mock_ctx)

    # When updating group 1 to name "test_group", exclude group 1
    result = check_group_name_exists("test_tenant", "test_group", exclude_group_id=1)

    assert result is False
    # Verify filter().filter() was called (second filter for exclusion)
    mock_filter.filter.assert_called_once_with(
        db_models_mock.TenantGroupInfo.group_id != 1
    )


def test_check_group_name_exists_database_error(monkeypatch, mock_session):
    """Test checking group name exists - database error"""
    session, query = mock_session

    query.filter.side_effect = MockSQLAlchemyError("Database error")

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.group.get_db_session", lambda: mock_ctx)

    with pytest.raises(MockSQLAlchemyError, match="Database error"):
        check_group_name_exists("test_tenant", "test_group")


def test_remove_group_users_success(monkeypatch, mock_session):
    """Test successfully removing all users from a group"""
    session, query = mock_session

    mock_filter = MagicMock()
    mock_filter.update.return_value = 5  # Five user-group relationships removed
    mock_filter.filter.return_value = mock_filter

    session.query.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.group.get_db_session", lambda: mock_ctx)

    result = remove_group_users(group_id=123, removed_by="admin_user")

    assert result == 5


def test_remove_group_users_no_rows_affected(monkeypatch, mock_session):
    """Test removing users from group when no relationships exist"""
    session, query = mock_session

    mock_filter = MagicMock()
    mock_filter.update.return_value = 0  # No rows affected
    mock_filter.filter.return_value = mock_filter

    session.query.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.group.get_db_session", lambda: mock_ctx)

    result = remove_group_users(group_id=999, removed_by="admin_user")

    assert result == 0


def test_query_groups_by_users_success(monkeypatch, mock_session):
    """Test batch querying group names for multiple users"""
    session, _ = mock_session

    # Mock query(TGUser.user_id, TGInfo.group_name).join(...).filter(...).all()
    mock_join = MagicMock()
    mock_filter = MagicMock()
    mock_filter.all.return_value = [
        ("user1", "engineering"),
        ("user1", "qa"),
        ("user2", "engineering"),
    ]
    mock_join.filter.return_value = mock_filter
    mock_query = MagicMock()
    mock_query.join.return_value = mock_join
    session.query.return_value = mock_query

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.group.get_db_session", lambda: mock_ctx)

    result = query_groups_by_users(["user1", "user2", "user3"])

    assert result["user1"] == ["engineering", "qa"]
    assert result["user2"] == ["engineering"]
    # user3 had no group memberships in the query results
    assert result["user3"] == []


def test_query_groups_by_users_empty_input():
    """Test batch querying with empty user list returns empty dict"""
    result = query_groups_by_users([])

    assert result == {}


def test_query_groups_by_users_no_memberships(monkeypatch, mock_session):
    """Test batch querying when none of the users have group memberships"""
    session, _ = mock_session

    mock_join = MagicMock()
    mock_filter = MagicMock()
    mock_filter.all.return_value = []
    mock_join.filter.return_value = mock_filter
    mock_query = MagicMock()
    mock_query.join.return_value = mock_join
    session.query.return_value = mock_query

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.group.get_db_session", lambda: mock_ctx)

    result = query_groups_by_users(["user1", "user2"])

    assert result == {"user1": [], "user2": []}


# ──────────────────────────────────────────────────────────────────────────────
# Tests for query_group_ids_by_user_in_tenant
# ──────────────────────────────────────────────────────────────────────────────

def test_query_group_ids_by_user_in_tenant_success(monkeypatch, mock_session):
    """Test successfully retrieving group IDs for a user within a tenant"""
    session, query = mock_session

    # Build the join chain: session.query().join().filter().all()
    mock_join_result = MagicMock()
    mock_filter_result = MagicMock()
    mock_filter_result.all.return_value = [(10,), (20,), (30,)]
    mock_join_result.filter.return_value = mock_filter_result
    mock_query_obj = MagicMock()
    mock_query_obj.join.return_value = mock_join_result

    session.query = MagicMock(return_value=mock_query_obj)

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.group.get_db_session", lambda: mock_ctx)

    result = query_group_ids_by_user_in_tenant("user_123", "tenant_abc")

    assert result == [10, 20, 30]
    mock_query_obj.join.assert_called_once()
    mock_join_result.filter.assert_called_once()


def test_query_group_ids_by_user_in_tenant_empty_user_id(monkeypatch, mock_session):
    """Test returns empty list when user_id is empty"""
    result = query_group_ids_by_user_in_tenant("", "tenant_abc")
    assert result == []


def test_query_group_ids_by_user_in_tenant_none_user_id(monkeypatch, mock_session):
    """Test returns empty list when user_id is None"""
    result = query_group_ids_by_user_in_tenant(None, "tenant_abc")
    assert result == []


def test_query_group_ids_by_user_in_tenant_empty_tenant_id(monkeypatch, mock_session):
    """Test returns empty list when tenant_id is empty"""
    result = query_group_ids_by_user_in_tenant("user_123", "")
    assert result == []


def test_query_group_ids_by_user_in_tenant_none_tenant_id(monkeypatch, mock_session):
    """Test returns empty list when tenant_id is None"""
    result = query_group_ids_by_user_in_tenant("user_123", None)
    assert result == []


def test_query_group_ids_by_user_in_tenant_no_results(monkeypatch, mock_session):
    """Test returns empty list when user has no groups in the tenant"""
    session, query = mock_session

    mock_join_result = MagicMock()
    mock_filter_result = MagicMock()
    mock_filter_result.all.return_value = []
    mock_join_result.filter.return_value = mock_filter_result
    mock_query_obj = MagicMock()
    mock_query_obj.join.return_value = mock_join_result

    session.query = MagicMock(return_value=mock_query_obj)

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.group.get_db_session", lambda: mock_ctx)

    result = query_group_ids_by_user_in_tenant("user_no_groups", "tenant_abc")

    assert result == []


def test_query_group_ids_by_user_in_tenant_delete_flag_filters_soft_deleted(monkeypatch, mock_session):
    """Test that delete_flag='N' filters are applied to both tables in the join"""
    session, query = mock_session

    mock_join_result = MagicMock()
    mock_filter_result = MagicMock()
    # Only rows where both tables have delete_flag='N' are returned
    mock_filter_result.all.return_value = [(42,)]
    mock_join_result.filter.return_value = mock_filter_result
    mock_query_obj = MagicMock()
    mock_query_obj.join.return_value = mock_join_result

    session.query = MagicMock(return_value=mock_query_obj)

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.group.get_db_session", lambda: mock_ctx)

    result = query_group_ids_by_user_in_tenant("user_1", "tenant_1")

    assert result == [42]
    # Verify filter was called (covers the 4 filter criteria including delete_flag checks)
    mock_join_result.filter.assert_called_once()


# ──────────────────────────────────────────────────────────────────────────────
# Tests for filter_tenant_group_ids
# ──────────────────────────────────────────────────────────────────────────────

def test_filter_tenant_group_ids_success(monkeypatch, mock_session):
    """Test filtering group IDs returns only those belonging to the tenant"""
    session, query = mock_session

    mock_filter_result = MagicMock()
    mock_filter_result.all.return_value = [(1,), (3,)]
    mock_query_obj = MagicMock()
    mock_query_obj.filter.return_value = mock_filter_result

    session.query = MagicMock(return_value=mock_query_obj)

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.group.get_db_session", lambda: mock_ctx)

    result = filter_tenant_group_ids([1, 2, 3], "tenant_abc")

    assert result == [1, 3]
    mock_query_obj.filter.assert_called_once()


def test_filter_tenant_group_ids_empty_group_ids_list(monkeypatch, mock_session):
    """Test returns empty list when group_ids is an empty list"""
    result = filter_tenant_group_ids([], "tenant_abc")
    assert result == []


def test_filter_tenant_group_ids_none_group_ids(monkeypatch, mock_session):
    """Test returns empty list when group_ids is None"""
    result = filter_tenant_group_ids(None, "tenant_abc")
    assert result == []


def test_filter_tenant_group_ids_empty_tenant_id(monkeypatch, mock_session):
    """Test returns empty list when tenant_id is empty"""
    result = filter_tenant_group_ids([1, 2, 3], "")
    assert result == []


def test_filter_tenant_group_ids_none_tenant_id(monkeypatch, mock_session):
    """Test returns empty list when tenant_id is None"""
    result = filter_tenant_group_ids([1, 2, 3], None)
    assert result == []


def test_filter_tenant_group_ids_no_matching_groups(monkeypatch, mock_session):
    """Test returns empty list when none of the group IDs belong to the tenant"""
    session, query = mock_session

    mock_filter_result = MagicMock()
    mock_filter_result.all.return_value = []
    mock_query_obj = MagicMock()
    mock_query_obj.filter.return_value = mock_filter_result

    session.query = MagicMock(return_value=mock_query_obj)

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.group.get_db_session", lambda: mock_ctx)

    result = filter_tenant_group_ids([998, 999], "nonexistent_tenant")

    assert result == []


def test_filter_tenant_group_ids_all_match(monkeypatch, mock_session):
    """Test returns all IDs when every group_id belongs to the tenant"""
    session, query = mock_session

    mock_filter_result = MagicMock()
    mock_filter_result.all.return_value = [(5,), (6,), (7,)]
    mock_query_obj = MagicMock()
    mock_query_obj.filter.return_value = mock_filter_result

    session.query = MagicMock(return_value=mock_query_obj)

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.group.get_db_session", lambda: mock_ctx)

    result = filter_tenant_group_ids([5, 6, 7], "tenant_xyz")

    assert result == [5, 6, 7]


def test_filter_tenant_group_ids_excludes_soft_deleted(monkeypatch, mock_session):
    """Test that delete_flag='N' filter excludes soft-deleted groups"""
    session, query = mock_session

    mock_filter_result = MagicMock()
    # Only active groups (delete_flag='N') are returned by the query
    mock_filter_result.all.return_value = [(1,)]
    mock_query_obj = MagicMock()
    mock_query_obj.filter.return_value = mock_filter_result

    session.query = MagicMock(return_value=mock_query_obj)

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.group.get_db_session", lambda: mock_ctx)

    # Group 2 is soft-deleted, so only group 1 is returned
    result = filter_tenant_group_ids([1, 2], "tenant_1")

    assert result == [1]
    mock_query_obj.filter.assert_called_once()


def test_create_group_rejects_tenant_group_limit(monkeypatch, mock_session):
    """A tenant cannot create more groups than its hard limit."""
    from management.db.identity import group as module

    class ResourceLimitError(Exception):
        pass

    session, query = mock_session
    query.filter.return_value.count.return_value = 1
    # Sibling name check must pass so the limit check is reached.
    query.filter.return_value.filter.return_value = query.filter.return_value
    query.filter.return_value.first.return_value = None
    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr(module, "get_db_session", lambda: mock_ctx)
    monkeypatch.setattr(module, "TenantResourceLimitError", ResourceLimitError)
    from test.backend.configuration.helpers import system_config_snapshot

    monkeypatch.setattr(module, "get_config_snapshot", lambda: system_config_snapshot(MAX_GROUPS_PER_TENANT=1))

    with pytest.raises(ResourceLimitError, match="group limit"):
        module.add_group("tenant-1", "group-2")


@pytest.mark.parametrize("current_count, should_reject", [(0, False), (1, True), (2, True)])
def test_group_limit_boundaries(monkeypatch, mock_session, current_count, should_reject):
    """Group creation is allowed below the cap and rejected at or above it."""
    from management.db.identity import group as module

    class ResourceLimitError(Exception):
        pass

    session, query = mock_session
    query.filter.return_value.count.return_value = current_count
    # Sibling name check must pass so the limit check is reached.
    query.filter.return_value.filter.return_value = query.filter.return_value
    query.filter.return_value.first.return_value = None
    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr(module, "get_db_session", lambda: mock_ctx)
    monkeypatch.setattr(module, "TenantResourceLimitError", ResourceLimitError)
    from test.backend.configuration.helpers import system_config_snapshot

    monkeypatch.setattr(module, "get_config_snapshot", lambda: system_config_snapshot(MAX_GROUPS_PER_TENANT=1))

    if should_reject:
        with pytest.raises(ResourceLimitError):
            module.add_group("tenant-1", "group-2")
    else:
        module.add_group("tenant-1", "group-1")


# ──────────────────────────────────────────────────────────────────────────────
# Tests for the group hierarchy: tree query, sibling names, add/move checks
# ──────────────────────────────────────────────────────────────────────────────

def test_query_group_tree_returns_all_active_rows(monkeypatch, mock_session):
    """Tree query returns every active row with hierarchy columns, creation order."""
    session, _ = mock_session
    row1 = MockTenantGroupInfo(group_id=1, group_name="root", parent_group_id=None, group_path="/1/")
    row2 = MockTenantGroupInfo(group_id=5, group_name="child", parent_group_id=1, group_path="/1/5/")
    tree_query, filtered = _make_query(all_rows=[row1, row2])
    session.query.side_effect = [tree_query]
    _install_session(monkeypatch, session)
    monkeypatch.setattr("management.db.identity.group.as_dict", lambda obj: obj.__dict__)

    result = query_group_tree("test_tenant")

    assert [r["group_id"] for r in result] == [1, 5]
    assert result[1]["parent_group_id"] == 1
    assert result[1]["group_path"] == "/1/5/"
    filtered.order_by.assert_called_once()


def test_check_sibling_name_exists_top_level(monkeypatch, mock_session):
    """Top-level scope adds the IS NULL parent filter."""
    session, _ = mock_session
    sibling_query, filtered = _make_query(first=MockTenantGroupInfo(group_id=2))
    session.query.side_effect = [sibling_query]
    _install_session(monkeypatch, session)

    assert check_sibling_name_exists("test_tenant", "dup", None) is True
    # Base filter plus the parent IS NULL filter.
    assert filtered.filter.call_count == 1


def test_check_sibling_name_exists_under_parent(monkeypatch, mock_session):
    """Child scope filters by the given parent ID."""
    session, _ = mock_session
    sibling_query, filtered = _make_query(first=None)
    session.query.side_effect = [sibling_query]
    _install_session(monkeypatch, session)

    assert check_sibling_name_exists("test_tenant", "dup", 5) is False
    assert filtered.filter.call_count == 1


def test_check_sibling_name_exists_with_exclusion(monkeypatch, mock_session):
    """Update scope excludes the group itself from the sibling check."""
    session, _ = mock_session
    sibling_query, filtered = _make_query(first=None)
    session.query.side_effect = [sibling_query]
    _install_session(monkeypatch, session)

    assert check_sibling_name_exists("test_tenant", "dup", 5, exclude_group_id=12) is False
    # Parent filter plus the exclusion filter.
    assert filtered.filter.call_count == 2


def test_add_group_with_parent_writes_path(monkeypatch, mock_session, hierarchy_errors):
    """Child path is the parent path plus the new group ID."""
    session, _ = mock_session
    parent = MockTenantGroupInfo(group_id=5, tenant_id="test_tenant", group_path="/1/5/")
    parent_query, _ = _make_query(first=parent)
    sibling_query, _ = _make_query(first=None)
    count_query, _ = _make_query(count=3)
    session.query.side_effect = [parent_query, sibling_query, count_query]
    _install_session(monkeypatch, session)

    new_group = MockTenantGroupInfo(group_id=12)
    with patch('management.db.identity.group.TenantGroupInfo', return_value=new_group) as mock_model:
        result = add_group("test_tenant", "child", created_by="admin", parent_group_id=5)

    assert result == 12
    assert new_group.group_path == "/1/5/12/"
    assert mock_model.call_args.kwargs["parent_group_id"] == 5
    assert session.flush.call_count == 2


def test_add_group_parent_not_found(monkeypatch, mock_session, hierarchy_errors):
    """Missing parent is rejected before any insert."""
    not_found, _ = hierarchy_errors
    session, _ = mock_session
    parent_query, _ = _make_query(first=None)
    session.query.side_effect = [parent_query]
    _install_session(monkeypatch, session)

    with pytest.raises(not_found, match="Parent group 99 not found"):
        add_group("test_tenant", "child", parent_group_id=99)
    session.add.assert_not_called()


def test_add_group_parent_cross_tenant(monkeypatch, mock_session, hierarchy_errors):
    """A parent from another tenant is rejected."""
    _, validation = hierarchy_errors
    session, _ = mock_session
    parent = MockTenantGroupInfo(group_id=5, tenant_id="other_tenant", group_path="/5/")
    parent_query, _ = _make_query(first=parent)
    session.query.side_effect = [parent_query]
    _install_session(monkeypatch, session)

    with pytest.raises(validation, match="does not belong to tenant"):
        add_group("test_tenant", "child", parent_group_id=5)
    session.add.assert_not_called()


def test_add_group_sibling_duplicate(monkeypatch, mock_session, hierarchy_errors):
    """A sibling with the same name under the parent is rejected."""
    _, validation = hierarchy_errors
    session, _ = mock_session
    parent = MockTenantGroupInfo(group_id=5, tenant_id="test_tenant", group_path="/1/5/")
    parent_query, _ = _make_query(first=parent)
    sibling_query, _ = _make_query(first=MockTenantGroupInfo(group_id=6, group_name="child"))
    session.query.side_effect = [parent_query, sibling_query]
    _install_session(monkeypatch, session)

    with pytest.raises(validation, match="already exists under this parent"):
        add_group("test_tenant", "child", parent_group_id=5)
    session.add.assert_not_called()


def test_add_group_rejects_sixth_level(monkeypatch, mock_session, hierarchy_errors):
    """A level-5 parent cannot take another child."""
    _, validation = hierarchy_errors
    session, _ = mock_session
    parent = MockTenantGroupInfo(group_id=5, tenant_id="test_tenant", group_path="/1/2/3/4/5/")
    parent_query, _ = _make_query(first=parent)
    sibling_query, _ = _make_query(first=None)
    session.query.side_effect = [parent_query, sibling_query]
    _install_session(monkeypatch, session)

    with pytest.raises(validation, match="cannot exceed 5 levels"):
        add_group("test_tenant", "child", parent_group_id=5)
    session.add.assert_not_called()


def test_add_group_forwards_external_session(monkeypatch):
    """With db_session the caller's session is used for every write."""
    from management.db.identity import group as module

    external = MagicMock()
    external_filtered = external.query.return_value.filter.return_value
    external_filtered.filter.return_value = external_filtered
    external_filtered.first.return_value = None
    external_filtered.count.return_value = 0
    captured = {}

    @contextmanager
    def fake_ctx(db_session=None):
        captured["arg"] = db_session
        yield db_session if db_session is not None else external

    monkeypatch.setattr(module, "get_db_session", fake_ctx)
    new_group = MockTenantGroupInfo(group_id=12)
    with patch.object(module, "TenantGroupInfo", return_value=new_group):
        result = module.add_group("test_tenant", "child", db_session=external)

    assert result == 12
    assert captured["arg"] is external
    external.add.assert_called_once_with(new_group)
    assert external.flush.call_count == 2


def test_move_group_subtree_success(monkeypatch, mock_session, hierarchy_errors):
    """Move updates self plus active descendants in one UPDATE under the lock."""
    session, _ = mock_session
    group = MockTenantGroupInfo(group_id=5, tenant_id="test_tenant", group_name="G", group_path="/1/5/")
    parent = MockTenantGroupInfo(group_id=2, tenant_id="test_tenant", group_path="/2/")
    child = MockTenantGroupInfo(group_id=12, group_path="/1/5/12/")
    group_query, _ = _make_query(first=group)
    parent_query, _ = _make_query(first=parent)
    sibling_query, _ = _make_query(first=None)
    subtree_query, _ = _make_query(all_rows=[group, child])
    update_query, update_filtered = _make_query(update=2)
    session.query.side_effect = [group_query, parent_query, sibling_query, subtree_query, update_query]
    _install_session(monkeypatch, session)

    result = move_group_subtree(5, 2, updated_by="admin")

    assert result == 2
    session.execute.assert_called_once()  # tenant advisory lock
    update_filtered.update.assert_called_once()
    values = update_filtered.update.call_args.args[0]
    assert set(values) == {"group_path", "parent_group_id", "updated_by"}
    assert values["updated_by"] == "admin"
    assert update_filtered.update.call_args.kwargs["synchronize_session"] is False
    # The UPDATE filters tenant, active rows and the subtree path prefix.
    assert len(update_query.filter.call_args.args) == 3


def test_move_group_subtree_to_top_level(monkeypatch, mock_session, hierarchy_errors):
    """Explicit None parent moves the subtree to top level without a parent query."""
    session, _ = mock_session
    group = MockTenantGroupInfo(group_id=5, tenant_id="test_tenant", group_name="G", group_path="/1/5/")
    child = MockTenantGroupInfo(group_id=12, group_path="/1/5/12/")
    group_query, _ = _make_query(first=group)
    sibling_query, _ = _make_query(first=None)
    subtree_query, _ = _make_query(all_rows=[group, child])
    update_query, _ = _make_query(update=2)
    session.query.side_effect = [group_query, sibling_query, subtree_query, update_query]
    _install_session(monkeypatch, session)

    result = move_group_subtree(5, None, updated_by="admin")

    assert result == 2


def test_move_group_subtree_group_not_found(monkeypatch, mock_session, hierarchy_errors):
    """Missing group is rejected."""
    not_found, _ = hierarchy_errors
    session, _ = mock_session
    group_query, _ = _make_query(first=None)
    session.query.side_effect = [group_query]
    _install_session(monkeypatch, session)

    with pytest.raises(not_found, match="Group 5 not found"):
        move_group_subtree(5, 2)


def test_move_group_subtree_parent_not_found(monkeypatch, mock_session, hierarchy_errors):
    """Missing new parent is rejected."""
    not_found, _ = hierarchy_errors
    session, _ = mock_session
    group = MockTenantGroupInfo(group_id=5, tenant_id="test_tenant", group_path="/1/5/")
    group_query, _ = _make_query(first=group)
    parent_query, _ = _make_query(first=None)
    session.query.side_effect = [group_query, parent_query]
    _install_session(monkeypatch, session)

    with pytest.raises(not_found, match="Parent group 99 not found"):
        move_group_subtree(5, 99)


def test_move_group_subtree_parent_cross_tenant(monkeypatch, mock_session, hierarchy_errors):
    """A new parent from another tenant is rejected."""
    _, validation = hierarchy_errors
    session, _ = mock_session
    group = MockTenantGroupInfo(group_id=5, tenant_id="test_tenant", group_path="/1/5/")
    parent = MockTenantGroupInfo(group_id=2, tenant_id="other_tenant", group_path="/2/")
    group_query, _ = _make_query(first=group)
    parent_query, _ = _make_query(first=parent)
    session.query.side_effect = [group_query, parent_query]
    _install_session(monkeypatch, session)

    with pytest.raises(validation, match="does not belong to tenant"):
        move_group_subtree(5, 2)


def test_move_group_subtree_into_itself(monkeypatch, mock_session, hierarchy_errors):
    """Moving a group under itself is rejected."""
    _, validation = hierarchy_errors
    session, _ = mock_session
    group = MockTenantGroupInfo(group_id=5, tenant_id="test_tenant", group_path="/1/5/")
    group_query, _ = _make_query(first=group)
    session.query.side_effect = [group_query]
    _install_session(monkeypatch, session)

    with pytest.raises(validation, match="Cannot move a group under itself or its descendants"):
        move_group_subtree(5, 5)


def test_move_group_subtree_into_descendant(monkeypatch, mock_session, hierarchy_errors):
    """Moving a group under one of its descendants is rejected by prefix check."""
    _, validation = hierarchy_errors
    session, _ = mock_session
    group = MockTenantGroupInfo(group_id=5, tenant_id="test_tenant", group_path="/1/5/")
    parent = MockTenantGroupInfo(group_id=12, tenant_id="test_tenant", group_path="/1/5/12/")
    group_query, _ = _make_query(first=group)
    parent_query, _ = _make_query(first=parent)
    session.query.side_effect = [group_query, parent_query]
    _install_session(monkeypatch, session)

    with pytest.raises(validation, match="Cannot move a group under itself or its descendants"):
        move_group_subtree(5, 12)


def test_move_group_subtree_sibling_duplicate(monkeypatch, mock_session, hierarchy_errors):
    """A same-name group under the new parent is rejected (self excluded)."""
    _, validation = hierarchy_errors
    session, _ = mock_session
    group = MockTenantGroupInfo(group_id=5, tenant_id="test_tenant", group_name="G", group_path="/1/5/")
    parent = MockTenantGroupInfo(group_id=2, tenant_id="test_tenant", group_path="/2/")
    group_query, _ = _make_query(first=group)
    parent_query, _ = _make_query(first=parent)
    sibling_query, _ = _make_query(first=MockTenantGroupInfo(group_id=8, group_name="G"))
    session.query.side_effect = [group_query, parent_query, sibling_query]
    _install_session(monkeypatch, session)

    with pytest.raises(validation, match="already exists under this parent"):
        move_group_subtree(5, 2)


def test_move_group_subtree_depth_exceeded(monkeypatch, mock_session, hierarchy_errors):
    """Relocating a deep subtree under a level-4 parent exceeds the 5-level cap."""
    _, validation = hierarchy_errors
    session, _ = mock_session
    group = MockTenantGroupInfo(group_id=5, tenant_id="test_tenant", group_name="G", group_path="/1/5/")
    parent = MockTenantGroupInfo(group_id=2, tenant_id="test_tenant", group_path="/1/2/3/4/")
    rows = [
        MockTenantGroupInfo(group_id=5, group_path="/1/5/"),
        MockTenantGroupInfo(group_id=12, group_path="/1/5/12/"),
        MockTenantGroupInfo(group_id=13, group_path="/1/5/12/13/"),
    ]
    group_query, _ = _make_query(first=group)
    parent_query, _ = _make_query(first=parent)
    sibling_query, _ = _make_query(first=None)
    subtree_query, _ = _make_query(all_rows=rows)
    session.query.side_effect = [group_query, parent_query, sibling_query, subtree_query]
    _install_session(monkeypatch, session)

    with pytest.raises(validation, match="Move would exceed the 5-level limit"):
        move_group_subtree(5, 2)


def test_move_group_subtree_depth_boundary_allowed(monkeypatch, mock_session, hierarchy_errors):
    """A relocation landing exactly at level 5 is allowed."""
    session, _ = mock_session
    group = MockTenantGroupInfo(group_id=5, tenant_id="test_tenant", group_name="G", group_path="/1/5/")
    parent = MockTenantGroupInfo(group_id=2, tenant_id="test_tenant", group_path="/1/2/")
    rows = [
        MockTenantGroupInfo(group_id=5, group_path="/1/5/"),
        MockTenantGroupInfo(group_id=12, group_path="/1/5/12/"),
        MockTenantGroupInfo(group_id=13, group_path="/1/5/12/13/"),
    ]
    group_query, _ = _make_query(first=group)
    parent_query, _ = _make_query(first=parent)
    sibling_query, _ = _make_query(first=None)
    subtree_query, _ = _make_query(all_rows=rows)
    update_query, _ = _make_query(update=3)
    session.query.side_effect = [group_query, parent_query, sibling_query, subtree_query, update_query]
    _install_session(monkeypatch, session)

    assert move_group_subtree(5, 2) == 3


def test_count_active_children(monkeypatch, mock_session):
    """Child count only considers active rows."""
    session, _ = mock_session
    child_query, filtered = _make_query(count=2)
    session.query.side_effect = [child_query]
    _install_session(monkeypatch, session)

    assert count_active_children(5) == 2
    filtered.count.assert_called_once()


def test_query_group_ids_by_users_success(monkeypatch, mock_session):
    """Batch ID query mirrors the name query join and groups IDs per user."""
    session, _ = mock_session
    mock_join = MagicMock()
    mock_filter = MagicMock()
    mock_filter.all.return_value = [("user1", 10), ("user1", 20), ("user2", 10)]
    mock_join.filter.return_value = mock_filter
    mock_query = MagicMock()
    mock_query.join.return_value = mock_join
    session.query.return_value = mock_query
    _install_session(monkeypatch, session)

    result = query_group_ids_by_users(["user1", "user2", "user3"])

    assert result == {"user1": [10, 20], "user2": [10], "user3": []}


def test_query_group_ids_by_users_empty_input():
    """Empty user list returns an empty mapping without a query."""
    assert query_group_ids_by_users([]) == {}


def test_query_group_ids_by_users_no_memberships(monkeypatch, mock_session):
    """Users without memberships get empty ID lists."""
    session, _ = mock_session
    mock_join = MagicMock()
    mock_filter = MagicMock()
    mock_filter.all.return_value = []
    mock_join.filter.return_value = mock_filter
    mock_query = MagicMock()
    mock_query.join.return_value = mock_join
    session.query.return_value = mock_query
    _install_session(monkeypatch, session)

    assert query_group_ids_by_users(["user1", "user2"]) == {"user1": [], "user2": []}


# ──────────────────────────────────────────────────────────────────────────────
# Tests for renaming: lookup failure and the sibling check under the tenant lock
# ──────────────────────────────────────────────────────────────────────────────

def test_modify_group_rename_missing_group_returns_false(monkeypatch, mock_session):
    """Renaming a group without an active row reports failure without locking or writing."""
    session, _ = mock_session
    lookup_query, _ = _make_query(first=None)
    session.query.side_effect = [lookup_query]
    _install_session(monkeypatch, session)

    assert modify_group(123, {"group_name": "new_name"}, updated_by="test_user") is False

    assert session.query.call_count == 1
    session.execute.assert_not_called()


def test_modify_group_rename_sibling_duplicate_rejected(monkeypatch, mock_session, hierarchy_errors):
    """A same-name sibling under the same parent blocks the rename before the UPDATE."""
    _, validation = hierarchy_errors
    session, _ = mock_session
    group_row = MockTenantGroupInfo(group_id=123, tenant_id="test_tenant", parent_group_id=5)
    sibling = MockTenantGroupInfo(group_id=124, tenant_id="test_tenant", parent_group_id=5, group_name="new_name")
    lookup_query, _ = _make_query(first=group_row)
    sibling_query, _ = _make_query(first=sibling)
    session.query.side_effect = [lookup_query, sibling_query]
    _install_session(monkeypatch, session)

    with pytest.raises(validation, match="already exists under this parent"):
        modify_group(123, {"group_name": "new_name"}, updated_by="test_user")

    # The tenant advisory lock is taken for the check, but no UPDATE query follows.
    session.execute.assert_called_once()
    assert session.query.call_count == 2


# ──────────────────────────────────────────────────────────────────────────────
# Tests for the cascade batch delete: remove_group_subtrees
# ──────────────────────────────────────────────────────────────────────────────

def _hierarchy_row(group_id, group_path):
    """Build an active group row that carries only the hierarchy columns."""
    return MockTenantGroupInfo(group_id=group_id, group_path=group_path)


def _install_subtree_queries(session, roots, subtree, deleted, unbound):
    """Queue the roots lookup, the subtree scan and the two UPDATE queries."""
    roots_query, _ = _make_query(all_rows=roots)
    subtree_query, _ = _make_query(all_rows=subtree)
    delete_query, delete_filtered = _make_query(update=deleted)
    member_query, member_filtered = _make_query(update=unbound)
    session.query.side_effect = [roots_query, subtree_query, delete_query, member_query]
    return delete_filtered, member_filtered


@pytest.fixture
def model_mocks(monkeypatch):
    """Install private model doubles and expose the SQLAlchemy calls they record.

    The module-level doubles exist only when this file is imported on its own:
    a file collected earlier may already have loaded the real module, whose
    model class records nothing. Fresh doubles per test work in both orders.
    """
    from management.db.identity import group as module

    group_model, member_model, or_mock = MagicMock(), MagicMock(), MagicMock()
    monkeypatch.setattr(module, "TenantGroupInfo", group_model)
    monkeypatch.setattr(module, "TenantGroupUser", member_model)
    monkeypatch.setattr(module, "or_", or_mock)
    return SimpleNamespace(group=group_model, member=member_model, or_=or_mock)


def test_remove_group_subtrees_cascades_and_unbinds_members(monkeypatch, mock_session, model_mocks):
    """Roots, every active descendant and their memberships are removed in one transaction."""
    session, _ = mock_session
    root = _hierarchy_row(5, "/1/5/")
    child = _hierarchy_row(12, "/1/5/12/")
    grandchild = _hierarchy_row(13, "/1/5/12/13/")
    delete_filtered, member_filtered = _install_subtree_queries(
        session, [root], [root, child, grandchild], deleted=3, unbound=4
    )
    _install_session(monkeypatch, session)

    result = remove_group_subtrees([5], updated_by="admin")

    assert result == {"deleted_group_ids": [5, 12, 13], "deleted_count": 3, "unbound_member_count": 4}
    # Group lookup, subtree scan and group UPDATE read TenantGroupInfo; the
    # membership UPDATE switches to TenantGroupUser.
    assert [call.args[0] for call in session.query.call_args_list] == [
        model_mocks.group, model_mocks.group, model_mocks.group, model_mocks.member
    ]
    # Both UPDATE statements target the same collected groups.
    assert model_mocks.group.group_id.in_.call_args.args[0] == [5, 12, 13]
    assert model_mocks.member.group_id.in_.call_args.args[0] == [5, 12, 13]
    for filtered in (delete_filtered, member_filtered):
        assert filtered.update.call_args.args[0] == {"delete_flag": "Y", "updated_by": "admin"}
        assert filtered.update.call_args.kwargs["synchronize_session"] is False


def test_remove_group_subtrees_orders_roots_before_descendants(monkeypatch, mock_session):
    """Removed IDs are sorted by path depth then ID, whatever order the database returns rows in."""
    session, _ = mock_session
    # The scan deliberately answers deepest-first.
    _install_subtree_queries(
        session,
        roots=[_hierarchy_row(50, "/50/"), _hierarchy_row(5, "/5/")],
        subtree=[
            _hierarchy_row(13, "/5/12/13/"),
            _hierarchy_row(12, "/5/12/"),
            _hierarchy_row(50, "/50/"),
            _hierarchy_row(5, "/5/"),
        ],
        deleted=4,
        unbound=0,
    )
    _install_session(monkeypatch, session)

    result = remove_group_subtrees([50, 5])

    # Both selected roots come first; the descendant 12 follows the shallower
    # root 50 even though its ID is smaller.
    assert result["deleted_group_ids"] == [5, 50, 12, 13]
    assert result["deleted_count"] == 4
    assert result["unbound_member_count"] == 0


def test_remove_group_subtrees_builds_canonical_path_prefixes(monkeypatch, mock_session, model_mocks):
    """Each root contributes one "<path>%" prefix; a root without a stored path uses "/<id>/"."""
    session, _ = mock_session
    nested = _hierarchy_row(5, "/1/5/")
    lookalike = _hierarchy_row(50, "/1/50/")
    top_level = _hierarchy_row(3, "/3/")
    legacy_root = _hierarchy_row(9, None)
    roots = [nested, lookalike, top_level, legacy_root]
    _install_subtree_queries(session, roots, roots, deleted=4, unbound=0)
    _install_session(monkeypatch, session)

    result = remove_group_subtrees([5, 50, 3, 9])

    # The stored paths are used verbatim, so the look-alike keeps its own prefix
    # instead of being collected under "/1/5/".
    assert [call.args[0] for call in model_mocks.group.group_path.like.call_args_list] == [
        "/1/5/%", "/1/50/%", "/3/%", "/9/%"
    ]
    # One OR clause per root path, and the scan also keeps the requested IDs.
    assert len(model_mocks.or_.call_args.args) == 4
    assert model_mocks.group.group_id.in_.call_args_list[1].args[0] == [5, 50, 3, 9]
    # The fallback makes the legacy row a level-1 group ordered after root 3 by ID.
    assert result["deleted_group_ids"] == [3, 9, 5, 50]


def test_remove_group_subtrees_none_found(monkeypatch, mock_session, hierarchy_errors):
    """No active requested group is rejected before any subtree scan or write."""
    not_found, _ = hierarchy_errors
    session, _ = mock_session
    roots_query, _ = _make_query(all_rows=[])
    session.query.side_effect = [roots_query]
    _install_session(monkeypatch, session)

    with pytest.raises(not_found, match="None of the requested groups were found"):
        remove_group_subtrees([999])

    assert session.query.call_count == 1


def test_remove_group_subtrees_empty_input_opens_no_session(monkeypatch):
    """An empty selection is an empty result and never reaches the database."""

    def _unexpected_session():
        raise AssertionError("get_db_session must not be called for an empty selection")

    monkeypatch.setattr("management.db.identity.group.get_db_session", _unexpected_session)

    assert remove_group_subtrees([]) == {"deleted_group_ids": [], "deleted_count": 0, "unbound_member_count": 0}


def test_remove_group_subtrees_without_operator_sets_only_delete_flag(monkeypatch, mock_session):
    """Without updated_by both UPDATE statements carry the delete flag alone."""
    session, _ = mock_session
    root = _hierarchy_row(5, "/5/")
    delete_filtered, member_filtered = _install_subtree_queries(
        session, [root], [root], deleted=1, unbound=2
    )
    _install_session(monkeypatch, session)

    result = remove_group_subtrees([5])

    assert result == {"deleted_group_ids": [5], "deleted_count": 1, "unbound_member_count": 2}
    assert delete_filtered.update.call_args.args[0] == {"delete_flag": "Y"}
    assert member_filtered.update.call_args.args[0] == {"delete_flag": "Y"}
