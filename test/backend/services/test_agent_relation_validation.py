# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Reject invalid relationship selections before any configuration writes."""

import pytest

from contracts.agent import AgentInfoRequest
from contracts.authentication import AuthenticatedIdentity
from contracts.errors.exceptions import AgentNotFoundError, AgentRelationValidationError
from management.services.agent import service


@pytest.fixture
def boundary(mocker):
    mocker.patch.object(service, 'is_system_agent', return_value=False)
    mocker.patch.object(service, 'get_user_tenant_by_user_id', return_value={})
    lookup = mocker.patch.object(
        service, 'search_agent_info_by_agent_id', return_value={'agent_id': 1, 'created_by': 'user'}
    )
    children = mocker.patch.object(service, 'query_sub_agents_id_list', return_value=[])
    writes = [mocker.patch.object(service, name) for name in ('create_agent', 'update_agent', 'update_related_agents', 'create_or_update_tool_by_tool_info')]
    writes.append(mocker.patch.object(service.skill_db, 'create_or_update_skill_by_skill_info'))
    return (lookup, children, writes)


@pytest.mark.asyncio
@pytest.mark.parametrize('payload', [{'related_agent_ids': [1]}, {'related_agent_ids': [1, 999]}, {'related_agent_ids': [2, 2]}, {'related_agents': [{'agent_id': 1}]}, {'related_agents': [{'agent_id': 2}, {'agent_id': 2}]}, {'related_agent_ids': [2], 'related_agents': [{'agent_id': 3}]}])
async def test_invalid_selection_stops_all_writes(boundary, payload):
    lookup, children, writes = boundary
    with pytest.raises(AgentRelationValidationError):
        await service.update_agent_info_impl(AgentInfoRequest(agent_id=1, name='changed', **payload), AuthenticatedIdentity('user', 'tenant'))
    for write in writes:
        write.assert_not_called()
    lookup.assert_called_once_with(1, 'tenant')
    children.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize('error_type', [AgentNotFoundError, RuntimeError])
@pytest.mark.parametrize('payload', [{'related_agent_ids': [999]}, {'related_agents': [{'agent_id': 999, 'version_no': 3}]}])
async def test_target_lookup_failure_stops_all_writes(boundary, mocker, error_type, payload):
    lookup, children, writes = boundary
    lookup.side_effect = [lookup.return_value, error_type('not visible or unavailable')]
    with pytest.raises(error_type):
        await service.update_agent_info_impl(AgentInfoRequest(agent_id=1, **payload), AuthenticatedIdentity('user', 'tenant'))
    for write in writes:
        write.assert_not_called()
    version_no = 3 if 'related_agents' in payload else 0
    assert lookup.call_args_list == [mocker.call(1, 'tenant'), mocker.call(999, 'tenant', version_no=version_no)]
    children.assert_not_called()


@pytest.mark.asyncio
async def test_indirect_cycle_stops_all_writes(boundary):
    lookup, children, writes = boundary
    children.side_effect = lambda main_agent_id, **kwargs: {2: [3], 3: [1]}[main_agent_id]
    with pytest.raises(AgentRelationValidationError, match='Circular dependency'):
        await service.update_agent_info_impl(AgentInfoRequest(agent_id=1, related_agent_ids=[2]), AuthenticatedIdentity('user', 'tenant'))
    for write in writes:
        write.assert_not_called()


@pytest.mark.parametrize("payload, expected", [
    ({}, None),
    ({"related_agent_ids": []}, []),
    ({"related_agents": []}, []),
    ({"related_agent_ids": [2]}, [{"agent_id": 2, "version_no": None}]),
    ({"related_agents": [{"agent_id": 2, "version_no": 3}]}, [{"agent_id": 2, "version_no": 3}]),
    ({"related_agent_ids": [2], "related_agents": [{"agent_id": 2, "version_no": 3}]},
     [{"agent_id": 2, "version_no": 3}]),
])
def test_valid_selection_and_patch_semantics(boundary, payload, expected):
    lookup, children, _ = boundary
    assert service._validate_agent_relationships(AgentInfoRequest(agent_id=1, **payload), "tenant") == expected
    if expected:
        version = expected[0]["version_no"] or 0
        lookup.assert_called_once_with(2, "tenant", version_no=version)
        children.assert_called_once_with(main_agent_id=2, tenant_id="tenant", version_no=version)
    else:
        lookup.assert_not_called()
        children.assert_not_called()


def test_shared_descendant_is_not_a_cycle(boundary):
    _, children, _ = boundary
    children.side_effect = lambda main_agent_id, **kwargs: {2: [4], 3: [4], 4: []}[main_agent_id]
    request = AgentInfoRequest(agent_id=1, related_agent_ids=[2, 3])
    assert service._validate_agent_relationships(request, "tenant") == [
        {"agent_id": 2, "version_no": None}, {"agent_id": 3, "version_no": None},
    ]
    assert children.call_count == 3
