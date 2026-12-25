# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Reject invalid relationship selections before any configuration writes."""

import pytest

from contracts.agent.requests import AgentInfoRequest
from contracts.access.authentication import AuthenticatedIdentity
from contracts.errors.exceptions import AgentNotFoundError, AgentRelationConflict, AgentRelationValidationError, ForbiddenError
from management.services.agent import configuration as service
from contracts.errors.exceptions import AgentDraftEditError
from test.common.agent_grants import AgentGrants


@pytest.fixture
def boundary(mocker):
    # The action-level gate reads the actor's roles; these tests exercise the
    # update mechanics as an editor, so grant the action permissions.
    mocker.patch.object(service, "get_user_tenant_by_user_id", return_value={"user_role": "DEV"})
    mocker.patch.object(
        service, "has_permission",
        side_effect=lambda roles, permission, tenant_id=None: permission
        in {"agent:create", "agent:edit", "model:use"},
    )
    mocker.patch.object(service, 'is_system_agent', return_value=False)
    mocker.patch.object(service, 'require_agent_draft_edit', return_value={'agent_id': 1})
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
    service.require_agent_draft_edit.assert_called_once_with(agent_id=1, tenant_id='tenant', user_id='user')
    lookup.assert_not_called()
    children.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize('error_type', [AgentNotFoundError, RuntimeError])
@pytest.mark.parametrize('payload', [{'related_agent_ids': [999]}, {'related_agents': [{'agent_id': 999, 'version_no': 3}]}])
async def test_target_lookup_failure_stops_all_writes(boundary, error_type, payload):
    lookup, children, writes = boundary
    lookup.side_effect = error_type('not visible or unavailable')
    with pytest.raises(error_type):
        await service.update_agent_info_impl(AgentInfoRequest(agent_id=1, **payload), AuthenticatedIdentity('user', 'tenant'))
    for write in writes:
        write.assert_not_called()
    version_no = 3 if 'related_agents' in payload else 0
    lookup.assert_called_once_with(999, 'tenant', version_no=version_no)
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


@pytest.fixture
def conditional_update(boundary, mocker):
    authorize = mocker.patch.object(service, "authorize_debug_version")
    descendants = mocker.patch.object(service, "query_sub_agent_relations", return_value=[])
    return authorize, descendants, service.update_related_agents


def _conditional_request(**overrides):
    fields = {
        "agent_id": 1,
        "related_agents": [{"agent_id": 2, "version_no": 4}, {"agent_id": 3, "version_no": 1}],
        "expected_related_agents": [{"agent_id": 2, "version_no": 3}, {"agent_id": 3, "version_no": 1}],
    }
    return AgentInfoRequest(**(fields | overrides))


@pytest.mark.asyncio
async def test_conditional_update_checks_only_changed_pins(conditional_update, mocker):
    authorize, descendants, persist = conditional_update
    descendants.side_effect = [[{"selected_agent_id": 4, "selected_agent_version_no": 2}], []]
    resolve = mocker.patch.object(service, "resolve_sub_agent_version_no", return_value=2)
    persist.return_value = True
    request = _conditional_request()

    assert await service.update_agent_info_impl(request, AuthenticatedIdentity("user", "tenant")) == {"agent_id": 1}
    authorize.assert_called_once_with(2, 4, "user", "tenant")
    assert descendants.call_args_list == [mocker.call(2, "tenant", 4), mocker.call(4, "tenant", 2)]
    resolve.assert_called_once_with(4, 2, "tenant")
    persist.assert_called_once_with(
        parent_agent_id=1, tenant_id="tenant", user_id="user",
        related_agents=[{"agent_id": 2, "version_no": 4}, {"agent_id": 3, "version_no": 1}],
        expected_relations={2: 3, 3: 1}, require_current_targets=True,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("overrides, message", [
    ({"agent_id": None}, "only change local draft relationships"),
    ({"related_agents": None}, "only change local draft relationships"),
    ({"name": "changed"}, "only change local draft relationships"),
    ({"expected_related_agents": [{"agent_id": 2}, {"agent_id": 2}]}, "must not contain duplicates"),
    ({"related_agents": [{"agent_id": 2, "version_no": 0}]}, "require a published version"),
])
async def test_invalid_conditional_update_does_not_authorize_or_write(conditional_update, overrides, message):
    authorize, descendants, persist = conditional_update
    with pytest.raises(AgentRelationValidationError, match=message):
        await service.update_agent_info_impl(_conditional_request(**overrides), AuthenticatedIdentity("user", "tenant"))
    authorize.assert_not_called()
    descendants.assert_not_called()
    persist.assert_not_called()


@pytest.mark.asyncio
async def test_conditional_update_requires_parent_edit_permission(boundary, conditional_update):
    service.require_agent_draft_edit.side_effect = AgentDraftEditError('agent_read_only')
    authorize, descendants, persist = conditional_update
    with pytest.raises(ForbiddenError, match="permission to edit"):
        await service.update_agent_info_impl(_conditional_request(), AuthenticatedIdentity("user", "tenant"))
    authorize.assert_not_called()
    descendants.assert_not_called()
    persist.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("missing_version", [True, False])
async def test_conditional_update_distinguishes_target_and_binding_conflicts(conditional_update, missing_version):
    authorize, _, persist = conditional_update
    if missing_version:
        authorize.side_effect = AgentNotFoundError("Version is unavailable")
    persist.return_value = False

    with pytest.raises(AgentRelationConflict) as failure:
        await service.update_agent_info_impl(_conditional_request(), AuthenticatedIdentity("user", "tenant"))

    if missing_version:
        assert failure.value.code == "collaborator_version_changed"
        persist.assert_not_called()
    else:
        assert failure.value.code == "collaborator_binding_changed"
        persist.assert_called_once()
