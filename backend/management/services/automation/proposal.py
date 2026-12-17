# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Backend adapter for the SDK scheduled-task proposal tool.

This module is the only bridge between AgentLoop runtime identity and the
automation domain. The extraction model receives the trusted user message and
time settings only; Agent/runtime fields are applied after extraction.
"""

from __future__ import annotations

import asyncio

import json
import logging
from typing import Any, Callable, Dict, Optional

from management.db.automation import repository as agent_automation_db
from nexent.core.agents.contracts.config import ToolConfig
from nexent.core.concurrency import ManagedTaskSpec, get_current_thread_manager
from infrastructure.agent_tool_config import build_automation_proposal_tool
from infrastructure.automation_proposal_tool import AutomationToolRuntimeContext as AutomationToolRuntimeContext, propose_from_tool

from management.services.agent.preparation.context import strip_current_time_prefix as strip_current_time_prefix
from management.services.automation.service import agent_automation_facade


logger = logging.getLogger("agent_automation.tool_adapter")





def _run_coroutine(coro):
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    manager = get_current_thread_manager()
    if manager is None:
        from nexent.core.agents.orchestration.entry import _get_default_agent_thread_manager

        manager = _get_default_agent_thread_manager()
    return manager.run_sync(
        "model-tool-io",
        ManagedTaskSpec(
            task_name="automation-tool-coroutine",
            owner="runtime",
        ),
        asyncio.run,
        coro,
    )


class AgentLoopAutomationToolAdapter:
    def build_tool_config(
        self,
        *,
        tenant_id: str,
        user_id: str,
        conversation_id: int,
        agent_id: int,
        user_message: str,
        agent_version_no: Optional[int],
        model_id: Optional[int],
        tool_params: Optional[Dict[str, Any]],
        has_attachments: bool,
        language: str,
    ) -> ToolConfig:
        """Build the system-injected tool config for one interactive run."""
        from management.services.conversation.service import (
            get_current_run_user_message_id,
        )

        context = AutomationToolRuntimeContext(
            tenant_id=tenant_id,
            user_id=user_id,
            conversation_id=conversation_id,
            agent_id=agent_id,
            user_message=user_message,
            source_message_id=get_current_run_user_message_id(
                conversation_id,
                user_id,
            ),
            agent_version_no=agent_version_no,
            model_id=model_id,
            tool_params=tool_params,
            has_attachments=has_attachments,
        )
        return build_automation_proposal_tool(self.build_callback(context))

    def build_callback(
        self,
        context: AutomationToolRuntimeContext,
    ) -> Callable[[str], Dict[str, Any]]:
        def create_proposal(request_text: str) -> Dict[str, Any]:
            return _run_coroutine(self.create_proposal(context, request_text))

        return create_proposal

    async def create_proposal(
        self,
        context: AutomationToolRuntimeContext,
        request_text: str,
    ) -> Dict[str, Any]:
        return await propose_from_tool(context, agent_automation_facade.create_proposal)


agent_loop_automation_tool_adapter = AgentLoopAutomationToolAdapter()


def link_persisted_proposal_card(
    content: str,
    tenant_id: str,
    user_id: str,
    message_id: int,
    unit_id: int,
) -> bool:
    """Attach a persisted conversation unit to its proposal for later card updates."""
    try:
        payload = json.loads(content)
        proposal_id = int(payload["proposal_id"])
    except (KeyError, TypeError, ValueError, json.JSONDecodeError):
        logger.warning("Invalid persisted automation proposal event payload")
        return False
    return agent_automation_db.link_proposal_message_unit(
        proposal_id,
        tenant_id,
        user_id,
        message_id,
        unit_id,
    )
