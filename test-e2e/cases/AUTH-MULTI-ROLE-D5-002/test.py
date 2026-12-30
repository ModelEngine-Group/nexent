# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Execute the Ops page identifier upgrade against owned PostgreSQL data."""

import os

import psycopg2
from psycopg2.extensions import parse_dsn
import pytest
from sqlalchemy import create_engine, select, text, Table, MetaData

from local_auth import disposable_database, migrate_dsn
from management.db.models import RolePermission
from management.services.identity.authentication import format_role_permissions

pytestmark = [pytest.mark.case_id("AUTH-MULTI-ROLE-D5-002"), pytest.mark.stage("D5")]


def test_ops_page_upgrade_preserves_grants_and_is_repeatable():
    replacements = {
        "/ops/dashboard": "ops-dashboard",
        "/ops/configuration": "ops-configuration",
    }

    with disposable_database() as dsn:
        migrate_dsn(dsn, revision="4b0f861b22da0f39505661e453125652b7307f4d^")
        engine = create_engine("postgresql+psycopg2://", creator=lambda: psycopg2.connect(dsn))
        table = Table("role_permission_t", MetaData(), schema="nexent", autoload_with=engine)
        try:
            with engine.begin() as connection:
                connection.execute(table.delete())
                grants = [
                    (role, "VISIBILITY", "LEFT_NAV_MENU", path)
                    for role in ("OPS", "SU", "DEV")
                    for path in replacements
                ] + [
                    ("OPS", "VISIBILITY", "LEFT_NAV_MENU", "ops-dashboard"),
                    ("OPS", "VISIBILITY", "LEFT_NAV_MENU", "/resource-manage"),
                    ("OPS", "RESOURCE", "OPS.DASHBOARD", "READ"),
                    ("OPS", "RESOURCE", "LEFT_NAV_MENU", "/ops/dashboard"),
                    ("OPS", "VISIBILITY", "OTHER", "/ops/configuration"),
                ]
                for role, category, kind, subtype in grants:
                    connection.execute(table.insert().values(
                        user_role=role, permission_category=category,
                        permission_type=kind, permission_subtype=subtype,
                    ))

            def snapshot(connection):
                return [dict(row) for row in connection.execute(
                    select(table).order_by(table.c.role_permission_id)
                ).mappings()]

            def effective_grants(rows):
                return {
                    role: format_role_permissions([
                        row for row in rows if row["user_role"] == role
                    ])
                    for role in ("OPS", "SU", "DEV")
                }

            with engine.connect() as connection:
                before = snapshot(connection)
            migrate_dsn(dsn, revision="4b0f861b22da0f39505661e453125652b7307f4d")
            with engine.connect() as connection:
                after = [row for row in snapshot(connection) if row["role_permission_id"] in {item["role_permission_id"] for item in before}]
                all_after = snapshot(connection)
                assert len(after) == len(before)
                for original, updated in zip(before, after, strict=True):
                    matching = (
                        original["permission_category"] == "VISIBILITY"
                        and original["permission_type"] == "LEFT_NAV_MENU"
                        and original["permission_subtype"] in replacements
                    )
                    if matching:
                        assert updated["permission_subtype"] == replacements[original["permission_subtype"]]
                        unchanged = set(original) - {"permission_subtype"}
                        assert {key: updated[key] for key in unchanged} == {
                            key: original[key] for key in unchanged
                        }
                    else:
                        assert updated == original
                before_grants, after_grants = effective_grants(before), effective_grants(after)
                for role in before_grants:
                    assert after_grants[role]["permissions"] == before_grants[role]["permissions"]
                    expected_pages = list(dict.fromkeys(
                        replacements.get(page, page) for page in before_grants[role]["accessiblePages"]
                    ))
                    assert after_grants[role]["accessiblePages"] == expected_pages
                assert [page for page in effective_grants(after)["OPS"]["accessiblePages"]
                        if page in {"ops-dashboard", "ops-configuration", "/resource-manage"}] == [
                    "ops-dashboard", "ops-configuration", "/resource-manage"
                ]
            # A separate transaction verifies repeatability across deployment attempts.
            migrate_dsn(dsn, revision="4b0f861b22da0f39505661e453125652b7307f4d")
            with engine.connect() as connection:
                assert snapshot(connection) == all_after
        finally:
            engine.dispose()

    # The factory must remove its UUID database after all pooled connections close.
    with psycopg2.connect(os.environ["NEXENT_AUTH_TEST_DSN"]) as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT count(*) FROM pg_database WHERE datname = %s", (parse_dsn(dsn)["dbname"],))
            assert cursor.fetchone()[0] == 0
