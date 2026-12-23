# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import os
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, insert
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from infrastructure.rdb.account_record import TenantGroupInfo, TenantGroupUser
from infrastructure.rdb.base import SCHEMA
from infrastructure.rdb.client import db_client, get_db_session
from infrastructure.rdb.model_record import ModelRecord
from infrastructure.rdb.model_records import create_model_record, delete_model_record, get_model_by_model_id, update_model_record
from infrastructure.rdb.resource_grants import ResourceGrant
from management.services.model.grants import selectable_models
from management.services.model.management import list_llm_models_for_tenant, list_models_for_tenant
from permission.authorization import grant_storage
from permission.authorization.grants import GrantAction, GrantRecord, GrantScope, ResourceType
from permission.authorization.models import CurrentUser

pytestmark = [pytest.mark.case_id("MODEL-GRANT-D3-001"), pytest.mark.stage("D3")]


@pytest.fixture
def database(monkeypatch):
    dsn = os.getenv("NEXENT_GRANT_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.fail("Set NEXENT_GRANT_TEST_POSTGRES_DSN to a dedicated PostgreSQL test database")
    schema = f"model_grant_case_{uuid4().hex}"
    engine = create_engine(dsn, hide_parameters=True, execution_options={"schema_translate_map": {SCHEMA: schema}})
    try:
        with engine.begin() as conn:
            conn.execute(CreateSchema(schema))
            for model in (TenantGroupInfo, TenantGroupUser, ResourceGrant, ModelRecord):
                model.__table__.create(conn)
            conn.execute(insert(TenantGroupInfo), [
                {"tenant_id": "a", "group_id": 1, "group_name": "Editors"},
                {"tenant_id": "b", "group_id": 2, "group_name": "Other tenant"},
            ])
            conn.execute(insert(TenantGroupUser), {"group_id": 1, "user_id": "member"})
        monkeypatch.setattr(db_client, "session_maker", sessionmaker(bind=engine))
        monkeypatch.setattr("management.services.model.grants.has_full_scope", lambda roles, _: "ADMIN" in roles)
        yield
    finally:
        with engine.begin() as conn:
            conn.execute(DropSchema(schema, cascade=True))
        engine.dispose()


def stored(model_id):
    with get_db_session() as session:
        return grant_storage.list_for_resource(
            session, tenant_id="a", resource_type=ResourceType.MODEL, resource_id=str(model_id),
        )


def group_grant(group_id):
    return {"scope": "groups", "items": [{"group_id": group_id, "action": "use"}]}


@pytest.mark.asyncio
async def test_model_grant_lifecycle(database):
    assert create_model_record(
        {"model_id": 7, "model_name": "example", "display_name": "Original", "model_type": "llm"}, "owner", "a",
    )
    assert stored(7) == [GrantRecord(GrantScope.ALL, GrantAction.USE, None)]
    unrelated = CurrentUser("unrelated", "a", "USER")
    assert selectable_models([get_model_by_model_id(7, "a")], unrelated, "a")
    assert (await list_models_for_tenant("a", user=unrelated))[0]["grant_scope"] == "all"
    assert [model["model_id"] for model in await list_llm_models_for_tenant("a", user=unrelated)] == [7]

    assert update_model_record(7, {"grant": group_grant(1)}, "owner", "a")
    row = get_model_by_model_id(7, "a")
    assert not selectable_models([row], unrelated, "a")
    assert await list_models_for_tenant("a", user=unrelated) == []
    assert await list_llm_models_for_tenant("a", user=unrelated) == []
    assert [model["model_id"] for model in await list_models_for_tenant("a")] == [7]
    member_models = await list_models_for_tenant("a", user=CurrentUser("member", "a", "USER"))
    assert [(model["grant_scope"], model["grant_group_names"]) for model in member_models] == [("groups", ["Editors"])]
    for user_id, role in (("owner", "USER"), ("member", "USER"), ("admin", "ADMIN")):
        assert selectable_models([row], CurrentUser(user_id, "a", role), "a") == [row]

    with pytest.raises(ValueError, match="belong to the resource tenant"):
        update_model_record(7, {"display_name": "Rejected", "grant": group_grant(2)}, "owner", "a")
    assert get_model_by_model_id(7, "a")["display_name"] == "Original"
    assert stored(7) == [GrantRecord(GrantScope.GROUPS, GrantAction.USE, 1)]
    assert update_model_record(7, {"display_name": "Updated"}, "owner", "a")
    assert stored(7) == [GrantRecord(GrantScope.GROUPS, GrantAction.USE, 1)]
    assert delete_model_record(7, "owner", "a")
    assert get_model_by_model_id(7, "a") is None
    assert stored(7) == []
