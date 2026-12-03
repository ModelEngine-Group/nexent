# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Agent deletion pauses bound automation tasks without blocking the deletion."""

from contextlib import ExitStack
from unittest.mock import patch

import pytest

from management.services.agent.management import delete_agent_impl


def _enter_delete_patches(stack, **pause):
    """Stub every deletion collaborator; return the delete and pause mocks."""
    stack.enter_context(patch("management.services.agent.management.is_system_agent", return_value=False))
    stack.enter_context(patch(
        "management.services.agent.management.search_agent_info_by_agent_id",
        return_value={"tenant_id": "tenant"},
    ))
    delete_agent = stack.enter_context(patch("management.services.agent.management.delete_agent_by_id"))
    stack.enter_context(patch("management.services.agent.management.delete_agent_relationship"))
    stack.enter_context(patch("management.services.agent.management.delete_tools_by_agent_id"))
    stack.enter_context(patch("management.services.agent.management.skill_db.delete_skills_by_agent_id"))
    stack.enter_context(patch("management.services.agent.management.TagManagementService.cleanup_resource_assignments"))
    pause_mock = stack.enter_context(patch(
        "management.services.agent.management.automation_db.pause_tasks_by_agent", **pause,
    ))
    return delete_agent, pause_mock


@pytest.mark.asyncio
async def test_delete_agent_pauses_bound_automation_tasks():
    with ExitStack() as stack:
        delete_agent, pause_mock = _enter_delete_patches(stack, return_value=2)
        await delete_agent_impl(8, "tenant", "user")

    delete_agent.assert_called_once_with(8, "tenant", "user", protect_published_references=True)
    pause_mock.assert_called_once_with(8, "tenant", "user")


@pytest.mark.asyncio
async def test_delete_agent_without_bound_tasks_still_succeeds():
    with ExitStack() as stack:
        delete_agent, pause_mock = _enter_delete_patches(stack, return_value=0)
        await delete_agent_impl(8, "tenant", "user")

    delete_agent.assert_called_once_with(8, "tenant", "user", protect_published_references=True)
    pause_mock.assert_called_once_with(8, "tenant", "user")


@pytest.mark.asyncio
async def test_pause_failure_does_not_block_agent_deletion():
    with ExitStack() as stack:
        delete_agent, _ = _enter_delete_patches(
            stack, side_effect=RuntimeError("automation database unavailable"),
        )
        await delete_agent_impl(8, "tenant", "user")

    delete_agent.assert_called_once_with(8, "tenant", "user", protect_published_references=True)


@pytest.mark.asyncio
async def test_failed_deletion_never_pauses_tasks():
    with ExitStack() as stack:
        delete_agent, pause_mock = _enter_delete_patches(stack, return_value=1)
        delete_agent.side_effect = Exception("delete failed")
        with pytest.raises(ValueError, match="Failed to delete agent"):
            await delete_agent_impl(8, "tenant", "user")

    pause_mock.assert_not_called()