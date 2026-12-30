# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"""Verify selective legacy navigation cleanup on a disposable PostgreSQL instance."""

import json
from pathlib import Path
import shutil
import subprocess
import time
import uuid

import pytest

pytestmark = [pytest.mark.case_id("EVAL-LEGACY-D5-001"), pytest.mark.stage("D5")]

TARGET_REVISION = "v2.8.5"


@pytest.fixture
def postgres(migration_postgres):
    migration_postgres.migrate(revision="v2.7.0")
    migration_postgres("TRUNCATE nexent.role_permission_t")
    return migration_postgres



def literal(value):
    return "NULL" if value is None else "'" + str(value).replace("'", "''") + "'"


def test_cleanup_preserves_modern_permissions_and_is_transactional_and_repeatable(postgres):
    roles = ["SU", "ADMIN", "DEV", "SPEED", "ASSET_OWNER", "USER"]
    paths = ["/space", "/space/evaluation", "/space/evaluators"]
    legacy = [
        (10 + index * len(paths) + offset, role, "VISIBILITY", "LEFT_NAV_MENU", path, None)
        for index, role in enumerate(roles) for offset, path in enumerate(paths)
    ] + [(9999, "SU", "VISIBILITY", "LEFT_NAV_MENU", "/space", None)]
    # Modern grants intentionally reuse old numeric IDs; IDs must never drive deletion.
    retained = [
        (1600, "ADMIN", "VISIBILITY", "LEFT_NAV_MENU", "/evaluation", "/agent-dev"),
        (1701, "DEV", "VISIBILITY", "LEFT_NAV_MENU", "/evaluation/labels", "/evaluation"),
        (1601, "SU", "VISIBILITY", "LEFT_NAV_MENU", "/resource-manage", None),
        (1602, "USER", "VISIBILITY", "LEFT_NAV_MENU", "/space-extra", None),
        (1603, "USER", "VISIBILITY", "LEFT_NAV_MENU", "/space/other-feature", None),
        (1604, "USER", "OPERATION", "LEFT_NAV_MENU", "/space", None),
        (1702, "USER", "VISIBILITY", "ACTION", "/space/evaluators", None),
    ]
    for row in legacy + retained:
        postgres("INSERT INTO nexent.role_permission_t (role_permission_id,user_role,permission_category,permission_type,permission_subtype,parent_key) VALUES (" + ",".join(literal(x) for x in row) + ");")
    snapshot = "SELECT row_to_json(t) FROM nexent.role_permission_t t ORDER BY role_permission_id;"
    before = postgres(snapshot)
    postgres("""
        CREATE FUNCTION nexent.reject_legacy_permission_delete() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'Injected permission deletion failure'; END; $$;
        CREATE TRIGGER reject_legacy_permission_delete AFTER DELETE ON nexent.role_permission_t
        FOR EACH STATEMENT EXECUTE FUNCTION nexent.reject_legacy_permission_delete();
    """)
    with pytest.raises(subprocess.CalledProcessError):
        postgres.migrate(revision=TARGET_REVISION)
    assert postgres(snapshot) == before
    postgres("DROP TRIGGER reject_legacy_permission_delete ON nexent.role_permission_t")
    postgres.migrate(revision=TARGET_REVISION)
    after = postgres(snapshot)
    rows = [json.loads(line) for line in after.splitlines()]
    fields = ("role_permission_id", "user_role", "permission_category", "permission_type",
              "permission_subtype", "parent_key")
    retained_ids = {row[0] for row in retained}
    assert [tuple(row[key] for key in fields) for row in rows if row["role_permission_id"] in retained_ids] == sorted(retained)
    assert not [row for row in rows if row["permission_category"] == "VISIBILITY"
                and row["permission_type"] == "LEFT_NAV_MENU" and row["permission_subtype"] in paths]
    postgres.migrate(revision=TARGET_REVISION)
    assert postgres(snapshot) == after

    postgres("TRUNCATE nexent.role_permission_t;")
    postgres.migrate(revision=TARGET_REVISION)
    assert postgres(snapshot) == ""
