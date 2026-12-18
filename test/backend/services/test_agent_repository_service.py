# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Unit tests for agent marketplace repository service."""

from test.common.contract_stubs import install_business_contract_stubs
from test.backend.management.import_patching import patch_import_context, patch_import_object_context, set_import_attribute

import asyncio
import sys
import types
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, call, patch
from enum import Enum
from pydantic import BaseModel

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

# Mock DB layer before importing the service under test.
# sqlalchemy must look like a package so submodule imports (e.g. sqlalchemy.orm) succeed.
_sqlalchemy_mock = types.ModuleType("sqlalchemy")
_sqlalchemy_mock.__path__ = []
sys.modules.setdefault("sqlalchemy", _sqlalchemy_mock)
sys.modules.setdefault("sqlalchemy.orm", MagicMock())
sys.modules.setdefault("sqlalchemy.dialects", MagicMock())
sys.modules.setdefault("sqlalchemy.dialects.postgresql", MagicMock())
sys.modules.setdefault("infrastructure.rdb.model_bindings", MagicMock())

_agent_repo_db_mock = MagicMock()
_agent_repo_db_mock.get_agent_repository_by_id = MagicMock()
_agent_repo_db_mock.get_agent_repository_by_agent_id = MagicMock()
_agent_repo_db_mock.insert_agent_repository_record = MagicMock()
_agent_repo_db_mock.update_agent_repository_by_id = MagicMock()
_agent_repo_db_mock.update_agent_repository_status_by_id = MagicMock()
_agent_repo_db_mock.reset_agent_repository_status = MagicMock()
_agent_repo_db_mock.increment_agent_repository_downloads = MagicMock(return_value=1)
_agent_repo_db_mock.sum_agent_repository_downloads_by_agent_ids = MagicMock(return_value={})
_agent_repo_db_mock.fetch_draft_agent_mine_metadata = MagicMock(return_value={})
_agent_repo_db_mock.list_agent_repository_by_agent_ids = MagicMock(return_value=[])
sys.modules["management.db.agent.catalog"] = _agent_repo_db_mock

_user_tenant_db_mock = MagicMock()
_user_tenant_db_mock.get_user_tenant_by_user_id = MagicMock()
sys.modules["management.db.identity.user_tenant"] = _user_tenant_db_mock
sys.modules.setdefault(
    "management.db.identity.user_identity",
    MagicMock(get_repository_agent_identity_ids=MagicMock(return_value={})),
)

_agent_db_mock = MagicMock()
_agent_db_mock.search_agent_info_by_agent_id = MagicMock()
_agent_db_mock.batch_get_agent_version_main_flags = MagicMock(return_value={})
sys.modules["management.db.agent.repository"] = _agent_db_mock

_agent_version_db_mock = MagicMock()
_agent_version_db_mock.search_version_by_version_no = MagicMock()
sys.modules["management.db.agent.version"] = _agent_version_db_mock

_tag_management_db_mock = MagicMock()
sys.modules["management.db.tag.repository"] = _tag_management_db_mock

# Additional DB mocks required because agent_repository_service imports
# repository_import_precheck → skill_service, which depends on these modules.
sys.modules.setdefault("management.db.skill.repository", MagicMock())
sys.modules.setdefault("management.db.identity.group", MagicMock())
sys.modules.setdefault("infrastructure.rdb.client", MagicMock())
sys.modules.setdefault("infrastructure.rdb.membership", MagicMock())
sys.modules.setdefault("infrastructure.rdb.agent_snapshot_records", MagicMock())
sys.modules.setdefault("management.db.knowledge_base.repository", MagicMock())
sys.modules.setdefault("infrastructure.rdb.model_records", MagicMock())
sys.modules.setdefault("management.db.mcp.remote", MagicMock())
sys.modules.setdefault("management.db.tool.repository", MagicMock())
sys.modules.setdefault("management.services.model.adapter", MagicMock())
sys.modules.setdefault("management.services.configuration.tenant.settings", MagicMock())


class _SkillZipEntryMock:
    def __init__(self, skill_name: str, skill_zip_base64: str):
        self.skill_name = skill_name
        self.skill_zip_base64 = skill_zip_base64


class _AgentRepositorySnapshotMock:
    def __init__(self, **kwargs):
        self._data = kwargs
        for key, value in kwargs.items():
            setattr(self, key, value)

    @classmethod
    def model_validate(cls, data):
        instance = cls(**data)
        if not hasattr(instance, "skills"):
            instance.skills = data.get("skills")
        return instance

    def model_dump(self):
        data = dict(self._data)
        skills = data.get("skills")
        if skills:
            data["skills"] = [
                {
                    "skill_name": entry.skill_name,
                    "skill_zip_base64": entry.skill_zip_base64,
                }
                for entry in skills
            ]
        return data


class _ModelConnectStatusEnum(str, Enum):
    AVAILABLE = "available"

    @classmethod
    def get_value(cls, status):
        return status or cls.AVAILABLE.value


class _ToolSourceEnum(str, Enum):
    LOCAL = "local"
    MCP = "mcp"
    LANGCHAIN = "langchain"
    BUILTIN = "builtin"


class _RepositoryImportRequirementItem(BaseModel):
    type: str
    key: str
    name: str
    description: str | None = None
    available: bool
    reason_code: str | None = None
    suggested_new_name: str | None = None


class _RepositoryImportPrecheckResponse(BaseModel):
    agent_repository_id: int
    display_name: str
    total_count: int
    available_count: int
    percent: int
    has_abnormal: bool
    items: list


_consts_model_mock = MagicMock()
_consts_model_mock.AgentRepositorySnapshot = _AgentRepositorySnapshotMock
_consts_model_mock.SkillZipEntry = _SkillZipEntryMock
_consts_model_mock.ModelConnectStatusEnum = _ModelConnectStatusEnum
_consts_model_mock.ToolSourceEnum = _ToolSourceEnum
_consts_model_mock.RepositoryImportRequirementItem = _RepositoryImportRequirementItem
_consts_model_mock.RepositoryImportPrecheckResponse = _RepositoryImportPrecheckResponse
install_business_contract_stubs(_consts_model_mock)

_agent_service_mock = MagicMock()
_agent_service_mock.collect_skill_zip_entries = MagicMock(return_value=[])
_agent_service_mock.export_agent_dict_for_repository_impl = AsyncMock(return_value={
    "agent_id": 1,
    "agent_info": {
        "1": {
            "agent_id": 1,
            "name": "agent_one",
            "description": "desc",
            "business_description": "biz",
            "max_steps": 5,
            "provide_run_summary": False,
            "enabled": True,
            "tools": [],
            "managed_agents": [],
        }
    },
    "mcp_info": [],
})
_agent_service_mock.list_all_agent_info_impl = AsyncMock(return_value=[])
sys.modules["management.services.agent.catalog"] = _agent_service_mock
sys.modules["management.services.agent.transfer"] = _agent_service_mock

_notification_service_mock = MagicMock()
sys.modules["management.services.notification.service"] = _notification_service_mock
sys.modules["infrastructure.object_storage.file_reads"] = MagicMock()
sys.modules["infrastructure.object_storage.icons"] = MagicMock()

from contracts.constants.constants import ASSET_OWNER_TENANT_ID
from contracts.errors.exceptions import UnauthorizedError
from contracts.constants.constants import EVENT_TYPE_REPOSITORY_REVIEW_PENDING, RESOURCE_TYPE_AGENT_REPOSITORY

from management.services.repository.agent import listing as ars


@pytest.fixture(autouse=True)
def reset_notification_mocks():
    ars.create_repository_review_notification.reset_mock()
    ars.create_repository_pending_review_notification.reset_mock()
    ars.deactivate_notifications.reset_mock()
    yield


def _repository_record(
    *,
    agent_repository_id: int = 1,
    agent_id: int = 10,
    version_no: int = 1,
    status: str = "not_shared",
    publisher_tenant_id: str = "tenant_a",
    publisher_user_id: str = "user_a",
) -> dict:
    return {
        "agent_repository_id": agent_repository_id,
        "agent_id": agent_id,
        "version_no": version_no,
        "author": "author",
        "name": "agent_one",
        "display_name": "Agent One",
        "description": "desc",
        "status": status,
        "publisher_tenant_id": publisher_tenant_id,
        "publisher_user_id": publisher_user_id,
    }


def _pending_review_reset_calls(
    *,
    agent_repository_id: int = 1,
    agent_id: int = 10,
    publisher_tenant_id: str = "tenant_a",
) -> list:
    return [
        call(
            agent_repository_id=agent_repository_id,
            agent_id=agent_id,
            status="pending_review",
            publisher_tenant_id=publisher_tenant_id,
        ),
        call(
            agent_repository_id=agent_repository_id,
            agent_id=agent_id,
            status="rejected",
            publisher_tenant_id=publisher_tenant_id,
        ),
    ]


def test_list_repository_listings_passes_agent_id_to_db():
    with patch_import_object_context(
        ars,
        "list_agent_repository_summaries",
        return_value=[_repository_record(agent_repository_id=1, agent_id=123)],
    ) as mock_list:
        result = ars.list_agent_repository_listings_impl(
            "tenant_a",
            status="shared",
            agent_id=123,
        )

    mock_list.assert_called_once_with(
        publisher_tenant_id="tenant_a",
        status="shared",
        agent_id=123,
    )
    assert [item["agent_repository_id"] for item in result["items"]] == [1]
    assert result["pagination"] == {
        "page": 1,
        "page_size": 10,
        "total": 1,
        "total_pages": 1,
    }


def test_cross_tenant_mode_scopes_agent_review_listings_to_publisher_tenant(monkeypatch):
    monkeypatch.setattr(ars, "ENABLE_CROSS_TENANT_RESOURCE_REPOSITORY", True)
    with patch_import_object_context(
        ars, "list_agent_repository_summaries", return_value=[]
    ) as mock_list:
        ars.list_agent_repository_listings_impl(
            "tenant_a", status="pending_review"
        )
        assert mock_list.call_args.kwargs["publisher_tenant_id"] == "tenant_a"

        mock_list.reset_mock()
        ars.list_agent_repository_listings_impl("tenant_a", status="shared")
        assert mock_list.call_args.kwargs["publisher_tenant_id"] is None


def test_cross_tenant_mode_hides_other_tenant_agent_review_detail(monkeypatch):
    monkeypatch.setattr(ars, "ENABLE_CROSS_TENANT_RESOURCE_REPOSITORY", True)
    record = _listing_record(
        42,
        10,
        datetime(2024, 1, 1),
        status="pending_review",
        publisher_tenant_id="tenant_b",
    )
    with patch_import_object_context(
        ars, "get_agent_repository_by_id", return_value=record
    ) as mock_get:
        with pytest.raises(ValueError, match="Repository listing not found"):
            ars.get_agent_repository_listing_detail_impl(42, "tenant_a")

    mock_get.assert_called_once_with(42, None)

@pytest.mark.parametrize(
    ("viewer_user_id", "expected"),
    [("user_a", True), ("other_user", False), (None, False)],
)
def test_list_repository_listings_marks_only_the_viewer_as_publisher(viewer_user_id, expected):
    record = _repository_record(status="shared")
    with (
        patch_import_object_context(ars, "list_agent_repository_summaries", return_value=[record]),
        patch_import_object_context(ars, "_get_user_role", return_value="DEV"),
    ):
        result = ars.list_agent_repository_listings_impl(
            "tenant_a", status="shared", agent_id=10, user_id=viewer_user_id,
        )

    assert result["items"][0]["is_publisher"] is expected
    assert "publisher_user_id" not in result["items"][0]


def test_list_repository_listings_filters_by_search_before_pagination():
    records = [
        {
            **_repository_record(
                agent_repository_id=1,
                agent_id=10,
                status="shared",
            ),
            "display_name": "Alpha Agent",
        },
        {
            **_repository_record(
                agent_repository_id=2,
                agent_id=11,
                status="shared",
            ),
            "display_name": "Beta Agent",
        },
        {
            **_repository_record(
                agent_repository_id=3,
                agent_id=12,
                status="shared",
            ),
            "display_name": "Gamma Agent",
        },
    ]

    with patch_import_object_context(ars, "list_agent_repository_summaries", return_value=records):
        result = ars.list_agent_repository_listings_impl(
            "tenant_a",
            status="shared",
            page=1,
            page_size=2,
            search="beta",
        )

    assert [item["agent_repository_id"] for item in result["items"]] == [2]
    assert result["pagination"] == {
        "page": 1,
        "page_size": 2,
        "total": 1,
        "total_pages": 1,
    }


def test_list_repository_listings_searches_structured_tags():
    records = [
        _repository_record(agent_repository_id=1, agent_id=10, status="shared"),
        _repository_record(agent_repository_id=2, agent_id=11, status="shared"),
    ]

    with patch_import_object_context(
        ars, "list_agent_repository_summaries", return_value=records
    ), patch_import_object_context(
        ars,
        "_find_agent_ids_matching_any_tag_predicate",
        return_value={"11"},
    ):
        result = ars.list_agent_repository_listings_impl(
            "tenant_a",
            status="shared",
            search="智能体类别",
            search_tag_predicates=[object()],
        )

    assert [item["agent_repository_id"] for item in result["items"]] == [2]


def test_list_repository_listings_filters_all_matching_structured_tags(monkeypatch):
    monkeypatch.setattr(ars, "ENABLE_CROSS_TENANT_RESOURCE_REPOSITORY", True)
    records = [
        _repository_record(agent_repository_id=1, agent_id=10, status="shared"),
        _repository_record(agent_repository_id=2, agent_id=11, status="shared"),
    ]
    predicate = object()

    with patch_import_object_context(
        ars, "list_agent_repository_summaries", return_value=records
    ), patch_import_object_context(
        ars,
        "_filter_agent_ids_by_tag_predicates",
        return_value=["10", "11"],
    ) as mock_filter:
        result = ars.list_agent_repository_listings_impl(
            "tenant_a",
            status="shared",
            tag_predicates=[predicate],
        )

    mock_filter.assert_called_once_with("tenant_a", ["10", "11"], [predicate])
    assert [item["agent_repository_id"] for item in result["items"]] == [1, 2]


def test_cross_tenant_repository_tag_filter_uses_each_publisher_scope_before_pagination(
    monkeypatch,
):
    monkeypatch.setattr(ars, "ENABLE_CROSS_TENANT_RESOURCE_REPOSITORY", True)
    records = [
        _repository_record(
            agent_repository_id=1,
            agent_id=10,
            status="shared",
            publisher_tenant_id="tenant_a",
        ),
        _repository_record(
            agent_repository_id=2,
            agent_id=10,
            status="shared",
            publisher_tenant_id="tenant_b",
        ),
        _repository_record(
            agent_repository_id=3,
            agent_id=11,
            status="shared",
            publisher_tenant_id="tenant_b",
        ),
    ]
    predicate = object()

    def filter_by_publisher(publisher_tenant_id, agent_ids, predicates):
        assert predicates == [predicate]
        return {"10"} if publisher_tenant_id == "tenant_a" else {"11"}

    with patch_import_object_context(
        ars, "list_agent_repository_summaries", return_value=records
    ), patch_import_object_context(
        ars,
        "_filter_agent_ids_by_tag_predicates",
        side_effect=filter_by_publisher,
    ) as mock_filter:
        result = ars.list_agent_repository_listings_impl(
            "tenant_current",
            status="shared",
            page=1,
            page_size=1,
            tag_predicates=[predicate],
        )

    assert [item["agent_repository_id"] for item in result["items"]] == [1]
    assert result["pagination"] == {
        "page": 1,
        "page_size": 1,
        "total": 2,
        "total_pages": 2,
    }
    assert mock_filter.call_args_list == [
        call("tenant_a", ["10"], [predicate]),
        call("tenant_b", ["10", "11"], [predicate]),
    ]


def test_tag_predicate_helpers_delegate_to_authorized_resource_filter(monkeypatch):
    calls = []

    class TagManagementDB:
        @staticmethod
        def filter_authorized_resource_ids(tenant_id, resource_type, resource_ids, predicates):
            calls.append((tenant_id, resource_type, resource_ids, predicates))
            return [resource_ids[-1]]

    set_import_attribute(monkeypatch, ars, "TagManagementDB", TagManagementDB)

    assert ars._find_agent_ids_matching_any_tag_predicate(
        "tenant_a", [1, 2], ["first", "second"]
    ) == {"2"}
    assert ars._filter_agent_ids_by_tag_predicates(
        "tenant_a", ["1", "2"], ["all"]
    ) == {"2"}
    assert ars._find_agent_ids_matching_any_tag_predicate("tenant_a", [], ["first"]) == set()
    assert ars._filter_agent_ids_by_tag_predicates("tenant_a", ["1"], []) == set()
    assert calls == [
        ("tenant_a", "agent", ["1", "2"], ["first"]),
        ("tenant_a", "agent", ["1", "2"], ["second"]),
        ("tenant_a", "agent", ["1", "2"], ["all"]),
    ]


@pytest.mark.parametrize(("ownership", "expected"), [("created", [3]), ("others", [1])])
def test_list_repository_listings_filters_by_creator_before_pagination(ownership, expected):
    records = [
        _repository_record(agent_repository_id=index, agent_id=index, status="shared")
        for index in range(4, 0, -1)
    ]
    identities = {
        index: {"author_id": "viewer" if index >= 3 else "another-user"}
        for index in range(1, 5)
    }
    with (
        patch_import_object_context(ars, "list_agent_repository_summaries", side_effect=[records, []]),
        patch_import_object_context(ars, "get_repository_agent_identity_ids", return_value=identities),
        patch_import_object_context(ars, "_get_user_role", return_value="ADMIN"),
    ):
        result = ars.list_agent_repository_listings_impl(
            "tenant_a", status="shared", page=2, page_size=1,
            user_id="viewer", ownership=ownership,
        )

    assert result["pagination"]["total"] == 2
    assert [item["agent_repository_id"] for item in result["items"]] == expected


def test_list_repository_listings_paginates_filtered_records():
    records = [
        {
            **_repository_record(
                agent_repository_id=index,
                agent_id=index,
                status="shared",
            ),
            "display_name": f"Agent {index}",
        }
        for index in range(1, 8)
    ]

    with patch_import_object_context(ars, "list_agent_repository_summaries", return_value=records):
        result = ars.list_agent_repository_listings_impl(
            "tenant_a",
            status="shared",
            page=2,
            page_size=6,
        )

    assert [item["agent_repository_id"] for item in result["items"]] == [7]
    assert result["pagination"] == {
        "page": 2,
        "page_size": 6,
        "total": 7,
        "total_pages": 2,
    }


def test_list_repository_listings_search_matches_tags():
    records = [
        {
            **_repository_record(agent_repository_id=1, status="shared"),
            "tags": ["sales"],
        },
        {
            **_repository_record(agent_repository_id=2, status="shared"),
            "tags": ["marketing"],
        },
    ]

    with patch_import_object_context(ars, "list_agent_repository_summaries", return_value=records):
        by_tag = ars.list_agent_repository_listings_impl(
            "tenant_a",
            status="shared",
            search="marketing",
        )

    assert [item["agent_repository_id"] for item in by_tag["items"]] == [2]


def test_list_repository_listings_rejects_invalid_status_with_agent_id():
    with patch_import_object_context(ars, "list_agent_repository_summaries") as mock_list:
        with pytest.raises(ValueError, match="Invalid status"):
            ars.list_agent_repository_listings_impl(
                "tenant_a",
                status="invalid",
                agent_id=123,
            )

    mock_list.assert_not_called()


def _listing_record(repository_id: int, agent_id: int, create_time, **overrides) -> dict:
    record = {
        **_repository_record(
            agent_repository_id=repository_id,
            agent_id=agent_id,
            status="shared",
        ),
        "create_time": create_time,
    }
    record.update(overrides)
    return record


def test_list_repository_listings_orders_by_publish_time_descending():
    records = [
        _listing_record(1, 10, datetime(2024, 1, 1)),
        _listing_record(3, 12, datetime(2024, 3, 1)),
        _listing_record(2, 11, datetime(2024, 2, 1)),
    ]

    with patch.object(ars, "list_agent_repository_summaries", return_value=records):
        result = ars.list_agent_repository_listings_impl(
            "tenant_a", status="shared", sort_by_update_time=True
        )

    assert [item["agent_repository_id"] for item in result["items"]] == [3, 2, 1]


def test_list_repository_listings_sort_tie_breaks_by_id_and_puts_nulls_last():
    records = [
        _listing_record(5, 15, None),
        _listing_record(2, 12, datetime(2024, 2, 1)),
        _listing_record(7, 17, datetime(2024, 2, 1)),
    ]

    with patch.object(ars, "list_agent_repository_summaries", return_value=records):
        result = ars.list_agent_repository_listings_impl(
            "tenant_a", status="shared", sort_by_update_time=True
        )

    assert [item["agent_repository_id"] for item in result["items"]] == [7, 2, 5]


def test_list_repository_listings_default_order_unchanged_without_sort():
    records = [
        _listing_record(1, 10, datetime(2024, 3, 1)),
        _listing_record(2, 11, datetime(2024, 1, 1)),
    ]

    with patch.object(ars, "list_agent_repository_summaries", return_value=records):
        result = ars.list_agent_repository_listings_impl("tenant_a", status="shared")

    assert [item["agent_repository_id"] for item in result["items"]] == [1, 2]


def test_list_repository_listings_sorts_merged_tenant_and_official_records():
    tenant_records = [
        _listing_record(1, 10, datetime(2024, 1, 1)),
        _listing_record(4, 13, datetime(2024, 4, 1)),
    ]
    official_records = [
        _listing_record(2, 11, datetime(2024, 2, 1), publisher_tenant_id="system"),
        _listing_record(3, 12, datetime(2024, 3, 1), publisher_tenant_id="system"),
    ]

    with patch.object(
        ars,
        "list_agent_repository_summaries",
        side_effect=[tenant_records, official_records],
    ), patch.object(
        ars, "sum_agent_repository_downloads_by_agent_ids", return_value={}
    ):
        result = ars.list_agent_repository_listings_impl(
            "tenant_a", sort_by_update_time=True
        )

    assert [item["agent_repository_id"] for item in result["items"]] == [4, 3, 2, 1]


def test_list_repository_listings_sorted_pages_stay_stable():
    records = [
        _listing_record(index, index, datetime(2024, 1, index))
        for index in range(1, 8)
    ]

    with patch.object(ars, "list_agent_repository_summaries", return_value=records):
        page_one = ars.list_agent_repository_listings_impl(
            "tenant_a", status="shared", sort_by_update_time=True, page=1, page_size=3
        )
        page_two = ars.list_agent_repository_listings_impl(
            "tenant_a", status="shared", sort_by_update_time=True, page=2, page_size=3
        )

    assert [item["agent_repository_id"] for item in page_one["items"]] == [7, 6, 5]
    assert [item["agent_repository_id"] for item in page_two["items"]] == [4, 3, 2]


def test_list_repository_listings_exposes_main_agent_flag():
    records = [_listing_record(1, 10, datetime(2024, 1, 1)), _listing_record(2, 11, datetime(2024, 1, 2))]

    with patch.object(
        ars, "list_agent_repository_summaries", return_value=records
    ), patch.object(
        ars,
        "batch_get_agent_version_main_flags",
        return_value={(10, 1): True, (11, 1): False},
    ):
        result = ars.list_agent_repository_listings_impl("tenant_a", status="shared")

    flags = {item["agent_id"]: item["is_main_agent"] for item in result["items"]}
    assert flags == {10: True, 11: False}


def test_list_repository_listings_reads_flag_from_published_version():
    """A draft toggle must not change an already-published listing badge."""
    records = [_listing_record(1, 10, datetime(2024, 1, 1), version_no=2)]
    # The draft row (version 0) was switched to a non-main agent after publish;
    # the published version row still carries the main-agent flag.
    version_flags = {(10, 0): False, (10, 2): True}

    with patch.object(
        ars, "list_agent_repository_summaries", return_value=records
    ), patch.object(
        ars, "batch_get_agent_version_main_flags", return_value=version_flags
    ) as mock_flags:
        result = ars.list_agent_repository_listings_impl("tenant_a", status="shared")

    assert result["items"][0]["is_main_agent"] is True
    mock_flags.assert_called_once_with([(10, 2)])


def test_list_repository_listings_defaults_main_agent_flag_when_unknown():
    records = [_listing_record(1, 10, datetime(2024, 1, 1))]

    with patch.object(
        ars, "list_agent_repository_summaries", return_value=records
    ), patch.object(ars, "batch_get_agent_version_main_flags", return_value={}):
        result = ars.list_agent_repository_listings_impl("tenant_a", status="shared")

    assert result["items"][0]["is_main_agent"] is True


def test_get_agent_repository_listing_detail_exposes_main_agent_flag():
    record = _listing_record(1, 10, datetime(2024, 1, 1))
    record["agent_info_json"] = {"agent_id": 10, "agent_info": {}, "mcp_info": []}

    with patch.object(
        ars, "get_agent_repository_by_id", return_value=record
    ), patch.object(
        ars, "batch_get_agent_version_main_flags", return_value={(10, 1): False}
    ):
        result = ars.get_agent_repository_listing_detail_impl(1, "tenant_a")

    assert result["is_main_agent"] is False


def test_apply_agent_main_flags_degrades_to_default_on_lookup_error():
    records = [{"agent_id": 1, "version_no": 2}]

    with patch.object(
        ars,
        "batch_get_agent_version_main_flags",
        side_effect=RuntimeError("database unavailable"),
    ):
        ars._apply_agent_main_flags(records)

    assert records[0]["is_main_agent"] is True


def test_apply_agent_main_flags_skips_records_without_usable_version():
    records = [
        {"agent_id": None, "version_no": 2},
        {"agent_id": 1, "version_no": None},
        {"agent_id": 1, "version_no": "v1"},
    ]

    with patch.object(ars, "batch_get_agent_version_main_flags") as mock_flags:
        ars._apply_agent_main_flags(records)

    mock_flags.assert_not_called()
    assert [record["is_main_agent"] for record in records] == [True, True, True]


def test_repository_id_sort_key_defaults_unusable_ids_to_minus_one():
    """A missing or non-numeric repository id sorts below every real id."""
    assert ars._repository_id_sort_key({"agent_repository_id": 7}) == 7
    assert ars._repository_id_sort_key({"agent_repository_id": "abc"}) == -1
    assert ars._repository_id_sort_key({"agent_repository_id": None}) == -1
    assert ars._repository_id_sort_key({}) == -1


def test_publish_time_sort_key_parses_strings_and_collapses_unusable_values():
    """ISO strings sort by epoch; junk strings and non-times collapse to 0.0."""
    assert ars._publish_time_sort_key(
        {"create_time": "2024-05-01T00:00:00"}
    ) == datetime(2024, 5, 1).timestamp()
    assert ars._publish_time_sort_key({"create_time": "not-a-date"}) == 0.0
    assert ars._publish_time_sort_key({"create_time": 20240501}) == 0.0
    assert ars._publish_time_sort_key({}) == 0.0


def test_normalize_listing_tags_trims_dedupes_and_limits():
    assert ars._normalize_listing_tags([" 营销 ", "营销", "数据"]) == ["营销", "数据"]

    # Tags are optional for listing submission: an empty or blank-only list
    # normalizes to no tags instead of failing validation.
    assert ars._normalize_listing_tags([]) == []
    assert ars._normalize_listing_tags([" ", ""]) == []
    assert ars._normalize_listing_tags([" 营销 ", " ", "营销"]) == ["营销"]

    with pytest.raises(ValueError, match="at most 5"):
        ars._normalize_listing_tags(["a", "b", "c", "d", "e", "f"])


def test_validate_card_fields_accepts_listing_without_tags():
    base = {
        "agent_id": 1,
        "version_no": 1,
        "name": "agent_one",
        "agent_info_json": {
            "agent_id": 1,
            "agent_info": {"1": {"agent_id": 1}},
            "mcp_info": [],
        },
    }

    # Missing, None and empty tags all pass and are normalized to an empty list.
    missing_tags = {**base, "icon_url": None}
    assert ars._validate_create_payload(missing_tags) is None
    assert missing_tags["tags"] == []

    none_tags = {**base, "icon_url": None, "tags": None}
    assert ars._validate_create_payload(none_tags) is None
    assert none_tags["tags"] == []

    empty_tags = {**base, "icon_url": None, "tags": []}
    assert ars._validate_create_payload(empty_tags) is None
    assert empty_tags["tags"] == []

    tagged = {**base, "icon_url": None, "tags": ["marketing"]}
    assert ars._validate_create_payload(tagged) is None
    assert tagged["tags"] == ["marketing"]

    with pytest.raises(ValueError, match="non-empty URL"):
        ars._validate_create_payload({
            **base,
            "icon_url": "   ",
            "tags": ["marketing"],
        })

    with pytest.raises(ValueError, match="tags must be a list of strings"):
        ars._validate_create_payload({**base, "icon_url": None, "tags": "marketing"})

    with pytest.raises(ValueError, match="at most 5"):
        ars._validate_create_payload({
            **base,
            "icon_url": None,
            "tags": ["a", "b", "c", "d", "e", "f"],
        })


def test_repository_icon_urls_are_scoped_to_agent_version_and_upload():
    image_id = "d0b11a53-1808-4c79-9a04-e466f938f96a"
    icon_url = ars._repository_icon_url(4, 2, image_id)
    assert ars._repository_image_id(icon_url, 4, 2) == image_id
    with pytest.raises(ValueError, match="Invalid repository icon URL"):
        ars._repository_image_id(icon_url, 5, 2)
    with pytest.raises(ValueError, match="Invalid repository icon URL"):
        ars._repository_image_id(icon_url + "/other", 4, 2)


def test_repository_icon_read_requires_matching_listing_url():
    with patch_import_object_context(
        ars, "get_agent_repository_by_agent_id", return_value={"icon_url": None}
    ), patch_import_object_context(ars, "read_icon_image") as read_image:
        with pytest.raises(FileNotFoundError):
            ars.get_agent_repository_icon_impl(
                4, 2, "d0b11a53-1808-4c79-9a04-e466f938f96a", "tenant_a"
            )
        read_image.assert_not_called()


def test_repository_icon_read_returns_matching_listing_image():
    image_id = "d0b11a53-1808-4c79-9a04-e466f938f96a"
    with patch_import_object_context(
        ars,
        "get_agent_repository_by_agent_id",
        return_value={"icon_url": ars._repository_icon_url(4, 2, image_id)},
    ), patch_import_object_context(
        ars, "read_icon_image", return_value=(b"image", "image/png")
    ) as read_image:
        result = ars.get_agent_repository_icon_impl(4, 2, image_id, "tenant_a")
    assert result == (b"image", "image/png")
    read_image.assert_called_once_with(
        f"agent-repository-icons/tenant_a/4/2/{image_id}"
    )


@pytest.mark.asyncio
async def test_repository_icon_upload_keeps_separate_object_and_agent_record():
    image_id = "d0b11a53-1808-4c79-9a04-e466f938f96a"
    with patch_import_object_context(
        ars, "search_agent_info_by_agent_id", return_value={"name": "agent_one"}
    ), patch_import_object_context(
        ars, "_validate_create_listing_permission"
    ), patch(
        "management.services.repository.agent.icons.uuid", types.SimpleNamespace(uuid4=lambda: image_id)
    ), patch_import_object_context(
        ars, "upload_icon_image", return_value="image/png"
    ) as upload:
        result = await ars.upload_agent_repository_icon_impl(
            4, 2, "tenant_a", "user_a", b"image"
        )

    assert result["icon_url"] == ars._repository_icon_url(4, 2, image_id)
    upload.assert_called_once_with(
        b"image", f"agent-repository-icons/tenant_a/4/2/{image_id}"
    )


def _list_all_agent_record(
    *,
    agent_id: int = 1,
    name: str = "agent_one",
    display_name: str = "Agent One",
    permission: str = "EDIT",
) -> dict:
    return {
        "agent_id": agent_id,
        "name": name,
        "display_name": display_name,
        "description": "desc",
        "permission": permission,
    }


def _mine_metadata_record(
    *,
    agent_id: int = 1,
    created_by: str = "user_a",
    current_version_no: int = 0,
    version_name: str = "v0",
) -> dict:
    return {
        "created_by": created_by,
        "current_version_no": current_version_no,
        "version_name": version_name,
        "version_create_time": None,
    }


@pytest.mark.asyncio
async def test_list_my_editable_agents_impl_returns_items_and_counts():
    agents = [
        _list_all_agent_record(agent_id=1),
        _list_all_agent_record(agent_id=2, name="agent_two", display_name="Agent Two"),
    ]
    meta_by_id = {
        1: _mine_metadata_record(agent_id=1, created_by="user_a"),
        2: _mine_metadata_record(agent_id=2, created_by="user_b"),
    }

    with patch_import_object_context(
        ars, "list_all_agent_info_impl", new_callable=AsyncMock, return_value=agents
    ) as mock_list_all, patch_import_object_context(
        ars, "fetch_draft_agent_mine_metadata", return_value=meta_by_id
    ) as mock_meta, patch_import_object_context(
        ars, "list_agent_repository_by_agent_ids", return_value=[]
    ) as mock_repo_list:
        result = await ars.list_my_editable_agents_impl(
            tenant_id="tenant_a",
            user_id="user_a",
            ownership="created",
        )

    mock_list_all.assert_awaited_once_with(tenant_id="tenant_a", user_id="user_a")
    mock_meta.assert_called_once_with("tenant_a", [1, 2])
    mock_repo_list.assert_called_once()
    assert "rejected" in mock_repo_list.call_args.kwargs["statuses"]
    assert result["counts"] == {"all": 2, "created": 1, "others": 1}
    assert result["pagination"] == {
        "page": 1,
        "page_size": 10,
        "total": 1,
        "total_pages": 1,
    }
    assert len(result["items"]) == 1
    assert result["items"][0]["agent_id"] == 1
    assert result["items"][0]["name"] == "Agent One"
    assert result["items"][0]["permission"] == "EDIT"
    assert result["items"][0]["repository_info"] == []
    assert result["pagination"] == {
        "page": 1,
        "page_size": 10,
        "total": 1,
        "total_pages": 1,
    }


@pytest.mark.asyncio
async def test_list_my_editable_agents_impl_includes_rejected_repository_info():
    agents = [_list_all_agent_record(agent_id=1)]
    meta_by_id = {1: _mine_metadata_record(agent_id=1)}
    rejected_record = {
        "agent_repository_id": 99,
        "agent_id": 1,
        "status": "rejected",
        "version_no": 2,
        "version_name": "v2",
        "create_time": "2026-06-01T00:00:00",
    }

    with patch_import_object_context(
        ars, "list_all_agent_info_impl", new_callable=AsyncMock, return_value=agents
    ), patch_import_object_context(
        ars, "fetch_draft_agent_mine_metadata", return_value=meta_by_id
    ), patch_import_object_context(
        ars, "list_agent_repository_by_agent_ids", return_value=[rejected_record]
    ):
        result = await ars.list_my_editable_agents_impl(
            tenant_id="tenant_a",
            user_id="user_a",
            ownership="all",
        )

    repository_info = result["items"][0]["repository_info"]
    assert len(repository_info) == 1
    assert repository_info[0]["agent_repository_id"] == 99
    assert repository_info[0]["status"] == "rejected"
    assert repository_info[0]["version_no"] == 2


@pytest.mark.asyncio
async def test_list_my_editable_agents_impl_returns_empty_items_with_counts():
    with patch_import_object_context(
        ars, "list_all_agent_info_impl", new_callable=AsyncMock, return_value=[]
    ), patch_import_object_context(
        ars, "fetch_draft_agent_mine_metadata", return_value={}
    ), patch_import_object_context(
        ars, "list_agent_repository_by_agent_ids"
    ) as mock_repo_list:
        result = await ars.list_my_editable_agents_impl(
            tenant_id="tenant_a",
            user_id="user_a",
            ownership="all",
        )

    mock_repo_list.assert_not_called()
    assert result == {
        "items": [],
        "counts": {"all": 0, "created": 0, "others": 0},
        "pagination": {
            "page": 1,
            "page_size": 10,
            "total": 0,
            "total_pages": 0,
        },
    }


@pytest.mark.asyncio
async def test_list_my_editable_agents_impl_includes_read_only_agents():
    agents = [
        _list_all_agent_record(agent_id=1, permission="EDIT"),
        _list_all_agent_record(
            agent_id=2,
            name="shared_agent",
            display_name="Shared Agent",
            permission="READ_ONLY",
        ),
    ]
    meta_by_id = {
        1: _mine_metadata_record(agent_id=1, created_by="user_a"),
        2: _mine_metadata_record(agent_id=2, created_by="user_b"),
    }

    with patch_import_object_context(
        ars, "list_all_agent_info_impl", new_callable=AsyncMock, return_value=agents
    ), patch_import_object_context(
        ars, "fetch_draft_agent_mine_metadata", return_value=meta_by_id
    ), patch_import_object_context(
        ars, "list_agent_repository_by_agent_ids", return_value=[]
    ):
        result = await ars.list_my_editable_agents_impl(
            tenant_id="tenant_a",
            user_id="user_a",
            ownership="all",
        )

    assert len(result["items"]) == 2
    read_only_item = next(item for item in result["items"] if item["agent_id"] == 2)
    assert read_only_item["permission"] == "READ_ONLY"


@pytest.mark.asyncio
async def test_list_my_editable_agents_impl_filters_others_ownership():
    agents = [
        _list_all_agent_record(agent_id=1),
        _list_all_agent_record(agent_id=2, name="agent_two", display_name="Agent Two"),
    ]
    meta_by_id = {
        1: _mine_metadata_record(agent_id=1, created_by="user_a"),
        2: _mine_metadata_record(agent_id=2, created_by="user_b"),
    }

    with patch_import_object_context(
        ars, "list_all_agent_info_impl", new_callable=AsyncMock, return_value=agents
    ), patch_import_object_context(
        ars, "fetch_draft_agent_mine_metadata", return_value=meta_by_id
    ), patch_import_object_context(
        ars, "list_agent_repository_by_agent_ids", return_value=[]
    ):
        result = await ars.list_my_editable_agents_impl(
            tenant_id="tenant_a",
            user_id="user_a",
            ownership="others",
        )

    assert len(result["items"]) == 1
    assert result["items"][0]["agent_id"] == 2
    assert result["counts"] == {"all": 2, "created": 1, "others": 1}


@pytest.mark.asyncio
async def test_list_my_editable_agents_impl_paginates_filtered_agents():
    agents = [
        _list_all_agent_record(agent_id=index, name=f"agent_{index}")
        for index in range(1, 6)
    ]
    meta_by_id = {
        index: _mine_metadata_record(agent_id=index, created_by="user_a")
        for index in range(1, 6)
    }

    with patch_import_object_context(
        ars, "list_all_agent_info_impl", new_callable=AsyncMock, return_value=agents
    ), patch_import_object_context(
        ars, "fetch_draft_agent_mine_metadata", return_value=meta_by_id
    ), patch_import_object_context(
        ars, "list_agent_repository_by_agent_ids", return_value=[]
    ) as mock_repo_list:
        result = await ars.list_my_editable_agents_impl(
            tenant_id="tenant_a",
            user_id="user_a",
            ownership="all",
            page=2,
            page_size=2,
        )

    assert [item["agent_id"] for item in result["items"]] == [3, 4]
    assert result["pagination"] == {
        "page": 2,
        "page_size": 2,
        "total": 5,
        "total_pages": 3,
    }
    mock_repo_list.assert_called_once()
    assert mock_repo_list.call_args.args[0] == [3, 4]


@pytest.mark.asyncio
async def test_list_my_editable_agents_impl_page1_with_new_agent_padding():
    agents = [
        _list_all_agent_record(agent_id=index, name=f"agent_{index}")
        for index in range(1, 6)
    ]
    meta_by_id = {
        index: _mine_metadata_record(agent_id=index, created_by="user_a")
        for index in range(1, 6)
    }

    with patch_import_object_context(
        ars, "list_all_agent_info_impl", new_callable=AsyncMock, return_value=agents
    ), patch_import_object_context(
        ars, "fetch_draft_agent_mine_metadata", return_value=meta_by_id
    ), patch_import_object_context(
        ars, "list_agent_repository_by_agent_ids", return_value=[]
    ) as mock_repo_list:
        result = await ars.list_my_editable_agents_impl(
            tenant_id="tenant_a",
            user_id="user_a",
            ownership="all",
            page=1,
            page_size=6,
            new_agent_padding=True,
        )

    assert result["items"][0] == {"new_agent_padding": True}
    assert [item["agent_id"] for item in result["items"][1:]] == [1, 2, 3, 4, 5]
    assert result["counts"] == {"all": 5, "created": 5, "others": 0}
    assert result["pagination"] == {
        "page": 1,
        "page_size": 6,
        "total": 6,
        "total_pages": 1,
    }
    mock_repo_list.assert_called_once()
    assert mock_repo_list.call_args.args[0] == [1, 2, 3, 4, 5]


@pytest.mark.asyncio
async def test_list_my_editable_agents_impl_page2_with_new_agent_padding():
    agents = [
        _list_all_agent_record(agent_id=index, name=f"agent_{index}")
        for index in range(1, 7)
    ]
    meta_by_id = {
        index: _mine_metadata_record(agent_id=index, created_by="user_a")
        for index in range(1, 7)
    }

    with patch_import_object_context(
        ars, "list_all_agent_info_impl", new_callable=AsyncMock, return_value=agents
    ), patch_import_object_context(
        ars, "fetch_draft_agent_mine_metadata", return_value=meta_by_id
    ), patch_import_object_context(
        ars, "list_agent_repository_by_agent_ids", return_value=[]
    ) as mock_repo_list:
        result = await ars.list_my_editable_agents_impl(
            tenant_id="tenant_a",
            user_id="user_a",
            ownership="all",
            page=2,
            page_size=6,
            new_agent_padding=True,
        )

    assert [item["agent_id"] for item in result["items"]] == [6]
    assert result["pagination"] == {
        "page": 2,
        "page_size": 6,
        "total": 7,
        "total_pages": 2,
    }
    mock_repo_list.assert_called_once()
    assert mock_repo_list.call_args.args[0] == [6]


@pytest.mark.asyncio
async def test_list_my_editable_agents_impl_zero_agents_with_new_agent_padding():
    with patch_import_object_context(
        ars, "list_all_agent_info_impl", new_callable=AsyncMock, return_value=[]
    ), patch_import_object_context(
        ars, "fetch_draft_agent_mine_metadata", return_value={}
    ), patch_import_object_context(
        ars, "list_agent_repository_by_agent_ids", return_value=[]
    ) as mock_repo_list:
        result = await ars.list_my_editable_agents_impl(
            tenant_id="tenant_a",
            user_id="user_a",
            ownership="all",
            page=1,
            page_size=6,
            new_agent_padding=True,
        )

    assert result["items"] == [{"new_agent_padding": True}]
    assert result["counts"] == {"all": 0, "created": 0, "others": 0}
    assert result["pagination"] == {
        "page": 1,
        "page_size": 6,
        "total": 1,
        "total_pages": 1,
    }
    mock_repo_list.assert_not_called()


@pytest.mark.asyncio
async def test_list_my_editable_agents_impl_ignores_padding_with_search():
    agents = [_list_all_agent_record(agent_id=1)]
    meta_by_id = {1: _mine_metadata_record(agent_id=1, created_by="user_a")}

    with patch_import_object_context(
        ars, "list_all_agent_info_impl", new_callable=AsyncMock, return_value=agents
    ), patch_import_object_context(
        ars, "fetch_draft_agent_mine_metadata", return_value=meta_by_id
    ), patch_import_object_context(
        ars, "list_agent_repository_by_agent_ids", return_value=[]
    ):
        result = await ars.list_my_editable_agents_impl(
            tenant_id="tenant_a",
            user_id="user_a",
            ownership="all",
            page=1,
            page_size=6,
            search="agent",
            new_agent_padding=True,
        )

    assert result["items"][0]["agent_id"] == 1
    assert result["pagination"]["total"] == 1


@pytest.mark.asyncio
async def test_list_my_editable_agents_impl_ignores_padding_with_created_ownership():
    agents = [_list_all_agent_record(agent_id=1)]
    meta_by_id = {1: _mine_metadata_record(agent_id=1, created_by="user_a")}

    with patch_import_object_context(
        ars, "list_all_agent_info_impl", new_callable=AsyncMock, return_value=agents
    ), patch_import_object_context(
        ars, "fetch_draft_agent_mine_metadata", return_value=meta_by_id
    ), patch_import_object_context(
        ars, "list_agent_repository_by_agent_ids", return_value=[]
    ):
        result = await ars.list_my_editable_agents_impl(
            tenant_id="tenant_a",
            user_id="user_a",
            ownership="created",
            page=1,
            page_size=6,
            new_agent_padding=True,
        )

    assert result["items"][0]["agent_id"] == 1
    assert result["pagination"]["total"] == 1


@pytest.mark.asyncio
async def test_list_my_editable_agents_impl_filters_by_search_before_pagination():
    agents = [
        _list_all_agent_record(agent_id=1, display_name="Alpha Agent"),
        _list_all_agent_record(agent_id=2, display_name="Beta Agent"),
        _list_all_agent_record(agent_id=3, display_name="Gamma Agent"),
    ]
    meta_by_id = {
        1: _mine_metadata_record(agent_id=1, created_by="user_a"),
        2: _mine_metadata_record(agent_id=2, created_by="user_a"),
        3: _mine_metadata_record(agent_id=3, created_by="user_a"),
    }

    with patch_import_object_context(
        ars, "list_all_agent_info_impl", new_callable=AsyncMock, return_value=agents
    ), patch_import_object_context(
        ars, "fetch_draft_agent_mine_metadata", return_value=meta_by_id
    ), patch_import_object_context(
        ars, "list_agent_repository_by_agent_ids", return_value=[]
    ):
        result = await ars.list_my_editable_agents_impl(
            tenant_id="tenant_a",
            user_id="user_a",
            ownership="all",
            page=1,
            page_size=10,
            search="beta",
        )

    assert [item["agent_id"] for item in result["items"]] == [2]
    assert result["pagination"]["total"] == 1


@pytest.mark.asyncio
async def test_list_my_editable_agents_impl_searches_structured_and_listing_tags():
    agents = [
        _list_all_agent_record(agent_id=1, display_name="Alpha Agent"),
        _list_all_agent_record(agent_id=2, display_name="Beta Agent"),
    ]
    meta_by_id = {
        1: _mine_metadata_record(agent_id=1, created_by="user_a"),
        2: _mine_metadata_record(agent_id=2, created_by="user_a"),
    }
    repository_records = [
        {
            "agent_id": 2,
            "agent_repository_id": 22,
            "status": "shared",
            "tags": ["Published Category"],
        }
    ]

    with patch_import_object_context(
        ars, "list_all_agent_info_impl", new_callable=AsyncMock, return_value=agents
    ), patch_import_object_context(
        ars, "fetch_draft_agent_mine_metadata", return_value=meta_by_id
    ), patch_import_object_context(
        ars,
        "list_agent_repository_by_agent_ids",
        return_value=repository_records,
    ), patch_import_object_context(
        ars,
        "_merge_agent_tag_values",
        return_value={1: ["Structured Finance"], 2: ["Published Category"]},
    ):
        structured_result = await ars.list_my_editable_agents_impl(
            tenant_id="tenant_a",
            user_id="user_a",
            search="finance",
        )
        listing_result = await ars.list_my_editable_agents_impl(
            tenant_id="tenant_a",
            user_id="user_a",
            search="category",
        )

    assert [item["agent_id"] for item in structured_result["items"]] == [1]
    assert [item["agent_id"] for item in listing_result["items"]] == [2]


@pytest.mark.asyncio
async def test_list_my_editable_agents_impl_searches_localized_structured_tags():
    agents = [
        _list_all_agent_record(agent_id=1, display_name="Alpha Agent"),
        _list_all_agent_record(agent_id=2, display_name="Beta Agent"),
    ]
    meta_by_id = {
        1: _mine_metadata_record(agent_id=1, created_by="user_a"),
        2: _mine_metadata_record(agent_id=2, created_by="user_a"),
    }

    with patch_import_object_context(
        ars, "list_all_agent_info_impl", new_callable=AsyncMock, return_value=agents
    ), patch_import_object_context(
        ars, "fetch_draft_agent_mine_metadata", return_value=meta_by_id
    ), patch_import_object_context(
        ars, "list_agent_repository_by_agent_ids", return_value=[]
    ), patch_import_object_context(
        ars, "_merge_agent_tag_values", return_value={1: [], 2: []}
    ), patch_import_object_context(
        ars,
        "_find_agent_ids_matching_any_tag_predicate",
        return_value={"2"},
    ):
        result = await ars.list_my_editable_agents_impl(
            tenant_id="tenant_a",
            user_id="user_a",
            search="智能体类别",
            search_tag_predicates=[object()],
        )

    assert [item["agent_id"] for item in result["items"]] == [2]


@pytest.mark.asyncio
async def test_list_my_editable_agents_impl_includes_tags_without_search():
    agents = [_list_all_agent_record(agent_id=1, display_name="Alpha Agent")]
    meta_by_id = {1: _mine_metadata_record(agent_id=1, created_by="user_a")}

    with patch_import_object_context(
        ars, "list_all_agent_info_impl", new_callable=AsyncMock, return_value=agents
    ), patch_import_object_context(
        ars, "fetch_draft_agent_mine_metadata", return_value=meta_by_id
    ), patch_import_object_context(
        ars, "list_agent_repository_by_agent_ids", return_value=[]
    ), patch_import_object_context(
        ars, "_merge_agent_tag_values", return_value={1: ["Analyst"]}
    ):
        result = await ars.list_my_editable_agents_impl(
            tenant_id="tenant_a",
            user_id="user_a",
        )

    assert result["items"][0]["tags"] == ["Analyst"]


@pytest.mark.asyncio
async def test_list_my_editable_agents_impl_rejects_invalid_ownership():
    with patch_import_object_context(
        ars, "list_all_agent_info_impl", new_callable=AsyncMock
    ) as mock_list_all:
        with pytest.raises(ValueError, match="Invalid ownership filter"):
            await ars.list_my_editable_agents_impl(
                tenant_id="tenant_a",
                user_id="user_a",
                ownership="invalid",
            )

    mock_list_all.assert_not_called()


@pytest.fixture
def mock_status_update_deps():
    with patch_import_object_context(ars, "get_user_tenant_by_user_id") as mock_get_role, patch_import_object_context(
        ars, "get_agent_repository_by_id"
    ) as mock_get_by_id, patch_import_object_context(
        ars, "update_agent_repository_status_by_id"
    ) as mock_update_status, patch_import_object_context(
        ars, "reset_agent_repository_status"
    ) as mock_reset_status:
        yield {
            "get_user_role": mock_get_role,
            "get_by_id": mock_get_by_id,
            "update_status": mock_update_status,
            "reset_status": mock_reset_status,
        }


def test_reset_repository_peer_statuses_pending_review_also_clears_rejected():
    with patch_import_object_context(ars, "reset_agent_repository_status") as mock_reset:
        ars._reset_repository_peer_statuses(
            agent_repository_id=1,
            agent_id=10,
            status="pending_review",
            publisher_tenant_id="tenant_a",
        )

    mock_reset.assert_has_calls(_pending_review_reset_calls())


def test_reset_repository_peer_statuses_non_pending_single_reset():
    with patch_import_object_context(ars, "reset_agent_repository_status") as mock_reset:
        ars._reset_repository_peer_statuses(
            agent_repository_id=1,
            agent_id=10,
            status="shared",
            publisher_tenant_id="tenant_a",
        )

    mock_reset.assert_called_once_with(
        agent_repository_id=1,
        agent_id=10,
        status="shared",
        publisher_tenant_id="tenant_a",
    )


def test_update_status_su_pending_review_to_shared(mock_status_update_deps):
    deps = mock_status_update_deps
    deps["get_user_role"].return_value = {"user_role": "SU"}
    record = _repository_record(status="pending_review")
    deps["get_by_id"].return_value = record
    service = types.ModuleType("management.services.repository.reviews")
    service.save_submission = MagicMock(return_value={"review_id": "41", "status": "pending_review"})
    service.decide_legacy_review = MagicMock(return_value={"review_id": "41", "status": "approved"})
    with patch.dict(sys.modules, {"management.services.repository.reviews": service}):
        result = ars.update_agent_repository_status_impl(agent_repository_id=1, status="shared", user_id="user_a", tenant_id="tenant_a")
    assert result["review_id"] == "41"
    deps["update_status"].assert_not_called()
    deps["reset_status"].assert_not_called()
    service.decide_legacy_review.assert_called_once()
    assert service.decide_legacy_review.call_args.args[0:2] == ("agent", 1)


def test_update_status_su_pending_review_to_rejected(mock_status_update_deps):
    deps = mock_status_update_deps
    deps["get_user_role"].return_value = {"user_role": "SU"}
    record = _repository_record(status="pending_review")
    deps["get_by_id"].return_value = record
    service = types.ModuleType("management.services.repository.reviews")
    service.save_submission = MagicMock(return_value={"review_id": "41", "status": "pending_review"})
    service.decide_legacy_review = MagicMock(return_value={"review_id": "41", "status": "approved"})
    with patch.dict(sys.modules, {"management.services.repository.reviews": service}):
        result = ars.update_agent_repository_status_impl(agent_repository_id=1, status="rejected", user_id="user_a", tenant_id="tenant_a")
    assert result["review_id"] == "41"
    deps["update_status"].assert_not_called()
    deps["reset_status"].assert_not_called()
    service.decide_legacy_review.assert_called_once()
    assert service.decide_legacy_review.call_args.args[0:2] == ("agent", 1)


def test_update_status_su_shared_to_not_shared(mock_status_update_deps):
    deps = mock_status_update_deps
    deps["get_user_role"].return_value = {"user_role": "SU"}
    record = _repository_record(status="shared")
    deps["get_by_id"].side_effect = [record, {**record, "status": "not_shared"}]
    deps["update_status"].return_value = 1

    result = ars.update_agent_repository_status_impl(
        agent_repository_id=1,
        status="not_shared",
        user_id="su_user",
        tenant_id="tenant_a",
    )

    assert result["status"] == "not_shared"


def test_update_status_su_invalid_transition(mock_status_update_deps):
    deps = mock_status_update_deps
    deps["get_user_role"].return_value = {"user_role": "SU"}
    deps["get_by_id"].return_value = _repository_record(status="not_shared")

    with pytest.raises(ValueError, match="Invalid status transition"):
        ars.update_agent_repository_status_impl(
            agent_repository_id=1,
            status="shared",
            user_id="su_user",
            tenant_id="tenant_a",
        )


def test_update_status_admin_tenant_mismatch(mock_status_update_deps):
    deps = mock_status_update_deps
    deps["get_user_role"].return_value = {"user_role": "ADMIN"}
    deps["get_by_id"].return_value = _repository_record(
        status="not_shared",
        publisher_tenant_id="other_tenant",
    )

    with pytest.raises(UnauthorizedError, match="Not authorized"):
        ars.update_agent_repository_status_impl(
            agent_repository_id=1,
            status="pending_review",
            user_id="admin_user",
            tenant_id="tenant_a",
        )


def test_update_status_admin_not_shared_to_pending_review(mock_status_update_deps):
    deps = mock_status_update_deps
    deps["get_user_role"].return_value = {"user_role": "ADMIN"}
    record = _repository_record(status="not_shared")
    deps["get_by_id"].return_value = record
    service = types.ModuleType("management.services.repository.reviews")
    service.save_submission = MagicMock(return_value={"review_id": "41", "status": "pending_review"})
    service.decide_legacy_review = MagicMock(return_value={"review_id": "41", "status": "approved"})
    with patch.dict(sys.modules, {"management.services.repository.reviews": service}):
        result = ars.update_agent_repository_status_impl(agent_repository_id=1, status="pending_review", user_id="user_a", tenant_id="tenant_a")
    assert result["review_id"] == "41"
    deps["update_status"].assert_not_called()
    deps["reset_status"].assert_not_called()
    assert service.save_submission.call_args.args[:4] == ("agent", 10, "tenant_a", "user_a")
    assert service.save_submission.call_args.kwargs["repository_id"] == 1


def test_update_status_admin_rejected_to_pending_review(mock_status_update_deps):
    deps = mock_status_update_deps
    deps["get_user_role"].return_value = {"user_role": "ADMIN"}
    record = _repository_record(status="rejected")
    deps["get_by_id"].return_value = record
    service = types.ModuleType("management.services.repository.reviews")
    service.save_submission = MagicMock(return_value={"review_id": "41", "status": "pending_review"})
    service.decide_legacy_review = MagicMock(return_value={"review_id": "41", "status": "approved"})
    with patch.dict(sys.modules, {"management.services.repository.reviews": service}):
        result = ars.update_agent_repository_status_impl(agent_repository_id=1, status="pending_review", user_id="user_a", tenant_id="tenant_a")
    assert result["review_id"] == "41"
    deps["update_status"].assert_not_called()
    deps["reset_status"].assert_not_called()
    assert service.save_submission.call_args.args[:4] == ("agent", 10, "tenant_a", "user_a")
    assert service.save_submission.call_args.kwargs["repository_id"] == 1


def test_update_status_admin_pending_review_to_shared(mock_status_update_deps):
    deps = mock_status_update_deps
    deps["get_user_role"].return_value = {"user_role": "ADMIN"}
    record = _repository_record(status="pending_review")
    deps["get_by_id"].return_value = record
    service = types.ModuleType("management.services.repository.reviews")
    service.save_submission = MagicMock(return_value={"review_id": "41", "status": "pending_review"})
    service.decide_legacy_review = MagicMock(return_value={"review_id": "41", "status": "approved"})
    with patch.dict(sys.modules, {"management.services.repository.reviews": service}):
        result = ars.update_agent_repository_status_impl(agent_repository_id=1, status="shared", user_id="user_a", tenant_id="tenant_a")
    assert result["review_id"] == "41"
    deps["update_status"].assert_not_called()
    deps["reset_status"].assert_not_called()
    service.decide_legacy_review.assert_called_once()
    assert service.decide_legacy_review.call_args.args[0:2] == ("agent", 1)


def test_update_status_admin_pending_review_to_rejected(mock_status_update_deps):
    deps = mock_status_update_deps
    deps["get_user_role"].return_value = {"user_role": "ADMIN"}
    record = _repository_record(status="pending_review")
    deps["get_by_id"].return_value = record
    service = types.ModuleType("management.services.repository.reviews")
    service.save_submission = MagicMock(return_value={"review_id": "41", "status": "pending_review"})
    service.decide_legacy_review = MagicMock(return_value={"review_id": "41", "status": "approved"})
    with patch.dict(sys.modules, {"management.services.repository.reviews": service}):
        result = ars.update_agent_repository_status_impl(agent_repository_id=1, status="rejected", user_id="user_a", tenant_id="tenant_a")
    assert result["review_id"] == "41"
    deps["update_status"].assert_not_called()
    deps["reset_status"].assert_not_called()
    service.decide_legacy_review.assert_called_once()
    assert service.decide_legacy_review.call_args.args[0:2] == ("agent", 1)


def test_update_status_admin_review_tenant_mismatch(mock_status_update_deps):
    deps = mock_status_update_deps
    deps["get_user_role"].return_value = {"user_role": "ADMIN"}
    deps["get_by_id"].return_value = _repository_record(
        status="pending_review",
        publisher_tenant_id="other_tenant",
    )

    with pytest.raises(UnauthorizedError, match="Not authorized"):
        ars.update_agent_repository_status_impl(
            agent_repository_id=1,
            status="shared",
            user_id="admin_user",
            tenant_id="tenant_a",
        )


def test_update_status_admin_pending_review_to_not_shared(mock_status_update_deps):
    deps = mock_status_update_deps
    deps["get_user_role"].return_value = {"user_role": "ADMIN"}
    record = _repository_record(status="pending_review")
    deps["get_by_id"].side_effect = [record, {**record, "status": "not_shared"}]
    deps["update_status"].return_value = 1

    result = ars.update_agent_repository_status_impl(
        agent_repository_id=1,
        status="not_shared",
        user_id="admin_user",
        tenant_id="tenant_a",
    )

    assert result["status"] == "not_shared"
    deps["update_status"].assert_called_once_with(
        repository_id=1,
        status="not_shared",
        user_id="admin_user",
        filter_publisher_tenant_id="tenant_a",
        publisher_tenant_id=None,
        publisher_user_id=None,
        submitted_by=None,
        content=None,
    )


def test_update_status_dev_publisher_user_mismatch(mock_status_update_deps):
    deps = mock_status_update_deps
    deps["get_user_role"].return_value = {"user_role": "DEV"}
    deps["get_by_id"].return_value = _repository_record(
        status="not_shared",
        publisher_user_id="other_user",
    )

    with pytest.raises(UnauthorizedError, match="Not authorized"):
        ars.update_agent_repository_status_impl(
            agent_repository_id=1,
            status="pending_review",
            user_id="dev_user",
            tenant_id="tenant_a",
        )


def test_update_status_dev_valid_transition(mock_status_update_deps):
    deps = mock_status_update_deps
    deps["get_user_role"].return_value = {"user_role": "DEV"}
    record = _repository_record(
        status="rejected",
        publisher_user_id="dev_user",
    )
    deps["get_by_id"].side_effect = [record, {**record, "status": "not_shared"}]
    deps["update_status"].return_value = 1

    result = ars.update_agent_repository_status_impl(
        agent_repository_id=1,
        status="not_shared",
        user_id="dev_user",
        tenant_id="tenant_a",
    )

    assert result["status"] == "not_shared"


def test_update_status_user_role_rejected(mock_status_update_deps):
    deps = mock_status_update_deps
    deps["get_user_role"].return_value = {"user_role": "USER"}
    deps["get_by_id"].return_value = _repository_record(status="not_shared")

    with pytest.raises(UnauthorizedError, match="not authorized"):
        ars.update_agent_repository_status_impl(
            agent_repository_id=1,
            status="pending_review",
            user_id="regular_user",
            tenant_id="tenant_a",
        )


def test_update_status_same_status_noop(mock_status_update_deps):
    deps = mock_status_update_deps
    deps["get_user_role"].return_value = {"user_role": "ADMIN"}
    record = _repository_record(status="shared")
    deps["get_by_id"].return_value = record
    service = types.ModuleType("management.services.repository.reviews")
    service.save_submission = MagicMock(return_value={"review_id": "41", "status": "pending_review"})
    service.decide_legacy_review = MagicMock(return_value={"review_id": "41", "status": "approved"})
    with patch.dict(sys.modules, {"management.services.repository.reviews": service}):
        result = ars.update_agent_repository_status_impl(agent_repository_id=1, status="shared", user_id="user_a", tenant_id="tenant_a")
    assert result["review_id"] == "41"
    deps["update_status"].assert_not_called()
    deps["reset_status"].assert_not_called()
    service.decide_legacy_review.assert_called_once()
    assert service.decide_legacy_review.call_args.args[0:2] == ("agent", 1)


def test_update_status_uses_official_fallback_listing(mock_status_update_deps):
    deps = mock_status_update_deps
    deps["get_user_role"].return_value = {"user_role": "SU"}
    record = _repository_record(status="shared")
    deps["get_by_id"].return_value = record
    service = types.ModuleType("management.services.repository.reviews")
    service.save_submission = MagicMock(return_value={"review_id": "41", "status": "pending_review"})
    service.decide_legacy_review = MagicMock(return_value={"review_id": "41", "status": "approved"})
    with patch.dict(sys.modules, {"management.services.repository.reviews": service}):
        result = ars.update_agent_repository_status_impl(agent_repository_id=1, status="shared", user_id="user_a", tenant_id="tenant_a")
    assert result["review_id"] == "41"
    deps["update_status"].assert_not_called()
    deps["reset_status"].assert_not_called()
    service.decide_legacy_review.assert_called_once()
    assert service.decide_legacy_review.call_args.args[0:2] == ("agent", 1)


def test_check_repository_import_precheck_rejects_snapshotless_listing():
    record = _repository_record(agent_repository_id=42, status="shared")

    with patch_import_object_context(ars, "get_agent_repository_by_id", return_value=record):
        with pytest.raises(ValueError, match="Repository listing has no agent snapshot"):
            ars.check_repository_import_precheck_impl(42, "tenant_a")


@pytest.mark.asyncio
async def test_import_agent_from_repository_rejects_missing_listing():
    with patch_import_object_context(ars, "get_agent_repository_by_id", return_value=None):
        with pytest.raises(ValueError, match="Repository listing not found"):
            await ars.import_agent_from_repository_impl(
                agent_repository_id=42,
                tenant_id="tenant_a",
                authorization="Bearer token",
            user_id="user_a",
            )


@pytest.mark.asyncio
async def test_import_agent_from_repository_rejects_snapshotless_listing():
    record = _repository_record(agent_repository_id=42, status="shared")

    with patch_import_object_context(ars, "get_agent_repository_by_id", return_value=record):
        with pytest.raises(ValueError, match="Repository listing has no agent snapshot"):
            await ars.import_agent_from_repository_impl(
                agent_repository_id=42,
                tenant_id="tenant_a",
                authorization="Bearer token",
            user_id="user_a",
            )


@pytest.mark.parametrize("status", ["pending_review", "rejected", "not_shared"])
def test_import_agent_from_repository_rejects_non_shared_listing_before_snapshot_copy(
    status,
):
    record = _repository_record(
        agent_repository_id=42,
        status=status,
        publisher_tenant_id="tenant_source",
    )

    with patch_import_object_context(ars, "ENABLE_CROSS_TENANT_RESOURCE_REPOSITORY", True), \
        patch_import_object_context(ars, "get_agent_repository_by_id", return_value=record), \
        patch_import_object_context(ars, "import_agent_impl", new_callable=AsyncMock) as mock_import:
        with pytest.raises(ValueError, match="not available for import"):
            asyncio.run(
                ars.import_agent_from_repository_impl(
                    agent_repository_id=42,
                    tenant_id="tenant_target",
                    authorization="Bearer token",
                    user_id="target-user",
                )
            )

    mock_import.assert_not_awaited()


def test_list_official_agent_management_marks_records_as_official():
    records = [_repository_record(agent_repository_id=42, status="shared")]

    with patch_import_object_context(ars, "list_agent_repository_summaries", return_value=records) as mock_list:
        result = ars.list_official_agent_management_impl()

    mock_list.assert_called_once_with(
        publisher_tenant_id=ars.SYSTEM_TENANT_ID,
        status="shared",
    )
    assert result == [
        {
            **records[0],
            "publisher_tenant_id": ars.SYSTEM_TENANT_ID,
        }
    ]


def test_delete_official_agent_removes_bundle_sources_and_listing(tmp_path):
    bundle_dir = tmp_path / "medical-assistant"
    bundle_dir.mkdir()
    (bundle_dir / "agent.json").write_text("{}", encoding="utf-8")
    nested_dir = tmp_path / "nested"
    nested_dir.mkdir()
    nested_json = nested_dir / "medical-assistant.json"
    nested_zip = nested_dir / "medical-assistant.zip"
    nested_json.write_text("{}", encoding="utf-8")
    nested_zip.write_bytes(b"zip")
    record = {
        **_repository_record(
            agent_repository_id=42,
            publisher_tenant_id=ars.SYSTEM_TENANT_ID,
        ),
        "name": "medical-assistant",
        "agent_info_json": {"agent_info": {"10": {}, "child": {}, "11": {}}},
    }

    with patch("contracts.constants.environment.OFFICIAL_AGENTS_PATH", str(tmp_path)), patch_import_object_context(
        ars, "get_agent_repository_by_id", return_value=record
    ), patch_import_object_context(ars, "delete_agent_by_id") as mock_delete_agent, patch_import_object_context(
        ars, "soft_delete_agent_repository_record", return_value=1
    ) as mock_soft_delete:
        result = ars.delete_official_agent_impl(42, "su_user")

    assert not bundle_dir.exists()
    assert not nested_json.exists()
    assert not nested_zip.exists()
    mock_delete_agent.assert_has_calls([
        call(10, ars.SYSTEM_TENANT_ID, "su_user"),
        call(11, ars.SYSTEM_TENANT_ID, "su_user"),
    ])
    mock_soft_delete.assert_called_once_with(
        42,
        publisher_tenant_id=ars.SYSTEM_TENANT_ID,
        user_id="su_user",
    )
    assert result["preserved_tenant_copies"] is True
    assert result["deleted_bundle_paths"]


def test_delete_official_agent_rejects_missing_listing():
    with patch_import_object_context(ars, "get_agent_repository_by_id", return_value=None):
        with pytest.raises(ValueError, match="Official agent repository listing not found"):
            ars.delete_official_agent_impl(42, "su_user")


@pytest.mark.parametrize("name", ["", ".", "..", "nested/name", r"nested\\name"])
def test_delete_official_agent_rejects_invalid_bundle_name(name):
    record = {
        **_repository_record(
            agent_repository_id=42,
            publisher_tenant_id=ars.SYSTEM_TENANT_ID,
        ),
        "name": name,
    }

    with patch_import_object_context(ars, "get_agent_repository_by_id", return_value=record):
        with pytest.raises(ValueError, match="Official agent bundle name is invalid"):
            ars.delete_official_agent_impl(42, "su_user")


def test_delete_official_agent_rejects_already_deleted_listing(tmp_path):
    record = {
        **_repository_record(
            agent_repository_id=42,
            publisher_tenant_id=ars.SYSTEM_TENANT_ID,
        ),
        "name": "medical-assistant",
    }

    with patch("contracts.constants.environment.OFFICIAL_AGENTS_PATH", str(tmp_path)), patch_import_object_context(
        ars, "get_agent_repository_by_id", return_value=record
    ), patch_import_object_context(
        ars, "soft_delete_agent_repository_record", return_value=0
    ):
        with pytest.raises(ValueError, match="Official agent repository listing was already deleted"):
            ars.delete_official_agent_impl(42, "su_user")


def test_list_repository_listings_includes_submitted_by():
    records = [
        {
            **_repository_record(
                agent_repository_id=11,
                agent_id=30,
                status="pending_review",
            ),
            "submitted_by": "reviewer@example.com",
            "content": "Please review this listing",
        }
    ]

    with patch_import_object_context(ars, "list_agent_repository_summaries", return_value=records):
        result = ars.list_agent_repository_listings_impl(
            "tenant_a",
            status="pending_review",
        )

    assert result["items"][0]["submitted_by"] == "reviewer@example.com"
    assert result["items"][0]["content"] == "Please review this listing"
    assert result["pagination"]["total"] == 1


def test_get_agent_repository_listing_detail_impl_scopes_by_tenant():
    record = {
        **_repository_record(agent_repository_id=42),
        "agent_info_json": {
            "agent_id": 10,
            "agent_info": {"10": {"model_name": "gpt", "prompt": "help", "tools": []}},
            "mcp_info": [],
        },
        "icon_url": None,
        "version_name": "v1",
        "version_no": 3,
        "downloads": 0,
        "create_time": None,
    }

    with patch_import_object_context(
        ars,
        "get_agent_repository_by_id",
        return_value=record,
    ) as mock_get:
        result = ars.get_agent_repository_listing_detail_impl(42, "tenant_a")

    mock_get.assert_called_once_with(42, "tenant_a")
    assert result["agent_repository_id"] == 42
    assert result["version_no"] == 3


def test_get_agent_repository_listing_detail_impl_not_found_for_other_tenant():
    with patch_import_object_context(
        ars,
        "get_agent_repository_by_id",
        return_value=None,
    ):
        with pytest.raises(ValueError, match="Repository listing not found"):
            ars.get_agent_repository_listing_detail_impl(42, "tenant_a")


def test_resolve_submitter_email_uses_user_tenant_email():
    with patch_import_object_context(
        ars,
        "get_user_tenant_by_user_id",
        return_value={"user_email": "  dev@example.com "},
    ):
        assert ars._resolve_submitter_email("user_a") == "dev@example.com"


def test_count_tools_in_snapshot_single_agent():
    snapshot = {
        "agent_id": 1,
        "agent_info": {
            "1": {
                "agent_id": 1,
                "tools": [{"name": "tool_a"}, {"name": "tool_b"}],
            }
        },
        "mcp_info": [],
    }
    assert ars._count_tools_in_snapshot(snapshot) == 2


def test_count_tools_in_snapshot_multi_agent_bundle():
    snapshot = {
        "agent_id": 1,
        "agent_info": {
            "1": {"agent_id": 1, "tools": [{"name": "tool_a"}]},
            "2": {"agent_id": 2, "tools": [{"name": "tool_b"}, {"name": "tool_c"}]},
        },
        "mcp_info": [],
    }
    assert ars._count_tools_in_snapshot(snapshot) == 3


@pytest.mark.parametrize(
    "snapshot",
    [
        None,
        "invalid",
        {},
        {"agent_info": None},
        {"agent_info": {"1": "not-a-dict"}},
        {"agent_info": {"1": {"tools": "not-a-list"}}},
    ],
)
def test_count_tools_in_snapshot_invalid_input(snapshot):
    assert ars._count_tools_in_snapshot(snapshot) == 0


@pytest.mark.asyncio
async def test_build_repository_data_from_agent_merges_card_fields():
    card_fields = {
        "icon_url": None,
        "tags": [" 数据 ", "数据", "自定义标签"],
        "downloads": 10,
    }
    with patch_import_object_context(
        ars, "search_agent_info_by_agent_id", return_value={"name": "agent_one", "author": "author@example.com"}
    ), patch_import_object_context(
        ars, "_validate_create_listing_permission"
    ), patch_import_object_context(
        ars, "_build_agent_info_json", new_callable=AsyncMock, return_value={
            "agent_id": 1,
            "agent_info": {"1": {"agent_id": 1}},
            "mcp_info": [],
        }
    ), patch_import_object_context(
        ars, "search_version_by_version_no", return_value={"version_name": "v1"}
    ), patch_import_object_context(
        ars, "_resolve_submitter_email", return_value="submitter@example.com"
    ):
        repository_data = await ars._build_repository_data_from_agent(
            agent_id=1,
            tenant_id="tenant_a",
            user_id="user_a",
            version_no=1,
            card_fields=card_fields,
        )

    assert repository_data["icon_url"] is None
    assert repository_data["tags"] == ["数据", "自定义标签"]
    assert repository_data["downloads"] == 10
    assert repository_data["tool_count"] == 0


@pytest.mark.asyncio
async def test_build_repository_data_from_agent_computes_tool_count():
    agent_info_json = {
        "agent_id": 1,
        "agent_info": {
            "1": {"agent_id": 1, "tools": [{"name": "tool_a"}, {"name": "tool_b"}]},
            "2": {"agent_id": 2, "tools": [{"name": "tool_c"}]},
        },
        "mcp_info": [],
    }
    with patch_import_object_context(
        ars, "search_agent_info_by_agent_id", return_value={"name": "agent_one", "author": "author@example.com"}
    ), patch_import_object_context(
        ars, "_validate_create_listing_permission"
    ), patch_import_object_context(
        ars, "_build_agent_info_json", new_callable=AsyncMock, return_value=agent_info_json
    ), patch_import_object_context(
        ars, "search_version_by_version_no", return_value={"version_name": "v1"}
    ), patch_import_object_context(
        ars, "_resolve_submitter_email", return_value="submitter@example.com"
    ):
        repository_data = await ars._build_repository_data_from_agent(
            agent_id=1,
            tenant_id="tenant_a",
            user_id="user_a",
            version_no=1,
        )

    assert repository_data["tool_count"] == 3


@pytest.mark.asyncio
async def test_build_repository_data_from_agent_card_fields_override_tool_count():
    agent_info_json = {
        "agent_id": 1,
        "agent_info": {"1": {"agent_id": 1, "tools": [{"name": "tool_a"}]}},
        "mcp_info": [],
    }
    with patch_import_object_context(
        ars, "search_agent_info_by_agent_id", return_value={"name": "agent_one", "author": "author@example.com"}
    ), patch_import_object_context(
        ars, "_validate_create_listing_permission"
    ), patch_import_object_context(
        ars, "_build_agent_info_json", new_callable=AsyncMock, return_value=agent_info_json
    ), patch_import_object_context(
        ars, "search_version_by_version_no", return_value={"version_name": "v1"}
    ), patch_import_object_context(
        ars, "_resolve_submitter_email", return_value="submitter@example.com"
    ):
        repository_data = await ars._build_repository_data_from_agent(
            agent_id=1,
            tenant_id="tenant_a",
            user_id="user_a",
            version_no=1,
            card_fields={"tool_count": 99},
        )

    assert repository_data["tool_count"] == 99


@pytest.mark.asyncio
async def test_build_repository_data_from_agent_sets_submitted_by():
    with patch_import_object_context(
        ars, "search_agent_info_by_agent_id", return_value={"name": "agent_one", "author": "author@example.com"}
    ), patch_import_object_context(
        ars, "_validate_create_listing_permission"
    ), patch_import_object_context(
        ars, "_build_agent_info_json", new_callable=AsyncMock, return_value={
            "agent_id": 1,
            "agent_info": {"1": {"agent_id": 1}},
            "mcp_info": [],
        }
    ), patch_import_object_context(
        ars, "search_version_by_version_no", return_value={"version_name": "v1"}
    ), patch_import_object_context(
        ars, "_resolve_submitter_email", return_value="submitter@example.com"
    ):
        repository_data = await ars._build_repository_data_from_agent(
            agent_id=1,
            tenant_id="tenant_a",
            user_id="user_a",
            version_no=1,
        )

    assert repository_data["submitted_by"] == "submitter@example.com"
    assert repository_data["status"] == "pending_review"


@pytest.mark.asyncio
async def test_create_agent_repository_listing_impl_success():
    service = types.ModuleType("management.services.repository.reviews")
    service.save_submission = MagicMock(return_value={"review_id": "41", "repository_id": None})
    payload = {"agent_id": 1, "version_no": 1, "name": "frozen", "status": "pending_review",
               "agent_info_json": {"agent_id": 1, "agent_info": {}, "mcp_info": []}}
    with patch.dict(sys.modules, {"management.services.repository.reviews": service}), patch_import_object_context(
        ars, "_build_repository_data_from_agent", new_callable=AsyncMock, return_value=payload
    ), patch_import_object_context(ars, "get_user_tenant_by_user_id", return_value={"user_role": "ADMIN"}), patch_import_object_context(
        ars, "insert_agent_repository_record"
    ) as insert, patch_import_object_context(ars, "update_agent_repository_by_id") as update:
        result = await ars.create_agent_repository_listing_impl(1, "tenant_a", "user_a", 1)
    assert result == {"review_id": "41", "repository_id": None}
    insert.assert_not_called()
    update.assert_not_called()
    assert service.save_submission.call_args.kwargs["version_no"] == 1
    assert service.save_submission.call_args.args[5]["agent_info_json"] == payload["agent_info_json"]


@pytest.mark.asyncio
async def test_create_agent_repository_listing_impl_updates_existing():
    service = types.ModuleType("management.services.repository.reviews")
    service.save_submission = MagicMock(return_value={"review_id": "41", "repository_id": None})
    payload = {"agent_id": 1, "version_no": 1, "name": "frozen", "status": "pending_review",
               "agent_info_json": {"agent_id": 1, "agent_info": {}, "mcp_info": []}}
    with patch.dict(sys.modules, {"management.services.repository.reviews": service}), patch_import_object_context(
        ars, "_build_repository_data_from_agent", new_callable=AsyncMock, return_value=payload
    ), patch_import_object_context(ars, "get_user_tenant_by_user_id", return_value={"user_role": "ADMIN"}), patch_import_object_context(
        ars, "insert_agent_repository_record"
    ) as insert, patch_import_object_context(ars, "update_agent_repository_by_id") as update:
        result = await ars.create_agent_repository_listing_impl(1, "tenant_a", "user_a", 1)
    assert result == {"review_id": "41", "repository_id": None}
    insert.assert_not_called()
    update.assert_not_called()
    assert service.save_submission.call_args.kwargs["version_no"] == 1
    assert service.save_submission.call_args.args[5]["agent_info_json"] == payload["agent_info_json"]


@pytest.mark.asyncio
async def test_create_agent_repository_listing_impl_accepts_draft_version():
    service = types.ModuleType("management.services.repository.reviews")
    service.save_submission = MagicMock(return_value={"review_id": "41", "repository_id": None})
    payload = {"agent_id": 1, "version_no": 0, "name": "frozen", "status": "pending_review",
               "agent_info_json": {"agent_id": 1, "agent_info": {}, "mcp_info": []}}
    with patch.dict(sys.modules, {"management.services.repository.reviews": service}), patch_import_object_context(
        ars, "_build_repository_data_from_agent", new_callable=AsyncMock, return_value=payload
    ), patch_import_object_context(ars, "get_user_tenant_by_user_id", return_value={"user_role": "ADMIN"}), patch_import_object_context(
        ars, "insert_agent_repository_record"
    ) as insert, patch_import_object_context(ars, "update_agent_repository_by_id") as update:
        result = await ars.create_agent_repository_listing_impl(1, "tenant_a", "user_a", 0)
    assert result == {"review_id": "41", "repository_id": None}
    insert.assert_not_called()
    update.assert_not_called()
    assert service.save_submission.call_args.kwargs["version_no"] == 0
    assert service.save_submission.call_args.args[5]["agent_info_json"] == payload["agent_info_json"]


@pytest.mark.asyncio
async def test_create_agent_repository_listing_impl_rejects_negative_version():
    with pytest.raises(ValueError, match="version_no must be >= 0"):
        await ars.create_agent_repository_listing_impl(
            agent_id=1,
            tenant_id="tenant_a",
            user_id="user_a",
            version_no=-1,
        )


def test_validate_create_listing_permission_admin():
    with patch_import_object_context(
        ars,
        "get_user_tenant_by_user_id",
        return_value={"user_role": "ADMIN", "user_email": "admin@example.com"},
    ):
        ars._validate_create_listing_permission(
            user_id="admin_user",
            agent_info={"author": "other@example.com"},
        )


def test_validate_create_listing_permission_dev_matching_created_by():
    with patch_import_object_context(
        ars,
        "get_user_tenant_by_user_id",
        return_value={"user_role": "DEV"},
    ):
        ars._validate_create_listing_permission(
            user_id="dev_user",
            agent_info={"created_by": "dev_user", "author": "other@example.com"},
        )


def test_validate_create_listing_permission_dev_mismatch():
    with patch_import_object_context(
        ars,
        "get_user_tenant_by_user_id",
        return_value={"user_role": "DEV"},
    ):
        with pytest.raises(UnauthorizedError, match="Not authorized"):
            ars._validate_create_listing_permission(
                user_id="dev_user",
                agent_info={"created_by": "other_user", "author": "dev@example.com"},
            )


def test_validate_create_listing_permission_user_rejected():
    with patch_import_object_context(
        ars,
        "get_user_tenant_by_user_id",
        return_value={"user_role": "USER", "user_email": "user@example.com"},
    ):
        with pytest.raises(UnauthorizedError, match="not authorized"):
            ars._validate_create_listing_permission(
                user_id="regular_user",
                agent_info={"author": "user@example.com"},
            )


def test_validate_create_listing_permission_su_rejected():
    with patch_import_object_context(
        ars,
        "get_user_tenant_by_user_id",
        return_value={"user_role": "SU", "user_email": "su@example.com"},
    ):
        with pytest.raises(UnauthorizedError, match="not authorized"):
            ars._validate_create_listing_permission(
                user_id="su_user",
                agent_info={"author": "su@example.com"},
            )


@pytest.mark.asyncio
async def test_create_listing_impl_rejects_unauthorized_before_export():
    with patch_import_object_context(
        ars,
        "get_user_tenant_by_user_id",
        return_value={"user_role": "USER", "user_email": "user@example.com"},
    ), patch_import_object_context(
        ars,
        "search_agent_info_by_agent_id",
        return_value={
            "name": "agent_one",
            "author": "user@example.com",
        },
    ), patch_import_object_context(
        ars, "_build_agent_info_json", new_callable=AsyncMock
    ) as mock_build_json:
        with pytest.raises(UnauthorizedError, match="not authorized"):
            await ars.create_agent_repository_listing_impl(
                agent_id=1,
                tenant_id="tenant_a",
                user_id="regular_user",
                version_no=1,
            )
        mock_build_json.assert_not_awaited()


def test_validate_create_payload_requires_agent_info_json():
    base = {
        "agent_id": 1,
        "version_no": 1,
        "name": "agent_one",
        "icon_url": None,
        "tags": ["营销"],
    }

    with pytest.raises(ValueError, match="agent_info_json"):
        ars._validate_create_payload(base)

    with pytest.raises(ValueError, match="agent_info_json must contain"):
        ars._validate_create_payload({
            **base,
            "agent_info_json": {"agent_id": 1},
        })


@pytest.mark.asyncio
async def test_build_repository_data_from_agent_includes_skills():
    SkillZipEntry = _consts_model_mock.SkillZipEntry

    _agent_db_mock.search_agent_info_by_agent_id.return_value = {
        "name": "agent_one",
        "display_name": "Agent One",
        "description": "desc",
        "author": "author",
    }
    _agent_service_mock.export_agent_dict_for_repository_impl.return_value = {
        "agent_id": 1,
        "agent_info": {
            "1": {
                "agent_id": 1,
                "name": "agent_one",
                "description": "desc",
                "business_description": "biz",
                "max_steps": 5,
                "provide_run_summary": False,
                "enabled": True,
                "tools": [],
                "managed_agents": [],
            }
        },
        "mcp_info": [],
    }
    _agent_service_mock.collect_skill_zip_entries.return_value = [
        SkillZipEntry(skill_name="SkillA", skill_zip_base64="abc=")
    ]
    _agent_version_db_mock.search_version_by_version_no.return_value = {
        "version_name": "v1.0"
    }

    with patch_import_object_context(
        ars,
        "get_user_tenant_by_user_id",
        return_value={"user_role": "ADMIN", "user_email": "admin@example.com"},
    ):
        result = await ars._build_repository_data_from_agent(
            agent_id=1,
            tenant_id="tenant_a",
            user_id="user_a",
            version_no=1,
        )

    assert result["agent_info_json"]["agent_id"] == 1
    assert result["agent_info_json"]["skills"][0]["skill_name"] == "SkillA"
    assert result["version_name"] == "v1.0"


@pytest.mark.asyncio
async def test_build_repository_data_from_agent_allows_asset_owner_sub_agent():
    _agent_db_mock.search_agent_info_by_agent_id.return_value = {
        "name": "agent_one",
        "display_name": "Agent One",
        "description": "desc",
        "author": "author",
    }
    _agent_service_mock.export_agent_dict_for_repository_impl.return_value = {
        "agent_id": 1,
        "agent_info": {
            "1": {
                "agent_id": 1,
                "tenant_id": "tenant_a",
                "name": "agent_one",
                "description": "desc",
                "business_description": "biz",
                "max_steps": 5,
                "provide_run_summary": False,
                "enabled": True,
                "tools": [],
                "managed_agents": [],
            },
            "2": {
                "agent_id": 2,
                "tenant_id": ASSET_OWNER_TENANT_ID,
                "name": "sub_owner_agent",
                "description": "desc",
                "business_description": "biz",
                "max_steps": 5,
                "provide_run_summary": False,
                "enabled": True,
                "tools": [],
                "managed_agents": [],
            },
        },
        "mcp_info": [],
    }
    _agent_service_mock.collect_skill_zip_entries.return_value = []
    _agent_version_db_mock.search_version_by_version_no.return_value = {
        "version_name": "v1.0"
    }

    with patch_import_object_context(
        ars,
        "get_user_tenant_by_user_id",
        return_value={"user_role": "ADMIN", "user_email": "admin@example.com"},
    ):
        repository_data = await ars._build_repository_data_from_agent(
            agent_id=1,
            tenant_id="tenant_a",
            user_id="user_a",
            version_no=1,
        )

    assert repository_data["agent_id"] == 1
    assert repository_data["status"] == "pending_review"


def test_list_repository_listings_includes_tool_count():
    records = [
        {
            **_repository_record(agent_repository_id=1, agent_id=10, status="shared"),
            "tool_count": 2,
        }
    ]

    with patch_import_object_context(
        ars, "list_agent_repository_summaries", return_value=records
    ), patch_import_object_context(
        ars,
        "sum_agent_repository_downloads_by_agent_ids",
        return_value={10: 0},
    ):
        result = ars.list_agent_repository_listings_impl("tenant_a", status="shared")

    assert result["items"][0]["tool_count"] == 2


def test_list_repository_listings_defaults_null_tool_count_to_zero():
    records = [_repository_record(agent_repository_id=1, agent_id=10, status="shared")]

    with patch_import_object_context(
        ars, "list_agent_repository_summaries", return_value=records
    ), patch_import_object_context(
        ars,
        "sum_agent_repository_downloads_by_agent_ids",
        return_value={10: 0},
    ):
        result = ars.list_agent_repository_listings_impl("tenant_a", status="shared")

    assert result["items"][0]["tool_count"] == 0


def test_list_repository_listings_returns_agent_level_download_totals():
    records = [
        {
            **_repository_record(agent_repository_id=1, agent_id=10),
            "downloads": 2,
        }
    ]

    with patch_import_object_context(
        ars, "list_agent_repository_summaries", return_value=records
    ), patch_import_object_context(
        ars,
        "sum_agent_repository_downloads_by_agent_ids",
        return_value={10: 7},
    ) as mock_sum:
        result = ars.list_agent_repository_listings_impl("tenant_a", status="shared")

    mock_sum.assert_called_once_with([10])
    assert result["items"][0]["downloads"] == 7


def test_list_repository_listings_sorts_by_displayed_copies_before_pagination():
    records = [
        _repository_record(agent_repository_id=1, agent_id=10),
        _repository_record(agent_repository_id=2, agent_id=20),
        _repository_record(agent_repository_id=3, agent_id=30),
        _repository_record(agent_repository_id=4, agent_id=40),
    ]

    with patch_import_object_context(
        ars, "list_agent_repository_summaries", return_value=records
    ), patch_import_object_context(
        ars, "sum_agent_repository_downloads_by_agent_ids", return_value={20: 7, 30: 7}
    ):
        first_page = ars.list_agent_repository_listings_impl(
            "tenant_a", status="shared", page_size=2, sort_by_downloads=True
        )
        second_page = ars.list_agent_repository_listings_impl(
            "tenant_a", status="shared", page=2, page_size=2, sort_by_downloads=True
        )

    assert [(item["agent_id"], item["downloads"]) for item in first_page["items"]] == [(30, 7), (20, 7)]
    assert [(item["agent_id"], item["downloads"]) for item in second_page["items"]] == [(40, 0), (10, 0)]


def test_get_agent_repository_listing_detail_returns_agent_level_downloads():
    record = {
        **_repository_record(agent_repository_id=42, agent_id=10),
        "agent_info_json": {
            "agent_id": 10,
            "agent_info": {"10": {"model_name": "gpt", "prompt": "help", "tools": []}},
            "mcp_info": [],
        },
        "icon_url": None,
        "version_name": "v1",
        "downloads": 2,
        "create_time": None,
    }

    with patch_import_object_context(
        ars,
        "get_agent_repository_by_id",
        return_value=record,
    ), patch_import_object_context(
        ars,
        "sum_agent_repository_downloads_by_agent_ids",
        return_value={10: 9},
    ) as mock_sum:
        result = ars.get_agent_repository_listing_detail_impl(42, "tenant_a")

    mock_sum.assert_called_once_with([10])
    assert result["downloads"] == 9


@pytest.mark.asyncio
async def test_list_my_editable_agents_includes_agent_level_downloads():
    agents = [_list_all_agent_record(agent_id=1, permission="EDIT")]
    meta_by_id = {1: _mine_metadata_record(agent_id=1, created_by="user_a")}

    with patch_import_object_context(
        ars, "list_all_agent_info_impl", new_callable=AsyncMock, return_value=agents
    ), patch_import_object_context(
        ars, "fetch_draft_agent_mine_metadata", return_value=meta_by_id
    ), patch_import_object_context(
        ars, "list_agent_repository_by_agent_ids", return_value=[]
    ), patch_import_object_context(
        ars,
        "sum_agent_repository_downloads_by_agent_ids",
        return_value={1: 12},
    ) as mock_sum:
        result = await ars.list_my_editable_agents_impl(
            tenant_id="tenant_a",
            user_id="user_a",
            ownership="all",
        )

    mock_sum.assert_called_once_with([1])
    assert result["items"][0]["downloads"] == 12


@pytest.mark.asyncio
async def test_check_repository_import_precheck_loads_official_bundle_from_fallback_tenant():
    record = {
        **_repository_record(
            agent_repository_id=42,
            status="shared",
            publisher_tenant_id=ars.SYSTEM_TENANT_ID,
        ),
        "name": "medical-assistant",
        "display_name": "  ",
    }
    bundle = types.SimpleNamespace(name="medical-assistant")
    precheck = MagicMock()
    precheck.model_dump.return_value = {"agent_repository_id": 42, "has_abnormal": False}

    with patch_import_object_context(
        ars,
        "get_agent_repository_by_id",
        side_effect=[None, record],
    ) as get_record:
        with patch_import_context(
            "management.services.repository.agent.official._load_bundle",
            return_value=bundle,
        ) as load_bundle:
            with patch_import_object_context(
                ars,
                "build_repository_import_precheck",
                return_value=precheck,
            ) as build_precheck:
                result = ars.check_repository_import_precheck_impl(42, "tenant_a", language="en")

    assert result == {"agent_repository_id": 42, "has_abnormal": False}
    assert get_record.call_args_list == [
        call(42, "tenant_a"),
        call(42, ars.SYSTEM_TENANT_ID),
    ]
    load_bundle.assert_called_once_with("medical-assistant")
    build_precheck.assert_called_once_with(
        agent_repository_id=42,
        display_name="medical-assistant",
        snapshot=bundle,
        tenant_id="tenant_a",
        require_kb_embedding_model=True,
        language="en",
    )


def test_check_repository_import_precheck_rejects_missing_official_bundle():
    record = {
        **_repository_record(
            agent_repository_id=42,
            status="shared",
            publisher_tenant_id=ars.SYSTEM_TENANT_ID,
        ),
        "name": "missing-agent",
    }

    with patch_import_object_context(ars, "get_agent_repository_by_id", side_effect=[None, record]):
        with patch_import_context("management.services.repository.agent.official._load_bundle", return_value=None):
            with pytest.raises(ValueError, match="Official agent bundle not found: missing-agent"):
                ars.check_repository_import_precheck_impl(42, "tenant_a")


@pytest.mark.asyncio
async def test_import_agent_from_repository_installs_official_bundle_from_fallback_tenant():
    record = {
        **_repository_record(
            agent_repository_id=42,
            agent_id=10,
            status="shared",
            publisher_tenant_id=ars.SYSTEM_TENANT_ID,
        ),
        "name": "medical-assistant",
    }
    install_result = types.SimpleNamespace(status="success", message=None, agent_id=100)

    with patch_import_object_context(ars, "get_agent_repository_by_id", side_effect=[None, record]) as get_record:
        with patch_import_context(
            "management.services.repository.agent.official.install_official_agents",
            new_callable=AsyncMock,
            return_value=[install_result],
        ) as install:
            with patch_import_object_context(ars, "increment_agent_repository_downloads", return_value=1) as increment:
                result = await ars.import_agent_from_repository_impl(
                    agent_repository_id=42,
                    tenant_id="tenant_a",
                    authorization="Bearer token",
                    user_id="user_a",
                    model_ids={"language": 1},
                    embedding_model_ids={"embedding": 2},
                    skill_resolutions=[{"skill_name": "skill", "action": "reuse"}],
                    language="en",
                )

    assert result == {10: 100}
    assert get_record.call_args_list == [
        call(42, "tenant_a"),
        call(42, ars.SYSTEM_TENANT_ID),
    ]
    install.assert_awaited_once_with(
        ["medical-assistant"],
        tenant_id="tenant_a",
        user_id="user_a",
        authorization="Bearer token",
        model_ids={"language": 1},
        embedding_model_ids={"embedding": 2},
        skill_resolutions=[{"skill_name": "skill", "action": "reuse"}],
        knowledge_base_resolutions=None,
        language="en",
    )
    increment.assert_called_once_with(42)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "message", "expected_message"),
    [
        ("needs_model", "Select a model", "Select a model"),
        ("failed", "Install failed", "Install failed"),
        ("not_found", "Bundle missing", "Bundle missing"),
    ],
)
async def test_import_agent_from_repository_rejects_failed_official_install(
    status, message, expected_message
):
    record = {
        **_repository_record(
            agent_repository_id=42,
            status="shared",
            publisher_tenant_id=ars.SYSTEM_TENANT_ID,
        ),
        "name": "medical-assistant",
    }
    install_result = types.SimpleNamespace(status=status, message=message, agent_id=None)

    with patch_import_object_context(ars, "get_agent_repository_by_id", side_effect=[None, record]):
        with patch_import_context(
            "management.services.repository.agent.official.install_official_agents",
            new_callable=AsyncMock,
            return_value=[install_result],
        ):
            with patch_import_object_context(ars, "increment_agent_repository_downloads") as increment:
                with pytest.raises(ValueError, match=expected_message):
                    await ars.import_agent_from_repository_impl(
                        agent_repository_id=42,
                        tenant_id="tenant_a",
                        authorization="Bearer token",
                    user_id="user_a",
                    )

    increment.assert_not_called()


@pytest.mark.asyncio
async def test_import_agent_from_repository_rejects_empty_official_install_result():
    record = {
        **_repository_record(
            agent_repository_id=42,
            status="shared",
            publisher_tenant_id=ars.SYSTEM_TENANT_ID,
        ),
        "name": "medical-assistant",
    }

    with patch_import_object_context(ars, "get_agent_repository_by_id", side_effect=[None, record]):
        with patch_import_context(
            "management.services.repository.agent.official.install_official_agents",
            new_callable=AsyncMock,
            return_value=[],
        ):
            with pytest.raises(ValueError, match="Official agent installation returned no result"):
                await ars.import_agent_from_repository_impl(
                    agent_repository_id=42,
                    tenant_id="tenant_a",
                    authorization="Bearer token",
                user_id="user_a",
                )


@pytest.mark.asyncio
async def test_import_agent_from_repository_warns_when_official_download_increment_fails():
    record = {
        **_repository_record(
            agent_repository_id=42,
            agent_id=10,
            status="shared",
            publisher_tenant_id=ars.SYSTEM_TENANT_ID,
        ),
        "name": "medical-assistant",
    }
    install_result = types.SimpleNamespace(status="success", message=None, agent_id=100)

    with patch_import_object_context(ars, "get_agent_repository_by_id", side_effect=[None, record]):
        with patch_import_context(
            "management.services.repository.agent.official.install_official_agents",
            new_callable=AsyncMock,
            return_value=[install_result],
        ):
            with patch_import_object_context(ars, "increment_agent_repository_downloads", return_value=0):
                result = await ars.import_agent_from_repository_impl(
                    agent_repository_id=42,
                    tenant_id="tenant_a",
                    authorization="Bearer token",
                user_id="user_a",
                )

    assert result == {10: 100}


@pytest.mark.asyncio
async def test_import_agent_from_repository_increments_downloads():
    record = {
        **_repository_record(agent_repository_id=42, agent_id=10, status="shared"),
        "agent_info_json": {
            "agent_id": 10,
            "agent_info": {"10": {"name": "agent_one"}},
            "mcp_info": [],
        },
    }

    with patch_import_object_context(
        ars,
        "get_agent_repository_by_id",
        return_value=record,
    ), patch_import_object_context(
        ars,
        "import_agent_impl",
        new_callable=AsyncMock,
        return_value={1: 100},
    ) as mock_import, patch_import_object_context(
        ars,
        "increment_agent_repository_downloads",
        return_value=1,
    ) as mock_increment:
        result = await ars.import_agent_from_repository_impl(
            agent_repository_id=42,
            tenant_id="tenant_a",
            authorization="Bearer token",
            user_id="user_a",
        )

    mock_increment.assert_called_once_with(42)
    identity = mock_import.call_args.args[1]
    assert identity.user_id == "user_a"
    assert identity.tenant_id == "tenant_a"
    assert mock_import.call_args.kwargs["resolve_name_conflicts"] is True
    assert result == {1: 100}


@pytest.mark.asyncio
async def test_workbench_import_response_identifies_root_not_first_child():
    record = {
        **_repository_record(agent_repository_id=42, agent_id=10, status="shared"),
        "agent_info_json": {"agent_id": 10, "agent_info": {"10": {"name": "root"}}, "mcp_info": []},
    }
    with patch_import_object_context(ars, "get_agent_repository_by_id", return_value=record), \
            patch_import_object_context(ars, "import_agent_impl", new_callable=AsyncMock, return_value={2: 102, 10: 110}), \
            patch_import_object_context(ars, "increment_agent_repository_downloads", return_value=1):
        result = await ars.import_agent_from_repository_impl(42, "tenant_a", "Bearer token", return_root_id=True, user_id="user_a")
    assert result == {"agent_id": 110}


@pytest.mark.asyncio
async def test_import_agent_from_repository_skips_increment_on_import_failure():
    record = {
        **_repository_record(agent_repository_id=42, agent_id=10, status="shared"),
        "agent_info_json": {
            "agent_id": 10,
            "agent_info": {"10": {"name": "agent_one"}},
            "mcp_info": [],
        },
    }

    with patch_import_object_context(
        ars,
        "get_agent_repository_by_id",
        return_value=record,
    ), patch_import_object_context(
        ars,
        "import_agent_impl",
        new_callable=AsyncMock,
        side_effect=ValueError("import failed"),
    ), patch_import_object_context(
        ars,
        "increment_agent_repository_downloads",
    ) as mock_increment:
        with pytest.raises(ValueError, match="import failed"):
            await ars.import_agent_from_repository_impl(
                agent_repository_id=42,
                tenant_id="tenant_a",
                authorization="Bearer token",
            user_id="user_a",
            )

    mock_increment.assert_not_called()


@pytest.mark.asyncio
async def test_import_agent_from_repository_passes_skill_resolutions():
    record = {
        **_repository_record(agent_repository_id=42, agent_id=10, status="shared"),
        "agent_info_json": {
            "agent_id": 10,
            "agent_info": {"10": {"name": "agent_one"}},
            "mcp_info": [],
            "skills": [{"skill_name": "test_skill", "skill_zip_base64": "base64data"}],
        },
    }

    skill_resolutions = [
        {"skill_name": "test_skill", "action": "rename", "new_name": "test_skill Copy"}
    ]

    with patch_import_object_context(
        ars,
        "get_agent_repository_by_id",
        return_value=record,
    ), patch_import_object_context(
        ars,
        "import_agent_with_skills_impl",
        new_callable=AsyncMock,
        return_value={10: 100},
    ) as mock_import, patch_import_object_context(
        ars,
        "increment_agent_repository_downloads",
        return_value=1,
    ):
        await ars.import_agent_from_repository_impl(
            agent_repository_id=42,
            tenant_id="tenant_a",
            authorization="Bearer token",
            skill_resolutions=skill_resolutions,
            user_id="user_a",
            language="en",
        )

    mock_import.assert_called_once()
    identity = mock_import.call_args.args[2]
    assert identity.user_id == "user_a"
    assert identity.tenant_id == "tenant_a"
    call_kwargs = mock_import.call_args[1]
    assert call_kwargs["skill_resolutions"] == skill_resolutions
    assert call_kwargs["resolve_name_conflicts"] is True
    assert call_kwargs["language"] == "en"


@pytest.mark.asyncio
async def test_import_agent_from_repository_defaults_skill_resolutions_to_none():
    record = {
        **_repository_record(agent_repository_id=42, agent_id=10, status="shared"),
        "agent_info_json": {
            "agent_id": 10,
            "agent_info": {"10": {"name": "agent_one"}},
            "mcp_info": [],
            "skills": [{"skill_name": "test_skill", "skill_zip_base64": "base64data"}],
        },
    }

    with patch_import_object_context(
        ars,
        "get_agent_repository_by_id",
        return_value=record,
    ), patch_import_object_context(
        ars,
        "import_agent_with_skills_impl",
        new_callable=AsyncMock,
        return_value={10: 100},
    ) as mock_import, patch_import_object_context(
        ars,
        "increment_agent_repository_downloads",
        return_value=1,
    ):
        await ars.import_agent_from_repository_impl(
            agent_repository_id=42,
            tenant_id="tenant_a",
            authorization="Bearer token",
        user_id="user_a",
        )

    mock_import.assert_called_once()
    call_kwargs = mock_import.call_args[1]
    assert call_kwargs["skill_resolutions"] is None


@pytest.fixture(autouse=True)
def isolate_repository_transaction_boundary(monkeypatch):
    """Service UT isolates the DB owner; transaction behavior has dedicated tests."""
    from contextlib import nullcontext
    import management.db.repository.transactions as transactions

    monkeypatch.setattr(transactions, "repository_unit_of_work", lambda: nullcontext())
    import management.services.repository.agent.publishing as publishing
    monkeypatch.setattr(publishing, "repository_unit_of_work", lambda: nullcontext())


@pytest.mark.parametrize("roles,expected", [(("ADMIN",), 2), (("DEV", "ADMIN"), 2), (("DEV",), 1)])
def test_review_listing_uses_admin_role_membership(roles, expected):
    rows = [
        {**_repository_record(agent_repository_id=1, agent_id=10, status="pending_review"),
         "submitted_user_id": "other"},
        {**_repository_record(agent_repository_id=2, agent_id=20, status="pending_review"),
         "submitted_user_id": "caller"},
    ]
    with patch_import_object_context(ars, "list_agent_repository_summaries", return_value=rows), \
         patch_import_object_context(ars, "get_user_tenant_by_user_id", return_value={"roles": roles}), \
         patch_import_object_context(ars, "sum_agent_repository_downloads_by_agent_ids", return_value={}):
        result = ars.list_agent_repository_listings_impl("tenant_a", status="pending_review", user_id="caller")
    assert len(result["items"]) == expected
