# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import permission.authorization.rbac as rbac
from management.api.tag import management as tag_management_app
from management.db.skill.repository import get_skills_for_tag_read
from management.db.knowledge_base.repository import get_knowledge_records_for_tag_read
from management.db.tag.repository import TagManagementDB
from management.services.knowledge_base import permission
from management.services.tag.library import TagManagementService
from management.services.tag.resources import AuthenticatedCaller
from permission.authorization import dac
from permission.authorization.grants import GrantAction, GrantRecord, GrantScope
from test.common.skill_grants import SkillGrants


@pytest.fixture(autouse=True)
def isolate_knowledge_grant_reads(monkeypatch):
    """Grant rows come with the records; neither the grant table nor the role table is read."""
    def attach(records, **_kwargs):
        for record in records:
            record.setdefault("knowledge_grants", [])
        return records

    def role_permissions(roles, tenant_id=None):
        return {"kb:view", "kb:edit"} if set(roles) & {"USER", "DEV", "ADMIN", "SU", "ASSET_OWNER"} else set()

    monkeypatch.setattr(permission, "attach_knowledge_grants", attach)
    monkeypatch.setattr(dac, "get_role_permissions", role_permissions)


@pytest.mark.parametrize("resource,field,valid,invalid", [
    ("skill", "skill_ids", ["1", "2", "1"], [[], [0], [2**63], list(range(1, 502))]),
    ("knowledge_base", "index_names", ["kb:a", "kb-b", "kb:a"], [[], [" "], ["a" * 1025], ["a"] * 501]),
])
def test_batch_http_validation_and_authenticated_scope(monkeypatch, resource, field, valid, invalid):
    app = FastAPI()
    app.include_router(tag_management_app.router)
    monkeypatch.setattr(tag_management_app, "get_current_user_context", lambda _: ("reader", "tenant-a", "DEV"))
    service = MagicMock(return_value=[])
    method = "get_skill_assignments_batch" if resource == "skill" else "get_knowledge_assignments_batch"
    monkeypatch.setattr(TagManagementService, method, service)
    with TestClient(app) as client:
        path = f"/tag-libraries/assignments/{resource}/batch_read"
        assert client.post(path, json={field: valid}).status_code == 200
        caller, ids = service.call_args.args
        assert caller.authenticated_tenant_id == "tenant-a"
        assert ids == ([1, 2] if resource == "skill" else ["kb:a", "kb-b"])
        for values in invalid:
            assert client.post(path, json={field: values}).status_code == 422
        assert client.post(path, json={field: valid, "tenant_id": "other"}).status_code == 422
        service.assert_called_once()


def test_skill_batch_reads_the_grants_once_and_hides_skills_without_a_grant(mocker, monkeypatch):
    """The batch is decided by one grant query; the group columns on the rows grant nothing."""
    monkeypatch.setattr(rbac, "_points_for", lambda roles, tenant_id=None: frozenset())
    monkeypatch.setattr(rbac, "_ensure_loaded", lambda: None)
    grants = SkillGrants(mocker, full_scope_roles=None)
    records = MagicMock(return_value=[
        {"skill_id": 1, "created_by": "reader", "tenant_id": "tenant-a", "source": "custom", "group_ids": [9]},
        {"skill_id": 2, "created_by": "other", "tenant_id": "tenant-a", "source": "custom", "group_ids": [9],
         "ingroup_permission": "EDIT"},
        {"skill_id": 3, "created_by": "other", "tenant_id": "tenant-a", "source": "custom", "group_ids": []},
    ])
    monkeypatch.setattr("management.services.tag.library.get_skills_for_tag_read", records)
    # The reader belongs to the group the legacy columns name; only a grant row counts.
    grants.join("reader", 9, tenant_id="tenant-a")
    grants.grant(3, GrantAction.VIEW, tenant_id="tenant-a", user_id="reader")
    assignments = MagicMock(return_value={"3": [], "1": [{"value_id": 8}]})
    monkeypatch.setattr(TagManagementDB, "list_resource_assignments_batch", assignments)
    caller = AuthenticatedCaller("reader", "tenant-a", role="DEV")
    result = TagManagementService.get_skill_assignments_batch(caller, [3, 2, 1, 99, 3])
    records.assert_called_once_with("tenant-a", [3, 2, 1, 99])
    # The reader's own skill and the granted one are read; the skill shared through the columns is not.
    assignments.assert_called_once_with("tenant-a", "skill", ["3", "1"], "default_resource")
    assert [x["assignment_count"] for x in result] == [0, 1]
    assert grants.list_for_resources.call_count == 1
    assert grants.list_for_resources.call_args.kwargs["resource_ids"] == ["2", "3"]


def test_skill_batch_answer_follows_a_revoked_or_foreign_grant(mocker, monkeypatch):
    monkeypatch.setattr(rbac, "_points_for", lambda roles, tenant_id=None: frozenset())
    monkeypatch.setattr(rbac, "_ensure_loaded", lambda: None)
    grants = SkillGrants(mocker, full_scope_roles=None)
    records = MagicMock(return_value=[{"skill_id": 2, "created_by": "other", "tenant_id": "tenant-a", "source": "custom"}])
    monkeypatch.setattr("management.services.tag.library.get_skills_for_tag_read", records)
    # The record store answers one entry for every skill it is asked about.
    assignments = MagicMock(side_effect=lambda _tenant, _type, ids, _code: {rid: [] for rid in ids})
    monkeypatch.setattr(TagManagementDB, "list_resource_assignments_batch", assignments)
    caller = AuthenticatedCaller("reader", "tenant-a", role="DEV")

    # A grant kept for another tenant is rejected.
    grants.grant(2, GrantAction.EDIT, tenant_id="tenant-b", user_id="reader")
    assert TagManagementService.get_skill_assignments_batch(caller, [2]) == []
    assignments.assert_called_once_with("tenant-a", "skill", [], "default_resource")

    # A grant of the owning tenant takes effect, and stops doing so once it is revoked.
    grants.grant(2, GrantAction.EDIT, tenant_id="tenant-a", user_id="reader")
    assert [x["resource_id"] for x in TagManagementService.get_skill_assignments_batch(caller, [2])] == ["2"]
    assignments.assert_called_with("tenant-a", "skill", ["2"], "default_resource")

    grants.revoke(2, tenant_id="tenant-a")
    assert TagManagementService.get_skill_assignments_batch(caller, [2]) == []
    assignments.assert_called_with("tenant-a", "skill", [], "default_resource")


def test_knowledge_batch_uses_real_access_rules_with_one_context_read(monkeypatch):
    records = [
        {"index_name": "owned", "tenant_id": "tenant-a", "created_by": "reader"},
        {"index_name": "group", "tenant_id": "tenant-a", "created_by": "other",
         "knowledge_grants": [GrantRecord(GrantScope.GROUPS, GrantAction.VIEW, 9)]},
        {"index_name": "denied", "tenant_id": "tenant-a", "created_by": "other"},
    ]
    record_read = MagicMock(return_value=records)
    monkeypatch.setattr("management.services.tag.library.get_knowledge_records_for_tag_read", record_read)
    role = MagicMock(return_value={"tenant_id": "tenant-a", "user_role": "DEV"})
    groups = MagicMock(return_value=[9])
    monkeypatch.setattr(permission, "get_user_tenant_by_user_id", role)
    monkeypatch.setattr(permission, "query_group_ids_by_user_in_tenant", groups)
    assignments = MagicMock(return_value={"owned": [], "group": []})
    monkeypatch.setattr(TagManagementDB, "list_resource_assignments_batch", assignments)
    result = TagManagementService.get_knowledge_assignments_batch(
        AuthenticatedCaller("reader", "tenant-a", role="DEV"), ["owned", "denied", "missing", "group"]
    )
    # The reader created "owned" and holds a view grant on "group"; "denied" has no grant.
    assert [x["resource_id"] for x in result] == ["owned", "group"]
    record_read.assert_called_once()
    role.assert_called_once_with("reader")
    groups.assert_called_once_with("reader", "tenant-a")
    assignments.assert_called_once_with("tenant-a", "knowledge_base", ["owned", "group"], "default_resource")
    monkeypatch.setattr(permission, "get_knowledge_record", lambda _: records[0])
    assert permission.resolve_knowledge_base_permission("owned", "reader", "tenant-a") == "CREATOR"


@pytest.mark.parametrize("user_id,roles,grants,expected", [
    # Knowledge without a grant is personal: a management role cannot open somebody else's (KB-GRANT-S003).
    ("tenant-a", ["USER"], [], None),
    ("reader", ["ADMIN", "OPS"], [], None),
    # Once the creator grants it to any group, the account role array decides the access level.
    ("reader", ["ADMIN", "OPS"], [GrantRecord(GrantScope.GROUPS, GrantAction.VIEW, 9)], "EDIT"),
])
def test_knowledge_batch_uses_account_roles_for_admin_access(monkeypatch, user_id, roles, grants, expected):
    monkeypatch.setattr(
        permission, "get_user_tenant_by_user_id",
        lambda _: {"tenant_id": "tenant-a", "user_roles": roles},
    )
    monkeypatch.setattr(permission, "query_group_ids_by_user_in_tenant", lambda *_args: [])
    result = permission.resolve_knowledge_base_permissions(
        [{"index_name": "kb", "tenant_id": "tenant-a", "created_by": "other", "knowledge_grants": grants}],
        user_id, "tenant-a",
    )
    assert result["kb"] == expected


def test_knowledge_without_user_membership_denies_without_group_lookup(monkeypatch):
    monkeypatch.setattr(permission, "get_user_tenant_by_user_id", lambda _: None)
    group_read = MagicMock()
    monkeypatch.setattr(permission, "query_group_ids_by_user_in_tenant", group_read)
    assert permission.resolve_knowledge_base_permissions([{"index_name": "kb"}], "reader", "t") == {"kb": None}
    group_read.assert_not_called()


@pytest.mark.parametrize("loader,module,id_field,ids", [
    (get_skills_for_tag_read, "management.db.skill.repository", "skill_id", [1, 2]),
    (get_knowledge_records_for_tag_read, "management.db.knowledge_base.repository", "index_name", ["a", "b"]),
])
def test_visibility_queries_are_single_tenant_scoped_in_reads(monkeypatch, loader, module, id_field, ids):
    session = MagicMock()
    query = session.query.return_value
    query.filter.return_value = query
    query.all.return_value = []
    context = MagicMock()
    context.__enter__.return_value = session
    monkeypatch.setattr(module + ".get_db_session", lambda: context)
    assert loader("tenant-a", ids) == []
    query.all.assert_called_once()
    session.query.assert_called_once()
    criteria = {c.left.key: c.right.value for c in query.filter.call_args.args}
    assert criteria == {"tenant_id": "tenant-a", "delete_flag": "Y", id_field: ids}
    assert loader("tenant-a", []) == []
    session.query.assert_called_once()
