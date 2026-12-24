# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import os
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, insert, text
from sqlalchemy.exc import DataError, OperationalError
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateSchema, DropSchema

from contracts.errors.exceptions import ValidationError
from infrastructure.rdb.account_record import TenantGroupInfo, TenantGroupUser
from infrastructure.rdb.base import SCHEMA
from infrastructure.rdb.resource_grants import ResourceGrant
from permission.authorization import grant_storage as storage
from permission.authorization.grants import GrantAction, GrantRecord, GrantScope, ResourceType

pytestmark = [pytest.mark.case_id("GRANT-SDK-D3-002"), pytest.mark.stage("D3")]

RESOURCE = {"tenant_id": "a", "resource_type": ResourceType.KB, "resource_id": "handbook"}
OTHER_RESOURCE = {**RESOURCE, "tenant_id": "b"}


@pytest.fixture
def database():
    dsn = os.getenv("NEXENT_GRANT_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.fail("Set NEXENT_GRANT_TEST_POSTGRES_DSN to a dedicated PostgreSQL test database")
    schema = f"grant_case_{uuid4().hex}"
    engine = create_engine(dsn, hide_parameters=True, execution_options={"schema_translate_map": {SCHEMA: schema}})
    try:
        with engine.begin() as conn:
            conn.execute(CreateSchema(schema))
            for model in (TenantGroupInfo, TenantGroupUser, ResourceGrant):
                model.__table__.create(conn)
            conn.execute(insert(TenantGroupInfo), [
                {"tenant_id": "a", "group_id": 1, "group_name": "One"},
                {"tenant_id": "a", "group_id": 2, "group_name": "Two"},
                {"tenant_id": "b", "group_id": 3, "group_name": "Other"},
            ])
            conn.execute(insert(TenantGroupUser), [{"group_id": 2, "user_id": "member"}])
        try:
            yield engine
        finally:
            with engine.begin() as conn:
                conn.execute(DropSchema(schema, cascade=True))
    finally:
        engine.dispose()


def save(session, resource, items, *, actor_id="owner"):
    storage.replace(session, **resource, actor_id=actor_id, scope=GrantScope.GROUPS, items=items)


def test_replacement_reads_and_cleanup(database):
    with Session(database) as session, session.begin():
        save(session, RESOURCE, [(1, "edit"), (2, "view")])
        save(session, OTHER_RESOURCE, [(3, "view")])
    with Session(database) as session, session.begin():
        save(session, RESOURCE, [(2, "edit")])
    with Session(database) as session, session.begin():
        assert storage.list_for_resource(session, **RESOURCE) == [GrantRecord(GrantScope.GROUPS, GrantAction.EDIT, 2)]
        assert storage.list_for_resource(session, **OTHER_RESOURCE) == [
            GrantRecord(GrantScope.GROUPS, GrantAction.VIEW, 3)
        ]
        assert storage.list_by_group(session, tenant_id="a", group_id=1) == []
        assert storage.list_by_group(session, tenant_id="a", group_id=2) == [
            storage.GroupResourceGrant(ResourceType.KB, "handbook", GrantAction.EDIT)
        ]
        assert storage.list_by_group(session, tenant_id="b", group_id=2) == []
        assert storage.access(
            session, **RESOURCE, user_id="member", created_by="owner", has_full_scope=False,
        ) == GrantAction.EDIT

        save(session, {**RESOURCE, "resource_id": "other"}, [(1, "view")])
        storage.delete_by_group(session, tenant_id="a", group_id=2)
        storage.delete(session, **OTHER_RESOURCE)
    with Session(database) as session:
        assert storage.list_for_resource(session, **RESOURCE) == []
        assert storage.list_for_resource(session, **OTHER_RESOURCE) == []
        assert storage.list_for_resource(session, **{**RESOURCE, "resource_id": "other"}) == [
            GrantRecord(GrantScope.GROUPS, GrantAction.VIEW, 1)
        ]


def test_rejected_write_preserves_committed_grants(database):
    with Session(database) as session, session.begin():
        save(session, RESOURCE, [(1, "edit")])
    with Session(database) as session, session.begin():
        with pytest.raises(ValidationError, match="active and belong"):
            save(session, RESOURCE, [(3, "view")])
        # PostgreSQL rejects the oversized audit field after the delete statement.
        with pytest.raises(DataError):
            save(session, RESOURCE, [(2, "view")], actor_id="x" * 101)
    with Session(database) as session:
        assert storage.list_for_resource(session, **RESOURCE) == [GrantRecord(GrantScope.GROUPS, GrantAction.EDIT, 1)]


def test_concurrent_replacements_require_the_same_lock(database):
    with Session(database) as first, first.begin():
        save(first, RESOURCE, [(1, "view")])
        with Session(database) as second, second.begin():
            second.execute(text("SET LOCAL lock_timeout = '250ms'"))
            with pytest.raises(OperationalError) as exc:
                save(second, RESOURCE, [(1, "edit")])
            assert exc.value.orig.pgcode == "55P03"

    with Session(database) as session, session.begin():
        save(session, RESOURCE, [(1, "edit")])
    with Session(database) as session:
        assert storage.list_for_resource(session, **RESOURCE) == [GrantRecord(GrantScope.GROUPS, GrantAction.EDIT, 1)]
