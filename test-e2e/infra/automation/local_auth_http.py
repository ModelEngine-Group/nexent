# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Shared isolated PostgreSQL/FastAPI fixtures for native authentication contracts."""

import asyncio
from datetime import datetime, timedelta
from unittest.mock import AsyncMock

import psycopg2
import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from local_auth import ROOT, disposable_database
from psycopg2.extensions import parse_dsn

from shared.merged_migrations import merged_migration_sql


@pytest.fixture(scope="module")
def native_runtime():
    with disposable_database() as dsn, pytest.MonkeyPatch.context() as patch:
        params = parse_dsn(dsn)
        for name, value in {
            "POSTGRES_HOST": params["host"],
            "POSTGRES_PORT": params["port"],
            "POSTGRES_USER": params["user"],
            "POSTGRES_DB": params["dbname"],
            "NEXENT_POSTGRES_PASSWORD": params["password"],
            "JWT_SECRET": "native-auth-test-signing-key-at-least-32-bytes",
            "JWT_ISSUER": "nexent-native-test",
            "DEPLOYMENT_VERSION": "full",
        }.items():
            patch.setenv(name, value)
        from contracts.errors.exceptions import AppException
        from permission.authentication import session as helpers
        from management.api.identity import user_management as routes
        from infrastructure.system_configuration.runtime import load_system_configuration, stop_system_configuration
        from management.db import models
        from infrastructure.rdb.client import db_client
        from infrastructure.rdb.tenant_config_record import TenantConfig
        from management.services.identity import authentication as auth

        tables = [
            models.UserAccount,
            models.UserTenant,
            models.UserOAuthAccount,
            models.UserCasSession,
            models.UserTokenInfo,
            models.UserTokenUsageLog,
            models.RolePermission,
            models.TenantGroupUser,
            models.TenantGroupInfo,
            models.TenantInvitationCode,
            models.TenantInvitationRecord,
            TenantConfig,
        ]
        asyncio.run(stop_system_configuration())
        with psycopg2.connect(dsn) as connection, connection.cursor() as cursor:
            cursor.execute("CREATE SCHEMA nexent")
            from shared.merged_migrations import merged_migration_sql
            cursor.execute(merged_migration_sql("v2.9.0_009_system_configuration.sql"))
            cursor.execute(merged_migration_sql("v2.9.0_019_local_session_renewal.sql"))
        models.TableBase.metadata.create_all(
            db_client.engine, tables=[model.__table__ for model in tables]
        )
        with psycopg2.connect(dsn) as connection, connection.cursor() as cursor:
            cursor.execute(merged_migration_sql("v2.9.0_014_su_system_configuration.sql"))
            group_migration = ROOT / "deploy/sql/migrations/v2.9.1_022_group_hierarchy_and_members.sql"
            cursor.execute(merged_migration_sql(group_migration.name))
            hot_settings = ROOT / "deploy/sql/migrations/v2.9.2_003_system_configuration_hot_batch2.sql"
            cursor.execute(merged_migration_sql(hot_settings.name))
        load_system_configuration()
        patch.setattr(auth, "init_tool_list_for_tenant", AsyncMock())
        patch.setattr(auth, "init_skill_list_for_tenant", AsyncMock())
        patch.setattr(routes, "record_security_event", lambda *a, **kw: None)
        app = FastAPI()
        app.include_router(routes.router, prefix="/api")

        @app.exception_handler(AppException)
        async def domain_error(request, exc):
            return JSONResponse(
                status_code=400, content={"detail": "Password validation failed"}
            )

        with TestClient(app) as client:
            yield client, auth, helpers, models
        asyncio.run(stop_system_configuration())
        db_client.engine.dispose()


@pytest.fixture
def runtime(native_runtime):
    client, auth, helpers, models = native_runtime
    from sqlalchemy import text
    from infrastructure.rdb.client import get_db_session

    with get_db_session() as session:
        session.execute(text("DELETE FROM nexent.user_local_session_t"))
        for model in [
            models.UserAccount,
            models.UserTenant,
            models.UserTokenInfo,
            models.TenantInvitationCode,
            models.TenantInvitationRecord,
            models.UserCasSession,
            models.UserOAuthAccount,
        ]:
            session.execute(model.__table__.delete())
        session.add(
            models.TenantInvitationCode(
                tenant_id="tenant-native",
                invitation_code="NATIVE-INVITE",
                group_ids="[]",
                capacity=20,
                expiry_date=datetime.utcnow() + timedelta(days=1),
                status="IN_USE",
                code_type="USER_INVITE",
                roles=["USER"],
                created_by="test",
                updated_by="test",
                delete_flag="N",
            )
        )
    return native_runtime


def register(client, email="native@example.com"):
    response = client.post(
        "/api/user/signup",
        json={
            "email": email,
            "password": "Password123",
            "invite_code": "NATIVE-INVITE",
            "auto_login": True,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]


def bearer(token):
    return {"Authorization": "Bearer " + token}


def seed_membership_roles(user_id, roles):
    """Fixture setup for identity/API-key contracts, not an authorization bypass in product code."""
    from infrastructure.rdb.client import get_db_session
    from management.db.models import UserAccount
    from sqlalchemy import update
    with get_db_session() as session:
        session.execute(update(UserAccount).where(UserAccount.user_id == user_id).values(user_roles=roles))
    return True
