# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Workbook and tenant fixtures for Excel import acceptance."""

from io import BytesIO

import pytest
from openpyxl import load_workbook
from sqlalchemy import select

from local_auth_http import bearer, native_runtime, runtime
from managed_user_http import user_admin

TENANT = "tenant-native"
PATH = "/api/users/import"


@pytest.fixture
def import_client(user_admin, monkeypatch):
    from contracts.constants.constants import TENANT_ID
    from infrastructure.rdb.client import db_client, get_db_session
    from infrastructure.rdb.tenant_config_record import TenantConfig
    from infrastructure.rdb.account_record import TenantGroupInfo, TenantGroupUser
    from management.db.identity.models import Role
    from management.services.identity import user_import

    Role.__table__.create(db_client.engine, checkfirst=True)
    cache = user_import.ImportCache()
    monkeypatch.setattr(user_import, "_CACHE", cache)
    with get_db_session() as session:
        for tenant in (TENANT, "tenant-other"):
            if not session.scalar(select(TenantConfig).where(
                TenantConfig.tenant_id == tenant, TenantConfig.config_key == TENANT_ID,
            )):
                session.add(TenantConfig(tenant_id=tenant, config_key=TENANT_ID, config_value=tenant))
        session.query(TenantGroupUser).delete()
        session.query(TenantGroupInfo).delete()
        for name in ("Quality", "Night", "Duplicate", "Duplicate"):
            session.add(TenantGroupInfo(tenant_id=TENANT, group_name=name, created_by="fixture"))
        session.add(TenantGroupInfo(tenant_id="tenant-other", group_name="External", created_by="fixture"))
    try:
        yield user_admin, cache
    finally:
        for batch_id, entry in tuple(cache.entries.items()):
            cache.discard(batch_id, entry.owner)


def workbook(rows):
    from management.services.identity.user_import_workbook import INPUT_HEADERS, write_workbook

    return write_workbook(INPUT_HEADERS, rows)


def workbook_rows(content):
    with BytesIO(content) as file:
        book = load_workbook(file, read_only=True)
        try:
            return list(book.active.values)
        finally:
            book.close()


def request(client, method, suffix, token, *, data=None, tenant=TENANT):
    return client.request(
        method, f"{PATH}/{suffix}", headers=bearer(token), params={"tenant_id": tenant}, content=data,
    )


def preview(client, token, rows, *, tenant=TENANT):
    response = request(client, "POST", "preview", token, data=workbook(rows), tenant=tenant)
    assert response.status_code == 200, response.text
    return response.json()["data"]


def commit(client, token, batch):
    return request(client, "POST", batch["batch_id"] + "/execute", token)
