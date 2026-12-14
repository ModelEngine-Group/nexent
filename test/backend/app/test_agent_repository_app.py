# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Unit tests for management.api.agent.agent_repository module."""

from test.common.contract_stubs import install_shared_contract_stub
from test.common.contract_stubs import install_business_contract_stubs
import importlib
import json
import os
import sys
import types
from typing import List, Optional
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel, Field

current_dir = os.path.dirname(os.path.abspath(__file__))
backend_dir = os.path.abspath(os.path.join(current_dir, "../../../backend"))
sys.path.insert(0, backend_dir)

# Load the real sync module before this API test installs shared dependency stubs.
# Otherwise its MagicMock remains in sys.modules when sync service tests collect.
importlib.import_module("management.services.repository.agent.sync")
sys.modules.setdefault("management.services.repository.agent.listing", MagicMock())
sys.modules.setdefault("management.services.permission.identity.session", MagicMock())

consts_model = types.ModuleType("contracts.agent")


class _AgentRepositoryListingCreateRequest(BaseModel):
    icon_url: Optional[str] = None
    downloads: int = Field(0, ge=0)
    tags: Optional[List[str]] = None
    tool_count: Optional[int] = Field(None, ge=0)


class _SkillResolution(BaseModel):
    skill_name: str
    action: str
    new_name: Optional[str] = None


class _KnowledgeBaseResolution(BaseModel):
    knowledge_name: str
    action: str


consts_model.AgentRepositoryListingCreateRequest = _AgentRepositoryListingCreateRequest
consts_model.SkillResolution = _SkillResolution
consts_model.KnowledgeBaseResolution = _KnowledgeBaseResolution

class _TagAssignmentFilter(BaseModel):
    definition_id: int
    value_ids: list[int]


consts_model.TagAssignmentFilter = _TagAssignmentFilter
install_business_contract_stubs(consts_model)

consts_exceptions_mock = types.ModuleType("contracts.errors.exceptions")
consts_exceptions_mock.SkillDuplicateError = type('SkillDuplicateError', (Exception,), {})
consts_exceptions_mock.UnauthorizedError = type('UnauthorizedError', (Exception,), {})
consts_exceptions_mock.NotFoundException = type('NotFoundException', (Exception,), {})
consts_exceptions_mock.ValidationError = type('ValidationError', (Exception,), {})
consts_exceptions_mock.AppException = type('AppException', (Exception,), {})
consts_exceptions_mock.ForbiddenError = type('ForbiddenError', (Exception,), {})
consts_exceptions_mock.AgentToolImportError = type("AgentToolImportError", (ValueError,), {})
install_shared_contract_stub(consts_exceptions_mock, 'exceptions')

consts_pkg = sys.modules.get("consts")
if consts_pkg is None:
    consts_pkg = types.ModuleType("consts")
    sys.modules["consts"] = consts_pkg
consts_pkg.exceptions = consts_exceptions_mock
consts_pkg.model = consts_model

_UnauthorizedError = consts_exceptions_mock.UnauthorizedError
_NotFoundException = consts_exceptions_mock.NotFoundException
_ValidationError = consts_exceptions_mock.ValidationError
_ForbiddenError = consts_exceptions_mock.ForbiddenError
_AppException = consts_exceptions_mock.AppException
_SkillDuplicateError = consts_exceptions_mock.SkillDuplicateError

from management.api.agent.agent_repository import agent_repository_router, sync_official_agents_api

app = FastAPI()
app.include_router(agent_repository_router)
client = TestClient(app)


def test_upload_repository_icon_uses_separate_route(mocker):
    mocker.patch(
        "management.api.agent.agent_repository.get_current_user_id",
        return_value=("user-1", "tenant-1"),
    )
    upload = mocker.patch(
        "management.api.agent.agent_repository.upload_agent_repository_icon_impl",
        new_callable=AsyncMock,
        return_value={"icon_url": "/api/repository/agent/7/versions/2/icon/image-id"},
    )
    response = client.post(
        "/repository/agent/7/versions/2/icon",
        files={"file": ("icon.png", b"image", "image/png")},
    )
    assert response.status_code == 200
    upload.assert_awaited_once_with(7, 2, "tenant-1", "user-1", b"image")


@pytest.mark.parametrize(
    ("error", "status_code"),
    [
        (ValueError("invalid icon"), 400),
        (_UnauthorizedError("no listing access"), 403),
    ],
)
def test_upload_repository_icon_maps_service_errors(mocker, error, status_code):
    mocker.patch(
        "management.api.agent.agent_repository.get_current_user_id",
        return_value=("user-1", "tenant-1"),
    )
    upload = mocker.patch(
        "management.api.agent.agent_repository.upload_agent_repository_icon_impl",
        new_callable=AsyncMock,
        side_effect=error,
    )

    response = client.post(
        "/repository/agent/7/versions/2/icon",
        files={"file": ("icon.png", b"image", "image/png")},
    )

    assert response.status_code == status_code
    assert response.json()["detail"] == str(error)
    upload.assert_awaited_once_with(7, 2, "tenant-1", "user-1", b"image")


def test_repository_icon_read_requires_listing_access(mocker):
    mocker.patch(
        "management.api.agent.agent_repository.get_current_user_id",
        return_value=("user-1", "tenant-1"),
    )
    read = mocker.patch(
        "management.api.agent.agent_repository.get_agent_repository_icon_impl",
        side_effect=FileNotFoundError("Repository icon not found"),
    )
    response = client.get("/repository/agent/7/versions/2/icon/image-id")
    assert response.status_code == 404
    read.assert_called_once_with(7, 2, "image-id", "tenant-1")


@pytest.mark.asyncio
async def test_sync_official_agents_api_accepts_loopback_request(mocker):
    request = MagicMock()
    request.client.host = "127.0.0.1"
    mock_sync = mocker.patch(
        "management.api.agent.agent_repository.sync_official_agents",
        new_callable=AsyncMock,
        return_value=[{"name": "medical-assistant"}],
    )

    response = await sync_official_agents_api(
        request,
        profiles="medical",
    )

    assert response.body == (
        b'{"synchronized":1,"items":[{"name":"medical-assistant"}]}'
    )
    mock_sync.assert_awaited_once_with(
        profiles="medical",
    )


@pytest.mark.asyncio
async def test_sync_official_agents_api_rejects_non_loopback_request():
    request = MagicMock()
    request.client.host = "172.20.0.5"

    with pytest.raises(Exception) as error:
        await sync_official_agents_api(request)

    assert error.value.status_code == 403


@pytest.fixture
def mock_auth_header():
    return {"Authorization": "Bearer test_token"}


def test_list_agent_repository_listings_api_success(
    mocker,
    mock_auth_header,
):
    """Test list API forwards query parameters to service."""
    mock_get_user_id = mocker.patch(
        "management.api.agent.agent_repository.get_current_user_id"
    )
    mock_list = mocker.patch(
        "management.api.agent.agent_repository.list_agent_repository_listings_impl",
    )

    mock_get_user_id.return_value = ("test_user_id", "test_tenant_id")
    mock_list.return_value = {"items": []}

    response = client.get("/repository/agent", headers=mock_auth_header)

    assert response.status_code == 200
    mock_get_user_id.assert_called_once_with(mock_auth_header["Authorization"])
    mock_list.assert_called_once_with(
        "test_tenant_id",
        status=None,
        agent_id=None,
        page=1,
        page_size=10,
        search=None,
        sort_by_update_time=False,
        user_id="test_user_id",
    )


def test_list_agent_repository_listings_api_passes_agent_id(
    mocker,
    mock_auth_header,
):
    """Test list API forwards agent_id query parameter to service."""
    mock_get_user_id = mocker.patch(
        "management.api.agent.agent_repository.get_current_user_id"
    )
    mock_list = mocker.patch(
        "management.api.agent.agent_repository.list_agent_repository_listings_impl",
    )

    mock_get_user_id.return_value = ("test_user_id", "test_tenant_id")
    mock_list.return_value = {"items": []}

    response = client.get(
        "/repository/agent?agent_id=123",
        headers=mock_auth_header,
    )

    assert response.status_code == 200
    mock_list.assert_called_once_with(
        "test_tenant_id",
        status=None,
        agent_id=123,
        page=1,
        page_size=10,
        search=None,
        sort_by_update_time=False,
        user_id="test_user_id",
    )


def test_list_agent_repository_listings_api_passes_pending_review_status(
    mocker,
    mock_auth_header,
):
    """Test list API forwards pending_review status to service."""
    mock_get_user_id = mocker.patch(
        "management.api.agent.agent_repository.get_current_user_id"
    )
    mock_list = mocker.patch(
        "management.api.agent.agent_repository.list_agent_repository_listings_impl",
    )

    mock_get_user_id.return_value = ("test_user_id", "test_tenant_id")
    mock_list.return_value = {"items": []}

    response = client.get(
        "/repository/agent?status=pending_review",
        headers=mock_auth_header,
    )

    assert response.status_code == 200
    mock_list.assert_called_once_with(
        "test_tenant_id",
        status="pending_review",
        agent_id=None,
        page=1,
        page_size=10,
        search=None,
        sort_by_update_time=False,
        user_id="test_user_id",
    )


def test_list_agent_repository_listings_api_passes_pagination_and_search(
    mocker,
    mock_auth_header,
):
    """Test list API forwards pagination and search query parameters to service."""
    mock_get_user_id = mocker.patch(
        "management.api.agent.agent_repository.get_current_user_id"
    )
    mock_list = mocker.patch(
        "management.api.agent.agent_repository.list_agent_repository_listings_impl",
    )

    mock_get_user_id.return_value = ("test_user_id", "test_tenant_id")
    mock_list.return_value = {
        "items": [],
        "pagination": {
            "page": 2,
            "page_size": 6,
            "total": 0,
            "total_pages": 0,
        },
    }

    response = client.get(
        "/repository/agent?page=2&page_size=6&search=alpha&ownership=created",
        headers=mock_auth_header,
    )

    assert response.status_code == 200
    mock_list.assert_called_once_with(
        "test_tenant_id",
        status=None,
        agent_id=None,
        page=2,
        page_size=6,
        search="alpha",
        ownership="created",
        sort_by_update_time=False,
        user_id="test_user_id",
    )


def test_list_agent_repository_listings_api_passes_tag_filter(
    mocker,
    mock_auth_header,
):
    """Test list API forwards an exact repository tag filter."""
    mocker.patch(
        "management.api.agent.agent_repository.get_current_user_id",
        return_value=("test_user_id", "test_tenant_id"),
    )
    mock_list = mocker.patch(
        "management.api.agent.agent_repository.list_agent_repository_listings_impl",
        return_value={"items": []},
    )

    response = client.get("/repository/agent?tag=operations", headers=mock_auth_header)

    assert response.status_code == 200
    mock_list.assert_called_once_with(
        "test_tenant_id",
        status=None,
        agent_id=None,
        page=1,
        page_size=10,
        search=None,
        tag="operations",
        sort_by_update_time=False,
        user_id="test_user_id",
    )


def test_list_agent_repository_listings_api_passes_search_tag_predicates(
    mocker,
    mock_auth_header,
):
    """Test listing API forwards structured tag matches for text search."""
    mocker.patch(
        "management.api.agent.agent_repository.get_current_user_id",
        return_value=("test_user_id", "test_tenant_id"),
    )
    mock_list = mocker.patch(
        "management.api.agent.agent_repository.list_agent_repository_listings_impl",
        return_value={"items": []},
    )

    response = client.get(
        "/repository/agent",
        headers=mock_auth_header,
        params={
            "search": "智能体类别",
            "search_tag_predicates": json.dumps(
                [{"definition_id": 1, "value_ids": [2]}]
            ),
        },
    )

    assert response.status_code == 200
    assert mock_list.call_args.kwargs["search_tag_predicates"] == [
        _TagAssignmentFilter(definition_id=1, value_ids=[2])
    ]


def test_list_agent_repository_listings_api_passes_tag_predicates(
    mocker,
    mock_auth_header,
):
    """Test listing API forwards structured tag filters."""
    mocker.patch(
        "management.api.agent.agent_repository.get_current_user_id",
        return_value=("test_user_id", "test_tenant_id"),
    )
    mock_list = mocker.patch(
        "management.api.agent.agent_repository.list_agent_repository_listings_impl",
        return_value={"items": []},
    )

    response = client.get(
        "/repository/agent",
        headers=mock_auth_header,
        params={
            "tag_predicates": json.dumps(
                [{"definition_id": 1, "value_ids": [2]}]
            )
        },
    )

    assert response.status_code == 200
    assert mock_list.call_args.kwargs["tag_predicates"] == [
        _TagAssignmentFilter(definition_id=1, value_ids=[2])
    ]


@pytest.mark.parametrize("selector", ["sort_by_update_time", "sort_by_published_time", "sort_by_downloads"])
def test_list_agent_repository_listings_api_passes_sort_selector(
    mocker,
    mock_auth_header,
    selector,
):
    """Test listing API forwards the requested sort selector to the service."""
    mocker.patch(
        "management.api.agent.agent_repository.get_current_user_id",
        return_value=("test_user_id", "test_tenant_id"),
    )
    mock_list = mocker.patch(
        "management.api.agent.agent_repository.list_agent_repository_listings_impl",
        return_value={"items": []},
    )

    response = client.get(
        f"/repository/agent?{selector}=true",
        headers=mock_auth_header,
    )

    assert response.status_code == 200
    assert mock_list.call_args.kwargs[selector] is True


def test_list_agent_repository_listings_api_returns_main_agent_flag(
    mocker,
    mock_auth_header,
):
    """Test listing API response carries the main-agent flag through to the client."""
    mocker.patch(
        "management.api.agent.agent_repository.get_current_user_id",
        return_value=("test_user_id", "test_tenant_id"),
    )
    mocker.patch(
        "management.api.agent.agent_repository.list_agent_repository_listings_impl",
        return_value={"items": [{"agent_repository_id": 1, "is_main_agent": False}]},
    )

    response = client.get("/repository/agent", headers=mock_auth_header)

    assert response.status_code == 200
    assert response.json()["items"][0]["is_main_agent"] is False


def test_list_agent_repository_tag_stats_api(mocker, mock_auth_header):
    """Test tag-stat endpoint returns the service result for the caller tenant."""
    mocker.patch(
        "management.api.agent.agent_repository.get_current_user_id",
        return_value=("test_user_id", "test_tenant_id"),
    )
    mock_stats = mocker.patch(
        "management.api.agent.agent_repository.list_agent_repository_tag_stats_impl",
        return_value=[{"tag": "operations", "count": 2}],
    )

    response = client.get("/repository/agent/tags", headers=mock_auth_header)

    assert response.status_code == 200
    assert response.json() == {"items": [{"tag": "operations", "count": 2}]}
    mock_stats.assert_called_once_with("test_tenant_id")


def test_create_agent_repository_listing_api_success(mocker, mock_auth_header):
    """Test create_agent_repository_listing_api success case."""
    mock_get_user_id = mocker.patch(
        "management.api.agent.agent_repository.get_current_user_id"
    )
    mock_create_listing = mocker.patch(
        "management.api.agent.agent_repository.create_agent_repository_listing_impl",
        new_callable=AsyncMock,
    )

    mock_get_user_id.return_value = ("test_user_id", "test_tenant_id")
    mock_create_listing.return_value = {
        "agent_repository_id": 42,
        "agent_id": 123,
        "version_no": 1,
        "is_updated": False,
    }

    response = client.post(
        "/repository/agent/123/versions/1",
        headers=mock_auth_header,
    )

    assert response.status_code == 200
    mock_get_user_id.assert_called_once_with(mock_auth_header["Authorization"])
    mock_create_listing.assert_awaited_once_with(
        agent_id=123,
        tenant_id="test_tenant_id",
        user_id="test_user_id",
        version_no=1,
        card_fields=None,
    )
    assert response.json()["agent_repository_id"] == 42
    assert response.json()["is_updated"] is False


def test_create_agent_repository_listing_api_draft_version(mocker, mock_auth_header):
    """Test create_agent_repository_listing_api with draft version (version_no=0)."""
    mock_get_user_id = mocker.patch(
        "management.api.agent.agent_repository.get_current_user_id"
    )
    mock_create_listing = mocker.patch(
        "management.api.agent.agent_repository.create_agent_repository_listing_impl",
        new_callable=AsyncMock,
    )

    mock_get_user_id.return_value = ("test_user_id", "test_tenant_id")
    mock_create_listing.return_value = {
        "agent_repository_id": 42,
        "agent_id": 123,
        "version_no": 0,
        "is_updated": True,
    }

    response = client.post(
        "/repository/agent/123/versions/0",
        headers=mock_auth_header,
    )

    assert response.status_code == 200
    mock_create_listing.assert_awaited_once_with(
        agent_id=123,
        tenant_id="test_tenant_id",
        user_id="test_user_id",
        version_no=0,
        card_fields=None,
    )
    assert response.json()["version_no"] == 0


def test_create_agent_repository_listing_api_bad_request(mocker, mock_auth_header):
    """Test create_agent_repository_listing_api with ValueError."""
    mock_get_user_id = mocker.patch(
        "management.api.agent.agent_repository.get_current_user_id"
    )
    mock_create_listing = mocker.patch(
        "management.api.agent.agent_repository.create_agent_repository_listing_impl",
        new_callable=AsyncMock,
    )

    mock_get_user_id.return_value = ("test_user_id", "test_tenant_id")
    mock_create_listing.side_effect = ValueError("version_no must be >= 0")

    response = client.post(
        "/repository/agent/123/versions/-1",
        headers=mock_auth_header,
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "version_no must be >= 0"


def test_create_agent_repository_listing_api_rejects_asset_owner(mocker, mock_auth_header):
    """Test create_agent_repository_listing_api rejects ASSET_OWNER agents with 400."""
    mock_get_user_id = mocker.patch(
        "management.api.agent.agent_repository.get_current_user_id"
    )
    mock_create_listing = mocker.patch(
        "management.api.agent.agent_repository.create_agent_repository_listing_impl",
        new_callable=AsyncMock,
    )

    mock_get_user_id.return_value = ("test_user_id", "test_tenant_id")
    mock_create_listing.side_effect = ValueError("租户管理员智能体无法共享")

    response = client.post(
        "/repository/agent/123/versions/1",
        headers=mock_auth_header,
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "租户管理员智能体无法共享"


def test_create_agent_repository_listing_api_exception(mocker, mock_auth_header):
    """Test create_agent_repository_listing_api propagates unknown exceptions."""
    mock_get_user_id = mocker.patch(
        "management.api.agent.agent_repository.get_current_user_id"
    )
    mock_create_listing = mocker.patch(
        "management.api.agent.agent_repository.create_agent_repository_listing_impl",
        new_callable=AsyncMock,
    )

    mock_get_user_id.return_value = ("test_user_id", "test_tenant_id")
    mock_create_listing.side_effect = Exception("Database error")

    with pytest.raises(Exception, match="Database error"):
        client.post(
            "/repository/agent/123/versions/1",
            headers=mock_auth_header,
        )


def test_update_agent_repository_status_api_success(mocker, mock_auth_header):
    """Test update_agent_repository_status_api passes tenant_id to service."""
    mock_get_user_id = mocker.patch(
        "management.api.agent.agent_repository.get_current_user_id"
    )
    mock_update_status = mocker.patch(
        "management.api.agent.agent_repository.update_agent_repository_status_impl",
    )

    mock_get_user_id.return_value = ("test_user_id", "test_tenant_id")
    mock_update_status.return_value = {
        "agent_repository_id": 42,
        "status": "shared",
        "name": "agent_one",
    }

    response = client.patch(
        "/repository/agent/42/status",
        headers=mock_auth_header,
        json={"status": "shared"},
    )

    assert response.status_code == 200
    mock_get_user_id.assert_called_once_with(mock_auth_header["Authorization"])
    mock_update_status.assert_called_once_with(
        agent_repository_id=42,
        status="shared",
        user_id="test_user_id",
        tenant_id="test_tenant_id",
        notify_content=None,
        content=None,
    )
    assert response.json()["status"] == "shared"


def test_update_agent_repository_status_api_unauthorized(mocker, mock_auth_header):
    """Test update_agent_repository_status_api maps UnauthorizedError to 401."""
    mock_get_user_id = mocker.patch(
        "management.api.agent.agent_repository.get_current_user_id"
    )
    mock_update_status = mocker.patch(
        "management.api.agent.agent_repository.update_agent_repository_status_impl",
    )

    mock_get_user_id.return_value = ("test_user_id", "test_tenant_id")
    mock_update_status.side_effect = _UnauthorizedError("Not authorized")

    response = client.patch(
        "/repository/agent/42/status",
        headers=mock_auth_header,
        json={"status": "pending_review"},
    )

    assert response.status_code == 401
    assert response.json()["detail"] == "Not authorized"


def test_update_agent_repository_status_api_bad_request(mocker, mock_auth_header):
    """Test update_agent_repository_status_api maps ValueError to 400."""
    mock_get_user_id = mocker.patch(
        "management.api.agent.agent_repository.get_current_user_id"
    )
    mock_update_status = mocker.patch(
        "management.api.agent.agent_repository.update_agent_repository_status_impl",
    )

    mock_get_user_id.return_value = ("test_user_id", "test_tenant_id")
    mock_update_status.side_effect = ValueError("Invalid status transition")

    response = client.patch(
        "/repository/agent/42/status",
        headers=mock_auth_header,
        json={"status": "shared"},
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "Invalid status transition"


def test_create_agent_repository_listing_api_passes_card_fields(mocker, mock_auth_header):
    """Test create listing API forwards card_fields from request body."""
    mock_get_user_id = mocker.patch(
        "management.api.agent.agent_repository.get_current_user_id"
    )
    mock_create_listing = mocker.patch(
        "management.api.agent.agent_repository.create_agent_repository_listing_impl",
        new_callable=AsyncMock,
    )

    mock_get_user_id.return_value = ("test_user_id", "test_tenant_id")
    mock_create_listing.return_value = {
        "agent_repository_id": 42,
        "agent_id": 123,
        "version_no": 1,
        "is_updated": False,
    }

    payload = {
        "icon_url": None,
        "tags": ["代码审查", "自定义"],
        "downloads": 0,
    }
    response = client.post(
        "/repository/agent/123/versions/1",
        headers=mock_auth_header,
        json=payload,
    )

    assert response.status_code == 200
    mock_create_listing.assert_awaited_once_with(
        agent_id=123,
        tenant_id="test_tenant_id",
        user_id="test_user_id",
        version_no=1,
        card_fields=payload,
    )


def test_list_my_editable_agents_api_success_default_ownership(
    mocker,
    mock_auth_header,
):
    """Test mine API returns items and counts with default ownership."""
    mock_get_user_id = mocker.patch(
        "management.api.agent.agent_repository.get_current_user_id"
    )
    mock_list_mine = mocker.patch(
        "management.api.agent.agent_repository.list_my_editable_agents_impl",
        new_callable=AsyncMock,
    )

    mock_get_user_id.return_value = ("test_user_id", "test_tenant_id")
    mock_list_mine.return_value = {
        "items": [{"agent_id": 1, "name": "Agent One", "repository_info": []}],
        "counts": {"all": 1, "created": 1, "others": 0},
        "pagination": {
            "page": 1,
            "page_size": 10,
            "total": 1,
            "total_pages": 1,
        },
    }

    response = client.get("/repository/agent/mine", headers=mock_auth_header)

    assert response.status_code == 200
    assert response.json() == {
        "items": [{"agent_id": 1, "name": "Agent One", "repository_info": []}],
        "counts": {"all": 1, "created": 1, "others": 0},
        "pagination": {
            "page": 1,
            "page_size": 10,
            "total": 1,
            "total_pages": 1,
        },
    }
    mock_get_user_id.assert_called_once_with(mock_auth_header["Authorization"])
    mock_list_mine.assert_called_once_with(
        tenant_id="test_tenant_id",
        user_id="test_user_id",
        ownership="all",
        page=1,
        page_size=10,
        search=None,
        new_agent_padding=False,
        agent_id=None,
    )


def test_list_my_editable_agents_api_passes_ownership_filter(
    mocker,
    mock_auth_header,
):
    """Test mine API forwards ownership query parameter to service."""
    mock_get_user_id = mocker.patch(
        "management.api.agent.agent_repository.get_current_user_id"
    )
    mock_list_mine = mocker.patch(
        "management.api.agent.agent_repository.list_my_editable_agents_impl",
        new_callable=AsyncMock,
    )

    mock_get_user_id.return_value = ("test_user_id", "test_tenant_id")
    mock_list_mine.return_value = {
        "items": [],
        "counts": {"all": 0, "created": 0, "others": 0},
        "pagination": {
            "page": 1,
            "page_size": 10,
            "total": 0,
            "total_pages": 0,
        },
    }

    response = client.get(
        "/repository/agent/mine?ownership=others",
        headers=mock_auth_header,
    )

    assert response.status_code == 200
    mock_list_mine.assert_called_once_with(
        tenant_id="test_tenant_id",
        user_id="test_user_id",
        ownership="others",
        page=1,
        page_size=10,
        search=None,
        new_agent_padding=False,
        agent_id=None,
    )


def test_list_my_editable_agents_api_passes_tag_predicates(
    mocker,
    mock_auth_header,
):
    """Test mine API parses and forwards structured tag filters."""
    mocker.patch(
        "management.api.agent.agent_repository.get_current_user_id",
        return_value=("test_user_id", "test_tenant_id"),
    )
    mock_list_mine = mocker.patch(
        "management.api.agent.agent_repository.list_my_editable_agents_impl",
        new_callable=AsyncMock,
        return_value={"items": [], "counts": {}, "pagination": {"total": 0}},
    )

    response = client.get(
        "/repository/agent/mine",
        headers=mock_auth_header,
        params={
            "tag_predicates": json.dumps(
                [{"definition_id": 1, "value_ids": [2]}]
            )
        },
    )

    assert response.status_code == 200
    tag_predicates = mock_list_mine.call_args.kwargs["tag_predicates"]
    assert tag_predicates == [_TagAssignmentFilter(definition_id=1, value_ids=[2])]


def test_list_my_editable_agents_api_passes_search_tag_predicates(
    mocker,
    mock_auth_header,
):
    """Test mine API forwards structured tag matches for text search."""
    mocker.patch(
        "management.api.agent.agent_repository.get_current_user_id",
        return_value=("test_user_id", "test_tenant_id"),
    )
    mock_list_mine = mocker.patch(
        "management.api.agent.agent_repository.list_my_editable_agents_impl",
        new_callable=AsyncMock,
        return_value={"items": [], "counts": {}, "pagination": {"total": 0}},
    )

    response = client.get(
        "/repository/agent/mine",
        headers=mock_auth_header,
        params={
            "search": "智能体类别",
            "search_tag_predicates": json.dumps(
                [{"definition_id": 1, "value_ids": [2]}]
            ),
        },
    )

    assert response.status_code == 200
    assert mock_list_mine.call_args.kwargs["search_tag_predicates"] == [
        _TagAssignmentFilter(definition_id=1, value_ids=[2])
    ]


def test_list_my_editable_agents_api_passes_pagination_and_search(
    mocker,
    mock_auth_header,
):
    """Test mine API forwards pagination and search query parameters to service."""
    mock_get_user_id = mocker.patch(
        "management.api.agent.agent_repository.get_current_user_id"
    )
    mock_list_mine = mocker.patch(
        "management.api.agent.agent_repository.list_my_editable_agents_impl",
        new_callable=AsyncMock,
    )

    mock_get_user_id.return_value = ("test_user_id", "test_tenant_id")
    mock_list_mine.return_value = {
        "items": [],
        "counts": {"all": 0, "created": 0, "others": 0},
        "pagination": {
            "page": 2,
            "page_size": 5,
            "total": 0,
            "total_pages": 0,
        },
    }

    response = client.get(
        "/repository/agent/mine?page=2&page_size=5&search=alpha",
        headers=mock_auth_header,
    )

    assert response.status_code == 200
    mock_list_mine.assert_called_once_with(
        tenant_id="test_tenant_id",
        user_id="test_user_id",
        ownership="all",
        page=2,
        page_size=5,
        search="alpha",
        new_agent_padding=False,
        agent_id=None,
    )


def test_list_my_editable_agents_api_passes_new_agent_padding(
    mocker,
    mock_auth_header,
):
    """Test mine API forwards new_agent_padding query parameter to service."""
    mock_get_user_id = mocker.patch(
        "management.api.agent.agent_repository.get_current_user_id"
    )
    mock_list_mine = mocker.patch(
        "management.api.agent.agent_repository.list_my_editable_agents_impl",
        new_callable=AsyncMock,
    )

    mock_get_user_id.return_value = ("test_user_id", "test_tenant_id")
    mock_list_mine.return_value = {
        "items": [{"new_agent_padding": True}],
        "counts": {"all": 0, "created": 0, "others": 0},
        "pagination": {
            "page": 1,
            "page_size": 6,
            "total": 1,
            "total_pages": 1,
        },
    }

    response = client.get(
        "/repository/agent/mine?new_agent_padding=true",
        headers=mock_auth_header,
    )

    assert response.status_code == 200
    mock_list_mine.assert_called_once_with(
        tenant_id="test_tenant_id",
        user_id="test_user_id",
        ownership="all",
        page=1,
        page_size=10,
        search=None,
        new_agent_padding=True,
        agent_id=None,
    )


def test_list_my_editable_agents_api_passes_agent_id(
    mocker,
    mock_auth_header,
):
    """Test mine API forwards agent_id query parameter to service."""
    mock_get_user_id = mocker.patch(
        "management.api.agent.agent_repository.get_current_user_id"
    )
    mock_list_mine = mocker.patch(
        "management.api.agent.agent_repository.list_my_editable_agents_impl",
        new_callable=AsyncMock,
    )

    mock_get_user_id.return_value = ("test_user_id", "test_tenant_id")
    mock_list_mine.return_value = {
        "items": [],
        "counts": {"all": 0, "created": 0, "others": 0},
        "pagination": {
            "page": 1,
            "page_size": 10,
            "total": 0,
            "total_pages": 0,
        },
    }

    response = client.get(
        "/repository/agent/mine?agent_id=123",
        headers=mock_auth_header,
    )

    assert response.status_code == 200
    mock_list_mine.assert_called_once_with(
        tenant_id="test_tenant_id",
        user_id="test_user_id",
        ownership="all",
        page=1,
        page_size=10,
        search=None,
        new_agent_padding=False,
        agent_id=123,
    )


def test_list_my_editable_agents_api_bad_request(mocker, mock_auth_header):
    """Test mine API maps ValueError to 400."""
    mock_get_user_id = mocker.patch(
        "management.api.agent.agent_repository.get_current_user_id"
    )
    mock_list_mine = mocker.patch(
        "management.api.agent.agent_repository.list_my_editable_agents_impl",
        new_callable=AsyncMock,
    )

    mock_get_user_id.return_value = ("test_user_id", "test_tenant_id")
    mock_list_mine.side_effect = ValueError("Invalid ownership filter: bad")

    response = client.get(
        "/repository/agent/mine?ownership=bad",
        headers=mock_auth_header,
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "Invalid ownership filter: bad"


def test_get_agent_repository_listing_detail_api_passes_tenant_id(
    mocker,
    mock_auth_header,
):
    """Test detail API forwards caller tenant_id to service."""
    mock_get_user_id = mocker.patch(
        "management.api.agent.agent_repository.get_current_user_id"
    )
    mock_get_detail = mocker.patch(
        "management.api.agent.agent_repository.get_agent_repository_listing_detail_impl",
    )

    mock_get_user_id.return_value = ("test_user_id", "test_tenant_id")
    mock_get_detail.return_value = {
        "agent_repository_id": 42,
        "name": "agent_one",
        "is_main_agent": False,
    }

    response = client.get("/repository/agent/42", headers=mock_auth_header)

    assert response.status_code == 200
    assert response.json()["is_main_agent"] is False
    mock_get_detail.assert_called_once_with(42, "test_tenant_id")


def test_import_agent_from_repository_api_passes_tenant_id(
    mocker,
    mock_auth_header,
):
    """Test import API forwards caller tenant_id to service."""
    mocker.patch(
        "management.api.agent.agent_repository.get_current_user_info",
        return_value=("test_user_id", "test_tenant_id", "en"),
    )
    mock_import = mocker.patch(
        "management.api.agent.agent_repository.import_agent_from_repository_impl",
        new_callable=AsyncMock,
    )

    mock_import.return_value = {}

    response = client.post(
        "/repository/agent/42/import",
        headers=mock_auth_header,
    )

    assert response.status_code == 200
    mock_import.assert_awaited_once_with(
        agent_repository_id=42,
        tenant_id="test_tenant_id",
        authorization=mock_auth_header["Authorization"],
        skill_resolutions=None,
        model_ids=None,
        embedding_model_ids=None,
        knowledge_base_resolutions=None,
        user_id="test_user_id",
        return_root_id=True,
        language="en",
    )


def test_import_tool_parameter_error_returns_400(mocker, mock_auth_header):
    from contracts.errors.exceptions import AgentToolImportError

    mocker.patch(
        "management.api.agent.agent_repository.get_current_user_info",
        return_value=("user", "test_tenant_id", "en"),
    )
    mocker.patch(
        "management.api.agent.agent_repository.import_agent_from_repository_impl",
        new_callable=AsyncMock,
        side_effect=AgentToolImportError("Incompatible tool parameter"),
    )
    response = client.post("/repository/agent/42/import", headers=mock_auth_header)
    assert response.status_code == 400
    assert "Incompatible tool parameter" in response.json()["detail"]


def test_import_of_a_tool_without_a_grant_for_its_service_returns_400(mocker, mock_auth_header):
    """A listing that enables a tool of an MCP service the installer cannot use is refused as a request error."""
    from contracts.errors.exceptions import ResourceBindingError

    mocker.patch(
        "management.api.agent.agent_repository.get_current_user_info",
        return_value=("user", "test_tenant_id", "en"),
    )
    mocker.patch(
        "management.api.agent.agent_repository.import_agent_from_repository_impl",
        new_callable=AsyncMock,
        side_effect=ResourceBindingError("resource_not_visible"),
    )
    response = client.post("/repository/agent/42/import", headers=mock_auth_header)
    assert response.status_code == 400
    assert response.json()["detail"] == {"code": "resource_not_visible"}


def test_import_agent_from_repository_api_with_skill_resolutions(
    mocker,
    mock_auth_header,
):
    """Test import API passes skill_resolutions to service when provided."""
    mocker.patch(
        "management.api.agent.agent_repository.get_current_user_info",
        return_value=("test_user_id", "test_tenant_id", "zh"),
    )
    mock_import = mocker.patch(
        "management.api.agent.agent_repository.import_agent_from_repository_impl",
        new_callable=AsyncMock,
    )

    mock_import.return_value = {}

    skill_resolutions = [
        {"skill_name": "test_skill", "action": "rename", "new_name": "test_skill 副本"}
    ]

    response = client.post(
        "/repository/agent/42/import",
        json=skill_resolutions,
        headers=mock_auth_header,
    )

    assert response.status_code == 200
    call_args = mock_import.call_args
    assert call_args[1]["agent_repository_id"] == 42
    assert call_args[1]["tenant_id"] == "test_tenant_id"
    assert call_args[1]["skill_resolutions"] is not None
    assert len(call_args[1]["skill_resolutions"]) == 1
    assert call_args[1]["skill_resolutions"][0].skill_name == "test_skill"
    assert call_args[1]["skill_resolutions"][0].action == "rename"


def test_check_repository_import_precheck_api_passes_tenant_id(
    mocker,
    mock_auth_header,
):
    """Test import precheck API forwards caller tenant_id to service."""
    mocker.patch(
        "management.api.agent.agent_repository.get_current_user_info",
        return_value=("test_user_id", "test_tenant_id", "en"),
    )
    mock_precheck = mocker.patch(
        "management.api.agent.agent_repository.check_repository_import_precheck_impl",
    )

    mock_precheck.return_value = {
        "agent_repository_id": 42,
        "display_name": "Agent One",
        "total_count": 1,
        "available_count": 1,
        "percent": 100,
        "has_abnormal": False,
        "items": [],
    }

    response = client.get(
        "/repository/agent/42/import_precheck",
        headers=mock_auth_header,
    )

    assert response.status_code == 200
    mock_precheck.assert_called_once_with(
        agent_repository_id=42,
        tenant_id="test_tenant_id",
        language="en",
    )


# ---------------------------------------------------------------------------
# Security audit entries
# ---------------------------------------------------------------------------


def test_update_agent_repository_status_api_emits_audit_entry(
    mocker, mock_auth_header, caplog
):
    """Successful status update records ids and status, not reviewer text."""
    import logging

    mocker.patch(
        "management.api.agent.agent_repository.get_current_user_id",
        return_value=("test_user", "test_tenant"),
    )
    mocker.patch(
        "management.api.agent.agent_repository.update_agent_repository_status_impl",
        return_value={"status": "shared"},
    )

    with caplog.at_level(logging.INFO, logger="audit.security"):
        response = client.patch(
            "/repository/agent/5/status",
            json={"status": "shared", "content": "secret review note"},
            headers=mock_auth_header,
        )

    assert response.status_code == 200
    messages = [record.getMessage() for record in caplog.records
                if record.name == "audit.security"]
    assert len(messages) == 1
    assert "event=agent_repository_status_update" in messages[0]
    assert "result=success" in messages[0]
    assert "user_id=test_user" in messages[0]
    assert '"repository_id":5' in messages[0]
    assert '"status":"shared"' in messages[0]
    assert "secret review note" not in messages[0]


def test_create_agent_repository_listing_api_emits_audit_entry(
    mocker, mock_auth_header, caplog
):
    """Successful listing creation records agent_id and version_no."""
    import logging

    mocker.patch(
        "management.api.agent.agent_repository.get_current_user_id",
        return_value=("test_user", "test_tenant"),
    )
    mocker.patch(
        "management.api.agent.agent_repository.create_agent_repository_listing_impl",
        new_callable=AsyncMock,
        return_value={"agent_repository_id": 42},
    )

    with caplog.at_level(logging.INFO, logger="audit.security"):
        response = client.post(
            "/repository/agent/123/versions/1",
            headers=mock_auth_header,
        )

    assert response.status_code == 200
    messages = [record.getMessage() for record in caplog.records
                if record.name == "audit.security"]
    assert len(messages) == 1
    assert "event=agent_repository_listing_create" in messages[0]
    assert '"agent_id":123' in messages[0]
    assert '"version_no":1' in messages[0]


def test_import_agent_from_repository_api_emits_audit_entry(
    mocker, mock_auth_header, caplog
):
    """Successful repository import records the source repository id."""
    import logging

    mocker.patch(
        "management.api.agent.agent_repository.get_current_user_info",
        return_value=("test_user", "test_tenant", "zh"),
    )
    mocker.patch(
        "management.api.agent.agent_repository.import_agent_from_repository_impl",
        new_callable=AsyncMock,
        return_value={"agent_id": 9},
    )

    with caplog.at_level(logging.INFO, logger="audit.security"):
        response = client.post(
            "/repository/agent/42/import",
            headers=mock_auth_header,
        )

    assert response.status_code == 200
    messages = [record.getMessage() for record in caplog.records
                if record.name == "audit.security"]
    assert len(messages) == 1
    assert "event=agent_repository_import" in messages[0]
    assert '"repository_id":42' in messages[0]


def test_delete_official_agent_api_emits_audit_entry(mocker, mock_auth_header, caplog):
    """Successful official agent deletion records operator and repository id."""
    import logging

    mocker.patch(
        "management.api.agent.agent_repository.get_current_user_context",
        return_value=("su_user", "tenant-1", "SU"),
    )
    mocker.patch(
        "management.api.agent.agent_repository.delete_official_agent_impl",
        return_value={"deleted": True},
    )

    with caplog.at_level(logging.INFO, logger="audit.security"):
        response = client.delete(
            "/repository/agent/official/management/5",
            headers=mock_auth_header,
        )

    assert response.status_code == 200
    messages = [record.getMessage() for record in caplog.records
                if record.name == "audit.security"]
    assert len(messages) == 1
    assert "event=agent_repository_official_delete" in messages[0]
    assert "user_id=su_user" in messages[0]
    assert '"repository_id":5' in messages[0]


def test_upload_agent_repository_icon_api_emits_audit_entry(
    mocker, mock_auth_header, caplog
):
    """Successful repository icon upload records filename, never the bytes."""
    import logging

    mocker.patch(
        "management.api.agent.agent_repository.get_current_user_id",
        return_value=("test_user", "test_tenant"),
    )
    mocker.patch(
        "management.api.agent.agent_repository.upload_agent_repository_icon_impl",
        new_callable=AsyncMock,
        return_value={"icon_url": "/icon/x"},
    )

    with caplog.at_level(logging.INFO, logger="audit.security"):
        response = client.post(
            "/repository/agent/7/versions/2/icon",
            files={"file": ("icon.png", b"image", "image/png")},
            headers=mock_auth_header,
        )

    assert response.status_code == 200
    messages = [record.getMessage() for record in caplog.records
                if record.name == "audit.security"]
    assert len(messages) == 1
    assert "event=agent_repository_icon_upload" in messages[0]
    assert '"agent_id":7' in messages[0]
    assert '"version_no":2' in messages[0]
    assert '"filename":"icon.png"' in messages[0]
    assert "image" not in messages[0]


@pytest.fixture(autouse=True)
def isolate_latest_review_projection(monkeypatch):
    """Keep API unit tests isolated from the new application-summary database query."""
    module = types.ModuleType("management.services.repository.reviews")
    module.attach_latest_reviews = MagicMock()
    monkeypatch.setitem(sys.modules, "management.services.repository.reviews", module)
