# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Prove quota identity binding against the joined cleanse_accounts SQL shape."""

from time import monotonic

import pytest
import sqlalchemy as sa
from agentos.identity import ServicePrincipal
from management.services.knowledge_base.quota.authorization import quota_identity_roles
from nexent.storage.errors import ScopeDenied
from nexent.storage.models import OperationContext

from infrastructure.rdb import cleanse_resources
from infrastructure.storage.quota.tenant import bind_quota_identity


def _context():
    return OperationContext("quota-identity-binding", monotonic() + 5)


@pytest.fixture
def identity_db(monkeypatch):
    metadata = sa.MetaData()
    members = sa.Table(
        "quota_identity_members",
        metadata,
        sa.Column("user_tenant_id", sa.Integer, primary_key=True),
        sa.Column("user_id", sa.String),
        sa.Column("tenant_id", sa.String, nullable=True),
        sa.Column("delete_flag", sa.String),
    )
    accounts = sa.Table(
        "quota_identity_accounts",
        metadata,
        sa.Column("account_id", sa.Integer, primary_key=True),
        sa.Column("user_id", sa.String),
        sa.Column("user_roles", sa.JSON),
        sa.Column("delete_flag", sa.String),
    )
    engine = sa.create_engine("sqlite://")
    metadata.create_all(engine)
    cleanse_accounts = (
        sa.select(
            accounts.c.account_id,
            accounts.c.user_id,
            accounts.c.user_roles,
            accounts.c.delete_flag,
            members.c.tenant_id,
        )
        .select_from(accounts.join(members, accounts.c.user_id == members.c.user_id))
        .where(members.c.delete_flag == "N")
        .subquery("cleanse_accounts")
    )
    monkeypatch.setitem(cleanse_resources.TABLES, "cleanse_memberships", members)
    monkeypatch.setitem(cleanse_resources.TABLES, "cleanse_accounts", cleanse_accounts)
    yield engine, members, accounts
    engine.dispose()


@pytest.mark.parametrize("role", ["SU", "ASSET_OWNER"])
def test_tenantless_privileged_member_resolves_from_joined_sql(identity_db, role):
    engine, members, accounts = identity_db
    with engine.begin() as connection:
        connection.execute(members.insert(), {
            "user_tenant_id": 1,
            "user_id": "privileged-user",
            "tenant_id": "",
            "delete_flag": "N",
        })
        connection.execute(accounts.insert(), {
            "account_id": 1,
            "user_id": "privileged-user",
            "user_roles": [role],
            "delete_flag": "N",
        })
    actor = ServicePrincipal("privileged-user", "first-active-tenant")
    identity = bind_quota_identity(actor, engine)
    try:
        assert quota_identity_roles(identity, actor, context=_context()) == (role,)
    finally:
        identity.close()


def test_tenantless_ordinary_member_is_refused_from_joined_sql(identity_db):
    engine, members, accounts = identity_db
    with engine.begin() as connection:
        connection.execute(members.insert(), {
            "user_tenant_id": 1,
            "user_id": "ordinary-user",
            "tenant_id": "",
            "delete_flag": "N",
        })
        connection.execute(accounts.insert(), {
            "account_id": 1,
            "user_id": "ordinary-user",
            "user_roles": ["USER"],
            "delete_flag": "N",
        })
    actor = ServicePrincipal("ordinary-user", "first-active-tenant")
    identity = bind_quota_identity(actor, engine)
    try:
        with pytest.raises(ScopeDenied):
            quota_identity_roles(identity, actor, context=_context())
    finally:
        identity.close()


def test_duplicate_active_memberships_fail_closed(identity_db):
    engine, members, accounts = identity_db
    with engine.begin() as connection:
        connection.execute(members.insert(), [
            {
                "user_tenant_id": 1,
                "user_id": "duplicate-user",
                "tenant_id": "",
                "delete_flag": "N",
            },
            {
                "user_tenant_id": 2,
                "user_id": "duplicate-user",
                "tenant_id": "tenant-b",
                "delete_flag": "N",
            },
        ])
        connection.execute(accounts.insert(), {
            "account_id": 1,
            "user_id": "duplicate-user",
            "user_roles": ["SU"],
            "delete_flag": "N",
        })
    actor = ServicePrincipal("duplicate-user", "tenant-b")
    identity = bind_quota_identity(actor, engine)
    try:
        with pytest.raises(ScopeDenied):
            quota_identity_roles(identity, actor, context=_context())
    finally:
        identity.close()


def test_multi_tenant_member_resolves_current_tenant_rows(identity_db):
    engine, members, accounts = identity_db
    with engine.begin() as connection:
        connection.execute(members.insert(), [
            {
                "user_tenant_id": 1,
                "user_id": "multi-tenant-user",
                "tenant_id": "tenant-a",
                "delete_flag": "N",
            },
            {
                "user_tenant_id": 2,
                "user_id": "multi-tenant-user",
                "tenant_id": "tenant-b",
                "delete_flag": "N",
            },
        ])
        connection.execute(accounts.insert(), {
            "account_id": 1,
            "user_id": "multi-tenant-user",
            "user_roles": ["ADMIN"],
            "delete_flag": "N",
        })
    actor = ServicePrincipal("multi-tenant-user", "tenant-a")
    identity = bind_quota_identity(actor, engine)
    try:
        assert quota_identity_roles(identity, actor, context=_context()) == ("ADMIN",)
    finally:
        identity.close()
