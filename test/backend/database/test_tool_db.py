# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from test.common.contract_stubs import install_shared_contract_stub
from test.common.contract_stubs import install_business_constant_stubs, install_business_contract_stubs
import sys
import pytest
from unittest.mock import patch, MagicMock


from test.common.module_stubs import capture_module_stubs

_modules_before_stubs = sys.modules.copy()

@pytest.fixture(autouse=True)
def _default_to_ordinary_agent(monkeypatch, _isolated_imports):
    """Keep general ToolInstance tests scoped to an ordinary Agent."""
    monkeypatch.setattr(
        sys.modules["management.db.agent.repository"],
        "is_system_agent",
        lambda *_args, **_kwargs: False,
        raising=False,
    )
    from management.db.tool import repository
    from permission.authorization import tool_access as resource_denylist

    monkeypatch.setattr(repository, "select", lambda *args: MagicMock())
    monkeypatch.setattr(resource_denylist, "require_tool_allowed", MagicMock())

# First mock the consts module to avoid ModuleNotFoundError
consts_mock = MagicMock()
consts_mock.const = MagicMock()
# Set up required constants in contracts.constants.environment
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

# Mock contracts.agent.requests module and ToolSourceEnum
# Create a mock ToolSourceEnum that supports .value attribute access

class MockEnumMember:
    def __init__(self, value):
        self.value = value


class MockToolSourceEnum:
    LOCAL = MockEnumMember("local")
    MCP = MockEnumMember("mcp")
    LANGCHAIN = MockEnumMember("langchain")

# Create contracts.agent.requests as a proper module-like object


class MockModelModule:
    ToolSourceEnum = MockToolSourceEnum


consts_mock.model = MockModelModule()

# Mock contracts.constants.constants with BUILTIN_LABEL_MAP
tool_labels_mock = MagicMock()
tool_labels_mock.BUILTIN_LABEL_MAP = {}
consts_mock.tool_labels = tool_labels_mock

# consts_mock must have __path__ to be recognized as a package
# so that `from contracts.constants.constants import ...` works
consts_mock.__path__ = []

# Add the mocked consts module to sys.modules
sys.modules['consts'] = consts_mock
sys.modules['contracts.constants.environment'] = consts_mock.const
install_business_constant_stubs(consts_mock.const)
install_business_contract_stubs(consts_mock.model)
install_shared_contract_stub(tool_labels_mock, 'tool_labels')

# Mock utils module
utils_mock = MagicMock()
utils_mock.auth_utils = MagicMock()
utils_mock.auth_utils.get_current_user_id_from_token = MagicMock(
    return_value="test_user_id")

# Add the mocked utils module to sys.modules
sys.modules['utils'] = utils_mock
sys.modules['permission.authentication.session'] = utils_mock.auth_utils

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
db_models_mock.ToolInstance = MagicMock()
db_models_mock.ToolInfo = MagicMock()

# Add the mocked db_models module to sys.modules
sys.modules['management.db.models'] = db_models_mock
sys.modules['management.db.models'] = db_models_mock

# Mock agent_db module
agent_db_mock = MagicMock()
agent_db_mock.is_system_agent = MagicMock(return_value=False)
agent_db_mock.logger = MagicMock()
# Declared up front so the autouse fixture can monkeypatch it: setattr on a bare
# MagicMock cannot create a brand-new attribute on every pytest version.
agent_db_mock.is_system_agent = MagicMock(return_value=False)

# Add the mocked agent_db module to sys.modules
sys.modules['management.db.agent.repository'] = agent_db_mock
sys.modules['management.db.agent.repository'] = agent_db_mock

# Mock tools.local.catalog module
tool_utils_mock = MagicMock()
tool_utils_mock.get_local_tools_description_zh = MagicMock(return_value={})

utils_mock.tool_utils = tool_utils_mock

# Add the mocked utils module to sys.modules
sys.modules['utils'] = utils_mock
sys.modules['permission.authentication.session'] = utils_mock.auth_utils


# Now we can safely import the module being tested
from management.db.tool.repository import create_tool, create_or_update_tool_by_tool_info, query_all_tools, query_tools_by_labels, update_tool_labels, query_tool_instances_by_id, query_tool_instances_by_agent_id, query_tools_by_ids, query_all_enabled_tool_instances, update_tool_table_from_scan_tool_list, add_tool_field, search_tools_for_sub_agent, check_tool_is_available, delete_tools_by_agent_id, search_last_tool_instance_by_tool_id, check_tool_list_initialized, set_mcp_tools_unavailable, ToolInstance

class MockToolInstance:
    def __init__(self):
        self.tool_instance_id = 1
        self.tool_id = 1
        self.agent_id = 1
        self.tenant_id = "tenant1"
        self.user_id = "user1"
        self.enabled = True
        self.delete_flag = "N"
        self.params = {"database_url": "original"}
        self.__dict__ = {
            "tool_instance_id": 1,
            "tool_id": 1,
            "agent_id": 1,
            "tenant_id": "tenant1",
            "user_id": "user1",
            "enabled": True,
            "delete_flag": "N",
            "params": {"database_url": "original"},
        }


class MockToolInfo:
    def __init__(self):
        self.tool_id = 1
        self.name = "test_tool"
        self.description = "test description"
        self.description_zh = "测试描述"
        self.description_en = "test description"
        self.source = "test_source"
        self.author = "tenant1"
        self.is_available = True
        self.delete_flag = "N"
        self.params = [{"name": "param1", "default": "value1"}]
        self.usage = "test usage"
        self.inputs = "test inputs"
        self.output_type = "test output"
        self.class_name = "TestTool"
        self.__dict__ = {
            "tool_id": 1,
            "name": "test_tool",
            "description": "test description",
            "description_zh": "测试描述",
            "description_en": "test description",
            "source": "test_source",
            "author": "tenant1",
            "is_available": True,
            "delete_flag": "N",
            "params": [{"name": "param1", "default": "value1"}],
            "usage": "test usage",
            "inputs": "test inputs",
            "output_type": "test output",
            "class_name": "TestTool"
        }


@pytest.fixture
def mock_session():
    """Create a mock database session"""
    mock_session = MagicMock()
    mock_query = MagicMock()
    mock_session.query.return_value = mock_query
    return mock_session, mock_query


def test_create_tool_success(monkeypatch, mock_session):
    """Test successful tool creation"""
    session, query = mock_session
    session.add = MagicMock()

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr(
        "management.db.tool.repository.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr(
        "management.db.tool.repository.filter_property", lambda data, model: data)
    monkeypatch.setattr("management.db.tool.repository.ToolInstance",
                        lambda **kwargs: MagicMock())

    tool_info = {"tool_id": 1, "agent_id": 1, "tenant_id": "tenant1"}
    create_tool(tool_info)

    session.add.assert_called_once()


def test_create_or_update_tool_by_tool_info_update_existing(monkeypatch, mock_session):
    """Test updating an existing tool instance"""
    session, query = mock_session
    mock_tool_instance = MockToolInstance()

    mock_first = MagicMock()
    mock_first.return_value = mock_tool_instance
    mock_filter = MagicMock()
    mock_filter.first = mock_first
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr(
        "management.db.tool.repository.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr("management.db.tool.repository.as_dict",
                        lambda obj: obj.__dict__ if hasattr(obj, '__dict__') else obj)

    tool_info = MagicMock()
    tool_info.__dict__ = {
        "agent_id": 1,
        "tool_id": 1,
        "params": {"database_url": "updated"},
    }

    result = create_or_update_tool_by_tool_info(tool_info, "tenant1", "user1")

    assert isinstance(result, dict)
    assert mock_tool_instance.tool_instance_id == 1
    assert mock_tool_instance.params == {"database_url": "updated"}
    session.add.assert_not_called()


def test_create_or_update_tool_by_tool_info_create_new(monkeypatch, mock_session):
    """Test creating a new tool instance"""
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
        "management.db.tool.repository.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr(
        "management.db.tool.repository.filter_property", lambda data, model: data)

    # Mock ToolInstance class - needs to have column attributes for query building
    mock_tool_instance = MockToolInstance()

    # Create a Mock class that can be used both as a class (for query) and instantiated
    class MockToolInstanceClass:
        tenant_id = MagicMock()
        agent_id = MagicMock()
        tool_id = MagicMock()
        user_id = MagicMock()
        delete_flag = MagicMock()
        version_no = MagicMock()

        def __init__(self, **kwargs):
            # Copy attributes from mock_tool_instance
            for key, value in mock_tool_instance.__dict__.items():
                setattr(self, key, value)
            # Update with any kwargs passed
            for key, value in kwargs.items():
                setattr(self, key, value)

    monkeypatch.setattr(
        "management.db.tool.repository.ToolInstance", MockToolInstanceClass)
    monkeypatch.setattr("management.db.tool.repository.as_dict",
                        lambda obj: obj.__dict__ if hasattr(obj, '__dict__') else obj)

    session.add = MagicMock()
    session.flush = MagicMock()

    tool_info = MagicMock()
    tool_info.__dict__ = {"agent_id": 1, "tool_id": 1, "enabled": True}
    session.scalar.return_value = "search"
    allow_tool = MagicMock()
    monkeypatch.setattr("permission.authorization.tool_access.require_tool_allowed", allow_tool)

    result = create_or_update_tool_by_tool_info(tool_info, "tenant1", "user1")

    allow_tool.assert_called_once_with("tenant1", "search", 1, session=session)
    # Result is now as_dict() of the tool_instance (a dict)
    assert isinstance(result, dict)
    session.add.assert_called_once()
    session.flush.assert_called_once()



def test_query_all_tools(monkeypatch, mock_session):
    """Test querying all tools"""
    session, query = mock_session
    mock_tool_info = MockToolInfo()

    mock_all = MagicMock()
    mock_all.return_value = [mock_tool_info]
    mock_filter = MagicMock()
    mock_filter.all = mock_all
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr(
        "management.db.tool.repository.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr("management.db.tool.repository.as_dict",
                        lambda obj: obj.__dict__)

    result = query_all_tools("tenant1")

    assert len(result) == 1
    assert result[0]["tool_id"] == 1
    assert result[0]["name"] == "test_tool"


def test_query_tool_instances_by_id_found(monkeypatch, mock_session):
    """Test successfully querying tool instances"""
    session, query = mock_session
    mock_tool_instance = MockToolInstance()

    mock_first = MagicMock()
    mock_first.return_value = mock_tool_instance
    mock_filter = MagicMock()
    mock_filter.first = mock_first
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr(
        "management.db.tool.repository.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr("management.db.tool.repository.as_dict",
                        lambda obj: obj.__dict__)

    result = query_tool_instances_by_id(1, 1, "tenant1")

    assert result["tool_instance_id"] == 1
    assert result["tool_id"] == 1


def test_query_tool_instances_by_id_not_found(monkeypatch, mock_session):
    """Test querying non-existent tool instances"""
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
        "management.db.tool.repository.get_db_session", lambda: mock_ctx)

    result = query_tool_instances_by_id(1, 1, "tenant1")

    assert result is None


def test_query_tools_by_ids(monkeypatch, mock_session):
    """Test querying tools by ID list"""
    session, query = mock_session
    mock_tool_info = MockToolInfo()

    mock_all = MagicMock()
    mock_all.return_value = [mock_tool_info]
    mock_filter2 = MagicMock()
    mock_filter2.all = mock_all
    mock_filter1 = MagicMock()
    mock_filter1.filter.return_value = mock_filter2
    query.filter.return_value = mock_filter1

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr(
        "management.db.tool.repository.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr("management.db.tool.repository.as_dict",
                        lambda obj: obj.__dict__)

    result = query_tools_by_ids([1, 2])

    assert len(result) == 1
    assert result[0]["tool_id"] == 1


def test_query_all_enabled_tool_instances(monkeypatch, mock_session):
    """Test querying all enabled tool instances"""
    session, query = mock_session
    mock_tool_instance = MockToolInstance()

    mock_all = MagicMock()
    mock_all.return_value = [mock_tool_instance]
    mock_filter = MagicMock()
    mock_filter.all = mock_all
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr(
        "management.db.tool.repository.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr("management.db.tool.repository.as_dict",
                        lambda obj: obj.__dict__)

    result = query_all_enabled_tool_instances(1, "tenant1")

    assert len(result) == 1
    assert result[0]["tool_instance_id"] == 1


    # Function executes successfully without throwing exceptions


def test_update_tool_table_from_scan_tool_list_create_new_tool(monkeypatch, mock_session):
    """Test creating new tool when tool doesn't exist in database"""
    session, query = mock_session

    # Mock existing tools with different name&source combination
    existing_tool = MockToolInfo()
    existing_tool.name = "existing_tool"
    existing_tool.source = "existing_source"

    mock_all = MagicMock()
    mock_all.return_value = [existing_tool]
    mock_filter = MagicMock()
    mock_filter.all = mock_all
    query.filter.return_value = mock_filter

    session.add = MagicMock()

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr(
        "management.db.tool.repository.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr(
        "management.db.tool.repository.filter_property", lambda data, model: data)

    # Create a mock for ToolInfo class constructor
    mock_tool_info_instance = MagicMock()
    mock_tool_info_class = MagicMock(return_value=mock_tool_info_instance)
    monkeypatch.setattr("management.db.tool.repository.ToolInfo",
                        mock_tool_info_class)

    # Create a new tool with different name&source that doesn't exist in database
    new_tool = MockToolInfo()
    new_tool.name = "new_tool"
    new_tool.source = "new_source"
    tool_list = [new_tool]

    update_tool_table_from_scan_tool_list("tenant1", "user1", tool_list)

    # Verify that session.add was called to add the new tool
    session.add.assert_called_once_with(mock_tool_info_instance)
    # Verify that ToolInfo constructor was called with correct parameters
    expected_call_args = new_tool.__dict__.copy()
    expected_call_args.update({
        "created_by": "user1",
        "updated_by": "user1",
        "author": "tenant1",
        "is_available": True
    })
    mock_tool_info_class.assert_called_once_with(**expected_call_args)


@pytest.mark.parametrize("already_registered", [False, True])
def test_deepseek_default_tags_initialize_only_on_first_registration(monkeypatch, mock_session, already_registered):
    from types import SimpleNamespace

    session, query = mock_session
    existing = SimpleNamespace(
        name="deepseek_search", source="local", tool_id=220,
        description=None, description_zh=None, description_en=None,
    )
    query.filter.return_value.all.return_value = [existing] if already_registered else []
    context = MagicMock()
    context.__enter__.return_value = session
    monkeypatch.setattr("management.db.tool.repository.get_db_session", lambda: context)
    monkeypatch.setattr("management.db.tool.repository.filter_property", lambda data, model: data)
    monkeypatch.setattr("management.db.tool.repository.ToolInfo", MagicMock(return_value=existing))
    initialize = MagicMock()
    monkeypatch.setitem(sys.modules, "management.db.tool.default_tags", SimpleNamespace(initialize_search_tool_tags=initialize))
    update_tool_table_from_scan_tool_list("tenant", "actor", [SimpleNamespace(name="deepseek_search", source="local")])
    if already_registered:
        initialize.assert_not_called()
    else:
        initialize.assert_called_once_with(session, "tenant", 220, "actor")
        session.flush.assert_called_once()


def test_update_tool_table_mixed_mcp_and_non_mcp_tools(monkeypatch, mock_session):
    """Test mixed scenario with both MCP and non-MCP tools"""
    session, query = mock_session

    # Mock existing tools: one MCP tool and one non-MCP tool
    existing_mcp_tool = MockToolInfo()
    existing_mcp_tool.name = "get_tickets"
    existing_mcp_tool.source = "mcp"
    existing_mcp_tool.usage = "mcp_server_1"

    existing_local_tool = MockToolInfo()
    existing_local_tool.name = "local_tool"
    existing_local_tool.source = "local"
    existing_local_tool.usage = "some_usage"

    mock_all = MagicMock()
    mock_all.return_value = [existing_mcp_tool, existing_local_tool]
    mock_filter = MagicMock()
    mock_filter.all = mock_all
    query.filter.return_value = mock_filter

    session.add = MagicMock()

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr(
        "management.db.tool.repository.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr(
        "management.db.tool.repository.filter_property", lambda data, model: data)

    # Create a mock for ToolInfo class constructor
    mock_tool_info_instance = MagicMock()
    mock_tool_info_class = MagicMock(return_value=mock_tool_info_instance)
    monkeypatch.setattr("management.db.tool.repository.ToolInfo",
                        mock_tool_info_class)

    # Create tools: update existing MCP tool, update existing local tool, create new MCP tool
    update_mcp_tool = MockToolInfo()
    update_mcp_tool.name = "get_tickets"
    update_mcp_tool.source = "mcp"
    update_mcp_tool.usage = "mcp_server_1"  # Same as existing, should update

    update_local_tool = MockToolInfo()
    update_local_tool.name = "local_tool"
    update_local_tool.source = "local"  # Same as existing, should update

    new_mcp_tool = MockToolInfo()
    new_mcp_tool.name = "get_tickets"
    new_mcp_tool.source = "mcp"
    new_mcp_tool.usage = "mcp_server_2"  # Different server, should create

    tool_list = [update_mcp_tool, update_local_tool, new_mcp_tool]

    update_tool_table_from_scan_tool_list("tenant1", "user1", tool_list)

    # Verify that session.add was called once (only for the new MCP tool)
    assert session.add.call_count == 1
    # Verify that existing tools were updated
    assert existing_mcp_tool.updated_by == "user1"
    assert existing_local_tool.updated_by == "user1"


def test_update_tool_table_keeps_enabled_mcp_tools_unavailable_unchanged(monkeypatch, mock_session):
    """Test that tools of enabled MCPs are NOT downgraded when the MCP was
    unreachable during this scan (transient connection failure)."""
    session, query = mock_session

    # Existing MCP tool that was previously available
    existing_mcp_tool = MockToolInfo()
    existing_mcp_tool.name = "get_tickets"
    existing_mcp_tool.source = "mcp"
    existing_mcp_tool.usage = "adeu"
    existing_mcp_tool.is_available = True

    # Existing local tool (non-MCP, should still be downgraded if not scanned)
    existing_local_tool = MockToolInfo()
    existing_local_tool.name = "local_tool"
    existing_local_tool.source = "local"
    existing_local_tool.is_available = True

    mock_all = MagicMock()
    mock_all.return_value = [existing_mcp_tool, existing_local_tool]
    mock_filter = MagicMock()
    mock_filter.all = mock_all
    query.filter.return_value = mock_filter

    session.add = MagicMock()

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr(
        "management.db.tool.repository.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr(
        "management.db.tool.repository.filter_property", lambda data, model: data)

    mock_tool_info_instance = MagicMock()
    mock_tool_info_class = MagicMock(return_value=mock_tool_info_instance)
    monkeypatch.setattr("management.db.tool.repository.ToolInfo",
                        mock_tool_info_class)

    # Scan fails to reach "adeu" this time -> "adeu" not in tool_list,
    # but "adeu" is an enabled MCP so its tools keep availability.
    tool_list = []  # nothing fetched this scan

    update_tool_table_from_scan_tool_list(
        "tenant1", "user1", tool_list,
        enabled_mcp_names={"adeu"},
    )

    # Enabled MCP tool preserved, local tool still downgraded
    assert existing_mcp_tool.is_available is True
    assert existing_local_tool.is_available is False


def test_set_mcp_tools_unavailable(monkeypatch, mock_session):
    """Test hiding MCP tools and soft-deleting only draft agent bindings."""
    session, _ = mock_session
    ToolInstance.version_no.reset_mock()
    tool_lookup_query = MagicMock()
    tool_lookup_query.filter.return_value.all.return_value = [(11,), (12,), (13,)]
    tool_update_query = MagicMock()
    tool_update = tool_update_query.filter.return_value.update
    tool_update.return_value = 3
    instance_update_query = MagicMock()
    instance_update = instance_update_query.filter.return_value.update
    instance_update.return_value = 2
    session.query.side_effect = [
        tool_lookup_query,
        tool_update_query,
        instance_update_query,
    ]

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr(
        "management.db.tool.repository.get_db_session", lambda: mock_ctx)

    result = set_mcp_tools_unavailable(
        tenant_id="tenant1", mcp_server_name="deleted_server", user_id="user1")

    assert result == 3
    tool_update.assert_called_once_with(
        {"is_available": False, "updated_by": "user1"})
    instance_update.assert_called_once_with(
        {ToolInstance.delete_flag: "Y", "updated_by": "user1"},
        synchronize_session=False,
    )
    ToolInstance.version_no.__eq__.assert_called_once_with(0)


def test_set_mcp_tools_unavailable_no_rows(monkeypatch, mock_session):
    """Test no tool or binding updates run when the MCP has no tools."""
    session, _ = mock_session
    tool_lookup_query = MagicMock()
    tool_lookup_query.filter.return_value.all.return_value = []
    session.query.return_value = tool_lookup_query

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr(
        "management.db.tool.repository.get_db_session", lambda: mock_ctx)

    result = set_mcp_tools_unavailable(
        tenant_id="tenant1", mcp_server_name="missing_server", user_id="user1")

    assert result == 0
    assert session.query.call_count == 1


def test_add_tool_field(monkeypatch, mock_session):
    """Test adding tool field"""
    session, query = mock_session
    mock_tool_info = MockToolInfo()

    mock_first = MagicMock()
    mock_first.return_value = mock_tool_info
    mock_filter = MagicMock()
    mock_filter.first = mock_first
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr(
        "management.db.tool.repository.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr("management.db.tool.repository.as_dict",
                        lambda obj: obj.__dict__)

    tool_info = {"tool_id": 1, "params": {"param1": "value1"}}
    result = add_tool_field(tool_info)

    assert result["name"] == "test_tool"
    assert result["description"] == "test description"
    assert result["source"] == "test_source"


def test_search_tools_for_sub_agent(monkeypatch, mock_session):
    """Test searching tools for sub-agent"""
    session, query = mock_session
    mock_tool_instance = MockToolInstance()

    mock_all = MagicMock()
    mock_all.return_value = [mock_tool_instance]
    mock_filter = MagicMock()
    mock_filter.all = mock_all
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr(
        "management.db.tool.repository.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr("management.db.tool.repository.as_dict",
                        lambda obj: obj.__dict__)
    monkeypatch.setattr(
        "management.db.tool.repository.add_tool_field", lambda data: data)

    result = search_tools_for_sub_agent(1, "tenant1")

    assert len(result) == 1
    assert result[0]["tool_instance_id"] == 1


def test_check_tool_is_available(monkeypatch, mock_session):
    """Test checking if tool is available"""
    session, query = mock_session
    mock_tool_info = MockToolInfo()

    # Directly set the return value of query.filter().all()
    mock_all = MagicMock()
    mock_all.return_value = [mock_tool_info]
    query.filter.return_value.all = mock_all

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr(
        "management.db.tool.repository.get_db_session", lambda: mock_ctx)

    result = check_tool_is_available([1, 2])

    assert result == [True]


def test_delete_tools_by_agent_id_success(monkeypatch, mock_session):
    """Test successfully deleting agent's tools"""
    session, query = mock_session
    mock_update = MagicMock()
    mock_filter = MagicMock()
    mock_filter.update = mock_update
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr(
        "management.db.tool.repository.get_db_session", lambda: mock_ctx)

    # Function returns no value, only verify successful execution
    delete_tools_by_agent_id(1, "tenant1", "user1")

    mock_update.assert_called_once()


def test_delete_tools_by_agent_id_rejects_system_agent(monkeypatch):
    """UT-BE-SAL-012."""
    monkeypatch.setattr(
        sys.modules["management.db.agent.repository"],
        "is_system_agent",
        lambda *_args, **_kwargs: True,
    )

    with pytest.raises(ValueError, match="managed by the platform"):
        delete_tools_by_agent_id(1, "tenant1", "user1")


def test_search_last_tool_instance_by_tool_id_with_deleted_flag(monkeypatch, mock_session):
    """Test searching for tool instance with deleted flag filter"""
    session, query = mock_session
    mock_tool_instance = MockToolInstance()
    mock_tool_instance.delete_flag = "N"

    mock_first = MagicMock()
    mock_first.return_value = mock_tool_instance
    mock_order_by = MagicMock()
    mock_order_by.first = mock_first
    mock_filter = MagicMock()
    mock_filter.order_by.return_value = mock_order_by
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr(
        "management.db.tool.repository.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr("management.db.tool.repository.as_dict",
                        lambda obj: obj.__dict__)

    result = search_last_tool_instance_by_tool_id(1, "tenant1", "user1")

    assert result["delete_flag"] == "N"
    # Verify that the filter was called with correct parameters
    assert query.filter.call_count == 1


def test_query_tool_instances_by_agent_id(monkeypatch, mock_session):
    """Test querying all tool instances for an agent"""
    session, query = mock_session
    mock_tool_instance1 = MockToolInstance()
    mock_tool_instance1.tool_id = 1
    mock_tool_instance2 = MockToolInstance()
    mock_tool_instance2.tool_id = 2

    mock_all = MagicMock()
    mock_all.return_value = [mock_tool_instance1, mock_tool_instance2]
    query.all = mock_all
    # Set up filter chain: query.filter(...).all()
    query.filter.return_value.all = mock_all

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr(
        "management.db.tool.repository.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr("management.db.tool.repository.as_dict",
                        lambda obj: obj.__dict__)

    result = query_tool_instances_by_agent_id(agent_id=1, tenant_id="tenant1")

    assert len(result) == 2
    assert result[0]["tool_id"] == 1
    assert result[1]["tool_id"] == 2


def test_check_tool_list_initialized_with_deleted_tools_only(monkeypatch, mock_session):
    """Test check_tool_list_initialized returns False when only deleted tools exist"""
    session, query = mock_session

    # Mock count to return 0 because deleted tools are filtered out
    mock_count = MagicMock()
    mock_count.return_value = 0
    query.filter.return_value.count = mock_count

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr(
        "management.db.tool.repository.get_db_session", lambda: mock_ctx)

    result = check_tool_list_initialized("tenant_with_only_deleted_tools")

    assert result is False
    mock_count.assert_called_once()


class TestAddToolFieldDescriptionZh:
    """Tests for add_tool_field function - localized description support.

    Tool descriptions come from the database; the SDK only supplies parameter
    and input localization.
    """

    def test_add_tool_field_keeps_db_description_and_merges_sdk_inputs(self, monkeypatch, mock_session):
        """Tool-level descriptions stay DB-authoritative while SDK inputs localize."""
        from management.db.tool.repository import add_tool_field

        session, query = mock_session

        # Create a mock tool with source="local"
        mock_tool_info = MockToolInfo()
        mock_tool_info.source = "local"
        mock_tool_info.name = "test_local_tool"
        mock_tool_info.description = None
        mock_tool_info.description_zh = "数据库中文描述"
        mock_tool_info.description_en = "Database English description"
        mock_tool_info.inputs = '{"query":{"type":"string"}}'

        mock_first = MagicMock()
        mock_first.return_value = mock_tool_info
        mock_filter = MagicMock()
        mock_filter.first = mock_first
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr("management.db.tool.repository.get_db_session", lambda: mock_ctx)
        monkeypatch.setattr("management.db.tool.repository.as_dict", lambda obj: obj.__dict__)

        # Mock get_local_tools_description_zh to return SDK descriptions
        mock_sdk_descriptions = {
            "test_local_tool": {
                "description_zh": "SDK 工具级描述不应覆盖数据库",
                "params": [],
                "inputs": {"query": {"description_zh": "查询词"}},
            }
        }

        # Mock the function at the import path used in tool_db.py
        monkeypatch.setattr(
            "management.db.tool.repository.get_local_tools_description_zh",
            lambda: mock_sdk_descriptions
        )

        tool_info = {"tool_id": 1, "params": {}}
        result = add_tool_field(tool_info)

        assert result["description"] is None
        assert result["description_zh"] == "数据库中文描述"
        assert result["description_en"] == "Database English description"
        assert '"description_zh": "查询词"' in result["inputs"]

    def test_add_tool_field_merges_params_description_zh(self, monkeypatch, mock_session):
        """Test that add_tool_field merges params description_zh from SDK."""
        from management.db.tool.repository import add_tool_field

        session, query = mock_session

        # Create a mock tool with source="local"
        mock_tool_info = MockToolInfo()
        mock_tool_info.source = "local"
        mock_tool_info.name = "test_local_tool"
        mock_tool_info.params = [{"name": "param1", "description": "Param1"}]
        mock_tool_info.inputs = "{}"

        mock_first = MagicMock()
        mock_first.return_value = mock_tool_info
        mock_filter = MagicMock()
        mock_filter.first = mock_first
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr("management.db.tool.repository.get_db_session", lambda: mock_ctx)
        monkeypatch.setattr("management.db.tool.repository.as_dict", lambda obj: obj.__dict__)

        # Mock get_local_tools_description_zh with params description_zh
        mock_sdk_descriptions = {
            "test_local_tool": {
                "description_zh": "测试工具",
                "params": [{"name": "param1", "description_zh": "参数1"}],
                "inputs": {}
            }
        }

        monkeypatch.setattr(
            "management.db.tool.repository.get_local_tools_description_zh",
            lambda: mock_sdk_descriptions
        )

        tool_info = {"tool_id": 1, "params": {"param1": "value1"}}
        result = add_tool_field(tool_info)

        # Verify that params description_zh was merged
        assert result["params"][0]["description_zh"] == "参数1"

    def test_add_tool_field_merges_inputs_description_zh(self, monkeypatch, mock_session):
        """Test that add_tool_field merges inputs description_zh from SDK."""
        from management.db.tool.repository import add_tool_field
        import json

        session, query = mock_session

        # Create a mock tool with source="local"
        mock_tool_info = MockToolInfo()
        mock_tool_info.source = "local"
        mock_tool_info.name = "test_local_tool"
        mock_tool_info.params = []
        mock_tool_info.inputs = json.dumps({"query": {"type": "string", "description": "Query"}})

        mock_first = MagicMock()
        mock_first.return_value = mock_tool_info
        mock_filter = MagicMock()
        mock_filter.first = mock_first
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr("management.db.tool.repository.get_db_session", lambda: mock_ctx)
        monkeypatch.setattr("management.db.tool.repository.as_dict", lambda obj: obj.__dict__)

        # Mock get_local_tools_description_zh with inputs description_zh
        mock_sdk_descriptions = {
            "test_local_tool": {
                "description_zh": "测试工具",
                "params": [],
                "inputs": {"query": {"description_zh": "查询词"}}
            }
        }

        monkeypatch.setattr(
            "management.db.tool.repository.get_local_tools_description_zh",
            lambda: mock_sdk_descriptions
        )

        tool_info = {"tool_id": 1, "params": {}}
        result = add_tool_field(tool_info)

        # Verify that inputs description_zh was merged
        inputs = json.loads(result["inputs"])
        assert inputs["query"]["description_zh"] == "查询词"

    def test_add_tool_field_keeps_db_descriptions_when_tool_not_in_sdk(self, monkeypatch, mock_session):
        """Test that add_tool_field keeps database descriptions for unknown SDK tools."""
        from management.db.tool.repository import add_tool_field

        session, query = mock_session

        # Create a mock tool with source="local"
        mock_tool_info = MockToolInfo()
        mock_tool_info.source = "local"
        mock_tool_info.name = "unknown_tool"
        mock_tool_info.params = []
        mock_tool_info.inputs = "{}"

        mock_first = MagicMock()
        mock_first.return_value = mock_tool_info
        mock_filter = MagicMock()
        mock_filter.first = mock_first
        query.filter.return_value = mock_filter

        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = session
        mock_ctx.__exit__.return_value = None
        monkeypatch.setattr("management.db.tool.repository.get_db_session", lambda: mock_ctx)
        monkeypatch.setattr("management.db.tool.repository.as_dict", lambda obj: obj.__dict__)

        # Mock get_local_tools_description_zh with empty dict
        mock_sdk_descriptions = {}

        monkeypatch.setattr(
            "management.db.tool.repository.get_local_tools_description_zh",
            lambda: mock_sdk_descriptions
        )

        tool_info = {"tool_id": 1, "params": {}}
        result = add_tool_field(tool_info)

        assert result["description"] == "test description"
        assert result["description_zh"] == "测试描述"
        assert result["description_en"] == "test description"


def test_query_tools_by_labels(monkeypatch, mock_session):
    """Test querying tools filtered by labels"""
    session, query = mock_session
    mock_tool_info = MockToolInfo()
    mock_tool_info.labels = ["database", "search"]

    mock_all = MagicMock()
    mock_all.return_value = [mock_tool_info]
    mock_filter = MagicMock()
    mock_filter.all = mock_all
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr(
        "management.db.tool.repository.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr("management.db.tool.repository.as_dict",
                        lambda obj: obj.__dict__)

    result = query_tools_by_labels("tenant1", ["database"])

    assert len(result) == 1
    assert result[0]["tool_id"] == 1
    assert result[0]["labels"] == ["database", "search"]


def test_update_tool_labels_success(monkeypatch, mock_session):
    """Test successfully updating tool labels"""
    session, query = mock_session
    mock_tool_info = MockToolInfo()
    mock_tool_info.labels = ["old_label"]

    mock_first = MagicMock()
    mock_first.return_value = mock_tool_info
    mock_filter = MagicMock()
    mock_filter.first = mock_first
    query.filter.return_value = mock_filter

    session.flush = MagicMock()

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr(
        "management.db.tool.repository.get_db_session", lambda: mock_ctx)

    result = update_tool_labels(1, "tenant1", ["new_label"], "user1")

    assert result is True
    assert mock_tool_info.labels == ["new_label"]
    assert mock_tool_info.updated_by == "user1"
    session.flush.assert_called_once()


def test_update_tool_labels_not_found(monkeypatch, mock_session):
    """Test updating labels for non-existent tool returns False"""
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
        "management.db.tool.repository.get_db_session", lambda: mock_ctx)

    result = update_tool_labels(999, "tenant1", ["label"], "user1")

    assert result is False


if __name__ == "__main__":
    pytest.main([__file__, "-v"])


_install_module_stubs = capture_module_stubs(_modules_before_stubs)


@pytest.fixture(autouse=True)
def _isolated_imports(monkeypatch):
    _install_module_stubs(monkeypatch)


def test_query_tools_by_source_and_usage(monkeypatch, mock_session):
    """Test querying active tenant tools by source and usage."""
    from management.db.tool.repository import query_tools_by_source_and_usage
    session, query = mock_session
    mock_tool_info = MockToolInfo()

    mock_filter = MagicMock()
    mock_filter.all.return_value = [mock_tool_info]
    query.filter.return_value = mock_filter

    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = session
    mock_ctx.__exit__.return_value = None
    monkeypatch.setattr(
        "management.db.tool.repository.get_db_session", lambda: mock_ctx)
    monkeypatch.setattr("management.db.tool.repository.as_dict",
                        lambda obj: obj.__dict__)

    result = query_tools_by_source_and_usage("t", "mcp", "svc")

    assert len(result) == 1
    assert result[0]["tool_id"] == 1
