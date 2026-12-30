# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Exercise the production account entrypoint against owned source and target databases."""

import json
import sys
from pathlib import Path
from uuid import uuid4

import psycopg2
from psycopg2 import sql
from psycopg2.extensions import make_dsn, parse_dsn
from psycopg2.extras import Json

from local_auth import migrate_dsn, connection_dsn

TOOLS = Path(__file__).resolve().parents[3] / "deploy/sql/tools/supabase_to_postgres"


def inspect_accounts(target):
    with target.cursor() as cursor:
        for name in ("inspect_accounts.sql", "inspect_account_warnings.sql"):
            cursor.execute((TOOLS / name).read_text(encoding="utf-8"))
        return cursor.fetchone()[0]


def import_users(target, rows, *, dry_run=True):
    """Use the official preview command or the entire deployment chain with account import."""
    target.commit()
    dsn = connection_dsn(target)
    params = parse_dsn(dsn)
    source_name = "auth_source_" + uuid4().hex
    admin = psycopg2.connect(dsn)
    admin.autocommit = True
    created = False
    try:
        with admin.cursor() as cursor:
            cursor.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(source_name)))
        created = True
        with psycopg2.connect(make_dsn(**{**params, "dbname": source_name})) as source, source.cursor() as cursor:
            cursor.execute("""CREATE SCHEMA auth; CREATE TABLE auth.users (
                id uuid, email text, encrypted_password text, created_at timestamptz,
                updated_at timestamptz, email_confirmed_at timestamptz, deleted_at timestamptz,
                is_anonymous boolean, banned_until timestamptz, phone text,
                phone_confirmed_at timestamptz, last_sign_in_at timestamptz, invited_at timestamptz,
                raw_user_meta_data jsonb, raw_app_meta_data jsonb);
            """)
            for row in rows:
                values = {key: value for key, value in row.items() if key != "source_provider_identities"}
                cursor.execute(sql.SQL("INSERT INTO auth.users ({}) VALUES ({})").format(
                    sql.SQL(",").join(map(sql.Identifier, values)),
                    sql.SQL(",").join(sql.Placeholder() for _ in values),
                ), [Json(value) if isinstance(value, (dict, list)) else value for value in values.values()])
        output = migrate_dsn(dsn, account_preview=dry_run, account_environment={
            "SUPABASE_POSTGRES_HOST": "/var/run/postgresql", "SUPABASE_POSTGRES_PORT": "5432",
            "SUPABASE_POSTGRES_USER": params["user"], "SUPABASE_POSTGRES_DB": source_name,
            "SUPABASE_POSTGRES_PASSWORD": "owned-socket-source-only", "NEXENT_ACCOUNT_WAIT_SECONDS": "10",
        })
        receipt = next(line.removeprefix("NEXENT_ACCOUNT_RESULT=") for line in reversed(output.splitlines())
                       if line.startswith("NEXENT_ACCOUNT_RESULT="))
        result = json.loads(receipt)
        if result.get("skipped") is True:
            state = inspect_accounts(target)
            for warning in state.get("account_warnings", []):
                print("[warning]", json.dumps(warning), file=sys.stderr)
            return {"skipped": len(rows), "complete": state["complete"], "dry_run": dry_run}
        return result
    finally:
        if created:
            with admin.cursor() as cursor:
                cursor.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(source_name)))
                cursor.execute("SELECT count(*) FROM pg_database WHERE datname=%s", (source_name,))
                assert cursor.fetchone()[0] == 0
        admin.close()
