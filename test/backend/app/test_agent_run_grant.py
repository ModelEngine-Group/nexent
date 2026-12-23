# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""The Agent grant at the native run entry points of the Management compiler.

The grant decision itself has its own tests; these run the real check with the
Agent row, the role and the grant table served from memory.
"""

from unittest.mock import AsyncMock

import pytest

from contracts.agent.requests import AgentRequest
from agentos.protocol import AgentRunReference, EvaluationAgentRun
from contracts.errors.exceptions import WorkbenchError
from management.services.agent.preparation import evaluation_snapshot, run
from permission.authorization.grants import GrantAction
from test.common.agent_grants import AgentGrants

TENANT = "a"
AGENT = {"agent_id": 7, "tenant_id": TENANT, "created_by": "author"}
GRANT_TASKS = ("snapshot-evaluation-grant", "snapshot-conversation-grant")


@pytest.fixture
def grants(mocker):
    return AgentGrants(mocker)


@pytest.fixture
def agent_row(mocker):
    """Serve the Agent row and the caller's role without a database."""
    mocker.patch.object(evaluation_snapshot, "get_user_role_by_tenant", return_value="USER")
    return mocker.patch(
        "infrastructure.rdb.agent_snapshot_records.search_agent_info_by_agent_id", return_value=dict(AGENT),
    )


@pytest.fixture
def offloads(monkeypatch):
    """Record each blocking call and still run it through the real thread manager."""
    seen = []
    real = evaluation_snapshot.run_blocking

    async def record(task_name, fn, *args, lane="model-tool-io", owner="sdk", **kwargs):
        seen.append((task_name, lane, owner))
        return await real(task_name, fn, *args, lane=lane, owner=owner, **kwargs)

    monkeypatch.setattr(evaluation_snapshot, "run_blocking", record)
    return seen


@pytest.fixture
def compile_run(mocker):
    return mocker.patch.object(run, "create_agent_run_info", new_callable=AsyncMock)


def turn(**overrides):
    fields = {"query": "hello", "agent_id": 7, "version_no": 3, "conversation_id": 42, **overrides}
    request = AgentRequest(**fields)
    return request, AgentRunReference(conversation_id=42, run_id="a" * 32)


def evaluation_case():
    return EvaluationAgentRun(agent_id=7, version_no=3, query="hello", conversation_id=-42)


def assert_not_runnable(error):
    assert error.value.code == "AGENT_NOT_RUNNABLE"
    assert error.value.status_code == 403


class TestEvaluationCase:
    @pytest.mark.asyncio
    async def test_a_case_without_a_grant_is_denied_before_compilation(self, grants, agent_row, compile_run, offloads):
        with pytest.raises(WorkbenchError) as error:
            await evaluation_snapshot.prepare_evaluation_snapshot(evaluation_case(), "reader", TENANT)

        assert_not_runnable(error)
        compile_run.assert_not_awaited()
        # The row is read at the version the case compiles.
        agent_row.assert_called_once_with(7, TENANT, 3)
        assert ("snapshot-evaluation-grant", "control-io", "management") in offloads

    @pytest.mark.asyncio
    @pytest.mark.parametrize("grant", [GrantAction.VIEW, GrantAction.EDIT])
    async def test_a_case_with_a_grant_is_compiled(self, grants, agent_row, compile_run, grant):
        grants.grant(7, grant)

        prepared = await evaluation_snapshot.prepare_evaluation_snapshot(evaluation_case(), "reader", TENANT)

        assert prepared is compile_run.return_value
        assert compile_run.await_args.kwargs["override_version_no"] == 3

    @pytest.mark.asyncio
    async def test_a_case_of_a_builtin_agent_needs_no_grant(self, grants, agent_row, compile_run):
        agent_row.return_value = {**AGENT, "agent_origin": "SYSTEM"}

        prepared = await evaluation_snapshot.prepare_evaluation_snapshot(evaluation_case(), "reader", TENANT)

        assert prepared is compile_run.return_value


class TestConversationTurn:
    @pytest.mark.asyncio
    async def test_a_turn_without_a_grant_is_denied_before_compilation(self, mocker, grants, agent_row, compile_run, offloads):
        conversation = mocker.patch.object(evaluation_snapshot, "get_conversation", return_value={})
        memory = mocker.patch.object(evaluation_snapshot, "get_memory_switch", return_value=False)
        request, reference = turn()

        with pytest.raises(WorkbenchError) as error:
            await evaluation_snapshot.prepare_conversation_snapshot(request, reference, "reader", TENANT)

        assert_not_runnable(error)
        assert conversation.call_args.kwargs == {"user_id": "reader", "tenant_id": TENANT}
        memory.assert_not_called()
        compile_run.assert_not_awaited()
        assert ("snapshot-conversation-grant", "control-io", "management") in offloads

    @pytest.mark.asyncio
    @pytest.mark.parametrize("grant", [GrantAction.VIEW, GrantAction.EDIT])
    async def test_a_turn_with_a_grant_is_compiled(self, mocker, grants, agent_row, compile_run, grant):
        grants.grant(7, grant)
        mocker.patch.object(evaluation_snapshot, "get_conversation", return_value={})
        mocker.patch.object(evaluation_snapshot, "get_memory_switch", return_value=False)
        request, reference = turn()

        prepared = await evaluation_snapshot.prepare_conversation_snapshot(request, reference, "reader", TENANT)

        assert prepared is compile_run.return_value
        assert compile_run.await_args.kwargs["override_version_no"] == 3
        assert compile_run.await_args.kwargs["tenant_id"] == TENANT

    @pytest.mark.asyncio
    async def test_a_turn_without_a_requested_version_reads_the_current_version(self, mocker, grants, agent_row, compile_run):
        mocker.patch.object(evaluation_snapshot, "get_conversation", return_value={})
        mocker.patch("management.services.knowledge_base.scope.query_current_version_no", return_value=5)
        request, reference = turn(version_no=None)

        with pytest.raises(WorkbenchError):
            await evaluation_snapshot.prepare_conversation_snapshot(request, reference, "reader", TENANT)

        # The decision covers the same version the turn compiles.
        agent_row.assert_called_once_with(7, TENANT, 5)

    @pytest.mark.asyncio
    async def test_a_workbench_turn_is_authorized_through_its_mounts_instead(self, mocker, grants, agent_row, offloads):
        mocker.patch.object(evaluation_snapshot, "get_conversation", return_value={})
        # The stage right after the grant check reports that it was reached.
        mocker.patch("plugins.memory.io.memory_deadline", side_effect=RuntimeError("grant check passed"))
        request, reference = turn()

        with pytest.raises(RuntimeError, match="grant check passed"):
            await evaluation_snapshot.prepare_conversation_snapshot(request, reference, "reader", TENANT, workbench=object())

        agent_row.assert_not_called()
        assert not set(GRANT_TASKS) & {name for name, _, _ in offloads}

    @pytest.mark.asyncio
    async def test_a_debug_request_returns_before_the_grant_check(self, mocker, grants, agent_row, offloads):
        mocker.patch.object(evaluation_snapshot, "get_conversation", return_value={})
        request, reference = turn(is_debug=True, version_no=0)

        prepared = await evaluation_snapshot.prepare_conversation_snapshot(request, reference, "reader", TENANT)

        # Debug runs are authorized by ``authorize_debug_version`` instead.
        assert prepared is None
        agent_row.assert_not_called()
        assert not set(GRANT_TASKS) & {name for name, _, _ in offloads}

    @pytest.mark.asyncio
    async def test_a_grant_on_another_agent_does_not_allow_the_turn(self, mocker, grants, agent_row, compile_run):
        mocker.patch.object(evaluation_snapshot, "get_conversation", return_value={})
        grants.grant(8, GrantAction.EDIT)
        request, reference = turn()

        with pytest.raises(WorkbenchError):
            await evaluation_snapshot.prepare_conversation_snapshot(request, reference, "reader", TENANT)

        compile_run.assert_not_awaited()
