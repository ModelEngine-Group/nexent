# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Verify Runtime confirmation revalidates the saved proposal before writing."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, call

import pytest
from agentos.protocol import AgentRunReference
from contracts.agent.automation import CapabilityResolution
from runtime.agentos.automation import proposals as automation_proposals

from agentos.identity import ServicePrincipal
from tools.automation.proposal_tool import AutomationToolRuntimeContext


@pytest.fixture(autouse=True)
def _automation_configuration(monkeypatch):
    snapshot = SimpleNamespace(
        get=lambda key: {"AGENT_AUTOMATION_DEFAULT_TIMEOUT_SECONDS": 1800}[key],
    )
    monkeypatch.setattr(
        "infrastructure.automation_confirmation.get_config_snapshot",
        lambda: snapshot,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("executable", [True, False])
async def test_chat_confirmation_uses_saved_agent_version(mocker, executable):
    now = datetime.now(timezone.utc)
    actor = ServicePrincipal(user_id="owner", tenant_id="tenant")
    reference = AgentRunReference(conversation_id=80, run_id="1" * 32)
    context = AutomationToolRuntimeContext(
        tenant_id="tenant",
        user_id="owner",
        conversation_id=80,
        agent_id=99,
        agent_version_no=9,
        user_message="确认创建",
        source_message_id=84,
        confirmation_before_index=2,
        confirmation_action="explicit",
        confirm_from_chat=True,
    )
    proposal = {
        "proposal_id": 11,
        "agent_id": 77,
        "conversation_id": 80,
        "status": "PENDING",
        "expires_at": now + timedelta(hours=2),
        "proposed_task": {
            "title": "Daily report", "instruction": "Summarize the report", "agent_version_no": 5,
            "schedule_trigger": {"mode": "ONCE", "rule_type": "AT", "timezone": "UTC", "start_at": now + timedelta(days=1)},
        },
    }

    async def local_io(_name, function, *args):
        return function(*args)

    mocker.patch.object(automation_proposals, "_run_io", side_effect=local_io)
    mocker.patch.object(automation_proposals, "load_automation_context", return_value=context)
    mocker.patch.object(automation_proposals.proposals, "list_confirmation_proposals", return_value=[proposal])
    mocker.patch.object(automation_proposals.proposals, "get_proposal", return_value=proposal)
    commit = mocker.patch.object(
        automation_proposals.proposals, "create_task_from_proposal",
        return_value={"task_id": 12, "agent_id": 77, "agent_version_no": 5},
    )
    mocker.patch.object(automation_proposals.conversations, "previous_automation_invitation", return_value=11)
    mocker.patch.object(automation_proposals.conversations, "read_automation_conversation", return_value={})
    mocker.patch.object(automation_proposals, "_name_task", side_effect=lambda task, *_: task)
    write_card = mocker.patch.object(automation_proposals, "_write_confirmation_card")
    resolve = AsyncMock(return_value=CapabilityResolution(executable=executable))

    result = await automation_proposals.execute_automation_proposal(reference, actor, resolve_capabilities=resolve)

    expected = call(
        agent_id=77, tenant_id="tenant", user_id="owner", instruction="Summarize the report", version_no=5,
    )
    if executable:
        assert result["confirmation"] == {"proposal_id": 11, "task_id": 12}
        assert resolve.await_args_list == [expected, expected]
        record, confirmed_proposal, user_id = commit.call_args.args
        assert (record["agent_id"], record["agent_version_no"], record["tenant_id"]) == (77, 5, "tenant")
        assert (confirmed_proposal, user_id) == (proposal, "owner")
        write_card.assert_called_once()
    else:
        assert result["status"] == "needs_clarification"
        assert resolve.await_args_list == [expected]
        commit.assert_not_called()
        write_card.assert_not_called()
