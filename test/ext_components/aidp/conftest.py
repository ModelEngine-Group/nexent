# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Shared fixtures for the AIDP tests.

``_preserve_aidp_permission_service`` restores the permission helpers that
legacy mgmt_app tests assign directly. ``aidp_grant_db`` gives a test the
grant tables and the AIDP registry on a temporary SQLite database, so the
grant SDK and the registry helpers run their real SQL.
"""

from __future__ import annotations

import contextlib
import os
import sys

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "../../../"))
BACKEND_ROOT = os.path.join(PROJECT_ROOT, "backend")
if BACKEND_ROOT not in sys.path:
    sys.path.insert(0, BACKEND_ROOT)

# Ensure env vars are set so contracts.constants.environment can load without .env
for var in (
    "POSTGRES_HOST", "POSTGRES_USER", "POSTGRES_PASSWORD",
    "POSTGRES_DB", "POSTGRES_PORT", "NEXENT_POSTGRES_PASSWORD",
    "MINIO_ENDPOINT", "MINIO_ACCESS_KEY", "MINIO_SECRET_KEY",
    "MINIO_REGION", "MINIO_DEFAULT_BUCKET",
):
    os.environ.setdefault(var, "test")

import pytest  # noqa: E402


_REQUIRE_ATTRS = ("require_permission", "_get_user_role")


@pytest.fixture(autouse=True)
def _preserve_aidp_permission_service(monkeypatch):
    """Snapshot selected attributes and restore them after each test.

    Lazy-import to avoid loading ``aidp_permission_service`` at collection
    time, which would cause coverage to miss the module (the
    ``module-not-measured`` warning).

    The attributes are restored on the module object they were read from. A
    test module that reinstalls import-time stubs per test may put another
    instance under the same name while the test runs; writing this snapshot
    onto that instance would hand it the functions of a different module.
    """
    from ext_components.aidp.services import aidp_permission_service
    originals = {attr: getattr(aidp_permission_service, attr) for attr in _REQUIRE_ATTRS}
    yield
    for attr, value in originals.items():
        setattr(aidp_permission_service, attr, value)


TENANT = "tenant"
OTHER_TENANT = "other"


class AidpGrantDatabase:
    """Rows of the temporary database plus the tenant roles used by the stubbed lookup."""

    def __init__(self, engine):
        self.engine = engine
        self.roles: dict[tuple[str, str], object] = {}
        # Role permission points served by the real ``rbac.has_permission``.
        self.permissions: dict[str, set[str]] = {}

    def role(self, user_id, role, tenant_id=TENANT):
        self.roles[(user_id, tenant_id)] = role

    def group(self, group_id, tenant_id=TENANT, name=None, path=None, deleted=False):
        from infrastructure.rdb.account_record import TenantGroupInfo

        self.write(TenantGroupInfo, {
            "group_id": group_id, "tenant_id": tenant_id, "group_name": name or f"Group {group_id}",
            "group_path": path, "delete_flag": "Y" if deleted else "N",
        })

    def member(self, user_id, group_id):
        from infrastructure.rdb.account_record import TenantGroupUser

        self.write(TenantGroupUser, {"group_id": group_id, "user_id": user_id})

    def register(self, kb_id, owner="owner", tenant_id=TENANT, name=None, legacy=None):
        """Insert a registry row.

        ``legacy`` sets the two columns earlier releases used for access, as
        ``(ingroup_permission, group_ids)``. New rows keep neutral values.
        """
        from ext_components.aidp.database.db_models import AidpKbPermission

        level, group_ids = legacy or ("PRIVATE", [])
        self.write(AidpKbPermission, {
            "kb_id": kb_id, "kds_name": kb_id if name is None else name,
            "owner_user_id": owner, "tenant_id": tenant_id,
            "ingroup_permission": level, "group_ids": list(group_ids),
            "resource_status": "ACTIVE", "delete_flag": "N",
        })

    def write(self, model, values):
        from sqlalchemy.orm import Session

        with Session(self.engine) as session:
            session.add(model(**values))
            session.commit()

    def rows(self, model):
        """Return every row of ``model`` as a dict, whatever its delete flag."""
        from sqlalchemy import select
        from sqlalchemy.orm import Session

        with Session(self.engine) as session:
            return [dict(row) for row in session.execute(select(model.__table__)).mappings()]

    def grants(self, kb_id, tenant_id=None):
        """Return ``(scope, group_id, action)`` of the grants that are left for ``kb_id``."""
        from infrastructure.rdb.resource_grants import ResourceGrant

        return sorted(
            (row["scope"], row["group_id"], row["action"])
            for row in self.rows(ResourceGrant)
            if row["delete_flag"] == "N" and row["resource_id"] == kb_id and tenant_id in (None, row["tenant_id"])
        )

    def registry_row(self, kb_id, tenant_id=TENANT):
        """Return the registry row of ``kb_id`` whatever its delete flag, or ``None``."""
        from ext_components.aidp.database.db_models import AidpKbPermission

        return next(
            (row for row in self.rows(AidpKbPermission)
             if row["kb_id"] == kb_id and row["tenant_id"] == tenant_id),
            None,
        )


@pytest.fixture
def aidp_grant_db(monkeypatch, tmp_path):
    """Grant tables and the AIDP registry on SQLite, with PostgreSQL-only pieces replaced.

    Replaced: the advisory lock behind ``grant_storage.replace``/``delete``, the
    tenant role lookup and the two column types SQLite cannot create. Everything
    else, including the transaction of the service writes, is the real code.
    """
    from sqlalchemy import JSON, MetaData, create_engine
    from sqlalchemy.dialects.postgresql import ARRAY, JSONB
    from sqlalchemy.orm import Session

    from ext_components.aidp.database import aidp_permission_db
    from ext_components.aidp.database.db_models import AidpKbPermission
    from ext_components.aidp.services import aidp_permission_service
    from infrastructure.rdb import account_access
    from infrastructure.rdb.account_record import TenantGroupInfo, TenantGroupUser, UserAccount, UserTenant
    from infrastructure.rdb.base import SCHEMA
    from infrastructure.rdb.resource_grants import ResourceGrant
    from permission.authorization import grant_storage, rbac

    engine = create_engine(
        f"sqlite:///{tmp_path / 'aidp-grant.db'}",
        execution_options={"schema_translate_map": {SCHEMA: None}},
    )
    with engine.begin() as connection:
        for model in (TenantGroupInfo, TenantGroupUser, UserTenant, ResourceGrant):
            model.__table__.create(connection)
        for table in (AidpKbPermission.__table__, UserAccount.__table__):
            sqlite_table = table.to_metadata(MetaData())
            for column in sqlite_table.columns:
                if isinstance(column.type, (JSONB, ARRAY)):
                    column.type = JSON()
                    column.server_default = None
            sqlite_table.create(connection)

    database = AidpGrantDatabase(engine)

    @contextlib.contextmanager
    def session_scope(db_session=None):
        """Same contract as ``infrastructure.rdb.client.get_db_session``."""
        session = Session(engine) if db_session is None else db_session
        try:
            yield session
            if db_session is None:
                session.commit()
        except Exception:
            if db_session is None:
                session.rollback()
            raise
        finally:
            if db_session is None:
                session.close()

    def role_of(user_id, tenant_id, **_):
        return database.roles.get((user_id, tenant_id), ())

    monkeypatch.setattr(aidp_permission_service, "get_db_session", session_scope)
    monkeypatch.setattr(aidp_permission_db, "get_db_session", session_scope)
    monkeypatch.setattr(grant_storage, "_lock_resource", lambda *_: None)
    monkeypatch.setattr(account_access, "get_user_role_by_tenant", role_of)
    monkeypatch.setitem(account_access.filter_tenant_group_ids.__kwdefaults__, "session_factory", session_scope)
    monkeypatch.setattr(rbac, "_ensure_loaded", lambda: None)
    monkeypatch.setattr(rbac, "_points_for", lambda roles, tenant_id=None: frozenset().union(*(database.permissions.get(role, ()) for role in roles)))
    try:
        yield database
    finally:
        engine.dispose()
