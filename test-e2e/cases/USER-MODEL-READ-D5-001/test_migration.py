# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Execute the ordinary user model-read repair on disposable PostgreSQL."""

import json
from pathlib import Path
import shutil
import subprocess
import time
import uuid

import pytest

pytestmark = [pytest.mark.case_id("USER-MODEL-READ-D5-001"), pytest.mark.stage("D5")]

TARGET_REVISION = "v2.8.5"


@pytest.fixture
def postgres(migration_postgres):
    migration_postgres.migrate(revision="v2.7.0")
    migration_postgres("TRUNCATE nexent.role_permission_t")
    return migration_postgres



@pytest.mark.parametrize("variant", ["missing", "existing", "empty", "occupied"])
def test_restore_read_only_grant_preserves_rows_and_supports_rollback_and_rerun(postgres, variant):
    if variant != "empty":
        postgres("""INSERT INTO nexent.role_permission_t (role_permission_id,user_role,permission_category,permission_type,permission_subtype) VALUES
            (158,'ADMIN','RESOURCE','MODEL','READ'),
            (1901,'USER','RESOURCE','AGENT','READ'),
            (2400,'USER','VISIBILITY','LEFT_NAV_MENU','/workbench'),
            (5000,'DEV','RESOURCE','MODEL','READ');""")
    if variant == "existing":
        postgres("INSERT INTO nexent.role_permission_t (role_permission_id,user_role,permission_category,permission_type,permission_subtype) VALUES (42,'USER','RESOURCE','MODEL','READ');")
    if variant == "occupied":
        postgres("INSERT INTO nexent.role_permission_t (role_permission_id,user_role,permission_category,permission_type,permission_subtype) VALUES (143,'ADMIN','RESOURCE','MODEL','UPDATE');")

    snapshot = "SELECT row_to_json(t) FROM nexent.role_permission_t t ORDER BY role_permission_id;"
    before = postgres(snapshot)
    if variant == "occupied":
        with pytest.raises(subprocess.CalledProcessError) as raised:
            postgres.migrate(revision=TARGET_REVISION)
        assert "duplicate key value" in raised.value.stderr
        assert postgres(snapshot) == before
        return
    postgres("""
        CREATE FUNCTION nexent.reject_permission_insert() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'Injected permission insertion failure'; END; $$;
        CREATE TRIGGER reject_permission_insert AFTER INSERT ON nexent.role_permission_t
        FOR EACH STATEMENT EXECUTE FUNCTION nexent.reject_permission_insert();
    """)
    with pytest.raises(subprocess.CalledProcessError):
        postgres.migrate(revision=TARGET_REVISION)
    assert postgres(snapshot) == before
    postgres("DROP TRIGGER reject_permission_insert ON nexent.role_permission_t")

    postgres.migrate(revision=TARGET_REVISION)
    after = postgres(snapshot)
    original = [json.loads(line) for line in before.splitlines()]
    actual = [json.loads(line) for line in after.splitlines()]
    assert all(row in actual for row in original)
    grants = [row for row in actual if (
        row["user_role"], row["permission_category"], row["permission_type"], row["permission_subtype"]
    ) == ("USER", "RESOURCE", "MODEL", "READ")]
    assert len(grants) == 1
    assert grants[0]["role_permission_id"] == (42 if variant == "existing" else 143)
    assert not any(row["user_role"] == "USER" and (
        (row["permission_category"] == "RESOURCE" and row["permission_type"] == "MODEL"
         and row["permission_subtype"] in {"CREATE", "UPDATE", "DELETE"})
        or (row["permission_category"] == "VISIBILITY" and row["permission_type"] == "LEFT_NAV_MENU"
            and row["permission_subtype"] == "/models")
    ) for row in actual)
    postgres.migrate(revision=TARGET_REVISION)
    assert postgres(snapshot) == after
