# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Exercise the actual publication predicate against isolated membership and execution rows."""

from contextlib import nullcontext
from datetime import UTC, datetime
from unittest.mock import Mock

import pytest
from sqlalchemy import create_engine

# isort: split
from ops.db.trajectory import statistics


@pytest.mark.parametrize(
    "tenants,changed,deleted,expected",
    [
        pytest.param(["t"], "other", "N", True, id="unrelated-membership"),
        pytest.param(["t"], "t", "N", False, id="own-membership"),
        pytest.param(["t", "other"], "other", "N", False, id="global-membership"),
        pytest.param(["t"], None, "Y", False, id="own-cleanup"),
        pytest.param(["t"], None, "N", True, id="ordinary-write"),
    ],
)
def test_publish_checks_only_changes_in_the_authorized_scope(mocker, tenants, changed, deleted, expected):
    engine = create_engine("sqlite://")
    session = Mock()
    mocker.patch.object(statistics, "get_db_session", return_value=nullcontext(session))
    try:
        with engine.connect() as db:
            db.exec_driver_sql("ATTACH DATABASE ':memory:' AS nexent")
            db.exec_driver_sql("CREATE TABLE nexent.user_tenant_t (user_id, tenant_id, update_time)")
            db.exec_driver_sql(
                "CREATE TABLE nexent.trajectory_execution_t (created_by, create_time, update_time, status, delete_flag)"
            )
            for tenant in ["t", "other"]:
                db.exec_driver_sql(
                    "INSERT INTO nexent.user_tenant_t VALUES (?, ?, ?)",
                    (tenant, tenant, "2026-02-01" if changed == tenant else "2025-12-01"),
                )
                db.exec_driver_sql(
                    "INSERT INTO nexent.trajectory_execution_t VALUES (?, '2025-12-01', '2026-02-01', 'success', ?)",
                    (tenant, deleted),
                )

            def execute(statement, params=None):
                if params is not None:
                    return db.execute(statement, params)
                return None

            session.execute.side_effect = execute
            kind = "global" if len(tenants) > 1 else "tenant"
            result = statistics.publish(
                kind, "global" if kind == "global" else "t", tenants, datetime(2026, 1, 1, tzinfo=UTC), 1, {}
            )
            assert result is expected
            assert session.execute.call_count == (3 if expected else 2)
    finally:
        engine.dispose()
