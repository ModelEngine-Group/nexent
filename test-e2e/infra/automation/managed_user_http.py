# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Isolated PostgreSQL and HTTP fixtures for the managed-user contracts."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from local_auth_http import register, seed_membership_roles

INITIAL_PASSWORD = "Password123"


def management_app():
    from backend.http.server.exception_handlers import register_exception_handlers
    from management.api.identity import user, user_management

    app = FastAPI()
    app.include_router(user.router, prefix="/api")
    app.include_router(user_management.router, prefix="/api")
    register_exception_handlers(app)
    return app


@pytest.fixture
def user_admin(runtime):
    with TestClient(management_app(), raise_server_exceptions=False) as client:
        yield client


def create_user(client, name, role="USER"):
    data = register(client, f"{name}@example.com")
    uid = data["user"]["id"]
    assert seed_membership_roles(uid, [role])
    return uid, data["session"]["access_token"]


def add_bulk_schema():
    """Model the relevant resource grant contract in the disposable DB."""
    from sqlalchemy import text

    from ext_components.aidp.database.db_models import AidpKbPermission
    from infrastructure.rdb.client import db_client, get_db_session
    from infrastructure.rdb.conversation_record import ConversationRecord
    from infrastructure.rdb.knowledge_search_records import KnowledgeRecord
    from management.db.memory.models import MemoryUserConfig

    for model in (ConversationRecord, KnowledgeRecord, MemoryUserConfig, AidpKbPermission):
        model.__table__.create(db_client.engine, checkfirst=True)
    with get_db_session() as db:
        db.execute(text("""
            CREATE TABLE IF NOT EXISTS nexent.resource_grant_t (
                tenant_id varchar(100) NOT NULL,
                resource_type varchar(30) NOT NULL,
                resource_id varchar(128) NOT NULL,
                scope varchar(10) NOT NULL DEFAULT 'all',
                updated_by varchar(100) NOT NULL DEFAULT '',
                update_time timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
                delete_flag char(1) NOT NULL DEFAULT 'N'
            )
        """))
