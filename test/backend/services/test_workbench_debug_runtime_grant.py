# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Verify Workbench debug grants follow the signed run's lifetime."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from agentos.errors import ConversationRunError
from redis.exceptions import ConnectionError

from contracts.agent.requests import WorkbenchSessionConfig
from agentos.protocol import ToolBinding, WorkbenchDebugSkillLookup, WorkbenchSkillMounts
from contracts.constants import environment
from agentos.identity import ServicePrincipal
from infrastructure.redis import workbench_debug_grant
from management.services.agent.runtime import client as runtime_client

RUN_ID = "a" * 32


@pytest.mark.parametrize("outcome", ["lookup-failure", "runtime-failure", "non-200", "successful", "image", "cleanup-failure"])
async def test_workbench_debug_grant_is_revoked_unless_the_browser_still_needs_images(mocker, outcome):
    async def inline(_label, fn, *args, lane, owner):
        assert (lane, owner) == ("control-io", "management")
        return fn(*args)

    mocker.patch.object(runtime_client, "run_blocking", side_effect=inline)
    open_grant = mocker.patch.object(runtime_client, "open_workbench_debug_grant")
    close_grant = mocker.patch.object(runtime_client, "close_workbench_debug_grant")
    config = WorkbenchSessionConfig(mode="generic_chat", skill_mounts=[{"skill_id": 45, "config_values": {"size": "small"}}])
    resource = SimpleNamespace(agent_id=7, version_no=2, workbench_skill_refs=[{"skill_id": 45}], tools=[])
    if outcome in {"image", "non-200"}:
        resource.tools = [ToolBinding(tool_id="ind_aidp_search", version="4")]
    payload = SimpleNamespace(run_id=RUN_ID, resource=resource)
    prepared = SimpleNamespace(payload=payload, workbench=config)
    response = SimpleNamespace(status_code=503 if outcome == "non-200" else 200)
    client = SimpleNamespace(run_ephemeral=AsyncMock(return_value=response))
    if outcome == "lookup-failure":
        open_grant.side_effect = ConnectionError
        with pytest.raises(ConversationRunError) as denied:
            await runtime_client._run_prepared_debug(client, prepared, "actor", "tenant")
        assert denied.value.status_code == 503
        assert denied.value.detail == {"code": "AGENTOS_WORKBENCH_SCOPE_UNAVAILABLE"}
        client.run_ephemeral.assert_not_awaited()
    elif outcome == "runtime-failure":
        client.run_ephemeral.side_effect = RuntimeError("runtime unavailable")
        with pytest.raises(RuntimeError, match="runtime unavailable"):
            await runtime_client._run_prepared_debug(client, prepared, "actor", "tenant")
    else:
        if outcome == "cleanup-failure":
            close_grant.side_effect = ConnectionError
        assert await runtime_client._run_prepared_debug(client, prepared, "actor", "tenant") is response

    open_grant.assert_called_once_with(
        WorkbenchDebugSkillLookup(run_id=RUN_ID, agent_id=7, agent_version=2), ServicePrincipal("actor", "tenant"),
        WorkbenchSkillMounts(mounts=[{"skill_id": 45, "config_values": {"size": "small"}}]),
    )
    if outcome in {"image", "lookup-failure"}:
        close_grant.assert_not_called()
    else:
        close_grant.assert_called_once_with(RUN_ID)


@pytest.mark.parametrize("ownership", ["match", "other_user", "other_tenant", "other_version", "expired"])
def test_signed_release_only_deletes_the_matching_debug_grant(mocker, ownership):
    store = mocker.Mock()
    mocker.patch.object(workbench_debug_grant, "get_redis_client", return_value=store)
    scope = WorkbenchDebugSkillLookup(run_id=RUN_ID, agent_id=7, agent_version=2)
    actor = ServicePrincipal("actor", "tenant")
    workbench_debug_grant.open_workbench_debug_grant(scope, actor, WorkbenchSkillMounts(mounts=[]))
    key, payload = store.set.call_args.args
    store.get.return_value = None if ownership == "expired" else payload
    released_scope = scope.model_copy(update={"agent_version": 3}) if ownership == "other_version" else scope
    released_actor = ServicePrincipal(
        "another" if ownership == "other_user" else actor.user_id,
        "other-tenant" if ownership == "other_tenant" else actor.tenant_id,
    )

    workbench_debug_grant.release_workbench_debug_grant(released_scope, released_actor)

    store.get.assert_called_once_with(key)
    if ownership == "match":
        store.delete.assert_called_once_with(key)
    else:
        store.delete.assert_not_called()


def test_debug_grant_seals_credentials_until_membership_is_confirmed(mocker, monkeypatch):
    from contextlib import nullcontext

    store = mocker.Mock()
    mocker.patch.object(workbench_debug_grant, "get_redis_client", return_value=store)
    mocker.patch.object(workbench_debug_grant, "get_db_session", return_value=nullcontext(object()))
    membership = mocker.patch.object(workbench_debug_grant, "tenant_membership_matches", return_value=True)
    monkeypatch.setattr(environment, "JWT_SECRET", "test-debug-sealing-key")
    scope = WorkbenchDebugSkillLookup(run_id=RUN_ID, agent_id=7, agent_version=2)
    actor = ServicePrincipal("actor", "tenant")
    mounts = WorkbenchSkillMounts(mounts=[{"skill_id": 45, "config_values": {"password": "synthetic-debug-secret"}}])

    workbench_debug_grant.open_workbench_debug_grant(scope, actor, mounts)
    _, payload = store.set.call_args.args
    assert "synthetic-debug-secret" not in payload
    store.get.return_value = payload
    assert workbench_debug_grant.read_workbench_debug_grant(scope, actor) == mounts
    membership.return_value = False
    assert workbench_debug_grant.read_workbench_debug_grant(scope, actor) is None
