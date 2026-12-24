# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""All Agent updates must enforce edit authorization before mutation."""

from unittest.mock import ANY

import pytest

from contracts.access.authentication import AuthenticatedIdentity
from contracts.agent.requests import AgentInfoRequest
from contracts.errors.exceptions import AgentNotFoundError, AppException, ForbiddenError, ValidationError
from management.services.agent import authorization
from management.services.agent import configuration as service
from management.services.skill import shared_tool
from permission.authorization import grant_storage
from permission.authorization.grants import GrantAction, GrantRecord, GrantScope


@pytest.fixture(autouse=True)
def no_full_scope(mocker):
    mocker.patch("permission.authorization.full_scope.has_permission", return_value=False)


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
async def test_read_only_update_without_protocol_field_is_denied(boundary, payload, mocker):
    lookup, writes, _ = boundary
    lookup.return_value[0].update(created_by='owner', tenant_id='tenant')
    mocker.patch.object(
        grant_storage, "list_for_resource", return_value=[GrantRecord(GrantScope.GROUPS, GrantAction.VIEW, 7)],
    )
    mocker.patch.object(grant_storage, "groups_of_user", return_value=[7])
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
    }
    # The action-level gate reads the actor's roles; these tests exercise the
    # update mechanics as an editor, so grant the action permissions.
    mocker.patch.object(service, "get_user_tenant_by_user_id", return_value={"user_role": "DEV"})
    mocker.patch.object(
        service, "has_permission",
        side_effect=lambda roles, permission, tenant_id=None: permission
        in {"agent:create", "agent:edit", "model:use"},
    )
    mocker.patch.object(service, "is_system_agent", return_value=False)
    mocker.patch.object(authorization, "query_agent_records_for_nl2agent", return_value=[draft])
    mocker.patch.object(authorization, "get_user_role_by_tenant", return_value="DEV")
    mocker.patch.object(
        grant_storage, "list_for_resource", return_value=[GrantRecord(GrantScope.GROUPS, GrantAction.EDIT, 7)],
    )
    memberships = mocker.patch.object(grant_storage, "groups_of_user", return_value=groups)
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
        update.assert_called_once_with(1, request, "developer", grant_items=None)
        bulk.assert_called_once_with(1, "tenant", "developer", None, None, [9], {9: {"max_results": 3}})
    else:
        with pytest.raises(ForbiddenError):
            await service.update_agent_info_impl(request, identity)
        update.assert_not_called()
        bulk.assert_not_called()
    tool_write.assert_not_called()
    memberships.assert_called_once_with(ANY, tenant_id="tenant", user_id="developer")


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [None, "shared", "ordinary", "overlap"])
async def test_mixed_tool_save_commits_only_after_all_updates(boundary, mocker, failure):
    from infrastructure.rdb import client
    from management.db.agent import version
    from management.services.tool import configuration

    _, writes, _ = boundary
    session = mocker.Mock()
    mocker.patch.object(client.db_client, "session_maker", return_value=session)
    lock = mocker.patch.object(version, "lock_agent_versions")
    tools = [{"tool_id": n, "enabled": True} for n in (7, 9)]
    mocker.patch.object(service, "query_tools_by_ids", return_value=tools)
    mocker.patch.object(service, "query_tool_instances_by_agent_id", return_value=tools)

    def apply_shared(*args):
        lock.assert_called_once_with(session, 1, "tenant", 0)
        assert client.current_ambient_session() is session
        assert args[-1] == {7: {"max_results": 3}}
        if failure == "shared":
            raise ValidationError("Invalid shared configuration")
        return set(), {7}

    mocker.patch.object(shared_tool, "apply_bulk_shared_bindings", side_effect=apply_shared)
    ordinary = mocker.patch.object(configuration, "update_tool_info_impl")
    if failure == "ordinary":
        ordinary.side_effect = ValidationError("Invalid ordinary configuration")
    request = AgentInfoRequest(
        agent_id=1, enabled_tool_ids=[7, 9], shared_tool_params={7: {"max_results": 3}},
        tool_params={7 if failure == "overlap" else 9: {"limit": 4}},
    )
    identity = AuthenticatedIdentity("user", "tenant")
    if failure:
        with pytest.raises(AppException, match="Invalid|non-shared"):
            await service.save_agent_draft(request, identity)
        session.rollback.assert_called_once()
        session.commit.assert_not_called()
    else:
        assert await service.save_agent_draft(request, identity) == {"agent_id": 1}
        session.commit.assert_called_once()
        session.rollback.assert_not_called()
    if failure in ("shared", "overlap"):
        ordinary.assert_not_called()
    else:
        ordinary.assert_called_once()
        item, tenant, user = ordinary.call_args.args
        assert (item.agent_id, item.tool_id, item.enabled, item.params) == (1, 9, True, {"limit": 4})
        assert (tenant, user) == ("tenant", "user")
    writes[2].assert_not_called()
    assert client.current_ambient_session() is None


@pytest.mark.asyncio
async def test_resource_save_rejects_published_version_but_metadata_skips_resource_lock(mocker):
    from management.db.repository import transactions as repository_transactions

    transaction = mocker.patch.object(repository_transactions, "repository_unit_of_work")
    update = mocker.patch.object(service, "update_agent_info_impl")
    identity = AuthenticatedIdentity("user", "tenant")
    with pytest.raises(AppException, match="Only draft resources"):
        await service.save_agent_draft(AgentInfoRequest(agent_id=1, version_no=2, enabled_tool_ids=[]), identity)
    update.assert_not_called()
    request = AgentInfoRequest(agent_id=1, name="renamed")
    await service.save_agent_draft(request, identity)
    update.assert_awaited_once_with(request, identity)
    transaction.assert_not_called()


@pytest.mark.asyncio
async def test_agent_detail_redacts_shared_defaults_and_legacy_skill_values(mocker):
    from management.db.models import ToolInfo

    mocker.patch.object(service, "search_agent_info_by_agent_id", return_value={"agent_id": 1})
    for name in ("query_sub_agents_id_list", "query_sub_agent_relations", "query_external_sub_agents"):
        mocker.patch.object(service, name, return_value=[])
    mocker.patch.object(service, "check_agent_availability", return_value=(True, []))
    mocker.patch.object(service, "enrich_cas_usernames")
    mocker.patch.object(service, "tool_has_deleted_model", return_value=False)
    specs = [{"name": "tavily_api_key", "default": "private"}, {"name": "max_results", "default": 4}]
    mocker.patch.object(service, "search_tools_for_sub_agent", return_value=[
        {"source": "local", "tool_id": 7, "params": specs},
        {"source": "local", "tool_id": 8, "params": [{"name": "limit", "default": 2}]},
    ])
    skills = mocker.patch.object(service, "SkillService").return_value
    skills.list_skill_instances.return_value = [{"skill_id": 71, "config_values": {"api_key": "private"}}]
    mocker.patch.object(service.skill_db, "get_valid_skill_ids", return_value={71})
    session = mocker.patch.object(shared_tool, "get_db_session").return_value.__enter__.return_value
    session.scalar.side_effect = [71, None]
    session.get.return_value = ToolInfo(tool_id=7, name="tavily_search", params=specs)
    session.scalars.return_value = [71]
    detail = await service.get_agent_info_impl(1, "tenant")
    shared, ordinary = detail["tools"]
    assert shared["configured_fields"] == ["tavily_api_key"]
    assert [p["default"] for p in shared["params"]] == [None, 4]
    assert ordinary["params"] == [{"name": "limit", "default": 2}]
    assert detail["skills"][0]["config_values"] == {}
    assert "private" not in str(detail)
