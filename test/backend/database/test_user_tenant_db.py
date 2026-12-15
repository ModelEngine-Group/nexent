# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import os
import sys

from test.common.contract_stubs import (
    install_business_constant_stubs,
    install_shared_contract_stub,
)

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../.."))

from unittest.mock import MagicMock

import pytest


@pytest.fixture(autouse=True)
def _default_system_configuration(monkeypatch):
    from management.db.identity import user_tenant
    from test.backend.configuration.helpers import system_config_snapshot

    monkeypatch.setattr(user_tenant, "get_config_snapshot", lambda: system_config_snapshot())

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

# Mock utils module
utils_mock = MagicMock()
utils_mock.auth_utils = MagicMock()
utils_mock.auth_utils.get_current_user_id_from_token = MagicMock(return_value="test_user_id")
utils_mock.str_utils = MagicMock()
utils_mock.str_utils.convert_list_to_string = MagicMock(
    side_effect=lambda x: ",".join(str(i) for i in x) if x else "")

# Add the mocked utils module to sys.modules
sys.modules['utils'] = utils_mock
sys.modules['management.services.permission.identity.session'] = utils_mock.auth_utils
sys.modules['management.utils.serialization'] = utils_mock.str_utils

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
from test.common.database_stubs import install_serialization_stub

install_serialization_stub(sys.modules["infrastructure.rdb.client"])
from test.common.database_stubs import install_serialization_stub

install_serialization_stub(sys.modules["infrastructure.rdb.client"])
sys.modules['infrastructure.rdb.client'] = client_mock
from test.common.database_stubs import install_serialization_stub

install_serialization_stub(sys.modules["infrastructure.rdb.client"])

# Mock db_models module
db_models_mock = MagicMock()
db_models_mock.UserTenant = MagicMock()
sys.modules['management.db.models'] = db_models_mock
sys.modules['management.db.identity.models'] = db_models_mock
sys.modules['infrastructure.rdb.account_record'] = db_models_mock

# Mock exceptions module
exceptions_mock = MagicMock()
install_shared_contract_stub(exceptions_mock, 'exceptions')
install_shared_contract_stub(exceptions_mock, 'exceptions')

# Mock SQLAlchemy exception for testing
class MockSQLAlchemyError(Exception):
    """Mock SQLAlchemy exception for testing database errors"""
    pass

# Mock sqlalchemy.exc module
sqlalchemy_mock = MagicMock()
sqlalchemy_mock.exc.SQLAlchemyError = MockSQLAlchemyError
sys.modules['sqlalchemy'] = sqlalchemy_mock
sys.modules['sqlalchemy.exc'] = sqlalchemy_mock.exc

# Trajectory persistence is a collaborator of tenant membership writes.
sys.modules['infrastructure.rdb.trajectory.repository'] = MagicMock()

# Now import the functions to be tested
from management.db.identity.user_tenant import (
    get_all_tenant_ids,
    get_user_email_map,
    get_user_tenant_by_email,
    get_user_tenant_by_user_id,
    get_user_tenant_in_tenant,
    get_users_by_tenant_id,
    insert_user_tenant,
    soft_delete_user_tenant_by_user_id,
    soft_delete_users_by_tenant_id,
    update_user_tenant_role,
)


class MockUserTenant:
    def __init__(self, user_id="test_user_id", user_email="test@example.com", user_role="USER"):
        self.user_id = user_id
        self.tenant_id = "test_tenant_id"
        self.user_email = user_email
        self.user_role = user_role
        self.delete_flag = "N"
        self.created_by = user_id
        self.updated_by = user_id
        self.create_time = "2024-01-01 00:00:00"
        self.update_time = "2024-01-01 00:00:00"
        self.__dict__ = {
            "user_id": user_id,
            "tenant_id": "test_tenant_id",
            "user_email": user_email,
            "user_role": user_role,
            "delete_flag": "N",
            "created_by": user_id,
            "updated_by": user_id,
            "create_time": "2024-01-01 00:00:00",
            "update_time": "2024-01-01 00:00:00"
        }

@pytest.fixture(autouse=True)
def account_profile_writer(monkeypatch):
    writer = MagicMock()
    monkeypatch.setattr("management.db.identity.user_tenant.set_account_profile", writer)
    return writer


@pytest.fixture
def mock_session():
    """Create mock database session"""
    mock_session = MagicMock()
    mock_query = MagicMock()
    mock_session.query.return_value = mock_query
    return mock_session, mock_query

def test_get_user_email_map_returns_empty_without_user_ids(mock_session):
    """Empty user IDs avoid an unnecessary database query."""
    session, _ = mock_session

    assert get_user_email_map(["", ""]) == {}
    session.query.assert_not_called()


def test_get_user_email_map_returns_only_non_empty_emails(monkeypatch, mock_session):
    """Only active user IDs with email addresses are exposed to callers."""
    session, query = mock_session
    query.filter.return_value.all.return_value = [
        ("user-1", "editor@example.com"),
        ("user-2", ""),
        ("user-3", None),
    ]
    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.user_tenant.get_db_session", lambda: mock_ctx)

    assert get_user_email_map(["user-1", "user-1", "user-2", "user-3"]) == {
        "user-1": "editor@example.com"
    }
    query.filter.assert_called_once()

def test_get_user_tenant_by_user_id_database_error(monkeypatch, mock_session):
    """Test database error when retrieving user tenant relationship - exception should propagate"""
    from sqlalchemy.exc import SQLAlchemyError

    session, query = mock_session
    query.filter.side_effect = SQLAlchemyError("Database error")

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.membership.get_db_session", lambda: mock_ctx)

    # Should raise SQLAlchemyError
    with pytest.raises(SQLAlchemyError):
        get_user_tenant_by_user_id("test_user_id")

def test_insert_user_tenant_failure(monkeypatch, mock_session):
    """Test failure of user tenant relationship insertion - exception should propagate"""
    from sqlalchemy.exc import SQLAlchemyError

    session, _ = mock_session
    session.add = MagicMock(side_effect=SQLAlchemyError("Database error"))

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.user_tenant.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr("management.db.identity.user_tenant.UserTenant", lambda **kwargs: MagicMock())

    # Should raise SQLAlchemyError
    with pytest.raises(SQLAlchemyError):
        insert_user_tenant("test_user_id", "test_tenant_id")

# Integration test
def test_user_tenant_lifecycle(monkeypatch, mock_session):
    """Test complete user tenant lifecycle: insert and then retrieve"""
    session, query = mock_session

    # Mock database operations for insertion
    session.add = MagicMock()

    # Mock database operations for retrieval
    mock_user_tenant = MockUserTenant()
    mock_first = MagicMock()
    mock_first.return_value = mock_user_tenant
    mock_filter = MagicMock()
    mock_filter.first = mock_first
    query.filter.return_value = mock_filter

    # Create a proper mock UserTenant class with attributes
    mock_user_tenant_class = MagicMock()
    mock_user_tenant_class.user_id = MagicMock()
    mock_user_tenant_class.delete_flag = MagicMock()

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.membership.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr("management.db.identity.user_tenant.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr("management.db.identity.user_tenant.UserTenant", mock_user_tenant_class)
    monkeypatch.setattr("management.db.identity.membership.as_dict", lambda obj: obj.__dict__)

    # 1. Insert user tenant relationship - should not raise exception
    insert_user_tenant("test_user_id", "test_tenant_id")
    session.add.assert_called_once()

    # 2. Retrieve user tenant relationship
    result = get_user_tenant_by_user_id("test_user_id")
    assert result is not None
    assert result["user_id"] == "test_user_id"
    assert result["tenant_id"] == "test_tenant_id"
    assert result["user_role"] == "USER"
    assert result["delete_flag"] == "N"

def test_get_user_tenant_by_user_id_with_deleted_record(monkeypatch, mock_session):
    """Test retrieval of user tenant relationship when record is marked as deleted"""
    session, query = mock_session

    # Mock a deleted record (should not be returned)
    mock_first = MagicMock()
    mock_first.return_value = None  # Filter should exclude deleted records
    mock_filter = MagicMock()
    mock_filter.first = mock_first
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.membership.get_db_session", lambda: mock_ctx)

    result = get_user_tenant_by_user_id("deleted_user_id")

    assert result is None
    # Verify that the filter was called with correct conditions
    query.filter.assert_called_once()


def test_get_all_tenant_ids_with_existing_tenants(monkeypatch, mock_session):
    """Test get_all_tenant_ids with existing tenants - should include all plus DEFAULT_TENANT_ID"""
    session, query = mock_session

    # Mock database result with existing tenants
    mock_tenants = [
        ("tenant_1",),
        ("tenant_2",),
        ("tenant_3",)
    ]
    query.filter.return_value.distinct.return_value.all.return_value = mock_tenants

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.user_tenant.get_db_session", lambda: mock_ctx)

    result = get_all_tenant_ids()

    assert len(result) == 4  # 3 existing + 1 default
    assert "tenant_1" in result
    assert "tenant_2" in result
    assert "tenant_3" in result
    assert "default_tenant" in result  # DEFAULT_TENANT_ID from consts_mock
    # Should not duplicate DEFAULT_TENANT_ID
    assert result.count("default_tenant") == 1


def test_soft_delete_user_tenant_by_user_id_success(monkeypatch, mock_session):
    """Test soft deletion updates rows for the given user"""
    session, _ = mock_session

    # Setup query filter().update() chain
    mock_query = MagicMock()
    mock_query.filter.return_value.update.return_value = 2
    session.query.return_value = mock_query

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr(
        "management.db.identity.user_tenant.get_db_session", lambda: mock_ctx)

    actor = {"user_id": "actor1", "tenant_id": "a", "roles": ["ADMIN"]}
    target = {"user_id": "user123", "tenant_id": "a", "roles": ["DEV"]}
    monkeypatch.setattr("management.db.identity.user_tenant.get_user_tenant_by_user_id", lambda uid: actor if uid == "actor1" else target)
    monkeypatch.setattr("management.db.identity.user_tenant.lock_tenants", MagicMock())
    monkeypatch.setattr("management.db.identity.user_tenant.locked_members", lambda session, ids: {"actor1": actor, "user123": target})
    monkeypatch.setattr("management.db.identity.user_tenant.check_admin_removal", MagicMock())
    ok = soft_delete_user_tenant_by_user_id("user123", "actor1")
    assert ok is True
    mock_query.filter.assert_called_once()
    mock_query.filter.return_value.update.assert_called_once()


def test_soft_delete_user_tenant_by_user_id_no_rows(monkeypatch, mock_session):
    """Test soft deletion when no rows match"""
    session, _ = mock_session
    mock_query = MagicMock()
    mock_query.filter.return_value.update.return_value = 0
    session.query.return_value = mock_query

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr(
        "management.db.identity.user_tenant.get_db_session", lambda: mock_ctx)

    lookup = MagicMock(return_value=None)
    monkeypatch.setattr("management.db.identity.user_tenant.get_user_tenant_by_user_id", lookup)
    ok = soft_delete_user_tenant_by_user_id("none", "test_user")
    assert ok is False
    lookup.assert_called_once_with("none")
    mock_ctx.__enter__.assert_not_called()


def test_get_users_by_tenant_id_with_search_roles_and_groups(monkeypatch, mock_session):
    """Test applying email, role, and group membership filters together."""
    session, _ = mock_session
    count_query = MagicMock()
    count_query.filter.return_value.count.return_value = 1
    membership_query = MagicMock()
    membership_query.join.return_value.filter.return_value.subquery.return_value = MagicMock()
    result_query = MagicMock()
    filtered = MagicMock()
    ordered = MagicMock()
    offset = MagicMock()
    limit = MagicMock()
    limit.all.return_value = [MockUserTenant(user_id="u1", user_email="alice@example.com", user_role="ADMIN")]
    offset.limit.return_value = limit
    ordered.offset.return_value = offset
    filtered.order_by.return_value = ordered
    result_query.filter.return_value = filtered
    session.query = MagicMock(side_effect=[membership_query, count_query, result_query])

    context = MagicMock()
    context.__enter__.return_value = session
    context.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.user_tenant.get_db_session", lambda: context)
    monkeypatch.setattr("management.db.identity.user_tenant.as_dict", lambda obj: obj.__dict__)

    result = get_users_by_tenant_id(
        "test_tenant", 1, 10, search=" alice ", roles=["ADMIN", "SU"], group_ids=[3]
    )

    assert result["total"] == 1
    assert result["users"][0]["user_email"] == "alice@example.com"
    membership_query.join.assert_called_once()
    membership_query.join.return_value.filter.assert_called_once()


def test_get_users_by_tenant_id_with_asc_sort(monkeypatch, mock_session):
    """Test getting users by tenant ID with ascending sort order"""
    session, query = mock_session

    mock_paginated_results = [
        MockUserTenant(user_id="user1", user_email="user1@example.com", user_role="ADMIN")
    ]

    # Create mock objects outside the function so they can be accessed in assertions
    mock_paginated_filter = MagicMock()
    mock_paginated_order_by = MagicMock()
    mock_paginated_offset = MagicMock()
    mock_paginated_limit = MagicMock()
    mock_paginated_limit.all.return_value = mock_paginated_results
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
            mock_count_filter = MagicMock()
            mock_count_filter.count.return_value = 1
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
    monkeypatch.setattr("management.db.identity.user_tenant.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr("management.db.identity.user_tenant.as_dict", lambda obj: obj.__dict__)

    result = get_users_by_tenant_id("test_tenant", page=1, page_size=10, sort_by="created_at", sort_order="asc")

    assert result["total"] == 1
    assert len(result["users"]) == 1
    # Verify order_by was called with asc
    mock_paginated_filter.order_by.assert_called_once()


def test_get_users_by_tenant_id_with_only_page_size_none(monkeypatch, mock_session):
    """Test getting users by tenant ID when page_size is None but page is provided"""
    session, query = mock_session

    mock_all_results = [
        MockUserTenant(user_id="user1", user_email="user1@example.com", user_role="ADMIN")
    ]

    # Create mock objects outside the function so they can be accessed in assertions
    mock_filter = MagicMock()
    mock_order_by = MagicMock()
    mock_order_by.all.return_value = mock_all_results
    mock_filter.order_by.return_value = mock_order_by

    # Mock session.query to return different objects for different calls
    call_count = 0
    def mock_query(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 1:  # First call for count
            mock_q = MagicMock()
            mock_count_filter = MagicMock()
            mock_count_filter.count.return_value = 1
            mock_q.filter.return_value = mock_count_filter
            return mock_q
        else:  # Second call for all results (no pagination when page_size is None)
            mock_q = MagicMock()
            mock_q.filter.return_value = mock_filter
            return mock_q

    session.query = mock_query

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.user_tenant.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr("management.db.identity.user_tenant.as_dict", lambda obj: obj.__dict__)

    result = get_users_by_tenant_id("test_tenant", page=1, page_size=None)

    assert result["total"] == 1
    assert len(result["users"]) == 1
    # Verify .all() was called (no pagination when page_size is None)
    mock_order_by.all.assert_called_once()


def test_update_user_tenant_role_success(monkeypatch):
    replace = MagicMock(return_value=({"tenant_id": "tenant"}, ("USER",), ("ADMIN",)))
    monkeypatch.setattr("management.db.identity.user_tenant.replace_member_roles", replace)
    monkeypatch.setattr("management.db.identity.user_tenant.get_user_tenant_by_user_id", lambda uid: {"roles": ["ADMIN"]})
    assert update_user_tenant_role("user123", "ADMIN", "updater456")
    replace.assert_called_once_with("updater456", "user123", "ADMIN", legacy=True)


def test_update_user_tenant_role_no_user_found(monkeypatch):
    replace = MagicMock(side_effect=ValueError("User not found"))
    monkeypatch.setattr("management.db.identity.user_tenant.replace_member_roles", replace)
    with pytest.raises(ValueError, match="not found"):
        update_user_tenant_role("missing", "ADMIN", "updater456")


def test_soft_delete_users_by_tenant_id_success(monkeypatch, mock_session):
    """Test successfully soft deleting all users for a tenant"""
    session, _ = mock_session

    # Setup query filter().update() chain
    mock_query = MagicMock()
    mock_query.filter.return_value.update.return_value = 5  # 5 users deleted
    session.query.return_value = mock_query

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr(
        "management.db.identity.user_tenant.get_db_session", lambda: mock_ctx)

    ok = soft_delete_users_by_tenant_id("tenant123", "admin_user")
    assert ok is True
    mock_query.filter.assert_called_once()
    mock_query.filter.return_value.update.assert_called_once()


def test_soft_delete_users_by_tenant_id_database_error(monkeypatch, mock_session):
    """Test database error handling for soft_delete_users_by_tenant_id"""
    session, query = mock_session

    # Mock query.filter to raise an error
    query.filter.side_effect = MockSQLAlchemyError("Database connection failed")

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr(
        "management.db.identity.user_tenant.get_db_session", lambda: mock_ctx)

    with pytest.raises(MockSQLAlchemyError, match="Database connection failed"):
        soft_delete_users_by_tenant_id("tenant123", "admin_user")


def test_soft_delete_users_by_tenant_id_excludes_special_identities(monkeypatch, mock_session):
    """A tenant-wide sweep must never reach platform-scoped SU/ASSET_OWNER accounts."""
    from contracts.roles import SPECIAL_ROLES

    session, _ = mock_session
    mock_query = MagicMock()
    mock_query.filter.return_value.update.return_value = 2
    session.query.return_value = mock_query

    account_model = MagicMock()
    tenant_model = MagicMock()
    monkeypatch.setattr("management.db.identity.user_tenant.UserAccount", account_model)
    monkeypatch.setattr("management.db.identity.user_tenant.UserTenant", tenant_model)

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr(
        "management.db.identity.user_tenant.get_db_session", lambda: mock_ctx)

    assert soft_delete_users_by_tenant_id("tenant123", "admin_user") is True

    account_model.user_roles.overlap.assert_called_once_with(sorted(SPECIAL_ROLES))
    tenant_model.user_id.notin_.assert_called_once()


@pytest.mark.parametrize("current_count, should_reject", [(0, False), (1, True), (2, True)])
@pytest.mark.parametrize("role, config_key", [("USER", "MAX_USERS_PER_TENANT"), ("ADMIN", "MAX_ADMINS_PER_TENANT"), ("SU", "MAX_SUPER_ADMIN_COUNT")])
def test_user_role_limit_boundaries(monkeypatch, current_count, should_reject, role, config_key):
    """All user-role limits allow below cap and reject at or above cap."""
    from management.db.identity import user_tenant as module

    class ResourceLimitError(Exception):
        pass

    session = MagicMock()
    query = MagicMock()
    query.filter.return_value.count.return_value = current_count
    session.query.return_value = query
    monkeypatch.setattr(module, "TenantResourceLimitError", ResourceLimitError)
    from test.backend.configuration.helpers import system_config_snapshot

    if config_key == "MAX_SUPER_ADMIN_COUNT":
        monkeypatch.setattr(module, "MAX_SUPER_ADMIN_COUNT", 1)
        monkeypatch.setattr(module, "get_config_snapshot", system_config_snapshot)
    else:
        monkeypatch.setattr(
            module,
            "get_config_snapshot",
            lambda: system_config_snapshot(**{config_key: 1}),
        )

    if should_reject:
        with pytest.raises(ResourceLimitError):
            module._validate_user_tenant_limit(
                session,
                "tenant-1",
                role,
                include_user_count=role == "USER",
            )
    else:
        module._validate_user_tenant_limit(
            session,
            "tenant-1",
            role,
            include_user_count=role == "USER",
        )


# =============================================================================
# Tests for new functions added to user_tenant_db.py
# =============================================================================

def test_get_user_tenant_in_tenant_success(monkeypatch, mock_session):
    """Test successful retrieval of user tenant relationship scoped to a specific tenant."""
    session, query = mock_session
    mock_user_tenant = MockUserTenant()

    mock_first = MagicMock()
    mock_first.return_value = mock_user_tenant
    mock_filter = MagicMock()
    mock_filter.first = mock_first
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.user_tenant.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr("management.db.identity.user_tenant.as_dict", lambda obj: obj.__dict__)

    from management.db.identity.user_tenant import get_user_tenant_in_tenant
    result = get_user_tenant_in_tenant("test_user_id", "test_tenant_id")

    assert result is not None
    assert result["user_id"] == "test_user_id"
    assert result["tenant_id"] == "test_tenant_id"


def test_get_user_tenant_by_email_success(monkeypatch, mock_session):
    """Test successful retrieval of user tenant by email address."""
    session, query = mock_session
    mock_user_tenant = MagicMock()
    mock_user_tenant.__dict__ = {
        "user_id": "user1",
        "user_email": "Test@Example.com",
        "tenant_id": "test_tenant_id",
        "user_role": "USER",
        "delete_flag": "N",
    }

    # Set up the full chain: query().filter().limit().all()
    mock_limit = MagicMock()
    mock_limit.all.return_value = [mock_user_tenant]
    mock_filter = MagicMock()
    mock_filter.limit.return_value = mock_limit
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.user_tenant.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr("management.db.identity.user_tenant.as_dict", lambda obj: obj.__dict__)

    from management.db.identity.user_tenant import get_user_tenant_by_email
    result = get_user_tenant_by_email("TEST@example.com", "test_tenant_id")

    assert result is not None
    assert result["user_email"].lower() == "test@example.com"


def test_get_user_tenant_by_email_duplicate_raises_error(monkeypatch, mock_session):
    """Test that multiple users matching the same email raises ValueError."""
    session, query = mock_session
    mock_user_tenant1 = MagicMock()
    mock_user_tenant1.__dict__ = {"user_id": "user1", "user_email": "test@example.com"}
    mock_user_tenant2 = MagicMock()
    mock_user_tenant2.__dict__ = {"user_id": "user2", "user_email": "test@example.com"}

    # Set up the full chain: query().filter().limit().all()
    mock_limit = MagicMock()
    mock_limit.all.return_value = [mock_user_tenant1, mock_user_tenant2]
    mock_filter = MagicMock()
    mock_filter.limit.return_value = mock_limit
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.user_tenant.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr("management.db.identity.user_tenant.as_dict", lambda obj: obj.__dict__)

    from management.db.identity.user_tenant import get_user_tenant_by_email
    with pytest.raises(ValueError, match="Multiple active users match"):
        get_user_tenant_by_email("test@example.com", "test_tenant_id")


def test_get_user_tenant_by_email_whitespace_only_returns_none(monkeypatch, mock_session):
    """Test that whitespace-only email returns None without database query."""
    from management.db.identity.user_tenant import get_user_tenant_by_email
    result = get_user_tenant_by_email("   ", "test_tenant_id")
    assert result is None


def test_get_users_by_tenant_id_with_email_required_false(monkeypatch, mock_session):
    """Test getting users with email_required=False includes users without emails."""
    session, query = mock_session

    mock_paginated_results = [
        MockUserTenant(user_id="user1", user_email="user1@example.com", user_role="ADMIN"),
        MockUserTenant(user_id="user2", user_email=None, user_role="USER"),
    ]

    mock_paginated_filter = MagicMock()
    mock_paginated_order_by = MagicMock()
    mock_paginated_offset = MagicMock()
    mock_paginated_limit = MagicMock()
    mock_paginated_limit.all.return_value = mock_paginated_results
    mock_paginated_offset.limit.return_value = mock_paginated_limit
    mock_paginated_order_by.offset.return_value = mock_paginated_offset
    mock_paginated_filter.order_by.return_value = mock_paginated_order_by

    call_count = 0
    def mock_query(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            mock_q = MagicMock()
            mock_count_filter = MagicMock()
            mock_count_filter.count.return_value = 2
            mock_q.filter.return_value = mock_count_filter
            return mock_q
        else:
            mock_q = MagicMock()
            mock_q.filter.return_value = mock_paginated_filter
            return mock_q

    session.query = mock_query

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.identity.user_tenant.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr("management.db.identity.user_tenant.as_dict", lambda obj: obj.__dict__)

    from management.db.identity.user_tenant import get_users_by_tenant_id
    result = get_users_by_tenant_id("test_tenant", page=1, page_size=10, email_required=False)

    assert result["total"] == 2
    assert len(result["users"]) == 2
