# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from __future__ import annotations

import uuid

import pytest

from shared.http import assert_status, client, response_message
from shared.factories.ownership import register_owned_http
from shared.aidp import create_payload
from infrastructure.rdb.client import get_db_session
from permission.authorization import grant_storage
from permission.authorization.grants import ResourceType


def _first_tenant_group_id(tenant_id: str) -> int:
    """Return one real active group_id for ``tenant_id`` (LOCAL_FULL_STACK reads the real DB)."""
    from management.db.identity import group as group_db

    payload = group_db.query_groups_by_tenant(tenant_id, page=None, page_size=None)
    groups = payload.get('groups') or []
    if not groups:
        raise RuntimeError('no active groups configured for tenant %r' % tenant_id)
    return int(groups[0]['group_id'])


def _stored_grants(kds_id: str, tenant_id: str) -> list:
    """Read the persisted grants of one AIDP knowledge base from the grant table."""
    with get_db_session() as session:
        rows = grant_storage.list_for_resource(
            session, tenant_id=tenant_id, resource_type=ResourceType.AIDP_KB, resource_id=kds_id,
        )
    return sorted((row.group_id, row.action.value) for row in rows)


async def _listed_summary(token: str, kds_id: str, keyword: str) -> dict:
    """Return the list item of ``kds_id``; its summary fields come from the grant table.

    ``keyword`` narrows the listing to this run so the item stays on the first
    page whatever else the AIDP catalog holds.
    """
    async with client('config', token=token) as api:
        listing = await api.get(
            '/aidp-mgmt/knowledge-bases', params={'page': 1, 'page_size': 100, 'keyword': keyword},
        )
    assert_status(listing, 200)
    item = next(
        (entry for entry in listing.json().get('value', []) if str(entry.get('kds_id')) == kds_id),
        None,
    )
    assert item is not None, 'created knowledge base %s is missing from its own listing' % kds_id
    return item


@pytest.mark.case_id('API-AUTO-22F6CB69A36D094D')
@pytest.mark.stage('D2')
async def test_create_aidp_kb_contract(tenant_a_user, tenant_a_admin, tenant_b_admin):
    """Contract test for POST /aidp-mgmt/knowledge-bases.

    Covers: 401 on missing/invalid auth, grants submitted by any role are
    stored as submitted (deprecated fields and the ``grant`` field), 400s for
    missing group_ids / cross-tenant group / invalid ingroup_permission, the
    duplicate-name rejection, then cleanup for repeatability.
    """
    run_tag = uuid.uuid4().hex[:8]
    created_kds_ids = []
    tenant_id = tenant_a_admin.tenant_id

    # Missing Authorization header -> 401.
    async with client('config') as api:
        response = await api.post(
            '/aidp-mgmt/knowledge-bases',
            json=await create_payload(tenant_a_admin, 'aidp-d2-%s-noauth' % run_tag),
        )
    assert response.status_code == 401
    # The gateway now authenticates before routing, so the 401 text belongs to
    # the gateway rather than the AIDP app; only the contract (401 + a message) is stable.
    assert response_message(response).strip()

    # Invalid bearer token -> 401.
    async with client('config', token='invalid-token-value') as api:
        response = await api.post(
            '/aidp-mgmt/knowledge-bases',
            json=await create_payload(tenant_a_admin, 'aidp-d2-%s-badtoken' % run_tag),
        )
    assert response.status_code == 401

    tenant_a_group_id = _first_tenant_group_id(tenant_a_admin.tenant_id)
    tenant_b_group_id = _first_tenant_group_id(tenant_b_admin.tenant_id)

    # A USER sending the deprecated EDIT + a valid tenant group is stored as
    # submitted: one group may edit, nobody is forced to PRIVATE any more.
    async with client('config', token=tenant_a_user.access_token) as api:
        response = await api.post(
            '/aidp-mgmt/knowledge-bases',
            json=await create_payload(tenant_a_admin, 'aidp-d2-%s-user' % run_tag,
                                      ingroup_permission='EDIT', group_ids=[tenant_a_group_id]),
        )
    assert_status(response, 200)
    body = response.json()
    raw_kds_id = body.get('kds_id') if body.get('kds_id') is not None else body.get('id')
    assert raw_kds_id is not None
    assert body.get('permission') == 'EDIT'
    kds_id = str(raw_kds_id)
    created_kds_ids.append(kds_id)
    # Register at creation time: a later assertion can fail before the manual
    # cleanup loop, but the batch finalizer must still know the exact owner.
    register_owned_http(
        tenant_a_user, 'aidp_knowledge_bases', kds_id,
        f'/aidp-mgmt/knowledge-bases/{kds_id}',
    )

    # The grant table holds the submitted grant and the list summarises it.
    assert _stored_grants(kds_id, tenant_id) == [(tenant_a_group_id, 'edit')]
    created = await _listed_summary(tenant_a_user.access_token, kds_id, 'aidp-d2-%s' % run_tag)
    assert created.get('ingroup_permission') == 'EDIT'
    assert created.get('group_ids') == [tenant_a_group_id]
    assert created.get('permission') == 'EDIT'

    # The same user shares another knowledge base through the grant field.
    async with client('config', token=tenant_a_user.access_token) as api:
        response = await api.post(
            '/aidp-mgmt/knowledge-bases',
            json=await create_payload(
                tenant_a_admin, 'aidp-d2-%s-user-view' % run_tag,
                grant={'scope': 'groups', 'items': [{'group_id': tenant_a_group_id, 'action': 'view'}]},
            ),
        )
    assert_status(response, 200)
    body = response.json()
    raw_kds_id = body.get('kds_id') if body.get('kds_id') is not None else body.get('id')
    assert raw_kds_id is not None
    view_kds_id = str(raw_kds_id)
    created_kds_ids.append(view_kds_id)
    register_owned_http(
        tenant_a_user, 'aidp_knowledge_bases', view_kds_id,
        f'/aidp-mgmt/knowledge-bases/{view_kds_id}',
    )
    assert _stored_grants(view_kds_id, tenant_id) == [(tenant_a_group_id, 'view')]
    created = await _listed_summary(tenant_a_user.access_token, view_kds_id, 'aidp-d2-%s' % run_tag)
    # The summary describes the grant; the creator keeps EDIT on both.
    assert created.get('ingroup_permission') == 'READ_ONLY'
    assert created.get('group_ids') == [tenant_a_group_id]
    assert created.get('permission') == 'EDIT'

    # Duplicate name: AIDP rejects the create with HTTP 500 + business code
    # 1022 (not a 4xx). The proxy must keep that business code and surface a
    # clear message instead of collapsing it into a generic upstream outage.
    async with client('config', token=tenant_a_user.access_token) as api:
        duplicate = await api.post(
            '/aidp-mgmt/knowledge-bases',
            json=await create_payload(tenant_a_admin, 'aidp-d2-%s-user' % run_tag),
        )
    assert duplicate.status_code == 502, duplicate.text
    duplicate_body = duplicate.json()
    assert str(duplicate_body.get('message') or '').strip()
    duplicate_details = duplicate_body.get('details') or {}
    assert duplicate_details.get('upstream_code') == 1022
    assert duplicate_details.get('upstream_status') == 500

    # EDIT/READ_ONLY without group_ids -> 400, whatever the role.
    async with client('config', token=tenant_a_admin.access_token) as api:
        response = await api.post(
            '/aidp-mgmt/knowledge-bases',
            json=await create_payload(tenant_a_admin, 'aidp-d2-%s-admin-nogroup' % run_tag,
                                      ingroup_permission='EDIT'),
        )
    assert response.status_code == 400
    assert 'group_ids is required' in response_message(response)

    # An unsupported ingroup_permission -> 400.
    async with client('config', token=tenant_a_admin.access_token) as api:
        response = await api.post(
            '/aidp-mgmt/knowledge-bases',
            json=await create_payload(tenant_a_admin, 'aidp-d2-%s-admin-badperm' % run_tag,
                                      ingroup_permission='BOGUS'),
        )
    assert response.status_code == 400
    assert 'Unsupported ingroup_permission' in response_message(response)

    # A cross-tenant group -> 400 (AidpGroupValidationError mapping), nothing created.
    async with client('config', token=tenant_a_admin.access_token) as api:
        response = await api.post(
            '/aidp-mgmt/knowledge-bases',
            json=await create_payload(tenant_a_admin, 'aidp-d2-%s-admin-cross' % run_tag,
                                      ingroup_permission='EDIT', group_ids=[tenant_b_group_id]),
        )
    assert response.status_code == 400
    assert 'are not part of tenant' in response_message(response)

    # Cleanup the created AIDP knowledge bases so the case stays repeatable.
    for created_kds_id in created_kds_ids:
        async with client('config', token=tenant_a_user.access_token) as api:
            cleanup = await api.delete('/aidp-mgmt/knowledge-bases/%s' % created_kds_id)
        assert_status(cleanup, 200)
        assert _stored_grants(created_kds_id, tenant_id) == []
