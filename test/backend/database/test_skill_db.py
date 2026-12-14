# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Unit tests for management.db.skill.repository module."""
from test.common.contract_stubs import install_shared_contract_stub
from test.common.contract_stubs import install_business_constant_stubs, install_business_contract_stubs
import sys
import os
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../../backend"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../../sdk"))

import pytest
from unittest.mock import patch, MagicMock
from datetime import datetime


@pytest.fixture(autouse=True)
def _default_to_ordinary_agent(monkeypatch):
    """Isolate the Agent collaborator without importing its database graph."""
    from management.db import agent as agent_package

    agent_db_mock = types.ModuleType("management.db.agent.repository")
    agent_db_mock.is_system_agent = MagicMock(return_value=False)
    monkeypatch.setitem(sys.modules, "management.db.agent.repository", agent_db_mock)
    monkeypatch.setattr(agent_package, "repository", agent_db_mock, raising=False)

boto3_mock = MagicMock()
sys.modules['boto3'] = boto3_mock

consts_mock = MagicMock()
consts_mock.const = MagicMock()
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
consts_mock.const.MAX_SKILLS_PER_TENANT = 1000
sys.modules['consts'] = consts_mock
sys.modules['contracts.constants.environment'] = consts_mock.const
install_business_constant_stubs(consts_mock.const)
install_business_contract_stubs(MagicMock())

error_code_mock = types.ModuleType('contracts.errors.codes')
error_code_mock.ErrorCode = types.SimpleNamespace(
    TENANT_RESOURCE_EXCEEDED="120104",
    FILE_TOO_LARGE="000403",
)
exceptions_mock = types.ModuleType('contracts.errors.exceptions')

class AppException(Exception):
    def __init__(self, _error_code=None, message=None, details=None):
        self.details = details or {}
        super().__init__(message or _error_code)


class TenantResourceLimitError(AppException):
    code = "120104"


exceptions_mock.AppException = AppException
exceptions_mock.TenantResourceLimitError = TenantResourceLimitError
install_shared_contract_stub(error_code_mock, 'error_code')
install_shared_contract_stub(exceptions_mock, 'exceptions')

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

db_models_mock = MagicMock()
sys.modules['management.db.models'] = db_models_mock
sys.modules['management.db.models'] = db_models_mock

utils_skill_params_mock = MagicMock()
utils_skill_params_mock.strip_params_comments_for_db = lambda x: x
utils_str_utils_mock = types.ModuleType('management.utils.serialization')
utils_str_utils_mock.convert_list_to_string = lambda items: "" if items is None else ",".join(str(item) for item in items)
utils_str_utils_mock.convert_string_to_list = (
    lambda items: [] if not items else [int(item.strip()) for item in items.split(",") if item.strip().isdigit()]
)
sys.modules['utils'] = MagicMock()
sys.modules['management.services.permission.identity.session'] = MagicMock()
sys.modules['management.services.skill.params'] = utils_skill_params_mock
sys.modules['management.utils.serialization'] = utils_str_utils_mock
sys.modules['backend.utils'] = MagicMock()
sys.modules['management.services.skill.params'] = utils_skill_params_mock
sys.modules['management.utils.serialization'] = utils_str_utils_mock

from management.db.skill.repository import _params_value_for_db, _build_skill_update_values, _replace_skill_tool_relations, create_or_update_skill_by_skill_info, query_skill_instances_by_agent_id, query_enabled_skill_instances, query_skill_instance_by_id, search_skills_for_agent, delete_skills_by_agent_id, delete_skill_instances_by_skill_id, delete_skill_instances_by_tenant, list_skill_permission_summaries, list_skills, get_skill_by_name, get_skill_by_id, get_skill_by_id_global, create_skill, update_skill, update_skill_by_id, delete_skill, get_tool_names_by_ids, get_tool_ids_by_names, get_tool_names_by_skill_name, get_skill_with_tool_names, list_global_official_skills, check_skill_list_initialized, upsert_scanned_skills, _get_tool_ids, _to_dict


def _system_config_snapshot(**changes):
    from test.backend.configuration.helpers import system_config_snapshot

    return system_config_snapshot(**changes)


@pytest.fixture(autouse=True)
def _default_system_configuration(monkeypatch):
    monkeypatch.setattr(
        "management.db.skill.repository.get_config_snapshot",
        _system_config_snapshot,
    )


class MockSkillInstance:
    """Mock SkillInstance model for testing."""
    def __init__(self, **kwargs):
        self.skill_instance_id = kwargs.get('skill_instance_id', 1)
        self.skill_id = kwargs.get('skill_id', 1)
        self.agent_id = kwargs.get('agent_id', 1)
        self.user_id = kwargs.get('user_id', 'user1')
        self.tenant_id = kwargs.get('tenant_id', 'tenant1')
        self.enabled = kwargs.get('enabled', True)
        self.delete_flag = kwargs.get('delete_flag', 'N')
        self.version_no = kwargs.get('version_no', 0)
        self.created_by = kwargs.get('created_by', 'user1')
        self.updated_by = kwargs.get('updated_by', 'user1')
        self.created_at = kwargs.get('created_at')
        self.updated_at = kwargs.get('updated_at')
        self.create_time = kwargs.get('create_time', datetime.now())
        self.update_time = kwargs.get('update_time', datetime.now())
        self.__dict__.update(kwargs)


class MockSkillInfo:
    """Mock SkillInfo model for testing."""
    def __init__(self, **kwargs):
        self.skill_id = kwargs.get('skill_id', 1)
        self.skill_name = kwargs.get('skill_name', 'test_skill')
        self.tenant_id = kwargs.get('tenant_id', 'tenant1')
        self.skill_description = kwargs.get('skill_description', 'Test description')
        self.skill_tags = kwargs.get('skill_tags', ['tag1'])
        self.skill_content = kwargs.get('skill_content', 'Test content')
        self.config_schemas = kwargs.get('config_schemas', {})
        self.config_values = kwargs.get('config_values', {})
        self.source = kwargs.get('source', 'custom')
        self.source_repository_id = kwargs.get('source_repository_id')
        self.group_ids = kwargs.get('group_ids', '')
        self.ingroup_permission = kwargs.get('ingroup_permission')
        self.created_by = kwargs.get('created_by', 'creator1')
        self.create_time = kwargs.get('create_time', datetime.now())
        self.updated_by = kwargs.get('updated_by', 'updater1')
        self.update_time = kwargs.get('update_time', datetime.now())
        self.delete_flag = kwargs.get('delete_flag', 'N')
        self.__dict__.update(kwargs)


class MockSkillToolRelation:
    """Mock SkillToolRelation model for testing."""
    def __init__(self, **kwargs):
        self.skill_id = kwargs.get('skill_id', 1)
        self.tool_id = kwargs.get('tool_id', 1)
        self.create_time = kwargs.get('create_time', datetime.now())
        self.__dict__.update(kwargs)


class MockToolInfo:
    """Mock ToolInfo model for testing."""
    def __init__(self, **kwargs):
        self.tool_id = kwargs.get('tool_id', 1)
        self.name = kwargs.get('name', 'test_tool')
        self.delete_flag = kwargs.get('delete_flag', 'N')
        self.author = kwargs.get('author', 'tenant1')
        self.__dict__.update(kwargs)


@pytest.fixture
def mock_session():
    """Create a mock database session."""
    mock_session = MagicMock()
    mock_query = MagicMock()
    mock_session.query.return_value = mock_query
    return mock_session, mock_query


# ===== _params_value_for_db Tests =====

class TestParamsValueForDb:
    """Tests for _params_value_for_db helper function."""

    def test_params_value_for_db_none(self):
        """Test that None input returns None."""
        result = _params_value_for_db(None)
        assert result is None

    def test_params_value_for_db_dict_with_comments(self, monkeypatch):
        """Test stripping _comment keys from dict."""
        monkeypatch.setattr(
            "management.db.skill.repository.strip_params_comments_for_db",
            lambda x: {k: v for k, v in x.items() if k != '_comment'} if isinstance(x, dict) else x
        )
        input_data = {"key1": "value1", "_comment": "This is a comment"}
        result = _params_value_for_db(input_data)
        assert "_comment" not in result
        assert result["key1"] == "value1"

    def test_params_value_for_db_nested_structure(self, monkeypatch):
        """Test handling nested dict structures."""
        monkeypatch.setattr(
            "management.db.skill.repository.strip_params_comments_for_db",
            lambda x: x
        )
        input_data = {
            "outer": {"inner": "value", "_comment": "nested comment"},
            "_comment": "top comment"
        }
        result = _params_value_for_db(input_data)
        assert "outer" in result


@pytest.fixture(autouse=True)
def isolated_denylist_policy(monkeypatch):
    """Keep the database unit's stubbed ORM independent of the policy service."""
    from management.db.skill import repository
    from management.services.configuration import resource_denylist

    monkeypatch.setattr(repository, "select", lambda *args: MagicMock())
    monkeypatch.setattr(repository, "or_", lambda *args: MagicMock())
    monkeypatch.setattr(resource_denylist, "require_skill_allowed", MagicMock())


# ===== create_or_update_skill_by_skill_info Tests =====

class TestCreateOrUpdateSkillBySkillInfo:
    """Tests for create_or_update_skill_by_skill_info function."""

    def test_update_existing_skill_instance(self, monkeypatch, mock_session):
        """Test updating an existing skill instance."""
        session, query = mock_session
        mock_skill_instance = MockSkillInstance(
            skill_instance_id=1,
            skill_id=1,
            agent_id=1,
            tenant_id='tenant1',
            enabled=True
        )

        mock_first = MagicMock()
        mock_first.return_value = mock_skill_instance
        mock_filter = MagicMock()
        mock_filter.first = mock_first
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)
        monkeypatch.setattr(
            "management.db.skill.repository.as_dict",
            lambda obj: obj.__dict__ if hasattr(obj, '__dict__') else obj
        )

        skill_info = MagicMock()
        skill_info.__dict__ = {
            'agent_id': 1,
            'skill_id': 1,
            'enabled': False
        }

        result = create_or_update_skill_by_skill_info(
            skill_info, 'tenant1', 'user1'
        )

        mock_first.assert_called_once()
        assert mock_skill_instance.enabled is False
        assert mock_skill_instance.updated_by == 'user1'

    def test_create_new_skill_instance(self, monkeypatch, mock_session):
        """Test creating a new skill instance."""
        session, query = mock_session

        mock_first = MagicMock()
        mock_first.return_value = None
        mock_filter = MagicMock()
        mock_filter.first = mock_first
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)
        monkeypatch.setattr(
            "management.db.skill.repository.as_dict",
            lambda obj: obj.__dict__ if hasattr(obj, '__dict__') else obj
        )
        monkeypatch.setattr(
            "management.db.skill.repository.filter_property",
            lambda data, model: data
        )

        class MockSkillInstanceClass:
            tenant_id = MagicMock()
            agent_id = MagicMock()
            skill_id = MagicMock()
            delete_flag = MagicMock()
            version_no = MagicMock()
            user_id = MagicMock()
            created_by = MagicMock()
            updated_by = MagicMock()
            enabled = MagicMock()

            def __init__(self, **kwargs):
                for key, value in kwargs.items():
                    setattr(self, key, value)

        monkeypatch.setattr(
            "management.db.skill.repository.SkillInstance",
            MockSkillInstanceClass
        )
        session.add = MagicMock()
        session.flush = MagicMock()

        skill_info = MagicMock()
        skill_info.__dict__ = {
            'agent_id': 1,
            'skill_id': 1,
            'enabled': True
        }

        result = create_or_update_skill_by_skill_info(
            skill_info, 'tenant1', 'user1'
        )

        session.add.assert_called_once()
        session.flush.assert_called_once()

    def test_skill_info_as_dict(self, monkeypatch, mock_session):
        """Test when skill_info is already a dict."""
        session, query = mock_session
        mock_skill_instance = MockSkillInstance(skill_id=1)

        mock_first = MagicMock()
        mock_first.return_value = mock_skill_instance
        mock_filter = MagicMock()
        mock_filter.first = mock_first
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)
        monkeypatch.setattr(
            "management.db.skill.repository.as_dict",
            lambda obj: obj.__dict__ if hasattr(obj, '__dict__') else obj
        )

        skill_info = {'agent_id': 1, 'skill_id': 1, 'enabled': True}

        result = create_or_update_skill_by_skill_info(
            skill_info, 'tenant1', 'user1'
        )

        assert mock_skill_instance.skill_id == 1

    def test_skill_info_setdefault_values(self, monkeypatch, mock_session):
        """Test that setdefault values are applied correctly."""
        session, query = mock_session
        mock_skill_instance = MockSkillInstance(skill_id=1)

        mock_first = MagicMock()
        mock_first.return_value = mock_skill_instance
        mock_filter = MagicMock()
        mock_filter.first = mock_first
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)
        monkeypatch.setattr(
            "management.db.skill.repository.as_dict",
            lambda obj: obj.__dict__ if hasattr(obj, '__dict__') else obj
        )

        skill_info = MagicMock()
        skill_info.__dict__ = {
            'agent_id': 1,
            'skill_id': 1
        }

        result = create_or_update_skill_by_skill_info(
            skill_info, 'tenant1', 'user1', version_no=5
        )

        assert mock_skill_instance.tenant_id == 'tenant1'
        assert mock_skill_instance.user_id == 'user1'
        assert mock_skill_instance.version_no == 5
        assert mock_skill_instance.created_by == 'user1'
        assert mock_skill_instance.updated_by == 'user1'

    def test_update_with_non_model_attribute(self, monkeypatch, mock_session):
        """Test that non-model attributes are ignored during update."""
        session, query = mock_session
        mock_skill_instance = MockSkillInstance(skill_id=1)

        mock_first = MagicMock()
        mock_first.return_value = mock_skill_instance
        mock_filter = MagicMock()
        mock_filter.first = mock_first
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)
        monkeypatch.setattr(
            "management.db.skill.repository.as_dict",
            lambda obj: obj.__dict__ if hasattr(obj, '__dict__') else obj
        )

        skill_info = MagicMock()
        skill_info.__dict__ = {
            'agent_id': 1,
            'skill_id': 1,
            'enabled': True,
            'non_model_field': 'should_be_ignored'
        }

        result = create_or_update_skill_by_skill_info(
            skill_info, 'tenant1', 'user1'
        )

        assert mock_skill_instance.skill_id == 1

    def test_update_with_existing_tenant_id_in_skill_info(self, monkeypatch, mock_session):
        """Test that skill_info's tenant_id is not overwritten."""
        session, query = mock_session
        mock_skill_instance = MockSkillInstance(skill_id=1, tenant_id='original_tenant')

        mock_first = MagicMock()
        mock_first.return_value = mock_skill_instance
        mock_filter = MagicMock()
        mock_filter.first = mock_first
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)
        monkeypatch.setattr(
            "management.db.skill.repository.as_dict",
            lambda obj: obj.__dict__ if hasattr(obj, '__dict__') else obj
        )

        skill_info = MagicMock()
        skill_info.__dict__ = {
            'agent_id': 1,
            'skill_id': 1,
            'tenant_id': 'skill_tenant'
        }

        result = create_or_update_skill_by_skill_info(
            skill_info, 'tenant1', 'user1'
        )

        assert mock_skill_instance.tenant_id == 'skill_tenant'


# ===== query_skill_instances_by_agent_id Tests =====

class TestQuerySkillInstancesByAgentId:
    """Tests for query_skill_instances_by_agent_id function."""

    def test_query_returns_multiple_instances(self, monkeypatch, mock_session):
        """Test querying with multiple results."""
        session, query = mock_session
        mock_instance1 = MockSkillInstance(skill_instance_id=1, skill_id=1)
        mock_instance2 = MockSkillInstance(skill_instance_id=2, skill_id=2)

        mock_all = MagicMock()
        mock_all.return_value = [mock_instance1, mock_instance2]
        mock_filter = MagicMock()
        mock_filter.all = mock_all
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)
        monkeypatch.setattr(
            "management.db.skill.repository.as_dict",
            lambda obj: obj.__dict__ if hasattr(obj, '__dict__') else obj
        )

        result = query_skill_instances_by_agent_id(1, 'tenant1')

        assert len(result) == 2
        assert result[0]['skill_instance_id'] == 1
        assert result[1]['skill_instance_id'] == 2

    def test_query_returns_empty_list(self, monkeypatch, mock_session):
        """Test querying with no results."""
        session, query = mock_session

        mock_all = MagicMock()
        mock_all.return_value = []
        mock_filter = MagicMock()
        mock_filter.all = mock_all
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)
        monkeypatch.setattr(
            "management.db.skill.repository.as_dict",
            lambda obj: obj.__dict__ if hasattr(obj, '__dict__') else obj
        )

        result = query_skill_instances_by_agent_id(1, 'tenant1')

        assert result == []

    def test_query_with_custom_version_no(self, monkeypatch, mock_session):
        """Test querying with specific version number."""
        session, query = mock_session
        mock_instance = MockSkillInstance(skill_instance_id=1, version_no=5)

        mock_all = MagicMock()
        mock_all.return_value = [mock_instance]
        mock_filter = MagicMock()
        mock_filter.all = mock_all
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)
        monkeypatch.setattr(
            "management.db.skill.repository.as_dict",
            lambda obj: obj.__dict__ if hasattr(obj, '__dict__') else obj
        )

        result = query_skill_instances_by_agent_id(1, 'tenant1', version_no=5)

        assert len(result) == 1
        assert result[0]['version_no'] == 5


# ===== query_enabled_skill_instances Tests =====

class TestQueryEnabledSkillInstances:
    """Tests for query_enabled_skill_instances function."""

    def test_query_enabled_returns_enabled_only(self, monkeypatch, mock_session):
        """Test querying only returns enabled instances."""
        session, query = mock_session
        mock_instance = MockSkillInstance(
            skill_instance_id=1,
            enabled=True
        )

        mock_all = MagicMock()
        mock_all.return_value = [mock_instance]
        mock_filter = MagicMock()
        mock_filter.all = mock_all
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)
        monkeypatch.setattr(
            "management.db.skill.repository.as_dict",
            lambda obj: obj.__dict__ if hasattr(obj, '__dict__') else obj
        )

        result = query_enabled_skill_instances(1, 'tenant1')

        assert len(result) == 1
        assert result[0]['enabled'] is True

    def test_query_enabled_empty_result(self, monkeypatch, mock_session):
        """Test querying enabled returns empty when none exist."""
        session, query = mock_session

        mock_all = MagicMock()
        mock_all.return_value = []
        mock_filter = MagicMock()
        mock_filter.all = mock_all
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)
        monkeypatch.setattr(
            "management.db.skill.repository.as_dict",
            lambda obj: obj.__dict__ if hasattr(obj, '__dict__') else obj
        )

        result = query_enabled_skill_instances(999, 'tenant1')

        assert result == []

    def test_query_enabled_with_version(self, monkeypatch, mock_session):
        """Test querying enabled with specific version."""
        session, query = mock_session
        mock_instance = MockSkillInstance(
            skill_instance_id=1,
            enabled=True,
            version_no=3
        )

        mock_all = MagicMock()
        mock_all.return_value = [mock_instance]
        mock_filter = MagicMock()
        mock_filter.all = mock_all
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)
        monkeypatch.setattr(
            "management.db.skill.repository.as_dict",
            lambda obj: obj.__dict__ if hasattr(obj, '__dict__') else obj
        )

        result = query_enabled_skill_instances(1, 'tenant1', version_no=3)

        assert len(result) == 1
        assert result[0]['version_no'] == 3


# ===== query_skill_instance_by_id Tests =====

class TestQuerySkillInstanceById:
    """Tests for query_skill_instance_by_id function."""

    def test_query_by_id_found(self, monkeypatch, mock_session):
        """Test querying by agent_id and skill_id returns result."""
        session, query = mock_session
        mock_instance = MockSkillInstance(
            skill_instance_id=1,
            skill_id=5,
            agent_id=10
        )

        mock_first = MagicMock()
        mock_first.return_value = mock_instance
        mock_filter = MagicMock()
        mock_filter.first = mock_first
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)
        monkeypatch.setattr(
            "management.db.skill.repository.as_dict",
            lambda obj: obj.__dict__ if hasattr(obj, '__dict__') else obj
        )

        result = query_skill_instance_by_id(10, 5, 'tenant1')

        assert result is not None
        assert result['skill_id'] == 5
        assert result['agent_id'] == 10

    def test_query_by_id_not_found(self, monkeypatch, mock_session):
        """Test querying by agent_id and skill_id returns None when not found."""
        session, query = mock_session

        mock_first = MagicMock()
        mock_first.return_value = None
        mock_filter = MagicMock()
        mock_filter.first = mock_first
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)

        result = query_skill_instance_by_id(10, 999, 'tenant1')

        assert result is None

    def test_query_by_id_with_version(self, monkeypatch, mock_session):
        """Test querying by id with specific version."""
        session, query = mock_session
        mock_instance = MockSkillInstance(
            skill_instance_id=1,
            skill_id=5,
            agent_id=10,
            version_no=7
        )

        mock_first = MagicMock()
        mock_first.return_value = mock_instance
        mock_filter = MagicMock()
        mock_filter.first = mock_first
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)
        monkeypatch.setattr(
            "management.db.skill.repository.as_dict",
            lambda obj: obj.__dict__ if hasattr(obj, '__dict__') else obj
        )

        result = query_skill_instance_by_id(10, 5, 'tenant1', version_no=7)

        assert result is not None
        assert result['version_no'] == 7


# ===== search_skills_for_agent Tests =====

class TestSearchSkillsForAgent:
    """Tests for search_skills_for_agent function."""

    def test_search_returns_enabled_skills(self, monkeypatch, mock_session):
        """Test searching returns only enabled skills."""
        session, query = mock_session
        mock_instance = MockSkillInstance(
            skill_instance_id=1,
            skill_id=5,
            enabled=True
        )

        mock_all = MagicMock()
        mock_all.return_value = [mock_instance]
        mock_filter = MagicMock()
        mock_filter.all = mock_all
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)
        monkeypatch.setattr(
            "management.db.skill.repository.as_dict",
            lambda obj: obj.__dict__ if hasattr(obj, '__dict__') else obj
        )

        result = search_skills_for_agent(1, 'tenant1')

        assert len(result) == 1
        assert result[0]['enabled'] is True

    def test_search_returns_empty_for_disabled_only(self, monkeypatch, mock_session):
        """Test searching returns empty when all skills are disabled."""
        session, query = mock_session

        mock_all = MagicMock()
        mock_all.return_value = []
        mock_filter = MagicMock()
        mock_filter.all = mock_all
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)
        monkeypatch.setattr(
            "management.db.skill.repository.as_dict",
            lambda obj: obj.__dict__ if hasattr(obj, '__dict__') else obj
        )

        result = search_skills_for_agent(999, 'tenant1')

        assert result == []

    def test_search_with_version(self, monkeypatch, mock_session):
        """Test searching with specific version number."""
        session, query = mock_session
        mock_instance = MockSkillInstance(
            skill_instance_id=1,
            version_no=4
        )

        mock_all = MagicMock()
        mock_all.return_value = [mock_instance]
        mock_filter = MagicMock()
        mock_filter.all = mock_all
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)
        monkeypatch.setattr(
            "management.db.skill.repository.as_dict",
            lambda obj: obj.__dict__ if hasattr(obj, '__dict__') else obj
        )

        result = search_skills_for_agent(1, 'tenant1', version_no=4)

        assert len(result) == 1
        assert result[0]['version_no'] == 4

    def test_search_multiple_skills(self, monkeypatch, mock_session):
        """Test searching with multiple enabled skills."""
        session, query = mock_session
        mock_instance1 = MockSkillInstance(skill_instance_id=1, skill_id=1)
        mock_instance2 = MockSkillInstance(skill_instance_id=2, skill_id=2)
        mock_instance3 = MockSkillInstance(skill_instance_id=3, skill_id=3)

        mock_all = MagicMock()
        mock_all.return_value = [mock_instance1, mock_instance2, mock_instance3]
        mock_filter = MagicMock()
        mock_filter.all = mock_all
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)
        monkeypatch.setattr(
            "management.db.skill.repository.as_dict",
            lambda obj: obj.__dict__ if hasattr(obj, '__dict__') else obj
        )

        result = search_skills_for_agent(1, 'tenant1')

        assert len(result) == 3


# ===== delete_skills_by_agent_id Tests =====

class TestDeleteSkillsByAgentId:
    """Tests for delete_skills_by_agent_id function."""

    def test_delete_soft_deletes_all_instances(self, monkeypatch, mock_session):
        """Test that delete sets delete_flag='Y' for all instances."""
        session, query = mock_session

        mock_update = MagicMock()
        mock_filter = MagicMock()
        mock_filter.update = mock_update
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)

        delete_skills_by_agent_id(1, 'tenant1', 'user1')

        mock_update.assert_called_once()
        assert query.filter.called

    def test_delete_with_version(self, monkeypatch, mock_session):
        """Test delete with specific version number."""
        session, query = mock_session

        mock_update = MagicMock()
        mock_filter = MagicMock()
        mock_filter.update = mock_update
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)

        delete_skills_by_agent_id(1, 'tenant1', 'user1', version_no=5)

        mock_update.assert_called_once()

    def test_delete_updates_updated_by(self, monkeypatch, mock_session):
        """Test that delete updates the updated_by field."""
        session, query = mock_session

        mock_update = MagicMock()
        mock_filter = MagicMock()
        mock_filter.update = mock_update
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)

        delete_skills_by_agent_id(1, 'tenant1', 'deleter_user')

        update_call_args = mock_update.call_args
        update_dict = update_call_args[0][0]
        assert update_dict['updated_by'] == 'deleter_user'

    def test_delete_rejects_system_agent(self, monkeypatch):
        """UT-BE-SAL-012."""
        monkeypatch.setattr(
            sys.modules["management.db.agent.repository"],
            "is_system_agent",
            lambda *_args, **_kwargs: True,
        )

        with pytest.raises(ValueError, match="managed by the platform"):
            delete_skills_by_agent_id(1, "tenant1", "user1")


# ===== delete_skill_instances_by_skill_id Tests =====

class TestDeleteSkillInstancesBySkillId:
    """Tests for delete_skill_instances_by_skill_id function."""

    def test_delete_by_skill_id_soft_deletes(self, monkeypatch, mock_session):
        """Test that delete by skill_id sets delete_flag='Y'."""
        session, query = mock_session

        mock_update = MagicMock()
        mock_filter = MagicMock()
        mock_filter.update = mock_update
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)

        delete_skill_instances_by_skill_id(5, 'user1')

        mock_update.assert_called_once()

    def test_delete_by_skill_id_updates_updated_by(self, monkeypatch, mock_session):
        """Test that delete by skill_id updates the updated_by field."""
        session, query = mock_session

        mock_update = MagicMock()
        mock_filter = MagicMock()
        mock_filter.update = mock_update
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)

        delete_skill_instances_by_skill_id(5, 'skill_deleter')

        update_call_args = mock_update.call_args
        update_dict = update_call_args[0][0]
        assert update_dict['updated_by'] == 'skill_deleter'

    def test_delete_by_nonexistent_skill_id(self, monkeypatch, mock_session):
        """Test deleting a non-existent skill (no instances to delete)."""
        session, query = mock_session

        mock_update = MagicMock()
        mock_filter = MagicMock()
        mock_filter.update = mock_update
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)

        delete_skill_instances_by_skill_id(999, 'user1')

        mock_update.assert_called_once()


# ===== _get_tool_ids Tests =====

class TestGetToolIds:
    """Tests for _get_tool_ids helper function."""

    def test_get_tool_ids_returns_tool_ids(self, monkeypatch, mock_session):
        """Test that tool IDs are extracted from relations."""
        session, query = mock_session

        mock_rel1 = MagicMock()
        mock_rel1.tool_id = 1
        mock_rel2 = MagicMock()
        mock_rel2.tool_id = 2
        mock_rel3 = MagicMock()
        mock_rel3.tool_id = 3

        mock_all = MagicMock()
        mock_all.return_value = [mock_rel1, mock_rel2, mock_rel3]
        mock_filter = MagicMock()
        mock_filter.all = mock_all
        query.filter.return_value = mock_filter

        result = _get_tool_ids(session, skill_id=5)

        assert result == [1, 2, 3]

    def test_get_tool_ids_empty(self, monkeypatch, mock_session):
        """Test that empty list is returned when no tool relations exist."""
        session, query = mock_session

        mock_all = MagicMock()
        mock_all.return_value = []
        mock_filter = MagicMock()
        mock_filter.all = mock_all
        query.filter.return_value = mock_filter

        result = _get_tool_ids(session, skill_id=999)

        assert result == []


# ===== _to_dict Tests =====

class TestToDict:
    """Tests for _to_dict helper function."""

    def test_to_dict_basic_fields(self):
        """Test basic field conversion."""
        skill = MockSkillInfo(
            skill_id=1,
            skill_name='test_skill',
            tenant_id='tenant1',
            skill_description='Test description',
            skill_tags=['tag1', 'tag2'],
            skill_content='Test content',
            config_schemas={'key': 'schema'},
            config_values={'key': 'value'},
            source='custom',
            created_by='creator1',
            create_time=datetime(2024, 1, 1, 12, 0, 0),
            updated_by='updater1',
            update_time=datetime(2024, 1, 2, 12, 0, 0)
        )

        result = _to_dict(skill)

        assert result['skill_id'] == 1
        assert result['name'] == 'test_skill'
        assert result['tenant_id'] == 'tenant1'
        assert result['description'] == 'Test description'
        assert result['tags'] == ['tag1', 'tag2']
        assert result['content'] == 'Test content'
        assert result['config_schemas'] == {'key': 'schema'}
        assert result['config_values'] == {'key': 'value'}
        assert result['source'] == 'custom'
        assert result['created_by'] == 'creator1'
        assert result['create_time'] == '2024-01-01T12:00:00'
        assert result['updated_by'] == 'updater1'
        assert result['update_time'] == '2024-01-02T12:00:00'

    def test_to_dict_empty_tags(self):
        """Test handling of None/empty tags."""
        skill = MockSkillInfo(
            skill_id=1,
            skill_name='test',
            skill_tags=None,
            skill_content='',
            config_schemas=None,
            config_values=None,
            create_time=None,
            update_time=None
        )

        result = _to_dict(skill)

        assert result['tags'] == []
        assert result['content'] == ''
        assert result['config_schemas'] is None
        assert result['config_values'] is None

    def test_to_dict_malformed_tags(self):
        """Test that non-array persisted tags are normalized to a string list."""
        string_skill = MockSkillInfo(
            skill_id=1,
            skill_name='skill_with_string_tags',
            skill_tags='security',
            skill_content='',
            config_schemas=None,
            config_values=None,
            create_time=None,
            update_time=None
        )
        assert _to_dict(string_skill)['tags'] == ['security']

        object_skill = MockSkillInfo(
            skill_id=2,
            skill_name='skill_with_object_tags',
            skill_tags={'key': 'value'},
            skill_content='',
            config_schemas=None,
            config_values=None,
            create_time=None,
            update_time=None
        )
        assert _to_dict(object_skill)['tags'] == []

        mixed_skill = MockSkillInfo(
            skill_id=3,
            skill_name='skill_with_mixed_tags',
            skill_tags=['valid', 42, '', '  spaced  '],
            skill_content='',
            config_schemas=None,
            config_values=None,
            create_time=None,
            update_time=None
        )
        assert _to_dict(mixed_skill)['tags'] == ['valid', 'spaced']


# ===== list_skills Tests =====

class TestListSkills:
    """Tests for list_skills function."""

    def test_list_skills_returns_all(self, monkeypatch, mock_session):
        """Test listing all skills."""
        session, query = mock_session

        skill1 = MockSkillInfo(skill_id=1, skill_name='skill1', tenant_id='tenant1')
        skill2 = MockSkillInfo(skill_id=2, skill_name='skill2', tenant_id='tenant1')

        mock_all = MagicMock()
        mock_all.return_value = [skill1, skill2]
        mock_filter = MagicMock()
        mock_filter.order_by.return_value.all = mock_all
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)
        monkeypatch.setattr(
            "management.db.skill.repository._get_tool_ids_by_skill_ids",
            lambda s, skill_ids: {1: [1, 2], 2: []}
        )

        result = list_skills('tenant1')

        assert len(result) == 2
        assert result[0]['name'] == 'skill1'
        assert result[0]['tool_ids'] == [1, 2]
        assert result[1]['tool_ids'] == []
        mock_filter.order_by.assert_called_once_with(
            db_models_mock.SkillInfo.create_time.desc(),
            db_models_mock.SkillInfo.skill_id.desc(),
        )

    def test_list_skills_empty(self, monkeypatch, mock_session):
        """Test listing when no skills exist."""
        session, query = mock_session

        mock_all = MagicMock()
        mock_all.return_value = []
        mock_filter = MagicMock()
        mock_filter.order_by.return_value.all = mock_all
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)

        result = list_skills('tenant1')

        assert result == []


class TestListSkillPermissionSummaries:
    """Tests for the lightweight skill permission query."""

    def test_returns_only_permission_fields(self, monkeypatch, mock_session):
        session, query = mock_session
        row = MagicMock(
            skill_id=1,
            created_by="user-1",
            source="custom",
            tenant_id="tenant1",
            group_ids="10,20",
            ingroup_permission="READ_ONLY",
        )
        query.filter.return_value.all.return_value = [row]

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session",
            lambda: mock_ctx,
        )

        result = list_skill_permission_summaries("tenant1")

        # The grant resolver needs the owner and the source of a skill next to the summary columns.
        assert result == [{
            "skill_id": 1,
            "created_by": "user-1",
            "source": "custom",
            "tenant_id": "tenant1",
            "group_ids": [10, 20],
            "ingroup_permission": "READ_ONLY",
        }]


@pytest.mark.parametrize("tenant_id", ["tenant1", None])
def test_get_skill_visibility_metadata_selects_only_tenant(mocker, mock_session, tenant_id):
    from sqlalchemy import column

    from management.db.skill import repository

    session, query = mock_session
    model = types.SimpleNamespace(
        skill_name=column("skill_name"),
        tenant_id=column("tenant_id"),
        delete_flag=column("delete_flag"),
    )
    mocker.patch.object(repository, "SkillInfo", model)
    mocker.patch.object(
        repository, "get_db_session", return_value=MagicMock(__enter__=MagicMock(return_value=session))
    )
    tool_ids = mocker.patch.object(repository, "_get_tool_ids")
    query.filter.return_value.first.return_value = (
        types.SimpleNamespace(tenant_id=tenant_id) if tenant_id is not None else None
    )

    assert repository.get_skill_visibility_metadata("demo", "tenant1") == (
        {"tenant_id": "tenant1"} if tenant_id is not None else None
    )
    session.query.assert_called_once_with(model.tenant_id)
    predicates = query.filter.call_args.args
    assert [str(predicate.compile(compile_kwargs={"literal_binds": True})) for predicate in predicates] == [
        "skill_name = 'demo'",
        "tenant_id = 'tenant1'",
        "delete_flag != 'Y'",
    ]
    tool_ids.assert_not_called()


# ===== get_skill_by_name Tests =====

class TestGetSkillByName:
    """Tests for get_skill_by_name function."""

    def test_get_skill_by_name_found(self, monkeypatch, mock_session):
        """Test getting skill by name when it exists."""
        session, query = mock_session

        skill = MockSkillInfo(skill_id=5, skill_name='my_skill', tenant_id='tenant1')

        mock_first = MagicMock()
        mock_first.return_value = skill
        mock_filter = MagicMock()
        mock_filter.first = mock_first
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)
        monkeypatch.setattr(
            "management.db.skill.repository._get_tool_ids",
            lambda s, skill_id: [1, 2]
        )

        result = get_skill_by_name('my_skill', 'tenant1')

        assert result is not None
        assert result['skill_id'] == 5
        assert result['name'] == 'my_skill'
        assert result['tool_ids'] == [1, 2]

    def test_get_skill_by_name_not_found(self, monkeypatch, mock_session):
        """Test getting skill by name when it doesn't exist."""
        session, query = mock_session

        mock_first = MagicMock()
        mock_first.return_value = None
        mock_filter = MagicMock()
        mock_filter.first = mock_first
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)

        result = get_skill_by_name('nonexistent', 'tenant1')

        assert result is None


# ===== get_skill_by_id Tests =====

class TestGetSkillById:
    """Tests for get_skill_by_id function."""

    def test_get_skill_by_id_found(self, monkeypatch, mock_session):
        """Test getting skill by ID when it exists."""
        session, query = mock_session

        skill = MockSkillInfo(skill_id=10, skill_name='specific_skill', tenant_id='tenant1')

        mock_first = MagicMock()
        mock_first.return_value = skill
        mock_filter = MagicMock()
        mock_filter.first = mock_first
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)
        monkeypatch.setattr(
            "management.db.skill.repository._get_tool_ids",
            lambda s, skill_id: [3]
        )

        result = get_skill_by_id(10, 'tenant1')

        assert result is not None
        assert result['skill_id'] == 10
        assert result['tool_ids'] == [3]

    def test_get_skill_by_id_not_found(self, monkeypatch, mock_session):
        """Test getting skill by ID when it doesn't exist."""
        session, query = mock_session

        mock_first = MagicMock()
        mock_first.return_value = None
        mock_filter = MagicMock()
        mock_filter.first = mock_first
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)

        result = get_skill_by_id(999, 'tenant1')

        assert result is None


# ===== create_skill Tests =====

class TestCreateSkill:
    """Tests for create_skill function."""

    def test_create_skill_rejects_tenant_limit(self, monkeypatch, mock_session):
        """Creating a Skill at the tenant quota returns structured limit details."""
        session, query = mock_session
        query.filter.return_value.count.return_value = 1
        monkeypatch.setattr(
            "management.db.skill.repository.get_config_snapshot",
            lambda: _system_config_snapshot(MAX_SKILLS_PER_TENANT=1),
        )

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)

        with pytest.raises(AppException) as exc_info:
            create_skill({"name": "blocked"}, "tenant1")

        assert "Tenant skill limit reached" in str(exc_info.value)
        assert getattr(exc_info.value, "details", {}).get("resource") == "skills"
        assert getattr(exc_info.value, "details", {}).get("limit") == 1
        session.add.assert_not_called()

    def test_create_skill_basic(self, monkeypatch, mock_session):
        """Test creating a basic skill."""
        session, query = mock_session

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)
        monkeypatch.setattr(
            "management.db.skill.repository._params_value_for_db",
            lambda x: x
        )

        class MockSkillInfoClass:
            skill_id = 1
            skill_name = 'new_skill'
            tenant_id = 'tenant1'
            skill_description = 'A new skill'
            skill_tags = ['tag1']
            skill_content = 'Skill content'
            config_schemas = None
            config_values = None
            source = 'custom'
            created_by = 'creator1'
            create_time = datetime.now()
            updated_by = 'updater1'
            update_time = datetime.now()
            delete_flag = 'N'

            def __init__(self, **kwargs):
                for key, value in kwargs.items():
                    setattr(self, key, value)

        monkeypatch.setattr(
            "management.db.skill.repository.SkillInfo",
            MockSkillInfoClass
        )
        session.add = MagicMock()
        session.flush = MagicMock()
        session.commit = MagicMock()

        skill_data = {
            'name': 'new_skill',
            'description': 'A new skill',
            'tags': ['tag1'],
            'content': 'Skill content',
            'source': 'custom',
            'created_by': 'creator1',
            'updated_by': 'updater1',
            'tool_ids': []
        }

        result = create_skill(skill_data, 'tenant1')

        session.add.assert_called()
        mock_ctx.__exit__.assert_called_once_with(None, None, None)
        session.commit.assert_not_called()

    def test_create_skill_truncates_description_to_database_limit(self, monkeypatch, mock_session):
        """Long third-party descriptions must not make skill uploads fail."""
        session, query = mock_session
        query.filter.return_value.count.return_value = 0
        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr("management.db.skill.repository.get_db_session", lambda: mock_ctx)

        created = []

        class MockSkillInfoClass:
            tenant_id = MagicMock()
            delete_flag = MagicMock()

            def __init__(self, **kwargs):
                self.skill_id = 1
                for key, value in kwargs.items():
                    setattr(self, key, value)

        monkeypatch.setattr("management.db.skill.repository.SkillInfo", MockSkillInfoClass)
        session.add = lambda value: created.append(value)
        session.flush = MagicMock()
        session.commit = MagicMock()

        create_skill({"name": "long-description", "description": "x" * 1001}, "tenant1")

        assert len(created[0].skill_description) == 1000

    def test_create_skill_with_tool_ids(self, monkeypatch, mock_session):
        """Test creating a skill with associated tool IDs."""
        session, query = mock_session

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)
        monkeypatch.setattr(
            "management.db.skill.repository._params_value_for_db",
            lambda x: x
        )

        class MockSkillInfoClass:
            skill_id = 1
            skill_name = 'tool_skill'
            tenant_id = 'tenant1'
            skill_description = ''
            skill_tags = []
            skill_content = ''
            config_schemas = None
            config_values = None
            source = 'custom'
            created_by = 'user1'
            create_time = datetime.now()
            updated_by = 'user1'
            update_time = datetime.now()
            delete_flag = 'N'

            def __init__(self, **kwargs):
                for key, value in kwargs.items():
                    setattr(self, key, value)

        class MockSkillToolRelationClass:
            skill_id = None
            tool_id = None
            created_by = None
            create_time = None
            updated_by = None
            update_time = None

            def __init__(self, **kwargs):
                for key, value in kwargs.items():
                    setattr(self, key, value)

        monkeypatch.setattr(
            "management.db.skill.repository.SkillInfo",
            MockSkillInfoClass
        )
        monkeypatch.setattr(
            "management.db.skill.repository.SkillToolRelation",
            MockSkillToolRelationClass
        )
        session.add = MagicMock()
        session.flush = MagicMock()
        session.commit = MagicMock()

        skill_data = {
            'name': 'tool_skill',
            'created_by': 'installer',
            'updated_by': 'installer',
            'tool_ids': [1, 2, 3]
        }

        result = create_skill(skill_data, 'tenant1')

        assert result['skill_id'] == 1
        assert result['tool_ids'] == [1, 2, 3]
        relations = [call.args[0] for call in session.add.call_args_list[1:]]
        assert len(relations) == 3
        assert all(relation.created_by == 'installer' for relation in relations)
        assert all(relation.updated_by == 'installer' for relation in relations)
        mock_ctx.__exit__.assert_called_once_with(None, None, None)
        session.commit.assert_not_called()


# ===== update_skill Tests =====

class TestUpdateSkill:
    """Tests for update_skill function."""

    def test_update_skill_not_found(self, monkeypatch, mock_session):
        """Test updating a skill that doesn't exist raises ValueError."""
        session, query = mock_session

        mock_first = MagicMock()
        mock_first.return_value = None
        mock_filter = MagicMock()
        mock_filter.first = mock_first
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)

        with pytest.raises(ValueError, match="Skill not found"):
            update_skill('nonexistent', {}, 'tenant1')

    def test_update_skill_basic(self, monkeypatch, mock_session):
        """Test updating basic skill fields."""
        session, query = mock_session

        existing_skill = MockSkillInfo(skill_id=1, skill_name='old_name', tenant_id='tenant1')
        refreshed_skill = MockSkillInfo(
            skill_id=1,
            skill_name='old_name',
            tenant_id='tenant1',
            skill_description='new description',
            skill_content='new content'
        )

        call_count = [0]

        def mock_query_side_effect(model):
            mock_q = MagicMock()
            if call_count[0] == 0:
                mock_first = MagicMock()
                mock_first.return_value = existing_skill
                mock_q.filter.return_value.first = mock_first
                mock_q.filter.return_value.first.side_effect = None
            else:
                mock_first = MagicMock()
                mock_first.return_value = refreshed_skill
                mock_q.filter.return_value.first = mock_first
            call_count[0] += 1
            return mock_q

        session.query.side_effect = mock_query_side_effect

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)
        monkeypatch.setattr(
            "management.db.skill.repository._params_value_for_db",
            lambda x: x
        )
        monkeypatch.setattr(
            "management.db.skill.repository._get_tool_ids",
            lambda s, skill_id: []
        )
        monkeypatch.setattr(
            "management.db.skill.repository.sa_update",
            lambda x: MagicMock()
        )
        session.execute = MagicMock()
        session.commit = MagicMock()

        skill_data = {
            'description': 'new description',
            'content': 'new content'
        }

        result = update_skill('old_name', skill_data, 'tenant1')

        session.execute.assert_called()

    def test_update_skill_with_tool_ids(self, monkeypatch, mock_session):
        """Test updating skill with new tool IDs."""
        session, query = mock_session

        existing_skill = MockSkillInfo(skill_id=5, skill_name='my_skill', tenant_id='tenant1')
        refreshed_skill = MockSkillInfo(skill_id=5, skill_name='my_skill', tenant_id='tenant1')

        call_count = [0]

        def mock_query_side_effect(model):
            mock_q = MagicMock()
            if call_count[0] == 0:
                mock_first = MagicMock()
                mock_first.return_value = existing_skill
                mock_q.filter.return_value.first = mock_first
            else:
                mock_first = MagicMock()
                mock_first.return_value = refreshed_skill
                mock_q.filter.return_value.first = mock_first
            call_count[0] += 1
            return mock_q

        session.query.side_effect = mock_query_side_effect

        deleted_relations = []

        def mock_filter_side_effect(model):
            mock_q = MagicMock()
            mock_q.delete = MagicMock()
            deleted_relations.append(True)
            return mock_q

        session.query.return_value.filter.side_effect = mock_filter_side_effect

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)
        monkeypatch.setattr(
            "management.db.skill.repository._get_tool_ids",
            lambda s, skill_id: [1, 2]
        )
        monkeypatch.setattr(
            "management.db.skill.repository.sa_update",
            lambda x: MagicMock()
        )
        session.execute = MagicMock()
        session.commit = MagicMock()

        class MockSkillToolRelationClass:
            skill_id = None
            tool_id = None
            create_time = None

            def __init__(self, **kwargs):
                for key, value in kwargs.items():
                    setattr(self, key, value)

        monkeypatch.setattr(
            "management.db.skill.repository.SkillToolRelation",
            MockSkillToolRelationClass
        )

        skill_data = {'tool_ids': [1, 2, 3]}

        result = update_skill('my_skill', skill_data, 'tenant1')

        session.execute.assert_called()

    def test_update_skill_after_refresh_not_found(self, monkeypatch, mock_session):
        """Test that ValueError is raised when skill is not found after refresh."""
        session, query = mock_session

        existing_skill = MockSkillInfo(skill_id=1, skill_name='volatile_skill', tenant_id='tenant1')

        call_count = [0]

        def mock_query_side_effect(model):
            mock_q = MagicMock()
            if call_count[0] == 0:
                mock_first = MagicMock()
                mock_first.return_value = existing_skill
                mock_q.filter.return_value.first = mock_first
            else:
                mock_first = MagicMock()
                mock_first.return_value = None
                mock_q.filter.return_value.first = mock_first
            call_count[0] += 1
            return mock_q

        session.query.side_effect = mock_query_side_effect

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)
        monkeypatch.setattr(
            "management.db.skill.repository.sa_update",
            lambda x: MagicMock()
        )
        session.execute = MagicMock()
        session.commit = MagicMock()

        with pytest.raises(ValueError, match="Skill not found after update"):
            update_skill('volatile_skill', {'description': 'new'}, 'tenant1')

    def test_update_skill_with_all_fields(self, monkeypatch, mock_session):
        """Test updating skill with all possible fields."""
        session, query = mock_session

        existing_skill = MockSkillInfo(skill_id=3, skill_name='full_update', tenant_id='tenant1')
        refreshed_skill = MockSkillInfo(
            skill_id=3,
            skill_name='full_update',
            tenant_id='tenant1',
            skill_description='updated desc',
            skill_tags=['new', 'tags'],
            skill_content='updated content',
            source='builtin',
            config_schemas={'key': 'schema'},
            config_values={'key': 'value'}
        )

        call_count = [0]

        def mock_query_side_effect(model):
            mock_q = MagicMock()
            if call_count[0] == 0:
                mock_first = MagicMock()
                mock_first.return_value = existing_skill
                mock_q.filter.return_value.first = mock_first
            else:
                mock_first = MagicMock()
                mock_first.return_value = refreshed_skill
                mock_q.filter.return_value.first = mock_first
            call_count[0] += 1
            return mock_q

        session.query.side_effect = mock_query_side_effect

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)
        monkeypatch.setattr(
            "management.db.skill.repository._params_value_for_db",
            lambda x: x
        )
        monkeypatch.setattr(
            "management.db.skill.repository._get_tool_ids",
            lambda s, skill_id: []
        )
        monkeypatch.setattr(
            "management.db.skill.repository.sa_update",
            lambda x: MagicMock()
        )
        session.execute = MagicMock()
        session.commit = MagicMock()

        skill_data = {
            'description': 'updated desc',
            'tags': ['new', 'tags'],
            'content': 'updated content',
            'source': 'builtin',
            'config_schemas': {'key': 'schema'},
            'config_values': {'key': 'value'}
        }

        result = update_skill('full_update', skill_data, 'tenant1', updated_by='admin')

        session.execute.assert_called()

    def test_update_skill_without_updated_by(self, monkeypatch, mock_session):
        """Test updating skill without updated_by parameter."""
        session, query = mock_session

        existing_skill = MockSkillInfo(skill_id=4, skill_name='no_updater', tenant_id='tenant1')
        refreshed_skill = MockSkillInfo(
            skill_id=4,
            skill_name='no_updater',
            tenant_id='tenant1'
        )

        call_count = [0]

        def mock_query_side_effect(model):
            mock_q = MagicMock()
            if call_count[0] == 0:
                mock_first = MagicMock()
                mock_first.return_value = existing_skill
                mock_q.filter.return_value.first = mock_first
            else:
                mock_first = MagicMock()
                mock_first.return_value = refreshed_skill
                mock_q.filter.return_value.first = mock_first
            call_count[0] += 1
            return mock_q

        session.query.side_effect = mock_query_side_effect

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)
        monkeypatch.setattr(
            "management.db.skill.repository._get_tool_ids",
            lambda s, skill_id: []
        )
        monkeypatch.setattr(
            "management.db.skill.repository.sa_update",
            lambda x: MagicMock()
        )
        session.execute = MagicMock()
        session.commit = MagicMock()

        skill_data = {'description': 'desc only'}

        result = update_skill('no_updater', skill_data, 'tenant1')

        session.execute.assert_called()


# ===== delete_skill Tests =====

class TestDeleteSkill:
    """Tests for delete_skill function."""

    def test_delete_skill_not_found(self, monkeypatch, mock_session):
        """Test deleting a skill that doesn't exist returns False."""
        session, query = mock_session

        mock_first = MagicMock()
        mock_first.return_value = None
        mock_filter = MagicMock()
        mock_filter.with_for_update.return_value = mock_filter
        mock_filter.first = mock_first
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)

        result = delete_skill('nonexistent', 'tenant1')

        assert result is False

    def test_delete_skill_success(self, monkeypatch, mock_session):
        """Test successfully deleting a skill."""
        session, query = mock_session

        skill_to_delete = MockSkillInfo(skill_id=5, skill_name='to_delete', tenant_id='tenant1')
        skill_to_delete.delete_flag = 'N'

        mock_first = MagicMock()
        mock_first.return_value = skill_to_delete
        mock_filter = MagicMock()
        mock_filter.with_for_update.return_value = mock_filter
        mock_filter.first = mock_first
        query.filter.return_value = mock_filter

        mock_update = MagicMock()
        mock_filter.update = mock_update

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)
        retire = MagicMock()
        monkeypatch.setattr("management.db.skill.repository.retire_inactive_skill_listings", retire)

        result = delete_skill('to_delete', 'tenant1', updated_by='deleter1')

        assert result is True
        assert skill_to_delete.delete_flag == 'Y'
        assert skill_to_delete.updated_by == 'deleter1'
        mock_ctx.__exit__.assert_called_once_with(None, None, None)
        mock_filter.with_for_update.assert_called_once()
        retire.assert_called_once_with(
            5, 'tenant1', user_id='deleter1', db_session=session, include_pending_review=True
        )
        session.commit.assert_not_called()

    def test_delete_skill_without_updated_by(self, monkeypatch, mock_session):
        """Test deleting a skill without specifying updated_by."""
        session, query = mock_session

        skill_to_delete = MockSkillInfo(skill_id=5, skill_name='to_delete', tenant_id='tenant1')

        mock_first = MagicMock()
        mock_first.return_value = skill_to_delete
        mock_filter = MagicMock()
        mock_filter.with_for_update.return_value = mock_filter
        mock_filter.first = mock_first
        query.filter.return_value = mock_filter

        mock_update = MagicMock()
        mock_filter.update = mock_update

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)
        retire = MagicMock()
        monkeypatch.setattr("management.db.skill.repository.retire_inactive_skill_listings", retire)

        result = delete_skill('to_delete', 'tenant1')

        assert result is True
        retire.assert_called_once_with(
            5, 'tenant1', user_id=None, db_session=session, include_pending_review=True
        )

    def test_delete_skill_already_deleted(self, monkeypatch, mock_session):
        """Test deleting a skill that is already deleted returns False."""
        session, query = mock_session

        mock_first = MagicMock()
        mock_first.return_value = None
        mock_filter = MagicMock()
        mock_filter.with_for_update.return_value = mock_filter
        mock_filter.first = mock_first
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)

        result = delete_skill('already_deleted_skill', 'tenant1')

        assert result is False


# ===== get_tool_names_by_ids Tests =====

class TestGetToolNamesByIds:
    """Tests for get_tool_names_by_ids function."""

    def test_get_tool_names_by_ids_empty(self, mock_session):
        """Test with empty tool IDs list."""
        session, query = mock_session

        result = get_tool_names_by_ids(session, [])

        assert result == []

    def test_get_tool_names_by_ids_with_results(self, mock_session):
        """Test with valid tool IDs."""
        session, query = mock_session

        tool1 = MagicMock()
        tool1.name = 'tool_a'
        tool2 = MagicMock()
        tool2.name = 'tool_b'

        mock_all = MagicMock()
        mock_all.return_value = [tool1, tool2]
        mock_filter = MagicMock()
        mock_filter.all = mock_all
        query.filter.return_value = mock_filter

        result = get_tool_names_by_ids(session, [1, 2])

        assert result == ['tool_a', 'tool_b']


# ===== get_tool_ids_by_names Tests =====

class TestGetToolIdsByNames:
    """Tests for get_tool_ids_by_names function."""

    def test_get_tool_ids_by_names_empty(self, monkeypatch, mock_session):
        """Test with empty tool names list."""
        session, query = mock_session

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)

        result = get_tool_ids_by_names([], 'tenant1')

        assert result == []

    def test_get_tool_ids_by_names_with_results(self, monkeypatch, mock_session):
        """Test with valid tool names."""
        session, query = mock_session

        tool1 = MagicMock()
        tool1.tool_id = 10
        tool2 = MagicMock()
        tool2.tool_id = 20

        mock_all = MagicMock()
        mock_all.return_value = [tool1, tool2]
        mock_filter = MagicMock()
        mock_filter.all = mock_all
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)

        result = get_tool_ids_by_names(['tool_a', 'tool_b'], 'tenant1')

        assert result == [10, 20]


# ===== get_tool_names_by_skill_name Tests =====

class TestGetToolNamesBySkillName:
    """Tests for get_tool_names_by_skill_name function."""

    def test_get_tool_names_by_skill_name_not_found(self, monkeypatch, mock_session):
        """Test when skill doesn't exist."""
        session, query = mock_session

        mock_first = MagicMock()
        mock_first.return_value = None
        mock_filter = MagicMock()
        mock_filter.first = mock_first
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)

        result = get_tool_names_by_skill_name('nonexistent', 'tenant1')

        assert result == []

    def test_get_tool_names_by_skill_name_found(self, monkeypatch, mock_session):
        """Test when skill exists."""
        session, query = mock_session

        skill = MockSkillInfo(skill_id=5, skill_name='my_skill', tenant_id='tenant1')

        mock_first = MagicMock()
        mock_first.return_value = skill
        mock_filter = MagicMock()
        mock_filter.first = mock_first
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)
        monkeypatch.setattr(
            "management.db.skill.repository._get_tool_ids",
            lambda s, skill_id: [1, 2]
        )
        monkeypatch.setattr(
            "management.db.skill.repository.get_tool_names_by_ids",
            lambda s, ids: ['tool_a', 'tool_b']
        )

        result = get_tool_names_by_skill_name('my_skill', 'tenant1')

        assert result == ['tool_a', 'tool_b']


# ===== get_skill_with_tool_names Tests =====

class TestGetSkillWithToolNames:
    """Tests for get_skill_with_tool_names function."""

    def test_get_skill_with_tool_names_not_found(self, monkeypatch, mock_session):
        """Test when skill doesn't exist."""
        session, query = mock_session

        mock_first = MagicMock()
        mock_first.return_value = None
        mock_filter = MagicMock()
        mock_filter.first = mock_first
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)

        result = get_skill_with_tool_names('nonexistent', 'tenant1')

        assert result is None

    def test_get_skill_with_tool_names_found(self, monkeypatch, mock_session):
        """Test when skill exists with tool names."""
        session, query = mock_session

        skill = MockSkillInfo(skill_id=5, skill_name='my_skill', tenant_id='tenant1')

        mock_first = MagicMock()
        mock_first.return_value = skill
        mock_filter = MagicMock()
        mock_filter.first = mock_first
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)
        monkeypatch.setattr(
            "management.db.skill.repository._get_tool_ids",
            lambda s, skill_id: [1, 2]
        )
        monkeypatch.setattr(
            "management.db.skill.repository.get_tool_names_by_ids",
            lambda s, ids: ['tool_a', 'tool_b']
        )

        result = get_skill_with_tool_names('my_skill', 'tenant1')

        assert result is not None
        assert result['skill_id'] == 5
        assert result['tool_ids'] == [1, 2]
        assert result['allowed_tools'] == ['tool_a', 'tool_b']


# ===== delete_skill_instances_by_tenant Tests =====

class TestDeleteSkillInstancesByTenant:
    """Tests for delete_skill_instances_by_tenant function."""

    def test_delete_by_tenant_returns_count(self, monkeypatch, mock_session):
        """Test that delete by tenant returns the count of deleted instances."""
        session, query = mock_session

        mock_update = MagicMock()
        mock_update.return_value = 5
        mock_filter = MagicMock()
        mock_filter.update = mock_update
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)
        session.commit = MagicMock()

        result = delete_skill_instances_by_tenant('tenant1', 'user1')

        assert result == 5

    def test_delete_by_tenant_zero_count(self, monkeypatch, mock_session):
        """Test that zero instances are deleted when none exist."""
        session, query = mock_session

        mock_update = MagicMock()
        mock_update.return_value = 0
        mock_filter = MagicMock()
        mock_filter.update = mock_update
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)
        session.commit = MagicMock()

        result = delete_skill_instances_by_tenant('nonexistent_tenant', 'user1')

        assert result == 0


# ===== get_skill_by_id_global Tests =====

class TestGetSkillByIdGlobal:
    """Tests for get_skill_by_id_global function."""

    def test_get_skill_by_id_global_found(self, monkeypatch, mock_session):
        """Test getting skill by ID without tenant filter when it exists."""
        session, query = mock_session

        skill = MockSkillInfo(skill_id=10, skill_name='global_skill', tenant_id=None)

        mock_first = MagicMock()
        mock_first.return_value = skill
        mock_filter = MagicMock()
        mock_filter.first = mock_first
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)
        monkeypatch.setattr(
            "management.db.skill.repository._get_tool_ids",
            lambda s, skill_id: [3]
        )

        result = get_skill_by_id_global(10)

        assert result is not None
        assert result['skill_id'] == 10

    def test_get_skill_by_id_global_not_found(self, monkeypatch, mock_session):
        """Test getting skill by ID without tenant filter when it doesn't exist."""
        session, query = mock_session

        mock_first = MagicMock()
        mock_first.return_value = None
        mock_filter = MagicMock()
        mock_filter.first = mock_first
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)

        result = get_skill_by_id_global(999)

        assert result is None


# ===== list_global_official_skills Tests =====

class TestListGlobalOfficialSkills:
    """Tests for list_global_official_skills function."""

    def test_list_global_official_skills_returns_skills(self, monkeypatch, mock_session):
        """Test listing global official skills."""
        session, query = mock_session

        skill1 = MockSkillInfo(skill_id=1, skill_name='official_skill1', tenant_id=None, source='official')
        skill2 = MockSkillInfo(skill_id=2, skill_name='official_skill2', tenant_id=None, source='official')

        mock_all = MagicMock()
        mock_all.return_value = [skill1, skill2]
        mock_filter = MagicMock()
        mock_filter.all = mock_all
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)

        result = list_global_official_skills()

        assert len(result) == 2
        assert result[0]['name'] == 'official_skill1'
        assert result[1]['name'] == 'official_skill2'

    def test_list_global_official_skills_empty(self, monkeypatch, mock_session):
        """Test listing global official skills when none exist."""
        session, query = mock_session

        mock_all = MagicMock()
        mock_all.return_value = []
        mock_filter = MagicMock()
        mock_filter.all = mock_all
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)

        result = list_global_official_skills()

        assert result == []


# ===== check_skill_list_initialized Tests =====

class TestCheckSkillListInitialized:
    """Tests for check_skill_list_initialized function."""

    def test_check_skill_list_initialized_true(self, monkeypatch, mock_session):
        """Test that True is returned when skills are initialized."""
        session, query = mock_session

        mock_count = MagicMock()
        mock_count.return_value = 5
        mock_filter = MagicMock()
        mock_filter.count = mock_count
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)

        result = check_skill_list_initialized('tenant1')

        assert result is True

    def test_check_skill_list_initialized_false(self, monkeypatch, mock_session):
        """Test that False is returned when no skills are initialized."""
        session, query = mock_session

        mock_count = MagicMock()
        mock_count.return_value = 0
        mock_filter = MagicMock()
        mock_filter.count = mock_count
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)

        result = check_skill_list_initialized('tenant1')

        assert result is False


# ===== upsert_scanned_skills Tests =====

class TestUpsertScannedSkills:
    """Tests for upsert_scanned_skills function."""

    def test_upsert_scanned_skills_creates_new_skills(self, monkeypatch, mock_session):
        """Test that upsert creates new skills when they don't exist."""
        session, query = mock_session

        mock_all = MagicMock()
        mock_all.return_value = []
        mock_filter = MagicMock()
        mock_filter.all = mock_all
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)
        monkeypatch.setattr(
            "management.db.skill.repository._params_value_for_db",
            lambda x: x
        )
        session.add = MagicMock()

        skills = [
            {
                'name': 'new_scanned_skill',
                'description': 'A scanned skill',
                'tags': ['auto'],
                'content': 'Scanned content',
                'source': 'official'
            }
        ]

        upsert_scanned_skills(skills, 'user1', 'tenant1')

        session.add.assert_called()

    def test_upsert_scanned_skills_updates_existing_skills(self, monkeypatch, mock_session):
        """Test that upsert updates existing skills when they exist."""
        session, query = mock_session

        existing_skill = MockSkillInfo(
            skill_id=1,
            skill_name='existing_skill',
            tenant_id='tenant1',
            skill_description='Old description'
        )

        mock_all = MagicMock()
        mock_all.return_value = [existing_skill]
        mock_filter = MagicMock()
        mock_filter.all = mock_all
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)
        monkeypatch.setattr(
            "management.db.skill.repository._params_value_for_db",
            lambda x: x
        )

        skills = [
            {
                'name': 'existing_skill',
                'description': 'New description',
                'tags': ['updated'],
                'content': 'Updated content'
            }
        ]

        upsert_scanned_skills(skills, 'user1', 'tenant1')

        assert existing_skill.skill_description == 'New description'
        assert existing_skill.skill_tags == ['updated']
        assert existing_skill.skill_content == 'Updated content'

    def test_upsert_scanned_skills_skips_skills_without_name(self, monkeypatch, mock_session):
        """Test that upsert skips skill dicts without a name."""
        session, query = mock_session

        mock_all = MagicMock()
        mock_all.return_value = []
        mock_filter = MagicMock()
        mock_filter.all = mock_all
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr(
            "management.db.skill.repository.get_db_session", lambda: mock_ctx)
        monkeypatch.setattr(
            "management.db.skill.repository._params_value_for_db",
            lambda x: x
        )
        session.add = MagicMock()

        skills = [
            {'description': 'No name skill'}
        ]

        upsert_scanned_skills(skills, 'user1', 'tenant1')

        session.add.assert_not_called()


# ===== _build_skill_update_values Tests =====

class TestBuildSkillUpdateValues:
    def test_basic_fields(self):
        result = _build_skill_update_values({"description": "new desc"}, "user1")
        assert result["skill_description"] == "new desc"
        assert result["updated_by"] == "user1"
        assert "update_time" in result

    def test_all_mapped_fields(self):
        data = {
            "description": "d", "content": "c", "tags": ["t"], "source": "s"
        }
        result = _build_skill_update_values(data, None)
        assert result["skill_description"] == "d"
        assert result["skill_content"] == "c"
        assert result["skill_tags"] == ["t"]
        assert result["source"] == "s"
        assert "updated_by" not in result

    def test_config_fields(self):
        data = {"config_schemas": {"k": "v"}, "config_values": {"k2": "v2"}}
        result = _build_skill_update_values(data, "admin")
        assert "config_schemas" in result
        assert "config_values" in result

    def test_group_permission_fields(self):
        result = _build_skill_update_values(
            {"group_ids": [10, 20], "ingroup_permission": "READ_ONLY"},
            "admin",
        )

        assert result["group_ids"] == "10,20"
        assert result["ingroup_permission"] == "READ_ONLY"

    def test_group_ids_string_is_preserved(self):
        result = _build_skill_update_values({"group_ids": "10,20"}, "admin")

        assert result["group_ids"] == "10,20"

    def test_empty_skill_data(self):
        result = _build_skill_update_values({}, "user1")
        assert "update_time" in result
        assert result["updated_by"] == "user1"


class TestReplaceSkillToolRelations:
    def test_replace_deletes_and_adds(self, monkeypatch, mock_session):
        session, query = mock_session

        class MockSkillToolRelationClass:
            skill_id = None

            def __init__(self, **kwargs):
                for key, value in kwargs.items():
                    setattr(self, key, value)

        monkeypatch.setattr(
            "management.db.skill.repository.SkillToolRelation",
            MockSkillToolRelationClass,
        )
        mock_delete = MagicMock()
        mock_filter = MagicMock()
        mock_filter.delete = mock_delete
        query.filter.return_value = mock_filter
        _replace_skill_tool_relations(session, 5, [1, 2, 3], updated_by="admin")
        mock_delete.assert_called_once()
        assert session.add.call_count == 3
        for call in session.add.call_args_list:
            relation = call.args[0]
            assert relation.created_by == "admin"
            assert relation.updated_by == "admin"

    def test_replace_empty_tool_ids(self, mock_session):
        session, query = mock_session
        mock_delete = MagicMock()
        mock_filter = MagicMock()
        mock_filter.delete = mock_delete
        query.filter.return_value = mock_filter
        _replace_skill_tool_relations(session, 5, [])
        mock_delete.assert_called_once()
        session.add.assert_not_called()


# ===== update_skill_by_id Tests =====

class TestUpdateSkillById:
    def test_update_skill_by_id_not_found(self, monkeypatch, mock_session):
        session, query = mock_session
        mock_first = MagicMock()
        mock_first.return_value = None
        mock_filter = MagicMock()
        mock_filter.first = mock_first
        query.filter.return_value = mock_filter
        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr("management.db.skill.repository.get_db_session", lambda: mock_ctx)
        with pytest.raises(ValueError, match="Skill not found"):
            update_skill_by_id(999, {"description": "new"}, "tenant1")

    def test_update_skill_by_id_basic(self, monkeypatch, mock_session):
        session, query = mock_session
        existing = MockSkillInfo(skill_id=1, skill_name="skill1", tenant_id="tenant1")
        refreshed = MockSkillInfo(skill_id=1, skill_name="skill1", tenant_id="tenant1", skill_description="new desc")
        call_count = [0]
        def mock_query_side_effect(model):
            mock_q = MagicMock()
            mock_first = MagicMock()
            if call_count[0] == 0:
                mock_first.return_value = existing
            else:
                mock_first.return_value = refreshed
            mock_q.filter.return_value.first = mock_first
            call_count[0] += 1
            return mock_q
        session.query.side_effect = mock_query_side_effect
        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr("management.db.skill.repository.get_db_session", lambda: mock_ctx)
        monkeypatch.setattr("management.db.skill.repository._get_tool_ids", lambda s, sid: [])
        monkeypatch.setattr("management.db.skill.repository.sa_update", lambda x: MagicMock())
        session.execute = MagicMock()
        session.commit = MagicMock()
        result = update_skill_by_id(1, {"description": "new desc"}, "tenant1")
        session.execute.assert_called()

    def test_update_skill_by_id_duplicate_name(self, monkeypatch, mock_session):
        session, query = mock_session
        existing = MockSkillInfo(skill_id=1, skill_name="old_name", tenant_id="tenant1")
        duplicate = MockSkillInfo(skill_id=2, skill_name="new_name", tenant_id="tenant1")
        call_count = [0]
        def mock_query_side_effect(model):
            mock_q = MagicMock()
            mock_first = MagicMock()
            if call_count[0] == 0:
                mock_first.return_value = existing
            elif call_count[0] == 1:
                mock_first.return_value = duplicate
            call_count[0] += 1
            return mock_q
        session.query.side_effect = mock_query_side_effect
        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr("management.db.skill.repository.get_db_session", lambda: mock_ctx)
        monkeypatch.setattr("management.db.skill.repository.sa_update", lambda x: MagicMock())
        with pytest.raises(ValueError, match="already exists"):
            update_skill_by_id(1, {"name": "new_name"}, "tenant1")

    def test_update_skill_by_id_empty_name(self, monkeypatch, mock_session):
        session, query = mock_session
        existing = MockSkillInfo(skill_id=1, skill_name="skill1", tenant_id="tenant1")
        mock_first = MagicMock()
        mock_first.return_value = existing
        mock_filter = MagicMock()
        mock_filter.first = mock_first
        query.filter.return_value = mock_filter
        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr("management.db.skill.repository.get_db_session", lambda: mock_ctx)
        with pytest.raises(ValueError, match="Skill name is required"):
            update_skill_by_id(1, {"name": ""}, "tenant1")

    def test_update_skill_by_id_with_tool_ids(self, monkeypatch, mock_session):
        session, query = mock_session
        existing = MockSkillInfo(skill_id=1, skill_name="skill1", tenant_id="tenant1")
        refreshed = MockSkillInfo(skill_id=1, skill_name="skill1", tenant_id="tenant1")
        call_count = [0]
        def mock_query_side_effect(model):
            mock_q = MagicMock()
            mock_first = MagicMock()
            if call_count[0] == 0:
                mock_first.return_value = existing
            else:
                mock_first.return_value = refreshed
            mock_q.filter.return_value.first = mock_first
            call_count[0] += 1
            return mock_q
        session.query.side_effect = mock_query_side_effect
        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr("management.db.skill.repository.get_db_session", lambda: mock_ctx)
        monkeypatch.setattr("management.db.skill.repository._get_tool_ids", lambda s, sid: [1, 2])
        monkeypatch.setattr("management.db.skill.repository.sa_update", lambda x: MagicMock())
        monkeypatch.setattr("management.db.skill.repository._replace_skill_tool_relations", MagicMock())
        session.execute = MagicMock()
        session.commit = MagicMock()
        result = update_skill_by_id(1, {"tool_ids": [1, 2]}, "tenant1")
        assert result["tool_ids"] == [1, 2]

    def test_update_skill_by_id_refresh_not_found(self, monkeypatch, mock_session):
        session, query = mock_session
        existing = MockSkillInfo(skill_id=1, skill_name="skill1", tenant_id="tenant1")
        call_count = [0]
        def mock_query_side_effect(model):
            mock_q = MagicMock()
            mock_first = MagicMock()
            if call_count[0] == 0:
                mock_first.return_value = existing
            else:
                mock_first.return_value = None
            mock_q.filter.return_value.first = mock_first
            call_count[0] += 1
            return mock_q
        session.query.side_effect = mock_query_side_effect
        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr("management.db.skill.repository.get_db_session", lambda: mock_ctx)
        monkeypatch.setattr("management.db.skill.repository.sa_update", lambda x: MagicMock())
        session.execute = MagicMock()
        session.commit = MagicMock()
        with pytest.raises(ValueError, match="Skill not found after update"):
            update_skill_by_id(1, {"description": "new"}, "tenant1")

    def test_update_skill_by_id_same_name_no_duplicate_check(self, monkeypatch, mock_session):
        session, query = mock_session
        existing = MockSkillInfo(skill_id=1, skill_name="same_name", tenant_id="tenant1")
        refreshed = MockSkillInfo(skill_id=1, skill_name="same_name", tenant_id="tenant1")
        call_count = [0]
        def mock_query_side_effect(model):
            mock_q = MagicMock()
            mock_first = MagicMock()
            if call_count[0] == 0:
                mock_first.return_value = existing
            else:
                mock_first.return_value = refreshed
            mock_q.filter.return_value.first = mock_first
            call_count[0] += 1
            return mock_q
        session.query.side_effect = mock_query_side_effect
        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr("management.db.skill.repository.get_db_session", lambda: mock_ctx)
        monkeypatch.setattr("management.db.skill.repository._get_tool_ids", lambda s, sid: [])
        monkeypatch.setattr("management.db.skill.repository.sa_update", lambda x: MagicMock())
        session.execute = MagicMock()
        session.commit = MagicMock()
        result = update_skill_by_id(1, {"name": "same_name"}, "tenant1")
        session.execute.assert_called()


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
