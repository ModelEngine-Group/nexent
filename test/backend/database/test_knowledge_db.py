# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""
Unit tests for backend/management/db/knowledge_base/repository.py
Tests knowledge database utility functions
"""

from test.common.contract_stubs import install_shared_contract_stub
from test.common.contract_stubs import install_business_constant_stubs
import sys
import os
import types
import importlib.machinery
from datetime import datetime
from unittest.mock import MagicMock, patch, call
import pytest

# Add backend directory to Python path for proper imports
project_root = os.path.abspath(os.path.join(
    os.path.dirname(__file__), '../../../'))
backend_dir = os.path.join(project_root, 'backend')
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

# Patch boto3 and other dependencies before importing anything from backend
boto3_module = types.ModuleType("boto3")
boto3_module.__spec__ = importlib.machinery.ModuleSpec("boto3", loader=None)
boto3_module.client = MagicMock()
boto3_module.exceptions = MagicMock()
sys.modules["boto3"] = boto3_module

# Mock botocore before patching it
botocore_mock = MagicMock()
botocore_client_mock = MagicMock()
botocore_exceptions_mock = MagicMock()
botocore_client_mock.BaseClient = MagicMock()
botocore_client_mock.BaseClient._make_api_call = MagicMock()
sys.modules['botocore'] = botocore_mock
sys.modules['botocore.client'] = botocore_client_mock
sys.modules['botocore.exceptions'] = botocore_exceptions_mock

# Apply critical patches before importing any modules
# This prevents real AWS/MinIO/Elasticsearch calls during import
patch('botocore.client.BaseClient._make_api_call', return_value={}).start()

# Patch storage factory and MinIO config validation to avoid errors during initialization
storage_client_mock = MagicMock()
minio_client_mock = MagicMock()
minio_client_mock._ensure_bucket_exists = MagicMock()
minio_client_mock.client = MagicMock()

# Mock the entire MinIOStorageConfig class to avoid validation
minio_config_mock = MagicMock()
minio_config_mock.validate = MagicMock()

# Import backend modules after all patches are applied
# Use additional context manager to ensure MinioClient is properly mocked during import
with patch('infrastructure.object_storage.client.MinioClient', return_value=minio_client_mock), \
        patch('nexent.storage.minio_config.MinIOStorageConfig', return_value=minio_config_mock):
    from management.db.knowledge_base.repository import _lock_and_check_knowledge_name, create_knowledge_record, update_knowledge_record, delete_knowledge_record, get_knowledge_record, get_knowledge_info_by_knowledge_ids, get_knowledge_ids_by_index_names, get_knowledge_info_by_tenant_id, update_model_name_by_index_name, get_index_name_by_knowledge_name, get_knowledge_info_by_tenant_and_source, get_knowledge_info_by_ids_and_tenant, upsert_knowledge_record, _generate_index_name, get_knowledge_name_map_by_index_names, update_summary_frequency, update_last_summary_time, update_last_doc_update_time, get_knowledge_bases_for_auto_summary


# Add project root to Python path
sys.path.insert(0, os.path.abspath(os.path.join(
    os.path.dirname(__file__), '..', '..', '..')))

# Mock consts module to use conftest environment variables
consts_mock = MagicMock()
consts_mock.const = MagicMock()
consts_mock.const.MINIO_ENDPOINT = 'http://localhost:9000'
consts_mock.const.MINIO_ACCESS_KEY = 'minioadmin'
consts_mock.const.MINIO_SECRET_KEY = 'minioadmin'
consts_mock.const.MINIO_REGION = 'us-east-1'
consts_mock.const.MINIO_DEFAULT_BUCKET = 'test-bucket'
consts_mock.const.POSTGRES_HOST = 'localhost'
consts_mock.const.POSTGRES_USER = 'test_user'
consts_mock.const.NEXENT_POSTGRES_PASSWORD = 'test_password'
consts_mock.const.POSTGRES_DB = 'test_db'
consts_mock.const.POSTGRES_PORT = '5432'
consts_mock.const.DEFAULT_TENANT_ID = 'default_tenant'
sys.modules['consts'] = consts_mock
sys.modules['contracts.constants.environment'] = consts_mock.const
install_business_constant_stubs(consts_mock.const)

# Mock contracts.constants.constants module
consts_scheduler_mock = MagicMock()
consts_scheduler_mock.VALID_SUMMARY_FREQUENCIES = ["1h", "3h", "6h", "1d", "1w", None]
install_shared_contract_stub(consts_scheduler_mock, 'scheduler')

# Mock MinioClient and PostgresClient
minio_client_mock2 = MagicMock()
postgres_client_mock = MagicMock()
client_mock = MagicMock()
client_mock.MinioClient = minio_client_mock2
client_mock.PostgresClient = postgres_client_mock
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

# Mock utils module
utils_mock = MagicMock()
utils_mock.auth_utils = MagicMock()
utils_mock.auth_utils.get_current_user_id_from_token = MagicMock(return_value="test_user_id")
utils_mock.str_utils = MagicMock()
utils_mock.str_utils.convert_list_to_string = MagicMock(side_effect=lambda x: ",".join(str(i) for i in x) if x else "")
sys.modules['utils'] = utils_mock
sys.modules['management.services.permission.identity.session'] = utils_mock.auth_utils
sys.modules['management.utils.serialization'] = utils_mock.str_utils

# Provide a stub for the `boto3` module so that it can be imported safely even
# if the testing environment does not have it available.
boto3_module = types.ModuleType("boto3")
boto3_module.__spec__ = importlib.machinery.ModuleSpec("boto3", loader=None)
boto3_module.client = MagicMock()
sys.modules["boto3"] = boto3_module

# Mock sqlalchemy module
sqlalchemy_mock = MagicMock()
sqlalchemy_mock.func = MagicMock()
sqlalchemy_mock.func.current_timestamp = MagicMock(return_value="2023-01-01 00:00:00")
sqlalchemy_mock.exc = MagicMock()


class MockSQLAlchemyError(Exception):
    pass


sqlalchemy_mock.exc.SQLAlchemyError = MockSQLAlchemyError
sys.modules['sqlalchemy'] = sqlalchemy_mock
sys.modules['sqlalchemy.exc'] = sqlalchemy_mock.exc

# Mock db_models module
db_models_mock = MagicMock()


class MockKnowledgeRecord:
    def __init__(self, **kwargs):
        self.knowledge_id = kwargs.get('knowledge_id', 1)
        self.index_name = kwargs.get('index_name', 'test_index')
        self.knowledge_name = kwargs.get('knowledge_name', 'test_index')
        self.knowledge_describe = kwargs.get('knowledge_describe', 'test description')
        self.created_by = kwargs.get('created_by', 'test_user')
        self.updated_by = kwargs.get('updated_by', 'test_user')
        self.knowledge_sources = kwargs.get('knowledge_sources', 'elasticsearch')
        self.tenant_id = kwargs.get('tenant_id', 'test_tenant')
        self.embedding_model_name = kwargs.get('embedding_model_name', 'test_model')
        self.embedding_model_id = kwargs.get('embedding_model_id', None)
        self.group_ids = kwargs.get('group_ids', '1,2,3')
        self.ingroup_permission = kwargs.get('ingroup_permission', 'READ_ONLY')
        self.delete_flag = kwargs.get('delete_flag', 'N')
        self.update_time = kwargs.get('update_time', "2023-01-01 00:00:00")

    knowledge_id = MagicMock(name="knowledge_id_column")
    index_name = MagicMock(name="index_name_column")
    knowledge_name = MagicMock(name="knowledge_name_column")
    knowledge_describe = MagicMock(name="knowledge_describe_column")
    created_by = MagicMock(name="created_by_column")
    updated_by = MagicMock(name="updated_by_column")
    knowledge_sources = MagicMock(name="knowledge_sources_column")
    tenant_id = MagicMock(name="tenant_id_column")
    embedding_model_name = MagicMock(name="embedding_model_name_column")
    embedding_model_id = MagicMock(name="embedding_model_id_column")
    group_ids = MagicMock(name="group_ids_column")
    ingroup_permission = MagicMock(name="ingroup_permission_column")
    delete_flag = MagicMock(name="delete_flag_column")
    update_time = MagicMock(name="update_time_column")


db_models_mock.KnowledgeRecord = MockKnowledgeRecord
sys.modules['management.db.models'] = db_models_mock
sys.modules['management.db.models'] = db_models_mock

# Import backend modules after all patches are applied
from management.db.knowledge_base.repository import _lock_and_check_knowledge_name, create_knowledge_record, update_knowledge_record, delete_knowledge_record, get_knowledge_record, get_knowledge_info_by_knowledge_ids, get_knowledge_ids_by_index_names, get_knowledge_info_by_tenant_id, update_model_name_by_index_name, update_embedding_model_by_index_name, get_index_name_by_knowledge_name, get_knowledge_info_by_tenant_and_source, upsert_knowledge_record, _generate_index_name, get_knowledge_name_map_by_index_names, _enforce_knowledge_limits


@pytest.fixture
def mock_session():
    """Create a mock database session"""
    mock_session = MagicMock()
    mock_query = MagicMock()
    mock_query.filter.return_value.first.return_value = None
    mock_query.filter.return_value.scalar.return_value = None
    mock_session.query.return_value = mock_query
    return mock_session, mock_query


@pytest.fixture(autouse=True)
def isolate_grant_storage(monkeypatch):
    monkeypatch.setattr("management.db.knowledge_base.repository.grant_storage.replace", MagicMock())
    monkeypatch.setattr("management.db.knowledge_base.repository.grant_storage.delete", MagicMock())


def _system_config_snapshot(**changes):
    from test.backend.configuration.helpers import system_config_snapshot

    return system_config_snapshot(**changes)


@pytest.fixture(autouse=True)
def _default_system_configuration(monkeypatch):
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_config_snapshot",
        _system_config_snapshot,
    )


def test_lock_and_check_knowledge_name_available(mock_session):
    session, query = mock_session

    _lock_and_check_knowledge_name(session, "tenant-1", "KB One")

    session.execute.assert_called_once()
    assert session.execute.call_args.args[1] == {
        "lock_key": "knowledge-name:tenant-1:KB One"
    }
    query.filter.return_value.first.assert_called_once_with()


def test_lock_and_check_knowledge_name_conflict(mock_session):
    from contracts.errors.exceptions import DuplicateError

    session, query = mock_session
    query.filter.return_value.first.return_value = object()

    with pytest.raises(DuplicateError, match="already exists"):
        _lock_and_check_knowledge_name(session, "tenant-1", "KB One")


def test_lock_and_check_knowledge_name_skips_legacy_missing_scope(mock_session):
    session, _ = mock_session

    _lock_and_check_knowledge_name(session, None, "KB One")
    _lock_and_check_knowledge_name(session, "tenant-1", None)

    session.execute.assert_not_called()


def setup_mock_db_session(monkeypatch, session):
    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None  # Don't suppress the exception

    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)
    return mock_ctx


class _LimitQuery:
    """Small query double that returns deterministic active-record counts."""

    def __init__(self, counts):
        self._counts = iter(counts)

    def filter(self, *args):
        return self

    def count(self):
        return next(self._counts)


class _LimitSession:
    def __init__(self, counts):
        self.query_calls = 0
        self.query_result = _LimitQuery(counts)
        self.execute_calls = []

    def query(self, *args):
        self.query_calls += 1
        return self.query_result

    def execute(self, *args):
        self.execute_calls.append(args)


def test_knowledge_tenant_limit_rejects_the_next_active_record(monkeypatch):
    """The tenant ceiling rejects creation at the boundary with structured details."""
    from management.db.knowledge_base import repository as knowledge_db

    monkeypatch.setattr(
        knowledge_db,
        "get_config_snapshot",
        lambda: _system_config_snapshot(MAX_KNOWLEDGE_BASES_PER_TENANT=1),
    )
    session = _LimitSession([1])

    with pytest.raises(Exception) as exc_info:
        _enforce_knowledge_limits(session, "tenant-1", "user-1")

    assert exc_info.value.error_code.value == "060110"
    assert exc_info.value.details["scope"] == "tenant"
    assert exc_info.value.details["limit"] == 1
    assert session.query_calls == 1


def test_knowledge_limit_helpers_handle_missing_identity_and_role_lookup(monkeypatch):
    """Missing identity is ordinary-user safe, while a tenant role is normalized."""
    from management.db.knowledge_base import repository as knowledge_db

    assert knowledge_db._count_or_zero(3) == 3
    assert knowledge_db._count_or_zero(MagicMock()) == 0
    session = MagicMock()
    assert knowledge_db._get_user_role_in_session(session, None, "tenant-1") == "USER"

    session.query.return_value.filter.return_value.scalar.return_value = "admin"
    assert knowledge_db._get_user_role_in_session(session, "user-1", "tenant-1") == ("ADMIN",)

    session.query.side_effect = None
    session.query.return_value.filter.return_value.scalar.return_value = None
    assert knowledge_db._get_user_role_in_session(session, "user-1", "tenant-1") == ("USER",)

    session.query.side_effect = RuntimeError("role lookup failed")
    assert knowledge_db._get_user_role_in_session(session, "user-1", "tenant-1") == "USER"


def test_knowledge_limit_skips_user_scope_without_creator(monkeypatch):
    """Legacy integrations without a creator still observe the tenant ceiling."""
    from management.db.knowledge_base import repository as knowledge_db

    monkeypatch.setattr(
        knowledge_db,
        "get_config_snapshot",
        lambda: _system_config_snapshot(MAX_KNOWLEDGE_BASES_PER_TENANT=10),
    )
    session = _LimitSession([0])

    knowledge_db._enforce_knowledge_limits(session, "tenant-1", None)

    assert session.query_calls == 1
    assert len(session.execute_calls) == 1


def test_knowledge_limit_skips_all_scopes_without_tenant():
    """Records without a tenant are retained for legacy callers without scope."""
    session = _LimitSession([])

    _enforce_knowledge_limits(session, None, "user-1")

    assert session.query_calls == 0
    assert session.execute_calls == []


@pytest.mark.parametrize(
    "role, expected_limit",
    [
        ("USER", 1),
        ("DEV", 2),
        ("ADMIN", 2),
        ("SU", 2),
        ("ASSET_OWNER", 2),
    ],
)
def test_knowledge_user_limit_applies_to_creator_role(monkeypatch, role, expected_limit):
    """The creator ceiling is checked after the tenant ceiling and includes role details."""
    from management.db.knowledge_base import repository as knowledge_db

    monkeypatch.setattr(
        knowledge_db,
        "get_config_snapshot",
        lambda: _system_config_snapshot(
            MAX_KNOWLEDGE_BASES_PER_TENANT=10,
            MAX_KNOWLEDGE_BASES_PER_USER=1,
            MAX_PRIVILEGED_KNOWLEDGE_BASES_PER_USER=2,
        ),
    )
    monkeypatch.setattr(knowledge_db, "_get_user_role_in_session", lambda *_: role)
    session = _LimitSession([0, expected_limit])

    with pytest.raises(Exception) as exc_info:
        _enforce_knowledge_limits(session, "tenant-1", "user-1")

    assert exc_info.value.error_code.value == "060110"
    assert exc_info.value.details["scope"] == "user"
    assert exc_info.value.details["limit"] == expected_limit
    assert exc_info.value.details["role"] == role
    assert session.query_calls == 2


def test_create_knowledge_record_success(monkeypatch, mock_session):
    """Test successful creation of knowledge record"""
    session, _ = mock_session

    # Create mock knowledge record
    mock_record = MockKnowledgeRecord(knowledge_name="test_knowledge")
    mock_record.knowledge_id = 123
    mock_record.index_name = "test_knowledge"

    # Mock database session context
    setup_mock_db_session(monkeypatch, session)

    # Prepare test data
    test_query = {
        "index_name": "test_knowledge",
        "knowledge_describe": "Test knowledge description",
        "user_id": "test_user",
        "tenant_id": "test_tenant",
        "embedding_model_name": "test_model",
        "knowledge_name": "test_knowledge",
        "group_ids": [1, 2, 3],
        "ingroup_permission": "READ_ONLY",
        "quota_limit_bytes": 1024,
    }

    # Mock KnowledgeRecord constructor
    with patch('management.db.knowledge_base.repository.KnowledgeRecord', return_value=mock_record):
        result = create_knowledge_record(test_query)

    assert result == {
        "knowledge_id": 123,
        "index_name": "test_knowledge",
        "knowledge_name": "test_knowledge",
    }
    session.add.assert_called_once_with(mock_record)
    assert session.flush.call_count == 1
    session.commit.assert_not_called()


def test_create_knowledge_record_normalizes_knowledge_name(monkeypatch, mock_session):
    session, _ = mock_session
    setup_mock_db_session(monkeypatch, session)
    mock_record = MockKnowledgeRecord(knowledge_name="Trimmed KB")
    mock_record.knowledge_id = 124
    mock_record.index_name = "idx-124"

    with patch(
        "management.db.knowledge_base.repository.KnowledgeRecord",
        return_value=mock_record,
    ) as mock_constructor:
        result = create_knowledge_record(
            {
                "knowledge_name": "  Trimmed KB  ",
                "tenant_id": "tenant-1",
                "user_id": "user-1",
            }
        )

    assert result["knowledge_name"] == "Trimmed KB"
    assert mock_constructor.call_args.kwargs["knowledge_name"] == "Trimmed KB"
    assert session.execute.call_args.args[1] == {
        "lock_key": "knowledge-name:tenant-1:Trimmed KB"
    }


def test_create_knowledge_record_with_group_ids_list(monkeypatch, mock_session):
    """Test successful creation of knowledge record with group IDs as list"""
    session, _ = mock_session

    # Create mock knowledge record
    mock_record = MockKnowledgeRecord(knowledge_name="test_knowledge")
    mock_record.knowledge_id = 123
    mock_record.index_name = "test_knowledge"

    # Mock database session context
    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    # Mock the context manager to call rollback on exception, like the real get_db_session does

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None  # Don't suppress the exception
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    # Prepare test data with group_ids as list
    test_query = {
        "index_name": "test_knowledge",
        "knowledge_describe": "Test knowledge description",
        "user_id": "test_user",
        "tenant_id": "test_tenant",
        "embedding_model_name": "test_model",
        "knowledge_name": "test_knowledge",
        "group_ids": [1, 2, 3],
        "ingroup_permission": "READ_ONLY"
    }

    # Mock KnowledgeRecord constructor
    with patch('management.db.knowledge_base.repository.KnowledgeRecord', return_value=mock_record) as mock_constructor:
        result = create_knowledge_record(test_query)

    assert result == {
        "knowledge_id": 123,
        "index_name": "test_knowledge",
        "knowledge_name": "test_knowledge",
    }
    # Verify KnowledgeRecord was called with group_ids converted to string
    mock_constructor.assert_called_once()
    call_kwargs = mock_constructor.call_args[1]  # Get kwargs from the call
    # Should be converted to comma-separated string
    assert call_kwargs["group_ids"] == "1,2,3"
    session.add.assert_called_once_with(mock_record)
    assert session.flush.call_count == 1
    session.commit.assert_not_called()


def test_create_knowledge_record_sets_multimodal_flag(monkeypatch, mock_session):
    session, _ = mock_session
    mock_record = MockKnowledgeRecord(knowledge_name="test_knowledge")
    mock_record.knowledge_id = 123
    mock_record.index_name = "test_knowledge"

    setup_mock_db_session(monkeypatch, session)

    test_query = {
        "index_name": "test_knowledge",
        "knowledge_describe": "Test knowledge description",
        "user_id": "test_user",
        "tenant_id": "test_tenant",
        "embedding_model_name": "test_model",
        "knowledge_name": "test_knowledge",
    }

    with patch('management.db.knowledge_base.repository.KnowledgeRecord', return_value=mock_record) as mock_constructor:
        _ = create_knowledge_record(test_query)



def test_create_knowledge_record_exception(monkeypatch, mock_session):
    """Test exception during knowledge record creation"""
    session, _ = mock_session
    session.add.side_effect = MockSQLAlchemyError("Database error")

    setup_mock_db_session(monkeypatch, session)

    test_query = {
        "index_name": "test_knowledge",
        "knowledge_describe": "Test knowledge description",
        "user_id": "test_user",
        "tenant_id": "test_tenant",
        "embedding_model_name": "test_model"
    }

    mock_record = MockKnowledgeRecord()
    with patch('management.db.knowledge_base.repository.KnowledgeRecord', return_value=mock_record):
        with pytest.raises(MockSQLAlchemyError, match="Database error"):
            create_knowledge_record(test_query)

    session.rollback.assert_called_once()


def test_create_knowledge_record_generates_index_name(monkeypatch, mock_session):
    """Test create_knowledge_record generates index_name when not provided"""
    session, _ = mock_session

    mock_record = MockKnowledgeRecord(knowledge_name="kb1")
    mock_record.knowledge_id = 7

    setup_mock_db_session(monkeypatch, session)

    # Deterministic index name
    monkeypatch.setattr(
        "management.db.knowledge_base.repository._generate_index_name", lambda _: "7-generated")

    test_query = {
        "knowledge_describe": "desc",
        "user_id": "user-1",
        "tenant_id": "tenant-1",
        "embedding_model_name": "model-x",
        "knowledge_name": "kb1",
    }

    with patch('management.db.knowledge_base.repository.KnowledgeRecord', return_value=mock_record):
        result = create_knowledge_record(test_query)

    assert result == {
        "knowledge_id": 7,
        "index_name": "7-generated",
        "knowledge_name": "kb1",
    }
    assert mock_record.index_name == "7-generated"
    assert session.flush.call_count == 2  # initial insert + index_name update
    session.commit.assert_not_called()


def test_update_knowledge_record_success(monkeypatch, mock_session):
    """Test successful update of knowledge record"""
    session, query = mock_session

    # Create mock knowledge record
    mock_record = MockKnowledgeRecord()
    mock_record.knowledge_describe = "old description"
    mock_record.embedding_model_name = "old_model"

    mock_filter = MagicMock()
    mock_filter.with_for_update.return_value.first.return_value = mock_record
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    # Mock the context manager to call rollback on exception, like the real get_db_session does

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None  # Don't suppress the exception
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    test_query = {
        "index_name": "test_knowledge",
        "knowledge_describe": "Updated description",
        "user_id": "test_user"
    }

    result = update_knowledge_record(test_query)

    assert result is True
    assert mock_record.knowledge_describe == "Updated description"
    assert mock_record.updated_by == "test_user"
    session.flush.assert_called_once()
    session.commit.assert_not_called()


def test_update_knowledge_record_updates_all_fields(monkeypatch, mock_session):
    """Test successful update of all knowledge record fields"""
    session, query = mock_session

    # Create mock knowledge record
    mock_record = MockKnowledgeRecord()
    mock_record.knowledge_name = "Old Name"
    mock_record.knowledge_describe = "Old description"
    mock_record.ingroup_permission = "READ_ONLY"
    mock_record.group_ids = "1,2"
    mock_record.preserve_source_file = True
    mock_record.updated_by = "old_user"

    mock_filter = MagicMock()
    mock_filter.with_for_update.return_value.first.return_value = mock_record
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    test_query = {
        "index_name": "test_knowledge",
        "knowledge_name": "New Name",
        "knowledge_describe": "Updated description",
        "ingroup_permission": "EDIT",
        "group_ids": "3,4,5",
        "preserve_source_file": False,
        "user_id": "test_user"
    }

    result = update_knowledge_record(test_query)

    assert result is True
    assert mock_record.knowledge_name == "New Name"
    assert mock_record.knowledge_describe == "Updated description"
    assert mock_record.ingroup_permission == "EDIT"
    assert mock_record.group_ids == "3,4,5"
    assert mock_record.preserve_source_file is False
    assert mock_record.updated_by == "test_user"
    session.flush.assert_called_once()
    session.commit.assert_not_called()


def test_update_knowledge_record_sets_multimodal(monkeypatch, mock_session):
    session, query = mock_session
    mock_record = MockKnowledgeRecord()

    mock_filter = MagicMock()
    mock_filter.with_for_update.return_value.first.return_value = mock_record
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None

    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    test_query = {
        "index_name": "test_knowledge",
        "is_multimodal": True,
    }

    result = update_knowledge_record(test_query)

    assert result is True


def test_update_knowledge_record_partial_update(monkeypatch, mock_session):
    """Test partial update - only updating name and permission"""
    session, query = mock_session

    # Create mock knowledge record
    mock_record = MockKnowledgeRecord()
    mock_record.knowledge_name = "Old Name"
    mock_record.knowledge_describe = "Old description"
    mock_record.ingroup_permission = "READ_ONLY"
    mock_record.group_ids = "1,2"

    mock_filter = MagicMock()
    mock_filter.with_for_update.return_value.first.return_value = mock_record
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    test_query = {
        "index_name": "test_knowledge",
        "knowledge_name": "New Name",
        "ingroup_permission": "EDIT",
    }

    result = update_knowledge_record(test_query)

    assert result is True
    # Only name and permission should be updated
    assert mock_record.knowledge_name == "New Name"
    assert mock_record.ingroup_permission == "EDIT"
    # Description and group_ids should remain unchanged
    assert mock_record.knowledge_describe == "Old description"
    assert mock_record.group_ids == "1,2"
    session.flush.assert_called_once()
    session.commit.assert_not_called()


def test_update_knowledge_record_not_found(monkeypatch, mock_session):
    """Test updating non-existent knowledge record"""
    session, query = mock_session

    mock_filter = MagicMock()
    mock_filter.with_for_update.return_value.first.return_value = None
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    # Mock the context manager to call rollback on exception, like the real get_db_session does

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None  # Don't suppress the exception
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    test_query = {
        "index_name": "nonexistent_knowledge",
        "knowledge_describe": "Updated description",
        "user_id": "test_user"
    }

    result = update_knowledge_record(test_query)

    assert result is False


def test_update_knowledge_record_without_knowledge_describe(monkeypatch, mock_session):
    """Test update knowledge record without knowledge_describe field (field handled separately)"""
    session, query = mock_session

    # Create mock knowledge record
    mock_record = MockKnowledgeRecord()
    mock_record.knowledge_describe = "original description"
    mock_record.updated_by = "original_user"

    mock_filter = MagicMock()
    mock_filter.with_for_update.return_value.first.return_value = mock_record
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    # Test query without knowledge_describe field
    test_query = {
        "index_name": "test_knowledge",
        "user_id": "test_user"
    }

    result = update_knowledge_record(test_query)

    assert result is True
    # knowledge_describe should remain unchanged when not provided
    assert mock_record.knowledge_describe == "original description"
    # updated_by should be updated
    assert mock_record.updated_by == "test_user"
    session.flush.assert_called_once()
    session.commit.assert_not_called()


def test_update_knowledge_record_exception(monkeypatch, mock_session):
    """Test exception during knowledge record update"""
    session, query = mock_session
    session.flush.side_effect = MockSQLAlchemyError("Database error")

    mock_record = MockKnowledgeRecord()
    mock_filter = MagicMock()
    mock_filter.with_for_update.return_value.first.return_value = mock_record
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    # Mock the context manager to call rollback on exception, like the real get_db_session does

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None  # Don't suppress the exception
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    test_query = {
        "index_name": "test_knowledge",
        "knowledge_describe": "Updated description",
        "user_id": "test_user"
    }

    with pytest.raises(MockSQLAlchemyError, match="Database error"):
        update_knowledge_record(test_query)

    session.rollback.assert_called_once()


def test_delete_knowledge_record_success(monkeypatch, mock_session):
    """Test successful deletion of knowledge record (soft delete)"""
    session, query = mock_session

    # Create mock knowledge record
    mock_record = MockKnowledgeRecord()
    mock_record.delete_flag = 'N'

    mock_filter = MagicMock()
    mock_filter.with_for_update.return_value.first.return_value = mock_record
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    # Mock the context manager to call rollback on exception, like the real get_db_session does

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None  # Don't suppress the exception
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    test_query = {
        "index_name": "test_knowledge",
        "user_id": "test_user"
    }

    result = delete_knowledge_record(test_query)

    assert result is True
    assert mock_record.delete_flag == 'Y'
    assert mock_record.updated_by == "test_user"
    session.flush.assert_called_once()
    session.commit.assert_not_called()


def test_delete_knowledge_record_not_found(monkeypatch, mock_session):
    """Test deleting non-existent knowledge record"""
    session, query = mock_session

    mock_filter = MagicMock()
    mock_filter.with_for_update.return_value.first.return_value = None
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    # Mock the context manager to call rollback on exception, like the real get_db_session does

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None  # Don't suppress the exception
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    test_query = {
        "index_name": "nonexistent_knowledge",
        "user_id": "test_user"
    }

    result = delete_knowledge_record(test_query)

    assert result is False


def test_delete_knowledge_record_exception(monkeypatch, mock_session):
    """Test exception during knowledge record deletion"""
    session, query = mock_session
    session.flush.side_effect = MockSQLAlchemyError("Database error")

    mock_record = MockKnowledgeRecord()
    mock_filter = MagicMock()
    mock_filter.with_for_update.return_value.first.return_value = mock_record
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    # Mock the context manager to call rollback on exception, like the real get_db_session does

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None  # Don't suppress the exception
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    test_query = {
        "index_name": "test_knowledge",
        "user_id": "test_user"
    }

    with pytest.raises(MockSQLAlchemyError, match="Database error"):
        delete_knowledge_record(test_query)

    session.rollback.assert_called_once()


def test_get_knowledge_record_found(monkeypatch, mock_session):
    """Test successfully retrieving knowledge record"""
    session, query = mock_session

    # Create mock knowledge record
    mock_record = MockKnowledgeRecord()
    mock_record.knowledge_id = 123
    mock_record.index_name = "test_knowledge"

    mock_filter = MagicMock()
    mock_filter.first.return_value = mock_record
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    # Mock the context manager to call rollback on exception, like the real get_db_session does

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None  # Don't suppress the exception
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    # Mock as_dict function
    expected_result = {
        "knowledge_id": 123,
        "index_name": "test_knowledge",
        "knowledge_describe": "test description"
    }
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.as_dict", lambda x: expected_result)

    test_query = {
        "index_name": "test_knowledge",
        "tenant_id": "test_tenant"
    }

    result = get_knowledge_record(test_query)

    assert result == expected_result


def test_get_knowledge_record_not_found(monkeypatch, mock_session):
    """Test retrieving non-existent knowledge record"""
    session, query = mock_session

    mock_filter = MagicMock()
    mock_filter.first.return_value = None
    mock_filter.filter.return_value = mock_filter  # Support chaining
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    # Mock the context manager to call rollback on exception, like the real get_db_session does

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None  # Don't suppress the exception
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    test_query = {
        "index_name": "nonexistent_knowledge"
    }

    result = get_knowledge_record(test_query)

    assert result == {}


def test_get_knowledge_record_without_tenant_id(monkeypatch, mock_session):
    """Test retrieving knowledge record without tenant_id"""
    session, query = mock_session

    mock_record = MockKnowledgeRecord()
    mock_filter = MagicMock()
    mock_filter.first.return_value = mock_record
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    # Mock the context manager to call rollback on exception, like the real get_db_session does

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None  # Don't suppress the exception
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    expected_result = {"knowledge_id": 1}
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.as_dict", lambda x: expected_result)

    test_query = {
        "index_name": "test_knowledge"
        # Note: no tenant_id
    }

    result = get_knowledge_record(test_query)

    assert result == expected_result


def test_get_knowledge_record_exception(monkeypatch, mock_session):
    """Test exception during knowledge record retrieval"""
    session, query = mock_session
    query.filter.side_effect = MockSQLAlchemyError("Database error")

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    # Mock the context manager to call rollback on exception, like the real get_db_session does

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None  # Don't suppress the exception
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    test_query = {
        "index_name": "test_knowledge"
    }

    with pytest.raises(MockSQLAlchemyError, match="Database error"):
        get_knowledge_record(test_query)


def test_get_knowledge_record_with_none_query(monkeypatch, mock_session):
    """Test get_knowledge_record with None query raises TypeError"""
    session, query = mock_session

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    # Mock the context manager to call rollback on exception, like the real get_db_session does

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None  # Don't suppress the exception
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    # When query is None, checking 'index_name' in query will raise TypeError
    with pytest.raises(TypeError):
        get_knowledge_record(None)


def test_get_knowledge_record_without_index_name_key(monkeypatch, mock_session):
    """Test get_knowledge_record with query missing index_name and knowledge_name keys"""
    session, query = mock_session

    mock_filter = MagicMock()
    mock_filter.first.return_value = None
    mock_filter.filter.return_value = mock_filter  # Support chaining
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    # Mock the context manager to call rollback on exception, like the real get_db_session does

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None  # Don't suppress the exception
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    # When query doesn't have 'index_name' or 'knowledge_name' key, no specific filter is applied
    test_query = {
        "tenant_id": "test_tenant"
        # Missing index_name and knowledge_name keys
    }

    result = get_knowledge_record(test_query)

    assert result == {}


def test_get_knowledge_info_by_knowledge_ids_success(monkeypatch, mock_session):
    """Test retrieving knowledge info by knowledge ID list"""
    session, query = mock_session

    # Create a list of mock knowledge records
    mock_record1 = MockKnowledgeRecord()
    mock_record1.knowledge_id = 1
    mock_record1.index_name = "knowledge1"
    mock_record1.knowledge_name = "Knowledge Base 1"
    mock_record1.knowledge_sources = "elasticsearch"
    mock_record1.embedding_model_name = "model1"

    mock_record2 = MockKnowledgeRecord()
    mock_record2.knowledge_id = 2
    mock_record2.index_name = "knowledge2"
    mock_record2.knowledge_name = "Knowledge Base 2"
    mock_record2.knowledge_sources = "vectordb"
    mock_record2.embedding_model_name = "model2"

    mock_filter = MagicMock()
    mock_filter.all.return_value = [mock_record1, mock_record2]
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    # Mock the context manager to call rollback on exception, like the real get_db_session does

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None  # Don't suppress the exception
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    knowledge_ids = ["1", "2"]
    result = get_knowledge_info_by_knowledge_ids(knowledge_ids)

    expected = [
        {
            "knowledge_id": 1,
            "index_name": "knowledge1",
            "knowledge_name": "Knowledge Base 1",
            "knowledge_sources": "elasticsearch",
            "embedding_model_name": "model1"
        },
        {
            "knowledge_id": 2,
            "index_name": "knowledge2",
            "knowledge_name": "Knowledge Base 2",
            "knowledge_sources": "vectordb",
            "embedding_model_name": "model2"
        }
    ]

    assert result == expected


def test_get_knowledge_info_by_knowledge_ids_exception(monkeypatch, mock_session):
    """Test exception when retrieving knowledge info by knowledge ID list"""
    session, query = mock_session
    query.filter.side_effect = MockSQLAlchemyError("Database error")

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    # Mock the context manager to call rollback on exception, like the real get_db_session does

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None  # Don't suppress the exception
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    knowledge_ids = ["1", "2"]

    with pytest.raises(MockSQLAlchemyError, match="Database error"):
        get_knowledge_info_by_knowledge_ids(knowledge_ids)


def test_get_knowledge_ids_by_index_names_success(monkeypatch, mock_session):
    """Test retrieving knowledge IDs by index name list"""
    session, _ = mock_session

    # Mock query results
    class MockResult:
        def __init__(self, knowledge_id):
            self.knowledge_id = knowledge_id

    mock_results = [MockResult("1"), MockResult("2")]

    # Create a new mock for this specific function since it uses session.query(KnowledgeRecord.knowledge_id)
    mock_specific_query = MagicMock()
    mock_filter = MagicMock()
    mock_filter.all.return_value = mock_results
    mock_specific_query.filter.return_value = mock_filter

    # Reset session.query return value to handle specific query parameters
    def mock_query_func(*args, **kwargs):
        return mock_specific_query

    session.query = mock_query_func

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    # Mock the context manager to call rollback on exception, like the real get_db_session does

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None  # Don't suppress the exception
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    index_names = ["knowledge1", "knowledge2"]
    result = get_knowledge_ids_by_index_names(index_names)

    assert result == ["1", "2"]


def test_get_knowledge_ids_by_index_names_exception(monkeypatch, mock_session):
    """Test exception when retrieving knowledge IDs by index name list"""
    session, query = mock_session
    query.filter.side_effect = MockSQLAlchemyError("Database error")

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    # Mock the context manager to call rollback on exception, like the real get_db_session does

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None  # Don't suppress the exception
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    index_names = ["knowledge1", "knowledge2"]

    with pytest.raises(MockSQLAlchemyError, match="Database error"):
        get_knowledge_ids_by_index_names(index_names)


def test_get_knowledge_info_by_tenant_id_success(monkeypatch, mock_session):
    """Test retrieving knowledge info by tenant ID"""
    session, query = mock_session

    mock_record1 = MockKnowledgeRecord()
    mock_record1.knowledge_id = 1
    mock_record1.tenant_id = "tenant1"

    mock_record2 = MockKnowledgeRecord()
    mock_record2.knowledge_id = 2
    mock_record2.tenant_id = "tenant1"

    mock_filter = MagicMock()
    mock_filter.all.return_value = [mock_record1, mock_record2]
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    # Mock the context manager to call rollback on exception, like the real get_db_session does

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None  # Don't suppress the exception
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    # Mock as_dict function
    def mock_as_dict(record):
        return {"knowledge_id": record.knowledge_id, "tenant_id": record.tenant_id}

    monkeypatch.setattr("management.db.knowledge_base.repository.as_dict", mock_as_dict)

    tenant_id = "tenant1"
    result = get_knowledge_info_by_tenant_id(tenant_id)

    expected = [
        {"knowledge_id": 1, "tenant_id": "tenant1"},
        {"knowledge_id": 2, "tenant_id": "tenant1"}
    ]

    assert result == expected


def test_get_knowledge_info_by_tenant_id_orders_paginated_source(monkeypatch, mock_session):
    session, query = mock_session
    filtered_query = MagicMock()
    ordered_query = MagicMock()
    ordered_query.all.return_value = []
    filtered_query.order_by.return_value = ordered_query
    query.filter.return_value = filtered_query
    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx
    )

    result = get_knowledge_info_by_tenant_id("tenant1", ordered=True)

    assert result == []
    filtered_query.order_by.assert_called_once()


def test_get_knowledge_info_by_tenant_id_exception(monkeypatch, mock_session):
    """Test exception when retrieving knowledge info by tenant ID"""
    session, query = mock_session
    query.filter.side_effect = MockSQLAlchemyError("Database error")

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    # Mock the context manager to call rollback on exception, like the real get_db_session does

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None  # Don't suppress the exception
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    tenant_id = "tenant1"

    with pytest.raises(MockSQLAlchemyError, match="Database error"):
        get_knowledge_info_by_tenant_id(tenant_id)


def test_update_model_name_by_index_name_success(monkeypatch, mock_session):
    """Test updating model name by index name"""
    session, query = mock_session

    mock_update = MagicMock()
    mock_filter = MagicMock()
    mock_filter.update = mock_update
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    # Mock the context manager to call rollback on exception, like the real get_db_session does

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None  # Don't suppress the exception
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    result = update_model_name_by_index_name(
        "test_index", "new_model", "tenant1", "user1")

    assert result is True
    mock_update.assert_called_once_with(
        {"embedding_model_name": "new_model", "updated_by": "user1"})
    session.commit.assert_called_once()


def test_update_model_name_by_index_name_exception(monkeypatch, mock_session):
    """Test exception when updating model name by index name"""
    session, query = mock_session
    mock_update = MagicMock(side_effect=MockSQLAlchemyError("Database error"))
    mock_filter = MagicMock()
    mock_filter.update = mock_update
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    # Mock the context manager to call rollback on exception, like the real get_db_session does

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None  # Don't suppress the exception
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    with pytest.raises(MockSQLAlchemyError, match="Database error"):
        update_model_name_by_index_name(
            "test_index", "new_model", "tenant1", "user1")


def test_create_knowledge_record_with_index_name_only(monkeypatch, mock_session):
    """Test create_knowledge_record when only index_name is provided (no knowledge_name)"""
    session, _ = mock_session

    mock_record = MockKnowledgeRecord()
    mock_record.knowledge_id = 123
    mock_record.index_name = "test_index"
    # Should use index_name as knowledge_name
    mock_record.knowledge_name = "test_index"

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    # Mock the context manager to call rollback on exception, like the real get_db_session does

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None  # Don't suppress the exception
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    test_query = {
        "index_name": "test_index",
        "knowledge_describe": "Test description",
        "user_id": "test_user",
        "tenant_id": "test_tenant",
        "embedding_model_name": "test_model"
        # No knowledge_name provided
    }

    with patch('management.db.knowledge_base.repository.KnowledgeRecord', return_value=mock_record):
        result = create_knowledge_record(test_query)

    assert result == {
        "knowledge_id": 123,
        "index_name": "test_index",
        "knowledge_name": "test_index",
    }
    session.add.assert_called_once_with(mock_record)
    assert session.flush.call_count == 1
    session.commit.assert_not_called()


def test_create_knowledge_record_without_user_id(monkeypatch, mock_session):
    """Test create_knowledge_record without user_id"""
    session, _ = mock_session

    mock_record = MockKnowledgeRecord()
    mock_record.knowledge_id = 123
    mock_record.index_name = "test_index"
    mock_record.knowledge_name = "test_kb"

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    # Mock the context manager to call rollback on exception, like the real get_db_session does

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None  # Don't suppress the exception
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    test_query = {
        "index_name": "test_index",
        "knowledge_name": "test_kb",
        "knowledge_describe": "Test description",
        "tenant_id": "test_tenant",
        "embedding_model_name": "test_model"
        # No user_id provided
    }

    with patch('management.db.knowledge_base.repository.KnowledgeRecord', return_value=mock_record):
        result = create_knowledge_record(test_query)

    assert result["knowledge_id"] == 123
    session.add.assert_called_once_with(mock_record)
    session.commit.assert_not_called()


def test_create_knowledge_record_without_index_name_and_knowledge_name(monkeypatch, mock_session):
    """Test create_knowledge_record when neither index_name nor knowledge_name is provided"""
    session, _ = mock_session

    mock_record = MockKnowledgeRecord()
    mock_record.knowledge_id = 7
    mock_record.knowledge_name = None  # Both are None, so knowledge_name will be None

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    # Mock the context manager to call rollback on exception, like the real get_db_session does

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None  # Don't suppress the exception
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    # Deterministic index name
    monkeypatch.setattr(
        "management.db.knowledge_base.repository._generate_index_name", lambda _: "7-generated")

    test_query = {
        "knowledge_describe": "desc",
        "user_id": "user-1",
        "tenant_id": "tenant-1",
        "embedding_model_name": "model-x"
        # Neither index_name nor knowledge_name provided
    }

    with patch('management.db.knowledge_base.repository.KnowledgeRecord', return_value=mock_record):
        result = create_knowledge_record(test_query)

    assert result == {
        "knowledge_id": 7,
        "index_name": "7-generated",
        "knowledge_name": None,
    }
    assert mock_record.index_name == "7-generated"
    assert session.flush.call_count == 2  # initial insert + index_name update
    session.commit.assert_not_called()


def test_update_knowledge_record_without_user_id(monkeypatch, mock_session):
    """Test update_knowledge_record without user_id"""
    session, query = mock_session

    mock_record = MockKnowledgeRecord()
    mock_record.knowledge_describe = "old description"
    mock_record.updated_by = "original_user"

    mock_filter = MagicMock()
    mock_filter.with_for_update.return_value.first.return_value = mock_record
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    # Mock the context manager to call rollback on exception, like the real get_db_session does

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None  # Don't suppress the exception
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    test_query = {
        "index_name": "test_knowledge",
        "knowledge_describe": "Updated description"
        # No user_id provided
    }

    result = update_knowledge_record(test_query)

    assert result is True
    assert mock_record.knowledge_describe == "Updated description"
    # updated_by should remain unchanged when user_id is not provided
    assert mock_record.updated_by == "original_user"
    session.flush.assert_called_once()
    session.commit.assert_not_called()


def test_delete_knowledge_record_without_user_id(monkeypatch, mock_session):
    """Test delete_knowledge_record without user_id"""
    session, query = mock_session

    mock_record = MockKnowledgeRecord()
    mock_record.delete_flag = 'N'
    mock_record.updated_by = "original_user"

    mock_filter = MagicMock()
    mock_filter.with_for_update.return_value.first.return_value = mock_record
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    # Mock the context manager to call rollback on exception, like the real get_db_session does

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None  # Don't suppress the exception
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    test_query = {
        "index_name": "test_knowledge"
        # No user_id provided
    }

    result = delete_knowledge_record(test_query)

    assert result is True
    assert mock_record.delete_flag == 'Y'
    # updated_by should remain unchanged when user_id is not provided
    assert mock_record.updated_by == "original_user"
    session.flush.assert_called_once()
    session.commit.assert_not_called()


def test_get_knowledge_record_with_tenant_id_none(monkeypatch, mock_session):
    """Test get_knowledge_record with tenant_id explicitly set to None"""
    session, query = mock_session

    mock_record = MockKnowledgeRecord()
    mock_record.knowledge_id = 123

    mock_filter = MagicMock()
    mock_filter.first.return_value = mock_record
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    # Mock the context manager to call rollback on exception, like the real get_db_session does

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None  # Don't suppress the exception
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    expected_result = {"knowledge_id": 123}
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.as_dict", lambda x: expected_result)

    test_query = {
        "index_name": "test_knowledge",
        "tenant_id": None  # Explicitly None
    }

    result = get_knowledge_record(test_query)

    assert result == expected_result
    # Should not add tenant_id filter when tenant_id is None
    assert query.filter.call_count >= 1


def test_get_knowledge_record_by_knowledge_name_success(monkeypatch, mock_session):
    """Test successfully retrieving knowledge record by knowledge_name"""
    session, query = mock_session

    # Create mock knowledge record
    mock_record = MockKnowledgeRecord()
    mock_record.knowledge_id = 123
    mock_record.knowledge_name = "test_kb"

    mock_filter = MagicMock()
    mock_filter.first.return_value = mock_record
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    # Mock the context manager to call rollback on exception, like the real get_db_session does

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None  # Don't suppress the exception
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    # Mock as_dict function
    expected_result = {
        "knowledge_id": 123,
        "knowledge_name": "test_kb",
        "index_name": "test_index"
    }
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.as_dict", lambda x: expected_result)

    test_query = {
        "knowledge_name": "test_kb",
        "tenant_id": "test_tenant"
    }

    result = get_knowledge_record(test_query)

    assert result == expected_result


def test_get_knowledge_record_by_knowledge_name_not_found(monkeypatch, mock_session):
    """Test retrieving knowledge record by knowledge_name when not found"""
    session, query = mock_session

    mock_filter = MagicMock()
    mock_filter.first.return_value = None
    mock_filter.filter.return_value = mock_filter  # Support chaining
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    # Mock the context manager to call rollback on exception, like the real get_db_session does

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None  # Don't suppress the exception
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    test_query = {
        "knowledge_name": "nonexistent_kb",
        "tenant_id": "test_tenant"
    }

    result = get_knowledge_record(test_query)

    assert result == {}


def test_get_knowledge_record_filters_multimodal(monkeypatch, mock_session):
    session, query = mock_session
    mock_filter = MagicMock()
    mock_filter.first.return_value = MockKnowledgeRecord()
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None

    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    monkeypatch.setattr(
        "management.db.knowledge_base.repository.as_dict", lambda x: {"knowledge_id": 1})

    _ = get_knowledge_record({"index_name": "test_index", "is_multimodal": "Y"})

    assert query.filter.called


def test_get_knowledge_info_by_knowledge_ids_empty_list(monkeypatch, mock_session):
    """Test get_knowledge_info_by_knowledge_ids with empty list"""
    session, query = mock_session

    mock_filter = MagicMock()
    mock_filter.all.return_value = []
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    # Mock the context manager to call rollback on exception, like the real get_db_session does

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None  # Don't suppress the exception
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    knowledge_ids = []
    result = get_knowledge_info_by_knowledge_ids(knowledge_ids)

    assert result == []


def test_get_knowledge_info_by_knowledge_ids_includes_knowledge_name(monkeypatch, mock_session):
    """Test get_knowledge_info_by_knowledge_ids includes knowledge_name field"""
    session, query = mock_session

    mock_record1 = MockKnowledgeRecord()
    mock_record1.knowledge_id = 1
    mock_record1.index_name = "knowledge1"
    mock_record1.knowledge_name = "Knowledge Base 1"
    mock_record1.knowledge_sources = "elasticsearch"
    mock_record1.embedding_model_name = "model1"

    mock_filter = MagicMock()
    mock_filter.all.return_value = [mock_record1]
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    # Mock the context manager to call rollback on exception, like the real get_db_session does

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None  # Don't suppress the exception
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    knowledge_ids = ["1"]
    result = get_knowledge_info_by_knowledge_ids(knowledge_ids)

    expected = [
        {
            "knowledge_id": 1,
            "index_name": "knowledge1",
            "knowledge_name": "Knowledge Base 1",
            "knowledge_sources": "elasticsearch",
            "embedding_model_name": "model1"
        }
    ]

    assert result == expected
    assert "knowledge_name" in result[0]


def test_get_knowledge_info_by_knowledge_ids_with_none_knowledge_name(monkeypatch, mock_session):
    """Test get_knowledge_info_by_knowledge_ids when knowledge_name is None"""
    session, query = mock_session

    mock_record1 = MockKnowledgeRecord()
    mock_record1.knowledge_id = 1
    mock_record1.index_name = "knowledge1"
    mock_record1.knowledge_name = None  # None knowledge_name
    mock_record1.knowledge_sources = "elasticsearch"
    mock_record1.embedding_model_name = "model1"

    mock_filter = MagicMock()
    mock_filter.all.return_value = [mock_record1]
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    # Mock the context manager to call rollback on exception, like the real get_db_session does

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None  # Don't suppress the exception
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    knowledge_ids = ["1"]
    result = get_knowledge_info_by_knowledge_ids(knowledge_ids)

    expected = [
        {
            "knowledge_id": 1,
            "index_name": "knowledge1",
            "knowledge_name": None,
            "knowledge_sources": "elasticsearch",
            "embedding_model_name": "model1"
        }
    ]

    assert result == expected
    assert result[0]["knowledge_name"] is None


def test_get_index_name_by_knowledge_name_success(monkeypatch, mock_session):
    """Test successfully getting index_name by knowledge_name"""
    session, query = mock_session

    mock_record = MockKnowledgeRecord()
    mock_record.knowledge_name = "My Knowledge Base"
    mock_record.index_name = "123-abc123def456"
    mock_record.tenant_id = "tenant1"
    mock_record.delete_flag = 'N'

    mock_filter = MagicMock()
    mock_filter.first.return_value = mock_record
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    # Mock the context manager to call rollback on exception, like the real get_db_session does

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None  # Don't suppress the exception
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    result = get_index_name_by_knowledge_name("My Knowledge Base", "tenant1")

    assert result == "123-abc123def456"


def test_get_index_name_by_knowledge_name_not_found(monkeypatch, mock_session):
    """Test get_index_name_by_knowledge_name when knowledge base is not found"""
    session, query = mock_session

    mock_filter = MagicMock()
    mock_filter.first.return_value = None
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    # Mock the context manager to call rollback on exception, like the real get_db_session does

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None  # Don't suppress the exception
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    with pytest.raises(ValueError, match="Knowledge base 'Nonexistent KB' not found for the current tenant"):
        get_index_name_by_knowledge_name("Nonexistent KB", "tenant1")


def test_get_index_name_by_knowledge_name_exception(monkeypatch, mock_session):
    """Test exception when getting index_name by knowledge_name"""
    session, query = mock_session
    query.filter.side_effect = MockSQLAlchemyError("Database error")

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    # Mock the context manager to call rollback on exception, like the real get_db_session does

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None  # Don't suppress the exception
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    with pytest.raises(MockSQLAlchemyError, match="Database error"):
        get_index_name_by_knowledge_name("My Knowledge Base", "tenant1")


def test_generate_index_name_format(monkeypatch):
    """Test _generate_index_name generates correct format"""
    # Mock uuid to get deterministic result
    mock_uuid = MagicMock()
    mock_uuid.hex = "abc123def456"
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.uuid.uuid4", lambda: mock_uuid)

    result = _generate_index_name(123)

    assert result == "123-abc123def456"
    assert result.startswith("123-")
    assert len(result) == len("123-abc123def456")


def test_get_knowledge_ids_by_index_names_empty_list(monkeypatch, mock_session):
    """Test get_knowledge_ids_by_index_names with empty list"""
    session, _ = mock_session

    mock_specific_query = MagicMock()
    mock_filter = MagicMock()
    mock_filter.all.return_value = []
    mock_specific_query.filter.return_value = mock_filter

    def mock_query_func(*args, **kwargs):
        return mock_specific_query

    session.query = mock_query_func

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    # Mock the context manager to call rollback on exception, like the real get_db_session does

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None  # Don't suppress the exception
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    index_names = []
    result = get_knowledge_ids_by_index_names(index_names)

    assert result == []


def test_upsert_knowledge_record_create_new(monkeypatch, mock_session):
    """Test upsert_knowledge_record creates new record when not exists"""
    session, query = mock_session

    # Mock that no existing record is found
    mock_filter = MagicMock()
    mock_filter.first.return_value = None
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    # Mock the context manager to call rollback on exception, like the real get_db_session does

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None  # Don't suppress the exception
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    # Mock the same-session creator used to keep the existence check and limit
    # check in one transaction.
    expected_result = {
        "knowledge_id": 123,
        "index_name": "test_index",
        "knowledge_name": "test_kb"
    }

    with patch(
        'management.db.knowledge_base.repository._create_knowledge_record_in_session',
        return_value=expected_result,
    ):
        test_query = {
            "index_name": "test_index",
            "tenant_id": "test_tenant",
            "knowledge_name": "test_kb",
            "knowledge_describe": "Test description",
            "knowledge_sources": "elasticsearch",
            "embedding_model_name": "test_model",
            "user_id": "test_user"
        }

        result = upsert_knowledge_record(test_query)

        assert result == expected_result


def test_upsert_knowledge_record_update_existing(monkeypatch, mock_session):
    """Test upsert_knowledge_record updates existing record"""
    session, query = mock_session

    # Create mock existing record
    mock_existing_record = MockKnowledgeRecord()
    mock_existing_record.knowledge_id = 123
    mock_existing_record.index_name = "test_index"
    mock_existing_record.knowledge_name = "old_name"
    mock_existing_record.knowledge_describe = "old description"
    mock_existing_record.knowledge_sources = "old_source"
    mock_existing_record.embedding_model_name = "old_model"
    mock_existing_record.updated_by = "old_user"

    mock_filter = MagicMock()
    mock_filter.first.return_value = mock_existing_record
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    # Mock the context manager to call rollback on exception, like the real get_db_session does

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None  # Don't suppress the exception
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    test_query = {
        "index_name": "test_index",
        "tenant_id": "test_tenant",
        "knowledge_name": "updated_kb",
        "knowledge_describe": "Updated description",
        "knowledge_sources": "datamate",
        "embedding_model_name": "updated_model",
        "user_id": "updated_user"
    }

    result = upsert_knowledge_record(test_query)

    assert result == {
        "knowledge_id": 123,
        "index_name": "test_index",
        "knowledge_name": "updated_kb"
    }
    assert mock_existing_record.knowledge_name == "updated_kb"
    assert mock_existing_record.knowledge_describe == "Updated description"
    assert mock_existing_record.knowledge_sources == "datamate"
    assert mock_existing_record.embedding_model_name == "updated_model"
    assert mock_existing_record.updated_by == "updated_user"
    session.flush.assert_called_once()
    session.commit.assert_called_once()


def test_upsert_knowledge_record_exception(monkeypatch, mock_session):
    """Test exception during upsert_knowledge_record"""
    session, query = mock_session
    query.filter.side_effect = MockSQLAlchemyError("Database error")

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    # Mock the context manager to call rollback on exception, like the real get_db_session does

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None  # Don't suppress the exception
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    test_query = {
        "index_name": "test_index",
        "tenant_id": "test_tenant",
        "knowledge_name": "test_kb",
        "user_id": "test_user"
    }

    with pytest.raises(MockSQLAlchemyError, match="Database error"):
        upsert_knowledge_record(test_query)

    session.rollback.assert_called_once()


def test_get_knowledge_info_by_tenant_and_source_success(monkeypatch, mock_session):
    """Test retrieving knowledge info by tenant and source"""
    session, query = mock_session

    mock_record1 = MockKnowledgeRecord()
    mock_record1.knowledge_id = 1
    mock_record1.tenant_id = "tenant1"
    mock_record1.knowledge_sources = "datamate"

    mock_record2 = MockKnowledgeRecord()
    mock_record2.knowledge_id = 2
    mock_record2.tenant_id = "tenant1"
    mock_record2.knowledge_sources = "datamate"

    mock_filter = MagicMock()
    mock_filter.all.return_value = [mock_record1, mock_record2]
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    # Mock the context manager to call rollback on exception, like the real get_db_session does

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None  # Don't suppress the exception
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    # Mock as_dict function
    def mock_as_dict(record):
        return {
            "knowledge_id": record.knowledge_id,
            "tenant_id": record.tenant_id,
            "knowledge_sources": record.knowledge_sources
        }

    monkeypatch.setattr("management.db.knowledge_base.repository.as_dict", mock_as_dict)

    result = get_knowledge_info_by_tenant_and_source("tenant1", "datamate")

    expected = [
        {"knowledge_id": 1, "tenant_id": "tenant1",
            "knowledge_sources": "datamate"},
        {"knowledge_id": 2, "tenant_id": "tenant1", "knowledge_sources": "datamate"}
    ]

    assert result == expected


def test_get_knowledge_info_by_tenant_and_source_empty_result(monkeypatch, mock_session):
    """Test retrieving knowledge info by tenant and source returns empty list"""
    session, query = mock_session

    mock_filter = MagicMock()
    mock_filter.all.return_value = []
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    # Mock the context manager to call rollback on exception, like the real get_db_session does

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None  # Don't suppress the exception
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    result = get_knowledge_info_by_tenant_and_source("tenant1", "datamate")

    assert result == []


def test_get_knowledge_info_by_tenant_and_source_exception(monkeypatch, mock_session):
    """Test exception when retrieving knowledge info by tenant and source"""
    session, query = mock_session
    query.filter.side_effect = MockSQLAlchemyError("Database error")

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    # Mock the context manager to call rollback on exception, like the real get_db_session does

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None  # Don't suppress the exception
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    with pytest.raises(MockSQLAlchemyError, match="Database error"):
        get_knowledge_info_by_tenant_and_source("tenant1", "datamate")


def test_get_knowledge_name_map_by_index_names_success(monkeypatch, mock_session):
    """Test successfully getting knowledge name map by index names"""
    session, query = mock_session

    # Create mock records with index_name and knowledge_name
    class MockRow:
        def __init__(self, index_name, knowledge_name):
            self.index_name = index_name
            self.knowledge_name = knowledge_name

    mock_rows = [
        MockRow("index1", "Knowledge Base 1"),
        MockRow("index2", "Knowledge Base 2"),
    ]

    mock_filter = MagicMock()
    mock_filter.all.return_value = mock_rows
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    index_names = ["index1", "index2"]
    result = get_knowledge_name_map_by_index_names(index_names, tenant_id="tenant-1")

    expected = {
        "index1": "Knowledge Base 1",
        "index2": "Knowledge Base 2",
    }
    assert result == expected
    assert any("tenant_id" in str(condition) for condition in query.filter.call_args.args)


def test_get_knowledge_name_map_by_index_names_with_fallback(monkeypatch, mock_session):
    """Test get_knowledge_name_map_by_index_names uses index_name as fallback when not found"""
    session, query = mock_session

    # Only return one of the two index names
    class MockRow:
        def __init__(self, index_name, knowledge_name):
            self.index_name = index_name
            self.knowledge_name = knowledge_name

    mock_rows = [
        MockRow("index1", "Knowledge Base 1"),
        # index2 is not found in database
    ]

    mock_filter = MagicMock()
    mock_filter.all.return_value = mock_rows
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    index_names = ["index1", "index2"]
    result = get_knowledge_name_map_by_index_names(index_names, tenant_id="tenant-1")

    expected = {
        "index1": "Knowledge Base 1",
        "index2": "index2",  # Falls back to index_name
    }
    assert result == expected


def test_get_knowledge_name_map_by_index_names_empty_list(monkeypatch):
    """Test get_knowledge_name_map_by_index_names with empty list returns empty dict"""
    result = get_knowledge_name_map_by_index_names([], tenant_id="tenant-1")

    assert result == {}


def test_get_knowledge_name_map_by_index_names_no_results(monkeypatch, mock_session):
    """Test get_knowledge_name_map_by_index_names when no records found"""
    session, query = mock_session

    mock_filter = MagicMock()
    mock_filter.all.return_value = []
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    index_names = ["nonexistent1", "nonexistent2"]
    result = get_knowledge_name_map_by_index_names(index_names, tenant_id="tenant-1")

    # Should return index_names as fallback for all
    expected = {
        "nonexistent1": "nonexistent1",
        "nonexistent2": "nonexistent2",
    }
    assert result == expected


def test_get_knowledge_name_map_by_index_names_exception(monkeypatch, mock_session):
    """Test exception during get_knowledge_name_map_by_index_names"""
    session, query = mock_session
    query.filter.side_effect = MockSQLAlchemyError("Database error")

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session

    def mock_exit(exc_type, exc_val, exc_tb):
        if exc_type is not None:
            session.rollback()
        return None
    mock_ctx.__exit__.side_effect = mock_exit
    monkeypatch.setattr(
        "management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    with pytest.raises(MockSQLAlchemyError, match="Database error"):
        get_knowledge_name_map_by_index_names(["index1", "index2"], tenant_id="tenant-1")


def test_get_index_name_by_knowledge_name_fallback_to_index_name(monkeypatch, mock_session):
    session, query = mock_session
    mock_filter = MagicMock()
    mock_filter.first.side_effect = [None, MockKnowledgeRecord(index_name="idx-1")]
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    result = get_index_name_by_knowledge_name("idx-1", "tenant1")
    assert result == "idx-1"


def test_update_summary_frequency_paths(monkeypatch, mock_session):
    session, query = mock_session
    rec = MockKnowledgeRecord(index_name="idx-1")
    mock_filter = MagicMock()
    mock_filter.first.return_value = rec
    query.filter.return_value = mock_filter
    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)

    assert update_summary_frequency("idx-1", "1d", "tenant-1", "user-1") is True
    assert rec.summary_frequency == "1d"
    assert rec.updated_by == "user-1"

    mock_filter.first.return_value = None
    assert update_summary_frequency("idx-404", "1d", "tenant-1", "user-1") is False

    with pytest.raises(ValueError):
        update_summary_frequency("idx-1", "bad-frequency", "tenant-1", "user-1")


def test_update_last_times_and_get_auto_summary(monkeypatch, mock_session):
    session, query = mock_session
    rec = MockKnowledgeRecord(index_name="idx-1")
    mock_filter = MagicMock()
    mock_filter.first.return_value = rec
    mock_filter.all.return_value = [rec]
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr("management.db.knowledge_base.repository.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr("management.db.knowledge_base.repository.as_dict", lambda r: {"index_name": r.index_name})

    update_last_summary_time("idx-1")
    update_last_doc_update_time("idx-1")
    session.commit.assert_called()

    rows = get_knowledge_bases_for_auto_summary()
    assert rows == [{"index_name": "idx-1"}]


@pytest.mark.parametrize(
    "func_name,args,kwargs",
    [
        ("create_knowledge_record", ({"index_name": "i1"},), {}),
        ("upsert_knowledge_record", ({"index_name": "i1", "tenant_id": "t1"},), {}),
        ("update_knowledge_record", ({"index_name": "i1"},), {}),
        ("delete_knowledge_record", ({"index_name": "i1"},), {}),
        ("get_knowledge_record", ({"index_name": "i1"},), {}),
        ("get_knowledge_info_by_knowledge_ids", (["1"],), {}),
        ("get_knowledge_ids_by_index_names", (["i1"],), {}),
        ("get_knowledge_info_by_tenant_id", ("t1",), {}),
        ("get_knowledge_info_by_tenant_and_source", ("t1", "datamate"), {}),
        ("update_model_name_by_index_name", ("i1", "m1", "t1", "u1"), {}),
        ("get_index_name_by_knowledge_name", ("kb1", "t1"), {}),
        ("get_knowledge_name_map_by_index_names", (["i1"], "t1"), {}),
        ("update_summary_frequency", ("i1", "1d", "t1", "u1"), {}),
        ("update_last_summary_time", ("i1",), {}),
        ("update_last_doc_update_time", ("i1",), {}),
        ("get_knowledge_bases_for_auto_summary", tuple(), {}),
        ("get_knowledge_info_by_ids_and_tenant", ([1], "t1"), {}),
    ],
)
def test_sqlalchemy_error_paths_raise(monkeypatch, func_name, args, kwargs):
    """
    Cover SQLAlchemyError branches for DB operations by forcing get_db_session
    context enter to fail.
    """
    from management.db.knowledge_base import repository as knowledge_db_module

    mock_ctx = MagicMock()
    mock_ctx.__enter__.side_effect = MockSQLAlchemyError("db-error")
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr(knowledge_db_module, "get_db_session", lambda: mock_ctx)

    target = getattr(knowledge_db_module, func_name)
    with pytest.raises(MockSQLAlchemyError, match="db-error"):
        target(*args, **kwargs)

def test_get_knowledge_info_by_ids_and_tenant_empty(monkeypatch, mock_session):
    """Empty id list short-circuits without touching the DB."""
    session, _ = mock_session
    setup_mock_db_session(monkeypatch, session)

    assert get_knowledge_info_by_ids_and_tenant([], "t1") == []
    session.query.assert_not_called()


def test_get_knowledge_info_by_ids_and_tenant_preserves_order(monkeypatch, mock_session):
    """Results follow the requested id order and skip ids missing from the DB."""
    session, mock_query = mock_session
    setup_mock_db_session(monkeypatch, session)

    rec_b = MockKnowledgeRecord(
        knowledge_id=2, index_name="idx_b", knowledge_name="KB B",
        knowledge_sources="elasticsearch", embedding_model_name="model-b",
        embedding_model_id=9,
    )
    rec_a = MockKnowledgeRecord(
        knowledge_id=1, index_name="idx_a", knowledge_name="KB A",
        knowledge_sources="elasticsearch", embedding_model_name="model-a",
        embedding_model_id=10,
    )
    # The DB layer returns records in arbitrary order; the function must
    # re-order them according to the requested ids.
    mock_query.filter.return_value.all.return_value = [rec_b, rec_a]

    result = get_knowledge_info_by_ids_and_tenant([1, 2, 3], "t1")

    assert [item["knowledge_id"] for item in result] == [1, 2]
    assert result[0]["index_name"] == "idx_a"
    assert result[0]["embedding_model_id"] == 10
    assert result[1]["knowledge_name"] == "KB B"
    assert result[1]["embedding_model_id"] == 9


def test_private_knowledge_queries_filter_and_serialize(monkeypatch, mock_session):
    from management.db.knowledge_base import repository as knowledge_db_module

    session, query = mock_session
    setup_mock_db_session(monkeypatch, session)
    records = [
        MockKnowledgeRecord(
            knowledge_id=1,
            index_name="private-a",
            knowledge_name="Private A",
            created_by="user-a",
            ingroup_permission="PRIVATE",
        )
    ]
    query.filter.return_value.all.return_value = records
    monkeypatch.setattr(
        knowledge_db_module,
        "as_dict",
        lambda record: {
            "knowledge_id": record.knowledge_id,
            "index_name": record.index_name,
            "created_by": record.created_by,
        },
    )

    assert knowledge_db_module.get_private_knowledge_info_by_tenant_id("tenant-a") == [
        {"knowledge_id": 1, "index_name": "private-a", "created_by": "user-a"}
    ]
    assert knowledge_db_module.get_private_knowledge_info_by_creator(
        "tenant-a", "user-a"
    ) == [
        {"knowledge_id": 1, "index_name": "private-a", "created_by": "user-a"}
    ]
    assert query.filter.call_count == 2
