# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""MCP listing timestamps, permissions, and deployment filters."""

from datetime import datetime, timezone
from unittest.mock import patch

import pytest

from test.backend.services.test_mcp_management_service import svc_mod


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "published_at, expected",
    [
        ("2026-11-13T08:30:00Z", "2026-11-13T08:30:00Z"),
        ("2026-11-13T16:30:00+08:00", "2026-11-13T16:30:00+08:00"),
        (datetime(2026, 11, 13, 8, 30, tzinfo=timezone.utc), "2026-11-13T08:30:00+00:00"),
        (None, None),
        ("", None),
    ],
)
async def test_list_community_mcp_preserves_published_timestamp(published_at, expected):
    row = {"market_id": 7, "mcp_name": "visible-service", "review_status": "shared", "published_at": published_at}
    with patch.object(svc_mod, "_get_user_role", return_value=("ADMIN",)), \
            patch.object(svc_mod, "get_mcp_market_records", return_value={"count": 1, "total": 1, "page": 1, "items": [row]}):
        result = await svc_mod.list_community_mcp_services(
            tenant_id="tenant", user_id="viewer", page=1, limit=12
        )
    assert result["count"] == result["total"] == 1
    assert result["page"] == 1
    assert result["items"][0]["communityId"] == 7
    assert result["items"][0]["publishedAt"] == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "role,publisher_tenant,publisher_user,can_take_down",
    [
        ("SU", "other", "publisher", True),
        ("ADMIN", "tenant", "publisher", True),
        ("ADMIN", "other", "publisher", False),
        ("DEV", "tenant", "viewer", True),
        ("DEV", "tenant", "publisher", False),
        # USER holds mcp_market:delete, scoped to its own tenant and listings.
        ("USER", "tenant", "viewer", True),
        ("USER", "tenant", "publisher", False),
        ("USER", "other", "viewer", False),
        ("OPS", "tenant", "viewer", False),
    ],
)
async def test_list_community_mcp_exposes_listing_permission_and_forwards_deployment_filter(
    monkeypatch, role, publisher_tenant, publisher_user, can_take_down,
):
    row = {"market_id": 7, "mcp_name": "service", "tenant_id": publisher_tenant, "user_id": publisher_user}
    monkeypatch.setattr(svc_mod, "ENABLE_CROSS_TENANT_RESOURCE_REPOSITORY", True)
    monkeypatch.setattr(svc_mod, "_get_user_role", lambda _: (role,))
    monkeypatch.setattr(svc_mod, "query_group_ids_by_user", lambda _: [])
    monkeypatch.setattr(svc_mod, "enrich_cas_usernames", lambda *_: None)
    with patch.object(svc_mod, "get_mcp_market_records", return_value={"items": [row]}) as listing:
        result = await svc_mod.list_community_mcp_services(
            tenant_id="tenant", user_id="viewer", deployment_type="container",
        )

    assert result["items"][0]["canTakeDown"] is can_take_down
    assert listing.call_args.kwargs["tenant_id"] is None
    assert listing.call_args.kwargs["deployment_type"] == "container"
