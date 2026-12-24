# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import logging

import pytest
from sqlalchemy import create_engine, insert, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from contracts.errors.exceptions import ValidationError
from infrastructure.rdb.account_record import TenantGroupInfo, TenantGroupUser
from infrastructure.rdb.base import SCHEMA
from infrastructure.rdb.knowledge_search_records import (
    KnowledgeRecord, attach_knowledge_grants, is_personal_knowledge, knowledge_is_private,
)
from infrastructure.rdb.resource_grants import ResourceGrant
from permission.authorization import dac
from permission.authorization import grant_storage as storage
from permission.authorization.grants import GrantAction, GrantRecord, GrantScope, ResourceType

RESOURCE = {"tenant_id": "tenant", "resource_type": ResourceType.KB, "resource_id": "handbook"}


@pytest.fixture
def session(monkeypatch):
    engine = create_engine("sqlite://", execution_options={"schema_translate_map": {SCHEMA: None}})
    with engine.begin() as connection:
        for model in (TenantGroupInfo, TenantGroupUser, ResourceGrant):
            model.__table__.create(connection)
        connection.execute(insert(TenantGroupInfo), [
            {"group_id": 1, "tenant_id": "tenant", "group_name": "One", "delete_flag": "N"},
            {"group_id": 2, "tenant_id": "tenant", "group_name": "Two", "delete_flag": "N"},
            {"group_id": 3, "tenant_id": "other", "group_name": "Other", "delete_flag": "N"},
            {"group_id": 4, "tenant_id": "tenant", "group_name": "Deleted", "delete_flag": "Y"},
        ])
        connection.execute(insert(TenantGroupUser), [
            {"group_id": 1, "user_id": "member"},
            {"group_id": 3, "user_id": "member"},
        ])
    monkeypatch.setattr(storage, "_lock_resource", lambda *_: None)
    try:
        with Session(engine) as database_session:
            yield database_session
    finally:
        engine.dispose()


def replace(session, items, **overrides):
    params = {**RESOURCE, "actor_id": "owner", "scope": GrantScope.GROUPS, **overrides}
    storage.replace(session, **params, items=items)


def test_replace_and_clear_only_selected_resource(session, caplog):
    replace(session, [(1, "edit"), (2, "view")])
    replace(session, [(3, "edit")], tenant_id="other")
    replace(session, [(1, "view")], resource_type=ResourceType.AGENT)
    with caplog.at_level(logging.WARNING):
        replace(session, [(2, "edit"), (1, "use")])
    assert "Ignoring an unsupported grant action" in caplog.text
    assert storage.list_for_resource(session, **RESOURCE) == [GrantRecord(GrantScope.GROUPS, GrantAction.EDIT, 2)]

    replace(session, [])
    assert storage.list_for_resource(session, **RESOURCE) == []
    assert len(storage.list_for_resource(session, **{**RESOURCE, "tenant_id": "other"})) == 1
    assert len(storage.list_for_resource(session, **{**RESOURCE, "resource_type": ResourceType.AGENT})) == 1


@pytest.mark.parametrize("group", [3, 4, 5, 0, True])
def test_rejects_invalid_group_without_changing_grants(session, group):
    replace(session, [(1, "edit")])
    with pytest.raises(ValidationError):
        replace(session, [(group, "view")])
    assert storage.list_for_resource(session, **RESOURCE) == [GrantRecord(GrantScope.GROUPS, GrantAction.EDIT, 1)]


@pytest.mark.parametrize("kind", [ResourceType.KB, ResourceType.AGENT, ResourceType.MCP, ResourceType.SKILL])
def test_public_view_is_tenant_scoped_and_reversible(session, kind):
    resource = {**RESOURCE, "resource_type": kind}
    actor = {"user_id": "new-member", "created_by": "owner", "has_full_scope": False}
    replace(session, [(1, "edit")], resource_type=kind)
    replace(session, [], scope=GrantScope.ALL, resource_type=kind)
    assert storage.list_for_resource(session, **resource) == [GrantRecord(GrantScope.ALL, GrantAction.VIEW)]
    assert storage.access(session, **resource, **actor) == GrantAction.VIEW
    assert storage.access(session, **{**resource, "tenant_id": "other"}, **actor) is None
    replace(session, [], resource_type=kind)
    assert storage.access(session, **resource, **actor) is None


def test_revocations_keep_history_and_the_original_revoking_actor(session):
    replace(session, [(1, "edit"), (2, "view")])
    storage.delete_by_group(session, tenant_id="tenant", group_id=1, actor_id="group-admin")
    replace(session, [(1, "view")], actor_id="editor")
    storage.delete(session, **RESOURCE, actor_id="admin")
    storage.delete(session, **RESOURCE, actor_id="other")
    assert not storage.list_for_resources(session, tenant_id="tenant", resource_type=ResourceType.KB,
                                          resource_ids=["handbook"])
    assert not storage.list_by_group(session, tenant_id="tenant", group_id=1)
    history = session.scalars(select(ResourceGrant).order_by(ResourceGrant.grant_id)).all()
    assert [(row.created_by, row.updated_by) for row in history] == [
        ("owner", "group-admin"), ("owner", "editor"), ("editor", "admin")
    ]
    assert all(row.delete_flag == "Y" and row.update_time is not None for row in history)


def test_legacy_knowledge_management_does_not_restore_revoked_access(session, monkeypatch):
    KnowledgeRecord.__table__.create(session.connection())
    rows = [
        {"knowledge_id": key, "index_name": name, "tenant_id": "tenant", "created_by": "owner",
         "ingroup_permission": permission, "group_ids": groups, "delete_flag": "N"}
        for key, (name, permission, groups) in enumerate([
            ("legacy", "READ_ONLY", ""), ("orphan", "EDIT", "4"), ("private", "PRIVATE", None),
            ("unassigned", "READ_ONLY", None),
            ("revoked", "EDIT", "1"), ("removed", "READ_ONLY", "1"),
        ], 1)
    ]
    session.execute(insert(KnowledgeRecord), rows)
    replace(session, [(1, "edit")], resource_id="revoked")
    replace(session, [], resource_id="revoked")
    replace(session, [(1, "view")], resource_id="removed")
    storage.delete_by_group(session, tenant_id="tenant", group_id=1)
    replace(session, [(3, "view")], resource_id="legacy", tenant_id="other")
    attach_knowledge_grants(rows, session=session)
    monkeypatch.setattr(dac, "get_role_permissions", lambda *args, **kwargs: {"kb:view", "kb:edit"})
    for role in ("ADMIN", "SU", "ASSET_OWNER", "DEV", "USER"):
        access = dac.resolve_knowledge_permissions(
            rows, "other", "tenant", {"tenant_id": "tenant", "user_roles": [role]}, [1], speed_mode=False,
        )
        shared = "EDIT" if role in {"ADMIN", "SU", "ASSET_OWNER"} else None
        assert access == {
            "legacy": shared, "orphan": shared, "unassigned": shared,
            "private": None, "revoked": None, "removed": None,
        }
    personal = {"private", "revoked", "removed"}
    assert {row["index_name"] for row in rows if is_personal_knowledge(row)} == personal
    assert set(session.scalars(select(KnowledgeRecord.index_name).where(knowledge_is_private()))) == personal


def test_rejects_duplicate_group_and_invalid_scope(session):
    with pytest.raises(ValidationError, match="distinct positive"):
        replace(session, [(1, "view"), (1, "edit")])
    with pytest.raises(ValidationError, match="Unsupported grant scope"):
        replace(session, [], scope=GrantScope.ALL, resource_type=ResourceType.AIDP_KB)
    with pytest.raises(ValidationError, match="cannot contain group entries"):
        replace(session, [(1, "use")], scope=GrantScope.ALL, resource_type=ResourceType.MODEL)


def test_insert_error_rolls_back_delete_and_keeps_session_usable(session):
    replace(session, [(1, "edit")])
    session.execute(text(
        "CREATE TRIGGER reject_group_two BEFORE INSERT ON resource_grant_t "
        "WHEN NEW.group_id = 2 BEGIN SELECT RAISE(ABORT, 'test insert failure'); END"
    ))
    with pytest.raises(IntegrityError, match="test insert failure"):
        replace(session, [(1, "view"), (2, "edit")])
    assert storage.list_for_resource(session, **RESOURCE) == [GrantRecord(GrantScope.GROUPS, GrantAction.EDIT, 1)]


def test_access_and_cleanup_follow_direct_grants(session):
    replace(session, [(1, "view"), (2, "edit")])
    replace(session, [(3, "edit")], tenant_id="other")
    model = {**RESOURCE, "resource_type": ResourceType.MODEL}
    replace(session, [], scope=GrantScope.ALL, resource_type=ResourceType.MODEL)
    actor = {"user_id": "member", "created_by": "owner", "has_full_scope": False}
    assert storage.groups_of_user(session, tenant_id="tenant", user_id="member") == [1]
    assert storage.access(session, **RESOURCE, **actor) == GrantAction.VIEW
    assert storage.access(session, **model, **actor) == GrantAction.USE

    assert storage.list_by_group(session, tenant_id="tenant", group_id=1) == [
        storage.GroupResourceGrant(ResourceType.KB, "handbook", GrantAction.VIEW)
    ]
    storage.delete_by_group(session, tenant_id="other", group_id=1)
    assert storage.access(session, **RESOURCE, **actor) == GrantAction.VIEW
    storage.delete_by_group(session, tenant_id="tenant", group_id=1)
    assert storage.access(session, **RESOURCE, **actor) is None
    assert storage.list_for_resource(session, **RESOURCE) == [GrantRecord(GrantScope.GROUPS, GrantAction.EDIT, 2)]

    storage.delete(session, **RESOURCE)
    assert storage.list_for_resource(session, **RESOURCE) == []
    assert len(storage.list_for_resource(session, **{**RESOURCE, "tenant_id": "other"})) == 1
    assert storage.access(session, **model, **actor) == GrantAction.USE
