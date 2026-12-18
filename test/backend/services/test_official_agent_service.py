# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Unit tests for official agent listing service."""

from test.common.contract_stubs import install_business_contract_stubs
import json
import sys
import types
import zipfile
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from pydantic import BaseModel, model_validator

from contracts.access.authentication import AuthenticatedIdentity

_REPO_ROOT = Path(__file__).resolve().parents[3]
_BACKEND_DIR = _REPO_ROOT / "backend"
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

# Mock contracts.agent.requests before importing the service under test so the module stays
# isolated from other test files that install their own fake contracts.agent.requests.
consts_model = types.ModuleType("contracts.agent.requests")


class _ModelConnectStatusEnum(Enum):
    AVAILABLE = "available"


class _ToolSourceEnum(Enum):
    LOCAL = "local"
    MCP = "mcp"
    LANGCHAIN = "langchain"
    BUILTIN = "builtin"


class _KnowledgeBaseSeedDoc(BaseModel):
    file_name: str
    content: Optional[str] = None
    file_path: Optional[str] = None


class _ProcessParams(BaseModel):
    chunking_strategy: Optional[str] = "basic"
    source_type: str
    index_name: str
    authorization: Optional[str] = None
    model_id: Optional[int] = None


class _KnowledgeBaseSeed(BaseModel):
    logical_index_name: str
    display_name: Optional[str] = None
    description: Optional[str] = None
    documents: List[_KnowledgeBaseSeedDoc] = []


class _ToolConfig(BaseModel):
    class_name: str
    name: Optional[str] = None
    params: Dict[str, Any] = {}
    source: str = "local"


class _ExportAndImportAgentInfo(BaseModel):
    name: str
    display_name: Optional[str] = None
    tools: List[_ToolConfig] = []
    skill_names: Optional[List[str]] = None
    model_ids: Optional[List[int]] = None


class _MCPInfo(BaseModel):
    mcp_server_name: str
    mcp_url: str


class _OfficialAgentBundle(BaseModel):
    name: Optional[str] = None
    agent_id: int
    agent_info: Dict[str, _ExportAndImportAgentInfo] = {}
    mcp_info: List[_MCPInfo] = []
    skills: Optional[List] = None
    display_name: Optional[str] = None
    description: Optional[str] = None
    icon: Optional[str] = None
    tags: List[str] = []
    version_label: Optional[str] = None
    knowledge_bases: List[_KnowledgeBaseSeed] = []

    @model_validator(mode="after")
    def _derive_card_fields(self):
        root_agent = self.agent_info.get(str(self.agent_id))
        root_name = getattr(root_agent, "name", None) if root_agent else None
        root_display_name = (
            getattr(root_agent, "display_name", None) if root_agent else None
        )
        if not self.name:
            self.name = root_name or "agent"
        if not self.display_name:
            self.display_name = root_display_name or self.name
        if not self.icon:
            self.icon = "🤖"
        if not self.version_label:
            self.version_label = "V1"
        return self


class _OfficialAgentListItem(BaseModel):
    name: str
    display_name: Optional[str] = None
    description: Optional[str] = None
    icon: Optional[str] = None
    tags: List[str] = []
    version_label: Optional[str] = None
    status: str
    has_knowledge: bool
    mcp_count: int
    skill_count: int
    kb_count: int
    missing_models: List[str] = []
    agents: List = []
    mcps: List = []


class _OfficialAgentAgentInfo(BaseModel):
    name: str
    display_name: Optional[str] = None


class _OfficialAgentMcpPreview(BaseModel):
    mcp_server_name: str
    mcp_url: str
    installed: bool = False


class _SkillZipEntry(BaseModel):
    skill_name: str
    skill_zip_base64: str


class _SkillResolution(BaseModel):
    skill_name: str
    action: str
    new_name: Optional[str] = None


class _KnowledgeBaseResolution(BaseModel):
    knowledge_name: str
    action: str


class _AgentRepositorySnapshot(BaseModel):
    agent_id: int
    agent_info: Dict[str, _ExportAndImportAgentInfo]
    mcp_info: List[_MCPInfo]
    skills: Optional[List[_SkillZipEntry]] = None


class _OfficialAgentInstallItem(BaseModel):
    name: str
    status: str
    message: Optional[str] = None
    steps: Optional[List] = None
    missing_models: List[str] = []
    agent_id: Optional[int] = None


class _OfficialAgentInstallStep(BaseModel):
    name: str
    status: str
    message: Optional[str] = None


class _ToolInstanceInfoRequest(BaseModel):
    tool_id: int
    agent_id: int
    enabled: bool = True
    params: Dict[str, Any] = {}


consts_model.ModelConnectStatusEnum = _ModelConnectStatusEnum
consts_model.ToolSourceEnum = _ToolSourceEnum
consts_model.OfficialAgentBundle = _OfficialAgentBundle
consts_model.OfficialAgentListItem = _OfficialAgentListItem
consts_model.OfficialAgentAgentInfo = _OfficialAgentAgentInfo
consts_model.OfficialAgentMcpPreview = _OfficialAgentMcpPreview
consts_model.OfficialAgentInstallItem = _OfficialAgentInstallItem
consts_model.OfficialAgentInstallStep = _OfficialAgentInstallStep
consts_model.KnowledgeBaseSeedDoc = _KnowledgeBaseSeedDoc
consts_model.SkillZipEntry = _SkillZipEntry
consts_model.SkillResolution = _SkillResolution
consts_model.KnowledgeBaseResolution = _KnowledgeBaseResolution
consts_model.AgentRepositorySnapshot = _AgentRepositorySnapshot
consts_model.ProcessParams = _ProcessParams
consts_model.ToolInstanceInfoRequest = _ToolInstanceInfoRequest
# The naming service imports model_management_db, which imports this helper
# while the test intentionally replaces contracts.agent.requests with an isolated stub.
consts_model.filter_extra_params = lambda params: params
install_business_contract_stubs(consts_model)

from management.services.repository.agent import official as official_agent_service  # noqa: E402


from infrastructure.agentos_identity import ServicePrincipal

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _bundle_dict(
    name,
    *,
    has_knowledge=False,
    mcp_count=0,
    skill_count=0,
):
    bundle = {
        "name": name,
        "display_name": f"Display {name}",
        "description": f"desc {name}",
        "icon": "🧪",
        "tags": ["tag1"],
        "version_label": "1.0.0",
        "agent_id": 1,
        "agent_info": {"1": {"name": f"{name}_agent"}},
        "mcp_info": [
            {"mcp_server_name": f"mcp-{i}", "mcp_url": f"http://mcp-{i}"}
            for i in range(mcp_count)
        ],
        "skills": [
            {"skill_name": f"skill-{i}", "skill_zip_base64": "c2tpbGw="}
            for i in range(skill_count)
        ],
        "knowledge_bases": (
            [
                {
                    "logical_index_name": "kb-1",
                    "display_name": "KB",
                    "documents": [{"file_name": "a.md", "content": "hi"}],
                }
            ]
            if has_knowledge
            else []
        ),
    }
    return bundle


def _write_bundle(tmp_path, name, **kwargs):
    (tmp_path / f"{name}.json").write_text(
        json.dumps(_bundle_dict(name, **kwargs)), encoding="utf-8"
    )


def _make_bundle(**kwargs) -> _OfficialAgentBundle:
    return _OfficialAgentBundle.model_validate(_bundle_dict(**kwargs))


@pytest.fixture(autouse=True)
def mock_install_agent_lookup():
    """Keep install-status tests independent from the integration database."""
    with patch(
        "management.db.agent.repository.query_all_agent_info_by_tenant_id",
        return_value=[],
    ), patch(
        "infrastructure.rdb.membership.get_user_tenant_by_user_id",
        return_value={"user_email": "user@example.com"},
    ):
        yield


# ---------------------------------------------------------------------------
# list_official_agents_with_status
# ---------------------------------------------------------------------------


async def test_empty_or_missing_directory_returns_empty_list(tmp_path):
    with patch.object(
        official_agent_service, "OFFICIAL_AGENTS_PATH", str(tmp_path)
    ):
        items = await official_agent_service.list_official_agents_with_status(
            "tenant-1"
        )
    assert items == []


async def test_kb_bundle_needs_model_when_embedding_missing(tmp_path):
    _write_bundle(tmp_path, "research", has_knowledge=True)
    _write_bundle(tmp_path, "cleaner", has_knowledge=False)

    async def fake_missing(bundle, tenant_id):
        return ["embedding"] if bundle.knowledge_bases else []

    with patch.object(
        official_agent_service, "OFFICIAL_AGENTS_PATH", str(tmp_path)
    ), patch.object(
        official_agent_service, "_is_agent_installed", return_value=False
    ), patch.object(
        official_agent_service, "_missing_model_types", new=fake_missing
    ):
        items = await official_agent_service.list_official_agents_with_status(
            "tenant-1"
        )

    by_name = {item.name: item for item in items}
    assert by_name["research"].status == "needs_model"
    assert by_name["research"].missing_models == ["embedding"]
    assert by_name["cleaner"].status == "installable"


async def test_installable_when_models_available(tmp_path):
    _write_bundle(tmp_path, "research", has_knowledge=True)

    with patch.object(
        official_agent_service, "OFFICIAL_AGENTS_PATH", str(tmp_path)
    ), patch.object(
        official_agent_service, "_is_agent_installed", return_value=False
    ), patch.object(
        official_agent_service,
        "_missing_model_types",
        new_callable=AsyncMock,
        return_value=[],
    ):
        items = await official_agent_service.list_official_agents_with_status(
            "tenant-1"
        )

    assert items[0].status == "installable"
    assert items[0].missing_models == []


async def test_installed_takes_priority_over_missing_model(tmp_path):
    _write_bundle(tmp_path, "research", has_knowledge=True)

    with patch.object(
        official_agent_service, "OFFICIAL_AGENTS_PATH", str(tmp_path)
    ), patch.object(
        official_agent_service, "_is_agent_installed", return_value=True
    ), patch.object(
        official_agent_service,
        "_missing_model_types",
        new_callable=AsyncMock,
        return_value=["embedding"],
    ):
        items = await official_agent_service.list_official_agents_with_status(
            "tenant-1"
        )

    assert items[0].status == "installed"


async def test_invalid_bundle_is_skipped(tmp_path):
    _write_bundle(tmp_path, "good", has_knowledge=False)
    (tmp_path / "broken.json").write_text("{not-json", encoding="utf-8")

    with patch.object(
        official_agent_service, "OFFICIAL_AGENTS_PATH", str(tmp_path)
    ), patch.object(
        official_agent_service, "_is_agent_installed", return_value=False
    ), patch.object(
        official_agent_service,
        "_missing_model_types",
        new_callable=AsyncMock,
        return_value=[],
    ):
        items = await official_agent_service.list_official_agents_with_status(
            "tenant-1"
        )

    assert [item.name for item in items] == ["good"]


async def test_item_field_mapping(tmp_path):
    _write_bundle(
        tmp_path,
        "full",
        has_knowledge=True,
        mcp_count=2,
        skill_count=3,
    )

    fake_remote_db = types.ModuleType("management.db.mcp.remote")
    fake_remote_db.get_mcp_server_by_name_and_tenant = MagicMock(
        side_effect=["http://mcp-0", ""]
    )

    with patch.object(
        official_agent_service, "OFFICIAL_AGENTS_PATH", str(tmp_path)
    ), patch.object(
        official_agent_service, "_is_agent_installed", return_value=False
    ), patch.object(
        official_agent_service,
        "_missing_model_types",
        new_callable=AsyncMock,
        return_value=[],
    ), patch.dict(sys.modules, {"management.db.mcp.remote": fake_remote_db}):
        items = await official_agent_service.list_official_agents_with_status(
            "tenant-1"
        )

    item = items[0]
    assert item.name == "full"
    assert item.display_name == "Display full"
    assert item.description == "desc full"
    assert item.icon == "🧪"
    assert item.tags == ["tag1"]
    assert item.version_label == "1.0.0"
    assert item.has_knowledge is True
    assert item.mcp_count == 2
    assert item.skill_count == 3
    assert item.kb_count == 1
    assert item.missing_models == []
    # agents: root agent "full_agent" from agent_info
    assert [a.name for a in item.agents] == ["full_agent"]
    # mcps: mcp-0 already installed (same url), mcp-1 not installed
    assert [(m.mcp_server_name, m.installed) for m in item.mcps] == [
        ("mcp-0", True),
        ("mcp-1", False),
    ]


# ---------------------------------------------------------------------------
# _is_agent_installed
# ---------------------------------------------------------------------------


def test_is_agent_installed_when_agent_exists():
    bundle = _make_bundle(name="research")
    fake = types.ModuleType("management.db.agent.repository")
    fake.search_agent_id_by_agent_name = MagicMock(return_value=42)
    with patch.dict(sys.modules, {"management.db.agent.repository": fake}):
        assert official_agent_service._is_agent_installed(bundle, "tenant-1") is True


def test_is_agent_installed_when_agent_missing():
    bundle = _make_bundle(name="research")
    fake = types.ModuleType("management.db.agent.repository")
    fake.search_agent_id_by_agent_name = MagicMock(
        side_effect=ValueError("agent not found")
    )
    with patch.dict(sys.modules, {"management.db.agent.repository": fake}):
        assert official_agent_service._is_agent_installed(bundle, "tenant-1") is False


# ---------------------------------------------------------------------------
# _has_available_embedding_model
# ---------------------------------------------------------------------------


async def test_has_available_embedding_model_true():
    fake = types.ModuleType("management.services.model.management")
    fake.list_models_for_tenant = AsyncMock(
        return_value=[
            {"model_id": 1, "model_type": "llm", "connect_status": "available"},
            {"model_id": 2, "model_type": "embedding", "connect_status": "available"},
        ]
    )
    with patch.dict(sys.modules, {"management.services.model.management": fake}):
        assert (
            await official_agent_service._has_available_embedding_model("tenant-1")
            is True
        )


async def test_first_available_embedding_model_id_returns_id():
    fake = types.ModuleType("management.services.model.management")
    fake.list_models_for_tenant = AsyncMock(
        return_value=[
            {"model_id": 1, "model_type": "llm", "connect_status": "available"},
            {"model_id": 2, "model_type": "embedding", "connect_status": "available"},
            {"model_id": 3, "model_type": "multi_embedding", "connect_status": "available"},
        ]
    )
    with patch.dict(sys.modules, {"management.services.model.management": fake}):
        model_id = await official_agent_service._first_available_embedding_model_id(
            "tenant-1"
        )
    assert model_id == 2


async def test_has_available_embedding_model_false_when_unavailable():
    fake = types.ModuleType("management.services.model.management")
    fake.list_models_for_tenant = AsyncMock(
        return_value=[
            {"model_id": 1, "model_type": "embedding", "connect_status": "unavailable"},
            {"model_id": 2, "model_type": "llm", "connect_status": "available"},
        ]
    )
    with patch.dict(sys.modules, {"management.services.model.management": fake}):
        assert (
            await official_agent_service._has_available_embedding_model("tenant-1")
            is False
        )


async def test_missing_model_types_reports_all_missing():
    bundle = _make_bundle(name="research", has_knowledge=True)
    fake = types.ModuleType("management.services.model.management")
    fake.list_models_for_tenant = AsyncMock(return_value=[])
    with patch.dict(sys.modules, {"management.services.model.management": fake}):
        missing = await official_agent_service._missing_model_types(bundle, "tenant-1")
    assert missing == ["llm", "embedding"]


async def test_missing_model_types_reports_rerank_when_enabled():
    bundle = _make_bundle(name="research", has_knowledge=True)
    bundle.agent_info["1"].tools = [
        _ToolConfig(
            class_name="KnowledgeBaseSearchTool",
            name="kb",
            params={"index_names": ["kb-1"], "rerank": True},
        )
    ]
    fake = types.ModuleType("management.services.model.management")
    fake.list_models_for_tenant = AsyncMock(
        return_value=[
            {"model_id": 1, "model_type": "llm", "connect_status": "available"},
            {"model_id": 2, "model_type": "embedding", "connect_status": "available"},
        ]
    )
    with patch.dict(sys.modules, {"management.services.model.management": fake}):
        missing = await official_agent_service._missing_model_types(bundle, "tenant-1")
    assert missing == ["rerank"]


async def test_missing_model_types_empty_when_all_present():
    bundle = _make_bundle(name="research", has_knowledge=True)
    fake = types.ModuleType("management.services.model.management")
    fake.list_models_for_tenant = AsyncMock(
        return_value=[
            {"model_id": 1, "model_type": "llm", "connect_status": "available"},
            {"model_id": 2, "model_type": "multi_embedding", "connect_status": "available"},
        ]
    )
    with patch.dict(sys.modules, {"management.services.model.management": fake}):
        missing = await official_agent_service._missing_model_types(bundle, "tenant-1")
    assert missing == []


# ---------------------------------------------------------------------------
# install_official_agents
# ---------------------------------------------------------------------------


async def test_install_success():
    bundle = _make_bundle(name="research", has_knowledge=False)
    with patch.object(
        official_agent_service, "_load_bundle", return_value=bundle
    ), patch.object(
        official_agent_service, "_is_agent_installed", return_value=False
    ), patch.object(
        official_agent_service,
        "_missing_model_types",
        new_callable=AsyncMock,
        return_value=[],
    ), patch.object(
        official_agent_service,
        "_install_bundle",
        new_callable=AsyncMock,
        return_value=42,
    ) as mock_install:
        results = await official_agent_service.install_official_agents(
            ["research"], tenant_id="tenant-1", user_id="u", authorization="auth"
        )

    assert results[0].status == "installed"
    assert results[0].agent_id == 42
    assert mock_install.await_count == 1
    call_kwargs = mock_install.await_args.kwargs
    assert call_kwargs["embedding_model_id"] is None
    assert isinstance(call_kwargs["steps"], list)
    assert mock_install.await_args.args == (bundle, "tenant-1", "u", "auth")


async def test_install_uses_provided_embedding_model():
    bundle = _make_bundle(name="research", has_knowledge=True)
    with patch.object(
        official_agent_service, "_load_bundle", return_value=bundle
    ), patch.object(
        official_agent_service, "_is_agent_installed", return_value=False
    ), patch.object(
        official_agent_service,
        "_missing_model_types",
        new_callable=AsyncMock,
        return_value=[],
    ), patch.object(
        official_agent_service,
        "_first_available_embedding_model_id",
        new_callable=AsyncMock,
    ) as mock_first, patch.object(
        official_agent_service, "_install_bundle", new_callable=AsyncMock
    ) as mock_install:
        results = await official_agent_service.install_official_agents(
            ["research"],
            tenant_id="tenant-1",
            user_id="u",
            authorization="auth",
            embedding_model_ids={"research": 9},
        )

    assert results[0].status == "installed"
    # user-selected embedding model is used and the default lookup is skipped
    assert mock_install.await_args.kwargs["embedding_model_id"] == 9
    mock_first.assert_not_awaited()


async def test_install_falls_back_to_default_embedding_model():
    bundle = _make_bundle(name="research", has_knowledge=True)
    with patch.object(
        official_agent_service, "_load_bundle", return_value=bundle
    ), patch.object(
        official_agent_service, "_is_agent_installed", return_value=False
    ), patch.object(
        official_agent_service,
        "_missing_model_types",
        new_callable=AsyncMock,
        return_value=[],
    ), patch.object(
        official_agent_service,
        "_first_available_embedding_model_id",
        new_callable=AsyncMock,
        return_value=7,
    ), patch.object(
        official_agent_service, "_install_bundle", new_callable=AsyncMock
    ) as mock_install:
        results = await official_agent_service.install_official_agents(
            ["research"], tenant_id="tenant-1", user_id="u", authorization="auth"
        )

    assert results[0].status == "installed"
    assert mock_install.await_args.kwargs["embedding_model_id"] == 7


async def test_install_creates_unique_copy_for_existing_agent():
    bundle = _make_bundle(name="research")
    with patch.object(
        official_agent_service, "_load_bundle", return_value=bundle
    ), patch.object(
        official_agent_service,
        "_missing_model_types",
        new_callable=AsyncMock,
        return_value=[],
    ), patch.object(
        official_agent_service,
        "check_agent_value_duplicate",
        return_value=True,
    ), patch.object(
        official_agent_service,
        "generate_unique_agent_value",
        return_value="research_agent copy",
    ), patch.object(
        official_agent_service, "_install_bundle", new_callable=AsyncMock
    ) as mock_install:
        results = await official_agent_service.install_official_agents(
            ["research"], tenant_id="tenant-1", user_id="u", authorization="auth"
        )

    assert results[0].status == "installed"
    mock_install.assert_awaited_once()
    assert mock_install.await_args.args[0].agent_info["1"].name == "research_agent copy"


def test_apply_install_options_renames_and_sets_model():
    bundle = _make_bundle(name="research")
    bundle.agent_info["2"] = _ExportAndImportAgentInfo(name="sub_agent")

    official_agent_service._apply_install_options(
        bundle,
        renames={"research_agent": "research_v2", "sub_agent": "sub_v2"},
        model_ids={"research": 7},
    )

    assert bundle.agent_info["1"].name == "research_v2"
    assert bundle.agent_info["2"].name == "sub_v2"
    # unified model: applied to every agent in the bundle
    assert bundle.agent_info["1"].model_ids == [7]
    assert bundle.agent_info["2"].model_ids == [7]


async def test_install_proceeds_when_root_renamed():
    bundle = _make_bundle(name="research")
    with patch.object(
        official_agent_service, "_load_bundle", return_value=bundle
    ), patch.object(
        official_agent_service,
        "_missing_model_types",
        new_callable=AsyncMock,
        return_value=[],
    ), patch.object(
        official_agent_service, "_install_bundle", new_callable=AsyncMock
    ) as mock_install:
        results = await official_agent_service.install_official_agents(
            ["research"],
            tenant_id="tenant-1",
            user_id="u",
            authorization="auth",
            renames={"research_agent": "research_v2"},
        )

    assert results[0].status == "installed"
    assert bundle.agent_info["1"].name == "research_v2"
    mock_install.assert_awaited_once()


async def test_install_needs_model_when_model_missing():
    bundle = _make_bundle(name="research", has_knowledge=True)
    with patch.object(
        official_agent_service, "_load_bundle", return_value=bundle
    ), patch.object(
        official_agent_service, "_is_agent_installed", return_value=False
    ), patch.object(
        official_agent_service,
        "_missing_model_types",
        new_callable=AsyncMock,
        return_value=["embedding"],
    ), patch.object(
        official_agent_service, "_install_bundle", new_callable=AsyncMock
    ) as mock_install:
        results = await official_agent_service.install_official_agents(
            ["research"], tenant_id="tenant-1", user_id="u", authorization="auth"
        )

    assert results[0].status == "needs_model"
    assert results[0].missing_models == ["embedding"]
    assert "embedding" in (results[0].message or "")
    mock_install.assert_not_awaited()


async def test_install_not_found_when_bundle_missing():
    with patch.object(
        official_agent_service, "_load_bundle", return_value=None
    ), patch.object(
        official_agent_service, "_install_bundle", new_callable=AsyncMock
    ) as mock_install:
        results = await official_agent_service.install_official_agents(
            ["ghost"], tenant_id="tenant-1", user_id="u", authorization="auth"
        )

    assert results[0].status == "not_found"
    assert "not found" in (results[0].message or "")
    mock_install.assert_not_awaited()


async def test_install_reports_failure_per_agent():
    bundle = _make_bundle(name="research")
    with patch.object(
        official_agent_service, "_load_bundle", return_value=bundle
    ), patch.object(
        official_agent_service, "_is_agent_installed", return_value=False
    ), patch.object(
        official_agent_service,
        "_missing_model_types",
        new_callable=AsyncMock,
        return_value=[],
    ), patch.object(
        official_agent_service,
        "_install_bundle",
        new_callable=AsyncMock,
        side_effect=RuntimeError("boom"),
    ):
        results = await official_agent_service.install_official_agents(
            ["research"], tenant_id="tenant-1", user_id="u", authorization="auth"
        )

    assert results[0].status == "failed"
    assert results[0].message == "boom"


# ---------------------------------------------------------------------------
# _install_bundle
# ---------------------------------------------------------------------------


async def test_install_bundle_with_skills():
    bundle = _make_bundle(name="research", skill_count=1)
    fake_tool = types.ModuleType("management.services.tool.configuration")
    fake_tool.update_tool_list = AsyncMock()
    fake_agent = types.ModuleType("management.services.agent.transfer")
    fake_agent.import_agent_impl = AsyncMock()
    fake_agent.import_agent_with_skills_impl = AsyncMock(return_value={1: 100})
    fake_agent._create_skills_for_install = AsyncMock(
        return_value={"skill-0": 7}
    )
    fake_agent._import_agent_with_skill_links = AsyncMock(return_value={1: 100})

    with patch.object(
        official_agent_service, "_install_mcp_servers", new_callable=AsyncMock
    ) as mock_mcp, patch.dict(
        sys.modules,
        {
            "management.services.tool.configuration": fake_tool,
            "management.services.agent.transfer": fake_agent,
        },
    ):
        result = await official_agent_service._install_bundle(
            bundle, "tenant-1", "u", "auth", language="en"
        )

    assert result == 100
    mock_mcp.assert_awaited_once_with(bundle, "tenant-1", "u")
    fake_tool.update_tool_list.assert_awaited_once_with(
        tenant_id="tenant-1", user_id="u"
    )
    fake_agent.import_agent_with_skills_impl.assert_awaited_once_with(
        bundle,
        bundle.skills,
        AuthenticatedIdentity("u", "tenant-1"),
        skill_resolutions=None,
        language="en",
    )
    fake_agent.import_agent_impl.assert_not_awaited()


async def test_install_bundle_without_skills():
    bundle = _make_bundle(name="research", skill_count=0)
    fake_tool = types.ModuleType("management.services.tool.configuration")
    fake_tool.update_tool_list = AsyncMock()
    fake_agent = types.ModuleType("management.services.agent.transfer")
    fake_agent.import_agent_impl = AsyncMock(return_value={1: 100})
    fake_agent.import_agent_with_skills_impl = AsyncMock()
    fake_agent._create_skills_for_install = AsyncMock()
    fake_agent._import_agent_with_skill_links = AsyncMock()

    with patch.object(
        official_agent_service, "_install_mcp_servers", new_callable=AsyncMock
    ), patch.dict(
        sys.modules,
        {
            "management.services.tool.configuration": fake_tool,
            "management.services.agent.transfer": fake_agent,
        },
    ):
        result = await official_agent_service._install_bundle(
            bundle, "tenant-1", "u", "auth"
        )

    assert result == 100
    fake_agent.import_agent_impl.assert_awaited_once_with(
        bundle, AuthenticatedIdentity("u", "tenant-1")
    )
    fake_agent._create_skills_for_install.assert_not_awaited()
    fake_agent._import_agent_with_skill_links.assert_not_awaited()


# ---------------------------------------------------------------------------
# _install_mcp_servers
# ---------------------------------------------------------------------------


async def test_install_mcp_servers_installs_missing_and_skips_installed():
    bundle = _make_bundle(name="research", mcp_count=2)
    fake_remote_db = types.ModuleType("management.db.mcp.remote")
    fake_remote_db.get_mcp_server_by_name_and_tenant = MagicMock(
        side_effect=["", "http://mcp-1"]
    )
    fake_mcp_svc = types.ModuleType("management.services.mcp.registration")
    fake_mcp_svc.add_mcp_service = AsyncMock()

    with patch.dict(
        sys.modules,
        {
            "management.db.mcp.remote": fake_remote_db,
            "management.services.mcp.registration": fake_mcp_svc,
        },
    ):
        await official_agent_service._install_mcp_servers(bundle, "tenant-1", "u")

    fake_mcp_svc.add_mcp_service.assert_awaited_once()
    kwargs = fake_mcp_svc.add_mcp_service.await_args.kwargs
    assert kwargs["name"] == "mcp-0"
    assert kwargs["server_url"] == "http://mcp-0"
    assert kwargs["tenant_id"] == "tenant-1"
    assert kwargs["skip_health_check"] is True


async def test_install_mcp_servers_raises_on_same_name_different_url():
    bundle = _make_bundle(name="research", mcp_count=1)
    fake_remote_db = types.ModuleType("management.db.mcp.remote")
    fake_remote_db.get_mcp_server_by_name_and_tenant = MagicMock(
        return_value="http://old-url"
    )
    fake_mcp_svc = types.ModuleType("management.services.mcp.registration")
    fake_mcp_svc.add_mcp_service = AsyncMock()

    with patch.dict(
        sys.modules,
        {
            "management.db.mcp.remote": fake_remote_db,
            "management.services.mcp.registration": fake_mcp_svc,
        },
    ):
        with pytest.raises(ValueError) as exc_info:
            await official_agent_service._install_mcp_servers(bundle, "tenant-1", "u")

    assert "mcp-0" in str(exc_info.value)
    assert "http://old-url" in str(exc_info.value)
    fake_mcp_svc.add_mcp_service.assert_not_awaited()


# ---------------------------------------------------------------------------
# _create_knowledge_bases


@pytest.fixture(autouse=True)
def seed_text_writer():
    module = types.ModuleType("management.services.knowledge_base.seed_documents")
    module.index_seed_texts = AsyncMock()
    module.get_seed_model_name = AsyncMock(return_value="repo/model")
    with patch.dict(sys.modules, {module.__name__: module}):
        yield module.index_seed_texts
# ---------------------------------------------------------------------------


async def test_create_knowledge_bases_creates_and_indexes(seed_text_writer):
    bundle = _make_bundle(name="research", has_knowledge=True)
    fake_kb_db = types.ModuleType("management.db.knowledge_base.repository")
    fake_kb_db.get_knowledge_record = MagicMock(return_value=None)
    fake_kb_db.update_knowledge_record = MagicMock()
    fake_vdb = types.ModuleType("management.services.knowledge_base.service")
    fake_vdb.ElasticSearchService = MagicMock()
    fake_vdb.ElasticSearchService.create_knowledge_base = AsyncMock(return_value={
        "id": "42-abc"
    })
    fake_vdb.ElasticSearchService.index_documents = MagicMock()
    fake_vdb.get_embedding_model_by_id = MagicMock(return_value=(MagicMock(), 5))
    fake_vdb.get_vector_db_core = MagicMock(return_value=MagicMock())
    fake_kb_common = types.ModuleType("management.services.knowledge_base.common")
    fake_kb_common.get_vector_db_core = fake_vdb.get_vector_db_core
    fake_kb_service = types.ModuleType("management.services.knowledge_base.service")
    fake_kb_service.ElasticSearchService = fake_vdb.ElasticSearchService
    fake_kb_service.create_knowledge_base = fake_vdb.ElasticSearchService.create_knowledge_base
    fake_model_resolver = types.ModuleType("management.services.model.resolver")
    fake_model_resolver.get_embedding_model_by_id = fake_vdb.get_embedding_model_by_id
    fake_group_db = types.ModuleType("management.db.identity.group")
    fake_group_db.query_groups_by_tenant = MagicMock(return_value={"groups": []})

    with patch.dict(
        sys.modules,
        {
            "management.db.knowledge_base.repository": fake_kb_db,
            "management.services.knowledge_base.common": fake_kb_common,
            "management.services.knowledge_base.service": fake_kb_service,
            "management.services.knowledge_base.creation": fake_kb_service,
            "management.services.model.resolver": fake_model_resolver,
            "management.db.identity.group": fake_group_db,
        },
    ):
        mapping = await official_agent_service._create_knowledge_bases(
            bundle, "tenant-1", "u", embedding_model_id=5, authorization="auth"
        )

    assert mapping == {"kb-1": "42-abc"}
    fake_vdb.ElasticSearchService.create_knowledge_base.assert_called_once_with(
        knowledge_name="KB",
        embedding_dim=None,
        actor=ServicePrincipal("u", "tenant-1"),
            embedding_model_id=5,
            ingroup_permission="READ_ONLY",
            group_ids=[],
        )
    fake_vdb.ElasticSearchService.index_documents.assert_not_called()
    seed_text_writer.assert_awaited_once()
    call = seed_text_writer.await_args
    assert call.args[0] == "42-abc"
    assert [(doc.content, doc.file_name) for doc in call.args[1]] == [("hi", "a.md")]
    assert call.args[2].user_id == "u" and call.args[2].tenant_id == "tenant-1"
    assert call.kwargs["embedding_model_name"] == "repo/model"



async def test_create_knowledge_bases_reuses_existing():
    bundle = _make_bundle(name="research", has_knowledge=True)
    fake_kb_db = types.ModuleType("management.db.knowledge_base.repository")
    fake_kb_db.get_knowledge_record = MagicMock(
        return_value={"knowledge_id": 9, "index_name": "42-abc"}
    )
    fake_kb_db.update_knowledge_record = MagicMock()
    fake_vdb = types.ModuleType("management.services.knowledge_base.service")
    fake_vdb.ElasticSearchService = MagicMock()
    fake_vdb.get_embedding_model_by_id = MagicMock(return_value=(MagicMock(), 5))
    fake_vdb.get_vector_db_core = MagicMock()
    fake_kb_common = types.ModuleType("management.services.knowledge_base.common")
    fake_kb_common.get_vector_db_core = fake_vdb.get_vector_db_core
    fake_kb_service = types.ModuleType("management.services.knowledge_base.service")
    fake_kb_service.ElasticSearchService = fake_vdb.ElasticSearchService
    fake_kb_service.create_knowledge_base = fake_vdb.ElasticSearchService.create_knowledge_base
    fake_model_resolver = types.ModuleType("management.services.model.resolver")
    fake_model_resolver.get_embedding_model_by_id = fake_vdb.get_embedding_model_by_id
    fake_group_db = types.ModuleType("management.db.identity.group")
    fake_group_db.query_groups_by_tenant = MagicMock(return_value={"groups": []})

    with patch.dict(
        sys.modules,
        {
            "management.db.knowledge_base.repository": fake_kb_db,
            "management.services.knowledge_base.common": fake_kb_common,
            "management.services.knowledge_base.service": fake_kb_service,
            "management.services.knowledge_base.creation": fake_kb_service,
            "management.services.model.resolver": fake_model_resolver,
            "management.db.identity.group": fake_group_db,
        },
    ):
        mapping = await official_agent_service._create_knowledge_bases(
            bundle, "tenant-1", "u", embedding_model_id=5, authorization="auth"
        )

    # Reused by display name ("KB" from the bundle), mapped to the existing index.
    assert mapping == {"kb-1": "42-abc"}
    fake_kb_db.get_knowledge_record.assert_called_once_with(
        {"knowledge_name": "KB", "tenant_id": "tenant-1"}
    )
    fake_vdb.ElasticSearchService.create_knowledge_base.assert_not_called()
    fake_vdb.ElasticSearchService.index_documents.assert_not_called()


@pytest.mark.parametrize(
    ("language", "base_name", "occupied_name", "expected_name", "name_changed"),
    [
        pytest.param("zh", "KB", "KB 副本", "KB 副本 2", False, id="zh"),
        pytest.param("en", "KB", "KB Copy", "KB Copy 2", False, id="en"),
        pytest.param("en", "A" * 96, None, "A" * 95 + " Copy", False, id="en-long-name"),
        pytest.param("en", "A" * 96, "A" * 95 + " Copy", "A" * 93 + " Copy 2", False, id="en-long-collision"),
        pytest.param("zh", "知" * 100, "知" * 97 + " 副本", "知" * 95 + " 副本 2", False, id="zh-long-collision"),
        pytest.param("en", "KB", None, None, True, id="name-conflict-changed"),
    ],
)
async def test_create_knowledge_bases_can_create_unique_copy(
    language, base_name, occupied_name, expected_name, name_changed
):
    bundle = _make_bundle(name="research", has_knowledge=True)
    bundle.knowledge_bases[0].display_name = base_name
    bundle.knowledge_bases[0].documents = []
    original = {"knowledge_id": 9, "index_name": "42-abc"}
    records = {base_name: original}
    if occupied_name is not None:
        records[occupied_name] = {"knowledge_id": 10, "index_name": "occupied"}
    fake_kb_db = types.ModuleType("management.db.knowledge_base.repository")
    fake_kb_db.get_knowledge_record = MagicMock(
        side_effect=lambda query: records.get(query["knowledge_name"])
    )
    if name_changed:
        fake_kb_db.get_knowledge_record.side_effect = [None, original]
    fake_kb_db.update_knowledge_record = MagicMock()
    fake_vdb = types.ModuleType("management.services.knowledge_base.service")
    fake_vdb.ElasticSearchService = MagicMock()
    fake_vdb.ElasticSearchService.create_knowledge_base = AsyncMock(return_value={
        "id": "43-def"
    })
    fake_vdb.get_embedding_model_by_id = MagicMock(return_value=(MagicMock(), 5))
    fake_vdb.get_vector_db_core = MagicMock(return_value=MagicMock())
    fake_kb_common = types.ModuleType("management.services.knowledge_base.common")
    fake_kb_common.get_vector_db_core = fake_vdb.get_vector_db_core
    fake_kb_service = types.ModuleType("management.services.knowledge_base.service")
    fake_kb_service.ElasticSearchService = fake_vdb.ElasticSearchService
    fake_kb_service.create_knowledge_base = fake_vdb.ElasticSearchService.create_knowledge_base
    fake_model_resolver = types.ModuleType("management.services.model.resolver")
    fake_model_resolver.get_embedding_model_by_id = fake_vdb.get_embedding_model_by_id
    fake_group_db = types.ModuleType("management.db.identity.group")
    fake_group_db.query_groups_by_tenant = MagicMock(return_value={"groups": []})

    with patch.dict(
        sys.modules,
        {
            "management.db.knowledge_base.repository": fake_kb_db,
            "management.services.knowledge_base.common": fake_kb_common,
            "management.services.knowledge_base.service": fake_kb_service,
            "management.services.knowledge_base.creation": fake_kb_service,
            "management.services.model.resolver": fake_model_resolver,
            "management.db.identity.group": fake_group_db,
        },
    ):
        create = official_agent_service._create_knowledge_bases(
            bundle,
            "tenant-1",
            "u",
            embedding_model_id=5,
            authorization="auth",
            knowledge_base_resolutions=[
                _KnowledgeBaseResolution(knowledge_name=base_name, action="create_new")
            ],
            language=language,
        )
        if name_changed:
            with pytest.raises(ValueError, match="Knowledge base name conflict changed"):
                await create
            fake_vdb.ElasticSearchService.create_knowledge_base.assert_not_called()
            return
        mapping = await create

    assert mapping == {"kb-1": "43-def"}
    assert fake_vdb.ElasticSearchService.create_knowledge_base.call_args.kwargs[
        "knowledge_name"
    ] == expected_name


# ---------------------------------------------------------------------------
# _remap_kb_refs
# ---------------------------------------------------------------------------


def test_remap_kb_refs_rewrites_index_names():
    agent_info = {
        "1": {
            "name": "a",
            "tools": [
                {
                    "class_name": "KnowledgeBaseSearchTool",
                    "name": "kb",
                    "params": {"index_names": ["industry-kb", "other"]},
                    "source": "local",
                }
            ],
        }
    }
    bundle = _OfficialAgentBundle.model_validate(
        {"name": "x", "agent_id": 1, "agent_info": agent_info}
    )
    official_agent_service._remap_kb_refs(bundle, {"industry-kb": "42-abc"})

    tool = bundle.agent_info["1"].tools[0]
    assert tool.params["index_names"] == ["42-abc", "other"]


def test_remap_kb_refs_ignores_non_kb_tools():
    agent_info = {
        "1": {
            "name": "a",
            "tools": [
                {
                    "class_name": "WebSearchTool",
                    "name": "web",
                    "params": {"query": "x"},
                    "source": "local",
                }
            ],
        }
    }
    bundle = _OfficialAgentBundle.model_validate(
        {"name": "x", "agent_id": 1, "agent_info": agent_info}
    )
    official_agent_service._remap_kb_refs(bundle, {"industry-kb": "42-abc"})

    tool = bundle.agent_info["1"].tools[0]
    assert tool.params == {"query": "x"}


# ---------------------------------------------------------------------------
# _install_bundle with knowledge bases
# ---------------------------------------------------------------------------


async def test_install_bundle_creates_kb_and_remaps_refs():
    bundle = _make_bundle(name="research", has_knowledge=True)
    bundle.agent_info["1"].tools = [
        _ToolConfig(
            class_name="KnowledgeBaseSearchTool",
            name="kb",
            params={"index_names": ["kb-1"]},
        )
    ]
    fake_tool = types.ModuleType("management.services.tool.configuration")
    fake_tool.update_tool_list = AsyncMock()
    fake_agent = types.ModuleType("management.services.agent.transfer")
    fake_agent.import_agent_impl = AsyncMock()
    fake_agent.import_agent_with_skills_impl = AsyncMock()
    fake_agent.import_agent_with_skills_impl = AsyncMock()
    fake_agent._create_skills_for_install = AsyncMock()
    fake_agent._import_agent_with_skill_links = AsyncMock()

    with patch.object(
        official_agent_service, "_install_mcp_servers", new_callable=AsyncMock
    ), patch.object(
        official_agent_service,
        "_create_knowledge_bases",
        new_callable=AsyncMock,
        return_value={"kb-1": "42-abc"},
    ) as mock_kb, patch.dict(
        sys.modules,
        {
            "management.services.tool.configuration": fake_tool,
            "management.services.agent.transfer": fake_agent,
        },
    ):
        await official_agent_service._install_bundle(
            bundle, "tenant-1", "u", "auth", embedding_model_id=5, language="en"
        )

    mock_kb.assert_awaited_once_with(
        bundle,
        "tenant-1",
        "u",
        5,
        authorization="auth",
        knowledge_base_resolutions=None,
        language="en",
    )
    # tool references were remapped to the tenant-generated index name
    assert bundle.agent_info["1"].tools[0].params["index_names"] == ["42-abc"]
    fake_agent.import_agent_impl.assert_awaited_once_with(
        bundle, AuthenticatedIdentity("u", "tenant-1")
    )


async def test_install_bundle_derives_embedding_model_when_not_given():
    bundle = _make_bundle(name="research", has_knowledge=True)
    fake_tool = types.ModuleType("management.services.tool.configuration")
    fake_tool.update_tool_list = AsyncMock()
    fake_agent = types.ModuleType("management.services.agent.transfer")
    fake_agent.import_agent_impl = AsyncMock()
    fake_agent.import_agent_with_skills_impl = AsyncMock()
    fake_agent._create_skills_for_install = AsyncMock()
    fake_agent._import_agent_with_skill_links = AsyncMock()

    with patch.object(
        official_agent_service, "_install_mcp_servers", new_callable=AsyncMock
    ), patch.object(
        official_agent_service,
        "_first_available_embedding_model_id",
        new_callable=AsyncMock,
        return_value=7,
    ), patch.object(
        official_agent_service,
        "_create_knowledge_bases",
        new_callable=AsyncMock,
        return_value={"kb-1": "42-abc"},
    ) as mock_kb, patch.dict(
        sys.modules,
        {
            "management.services.tool.configuration": fake_tool,
            "management.services.agent.transfer": fake_agent,
        },
    ):
        await official_agent_service._install_bundle(bundle, "tenant-1", "u", "auth")

    mock_kb.assert_awaited_once_with(
        bundle,
        "tenant-1",
        "u",
        7,
        authorization="auth",
        knowledge_base_resolutions=None,
        language="zh",
    )


async def test_install_bundle_raises_when_embedding_missing():
    bundle = _make_bundle(name="research", has_knowledge=True)
    fake_tool = types.ModuleType("management.services.tool.configuration")
    fake_tool.update_tool_list = AsyncMock()
    fake_agent = types.ModuleType("management.services.agent.transfer")
    fake_agent.import_agent_impl = AsyncMock()
    fake_agent.import_agent_with_skills_impl = AsyncMock()
    fake_agent._create_skills_for_install = AsyncMock()
    fake_agent._import_agent_with_skill_links = AsyncMock()

    with patch.object(
        official_agent_service, "_install_mcp_servers", new_callable=AsyncMock
    ), patch.object(
        official_agent_service,
        "_first_available_embedding_model_id",
        new_callable=AsyncMock,
        return_value=None,
    ), patch.dict(
        sys.modules,
        {
            "management.services.tool.configuration": fake_tool,
            "management.services.agent.transfer": fake_agent,
        },
    ):
        with pytest.raises(ValueError):
            await official_agent_service._install_bundle(
                bundle, "tenant-1", "u", "auth"
            )


# ---------------------------------------------------------------------------
# Dual-layout bundle loading (single-file JSON + ZIP-style directory)
# ---------------------------------------------------------------------------


def _write_dir_bundle(tmp_path, name, *, skill_names=(), kb_logical=None, kb_docs=()):
    """Create a ZIP-style directory bundle: agent.json + skills/ + kb/."""
    agent_info = {
        "1": {
            "name": f"{name}_agent",
            "display_name": f"Display {name}",
            "tools": [],
        }
    }
    if skill_names:
        agent_info["1"]["skill_names"] = list(skill_names)
    data = {
        "agent_id": 1,
        "agent_info": agent_info,
        "mcp_info": [],
        "knowledge_bases": [],
    }
    if kb_logical:
        data["knowledge_bases"].append(
            {"logical_index_name": kb_logical, "display_name": "KB"}
        )
    bundle_dir = tmp_path / name
    bundle_dir.mkdir()
    (bundle_dir / "agent.json").write_text(json.dumps(data), encoding="utf-8")
    if skill_names:
        (bundle_dir / "skills").mkdir()
        for s in skill_names:
            (bundle_dir / "skills" / f"{s}.zip").write_bytes(b"PK\x03\x04fake")
    if kb_logical and kb_docs:
        kb_path = bundle_dir / "kb" / kb_logical
        kb_path.mkdir(parents=True)
        for doc_name in kb_docs:
            (kb_path / doc_name).write_text(f"content of {doc_name}", encoding="utf-8")


def test_list_bundle_files_recognizes_directory_and_single(tmp_path):
    (tmp_path / "single.json").write_text("{}", encoding="utf-8")
    _write_dir_bundle(tmp_path, "foldered")

    with patch.object(
        official_agent_service, "OFFICIAL_AGENTS_PATH", str(tmp_path)
    ):
        assert official_agent_service._list_bundle_files() == ["foldered", "single"]


def test_load_bundle_directory_layout_attaches_skills_and_kb_docs(tmp_path):
    _write_dir_bundle(
        tmp_path,
        "foldered",
        skill_names=("skill-a",),
        kb_logical="industry-kb",
        kb_docs=("overview.md",),
    )

    with patch.object(
        official_agent_service, "OFFICIAL_AGENTS_PATH", str(tmp_path)
    ):
        bundle = official_agent_service._load_bundle("foldered")

    assert bundle is not None
    assert bundle.name == "foldered"
    assert bundle.display_name == "Display foldered"
    assert bundle.icon == "🤖"
    assert bundle.version_label == "V1"
    assert len(bundle.skills or []) == 1
    skill = bundle.skills[0]
    assert skill.skill_name == "skill-a"
    assert skill.skill_zip_base64 == "UEsDBGZha2U="  # base64(b"PK\x03\x04fake")
    assert len(bundle.knowledge_bases) == 1
    assert bundle.knowledge_bases[0].documents[0].file_name == "overview.md"
    assert bundle.knowledge_bases[0].documents[0].content == "content of overview.md"


def test_load_bundle_single_file_still_works(tmp_path):
    (tmp_path / "single.json").write_text(
        json.dumps(_bundle_dict("single")), encoding="utf-8"
    )

    with patch.object(
        official_agent_service, "OFFICIAL_AGENTS_PATH", str(tmp_path)
    ):
        bundle = official_agent_service._load_bundle("single")

    assert bundle is not None
    assert bundle.name == "single"
    assert bundle.display_name == "Display single"


def test_load_bundle_missing_returns_none(tmp_path):
    with patch.object(
        official_agent_service, "OFFICIAL_AGENTS_PATH", str(tmp_path)
    ):
        assert official_agent_service._load_bundle("ghost") is None


def test_attach_kb_docs_distinguishes_text_and_binary(tmp_path):
    # 目录布局：kb/industry-kb/ 里同时放 .md（文本）和 .docx（二进制）
    _write_dir_bundle(tmp_path, "foldered", kb_logical="industry-kb", kb_docs=("a.md",))
    kb_path = tmp_path / "foldered" / "kb" / "industry-kb"
    (kb_path / "b.docx").write_bytes(b"%PDF-1.4 fake")
    (kb_path / "nested").mkdir()

    with patch.object(
        official_agent_service, "OFFICIAL_AGENTS_PATH", str(tmp_path)
    ):
        bundle = official_agent_service._load_bundle("foldered")

    docs = bundle.knowledge_bases[0].documents
    by_name = {doc.file_name: doc for doc in docs}
    assert by_name["a.md"].content == "content of a.md"
    assert by_name["a.md"].file_path is None
    assert by_name["b.docx"].content is None
    assert by_name["b.docx"].file_path == str(kb_path / "b.docx")


async def test_create_knowledge_bases_uploads_binary_docs(tmp_path):
    bundle = _make_bundle(name="research", has_knowledge=True)
    binary_file = tmp_path / "a.docx"
    binary_file.write_bytes(b"%PDF-1.4 fake")
    bundle.knowledge_bases[0].documents = [
        _KnowledgeBaseSeedDoc(file_name="a.docx", file_path=str(binary_file))
    ]
    fake_kb_db = types.ModuleType("management.db.knowledge_base.repository")
    fake_kb_db.get_knowledge_record = MagicMock(return_value=None)
    fake_kb_db.update_knowledge_record = MagicMock()
    fake_vdb = types.ModuleType("management.services.knowledge_base.service")
    fake_vdb.ElasticSearchService = MagicMock()
    fake_vdb.ElasticSearchService.create_knowledge_base = AsyncMock(return_value={
        "id": "42-abc"
    })
    fake_vdb.get_embedding_model_by_id = MagicMock(return_value=(MagicMock(), 5))
    fake_vdb.get_vector_db_core = MagicMock()
    fake_kb_common = types.ModuleType("management.services.knowledge_base.common")
    fake_kb_common.get_vector_db_core = fake_vdb.get_vector_db_core
    fake_kb_service = types.ModuleType("management.services.knowledge_base.service")
    fake_kb_service.ElasticSearchService = fake_vdb.ElasticSearchService
    fake_kb_service.create_knowledge_base = fake_vdb.ElasticSearchService.create_knowledge_base
    fake_model_resolver = types.ModuleType("management.services.model.resolver")
    fake_model_resolver.get_embedding_model_by_id = fake_vdb.get_embedding_model_by_id
    fake_group_db = types.ModuleType("management.db.identity.group")
    fake_group_db.query_groups_by_tenant = MagicMock(return_value={"groups": []})
    fake_file_svc = types.ModuleType("management.services.file.service")
    fake_file_svc.upload_files_impl = AsyncMock(
        return_value=([], ["minio/a.docx"], ["a.docx"])
    )
    fake_utils = types.ModuleType("management.services.knowledge_base.ingestion.admission")
    fake_utils.submit_knowledge_files = AsyncMock()

    with patch.dict(
        sys.modules,
        {
            "contracts.agent.requests": consts_model,
            "management.db.knowledge_base.repository": fake_kb_db,
            "management.services.knowledge_base.common": fake_kb_common,
            "management.services.knowledge_base.service": fake_kb_service,
            "management.services.knowledge_base.creation": fake_kb_service,
            "management.services.model.resolver": fake_model_resolver,
            "management.db.identity.group": fake_group_db,
            "management.services.file.service": fake_file_svc,
            "management.services.knowledge_base.ingestion.admission": fake_utils,
        },
    ):
        mapping = await official_agent_service._create_knowledge_bases(
            bundle, "tenant-1", "u", embedding_model_id=5, authorization="auth"
        )

    assert mapping == {"kb-1": "42-abc"}
    fake_vdb.ElasticSearchService.create_knowledge_base.assert_called_once()
    # no text docs -> the text embedding path is not used
    fake_vdb.ElasticSearchService.index_documents.assert_not_called()

    fake_file_svc.upload_files_impl.assert_awaited_once()
    upload_kwargs = fake_file_svc.upload_files_impl.await_args.kwargs
    assert upload_kwargs["destination"] == "minio"
    assert upload_kwargs["index_name"] == "42-abc"
    assert upload_kwargs["user_id"] == "u"
    assert upload_kwargs["uploader_tenant_id"] == "tenant-1"

    fake_utils.submit_knowledge_files.assert_awaited_once()
    files, index_name, actor = fake_utils.submit_knowledge_files.await_args.args
    assert files == [{"path_or_url": "minio/a.docx", "filename": "a.docx", "file_id": None}]
    assert index_name == "42-abc"
    assert actor.user_id == "u" and actor.tenant_id == "tenant-1"
    assert "authorization" not in fake_utils.submit_knowledge_files.await_args.kwargs


async def test_install_bundle_records_steps():
    bundle = _make_bundle(name="research", skill_count=0)
    fake_tool = types.ModuleType("management.services.tool.configuration")
    fake_tool.update_tool_list = AsyncMock()
    fake_agent = types.ModuleType("management.services.agent.transfer")
    fake_agent.import_agent_impl = AsyncMock(return_value={1: 100})
    fake_agent.import_agent_with_skills_impl = AsyncMock()
    fake_agent._create_skills_for_install = AsyncMock()
    fake_agent._import_agent_with_skill_links = AsyncMock()
    steps = []

    with patch.object(
        official_agent_service, "_install_mcp_servers", new_callable=AsyncMock
    ), patch.dict(
        sys.modules,
        {
            "management.services.tool.configuration": fake_tool,
            "management.services.agent.transfer": fake_agent,
        },
    ):
        await official_agent_service._install_bundle(
            bundle, "tenant-1", "u", "auth", steps=steps
        )

    assert [(s.name, s.status) for s in steps] == [
        ("mcp", "ok"),
        ("agent", "ok"),
    ]


async def test_install_bundle_records_skill_step():
    bundle = _make_bundle(name="research", skill_count=1)
    fake_tool = types.ModuleType("management.services.tool.configuration")
    fake_tool.update_tool_list = AsyncMock()
    fake_agent = types.ModuleType("management.services.agent.transfer")
    fake_agent.import_agent_impl = AsyncMock()
    fake_agent.import_agent_with_skills_impl = AsyncMock()
    fake_agent._create_skills_for_install = AsyncMock(
        return_value={"skill-0": 7}
    )
    fake_agent._import_agent_with_skill_links = AsyncMock(return_value={1: 100})
    steps = []

    with patch.object(
        official_agent_service, "_install_mcp_servers", new_callable=AsyncMock
    ), patch.dict(
        sys.modules,
        {
            "management.services.tool.configuration": fake_tool,
            "management.services.agent.transfer": fake_agent,
        },
    ):
        await official_agent_service._install_bundle(
            bundle, "tenant-1", "u", "auth", steps=steps
        )

    assert [(s.name, s.status) for s in steps] == [("mcp", "ok"), ("agent", "ok")]


async def test_install_bundle_records_failed_step():
    bundle = _make_bundle(name="research")
    fake_tool = types.ModuleType("management.services.tool.configuration")
    fake_tool.update_tool_list = AsyncMock(side_effect=RuntimeError("boom"))
    fake_agent = types.ModuleType("management.services.agent.transfer")
    fake_agent.import_agent_impl = AsyncMock()
    fake_agent.import_agent_with_skills_impl = AsyncMock()
    fake_agent._create_skills_for_install = AsyncMock()
    fake_agent._import_agent_with_skill_links = AsyncMock()
    steps = []

    with patch.object(
        official_agent_service, "_install_mcp_servers", new_callable=AsyncMock
    ), patch.dict(
        sys.modules,
        {
            "management.services.tool.configuration": fake_tool,
            "management.services.agent.transfer": fake_agent,
        },
    ):
        with pytest.raises(RuntimeError):
            await official_agent_service._install_bundle(
                bundle, "tenant-1", "u", "auth", steps=steps
            )

    assert [(s.name, s.status) for s in steps] == [("mcp", "failed")]
    assert steps[0].message == "boom"


# ---------------------------------------------------------------------------
# Additional filesystem and partial-install branches
# ---------------------------------------------------------------------------


def test_list_bundle_files_handles_json_zip_and_walk_errors(tmp_path):
    with patch.object(official_agent_service, "OFFICIAL_AGENTS_PATH", str(tmp_path)):
        with patch.object(
            official_agent_service.os,
            "walk",
            return_value=[
                (
                    str(tmp_path / "profile"),
                    [".hidden", "nested"],
                    ["agent.json", "single.JSON", "archive.ZIP"],
                ),
                (str(tmp_path / "profile" / "nested"), [], ["agent.json"]),
            ],
        ):
            assert official_agent_service._list_bundle_files() == [
                "profile",
                "profile/archive",
                "profile/nested",
                "profile/single",
            ]

        with patch.object(official_agent_service.os, "walk", side_effect=OSError("denied")):
            assert official_agent_service._list_bundle_files() == []


def test_list_bundle_files_returns_empty_when_path_is_missing(tmp_path):
    with patch.object(
        official_agent_service, "OFFICIAL_AGENTS_PATH", str(tmp_path / "missing")
    ):
        assert official_agent_service._list_bundle_files() == []


def test_attach_skills_from_dir_skips_missing_declared_skill(tmp_path):
    bundle = _make_bundle(name="research")
    bundle.agent_info["1"].skill_names = ["present", "missing"]
    skills_dir = tmp_path / "skills"
    skills_dir.mkdir()
    (skills_dir / "present.zip").write_bytes(b"skill")

    official_agent_service._attach_skills_from_dir(bundle, str(tmp_path))

    assert [skill.skill_name for skill in bundle.skills] == ["present"]


def test_attach_kb_docs_returns_when_kb_directory_is_missing(tmp_path):
    bundle = _make_bundle(name="research", has_knowledge=True)
    bundle.knowledge_bases[0].documents = []
    official_agent_service._attach_kb_docs_from_dir(bundle, str(tmp_path))
    assert bundle.knowledge_bases[0].documents == []


def test_attach_kb_docs_skips_missing_logical_directory(tmp_path):
    bundle = _make_bundle(name="research", has_knowledge=True)
    bundle.knowledge_bases[0].documents = []
    (tmp_path / "kb").mkdir()
    official_agent_service._attach_kb_docs_from_dir(bundle, str(tmp_path))
    assert bundle.knowledge_bases[0].documents == []


def test_attach_kb_docs_handles_directory_read_error(tmp_path):
    bundle = _make_bundle(name="research", has_knowledge=True)
    bundle.knowledge_bases[0].documents = []
    logical_dir = tmp_path / "kb" / "kb-1"
    logical_dir.mkdir(parents=True)
    with patch.object(official_agent_service.os, "listdir", side_effect=OSError("denied")):
        official_agent_service._attach_kb_docs_from_dir(bundle, str(tmp_path))
    assert bundle.knowledge_bases[0].documents == []


@pytest.mark.parametrize("name", ["", ".", "..", "../escape", "profile\\escape", "/absolute"])
def test_load_bundle_rejects_unsafe_names(tmp_path, name):
    with patch.object(official_agent_service, "OFFICIAL_AGENTS_PATH", str(tmp_path)):
        assert official_agent_service._load_bundle(name) is None


def test_load_bundle_finds_nested_directory_bundle(tmp_path):
    bundle_dir = tmp_path / "general" / "assistant"
    bundle_dir.mkdir(parents=True)
    (bundle_dir / "agent.json").write_text(
        json.dumps(_bundle_dict("assistant")), encoding="utf-8"
    )
    with patch.object(official_agent_service, "OFFICIAL_AGENTS_PATH", str(tmp_path)):
        bundle = official_agent_service._load_bundle("assistant")
    assert bundle is not None
    assert bundle.name == "assistant"


def test_load_bundle_skips_invalid_directory_bundle(tmp_path):
    bundle_dir = tmp_path / "assistant"
    bundle_dir.mkdir()
    (bundle_dir / "agent.json").write_text("{}", encoding="utf-8")
    with patch.object(official_agent_service, "OFFICIAL_AGENTS_PATH", str(tmp_path)):
        assert official_agent_service._load_bundle("assistant") is None


def test_load_bundle_finds_nested_single_json_bundle(tmp_path):
    nested = tmp_path / "general"
    nested.mkdir()
    (nested / "assistant.json").write_text(
        json.dumps(_bundle_dict("assistant")), encoding="utf-8"
    )
    with patch.object(official_agent_service, "OFFICIAL_AGENTS_PATH", str(tmp_path)):
        bundle = official_agent_service._load_bundle("assistant")
    assert bundle is not None
    assert bundle.name == "assistant"


def test_load_bundle_loads_nested_zip_bundle(tmp_path):
    nested = tmp_path / "general"
    nested.mkdir()
    with zipfile.ZipFile(nested / "assistant.zip", "w") as archive:
        archive.writestr("agent.json", json.dumps(_bundle_dict("assistant")))
        archive.writestr("empty-directory/", "")
    with patch.object(official_agent_service, "OFFICIAL_AGENTS_PATH", str(tmp_path)):
        bundle = official_agent_service._load_bundle("assistant")
    assert bundle is not None
    assert bundle.name == "assistant"


def test_load_bundle_rejects_zip_path_traversal(tmp_path):
    with zipfile.ZipFile(tmp_path / "assistant.zip", "w") as archive:
        archive.writestr("../agent.json", json.dumps(_bundle_dict("assistant")))
    with patch.object(official_agent_service, "OFFICIAL_AGENTS_PATH", str(tmp_path)):
        assert official_agent_service._load_bundle("assistant") is None


def test_load_bundle_skips_invalid_zip_bundle(tmp_path):
    (tmp_path / "assistant.zip").write_bytes(b"not-a-zip")
    with patch.object(official_agent_service, "OFFICIAL_AGENTS_PATH", str(tmp_path)):
        assert official_agent_service._load_bundle("assistant") is None


def test_find_installed_agent_id_handles_missing_or_blank_root_agent():
    bundle = _make_bundle(name="research")
    bundle.agent_info = {}
    assert official_agent_service._find_installed_agent_id(bundle, "tenant-1") is False

    bundle.agent_info = {"1": _ExportAndImportAgentInfo(name="")}
    assert official_agent_service._find_installed_agent_id(bundle, "tenant-1") is False


def test_find_installed_agent_id_matches_current_user_only():
    bundle = _make_bundle(name="research")
    fake = types.ModuleType("management.db.agent.repository")
    fake.query_all_agent_info_by_tenant_id = MagicMock(
        return_value=[
            {"name": "research_agent", "created_by": "other", "agent_id": 1},
            {"name": "research_agent", "created_by": "u", "agent_id": 9},
        ]
    )
    with patch.dict(sys.modules, {"management.db.agent.repository": fake}):
        assert official_agent_service._find_installed_agent_id(bundle, "tenant-1", "u") == 9


def test_find_installed_agent_id_returns_none_when_current_user_has_no_match():
    bundle = _make_bundle(name="research")
    fake = types.ModuleType("management.db.agent.repository")
    fake.query_all_agent_info_by_tenant_id = MagicMock(
        return_value=[{"name": "research_agent", "created_by": "other", "agent_id": 1}]
    )
    with patch.dict(sys.modules, {"management.db.agent.repository": fake}):
        assert official_agent_service._find_installed_agent_id(bundle, "tenant-1", "u") is None


def test_kb_needs_rerank_ignores_non_kb_and_disabled_rerank_tools():
    bundle = _make_bundle(name="research")
    bundle.agent_info["1"].tools = [
        _ToolConfig(class_name="WebSearchTool", params={"rerank": True}),
        _ToolConfig(class_name="KnowledgeBaseSearchTool", params={"rerank": False}),
    ]
    assert official_agent_service._kb_needs_rerank(bundle) is False


async def test_index_binary_docs_skips_processing_when_upload_returns_no_path(tmp_path):
    binary_file = tmp_path / "guide.pdf"
    binary_file.write_bytes(b"pdf")
    fake_file_svc = types.ModuleType("management.services.file.service")
    fake_file_svc.upload_files_impl = AsyncMock(return_value=([], [], []))
    fake_utils = types.ModuleType("management.services.knowledge_base.ingestion.admission")
    fake_utils.submit_knowledge_files = AsyncMock()
    doc = _KnowledgeBaseSeedDoc(file_name="guide.pdf", file_path=str(binary_file))

    with patch.dict(
        sys.modules,
        {
            "management.services.file.service": fake_file_svc,
            "management.services.knowledge_base.ingestion.admission": fake_utils,
        },
    ):
        await official_agent_service._index_binary_docs(
            "index-1",
            [doc],
            tenant_id="tenant-1",
            user_id="u",
        )

    fake_file_svc.upload_files_impl.assert_awaited_once()
    fake_utils.submit_knowledge_files.assert_not_awaited()


def test_update_existing_agent_kb_refs_updates_matching_tool_instance():
    bundle = _make_bundle(name="research")
    bundle.agent_info["1"].tools = [
        _ToolConfig(
            class_name="KnowledgeBaseSearchTool",
            params={"index_names": ["kb-1"]},
        )
    ]
    fake_tool_db = types.ModuleType("management.db.tool.repository")
    fake_tool_db.query_all_tools = MagicMock(
        return_value=[{"tool_id": 8, "class_name": "KnowledgeBaseSearchTool", "source": "local"}]
    )
    fake_tool_db.query_tool_instances_by_agent_id = MagicMock(
        return_value=[
            {"tool_id": 8, "enabled": False},
            {"tool_id": 9, "enabled": True},
        ]
    )
    fake_tool_db.create_or_update_tool_by_tool_info = MagicMock()

    with patch.dict(sys.modules, {"management.db.tool.repository": fake_tool_db}):
        official_agent_service._update_existing_agent_kb_refs(bundle, 42, "tenant-1", "u")

    fake_tool_db.create_or_update_tool_by_tool_info.assert_called_once()
    request = fake_tool_db.create_or_update_tool_by_tool_info.call_args.args[0]
    assert request.tool_id == 8
    assert request.agent_id == 42
    assert request.enabled is False
    assert request.params == {"index_names": ["kb-1"]}


def test_update_existing_agent_kb_refs_returns_without_kb_tools():
    bundle = _make_bundle(name="research")
    fake_tool_db = types.ModuleType("management.db.tool.repository")
    fake_tool_db.query_all_tools = MagicMock()
    fake_tool_db.query_tool_instances_by_agent_id = MagicMock()
    fake_tool_db.create_or_update_tool_by_tool_info = MagicMock()
    with patch.dict(sys.modules, {"management.db.tool.repository": fake_tool_db}):
        official_agent_service._update_existing_agent_kb_refs(bundle, 42, "tenant-1", "u")
    fake_tool_db.query_all_tools.assert_not_called()


async def test_install_bundle_reuses_existing_agent_after_kb_repair():
    bundle = _make_bundle(name="research", has_knowledge=True)
    fake_tool = types.ModuleType("management.services.tool.configuration")
    fake_tool.update_tool_list = AsyncMock()
    fake_agent = types.ModuleType("management.services.agent.transfer")
    fake_agent.import_agent_impl = AsyncMock()
    fake_agent.import_agent_with_skills_impl = AsyncMock()
    steps = []

    with patch.object(official_agent_service, "_install_mcp_servers", new_callable=AsyncMock):
        with patch.object(
            official_agent_service,
            "_create_knowledge_bases",
            new_callable=AsyncMock,
            return_value={"kb-1": "tenant-index"},
        ):
            with patch.object(
                official_agent_service, "_update_existing_agent_kb_refs"
            ) as repair:
                with patch.dict(
                    sys.modules,
                    {
                        "management.services.tool.configuration": fake_tool,
                        "management.services.agent.transfer": fake_agent,
                    },
                ):
                    result = await official_agent_service._install_bundle(
                        bundle,
                        "tenant-1",
                        "u",
                        "auth",
                        embedding_model_id=5,
                        steps=steps,
                        existing_agent_id=42,
                    )

    assert result == 42
    repair.assert_called_once_with(bundle, 42, "tenant-1", "u")
    assert [(step.name, step.status) for step in steps] == [
        ("mcp", "ok"),
        ("knowledge_base", "ok"),
        ("agent", "ok"),
    ]
    assert steps[-1].message == "agent already exists; dependencies ensured"
