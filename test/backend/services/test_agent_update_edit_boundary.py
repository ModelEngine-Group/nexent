# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""All Agent updates must enforce edit authorization before mutation."""

import pytest

from contracts.agent import AgentInfoRequest
from contracts.authentication import AuthenticatedIdentity
from contracts.errors.exceptions import AgentNotFoundError, ForbiddenError
from infrastructure import agent_debug_access
from management.services.agent import authorization, service
from management.services.skill import shared_tool


@pytest.fixture
def boundary(mocker):
    mocker.patch.object(service, 'is_system_agent', return_value=False)
    mocker.patch.object(service, 'build_reasoning_snapshot', return_value=None)
    lookup = mocker.patch.object(authorization, 'query_agent_records_for_nl2agent', return_value=[
        {'agent_id': 1, 'version_no': 0, 'created_by': 'user'},
    ])
    mocker.patch.object(authorization, 'get_user_role_by_tenant', return_value='DEV')
    writes = [mocker.patch.object(service, name) for name in ('update_agent', 'update_related_agents', 'create_or_update_tool_by_tool_info')]
    writes.append(mocker.patch.object(service.skill_db, 'create_or_update_skill_by_skill_info'))
    external = mocker.patch.object(service.a2a_agent_db, 'get_external_agent_by_id', return_value={'id': 2})
    writes.append(mocker.patch.object(service.a2a_agent_db, 'add_external_agent_relation'))
    return (lookup, writes, external)


@pytest.mark.asyncio
@pytest.mark.parametrize('payload', [{'name': 'changed'}, {'related_agent_ids': []}, {'related_external_agent_ids': []}])
async def test_read_only_update_without_protocol_field_is_denied(boundary, payload):
    lookup, writes, _ = boundary
    lookup.return_value[0].update(created_by='owner', ingroup_permission='READ_ONLY')
    with pytest.raises(ForbiddenError):
        await service.update_agent_info_impl(AgentInfoRequest(agent_id=1, **payload), AuthenticatedIdentity('user', 'tenant'))
    for write in writes:
        write.assert_not_called()


@pytest.mark.asyncio
async def test_foreign_parent_update_is_denied(boundary):
    lookup, writes, _ = boundary
    lookup.return_value = []
    with pytest.raises(AgentNotFoundError):
        await service.update_agent_info_impl(AgentInfoRequest(agent_id=1, name='changed'), AuthenticatedIdentity('user', 'tenant'))
    for write in writes:
        write.assert_not_called()


@pytest.mark.asyncio
async def test_foreign_external_selection_does_not_modify_parent(boundary):
    _, writes, external = boundary
    external.return_value = None
    with pytest.raises(AgentNotFoundError):
        await service.update_agent_info_impl(AgentInfoRequest(agent_id=1, name='changed', related_external_agent_ids=[2]), AuthenticatedIdentity('user', 'tenant'))
    external.assert_called_once_with(2, 'tenant')
    for write in writes:
        write.assert_not_called()


@pytest.mark.asyncio
async def test_missing_reference_during_persistence_is_not_silently_accepted(boundary, mocker):
    _, writes, _ = boundary
    mocker.patch.object(service.a2a_agent_db, 'list_external_relations_by_local_agent', return_value=[])
    writes[-1].side_effect = AgentNotFoundError('Agent not found')
    with pytest.raises(AgentNotFoundError):
        await service.update_agent_info_impl(AgentInfoRequest(agent_id=1, related_external_agent_ids=[2]), AuthenticatedIdentity('user', 'tenant'))
    writes[-1].assert_called_once_with(local_agent_id=1, external_agent_id=2, tenant_id='tenant', user_id='user')


@pytest.mark.asyncio
@pytest.mark.parametrize("groups, allowed", [([42], False), ([42, 7], True)], ids=["removed-from-group", "current-member"])
async def test_bulk_tool_save_checks_current_draft_membership_before_writes(mocker, groups, allowed):
    draft = {
        "agent_id": 1, "tenant_id": "tenant", "version_no": 0, "created_by": "owner",
        "group_ids": "7", "ingroup_permission": "EDIT",
    }
    mocker.patch.object(service, "is_system_agent", return_value=False)
    mocker.patch.object(authorization, "query_agent_records_for_nl2agent", return_value=[draft])
    mocker.patch.object(authorization, "get_user_role_by_tenant", return_value="DEV")
    memberships = mocker.patch.object(agent_debug_access, "query_group_ids_by_user_in_tenant", return_value=groups)
    mocker.patch.object(service, "build_reasoning_snapshot", return_value=None)
    mocker.patch.object(service, "query_tools_by_ids", return_value=[{"tool_id": 9}])
    mocker.patch.object(service, "query_tool_instances_by_agent_id", return_value=[{"tool_id": 9, "enabled": True}])
    update = mocker.patch.object(service, "update_agent")
    bulk = mocker.patch.object(shared_tool, "apply_bulk_shared_bindings", return_value=(set(), {9}))
    tool_write = mocker.patch.object(service, "create_or_update_tool_by_tool_info")
    request = AgentInfoRequest(
        agent_id=1, name="updated", enabled_tool_ids=[9], shared_tool_params={9: {"max_results": 3}},
    )
    identity = AuthenticatedIdentity("developer", "tenant")

    if allowed:
        assert await service.update_agent_info_impl(request, identity) == {"agent_id": 1}
        update.assert_called_once_with(1, request, "developer")
        bulk.assert_called_once_with(1, "tenant", "developer", None, None, [9], {9: {"max_results": 3}})
    else:
        with pytest.raises(ForbiddenError):
            await service.update_agent_info_impl(request, identity)
        update.assert_not_called()
        bulk.assert_not_called()
    tool_write.assert_not_called()
    memberships.assert_called_once_with("developer", "tenant")
