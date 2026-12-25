# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""D2 contract test: ordinary knowledge base grants.

A grant is stored as submitted and no role forces a knowledge base to be
personal: a group that is not active in the tenant is rejected, the creator
may share and revoke its own knowledge base, a knowledge base without grants
stays personal, and a management role may change a knowledge base only once
it has a grant.
"""

import os
import uuid

import pytest

from d3.assets import model_id
from shared.asset_cleanup import confirm_index_deletion
from shared.http import assert_status, client
from shared.factories.ownership import register_owned_http
from shared.asset_registry import mark_asset_state
from infrastructure.rdb.client import get_db_session
from permission.authorization import grant_storage
from permission.authorization.grants import ResourceType

CASE_ID = 'API-AUTO-0A1F1A158A053D79'

# No tenant owns this group, so a grant naming it is rejected.
_PROBE_GROUP_ID = 9_999_999_999

_MSG_NO_PERMISSION = 'No permission to modify this knowledge base'
_MSG_UNKNOWN_GROUP = 'Grant groups must be active and belong to the resource tenant'
_MSG_BOTH_FIELDS = 'Submit either grant or the legacy group fields'


def _run_id() -> str:
    return os.environ.get('RUN_ID') or os.environ.get('TEST_BATCH') or uuid.uuid4().hex[:12]


def _first_tenant_group_id(tenant_id: str) -> int:
    """Return one real active group_id for ``tenant_id``."""
    from management.db.identity import group as group_db

    payload = group_db.query_groups_by_tenant(tenant_id, page=None, page_size=None)
    groups = payload.get('groups') or []
    if not groups:
        raise RuntimeError('no active groups configured for tenant %r' % tenant_id)
    return int(groups[0]['group_id'])


def _stored_grants(index_name: str, tenant_id: str) -> list:
    """Read the persisted grants of one knowledge base from the grant table."""
    with get_db_session() as session:
        rows = grant_storage.list_for_resource(
            session, tenant_id=tenant_id, resource_type=ResourceType.KB, resource_id=index_name,
        )
    return sorted((row.group_id, row.action.value) for row in rows)


def _find_stat(payload, index_name):
    for info in payload.get('indices_info', []):
        if info.get('name') == index_name:
            return info
    return None


async def _read_kb_stat(token, index_name):
    async with client('config', token=token) as api:
        response = await api.get('/indices', params={'include_stats': 'true'})
    assert_status(response, 200)
    return _find_stat(response.json(), index_name)


def _view_grant(group_id: int) -> dict:
    return {'scope': 'groups', 'items': [{'group_id': group_id, 'action': 'view'}]}


@pytest.mark.case_id(CASE_ID)
@pytest.mark.stage('D2')
@pytest.mark.asyncio
async def test_knowledge_base_grant_stored_as_submitted(tenant_a_user, tenant_a_admin):
    user = tenant_a_user
    admin = tenant_a_admin
    assert user.role == 'USER', f'tenant_a_user 不是 USER 角色: {user.role!r}'
    assert admin.role in ('ADMIN', 'SU'), f'tenant_a_admin 不是管理员角色: {admin.role!r}'
    assert user.tenant_id == admin.tenant_id, 'tenant_a_admin 与 tenant_a_user 必须属于同一租户'
    tenant_id = user.tenant_id

    embedding_model_id = await model_id('embedding', admin)
    run_suffix = f'{_run_id()}-{uuid.uuid4().hex[:8]}'
    user_kb_name = f'kb-user-{run_suffix}'
    shared_kb_name = f'kb-shared-{run_suffix}'
    tenant_group_id = _first_tenant_group_id(tenant_id)

    owned = []

    async def create(token: str, name: str, **fields):
        async with client('config', token=token) as api:
            return await api.post(f'/indices/{name}', json={'embedding_model_id': embedding_model_id, **fields})

    async def patch(token: str, index_name: str, payload: dict):
        async with client('config', token=token) as api:
            return await api.patch(f'/indices/{index_name}', json=payload)

    async def create_owned(identity, name: str, response):
        """Register a created knowledge base for the batch finalizer and return its index."""
        payload = response.json()
        index_name = payload.get('id') or payload.get('index_name')
        assert index_name, f'创建响应缺少内部 index_name: {payload!r}'
        owned.append((identity, str(index_name)))
        register_owned_http(identity, 'owned_indices', str(index_name), f'/indices/{index_name}')
        return str(index_name)

    try:
        # A grant naming a group that is not active in the tenant is rejected
        # through the supported grant contract, and nothing is created: the
        # same name is still free for the next request.
        response = await create(user.access_token, user_kb_name, grant=_view_grant(_PROBE_GROUP_ID))
        assert_status(response, 400)
        assert _MSG_UNKNOWN_GROUP in response.text, response.text

        # A request without grant fields creates a personal knowledge base.
        response = await create(user.access_token, user_kb_name)
        assert_status(response, 200)
        user_kb_index = await create_owned(user, user_kb_name, response)
        assert _stored_grants(user_kb_index, tenant_id) == []
        stat = await _read_kb_stat(user.access_token, user_kb_index)
        assert stat is not None, f'USER 创建的知识库 {user_kb_index} 对创建者不可见'
        assert str(stat.get('ingroup_permission') or '').upper() == 'PRIVATE'
        assert stat.get('group_ids') == []

        # The grant field and the legacy group fields cannot be combined.
        response = await patch(user.access_token, user_kb_index, {
            **_view_grant(tenant_group_id), 'ingroup_permission': 'READ_ONLY',
        })
        assert_status(response, 400)
        assert _MSG_BOTH_FIELDS in response.text, response.text
        assert _stored_grants(user_kb_index, tenant_id) == []

        # Without any grant the knowledge base is personal: a management role
        # of the same tenant cannot change it.
        response = await patch(admin.access_token, user_kb_index, {'knowledge_name': f'kb-renamed-{run_suffix}'})
        assert response.status_code >= 400, f'管理角色修改个人知识库未按预期被拒绝: {response.text!r}'
        assert _MSG_NO_PERMISSION in response.text
        assert _stored_grants(user_kb_index, tenant_id) == []

        # The creator shares its own knowledge base through the grant field.
        response = await patch(user.access_token, user_kb_index, _view_grant(tenant_group_id))
        assert_status(response, 200)
        assert _stored_grants(user_kb_index, tenant_id) == [(tenant_group_id, 'view')]
        stat = await _read_kb_stat(user.access_token, user_kb_index)
        assert str(stat.get('ingroup_permission') or '').upper() == 'READ_ONLY'
        assert stat.get('group_ids') == [tenant_group_id]

        # Once a grant exists, the management role may change the knowledge base.
        response = await patch(admin.access_token, user_kb_index, {'knowledge_name': f'kb-renamed-{run_suffix}'})
        assert_status(response, 200)

        # The creator revokes the grant: the knowledge base is personal again.
        response = await patch(user.access_token, user_kb_index, {'grant': {'scope': 'groups', 'items': []}})
        assert_status(response, 200)
        assert _stored_grants(user_kb_index, tenant_id) == []
        stat = await _read_kb_stat(user.access_token, user_kb_index)
        assert str(stat.get('ingroup_permission') or '').upper() == 'PRIVATE'
        assert stat.get('group_ids') == []
        response = await patch(admin.access_token, user_kb_index, {'knowledge_name': f'kb-renamed-2-{run_suffix}'})
        assert response.status_code >= 400, f'撤销授权后管理角色仍能修改知识库: {response.text!r}'
        assert _MSG_NO_PERMISSION in response.text

        # A knowledge base shared by the management role keeps its grant when
        # a USER who cannot edit it asks for a change.
        response = await create(admin.access_token, shared_kb_name, grant=_view_grant(tenant_group_id))
        assert_status(response, 200)
        shared_kb_index = await create_owned(admin, shared_kb_name, response)
        assert _stored_grants(shared_kb_index, tenant_id) == [(tenant_group_id, 'view')]
        response = await patch(user.access_token, shared_kb_index, {'ingroup_permission': 'EDIT'})
        assert response.status_code >= 400, f'USER 修改他人共享知识库未按预期被拒绝: {response.text!r}'
        assert _MSG_NO_PERMISSION in response.text
        assert _stored_grants(shared_kb_index, tenant_id) == [(tenant_group_id, 'view')]
        stat = await _read_kb_stat(admin.access_token, shared_kb_index)
        assert stat is not None, f'Admin 创建的知识库 {shared_kb_index} 对 Admin 不可见'
        assert str(stat.get('ingroup_permission') or '').upper() == 'READ_ONLY'
        assert stat.get('group_ids') == [tenant_group_id]
    finally:
        for identity, index_name in owned:
            try:
                async with client('config', token=identity.access_token) as api:
                    cleanup = await api.delete(f'/indices/{index_name}')
                    if cleanup.status_code == 202:
                        await confirm_index_deletion(api, f'/indices/{index_name}', cleanup)
                    else:
                        assert_status(cleanup, (200, 404))
                mark_asset_state('owned_indices', str(index_name), 'DELETED')
            except Exception:
                pass
