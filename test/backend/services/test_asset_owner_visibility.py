# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Unit tests for ASSET_OWNER visibility helpers."""

from permission.authorization import agent_debug as debug_access
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from contracts.constants.constants import ASSET_OWNER_ROLE, ASSET_OWNER_TENANT_ID, PERMISSION_EDIT, PERMISSION_PRIVATE, PERMISSION_READ

PROMPTS_HIDDEN_FLAG = "prompts_hidden"
from contracts.errors.exceptions import ValidationError
from management.services.permission import asset_owner as aov

ASSET_OWNER_RESOURCES_ROUTE = aov.ASSET_OWNER_RESOURCES_ROUTE
OWNER_MANAGE_ROUTE = aov.OWNER_MANAGE_ROUTE


class TestRequireAssetOwnerEnabled:
    @patch("management.services.permission.asset_owner.ENABLE_ASSET_OWNER_ROLE", False)
    def test_raises_when_feature_disabled(self):
        with pytest.raises(ValidationError, match="ASSET_OWNER feature is not enabled"):
            aov.require_asset_owner_enabled()

    @patch("management.services.permission.asset_owner.ENABLE_ASSET_OWNER_ROLE", True)
    def test_no_op_when_feature_enabled(self):
        aov.require_asset_owner_enabled()


class TestFilterAccessibleRoutes:
    @patch("management.services.permission.asset_owner.ENABLE_ASSET_OWNER_ROLE", True)
    def test_returns_routes_unchanged_when_enabled(self):
        routes = ["/home", ASSET_OWNER_RESOURCES_ROUTE, OWNER_MANAGE_ROUTE, "/settings"]
        assert aov.filter_accessible_routes_for_asset_owner_feature(routes) == routes

    @patch("management.services.permission.asset_owner.ENABLE_ASSET_OWNER_ROLE", False)
    def test_removes_asset_owner_routes_when_disabled(self):
        routes = ["/home", ASSET_OWNER_RESOURCES_ROUTE, OWNER_MANAGE_ROUTE, "/settings"]
        result = aov.filter_accessible_routes_for_asset_owner_feature(routes)
        assert ASSET_OWNER_RESOURCES_ROUTE not in result
        assert OWNER_MANAGE_ROUTE not in result
        assert result == ["/home", "/settings"]


class TestCanViewSkill:
    def test_asset_owner_skill_visible_to_asset_owner_tenant(self):
        assert aov.can_view_skill(ASSET_OWNER_TENANT_ID, ASSET_OWNER_TENANT_ID) is True

    def test_regular_skill_visible_to_any_tenant(self):
        assert aov.can_view_skill("regular_tenant", "other_tenant") is True
        assert aov.can_view_skill(None, "other_tenant") is True


class TestResolveAgentListPermission:
    def test_asset_owner_agent_read_only_for_non_asset_owner_role(self):
        agent = {"tenant_id": ASSET_OWNER_TENANT_ID, "created_by": "user1", "ingroup_permission": PERMISSION_EDIT}
        result = debug_access.resolve_agent_list_permission(
            user_role="ADMIN",
            agent=agent,
            user_id="user1",
            can_edit_all=True,
        )
        assert result == PERMISSION_READ

    def test_asset_owner_role_creator_gets_edit_on_asset_owner_agent(self):
        agent = {"tenant_id": ASSET_OWNER_TENANT_ID, "created_by": "user1", "ingroup_permission": PERMISSION_READ}
        result = debug_access.resolve_agent_list_permission(
            user_role=ASSET_OWNER_ROLE,
            agent=agent,
            user_id="user1",
            can_edit_all=False,
        )
        assert result == PERMISSION_EDIT

    def test_regular_agent_creator_gets_edit(self):
        agent = {"tenant_id": "tenant_a", "created_by": "user1", "ingroup_permission": PERMISSION_READ}
        result = debug_access.resolve_agent_list_permission(
            user_role="USER",
            agent=agent,
            user_id="user1",
            can_edit_all=False,
        )
        assert result == PERMISSION_EDIT

    def test_regular_agent_uses_ingroup_permission_when_not_creator(self):
        agent = {"tenant_id": "tenant_a", "created_by": "other", "ingroup_permission": PERMISSION_READ}
        result = debug_access.resolve_agent_list_permission(
            user_role="USER",
            agent=agent,
            user_id="user1",
            can_edit_all=False,
        )
        assert result == PERMISSION_READ


class TestApplyAgentDetailPromptVisibility:
    def test_masks_prompts_for_non_asset_owner_viewer(self):
        agent_info = {
            "tenant_id": ASSET_OWNER_TENANT_ID,
            "prompt": "duty",
        }
        result = aov.apply_agent_detail_prompt_visibility("regular_tenant", agent_info)
        assert result["prompt"] is None
        assert result[PROMPTS_HIDDEN_FLAG] is True
        assert agent_info["prompt"] == "duty"

    def test_no_mask_for_asset_owner_tenant_viewer(self):
        agent_info = {
            "tenant_id": ASSET_OWNER_TENANT_ID,
            "prompt": "duty",
        }
        result = aov.apply_agent_detail_prompt_visibility(ASSET_OWNER_TENANT_ID, agent_info)
        assert result["prompt"] == "duty"
        assert PROMPTS_HIDDEN_FLAG not in result

    def test_no_mask_for_regular_agent(self):
        agent_info = {
            "tenant_id": "tenant_a",
            "prompt": "duty",
        }
        result = aov.apply_agent_detail_prompt_visibility("regular_tenant", agent_info)
        assert result["prompt"] == "duty"
        assert PROMPTS_HIDDEN_FLAG not in result


class TestPostprocessKnowledgeVisibility:
    def test_passthrough_items(self):
        items = [{"knowledge_id": 1}, {"knowledge_id": 2}]
        result = aov.postprocess_knowledge_visibility(items, "ADMIN", "tenant_a")
        assert result is items
        assert result == items

    def test_custom_full_scope_role_gets_private_badge_on_foreign_private_agent(self):
        """agent:full_scope widens groups but never grants edit on a foreign PRIVATE draft."""
        agent = {"tenant_id": "tenant_a", "created_by": "other", "ingroup_permission": PERMISSION_PRIVATE}
        result = debug_access.resolve_agent_list_permission(
            user_role="R10001",
            agent=agent,
            user_id="user1",
            can_edit_all=True,
            private_bypass=False,
        )
        assert result == PERMISSION_PRIVATE

    def test_builtin_admin_keeps_edit_badge_on_foreign_private_agent(self):
        """Built-in tenant administrators keep the legacy whole-catalog reach."""
        agent = {"tenant_id": "tenant_a", "created_by": "other", "ingroup_permission": PERMISSION_PRIVATE}
        result = debug_access.resolve_agent_list_permission(
            user_role="ADMIN",
            agent=agent,
            user_id="user1",
            can_edit_all=True,
            private_bypass=True,
        )
        assert result == PERMISSION_EDIT

    def test_creator_keeps_edit_badge_on_own_private_agent(self):
        agent = {"tenant_id": "tenant_a", "created_by": "user1", "ingroup_permission": PERMISSION_PRIVATE}
        result = debug_access.resolve_agent_list_permission(
            user_role="R10001",
            agent=agent,
            user_id="user1",
            can_edit_all=False,
            private_bypass=False,
        )
        assert result == PERMISSION_EDIT
