# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Exercise production SQL in the test's transaction, including uncommitted fixtures."""

import json
import sys
from pathlib import Path

from psycopg2.extras import Json

from shared.merged_migrations import merged_migration_sql

TOOLS = Path(__file__).resolve().parents[3] / "deploy/sql/tools/supabase_to_postgres"


def sql(name):
    return (TOOLS / name).read_text(encoding="utf-8")


def inspect_accounts(target):
    with target.cursor() as cursor:
        cursor.execute(sql("inspect_accounts.sql"))
        cursor.execute(sql("inspect_account_warnings.sql"))
        return cursor.fetchone()[0]


def import_users(target, rows, *, dry_run=True):
    """Stage synthetic rows without committing the caller's transaction."""
    with target.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(hashtext('account-writers'))")
        state = inspect_accounts(target)
        if state["account_table"]:
            for warning in state.get("account_warnings", []):
                print("[warning]", json.dumps(warning), file=sys.stderr)
            return {"skipped": len(rows), "complete": state["complete"], "dry_run": dry_run}
        if dry_run:
            cursor.execute("SAVEPOINT preview")
        target.notices.clear()
        cursor.execute("CREATE TEMP TABLE account_snapshot (data jsonb NOT NULL) ON COMMIT DROP")
        cursor.executemany("INSERT INTO pg_temp.account_snapshot VALUES (%s)", [(Json(row),) for row in rows])
        cursor.execute("""INSERT INTO pg_temp.account_snapshot VALUES ('{"complete":true}')""")
        cursor.execute(sql("normalize_accounts.sql"))
        cursor.execute("SET LOCAL nexent.account_import='on'")
        cursor.execute(sql("preserve_legacy_emails.sql"))
        cursor.execute("SELECT pg_temp.prepare_legacy_account_emails()")
        cursor.execute(merged_migration_sql("v2.9.0_001_local_user_accounts.sql"))
        cursor.execute("SELECT pg_temp.restore_legacy_account_emails()")
        cursor.execute(merged_migration_sql("v2.9.0_010_account_and_ops_roles.sql"))
        statement = sql("import_accounts.sql").removesuffix("\\gset\n")
        cursor.execute(statement.replace(":'account_preview'", str(dry_run)))
        result = cursor.fetchone()[0]
        for notice in target.notices:
            if "WARNING:" in notice:
                print(notice, file=sys.stderr)
        if dry_run:
            cursor.execute("ROLLBACK TO SAVEPOINT preview")
        return result
