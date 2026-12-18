# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Unit tests for repository import precheck."""

from test.common.contract_stubs import install_business_contract_stubs
import sys
import types
from enum import Enum
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, call, patch

import pytest
from pydantic import BaseModel

_REPO_ROOT = Path(__file__).resolve().parents[3]
_BACKEND_DIR = _REPO_ROOT / "backend"
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

# sqlalchemy must look like a package so submodule imports succeed.
_sqlalchemy_mock = types.ModuleType("sqlalchemy")
_sqlalchemy_mock.__path__ = []
sys.modules.setdefault("sqlalchemy", _sqlalchemy_mock)
sys.modules.setdefault("sqlalchemy.orm", MagicMock())
sys.modules.setdefault("sqlalchemy.dialects", MagicMock())
sys.modules.setdefault("sqlalchemy.dialects.postgresql", MagicMock())
sys.modules.setdefault("infrastructure.rdb.model_bindings", MagicMock())

sys.modules.setdefault("management.db.skill.repository", MagicMock())
sys.modules.setdefault("management.db.knowledge_base.repository", MagicMock())
sys.modules.setdefault("infrastructure.rdb.model_records", MagicMock())
sys.modules.setdefault("management.db.mcp.remote", MagicMock())
sys.modules.setdefault("management.db.tool.repository", MagicMock())
sys.modules.setdefault("management.db.identity.group", MagicMock())
sys.modules.setdefault("management.db.identity.user_tenant", MagicMock())
sys.modules.setdefault("infrastructure.rdb.client", MagicMock())

_consts_model = types.ModuleType("contracts.agent.requests")


class _RepositoryImportRequirementType(str):
    MODEL = "model"
    KB = "knowledge_base"
    MCP = "mcp"
    SKILL = "skill"
    TOOL = "tool"


class _ModelConnectStatusEnum(Enum):
    AVAILABLE = "available"

    @classmethod
    def get_value(cls, status):
        return status or cls.AVAILABLE.value


class _RepositoryImportRequirementItem(BaseModel):
    type: str
    key: str
    name: str
    description: str | None = None
    available: bool
    reason_code: str | None = None
    suggested_new_name: str | None = None
    resolution_required: bool = False
    existing_index_name: str | None = None


class _RepositoryImportPrecheckResponse(BaseModel):
    agent_repository_id: int
    display_name: str
    total_count: int
    available_count: int
    percent: int
    has_abnormal: bool
    items: list


class _ToolSourceEnum(Enum):
    LOCAL = "local"
    MCP = "mcp"
    LANGCHAIN = "langchain"
    BUILTIN = "builtin"


_consts_model.ModelConnectStatusEnum = _ModelConnectStatusEnum
_consts_model.RepositoryImportRequirementType = _RepositoryImportRequirementType
_consts_model.RepositoryImportRequirementItem = _RepositoryImportRequirementItem
_consts_model.RepositoryImportPrecheckResponse = _RepositoryImportPrecheckResponse
_consts_model.ToolSourceEnum = _ToolSourceEnum
install_business_contract_stubs(_consts_model)

# Keep model availability real while isolating adapter construction and config.
sys.modules.setdefault("management.services.model.adapter", MagicMock())
sys.modules.setdefault("management.services.configuration.tenant.settings", MagicMock())

from management.services.repository import precheck as precheck_service
from management.services.repository.precheck import build_repository_import_precheck


@pytest.mark.parametrize("params,available", [
    ({"api_key": "old", "server_url": "old", "tenant_id": "old", "kds_list": ["kb"]}, True),
    ({"unknown_option": 1}, False),
])
def test_aidp_precheck_validates_portable_params(params, available):
    with patch("management.services.repository.precheck.query_all_tools", return_value=[{
        "class_name": "AidpSearchTool", "source": "local", "is_available": True,
        "params": [{"name": "kds_list"}],
    }]), patch("management.services.repository.precheck.skill_db.list_skills", return_value=[]):
        result = build_repository_import_precheck(
            agent_repository_id=2, display_name="AIDP", tenant_id="tenant",
            snapshot=_snapshot(model_name="", tools=[{
                "class_name": "AidpSearchTool", "source": "local", "params": params,
            }]),
        )
    tool = next(item for item in result.items if item.type == "tool")
    assert tool.available is available
    assert tool.reason_code == (None if available else "tool_params_incompatible")


def _snapshot(
    *,
    model_name: str = "gpt-5-mini",
    tools: list | None = None,
    mcp_info: list | None = None,
    skills: list | None = None,
):
    return SimpleNamespace(
        agent_id=1,
        agent_info={
            "1": {
                "agent_id": 1,
                "name": "writer",
                "description": "desc",
                "business_description": "biz",
                "max_steps": 5,
                "provide_run_summary": False,
                "enabled": True,
                "tools": tools or [],
                "managed_agents": [],
                "model_name": model_name,
                "skill_names": [],
            }
        },
        mcp_info=mcp_info or [],
        skills=skills,
    )


@patch("management.services.repository.precheck.skill_db.list_skills")
@patch("management.services.repository.precheck.query_all_tools")
@patch("management.services.repository.precheck.get_mcp_server_by_name_and_tenant")
@patch("management.services.repository.precheck.get_knowledge_record")
@patch("management.services.repository.precheck.get_knowledge_name_map_by_index_names")
@patch("management.services.repository.precheck.get_model_by_model_id")
@patch("management.services.repository.precheck.get_model_id_by_display_name")
def test_build_precheck_all_available(
    mock_get_model_id,
    mock_get_model_by_id,
    mock_kb_name_map,
    mock_kb_record,
    mock_mcp_url,
    mock_query_tools,
    mock_list_skills,
):
    mock_get_model_id.return_value = 7
    mock_get_model_by_id.return_value = {"connect_status": "available"}
    mock_kb_name_map.return_value = {"kb_index": "Brand KB"}
    mock_kb_record.return_value = {"knowledge_describe": "Brand tone reference"}
    mock_mcp_url.return_value = "http://mcp.local"
    mock_query_tools.return_value = [{
        "class_name": "KnowledgeBaseSearchTool",
        "source": "local",
        "is_available": True,
        "params": [{"name": "index_names"}],
    }]
    mock_list_skills.return_value = []

    snapshot = _snapshot(
        tools=[{
            "class_name": "KnowledgeBaseSearchTool",
            "source": "local",
            "name": "knowledge_base_search",
            "params": {"index_names": ["kb_index"]},
        }],
        mcp_info=[SimpleNamespace(
            mcp_server_name="search-mcp",
            mcp_url="http://x",
        )],
        skills=[SimpleNamespace(skill_name="copy-skill", skill_zip_base64="e30=")],
    )

    result = build_repository_import_precheck(
        agent_repository_id=42,
        display_name="Writer",
        snapshot=snapshot,
        tenant_id="tenant_a",
    )

    assert result.percent == 100
    assert result.has_abnormal is False
    assert result.available_count == result.total_count


@patch("management.services.repository.precheck.skill_db.list_skills")
@patch("management.services.repository.precheck.query_all_tools")
@patch("management.services.repository.precheck.get_model_by_model_id")
@patch("management.services.repository.precheck.get_model_id_by_display_name")
def test_build_precheck_model_unavailable(
    mock_get_model_id,
    mock_get_model_by_id,
    mock_query_tools,
    mock_list_skills,
):
    mock_get_model_id.return_value = None
    mock_query_tools.return_value = []
    mock_list_skills.return_value = []

    result = build_repository_import_precheck(
        agent_repository_id=1,
        display_name="Writer",
        snapshot=_snapshot(),
        tenant_id="tenant_a",
    )

    model_items = [item for item in result.items if item.type == "model"]
    assert len(model_items) == 1
    assert model_items[0].available is False
    assert model_items[0].reason_code == "model_unavailable"


@patch("management.services.repository.precheck.skill_db.list_skills")
@patch("management.services.repository.precheck.query_all_tools")
@patch("management.services.repository.precheck.get_knowledge_record")
@patch("management.services.repository.precheck.get_knowledge_name_map_by_index_names")
@patch("management.services.repository.precheck.get_model_by_model_id")
@patch("management.services.repository.precheck.get_model_id_by_display_name")
def test_build_precheck_kb_not_found(
    mock_get_model_id,
    mock_get_model_by_id,
    mock_kb_name_map,
    mock_kb_record,
    mock_query_tools,
    mock_list_skills,
):
    mock_get_model_id.return_value = 1
    mock_get_model_by_id.return_value = {"connect_status": "available"}
    mock_kb_name_map.return_value = {"missing_index": "Missing KB"}
    mock_kb_record.return_value = {}
    mock_query_tools.return_value = [{
        "class_name": "KnowledgeBaseSearchTool",
        "source": "local",
        "is_available": True,
    }]
    mock_list_skills.return_value = []

    snapshot = _snapshot(tools=[{
        "class_name": "KnowledgeBaseSearchTool",
        "source": "local",
        "name": "knowledge_base_search",
        "params": {"index_names": ["missing_index"]},
    }])

    result = build_repository_import_precheck(
        agent_repository_id=1,
        display_name="Writer",
        snapshot=snapshot,
        tenant_id="tenant_a",
    )

    kb_items = [item for item in result.items if item.type == "knowledge_base"]
    assert len(kb_items) == 1
    assert kb_items[0].available is False
    assert kb_items[0].reason_code == "kb_not_found"


@patch("management.services.repository.precheck.skill_db.list_skills")
@patch("management.services.repository.precheck.query_all_tools")
@patch("management.services.repository.precheck.get_mcp_server_by_name_and_tenant")
@patch("management.services.repository.precheck.get_model_by_model_id")
@patch("management.services.repository.precheck.get_model_id_by_display_name")
def test_build_precheck_mcp_not_found(
    mock_get_model_id,
    mock_get_model_by_id,
    mock_mcp_url,
    mock_query_tools,
    mock_list_skills,
):
    mock_get_model_id.return_value = 1
    mock_get_model_by_id.return_value = {"connect_status": "available"}
    mock_mcp_url.return_value = None
    mock_query_tools.return_value = []
    mock_list_skills.return_value = []

    snapshot = _snapshot(mcp_info=[SimpleNamespace(
        mcp_server_name="missing-mcp",
        mcp_url="http://x",
    )])

    result = build_repository_import_precheck(
        agent_repository_id=1,
        display_name="Writer",
        snapshot=snapshot,
        tenant_id="tenant_a",
    )

    mcp_items = [item for item in result.items if item.type == "mcp"]
    assert len(mcp_items) == 1
    assert mcp_items[0].available is False
    assert mcp_items[0].reason_code == "mcp_not_found"


@pytest.mark.parametrize(("language", "suffix"), [("zh", "副本"), ("en", "Copy")])
@patch("management.services.repository.precheck.skill_db.list_skills")
@patch("management.services.repository.precheck.query_all_tools")
@patch("management.services.repository.precheck.get_model_by_model_id")
@patch("management.services.repository.precheck.get_model_id_by_display_name")
def test_build_precheck_skill_duplicate(
    mock_get_model_id,
    mock_get_model_by_id,
    mock_query_tools,
    mock_list_skills,
    language,
    suffix,
):
    mock_get_model_id.return_value = 1
    mock_get_model_by_id.return_value = {"connect_status": "available"}
    mock_query_tools.return_value = []
    mock_list_skills.return_value = [{"name": "dup-skill"}]

    snapshot = _snapshot(
        skills=[
            SimpleNamespace(skill_name="dup-skill", skill_zip_base64="e30="),
            SimpleNamespace(skill_name=f"dup-skill {suffix}", skill_zip_base64="e30="),
        ],
    )

    result = build_repository_import_precheck(
        agent_repository_id=1,
        display_name="Writer",
        snapshot=snapshot,
        tenant_id="tenant_a",
        language=language,
    )

    skill_items = [item for item in result.items if item.type == "skill"]
    assert len(skill_items) == 2
    assert skill_items[0].available is False
    assert skill_items[0].reason_code == "skill_duplicate"
    assert skill_items[0].suggested_new_name == f"dup-skill {suffix} 2"
    assert skill_items[1].available is True
    assert skill_items[1].suggested_new_name is None


@pytest.mark.parametrize(
    ("record", "model", "expected_available"),
    [
        ({}, None, False),
        ({"embedding_model_id": 7}, None, False),
        ({"embedding_model_id": 7}, {"connect_status": "unavailable"}, False),
        ({"embedding_model_id": 7}, {"connect_status": "available"}, True),
    ],
)
def test_check_kb_embedding_available_checks_model_id_and_status(
    record, model, expected_available
):
    with patch.object(
        precheck_service, "get_model_by_model_id", return_value=model
    ) as get_model:
        available, reason = precheck_service._check_kb_embedding_available(
            record, "tenant_a"
        )

    assert available is expected_available
    if expected_available:
        assert reason is None
        get_model.assert_called_once_with(7, "tenant_a")
    else:
        assert reason == "model_unavailable"
        if record.get("embedding_model_id"):
            get_model.assert_called_once_with(record["embedding_model_id"], "tenant_a")
        else:
            get_model.assert_not_called()


@pytest.mark.parametrize(
    ("language", "base_name", "occupied_name", "expected_name"),
    [
        pytest.param("zh", "Official KB", "Official KB 副本", "Official KB 副本 2", id="zh"),
        pytest.param("en", "Official KB", "Official KB Copy", "Official KB Copy 2", id="en"),
        pytest.param("en", "A" * 96, None, "A" * 95 + " Copy", id="en-long-name"),
        pytest.param("en", "A" * 96, "A" * 95 + " Copy", "A" * 93 + " Copy 2", id="en-long-collision"),
        pytest.param("zh", "知" * 100, "知" * 97 + " 副本", "知" * 95 + " 副本 2", id="zh-long-collision"),
    ],
)
@patch("management.services.repository.precheck.skill_db.list_skills", return_value=[])
@patch("management.services.repository.precheck.query_all_tools", return_value=[])
@patch("management.services.repository.precheck.get_model_by_model_id")
@patch("management.services.repository.precheck.get_model_id_by_display_name", return_value=7)
@patch("management.services.repository.precheck.get_knowledge_record")
@patch(
    "management.services.repository.precheck.get_knowledge_name_map_by_index_names",
    return_value={},
)
def test_build_precheck_falls_back_to_bundle_knowledge_name_and_checks_embedding(
    mock_kb_name_map,
    mock_kb_record,
    mock_get_model_id,
    mock_get_model_by_id,
    mock_query_tools,
    mock_list_skills,
    language,
    base_name,
    occupied_name,
    expected_name,
):
    original = {
        "knowledge_id": 9,
        "knowledge_describe": "Official guidance",
        "embedding_model_id": 7,
        "index_name": "42-abc",
    }
    records = {base_name: original}
    if occupied_name is not None:
        records[occupied_name] = {"index_name": "occupied"}
    mock_kb_record.side_effect = lambda query: records.get(query["knowledge_name"])
    mock_get_model_by_id.return_value = {"connect_status": "available"}
    snapshot = _snapshot(
        tools=[
            {
                "class_name": "KnowledgeBaseSearchTool",
                "source": "local",
                "name": "knowledge_base_search",
                "params": {"index_names": ["kb_index"]},
            }
        ]
    )
    snapshot.knowledge_bases = [
        SimpleNamespace(
            logical_index_name="kb_index",
            display_name=base_name,
            description="Bundle description",
        )
    ]

    result = build_repository_import_precheck(
        agent_repository_id=42,
        display_name="Writer",
        snapshot=snapshot,
        tenant_id="tenant_a",
        require_kb_embedding_model=True,
        language=language,
    )

    kb_items = [item for item in result.items if item.type == "knowledge_base"]
    assert len(kb_items) == 1
    assert kb_items[0].available is True
    assert kb_items[0].description == "Official guidance"
    assert mock_kb_record.call_args_list == [
        call({"knowledge_name": name, "tenant_id": "tenant_a"})
        for name in (base_name, occupied_name, expected_name)
        if name is not None
    ]
    assert mock_get_model_by_id.call_count == 2
    assert mock_get_model_by_id.call_args_list == [
        call(7, "tenant_a"),
        call(7, "tenant_a"),
    ]
    assert kb_items[0].resolution_required is True
    assert kb_items[0].existing_index_name == "42-abc"
    assert kb_items[0].suggested_new_name == expected_name
