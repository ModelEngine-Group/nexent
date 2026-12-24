# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""AIDP permission decisions are the resource grant result (KB-GRANT-RULE-008).

The real ``aidp_permission_service`` resolves every decision through the real
grant SDK (``grant_storage.access`` and ``resolve_access``) and the shared
full-scope lookup. Only the database reads behind them are replaced by
in-memory stores: the registry row, the grant rows, the caller's group
memberships, the caller's role and the role permission catalog.
"""
from __future__ import annotations

import logging
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from contracts.constants.constants import CAN_EDIT_ALL_USER_ROLES
from ext_components.aidp.consts.aidp_exceptions import (
    AidpKbNotFoundError,
    AidpKbPermissionDeniedError,
)
from ext_components.aidp.services import aidp_permission_service as svc
from ext_components.aidp.services.aidp_permission_service import (
    EDIT as EDIT_PERMISSION,
)
from ext_components.aidp.services.aidp_permission_service import (
    PRIVATE,
    READ_ONLY,
    REQUIRE_EDIT,
    REQUIRE_READ,
    AidpPermissionDecision,
    _decision_meets,
    _parse_group_ids,
    _resolve_permission,
    require_permission,
)
from permission.authorization import grant_storage, rbac
from permission.authorization.full_scope import has_full_scope
from permission.authorization.grants import GrantAction, GrantRecord, GrantScope, ResourceType

TENANT = 'tenant-1'
KB_ID = 'kb-1'
OWNER = 'owner-1'
EDIT, VIEW = GrantAction.EDIT, GrantAction.VIEW
_PERMISSION_BY_ACTION = {EDIT: EDIT_PERMISSION, VIEW: READ_ONLY}
# Group 1 and group 2 are granted below; group 3 is only ever a membership.
EDIT_GROUP, VIEW_GROUP, UNGRANTED_GROUP = 1, 2, 3


class GrantTables:
    """In-memory rows of the grant table and of the group membership table."""

    def __init__(self):
        self.grants: dict[tuple[str, str], list[GrantRecord]] = {}
        self.members: dict[tuple[str, str], list[int]] = {}

    def grant(self, kb_id, *items):
        self.grants[(TENANT, kb_id)] = [
            GrantRecord(GrantScope.GROUPS, action, group_id) for group_id, action in items
        ]

    def revoke(self, kb_id):
        self.grants.pop((TENANT, kb_id), None)

    def join(self, user_id, *group_ids):
        self.members[(TENANT, user_id)] = list(group_ids)

    def list_for_resource(self, _session, *, tenant_id, resource_type, resource_id):
        assert resource_type is ResourceType.AIDP_KB
        return list(self.grants.get((tenant_id, resource_id), ()))

    def groups_of_user(self, _session, *, tenant_id, user_id):
        return list(self.members.get((tenant_id, user_id), ()))


@pytest.fixture
def scene(monkeypatch):
    """One registered knowledge base, its grant tables and the role catalog."""
    tables = GrantTables()
    # (user, tenant) -> role served to the service; the catalog maps a role to
    # its permission points in the same way role_permission_t does.
    roles: dict[tuple[str, str], str] = {}
    catalog = {'DEV': {'kb:view', 'kb:edit'}, 'USER': {'kb:view'}, 'OPS': set()}
    record = {
        'kb_id': KB_ID, 'tenant_id': TENANT, 'owner_user_id': OWNER,
        'ingroup_permission': PRIVATE, 'group_ids': [],
    }
    monkeypatch.setattr(rbac, "_ensure_loaded", lambda: None)
    monkeypatch.setattr(rbac, "_points_for", lambda roles, tenant_id=None: frozenset().union(*(catalog.get(role, ()) for role in roles)))
    monkeypatch.setattr(svc, 'get_db_session', lambda: nullcontext(None))
    monkeypatch.setattr(grant_storage, 'list_for_resource', tables.list_for_resource)
    monkeypatch.setattr(grant_storage, 'groups_of_user', tables.groups_of_user)
    monkeypatch.setattr(
        svc, '_get_permission_record',
        lambda *, kb_id, tenant_id: dict(record) if (kb_id, tenant_id) == (KB_ID, TENANT) else None,
    )
    monkeypatch.setattr(svc, '_get_user_role', lambda user_id, tenant_id: roles[(user_id, tenant_id)])
    return SimpleNamespace(tables=tables, roles=roles, catalog=catalog, record=record)


def _user(scene, user_id, role):
    """Give ``user_id`` ``role`` in the tenant of the knowledge base."""
    scene.roles[(user_id, TENANT)] = role
    return user_id


def _resolve(scene, user_id, role, record=None):
    """Resolve ``user_id`` holding ``role`` in the tenant of the knowledge base."""
    _user(scene, user_id, role)
    return _resolve_permission(scene.record if record is None else record, user_id, TENANT)


def _sdk_action(scene, user_id):
    """The grant SDK result computed without the AIDP service."""
    role = scene.roles[(user_id, TENANT)]
    with nullcontext(None) as session:
        return grant_storage.access(
            session, tenant_id=TENANT, resource_type=ResourceType.AIDP_KB, resource_id=KB_ID,
            user_id=user_id, created_by=OWNER, has_full_scope=has_full_scope(role, ResourceType.AIDP_KB),
        )


def _assert_equals_sdk_result(scene, decision, user_id):
    """The service reports exactly the SDK result: edit, read-only or no access."""
    assert decision.permission == _PERMISSION_BY_ACTION.get(_sdk_action(scene, user_id))
    assert decision == AidpPermissionDecision(KB_ID, TENANT, user_id, decision.permission)


@pytest.mark.case_id('UT-BE-AUTO-C41A646DB91F8B53')
@pytest.mark.stage('D1')
def test_creator_and_full_scope_roles_are_edit_without_any_grant(scene):
    decision = _resolve(scene, OWNER, 'USER')
    assert decision == AidpPermissionDecision(KB_ID, TENANT, OWNER, EDIT_PERMISSION)
    _assert_equals_sdk_result(scene, decision, OWNER)

    # Each role that edits every resource of its tenant is read as full scope.
    for role in sorted(CAN_EDIT_ALL_USER_ROLES):
        decision = _resolve(scene, 'manager-1', role)
        assert decision.permission == EDIT_PERMISSION
        _assert_equals_sdk_result(scene, decision, 'manager-1')

    # An ordinary role without a grant is not full scope and gets nothing.
    for role in ('USER', 'DEV', 'OPS'):
        decision = _resolve(scene, 'worker-1', role)
        assert decision.permission is None
        _assert_equals_sdk_result(scene, decision, 'worker-1')


@pytest.mark.case_id('UT-BE-AUTO-C41A646DB91F8B53')
@pytest.mark.stage('D1')
def test_full_scope_permission_point_of_this_resource_type_decides(scene):
    scene.catalog['OPS'] = {f'{ResourceType.AIDP_KB}:full_scope'}
    decision = _resolve(scene, 'auditor-1', 'OPS')
    assert decision.permission == EDIT_PERMISSION
    _assert_equals_sdk_result(scene, decision, 'auditor-1')

    # The same point of another resource type does not reach AIDP knowledge bases.
    scene.catalog['OPS'] = {f'{ResourceType.KB}:full_scope'}
    decision = _resolve(scene, 'auditor-2', 'OPS')
    assert decision.permission is None
    _assert_equals_sdk_result(scene, decision, 'auditor-2')


@pytest.mark.case_id('UT-BE-AUTO-C41A646DB91F8B53')
@pytest.mark.stage('D1')
def test_legacy_columns_are_not_consulted(scene):
    scene.tables.join('member-1', EDIT_GROUP)

    # A row written by an earlier release says "EDIT" for the caller's group,
    # but the grant table holds no grant.
    legacy = {**scene.record, 'ingroup_permission': EDIT_PERMISSION, 'group_ids': [EDIT_GROUP]}
    assert _resolve(scene, 'member-1', 'USER', record=legacy).permission is None

    # Neutral legacy columns do not hide a grant that exists.
    scene.tables.grant(KB_ID, (EDIT_GROUP, VIEW))
    assert _resolve(scene, 'member-1', 'USER').permission == READ_ONLY


@pytest.mark.case_id('UT-BE-AUTO-C41A646DB91F8B53')
@pytest.mark.stage('D1')
def test_group_grants_follow_the_sdk_result(scene):
    scene.tables.join('editor-1', EDIT_GROUP)
    scene.tables.join('reader-1', VIEW_GROUP)
    scene.tables.join('both-1', EDIT_GROUP, VIEW_GROUP)
    scene.tables.join('outsider-1', UNGRANTED_GROUP)
    scene.tables.grant(KB_ID, (EDIT_GROUP, EDIT), (VIEW_GROUP, VIEW))

    # A user of any role gets exactly what the grant gives, including an
    # ordinary user who was capped to read-only by an earlier release.
    expected = {
        'editor-1': ('USER', EDIT_PERMISSION), 'reader-1': ('DEV', READ_ONLY),
        'both-1': ('USER', EDIT_PERMISSION), 'outsider-1': ('DEV', None),
    }
    for user_id, (role, permission) in expected.items():
        decision = _resolve(scene, user_id, role)
        assert decision.permission == permission
        _assert_equals_sdk_result(scene, decision, user_id)

    # Access ends as soon as the grant is gone.
    scene.tables.revoke(KB_ID)
    assert _resolve(scene, 'editor-1', 'USER').permission is None
    assert _resolve(scene, 'reader-1', 'DEV').permission is None


@pytest.mark.case_id('UT-BE-AUTO-C41A646DB91F8B53')
@pytest.mark.stage('D1')
def test_missing_record_and_unsupported_requirement_are_errors(scene):
    with pytest.raises(AidpKbNotFoundError):
        _resolve_permission({}, user_id='dev-1', tenant_id=TENANT)
    with pytest.raises(AidpKbNotFoundError):
        _resolve_permission(None, user_id='dev-1', tenant_id=TENANT)
    with pytest.raises(AidpKbNotFoundError):
        require_permission('kb-missing', 'dev-1', TENANT, REQUIRE_EDIT)

    with pytest.raises(ValueError):
        require_permission(KB_ID, 'dev-1', TENANT, 'DELETE')
    with pytest.raises(ValueError):
        _decision_meets(AidpPermissionDecision(KB_ID, TENANT, 'u', READ_ONLY), 'DELETE')


@pytest.mark.case_id('UT-BE-AUTO-C41A646DB91F8B53')
@pytest.mark.stage('D1')
def test_requirement_levels_and_require_permission(scene):
    assert _decision_meets(AidpPermissionDecision(KB_ID, TENANT, 'u', READ_ONLY), REQUIRE_EDIT) is False
    assert _decision_meets(AidpPermissionDecision(KB_ID, TENANT, 'u', EDIT_PERMISSION), REQUIRE_EDIT) is True
    assert _decision_meets(AidpPermissionDecision(KB_ID, TENANT, 'u', None), REQUIRE_EDIT) is False
    assert _decision_meets(AidpPermissionDecision(KB_ID, TENANT, 'u', READ_ONLY), REQUIRE_READ) is True
    assert _decision_meets(AidpPermissionDecision(KB_ID, TENANT, 'u', EDIT_PERMISSION), REQUIRE_READ) is True
    assert _decision_meets(AidpPermissionDecision(KB_ID, TENANT, 'u', None), REQUIRE_READ) is False

    scene.tables.join('dev-1', VIEW_GROUP)
    scene.tables.join('outsider-1', UNGRANTED_GROUP)
    scene.tables.grant(KB_ID, (VIEW_GROUP, VIEW))
    _user(scene, 'dev-1', 'DEV')
    _user(scene, 'outsider-1', 'DEV')

    # A visible knowledge base that does not reach the required level is denied.
    with pytest.raises(AidpKbPermissionDeniedError):
        require_permission(KB_ID, 'dev-1', TENANT, REQUIRE_EDIT)
    decision = require_permission(KB_ID, 'dev-1', TENANT, REQUIRE_READ)
    assert decision == AidpPermissionDecision(KB_ID, TENANT, 'dev-1', READ_ONLY)

    # A caller without any grant is denied both levels.
    with pytest.raises(AidpKbPermissionDeniedError):
        require_permission(KB_ID, 'outsider-1', TENANT, REQUIRE_READ)
    with pytest.raises(AidpKbPermissionDeniedError):
        require_permission(KB_ID, 'outsider-1', TENANT, REQUIRE_EDIT)

    # An edit grant, the creator and a full-scope role pass the edit level.
    scene.tables.grant(KB_ID, (VIEW_GROUP, EDIT))
    _user(scene, OWNER, 'USER')
    _user(scene, 'admin-1', 'ADMIN')
    assert require_permission(KB_ID, 'dev-1', TENANT, REQUIRE_EDIT).permission == EDIT_PERMISSION
    assert require_permission(KB_ID, OWNER, TENANT, REQUIRE_EDIT).permission == EDIT_PERMISSION
    assert require_permission(KB_ID, 'admin-1', TENANT, REQUIRE_EDIT).permission == EDIT_PERMISSION


@pytest.mark.case_id('UT-BE-AUTO-C41A646DB91F8B53')
@pytest.mark.stage('D1')
def test_group_ids_are_normalized_to_integers():
    assert _parse_group_ids([1, 2, 3]) == [1, 2, 3]
    assert _parse_group_ids('1, 2, 3') == [1, 2, 3]
    assert _parse_group_ids('1,,3') == [1, 3]
    assert _parse_group_ids(None) == []
    assert _parse_group_ids('') == []
    with pytest.raises(ValueError):
        _parse_group_ids(7)


@pytest.mark.case_id('UT-BE-AUTO-C41A646DB91F8B53')
@pytest.mark.stage('D1')
def test_denial_logs_contain_no_credentials(scene, caplog):
    scene.tables.join('dev-1', VIEW_GROUP)
    scene.tables.grant(KB_ID, (VIEW_GROUP, VIEW))
    _user(scene, 'dev-1', 'DEV')
    caplog.set_level(logging.INFO, logger='aidp_permission_service')
    caplog.clear()

    with pytest.raises(AidpKbPermissionDeniedError):
        require_permission(KB_ID, 'dev-1', TENANT, REQUIRE_EDIT)

    logged_text = caplog.text.lower()
    assert 'aidp permission denied' in logged_text
    for secret_marker in ('api_key', 'apikey', 'token', 'password', 'secret', 'sk-'):
        assert secret_marker not in logged_text
