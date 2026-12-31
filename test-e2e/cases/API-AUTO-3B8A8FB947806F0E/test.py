# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from __future__ import annotations

import uuid

import pytest
import pytest_asyncio

from shared.auth import sign_in
from shared.config import load_yaml
from shared.http import assert_status, client, response_message
from management.db.identity import group as group_db
from infrastructure.rdb.account_access import query_group_ids_by_user_in_tenant
from infrastructure.rdb.client import get_db_session
from permission.authorization import grant_storage
from permission.authorization.grants import ResourceType
from shared.factories.aidp_permission import create_owned_permission, delete_owned_permission
from shared.factories.tenant import isolated_accounts
from shared.asset_registry import AssetDependencyError
from shared.aidp import create_payload

CASE_ID = 'API-AUTO-3B8A8FB947806F0E'
_MANAGEMENT_ROLES = ('SU', 'ADMIN')
_DATA_LEAK_KEYS = ('value', 'total_count', 'permissions', 'kds_id', 'group_ids')


@pytest_asyncio.fixture
async def isolated_aidp_users():
    # The gateway no longer serves OpenAPI, so probe a registered AIDP route with
    # an authenticated super admin: 404 means the AIDP management routes are
    # absent from this deployment.
    manager = await sign_in('super_admin')
    async with client('config', token=manager.access_token) as api:
        probe = await api.get('/aidp-mgmt/knowledge-bases')
    if probe.status_code == 404:
        raise AssetDependencyError(
            'services', 'aidp_management',
            detail='ENABLE_AIDP_KNOWLEDGE is disabled in this deployment; AIDP management routes are absent',
        )
    assert_status(probe, 200)
    async with isolated_accounts(
        ('tenant_a_user', 'tenant_a_user2', 'tenant_a_admin', 'tenant_b_admin')
    ) as users:
        yield users


def _management_endpoints(kds_id, create_body):
    return [
        ('GET', '/aidp-mgmt/knowledge-bases', {}),
        ('GET', '/aidp-mgmt/knowledge-bases/count', {}),
        ('POST', '/aidp-mgmt/knowledge-bases', {'json': create_body}),
        ('GET', f'/aidp-mgmt/knowledge-bases/{kds_id}', {}),
        ('PUT', f'/aidp-mgmt/knowledge-bases/{kds_id}', {'json': {'name': 'auth-sweep'}}),
        ('DELETE', f'/aidp-mgmt/knowledge-bases/{kds_id}', {}),
        ('POST', f'/aidp-mgmt/knowledge-bases/{kds_id}/documents', {'files': [('files', ('auth-sweep.txt', b'content', 'text/plain'))]}),
        ('GET', f'/aidp-mgmt/knowledge-bases/{kds_id}/files', {}),
        ('PATCH', f'/aidp-mgmt/aidp-permissions/{kds_id}', {'json': {'ingroup_permission': 'PRIVATE'}}),
        ('GET', '/aidp-mgmt/models', {}),
    ]


def _discover_identity_ids():
    users = load_yaml('users.yaml').get('users') or []
    by_tenant = {}
    for user in users:
        tenant = str(user.get('tenant') or '')
        role = (str(user.get('role') or '') or 'USER').upper()
        ident = str(user.get('id') or '')
        if not tenant or not ident:
            continue
        by_tenant.setdefault(tenant, {}).setdefault(role, []).append(ident)
    for roles in by_tenant.values():
        user_ids = roles.get('USER', [])
        management_ids = [ident for role in _MANAGEMENT_ROLES for ident in roles.get(role, [])]
        if len(user_ids) >= 2 and management_ids:
            return user_ids[0], user_ids[1], management_ids[0]
    raise RuntimeError('users.yaml must define a tenant with at least two USER users and one SU/ADMIN user')


def _discover_group_id(tenant_id):
    result = group_db.query_groups_by_tenant(tenant_id, page=1, page_size=200)
    for group in result.get('groups', []):
        group_id = group.get('group_id')
        if group_id is not None:
            return int(group_id)
    raise RuntimeError(f'tenant {tenant_id!r} has no group to use as g_dev')


def _discover_member_group_id(user_id, tenant_id):
    """Return the first active group of ``tenant_id`` that ``user_id`` belongs to."""
    groups = query_group_ids_by_user_in_tenant(user_id, tenant_id)
    if not groups:
        raise RuntimeError(f'user {user_id!r} belongs to no group of tenant {tenant_id!r}')
    return int(groups[0])


def _stored_grants(kds_id, tenant_id):
    """Read the persisted grants of one knowledge base from the grant table."""
    with get_db_session() as session:
        rows = grant_storage.list_for_resource(
            session, tenant_id=tenant_id, resource_type=ResourceType.AIDP_KB, resource_id=kds_id,
        )
    return sorted((row.group_id, row.action.value) for row in rows)


def _assert_permission_denied(response, required):
    assert_status(response, 403)
    body = response.json()
    assert body.get('code') == 'AIDP_PERMISSION_DENIED'
    assert body.get('required') == required


def _assert_no_data_leak(response):
    try:
        payload = response.json()
    except ValueError:
        return
    if isinstance(payload, dict):
        for key in _DATA_LEAK_KEYS:
            assert key not in payload, f'response leaked {key!r}: {payload}'


@pytest.mark.stage('D2')
@pytest.mark.case_id(CASE_ID)
@pytest.mark.asyncio
async def test_aidp_mgmt_auth_and_permission_surface(isolated_aidp_users):
    user_a = isolated_aidp_users['tenant_a_user']
    user_b = isolated_aidp_users['tenant_a_user2']
    management = isolated_aidp_users['tenant_a_admin']
    foreign = isolated_aidp_users['tenant_b_admin']

    assert user_a.tenant_id == user_b.tenant_id, 'UserA/UserB must share a tenant'
    assert user_a.tenant_id == management.tenant_id, 'management role must share UserA tenant'
    assert foreign.tenant_id != user_a.tenant_id, 'the foreign group must belong to another tenant'

    tenant_id = user_a.tenant_id
    group_id = _discover_member_group_id(user_b.user_id, tenant_id)
    foreign_group_id = _discover_group_id(foreign.tenant_id)

    suffix = uuid.uuid4().hex[:12]
    kb_private = f'kb-private-{suffix}'
    kb_shared = f'kb-shared-{suffix}'
    missing_kds_id = f'kb-nonexistent-{suffix}'

    responses = []
    owned_rows = []

    try:
        private_row_id = create_owned_permission(
            kb_id=kb_private, owner_user_id=user_a.user_id,
            tenant_id=tenant_id, ingroup_permission='PRIVATE', group_ids=[],
        )
        owned_rows.append((kb_private, private_row_id))
        shared_row_id = create_owned_permission(
            kb_id=kb_shared, owner_user_id=user_a.user_id,
            tenant_id=tenant_id, ingroup_permission='READ_ONLY', group_ids=[group_id],
        )
        owned_rows.append((kb_shared, shared_row_id))
        # Sharing lives in the grant table only: the personal knowledge base has
        # no grant row, the shared one lets UserB's group view it.
        assert _stored_grants(kb_private, tenant_id) == []
        assert _stored_grants(kb_shared, tenant_id) == [(group_id, 'view')]
        create_body = await create_payload(management, 'auth-sweep', ingroup_permission='PRIVATE')
        async with client('config') as anon:
            for method, path, kwargs in _management_endpoints(missing_kds_id, create_body):
                response = await anon.request(method, path, **kwargs)
                assert_status(response, 401)
                _assert_no_data_leak(response)
                responses.append(response)

        async with client('config', token='invalid-token-value') as bad:
            for path in (
                '/aidp-mgmt/knowledge-bases',
                f'/aidp-mgmt/knowledge-bases/{kb_private}',
            ):
                response = await bad.get(path)
                assert_status(response, 401)
                _assert_no_data_leak(response)
                responses.append(response)

        async with client('config', token=user_b.access_token) as api:
            response = await api.get(f'/aidp-mgmt/knowledge-bases/{missing_kds_id}')
            assert_status(response, 404)
            responses.append(response)

        async with client('config', token=user_b.access_token) as api:
            response = await api.get(f'/aidp-mgmt/knowledge-bases/{kb_private}')
            assert_status(response, 403)
            responses.append(response)

            response = await api.put(f'/aidp-mgmt/knowledge-bases/{kb_private}', json={'name': 'x'})
            assert_status(response, 403)
            responses.append(response)

            response = await api.delete(f'/aidp-mgmt/knowledge-bases/{kb_private}')
            assert_status(response, 403)
            responses.append(response)

            response = await api.post(
                f'/aidp-mgmt/knowledge-bases/{kb_private}/documents',
                files=[('files', ('d.txt', b'content', 'text/plain'))],
            )
            assert_status(response, 403)
            responses.append(response)

            # Changing the grants of a personal knowledge base needs EDIT too.
            response = await api.patch(
                f'/aidp-mgmt/aidp-permissions/{kb_private}',
                json={'ingroup_permission': 'EDIT', 'group_ids': [group_id]},
            )
            _assert_permission_denied(response, 'EDIT')
            responses.append(response)

        assert _stored_grants(kb_private, tenant_id) == []

        async def detail(identity):
            async with client('config', token=identity.access_token) as api:
                return await api.get(f'/aidp-mgmt/knowledge-bases/{kb_shared}')

        async def save_grants(identity, payload):
            async with client('config', token=identity.access_token) as api:
                return await api.patch(f'/aidp-mgmt/aidp-permissions/{kb_shared}', json=payload)

        # The view grant lets UserB read the knowledge base, but not change its grants.
        response = await detail(user_b)
        assert_status(response, 200)
        shared_detail = response.json()
        assert (shared_detail.get('permission'), shared_detail.get('ingroup_permission'),
                shared_detail.get('group_ids')) == ('READ_ONLY', 'READ_ONLY', [group_id])
        responses.append(response)

        response = await save_grants(user_b, {'ingroup_permission': 'EDIT', 'group_ids': [group_id]})
        _assert_permission_denied(response, 'EDIT')
        responses.append(response)
        assert _stored_grants(kb_shared, tenant_id) == [(group_id, 'view')]

        # The owner shares with the deprecated fields: one group may now edit.
        response = await save_grants(user_a, {'ingroup_permission': 'EDIT', 'group_ids': [group_id]})
        assert_status(response, 200)
        assert response.json().get('permissions_saved') is True
        assert response.json().get('metadata_status') == 'unchanged'
        responses.append(response)
        assert _stored_grants(kb_shared, tenant_id) == [(group_id, 'edit')]
        response = await detail(user_b)
        assert_status(response, 200)
        assert response.json().get('permission') == 'EDIT'
        responses.append(response)

        # A management role narrows the grant through the grant field: view only.
        response = await save_grants(management, {
            'grant': {'scope': 'groups', 'items': [{'group_id': group_id, 'action': 'view'}]},
        })
        assert_status(response, 200)
        assert response.json().get('permissions_saved') is True
        responses.append(response)
        assert _stored_grants(kb_shared, tenant_id) == [(group_id, 'view')]
        response = await detail(user_b)
        assert_status(response, 200)
        assert response.json().get('permission') == 'READ_ONLY'
        responses.append(response)

        # The owner revokes the grant: UserB loses access at once.
        response = await save_grants(user_a, {'grant': {'scope': 'groups', 'items': []}})
        assert_status(response, 200)
        assert response.json().get('permissions_saved') is True
        responses.append(response)
        assert _stored_grants(kb_shared, tenant_id) == []
        response = await detail(user_b)
        _assert_permission_denied(response, 'READ')
        responses.append(response)

        # A group of another tenant is rejected and nothing is written.
        response = await save_grants(user_a, {
            'grant': {'scope': 'groups', 'items': [{'group_id': foreign_group_id, 'action': 'view'}]},
        })
        assert_status(response, 400)
        assert 'are not part of tenant' in response_message(response)
        responses.append(response)
        assert _stored_grants(kb_shared, tenant_id) == []

        for identity in (user_a, user_b, management):
            for secret in (identity.access_token, identity.password):
                for response in responses:
                    assert secret not in response.text, 'response leaked a credential'

    finally:
        for kb_id, row_id in reversed(owned_rows):
            delete_owned_permission(
                kb_id=kb_id, row_id=row_id, tenant_id=tenant_id,
                owner_user_id=user_a.user_id,
            )
